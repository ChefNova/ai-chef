"""A real photo of a similar dish, for a recipe the AI wrote.

A generated recipe has no photo of its own, so this looks for a photo of a dish with the same name: first
TheMealDB, then the free image of a Wikipedia article about the dish. A photo is shown only when the match
is close, and it is always labelled "Similar dish" with its credit.

ChefNova is a diet app, so a photo must not show food the recipe rules out. For a vegetarian or vegan
recipe, any candidate whose name, description, file name, category or ingredient list mentions meat or
fish is skipped, and for vegan recipes dairy, eggs and honey too. Only the recipe's title is sent to
these services, never anything about the user.
"""
from __future__ import annotations

import html
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache

import httpx

LOGGER = logging.getLogger(__name__)
TIMEOUT_SECONDS = 4.0
USER_AGENT = "ChefNova/1.0 (open-source recipe app; https://github.com/ChefNova/ai-chef)"
MEALDB_SEARCH = "https://www.themealdb.com/api/json/v1/1/search.php"
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
MIN_COVERAGE = 0.5
# A photo needs a strong match: the dish covers two-thirds of the title, or names the same main dish
# (the last word). Half a title on its own, like "Fried egg" for "Egg Spinach Fried Rice", is not enough.
MIN_SCORE = 0.66

_STOPWORDS = {"a", "an", "and", "the", "with", "of", "in", "on", "style", "easy", "quick", "simple", "homemade",
              "healthy", "classic", "best", "my", "one", "pot", "pan", "minute", "minutes", "for", "to", "or", "&"}
_MEAT = re.compile(r"\b(?:meat|beef|pork|ham|bacon|chicken|turkey|duck|lamb|mutton|goat|veal|venison|sausages?|"
                   r"chorizo|salami|pepperoni|prosciutto|speck|pancetta|fish|tuna|salmon|cod|anchov\w*|sardines?|shrimps?|prawns?|"
                   r"crabs?|lobsters?|clams?|mussels?|oysters?|squid|octopus|seafood|gelatine?|lard|keema|kebabs?)\b",
                   re.I)
_ANIMAL = re.compile(r"\b(?:cheese|paneer|milk|cream|butter|ghee|yog(?:h)?urt|eggs?|honey|mayonnaise|custard)\b", re.I)
_MEAT_CATEGORIES = {"beef", "chicken", "lamb", "pork", "goat", "seafood"}
_DISH = re.compile(r"\b(?:dish|food|soup|salad|stew|curry|bread|cake|dessert|snack|sauce|noodles?|pasta|rice|"
                   r"sandwich|pancake|porridge|casserole|pie|dumplings?|cuisine|recipe|condiment|dip|breakfast|"
                   r"flatbread|omelette|beverage|drink|pudding|biscuit|cookie|fritters?)\b", re.I)


@dataclass
class DishPhoto:
    url: str
    name: str        # the dish the photo shows
    source: str      # "TheMealDB" or "Wikimedia Commons"
    page: str        # where the photo is described
    credit: str = ""  # author and licence, when the source gives them


def enabled() -> bool:
    return os.getenv("CHEFNOVA_DISH_PHOTOS", "1").strip() != "0"


def ordered_words(text: str) -> list[str]:
    found = []
    for word in re.findall(r"[a-z]+", str(text or "").lower()):
        if word in _STOPWORDS or len(word) < 2:
            continue
        found.append(word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word)
    return found


def words(text: str) -> set[str]:
    return set(ordered_words(text))


def name_matches(candidate: str, title: str) -> bool:
    """Every word of the candidate dish is in the recipe title, and it covers enough of the title.
    "Fried rice" matches "Vegetable Fried Rice"; "Chicken Fried Rice" and "Rice" do not."""
    wanted, have = words(title), words(candidate)
    if not wanted or not have or not have <= wanted:
        return False
    return len(have) / len(wanted) >= MIN_COVERAGE


def match_score(candidate: str, title: str) -> float:
    """0 when the names do not match. Otherwise how much of the title the dish covers, plus a bonus when
    both end in the same word, which in a dish name is usually what the dish is: "Fried rice" beats
    "Fried egg" for "Egg Spinach Fried Rice"."""
    if not name_matches(candidate, title):
        return 0.0
    wanted, have = ordered_words(_base_title(title)) or ordered_words(title), ordered_words(candidate)
    coverage = len(set(have)) / len(words(title))
    return coverage + (0.5 if have and wanted and have[-1] == wanted[-1] else 0.0)


def _base_title(title: str) -> str:
    return re.split(r"\s+(?:with|and|in|on)\s+", str(title or ""), maxsplit=1, flags=re.I)[0]


def allowed(text: str, diet: str | None) -> bool:
    """False when a candidate shows food this recipe's diet rules out."""
    text = re.sub(r"[_\-.]+", " ", str(text or ""))  # file names: "Kadai_chicken.jpg" is about chicken
    if diet in {"Vegetarian", "Vegan"} and _MEAT.search(text):
        return False
    if diet == "Vegan" and _ANIMAL.search(text):
        return False
    return True


def _queries(title: str) -> list[str]:
    """The title, then the title without a "with ..." tail, then its last two words."""
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    base = _base_title(title)
    tail = " ".join(base.split()[-2:])
    return list(dict.fromkeys(q for q in (title, base, tail) if q))


