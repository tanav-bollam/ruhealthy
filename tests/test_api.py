"""JSON API: auth required, users isolated, inputs validated, menus and summaries correct."""

import datetime as dt

import pytest
from conftest import api_token, signup

D = "2026-12-02"


@pytest.fixture()
def client(app):
    return app.test_client()


def auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def first_item(client, loc="04", meal="lunch"):
    return client.get(f"/api/v1/menus?location={loc}&date={D}&meal={meal}").get_json()["items"][0]


def test_public_menu_endpoints(client):
    locs = client.get("/api/v1/locations").get_json()["locations"]
    assert {l["num"] for l in locs} == {"03", "04", "05", "13"}
    r = client.get(f"/api/v1/menus?location=04&date={D}&meal=lunch").get_json()
    assert r["total"] == 141 and r["meals"] == ["breakfast", "lunch", "dinner", "late_night"]
    assert {"id", "name", "station", "nutrition", "tags", "allergens"} <= set(r["items"][0])
    item = client.get(f"/api/v1/items/{r['items'][0]['id']}").get_json()
    assert item["name"] and "ingredients" in item


def test_menu_pagination_and_filters(client):
    p1 = client.get(f"/api/v1/menus?location=13&date={D}&meal=lunch&per_page=50&page=1").get_json()
    p2 = client.get(f"/api/v1/menus?location=13&date={D}&meal=lunch&per_page=50&page=2").get_json()
    assert len(p1["items"]) == 50 and p1["total"] == 335
    key = lambda i: (i["id"], i["station"])  # noqa: E731 - a dish can sit under two stations
    assert not {key(i) for i in p1["items"]} & {key(i) for i in p2["items"]}
    hp = client.get(f"/api/v1/menus?location=13&date={D}&meal=lunch&tag=high_protein&per_page=200").get_json()
    assert hp["total"] > 0 and all(i["nutrition"]["protein_g"] >= 20 for i in hp["items"])
    lo = client.get(f"/api/v1/menus?location=13&date={D}&meal=lunch&kcal_max=100&per_page=200").get_json()
    assert all(i["nutrition"]["calories"] <= 100 for i in lo["items"])
    srt = client.get(f"/api/v1/menus?location=04&date={D}&meal=lunch&sort=kcal_desc").get_json()["items"]
    kc = [i["nutrition"]["calories"] for i in srt if i["nutrition"]["calories"] is not None]
    assert kc == sorted(kc, reverse=True)


@pytest.mark.parametrize("query, status", [
    ("", 400), ("location=99", 400), ("location=04&date=12-02-2026", 400), ("location=04&date=2026-12-02&meal=brunch", 404),
    ("location=04&date=2026-12-02&per_page=1000", 400), ("location=04&date=2026-12-02&page=0", 400),
    ("location=04&date=2026-12-02&sort=evil", 400), ("location=04&date=2026-12-02&kcal_min=-5", 400),
])
def test_menu_validation(client, query, status):
    r = client.get(f"/api/v1/menus?{query}")
    assert r.status_code == status and "error" in r.get_json()


def test_no_data_day(client):
    r = client.get("/api/v1/menus?location=03&date=2026-12-25").get_json()
    assert r["items"] == [] and r["message"] and r["nearest_dates"] == [D]


def test_auth_required(client):
    for method, url in [("get", "/api/v1/log"), ("post", "/api/v1/log"), ("patch", "/api/v1/log/1"),
                        ("delete", "/api/v1/log/1"), ("get", "/api/v1/summary"), ("get", "/api/v1/me")]:
        r = getattr(client, method)(url)
        assert r.status_code == 401, url
    assert client.get("/api/v1/log", headers=auth("nope")).status_code == 401


def test_login_errors(client):
    signup(client)
    assert client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "wrong"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "nobody@x.com", "password": "x"}).status_code == 401
    assert client.post("/api/v1/auth/login", data="not json").status_code == 400


def test_logging_updates_summary(client):
    signup(client)
    tok = api_token(client)
    item = first_item(client)
    kcal, prot = item["nutrition"]["calories"], item["nutrition"]["protein_g"]
    r = client.post("/api/v1/log", headers=auth(tok),
                    json={"food_item_id": item["id"], "servings": 2, "meal": "lunch", "date": D, "location": "04"})
    assert r.status_code == 201
    entry = r.get_json()
    assert entry["nutrition"]["calories"] == pytest.approx(round(2 * kcal), abs=1)
    day = client.get(f"/api/v1/summary?range=day&date={D}", headers=auth(tok)).get_json()
    assert day["totals"]["calories"] == pytest.approx(2 * kcal, abs=1)
    assert day["totals"]["protein_g"] == pytest.approx(2 * prot, abs=0.15)
    # edit servings -> totals follow
    client.patch(f"/api/v1/log/{entry['id']}", headers=auth(tok), json={"servings": 0.5})
    day = client.get(f"/api/v1/summary?range=day&date={D}", headers=auth(tok)).get_json()
    assert day["totals"]["calories"] == pytest.approx(0.5 * kcal, abs=1)
    week = client.get(f"/api/v1/summary?range=week&date={D}", headers=auth(tok)).get_json()
    assert len(week["series"]) == 7 and week["days_logged"] == 1
    # delete -> back to zero
    assert client.delete(f"/api/v1/log/{entry['id']}", headers=auth(tok)).status_code == 204
    assert client.get(f"/api/v1/summary?range=day&date={D}", headers=auth(tok)).get_json()["totals"]["calories"] == 0


