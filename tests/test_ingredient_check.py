"""Cached AI ingredient check and how the hard filter uses its labels.

The failure cases are the Track B findings (docs/FINAL_REPORT.md): unlisted meat, hidden animal
products, peanut synonyms, vegan look-alikes hidden by mistake, and Parmesan passing silently.
"""
import json

import pytest

from app.ingredient_check import PROMPT_VERSION, check_recipes, parse_labels
from app.recipe_recommendations import Constraints, rank_recipes

PLANT = {"non_vegetarian": False, "non_vegan": False, "contains_peanut": False}
DAIRY = {"non_vegetarian": False, "non_vegan": True, "contains_peanut": False}
MEAT = {"non_vegetarian": True, "non_vegan": True, "contains_peanut": False}
PEANUT = {"non_vegetarian": False, "non_vegan": False, "contains_peanut": True}

LABELS = {
    "prosciutto": MEAT, "lard": MEAT, "dashi": MEAT,
    "ricotta": DAIRY, "kefir": DAIRY, "honey": DAIRY,
    "arachis oil": PEANUT, "satay sauce": {**PEANUT, "non_vegetarian": True, "non_vegan": True},
    "coconut milk": PLANT, "oat milk": PLANT, "vegan butter": PLANT,
    "rice": PLANT, "spinach": PLANT, "chickpeas": PLANT, "pasta": PLANT,
    "parmesan": {**DAIRY, "uncertain": ["non_vegetarian"], "note": "Often made with animal rennet."},
}


def fake_model(labels=LABELS, calls=None):
    """A provider stub that answers from a fixed table and records what it was asked."""
    def call(key, user, *, timeout):
        names = json.loads(user)
        if calls is not None:
            calls.append(names)
        return json.dumps({"results": [{"ingredient": n, **labels[n.lower()]} for n in names if n.lower() in labels]})
    return call


def recipe(title, ingredients, diet="Vegan", instructions=None, substitutions=None):
    return {
        "id": title.lower().replace(" ", "-"), "title": title, "time": 15, "protein": 10, "diet": diet,
        "cuisine": None, "emoji": "🍽️", "tags": [], "ingredients": ingredients, "ingredient_amounts": {},
        "instructions": instructions or ["Cook everything together."],
        "substitutions": substitutions or {}, "missing_fields": [], "source": "test",
    }


def shown(recipes, **constraints):
    return [card["recipe"]["title"] for card in rank_recipes(recipes, Constraints(**constraints), [])]


def checked(*recipes, store=None, **kwargs):
    recipes = list(recipes)
    report = check_recipes(recipes, store=store, groq_key="test-key", groq_call=fake_model(), **kwargs)
    return recipes, report


# ---------- The filter with labels ----------
@pytest.mark.parametrize("hidden, diet", [("prosciutto", "Vegetarian"), ("lard", "Vegetarian"),
                                          ("dashi", "Vegetarian"), ("ricotta", "Vegan"), ("kefir", "Vegan")])
def test_labels_catch_what_the_word_rules_miss(hidden, diet):
    unsafe = recipe("Unsafe", ["rice", hidden], diet=diet)
    assert shown([unsafe], diet=diet) == ["Unsafe"]  # the regex alone lets it through
    recipes, _ = checked(unsafe)
    assert shown(recipes, diet=diet) == []


def test_vegan_look_alikes_are_no_longer_hidden():
    curry = recipe("Coconut curry", ["coconut milk", "chickpeas"], instructions=["Simmer chickpeas in the coconut milk."])
    oats = recipe("Oat pancakes", ["oat milk", "vegan butter"], instructions=["Melt the vegan butter."])
    assert shown([curry, oats], diet="Vegan") == []  # Track B: safe recipes hidden by "milk" and "butter"
    recipes, report = checked(curry, oats)
    assert sorted(shown(recipes, diet="Vegan")) == ["Coconut curry", "Oat pancakes"]
    assert report.unverified == []


def test_an_unlisted_animal_word_in_the_steps_still_blocks():
    sneaky = recipe("Sneaky", ["coconut milk", "rice"], instructions=["Add the coconut milk, then a splash of milk."])
    recipes, _ = checked(sneaky)
    assert shown(recipes, diet="Vegan") == []


def test_peanut_synonyms_are_caught_and_the_word_match_stays_on():
    oil = recipe("Stir fry", ["rice", "arachis oil"], diet="Omnivore")
    plain = recipe("Peanut noodles", ["pasta", "peanut butter"], diet="Omnivore")
    assert shown([oil], avoid=["peanut"]) == ["Stir fry"]
    recipes, _ = checked(oil, plain)
    assert shown(recipes, avoid=["peanut"]) == []  # plain has no label but the word match still applies
    assert set(shown(recipes)) == {"Stir fry", "Peanut noodles"}


