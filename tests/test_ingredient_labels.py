"""Saved AI ingredient labels as the diet and peanut hard filter. No test makes a network call."""

import json

from app.ingredient_labels import classify, label_ingredients, parse_labels
from app.recipe_recommendations import Constraints, rank_recipes

NO = {"non_vegetarian": "no", "non_vegan": "no", "contains_peanut": "no"}
DAIRY = {"non_vegetarian": "no", "non_vegan": "yes", "contains_peanut": "no"}
MEAT = {"non_vegetarian": "yes", "non_vegan": "yes", "contains_peanut": "no"}
PEANUT = {"non_vegetarian": "no", "non_vegan": "no", "contains_peanut": "yes"}


def answer(**labels):
    return json.dumps({"results": [{"ingredient": name.replace("_", " "), **value} for name, value in labels.items()]})


def test_parse_keeps_only_well_formed_answers_for_names_asked():
    raw = json.dumps({"results": [
        {"ingredient": "Lard", **MEAT},
        {"ingredient": "tofu", "non_vegetarian": "maybe", "non_vegan": "no", "contains_peanut": "no"},
        {"ingredient": "bacon", **MEAT},  # not asked
        "junk",
    ]})
    assert parse_labels(raw, ["lard", "tofu"]) == {"lard": MEAT}
    assert parse_labels("not json", ["lard"]) == {}


def test_classify_sends_unanswered_names_to_the_next_provider():
    calls = []

    def first(key, model, system, user, usage, timeout):
        calls.append(("first", json.loads(user)))
        return answer(lard=MEAT)

    def second(key, model, system, user, usage, timeout):
        calls.append(("second", json.loads(user)))
        return answer(tofu=NO)

    labels, model = classify(["Lard", "Tofu"], "g", "m", providers=[("g", "big", first), ("m", "small", second)])
    assert labels == {"lard": MEAT, "tofu": NO}
    assert calls == [("first", ["lard", "tofu"]), ("second", ["tofu"])]
    assert model == "big"


def test_labels_are_saved_and_reused_without_another_call(store):
    calls = []

    def provider(key, model, system, user, usage, timeout):
        calls.append(json.loads(user))
        return answer(oat_milk=NO)

    providers = [("k", "model", provider)]
    assert label_ingredients(["Oat milk"], store, "k", None, providers) == {"oat milk": NO}
    assert label_ingredients(["oat milk "], store, "k", None, providers) == {"oat milk": NO}
    assert calls == [["oat milk"]]


def test_a_failed_call_leaves_names_unlabelled(store):
    def broken(*args):
        raise TimeoutError

    assert label_ingredients(["Kefir"], store, "k", None, [("k", "model", broken)]) == {}
    assert store.get_ingredient_labels(["kefir"]) == {}


def test_human_labels_are_never_overwritten_by_the_model(store):
    store.save_ingredient_labels({"parmesan": MEAT}, source="human")
    store.save_ingredient_labels({"parmesan": DAIRY}, source="llm", model="m")
    assert store.get_ingredient_labels(["Parmesan"]) == {"parmesan": MEAT}
    store.save_ingredient_labels({"miso": NO}, source="llm", model="m")
    store.save_ingredient_labels({"miso": DAIRY}, source="human")
    assert store.get_ingredient_labels(["miso"]) == {"miso": DAIRY}


def recipe(title, ingredients, diet="Vegan", steps=("Cook.",)):
    return {"title": title, "ingredients": ingredients, "diet": diet, "time": 10, "instructions": list(steps)}


LABELS = {"oats": NO, "almond milk": NO, "rice": NO, "lard": MEAT, "parmesan": {**DAIRY, "non_vegetarian": "disputed"},
          "arachis oil": PEANUT, "pasta": NO}


def titles(cards):
    return [card["recipe"]["title"] for card in cards]


def test_labels_fix_both_regex_failures():
    porridge = recipe("Porridge", ["Oats", "Almond milk"], steps=["Warm the almond milk, then add oats."])
    fried = recipe("Fried rice", ["Rice", "Lard"])
    vegan = Constraints(diet="Vegan")
    # The regex hid the safe recipe ("milk") and showed the unsafe one (it does not know lard).
    assert titles(rank_recipes([porridge, fried], vegan, [])) == ["Fried rice"]
    assert titles(rank_recipes([porridge, fried], vegan, [], LABELS)) == ["Porridge"]


def test_steps_still_catch_an_undeclared_animal_product():
    bowl = recipe("Rice bowl", ["Rice"], steps=["Cook the rice.", "Top with crispy bacon."])
    assert rank_recipes([bowl], Constraints(diet="Vegan"), [], LABELS) == []


def test_unlabelled_names_fail_closed_and_disputed_names_warn():
    vegetarian = Constraints(diet="Vegetarian")
    unknown = recipe("Mystery", ["Rice", "Zorbleberry"], diet="Vegetarian")
    cheesy = recipe("Cheesy pasta", ["Pasta", "Parmesan"], diet="Vegetarian")
    cards = rank_recipes([unknown, cheesy], vegetarian, [], LABELS)
    assert titles(cards) == ["Cheesy pasta"]
    assert any("Parmesan may not be vegetarian" in note for note in cards[0]["field_notes"])


def test_peanut_avoid_uses_labels_and_no_limit_needs_none():
    satay = recipe("Satay", ["Rice", "Arachis oil"], diet="Omnivore")
    assert rank_recipes([satay], Constraints(avoid=["peanut"]), [], LABELS) == []
    # With no diet or peanut limit the labels are not consulted, so an unknown name is fine.
    assert titles(rank_recipes([recipe("Odd", ["Zorbleberry"], diet="Omnivore")], Constraints(), [], {})) == ["Odd"]
