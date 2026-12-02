"""Phase 1 recon: drive the real menu sites in headless Chrome and save screenshots.

Walks the FoodPro portal the way a student would (location -> meal -> label, and
the "Create Nutrition Report" form), then opens each location's Nutrislice page
once so the FoodPro locationNum -> dining hall mapping can be confirmed by eye.

Usage:  .venv/Scripts/python.exe scripts/recon_screenshots.py [--date MM/DD/YYYY]
Output: docs/img/recon/*.png and docs/img/recon/nutrislice_*.txt
Polite: one browser, >= 2 s between page loads, ~15 page loads total.
"""

from __future__ import annotations

import argparse
import datetime as dt
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from selenium import webdriver
from selenium.webdriver.common.by import By

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "img" / "recon"
BASE = "https://menuportal23.dining.rutgers.edu/FoodPronet/"
UA = "RUHealthyBot/0.1 (student nutrition project; polite, cached)"
DELAY = 2.0

LOCATIONS = {  # locationNum -> (name, nutrislice slug)
    "04": ("Busch Dining Hall", "busch-dining-hall"),
    "03": ("Livingston Dining Commons", "livingston-dining-commons"),
    "05": ("Neilson Dining Hall", "neilson-dining-hall"),
    "13": ("The Atrium", "the-atrium"),
}


def make_driver() -> webdriver.Chrome:
    opts = webdriver.ChromeOptions()
    opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1280,2000")
    opts.add_argument(f"--user-agent={UA}")
    return webdriver.Chrome(options=opts)


def shot(driver: webdriver.Chrome, url: str, name: str) -> None:
    driver.get(url)
    time.sleep(DELAY)
    driver.save_screenshot(str(OUT / f"{name}.png"))
    print(f"saved {name}.png  <- {url}")


def meal_report(d: webdriver.Chrome) -> None:
    """Tick three items, type a quantity of 1 for each, and submit, like a student would.

    The server needs QTY filled in: ticking alone (via a JS click) submits quantity 0
    and the report comes back with only dashes.
    """
    boxes = d.find_elements(By.CSS_SELECTOR, "input[name=recipe]")[:3]
    qtys = d.find_elements(By.CSS_SELECTOR, "input[name=QTY]")[:3]
    for box, qty in zip(boxes, qtys):
        d.execute_script("arguments[0].click();", box)
        qty.clear()
        qty.send_keys("1")
    d.find_element(By.CSS_SELECTOR, "input[type=submit]").click()
    time.sleep(DELAY)
    d.save_screenshot(str(OUT / "04_nutrition_report.png"))
    print("saved 04_nutrition_report.png  <- form POST", d.current_url)


def main() -> None:
    ap = argparse.ArgumentParser()
    today = dt.datetime.now(ZoneInfo("America/New_York")).strftime("%m/%d/%Y")
    ap.add_argument("--date", default=today)
    ap.add_argument("--report-only", action="store_true", help="only redo the meal-report screenshot")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    d = make_driver()
    try:
        if args.report_only:
            num, (name, _) = next(iter(LOCATIONS.items()))
            d.get(f"{BASE}pickmenu.aspx?sName=Rutgers+University+Dining&dtdate={args.date}"
                  f"&locationNum={num}&locationName={name.replace(' ', '+')}&activeMeal=Lunch")
            time.sleep(DELAY)
            meal_report(d)
            return
        shot(d, BASE + "pickmenu.aspx", "01_landing")
        for num, (name, _) in LOCATIONS.items():
            url = (f"{BASE}pickmenu.aspx?sName=Rutgers+University+Dining&dtdate={args.date}"
                   f"&locationNum={num}&locationName={name.replace(' ', '+')}&activeMeal=Lunch")
            shot(d, url, f"02_pickmenu_{num}_lunch")

        # Label page: follow the first "Nutritional Information" link on the current page.
        link = d.find_element(By.PARTIAL_LINK_TEXT, "Nutritional Information")
        label_url = link.get_attribute("href")
        shot(d, label_url, "03_label")
        d.back()
        time.sleep(DELAY)

        meal_report(d)

        # Nutrislice (where food.rutgers.edu now links). Pages under /menu/ are allowed by
        # rutgers.nutrislice.com/robots.txt; we only look, we never call its API host.
        for num, (name, slug) in LOCATIONS.items():
            shot(d, f"https://rutgers.nutrislice.com/menu/{slug}", f"05_nutrislice_{num}")
            text = d.find_element(By.TAG_NAME, "body").text
            (OUT / f"nutrislice_{num}.txt").write_text(text, encoding="utf-8")
    finally:
        d.quit()


if __name__ == "__main__":
    main()
