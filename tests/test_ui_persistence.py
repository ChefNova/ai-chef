"""The Streamlit app against a real database, using Streamlit's own test runner.

Each AppTest here is a separate browser session. Reading a value back from a new
AppTest is what "persists across sessions" means for a user. No test calls a model.

AppTest cannot type into st.data_editor, so edits to the pantry table are simulated
by replacing what the editor returns. Everything after that point is the real save path.
"""

import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from app.api import app as api_app
from app.storage import PantryStore
from app.storage_models import PantryItemCreate, PreferencesUpdate

APP_FILE = str(Path(__file__).resolve().parent.parent / "ChefNova_app_UI.py")
STARTER_NAMES = {"Rice", "Chickpeas", "Spinach", "Tomatoes", "Greek Yogurt", "Garlic"}
SESSION_ONLY_KEY = "AIzaSECRET-session-only-key"


@pytest.fixture(autouse=True)
def no_ambient_keys(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


# A signed-in Google account is stored under "google-<sub>".
ME = "google-test-user"


def signed_in(google_sub="test-user"):
    """An app session for a user Google has already signed in."""
    session = AppTest.from_file(APP_FILE, default_timeout=30)
    session.user = {"is_logged_in": True, "sub": google_sub, "email": f"{google_sub}@example.com"}
    return session


def new_session(google_sub="test-user"):
    session = signed_in(google_sub)
    session.run()
    assert not session.exception, session.exception
    return session


def click(session, label):
    matches = [button for button in session.button if label in button.label]
    assert matches, f"No button {label!r} in {[button.label for button in session.button]}"
    matches[0].click().run()
    assert not session.exception, session.exception


def open_get_recipe(session):
    click(session, "Get Recipe")


def pantry_names(session):
    return {row["Ingredient"] for row in session.session_state["inventory"]}


def save_edited_pantry(monkeypatch, change):
    """Click Save pantry edits while the table returns what a user would have typed into it."""
    real_editor = st.data_editor

    def fake_editor(data, *args, key=None, **kwargs):
        result = real_editor(data, *args, key=key, **kwargs)
        return change(result) if key == "inventory_editor" else result

    # A context, not monkeypatch.undo(), which would also undo the temporary database path.
    with monkeypatch.context() as patch:
        patch.setattr(st, "data_editor", fake_editor)
        session = new_session()
        click(session, "My Inventory")
        click(session, "Save pantry edits")
    return session


# ---------- First visit ----------
def test_first_visit_shows_the_documented_starter_state():
    session = new_session()
    assert pantry_names(session) == STARTER_NAMES
    assert session.session_state["confirmed"] is False
    assert session.session_state["diet_pref"] == "Vegetarian"
    assert session.session_state["max_time_pref"] == "20 min"
    assert session.session_state["cuisine_pref"] == "Any"
    assert session.session_state["priority_pref"] == "Best pantry match"
    assert session.session_state["high_protein_pref"] is True
    assert session.session_state["avoid_pref"] == ""


def test_whole_quantities_are_shown_without_a_decimal():
    quantities = {row["Ingredient"]: row["Quantity"] for row in new_session().session_state["inventory"]}
    assert quantities["Rice"] == 2
    assert isinstance(quantities["Rice"], int)


def test_every_page_renders_with_saved_data():
    session = new_session()
    for label in ("My Inventory", "Get Recipe", "Evaluation Plan", "Home"):
        click(session, label)


# ---------- Pantry persistence ----------
def test_reviewed_items_are_there_in_the_next_session():
    session = new_session()
    session.session_state["review_items"] = [{"Ingredient": "lentils", "Quantity": 3, "Unit": "cups"}]
    click(session, "My Inventory")
    click(session, "Add reviewed items")

    assert "Lentils" in pantry_names(session)
    assert session.session_state["review_items"] == []
    assert "Lentils" in pantry_names(new_session())


def test_adding_to_a_saved_item_adds_the_quantities():
    session = new_session()
    session.session_state["review_items"] = [{"Ingredient": "rice", "Quantity": 1, "Unit": "CUPS"}]
    click(session, "My Inventory")
    click(session, "Add reviewed items")
    rice = [row for row in new_session().session_state["inventory"] if row["Ingredient"] == "Rice"]
    assert rice == [{"Ingredient": "Rice", "Quantity": 3, "Unit": "cups"}]


def test_pantry_table_edits_are_there_in_the_next_session(monkeypatch):
    def change(table):
        table = table[table["Ingredient"] != "Garlic"].copy()
        table.loc[table["Ingredient"] == "Rice", "Quantity"] = 5
        extra = pd.DataFrame([{"Ingredient": "tofu", "Quantity": 1, "Unit": "block"}])
        return pd.concat([table, extra], ignore_index=True)

    save_edited_pantry(monkeypatch, change)

    saved = {row["Ingredient"]: row["Quantity"] for row in new_session().session_state["inventory"]}
    assert "Garlic" not in saved
    assert saved["Rice"] == 5
    assert saved["Tofu"] == 1


def test_emptied_pantry_stays_empty_and_is_not_seeded_again(monkeypatch):
    save_edited_pantry(monkeypatch, lambda table: table.iloc[0:0])

    returning = new_session()
    assert returning.session_state["inventory"] == []
    click(returning, "My Inventory")
    confirm = [button for button in returning.button if "Confirm Inventory" in button.label][0]
    assert confirm.disabled


def test_invalid_row_shows_an_error_and_saves_nothing():
    session = new_session()
    session.session_state["review_items"] = [
        {"Ingredient": "Good", "Quantity": 1, "Unit": "cup"},
        {"Ingredient": "x" * 200, "Quantity": 1, "Unit": "cup"},
    ]
    click(session, "My Inventory")
    click(session, "Add reviewed items")

    assert any("Nothing was saved" in error.value for error in session.error)
    assert len(session.session_state["review_items"]) == 2
    assert "Good" not in pantry_names(new_session())


def test_clear_pantry_persists_and_only_clears_current_profile():
    session = new_session()
    other = PantryStore()
    other.ensure_user("google-other", seed_items=[PantryItemCreate(name="Tofu", quantity=1, unit="block")])
    click(session, "My Inventory")
    click(session, "Confirm Inventory")
    session.session_state["recommendation_candidates"] = [{"title": "Old recipe"}]
    session.session_state["selected_recipe"] = {"title": "Old recipe"}
    session.session_state["selected_recipe_id"] = "old-recipe"
    click(session, "Clear pantry")

    assert session.session_state["inventory"] == []
    assert session.session_state["confirmed"] is False
    assert session.session_state["recommendation_candidates"] is None
    assert session.session_state["selected_recipe"] is None
    assert session.session_state["selected_recipe_id"] is None
    assert session.session_state["diet_pref"] == "Vegetarian"
    assert next(button for button in session.button if button.label == "Clear pantry").disabled
    assert new_session().session_state["inventory"] == []
    assert pantry_names(new_session("other")) == {"Tofu"}


# ---------- Confirmation ----------
def test_confirmation_does_not_carry_over_to_a_new_session():
    """A saved pantry records what was there last time. Each visit must confirm it again."""
    session = new_session()
    click(session, "My Inventory")
    click(session, "Confirm Inventory")
    assert session.session_state["confirmed"] is True
    assert new_session().session_state["confirmed"] is False


def test_confirmation_lasts_within_a_session_while_the_pantry_is_unchanged():
    session = new_session()
    click(session, "My Inventory")
    click(session, "Confirm Inventory")
    click(session, "Home")
    click(session, "Get Recipe")
    assert session.session_state["confirmed"] is True


def test_saving_edits_clears_the_confirmation():
    session = new_session()
    click(session, "My Inventory")
    click(session, "Confirm Inventory")
    click(session, "Save pantry edits")
    assert session.session_state["confirmed"] is False


def test_change_from_another_tab_clears_the_confirmation_and_shows_up():
    session = new_session()
    click(session, "My Inventory")
    click(session, "Confirm Inventory")

    PantryStore().add_item(ME, PantryItemCreate(name="Tofu", quantity=1, unit="block"))
    click(session, "Home")

    assert "Tofu" in pantry_names(session)
    assert session.session_state["confirmed"] is False


def test_ranking_without_a_new_confirmation_stays_on_get_recipe():
    new_session()
    returning = new_session()
    open_get_recipe(returning)
    click(returning, "Rank My Recipes")
    assert returning.session_state["page"] == "Get Recipe"
    assert any("Confirm your inventory first" in warning.value for warning in returning.warning)


# ---------- Preference persistence ----------
def test_preferences_are_there_in_the_next_session():
    session = new_session()
    open_get_recipe(session)
    session.selectbox(key="diet_pref").set_value("Vegan").run()
    session.selectbox(key="max_time_pref").set_value("No limit").run()
    session.selectbox(key="cuisine_pref").set_value("Indian").run()
    session.selectbox(key="priority_pref").set_value("Fastest").run()
    session.checkbox(key="high_protein_pref").set_value(False).run()
    session.text_input(key="avoid_pref").set_value("peanuts; shellfish").run()
    assert not session.exception

    returning = new_session()
    open_get_recipe(returning)
    assert returning.selectbox(key="diet_pref").value == "Vegan"
    assert returning.selectbox(key="max_time_pref").value == "No limit"
    assert returning.selectbox(key="cuisine_pref").value == "Indian"
    assert returning.selectbox(key="priority_pref").value == "Fastest"
    assert returning.checkbox(key="high_protein_pref").value is False
    assert returning.text_input(key="avoid_pref").value == "peanuts, shellfish"


def test_clearing_the_avoid_list_is_saved():
    PantryStore().ensure_user(ME)
    PantryStore().update_preferences(ME, PreferencesUpdate(dietary_restrictions=["peanuts"]))
    session = new_session()
    open_get_recipe(session)
    session.text_input(key="avoid_pref").set_value("").run()
    assert PantryStore().get_preferences(ME).dietary_restrictions == []


def test_hard_filters_survive_leaving_the_page():
    """Regression: Streamlit dropped these widget keys off screen, so they reset to defaults."""
    session = new_session()
    open_get_recipe(session)
    session.selectbox(key="diet_pref").set_value("Vegan").run()
    session.text_input(key="avoid_pref").set_value("peanuts").run()

    for label in ("Home", "Evaluation Plan", "My Inventory"):
        click(session, label)
        assert session.session_state["diet_pref"] == "Vegan"
        assert session.session_state["avoid_pref"] == "peanuts"

    click(session, "Get Recipe")
    assert session.selectbox(key="diet_pref").value == "Vegan"
    assert session.text_input(key="avoid_pref").value == "peanuts"


def test_hard_filters_still_apply_after_ranking_and_more_clicks():
    session = new_session()
    open_get_recipe(session)
    session.selectbox(key="diet_pref").set_value("Vegan").run()
    session.text_input(key="avoid_pref").set_value("peanuts").run()
    click(session, "My Inventory")
    click(session, "Confirm Inventory")
    click(session, "Get Recipe")
    click(session, "Rank My Recipes")
    assert session.session_state["page"] == "Recommendations"

    session.run()
    session.run()
    assert session.session_state["diet_pref"] == "Vegan"
    assert session.session_state["avoid_pref"] == "peanuts"


def test_chat_refinements_stay_temporary():
    """"Make it faster" reorders this list. It must not become a saved preference."""
    session = new_session()
    session.session_state["priority_pref"] = "Fastest"
    session.run()
    assert PantryStore().get_preferences(ME).priority == "Best pantry match"
    assert new_session().session_state["priority_pref"] == "Best pantry match"


def test_changing_one_preference_does_not_save_a_refined_one():
    session = new_session()
    open_get_recipe(session)
    session.session_state["priority_pref"] = "Fastest"
    session.selectbox(key="diet_pref").set_value("Vegan").run()
    saved = PantryStore().get_preferences(ME)
    assert saved.diet == "Vegan"
    assert saved.priority == "Best pantry match"


# ---------- Profiles ----------
def test_profiles_keep_separate_pantries_and_preferences():
    first = new_session()
    open_get_recipe(first)
    first.selectbox(key="diet_pref").set_value("Vegan").run()

    PantryStore().ensure_user("google-bob", seed_items=[PantryItemCreate(name="Steak", quantity=1, unit="count")])

    bob = new_session("bob")
    assert pantry_names(bob) == {"Steak"}
    assert bob.session_state["diet_pref"] == "Vegetarian"
    assert new_session().session_state["diet_pref"] == "Vegan"


def test_signed_out_visitor_sees_only_sign_in_and_nothing_is_saved(isolated_database):
    session = AppTest.from_file(APP_FILE, default_timeout=30).run()
    assert not session.exception
    assert "inventory" not in session.session_state
    assert not isolated_database.exists()
    # No secrets file in tests: Google is not offered, and no setup note is shown to visitors.
    assert not any(button.label == "Sign in with Google" for button in session.button)
    assert not any("secrets.toml" in element.value for element in [*session.caption, *session.error])


def test_first_sign_in_creates_the_account_with_the_starter_pantry():
    session = new_session("new-person")
    assert session.session_state["profile"] == "google-new-person"
    assert pantry_names(session) == STARTER_NAMES
    assert PantryStore().get_user("google-new-person").username == "google-new-person"


def test_url_cannot_open_another_accounts_pantry():
    PantryStore().ensure_user("victim", seed_items=[PantryItemCreate(name="Tofu", quantity=1, unit="block")])
    session = signed_in()
    session.query_params["profile"] = "victim"
    session.run()
    assert session.session_state["profile"] == ME
    assert pantry_names(session) == STARTER_NAMES


def test_sidebar_shows_the_signed_in_email_and_a_log_out_button():
    session = new_session()
    assert any("test-user@example.com" in caption.value for caption in session.caption)
    assert any(button.label == "Log out" for button in session.button)


def signed_out():
    session = AppTest.from_file(APP_FILE, default_timeout=30).run()
    assert not session.exception, session.exception
    return session


def submit(session, form_values, button):
    for key, value in form_values.items():
        session.text_input(key=key).set_value(value)
    next(b for b in session.button if b.label == button).click().run()
    assert not session.exception, session.exception
    return session


def test_create_account_form_makes_an_account_and_signs_in():
    session = submit(
        signed_out(),
        {"signup_username": "Priya", "signup_email": "Priya@Example.com", "signup_password": "correct horse", "signup_confirm": "correct horse"},
        "Create account",
    )
    assert session.session_state["profile"] == "priya"
    assert pantry_names(session) == STARTER_NAMES
    with sqlite3.connect(PantryStore().path) as conn:
        assert conn.execute("SELECT email FROM users WHERE username = 'priya'").fetchone() == ("priya@example.com",)
    assert any("priya" in caption.value for caption in session.caption)


def test_create_account_refuses_a_bad_email_and_stays_on_the_form():
    session = submit(
        signed_out(),
        {"signup_username": "priya", "signup_email": "not-an-email", "signup_password": "correct horse", "signup_confirm": "correct horse"},
        "Create account",
    )
    assert "profile" not in session.session_state
    assert any("valid email" in error.value for error in session.error)


def test_create_account_refuses_mismatched_passwords():
    session = submit(
        signed_out(),
        {"signup_username": "priya", "signup_email": "priya@example.com", "signup_password": "correct horse", "signup_confirm": "different"},
        "Create account",
    )
    assert "profile" not in session.session_state
    assert any("do not match" in error.value for error in session.error)


def test_sign_in_form_opens_the_saved_pantry():
    PantryStore().create_account("priya", "priya@example.com", "correct horse", seed_items=[PantryItemCreate(name="Tofu", quantity=1, unit="block")])
    session = submit(signed_out(), {"signin_username": "priya", "signin_password": "correct horse"}, "Sign in")
    assert pantry_names(session) == {"Tofu"}


def test_wrong_password_shows_one_message_and_stays_signed_out():
    PantryStore().create_account("priya", "priya@example.com", "correct horse")
    for username in ("priya", "nobody"):
        session = submit(signed_out(), {"signin_username": username, "signin_password": "nope nope"}, "Sign in")
        assert "profile" not in session.session_state
        assert [error.value for error in session.error] == ["Wrong username or password."]


def test_log_out_clears_the_password_session():
    PantryStore().create_account("priya", "priya@example.com", "correct horse")
    session = submit(signed_out(), {"signin_username": "priya", "signin_password": "correct horse"}, "Sign in")
    click(session, "Log out")
    assert "password_user" not in session.session_state
    assert "profile" not in session.session_state
    assert any(button.label == "Sign in" for button in session.button)


# ---------- UI and API share one database ----------
def test_ui_and_api_see_each_others_writes():
    session = new_session()
    api = TestClient(api_app)

    names = {item["name"] for item in api.get(f"/api/v1/users/{ME}/pantry").json()}
    assert names == STARTER_NAMES

    open_get_recipe(session)
    session.selectbox(key="cuisine_pref").set_value("Asian").run()
    assert api.get(f"/api/v1/users/{ME}/preferences").json()["cuisine"] == "Asian"

    api.post(f"/api/v1/users/{ME}/pantry", json={"name": "Tofu", "quantity": 1, "unit": "block"})
    api.patch(f"/api/v1/users/{ME}/preferences", json={"diet": "Vegan", "max_minutes": None})
    returning = new_session()
    assert "Tofu" in pantry_names(returning)
    assert returning.session_state["diet_pref"] == "Vegan"
    assert returning.session_state["max_time_pref"] == "No limit"


def test_every_preference_the_api_accepts_can_be_shown_by_the_ui():
    """A value missing from a select box would crash the Get Recipe page."""
    api = TestClient(api_app)
    api.put(f"/api/v1/users/{ME}")
    for field, choices in {
        "diet": ["No preference", "Vegetarian", "Vegan"],
        "cuisine": ["Any", "Indian", "Mediterranean", "Asian"],
        "priority": ["Best pantry match", "Fastest", "Highest protein", "Fewest missing ingredients"],
        "max_minutes": [15, 20, 30, 45, None],
    }.items():
        for choice in choices:
            assert api.patch(f"/api/v1/users/{ME}/preferences", json={field: choice}).status_code == 200
            session = new_session()
            open_get_recipe(session)
            assert not session.exception


# ---------- Secrets ----------
def test_api_keys_are_never_written_to_the_database(isolated_database):
    session = new_session()
    # Keys are entered in the key card on Home.
    session.text_input(key="gemini_api_key_input").set_value(SESSION_ONLY_KEY).run()
    session.text_input(key="groq_api_key_input").set_value(SESSION_ONLY_KEY).run()
    click(session, "My Inventory")
    click(session, "Confirm Inventory")
    click(session, "Save pantry edits")
    click(session, "Get Recipe")
    session.selectbox(key="diet_pref").set_value("Vegan").run()

    files = [path for path in isolated_database.parent.iterdir() if path.name.startswith(isolated_database.name)]
    assert files
    for path in files:
        assert SESSION_ONLY_KEY.encode() not in path.read_bytes(), path.name


SERVER_KEY = "gsk_SERVER-side-shared-key"


def page_text(session):
    return " ".join(str(element.value) for kind in ("markdown", "caption", "info") for element in getattr(session, kind))


def test_a_server_key_means_nobody_has_to_type_one(monkeypatch):
    """A deployment can set GROQ_API_KEY so visitors need no key of their own."""
    monkeypatch.setenv("GROQ_API_KEY", SERVER_KEY)
    session = new_session()
    assert "Your AI chef is ready" in page_text(session) and "Groq (shared key)" in page_text(session)
    click(session, "My Inventory")
    assert "AI connected (Groq (shared key))" in page_text(session)
    assert "needs your free AI key" not in page_text(session)


def test_a_server_key_never_reaches_the_browser(monkeypatch):
    """The server key is used on the server only: not in session state, a widget, or the page."""
    monkeypatch.setenv("GROQ_API_KEY", SERVER_KEY)
    session = new_session()
    click(session, "My Inventory")
    assert session.session_state["groq_api_key"] == ""
    assert all(SERVER_KEY not in str(box.value) for box in session.text_input)
    assert SERVER_KEY not in page_text(session)


def test_a_key_the_visitor_types_is_used_instead_of_the_server_key(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", SERVER_KEY)
    session = new_session()
    session.text_input(key="groq_api_key_input").set_value(SESSION_ONLY_KEY).run()
    assert session.session_state["groq_api_key"] == SESSION_ONLY_KEY
    assert "Groq (shared key)" not in page_text(session) and "Groq connected" in page_text(session)


# ---------- Failures ----------
def test_unusable_database_shows_an_error_instead_of_crashing(tmp_path, monkeypatch):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("")
    monkeypatch.setenv("CHEFNOVA_DB_PATH", str(blocker / "chefnova.db"))
    session = signed_in().run()
    assert not session.exception
    assert any("could not open its saved pantry" in error.value for error in session.error)


def save_labels(*names, **values):
    """Saved plant-safe labels, so the default vegetarian profile can show these recipes with no AI key."""
    label = {"non_vegetarian": "no", "non_vegan": "no", "contains_peanut": "no", **values}
    PantryStore().save_ingredient_labels({name: label for name in names}, source="human")


def test_recipe_details_show_verified_amounts_and_unknown_quantities():
    save_labels("rice")
    session = new_session()
    session.session_state["page"] = "Recipe Details"
    recipe = {"title": "Rice bowl", "ingredients": ["Rice"], "time": 15, "diet": "Vegan",
              "ingredient_amounts": {"rice": (1, "cup")}}
    session.session_state["selected_recipe"] = {"recipe": recipe}
    session.run()
    assert not session.exception
    assert any("Rice (1 cup)" in item.value for item in session.markdown)
    assert any("Cook now" in item.value for item in session.success)

    session.session_state["selected_recipe"] = {"recipe": {**recipe, "ingredient_amounts": {}}}
    session.run()
    assert not session.exception
    assert any("Check amounts: Rice" in item.value for item in session.warning)


def test_recipe_results_carry_the_not_an_allergy_check_notice():
    from app.recipe_recommendations import parse_model_output

    save_labels("rice")
    session = new_session()
    session.session_state["page"] = "Recommendations"
    parsed = parse_model_output(json.dumps({"recipes": [{
        "title": "Rice bowl", "ingredients": ["Rice"], "diet": "Vegan", "minutes": 10, "protein_g": 5,
        "instructions": ["Cook."]}]}))
    session.session_state["recommendation_candidates"] = parsed.candidates
    session.run()
    assert not session.exception
    assert any("not allergy checks" in caption.value for caption in session.caption)


def recommendations_for(*recipes):
    from app.recipe_recommendations import parse_model_output

    session = new_session()
    session.session_state["page"] = "Recommendations"
    session.session_state["recommendation_candidates"] = parse_model_output(json.dumps({"recipes": [
        {"title": title, "ingredients": ingredients, "diet": "Vegetarian", "minutes": 10, "protein_g": 5,
         "instructions": ["Cook."]} for title, ingredients in recipes]})).candidates
    return session.run()


def test_unlabelled_ingredients_hide_their_recipe_and_say_why():
    save_labels("rice")
    session = recommendations_for(("Rice bowl", ["Rice"]), ("Mystery bowl", ["Rice", "Zorbleberry"]))
    assert not session.exception
    shown = " ".join(item.value for item in session.markdown)
    assert "Rice bowl" in shown and "Mystery bowl" not in shown
    assert any("could not be checked" in note.value and "zorbleberry" in note.value for note in session.info)


def test_disputed_ingredient_is_shown_with_a_warning():
    save_labels("pasta")
    save_labels("hard cheese", non_vegetarian="disputed", non_vegan="yes")
    session = recommendations_for(("Cheesy pasta", ["Pasta", "Hard cheese"]))
    assert not session.exception
    shown = " ".join(item.value for item in session.markdown)
    assert "Cheesy pasta" in shown and "Hard cheese may not be vegetarian" in shown
