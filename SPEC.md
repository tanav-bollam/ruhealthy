# SPEC: RUHealthy, a Rutgers Dining Hall Nutrition Tracker

> Give this file to Claude Code as `SPEC.md` at the root of a new, empty repo.
> Build it **one phase at a time** (see "Build Phases"). Stop after each phase, run it, and show the output.

## 1. What we are building

RUHealthy is a web app (plus an iOS prototype) for Rutgers students. They browse today's dining hall menus with full nutrition facts, log what they eat with one tap, and see their daily and weekly nutrition totals. A **scheduled scraper running on GitHub Actions** keeps the menu data fresh automatically.

### The demo (what someone sees in 60 seconds)
1. Open the site and pick **Busch / Livingston / Neilson / The Atrium**, then Breakfast / Lunch / Dinner. Today's menu appears, grouped by station, with calories / protein / carbs / fat per serving.
2. Filter: "high protein", "vegetarian", "under 400 kcal". Sort by protein per calorie.
3. Tap **+** on items, choose servings (0.5, 1, 1.5, 2…), and they appear in **Today's Log**.
4. The dashboard shows today's macro totals vs the student's own goals (rings/bars), a macro split pie, and a 7-day trend chart.
5. A "Build a plate" helper suggests a combination from the current menu that meets a protein target.
6. On iPhone, the SwiftUI prototype shows the same menu and logging through the Flask JSON API.
7. The repo's Actions tab shows the scraper running on its schedule and committing fresh menu data.

## 2. Tech stack (all free / open source)

| Concern | Choice |
|---|---|
| Scraping | **Selenium** (headless Chrome) for JS/ASP.NET postback pages + **BeautifulSoup** for parsing; `requests` where pages are plain HTML |
| Scheduling | **GitHub Actions** `schedule:` cron (free for public repos) |
| Database | **SQLite3** (via SQLAlchemy or plain `sqlite3`) |
| Backend | **Flask** (Blueprints, Flask-Login for auth, Flask-WTF/CSRF) |
| Frontend | Jinja templates + vanilla JavaScript + **Chart.js**; CSS with Pico.css or hand-written |
| iOS | **SwiftUI** app (needs a Mac with Xcode, which is free; a free Apple ID can run it on your own phone) |
| Tests | pytest, pytest-flask; HTML fixtures for scraper tests |
| Hosting | Free tier, e.g. **PythonAnywhere** or **Render** (confirm current free limits); always runnable locally |
| Container | Dockerfile + docker-compose |

## 3. Data source and scraping

Rutgers Dining publishes daily menus with nutrition facts. Start from `https://food.rutgers.edu/` ("What's on the Menu"). Menus and nutrition labels appear to be served from a FoodPro-style portal, e.g. `https://menuportal23.dining.rutgers.edu/FoodPronet/…` (`pickmenu.aspx`, `label.aspx`).

> **Claude Code: do this first, before writing the scraper:**
> 1. Open the site manually (Selenium with screenshots) and map the real navigation: location → date → meal → item list → per-item nutrition label. Write the URLs, query params, form fields (ASP.NET `__VIEWSTATE` etc.) and the HTML structure to `docs/SCRAPING_NOTES.md`.
> 2. Read `robots.txt` and the site terms. Scrape politely: identify the bot with a User-Agent and contact email, wait ≥ 1 s between requests, run at most a few times per day, and cache aggressively.
> 3. Save real HTML pages into `tests/fixtures/` so parsers can be tested offline.
> 4. If the URLs above no longer work, find the current menu system and update this section.

Scraper requirements (`scraper/`):
- Inputs: date (default today, America/New_York) and the list of locations from `config.yaml`.
- For each location × meal → stations → items, extract: `name, station, serving_size, calories, total_fat_g, sat_fat_g, carbs_g, fiber_g, sugar_g, protein_g, sodium_mg, cholesterol_mg`, plus allergen/dietary tags (vegetarian, vegan, contains nuts…) when the site provides them, and the ingredients text if available.
- Parsers are pure functions (`parse_menu(html) -> list[Item]`, `parse_label(html) -> Nutrition`) so they can be unit-tested on fixtures.
- Robustness: retries with backoff, a per-item timeout, "Nutritional Information is not available" handled as nulls (not crashes), and schema validation (pydantic). If a run returns 0 items for a location, fail loudly.
- Output: `data/menus/YYYY-MM-DD.json` (one file per day; easy to diff and replay) **and** an upsert into SQLite.
- `--offline` flag that parses fixture files instead of the network.

### GitHub Actions pipeline (`.github/workflows/scrape.yml`)
- Cron, e.g. daily at ~5:30 AM ET (cron runs in **UTC**, so convert; scheduled runs can be delayed by several minutes, which is fine). Also `workflow_dispatch` for manual runs.
- Steps: checkout → set up Python → install deps (Chrome is preinstalled on `ubuntu-latest`; confirm, otherwise use `browser-actions/setup-chrome`) → run the scraper → run the parser tests → commit `data/menus/*.json` if changed (`git-auto-commit-action` or plain git) → upload a run log artifact.
- The web app pulls new daily JSON from the repo (raw GitHub URL), either on a timer or on startup, and upserts it into its own SQLite. This decouples scraping from hosting: the free host never runs Selenium.
- A separate `ci.yml` runs tests on every push.

## 4. Data model (SQLite)

