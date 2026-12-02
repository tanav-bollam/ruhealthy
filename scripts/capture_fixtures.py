"""Phase 1: save real FoodPro pages into tests/fixtures/ so parsers can be tested offline.

What it saves (for one date, default today in America/New_York):
  pickmenu_landing.html                      portal landing page (no location chosen)
  pickmenu_<loc>_<meal>.html                 every location x meal tab the site offers that day
  nutrpt_<loc>_<meal>.html                   "Create Nutrition Report" POST with every item ticked
  label_<recnum>_<portion>.html              a sample of per-item label pages
  pickmenu_nodata.html                       a location number with no menu ("No Data Available")
  manifest.json                              what was fetched, when, from where, and why

Polite: identifies itself, waits >= 1.5 s between requests, ~40 requests per run.
Usage:  .venv/Scripts/python.exe scripts/capture_fixtures.py [--date MM/DD/YYYY] [--labels 12]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import time
from pathlib import Path
from urllib.parse import quote_plus, unquote, urlencode
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"
BASE = "https://menuportal23.dining.rutgers.edu/FoodPronet/"
UA = "RUHealthyBot/0.1 (student nutrition project; polite, cached)"
DELAY = 1.5
SNAME = "Rutgers University Dining"
LOCATIONS = {
    "04": "Busch Dining Hall",
    "03": "Livingston Dining Commons",
    "05": "Neilson Dining Hall",
    "13": "The Atrium",
}
NODATA_LOC = "01"  # verified 2026-12-02: returns "No Data Available"


class Polite:
    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.last = 0.0
        self.count = 0

    def _wait(self) -> None:
        gap = time.monotonic() - self.last
        if gap < DELAY:
            time.sleep(DELAY - gap)

    def request(self, method: str, url: str, **kw) -> requests.Response:
        for attempt in range(3):
            self._wait()
            try:
                r = self.s.request(method, url, timeout=30, **kw)
                self.last = time.monotonic()
                self.count += 1
                # FoodPro keeps a "cart" of every recipe ever ticked in cookies
                # (WebInaCartRecipes...). It grows with each report POST until IIS
                # rejects the request header with 400, so stay cookie-less.
                self.s.cookies.clear()
                r.raise_for_status()
                return r
            except requests.RequestException as e:
                self.last = time.monotonic()
                print(f"  retry {attempt + 1}: {e}")
                time.sleep(2 ** (attempt + 1))
        raise RuntimeError(f"giving up on {url}")


def pick_url(date: str, loc: str = "", meal: str = "") -> str:
    q = {"sName": SNAME, "dtdate": date, "locationNum": loc,
         "locationName": LOCATIONS.get(loc, ""), "naFlag": "1"}
    if meal:
        q["activeMeal"] = meal
    return BASE + "pickmenu.aspx?" + urlencode(q, quote_via=quote_plus)


def save(name: str, text: str, manifest: list, url: str, method: str = "GET", note: str = "") -> None:
    (FIX / name).write_text(text, encoding="utf-8")
    manifest.append({"file": name, "method": method, "url": url, "bytes": len(text.encode()), "note": note})
    print(f"saved {name} ({len(text) // 1024} KB)")


def meal_tabs(html: str) -> list[str]:
    s = BeautifulSoup(html, "lxml")
    return [t.get_text(strip=True) for t in s.select(".tabs .tab")]


def main() -> None:
    ap = argparse.ArgumentParser()
    today = dt.datetime.now(ZoneInfo("America/New_York")).strftime("%m/%d/%Y")
    ap.add_argument("--date", default=today)
    ap.add_argument("--labels", type=int, default=12, help="how many label pages to sample")
    ap.add_argument("--labels-only", action="store_true",
                    help="reuse saved pickmenu_*.html fixtures; only fetch label pages")
    args = ap.parse_args()
    FIX.mkdir(parents=True, exist_ok=True)
    http = Polite()
    manifest: list[dict] = []
    label_links: list[str] = []
    old = FIX / "manifest.json"
    if args.labels_only:
        if old.exists():
            manifest = [m for m in json.loads(old.read_text())["files"] if not m["file"].startswith("label_")]
        else:  # an earlier run died before writing the manifest: list what is on disk
            manifest = [{"file": f.name, "method": "POST" if f.name.startswith("nutrpt") else "GET",
                         "url": None, "bytes": f.stat().st_size, "note": "url not recorded"}
                        for f in sorted(FIX.glob("*.html")) if not f.name.startswith("label_")]
        for f in sorted(FIX.glob("pickmenu_*_*.html")):
            soup = BeautifulSoup(f.read_text(encoding="utf-8"), "lxml")
            label_links += [a["href"] for a in soup.select("a[href^='label.aspx']")]
    else:
        fetch_menus(http, args.date, manifest, label_links)
    fetch_labels(http, args.labels, manifest, label_links)

    meta = {"captured_at": dt.datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="seconds"),
            "menu_date": args.date, "user_agent": UA, "requests": http.count, "files": manifest}
    (FIX / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"done: {http.count} requests, {len(manifest)} files")


def fetch_menus(http: Polite, date: str, manifest: list, label_links: list) -> None:
    r = http.request("GET", BASE + "pickmenu.aspx")
    save("pickmenu_landing.html", r.text, manifest, r.url, note="no location chosen")

    r = http.request("GET", pick_url(date, NODATA_LOC))
    save("pickmenu_nodata.html", r.text, manifest, r.url, note="location with no menu")

    for loc in LOCATIONS:
        first = http.request("GET", pick_url(date, loc))
        tabs = meal_tabs(first.text)
        print(f"{loc} {LOCATIONS[loc]}: meals {tabs}")
        for meal in tabs:
            r = first if meal == tabs[0] else http.request("GET", pick_url(date, loc, meal))
            slug = meal.lower().replace(" ", "_")
            save(f"pickmenu_{loc}_{slug}.html", r.text, manifest, r.url,
                 note=f"{LOCATIONS[loc]} / {meal}" + (" (default tab, no activeMeal)" if r is first else ""))
            soup = BeautifulSoup(r.text, "lxml")
            recipes = [i["value"] for i in soup.select("input[name=recipe]")]
            if not recipes:
                continue
            label_links += [a["href"] for a in soup.select("a[href^='label.aspx']")]
            form = soup.find("form", attrs={"name": "recipe"})
            data = [kv for v in recipes for kv in (("recipe", v), ("QTY", "1"))]
            rp = http.request("POST", BASE + form["action"], data=data)
            save(f"nutrpt_{loc}_{slug}.html", rp.text, manifest, rp.url, "POST",
                 note=f"all {len(recipes)} items ticked, QTY=1")


def fetch_labels(http: Polite, n: int, manifest: list, label_links: list) -> None:
    """Sample labels spread across the day, de-duplicated by recipe number."""
    seen, picked = set(), []
    for href in label_links:
        rec = re.search(r"RecNumAndPort=([^&]+)", href).group(1)
        if rec.split("*")[0] not in seen:
            seen.add(rec.split("*")[0])
            picked.append((rec, href))
    step = max(1, len(picked) // n)
    for rec, href in picked[::step][:n]:
        r = http.request("GET", BASE + href)
        na = "not available" in r.text
        save(f"label_{unquote(rec).replace('*', '_').replace('/', '-')}.html", r.text, manifest, r.url,
             note="nutrition NOT available" if na else "")


if __name__ == "__main__":
    main()
