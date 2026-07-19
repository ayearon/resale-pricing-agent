"""Embedding persistence and comp search.

`sync_embeddings()` keeps the listing_embeddings table in step with the
listings table (embeds new listings, drops orphans, re-embeds everything
on a model change). `find_comps()` is the query side: given a listing or
free text, return the most similar listings with cosine scores.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

import numpy as np
from sqlalchemy.orm import Session

from src.comps.embeddings import MODEL_NAME, embed_texts, embedding_text
from src.db.models import Listing, ListingEmbedding

EMBED_BATCH_SIZE = 64


def sync_embeddings(session: Session) -> int:
    """Embed every listing that doesn't have a current-model embedding.
    Also removes embeddings whose listing is gone (scrape cleanups) or
    that were produced by a different model. Returns how many listings
    were (re-)embedded."""
    stale = (
        session.query(ListingEmbedding)
        .outerjoin(Listing, ListingEmbedding.listing_id == Listing.id)
        .filter((Listing.id.is_(None)) | (ListingEmbedding.model != MODEL_NAME))
        .all()
    )
    for row in stale:
        session.delete(row)
    session.flush()

    embedded_ids = {row.listing_id for row in session.query(ListingEmbedding.listing_id)}
    todo = [l for l in session.query(Listing) if l.id not in embedded_ids]

    for start in range(0, len(todo), EMBED_BATCH_SIZE):
        batch = todo[start : start + EMBED_BATCH_SIZE]
        vectors = embed_texts([embedding_text(l) for l in batch])
        for listing, vector in zip(batch, vectors):
            session.add(
                ListingEmbedding(
                    listing_id=listing.id,
                    model=MODEL_NAME,
                    dim=int(vector.shape[0]),
                    vector=vector.tobytes(),
                )
            )
    session.commit()
    return len(todo)


def _load_matrix(session: Session) -> tuple[list[int], np.ndarray]:
    """All current-model embeddings as (listing_ids, matrix). Brute-force
    is the right call at personal-watchlist scale; see ListingEmbedding."""
    rows = (
        session.query(ListingEmbedding)
        .filter(ListingEmbedding.model == MODEL_NAME)
        .order_by(ListingEmbedding.listing_id)
        .all()
    )
    if not rows:
        return [], np.empty((0, 0), dtype=np.float32)
    matrix = np.stack([np.frombuffer(r.vector, dtype=np.float32) for r in rows])
    return [r.listing_id for r in rows], matrix


@dataclass
class Comp:
    listing: Listing
    score: float  # cosine similarity to the query, 0..1


def find_comps(
    session: Session,
    query: Listing | str,
    top_k: int = 12,
    min_score: float = 0.0,
    same_watchlist_brand_only: bool = True,
) -> list[Comp]:
    """Most similar listings to `query` (a Listing or free text).

    When the query is a Listing, the listing itself is excluded and — by
    default — candidates are limited to the same watchlist brand, so a
    black leather jacket doesn't pull comps from another designer just
    because the embedding thinks they look alike.
    """
    ids, matrix = _load_matrix(session)
    if not ids:
        return []

    if isinstance(query, Listing):
        query_vector = embed_texts([embedding_text(query)])[0]
    else:
        query_vector = embed_texts([query])[0]

    scores = matrix @ query_vector

    listings = {
        l.id: l for l in session.query(Listing).filter(Listing.id.in_(ids))
    }
    comps: list[Comp] = []
    for listing_id, score in zip(ids, scores):
        listing = listings.get(listing_id)
        if listing is None:
            continue
        if isinstance(query, Listing):
            if listing.id == query.id:
                continue
            if (
                same_watchlist_brand_only
                and listing.matched_watchlist_brand != query.matched_watchlist_brand
            ):
                continue
        if score < min_score:
            continue
        comps.append(Comp(listing=listing, score=float(score)))

    comps.sort(key=lambda c: c.score, reverse=True)
    return comps[:top_k]


def comp_stats(comps: list[Comp]) -> dict:
    """Price distribution of a comp set. Asking prices, not sold prices —
    see the README caveat — so treat the low quantile as closer to market
    truth than the mean."""
    prices = sorted(c.listing.price for c in comps if c.listing.price > 0)
    if not prices:
        return {"count": 0}
    return {
        "count": len(prices),
        "min": prices[0],
        "p25": statistics.quantiles(prices, n=4)[0] if len(prices) >= 2 else prices[0],
        "median": statistics.median(prices),
        "p75": statistics.quantiles(prices, n=4)[2] if len(prices) >= 2 else prices[-1],
        "max": prices[-1],
        "mean": statistics.fmean(prices),
    }
