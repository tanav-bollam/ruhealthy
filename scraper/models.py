"""Validated data shapes for scraped menus (pydantic v2).

A value the site shows as dashes is None (unknown), never 0. Numbers are non-negative.
The day file written by the scraper is `DayMenu.model_dump(mode="json")`.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

NonNeg = Field(default=None, ge=0)

NUTRIENTS = (
    "calories", "protein_g", "carbs_g", "total_fat_g", "sat_fat_g", "trans_fat_g",
    "fiber_g", "sugar_g", "added_sugar_g", "sodium_mg", "cholesterol_mg", "calcium_mg", "iron_mg",
)
# The fields the spec requires; the rest are kept because the site provides them.
CORE_NUTRIENTS = (
    "calories", "total_fat_g", "sat_fat_g", "carbs_g", "fiber_g", "sugar_g",
    "protein_g", "sodium_mg", "cholesterol_mg",
)


class Nutrition(BaseModel):
    """Per one serving as the site defines it."""

    model_config = ConfigDict(extra="forbid")

    calories: float | None = NonNeg
    protein_g: float | None = NonNeg
    carbs_g: float | None = NonNeg
    total_fat_g: float | None = NonNeg
    sat_fat_g: float | None = NonNeg
    trans_fat_g: float | None = NonNeg
    fiber_g: float | None = NonNeg
    sugar_g: float | None = NonNeg
    added_sugar_g: float | None = NonNeg
    sodium_mg: float | None = NonNeg
    cholesterol_mg: float | None = NonNeg
    calcium_mg: float | None = NonNeg
    iron_mg: float | None = NonNeg

    def is_empty(self) -> bool:
        return all(getattr(self, f) is None for f in NUTRIENTS)


class MenuItem(BaseModel):
    """One row of a pickmenu.aspx page (no nutrition yet)."""

    rec_num: str = Field(pattern=r"^\d{6}$")
    portion: str = Field(min_length=1)          # multiplier as the site writes it: "1", "6", "2/3"
    name: str = Field(min_length=1)
    station: str | None = None
    serving_size: str | None = None             # "1 EACH", "6 OZL"
    carbon: Literal["low", "medium", "high"] | None = None

    @property
    def key(self) -> str:
        return f"{self.rec_num}*{self.portion}"


class Label(BaseModel):
    """A label.aspx page: nutrition plus the ingredient/allergen text the report lacks."""

    rec_num: str
    portion: str | None = None
    name: str | None = None
    available: bool
    serving_size: str | None = None
    nutrition: Nutrition | None = None
    ingredients: str | None = None
    allergens: list[str] = []


class Item(BaseModel):
    """What the app stores and shows: menu row + nutrition + label extras + tags."""

    rec_num: str
    portion: str
    name: str
    station: str | None = None
    serving_size: str | None = None
    nutrition: Nutrition | None = None          # None = "Nutritional Information is not available"
    ingredients: str | None = None
    allergens: list[str] = []
    tags: list[str] = []                        # see scraper.parsers.derive_tags
    label_fetched: bool = False                 # False: ingredients/allergens/diet tags unknown


class Meal(BaseModel):
    meal: str                                   # breakfast | lunch | dinner | late_night | other
    label: str                                  # the site's tab text, e.g. "Late NIght"
    items: list[Item] = []


class LocationMenu(BaseModel):
    num: str
    name: str
    meals: list[Meal] = []


class DayMenu(BaseModel):
    schema_version: Literal[1] = 1
    date: dt.date
    scraped_at: dt.datetime
    source: str
    locations: list[LocationMenu] = []

    def item_count(self, location_num: str | None = None) -> int:
        return sum(len(m.items) for loc in self.locations
                   if location_num in (None, loc.num) for m in loc.meals)

    # ---- on-disk format (data/menus/YYYY-MM-DD.json) ----------------------------------------
    # Each dish is stored once in "foods" (lunch and dinner repeat most of a menu) and meals list
    # {"food": key, "station": ...}. Ingredients are not repeated daily: they live in data/labels.json.

    def to_file(self) -> dict:
        foods: dict[str, dict] = {}
        locations = []
        for loc in self.locations:
            meals = []
            for m in loc.meals:
                entries = []
                for it in m.items:
                    key = f"{it.rec_num}*{it.portion}"
                    if key not in foods:
                        d = it.model_dump(mode="json", exclude={"ingredients", "station"})
                        if d["nutrition"] is not None:
                            d["nutrition"] = {k: v for k, v in d["nutrition"].items() if v is not None}
                        foods[key] = d
                    entries.append({"food": key, "station": it.station})
                meals.append({"meal": m.meal, "label": m.label, "items": entries})
            locations.append({"num": loc.num, "name": loc.name, "meals": meals})
        return {"schema_version": self.schema_version, "date": self.date.isoformat(),
                "scraped_at": self.scraped_at.isoformat(), "source": self.source,
                "locations": locations, "foods": foods}

    @classmethod
    def from_file(cls, d: dict, ingredients: dict[str, str | None] | None = None) -> DayMenu:
        """Inverse of to_file. `ingredients` maps rec_num -> text (from data/labels.json)."""
        ingredients = ingredients or {}
        foods = d["foods"]
        locations = []
        for loc in d["locations"]:
            meals = []
            for m in loc["meals"]:
                items = []
                for e in m["items"]:
                    f = dict(foods[e["food"]])
                    items.append(Item(**f, station=e["station"], ingredients=ingredients.get(f["rec_num"])))
                meals.append(Meal(meal=m["meal"], label=m["label"], items=items))
            locations.append(LocationMenu(num=loc["num"], name=loc["name"], meals=meals))
        return cls(schema_version=d["schema_version"], date=d["date"], scraped_at=d["scraped_at"],
                   source=d["source"], locations=locations)
