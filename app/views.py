"""HTML pages: menus, item detail, log, dashboard, build a plate, about, PWA files."""

from __future__ import annotations

import datetime as dt
from urllib.parse import urlsplit

from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template, request, send_from_directory, url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import func, select

from app import TZ, db, today
from app.auth import mark_active
from app.models import CustomFood, FoodItem, Location, LogEntry, MenuDay, MenuEntry, User
from app.services import menus as M
from app.services import nutrition as N
from app.services.plate_builder import Candidate, build_plate

bp = Blueprint("views", __name__)


# ---- helpers -------------------------------------------------------------------------------

def parse_date(raw: str | None, default: dt.date | None = None) -> dt.date:
    if not raw:
        return default or today()
    try:
        d = dt.date.fromisoformat(raw)
    except ValueError:
        abort(400, "date must be YYYY-MM-DD")
    if abs((d - today()).days) > 3660:
        abort(400, "date out of range")
    return d


def safe_back(default: str) -> str:
    target = request.form.get("next") or request.args.get("next")
    if target:
        parts = urlsplit(target)
        if not parts.scheme and not parts.netloc and target.startswith("/") and not target.startswith("//"):
            return target
    return default


def usage_counts(s) -> dict[str, int]:  # noqa: ANN001
    week_ago = today() - dt.timedelta(days=6)
    return {
        "registered": s.scalar(select(func.count()).select_from(User)) or 0,
        "weekly_active": s.scalar(select(func.count()).select_from(User).where(User.last_active_on >= week_ago)) or 0,
    }


@bp.before_app_request
def _touch_active():
    if current_user.is_authenticated:
        mark_active(db().get(User, current_user.id))


# ---- menus ---------------------------------------------------------------------------------

@bp.route("/")
def index():
    return redirect(url_for("views.menus"))


@bp.route("/menus")
def menus():
    s = db()
    locs = M.locations(s)
    loc = M.location_by_num(s, request.args.get("loc")) or (locs[0] if locs else None)
    date = parse_date(request.args.get("date"))
    try:
        filters = M.MenuFilters.from_args(request.args)
    except ValueError as e:
        abort(400, str(e))
    meals = M.meals_for(s, loc, date) if loc else []
    meal = request.args.get("meal")
    if meal not in meals:
        meal = M.default_meal(meals, dt.datetime.now(TZ)) if date == today() else (meals[0] if meals else None)
    rows = M.menu_rows(s, loc, date, meal) if meal else []
    shown = M.apply_filters(rows, filters)
    groups = M.group_by_station(shown) if filters.sort == "station" else None
    return render_template(
        "menus.html", locs=locs, loc=loc, date=date, meals=meals, meal=meal, rows=rows, shown=shown,
        groups=groups, filters=filters, nearest=M.nearest_dates(s, loc, date) if loc and not meals else [],
        sorts=M.SORTS, quick_tags=M.QUICK_TAGS, allergens=M.ALLERGENS, meal_names=M.MEAL_NAMES,
        servings=N.SERVING_CHOICES)


@bp.route("/items/<int:item_id>")
def item(item_id: int):
    s = db()
    food = s.get(FoodItem, item_id) or abort(404)
    seen = s.execute(
        select(MenuDay.date, MenuDay.meal, Location.name, MenuEntry.station)
        .join(MenuEntry, MenuEntry.menu_day_id == MenuDay.id).join(Location, Location.id == MenuDay.location_id)
        .where(MenuEntry.food_item_id == food.id).order_by(MenuDay.date.desc()).limit(12)).all()
    return render_template("item.html", food=food, seen=seen, meal_names=M.MEAL_NAMES,
                           servings=N.SERVING_CHOICES, ppk=N.protein_per_100kcal(food))


# ---- log -----------------------------------------------------------------------------------

@bp.route("/log")
@login_required
def log_page():
    s = db()
    day = parse_date(request.args.get("date"))
    entries = N.entries_on(s, current_user.id, day)
    totals = N.totals_for(entries)
    customs = list(s.scalars(select(CustomFood).where(CustomFood.user_id == current_user.id)
                             .order_by(CustomFood.name)))
    return render_template("log.html", day=day, groups=N.by_meal(entries), totals=totals,
                           meal_names=M.MEAL_NAMES, meals=N.MEALS, servings=N.SERVING_CHOICES,
                           customs=customs, entry_nutrition=N.entry_nutrition, user=current_user)


