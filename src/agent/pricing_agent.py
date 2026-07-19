"""Pricing agent: a Claude tool-use loop that recommends a list price.

The point of this project is an agent that *reasons* about comps rather
than averaging them. So the agent gets two tools and the judgment calls
stay with the model:

- `search_comps` — embedding search over scraped listings. The agent can
  reformulate queries (e.g. search the model name, then the general
  category) and is expected to *select* which results are true comps.
- `get_price_stats` — price distribution over exactly the listing ids
  the agent chose, not over everything the search returned.

The final message is the recommendation, in prose, with an explanation —
that explanation is the product.
"""

from __future__ import annotations

import json

import anthropic
from anthropic import beta_tool

from src.comps.store import comp_stats, find_comps, Comp
from src.db.models import Listing
from src.db.session import SessionLocal

MODEL = "claude-opus-4-8"

SYSTEM_PROMPT = """\
You are a resale pricing analyst for secondhand fashion (Grailed, Depop,
Yahoo Auctions Japan via Buyee). Given a target listing, recommend what it
should be listed at.

Method:
1. Search for comps with `search_comps`. Reformulate and search again if the
   first results are weak — try the specific model/line name, then a broader
   category query. Cross-marketplace comps are valid and useful.
2. Judge relevance yourself: same garment/model > same category > same brand.
   Watch for lookalikes, kids' sizes, and bundles that would skew the set.
   Auction listings (buyee) are current bids and often sit below final sale
   value; factor that in rather than treating them as fixed asking prices.
3. Call `get_price_stats` on ONLY the listing ids you judged relevant.
4. Recommend: a list price, a quick-sale price, and an expected selling
   range. All prices in USD.

Important caveat baked into the data: every comp is an *asking* price from a
live listing, not a sold price. Asking prices skew high, so anchor toward
the lower-middle of the distribution unless the target item is exceptional
(rare, grail-tier, deadstock).

Explain your reasoning concisely: which comps you leaned on and why, which
you discarded and why, and how confident you are given the comp quality.
"""


def _comp_to_dict(comp: Comp) -> dict:
    listing = comp.listing
    return {
        "listing_id": listing.id,
        "similarity": round(comp.score, 3),
        "marketplace": listing.marketplace,
        "title": (listing.title or "")[:160],
        "brand": listing.brand,
        "price": listing.price,
        "currency": listing.currency,
        "size": listing.size,
        "condition": listing.condition,
        "sold": listing.sold,
        "url": listing.url,
    }


def price_listing(listing_id: int) -> str:
    """Run the pricing agent for one listing and return its recommendation."""
    session = SessionLocal()
    try:
        target = session.get(Listing, listing_id)
        if target is None:
            raise ValueError(f"No listing with id {listing_id}")

        @beta_tool
        def search_comps(query: str, top_k: int = 12, same_brand_only: bool = True) -> str:
            """Search the scraped-listings database for comparable items,
            ranked by embedding similarity to the query.

            Call this when you need candidate comps for the target item.
            Reformulate and call again if results look off-target.

            Args:
                query: Free-text description to match against listings,
                    e.g. "rick owens ramones black leather sneakers".
                top_k: How many candidates to return (default 12, max 25).
                same_brand_only: Restrict to the target's watchlist brand
                    (default true). Set false to widen if results are thin.
            """
            comps = find_comps(
                session,
                query,
                top_k=min(top_k, 25),
            )
            if same_brand_only:
                comps = [
                    c for c in comps
                    if c.listing.matched_watchlist_brand == target.matched_watchlist_brand
                ]
            comps = [c for c in comps if c.listing.id != target.id]
            if not comps:
                return json.dumps({"results": [], "note": "no matches — try a broader query"})
            return json.dumps({"results": [_comp_to_dict(c) for c in comps]})

        @beta_tool
        def get_price_stats(listing_ids: list[int]) -> str:
            """Price distribution (min/p25/median/p75/max/mean) over a chosen
            set of listings. Call this on ONLY the listing ids you judged to
            be genuine comps — the stats are only as good as your selection.

            Args:
                listing_ids: ids of the listings to include, from search_comps
                    results.
            """
            listings = session.query(Listing).filter(Listing.id.in_(listing_ids)).all()
            comps = [Comp(listing=l, score=1.0) for l in listings]
            stats = comp_stats(comps)
            return json.dumps({k: round(v, 2) if isinstance(v, float) else v for k, v in stats.items()})

        target_desc = {
            "title": target.title,
            "brand": target.brand,
            "marketplace": target.marketplace,
            "size": target.size,
            "condition": target.condition,
            "current_price": target.price,
            "currency": target.currency,
            "url": target.url,
        }

        client = anthropic.Anthropic()
        runner = client.beta.messages.tool_runner(
            model=MODEL,
            max_tokens=16000,
            thinking={"type": "adaptive"},
            system=SYSTEM_PROMPT,
            tools=[search_comps, get_price_stats],
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Price this listing:\n\n"
                        f"{json.dumps(target_desc, indent=2, ensure_ascii=False)}"
                    ),
                }
            ],
        )

        final_message = None
        for message in runner:
            final_message = message

        if final_message is None:
            raise RuntimeError("agent produced no response")
        return "\n".join(
            block.text for block in final_message.content if block.type == "text"
        )
    finally:
        session.close()
