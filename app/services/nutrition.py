"""Nutrition math: one place that turns log entries into totals.

Log entry nutrition = item nutrition x servings. A value the dining site did not publish stays
None per item; totals add what is known and report how many entries had gaps, so the UI can
say "at least" instead of silently counting unknowns as zero.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import FoodItem, LogEntry
from scraper.models import NUTRIENTS

MACROS = ("calories", "protein_g", "carbs_g", "total_fat_g")
MEALS = ("breakfast", "lunch", "dinner", "late_night", "snack")
SERVING_CHOICES = (0.5, 1, 1.5, 2, 2.5, 3)
MAX_SERVINGS = 20


def round_value(field_name: str, v: float | None) -> float | None:
    """Calories to whole numbers, everything else to one decimal."""
    if v is None:
        return None
    return float(round(v)) if field_name == "calories" else round(v, 1)


def scale(nutrition: dict[str, float | None], servings: float) -> dict[str, float | None]:
    if servings < 0:
        raise ValueError("servings must be >= 0")
    return {k: (None if v is None else v * servings) for k, v in nutrition.items()}


@dataclass
class Totals:
    values: dict[str, float] = field(default_factory=lambda: dict.fromkeys(NUTRIENTS, 0.0))
    missing: Counter = field(default_factory=Counter)   # field -> entries with an unknown value
    entries: int = 0

    def add(self, nutrition: dict[str, float | None], servings: float) -> None:
        self.entries += 1
        for k, v in scale(nutrition, servings).items():
            if v is None:
                self.missing[k] += 1
            else:
                self.values[k] += v

    def rounded(self) -> dict[str, float | None]:
        return {k: round_value(k, v) for k, v in self.values.items()}

    def as_dict(self) -> dict:
        return {"totals": self.rounded(), "entry_count": self.entries,
                "incomplete": {k: n for k, n in self.missing.items() if n}}


def entry_nutrition(e: LogEntry) -> dict[str, float | None]:
    return scale(e.source.nutrition(), e.servings)


def totals_for(entries: list[LogEntry]) -> Totals:
    t = Totals()
    for e in entries:
        t.add(e.source.nutrition(), e.servings)
    return t


def entries_on(session: Session, user_id: int, day: dt.date) -> list[LogEntry]:
    q = select(LogEntry).where(LogEntry.user_id == user_id, LogEntry.eaten_on == day).order_by(LogEntry.eaten_at)
    return list(session.scalars(q))


def entries_between(session: Session, user_id: int, start: dt.date, end: dt.date) -> list[LogEntry]:
    q = (select(LogEntry).where(LogEntry.user_id == user_id, LogEntry.eaten_on >= start, LogEntry.eaten_on <= end)
         .order_by(LogEntry.eaten_on, LogEntry.eaten_at))
    return list(session.scalars(q))


def by_meal(entries: list[LogEntry]) -> dict[str, list[LogEntry]]:
    groups: dict[str, list[LogEntry]] = {m: [] for m in MEALS}
    for e in entries:
        groups.setdefault(e.meal, []).append(e)
    return groups


def daily_series(session: Session, user_id: int, end: dt.date, days: int) -> list[dict]:
    """One row per day (oldest first) with rounded macro totals; days with no logs are zeros."""
    start = end - dt.timedelta(days=days - 1)
    per_day: dict[dt.date, Totals] = defaultdict(Totals)
    for e in entries_between(session, user_id, start, end):
        per_day[e.eaten_on].add(e.source.nutrition(), e.servings)
    out = []
    for i in range(days):
        d = start + dt.timedelta(days=i)
        t = per_day.get(d) or Totals()
        row = {"date": d.isoformat(), "entries": t.entries}
        row.update({k: round_value(k, t.values[k]) for k in MACROS})
        out.append(row)
    return out


def summary(session: Session, user_id: int, end: dt.date, range_: str) -> dict:
    days = {"day": 1, "week": 7, "month": 30}[range_]
    start = end - dt.timedelta(days=days - 1)
    t = totals_for(entries_between(session, user_id, start, end))
    series = daily_series(session, user_id, end, days)
    logged_days = sum(1 for r in series if r["entries"])
    avg = {k: round_value(k, t.values[k] / logged_days) if logged_days else None for k in MACROS}
    return {"range": range_, "start": start.isoformat(), "end": end.isoformat(), **t.as_dict(),
            "days_logged": logged_days, "daily_average": avg, "series": series}


def macro_split(totals: dict[str, float | None]) -> dict[str, float]:
    """Share of calories from protein / carbs / fat (4/4/9 kcal per gram); zeros if nothing logged."""
    kcal = {"protein": 4 * (totals.get("protein_g") or 0), "carbs": 4 * (totals.get("carbs_g") or 0),
            "fat": 9 * (totals.get("total_fat_g") or 0)}
    s = sum(kcal.values())
    return {k: (round(100 * v / s, 1) if s else 0.0) for k, v in kcal.items()}


def most_logged(session: Session, user_id: int, limit: int = 5) -> list[tuple[FoodItem, int]]:
    q = (select(FoodItem, func.count(LogEntry.id).label("n")).join(LogEntry, LogEntry.food_item_id == FoodItem.id)
         .where(LogEntry.user_id == user_id).group_by(FoodItem.id).order_by(func.count(LogEntry.id).desc(),
                                                                            FoodItem.display_name).limit(limit))
    return [(f, n) for f, n in session.execute(q)]


def protein_per_100kcal(item: FoodItem) -> float | None:
    if not item.calories or item.protein_g is None:
        return None
    return 100 * item.protein_g / item.calories


def parse_servings(raw: str | float | None) -> float:
    """Validate a servings value from a form or the API: 0 < x <= 20, in 0.25 steps."""
    try:
        v = float(raw)
    except (TypeError, ValueError):
        raise ValueError("servings must be a number") from None
    if not (0 < v <= MAX_SERVINGS) or abs(v * 4 - round(v * 4)) > 1e-9:
        raise ValueError(f"servings must be between 0.25 and {MAX_SERVINGS}, in steps of 0.25")
    return v
