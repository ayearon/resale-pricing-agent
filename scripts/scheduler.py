"""Run the scrape → embed → alert pipeline on a recurring interval.

Usage:
    python scripts/scheduler.py            # every SCRAPE_INTERVAL_HOURS (default 6)

Runs one cycle immediately, then sleeps between cycles. A failed cycle is
logged and the schedule continues. Interval is deliberately conservative —
scraper etiquette (see README) matters more than freshness for a personal
comp database.

For unattended use, a system scheduler pointed at run_pipeline.py works
just as well (cron: `0 */6 * * * cd <repo> && python scripts/run_pipeline.py`).
"""

from __future__ import annotations

import datetime as dt
import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from run_pipeline import main as run_pipeline_once  # noqa: E402

INTERVAL_HOURS = float(os.environ.get("SCRAPE_INTERVAL_HOURS", 6))


def main() -> None:
    print(f"Scheduler: pipeline every {INTERVAL_HOURS:g}h (Ctrl-C to stop)")
    while True:
        started = dt.datetime.now()
        print(f"\n=== Pipeline cycle @ {started:%Y-%m-%d %H:%M:%S} ===")
        try:
            run_pipeline_once()
        except Exception:  # noqa: BLE001 - keep the schedule alive
            print("Cycle failed:")
            traceback.print_exc()

        next_run = started + dt.timedelta(hours=INTERVAL_HOURS)
        sleep_seconds = max((next_run - dt.datetime.now()).total_seconds(), 60)
        print(f"Next cycle @ {next_run:%Y-%m-%d %H:%M:%S}")
        time.sleep(sleep_seconds)


if __name__ == "__main__":
    main()
