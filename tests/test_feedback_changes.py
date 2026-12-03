"""Checkpoint 3 feedback: cooking visuals, quick picks, phone navigation, and the sample receipt."""

import pytest

from app.cooking import step_visual
from app.storage import PantryStore
from app.storage_models import PantryItemCreate
from tests.test_end_user_ui import ME, session


@pytest.fixture(autouse=True)
def plain_environment(monkeypatch):
    for name in ("GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CHEFNOVA_DEMO_PANTRY", "0")


INGREDIENTS = ["Onion", "Garlic", "Spinach", "Pasta", "Parmesan", "Tomatoes"]


@pytest.mark.parametrize("step, action, uses", [
    ("Preheat the oven to 200C.", "Preheat", []),
    ("Finely chop the onion and garlic.", "Chop", ["Onion", "Garlic"]),
    ("Heat oil and fry the onions until golden, 5 minutes.", "Fry", ["Onion"]),
    ("Boil pasta 10 minutes.", "Boil", ["Pasta"]),
    ("Toss with garlic and parmesan.", "Mix", ["Garlic", "Parmesan"]),
    ("Wilt the spinach.", "Cook", ["Spinach"]),
    ("Serve hot.", "Serve", []),
    ("Enjoy.", "Prepare", []),
])
def test_each_step_gets_an_action_and_the_ingredients_it_uses(step, action, uses):
    visual = step_visual(step, INGREDIENTS)
    assert (visual["action"], visual["uses"]) == (action, uses) and visual["icon"]


RECIPE = {"title": "Garlic pasta", "ingredients": ["Pasta", "Garlic"], "time": 15, "diet": "Vegan", "servings": 2,
          "ingredient_amounts": {"pasta": (200, "g"), "garlic": (2, "count")},
          "instructions": ["Boil pasta 10 minutes.", "Fry the garlic in oil.", "Toss and serve."]}


def test_cooking_mode_shows_where_you_are_what_the_step_uses_and_what_is_next():
    store = PantryStore()
    store.ensure_user(ME)
    store.set_onboarded(ME)
    plain = {"non_vegetarian": "no", "non_vegan": "no", "contains_peanut": "no"}
    store.save_ingredient_labels({"pasta": plain, "garlic": plain}, source="human")
    app = session()
    app.session_state["selected_recipe"] = {"recipe": RECIPE}
    app.session_state["page"] = "Cook"
    app.run()
    assert not app.exception, app.exception
    html = " ".join(item.value for item in app.markdown)
    assert 'class="dot now">1<' in html and "Step 1 · Boil" in html and "<span>Pasta</span>" in html
    assert "Up next: Fry the garlic in oil." in html
    next(button for button in app.button if "Next step" in button.label).click().run()
    html = " ".join(item.value for item in app.markdown)
    assert 'class="dot done">✓<' in html and "Step 2 · Fry" in html and "<span>Garlic</span>" in html


def test_quick_picks_shape_the_request_and_survive_leaving_the_page():
    app = session("Get Recipe")
    app.pills(key="quick_picks_input").set_value(["⚡ Quick", "🌶️ Spicy"]).run()
    assert app.session_state["quick_picks"] == ["⚡ Quick", "🌶️ Spicy"]
    app.session_state["page"] = "Home"
    app.run()
    assert app.session_state["quick_picks"] == ["⚡ Quick", "🌶️ Spicy"]


def test_the_phone_navigation_bar_changes_page():
    app = session()
    app.pills(key="mobile_nav_choice").set_value("🛒 Shopping").run()
    assert not app.exception, app.exception
    assert app.session_state["page"] == "Shopping List"
    assert app.session_state["mobile_nav_choice"] is None


def test_a_sample_receipt_can_be_used_without_uploading_one():
    store = PantryStore()
    store.ensure_user(ME)
    store.add_items(ME, [PantryItemCreate(name="Rice", quantity=1, unit="cup")])
    app = session("My Inventory")
    app.toggle(key="use_sample_receipt").set_value(True).run()
    assert not app.exception, app.exception
    assert any("Receipt ready: r01_photo.jpg" in item.value for item in app.success)


def test_recipe_cards_show_a_labelled_similar_dish_photo(monkeypatch):
    from app import dish_photos

    monkeypatch.setenv("CHEFNOVA_DISH_PHOTOS", "1")
    photo = dish_photos.DishPhoto(url="https://img.example/pasta.jpg", name="Aglio e olio", source="TheMealDB",
                                  page="https://example/p", credit="TheMealDB")
    monkeypatch.setattr(dish_photos, "cached_photo", lambda title, diet=None: photo)
    monkeypatch.setattr(dish_photos, "prefetch", lambda pairs: {})
    store = PantryStore()
    store.ensure_user(ME)
    store.set_onboarded(ME)
    plain = {"non_vegetarian": "no", "non_vegan": "no", "contains_peanut": "no"}
    store.save_ingredient_labels({"pasta": plain, "garlic": plain}, source="human")
    app = session()
    app.session_state["recommendation_candidates"] = [{**RECIPE, "id": "r1"}]
    app.session_state["confirmed"] = True
    app.session_state["page"] = "Recommendations"
    app.run()
    assert not app.exception, app.exception
    cards = [item.value for item in app.markdown if '<div class="recipe-card">' in item.value]
    assert cards and 'src="https://img.example/pasta.jpg"' in cards[0] and "Similar dish" in cards[0]


def test_home_invites_a_key_then_shrinks_to_a_status_line_and_inventory_points_there():
    app = session()
    html = " ".join(item.value for item in app.markdown)
    assert "Wake up your AI chef" in html and "never saved" in html
    assert [button.label for button in app.get("link_button")] == ["Get a free Groq key ↗", "Get a Gemini key ↗"]
    app.session_state["page"] = "My Inventory"
    app.run()
    assert any("Add it on Home" in item.value for item in app.info)
    app.session_state["page"] = "Home"
    app.run()
    app.text_input(key="groq_api_key_input").set_value("gsk-test-only").run()
    html = " ".join(item.value for item in app.markdown)
    assert "Wake up your AI chef" not in html and "Your AI chef is ready" in html and "Groq connected" in html
    assert app.session_state["groq_api_key"] == "gsk-test-only"
    app.session_state["page"] = "My Inventory"
    app.run()
    assert any("AI connected (Groq)" in item.value for item in app.caption)


def test_a_key_set_on_the_server_counts_as_connected_and_never_reaches_the_page(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-server-secret")
    app = session()
    html = " ".join(item.value for item in app.markdown)
    assert "Your AI chef is ready" in html and "Groq (server key) connected" in html
    assert "gsk-server-secret" not in html
    assert all(box.value in ("", None) for box in app.text_input if box.key in ("groq_api_key_input", "gemini_api_key_input"))


def test_a_cooking_step_that_ends_with_set_aside_is_still_cooking():
    assert step_visual("Heat oil in a wok, scramble the eggs, then set aside.", ["Eggs"])["action"] == "Fry"
    assert step_visual("Let it rest for 5 minutes.", [])["action"] == "Rest"
    assert step_visual("Crumble the tofu into a bowl and set aside.", ["Tofu"])["action"] == "Chop"
