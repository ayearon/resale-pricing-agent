"""Serve the resale dashboard at http://localhost:8765.

Renders whatever is currently in the database, so re-running the pipeline
and refreshing the page is enough — no rebuild step. Stdlib HTTP server
only; single self-contained page.

Sections:
  - KPI tiles (listings, brands, active deals, avg deal discount)
  - Market by brand: count, typical price, asking-price spread, # deals
  - Top deals: the underpriced listings the scanner flagged
  - Listings browser: filterable/sortable card grid

Usage:
    python scripts/serve_listings.py
"""

from __future__ import annotations

import html
import statistics
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db.models import Alert, Listing  # noqa: E402
from src.db.session import SessionLocal  # noqa: E402

PORT = 8765

CONDITION_LABELS = {
    "brand_new": "New",
    "used_like_new": "Like new",
    "used_excellent": "Excellent",
    "used_good": "Good",
    "used_fair": "Fair",
}

PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Resale Pricing Agent — Dashboard</title>
<style>
  :root {{
    --bg: #f6f5f3;
    --card: #ffffff;
    --text: #1a1a1a;
    --muted: #6b6b6b;
    --line: #e4e2de;
    --accent: #b5442c;
    --bar: #c9b8a8;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #17181a;
      --card: #202225;
      --text: #ececec;
      --muted: #9a9a9a;
      --line: #33353a;
      --accent: #e07a5f;
      --bar: #4a4238;
    }}
  }}
  :root[data-theme="light"] {{
    --bg: #f6f5f3; --card: #ffffff; --text: #1a1a1a; --muted: #6b6b6b;
    --line: #e4e2de; --accent: #b5442c; --bar: #c9b8a8;
  }}
  :root[data-theme="dark"] {{
    --bg: #17181a; --card: #202225; --text: #ececec; --muted: #9a9a9a;
    --line: #33353a; --accent: #e07a5f; --bar: #4a4238;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font: 15px/1.45 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif;
  }}
  .wrap {{ max-width: 1180px; margin: 0 auto; padding: 0 24px; }}
  header {{ padding: 30px 0 6px; }}
  h1 {{ margin: 0 0 4px; font-size: 24px; }}
  .sub {{ color: var(--muted); font-size: 14px; }}
  h2 {{ font-size: 13px; text-transform: uppercase; letter-spacing: .06em;
       color: var(--muted); margin: 34px 0 12px; font-weight: 600; }}

  /* KPI tiles */
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
          gap: 14px; margin-top: 18px; }}
  .kpi {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px;
         padding: 16px 18px; }}
  .kpi .n {{ font-size: 28px; font-weight: 700; letter-spacing: -.01em; }}
  .kpi .l {{ font-size: 13px; color: var(--muted); margin-top: 2px; }}
  .kpi .n.hot {{ color: var(--accent); }}

  /* two-column layout */
  .cols {{ display: grid; grid-template-columns: 1.1fr 1fr; gap: 22px; align-items: start; }}
  @media (max-width: 820px) {{ .cols {{ grid-template-columns: 1fr; }} }}
  .panel {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px;
           padding: 6px 4px; overflow: hidden; }}

  /* brand table */
  table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
  th, td {{ text-align: left; padding: 9px 14px; }}
  th {{ font-size: 12px; color: var(--muted); font-weight: 600; text-transform: uppercase;
       letter-spacing: .04em; }}
  tbody tr {{ border-top: 1px solid var(--line); }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
  .bwrap {{ display: flex; align-items: center; gap: 10px; }}
  .btrack {{ flex: 1; height: 7px; background: var(--bar); border-radius: 4px; opacity: .5; }}
  .bfill {{ height: 7px; background: var(--accent); border-radius: 4px; }}
  .brandname {{ font-weight: 600; }}
  .spread {{ color: var(--muted); font-size: 13px; }}
  .dealpill {{ display: inline-block; min-width: 20px; text-align: center; background: var(--accent);
             color: #fff; font-size: 12px; font-weight: 700; padding: 1px 7px; border-radius: 20px; }}
  .dealpill.zero {{ background: transparent; color: var(--muted); font-weight: 400; }}

  /* deals feed */
  .deals {{ display: flex; flex-direction: column; }}
  .deal-row {{ display: flex; gap: 12px; align-items: center; padding: 9px 14px;
              text-decoration: none; color: inherit; border-top: 1px solid var(--line); }}
  .deal-row:first-child {{ border-top: none; }}
  .deal-row:hover {{ background: color-mix(in srgb, var(--accent) 8%, transparent); }}
  .deal-row img {{ width: 46px; height: 46px; border-radius: 8px; object-fit: cover;
                  background: var(--line); flex: none; }}
  .deal-info {{ min-width: 0; flex: 1; }}
  .deal-title {{ font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .deal-meta {{ font-size: 12px; color: var(--muted); }}
  .deal-disc {{ font-weight: 700; color: var(--accent); font-variant-numeric: tabular-nums;
               white-space: nowrap; }}

  /* controls + grid */
  .controls {{ display: flex; gap: 10px; flex-wrap: wrap; margin: 12px 0 6px; align-items: center; }}
  .controls select, .controls input {{ background: var(--card); color: var(--text);
    border: 1px solid var(--line); border-radius: 8px; padding: 7px 10px; font-size: 14px; }}
  .controls input {{ flex: 1; min-width: 180px; max-width: 340px; }}
  .controls label {{ display: flex; gap: 6px; align-items: center; font-size: 14px;
    color: var(--muted); cursor: pointer; }}
  #count {{ color: var(--muted); font-size: 13px; margin-left: auto; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
          gap: 16px; padding: 14px 0 56px; }}
  .card {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px;
          overflow: hidden; display: flex; flex-direction: column; text-decoration: none;
          color: inherit; transition: transform .12s ease, box-shadow .12s ease; }}
  .card:hover {{ transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0,0,0,.12); }}
  .thumbwrap {{ aspect-ratio: 1; background: var(--line); position: relative; }}
  .thumbwrap img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
  .deal {{ position: absolute; top: 8px; left: 8px; background: var(--accent); color: #fff;
          font-size: 12px; font-weight: 700; padding: 2px 8px; border-radius: 6px; }}
  .meta {{ padding: 10px 12px 12px; display: flex; flex-direction: column; gap: 4px; }}
  .row1 {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }}
  .price {{ font-weight: 700; font-size: 16px; }}
  .size {{ color: var(--muted); font-size: 12px; border: 1px solid var(--line);
          border-radius: 6px; padding: 1px 6px; white-space: nowrap; }}
  .title {{ font-size: 13px; color: var(--text); display: -webkit-box; -webkit-line-clamp: 2;
           -webkit-box-orient: vertical; overflow: hidden; min-height: 2.6em; }}
  .row2 {{ display: flex; gap: 6px; align-items: center; font-size: 12px; color: var(--muted); }}
  .brand {{ color: var(--accent); font-weight: 600; }}
  .mp {{ margin-left: auto; text-transform: capitalize; }}
  .empty {{ padding: 40px; text-align: center; color: var(--muted); }}
