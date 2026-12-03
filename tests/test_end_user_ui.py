"""The new end-user pages in the real Streamlit app, using Streamlit's test runner. No model is called."""

from datetime import date, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app.storage import PantryStore
from app.storage_models import PantryItemCreate, ShoppingItemCreate

APP_FILE = str(Path(__file__).resolve().parent.parent / "ChefNova_app_UI.py")
ME = "google-test-user"


@pytest.fixture(autouse=True)
def plain_environment(monkeypatch):
    for name in ("GEMINI_API_KEY", "GROQ_API_KEY", "CHEFNOVA_MAIL_BACKEND", "CHEFNOVA_SMTP_HOST",
                 "CHEFNOVA_ADMIN_USERS"):
        monkeypatch.delenv(name, raising=False)
    # A real-user deployment: no demo pantry. The demo default is covered in test_ui_persistence.py.
    monkeypatch.setenv("CHEFNOVA_DEMO_PANTRY", "0")


def session(page=None, onboarded=True):
    if onboarded:
        store = PantryStore()
        store.ensure_user(ME)
        store.set_onboarded(ME)
    app = AppTest.from_file(APP_FILE, default_timeout=30)
    app.user = {"is_logged_in": True, "sub": "test-user", "email": "test-user@example.com"}
    app.run()
    assert not app.exception, app.exception
    if page:
        app.session_state["page"] = page
        app.run()
        assert not app.exception, app.exception
    return app


def click(app, label):
    matches = [button for button in app.button if label in button.label]
    assert matches, f"No button {label!r} in {[button.label for button in app.button]}"
    matches[0].click().run()
    assert not app.exception, app.exception


def test_a_new_user_starts_empty_and_is_onboarded():
    app = session(onboarded=False)
    assert app.session_state["inventory"] == []
    assert any("Welcome to ChefNova" in item.value for item in app.markdown)
    app.selectbox(key="onboard_diet").set_value("Vegan")
    app.multiselect(key="onboard_needs").set_value(["Gluten-free"])
    app.text_input(key="onboard_avoid").set_value("sesame")
    app.multiselect(key="onboard_staples").set_value(["Rice", "Spinach"])
    click(app, "Save and start")
    store = PantryStore()
    prefs = store.get_preferences(ME)
    assert (prefs.diet, prefs.needs, prefs.dietary_restrictions) == ("Vegan", ["Gluten-free"], ["sesame"])
    pantry = {item.name: item for item in store.list_pantry(ME)}
    assert set(pantry) == {"Rice", "Spinach"} and pantry["Spinach"].expires_on is not None
    assert store.get_account(ME)["onboarded"] is True
    assert not any("Welcome to ChefNova" in item.value for item in app.markdown)
    assert app.session_state["needs_pref"] == ["Gluten-free"]


def test_skipping_onboarding_hides_it_for_good():
    app = session(onboarded=False)
    click(app, "Skip for now")
    assert PantryStore().get_account(ME)["onboarded"] is True
    assert not any("Welcome to ChefNova" in item.value for item in app.markdown)


def test_food_about_to_expire_is_listed_on_home():
    store = PantryStore()
    store.ensure_user(ME)
    store.add_items(ME, [PantryItemCreate(name="Spinach", quantity=1, unit="bag",
                                          expires_on=date.today() + timedelta(days=1)),
                         PantryItemCreate(name="Milk", quantity=1, unit="l",
                                          expires_on=date.today() - timedelta(days=2))])
    app = session()
    text = " ".join(item.value for item in app.markdown)
    assert "Use soon:" in text and "Spinach (1 day)" in text
    assert "Past its date:" in text and "Milk" in text


def test_shopping_list_page_moves_bought_items_into_the_pantry():
    store = PantryStore()
    store.ensure_user(ME)
    store.add_shopping_items(ME, [ShoppingItemCreate(name="Lemons", quantity=3, unit="count")])
    app = session("Shopping List")
    box = next(checkbox for checkbox in app.checkbox if "Lemons" in checkbox.label)
    box.check().run()
    click(app, "bought item")
    assert [(i.name, i.quantity) for i in PantryStore().list_pantry(ME)] == [("Lemons", 3)]
    assert PantryStore().list_shopping(ME) == []


RECIPE = {"title": "Rice bowl", "ingredients": ["Rice", "Lime"], "time": 15, "diet": "Vegan", "servings": 2,
          "ingredient_amounts": {"rice": (1, "cup"), "lime": (1, "count")}, "instructions": ["Simmer 10 minutes."]}


def details_session():
    store = PantryStore()
    store.ensure_user(ME)
    store.set_onboarded(ME)
    store.add_items(ME, [PantryItemCreate(name="Rice", quantity=2, unit="cup")])
    label = {"non_vegetarian": "no", "non_vegan": "no", "contains_peanut": "no"}
    store.save_ingredient_labels({"rice": label, "lime": label}, source="human")
    app = session()
    app.session_state["selected_recipe"] = {"recipe": RECIPE}
    app.session_state["page"] = "Recipe Details"
    app.run()
    assert not app.exception, app.exception
    return app


