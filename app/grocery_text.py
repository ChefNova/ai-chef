"""Typed and spoken grocery lists: find the items the user says they do NOT have.

Experiment 5 found "I ran out of butter" and "need to buy onions" were added to the pantry every
time. The model is now told to skip them, and this deterministic check removes any that still come
back, so the user can put them on the shopping list instead.
"""
from __future__ import annotations

import re

# Sent to the model for typed and spoken grocery lists; "{text}" is replaced by what the user wrote.
# app/prompts/grocery_text_parser.md shows the same text, and a test keeps the two identical.
GROCERY_PARSER_PROMPT = """You are ChefNova's grocery input parser.
Convert the user's natural-language grocery list into structured grocery items.

Rules:
- Extract every grocery/food item explicitly mentioned.
- Never invent a quantity, unit, package size, or brand.
- If a field is unclear, return null.
- Preserve quantities and package descriptions exactly when stated.
- Ignore cooking instructions and unrelated commentary.
- Skip anything the user says they do NOT have: ran out of, out of, need to buy, used up, no more.
- Return only the requested JSON structure.

User input:
{text}
"""

# Each phrase introduces things the user lacks. The list after it runs until the next clause.
_LACK_PHRASES = (
    r"(?:i|we)\s+(?:have\s+)?ran\s+out\s+of", r"(?:i'?m|we'?re|i\s+am|we\s+are)\s+out\s+of", r"ran\s+out\s+of",
    r"run\s+out\s+of", r"out\s+of", r"no\s+more", r"(?:i|we)\s+(?:need|have)\s+to\s+(?:buy|get|pick\s+up)",
    r"need\s+to\s+(?:buy|get|pick\s+up)", r"(?:i|we)\s+need", r"(?:i|we)\s+(?:don'?t|do\s+not)\s+have(?:\s+any)?",
    r"(?:i|we)\s+(?:used|finished)\s+(?:up\s+)?(?:all\s+)?(?:the|my|our)?", r"(?:i|we)\s+(?:am|are)\s+missing",
    r"(?:i|we)\s+(?:should|must)\s+buy", r"buy\s+more", r"(?:we'?re|i'?m)\s+low\s+on",
)
_LACK_RE = re.compile(r"\b(?:" + "|".join(_LACK_PHRASES) + r")\b\s+(?P<items>[^.;!?]*)", re.I)
# A new clause about having or buying ends the list ("...out of butter, but I bought milk").
_CLAUSE_END = re.compile(
    r"\b(?:but|and\s+(?:i|we)\s+(?:have|bought|got)|(?:i|we)\s+(?:have|bought|got|picked\s+up)|also\s+(?:i|we)|plus)\b",
    re.I,
)
_FILLER = re.compile(r"^(?:some|any|the|a|an|my|our|more|of|fresh)\s+", re.I)
# "...out of butter and need to buy onions": the second item starts with its own phrase.
_LEADING_LACK = re.compile(r"^(?:" + "|".join(_LACK_PHRASES) + r")\b\s*", re.I)


def _names(fragment: str) -> list[str]:
    fragment = _CLAUSE_END.split(fragment, maxsplit=1)[0]
    names = []
    for part in re.split(r",|\band\b|\bor\b|&", fragment, flags=re.I):
        name = _LEADING_LACK.sub("", part.strip(" .:-'\"")).lower()
        while True:
            stripped = _FILLER.sub("", name)
            if stripped == name:
                break
            name = stripped
        name = re.sub(r"^\d+(?:\.\d+)?\s*", "", name)
        if name and len(name) <= 60:
            names.append(name)
    return names


def lacking_items(text: str) -> list[str]:
    """Names the user said they ran out of, need to buy, or do not have, in order."""
    found: list[str] = []
    for match in _LACK_RE.finditer(text or ""):
        for name in _names(match.group("items")):
            if name not in found:
                found.append(name)
    return found


def _matches(item_name: str, lacking: str) -> bool:
    item = re.sub(r"[^a-z ]", "", item_name.lower()).strip()
    want = re.sub(r"[^a-z ]", "", lacking.lower()).strip()
    if not item or not want:
        return False

    def stem(word):
        return word[:-2] if word.endswith("es") and len(word) > 4 else word[:-1] if word.endswith("s") else word

    item_words = {stem(w) for w in item.split()}
    want_words = {stem(w) for w in want.split()}
    return want_words <= item_words or item_words <= want_words


def split_lacking(items: list[dict], text: str, name_key: str = "Ingredient") -> tuple[list[dict], list[str]]:
    """(items the user has, names they said they lack). An extracted item that matches a lacking name
    is removed; every lacking name is returned so the caller can offer it for the shopping list."""
    lacking = lacking_items(text)
    if not lacking:
        return items, []
    kept = [item for item in items if not any(_matches(str(item.get(name_key, "")), name) for name in lacking)]
    return kept, lacking
