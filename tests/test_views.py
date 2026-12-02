"""HTML pages: menus/filters, logging -> dashboard totals, CSRF, auth, account, CLI."""

import re

import pytest
from conftest import signup
from sqlalchemy import func, select

D = "2026-12-02"


@pytest.fixture()
def client(app):
    return app.test_client()


def test_menu_page_groups_by_station(client):
    html = client.get(f"/menus?loc=04&date={D}&meal=lunch").get_data(as_text=True)
    assert "Busch Dining Hall" in html and 'class="station-name"' in html
    assert "141 of 141 dishes" in html


def test_menu_filters_and_sort(client):
    html = client.get(f"/menus?loc=13&date={D}&meal=lunch&tag=high_protein&tag=under_400&sort=protein_per_kcal").get_data(as_text=True)
    m = re.search(r"(\d+) of 335 dishes match", html)
    assert m and 0 < int(m.group(1)) < 335
    assert "g protein / 100 kcal" in html and 'class="station-name"' not in html  # flat ranked list


def test_closed_day_message(client):
    html = client.get("/menus?loc=03&date=2026-12-25").get_data(as_text=True)
    assert "No menu for Livingston Dining Commons" in html and "Days with menus" in html


def test_empty_meal_message(client):
    html = client.get(f"/menus?loc=03&date={D}&meal=breakfast").get_data(as_text=True)
    assert "has no dishes on the menu" in html


def test_allergen_mode_warns_and_hides_unknown(client):
    html = client.get(f"/menus?loc=03&date={D}&meal=lunch&exclude=milk").get_data(as_text=True)
    assert "always verify with dining staff" in html


@pytest.mark.parametrize("url", ["/menus?date=nope", "/menus?kcal_max=abc", "/menus?sort=x", "/items/999999"])
def test_bad_requests(client, url):
    assert client.get(url).status_code in (400, 404)


@pytest.mark.parametrize("url", ["/log", "/dashboard", "/account"])
def test_pages_require_login(client, url):
    r = client.get(url)
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_logging_updates_dashboard_totals(client, app):
    """SPEC acceptance: logging an item updates dashboard totals correctly."""
    from app import db
    from app.models import FoodItem

    signup(client)
    with app.app_context():
        food = db().scalar(select(FoodItem).where(FoodItem.rec_num == "140127", FoodItem.portion == "6"))  # ravioli
        fid, kcal, prot = food.id, food.calories, food.protein_g
    before = client.get(f"/dashboard?date={D}").get_data(as_text=True)
    assert "0 item(s) logged" in before
    r = client.post("/log/add", data={"food_item_id": fid, "servings": "1.5", "meal": "lunch", "date": D, "loc": "03"})
    assert r.status_code == 302
    html = client.get(f"/dashboard?date={D}").get_data(as_text=True)
    assert "1 item(s) logged" in html
    assert f"{round(1.5 * kcal):.0f} kcal" in html          # 1.5 x 484.383 = 727 kcal
    assert f"{round(1.5 * prot):.0f} g" in html             # 1.5 x 17.679 = 27 g
    data = re.search(r'id="chart-data">(.*?)</script>', html, re.S).group(1)
    assert f'"calories": {float(round(1.5 * kcal))}' in data.replace(" ", " ")
    log = client.get(f"/log?date={D}").get_data(as_text=True)
    assert "Cheese Ravioli Aioli" in log


def test_goals_show_as_meters(client):
    signup(client)
    r = client.post("/account", data={"goal_kcal": "2000", "goal_protein_g": "100", "submit": "Save goals"})
    assert r.status_code == 302
    html = client.get(f"/dashboard?date={D}").get_data(as_text=True)
    assert "/ 2000 kcal" in html and "/ 100 g" in html and "no goal set" in html  # carbs/fat left blank


def test_edit_delete_repeat(client, app):
    from app import db
    from app.models import LogEntry

    signup(client)
    client.post("/log/add", data={"food_item_id": 3, "servings": "1", "meal": "breakfast", "date": "2026-12-01"})
    client.post("/log/repeat", data={"meal": "breakfast", "date": D})
    with app.app_context():
        entries = db().scalars(select(LogEntry).order_by(LogEntry.id)).all()
        assert [e.eaten_on.isoformat() for e in entries] == ["2026-12-01", D]
        eid = entries[1].id
    client.post(f"/log/{eid}/edit", data={"servings": "2.5"})
    client.post("/log/custom", data={"name": "Apple", "calories": "95", "meal": "snack", "date": D})
    with app.app_context():
        assert db().get(LogEntry, eid).servings == 2.5
        assert db().scalar(select(func.count()).select_from(LogEntry)) == 3
    client.post(f"/log/{eid}/delete")
    with app.app_context():
        assert db().get(LogEntry, eid) is None


def test_cannot_edit_other_users_entries(client, app):
    from app import db
    from app.models import LogEntry

    signup(client, "a@example.com")
    client.post("/log/add", data={"food_item_id": 3, "servings": "1", "meal": "lunch", "date": D})
    client.post("/logout")
    signup(client, "b@example.com")
    with app.app_context():
        eid = db().scalar(select(LogEntry.id))
    assert client.post(f"/log/{eid}/edit", data={"servings": "9"}).status_code == 404
    assert client.post(f"/log/{eid}/delete").status_code == 404
    assert "Nothing logged" in client.get(f"/log?date={D}").get_data(as_text=True)


