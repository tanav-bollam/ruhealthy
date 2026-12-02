"""flask CLI commands: sync, seed-demo, stats."""

from __future__ import annotations

import datetime as dt
import random
from pathlib import Path

import click
from flask import Flask
from sqlalchemy import delete, func, select
from werkzeug.security import generate_password_hash

from app.models import FoodItem, Location, LogEntry, MenuDay, MenuEntry, User
from app.services.sync import ingest_dir, pull_remote

DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "demo-password"   # printed by seed-demo; a local demo account, not a secret


def register(app: Flask) -> None:
    Session = app.extensions["db_sessionmaker"]

    @app.cli.command("sync")
    @click.option("--remote", is_flag=True, help="pull from RUHEALTHY_SYNC_URL instead of the local data dir")
    @click.option("--data", type=click.Path(path_type=Path), help="local data dir (default RUHEALTHY_DATA_DIR)")
    @click.option("--days", default=7, show_default=True, help="with --remote: today-1 .. today+days-2")
    def sync_cmd(remote: bool, data: Path | None, days: int) -> None:
        """Load menu JSON into SQLite."""
        from app import today

        with Session() as s:
            if remote:
                url = app.config["SYNC_URL"]
                if not url:
                    raise click.ClickException("set RUHEALTHY_SYNC_URL first")
                dates = [today() + dt.timedelta(days=i) for i in range(-1, days - 1)]
                got = pull_remote(s, url, dates)
            else:
                got = ingest_dir(s, data or app.config["DATA_DIR"])
            s.commit()
        click.echo(f"loaded {len(got)} day file(s): {', '.join(got) or '-'}")

    @app.cli.command("seed-demo")
    @click.option("--data", type=click.Path(path_type=Path), help="data dir with menus/ (default: ./data)")
    def seed_demo(data: Path | None) -> None:
        """Load the committed week of real menus and a demo user with a week of sample logs (no network)."""
        from app import today

        with Session() as s:
            got = ingest_dir(s, data or app.config["DATA_DIR"])
            s.commit()
            if not got:
                raise click.ClickException("no day files found in data/menus")
            n = seed_demo_user(s, today())
            s.commit()
        click.echo(f"loaded {len(got)} day file(s) ({got[0]} .. {got[-1]}); demo user {DEMO_EMAIL} / "
                   f"{DEMO_PASSWORD} with {n} log entries")

    @app.cli.command("stats")
    def stats() -> None:
        """Usage counter: registered users and weekly active users (last activity date only)."""
        from app.views import usage_counts

        with Session() as s:
            c = usage_counts(s)
        click.echo(f"registered users: {c['registered']}, weekly active users: {c['weekly_active']}")


def seed_demo_user(s, end: dt.date) -> int:  # noqa: ANN001
    """Create (or reset) the demo user with goals and a week of sample logs ending at `end`. Returns entry count."""
    user = s.scalar(select(User).where(User.email == DEMO_EMAIL))
    if user is None:
        user = User(email=DEMO_EMAIL, password_hash=generate_password_hash(DEMO_PASSWORD))
        s.add(user)
    user.goal_kcal, user.goal_protein_g, user.goal_carbs_g, user.goal_fat_g = 2400, 120, 280, 80
    s.flush()
    s.execute(delete(LogEntry).where(LogEntry.user_id == user.id))
    n = _sample_logs(s, user, end)
    user.last_active_on = end
    return n


def _sample_logs(s, user: User, end: dt.date) -> int:  # noqa: ANN001
    """A plausible week of meals for the demo account, drawn from real menu items (seeded RNG)."""
    rng = random.Random("ruhealthy-demo")
    by_meal: dict[str, list[tuple[FoodItem, int]]] = {}
    q = (select(MenuDay.meal, FoodItem, MenuDay.location_id).join(MenuEntry, MenuEntry.menu_day_id == MenuDay.id)
         .join(FoodItem, FoodItem.id == MenuEntry.food_item_id)
         .where(FoodItem.calories > 40, FoodItem.protein_g.is_not(None)))
    for meal, food, loc_id in s.execute(q):
        if "build_your_own" not in food.tags:
            by_meal.setdefault(meal, []).append((food, loc_id))
    if not by_meal:
        return 0
    any_loc = s.scalar(select(Location.id))
    n = 0
    for back in range(6, -1, -1):
        day = end - dt.timedelta(days=back)
        for meal, k in (("breakfast", 2), ("lunch", 3), ("dinner", 3)):
            pool = by_meal.get(meal) or by_meal.get("lunch") or next(iter(by_meal.values()))
            if back == 0 and meal == "dinner":
                continue  # "today" is still in progress
            for food, loc_id in rng.sample(pool, k=min(k, len(pool))):
                s.add(LogEntry(user_id=user.id, food_item_id=food.id, servings=rng.choice([1, 1, 1, 1.5, 2]),
                               meal=meal, eaten_on=day, location_id=loc_id or any_loc,
                               eaten_at=dt.datetime.combine(day, dt.time({"breakfast": 9, "lunch": 13,
                                                                          "dinner": 19}[meal]))))
                n += 1
    s.flush()
    return n


def count_rows(s, model) -> int:  # noqa: ANN001 - small helper for tests
    return s.scalar(select(func.count()).select_from(model))
