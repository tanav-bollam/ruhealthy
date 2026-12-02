"""Menu queries shared by the HTML views and the JSON API."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FoodItem, Location, MenuDay, MenuEntry, ScrapeStatus
from app.services.nutrition import protein_per_100kcal

MEAL_ORDER = ["breakfast", "lunch", "dinner", "late_night"]
MEAL_NAMES = {"breakfast": "Breakfast", "lunch": "Lunch", "dinner": "Dinner", "late_night": "Late night",
              "snack": "Snack"}
SORTS = {"station": "Station (as served)", "protein_per_kcal": "Protein per calorie", "protein": "Most protein",
         "kcal_asc": "Fewest calories", "kcal_desc": "Most calories", "name": "Name"}
QUICK_TAGS = {"high_protein": "High protein (20 g+)", "under_400": "Under 400 kcal",
              "vegetarian": "Vegetarian*", "vegan": "Vegan*"}
ALLERGENS = ["milk", "eggs", "wheat", "soybeans", "peanuts", "tree nuts", "fish", "crustacean shellfish", "sesame"]
HIGH_PROTEIN_G = 20
UNDER_KCAL = 400


@dataclass
class MenuFilters:
    tags: set[str] = field(default_factory=set)          # keys of QUICK_TAGS
    kcal_min: float | None = None
    kcal_max: float | None = None
    min_protein: float | None = None
    exclude_allergens: set[str] = field(default_factory=set)
    sort: str = "station"
    q: str = ""

    @classmethod
    def from_args(cls, args) -> MenuFilters:  # noqa: ANN001 - werkzeug MultiDict or dict
        def num(name: str) -> float | None:
            raw = (args.get(name) or "").strip()
            if not raw:
                return None
            v = float(raw)   # ValueError -> caller answers 400
            if v < 0 or v > 100000:
                raise ValueError(f"{name} out of range")
            return v

        getlist = args.getlist if hasattr(args, "getlist") else (lambda k: args.get(k) or [])
        tags = {t for t in getlist("tag") if t in QUICK_TAGS}
        excl = {a for a in getlist("exclude") if a in ALLERGENS}
        sort = args.get("sort") or "station"
        if sort not in SORTS:
            raise ValueError("unknown sort")
        return cls(tags=tags, kcal_min=num("kcal_min"), kcal_max=num("kcal_max"), min_protein=num("min_protein"),
                   exclude_allergens=excl, sort=sort, q=(args.get("q") or "").strip()[:80])

    @property
    def active(self) -> bool:
        return bool(self.tags or self.kcal_min is not None or self.kcal_max is not None
                    or self.min_protein is not None or self.exclude_allergens or self.q)


@dataclass
class MenuRow:
    food: FoodItem
    station: str | None
    position: int

    @property
    def protein_per_100kcal(self) -> float | None:
        return protein_per_100kcal(self.food)


def locations(s: Session) -> list[Location]:
    return list(s.scalars(select(Location).order_by(Location.name)))


def location_by_num(s: Session, num: str | None) -> Location | None:
    if not num:
        return None
    return s.scalar(select(Location).where(Location.num == num))


def meals_for(s: Session, loc: Location, date: dt.date) -> list[str]:
    meals = set(s.scalars(select(MenuDay.meal).where(MenuDay.location_id == loc.id, MenuDay.date == date)))
    return sorted(meals, key=lambda m: (MEAL_ORDER.index(m) if m in MEAL_ORDER else 99, m))


def dates_with_data(s: Session, loc: Location | None = None) -> list[dt.date]:
    q = select(MenuDay.date).distinct().order_by(MenuDay.date)
    if loc is not None:
        q = q.where(MenuDay.location_id == loc.id)
    return list(s.scalars(q))


def nearest_dates(s: Session, loc: Location, date: dt.date, n: int = 3) -> list[dt.date]:
    ds = dates_with_data(s, loc)
    return sorted(ds, key=lambda d: (abs((d - date).days), d))[:n]


def default_meal(meals: list[str], now: dt.datetime) -> str | None:
    """The meal being served around now (breakfast < 10:30, lunch < 16:00, dinner < 21:00, else late)."""
    if not meals:
        return None
    t = now.hour * 60 + now.minute
    want = "breakfast" if t < 630 else "lunch" if t < 960 else "dinner" if t < 1260 else "late_night"
    if want in meals:
        return want
    later = [m for m in MEAL_ORDER[MEAL_ORDER.index(want):] if m in meals]
    return later[0] if later else meals[-1]


def menu_rows(s: Session, loc: Location, date: dt.date, meal: str) -> list[MenuRow]:
    q = (select(FoodItem, MenuEntry.station, MenuEntry.position)
         .join(MenuEntry, MenuEntry.food_item_id == FoodItem.id)
         .join(MenuDay, MenuDay.id == MenuEntry.menu_day_id)
         .where(MenuDay.location_id == loc.id, MenuDay.date == date, MenuDay.meal == meal)
         .order_by(MenuEntry.position))
    return [MenuRow(f, st, pos) for f, st, pos in s.execute(q)]


def apply_filters(rows: list[MenuRow], f: MenuFilters) -> list[MenuRow]:
    out = []
    q = f.q.lower()
    for r in rows:
        food = r.food
        tags = set(food.tags)
        kcal, prot = food.calories, food.protein_g
        if q and q not in food.display_name.lower():
            continue
        if "high_protein" in f.tags and (prot is None or prot < HIGH_PROTEIN_G):
            continue
        if "under_400" in f.tags and (kcal is None or kcal >= UNDER_KCAL):
            continue
        if "vegetarian" in f.tags and "vegetarian" not in tags:
            continue
        if "vegan" in f.tags and "vegan" not in tags:
            continue
        if f.kcal_min is not None and (kcal is None or kcal < f.kcal_min):
            continue
        if f.kcal_max is not None and (kcal is None or kcal > f.kcal_max):
            continue
        if f.min_protein is not None and (prot is None or prot < f.min_protein):
            continue
        if f.exclude_allergens:
            # Allergen-safe mode hides dishes that list the allergen AND dishes whose label we have
            # not fetched (unknown). It can never be complete: the UI always says verify with staff.
            if not food.label_fetched or set(food.allergens) & f.exclude_allergens:
                continue
        out.append(r)
    return sort_rows(out, f.sort)


def sort_rows(rows: list[MenuRow], sort: str) -> list[MenuRow]:
    last = float("inf")
    keys = {
        "station": lambda r: r.position,
        "protein_per_kcal": lambda r: -(r.protein_per_100kcal if r.protein_per_100kcal is not None else -last),
        "protein": lambda r: -(r.food.protein_g if r.food.protein_g is not None else -last),
        "kcal_asc": lambda r: r.food.calories if r.food.calories is not None else last,
        "kcal_desc": lambda r: -(r.food.calories if r.food.calories is not None else -last),
        "name": lambda r: r.food.display_name,
    }
    return sorted(rows, key=lambda r: (keys[sort](r), r.food.display_name))


def group_by_station(rows: list[MenuRow]) -> list[tuple[str, list[MenuRow]]]:
    groups: dict[str, list[MenuRow]] = {}
    for r in rows:
        groups.setdefault(r.station or "Other", []).append(r)
    return list(groups.items())


def scrape_status(s: Session) -> list[ScrapeStatus]:
    return list(s.scalars(select(ScrapeStatus).join(Location).order_by(Location.name)))
