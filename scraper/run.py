"""Scrape one day of Rutgers dining menus -> data/menus/YYYY-MM-DD.json (+ SQLite upsert).

    python -m scraper.run                         # today (America/New_York), all locations
    python -m scraper.run --date 2026-12-03 --locations 04 --meals lunch
    python -m scraper.run --offline               # parse tests/fixtures/ instead of the network

Exit codes: 0 ok; 1 a location returned 0 items for the whole day (site down, closed, or
changed: fail loudly), or the site structure is no longer recognised; 2 bad arguments.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from scraper.config import ROOT, load_config, meal_key, user_agent
from scraper.models import DayMenu, Item, LocationMenu, Meal, MenuItem, Nutrition
from scraper.navigator import LiveSource, OfflineSource, PoliteHTTP
from scraper.parsers import (
    StructureError, active_meal, build_item, is_no_data, parse_label, parse_meal_tabs, parse_menu, parse_report,
)
from scraper.storage import LabelStore, upsert_sqlite, write_day

log = logging.getLogger("scraper")
FIXTURE_DATE = dt.date(2026, 12, 2)  # tests/fixtures/manifest.json menu_date


def scrape_day(source, date: dt.date, cfg: dict, labels: LabelStore, *,  # noqa: ANN001 (LiveSource | OfflineSource)
               locations: list[str] | None = None, meals: list[str] | None = None,
               max_new_labels: int = 150, source_url: str = "") -> tuple[DayMenu, list[str]]:
    """Returns the day's menus and the list of location numbers that had no items at all."""
    tz = ZoneInfo(cfg["timezone"])
    day = DayMenu(date=date, scraped_at=dt.datetime.now(tz), source=source_url)
    empty: list[str] = []
    budget = max_new_labels
    for loc_cfg in cfg["locations"]:
        num = loc_cfg["num"]
        if locations and num not in locations:
            continue
        first = source.menu_page(date, num)
        tabs = parse_meal_tabs(first)
        if not tabs and not is_no_data(first):
            raise StructureError(f"location {num}: no meal tabs and no 'No Data Available'")
        default_tab = active_meal(first)
        loc_menu = LocationMenu(num=num, name=loc_cfg["name"])
        rows_by_meal: list[tuple[str, list[MenuItem], dict[str, Nutrition | None]]] = []
        for tab in tabs:
            if meals and meal_key(cfg, tab) not in meals:
                continue
            html = first if tab == default_tab else source.menu_page(date, num, tab)
            rows = parse_menu(html)
            report = parse_report(source.report(date, num, tab, html)) if rows else {}
            missing = [r.key for r in rows if r.key not in report]
            if missing:
                raise StructureError(f"{num}/{tab}: report lacks {len(missing)} items, e.g. {missing[:3]}")
            rows_by_meal.append((tab, rows, report))
            log.info("%s %-26s %-12s %4d items", date, loc_cfg["name"], tab, len(rows))

        # Labels: once per recipe number, ever (LabelStore is committed), within a per-run budget.
        for _, rows, _ in rows_by_meal:
            for r in rows:
                if r.rec_num in labels or budget <= 0:
                    continue
                html = source.label(date, num, r.key)
                if html is None:
                    continue  # offline and no fixture for this one
                labels.put(parse_label(html, r.key), date)
                budget -= 1

        for tab, rows, report in rows_by_meal:
            items: list[Item] = [build_item(r, report.get(r.key), labels.get(r.rec_num)) for r in rows]
            loc_menu.meals.append(Meal(meal=meal_key(cfg, tab), label=tab, items=items))
        day.locations.append(loc_menu)
        if day.item_count(num) == 0:
            empty.append(num)
            log.error("%s %s: 0 items for the whole day", date, loc_cfg["name"])
    return day, empty


def main(argv: list[str] | None = None) -> int:
    cfg = load_config()
    tz = ZoneInfo(cfg["timezone"])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", type=dt.date.fromisoformat, help="YYYY-MM-DD (default: today in New York)")
    ap.add_argument("--offline", action="store_true", help="parse tests/fixtures/ instead of the network")
    ap.add_argument("--locations", help="comma-separated locationNums, e.g. 04,13")
    ap.add_argument("--meals", help="comma-separated meal keys, e.g. lunch,dinner")
    ap.add_argument("--max-labels", type=int, default=cfg["scraper"]["max_new_labels_per_run"])
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "menus")
    ap.add_argument("--labels-file", type=Path, default=ROOT / "data" / "labels.json")
    ap.add_argument("--db", default=f"sqlite:///{(ROOT / 'instance' / 'ruhealthy.sqlite3').as_posix()}",
                    help="SQLAlchemy URL to upsert into; 'none' to skip")
    ap.add_argument("--cache", type=Path, default=ROOT / "data" / "cache", help="raw HTML cache")
    ap.add_argument("--refresh", action="store_true", help="ignore the raw HTML cache")
    ap.add_argument("--allow-empty", action="store_true", help="exit 0 even if a location has no items")
    ap.add_argument("--log-file", type=Path)
    args = ap.parse_args(argv)

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if args.log_file:
        args.log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)

    if args.offline:
        date = args.date or FIXTURE_DATE
        source = OfflineSource(ROOT / "tests" / "fixtures")
        source_url = "offline:tests/fixtures"
    else:
        date = args.date or dt.datetime.now(tz).date()
        sc = cfg["scraper"]
        http = PoliteHTTP(user_agent(cfg), sc["min_delay_s"], sc["timeout_s"], sc["retries"])
        names = {loc["num"]: loc["name"] for loc in cfg["locations"]}
        source = LiveSource(cfg["source"]["base_url"], cfg["source"]["s_name"], http, names,
                            cache_dir=args.cache, refresh=args.refresh)
        source_url = cfg["source"]["base_url"]

    labels = LabelStore(args.labels_file)
    t0 = time.monotonic()
    try:
        day, empty = scrape_day(
            source, date, cfg, labels,
            locations=args.locations.split(",") if args.locations else None,
            meals=args.meals.split(",") if args.meals else None,
            max_new_labels=args.max_labels, source_url=source_url)
    except StructureError as e:
        log.error("SITE STRUCTURE CHANGED? %s", e)
        return 1
    labels.save()
    if day.item_count() == 0 and not args.allow_empty:
        log.error("no items at all for %s; not writing a day file", date)
        return 1
    path = write_day(day, args.out)
    stats = {}
    if args.db.lower() != "none":
        Path(ROOT / "instance").mkdir(exist_ok=True)
        stats = upsert_sqlite(day, args.db, cfg["locations"])
    fetched = getattr(source, "http", None)
    summary = {
        "date": date.isoformat(), "file": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
        "items": day.item_count(),
        "per_location": {loc.num: day.item_count(loc.num) for loc in day.locations},
        "labels_known": len(labels.data),
        "requests": fetched.count if fetched else 0, "seconds": round(time.monotonic() - t0, 1),
        "db": stats, "empty_locations": empty,
    }
    log.info("summary %s", json.dumps(summary))
    if empty and not args.allow_empty:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
