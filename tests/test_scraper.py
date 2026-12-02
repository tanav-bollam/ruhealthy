"""Scraper end to end on fixtures (no network), file round-trip, polite HTTP, and SQLite sync."""

import datetime as dt
import json
from pathlib import Path

import pytest
import requests
from sqlalchemy import func, select

from app.models import FoodItem, MenuDay, MenuEntry, ScrapeStatus, make_sessionmaker
from app.services.sync import ingest_day, ingest_dir
from scraper.config import load_config, meal_key, user_agent
from scraper.models import DayMenu
from scraper.navigator import OfflineSource, PoliteHTTP
from scraper.run import FIXTURE_DATE, main, scrape_day
from scraper.storage import LabelStore, dumps_day, load_day

FIX = Path(__file__).parent / "fixtures"
CFG = load_config()


@pytest.fixture(scope="module")
def offline_day(tmp_path_factory):
    labels = LabelStore(tmp_path_factory.mktemp("lab") / "labels.json")
    day, empty = scrape_day(OfflineSource(FIX), FIXTURE_DATE, CFG, labels, max_new_labels=1000)
    return day, empty, labels


def test_offline_scrape_counts(offline_day):
    day, empty, labels = offline_day
    assert empty == []
    assert day.item_count() == 1763
    assert {loc.num: day.item_count(loc.num) for loc in day.locations} == {
        "04": 306, "03": 153, "05": 151, "13": 1153}
    assert len(labels.data) == 16  # every label fixture whose recipe is on a menu


def test_meal_keys_normalised(offline_day):
    day = offline_day[0]
    atrium = next(loc for loc in day.locations if loc.num == "13")
    late = atrium.meals[-1]
    assert (late.meal, late.label) == ("late_night", "Late NIght")
    ldc = next(loc for loc in day.locations if loc.num == "03")
    assert ldc.meals[0].meal == "breakfast" and ldc.meals[0].items == []


def test_label_budget_respected(tmp_path):
    labels = LabelStore(tmp_path / "labels.json")
    scrape_day(OfflineSource(FIX), FIXTURE_DATE, CFG, labels, max_new_labels=3)
    assert len(labels.data) == 3


def test_location_and_meal_filters(tmp_path):
    day, _ = scrape_day(OfflineSource(FIX), FIXTURE_DATE, CFG, LabelStore(tmp_path / "l.json"),
                        locations=["05"], meals=["lunch"])
    assert [loc.num for loc in day.locations] == ["05"]
    assert [m.meal for m in day.locations[0].meals] == ["lunch"]


def test_file_round_trip(offline_day, tmp_path):
    day, _, labels = offline_day
    text = dumps_day(day)
    d = json.loads(text)                                   # valid JSON
    assert len(d["foods"]) == 557                          # each dish once
    back = load_day(d, labels.data)
    assert back.item_count() == day.item_count()
    a = [i.model_dump() for loc in day.locations for m in loc.meals for i in m.items]
    b = [i.model_dump() for loc in back.locations for m in loc.meals for i in m.items]
    assert a == b


def test_load_day_applies_late_labels(offline_day):
    day, _, labels = offline_day
    d = day.to_file()
    key = "130449*4"                                       # grilled vegetables
    d["foods"][key].update(label_fetched=False, allergens=[], tags=["carbon_low"])
    item = next(i for loc in load_day(d, labels.data).locations for m in loc.meals for i in m.items
                if f"{i.rec_num}*{i.portion}" == key)
    assert item.label_fetched and "vegan" in item.tags and "carbon_low" in item.tags


def test_cli_offline_writes_json_and_sqlite(tmp_path):
    db = f"sqlite:///{(tmp_path / 't.sqlite3').as_posix()}"
    rc = main(["--offline", "--out", str(tmp_path / "menus"), "--labels-file", str(tmp_path / "labels.json"),
               "--db", db])
    assert rc == 0
    assert (tmp_path / "menus" / "2026-12-02.json").exists()
    with make_sessionmaker(db)() as s:
        assert s.scalar(select(func.count()).select_from(MenuEntry)) == 1763
        assert s.scalar(select(func.count()).select_from(FoodItem)) == 557
        assert s.scalar(select(func.count()).select_from(ScrapeStatus)) == 4


