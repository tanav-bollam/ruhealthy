"""Parser tests on real FoodPro pages saved in Phase 1 (tests/fixtures/manifest.json)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from scraper.models import Nutrition
from scraper.parsers import (
    StructureError, active_meal, build_item, derive_tags, is_no_data, parse_label, parse_meal_tabs,
    parse_menu, parse_number, parse_report, split_allergens, split_rec,
)

FIX = Path(__file__).parent / "fixtures"


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def label(name: str):
    key = name[len("label_"):-len(".html")].replace("_", "*", 1).replace("-", "/")
    return parse_label(read(name), key)


# ---- small helpers -------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("3.039g", 3.039), ("36.646kcal", 36.646), ("112.773mg", 112.773), ("0g", 0.0), ("484", 484.0),
    ("- - - - -", None), ("-\xa0-\xa0-\xa0-\xa0-", None), ("- - - g", None), ("", None), (None, None),
])
def test_parse_number(text, expected):
    assert parse_number(text) == expected


def test_parse_number_rejects_garbage():
    with pytest.raises(StructureError):
        parse_number("about 5g")


@pytest.mark.parametrize("value, expected", [
    ("210000*1*03", ("210000", "1")), ("150056*2/3", ("150056", "2/3")),
    ("150056*2%2f3", ("150056", "2/3")), ("020067*8", ("020067", "8")),
])
def test_split_rec(value, expected):
    assert split_rec(value) == expected


def test_split_rec_rejects_bad_value():
    with pytest.raises(StructureError):
        split_rec("12345")


def test_split_allergens():
    assert split_allergens("Milk, Eggs, Wheat") == ["eggs", "milk", "wheat"]
    assert split_allergens(None) == [] and split_allergens("") == []


def test_nutrition_rejects_negative():
    with pytest.raises(ValidationError):
        Nutrition(calories=-1)


# ---- menu pages ----------------------------------------------------------------------------

def test_meal_tabs_include_site_spellings():
    assert parse_meal_tabs(read("pickmenu_04_breakfast.html")) == ["Breakfast", "Lunch", "Dinner", "Late Knight"]
    assert parse_meal_tabs(read("pickmenu_13_lunch.html"))[-1] == "Late NIght"
    assert active_meal(read("pickmenu_13_lunch.html")) == "Lunch"


def test_parse_menu_rows():
    items = parse_menu(read("pickmenu_04_breakfast.html"))
    assert len(items) == 47
    first = items[0]
    assert (first.rec_num, first.portion, first.name) == ("210000", "1", "ASSORTED BAGELS")
    assert first.station == "Bagels" and first.serving_size == "1 EACH" and first.carbon == "low"
    assert all(i.station for i in items)


def test_parse_menu_keeps_leading_zero_recnums_and_fractions():
    items = [i for f in FIX.glob("pickmenu_[0-9]*_*.html") for i in parse_menu(read(f.name))]
    assert any(i.rec_num.startswith("0") for i in items)
    assert any("/" in i.portion for i in items)
    assert {"low", "medium", "high"} <= {i.carbon for i in items}  # some rows have no icon


def test_empty_meal_and_no_data_pages_return_no_items():
    assert parse_menu(read("pickmenu_03_breakfast.html")) == []
    assert is_no_data(read("pickmenu_nodata.html"))
    assert parse_menu(read("pickmenu_nodata.html")) == []


def test_unknown_page_raises():
    with pytest.raises(StructureError):
        parse_menu("<html><body><p>Site redesigned!</p></body></html>")


# ---- reports -------------------------------------------------------------------------------

@pytest.mark.parametrize("menu", sorted(p.name for p in FIX.glob("pickmenu_[0-9]*_*.html")))
def test_report_rows_match_menu(menu):
    items = parse_menu(read(menu))
    report_file = FIX / menu.replace("pickmenu_", "nutrpt_")
    if not items:
        assert not report_file.exists()
        return
    report = parse_report(read(report_file.name))
    # A recipe can sit under two stations on one menu; the report lists it once per tick.
    assert list(report) == list(dict.fromkeys(i.key for i in items))


def test_report_values():
    rep = parse_report(read("nutrpt_03_lunch.html"))
    ravioli = rep["140127*6"]
    assert ravioli.calories == pytest.approx(484.383)
    assert ravioli.protein_g == pytest.approx(17.679)
    assert ravioli.total_fat_g == pytest.approx(20.389)
    assert ravioli.sodium_mg == pytest.approx(1200.750)
    assert ravioli.added_sugar_g == 0.0
    quinoa = rep["165111*3"]
    assert quinoa.added_sugar_g is None  # "- - - - -" means unknown, not zero
    assert quinoa.calories == pytest.approx(192.912)


def test_report_row_with_no_nutrition_is_none():
    rep = parse_report(read("nutrpt_04_breakfast.html"))
    assert rep["210000*1"] is None  # ASSORTED BAGELS: every value dashed


def test_report_missing_single_field():
    rep = parse_report(read("nutrpt_04_breakfast.html"))
    ham = rep["195028*1"]
    assert ham.fiber_g is None and ham.protein_g is not None


def test_report_structure_change_raises():
    with pytest.raises(StructureError):
        parse_report(read("pickmenu_04_breakfast.html"))


# ---- labels --------------------------------------------------------------------------------

def test_label_full():
    lab = label("label_150297_1.html")
    assert lab.available and lab.name == "NOODLE BAR SIDES" and lab.serving_size == "1 OZ"
    n = lab.nutrition
    assert (n.calories, n.total_fat_g, n.carbs_g, n.protein_g, n.sodium_mg) == (37, 1.9, 2.1, 3.0, 112.8)
    assert lab.ingredients.startswith("STEAMED PORK WONTON")
    assert "fish" in lab.allergens and "wheat" in lab.allergens


def test_label_not_available():
    lab = label("label_210000_1.html")
    assert not lab.available and lab.nutrition is None and lab.name == "ASSORTED BAGELS"


def test_label_missing_fields():
    n = label("label_195028_1.html").nutrition
    assert n.fiber_g is None and n.trans_fat_g is None
    assert n.protein_g == 4.1 and n.cholesterol_mg == 12.7


def test_label_fractional_portion():
    lab = label("label_150056_2-3.html")
    assert lab.portion == "2/3" and lab.serving_size == "2/3 SLICE"


def test_every_label_parses():
    for f in FIX.glob("label_*.html"):
        lab = label(f.name)
        assert lab.name, f.name
        assert lab.available == (lab.nutrition is not None)


# ---- tags and merging ----------------------------------------------------------------------

def test_tags_need_ingredients():
    assert derive_tags("GRILLED VEGETABLES", None, [], "low") == ["carbon_low"]


def test_diet_tags_from_real_labels():
    def tags(name):
        lab = label(name)
        return derive_tags(lab.name, lab.ingredients, lab.allergens, None)
    assert "vegan" in tags("label_130449_4.html")            # grilled vegetables
    assert "vegetarian" not in tags("label_150297_1.html")   # pork wontons
    assert "vegetarian" not in tags("label_020067_8.html")   # seafood broth (fish)
    cheese = tags("label_150056_2-3.html")
    assert "vegetarian" in cheese and "vegan" not in cheese
    assert "contains_milk" in cheese
    assert "build_your_own" in tags("label_155026_1.html")


def test_diet_tags_edge_words():
    assert "vegan" in derive_tags("CURRY", "COCONUT MILK, RICE", [], None)
    assert "vegetarian" not in derive_tags("PAD THAI", "NOODLES, FISH SAUCE", [], None)
    assert "contains_nuts" in derive_tags("PESTO", "BASIL", ["tree nuts"], None)


def test_build_item_merges_report_and_label():
    row = next(i for i in parse_menu(read("pickmenu_03_lunch.html")) if i.rec_num == "150297")
    rep = parse_report(read("nutrpt_03_lunch.html"))
    item = build_item(row, rep[row.key], label("label_150297_1.html"))
    assert item.nutrition.calories == pytest.approx(36.646)   # report precision wins
    assert item.label_fetched and "contains_fish" in item.tags
    bare = build_item(row, rep[row.key], None)
    assert not bare.label_fetched and bare.allergens == [] and "vegetarian" not in bare.tags
