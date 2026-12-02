"""SQLite schema (SQLAlchemy 2.0, no Flask dependency so the scraper can use it too).

Tables follow SPEC section 4, with two additions: api_tokens (token auth for the API)
and scrape_status (last successful scrape per location, shown on the About page).
"""

from __future__ import annotations

import datetime as dt
import json

from flask_login import UserMixin
from sqlalchemy import (
    Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, event,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from scraper.models import NUTRIENTS


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class NutritionColumns:
    """The 13 nutrient columns shared by food_items and custom_foods (None = unknown)."""

    calories: Mapped[float | None] = mapped_column(Float)
    protein_g: Mapped[float | None] = mapped_column(Float)
    carbs_g: Mapped[float | None] = mapped_column(Float)
    total_fat_g: Mapped[float | None] = mapped_column(Float)
    sat_fat_g: Mapped[float | None] = mapped_column(Float)
    trans_fat_g: Mapped[float | None] = mapped_column(Float)
    fiber_g: Mapped[float | None] = mapped_column(Float)
    sugar_g: Mapped[float | None] = mapped_column(Float)
    added_sugar_g: Mapped[float | None] = mapped_column(Float)
    sodium_mg: Mapped[float | None] = mapped_column(Float)
    cholesterol_mg: Mapped[float | None] = mapped_column(Float)
    calcium_mg: Mapped[float | None] = mapped_column(Float)
    iron_mg: Mapped[float | None] = mapped_column(Float)

    def nutrition(self) -> dict[str, float | None]:
        return {f: getattr(self, f) for f in NUTRIENTS}


class Location(Base):
    __tablename__ = "locations"
    id: Mapped[int] = mapped_column(primary_key=True)
    num: Mapped[str] = mapped_column(String(4), unique=True)       # FoodPro locationNum, e.g. "04"
    name: Mapped[str] = mapped_column(String(80))
    campus: Mapped[str | None] = mapped_column(String(40))


class MenuDay(Base):
    __tablename__ = "menu_days"
    __table_args__ = (UniqueConstraint("location_id", "date", "meal"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    date: Mapped[dt.date] = mapped_column(Date, index=True)
    meal: Mapped[str] = mapped_column(String(20))
    location: Mapped[Location] = relationship()
    entries: Mapped[list[MenuEntry]] = relationship(back_populates="menu_day", cascade="all, delete-orphan")


class FoodItem(NutritionColumns, Base):
    """One dish, deduplicated across days by (rec_num, portion), FoodPro's recipe id."""

    __tablename__ = "food_items"
    __table_args__ = (UniqueConstraint("rec_num", "portion"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    rec_num: Mapped[str] = mapped_column(String(6))
    portion: Mapped[str] = mapped_column(String(10))
    name_normalized: Mapped[str] = mapped_column(String(160), index=True)
    display_name: Mapped[str] = mapped_column(String(160))
    serving_size: Mapped[str | None] = mapped_column(String(40))
    ingredients: Mapped[str | None] = mapped_column(Text)
    allergens_json: Mapped[str] = mapped_column(Text, default="[]")
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    label_fetched: Mapped[bool] = mapped_column(default=False)
    first_seen: Mapped[dt.date] = mapped_column(Date)
    last_seen: Mapped[dt.date] = mapped_column(Date)

    @property
    def tags(self) -> list[str]:
        return json.loads(self.tags_json or "[]")

    @property
    def allergens(self) -> list[str]:
        return json.loads(self.allergens_json or "[]")


class MenuEntry(Base):
    __tablename__ = "menu_entries"
    __table_args__ = (UniqueConstraint("menu_day_id", "food_item_id", "station"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    menu_day_id: Mapped[int] = mapped_column(ForeignKey("menu_days.id"), index=True)
    food_item_id: Mapped[int] = mapped_column(ForeignKey("food_items.id"), index=True)
    station: Mapped[str | None] = mapped_column(String(80))
    position: Mapped[int] = mapped_column(Integer, default=0)       # order on the site's page
    menu_day: Mapped[MenuDay] = relationship(back_populates="entries")
    food_item: Mapped[FoodItem] = relationship()


class User(UserMixin, Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    goal_kcal: Mapped[float | None] = mapped_column(Float)
    goal_protein_g: Mapped[float | None] = mapped_column(Float)
    goal_carbs_g: Mapped[float | None] = mapped_column(Float)
    goal_fat_g: Mapped[float | None] = mapped_column(Float)
    prefs_json: Mapped[str] = mapped_column(Text, default="{}")
    # Privacy-respecting usage counter: only the last day the account was active (no history, no IP).
    last_active_on: Mapped[dt.date | None] = mapped_column(Date)

    @property
    def prefs(self) -> dict:
        return json.loads(self.prefs_json or "{}")


class ApiToken(Base):
    __tablename__ = "api_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)   # sha256 hex; raw token never stored
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime)
    user: Mapped[User] = relationship()


class CustomFood(NutritionColumns, Base):
    __tablename__ = "custom_foods"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    serving_size: Mapped[str | None] = mapped_column(String(40))


class LogEntry(Base):
    __tablename__ = "log_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    food_item_id: Mapped[int | None] = mapped_column(ForeignKey("food_items.id"))
    custom_food_id: Mapped[int | None] = mapped_column(ForeignKey("custom_foods.id", ondelete="CASCADE"))
    servings: Mapped[float] = mapped_column(Float)
    meal: Mapped[str] = mapped_column(String(20))
    eaten_on: Mapped[dt.date] = mapped_column(Date, index=True)      # local (America/New_York) date
    eaten_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    food_item: Mapped[FoodItem | None] = relationship()
    custom_food: Mapped[CustomFood | None] = relationship()
    location: Mapped[Location | None] = relationship()

    @property
    def source(self) -> NutritionColumns:
        return self.food_item or self.custom_food

    @property
    def name(self) -> str:
        return self.food_item.display_name if self.food_item else self.custom_food.name


class ScrapeStatus(Base):
    __tablename__ = "scrape_status"
    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), unique=True)
    last_menu_date: Mapped[dt.date] = mapped_column(Date)
    last_scraped_at: Mapped[dt.datetime] = mapped_column(DateTime)
    items: Mapped[int] = mapped_column(Integer)
    location: Mapped[Location] = relationship()


def normalize_db_url(url: str) -> str:
    """Hosts hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the psycopg (v3) driver named."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def make_engine(url: str) -> Engine:
    url = normalize_db_url(url)
    engine = create_engine(url, future=True, pool_pre_ping=not url.startswith("sqlite"))
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _pragmas(conn, _record):  # noqa: ANN001
            cur = conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()
    Base.metadata.create_all(engine)
    return engine


def make_sessionmaker(url: str) -> sessionmaker:
    return sessionmaker(make_engine(url), expire_on_commit=False)