def _meal_arg(raw: str | None) -> str:
    if raw not in N.MEALS:
        abort(400, "unknown meal")
    return raw


@bp.route("/log/add", methods=["POST"])
@login_required
def log_add():
    s = db()
    food = s.get(FoodItem, request.form.get("food_item_id", type=int) or 0) or abort(400, "unknown item")
    try:
        servings = N.parse_servings(request.form.get("servings"))
    except ValueError as e:
        abort(400, str(e))
    day = parse_date(request.form.get("date"))
    loc = M.location_by_num(s, request.form.get("loc"))
    s.add(LogEntry(user_id=current_user.id, food_item_id=food.id, servings=servings,
                   meal=_meal_arg(request.form.get("meal")), eaten_on=day, location_id=loc.id if loc else None))
    s.commit()
    flash(f"Logged {servings:g} × {food.display_name.title()}.", "success")
    return redirect(safe_back(url_for("views.log_page", date=day.isoformat())))


def _own_entry(entry_id: int) -> LogEntry:
    e = db().get(LogEntry, entry_id)
    if e is None or e.user_id != current_user.id:
        abort(404)  # never reveal that another user's entry exists
    return e


@bp.route("/log/<int:entry_id>/edit", methods=["POST"])
@login_required
def log_edit(entry_id: int):
    e = _own_entry(entry_id)
    try:
        e.servings = N.parse_servings(request.form.get("servings"))
    except ValueError as err:
        abort(400, str(err))
    if request.form.get("meal"):
        e.meal = _meal_arg(request.form.get("meal"))
    db().commit()
    flash("Updated.", "success")
    return redirect(url_for("views.log_page", date=e.eaten_on.isoformat()))


@bp.route("/log/<int:entry_id>/delete", methods=["POST"])
@login_required
def log_delete(entry_id: int):
    e = _own_entry(entry_id)
    day = e.eaten_on
    db().delete(e)
    db().commit()
    flash("Removed.", "info")
    return redirect(url_for("views.log_page", date=day.isoformat()))


@bp.route("/log/custom", methods=["POST"])
@login_required
def log_custom():
    s = db()
    name = (request.form.get("name") or "").strip()
    if not 1 <= len(name) <= 160:
        abort(400, "name is required (max 160 characters)")
    values = {}
    for f in ("calories", "protein_g", "carbs_g", "total_fat_g"):
        raw = (request.form.get(f) or "").strip()
        if raw:
            try:
                v = float(raw)
            except ValueError:
                abort(400, f"{f} must be a number")
            if not 0 <= v <= 10000:
                abort(400, f"{f} out of range")
            values[f] = v
    try:
        servings = N.parse_servings(request.form.get("servings") or 1)
    except ValueError as e:
        abort(400, str(e))
    day = parse_date(request.form.get("date"))
    food = CustomFood(user_id=current_user.id, name=name, **values)
    s.add(food)
    s.flush()
    s.add(LogEntry(user_id=current_user.id, custom_food_id=food.id, servings=servings,
                   meal=_meal_arg(request.form.get("meal")), eaten_on=day))
    s.commit()
    flash(f"Logged {name}.", "success")
    return redirect(url_for("views.log_page", date=day.isoformat()))


@bp.route("/log/repeat", methods=["POST"])
@login_required
def log_repeat():
    """Copy one meal from the previous day (e.g. "repeat yesterday's breakfast")."""
    s = db()
    meal = _meal_arg(request.form.get("meal"))
    day = parse_date(request.form.get("date"))
    prev = [e for e in N.entries_on(s, current_user.id, day - dt.timedelta(days=1)) if e.meal == meal]
    for e in prev:
        s.add(LogEntry(user_id=current_user.id, food_item_id=e.food_item_id, custom_food_id=e.custom_food_id,
                       servings=e.servings, meal=meal, eaten_on=day, location_id=e.location_id))
    s.commit()
    flash(f"Copied {len(prev)} item(s) from yesterday's {M.MEAL_NAMES[meal].lower()}." if prev
          else f"Nothing was logged for {M.MEAL_NAMES[meal].lower()} yesterday.", "info")
    return redirect(url_for("views.log_page", date=day.isoformat()))


# ---- dashboard -----------------------------------------------------------------------------

