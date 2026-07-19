"""Embed every listing that doesn't have an embedding yet.

Run after a scrape. First run downloads the sentence-transformers model
(~500 MB) and takes a few minutes; after that it only embeds new rows.

Usage:
    python scripts/build_embeddings.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.comps.store import sync_embeddings  # noqa: E402
from src.db.session import SessionLocal, init_db  # noqa: E402


def main() -> None:
    init_db()
    session = SessionLocal()
    try:
        embedded = sync_embeddings(session)
        print(f"Embedded {embedded} new listing(s).")
    finally:
        session.close()


if __name__ == "__main__":
    main()
