"""What a meal costs, from the prices on the user's own receipts.

Each pantry row can carry a unit cost: the price paid for one of its units. The receipt line already
prints the price, so it is read from there, and the user can type or correct it. A recipe's cost is the
amount of each pantry ingredient it uses times that unit cost. Ingredients without a price, without an
amount, or not in the pantry are listed, never guessed.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app.recipe_recommendations import _ingredient
from app.units import convert

# A price is the last money amount on the line: "SPINACH 5OZ 2.49" or "1.12 lb @ 2.99/lb 3.35".
_MONEY = re.compile(r"(?<![\d.,])\$?(\d{1,4}[.,]\d{2})(?![\d/])(?!\s*/\s*(?:lb|kg|oz|g|ea)\b)")


def price_from_line(line: str | None) -> float | None:
    """The amount paid for one receipt line, or None when the line shows no price."""
    amounts = _MONEY.findall(str(line or ""))
    if not amounts:
        return None
    value = float(amounts[-1].replace(",", "."))
    return value if 0 < value < 1000 else None


def unit_cost_from_price(price, quantity) -> float | None:
    """Price paid for the whole row, divided over its quantity."""
    try:
        price, quantity = float(price), float(quantity)
    except (TypeError, ValueError):
        return None
    if price < 0 or quantity <= 0 or price != price:
        return None
    return round(price / quantity, 6)


def _cost(row: dict) -> float | None:
    try:
        value = float(row.get("Unit cost"))
    except (TypeError, ValueError):
        return None
    return value if value >= 0 and value == value else None


def recipe_cost(recipe: dict, pantry: list[dict]) -> dict:
    """{"cost": dollars for the priced pantry part or None, "priced": names, "unpriced": in the pantry but
    not priceable, "to_buy": not in the pantry}."""
    amounts = recipe.get("ingredient_amounts") or {}
    total, priced, unpriced, to_buy = 0.0, [], [], []
    for item in recipe.get("ingredients") or []:
        key = _ingredient(item)
        rows = [row for row in pantry if _ingredient(row.get("Ingredient", "")) == key and _positive(row)]
        if not rows:
            to_buy.append(item)
            continue
        amount = amounts.get(key)
        if not amount:
            unpriced.append(item)
            continue
        need, unit = float(amount[0]), amount[1]
        spent, counted = 0.0, False
        for row in rows:
            cost = _cost(row)
            converted = convert(need, unit, row.get("Unit") or "count")
            if cost is None or converted is None or need <= 0:
                continue
            take = min(converted, float(row["Quantity"]))
            spent += take * cost
            need -= convert(take, row.get("Unit") or "count", unit) or 0
            counted = True
        if counted:
            total += spent
            priced.append(item)
        else:
            unpriced.append(item)
    return {"cost": round(total, 2) if priced else None, "priced": priced, "unpriced": unpriced, "to_buy": to_buy}


def used_cost(uses: list[tuple[str, str, float]], pantry: list[dict]) -> float | None:
    """Cost of the amounts taken out after cooking: (ingredient, unit, amount) in each pantry row's unit."""
    total, any_priced = 0.0, False
    for name, unit, amount in uses:
        if amount <= 0:
            continue
        for row in pantry:
            if _ingredient(row.get("Ingredient", "")) == _ingredient(name) and str(row.get("Unit") or "") == str(unit):
                cost = _cost(row)
                if cost is not None:
                    total += amount * cost
                    any_priced = True
                break
    return round(total, 2) if any_priced else None


def week_summary(cooked, now: datetime | None = None, days: int = 7) -> dict:
    """Meals cooked in the last `days` days and what the priced ones cost."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    recent = [meal for meal in cooked if (_when(meal.at) or now) >= since]
    priced = [meal.cost for meal in recent if meal.cost is not None]
    return {"meals": len(recent), "priced_meals": len(priced), "cost": round(sum(priced), 2) if priced else None}


def money(value: float | None) -> str:
    return "–" if value is None else f"${value:,.2f}"


def _when(text: str | None) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _positive(row: dict) -> bool:
    try:
        return float(row.get("Quantity") or 0) > 0
    except (TypeError, ValueError):
        return False
