"""Grailed scraper.

Grailed's search is Algolia-backed: the shop page's own client POSTs to
`<app-id>-dsn.algolia.net/1/indexes/*/queries` and renders the hits. Like
Depop, direct API calls are the fragile path (the Algolia key is minted
per-session via `/api/algolia/keys` behind Cloudflare), so this scraper
drives the real search page and captures the Algolia responses off the
wire — the same pattern as `DepopScraper`.

One page load per keyword yields ~40 hits from the default
listing-quality-ranked index, which is plenty for a comp set.

If this breaks, open grailed.com/shop in a browser and check the Network
tab for POSTs to `algolia.net` — `normalize()` expects the hit fields
(`id`, `title`, `designer_names`, `price`, `size`, `condition`,
`cover_photo`).

Scoped by config/watchlist.yaml: only brands with "grailed" in their
`marketplaces` list get searched.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Iterable
from urllib.parse import quote

from src.config import WatchlistEntry
from src.scrapers.base import BaseScraper

SEARCH_PAGE_URL = "https://www.grailed.com/shop"
ALGOLIA_URL_FRAGMENT = "algolia.net"

MAX_PRODUCTS_PER_KEYWORD = 48
# One Algolia round-trip usually lands within a few seconds of page load.
RESPONSE_WAIT_MS = 12_000
POLL_INTERVAL_MS = 500


class GrailedScraper(BaseScraper):
    marketplace = "grailed"
    home_url = "https://www.grailed.com/"

    def search_brand(self, entry: WatchlistEntry) -> Iterable[dict]:
        results: list[dict] = []
        seen_ids: set = set()
        for keyword in entry.keywords:
            try:
                hits = self._search_keyword(keyword)
            except Exception as exc:  # noqa: BLE001 - log and continue, don't kill the whole run
                print(f"[grailed] search failed for '{keyword}': {exc}")
                continue

            for hit in hits:
                hit_id = hit.get("id")
                if hit_id in seen_ids:
                    continue
                seen_ids.add(hit_id)
                if not self._brand_text_matches(hit.get("designer_names"), entry):
                    continue
                if self._text_is_lookalike(hit.get("title"), entry):
                    continue
                results.append(hit)
            self._polite_delay()

        return results

    def _search_keyword(self, keyword: str) -> list[dict]:
        page = self.context.new_page()
        hits: list[dict] = []

        def on_response(response) -> None:
            if ALGOLIA_URL_FRAGMENT not in response.url or "/queries" not in response.url:
                return
            try:
                payload = response.json()
            except Exception:  # noqa: BLE001 - non-JSON response, ignore
                return
            for result in payload.get("results", []):
                # Skip the autocomplete index; listing indexes are named
                # Listing_production / Listing_by_<sort>_production.
                if not (result.get("index") or "").startswith("Listing"):
                    continue
                hits.extend(result.get("hits", []))

        page.on("response", on_response)
        try:
            page.goto(f"{SEARCH_PAGE_URL}?query={quote(keyword)}", wait_until="domcontentloaded")
            waited = 0
            while not hits and waited < RESPONSE_WAIT_MS:
                page.wait_for_timeout(POLL_INTERVAL_MS)
                waited += POLL_INTERVAL_MS
            # Give a just-arrived batch a beat to finish parsing siblings.
            page.wait_for_timeout(1000)
            return hits[:MAX_PRODUCTS_PER_KEYWORD]
        finally:
            page.close()

    def normalize(self, raw: dict, entry: WatchlistEntry) -> dict:
        sold_at = None
        if raw.get("sold_at"):
            try:
                sold_at = dt.datetime.fromisoformat(str(raw["sold_at"]).replace("Z", "+00:00"))
            except ValueError:
                pass

        return {
            "marketplace": self.marketplace,
            "external_id": str(raw.get("id")),
            "url": f"https://www.grailed.com/listings/{raw.get('id')}",
            "title": (raw.get("title") or "")[:512],
            "brand": raw.get("designer_names") or entry.brand,
            "matched_watchlist_brand": entry.brand,
            "size": raw.get("size"),
            "condition": raw.get("condition"),
            # Grailed prices are USD-denominated; the hit's own `currency`
            # field is unpopulated.
            "price": float(raw.get("price") or 0),
            "currency": "USD",
            "sold": bool(raw.get("sold")),
            "sold_at": sold_at,
            "image_url": (raw.get("cover_photo") or {}).get("url"),
            "raw_json": json.dumps(raw)[:5000],  # trimmed, useful for debugging normalization issues
        }
