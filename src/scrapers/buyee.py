"""Buyee scraper (Yahoo! Auctions Japan via the Buyee proxy service).

Buyee search pages are classic server-rendered HTML — no JSON API to
capture — so this scraper drives the search page and reads the rendered
item cards out of the DOM.

Two Buyee-specific quirks:

- Prices are auction *current* prices in JPY, but Buyee renders its own
  USD conversion next to each one (`.g-priceFx`, e.g. "(US$146.13)").
  We store that USD figure so comps are in one currency; the JPY amount
  is kept in `raw_json`.
- Yahoo Auctions has no brand taxonomy, so there's no attribution to
  filter on. Instead the listing title must reference the watchlist
  brand — Japanese sellers virtually always include the Latin brand name
  ("Rick Owens リックオウエンス ...").

If this breaks, check the card markup at buyee.jp/item/search/query/<kw>:
`_extract_cards()` expects `.itemCard`, `.itemCard__itemName a`,
`.g-price` / `.g-priceFx`, and the thumbnail `img`.

Scoped by config/watchlist.yaml: only brands with "buyee" in their
`marketplaces` list get searched.
"""

from __future__ import annotations

import json
import re
from typing import Iterable
from urllib.parse import quote

from src.config import WatchlistEntry
from src.scrapers.base import BaseScraper

SEARCH_PAGE_URL = "https://buyee.jp/item/search/query/"

MAX_PRODUCTS_PER_KEYWORD = 48

USD_RE = re.compile(r"US\$\s*([\d,]+(?:\.\d+)?)")
YEN_RE = re.compile(r"([\d,]+)\s*YEN")


class BuyeeScraper(BaseScraper):
    marketplace = "buyee"
    home_url = "https://buyee.jp/"

    def search_brand(self, entry: WatchlistEntry) -> Iterable[dict]:
        results: list[dict] = []
        seen_ids: set = set()
        for keyword in entry.keywords:
            try:
                cards = self._search_keyword(keyword)
            except Exception as exc:  # noqa: BLE001 - log and continue, don't kill the whole run
                print(f"[buyee] search failed for '{keyword}': {exc}")
                continue

            for card in cards:
                item_id = card.get("item_id")
                if not item_id or item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
                # No brand taxonomy on Yahoo Auctions — the title stands in
                # for attribution.
                if not self._brand_text_matches(card.get("title"), entry):
                    continue
                if self._text_is_lookalike(card.get("title"), entry):
                    continue
                results.append(card)
            self._polite_delay()

        return results

    def _search_keyword(self, keyword: str) -> list[dict]:
        page = self.context.new_page()
        try:
            page.goto(f"{SEARCH_PAGE_URL}{quote(keyword)}", wait_until="domcontentloaded")
            try:
                page.wait_for_selector(".itemCard", timeout=15_000)
            except Exception:  # noqa: BLE001 - zero results renders no cards
                return []
            raw_cards = self._extract_cards(page)
            return raw_cards[:MAX_PRODUCTS_PER_KEYWORD]
        finally:
            page.close()

    @staticmethod
    def _extract_cards(page) -> list[dict]:
        cards = page.evaluate(
            """() => Array.from(document.querySelectorAll('.itemCard')).map(card => {
                const link = card.querySelector('.itemCard__itemName a');
                const img = card.querySelector('img.g-thumbnail__image');
                const price = card.querySelector('.g-price');
                const priceFx = card.querySelector('.g-priceFx');
                return {
                    href: link ? link.getAttribute('href') : null,
                    title: link ? link.textContent.trim() : null,
                    // lazyLoadV2 keeps the real URL in data-src until the
                    // card scrolls into view; src is a spacer gif.
                    image_url: img ? (img.getAttribute('data-src') || img.getAttribute('src')) : null,
                    price_text: price ? price.textContent.trim() : null,
                    price_fx_text: priceFx ? priceFx.textContent.trim() : null,
                };
            }).filter(c => c.href && c.title)"""
        )
        for card in cards:
            # e.g. /item/jdirectitems/auction/v1236820927?conversionType=…
            # → the auction/item id is the last path segment.
            path = card["href"].split("?")[0].rstrip("/")
            card["item_id"] = path.rsplit("/", 1)[-1] or None
        return cards

    def normalize(self, raw: dict, entry: WatchlistEntry) -> dict:
        usd_match = USD_RE.search(raw.get("price_fx_text") or "")
        yen_match = YEN_RE.search(raw.get("price_text") or "")
        if usd_match:
            price = float(usd_match.group(1).replace(",", ""))
            currency = "USD"
        elif yen_match:
            price = float(yen_match.group(1).replace(",", ""))
            currency = "JPY"
        else:
            price, currency = 0.0, "USD"

        href = raw.get("href") or ""
        url = f"https://buyee.jp{href.split('?')[0]}" if href.startswith("/") else href

        return {
            "marketplace": self.marketplace,
            "external_id": str(raw.get("item_id")),
            "url": url,
            "title": (raw.get("title") or "")[:512],
            "brand": entry.brand,  # Yahoo Auctions has no brand taxonomy
            "matched_watchlist_brand": entry.brand,
            "size": None,  # not shown on search cards
            "condition": None,  # not shown on search cards
            "price": price,
            "currency": currency,
            "sold": False,  # search shows live auctions only
            "sold_at": None,
            "image_url": raw.get("image_url"),
            "raw_json": json.dumps(raw, ensure_ascii=False)[:5000],
        }
