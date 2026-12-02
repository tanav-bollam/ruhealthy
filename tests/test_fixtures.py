"""Phase 1 guard: the saved fixtures cover every case the Phase 2 parsers must handle.

These tests check the fixture set, not parsers (there are none yet). If a recapture
loses a case (e.g. no "not available" label), this fails before parser tests go quiet.
"""

import json
import re
from pathlib import Path

import pytest
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"
CONFIG = yaml.safe_load((ROOT / "config.yaml").read_text())
LOCS = [loc["num"] for loc in CONFIG["locations"]]


def text(name: str) -> str:
    html = (FIX / name).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", BeautifulSoup(html, "lxml").get_text(" "))


def test_manifest_lists_every_fixture():
    manifest = json.loads((FIX / "manifest.json").read_text())
    listed = {f["file"] for f in manifest["files"]}
    on_disk = {p.relative_to(FIX).as_posix() for p in FIX.rglob("*.html")}
    assert listed == on_disk


@pytest.mark.parametrize("loc", LOCS)
def test_each_location_has_a_menu_with_items(loc):
    pages = list(FIX.glob(f"pickmenu_{loc}_*.html"))
    assert pages, f"no menu pages for location {loc}"
    assert any("name=\"recipe\"" in p.read_text(encoding="utf-8") for p in pages)


def test_each_nonempty_meal_has_a_matching_report():
    for pm in FIX.glob("pickmenu_[0-9]*_*.html"):
        soup = BeautifulSoup(pm.read_text(encoding="utf-8"), "lxml")
        recs = [i["value"].rsplit("*", 1)[0] for i in soup.select("input[name=recipe]")]
        report = FIX / pm.name.replace("pickmenu_", "nutrpt_")
        if not recs:
            assert not report.exists()
            continue
        rs = BeautifulSoup(report.read_text(encoding="utf-8"), "lxml")
        rows = [re.search(r"RecNumAndPort=([^&]+)", a["href"]).group(1).replace("%2f", "/")
                for a in rs.select("div.header-col-1 a[href^='label.aspx']")]
        assert rows == recs, pm.name


def test_edge_cases_are_present():
    assert "No Data Available" in text("pickmenu_nodata.html")
    assert "not available for this recipe" in text("label_210000_1.html")
    assert "Dietary Fiber - - - g" in text("label_195028_1.html")
    assert "INGREDIENTS:" in text("label_150297_1.html") and "ALLERGENS:" in text("label_150297_1.html")
    empty_meal = BeautifulSoup((FIX / "pickmenu_03_breakfast.html").read_text(encoding="utf-8"), "lxml")
    assert empty_meal.select(".tabs .tab") and not empty_meal.select("input[name=recipe]")
    assert "- - - - -" in text("nutrpt_04_breakfast.html")
    assert (FIX / "label_150056_2-3.html").exists()  # fractional portion


def test_meal_tabs_are_all_mapped_in_config():
    tabs = set()
    for pm in FIX.glob("pickmenu_[0-9]*_*.html"):
        soup = BeautifulSoup(pm.read_text(encoding="utf-8"), "lxml")
        tabs |= {t.get_text(strip=True) for t in soup.select(".tabs .tab")}
    assert tabs <= set(CONFIG["meals"]), tabs - set(CONFIG["meals"])
