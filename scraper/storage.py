"""Persistence for scraper output: the label store, day JSON files, and the SQLite upsert."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from scraper.models import DayMenu, Label


class LabelStore:
    """data/labels.json: ingredients/allergens per FoodPro recipe number, committed with the menus.

    Labels describe the recipe, not the portion, so they are keyed by rec_num and fetched once.
    The scheduled job starts with an empty runner, so this file is how it remembers which labels
    it already has.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, dict] = {}
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))

    def get(self, rec_num: str) -> Label | None:
        d = self.data.get(rec_num)
        return Label.model_validate(d) if d else None

    def put(self, label: Label, fetched_on: dt.date) -> None:
        d = label.model_dump(mode="json", exclude={"nutrition", "portion"})
        d["fetched_on"] = fetched_on.isoformat()
        self.data[label.rec_num] = d

    def __contains__(self, rec_num: str) -> bool:
        return rec_num in self.data

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(dict(sorted(self.data.items())), indent=1, ensure_ascii=False)
        self.path.write_text(text + "\n", encoding="utf-8", newline="\n")


def dumps_day(day: DayMenu) -> str:
    """Valid JSON laid out one food / one meal per line, so a day-to-day git diff shows dishes."""
    d = day.to_file()
    one = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    head = ",\n".join(f" {one(k)}:{one(d[k])}" for k in ("schema_version", "date", "scraped_at", "source"))
    locs = ",\n".join(
        "  {" + f'"num":{one(loc["num"])},"name":{one(loc["name"])},"meals":[\n'
        + ",\n".join(f"   {one(m)}" for m in loc["meals"]) + "]}"
        for loc in d["locations"])
    foods = ",\n".join(f"  {one(k)}:{one(v)}" for k, v in sorted(d["foods"].items()))
    return "{\n" + head + ',\n "locations":[\n' + locs + '],\n "foods":{\n' + foods + "}\n}\n"


def write_day(day: DayMenu, folder: Path) -> Path:
    """data/menus/YYYY-MM-DD.json (see dumps_day)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{day.date.isoformat()}.json"
    path.write_text(dumps_day(day), encoding="utf-8", newline="\n")
    return path


def load_day(d: dict, labels: dict[str, dict] | None = None) -> DayMenu:
    """Parse a day file dict; `labels` is the data/labels.json dict.

    Labels fetched after the day was scraped (the per-run label budget) are applied here, so
    older days gain allergens and diet tags without being re-scraped.
    """
    from scraper.parsers import derive_tags

    labels = labels or {}
    day = DayMenu.from_file(d, {k: v.get("ingredients") for k, v in labels.items()})
    for loc in day.locations:
        for m in loc.meals:
            for it in m.items:
                lab = labels.get(it.rec_num)
                if it.label_fetched or not lab:
                    continue
                carbon = next((t[len("carbon_"):] for t in it.tags if t.startswith("carbon_")), None)
                it.allergens = lab.get("allergens") or []
                it.tags = derive_tags(it.name, lab.get("ingredients"), it.allergens, carbon)
                it.label_fetched = True
    return day


def upsert_sqlite(day: DayMenu, db_url: str, locations: list[dict]) -> dict[str, int]:
    from app.models import make_sessionmaker  # lazy: the JSON-only path needs no SQLAlchemy
    from app.services.sync import ensure_locations, ingest_day

    Session = make_sessionmaker(db_url)
    with Session() as s:
        ensure_locations(s, locations)
        stats = ingest_day(s, day)
        s.commit()
    return stats
