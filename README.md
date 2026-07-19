# Resale Pricing Agent

An agentic tool that watches Grailed, Depop, and Buyee for items matching a
user-defined brand watchlist, builds a comp set from recently sold listings,
and uses a Claude tool-use agent to recommend list prices and flag
underpriced items.

## Why this exists

Static "average price" tools tell you a number. This project builds an agent
that *reasons*: it decides which comps are relevant, checks whether the
market has moved recently, and explains its recommendation instead of just
spitting out a figure.

## Architecture

```
Grailed / Depop / Buyee  →  Ingestion (scoped by watchlist)  →  Postgres
                                                                    │
                                                                    ▼
                                                        Comp-matching store
                                                        (embeddings + pgvector)
                                                                    │
                                                                    ▼
                                                        Pricing agent (Claude
                                                        tool-use)
                                                                    │
                                                                    ▼
                                                            Dashboard / alerts
```

## Project status

Work in progress — built incrementally as a portfolio project.

- [x] Repo scaffolding
- [x] Watchlist config schema
- [x] Depop scraper (first marketplace)
- [x] Grailed scraper
- [x] Buyee scraper (Yahoo! Auctions via proxy)
- [x] Listings viewer (`python scripts/serve_listings.py` → http://localhost:8765)
- [x] Comp-matching layer (multilingual sentence embeddings; brute-force
      cosine on SQLite at watchlist scale, pgvector is the drop-in when
      DATABASE_URL moves to Postgres)
- [x] Pricing agent (Claude tool-use — the agent searches comps, selects
      the relevant ones, and explains its recommendation)
- [x] Scheduler / alerts (recurring pipeline + underpriced-listing flags,
      surfaced as badges in the viewer)
- [x] Dashboard (`python scripts/serve_listings.py` → http://localhost:8765):
      KPI tiles, per-brand price stats, a top-deals feed, and the
      filterable/sortable listings grid — all served live from the DB

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium   # downloads the headless browser Playwright drives
cp .env.example .env   # fill in DATABASE_URL and ANTHROPIC_API_KEY
```

## Watchlist-driven scraping

Instead of scraping marketplaces broadly and filtering afterward, every
scraper reads from `config/watchlist.yaml` first and only searches for
brands/keywords a user has actually added. This keeps request volume low
(important for scraper etiquette) and keeps the comp-matching index scoped
to things the user cares about.

Edit `config/watchlist.yaml` to add brands, then run:

```bash
python scripts/run_scrape.py                 # all marketplaces
python scripts/run_scrape.py depop grailed   # or a subset
```

Browse what's been scraped with:

```bash
python scripts/serve_listings.py   # → http://localhost:8765
```

## Comp matching

Listings are embedded with a multilingual sentence-transformer
(Japanese Buyee titles and English Depop/Grailed titles for the same
garment land near each other), then comps are ranked by cosine
similarity:

```bash
python scripts/build_embeddings.py                  # embed new listings (run after scrapes)
python scripts/find_comps.py 42                     # comps for listing #42
python scripts/find_comps.py "rick owens ramones"   # comps for a description
```

Note: scrapers collect *active* listings, so comp stats reflect asking
prices, not sold prices — treat the lower quantiles as closer to market
truth than the mean.

## Pricing agent

A Claude tool-use agent (Opus 4.8) that prices a listing by searching
comps, deciding which are genuinely comparable (discarding lookalikes,
bundles, kids' sizes), pulling the price distribution over just its
chosen set, and recommending list / quick-sale prices with its reasoning.
Requires `ANTHROPIC_API_KEY` in `.env`.

```bash
python scripts/price_listing.py 42   # price listing #42
```

## Scheduler & underpriced alerts

One pipeline cycle = scrape → embed new listings → scan for underpriced
items. A listing is flagged when it's priced ≥40% below the median of its
top embedding-similarity comps (same watchlist brand, ≥4 comps, auction
bids excluded on both sides — a $5 current bid is neither a deal nor a
valid comp). Flags show up as badges in the viewer, with an
"Underpriced only" filter.

```bash
python scripts/run_pipeline.py                # one full cycle
python scripts/run_pipeline.py --skip-scrape  # re-scan existing data only
python scripts/scheduler.py                   # loop every SCRAPE_INTERVAL_HOURS (default 6)
```

## A note on scraping etiquette

Grailed, Depop, and Buyee don't offer public APIs for this kind of use.
This project is built for personal/portfolio use only:
- Requests go through a real headless browser (Playwright) with a warm-up
  visit to establish session cookies, since plain HTTP requests get 403'd
  by basic bot detection. See `src/scrapers/base.py`.
- This clears basic bot checks but not necessarily advanced ones
  (Cloudflare/PerimeterX-style fingerprinting). Deliberately working around
  those (stealth plugins, proxy rotation, CAPTCHA solving) is out of scope
  for this project by design — that's a much deeper ToS/legal gray area
  than a scoped, low-volume, personal-use scraper.
- Requests are rate-limited and scoped to a user-defined watchlist, not run
  at production volume or redistributed as a scraping-as-a-service tool.