def test_recipe_page_saves_shops_and_logs_cooking():
    app = details_session()
    click(app, "Save recipe")
    assert [r.title for r in PantryStore().list_saved_recipes(ME)] == ["Rice bowl"]
    click(app, "to shopping list")
    assert [(i.name, i.quantity) for i in PantryStore().list_shopping(ME)] == [("Lime", 1)]
    click(app, "I cooked this")
    click(app, "Update pantry and log it")
    assert [(i.name, i.quantity) for i in PantryStore().list_pantry(ME)] == [("Rice", 1)]
    assert [c.title for c in PantryStore().list_cooked(ME)] == ["Rice bowl"]


def test_servings_scale_the_amounts_and_the_pantry_check():
    app = details_session()
    app.number_input(key="servings_input").set_value(4).run()
    assert not app.exception
    assert any("Rice (2 cup)" in item.value for item in app.markdown)
    app.number_input(key="servings_input").set_value(6).run()
    assert any("you need 1 cup more" in item.value for item in app.markdown)


def test_rating_is_saved_and_reported_ingredients_are_avoided():
    app = details_session()
    app.radio[0].set_value("disliked")
    app.multiselect[0].set_value(["Too spicy"])
    click(app, "Save rating")
    rating = PantryStore().list_ratings(ME)[0]
    assert (rating.rating, rating.tags) == ("disliked", ["Too spicy"])
    click(app, "Send report")
    assert PantryStore().list_diet_reports()[0].ingredient == "rice"
    assert "Rice" in PantryStore().get_preferences(ME).dietary_restrictions


def test_cooking_mode_walks_the_steps():
    app = details_session()
    click(app, "Start cooking mode")
    assert app.session_state["page"] == "Cook"
    assert any("Simmer 10 minutes." in item.value for item in app.markdown)
    click(app, "Finished")
    assert app.session_state["page"] == "Recipe Details"


def test_account_page_offers_export_and_deletes_the_account():
    app = session("Account")
    assert any("Download my data" in button.label for button in app.get("download_button"))
    app.text_input[0].set_value("someone else")
    click(app, "Delete my account permanently")
    assert any("does not match" in error.value for error in app.error)
    app.text_input[0].set_value(ME)
    click(app, "Delete my account permanently")
    with pytest.raises(Exception):
        PantryStore().get_user(ME)


def test_wrong_passwords_lock_the_sign_in_form():
    PantryStore().create_account("priya", "priya@example.com", "correct horse")
    app = AppTest.from_file(APP_FILE, default_timeout=30).run()
    for _ in range(6):
        app.text_input(key="signin_username").set_value("priya")
        app.text_input(key="signin_password").set_value("wrong guess")
        next(b for b in app.button if b.label == "Sign in").click().run()
    assert any("Too many sign-in attempts" in error.value for error in app.error)


def test_forgot_password_says_when_email_is_not_set_up():
    app = AppTest.from_file(APP_FILE, default_timeout=30).run()
    app.text_input(key="reset_email").set_value("priya@example.com")
    next(b for b in app.button if b.label == "Email me a code").click().run()
    assert any("not set up on this server" in error.value for error in app.error)


def test_password_reset_through_the_app_with_the_console_mailer(monkeypatch, capsys):
    monkeypatch.setenv("CHEFNOVA_MAIL_BACKEND", "console")
    PantryStore().create_account("priya", "priya@example.com", "correct horse")
    app = AppTest.from_file(APP_FILE, default_timeout=30).run()
    app.text_input(key="reset_email").set_value("priya@example.com")
    next(b for b in app.button if b.label == "Email me a code").click().run()
    code = capsys.readouterr().out.split("reset code is ")[1].split()[0]
    app.text_input(key="reset_code").set_value(code)
    app.text_input(key="reset_password_new").set_value("brand new pass")
    app.text_input(key="reset_password_confirm").set_value("brand new pass")
    next(b for b in app.button if b.label == "Set new password").click().run()
    assert not app.exception
    assert app.session_state["profile"] == "priya"
    assert PantryStore().check_password("priya", "brand new pass") is not None


def test_label_review_is_only_for_admins_and_saves_human_labels(monkeypatch):
    app = session("Label review")
    assert any("Only reviewers" in item.value for item in app.warning)
    monkeypatch.setenv("CHEFNOVA_ADMIN_USERS", ME)
    store = PantryStore()
    store.save_ingredient_labels({"cheese": {"non_vegetarian": "yes", "non_vegan": "yes", "contains_peanut": "no"}})
    app = session("Label review")
    app.selectbox[0].set_value("cheese")
    next(sb for sb in app.selectbox if sb.label == "non vegetarian").set_value("disputed")
    click(app, "Save as reviewed")
    assert PantryStore().get_ingredient_labels(["cheese"])["cheese"]["non_vegetarian"] == "disputed"
