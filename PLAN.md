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
## Phase 9: Seed/demo, Docker, deploy, README

## Open questions for the owner
- `scraper.contact` in config.yaml: what contact (repo URL / email) to put in the bot's User-Agent?
- GitHub repo: create `ruhealthy` (public, for free Actions minutes) before Phase 4.
- FoodPro is no longer linked from food.rutgers.edu (students go to Nutrislice). It is live today, but consider emailing Rutgers Dining.
