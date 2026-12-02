"""JSON API under /api/v1 for the JS frontend, the PWA and an iOS client.

Auth: POST /api/v1/auth/login {email, password} -> {token, expires_at}; send it as
`Authorization: Bearer <token>`. Only a SHA-256 of the token is stored. Cookies are not
accepted here, so CSRF does not apply (the blueprint is CSRF-exempt for that reason).
Errors are JSON: {"error": "..."} with a 4xx status. Users only ever see their own logs;
another user's entry id answers 404, exactly like a missing one.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
from functools import wraps

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import delete, select
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash

from app import db, today
from app.auth import find_user, mark_active
from app.models import ApiToken, CustomFood, FoodItem, LogEntry, User, utcnow
from app.services import menus as M
from app.services import nutrition as N
from app.services.plate_builder import build_plate

bp = Blueprint("api", __name__, url_prefix="/api/v1")
MAX_PER_PAGE = 200


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@bp.errorhandler(ApiError)
def _api_error(e: ApiError):
    return jsonify(error=str(e)), e.status


@bp.errorhandler(HTTPException)
def _http_error(e: HTTPException):
    return jsonify(error=e.description or e.name), e.code


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_required(fn):  # noqa: ANN001, ANN201
    @wraps(fn)
    def wrapper(*a, **kw):  # noqa: ANN002, ANN003, ANN202
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise ApiError("missing bearer token", 401)
        tok = db().scalar(select(ApiToken).where(ApiToken.token_hash == _hash(header[7:].strip())))
        if tok is None or tok.expires_at < utcnow():
            raise ApiError("invalid or expired token", 401)
        g.api_user = tok.user
        mark_active(tok.user)
        return fn(*a, **kw)
    return wrapper


def body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("expected a JSON object body")
    return data


def date_arg(raw: str | None) -> dt.date:
    if not raw:
        return today()
    try:
        return dt.date.fromisoformat(raw)
    except (TypeError, ValueError):
        raise ApiError("date must be YYYY-MM-DD") from None


def page_args() -> tuple[int, int]:
    try:
        page = int(request.args.get("page", 1))
        per = int(request.args.get("per_page", 100))
    except ValueError:
        raise ApiError("page and per_page must be integers") from None
    if page < 1 or not 1 <= per <= MAX_PER_PAGE:
        raise ApiError(f"page >= 1 and 1 <= per_page <= {MAX_PER_PAGE}")
    return page, per


# ---- serializers ---------------------------------------------------------------------------

def food_json(f: FoodItem, station: str | None = None, detail: bool = False) -> dict:
    d = {"id": f.id, "name": f.display_name, "serving_size": f.serving_size,
         "nutrition": {k: N.round_value(k, v) for k, v in f.nutrition().items()},
         "tags": f.tags, "allergens": f.allergens, "label_fetched": f.label_fetched}
    if station is not None:
        d["station"] = station
    if detail:
        d.update(ingredients=f.ingredients, first_seen=f.first_seen.isoformat(), last_seen=f.last_seen.isoformat(),
                 rec_num=f.rec_num, portion=f.portion)
    return d


def entry_json(e: LogEntry) -> dict:
    return {"id": e.id, "name": e.name, "servings": e.servings, "meal": e.meal, "date": e.eaten_on.isoformat(),
            "food_item_id": e.food_item_id, "custom_food_id": e.custom_food_id,
            "location": e.location.num if e.location else None,
            "nutrition": {k: N.round_value(k, v) for k, v in N.entry_nutrition(e).items()}}


# ---- auth ----------------------------------------------------------------------------------

@bp.post("/auth/login")
def login():
    data = body()
    email, password = data.get("email"), data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        raise ApiError("email and password are required")
    user = find_user(email)
    if user is None or not check_password_hash(user.password_hash, password):
        raise ApiError("wrong email or password", 401)
    raw = secrets.token_urlsafe(32)
    expires = utcnow() + dt.timedelta(days=current_app.config["API_TOKEN_DAYS"])
    s = db()
    s.execute(delete(ApiToken).where(ApiToken.user_id == user.id, ApiToken.expires_at < utcnow()))
    s.add(ApiToken(user_id=user.id, token_hash=_hash(raw), expires_at=expires))
    s.commit()
    mark_active(user)
    return jsonify(token=raw, token_type="Bearer", expires_at=expires.isoformat() + "Z")


@bp.post("/auth/logout")
@token_required
def logout():
    db().execute(delete(ApiToken).where(ApiToken.token_hash == _hash(request.headers["Authorization"][7:].strip())))
    db().commit()
    return jsonify(ok=True)


@bp.get("/me")
@token_required
def me():
    u: User = g.api_user
    return jsonify(email=u.email, goals={"calories": u.goal_kcal, "protein_g": u.goal_protein_g,
                                         "carbs_g": u.goal_carbs_g, "total_fat_g": u.goal_fat_g})


# ---- menus ---------------------------------------------------------------------------------

@bp.get("/locations")
def locations():
    s = db()
    status = {st.location_id: st for st in M.scrape_status(s)}
    out = []
    for loc in M.locations(s):
        st = status.get(loc.id)
        out.append({"num": loc.num, "name": loc.name, "campus": loc.campus,
                    "last_menu_date": st.last_menu_date.isoformat() if st else None})
    return jsonify(locations=out)


@bp.get("/menus")
def menus():
    s = db()
    loc = M.location_by_num(s, request.args.get("location"))
    if loc is None:
        raise ApiError("location is required: one of " + ", ".join(x.num for x in M.locations(s)))
    date = date_arg(request.args.get("date"))
    meals = M.meals_for(s, loc, date)
    meal = request.args.get("meal")
    if meal and meal not in meals:
        raise ApiError(f"no {meal!r} menu for {loc.name} on {date}; available: {meals}", 404)
    try:
        filters = M.MenuFilters.from_args(request.args)
    except ValueError as e:
        raise ApiError(str(e)) from None
    page, per = page_args()
    out = {"location": loc.num, "date": date.isoformat(), "meals": meals, "items": [], "total": 0,
           "page": page, "per_page": per}
    if not meals:
        out["message"] = "no menu data for this day"
        out["nearest_dates"] = [d.isoformat() for d in M.nearest_dates(s, loc, date)]
        return jsonify(out)
    meal = meal or meals[0]
    rows = M.apply_filters(M.menu_rows(s, loc, date, meal), filters)
    out.update(meal=meal, total=len(rows),
               items=[food_json(r.food, r.station) for r in rows[(page - 1) * per: page * per]])
    return jsonify(out)


@bp.get("/items/<int:item_id>")
def item(item_id: int):
    f = db().get(FoodItem, item_id)
    if f is None:
        raise ApiError("not found", 404)
    return jsonify(food_json(f, detail=True))


@bp.get("/plate")
def plate():
    from app.views import plate_candidates

    s = db()
    loc = M.location_by_num(s, request.args.get("location"))
    if loc is None:
        raise ApiError("location is required")
    date = date_arg(request.args.get("date"))
    meal = request.args.get("meal")
    if meal not in M.meals_for(s, loc, date):
        raise ApiError("meal is required and must have a menu that day", 404)
    try:
        protein = float(request.args["protein"])
        kcal = float(request.args["kcal"]) if request.args.get("kcal") else None
        max_items = int(request.args.get("max_items", 4))
        filters = M.MenuFilters.from_args(request.args)
    except (KeyError, ValueError):
        raise ApiError("protein (number) is required; kcal and max_items optional") from None
    if not (5 <= protein <= 300) or (kcal is not None and not 100 <= kcal <= 5000) or not 1 <= max_items <= 6:
        raise ApiError("protein 5-300 g, kcal 100-5000, max_items 1-6")
    return jsonify(build_plate(plate_candidates(s, loc, date, meal, filters), protein, kcal, max_items).as_dict())


# ---- log -----------------------------------------------------------------------------------

def _servings(v) -> float:  # noqa: ANN001
    try:
        return N.parse_servings(v)
    except ValueError as e:
        raise ApiError(str(e)) from None


def _meal(v) -> str:  # noqa: ANN001
    if v not in N.MEALS:
        raise ApiError(f"meal must be one of {list(N.MEALS)}")
    return v


def _own(entry_id: int) -> LogEntry:
    e = db().get(LogEntry, entry_id)
    if e is None or e.user_id != g.api_user.id:
        raise ApiError("not found", 404)
    return e


@bp.get("/log")
@token_required
def log_list():
    day = date_arg(request.args.get("date"))
    entries = N.entries_on(db(), g.api_user.id, day)
    return jsonify(date=day.isoformat(), entries=[entry_json(e) for e in entries],
                   **N.totals_for(entries).as_dict())


@bp.post("/log")
@token_required
def log_create():
    data = body()
    s = db()
    servings = _servings(data.get("servings", 1))
    meal = _meal(data.get("meal"))
    day = date_arg(data.get("date"))
    entry = LogEntry(user_id=g.api_user.id, servings=servings, meal=meal, eaten_on=day)
    if data.get("food_item_id") is not None:
        fid = data["food_item_id"]
        if not isinstance(fid, int) or s.get(FoodItem, fid) is None:
            raise ApiError("unknown food_item_id")
        entry.food_item_id = fid
        loc = M.location_by_num(s, data.get("location"))
        entry.location_id = loc.id if loc else None
    elif isinstance(data.get("custom"), dict):
        c = data["custom"]
        name = c.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 160:
            raise ApiError("custom.name is required (max 160 characters)")
        values = {}
        for f in ("calories", "protein_g", "carbs_g", "total_fat_g"):
            v = c.get(f)
            if v is None:
                continue
            if not isinstance(v, int | float) or isinstance(v, bool) or not 0 <= v <= 10000:
                raise ApiError(f"custom.{f} must be a number 0-10000")
            values[f] = float(v)
        food = CustomFood(user_id=g.api_user.id, name=name.strip(), **values)
        s.add(food)
        s.flush()
        entry.custom_food_id = food.id
    else:
        raise ApiError("food_item_id or custom {name, calories, ...} is required")
    s.add(entry)
    s.commit()
    return jsonify(entry_json(entry)), 201


@bp.patch("/log/<int:entry_id>")
@token_required
def log_update(entry_id: int):
    e = _own(entry_id)
    data = body()
    if "servings" in data:
        e.servings = _servings(data["servings"])
    if "meal" in data:
        e.meal = _meal(data["meal"])
    if "date" in data:
        e.eaten_on = date_arg(data["date"])
    db().commit()
    return jsonify(entry_json(e))


@bp.delete("/log/<int:entry_id>")
@token_required
def log_delete(entry_id: int):
    e = _own(entry_id)
    db().delete(e)
    db().commit()
    return "", 204


@bp.get("/summary")
@token_required
def summary():
    rng = request.args.get("range", "day")
    if rng not in ("day", "week", "month"):
        raise ApiError("range must be day, week or month")
    end = date_arg(request.args.get("date"))
    out = N.summary(db(), g.api_user.id, end, rng)
    out["macro_split_pct"] = N.macro_split(out["totals"])
    return jsonify(out)