```
locations(id, name, campus)
menu_days(id, location_id, date, meal)                      -- unique(location_id, date, meal)
food_items(id, name_normalized, display_name, serving_size, nutrition fields…, tags_json, first_seen, last_seen)
menu_entries(id, menu_day_id, food_item_id, station)
users(id, email, password_hash, created_at, goal_kcal, goal_protein_g, goal_carbs_g, goal_fat_g, prefs_json)
log_entries(id, user_id, food_item_id, servings, meal, eaten_at, location_id)
custom_foods(id, user_id, name, nutrition fields…)          -- for non-dining-hall food
```
- `food_items` is deduplicated across days (the same dish recurs), so history and "favorites" work.
- Nutrition for a log entry = item nutrition × servings, computed in a single SQL view or service function.

## 5. Web app features (Flask)

Pages:
- **Menus**: location/date/meal pickers, items grouped by station, macro chips, filters (tags, kcal range, min protein), sort (protein/kcal, kcal, name). Days without data show a clear message.
- **Log**: today's entries grouped by meal; edit servings; delete; add custom food; "repeat yesterday's breakfast".
- **Dashboard**: totals vs the student's chosen goals, macro split pie, 7-day and 30-day trends (Chart.js), most-logged foods.
- **Build a plate**: a greedy or small-knapsack helper that picks items from the current menu to reach a user-chosen protein target while staying near a calorie target.
- **Account**: sign up / log in (Flask-Login, hashed passwords), set goals. Goals are user-entered; the app shows progress without judgment and doesn't push restrictive targets.
- **About / Data**: the last successful scrape time per location, plus a link to the Actions run.

JSON API (used by the JS frontend and the iOS app), under `/api/v1`:
- `GET /locations`, `GET /menus?location=&date=&meal=`, `GET /items/<id>`
- `POST /auth/login` (token-based for iOS), `GET/POST/PATCH/DELETE /log`, `GET /summary?range=day|week|month`
- Validate inputs, paginate where needed, apply CSRF to form posts and token auth to the API.

Demo/seed mode: `flask seed-demo` loads a committed week of real scraped JSON plus a demo user with sample logs, so the app looks complete during breaks when dining halls are closed.

## 6. iOS prototype (SwiftUI)

- Screens: Menu browser (location/meal pickers, list with macro chips), Item detail, Today's Log, Summary (Swift Charts).
- Talks to the Flask API; base URL configurable (localhost for the simulator, the deployed URL otherwise).
- `async/await` URLSession, `Codable` models, simple token storage in Keychain.
- README section: how to run in the Simulator, and on your own iPhone with a free Apple ID.
- If no Mac is available: make the web app an installable **PWA** (manifest + service worker) as the mobile fallback, and note it in the README.

## 7. Repo layout

```
ruhealthy/
  config.yaml
  scraper/{run.py,navigator.py,parsers.py,models.py,storage.py}
  app/
    __init__.py, models.py, auth.py, api.py, views.py, services/{nutrition.py,plate_builder.py,sync.py}
    templates/  static/{js,css}
  ios/RUHealthy/  (Xcode project)
  data/menus/YYYY-MM-DD.json
  tests/{fixtures/,test_parsers.py,test_api.py,test_nutrition.py,test_plate_builder.py}
  docs/{SCRAPING_NOTES.md,ARCHITECTURE.md}
  .github/workflows/{scrape.yml,ci.yml}
  Dockerfile, docker-compose.yml
  README.md
```

## 8. Testing

- Parser tests on saved fixtures (incl. a "nutrition not available" page and a page with missing fields).
- Nutrition math (servings × values, rounding), plate-builder correctness on small menus.
- API tests: auth required, users can't read each other's logs, input validation.
- A "scraper canary" job that alerts (fails visibly) if the site structure changes.

## 9. Build phases (stop after each)

1. **Recon:** explore the dining site, write `docs/SCRAPING_NOTES.md`, save fixtures.
2. **Parsers + models + tests** (offline, on fixtures).
3. **Live scraper** for one location/meal → JSON → SQLite; then all locations.
4. **GitHub Actions** scheduled workflow committing daily JSON.
5. **Flask app:** menus browser + filters, reading from SQLite; sync job pulling JSON.
6. **Auth + logging + dashboard charts.**
7. **JSON API + plate builder.**
8. **iOS SwiftUI prototype** (or PWA fallback).
9. **Seed/demo mode, Docker, deploy to a free host, README** with screenshots/GIF.

## 10. Acceptance criteria

- The scheduled workflow has run successfully on at least 3 consecutive days, with commits visible.
- A fresh clone + `docker compose up` + `flask seed-demo` gives a fully working demo with no internet access.
- Logging an item updates dashboard totals correctly (verified by test).
- The deployed URL works on a phone browser.

## 11. Resume alignment

- "Adopted by students across campus": keep an honest, privacy-respecting usage counter (registered users, weekly active users) and quote the real number.
- Be ready to explain: how you handled the ASP.NET postbacks, why scraping and hosting are decoupled through committed JSON, how you'd survive a site redesign (fixtures + canary), and rate-limiting/etiquette.

## 12. Stretch goals

- Allergen-safe mode that hides items containing selected allergens (always show a "verify with dining staff" note).
- Barcode scanning for packaged food via the free Open Food Facts API.
- Weekly email summary (free tier of an email API, or skip).
- Favorites + "your usual" quick-add.
