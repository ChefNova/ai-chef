"""After a recipe is chosen: scaling servings, taking cooked food out of the pantry, shopping for the
rest, step timers, and recognizing a receipt that was already added."""
from __future__ import annotations

import copy
import hashlib
import re

from app.recipe_recommendations import _ingredient, pantry_stock
from app.units import clean_unit, convert, total_in


def scale_recipe(recipe: dict, factor: float) -> dict:
    """A copy with every amount (and servings) multiplied by factor."""
    scaled = copy.deepcopy(recipe)
    if factor <= 0 or factor == 1:
        return scaled
    scaled["ingredient_amounts"] = {
        name: (round(amount[0] * factor, 3), amount[1])
        for name, amount in (recipe.get("ingredient_amounts") or {}).items()
    }
    if recipe.get("servings"):
        scaled["servings"] = round(recipe["servings"] * factor, 2)
    return scaled


def servings_factor(recipe: dict, wanted: float) -> float:
    base = recipe.get("servings")
    return wanted / base if base and wanted and wanted > 0 else 1.0


def deduction_rows(recipe: dict, pantry: list[dict]) -> list[dict]:
    """One row per recipe ingredient that is in the pantry, with the amount to take out in the pantry
    row's own unit. When the recipe gives no amount, or one that does not convert, "Use" is 0 and the
    note says so, so the user decides instead of the app guessing."""
    amounts = recipe.get("ingredient_amounts") or {}
    rows = []
    for item in recipe.get("ingredients") or []:
        key = _ingredient(item)
        matches = [row for row in pantry if _ingredient(row.get("Ingredient", "")) == key and _positive(row)]
        if not matches:
            continue
        row = matches[0]
        have, unit = float(row["Quantity"]), str(row.get("Unit") or "count")
        amount = amounts.get(key)
        use, note = 0.0, "The recipe gives no amount. Enter what you used."
        if amount:
            converted = convert(amount[0], amount[1], unit)
            if converted is not None:
                use, note = round(min(converted, have), 3), ""
                if converted > have + 1e-9:
                    note = "The recipe needs more than you have; all of it is taken out."
            else:
                note = f"The recipe says {amount[0]:g} {amount[1]}, which does not convert to {unit}."
        rows.append({"Ingredient": row["Ingredient"], "In pantry": have, "Unit": unit, "Use": use, "Note": note})
    return rows


def _positive(row: dict) -> bool:
    try:
        return float(row.get("Quantity") or 0) > 0
    except (TypeError, ValueError):
        return False


def shopping_lines(recipe: dict, pantry: list[dict]) -> list[dict]:
    """What to buy to cook this recipe: each missing ingredient, with the shortfall when amounts are known."""
    stock = pantry_stock(pantry)
    amounts = recipe.get("ingredient_amounts") or {}
    lines = []
    for item in recipe.get("ingredients") or []:
        key = _ingredient(item)
        amount = amounts.get(key)
        have_units = stock.get(key)
        if have_units and not amount:
            continue  # In the pantry, and no amount to compare: nothing to buy.
        if amount:
            have = total_in(have_units, amount[1]) if have_units else 0.0
            if have is None:
                continue  # Stocked in a unit that cannot be compared; the card already says "check".
            short = round(amount[0] - have, 3)
            if short > 1e-9:
                lines.append({"name": item, "quantity": short, "unit": clean_unit(amount[1]) if amount[1] else "",
                              "note": f"for {recipe.get('title') or 'a recipe'}"})
        else:
            lines.append({"name": item, "quantity": None, "unit": "", "note": f"for {recipe.get('title') or 'a recipe'}"})
    return lines


_DURATION = re.compile(
    r"(\d+(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(\d+(?:\.\d+)?))?\s*(hours?|hrs?|minutes?|mins?|seconds?|secs?)\b", re.I,
)


def step_timers(step: str) -> list[int]:
    """Seconds for each duration a step mentions ("simmer 10-12 minutes" -> 720, the longer end)."""
    timers = []
    for match in _DURATION.finditer(step or ""):
        value = float(match.group(2) or match.group(1))
        unit = match.group(3).lower()
        seconds = value * (3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1)
        if 0 < seconds <= 24 * 3600:
            timers.append(int(seconds))
    return timers


# What a step mostly asks the cook to do, for cooking mode's step picture. First match wins, so the
# specific actions come before the general ones ("heat oil and fry" is frying, not just heating).
_STEP_ACTIONS = (
    ("Preheat", "🌡️", r"\bpre-?heat"),
    ("Chop", "🔪", r"\b(?:chop|dice|slice|mince|cut|grate|peel|shred|julienne|crumble|tear|halve|quarter)"),
    ("Rinse", "🚰", r"\b(?:rinse|wash|drain|soak|strain)"),
    ("Blend", "🌀", r"\b(?:blend|puree|purée|mash)"),
    ("Fry", "🍳", r"\b(?:fry|fries|fried|saut[eé]|sear|brown|stir-fry|toast|scramble)"),
    ("Bake", "🔥", r"\b(?:bake|roast|broil|grill)"),
    ("Boil", "♨️", r"\b(?:boil|simmer|poach|blanch|steam)"),
    ("Mix", "🥣", r"\b(?:mix|whisk|stir|combine|toss|fold|beat|knead|marinate)"),
    ("Season", "🧂", r"\b(?:season|sprinkle)"),
    ("Serve", "🍽️", r"\b(?:serve|plate|garnish|top with)"),
    ("Cook", "🔥", r"\b(?:heat|warm|wilt|cook)"),
    # Last: "set aside" or "cool" names the step only when nothing else happens in it.
    ("Rest", "⏳", r"\b(?:rest|cool|chill|set aside)"),
)


def step_visual(step: str, ingredients: list[str]) -> dict:
    """{"action", "icon", "uses"}: the step's main action and the recipe ingredients it names, in recipe order."""
    text = str(step or "").lower()
    action, icon = "Prepare", "👩‍🍳"
    for name, emoji, pattern in _STEP_ACTIONS:
        if re.search(pattern, text):
            action, icon = name, emoji
            break
    uses = []
    for item in ingredients or []:
        words = re.escape(str(item).lower().strip())
        if words and re.search(rf"\b{words}(?:e?s)?\b", text):
            uses.append(item)
    return {"action": action, "icon": icon, "uses": uses}


def receipt_fingerprints(image_bytes: bytes | None, receipt_text: str | None) -> list[str]:
    """Two ways to recognize a receipt added before: the exact file, and its purchase lines (so a second
    photo of the same receipt matches too, when OCR reads it the same)."""
    prints = []
    if image_bytes:
        prints.append("file:" + hashlib.sha256(image_bytes).hexdigest())
    lines = re.sub(r"[^a-z0-9\n]+", "", (receipt_text or "").lower()).split("\n")
    lines = [line for line in lines if len(line) >= 3]
    if len(lines) >= 3:
        prints.append("text:" + hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest())
    return prints
