from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from src.config import load_settings
from src.db.models import Base, Listing

settings = load_settings()
engine = create_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine)


def init_db() -> None:
    Base.metadata.create_all(engine)


def upsert_listing(session: Session, listing_data: dict) -> Listing:
    """Insert a listing, or update it in place if we've already scraped it
    (same marketplace + external_id). Keeps re-runs idempotent."""
    existing = (
        session.query(Listing)
        .filter_by(
            marketplace=listing_data["marketplace"],
            external_id=listing_data["external_id"],
        )
        .one_or_none()
    )
    if existing:
        for key, value in listing_data.items():
            setattr(existing, key, value)
        return existing

    listing = Listing(**listing_data)
    session.add(listing)
    return listing
