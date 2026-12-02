# RUHealthy

Rutgers–New Brunswick dining hall menus with nutrition facts, a food log, and a dashboard.
A scheduled GitHub Actions job reads the public Rutgers Dining menu portal once a day and commits
the day's menu as JSON; a small Flask app loads those files into SQLite (or Postgres) and serves
the menus, your log, charts, and a JSON API. It installs as a PWA on a phone.

Student project, not an official Rutgers service. Nutrition and allergen data come from Rutgers
Dining's labels and can be incomplete or change; always check with dining staff if you have an allergy.

| Menus (light) | Dashboard | Phone (dark) |
|---|---|---|
| ![Menus](docs/img/menus.png) | ![Dashboard](docs/img/dashboard.png) | ![Menus on a phone, dark mode](docs/img/menus_dark_mobile.png) |
| ![High-protein dishes ranked by protein per calorie](docs/img/menus_filtered.png) | ![Build a plate](docs/img/plate.png) | ![Dashboard on a phone, dark mode](docs/img/dashboard_dark_mobile.png) |

## What it does

- **Menus** for Busch, Livingston, Neilson and The Atrium by date and meal, grouped by station.
  Quick filters (high protein, under 400 kcal, vegetarian\*, vegan\*), calorie/protein ranges,
  an allergen-exclusion mode, and sorts including *protein per 100 kcal*.
  \* Diet tags are inferred from ingredient lists (the portal doesn't publish them) and are marked as such.
- **Item pages**: full nutrition facts, ingredients, allergens, and when the dish was last served.
  Values the portal leaves blank show as "—" and are never counted as zero.
- **Food log**: add from any menu in servings (¼ steps), edit, delete, "repeat yesterday's lunch",
  custom foods. **Dashboard**: today vs. your own goals (optional, never suggested), where
  today's calories come from, 7/30-day trends with a table view.
- **Build a plate**: pick a hall, meal and protein target; an exact search finds the combination of
  up to N dishes that reaches it with the fewest calories (and is tested against brute force).
- **JSON API** (`/api/v1`) with bearer tokens, for a native client. **PWA**: installable, menus work offline.

## Quick start

### Docker (no internet needed once the image is built)

```sh
docker compose up -d --build
docker compose exec web flask seed-demo     # demo@example.com / demo-password
# open http://localhost:8000
```

The image contains the committed week of real menus (`data/`), so it runs with networking switched
off; this was checked with `docker run --network none` (seed-demo, login, dashboard, menus and the API
all worked). Accounts live in the `instance` volume and survive restarts.

### Local (Python 3.12)

```sh
py -3.12 -m venv .venv                       # python3.12 -m venv .venv on macOS/Linux
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
set FLASK_APP=app:create_app                 # export FLASK_APP=app:create_app
.venv/Scripts/python.exe -m flask seed-demo
.venv/Scripts/python.exe -m flask run
.venv/Scripts/python.exe -m pytest -q        # 190 tests, no network
```

### Scraper

```sh
python -m scraper.run --date 2026-12-08      # live: writes data/menus/2026-12-08.json, data/labels.json, SQLite
python -m scraper.run --offline --db none    # from the saved pages in tests/fixtures (no network)
python -m scraper.canary                     # quick "did the site change?" check (7 requests)
```

The scraper identifies itself in its User-Agent, waits ≥ 1.5 s between requests, retries with
backoff, keeps no cookies, caches raw HTML, and fetches each recipe's ingredient label only once
(`data/labels.json`). Backfilling 2026-12-02 – 12-08 took 1,035 requests: 527 on the first day while
labels were empty, then 51–129 a day. That week has 11,864 menu rows, 954 distinct dishes and labels for
855 recipes. Details of the portal: [docs/SCRAPING_NOTES.md](docs/SCRAPING_NOTES.md).

## Configuration

All optional environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `RUHEALTHY_SECRET_KEY` | generated into `instance/secret_key` | session/CSRF key |
| `RUHEALTHY_DATABASE_URL` | `sqlite:///instance/ruhealthy.sqlite3` | or `postgres://…` (tested on Postgres 17) |
| `RUHEALTHY_SYNC_URL` | empty (use local `data/`) | raw GitHub URL of `data/` to pull fresh menus from |
| `RUHEALTHY_SYNC_MINUTES` | 180 | how often to pull |
| `RUHEALTHY_SEED_DEMO` | 0 | 1 = create the demo account at startup if missing |
| `RUHEALTHY_SECURE_COOKIES` | 0 | 1 on any HTTPS deploy |
| `RUHEALTHY_BEHIND_PROXY` | 0 | 1 when a host's proxy terminates TLS |
| `RUHEALTHY_GITHUB_REPO` | empty | `owner/ruhealthy`, links the About page to the scrape runs |

`config.yaml` holds the scraper settings; put a contact (repo URL or email) in `scraper.contact`
so Rutgers can reach whoever runs the bot.

## Deploying (free)

`render.yaml` is a Render Blueprint for a free Docker web service. On Render's free plan
(checked 2026-12-02) the service sleeps after 15 idle minutes and the disk is wiped on every
restart, so:

- **as a demo**, leave `RUHEALTHY_DATABASE_URL` empty: menus are in the image and the demo account is
  recreated at startup (`RUHEALTHY_SEED_DEMO=1`), but visitors' accounts don't last;
- **for real use**, point `RUHEALTHY_DATABASE_URL` at an external Postgres.

Set `RUHEALTHY_SYNC_URL` to `https://raw.githubusercontent.com/<owner>/ruhealthy/main/data` so the
deployed app picks up each day's scrape without redeploying.

## API

`Authorization: Bearer <token>` from `POST /api/v1/auth/login` (`{"email", "password"}`); tokens are
stored hashed and expire after 30 days. Errors are `{"error": "..."}` with a 4xx status.

| Method | Path | |
|---|---|---|
| POST | `/auth/login`, `/auth/logout` | get / revoke a token |
| GET | `/me` | account and goals |
| GET | `/locations` | dining halls |
| GET | `/menus?location=04&date=2026-12-08&meal=lunch` | items with nutrition; `q`, `station`, `tag`, `exclude`, `kcal_min`, `kcal_max`, `min_protein`, `sort`, `page`, `per_page` (≤ 200) |
| GET | `/items/<id>` | one dish with ingredients and allergens |
| GET | `/plate?location=13&date=…&meal=lunch&protein=60&kcal=900` | plate builder |
| GET/POST | `/log` | a day's entries and totals / add (`food_item_id` or `custom`, `servings`, `meal`, `date`) |
| PATCH/DELETE | `/log/<id>` | change servings or meal / remove |
| GET | `/summary?range=day\|week\|month&date=…` | totals, per-day series, daily averages |

## How it fits together

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Status

Built phase by phase from [SPEC.md](SPEC.md); see [PLAN.md](PLAN.md). A native SwiftUI client was not
built (no Mac available); the PWA covers phones. Not yet done, because these need the owner's accounts: pushing to
GitHub (which starts the daily workflow), and deploying.
