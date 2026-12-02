"""RUHealthy Flask app factory.

Config comes from environment variables (all optional):
  RUHEALTHY_SECRET_KEY   session/CSRF key (default: generated once into instance/secret_key)
  RUHEALTHY_DATABASE_URL SQLAlchemy URL (default: sqlite:///instance/ruhealthy.sqlite3)
  RUHEALTHY_DATA_DIR     folder with menus/ and labels.json (default: ./data)
  RUHEALTHY_SYNC_URL     raw GitHub URL of that folder, e.g.
                         https://raw.githubusercontent.com/<owner>/ruhealthy/main/data
  RUHEALTHY_SYNC_MINUTES how often to pull it (default 180; 0 = only at startup)
  RUHEALTHY_SEED_DEMO    1 = create the demo account at startup if missing (for demo deploys on ephemeral disks)
  RUHEALTHY_GITHUB_REPO  "<owner>/ruhealthy", for the About page's link to the scrape workflow
  RUHEALTHY_SECURE_COOKIES 1 = cookies only over HTTPS (set on any HTTPS deploy)
  RUHEALTHY_BEHIND_PROXY 1 = trust one proxy's X-Forwarded-For/Proto/Host (hosts that terminate TLS)
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import secrets
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, g
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect

from app.models import User, make_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("America/New_York")
csrf = CSRFProtect()
login_manager = LoginManager()
log = logging.getLogger(__name__)


def today() -> dt.date:
    return dt.datetime.now(TZ).date()


def _secret_key(instance: Path) -> str:
    if os.environ.get("RUHEALTHY_SECRET_KEY"):
        return os.environ["RUHEALTHY_SECRET_KEY"]
    path = instance / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        try:
            path.chmod(0o600)
        except OSError:
            pass
    return path.read_text().strip()


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__, instance_path=str(ROOT / "instance"))
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    app.config.update(
        SECRET_KEY=None,
        DATABASE_URL=os.environ.get("RUHEALTHY_DATABASE_URL")   # empty counts as unset
        or f"sqlite:///{(Path(app.instance_path) / 'ruhealthy.sqlite3').as_posix()}",
        DATA_DIR=Path(os.environ.get("RUHEALTHY_DATA_DIR") or ROOT / "data"),
        SYNC_URL=os.environ.get("RUHEALTHY_SYNC_URL", ""),
        SYNC_MINUTES=int(os.environ.get("RUHEALTHY_SYNC_MINUTES") or "180"),
        GITHUB_REPO=os.environ.get("RUHEALTHY_GITHUB_REPO", ""),
        SEED_DEMO=os.environ.get("RUHEALTHY_SEED_DEMO", "0") == "1",   # demo deploys on ephemeral disks
        LOAD_LOCAL_DATA=True,            # ingest DATA_DIR at startup if the DB has no menus
        API_TOKEN_DAYS=30,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("RUHEALTHY_SECURE_COOKIES", "0") == "1",
        REMEMBER_COOKIE_SAMESITE="Lax",
        WTF_CSRF_TIME_LIMIT=None,
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    if overrides:
        app.config.update(overrides)
    if not app.config["SECRET_KEY"]:
        app.config["SECRET_KEY"] = _secret_key(Path(app.instance_path))

    if os.environ.get("RUHEALTHY_BEHIND_PROXY") == "1":   # TLS ends at the host's proxy (Render etc.)
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    Session = make_sessionmaker(app.config["DATABASE_URL"])
    app.extensions["db_sessionmaker"] = Session

    @app.teardown_appcontext
    def _close_db(exc):  # noqa: ANN001
        s = g.pop("db", None)
        if s is not None:
            if exc is not None:
                s.rollback()
            s.close()

    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "info"

    @login_manager.user_loader
    def _load_user(user_id: str):  # noqa: ANN202
        return db().get(User, int(user_id))

    from app import api, auth, views
    app.register_blueprint(views.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(api.bp)
    csrf.exempt(api.bp)  # the API uses bearer tokens, not cookies (see app/api.py)

    from app.cli import register
    register(app)

    @app.context_processor
    def _globals():  # noqa: ANN202
        return {"today": today()}

    from flask import jsonify, render_template, request
    from werkzeug.exceptions import HTTPException

    @app.errorhandler(HTTPException)
    def _http_error(e: HTTPException):  # noqa: ANN202
        if request.path.startswith("/api/"):
            return jsonify(error=e.description or e.name), e.code
        return render_template("error.html", code=e.code, name=e.name, description=e.description), e.code

    @app.after_request
    def _headers(resp):  # noqa: ANN001, ANN202
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        return resp

    if app.config["LOAD_LOCAL_DATA"]:
        _load_local_if_empty(app)
    if app.config["SEED_DEMO"]:
        _seed_demo_if_missing(app)
    if app.config["SYNC_URL"]:
        _start_sync_thread(app)
    return app


def db():
    """Request-scoped SQLAlchemy session."""
    from flask import current_app

    if "db" not in g:
        g.db = current_app.extensions["db_sessionmaker"]()
    return g.db


def _load_local_if_empty(app: Flask) -> None:
    from sqlalchemy import func, select

    from app.models import MenuDay
    from app.services.sync import ingest_dir

    data = app.config["DATA_DIR"]
    if not (data / "menus").exists():
        return
    with app.extensions["db_sessionmaker"]() as s:
        if s.scalar(select(func.count()).select_from(MenuDay)):
            return
        loaded = ingest_dir(s, data)
        s.commit()
    if loaded:
        log.info("loaded %d local day files from %s", len(loaded), data)


def _seed_demo_if_missing(app: Flask) -> None:
    """RUHEALTHY_SEED_DEMO=1: make sure the demo account exists (a free host's disk is wiped on every restart)."""
    from sqlalchemy import select

    from app.cli import DEMO_EMAIL, seed_demo_user
    from app.models import User

    with app.extensions["db_sessionmaker"]() as s:
        if s.scalar(select(User.id).where(User.email == DEMO_EMAIL)) is None:
            n = seed_demo_user(s, today())
            s.commit()
            log.info("seeded demo user %s with %d log entries", DEMO_EMAIL, n)


def _start_sync_thread(app: Flask) -> None:
    """Pull yesterday..+2 days from SYNC_URL now and then every SYNC_MINUTES (daemon thread)."""
    from app.services.sync import pull_remote

    stop = threading.Event()

    def run() -> None:
        while True:
            try:
                d = today()
                with app.extensions["db_sessionmaker"]() as s:
                    got = pull_remote(s, app.config["SYNC_URL"], [d + dt.timedelta(days=i) for i in range(-1, 3)])
                    s.commit()
                log.info("sync pulled %s", got)
            except Exception:  # noqa: BLE001 - a failed pull must never take the site down
                log.exception("sync failed")
            if not app.config["SYNC_MINUTES"] or stop.wait(app.config["SYNC_MINUTES"] * 60):
                return

    threading.Thread(target=run, name="ruhealthy-sync", daemon=True).start()
    app.extensions["sync_stop"] = stop
