"""Scraper canary: is the FoodPro site still shaped the way our parsers expect?

Separates "the site changed" (exit 1, fix the parsers) from "the dining halls are closed"
(exit 0 with a note), which the daily scrape alone cannot tell apart.
At most ~10 polite requests:  python -m scraper.canary [--date YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from scraper.config import load_config, user_agent
from scraper.navigator import LiveSource, PoliteHTTP
from scraper.parsers import (
    StructureError, active_meal, is_no_data, parse_label, parse_meal_tabs, parse_menu, parse_report,
)


def check(source, date: dt.date, locations: list[str]) -> list[str]:  # noqa: ANN001
    """Returns human-readable findings; raises StructureError on the first broken expectation."""
    notes: list[str] = []
    landing = source.http.request("GET", source.base + "pickmenu.aspx")
    if not BeautifulSoup(landing, "lxml").select("select option[value*='pickmenu.aspx']"):
        raise StructureError("landing page lost its date dropdown")
    probed_report = False
    for num in locations:
        page = source.menu_page(date, num)
        tabs = parse_meal_tabs(page)
        if not tabs:
            if is_no_data(page):
                notes.append(f"{num}: No Data Available (closed?)")
                continue
            raise StructureError(f"{num}: no meal tabs and no 'No Data Available'")
        rows = parse_menu(page)
        notes.append(f"{num}: tabs {tabs}, default tab {active_meal(page)!r} has {len(rows)} items")
        if rows and not probed_report:
            report = parse_report(source.report(date, num, active_meal(page), page))
            if list(report) != list(dict.fromkeys(r.key for r in rows)):
                raise StructureError(f"{num}: report rows no longer match the menu")
            with_cal = sum(1 for n in report.values() if n and n.calories is not None)
            if with_cal < len(report) // 2:
                raise StructureError(f"{num}: only {with_cal}/{len(report)} report rows have calories")
            lab = parse_label(source.label(date, num, rows[0].key), rows[0].key)
            if not lab.name:
                raise StructureError(f"{num}: label page has no dish name")
            notes.append(f"{num}: report {len(report)} rows ({with_cal} with calories); label {lab.name!r} ok")
            probed_report = True
    if not probed_report:
        notes.append("no location had items today: halls closed? structure checks on menus only")
    return notes


def main(argv: list[str] | None = None) -> int:
    cfg = load_config()
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", type=dt.date.fromisoformat)
    args = ap.parse_args(argv)
    date = args.date or dt.datetime.now(ZoneInfo(cfg["timezone"])).date()
    sc = cfg["scraper"]
    http = PoliteHTTP(user_agent(cfg), sc["min_delay_s"], sc["timeout_s"], sc["retries"])
    source = LiveSource(cfg["source"]["base_url"], cfg["source"]["s_name"], http,
                        {loc["num"]: loc["name"] for loc in cfg["locations"]})
    try:
        notes = check(source, date, [loc["num"] for loc in cfg["locations"]])
    except (StructureError, RuntimeError) as e:
        print(f"CANARY FAILED for {date}: {e}")
        return 1
    print(f"canary ok for {date} ({http.count} requests)")
    for n in notes:
        print("  " + n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
