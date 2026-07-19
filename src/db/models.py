from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Listing(Base):
    """Normalized listing, regardless of source marketplace.

    `external_id` + `marketplace` together uniquely identify a listing so
    re-scraping doesn't create duplicates.
    """

    __tablename__ = "listings"
    __table_args__ = (
        UniqueConstraint("marketplace", "external_id", name="uq_marketplace_external_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(32))  # depop | grailed | buyee
    external_id: Mapped[str] = mapped_column(String(128))
    url: Mapped[str] = mapped_column(String(1024))

    title: Mapped[str] = mapped_column(String(512))
    brand: Mapped[str] = mapped_column(String(128), index=True)
    matched_watchlist_brand: Mapped[str] = mapped_column(String(128), index=True)
    size: Mapped[str | None] = mapped_column(String(32), nullable=True)
    condition: Mapped[str | None] = mapped_column(String(64), nullable=True)

    price: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="USD")

    sold: Mapped[bool] = mapped_column(Boolean, default=False)
    sold_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    image_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    raw_json: Mapped[str | None] = mapped_column(String, nullable=True)  # original payload, for debugging

    scraped_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)

    def __repr__(self) -> str:
        return f"<Listing {self.marketplace}:{self.external_id} '{self.title[:40]}' ${self.price}>"


class Alert(Base):
    """A listing flagged as underpriced relative to its comp set.

    One row per flagged listing (re-scans update in place); rows are
    removed when the listing no longer qualifies, so the table always
    reflects the latest scan.
    """

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("listings.id", ondelete="CASCADE"), unique=True, index=True
    )
    comp_median: Mapped[float] = mapped_column(Float)
    comp_count: Mapped[int] = mapped_column(Integer)
    # 0.45 == priced 45% below the comp median
    discount_pct: Mapped[float] = mapped_column(Float)

    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=dt.datetime.utcnow, onupdate=dt.datetime.utcnow
    )


class ListingEmbedding(Base):
    """Sentence embedding of a listing, for comp matching.

    Stored as raw float32 bytes and compared with brute-force cosine in
    numpy — instant at personal-watchlist scale (hundreds of rows) and
    works on SQLite. If DATABASE_URL ever moves to Postgres, this is the
    table pgvector would replace.

    `model` is recorded so a model swap invalidates stale vectors instead
    of silently mixing incompatible embedding spaces.
    """

    __tablename__ = "listing_embeddings"

    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("listings.id", ondelete="CASCADE"), unique=True, index=True
    )
    model: Mapped[str] = mapped_column(String(128))
    dim: Mapped[int] = mapped_column(Integer)
    vector: Mapped[bytes] = mapped_column(LargeBinary)

    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
