"""One full pipeline cycle: scrape → embed → scan for underpriced listings.

Usage:
    python scripts/run_pipeline.py                # full cycle
    python scripts/run_pipeline.py --skip-scrape  # re-scan existing data only

This is what the scheduler runs on an interval; it's also handy manually.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.comps.store import sync_embeddings  # noqa: E402
from src.comps.underpriced import scan_underpriced, sync_alerts  # noqa: E402
from src.db.session import SessionLocal, init_db, upsert_listing  # noqa: E402


def run_scrapes() -> int:
    from src.scrapers.buyee import BuyeeScraper
    from src.scrapers.depop import DepopScraper
    from src.scrapers.grailed import GrailedScraper

    total = 0
    for scraper_cls in (DepopScraper, GrailedScraper, BuyeeScraper):
        scraper = scraper_cls()
        try:
            listings = scraper.run()
        except Exception as exc:  # noqa: BLE001 - one broken marketplace shouldn't stop the cycle
            print(f"[{scraper_cls.marketplace}] scrape failed: {exc}")
            continue
        finally:
            scraper.close()

        session = SessionLocal()
        try:
            for listing_data in listings:
                upsert_listing(session, listing_data)
            session.commit()
            total += len(listings)
            print(f"[{scraper_cls.marketplace}] upserted {len(listings)} listings")
        finally:
            session.close()
    return total


def main() -> None:
    init_db()

    if "--skip-scrape" not in sys.argv:
        scraped = run_scrapes()
        print(f"Scrape done: {scraped} listings upserted.")

    session = SessionLocal()
    try:
        embedded = sync_embeddings(session)
        print(f"Embeddings: {embedded} new listing(s) embedded.")

        findings = scan_underpriced(session)
        active, removed = sync_alerts(session, findings)
        print(f"Underpriced scan: {active} active alert(s), {removed} cleared.")
        for f in findings:
            l = f.listing
            print(
                f"  -{f.discount_pct:.0%}  ${l.price:,.2f} vs median ${f.comp_median:,.2f} "
                f"({f.comp_count} comps)  [{l.marketplace}] {l.title[:60]!r}"
            )
            print(f"        {l.url}")
    finally:
        session.close()


if __name__ == "__main__":
    main()
