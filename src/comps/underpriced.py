"""Underpriced-listing detection.

For every eligible listing, build a comp set from the most similar
same-brand listings (using the stored embeddings — one matrix multiply
for the whole database, no re-embedding) and flag listings priced well
below their comp median.

Auction listings (Buyee Yahoo! Auctions, URL contains "/auction/") are
excluded on BOTH sides: a current bid of $0.27 is not an underpriced find
(bids rise), and it would also drag comp medians down if counted as an
asking price. Buyee fixed-price listings (PayPay flea market) stay in.

Thresholds are deliberately conservative — these are asking-price comps,
which already skew high, so a listing at 60% of the comp median is a
meaningful signal.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

import numpy as np
from sqlalchemy.orm import Session

from src.comps.store import _load_matrix
from src.db.models import Alert, Listing

MIN_SCORE = 0.55  # comp must be at least this similar
TOP_K = 8  # comps per listing
MIN_COMPS = 4  # don't flag on thinner evidence than this
DISCOUNT_THRESHOLD = 0.40  # flag when priced >= 40% below comp median
MIN_PRICE = 15.0  # ignore junk / "DM for price" placeholder listings


def _is_auction(listing: Listing) -> bool:
    return "/auction/" in (listing.url or "")


@dataclass
class UnderpricedFinding:
    listing: Listing
    comp_median: float
    comp_count: int
    discount_pct: float


def scan_underpriced(session: Session) -> list[UnderpricedFinding]:
    ids, matrix = _load_matrix(session)
    if not ids:
        return []

    listings = {l.id: l for l in session.query(Listing).filter(Listing.id.in_(ids))}
    similarities = matrix @ matrix.T

    findings: list[UnderpricedFinding] = []
    for row, listing_id in enumerate(ids):
        listing = listings.get(listing_id)
        if listing is None or listing.sold:
            continue
        if listing.price < MIN_PRICE or _is_auction(listing):
            continue

        comp_prices = _comp_prices(listing, row, ids, listings, similarities[row])
        if len(comp_prices) < MIN_COMPS:
            continue

        median = statistics.median(comp_prices)
        if median <= 0:
            continue
        discount = 1 - (listing.price / median)
        if discount >= DISCOUNT_THRESHOLD:
            findings.append(
                UnderpricedFinding(
                    listing=listing,
                    comp_median=median,
                    comp_count=len(comp_prices),
                    discount_pct=discount,
                )
            )

    findings.sort(key=lambda f: f.discount_pct, reverse=True)
    return findings


def _comp_prices(
    target: Listing,
    target_row: int,
    ids: list[int],
    listings: dict[int, Listing],
    scores: np.ndarray,
) -> list[float]:
    candidates = []
    for row, listing_id in enumerate(ids):
        if row == target_row or scores[row] < MIN_SCORE:
            continue
        comp = listings.get(listing_id)
        if (
            comp is None
            or comp.matched_watchlist_brand != target.matched_watchlist_brand
            or comp.price < MIN_PRICE
            or _is_auction(comp)
        ):
            continue
        candidates.append((float(scores[row]), comp.price))

    candidates.sort(reverse=True)
    return [price for _, price in candidates[:TOP_K]]


def sync_alerts(session: Session, findings: list[UnderpricedFinding]) -> tuple[int, int]:
    """Upsert an Alert per finding and remove alerts that no longer
    qualify, so the table always mirrors the latest scan. Returns
    (active, removed)."""
    existing = {a.listing_id: a for a in session.query(Alert)}
    current_ids = set()

    for finding in findings:
        current_ids.add(finding.listing.id)
        alert = existing.get(finding.listing.id)
        if alert is None:
            alert = Alert(listing_id=finding.listing.id)
            session.add(alert)
        alert.comp_median = finding.comp_median
        alert.comp_count = finding.comp_count
        alert.discount_pct = finding.discount_pct

    removed = 0
    for listing_id, alert in existing.items():
        if listing_id not in current_ids:
            session.delete(alert)
            removed += 1

    session.commit()
    return len(current_ids), removed
