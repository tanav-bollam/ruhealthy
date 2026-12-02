"""Where HTML comes from: the live FoodPro site (polite, cached) or the saved fixtures (--offline).

Both sources expose the same three calls, so scraper.run never knows which one it has:
    menu_page(date, loc, meal=None) -> html
    report(date, loc, meal, menu_html) -> html     (the nutRpt.aspx POST)
    label(date, loc, rec_key) -> html | None
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import time
from pathlib import Path
from urllib.parse import quote_plus, urlencode

import requests
from bs4 import BeautifulSoup

from scraper.parsers import parse_meal_tabs

log = logging.getLogger(__name__)


def slug(meal_label: str) -> str:
    return meal_label.strip().lower().replace(" ", "_")


class PoliteHTTP:
    """One connection, a minimum gap between requests, retries with backoff, and no cookies.

    FoodPro keeps every ticked recipe in "cart" cookies that grow with each report POST until
    IIS answers 400 (docs/SCRAPING_NOTES.md, gotcha 1), so the cookie jar is cleared every time.
    """

    def __init__(self, user_agent: str, min_delay: float = 1.5, timeout: float = 30, retries: int = 3,
                 sleep=time.sleep, clock=time.monotonic) -> None:  # noqa: ANN001 (injectable for tests)
        self.s = requests.Session()
        self.s.headers["User-Agent"] = user_agent
        self.min_delay, self.timeout, self.retries = min_delay, timeout, retries
        self.sleep, self.clock = sleep, clock
        self.last = -1e9
        self.count = 0

    def request(self, method: str, url: str, **kw) -> str:
        err: Exception | None = None
        for attempt in range(self.retries):
            gap = self.clock() - self.last
            if gap < self.min_delay:
                self.sleep(self.min_delay - gap)
            try:
                r = self.s.request(method, url, timeout=self.timeout, **kw)
                self.count += 1
                r.raise_for_status()
                return r.text
            except requests.RequestException as e:
                err = e
                log.warning("attempt %d/%d failed: %s %s: %s", attempt + 1, self.retries, method, url, e)
                self.sleep(2 ** (attempt + 1))
            finally:
                self.last = self.clock()
                self.s.cookies.clear()
        raise RuntimeError(f"giving up after {self.retries} attempts: {method} {url}") from err


class LiveSource:
    def __init__(self, base_url: str, s_name: str, http: PoliteHTTP, location_names: dict[str, str],
                 cache_dir: Path | None = None, refresh: bool = False) -> None:
        self.base, self.s_name, self.http = base_url, s_name, http
        self.names = location_names
        self.cache_dir, self.refresh = cache_dir, refresh

    # --- raw HTML cache: re-parsing never re-fetches ---
    def _cached(self, date: dt.date, key: str, fetch) -> str:  # noqa: ANN001
        if self.cache_dir is None:
            return fetch()
        path = self.cache_dir / date.isoformat() / f"{key}.html"
        if path.exists() and not self.refresh:
            return path.read_text(encoding="utf-8")
        html = fetch()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        return html

    def _params(self, date: dt.date, loc: str) -> dict[str, str]:
        return {"sName": self.s_name, "dtdate": date.strftime("%m/%d/%Y"), "locationNum": loc,
                "locationName": self.names.get(loc, ""), "naFlag": "1"}

    def menu_url(self, date: dt.date, loc: str, meal: str | None = None) -> str:
        q = self._params(date, loc)
        if meal:
            q["activeMeal"] = meal
        return self.base + "pickmenu.aspx?" + urlencode(q, quote_via=quote_plus)

    def menu_page(self, date: dt.date, loc: str, meal: str | None = None) -> str:
        key = f"pickmenu_{loc}_{slug(meal) if meal else 'default'}"
        return self._cached(date, key, lambda: self.http.request("GET", self.menu_url(date, loc, meal)))

    def report(self, date: dt.date, loc: str, meal: str, menu_html: str) -> str:
        soup = BeautifulSoup(menu_html, "lxml")
        form = soup.find("form", attrs={"name": "recipe"})
        recipes = [i["value"] for i in soup.select("input[name=recipe]")]
        # QTY must be sent: a ticked box with an empty quantity comes back as all dashes (gotcha 2).
        data = [kv for v in recipes for kv in (("recipe", v), ("QTY", "1"))]
        url = self.base + form["action"]
        return self._cached(date, f"nutrpt_{loc}_{slug(meal)}",
                            lambda: self.http.request("POST", url, data=data))

    def label(self, date: dt.date, loc: str, rec_key: str) -> str | None:
        q = {"locationNum": loc, "locationName": self.names.get(loc, ""),
             "dtdate": date.strftime("%m/%d/%Y"), "RecNumAndPort": rec_key}
        url = self.base + "label.aspx?" + urlencode(q, safe="*")
        key = "label_" + hashlib.sha1(rec_key.encode()).hexdigest()[:12]
        return self._cached(date, key, lambda: self.http.request("GET", url))


class OfflineSource:
    """Serves tests/fixtures/ in place of the network (scraper --offline)."""

    def __init__(self, fixtures: Path) -> None:
        self.fix = fixtures
        self.count = 0

    def menu_page(self, date: dt.date, loc: str, meal: str | None = None) -> str:
        if meal is None:
            pages = sorted(self.fix.glob(f"pickmenu_{loc}_*.html"))
            if not pages:
                return (self.fix / "pickmenu_nodata.html").read_text(encoding="utf-8")
            tabs = parse_meal_tabs(pages[0].read_text(encoding="utf-8"))
            meal = tabs[0]
        return (self.fix / f"pickmenu_{loc}_{slug(meal)}.html").read_text(encoding="utf-8")

    def report(self, date: dt.date, loc: str, meal: str, menu_html: str) -> str:
        return (self.fix / f"nutrpt_{loc}_{slug(meal)}.html").read_text(encoding="utf-8")

    def label(self, date: dt.date, loc: str, rec_key: str) -> str | None:
        p = self.fix / f"label_{rec_key.replace('*', '_').replace('/', '-')}.html"
        return p.read_text(encoding="utf-8") if p.exists() else None
