"""Rough fridge or pantry life for common groceries, used to suggest an expiry date the user can edit.

These are conservative typical values for unopened, properly stored food, not safety guidance. The
review table marks them as estimates, and nothing is ever thrown out automatically.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

# Longest matching phrase wins, so "frozen spinach" beats "spinach".
_DAYS = {
    "spinach": 5, "lettuce": 5, "salad": 4, "arugula": 4, "kale": 6, "herbs": 5, "cilantro": 5, "parsley": 6,
    "basil": 4, "mushroom": 5, "berries": 4, "strawberr": 4, "raspberr": 3, "blueberr": 7, "avocado": 4,
    "banana": 5, "tomato": 6, "cucumber": 7, "zucchini": 6, "broccoli": 5, "cauliflower": 7, "pepper": 7,
    "carrot": 21, "celery": 14, "apple": 30, "orange": 21, "lemon": 21, "lime": 21, "grape": 7,
    "potato": 30, "onion": 30, "garlic": 60, "ginger": 21,
    "milk": 7, "cream": 10, "yogurt": 14, "yoghurt": 14, "kefir": 10, "butter": 60, "egg": 28,
    "paneer": 7, "tofu": 7, "hummus": 7, "cheddar": 30, "parmesan": 60, "mozzarella": 10, "ricotta": 7,
    "feta": 14, "cheese": 21,
    "chicken": 2, "turkey": 2, "ground beef": 2, "beef": 4, "pork": 4, "lamb": 4, "sausage": 3,
    "bacon": 7, "ham": 5, "fish": 2, "salmon": 2, "shrimp": 2, "tuna steak": 2,
    "bread": 5, "tortilla": 14, "naan": 5, "juice": 10,
    "frozen": 180, "canned": 730, "can ": 730, "dried": 365, "rice": 365, "pasta": 365, "flour": 240,
    "lentil": 365, "beans": 365, "chickpea": 365, "oats": 240, "sugar": 730, "salt": 1825, "oil": 365,
    "spice": 365, "sauce": 180, "honey": 730, "nuts": 120, "peanut butter": 180,
}
_KEYS = sorted(_DAYS, key=len, reverse=True)


def estimated_days(name: str, unit: str = "") -> int | None:
    text = f" {str(name).lower()} {str(unit).lower()} "
    if re.search(r"\bcans?\b", text):
        return _DAYS["canned"]
    for key in _KEYS:
        if key in text:
            return _DAYS[key]
    return None


def estimated_expiry(name: str, unit: str = "", today: date | None = None) -> date | None:
    days = estimated_days(name, unit)
    return None if days is None else (today or date.today()) + timedelta(days=days)
