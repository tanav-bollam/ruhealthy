# Architecture

```
FoodPro portal (Rutgers Dining)                         GitHub repo
  pickmenu.aspx  (menu per hall/date/meal)                data/menus/YYYY-MM-DD.json
  nutRpt.aspx    (POST: whole meal's nutrition)   ──▶    data/labels.json
  label.aspx     (ingredients + allergens)                    │
        ▲                                                     │ raw.githubusercontent.com
        │ scraper.run, daily (Actions: scrape.yml)            │ (RUHEALTHY_SYNC_URL) or the
        │ canary first, then scrape, tests, commit            │ copy baked into the image
                                                              ▼
                                    Flask app ── app.services.sync.ingest_day ──▶ SQLite / Postgres
                                      │  HTML pages (Jinja + Pico.css + Chart.js)
                                      │  /api/v1 JSON (bearer tokens)
                                      └─ PWA: manifest + service worker (menus cached offline)
```

## Scraper (`scraper/`)

No Flask dependency; runs in Actions with only `requirements-dev.txt`.

- `navigator.py`: `PoliteHTTP` (User-Agent, ≥ 1.5 s spacing, retries with 2/4/8 s backoff, cookie jar cleared
  after every request because FoodPro's cart cookie grows until requests fail with 400), `LiveSource`
  (raw-HTML cache in `data/cache/`), and `OfflineSource` over `tests/fixtures/`.
- `parsers.py`: pure functions from HTML to models. They raise `StructureError` when the page shape is wrong,
  so a site redesign fails the run instead of committing empty menus.
- `models.py`: Pydantic models. A nutrient is a number ≥ 0 or `None` (the portal's dashes); never 0 for unknown.
- `run.py`: for each hall, find the meal tabs (one request each), then post the whole meal to `nutRpt.aspx`
  in a single request. It fetches labels only for recipes not yet in `data/labels.json`, capped per run,
  and writes the day file. It exits 1 if any hall has no items or a structure check fails.
- `storage.py`: the day file keeps each dish once in a `foods` map; meals refer to keys. It writes one
  dish per line so a day-to-day `git diff` reads as a list of menu changes. Ingredients live once per recipe in `labels.json`.
- `canary.py`: a 7-request check that separates "site changed" (fail) from "hall closed" (note).

## Web app (`app/`)

- `models.py`: SQLAlchemy 2.0 tables:
  - `locations`, `menu_days` (hall × date × meal), `menu_entries` (dish × station × position)
  - `food_items`: unique by recipe and portion; updated, never deleted, so old log entries keep their nutrition
  - `users`, `api_tokens` (SHA-256 of the token), `custom_foods`, `log_entries`, `scrape_status`
- `services/sync.py`: ingests a day file. It replaces that hall's menus for the date and upserts dishes;
  an older file never overwrites newer dish data.
- `services/nutrition.py`: servings × per-serving values. Sums carry a count of entries that were missing
  each nutrient, so the UI can say "incomplete" instead of showing a silently low total. Rounding happens once, at display.
- `services/plate_builder.py`: 0/1 knapsack DP over whole grams of protein (each dish rounded down, the target
  rounded up, so a plate shown as meeting the target really does) that minimises calories with at most N dishes.
  It's tested against brute force on random menus and never does worse than greedy.
- `views.py`, `auth.py`, `api.py`: pages, accounts (Flask-Login, Flask-WTF CSRF on every form) and the JSON API
  (CSRF-exempt, bearer tokens).
- Security headers: strict CSP with no inline script or style (chart data travels as
  `<script type="application/json">`), `X-Frame-Options: DENY`, and same-site cookies.
- Privacy: the only usage signal stored is each user's `last_active_on` date (for the About page counts).
  There are no analytics and no IP logs.

## Charts

Each chart answers one question:

- goal progress: meters against the user's own goals; no goal means no meter;
- where today's calories come from: a segmented bar with labels and a legend;
- the trend: one measure per chart, with a dashed goal line and a table view.

Series colors were checked with a palette validator in light and dark mode. Every chart has labels or a
table, so color is never the only cue.

## Scheduling and data flow

`scrape.yml` runs daily at 10:30 UTC and on demand with a date input. It runs the canary, scrapes today,
runs the parser tests, and commits `data/` only if something changed. A failed run means the site changed or a hall
had no items; the job log and the uploaded `logs/scrape.log` say which. The app pulls yesterday through
two days ahead from `RUHEALTHY_SYNC_URL` every `RUHEALTHY_SYNC_MINUTES` in one background thread. Gunicorn runs a
single worker with threads, so that thread runs once.
