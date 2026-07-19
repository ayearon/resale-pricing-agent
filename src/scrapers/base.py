from __future__ import annotations

import json
import random
import re
import time
from abc import ABC, abstractmethod
from typing import Iterable

from playwright.sync_api import Browser, BrowserContext, sync_playwright
from tenacity import retry, stop_after_attempt, wait_exponential

from src.config import Settings, WatchlistEntry, load_settings, watchlist_for_marketplace


class BaseScraper(ABC):
    """Shared scraping behavior for every marketplace.

    Subclasses implement `search_brand()` and `normalize()`. Everything else
    (watchlist scoping, rate limiting, retries, browser session handling)
    lives here so it's not duplicated per marketplace and can't be
    accidentally skipped.

    Uses Playwright (real headless Chromium) instead of raw HTTP requests.
    Plain requests get 403'd by these marketplaces' bot detection because
    they lack a genuine JS engine, TLS/HTTP2 fingerprint, and the cookies a
    real visit produces. A real browser context clears the basic checks;
    it won't clear everything (see README caveat on advanced bot detection).
    """

    marketplace: str  # set by subclass, e.g. "depop"
    home_url: str  # set by subclass, e.g. "https://www.depop.com/"

    def __init__(self, settings: Settings | None = None, headless: bool = True):
        self.settings = settings or load_settings()
        self._playwright = sync_playwright().start()
        self.browser: Browser = self._playwright.chromium.launch(headless=headless)
        self.context: BrowserContext = self.browser.new_context(
            user_agent=self._user_agent(),
            viewport={"width": 1366, "height": 900},
            locale="en-US",
        )
        self._warmed_up = False

    def _user_agent(self) -> str:
        # A realistic desktop Chrome UA. Playwright's default UA already
        # identifies itself as "HeadlessChrome" which some sites flag on
        # sight, so we override it with a normal Chrome UA string.
        return (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
        )

    def _warm_up(self) -> None:
        """Visit the marketplace's homepage once per session before hitting
        any API endpoint. This establishes cookies and session state the
        same way a real visitor's browser would, which the bare API
        request alone doesn't get."""
        if self._warmed_up:
            return
        page = self.context.new_page()
        page.goto(self.home_url, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)  # let any client-side bot-check JS finish
        page.close()
        self._warmed_up = True

    def _polite_delay(self) -> None:
        delay = random.uniform(self.settings.scrape_min_delay, self.settings.scrape_max_delay)
        time.sleep(delay)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=20))
    def _get_json(self, url: str, params: dict | None = None) -> dict:
        """Fetch a JSON API endpoint using the browser context's request
        client, so it carries the cookies/fingerprint from `_warm_up()`."""
        self._warm_up()
        response = self.context.request.get(url, params=params or {})
        if not response.ok:
            raise RuntimeError(f"{url} returned {response.status}: {response.text()[:300]}")
        return json.loads(response.text())

    def close(self) -> None:
        self.context.close()
        self.browser.close()
        self._playwright.stop()

    def __enter__(self) -> "BaseScraper":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def run(self) -> list[dict]:
        """Entry point: scrape every watchlist entry scoped to this
        marketplace, normalize results, return them ready for upsert."""
        entries = watchlist_for_marketplace(self.marketplace)
        if not entries:
            print(f"[{self.marketplace}] no watchlist entries target this marketplace, skipping")
            return []

        all_listings: list[dict] = []
        for entry in entries:
            print(f"[{self.marketplace}] searching for '{entry.brand}'")
            raw_results = self.search_brand(entry)
            normalized = [self.normalize(raw, entry) for raw in raw_results]
            normalized = [n for n in normalized if self._passes_filters(n, entry)]
            all_listings.extend(normalized)
            self._polite_delay()

        return all_listings

    def _passes_filters(self, listing: dict, entry: WatchlistEntry) -> bool:
        if entry.sizes and listing.get("size") is not None:
            # Case-insensitive: Grailed reports "m"/"l" where a watchlist
            # says "M"/"L". Listings with no size at all (Buyee search
            # cards don't expose one) pass through rather than being
            # silently dropped — better recall for the comp set.
            wanted = {s.lower() for s in entry.sizes}
            if listing["size"].lower() not in wanted:
                return False
        if entry.min_price is not None and listing["price"] < entry.min_price:
            return False
        if entry.max_price is not None and listing["price"] > entry.max_price:
            return False
        return True

    @staticmethod
    def _brand_text_matches(brand_text: str | None, entry: WatchlistEntry) -> bool:
        """Does a marketplace's brand/designer attribution (or, for
        marketplaces without one, the listing title) reference the
        watchlist brand? Substring match, not equality, because
        marketplace taxonomy names don't mirror ours (Depop's "A Bathing
        Ape (BAPE)" vs a watchlist entry of "Bape")."""
        text = (brand_text or "").strip().lower()
        if not text:
            return False
        candidates = [entry.brand, *entry.keywords]
        return any(c.lower() in text for c in candidates if c)

    @staticmethod
    def _text_is_lookalike(description: str | None, entry: WatchlistEntry) -> bool:
        """Sellers of lookalikes sometimes tag the real brand anyway, so
        attribution alone isn't enough. Catch listings that say so
        themselves — "Kapital inspired", "Rick Owens type", "hysteric
        glamour esque", "NOT REAL hysteric glamour", "balenciaga-like",
        "tagged as rick owens", or the Japanese "リックオウエンス風"
        (brand + 風, "style of") — by requiring the brand near the marker.
        Proximity matters: a legit listing whose SEO tag spam says
        "retro-inspired", or whose condition says "like new", shouldn't
        be dropped."""
        text = (description or "").lower().replace("’", "").replace("'", "")
        for candidate in {entry.brand, *entry.keywords}:
            c = re.escape(candidate.lower().replace("'", ""))
            pattern = (
                # "<brand> [up to 2 words] inspired/type/esque/style(d)/lookalike/replica"
                rf"{c}\W+(?:\w+\W+){{0,2}}(?:inspired|type|esque|styled?|look\s?a?likes?|replicas?|reps?\b)"
                rf"|inspired\W+(?:\w+\W+){{0,2}}{c}"
                # "<brand> like" but not the condition phrase "like new"
                rf"|{c}[\s\-]+like(?!\s+new)"
                # "not <brand>", "not real/authentic <brand>", "fake <brand>"
                rf"|(?:not|fake|faux)\s+(?:real\s+|authentic\s+|a\s+)?{c}"
                rf"|tagged\s+as\s+{c}"
                rf"|{c}\s*風"
            )
            if re.search(pattern, text):
                return True
        return False

    @abstractmethod
    def search_brand(self, entry: WatchlistEntry) -> Iterable[dict]:
        """Query the marketplace for a watchlist entry, return raw results."""
        ...

    @abstractmethod
    def normalize(self, raw: dict, entry: WatchlistEntry) -> dict:
        """Convert a raw marketplace result into the shared Listing schema."""
        ...
