"""Plate builder: exact DP checked against brute force on small menus, and on a real menu."""

import itertools
import random

import pytest

from app.services.plate_builder import Candidate, build_plate, eligible, greedy_plate


def brute_force(cands, target, k):
    best = None
    pool = eligible(cands)
    for n in range(1, k + 1):
        for combo in itertools.combinations(pool, n):
            # DP works in whole grams (each dish floored), so compare on the same terms.
            if sum(int(c.protein_g) for c in combo) >= target:
                kcal = sum(c.calories for c in combo)
                if best is None or kcal < best:
                    best = kcal
    return best


def make(n, seed):
    rng = random.Random(seed)
    return [Candidate(i, f"d{i}", rng.uniform(40, 900), rng.uniform(0.5, 45)) for i in range(n)]


@pytest.mark.parametrize("seed", range(25))
def test_dp_matches_brute_force(seed):
    cands = make(12, seed)
    target = random.Random(seed).choice([20, 35, 50, 80])
    plate = build_plate(cands, target, max_items=3)
    expected = brute_force(cands, target, 3)
    if expected is None:
        assert not plate.meets_protein
    else:
        assert plate.meets_protein
        assert plate.calories == pytest.approx(expected)
        assert len(plate.items) <= 3 and len({c.id for c in plate.items}) == len(plate.items)


def test_dp_never_worse_than_greedy():
    for seed in range(40):
        cands = make(20, seed)
        dp, gr = build_plate(cands, 40, max_items=4), greedy_plate(cands, 40, max_items=4)
        if gr.meets_protein:
            assert dp.meets_protein and dp.calories <= gr.calories + 1e-9


def test_simple_case():
    c = [Candidate(1, "chicken", 300, 40), Candidate(2, "tofu", 200, 20), Candidate(3, "beans", 250, 15),
         Candidate(4, "salad", 100, 3), Candidate(5, "eggs", 150, 12), Candidate(6, "shake", 400, 45)]
    p = build_plate(c, 60, kcal_target=600)
    assert {i.name for i in p.items} == {"chicken", "tofu"} and p.calories == 500 and p.kcal_delta == -100
    assert greedy_plate(c, 60).calories == 700      # greedy takes chicken + shake


def test_unreachable_target_returns_most_protein():
    c = [Candidate(1, "a", 100, 10), Candidate(2, "b", 100, 12)]
    p = build_plate(c, 100, max_items=2)
    assert not p.meets_protein and p.protein_g == 22


def test_condiments_and_zero_protein_are_skipped():
    c = [Candidate(1, "mayo", 20, 5), Candidate(2, "juice", 120, 0), Candidate(3, "fish", 200, 30)]
    assert [i.name for i in build_plate(c, 25).items] == ["fish"]


def test_empty_and_bad_inputs():
    assert build_plate([], 30).items == []
    with pytest.raises(ValueError):
        build_plate([], 0)
    with pytest.raises(ValueError):
        build_plate([], 30, max_items=0)


def test_fractional_protein_is_rounded_conservatively():
    # 2 x 14.9 g = 29.8 g: must NOT be reported as meeting a 30 g target.
    c = [Candidate(1, "a", 100, 14.9), Candidate(2, "b", 100, 14.9), Candidate(3, "c", 500, 31)]
    p = build_plate(c, 30)
    assert p.meets_protein and p.protein_g >= 30 and [i.name for i in p.items] == ["c"]


def test_real_menu(app):
    from app import db
    from app.services import menus as M
    from app.views import plate_candidates

    with app.test_request_context():
        s = db()
        loc = M.location_by_num(s, "13")
        import datetime as dt
        cands = plate_candidates(s, loc, dt.date(2026, 12, 2), "lunch", M.MenuFilters())
        assert len(cands) > 100
        p = build_plate(cands, 60, 900, max_items=4)
        assert p.meets_protein and p.calories <= greedy_plate(cands, 60, 900, 4).calories + 1e-9
