"""Build a plate: pick dishes from one menu that reach a protein target near a calorie target.

Exact small knapsack (dynamic programming over protein grams) instead of a guess:
  among plates of at most `max_items` distinct dishes (one serving each) whose protein reaches
  the target, return the one with the FEWEST calories, then report how that compares with the
  calorie target. If no plate reaches the target, return the plate with the most protein.
A greedy protein-per-calorie baseline is kept for comparison (tests check DP <= greedy kcal).

This is a suggestion tool, not advice: the UI shows it as "one way to hit X g of protein".
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Candidate:
    id: int
    name: str
    calories: float
    protein_g: float
    carbs_g: float = 0.0
    fat_g: float = 0.0
    station: str | None = None


@dataclass
class Plate:
    items: list[Candidate]
    protein_target: float
    kcal_target: float | None
    method: str

    @property
    def calories(self) -> float:
        return sum(c.calories for c in self.items)

    @property
    def protein_g(self) -> float:
        return sum(c.protein_g for c in self.items)

    @property
    def meets_protein(self) -> bool:
        return self.protein_g + 1e-9 >= self.protein_target

    @property
    def kcal_delta(self) -> float | None:
        return None if self.kcal_target is None else self.calories - self.kcal_target

    def as_dict(self) -> dict:
        return {
            "method": self.method, "protein_target": self.protein_target, "kcal_target": self.kcal_target,
            "calories": round(self.calories), "protein_g": round(self.protein_g, 1),
            "carbs_g": round(sum(c.carbs_g for c in self.items), 1),
            "fat_g": round(sum(c.fat_g for c in self.items), 1),
            "meets_protein": self.meets_protein,
            "kcal_delta": None if self.kcal_delta is None else round(self.kcal_delta),
            "items": [{"id": c.id, "name": c.name, "station": c.station, "calories": round(c.calories),
                       "protein_g": round(c.protein_g, 1)} for c in self.items],
        }


def eligible(cands: list[Candidate], min_kcal: float = 30) -> list[Candidate]:
    """Drop condiments/toppings (< min_kcal per serving) and dishes with no protein.
    Callers also drop items with unknown nutrition and build-your-own placeholders."""
    seen, out = set(), []
    for c in cands:
        if c.calories >= min_kcal and c.protein_g > 0 and c.id not in seen:
            seen.add(c.id)
            out.append(c)
    return out


def build_plate(cands: list[Candidate], protein_target: float, kcal_target: float | None = None,
                max_items: int = 4) -> Plate:
    if protein_target <= 0:
        raise ValueError("protein target must be positive")
    if not 1 <= max_items <= 8:
        raise ValueError("max_items must be 1..8")
    cands = eligible(cands)
    # Whole grams, rounded conservatively (target up, each dish down): a plate the DP says
    # reaches P really has at least protein_target grams.
    P = math.ceil(protein_target - 1e-9)
    INF = float("inf")
    # best[k][p] = min kcal using exactly k dishes whose protein, capped at P, is p.
    best = [[INF] * (P + 1) for _ in range(max_items + 1)]
    best[0][0] = 0.0
    # Dishes outermost and k descending, so each dish is used at most once (0/1 knapsack).
    # history[i] records which cells dish i improved and where they came from, to rebuild plates.
    history: list[dict[tuple[int, int], tuple[int, int]]] = []
    for c in cands:
        gp = math.floor(c.protein_g + 1e-9)
        changes: dict[tuple[int, int], tuple[int, int]] = {}
        for k in range(max_items, 0, -1):
            prev_row, row = best[k - 1], best[k]
            for p in range(P, -1, -1):
                if prev_row[p] == INF:
                    continue
                q = min(P, p + gp)
                v = prev_row[p] + c.calories
                if v < row[q] - 1e-9:
                    row[q] = v
                    changes[(k, q)] = (k - 1, p)
        history.append(changes)

    def rebuild(k: int, p: int) -> list[Candidate]:
        # The last dish (before the current point) that set (k, p) is in the plate; its predecessor
        # cell was last set by an earlier dish, so keep walking backwards.
        items = []
        i = len(cands) - 1
        while k > 0:
            while (k, p) not in history[i]:
                i -= 1
            k, p = history[i][(k, p)]
            items.append(cands[i])
            i -= 1
        return items[::-1]

    hits = [(best[k][P], k) for k in range(1, max_items + 1) if best[k][P] < INF]
    if hits:
        _, k = min(hits)
        return Plate(rebuild(k, P), protein_target, kcal_target, "exact")
    # Target unreachable: most protein, then fewest kcal.
    reach = [(p, -best[k][p], k) for k in range(1, max_items + 1) for p in range(P + 1) if best[k][p] < INF]
    if not reach:
        return Plate([], protein_target, kcal_target, "exact")
    p, _, k = max(reach)
    return Plate(rebuild(k, p), protein_target, kcal_target, "exact")


def greedy_plate(cands: list[Candidate], protein_target: float, kcal_target: float | None = None,
                 max_items: int = 4) -> Plate:
    """Baseline: take the best protein-per-calorie dishes until the target is reached."""
    picked: list[Candidate] = []
    for c in sorted(eligible(cands), key=lambda c: c.protein_g / c.calories, reverse=True):
        if len(picked) == max_items or sum(x.protein_g for x in picked) >= protein_target:
            break
        picked.append(c)
    return Plate(picked, protein_target, kcal_target, "greedy")
