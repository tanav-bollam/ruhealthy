# PLAN

## Phase 1: Recon (done 2026-12-02)
- [x] Map the live site: landing → location → date → meal → items → label; form POST for the meal report (`docs/SCRAPING_NOTES.md`)
- [x] robots.txt + etiquette: FoodPro has none (404); Nutrislice API disallows all → not used; polite UA, 1.5 s delay, cookie-less
- [x] Confirm the locationNum → hall mapping (04/03/05/13) against Rutgers' own dining-hall descriptions
- [x] Find the efficient path: `nutRpt.aspx` gives per-item nutrition for a whole meal in one POST (rows keyed by recipe number)
- [x] Save real fixtures: 14 menu pages, 13 reports, 16 labels (incl. not-available + missing fields), no-data page, next-day page
- [x] Selenium screenshots of every step (`docs/img/recon/`)
- [x] Fixture coverage tests (`tests/test_fixtures.py`)
- Found and handled: cart-cookie 400s, QTY=0 empty reports, fractional portions, `Late NIght` tab typo, empty LDC breakfast

## Phase 2: Parsers + models + tests (offline) (done)
- `scraper/models.py`: pydantic `Item`, `Nutrition`, `Label`, `MenuDay` (None for dashes; non-negative numbers)
- `scraper/parsers.py`: `parse_meal_tabs`, `parse_menu(html) -> list[Item]` (station from preceding h3, carbon tag, recnum/portion),
  `parse_report(html) -> dict[recnum*portion, Nutrition]`, `parse_label(html) -> Label` (nutrition, ingredients, allergens, not-available)
- Merge: menu items + report nutrition + cached label extras → day JSON schema (documented in docs/)
- Diet tags inferred from ingredients/allergens, marked `inferred` (vegetarian/vegan); allergen list from labels
- Tests on every fixture, incl. not-available, dashes, fractional portion, empty meal, no-data page

## Phase 3: Live scraper → JSON → SQLite (done)
## Phase 4: GitHub Actions (scheduled scrape + canary + ci.yml) (written; runs once pushed)
## Phase 5: Flask menus browser + sync job (done)
## Phase 6: Auth + logging + dashboard charts (done)
## Phase 7: JSON API + plate builder (done)
## Phase 8: PWA fallback (done: installable PWA, offline menus; SwiftUI not built, no Mac)
## Phase 9: Seed/demo, Docker, deploy, README (done locally; deploy needs the owner)
- `flask seed-demo`, Dockerfile + docker-compose (gunicorn), render.yaml, README with screenshots, docs/ARCHITECTURE.md
- Postgres supported via RUHEALTHY_DATABASE_URL (app tests pass on Postgres 17 with RUHEALTHY_TEST_PG)

## Acceptance criteria (SPEC)
- [ ] Scheduled workflow green 3 consecutive days: needs the repo pushed to GitHub (workflow written; the
      same scrape ran locally for 7 days, all exit 0; live canary passes)
- [x] Fresh clone + `docker compose up` + `flask seed-demo` works with no internet (checked with `--network none`)
- [x] Logging an item updates dashboard totals: `tests/test_views.py::test_logging_updates_dashboard_totals`
- [ ] Deployed URL works on a phone: needs the owner to deploy (render.yaml ready); mobile layout checked
      in headless Chrome at 412 px, light and dark

## Open questions for the owner
- `scraper.contact` in config.yaml: what contact (repo URL / email) to put in the bot's User-Agent?
- GitHub repo: create `ruhealthy` (public, for free Actions minutes) and push; the daily workflow starts then.
- License: none chosen yet (vendored Pico.css and Chart.js are MIT, licenses in app/static/vendor/).
- FoodPro is no longer linked from food.rutgers.edu (students go to Nutrislice). It is live today, but consider emailing Rutgers Dining.
