# Scraping notes (Phase 1 recon, 2026-12-02)

Everything here was checked with live requests on 2026-12-02 (America/New_York).
Re-verify before relying on it: run `scripts/capture_fixtures.py` and `scripts/fixture_stats.py`.

## TL;DR

- **Source:** the FoodPro.net portal at `https://menuportal23.dining.rutgers.edu/FoodPronet/` still serves live,
  current menus with full nutrition for all four dining halls (dates today through +6 days).
- **No ASP.NET postbacks.** The spec expected `__VIEWSTATE` forms. There are none: every page is a plain
  GET with query parameters, plus one ordinary HTML form POST (the meal nutrition report). So `requests` + BeautifulSoup
  is enough. Selenium was used only for the recon screenshots, and the GitHub Actions scraper doesn't need Chrome.
- **One POST gives a whole meal's nutrition.** `nutRpt.aspx` returns per-item nutrition for every ticked item, keyed by
  recipe number. A day costs about **30 requests** (14 menu pages + 14 reports + a few labels), not ~500 label pages.
- **Labels** (`label.aspx`) add what the report lacks: **ingredients and allergens**. Fetch a label only once per new recipe
  number. Dishes repeat across days, so this shrinks quickly.
- **Food.rutgers.edu now links students to Nutrislice** (`rutgers.nutrislice.com`). We don't scrape it: its API host's
  `robots.txt` is `Disallow: /`, and the menu pages sit behind a "By clicking 'View Menus', you agree to our terms of use"
  gate. This is a risk: FoodPro may be retired one day. See "Risks".

## robots.txt and etiquette

| Host | robots.txt | Consequence |
|---|---|---|
| `menuportal23.dining.rutgers.edu` | **404 (none)** | No restrictions published. We still scrape politely. |
| `food.rutgers.edu` | Drupal default (admin, search, user paths disallowed) | We only read the public home and tour pages during recon. |
| `rutgers.nutrislice.com` | `Disallow: /menus/api/`, images | Menu pages are allowed, but they require accepting ToS. **Not used.** |
| `rutgers.api.nutrislice.com` | `Disallow: /` | **Not used.** |

Rules the scraper follows (in `config.yaml`):
- User-Agent `RUHealthyBot/0.1 (student nutrition project; polite, cached)`. **TODO (owner):** add a contact
  (a repo URL or an email you choose) to `scraper.contact` in `config.yaml`. Recon ran without one on purpose:
  your contact details are not sent anywhere until you decide which to publish.
- At least 1.5 s between requests, one connection, retries with exponential backoff (2 s, 4 s, 8 s), 30 s timeout.
- Runs at most once or twice a day (the Actions cron). Raw HTML is cached so re-parsing never re-fetches.
- **Cookie-less.** See the cart-cookie gotcha below.

## Navigation map

```
pickmenu.aspx                                   landing: date dropdown, links to the 4 halls (now Nutrislice short links)
  └─ pickmenu.aspx?sName=…&dtdate=MM/DD/YYYY&locationNum=NN&locationName=…&naFlag=1[&activeMeal=Lunch]
       │   one meal of one hall: stations (<h3>-- NAME --</h3>) and items (<fieldset>)
       ├─ label.aspx?locationNum=NN&locationName=…&dtdate=MM%2fDD%2fYYYY&RecNumAndPort=RECNUM*PORTION
       │      single-item nutrition label + INGREDIENTS + ALLERGENS
       └─ POST nutRpt.aspx?locationNum=NN&locationName=…&dtdate=…&mealName=Lunch&sName=…
              form fields, repeated per item:  recipe=RECNUM*PORTION*CC   QTY=1
              → per-item nutrition for every ticked item + meal totals
```

### Query parameters (pickmenu.aspx)

