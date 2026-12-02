"""Screenshot the running app (headless Chrome) for docs/img/ and for visual checks.

Usage: start the app (e.g. `flask seed-demo && flask run --port 5077`), then
    .venv/Scripts/python.exe scripts/screenshots.py --base http://127.0.0.1:5077 [--dark] [--mobile]
Logs in as the demo user from `flask seed-demo`. Needs requirements-recon.txt (Selenium).
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.by import By

ROOT = Path(__file__).resolve().parents[1]

PAGES = [
    ("menus", "/menus?loc=13&date={date}&meal=lunch"),
    ("menus_filtered", "/menus?loc=13&date={date}&meal=lunch&tag=high_protein&sort=protein_per_kcal"),
    ("item", None),
    ("plate", "/plate?loc=13&date={date}&meal=lunch&protein=60&kcal=900&max_items=4&go=1"),
    ("log", "/log?date={date}"),
    ("dashboard", "/dashboard?date={date}"),
    ("about", "/about"),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5077")
    ap.add_argument("--date", default="2026-12-02")
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "img")
    ap.add_argument("--dark", action="store_true")
    ap.add_argument("--mobile", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    opts = webdriver.ChromeOptions()
    opts.add_argument("--headless=new")
    opts.add_argument("--window-size=" + ("412,1600" if args.mobile else "1280,1500"))
    if args.dark:
        opts.add_argument("--force-dark-mode")
        opts.add_argument("--blink-settings=preferredColorScheme=0")
    if args.mobile:
        opts.add_experimental_option("mobileEmulation", {"deviceMetrics": {"width": 412, "height": 900, "pixelRatio": 2}})
    d = webdriver.Chrome(options=opts)
    suffix = ("_dark" if args.dark else "") + ("_mobile" if args.mobile else "")
    try:
        d.get(args.base + "/login")
        d.find_element(By.NAME, "email").send_keys("demo@example.com")
        d.find_element(By.NAME, "password").send_keys("demo-password")
        d.find_element(By.CSS_SELECTOR, "input[type=submit]").click()
        time.sleep(1)
        for name, path in PAGES:
            if path is None:
                d.get(args.base + PAGES[0][1].format(date=args.date))
                href = d.find_element(By.CSS_SELECTOR, "a.item-name").get_attribute("href")
                d.get(href)
            else:
                d.get(args.base + path.format(date=args.date))
            time.sleep(1.2)
            out = args.out / f"{name}{suffix}.png"
            d.save_screenshot(str(out))
            errors = [e for e in d.get_log("browser") if e["level"] == "SEVERE"] if hasattr(d, "get_log") else []
            print(f"saved {out}" + (f"  console errors: {errors}" if errors else ""))
    finally:
        d.quit()


if __name__ == "__main__":
    main()