def _get(client, url: str, params: dict) -> dict:
    response = client.get(url, params=params)
    response.raise_for_status()
    return response.json()


def from_mealdb(client, title: str, diet: str | None) -> list[tuple[float, DishPhoto]]:
    found = []
    for query in _queries(title):
        meals = _get(client, MEALDB_SEARCH, {"s": query}).get("meals") or []
        for meal in meals:
            name = str(meal.get("strMeal") or "")
            ingredients = " ".join(str(meal.get(f"strIngredient{n}") or "") for n in range(1, 21))
            category = str(meal.get("strCategory") or "")
            if not meal.get("strMealThumb") or not name_matches(name, title):
                continue
            if diet in {"Vegetarian", "Vegan"} and category.lower() in _MEAT_CATEGORIES:
                continue
            if not allowed(f"{name} {category} {ingredients}", diet):
                continue
            found.append((match_score(name, title), DishPhoto(
                url=meal["strMealThumb"], name=name, source="TheMealDB",
                page=f"https://www.themealdb.com/meal/{meal.get('idMeal')}", credit="TheMealDB")))
    return found


def _credit(client, file_name: str) -> str:
    data = _get(client, COMMONS_API, {"action": "query", "format": "json", "formatversion": 2,
                                      "titles": f"File:{file_name}", "prop": "imageinfo", "iiprop": "extmetadata",
                                      "iiextmetadatafilter": "Artist|LicenseShortName"})
    pages = data.get("query", {}).get("pages") or [{}]
    meta = ((pages[0].get("imageinfo") or [{}])[0]).get("extmetadata") or {}
    artist = html.unescape(re.sub(r"<[^>]+>", "", (meta.get("Artist") or {}).get("value", ""))).strip()
    licence = (meta.get("LicenseShortName") or {}).get("value", "").strip()
    return ", ".join(part for part in (artist[:80], licence) if part)


def from_wikipedia(client, title: str, diet: str | None) -> list[tuple[float, DishPhoto]]:
    found = []
    for query in _queries(title):
        data = _get(client, WIKIPEDIA_API, {
            "action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrsearch": query,
            "gsrlimit": 8, "prop": "pageimages|pageprops", "piprop": "thumbnail|name", "pithumbsize": 640,
            "pilicense": "free",
        })
        pages = sorted(data.get("query", {}).get("pages") or [], key=lambda page: page.get("index", 99))
        for page in pages:
            name = str(page.get("title") or "")
            props = page.get("pageprops") or {}
            description = str(props.get("wikibase-shortdesc") or "")
            file_name = str(page.get("pageimage") or "")
            thumb = (page.get("thumbnail") or {}).get("source")
            if not thumb or not props.get("page_image_free") or not name_matches(re.sub(r"\(.*?\)", "", name), title):
                continue
            if not _DISH.search(description) or not allowed(f"{name} {description} {file_name}", diet):
                continue
            found.append((match_score(re.sub(r"\(.*?\)", "", name), title), DishPhoto(
                url=thumb, name=name, source="Wikimedia Commons",
                page=f"https://commons.wikimedia.org/wiki/File:{file_name.replace(' ', '_')}", credit="")))
    return found


@lru_cache(maxsize=512)
def cached_photo(title: str, diet: str | None = None) -> DishPhoto | None:
    """find_photo, looked up once per title and diet for the life of the server."""
    return find_photo(title, diet)


def prefetch(pairs) -> dict[tuple[str, str | None], DishPhoto | None]:
    """Photos for several (title, diet) pairs at once, so a page of recipe cards waits for the slowest
    lookup instead of the sum of them."""
    pairs = list(dict.fromkeys((str(title or ""), diet) for title, diet in pairs))
    if not pairs or not enabled():
        return {pair: None for pair in pairs}
    with ThreadPoolExecutor(max_workers=min(4, len(pairs))) as pool:
        photos = list(pool.map(lambda pair: cached_photo(*pair), pairs))
    return dict(zip(pairs, photos))


def find_photo(title: str, diet: str | None = None, client=None) -> DishPhoto | None:
    """A photo of a dish like this recipe, or None when nothing matches closely or the lookup fails."""
    if not enabled() or not str(title or "").strip():
        return None
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT},
                                    follow_redirects=True)
    try:
        candidates = []
        for source in (from_mealdb, from_wikipedia):
            try:
                candidates += source(client, title, diet)
            except Exception as exc:  # noqa: BLE001 - no photo is fine; the recipe page still works
                LOGGER.info("Dish photo source=%s failed: %s", source.__name__, type(exc).__name__)
        candidates = [pair for pair in candidates if pair[0] >= MIN_SCORE]
        if not candidates:
            return None
        # The closest name wins; on a tie, the earlier one (TheMealDB before Wikipedia, search order).
        best = max(enumerate(candidates), key=lambda pair: (pair[1][0], -pair[0]))[1][1]
        if best.source == "Wikimedia Commons":
            try:
                best.credit = _credit(client, best.page.rsplit("File:", 1)[-1].replace("_", " "))
            except Exception as exc:  # noqa: BLE001 - the photo is still free to show; the link says where it is
                LOGGER.info("Commons credit lookup failed: %s", type(exc).__name__)
        return best
    finally:
        if own:
            client.close()