</style>
</head>
<body>
<div class="wrap">
<header>
  <h1>Resale Pricing Dashboard</h1>
  <div class="sub">{total} listings across {n_marketplaces} marketplaces &middot; served live from {db_label} &middot; prices are <em>asking</em> prices</div>
</header>

<div class="kpis">
  <div class="kpi"><div class="n">{total}</div><div class="l">Listings tracked</div></div>
  <div class="kpi"><div class="n">{n_brands}</div><div class="l">Brands on watchlist</div></div>
  <div class="kpi"><div class="n hot">{n_deals}</div><div class="l">Underpriced deals</div></div>
  <div class="kpi"><div class="n hot">{avg_disc}</div><div class="l">Avg deal discount</div></div>
  <div class="kpi"><div class="n">{coverage}</div><div class="l">Comp-indexed</div></div>
</div>

<div class="cols">
  <div>
    <h2>Market by brand</h2>
    <div class="panel">
      <table>
        <thead><tr><th>Brand</th><th class="num">Items</th><th>Typical price (median)</th><th class="num">Deals</th></tr></thead>
        <tbody>
        {brand_rows}
        </tbody>
      </table>
    </div>
  </div>
  <div>
    <h2>Top deals &middot; priced below comps</h2>
    <div class="panel deals">
      {deal_rows}
    </div>
  </div>
</div>

<h2>All listings</h2>
<div class="controls">
  <select id="brand" onchange="applyFilters()">
    <option value="">All brands</option>
    {brand_options}
  </select>
  <select id="marketplace" onchange="applyFilters()">
    <option value="">All marketplaces</option>
    {marketplace_options}
  </select>
  <select id="sort" onchange="applyFilters()">
    <option value="newest">Newest scraped</option>
    <option value="price-asc">Price: low to high</option>
    <option value="price-desc">Price: high to low</option>
    <option value="discount">Biggest discount</option>
  </select>
  <input id="search" type="search" placeholder="Search titles…" oninput="applyFilters()">
  <label><input type="checkbox" id="deals" onchange="applyFilters()">Underpriced only</label>
  <span id="count"></span>
