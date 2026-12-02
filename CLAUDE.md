# CLAUDE.md: ruhealthy

RUHealthy: Rutgers dining hall nutrition tracker. A scheduled scraper (GitHub Actions) commits daily menu JSON → a Flask app
syncs it into SQLite → students browse menus, log food, and see dashboards. Also a JSON API for a SwiftUI (or PWA) client.
Full spec: `SPEC.md`. Phase checklist: `PLAN.md`. Site facts: `docs/SCRAPING_NOTES.md`. Everything is free/open source.

## Commands (Windows; venv `.venv`, Python 3.12)
- Setup: `py -3.12 -m venv .venv && .venv/Scripts/python.exe -m pip install -r requirements-dev.txt` (+ `requirements-recon.txt` for Selenium screenshots)
- Test: `.venv/Scripts/python.exe -m pytest -q`
- Recapture fixtures (live site, ~30 requests, ~1 min): `.venv/Scripts/python.exe scripts/capture_fixtures.py`
  (`--labels-only` re-fetches only labels; `--date MM/DD/YYYY`). Then run `scripts/fixture_stats.py` and update the numbers in SCRAPING_NOTES.
- Recon screenshots (headless Chrome via Selenium Manager): `.venv/Scripts/python.exe scripts/recon_screenshots.py`

## Source facts (verified 2026-12-02; re-verify before depending on them)
- FoodPro portal `https://menuportal23.dining.rutgers.edu/FoodPronet/`: plain GET pages + one form POST, **no __VIEWSTATE**.
- Locations: 04 Busch, 03 Livingston, 05 Neilson, 13 The Atrium (`config.yaml`).
- `nutRpt.aspx` POST (`recipe=RECNUM*PORTION*CC` + `QTY=1` per item) = whole meal's nutrition in one request; labels only for ingredients/allergens.
- Missing values are dashes (`- - - - -` in reports, `- - - g` on labels) → None, never 0.
- Do NOT use Nutrislice (`rutgers.api.nutrislice.com` robots `Disallow: /`; UI requires accepting ToS).

## Conventions
- Scraping etiquette is non-negotiable: identify via User-Agent, ≥ 1.5 s between requests, retries with backoff, **cookie-less**
  (FoodPro's cart cookies grow until requests 400), cache raw HTML, a few runs per day at most.
- Never send the owner's personal details (email, name) to outside services; `scraper.contact` in config.yaml is theirs to fill in.
- Parsers are pure functions over HTML strings, tested on `tests/fixtures/` (real pages; never hand-edit them; `manifest.json` records URLs).
- Dates: America/New_York. Meal keys: breakfast, lunch, dinner, late_night (site tab text mapped in config.yaml).
- Every number in docs must come from a script that was run. Verify external URLs with a live request before depending on them.
- Goals are user-entered; the UI shows progress without judgment and never pushes restrictive targets.
- Build one phase at a time; stop after each, run it, show output. Commit after each phase as
  `Tanav Bollam <161144674+tanav-bollam@users.noreply.github.com>` (repo-local config; check `git log --format='%ae'` before any push).
  Commit messages end with the Co-Authored-By trailer.
- PROGRESS.md / DECISIONS_AND_CONCERNS.md are local-only (git-ignored).
