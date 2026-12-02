"""Shared fixtures: an app on a temp SQLite DB, loaded from the real fixture day (no network)."""

from pathlib import Path

import pytest

from scraper.config import load_config
from scraper.navigator import OfflineSource
from scraper.run import FIXTURE_DATE, scrape_day
from scraper.storage import LabelStore, write_day

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory):
    """data/ layout (menus/2026-12-02.json + labels.json) built from the saved FoodPro pages."""
    d = tmp_path_factory.mktemp("data")
    labels = LabelStore(d / "labels.json")
    day, _ = scrape_day(OfflineSource(FIX), FIXTURE_DATE, load_config(), labels, max_new_labels=1000)
    write_day(day, d / "menus")
    labels.save()
    return d


@pytest.fixture()
def app(tmp_path, data_dir):
    from app import create_app

    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test",
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'test.sqlite3').as_posix()}",
        "DATA_DIR": data_dir,
        "SYNC_URL": "",
        "WTF_CSRF_ENABLED": False,
    })
    yield app


@pytest.fixture()
def csrf_app(tmp_path, data_dir):
    from app import create_app

    return create_app({"TESTING": True, "SECRET_KEY": "test", "DATA_DIR": data_dir, "SYNC_URL": "",
                       "DATABASE_URL": f"sqlite:///{(tmp_path / 'csrf.sqlite3').as_posix()}"})


def signup(client, email="a@example.com", password="password123"):
    return client.post("/signup", data={"email": email, "password": password, "confirm": password},
                       follow_redirects=True)


def api_token(client, email="a@example.com", password="password123") -> str:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["token"]