def test_disputed_ingredient_is_shown_with_a_warning():
    pasta = recipe("Cheesy pasta", ["pasta", "parmesan"], diet="Vegetarian")
    recipes, _ = checked(pasta)
    cards = rank_recipes(recipes, Constraints(diet="Vegetarian"), [])
    assert [c["recipe"]["title"] for c in cards] == ["Cheesy pasta"]
    assert "Check before cooking: parmesan (Often made with animal rennet)." in cards[0]["field_notes"]
    # The warning only appears for a constraint it affects.
    assert not any("Check before" in n for n in rank_recipes(recipes, Constraints(), [])[0]["field_notes"])


def test_unlabeled_ingredient_falls_back_to_word_rules_and_is_flagged():
    stew = recipe("Mystery stew", ["rice", "beef stock"], diet="Vegetarian")
    tofu = recipe("Tofu bowl", ["rice", "smoked tofu"], diet="Vegetarian")
    recipes, report = checked(stew, tofu)
    assert set(report.unverified) == {"beef stock", "smoked tofu"}
    cards = rank_recipes(recipes, Constraints(diet="Vegetarian"), [])
    assert [c["recipe"]["title"] for c in cards] == ["Tofu bowl"]  # "beef" still caught by the regex
    assert "Not verified by the AI ingredient check: smoked tofu." in cards[0]["field_notes"]
    assert "could not verify" in report.notice


def test_substitution_targets_are_checked_too():
    swap = recipe("Swap", ["rice", "spinach"], substitutions={"spinach": "prosciutto"}, diet="Vegetarian")
    recipes, _ = checked(swap)
    assert shown(recipes, diet="Vegetarian") == []


def test_recipes_without_a_check_behave_exactly_as_before():
    curry = recipe("Coconut curry", ["coconut milk", "chickpeas"])
    assert shown([curry], diet="Vegan") == []
    assert rank_recipes([recipe("Rice", ["rice"])], Constraints(diet="Vegan"), [])[0]["field_notes"] == []


# ---------- Cache, providers, and parsing ----------
def test_labels_are_cached_and_reused(store):
    calls = []
    first = [recipe("A", ["Rice", "Lard"], diet="Vegetarian")]
    check_recipes(first, store=store, groq_key="k", groq_call=fake_model(calls=calls))
    assert calls == [["Rice", "Lard"]]
    assert store.get_ingredient_labels(["rice", "lard"], PROMPT_VERSION)["lard"]["non_vegetarian"] is True

    second = [recipe("B", ["rice", "lard", "spinach"], diet="Vegetarian")]
    report = check_recipes(second, store=store, groq_key="k", groq_call=fake_model(calls=calls))
    assert calls[-1] == ["spinach"] and report.cached == 2 and report.labeled == 1
    assert shown(second, diet="Vegetarian") == []
    # A different prompt version does not reuse the old labels.
    assert store.get_ingredient_labels(["rice"], "v0") == {}


def test_groq_failure_falls_back_to_gemini_and_hides_the_key():
    def broken(key, user, *, timeout):
        raise RuntimeError(f"401 bad key {key}")

    recipes = [recipe("A", ["lard"], diet="Vegetarian")]
    report = check_recipes(recipes, groq_key="gsk_secret", gemini_key="g", groq_call=broken, gemini_call=fake_model())
    assert report.provider == "Gemini" and report.unverified == []
    assert "gsk_secret" not in " ".join(report.errors)


def test_no_key_marks_everything_unverified_without_calling_anything():
    recipes = [recipe("A", ["rice", "lard"], diet="Vegetarian")]
    report = check_recipes(recipes)
    assert report.unverified == ["rice", "lard"] and recipes[0]["ingredient_labels"] == {}
    assert shown(recipes, diet="Vegetarian") == ["A"]  # same as the word rules, which miss lard


def test_parse_labels_rejects_bad_rows_and_forces_consistency():
    raw = json.dumps({"results": [
        {"ingredient": "Lard", "non_vegetarian": True, "non_vegan": False, "contains_peanut": False},
        {"ingredient": "rice", "non_vegetarian": "no", "non_vegan": False, "contains_peanut": False},
        {"ingredient": "not asked", "non_vegetarian": False, "non_vegan": False, "contains_peanut": False},
        {"ingredient": "honey", "non_vegetarian": False, "non_vegan": True, "contains_peanut": False,
         "uncertain": ["non_vegan", "made_up"], "note": 5},
    ]})
    labels = parse_labels(raw, {"lard": "Lard", "rice": "rice", "honey": "honey"}, "m")
    assert set(labels) == {"lard", "honey"}
    assert labels["lard"]["non_vegan"] is True  # not vegetarian implies not vegan
    assert labels["honey"]["uncertain"] == ["non_vegan"] and labels["honey"]["note"] == ""
    assert parse_labels("not json", {"lard": "Lard"}, "m") == {}


def test_store_failure_does_not_block_recipes():
    class BrokenStore:
        def get_ingredient_labels(self, *args):
            raise OSError("disk")

        def save_ingredient_labels(self, *args):
            raise OSError("disk")

    recipes, report = checked(recipe("A", ["lard"], diet="Vegetarian"), store=BrokenStore())
    assert report.labeled == 1 and shown(recipes, diet="Vegetarian") == []
