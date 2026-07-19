"""Run the Depop scraper for every watchlist entry that targets Depop,
and persist results to the database.

Usage:
    python scripts/run_depop_scrape.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db.session import SessionLocal, init_db, upsert_listing  # noqa: E402
from src.scrapers.depop import DepopScraper  # noqa: E402


def main() -> None:
    init_db()

    scraper = DepopScraper()
    try:
        listings = scraper.run()
    finally:
        scraper.close()

    if not listings:
        print("No listings scraped. Check config/watchlist.yaml has a 'depop' entry.")
        return

    session = SessionLocal()
    try:
        for listing_data in listings:
            upsert_listing(session, listing_data)
        session.commit()
        print(f"Upserted {len(listings)} listings from Depop.")
    finally:
        session.close()


if __name__ == "__main__":
    main()
