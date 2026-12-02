"""Pure parsers for the Rutgers FoodPro portal. HTML string in, validated models out.

No network, no files, no clock: every function here is tested on tests/fixtures/.
Page structure is documented in docs/SCRAPING_NOTES.md.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

from bs4 import BeautifulSoup, Tag

from scraper.models import Item, Label, MenuItem, Nutrition


class StructureError(ValueError):
    """The page no longer looks like the FoodPro pages we know. The canary should fail on this."""


_WS = re.compile(r"\s+")
_DASH = re.compile(r"^-(?:\s*-)+$")
_REC = re.compile(r"RecNumAndPort=([^&'\"]+)")

# nutRpt.aspx key -> (our field, unit the site uses)
REPORT_FIELDS = {
    "Cals": "calories", "Prot": "protein_g", "Carb": "carbs_g", "Fat-T": "total_fat_g",
    "Fat-S": "sat_fat_g", "TFA": "trans_fat_g", "Fiber": "fiber_g", "Sugar": "sugar_g",
    "SugAdd": "added_sugar_g", "Sod": "sodium_mg", "Chol": "cholesterol_mg",
    "Calc": "calcium_mg", "Iron": "iron_mg",
}
# Ignored on purpose: Fat-M (monounsaturated fat).

# label.aspx text -> our field
LABEL_FIELDS = {
    "Total Fat": "total_fat_g", "Sat. Fat": "sat_fat_g", "Trans Fat": "trans_fat_g",
    "Cholesterol": "cholesterol_mg", "Sodium": "sodium_mg", "Tot. Carb.": "carbs_g",
    "Dietary Fiber": "fiber_g", "Sugars": "sugar_g", "Protein": "protein_g",
}

CARBON = {"green.png": "low", "orange.png": "medium", "red.png": "high"}


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def _clean(s: str) -> str:
    return _WS.sub(" ", s.replace("\xa0", " ")).strip()


def parse_number(text: str | None) -> float | None:
    """'3.039g' -> 3.039, '36.646kcal' -> 36.646, '- - - - -' / '' / None -> None."""
    if text is None:
        return None
    t = _clean(text)
    if not t or _DASH.match(t.rstrip("gmkcal ").strip() or "-"):
        return None
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(?:g|mg|kcal)?$", t)
    if not m:
        raise StructureError(f"unexpected number format: {text!r}")
    return float(m.group(1))


def split_rec(value: str) -> tuple[str, str]:
    """'150056*2/3' or '150056*2%2f3*09' -> ('150056', '2/3')."""
    parts = unquote(value).split("*")
    if len(parts) < 2 or not re.fullmatch(r"\d{6}", parts[0]):
        raise StructureError(f"unexpected recipe value: {value!r}")
    return parts[0], parts[1]


def is_no_data(html: str) -> bool:
    return "No Data Available" in html


def parse_meal_tabs(html: str) -> list[str]:
    """The meal tabs a location offers on a day, in site order ('Breakfast', 'Late NIght', ...)."""
    return [_clean(t.get_text()) for t in _soup(html).select(".tabs .tab")]


def active_meal(html: str) -> str | None:
    t = _soup(html).select_one(".tabs .tab.active")
    return _clean(t.get_text()) if t else None


def parse_menu(html: str) -> list[MenuItem]:
    """Items on a pickmenu.aspx page, each with the station heading above it.

    A page with no menu ("No Data Available", or a tab with no rows) returns [].
    A page that has a menu box but rows we cannot read raises StructureError.
    """
    soup = _soup(html)
    box = soup.select_one("div.menuBox")
    if box is None:
        if is_no_data(html) or soup.select_one(".tabs"):
            return []
        raise StructureError("no div.menuBox and no 'No Data Available' marker")

    items: list[MenuItem] = []
    station: str | None = None
    for el in box.find_all(["h3", "fieldset"]):
        if el.name == "h3":
            text = _clean(el.get_text())
            m = re.fullmatch(r"--\s*(.+?)\s*--", text)
            if m:
                station = m.group(1).title()
            continue
        items.append(_parse_menu_row(el, station))
    return items


def _parse_menu_row(fs: Tag, station: str | None) -> MenuItem:
    box = fs.select_one("input[name=recipe]")
    name_el = fs.select_one("div.col-1 label")
    if box is None or name_el is None:
        raise StructureError("menu row without recipe checkbox or name label")
    rec_num, portion = split_rec(box["value"])
    size_el = fs.select_one("div.col-2 label")
    carbon = None
    img = fs.select_one("div.col-1 img[src*='LegendImages']")
    if img is not None:
        carbon = CARBON.get(img["src"].rsplit("/", 1)[-1])
    return MenuItem(
        rec_num=rec_num,
        portion=portion,
        name=_clean(name_el.get_text()),
        station=station,
        serving_size=_clean(size_el.get_text()) if size_el else None,
        carbon=carbon,
    )


def parse_report(html: str) -> dict[str, Nutrition | None]:
    """nutRpt.aspx response -> {'RECNUM*PORTION': Nutrition, or None if every value is dashes}.

    Keys follow the order of the rows, which matches the order of the POSTed items.
    """
    soup = _soup(html)
    if not soup.find(string=re.compile("Totals For Meal")):
        raise StructureError("report page has no 'Totals For Meal' section")
    out: dict[str, Nutrition | None] = {}
    for head in soup.select("div.header-col-1"):
        a = head.find("a", href=_REC)
        if a is None:
            continue  # the column header row ("Individual Nutrition Information")
        rec_num, portion = split_rec(_REC.search(a["href"]).group(1))
        values: dict[str, float | None] = {}
        for col in head.find_next_siblings("div", limit=8):
            classes = col.get("class") or []
            if "header-col-1" in classes:
                break
            if not any(c in classes for c in ("col-1", "col-2", "col-3")):
                continue
            for line in col.get_text("\n").split("\n"):
                line = _clean(line)
                m = re.match(r"^([A-Za-z-]+):\s*(.*?)\s*(?:\([\d. ]+\))?$", line)
                if m and m.group(1) in REPORT_FIELDS:
                    values[REPORT_FIELDS[m.group(1)]] = parse_number(m.group(2))
        if not values:
            raise StructureError(f"report row {rec_num} has no nutrient values")
        n = Nutrition(**values)
        out[f"{rec_num}*{portion}"] = None if n.is_empty() else n
    return out


def parse_label(html: str, rec_key: str) -> Label:
    """label.aspx -> Label. 'Nutritional Information is not available' -> available=False.

    The page does not repeat its own recipe number, so the caller passes the RecNumAndPort
    it requested (e.g. '150056*2/3').
    """
    soup = _soup(html)
    rec_num, portion = split_rec(rec_key)
    name = None
    for h2 in soup.find_all("h2"):
        prev = h2.find_previous("h2")
        if prev is not None and _clean(prev.get_text()) == "Nutrition Report":
            name = _clean(h2.get_text())
            break

    if soup.find("h2", string=re.compile("not available", re.I)):
        return Label(rec_num=rec_num, portion=portion, name=name, available=False)

    facts = soup.select_one("#facts")
    specs = soup.select_one("#specs")
    if facts is None or specs is None:
        raise StructureError("label has neither nutrition facts nor a 'not available' notice")

    ftext = _clean(facts.get_text(" "))
    serving = re.search(r"Serving Size\s+(.+?)\s+Calories", ftext)
    cal = re.search(r"Calories\s+([\d.]+|-[\s-]*)", ftext)
    values: dict[str, float | None] = {"calories": parse_number(cal.group(1)) if cal else None}
    table = specs.find("table")
    ttext = _clean(table.get_text(" ")) if table else ""
    for label_name, field in LABEL_FIELDS.items():
        mm = re.search(rf"(?<![\w.]){re.escape(label_name)}\s+((?:\d+(?:\.\d+)?)|(?:-\s*)+)\s*(g|mg)", ttext)
        values[field] = parse_number(mm.group(1)) if mm else None

    ingredients = allergens = None
    for p in soup.find_all("p"):
        b = p.find("b")
        if b is None:
            continue
        key = _clean(b.get_text()).rstrip(":").upper()
        body = _clean(p.get_text()[len(b.get_text()):])
        if key == "INGREDIENTS":
            ingredients = body or None
        elif key == "ALLERGENS":
            allergens = body or None
    return Label(
        rec_num=rec_num,
        portion=portion,
        name=name,
        available=True,
        serving_size=serving.group(1) if serving else None,
        nutrition=Nutrition(**values),
        ingredients=ingredients,
        allergens=split_allergens(allergens),
    )


def split_allergens(text: str | None) -> list[str]:
    """'Milk, Eggs, Wheat' -> ['eggs', 'milk', 'wheat'] (lower case, sorted, de-duplicated)."""
    if not text:
        return []
    parts = re.split(r"[,;/]| and ", text)
    return sorted({_clean(p).lower() for p in parts if _clean(p)})


# ---- diet tags ---------------------------------------------------------------------------

# Words that make a dish not vegetarian when they appear in the ingredients or name.
_MEAT = re.compile(
    r"\b(chicken|beef|pork|turkey|ham|bacon|sausage|pepperoni|salami|prosciutto|chorizo|veal|lamb|"
    r"duck|meat|meatballs?|steak|brisket|gelatin|lard|anchov(?:y|ies)|fish|salmon|tuna|cod|pollock|"
    r"flounder|tilapia|haddock|catfish|swai|shrimp|crab|lobster|clams?|mussels?|scallops?|oysters?|"
    r"squid|calamari|pastrami|bologna|hot ?dogs?|frankfurters?|pancetta|guanciale|carnitas|"
    r"bone broth|oyster sauce|fish sauce)\b",
    re.I,
)
# Words that make a vegetarian dish not vegan.
_ANIMAL = re.compile(
    r"\b(milk|butter|cheese|cream|whey|casein|caseinate|yogurt|ghee|egg|eggs|honey|lactose|"
    r"buttermilk|mayonnaise|parmesan|mozzarella|ricotta)\b",
    re.I,
)
_MEAT_ALLERGENS = {"fish", "shellfish", "crustacean shellfish", "molluscan shellfish"}
_ANIMAL_ALLERGENS = {"milk", "eggs", "egg"}
_NOT_DAIRY = re.compile(r"\b(coconut|soy|oat|almond|rice|cashew|peanut|cocoa)\s+(milk|butter|cream)\b", re.I)


def derive_tags(name: str, ingredients: str | None, allergens: list[str], carbon: str | None) -> list[str]:
    """Tags for filters. Diet tags are INFERRED from ingredient text and need a known ingredient list.

    The site publishes no vegetarian/vegan flags, so these are best-effort and the UI always says
    "inferred from ingredients; verify with dining staff". Without ingredients we add no diet tag.
    """
    tags: set[str] = set()
    if ingredients and re.match(r"\s*BUILD YOUR OWN", ingredients, re.I):
        tags.add("build_your_own")  # station placeholder listed at 0 kcal; not a real dish
    if carbon:
        tags.add(f"carbon_{carbon}")
    alls = {a.lower() for a in allergens}
    if alls & {"peanuts", "peanut", "tree nuts", "tree nut", "nuts"}:
        tags.add("contains_nuts")
    for a in alls:
        tags.add("contains_" + re.sub(r"[^a-z]+", "_", a).strip("_"))
    if ingredients:
        text = f"{name} {ingredients}"
        if not _MEAT.search(text) and not (alls & _MEAT_ALLERGENS):
            tags.add("vegetarian")
            plant_text = _NOT_DAIRY.sub(" ", text)
            if not _ANIMAL.search(plant_text) and not (alls & _ANIMAL_ALLERGENS):
                tags.add("vegan")
    return sorted(tags)


def build_item(row: MenuItem, nutrition: Nutrition | None, label: Label | None) -> Item:
    """Merge a menu row, its report nutrition, and (if fetched) its label extras."""
    if nutrition is None and label is not None and label.available:
        nutrition = label.nutrition  # report had dashes; the label may still have values
    ingredients = label.ingredients if label else None
    allergens = label.allergens if label else []
    return Item(
        rec_num=row.rec_num,
        portion=row.portion,
        name=row.name,
        station=row.station,
        serving_size=row.serving_size,
        nutrition=nutrition,
        ingredients=ingredients,
        allergens=allergens,
        tags=derive_tags(row.name, ingredients, allergens, row.carbon),
        label_fetched=label is not None,
    )
