"""Kitchen unit conversion, so "1 lb chicken" and "200 g chicken" are one pantry item and a recipe's
"2 tbsp" can be checked against a pantry's "1 cup".

Only units of the same kind convert: mass to mass, volume to volume, and counts to counts. Mass and
volume never convert into each other, because that needs a density the app does not know.
"""
from __future__ import annotations

import re

_MASS = {"g": 1.0, "kg": 1000.0, "mg": 0.001, "oz": 28.349523125, "lb": 453.59237}
_VOLUME = {
    "ml": 1.0, "l": 1000.0, "tsp": 4.92892159375, "tbsp": 14.78676478125, "cup": 236.5882365,
    "fl oz": 29.5735295625, "pint": 473.176473, "quart": 946.352946, "gallon": 3785.411784,
}
_COUNT = {"count": 1.0, "dozen": 12.0}

_ALIASES = {
    "gram": "g", "grams": "g", "gr": "g", "kilogram": "kg", "kilograms": "kg", "kgs": "kg",
    "milligram": "mg", "milligrams": "mg",
    "ounce": "oz", "ounces": "oz", "pound": "lb", "pounds": "lb", "lbs": "lb",
    "milliliter": "ml", "milliliters": "ml", "millilitre": "ml", "millilitres": "ml", "mls": "ml",
    "liter": "l", "liters": "l", "litre": "l", "litres": "l", "ltr": "l",
    "teaspoon": "tsp", "teaspoons": "tsp", "tsps": "tsp", "tablespoon": "tbsp", "tablespoons": "tbsp",
    "tbsps": "tbsp", "tbs": "tbsp", "cups": "cup", "c": "cup",
    "floz": "fl oz", "fl. oz": "fl oz", "fluid ounce": "fl oz", "fluid ounces": "fl oz",
    "pints": "pint", "pt": "pint", "quarts": "quart", "qt": "quart", "gallons": "gallon", "gal": "gallon",
    "": "count", "each": "count", "ea": "count", "ct": "count", "piece": "count", "pieces": "count",
    "pc": "count", "pcs": "count", "item": "count", "items": "count", "whole": "count", "x": "count",
    "doz": "dozen", "dozens": "dozen",
}


def clean_unit(unit: str | None) -> str:
    """Lowercase, single spaces, no trailing dots, aliases resolved ("Tablespoons" -> "tbsp")."""
    text = re.sub(r"\s+", " ", str(unit or "").strip().lower()).rstrip(".")
    return _ALIASES.get(text, text)


def _kind(unit: str) -> tuple[str, float] | None:
    for kind, table in (("mass", _MASS), ("volume", _VOLUME), ("count", _COUNT)):
        if unit in table:
            return kind, table[unit]
    return None


def convertible(a: str | None, b: str | None) -> bool:
    ka, kb = _kind(clean_unit(a)), _kind(clean_unit(b))
    if ka is None or kb is None:
        return clean_unit(a) == clean_unit(b)
    return ka[0] == kb[0]


def convert(quantity: float, from_unit: str | None, to_unit: str | None) -> float | None:
    """quantity in from_unit expressed in to_unit, or None when they are not the same kind.

    Two unknown units ("can", "bag") convert only when they are the same word.
    """
    source, target = clean_unit(from_unit), clean_unit(to_unit)
    if source == target:
        return float(quantity)
    ks, kt = _kind(source), _kind(target)
    if ks is None or kt is None or ks[0] != kt[0]:
        return None
    return float(quantity) * ks[1] / kt[1]


def total_in(stock: dict[str, float], unit: str | None) -> float | None:
    """The sum of every stock entry ({unit: quantity}) that converts to unit, or None if none does."""
    total, found = 0.0, False
    for stock_unit, quantity in stock.items():
        value = convert(quantity, stock_unit, unit)
        if value is not None:
            total += value
            found = True
    return total if found else None
