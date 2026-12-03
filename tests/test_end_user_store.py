"""End-user features below the UI: accounts, pantry upkeep, recipes, shopping, reports, dietary needs.
No test makes a network call or sends an email."""

import json
import sqlite3
from datetime import date, timedelta

import pytest

import app.storage as storage
from app.cooking import deduction_rows, receipt_fingerprints, scale_recipe, shopping_lines, step_timers
from app.grocery_text import lacking_items, split_lacking
from app.ingredient_labels import label_ingredients, merge_passes
from app.mailer import email_enabled, send_code
from app.recipe_recommendations import Constraints, label_fields, parse_model_output, rank_recipes
from app.shelf_life import estimated_days
from app.storage import LoginLockedError, TokenError
from app.storage_models import PantryItemCreate, PreferencesUpdate, ShoppingItemCreate
from app.units import convert

PASSWORD = "correct horse battery"


def item(name, quantity, unit="count", expires_on=None):
    return PantryItemCreate(name=name, quantity=quantity, unit=unit, expires_on=expires_on)


# ---------- Sign-in lockout and recovery ----------
def test_five_wrong_passwords_lock_the_name_and_a_right_one_resets_the_count(store):
    store.create_account("priya", "priya@example.com", PASSWORD)
    for _ in range(4):
        assert store.check_password("priya", "wrong password") is None
    assert store.check_password("priya", PASSWORD) is not None  # the count starts again
    for _ in range(5):
        assert store.check_password("priya", "wrong password") is None
    with pytest.raises(LoginLockedError) as locked:
        store.check_password("priya", PASSWORD)
    assert 1 <= locked.value.minutes <= storage.LOCKOUT_MINUTES


def test_unknown_names_lock_the_same_way_so_lockout_reveals_nothing(store):
    for _ in range(5):
        assert store.check_password("nobody", "guess") is None
    with pytest.raises(LoginLockedError):
        store.check_password("nobody", "guess")


def test_password_reset_with_an_emailed_code(store):
    store.create_account("priya", "priya@example.com", PASSWORD)
    code, email = store.issue_code("reset_password", email="PRIYA@example.com")
    assert email == "priya@example.com" and len(code) == storage.CODE_LENGTH
    with pytest.raises(TokenError):
        store.reset_password("priya@example.com", "WRONGCODE", "new password 1")
    user = store.reset_password("priya@example.com", code.lower(), "new password 1")
    assert user.username == "priya"
    assert store.check_password("priya", "new password 1") is not None
    assert store.check_password("priya", PASSWORD) is None
    assert store.get_account("priya")["email_verified"] is True  # the code proved the address
    with pytest.raises(TokenError):
        store.reset_password("priya@example.com", code, "another password")  # one use only


def test_codes_expire_and_are_limited_per_hour(store):
    store.create_account("priya", "priya@example.com", PASSWORD)
    code, _ = store.issue_code("reset_password", email="priya@example.com")
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE auth_tokens SET expires_at = '2000-01-01T00:00:00.000Z'")
    with pytest.raises(TokenError):
        store.reset_password("priya@example.com", code, "new password 1")
    store.issue_code("reset_password", email="priya@example.com")
    store.issue_code("reset_password", email="priya@example.com")
    with pytest.raises(TokenError):
        store.issue_code("reset_password", email="priya@example.com")


def test_no_code_for_unknown_emails_or_google_accounts(store):
    store.ensure_user("google-123")
    assert store.issue_code("reset_password", email="nobody@example.com") is None
    assert store.issue_code("verify_email", username="google-123") is None


def test_email_verification_and_password_change(store):
    store.create_account("priya", "priya@example.com", PASSWORD)
    code, _ = store.issue_code("verify_email", username="priya")
    store.verify_email("priya", code)
    assert store.get_account("priya")["email_verified"] is True
    with pytest.raises(ValueError):
        store.change_password("priya", "not my password", "new password 1")
    store.change_password("priya", PASSWORD, "new password 1")
    assert store.check_password("priya", "new password 1") is not None


def test_new_accounts_need_onboarding_and_it_can_be_finished(store):
    store.ensure_user("aditya")
    assert store.get_account("aditya")["onboarded"] is False
    store.set_onboarded("aditya")
    assert store.get_account("aditya")["onboarded"] is True


