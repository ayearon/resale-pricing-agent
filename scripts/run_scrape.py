"""Run every marketplace scraper (or a subset) for the current watchlist
and persist results to the database.

Usage:
    python scripts/run_scrape.py                 # all marketplaces
    python scripts/run_scrape.py depop grailed   # just these
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db.session import SessionLocal, init_db, upsert_listing  # noqa: E402
from src.scrapers.buyee import BuyeeScraper  # noqa: E402
from src.scrapers.depop import DepopScraper  # noqa: E402
from src.scrapers.grailed import GrailedScraper  # noqa: E402

SCRAPERS = {
    "depop": DepopScraper,
    "grailed": GrailedScraper,
    "buyee": BuyeeScraper,
}


def main() -> None:
    requested = sys.argv[1:] or list(SCRAPERS)
    unknown = [m for m in requested if m not in SCRAPERS]
    if unknown:
        print(f"Unknown marketplace(s): {', '.join(unknown)}. Options: {', '.join(SCRAPERS)}")
        raise SystemExit(1)

    init_db()

    total = 0
    for marketplace in requested:
        scraper = SCRAPERS[marketplace]()
        try:
            listings = scraper.run()
        except Exception as exc:  # noqa: BLE001 - one broken marketplace shouldn't stop the rest
            print(f"[{marketplace}] scrape failed: {exc}")
            continue
        finally:
            scraper.close()

        session = SessionLocal()
        try:
            for listing_data in listings:
                upsert_listing(session, listing_data)
            session.commit()
            print(f"[{marketplace}] upserted {len(listings)} listings")
            total += len(listings)
        finally:
            session.close()

    print(f"Done — {total} listings across {len(requested)} marketplace(s).")


if __name__ == "__main__":
    main()