@bp.route("/dashboard")
@login_required
def dashboard():
    s = db()
    day = parse_date(request.args.get("date"))
    user = s.get(User, current_user.id)
    t = N.totals_for(N.entries_on(s, user.id, day))
    totals = dict(t.values)   # raw sums; the template formats once (no double rounding)
    goals = {"calories": user.goal_kcal, "protein_g": user.goal_protein_g, "carbs_g": user.goal_carbs_g,
             "total_fat_g": user.goal_fat_g}
    chart_data = {
        "week": N.daily_series(s, user.id, day, 7),
        "month": N.daily_series(s, user.id, day, 30),
        "goals": goals,
    }
    return render_template("dashboard.html", day=day, totals=totals, incomplete=dict(t.missing), entries=t.entries,
                           goals=goals, split=N.macro_split(totals), chart_data=chart_data,
                           top=N.most_logged(s, user.id))


# ---- build a plate -------------------------------------------------------------------------

def plate_candidates(s, loc: Location, date: dt.date, meal: str, filters: M.MenuFilters) -> list[Candidate]:  # noqa: ANN001
    rows = M.apply_filters(M.menu_rows(s, loc, date, meal), filters)
    out = []
    for r in rows:
        f = r.food
        if f.calories is None or f.protein_g is None or "build_your_own" in f.tags:
            continue
        out.append(Candidate(f.id, f.display_name, f.calories, f.protein_g, f.carbs_g or 0, f.total_fat_g or 0,
                             r.station))
    return out


@bp.route("/plate")
def plate():
    s = db()
    locs = M.locations(s)
    loc = M.location_by_num(s, request.args.get("loc")) or (locs[0] if locs else None)
    date = parse_date(request.args.get("date"))
    meals = M.meals_for(s, loc, date) if loc else []
    meal = request.args.get("meal")
    if meal not in meals:
        meal = M.default_meal(meals, dt.datetime.now(TZ)) if meals else None
    result, error = None, None
    try:
        protein = float(request.args.get("protein") or 40)
        kcal = float(request.args["kcal"]) if request.args.get("kcal") else None
        max_items = int(request.args.get("max_items") or 4)
        filters = M.MenuFilters.from_args(request.args)
        if not (5 <= protein <= 300) or (kcal is not None and not 100 <= kcal <= 5000) or not 1 <= max_items <= 6:
            raise ValueError("protein 5-300 g, calories 100-5000, 1-6 dishes")
    except ValueError as e:
        error, protein, kcal, max_items, filters = str(e), 40, None, 4, M.MenuFilters()
    if meal and not error and request.args.get("go"):
        result = build_plate(plate_candidates(s, loc, date, meal, filters), protein, kcal, max_items)
    return render_template("plate.html", locs=locs, loc=loc, date=date, meals=meals, meal=meal, result=result,
                           error=error, protein=protein, kcal=kcal, max_items=max_items, filters=filters,
                           meal_names=M.MEAL_NAMES, allergens=M.ALLERGENS)


@bp.route("/plate/log", methods=["POST"])
@login_required
def plate_log():
    s = db()
    ids = request.form.getlist("food_item_id", type=int)[:8]
    meal = _meal_arg(request.form.get("meal"))
    day = parse_date(request.form.get("date"))
    loc = M.location_by_num(s, request.form.get("loc"))
    foods = [s.get(FoodItem, i) for i in ids]
    if not foods or any(f is None for f in foods):
        abort(400, "unknown item")
    for f in foods:
        s.add(LogEntry(user_id=current_user.id, food_item_id=f.id, servings=1, meal=meal, eaten_on=day,
                       location_id=loc.id if loc else None))
    s.commit()
    flash(f"Logged the plate ({len(foods)} items).", "success")
    return redirect(url_for("views.log_page", date=day.isoformat()))


# ---- about / PWA ---------------------------------------------------------------------------

@bp.route("/about")
def about():
    s = db()
    repo = current_app.config["GITHUB_REPO"]
    return render_template("about.html", status=M.scrape_status(s), usage=usage_counts(s),
                           dates=M.dates_with_data(s),
                           actions_url=f"https://github.com/{repo}/actions/workflows/scrape.yml" if repo else None)


@bp.route("/manifest.webmanifest")
def manifest():
    return send_from_directory(current_app.static_folder, "manifest.webmanifest",
                               mimetype="application/manifest+json")


@bp.route("/sw.js")
def service_worker():
    # Served from the root so its scope covers the whole site.
    resp = send_from_directory(current_app.static_folder, "js/sw.js", mimetype="text/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.route("/offline")
def offline():
    return render_template("offline.html")


@bp.route("/healthz")
def healthz():
    n = db().scalar(select(func.count()).select_from(MenuDay))
    return {"ok": True, "menus": n}