def test_cli_fails_loudly_when_a_location_is_empty(tmp_path):
    empty_fix = tmp_path / "fix"
    empty_fix.mkdir()
    (empty_fix / "pickmenu_nodata.html").write_bytes((FIX / "pickmenu_nodata.html").read_bytes())
    labels = LabelStore(tmp_path / "l.json")
    day, empty = scrape_day(OfflineSource(empty_fix), FIXTURE_DATE, CFG, labels)
    assert empty == ["04", "03", "05", "13"] and day.item_count() == 0


def test_ingest_is_idempotent_and_replaces_a_date(offline_day, tmp_path):
    day = offline_day[0]
    Session = make_sessionmaker(f"sqlite:///{(tmp_path / 'i.sqlite3').as_posix()}")
    with Session() as s:
        ingest_day(s, day)
        ingest_day(s, day)
        s.commit()
        assert s.scalar(select(func.count()).select_from(MenuEntry)) == 1763
        assert s.scalar(select(func.count()).select_from(MenuDay)) == 14
        # A re-scrape of the same date without Busch's late meal drops that menu.
        smaller = day.model_copy(deep=True)
        smaller.locations[0].meals.pop()
        ingest_day(s, smaller)
        s.commit()
        assert s.scalar(select(func.count()).select_from(MenuDay)) == 13
        assert s.scalar(select(func.count()).select_from(FoodItem)) == 557  # dishes are never deleted


def test_food_items_dedupe_across_days(offline_day, tmp_path):
    day = offline_day[0]
    nxt = day.model_copy(deep=True)
    nxt.date = FIXTURE_DATE + dt.timedelta(days=1)
    Session = make_sessionmaker(f"sqlite:///{(tmp_path / 'd.sqlite3').as_posix()}")
    with Session() as s:
        ingest_day(s, day)
        ingest_day(s, nxt)
        s.commit()
        assert s.scalar(select(func.count()).select_from(FoodItem)) == 557
        f = s.scalar(select(FoodItem).where(FoodItem.rec_num == "150297"))
        assert (f.first_seen, f.last_seen) == (FIXTURE_DATE, nxt.date)


def test_ingest_dir(offline_day, tmp_path):
    day, _, labels = offline_day
    from scraper.storage import write_day
    write_day(day, tmp_path / "menus")
    labels.path = tmp_path / "labels.json"
    labels.save()
    Session = make_sessionmaker(f"sqlite:///{(tmp_path / 'x.sqlite3').as_posix()}")
    with Session() as s:
        assert ingest_dir(s, tmp_path) == ["2026-12-02"]
        s.commit()
        f = s.scalar(select(FoodItem).where(FoodItem.rec_num == "150297"))
        assert f.ingredients.startswith("STEAMED PORK WONTON")   # ingredients come from labels.json
        assert "contains_fish" in f.tags


# ---- polite HTTP ---------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, status: int, text: str = "ok"):
        self.status_code, self.text = status, text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


def test_polite_http_waits_retries_and_drops_cookies(monkeypatch):
    now = [0.0]
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        now[0] += s

    http = PoliteHTTP("UA/1", min_delay=1.5, sleep=sleep, clock=lambda: now[0])
    replies = iter([FakeResponse(500), FakeResponse(200, "page"), FakeResponse(200, "page2")])

    def fake_request(method, url, timeout, **kw):
        http.s.cookies.set("WebInaCartRecipes", "x" * 4000)
        return next(replies)

    monkeypatch.setattr(http.s, "request", fake_request)
    assert http.request("GET", "http://x") == "page"
    assert len(http.s.cookies) == 0
    assert 2 in sleeps                      # backoff after the 500
    http.request("GET", "http://x")
    assert sleeps[-1] == pytest.approx(1.5)  # minimum gap between requests
    assert http.s.headers["User-Agent"] == "UA/1"


def test_polite_http_gives_up(monkeypatch):
    http = PoliteHTTP("UA", sleep=lambda s: None, clock=lambda: 0.0)
    monkeypatch.setattr(http.s, "request", lambda *a, **k: FakeResponse(503))
    with pytest.raises(RuntimeError):
        http.request("GET", "http://x")


def test_config_helpers():
    assert meal_key(CFG, "Late NIght") == "late_night" and meal_key(CFG, "Brunch") == "brunch"
    cfg = {"scraper": {"user_agent": "Bot/1 (x)", "contact": "https://example.org"}}
    assert user_agent(cfg) == "Bot/1 (x; https://example.org)"
    assert DayMenu.model_fields["schema_version"].default == 1

