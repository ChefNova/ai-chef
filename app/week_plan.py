"""Plan a few dinners that together use up what is about to expire, with as little shopping as possible.

The recipes come from the usual pipeline, already through the hard filters. Planning is local and
deterministic: each night takes the recipe that uses the most not-yet-used "use soon" food, then the most
pantry items, then needs the fewest purchases, and its amounts are taken out of a simulated pantry, so the
next night only counts what would really be left.
"""
from __future__ import annotations

import copy

from app.recipe_recommendations import _ingredient, pantry_stock
from app.units import clean_unit, convert, total_in

SOON_WEIGHT = 3
MISSING_WEIGHT = 2


def _take(stock: dict[str, dict[str, float]], name: str, amount: tuple[float, str] | None) -> None:
    units = stock.get(name)
    if not units:
        return
    if not amount:
        return  # no amount given: the food is used, but how much is unknown, so the stock stays
    need, unit = float(amount[0]), amount[1]
    for have_unit in list(units):
        if need <= 1e-9:
            break
        converted = convert(need, unit, have_unit)
        if converted is None:
            continue
        taken = min(converted, units[have_unit])
        units[have_unit] = round(units[have_unit] - taken, 6)
        need -= convert(taken, have_unit, unit) or 0
        if units[have_unit] <= 1e-9:
            del units[have_unit]
    if not units:
        del stock[name]


def _needs(recipe: dict, stock: dict[str, dict[str, float]]) -> tuple[list[str], list[str], list[dict]]:
    """(in stock, missing, shopping lines) for a recipe against the simulated pantry."""
    amounts = recipe.get("ingredient_amounts") or {}
    have, missing, lines = [], [], []
    for item in recipe.get("ingredients") or []:
        key = _ingredient(item)
        amount = amounts.get(key)
        units = stock.get(key)
        if units and not amount:
            have.append(item)
            continue
        available = (total_in(units, amount[1]) if units else 0.0) if amount else 0.0
        if amount and available is None:
            have.append(item)  # stocked in a unit that does not compare; the recipe card says "check"
            continue
        short = round(amount[0] - available, 3) if amount else None
        if amount and short <= 1e-9:
            have.append(item)
        else:
            missing.append(item)
            lines.append({"name": item, "quantity": short if amount else None,
                          "unit": clean_unit(amount[1]) if amount and amount[1] else "",
                          "note": f"for {recipe.get('title') or 'a recipe'}"})
    return have, missing, lines


def plan_week(recipes: list[dict], pantry: list[dict], use_soon: list[str], nights: int = 3) -> dict:
    """{"nights": [{"recipe", "uses_soon", "uses", "to_buy"}], "unused_soon": [...], "shopping": [...]}"""
    stock = copy.deepcopy(pantry_stock(pantry))
    soon_left = {_ingredient(name): name for name in use_soon}
    remaining = list(recipes)
    plan = []
    for _ in range(max(0, int(nights))):
        best = None
        for index, recipe in enumerate(remaining):
            have, missing, lines = _needs(recipe, stock)
            soon = [item for item in have if _ingredient(item) in soon_left]
            score = SOON_WEIGHT * len(soon) + len(have) - MISSING_WEIGHT * len(missing)
            key = (score, len(soon), -len(missing), -index)
            if best is None or key > best[0]:
                best = (key, index, recipe, have, soon, lines)
        if best is None:
            break
        _key, index, recipe, have, soon, lines = best
        amounts = recipe.get("ingredient_amounts") or {}
        for item in [*have, *(line["name"] for line in lines)]:
            # Missing items still use up whatever part of them is in the pantry.
            _take(stock, _ingredient(item), amounts.get(_ingredient(item)))
        for item in soon:
            soon_left.pop(_ingredient(item), None)
        plan.append({"recipe": recipe, "uses_soon": soon, "uses": have, "to_buy": lines})
        remaining.pop(index)
    shopping: dict[tuple[str, str], dict] = {}
    for night in plan:
        for line in night["to_buy"]:
            key = (_ingredient(line["name"]), line["unit"])
            if key in shopping and shopping[key]["quantity"] is not None and line["quantity"] is not None:
                shopping[key]["quantity"] = round(shopping[key]["quantity"] + line["quantity"], 3)
                shopping[key]["note"] = "for the week's plan"
            elif key not in shopping:
                shopping[key] = dict(line)
    return {"nights": plan, "unused_soon": list(soon_left.values()), "shopping": list(shopping.values())}