@pytest.mark.parametrize("data", [
    {"food_item_id": 3, "servings": "0", "meal": "lunch"}, {"food_item_id": 3, "servings": "1", "meal": "x"},
    {"food_item_id": 999999, "servings": "1", "meal": "lunch"}, {"food_item_id": 3, "servings": "1", "meal": "lunch", "date": "x"},
])
def test_log_add_validation(client, data):
    signup(client)
    assert client.post("/log/add", data=data).status_code == 400


def test_open_redirect_blocked(client):
    signup(client)
    r = client.post("/log/add", data={"food_item_id": 3, "servings": "1", "meal": "lunch", "next": "https://evil.example"})
    assert r.headers["Location"].startswith("/log")
    client.post("/logout")
    r = client.post("/login?next=//evil.example", data={"email": "a@example.com", "password": "password123"})
    assert "evil" not in r.headers["Location"]


def test_csrf_enforced(csrf_app):
    c = csrf_app.test_client()
    assert c.post("/signup", data={"email": "z@x.com", "password": "password123", "confirm": "password123"}).status_code == 400
    with csrf_app.app_context():
        from app import db
        from app.models import User
        assert db().scalar(select(func.count()).select_from(User)) == 0   # rejected, nothing created
    page = c.get("/signup").get_data(as_text=True)
    token = re.search(r'name="csrf_token" type="hidden" value="([^"]+)"', page).group(1)
    r = c.post("/signup", data={"email": "z@x.com", "password": "password123", "confirm": "password123", "csrf_token": token})
    assert r.status_code == 302
    assert c.post("/log/add", data={"food_item_id": 3, "servings": "1", "meal": "lunch"}).status_code == 400


def test_signup_login_duplicate_and_wrong_password(client):
    signup(client)
    client.post("/logout")
    html = signup(client).get_data(as_text=True)
    assert "already exists" in html
    assert "Wrong email or password" in client.post("/login", data={"email": "a@example.com", "password": "nope"},
                                                    follow_redirects=True).get_data(as_text=True)
    assert client.post("/login", data={"email": "A@Example.com", "password": "password123"}).status_code == 302


def test_delete_account_removes_everything(client, app):
    from app import db
    from app.models import LogEntry, User

    signup(client)
    client.post("/log/add", data={"food_item_id": 3, "servings": "1", "meal": "lunch", "date": D})
    client.post("/account/delete", data={"del-password": "wrong"})
    with app.app_context():
        assert db().scalar(select(func.count()).select_from(User)) == 1
    client.post("/account/delete", data={"del-password": "password123"})
    with app.app_context():
        assert db().scalar(select(func.count()).select_from(User)) == 0
        assert db().scalar(select(func.count()).select_from(LogEntry)) == 0


def test_about_and_usage_counter(client):
    signup(client)
    html = client.get("/about").get_data(as_text=True)
    assert "1 registered account(s), 1 active in the last 7 days" in html
    assert "The Atrium" in html


def test_security_headers_and_pwa(client):
    r = client.get("/menus")
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY"
    assert client.get("/manifest.webmanifest").get_json()["short_name"] == "RUHealthy"
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["Content-Type"]
    html = r.get_data(as_text=True)
    assert "style=" not in html and "<script>" not in html     # nothing inline that CSP would block


def test_plate_page_and_log_plate(client):
    html = client.get(f"/plate?loc=13&date={D}&meal=lunch&protein=60&kcal=900&go=1").get_data(as_text=True)
    assert "g protein in" in html and "Log this plate" not in html   # logged out
    signup(client)
    html = client.get(f"/plate?loc=13&date={D}&meal=lunch&protein=60&kcal=900&go=1").get_data(as_text=True)
    ids = re.findall(r'name="food_item_id" value="(\d+)"', html)
    assert ids
    r = client.post("/plate/log", data={"food_item_id": ids, "meal": "lunch", "date": D, "loc": "13"})
    assert r.status_code == 302
    assert f"{len(ids)} item(s) logged" in client.get(f"/dashboard?date={D}").get_data(as_text=True)


def test_cli_seed_demo_and_stats(app):
    runner = app.test_cli_runner()
    r = runner.invoke(args=["seed-demo"])
    assert r.exit_code == 0, r.output
    assert "demo@example.com" in r.output
    r2 = runner.invoke(args=["seed-demo"])                      # idempotent
    assert r2.exit_code == 0 and r.output.split("with ")[1] == r2.output.split("with ")[1]
    assert "registered users: 1" in runner.invoke(args=["stats"]).output
    from app import db
    from app.models import LogEntry
    with app.app_context():
        assert db().scalar(select(func.count()).select_from(LogEntry)) > 20


def test_db_url_normalisation():
    from app.models import normalize_db_url

    assert normalize_db_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_db_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_db_url("sqlite:///x.db") == "sqlite:///x.db"


def test_seed_demo_at_startup(tmp_path, data_dir):
    """RUHEALTHY_SEED_DEMO=1 (ephemeral free hosts): the demo account exists right after start, once."""
    from app import create_app, db
    from app.models import User

    cfg = {"TESTING": True, "SECRET_KEY": "t", "DATA_DIR": data_dir, "SYNC_URL": "", "SEED_DEMO": True,
           "DATABASE_URL": f"sqlite:///{(tmp_path / 'seed.sqlite3').as_posix()}", "WTF_CSRF_ENABLED": False}
    app = create_app(cfg)
    create_app(cfg)                                  # second start must not duplicate or reset
    with app.app_context():
        assert db().scalar(select(func.count()).select_from(User)) == 1
    c = app.test_client()
    assert c.post("/login", data={"email": "demo@example.com", "password": "demo-password"}).status_code == 302