def test_accounts_made_before_onboarding_existed_are_not_asked(tmp_path):
    path = tmp_path / "old.db"
    old = storage.MIGRATIONS[:3]
    conn = sqlite3.connect(path)
    for number, statements in enumerate(old, start=1):
        for statement in statements:
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {number}")
    conn.execute("INSERT INTO users (username) VALUES ('old-timer')")
    conn.execute("""INSERT INTO user_preferences (user_id, diet, cuisine, max_minutes, priority, high_protein)
                    VALUES (1, 'Vegan', 'Any', 20, 'Fastest', 0)""")
    conn.commit()
    conn.close()
    upgraded = storage.PantryStore(path)
    assert upgraded.get_account("old-timer")["onboarded"] is True
    assert upgraded.get_preferences("old-timer").needs == []


# ---------- The deployed (older) code keeps working on an extended database ----------
def test_the_core_schema_version_is_unchanged_so_older_code_still_opens_the_database(store):
    with sqlite3.connect(store.path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(storage.MIGRATIONS) == 3
        assert conn.execute(f"SELECT version FROM {storage._EXTENSION_TABLE}").fetchone()[0] == len(storage.EXTENSIONS)


def test_older_code_writes_still_work_on_an_extended_database(store):
    """The exact statements the cp4-track-b-evaluation build runs, on a database this build extended."""
    with sqlite3.connect(store.path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        user_id = conn.execute("INSERT INTO users (username, password_hash, email) VALUES ('old', NULL, NULL) RETURNING id").fetchone()[0]
        conn.execute("""INSERT INTO user_preferences (user_id, diet, cuisine, max_minutes, priority, high_protein)
                        VALUES (?, 'Vegan', 'Any', 20, 'Fastest', 0)""", (user_id,))
        conn.execute("""INSERT INTO pantry_items (user_id, name, normalized_name, quantity, unit, normalized_unit)
                        VALUES (?, 'Rice', 'rice', 2, 'cup', 'cup')""", (user_id,))
        conn.execute("""INSERT INTO ingredient_labels (name, non_vegetarian, non_vegan, contains_peanut, source, model)
                        VALUES ('lard', 'yes', 'yes', 'no', 'llm', 'm')
                        ON CONFLICT (name) DO UPDATE SET non_vegetarian = excluded.non_vegetarian,
                            non_vegan = excluded.non_vegan, contains_peanut = excluded.contains_peanut,
                            source = excluded.source, model = excluded.model
                        WHERE ingredient_labels.source = 'llm' OR excluded.source = 'human'""")
        conn.commit()
    # And this build reads what the older code wrote, with the new fields at their defaults.
    assert store.list_pantry("old")[0].expires_on is None
    assert store.get_preferences("old").needs == []
    assert store.get_account("old")["onboarded"] is False
    assert store.get_ingredient_labels(["lard"]) == {"lard": {"non_vegetarian": "yes", "non_vegan": "yes", "contains_peanut": "no"}}


def test_a_database_from_the_early_build_is_set_back_to_core_version_3(tmp_path):
    path = tmp_path / "early.db"
    conn = sqlite3.connect(path)
    # The early build had only the first extension, numbered as core version 4.
    for number, statements in enumerate((*storage.MIGRATIONS, storage.EXTENSIONS[0]), start=1):
        for statement in statements:
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {number}")  # the early build numbered the extension 4
    conn.commit()
    conn.close()
    upgraded = storage.PantryStore(path)
    upgraded.ensure_user("me")
    upgraded.save_recipe("me", {"title": "Bowl"})
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
        assert conn.execute(f"SELECT version FROM {storage._EXTENSION_TABLE}").fetchone()[0] == len(storage.EXTENSIONS)
    storage.PantryStore(path)  # opening again changes nothing


def test_the_api_still_answers_with_the_original_pantry_fields(store):
    from fastapi.testclient import TestClient

    from app.api import app as api_app

    store.ensure_user("me")
    store.add_items("me", [item("Spinach", 1, "bag", date.today())])
    rows = TestClient(api_app).get("/api/v1/users/me/pantry").json()
    assert set(rows[0]) == {"id", "name", "quantity", "unit", "created_at", "updated_at"}


# ---------- Units, expiry, cooking ----------
def test_units_convert_within_a_kind_only():
    assert convert(1, "lb", "g") == pytest.approx(453.592, rel=1e-4)
    assert convert(4, "tablespoons", "cup") == pytest.approx(0.25, rel=1e-3)
    assert convert(1, "cup", "g") is None
    assert convert(2, "can", "cans") is None and convert(2, "can", "can") == 2


def test_the_same_food_in_another_unit_merges_and_keeps_the_earlier_expiry(store):
    store.ensure_user("me")
    soon, later = date.today() + timedelta(days=2), date.today() + timedelta(days=9)
    store.add_items("me", [item("Chicken", 1, "lb", later), item("chicken", 200, "g", soon)])
    rows = store.list_pantry("me")
    assert len(rows) == 1
    assert rows[0].unit == "lb" and rows[0].quantity == pytest.approx(1 + 200 / 453.59237, rel=1e-4)
    assert rows[0].expires_on == soon.isoformat()


def test_cooking_takes_converted_amounts_out_and_removes_used_up_rows(store):
    store.ensure_user("me")
    store.add_items("me", [item("Rice", 2, "cup"), item("Garlic", 1, "bulb")])
    store.consume("me", [("rice", "tbsp", 16), ("Garlic", "bulb", 1), ("Saffron", "g", 1)])
    rows = {row.name: row for row in store.list_pantry("me")}
    assert set(rows) == {"Rice"} and rows["Rice"].quantity == pytest.approx(1.0, rel=1e-3)


def test_deduction_rows_and_shopping_lines_use_the_scaled_amounts():
    recipe = {"title": "Rice bowl", "servings": 2, "ingredients": ["Rice", "Lime"],
              "ingredient_amounts": {"rice": (1, "cup"), "lime": (1, "count")}}
    pantry = [{"Ingredient": "Rice", "Quantity": 1.5, "Unit": "cups"}]
    doubled = scale_recipe(recipe, 2)
    assert doubled["servings"] == 4 and doubled["ingredient_amounts"]["rice"] == (2, "cup")
    rows = deduction_rows(doubled, pantry)
    assert rows[0]["Use"] == 1.5 and "more than you have" in rows[0]["Note"]
    lines = shopping_lines(doubled, pantry)
    assert {(line["name"], line["quantity"]) for line in lines} == {("Rice", 0.5), ("Lime", 2)}


def test_step_timers_read_durations():
    assert step_timers("Simmer 10-12 minutes, then rest 30 seconds.") == [720, 30]
    assert step_timers("Bake for 1 hour.") == [3600]
    assert step_timers("Stir well.") == []


def test_receipts_are_recognized_by_file_or_by_their_lines(store):
    store.ensure_user("me")
    text = "MILK 2.99\nEGGS 3.49\nBREAD 2.50"
    prints = receipt_fingerprints(b"image-bytes", text)
    assert store.receipt_added_at("me", prints) is None
    store.record_receipt("me", prints)
    assert store.receipt_added_at("me", receipt_fingerprints(b"another photo", "BREAD 2.50\nMILK 2.99\nEGGS 3.49"))


def test_shelf_life_estimates():
    assert estimated_days("Baby Spinach") == 5
    assert estimated_days("Chickpeas", "can") == 730
    assert estimated_days("Mystery item") is None


# ---------- "I ran out of butter" ----------
@pytest.mark.parametrize("text, lacking", [
    ("I bought rice and eggs but I ran out of butter", ["butter"]),
    ("We have milk. Need to buy onions and garlic.", ["onions", "garlic"]),
    ("I don't have any tomatoes, and I bought spinach", ["tomatoes"]),
    ("Two cans of chickpeas and a bag of rice", []),
])
def test_lacking_items(text, lacking):
    assert lacking_items(text) == lacking


def test_split_lacking_removes_only_matching_items():
    items = [{"Ingredient": "Rice"}, {"Ingredient": "Unsalted Butter"}, {"Ingredient": "Onion"}]
    kept, lacking = split_lacking(items, "Got rice. I ran out of butter and need to buy onions.")
    assert [row["Ingredient"] for row in kept] == ["Rice"]
    assert lacking == ["butter", "onions"]


# ---------- Saved, cooked, rated, shopping ----------
def test_saved_cooked_and_rated_recipes_round_trip(store):
    store.ensure_user("me")
    recipe = {"title": "Rice Bowl!", "ingredients": ["Rice"], "ingredient_amounts": {"rice": (1, "cup")}}
    store.save_recipe("me", recipe)
    store.save_recipe("me", {**recipe, "time": 10})  # saving again updates, not duplicates
    saved = store.list_saved_recipes("me")
    assert len(saved) == 1 and saved[0].recipe["ingredient_amounts"]["rice"] == [1, "cup"]
    store.record_cooked("me", recipe, servings=2)
    assert store.list_cooked("me")[0].servings == 2
    store.rate_recipe("me", "rice bowl", "loved", ["Too spicy"])
    assert store.list_ratings("me")[0].recipe_key == storage.recipe_key("Rice Bowl!")
    store.unsave_recipe("me", saved[0].recipe_key)
    assert store.list_saved_recipes("me") == []


def test_shopping_list_merges_and_moves_bought_items_to_the_pantry(store):
    store.ensure_user("me")
    store.add_shopping_items("me", [ShoppingItemCreate(name="Milk", quantity=1, unit="cup"),
                                    ShoppingItemCreate(name="milk", quantity=8, unit="tbsp"),
                                    ShoppingItemCreate(name="Lemons")])
    items = {i.name: i for i in store.list_shopping("me")}
    assert set(items) == {"Milk", "Lemons"} and items["Milk"].quantity == pytest.approx(1.5, rel=1e-3)
    store.set_shopping_checked("me", items["Lemons"].id, True)
    assert store.move_checked_to_pantry("me") == ["Lemons"]
    assert [i.name for i in store.list_shopping("me")] == ["Milk"]
    assert [(r.name, r.quantity, r.unit) for r in store.list_pantry("me")] == [("Lemons", 1, "count")]


def test_export_has_everything_but_secrets_and_delete_removes_it_all(store):
    store.create_account("priya", "priya@example.com", PASSWORD)
    store.add_items("priya", [item("Rice", 1)])
    store.update_preferences("priya", PreferencesUpdate(needs=["Halal", "Gluten-free"]))
    store.add_shopping_items("priya", [ShoppingItemCreate(name="Lemons")])
    store.save_recipe("priya", {"title": "Bowl"})
    store.rate_recipe("priya", "Bowl", "okay")
    store.add_diet_report("priya", "Bowl", "Soy Sauce", "Gluten-free", "has wheat")
    store.acknowledge_label("priya", "Soy sauce")
    exported = store.export_user("priya")
    assert exported["preferences"]["needs"] == ["Halal", "Gluten-free"]
    assert exported["diet_reports"][0]["ingredient"] == "soy sauce"
    assert exported["checked_ingredient_labels"] == ["soy sauce"]
    text = json.dumps(exported)
    assert "scrypt" not in text and "password" not in text
    store.delete_user("priya")
    with sqlite3.connect(store.path) as conn:
        for table in storage._NEW_TABLES:
            if table != "login_attempts":
                assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


# ---------- Labels for more dietary needs ----------
CORE_NO = {"non_vegetarian": "no", "non_vegan": "no", "contains_peanut": "no"}
EXTRA_NO = {"contains_gluten": "no", "contains_dairy": "no", "contains_pork": "no", "contains_shellfish": "no",
            "contains_alcohol": "no", "high_sodium": "no"}


def test_a_name_missing_a_needed_field_is_asked_again_and_keeps_its_saved_answers(store):
    store.save_ingredient_labels({"soy sauce": CORE_NO}, source="llm", model="old")
    calls = []

    def provider(key, model, system, user, usage, timeout):
        calls.append(json.loads(user))
        return json.dumps({"results": [{"ingredient": "soy sauce", **CORE_NO, "non_vegan": "yes",
                                        **EXTRA_NO, "contains_gluten": "yes", "high_sodium": "yes"}]})

    fields = label_fields(Constraints(needs=["Gluten-free"]))
    labels = label_ingredients(["Soy sauce"], store, "k", None, [("k", "m", provider)], fields=fields)
    assert calls == [["soy sauce"]]
    assert labels["soy sauce"]["contains_gluten"] == "yes"
    assert labels["soy sauce"]["non_vegan"] == "no"  # the saved answer is kept
    label_ingredients(["soy sauce"], store, "k", None, [("k", "m", provider)], fields=fields)
    assert calls == [["soy sauce"]]  # now complete, so not asked again


def test_two_labelings_that_disagree_become_disputed():
    first = {"vanilla extract": {**CORE_NO, "contains_alcohol": "yes"}}
    second = {"vanilla extract": {**CORE_NO, "contains_alcohol": "no"}}
    assert merge_passes(first, second)["vanilla extract"]["contains_alcohol"] == "disputed"
    assert merge_passes(first, second)["vanilla extract"]["non_vegan"] == "no"


def test_human_review_fills_and_overrides_fields(store):
    store.save_ingredient_labels({"cheese": {**CORE_NO, "non_vegetarian": "yes", "non_vegan": "yes"}}, source="llm")
    store.save_ingredient_labels({"cheese": {**CORE_NO, "non_vegetarian": "disputed", "non_vegan": "yes",
                                             **EXTRA_NO, "contains_dairy": "yes"}}, source="human")
    store.save_ingredient_labels({"cheese": {**CORE_NO, "non_vegetarian": "yes", "non_vegan": "yes"}}, source="llm")
    label = store.get_ingredient_labels(["cheese"])["cheese"]
    assert label["non_vegetarian"] == "disputed" and label["contains_dairy"] == "yes"


# ---------- Ranking with needs, warnings, expiry, ratings ----------
def labelled(**extra):
    return {**CORE_NO, **EXTRA_NO, **extra}


LABELS = {
    "rice": labelled(), "pork belly": labelled(non_vegetarian="yes", non_vegan="yes", contains_pork="yes"),
    "chicken": labelled(non_vegetarian="yes", non_vegan="yes"), "butter": labelled(non_vegan="yes", contains_dairy="yes"),
    "pasta": labelled(contains_gluten="yes"), "soy sauce": labelled(contains_gluten="disputed", high_sodium="yes"),
    "lentils": labelled(),
}


def recipe(title, ingredients, steps=("Cook.",), diet="Omnivore"):
    return {"title": title, "ingredients": ingredients, "instructions": list(steps), "diet": diet, "time": 10}


def titles(cards):
    return [card["recipe"]["title"] for card in cards]


def test_halal_blocks_pork_and_wine_in_the_steps_and_warns_on_meat():
    recipes = [recipe("Pork rice", ["Rice", "Pork belly"]), recipe("Wine rice", ["Rice"], ["Add a splash of wine."]),
               recipe("Chicken rice", ["Rice", "Chicken"])]
    cards = rank_recipes(recipes, Constraints(needs=["Halal"]), [], LABELS)
    assert titles(cards) == ["Chicken rice"]
    assert any("halal-certified" in note for note in cards[0]["field_notes"])


def test_kosher_never_mixes_meat_and_dairy():
    recipes = [recipe("Chicken in butter", ["Chicken", "Butter"]), recipe("Buttered rice", ["Rice", "Butter"])]
    assert titles(rank_recipes(recipes, Constraints(needs=["Kosher"]), [], LABELS)) == ["Buttered rice"]


def test_gluten_free_blocks_and_warns_and_a_checked_brand_stops_warning():
    recipes = [recipe("Pasta", ["Pasta"]), recipe("Lentils", ["Lentils", "Soy sauce"])]
    cards = rank_recipes(recipes, Constraints(needs=["Gluten-free"]), [], LABELS)
    assert titles(cards) == ["Lentils"] and any("soy sauce" in n.lower() for n in cards[0]["field_notes"])
    quiet = rank_recipes(recipes, Constraints(needs=["Gluten-free"], acknowledged=["Soy Sauce"]), [], LABELS)
    assert not any("soy sauce" in n.lower() for n in quiet[0]["field_notes"])


def test_a_need_fails_closed_when_its_field_is_unknown():
    old = {"rice": dict(CORE_NO)}  # labelled before the gluten field existed
    assert rank_recipes([recipe("Rice", ["Rice"])], Constraints(needs=["Gluten-free"]), [], old) == []


def test_use_soon_ratings_and_unit_conversion_shape_the_ranking():
    pantry = [{"Ingredient": "Rice", "Quantity": 1, "Unit": "cup"}, {"Ingredient": "Lentils", "Quantity": 1, "Unit": "cup"}]
    a = {**recipe("A", ["Rice"]), "ingredient_amounts": {"rice": (4, "tbsp")}}
    b = {**recipe("B", ["Lentils"]), "ingredient_amounts": {"lentils": (4, "tbsp")}}
    plain = rank_recipes([a, b], Constraints(), pantry)
    assert [card["status"] for card in plain] == ["Cook now", "Cook now"]  # tbsp checked against cups
    assert titles(rank_recipes([a, b], Constraints(use_soon=["lentils"]), pantry)) == ["B", "A"]
    assert titles(rank_recipes([a, b], Constraints(loved=["b"]), pantry)) == ["B", "A"]
    assert titles(rank_recipes([a, b], Constraints(disliked=["A"], priority="Fastest"), pantry)) == ["B", "A"]


def test_servings_are_read_from_the_model():
    parsed = parse_model_output(json.dumps({"recipes": [{"title": "Bowl", "servings": 2, "diet": "Vegan",
                                                         "ingredients": ["rice"], "instructions": ["Cook."]}]}))
    assert parsed.candidates[0]["servings"] == 2


# ---------- Email ----------
def test_email_is_off_unless_configured(monkeypatch, capsys):
    for name in ("CHEFNOVA_MAIL_BACKEND", "CHEFNOVA_SMTP_HOST"):
        monkeypatch.delenv(name, raising=False)
    assert email_enabled() is False
    with pytest.raises(RuntimeError):
        send_code("a@example.com", "verify_email", "ABCD2345")
    monkeypatch.setenv("CHEFNOVA_MAIL_BACKEND", "console")
    send_code("a@example.com", "reset_password", "ABCD2345")
    assert "ABCD2345" in capsys.readouterr().out