| Param | Example | Notes |
|---|---|---|
| `locationNum` | `04` | Two digits. See the location table. |
| `locationName` | `Busch+Dining+Hall` | Cosmetic. The page renders the same with it blank. |
| `dtdate` | `12/02/2026` or `12%2F02%2F2026` | Both `12/2/2026` and `12/02/2026` work. The dropdown offers today through +6 days. Verified: 12/03 returns a different menu (Neilson lunch: 66 vs 69 names, 49 shared). |
| `activeMeal` | `Lunch`, `Late+Knight`, `Late+NIght` | Omit it to get the first tab (Breakfast). Use the tab text exactly as shown, including the site's typo `Late NIght` at The Atrium. |
| `sName` | `Rutgers University Dining` | Constant. |
| `naFlag` | `1` | Constant (the site's own links use it). |

### Locations (`config.yaml`)

| locationNum | Hall | Meal tabs on 2026-12-02 | How the mapping was confirmed |
|---|---|---|---|
| 04 | Busch Dining Hall | Breakfast, Lunch, Dinner, Late Knight | The spec's example URL. Stations include Cantina/Entrees/Asian/CTO, matching the official tour page. |
| 03 | Livingston Dining Commons | Breakfast, Lunch, Dinner | Has a **PUB** station. Rutgers says LDC "offers customized burgers through The Pub". |
| 05 | Neilson Dining Hall | Breakfast, Lunch, Dinner | Has **CANTINA + PLANT-BASED EATS**. The tour page lists "Vegan/Vegetarian and Cantina Stations" for Neilson. |
| 13 | The Atrium | Breakfast, Lunch, Dinner, Late NIght | The only remaining hall. Its branded concept stations (PI PIZZA, SCARLET GINGER, MEZZE…) and 239-335 items per meal fit The Atrium's marketplace format. |

Probed 01-15 politely (1.5 s apart). Only 03, 04, 05 and 13 have menus. 01 returns **"No Data Available"** (saved
as `pickmenu_nodata.html`). Medium-high confidence: no page on the portal prints the hall name for a number. If
FoodPro ever shows it, add a check.

On 2026-12-02 **LDC Breakfast had a tab but 0 items.** Expect empty meals: they are "no data", not a failure.
The "0 items ⇒ fail loudly" rule should apply per **location per day**, not per meal.

### Menu page HTML (pickmenu.aspx)

```html
<div class="tabs"><div class="tab active">Breakfast</div><div class="tab">Lunch</div>…</div>
<div class="menuBox">
  <h3>-- BAGELS --</h3>                                   <!-- station; applies to following fieldsets -->
  <fieldset>
    <div class="col-1">
      <input type="checkbox" name="recipe" id="210000" value="210000*1*03" …/>
      <label name="ASSORTED BAGELS" for="210000">ASSORTED BAGELS</label>
      <img src="LegendImages/green.png" alt="Low carbon footprint"/>   <!-- only tag the site provides -->
    </div>
    <div class="col-2"><label name="Serving Portion"> &nbsp;1&nbsp;EACH</label></div>
    <div class="col-3"><a href='label.aspx?…&RecNumAndPort=210000*1'>Nutritional Information</a></div>
    <div class="col-4"><input type="text" name="QTY" …/></div>
  </fieldset>
```

- `recipe` value = `RECNUM*PORTION*CC`. RECNUM is a 6-digit recipe id (leading zeros matter: `020067`). PORTION is the
  portion multiplier and can be a fraction (`2/3`, `1/2`; URL-encoded `2%2f3` in label links). `CC` is a 2-digit code
  we don't need.
- Station = the nearest preceding `<h3>` whose text looks like `-- NAME --`. Two other `<h3>`s on the page are help
  text ("Looking for the nutrition info…").
- **Tags:** the only icons are carbon footprint (green, orange, red = low, medium, high). The legacy portal has **no
  vegetarian, vegan or halal icons**. Diet tags must be derived from ingredients/allergens (Phase 2: mark them "inferred",
  with a "verify with dining staff" note) or taken from another source later.

### Report HTML (nutRpt.aspx POST response)

One block per ticked item, in the same order as the form, each keyed by its label link:

```html
<div class="header-col-1"><a href="label.aspx?…&RecNumAndPort=150297*1">NOODLE BAR SIDES</a></div>
<div class="header-col-2">1&nbsp;OZ</div>
<div class="col-1">Prot:&nbsp;3.039g <span>(34.22)</span><br/> Fat-T:… Carb:… Calc:…</div>
<div class="col-2">SugAdd: -&nbsp;-&nbsp;-&nbsp;-&nbsp;-<br/> Chol:… Cals:&nbsp;36.646kcal … Sugar:…</div>
<div class="col-3">Fiber:… Iron:… TFA:… Sod:… Fat-S:… Fat-M:…</div>
…
<h2>Totals For Meal</h2> …
```

| Report key | Our field | Unit |
|---|---|---|
| Cals | calories | kcal |
| Prot | protein_g | g |
| Fat-T | total_fat_g | g |
| Fat-S | sat_fat_g | g |
| Carb | carbs_g | g |
| Fiber | fiber_g | g |
| Sugar | sugar_g | g |
| Sod | sodium_mg | mg |
| Chol | cholesterol_mg | mg |
| SugAdd, TFA, Fat-M, Calc, Iron | extra (stored, not required) | g / mg |

- Values have 3 decimals (more precise than labels, which round: 484.383 kcal vs "Calories 484").
- Numbers in parentheses are "% caloric intake". Ignore them.
- **Missing values are `- - - - -`** → `None`. In today's fixtures (1,763 report rows): SugAdd 939, Fat-M 326, TFA 248,
  Sugar 62, Iron 42, Calc 37, Fiber 35, Chol 16, Fat-S 16. **6 rows have no nutrition at all** (ASSORTED BAGELS,
  FRESH FRUIT TO GO…), and their labels say "Nutritional Information is not available for this recipe."
- `fixture_stats.py` confirms that for all 13 non-empty meals, the report's RecNumAndPort list equals the menu's recipe
  list, in order.
- The report has no ingredients, allergens or station.

### Label HTML (label.aspx)

- Dish name: the `<h2>` right after `<h2>Nutrition Report</h2>`.
- `<div id="facts">`: `Serving Size 6 EACH`, `Calories 484`.
- `<div id="specs"><table>`: `<b>Total Fat</b>&nbsp;20.4g`, `Sat. Fat`, `Trans Fat`, `Cholesterol`, `Sodium`,
  `Tot. Carb.`, `Dietary Fiber`, `Sugars`, `Protein`. **Missing = `-&nbsp;-&nbsp;-&nbsp;g`** (`label_195028_1.html`:
  BOILED HAM SLICED has fiber and trans fat missing).
- `<p><b>INGREDIENTS:&nbsp;&nbsp;</b>…</p>` and `<p><b>ALLERGENS:&nbsp;&nbsp;</b>Milk, Eggs, Wheat</p>` (either may be absent).
- Not available: `<h2>Nutritional Information is not available for this recipe.</h2>` and no facts block
  (`label_210000_1.html`).

### Gotchas found during recon

1. **Cart cookies → HTTP 400.** FoodPro stores every ticked recipe in cookies (`WebInaCartRecipes`, `WebInaCartQtys`…).
   One Atrium report alone leaves ~4.7 KB of cookies. After 13 report POSTs in one `requests.Session`, the next GET
   failed with `400 Bad Request` on all 3 retries. The same URL worked from a fresh session, which points to an oversized cookie header. Fix: clear the cookie jar after every request (`capture_fixtures.py: Polite.request`).
2. **Browser form needs QTY.** Ticking checkboxes via JS without typing a quantity submits QTY 0, and the report comes back
   as all dashes. In the POST, always send `QTY=1` next to each `recipe`.
3. **Fractional portions** (`2/3`) appear in RecNumAndPort. Keep RecNum and portion separate. Never use the portion in a
   filename unescaped.
4. **Meal tab typo:** The Atrium's late meal is `Late NIght`. Busch's is `Late Knight`. Normalise both to `late_night`
   in our data and keep the raw text to send back to the site.
5. The landing page's hall links now go to Nutrislice (`go.rutgers.edu/fpnet*` → `rutgers.nutrislice.com/menu/<slug>`),
   so FoodPro is no longer linked for students. It is still updated daily.

## Planned scrape (Phase 3)

```
for location in config.locations:                     # 4
    GET pickmenu (default tab) → meal tabs             # 4 requests
    for meal in tabs:                                  # ~14 meals
        GET pickmenu&activeMeal=meal → items+stations   # (first tab reuses the default page)
        if items: POST nutRpt with all items, QTY=1    # ≤14 requests
    for recnum not seen before in SQLite/cache:        # day 1: ~500, then only new dishes
        GET label → ingredients, allergens
```

Day-one backfill: 500 distinct recipes × 1.5 s ≈ 12.5 min. Run it once locally (or cap labels per run, e.g. 150) so
the daily Actions job only fetches labels for new dishes.

## Fixtures (`tests/fixtures/`, see `manifest.json` for URLs and capture time)

| File(s) | Case |
|---|---|
| `pickmenu_landing.html` | Portal landing, no location |
| `pickmenu_nodata.html` | locationNum 01: "No Data Available" |
| `pickmenu_<loc>_<meal>.html` (14) | Every hall × meal on 2026-12-02, including `pickmenu_03_breakfast.html` (tab present, 0 items) |
| `nutrpt_<loc>_<meal>.html` (13) | Report POST with every item ticked |
| `label_210000_1.html` | Nutrition **not available** |
| `label_195028_1.html`, `label_120127_2.html`, `label_150056_2-3.html` | Labels with **missing fields** (`- - - g`), incl. a fractional portion |
| `label_*.html` (12 more) | Normal labels across halls |
| `next_day/pickmenu_05_lunch.html` | Neilson lunch on 2026-12-03, for cross-day dedupe |

Screenshots of the real pages (headless Chrome, `scripts/recon_screenshots.py`): `docs/img/recon/`.

## Risks / how to survive a redesign

- **FoodPro retirement** is the main risk, since students are now sent to Nutrislice. Signals: the canary (Phase 4)
  sees "No Data Available" for every hall, or the HTML structure changes. Fallback options, in order: (a) ask Rutgers
  Dining (nutrition@dining.rutgers.edu) for permission or a feed; (b) Nutrislice only with permission, because the API
  host disallows bots and the UI requires accepting ToS. We won't bypass either.
- Parsers are pure functions over saved HTML, so a structure change breaks fixture-based tests loudly instead of
  silently writing bad data.