def test_custom_food(client):
    signup(client)
    tok = api_token(client)
    r = client.post("/api/v1/log", headers=auth(tok),
                    json={"custom": {"name": "Protein bar", "calories": 210, "protein_g": 20}, "meal": "snack",
                          "servings": 1, "date": D})
    assert r.status_code == 201 and r.get_json()["name"] == "Protein bar"
    log = client.get(f"/api/v1/log?date={D}", headers=auth(tok)).get_json()
    assert log["totals"]["calories"] == 210 and log["incomplete"]["carbs_g"] == 1 and log["entry_count"] == 1


@pytest.mark.parametrize("payload", [
    {"food_item_id": 1, "servings": 0, "meal": "lunch"},
    {"food_item_id": 1, "servings": 50, "meal": "lunch"},
    {"food_item_id": 1, "servings": "x", "meal": "lunch"},
    {"food_item_id": 1, "servings": 1, "meal": "brunch"},
    {"food_item_id": 999999, "servings": 1, "meal": "lunch"},
    {"food_item_id": "1", "servings": 1, "meal": "lunch"},
    {"servings": 1, "meal": "lunch"},
    {"custom": {"name": ""}, "meal": "snack"},
    {"custom": {"name": "x", "calories": -5}, "meal": "snack"},
    {"custom": {"name": "x", "calories": True}, "meal": "snack"},
    {"food_item_id": 1, "servings": 1, "meal": "lunch", "date": "yesterday"},
])
def test_log_validation(client, payload):
    signup(client)
    tok = api_token(client)
    r = client.post("/api/v1/log", headers=auth(tok), json=payload)
    assert r.status_code == 400, r.get_json()


def test_users_cannot_touch_each_others_logs(client):
    signup(client, "a@example.com")
    client.post("/logout")
    signup(client, "b@example.com")
    ta, tb = api_token(client, "a@example.com"), api_token(client, "b@example.com")
    item = first_item(client)
    eid = client.post("/api/v1/log", headers=auth(ta), json={"food_item_id": item["id"], "servings": 1,
                                                             "meal": "lunch", "date": D}).get_json()["id"]
    assert client.get(f"/api/v1/log?date={D}", headers=auth(tb)).get_json()["entries"] == []
    assert client.patch(f"/api/v1/log/{eid}", headers=auth(tb), json={"servings": 3}).status_code == 404
    assert client.delete(f"/api/v1/log/{eid}", headers=auth(tb)).status_code == 404
    assert client.get(f"/api/v1/log?date={D}", headers=auth(ta)).get_json()["entries"][0]["servings"] == 1


def test_logout_revokes_token(client):
    signup(client)
    tok = api_token(client)
    assert client.post("/api/v1/auth/logout", headers=auth(tok)).status_code == 200
    assert client.get("/api/v1/me", headers=auth(tok)).status_code == 401


def test_expired_token(client, app):
    from app import db
    from app.models import ApiToken, utcnow

    signup(client)
    tok = api_token(client)
    with app.app_context():
        t = db().query(ApiToken).one()
        t.expires_at = utcnow() - dt.timedelta(seconds=1)
        db().commit()
    assert client.get("/api/v1/me", headers=auth(tok)).status_code == 401


def test_token_is_stored_hashed(client, app):
    from app import db
    from app.models import ApiToken

    signup(client)
    tok = api_token(client)
    with app.app_context():
        assert db().query(ApiToken).one().token_hash != tok


def test_plate_endpoint(client):
    r = client.get(f"/api/v1/plate?location=13&date={D}&meal=lunch&protein=60&kcal=900")
    body = r.get_json()
    assert r.status_code == 200 and body["meets_protein"] and body["protein_g"] >= 60 and body["items"]
    assert client.get(f"/api/v1/plate?location=13&date={D}&meal=lunch").status_code == 400
    assert client.get(f"/api/v1/plate?location=13&date={D}&meal=lunch&protein=1000").status_code == 400
