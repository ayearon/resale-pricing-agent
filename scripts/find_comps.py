"""Find comparable listings for a listing id or a free-text description.

Usage:
    python scripts/find_comps.py 42                     # comps for listing #42
    python scripts/find_comps.py "rick owens ramones low black leather"
    python scripts/find_comps.py 42 --all-brands        # don't restrict to same watchlist brand

Run scripts/build_embeddings.py first if embeddings are stale.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.comps.store import comp_stats, find_comps  # noqa: E402
from src.db.models import Listing  # noqa: E402
from src.db.session import SessionLocal, init_db  # noqa: E402


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    same_brand_only = "--all-brands" not in sys.argv
    if not args:
        print(__doc__)
        raise SystemExit(1)

    init_db()
    session = SessionLocal()
    try:
        if args[0].isdigit():
            query = session.get(Listing, int(args[0]))
            if query is None:
                print(f"No listing with id {args[0]}")
                raise SystemExit(1)
            print(f"Query listing: [{query.marketplace}] {query.title[:80]!r} — ${query.price:,.2f}\n")
        else:
            query = " ".join(args)
            print(f"Query text: {query!r}\n")

        comps = find_comps(session, query, same_watchlist_brand_only=same_brand_only)
        if not comps:
            print("No comps found — run scripts/build_embeddings.py first?")
            return

        for comp in comps:
            l = comp.listing
            size = f" ({l.size})" if l.size else ""
            print(f"  {comp.score:.3f}  ${l.price:>9,.2f}  [{l.marketplace:7}]{size} {l.title[:70]}")
            print(f"         {l.url}")

        stats = comp_stats(comps)
        print(
            f"\nAsking-price distribution of {stats['count']} comps: "
            f"min ${stats['min']:,.0f} · p25 ${stats['p25']:,.0f} · "
            f"median ${stats['median']:,.0f} · p75 ${stats['p75']:,.0f} · "
            f"max ${stats['max']:,.0f}"
        )
    finally:
        session.close()


if __name__ == "__main__":
    main()