</div>
<div class="grid" id="grid">
{cards}
</div>
</div>
<script>
function applyFilters() {{
  const brand = document.getElementById('brand').value;
  const marketplace = document.getElementById('marketplace').value;
  const q = document.getElementById('search').value.toLowerCase();
  const dealsOnly = document.getElementById('deals').checked;
  const sort = document.getElementById('sort').value;
  const grid = document.getElementById('grid');
  const cards = Array.from(grid.children);
  let shown = 0;
  for (const c of cards) {{
    const ok = (!brand || c.dataset.brand === brand) &&
               (!marketplace || c.dataset.marketplace === marketplace) &&
               (!dealsOnly || c.dataset.deal) &&
               (!q || c.dataset.title.includes(q));
    c.style.display = ok ? '' : 'none';
    if (ok) shown++;
  }}
  cards.sort((a, b) => {{
    if (sort === 'price-asc') return a.dataset.price - b.dataset.price;
    if (sort === 'price-desc') return b.dataset.price - a.dataset.price;
    if (sort === 'discount') return (b.dataset.discount || 0) - (a.dataset.discount || 0);
    return b.dataset.order - a.dataset.order;
  }});
  for (const c of cards) grid.appendChild(c);
  document.getElementById('count').textContent = shown + ' shown';
}}
applyFilters();
</script>
</body>
</html>"""

CARD_TEMPLATE = """<a class="card" href="{url}" target="_blank" rel="noreferrer"
   data-brand="{brand_attr}" data-marketplace="{marketplace}" data-title="{title_attr}" data-price="{price}" data-order="{order}" data-discount="{discount}"{deal_attr}>
  <div class="thumbwrap"><img src="{image_url}" loading="lazy" alt="">{deal_badge}</div>
  <div class="meta">
    <div class="row1"><span class="price">{price_label}</span>{size_html}</div>
    <div class="title">{title}</div>
    <div class="row2"><span class="brand">{brand}</span><span>{condition}</span><span class="mp">{marketplace}</span></div>
  </div>
</a>"""

BRAND_ROW_TEMPLATE = """<tr>
  <td class="brandname">{brand}</td>
  <td class="num">{count}</td>
  <td>
    <div class="bwrap">
      <span class="num" style="min-width:56px">${median:,.0f}</span>
      <span class="btrack"><span class="bfill" style="width:{bar_pct:.0f}%"></span></span>
    </div>
    <div class="spread">p25–p75 ${p25:,.0f}–${p75:,.0f}</div>
  </td>
  <td class="num"><span class="dealpill{zero}">{deals}</span></td>
</tr>"""

DEAL_ROW_TEMPLATE = """<a class="deal-row" href="{url}" target="_blank" rel="noreferrer">
  <img src="{image_url}" loading="lazy" alt="">
  <div class="deal-info">
    <div class="deal-title">{title}</div>
    <div class="deal-meta">{brand} · {marketplace} · ${price:,.0f} vs comp median ${median:,.0f}</div>
  </div>
  <div class="deal-disc">−{discount:.0%}</div>
