"""Load day files (data/menus/YYYY-MM-DD.json) into SQLite.

Used by the scraper (upsert after a run), by `flask sync` / `flask seed-demo`, and by the app's
background pull from the repo's raw GitHub URL. Ingesting the same file twice is a no-op;
a newer file for the same date replaces that date's menus (log entries are never touched,
they point at food_items, which are only ever updated, not deleted).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from pathlib import Path

import requests
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import FoodItem, Location, MenuDay, MenuEntry, ScrapeStatus
from scraper.models import NUTRIENTS, DayMenu
from scraper.storage import load_day

log = logging.getLogger(__name__)
DAY_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def ensure_locations(session: Session, locations: list[dict]) -> dict[str, Location]:
    """Create/rename locations from config.yaml entries ({num, name, campus})."""
    by_num = {loc.num: loc for loc in session.scalars(select(Location))}
    for cfg in locations:
        loc = by_num.get(cfg["num"])
        if loc is None:
            loc = Location(num=cfg["num"], name=cfg["name"], campus=cfg.get("campus"))
            session.add(loc)
            by_num[cfg["num"]] = loc
        else:
            loc.name, loc.campus = cfg["name"], cfg.get("campus")
    session.flush()
    return by_num


def ingest_day(session: Session, day: DayMenu | dict, labels: dict | None = None) -> dict[str, int]:
    """Upsert one day (a DayMenu, or a day-file dict plus the labels.json dict). Caller commits."""
    if isinstance(day, dict):
        day = load_day(day, labels)
    locs = ensure_locations(session, [{"num": loc.num, "name": loc.name} for loc in day.locations])
    existing = {(f.rec_num, f.portion): f for f in session.scalars(select(FoodItem))}
    stats = {"menus": 0, "entries": 0, "new_items": 0}

    for loc_menu in day.locations:
        loc = locs[loc_menu.num]
        # Replace this location's menus for the date (a meal may have been dropped since).
        old_ids = list(session.scalars(select(MenuDay.id).where(
            MenuDay.location_id == loc.id, MenuDay.date == day.date)))
        if old_ids:
            session.execute(delete(MenuEntry).where(MenuEntry.menu_day_id.in_(old_ids)))
            session.execute(delete(MenuDay).where(MenuDay.id.in_(old_ids)))
            session.flush()
        n_items = 0
        for meal in loc_menu.meals:
            md = MenuDay(location_id=loc.id, date=day.date, meal=meal.meal)
            session.add(md)
            session.flush()
            stats["menus"] += 1
            seen: set[tuple[int, str | None]] = set()
            for pos, it in enumerate(meal.items):
                food = existing.get((it.rec_num, it.portion))
                if food is None:
                    food = FoodItem(rec_num=it.rec_num, portion=it.portion,
                                    first_seen=day.date, last_seen=day.date)
                    session.add(food)
                    existing[(it.rec_num, it.portion)] = food
                    stats["new_items"] += 1
                _update_food(food, it, day.date)
                session.flush()
                if (food.id, it.station) in seen:
                    continue
                seen.add((food.id, it.station))
                session.add(MenuEntry(menu_day_id=md.id, food_item_id=food.id, station=it.station, position=pos))
                stats["entries"] += 1
                n_items += 1
        if n_items:
            _mark_scraped(session, loc, day.date, day.scraped_at, n_items)
    session.flush()
    return stats


def _update_food(food: FoodItem, it, date: dt.date) -> None:  # noqa: ANN001 (scraper.models.Item)
    newer = date >= (food.last_seen or date)
    food.first_seen = min(food.first_seen or date, date)
    food.last_seen = max(food.last_seen or date, date)
    if not newer and food.display_name:
        return  # replaying an older file must not overwrite fresher data
    food.display_name = it.name
    food.name_normalized = normalize_name(it.name)
    food.serving_size = it.serving_size
    n = it.nutrition.model_dump() if it.nutrition else {}
    for f in NUTRIENTS:
        setattr(food, f, n.get(f))
    if it.label_fetched or not food.label_fetched:
        food.ingredients = it.ingredients
        food.allergens_json = json.dumps(it.allergens)
        food.tags_json = json.dumps(it.tags)
        food.label_fetched = it.label_fetched


def _mark_scraped(session: Session, loc: Location, date: dt.date, at: dt.datetime, items: int) -> None:
    st = session.scalar(select(ScrapeStatus).where(ScrapeStatus.location_id == loc.id))
    at = at.replace(tzinfo=None) if at.tzinfo is None else at.astimezone(dt.UTC).replace(tzinfo=None)
    if st is None:
        session.add(ScrapeStatus(location_id=loc.id, last_menu_date=date, last_scraped_at=at, items=items))
    elif at >= st.last_scraped_at:
        st.last_menu_date, st.last_scraped_at, st.items = date, at, items


def ingest_dir(session: Session, data_dir: Path) -> list[str]:
    """Ingest data_dir/menus/YYYY-MM-DD.json (oldest first) with data_dir/labels.json."""
    lp = data_dir / "labels.json"
    labels = json.loads(lp.read_text(encoding="utf-8")) if lp.exists() else {}
    loaded = []
    for p in sorted((data_dir / "menus").glob("*.json")):
        if DAY_FILE.match(p.name):
            ingest_day(session, json.loads(p.read_text(encoding="utf-8")), labels)
            loaded.append(p.stem)
    return loaded


def _get_json(url: str, timeout: float) -> dict | None:
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "RUHealthy-sync/1.0"})
    except requests.RequestException as e:
        log.warning("sync: %s: %s", url, e)
        return None
    if r.status_code != 200:
        if r.status_code != 404:
            log.warning("sync: %s -> HTTP %s", url, r.status_code)
        return None
    return r.json()


def pull_remote(session: Session, data_url: str, dates: list[dt.date], timeout: float = 15) -> list[str]:
    """Fetch labels.json and menus/<date>.json from the repo's data folder, e.g.
    https://raw.githubusercontent.com/<owner>/ruhealthy/main/data, and ingest the days that exist.
    Missing days (404) are skipped quietly; other errors are logged, never raised."""
    base = data_url.rstrip("/")
    labels = _get_json(f"{base}/labels.json", timeout) or {}
    loaded = []
    for d in dates:
        day = _get_json(f"{base}/menus/{d.isoformat()}.json", timeout)
        if day is None:
            continue
        ingest_day(session, day, labels)
        loaded.append(d.isoformat())
    return loaded
