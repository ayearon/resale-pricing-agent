"""Run the pricing agent on one listing.

Usage:
    python scripts/price_listing.py <listing_id>

Find listing ids in the viewer (http://localhost:8765) or via
scripts/find_comps.py. Requires ANTHROPIC_API_KEY in .env and embeddings
built (scripts/build_embeddings.py).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agent.pricing_agent import price_listing  # noqa: E402


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        print(__doc__)
        raise SystemExit(1)

    recommendation = price_listing(int(sys.argv[1]))
    print(recommendation)


if __name__ == "__main__":
    main()