</a>"""


def _title_line(listing: Listing) -> str:
    return (listing.title or "").split("\n")[0].strip() or "(no title)"


def _quantiles(prices: list[float]) -> tuple[float, float, float]:
    """Return (p25, median, p75), degrading gracefully for tiny samples."""
    median = statistics.median(prices)
    if len(prices) < 4:
        return min(prices), median, max(prices)
    p25, _, p75 = statistics.quantiles(prices, n=4, method="inclusive")
    return p25, median, p75


def render_page() -> str:
    session = SessionLocal()
    try:
        listings = session.query(Listing).order_by(
            Listing.scraped_at.desc(), Listing.id.desc()
        ).all()
        alerts = {a.listing_id: a for a in session.query(Alert)}

        from src.db.models import ListingEmbedding

        n_embedded = session.query(ListingEmbedding).count()

        # ---- per-brand aggregates -------------------------------------
        by_brand: dict[str, list[Listing]] = {}
        for l in listings:
            if l.matched_watchlist_brand:
                by_brand.setdefault(l.matched_watchlist_brand, []).append(l)

        brand_stats = []
        for brand, items in by_brand.items():
            prices = [i.price for i in items if i.price and i.price > 0]
            if not prices:
                continue
            p25, median, p75 = _quantiles(prices)
            n_brand_deals = sum(1 for i in items if i.id in alerts)
            brand_stats.append(
                {"brand": brand, "count": len(items), "p25": p25,
                 "median": median, "p75": p75, "deals": n_brand_deals}
            )
        brand_stats.sort(key=lambda s: s["median"], reverse=True)
        max_median = max((s["median"] for s in brand_stats), default=1) or 1

        brand_rows = "\n".join(
            BRAND_ROW_TEMPLATE.format(
                brand=html.escape(s["brand"]),
                count=s["count"],
                median=s["median"],
                p25=s["p25"],
                p75=s["p75"],
                bar_pct=100 * s["median"] / max_median,
                deals=s["deals"],
                zero="" if s["deals"] else " zero",
            )
            for s in brand_stats
        ) or '<tr><td class="empty" colspan="4">No listings yet.</td></tr>'

        # ---- top deals feed -------------------------------------------
        deal_items = [(alerts[l.id], l) for l in listings if l.id in alerts]
        deal_items.sort(key=lambda pair: pair[0].discount_pct, reverse=True)
        deal_rows = "\n".join(
            DEAL_ROW_TEMPLATE.format(
                url=html.escape(l.url or "#"),
                image_url=html.escape(l.image_url or ""),
                title=html.escape(_title_line(l)),
                brand=html.escape(l.brand or l.matched_watchlist_brand or ""),
                marketplace=html.escape((l.marketplace or "").capitalize()),
                price=l.price,
                median=a.comp_median,
                discount=a.discount_pct,
            )
            for a, l in deal_items[:12]
        ) or '<div class="empty">No underpriced listings flagged.</div>'

        avg_disc = (
            f"{statistics.mean(a.discount_pct for a in alerts.values()):.0%}"
            if alerts else "—"
        )
        coverage = f"{100 * n_embedded / len(listings):.0f}%" if listings else "—"

        # ---- listing cards --------------------------------------------
        cards = []
        for order, listing in enumerate(reversed(listings)):
            size_html = (
                f'<span class="size">{html.escape(listing.size)}</span>' if listing.size else ""
            )
            alert = alerts.get(listing.id)
            deal_attr = ' data-deal="1"' if alert else ""
            deal_badge = (
                f'<span class="deal" title="${listing.price:,.0f} vs comp median '
                f'${alert.comp_median:,.0f} ({alert.comp_count} comps)">'
                f"−{alert.discount_pct:.0%} vs comps</span>"
                if alert
                else ""
            )
            cards.append(
                CARD_TEMPLATE.format(
                    url=html.escape(listing.url or "#"),
                    brand_attr=html.escape(listing.matched_watchlist_brand or ""),
                    title_attr=html.escape((listing.title or "").lower()[:300]),
                    price=listing.price,
                    order=order,
                    discount=f"{alert.discount_pct:.4f}" if alert else "0",
                    image_url=html.escape(listing.image_url or ""),
                    price_label=f"${listing.price:,.2f} {listing.currency}",
                    size_html=size_html,
                    title=html.escape(_title_line(listing)),
                    brand=html.escape(listing.brand or ""),
                    condition=CONDITION_LABELS.get(listing.condition or "", listing.condition or ""),
                    marketplace=html.escape(listing.marketplace or ""),
                    deal_attr=deal_attr,
                    deal_badge=deal_badge,
                )
            )

        brands = sorted(by_brand)
        brand_options = "\n    ".join(
            f'<option value="{html.escape(b)}">{html.escape(b)}</option>' for b in brands
        )
        marketplaces = sorted({l.marketplace for l in listings if l.marketplace})
        marketplace_options = "\n    ".join(
            f'<option value="{html.escape(m)}">{html.escape(m).capitalize()}</option>'
            for m in marketplaces
        )

        from src.db.session import settings

        return PAGE_TEMPLATE.format(
            total=len(listings),
            n_brands=len(brands),
            n_marketplaces=len(marketplaces),
            n_deals=len(alerts),
            avg_disc=avg_disc,
            coverage=coverage,
            db_label=html.escape(settings.database_url.split("://")[0]),
            brand_rows=brand_rows,
            deal_rows=deal_rows,
            brand_options=brand_options,
            marketplace_options=marketplace_options,
            cards="\n".join(cards) if cards else '<div class="empty">No listings yet — run a scraper first.</div>',
        )
    finally:
        session.close()


class ListingsHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        if self.path not in ("/", "/index.html"):
            self.send_error(404)
            return
        body = render_page().encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:  # keep stdout quiet
        pass


def main() -> None:
    server = HTTPServer(("127.0.0.1", PORT), ListingsHandler)
    print(f"Serving dashboard at http://localhost:{PORT} (Ctrl-C to stop)")
    server.serve_forever()


if __name__ == "__main__":
    main()
