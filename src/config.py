from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parent.parent
WATCHLIST_PATH = REPO_ROOT / "config" / "watchlist.yaml"


class WatchlistEntry(BaseModel):
    brand: str
    keywords: list[str]
    marketplaces: list[str]
    sizes: list[str] = []
    min_price: Optional[float] = None
    max_price: Optional[float] = None

    def matches_marketplace(self, marketplace: str) -> bool:
        return marketplace in self.marketplaces


class Settings(BaseModel):
    database_url: str
    scrape_min_delay: float
    scrape_max_delay: float


def load_settings() -> Settings:
    return Settings(
        database_url=os.environ.get("DATABASE_URL", "sqlite:///./resale_agent.db"),
        scrape_min_delay=float(os.environ.get("SCRAPE_MIN_DELAY_SECONDS", 2)),
        scrape_max_delay=float(os.environ.get("SCRAPE_MAX_DELAY_SECONDS", 5)),
    )


def load_watchlist() -> list[WatchlistEntry]:
    with open(WATCHLIST_PATH) as f:
        raw = yaml.safe_load(f)
    return [WatchlistEntry(**entry) for entry in raw.get("watchlist", [])]


def watchlist_for_marketplace(marketplace: str) -> list[WatchlistEntry]:
    """Every scraper calls this instead of reading the YAML directly, so the
    scoping logic lives in one place."""
    return [e for e in load_watchlist() if e.matches_marketplace(marketplace)]
