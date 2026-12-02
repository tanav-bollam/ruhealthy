"""Summarise tests/fixtures/ so the numbers in docs/SCRAPING_NOTES.md come from a script.

Throwaway recon helper (BeautifulSoup only, no project parsers yet: those are Phase 2).
Usage: .venv/Scripts/python.exe scripts/fixture_stats.py
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from bs4 import BeautifulSoup

FIX = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
FIELDS = ["Prot", "Fat-T", "Carb", "Calc", "SugAdd", "Chol", "Cals", "Sugar",
          "Fiber", "Iron", "TFA", "Sod", "Fat-S", "Fat-M"]


def soup(p: Path) -> BeautifulSoup:
    return BeautifulSoup(p.read_text(encoding="utf-8"), "lxml")


def main() -> None:
    print(f"{'page':<28}{'items':>6}{'stations':>9}{'report rows':>12}{'recnums match':>15}")
    all_rec: set[str] = set()
    dashed: Counter[str] = Counter()
    rows_total = 0
    for pm in sorted(FIX.glob("pickmenu_[0-9]*_*.html")):
        s = soup(pm)
        recs = [i["value"].rsplit("*", 1)[0] for i in s.select("input[name=recipe]")]
        stations = [h.get_text(strip=True) for h in s.find_all("h3") if h.get_text(strip=True).startswith("--")]
        all_rec |= {r.split("*")[0] for r in recs}
        rp = FIX / pm.name.replace("pickmenu_", "nutrpt_")
        n_rows, match = "-", "-"
        if rp.exists():
            rs = soup(rp)
            links = [a["href"] for a in rs.select("div.header-col-1 a[href^='label.aspx']")]
            rows = [re.search(r"RecNumAndPort=([^&]+)", h).group(1).replace("%2f", "/") for h in links]
            n_rows, match = len(rows), rows == recs
            rows_total += len(rows)
            text = re.sub(r"\s+", " ", rs.get_text(" ")).split("Totals For Meal")[0]
            for f in FIELDS:
                dashed[f] += len(re.findall(rf"(?<![\w-]){re.escape(f)}: - - - - -", text))
        print(f"{pm.stem:<28}{len(recs):>6}{len(stations):>9}{n_rows!s:>12}{match!s:>15}")
    print(f"\nreport rows (location x meal x item): {rows_total}")
    print(f"distinct recipe numbers across the day: {len(all_rec)}")
    print("report rows with a dashed (unavailable) field:",
          ", ".join(f"{k} {v}" for k, v in dashed.most_common() if v))
    labels = sorted(FIX.glob("label_*.html"))
    na = [p.name for p in labels if "not available" in p.read_text(encoding="utf-8")]
    partial = [p.name for p in labels if "- - - g" in re.sub(r"\s+", " ", soup(p).get_text(" "))]
    print(f"labels: {len(labels)} saved, not-available: {na}, with dashed fields: {partial}")
    nodata = "No Data Available" in (FIX / "pickmenu_nodata.html").read_text(encoding="utf-8")
    print(f"pickmenu_nodata.html says 'No Data Available': {nodata}")


if __name__ == "__main__":
    main()
