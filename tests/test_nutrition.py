"""Nutrition math: servings x values, rounding, unknowns, totals, summaries."""

import datetime as dt

import pytest
from sqlalchemy import select

from app.models import FoodItem, LogEntry, User, make_sessionmaker
from app.services import nutrition as N


def test_scale_keeps_unknowns():
    assert N.scale({"calories": 200.0, "fiber_g": None}, 1.5) == {"calories": 300.0, "fiber_g": None}
    with pytest.raises(ValueError):
        N.scale({"calories": 1.0}, -1)


@pytest.mark.parametrize("field, value, expected", [
    ("calories", 484.383, 484.0), ("calories", 36.5, 36.0), ("calories", 37.5, 38.0),   # banker's rounding
    ("protein_g", 17.679, 17.7), ("sodium_mg", 1200.75, 1200.8), ("protein_g", None, None),
])
def test_round_value(field, value, expected):
    assert N.round_value(field, value) == expected


def test_totals_count_missing_instead_of_zero():
    t = N.Totals()
    t.add({"calories": 100.0, "protein_g": 10.0, "fiber_g": None}, 2)
    t.add({"calories": 50.0, "protein_g": None, "fiber_g": 3.0}, 1)
    assert t.values["calories"] == 250.0 and t.values["protein_g"] == 20.0 and t.values["fiber_g"] == 3.0
    assert t.missing == {"fiber_g": 1, "protein_g": 1}
    assert t.as_dict()["incomplete"] == {"fiber_g": 1, "protein_g": 1}


@pytest.mark.parametrize("raw, ok", [
    ("1", 1.0), ("0.5", 0.5), ("1.25", 1.25), (2, 2.0), ("20", 20.0),
    ("0", None), ("-1", None), ("0.3", None), ("21", None), ("abc", None), (None, None), ("nan", None),
])
def test_parse_servings(raw, ok):
    if ok is None:
        with pytest.raises(ValueError):
            N.parse_servings(raw)
    else:
        assert N.parse_servings(raw) == ok


def test_macro_split():
    assert N.macro_split({"protein_g": 25, "carbs_g": 25, "total_fat_g": 0}) == {"protein": 50.0, "carbs": 50.0, "fat": 0.0}
    assert N.macro_split({"protein_g": 0, "carbs_g": 0, "total_fat_g": 0}) == {"protein": 0.0, "carbs": 0.0, "fat": 0.0}
    s = N.macro_split({"protein_g": 30, "carbs_g": 40, "total_fat_g": 20})   # 120 + 160 + 180 = 460 kcal
    assert s == {"protein": 26.1, "carbs": 34.8, "fat": 39.1}


@pytest.fixture()
def session(tmp_path):
    Session = make_sessionmaker(f"sqlite:///{(tmp_path / 'n.sqlite3').as_posix()}")
    with Session() as s:
        d = dt.date(2026, 12, 2)
        s.add_all([
            FoodItem(rec_num="000001", portion="1", name_normalized="a", display_name="A", calories=200, protein_g=20,
                     carbs_g=10, total_fat_g=5, first_seen=d, last_seen=d),
            FoodItem(rec_num="000002", portion="1", name_normalized="b", display_name="B", calories=None,
                     protein_g=None, first_seen=d, last_seen=d),
            User(email="u@x", password_hash="x"),
        ])
        s.commit()
        yield s


def test_daily_series_and_summary(session):
    a = session.scalar(select(FoodItem).where(FoodItem.rec_num == "000001"))
    b = session.scalar(select(FoodItem).where(FoodItem.rec_num == "000002"))
    u = session.scalar(select(User))
    end = dt.date(2026, 12, 2)
    session.add_all([
        LogEntry(user_id=u.id, food_item_id=a.id, servings=1.5, meal="lunch", eaten_on=end),
        LogEntry(user_id=u.id, food_item_id=b.id, servings=1, meal="lunch", eaten_on=end),
        LogEntry(user_id=u.id, food_item_id=a.id, servings=1, meal="dinner", eaten_on=end - dt.timedelta(days=2)),
    ])
    session.commit()
    week = N.daily_series(session, u.id, end, 7)
    assert [r["calories"] for r in week] == [0, 0, 0, 0, 200, 0, 300]
    assert week[-1]["entries"] == 2
    s = N.summary(session, u.id, end, "week")
    assert s["totals"]["calories"] == 500 and s["totals"]["protein_g"] == 50
    # B publishes nothing (1 entry); A only has calories/protein/carbs/fat, so its 2 entries miss the rest.
    core = {"calories", "protein_g", "carbs_g", "total_fat_g"}
    assert s["incomplete"] == {k: (1 if k in core else 3) for k in N.NUTRIENTS}
    assert s["days_logged"] == 2 and s["daily_average"]["calories"] == 250
    assert N.summary(session, u.id, end, "day")["totals"]["calories"] == 300
    top = N.most_logged(session, u.id)
    assert top[0][0].display_name == "A" and top[0][1] == 2
