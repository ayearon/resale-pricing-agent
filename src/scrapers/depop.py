"""Depop scraper.

Depop has no official public API for this use case. The old approach —
calling their search API endpoint directly with the browser's cookie jar —
stopped working: `webapi.depop.com/api/v2/search/products/` is gone, and
its replacement (`www.depop.com/presentation/api/v1/search/products/`)
sits behind bot protection that challenges any request not issued by the
site's own client, including `context.request` and even `fetch()` run
inside the page. Deliberately defeating that (forging device-id headers,
challenge solving) is out of scope for this project — see the README.

So instead this scraper drives the real search page and reads what the
site itself delivers, which stays within the "real browser, real visit"
design:

1. Load `www.depop.com/search/?q=<keyword>` in headless Chromium.
2. Parse the first page of results out of the Next.js RSC flight payload
   embedded in the page (`self.__next_f`).
3. Scroll to let the page's own infinite-scroll client fetch further
   pages, and capture those JSON responses off the wire.

If this breaks again, open Depop search in a browser and check the
Network tab for the `search/products` request — the response schema
(`objects`, `page_info`) is what `normalize()` expects.

This is scoped entirely by config/watchlist.yaml: it only searches for
brands that have "depop" in their `marketplaces` list.

Results come back in Depop's default (relevance) order; the site ignores
a `sort` query param, and driving the sort dropdown UI isn't worth the
fragility for a comps database that re-runs periodically.
"""

from __future__ import annotations

import json
from typing import Iterable
from urllib.parse import quote

from playwright.sync_api import Page

from src.config import WatchlistEntry
from src.scrapers.base import BaseScraper

SEARCH_PAGE_URL = "https://www.depop.com/search/"
PRODUCTS_API_FRAGMENT = "/presentation/api/v1/search/products/"

# SSR first page (24) + one infinite-scroll batch (24). Keeps request
# volume in line with the old one-API-call-per-keyword behavior.
MAX_PRODUCTS_PER_KEYWORD = 48
MAX_SCROLLS = 4


class DepopScraper(BaseScraper):
    marketplace = "depop"
    home_url = "https://www.depop.com/"

    def search_brand(self, entry: WatchlistEntry) -> Iterable[dict]:
        results: list[dict] = []
        seen_ids: set = set()
        for keyword in entry.keywords:
            try:
                products = self._search_keyword(keyword)
            except Exception as exc:  # noqa: BLE001 - log and continue, don't kill the whole run
                print(f"[depop] search failed for '{keyword}': {exc}")
                continue

            for product in products:
                product_id = product.get("id")
                if product_id in seen_ids:
                    continue
                seen_ids.add(product_id)
                if not self._brand_matches(product, entry):
                    continue
                if self._is_lookalike(product, entry):
                    continue
                results.append(product)
            self._polite_delay()

        return results

    def _brand_matches(self, raw: dict, entry: WatchlistEntry) -> bool:
        """Keyword search returns lookalikes ("Kapital *inspired* shirt",
        brand attributed to Gildan or "Other"), which would poison the comp
        set. Require Depop's own brand attribution to reference the
        watchlist brand."""
        return self._brand_text_matches(raw.get("brand_name"), entry)

    def _is_lookalike(self, raw: dict, entry: WatchlistEntry) -> bool:
        return self._text_is_lookalike(raw.get("description"), entry)

    def _search_keyword(self, keyword: str) -> list[dict]:
        page = self.context.new_page()
        api_pages: list[dict] = []

        def on_response(response) -> None:
            if PRODUCTS_API_FRAGMENT in response.url and response.ok:
                try:
                    api_pages.append(response.json())
                except Exception:  # noqa: BLE001 - non-JSON response, ignore
                    pass

        page.on("response", on_response)
        try:
            page.goto(f"{SEARCH_PAGE_URL}?q={quote(keyword)}", wait_until="domcontentloaded")
            page.wait_for_timeout(2000)

            products = self._extract_ssr_products(page)

            scrolls = 0
            while scrolls < MAX_SCROLLS:
                captured = sum(len(p.get("objects", [])) for p in api_pages)
                if len(products) + captured >= MAX_PRODUCTS_PER_KEYWORD:
                    break
                if api_pages and not api_pages[-1].get("page_info", {}).get("has_more", True):
                    break
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(2000)
                scrolls += 1

            for api_page in api_pages:
                products.extend(api_page.get("objects", []))
            return products[:MAX_PRODUCTS_PER_KEYWORD]
        finally:
            page.close()

    def _extract_ssr_products(self, page: Page) -> list[dict]:
        """The first 24 results are server-rendered, so they never hit the
        network as a JSON response. Next.js streams them into the page as
        RSC flight data (`self.__next_f`), which contains the same
        `"objects": [...]` array the pagination API returns."""
        flight = page.evaluate(
            "() => (self.__next_f || [])"
            ".map(c => Array.isArray(c) && typeof c[1] === 'string' ? c[1] : '')"
            ".join('')"
        )
        marker = '"objects":'
        start = flight.find(marker)
        if start == -1:
            return []
        array_start = flight.index("[", start + len(marker))
        try:
            return json.loads(self._slice_json_array(flight, array_start))
        except (ValueError, json.JSONDecodeError) as exc:
            print(f"[depop] could not parse SSR products: {exc}")
            return []

    @staticmethod
    def _slice_json_array(text: str, start: int) -> str:
        """Return the balanced JSON array starting at `start`, respecting
        string literals (product descriptions can contain brackets)."""
        depth = 0
        in_string = False
        escaped = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
        raise ValueError("unbalanced JSON array in flight data")

    def normalize(self, raw: dict, entry: WatchlistEntry) -> dict:
        pricing = raw.get("pricing") or {}
        price_key = pricing.get("final_price_key") or "current_price"
        price_block = pricing.get(price_key) or pricing.get("current_price") or {}
        # `price` is the item price alone; `total_price` adds buyer fees,
        # which would skew comps.
        amount = ((price_block.get("price_breakdown") or {}).get("price") or {}).get(
            "amount"
        ) or price_block.get("total_price")

        sizes = raw.get("sizes") or []
        preview_formats = (raw.get("preview") or {}).get("formats") or {}
        first_format = next(iter(preview_formats.values()), {})

        return {
            "marketplace": self.marketplace,
            "external_id": str(raw.get("id")),
            "url": f"https://www.depop.com/products/{raw.get('slug', '')}/",
            "title": (raw.get("description") or "")[:512],
            "brand": raw.get("brand_name") or entry.brand,
            "matched_watchlist_brand": entry.brand,
            "size": sizes[0].get("name") if sizes else None,
            "condition": (raw.get("attributes") or {}).get("condition"),
            "price": float(amount or 0),
            "currency": pricing.get("currency", "USD"),
            "sold": raw.get("status") not in (None, "STATUS_ONSALE"),
            "sold_at": None,  # Depop search results don't expose sold timestamp directly
            "image_url": first_format.get("url"),
            "raw_json": json.dumps(raw)[:5000],  # trimmed, useful for debugging normalization issues
        }
