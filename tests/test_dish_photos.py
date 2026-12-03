"""Similar-dish photos: close name matches only, never food the recipe's diet rules out. No network."""

import pytest

from app.dish_photos import COMMONS_API, MEALDB_SEARCH, WIKIPEDIA_API, allowed, find_photo, name_matches


@pytest.fixture(autouse=True)
def photos_on(monkeypatch):
    # conftest switches lookups off for the app; these tests use a fake client, so nothing goes online.
    monkeypatch.setenv("CHEFNOVA_DISH_PHOTOS", "1")


class Response:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class FakeClient:
    def __init__(self, meals=None, pages=None, credit=None, fail=()):
        self.meals, self.pages, self.credit, self.fail, self.calls = meals or {}, pages or [], credit, fail, []

    def get(self, url, params):
        self.calls.append((url, dict(params)))
        if url in self.fail:
            raise TimeoutError
        if url == MEALDB_SEARCH:
            return Response({"meals": self.meals.get(params["s"].lower())})
        if url == WIKIPEDIA_API:
            return Response({"query": {"pages": self.pages}})
        if url == COMMONS_API:
            meta = {"Artist": {"value": '<a href="x">Jo Cook</a>'}, "LicenseShortName": {"value": "CC BY-SA 4.0"}}
            return Response({"query": {"pages": [{"imageinfo": [{"extmetadata": self.credit or meta}]}]}})
        raise AssertionError(url)


def meal(name, category="Vegetarian", *ingredients):
    row = {"idMeal": "1", "strMeal": name, "strCategory": category, "strMealThumb": f"https://img/{name}.jpg"}
    row.update({f"strIngredient{n}": value for n, value in enumerate(ingredients, start=1)})
    return row


def page(title, description, file_name="Dish.jpg", index=1, free=True):
    return {"title": title, "index": index, "pageimage": file_name, "thumbnail": {"source": f"https://thumb/{file_name}"},
            "pageprops": {"wikibase-shortdesc": description, **({"page_image_free": file_name} if free else {})}}


def test_a_name_matches_only_when_the_dish_is_inside_the_title():
    assert name_matches("Fried rice", "Vegetable Fried Rice")
    assert name_matches("Chana masala", "Easy chana masala with spinach")
    assert not name_matches("Chicken Fried Rice", "Vegetable Fried Rice")
    assert not name_matches("Rice", "Vegetable Fried Rice")            # too little of the title
    assert not name_matches("Chickpea", "Chickpea Spinach Curry Bowl")


def test_photos_of_food_the_diet_rules_out_are_never_used():
    assert not allowed("Fried rice with shrimp", "Vegetarian")
    assert allowed("Fried rice with shrimp", "Omnivore")
    assert not allowed("Pasta with parmesan cheese", "Vegan") and allowed("Pasta with parmesan cheese", "Vegetarian")


def test_the_meal_database_comes_first_and_its_meat_dishes_are_skipped():
    client = FakeClient(meals={"vegetable fried rice": [meal("Chicken Fried Rice", "Chicken")],
                               "fried rice": [meal("Fried Rice", "Chicken", "rice", "chicken"),
                                              meal("Fried Rice", "Vegetarian", "rice", "peas")]})
    photo = find_photo("Vegetable Fried Rice", "Vegetarian", client=client)
    assert (photo.source, photo.name, photo.credit) == ("TheMealDB", "Fried Rice", "TheMealDB")


def test_wikipedia_needs_a_free_image_of_a_dish_and_credits_it():
    client = FakeClient(pages=[
        page("Chickpea", "Species of flowering plant", index=1),           # not a dish
        page("Chana masala", "Chickpea dish", "Kadai_chicken.jpg", 2),      # file shows meat
        page("Chana masala", "Chickpea dish", "Unfree.jpg", 3, free=False), # not a free image
        page("Chana masala", "Chickpea dish from the Indian subcontinent", "Chana_masala.jpg", 4),
    ])
    photo = find_photo("Chana masala with spinach", "Vegan", client=client)
    assert photo.source == "Wikimedia Commons" and photo.url == "https://thumb/Chana_masala.jpg"
    assert photo.credit == "Jo Cook, CC BY-SA 4.0"
    assert photo.page.endswith("File:Chana_masala.jpg")
    # Only the recipe title leaves the app.
    assert {params.get("s") or params.get("gsrsearch") for url, params in client.calls if url != COMMONS_API} <= {
        "Chana masala with spinach", "Chana masala"}


def test_no_close_match_failures_and_switching_off_all_give_no_photo(monkeypatch):
    assert find_photo("Chickpea Yogurt Bowl", "Vegetarian", client=FakeClient()) is None
    broken = FakeClient(pages=[page("Chana masala", "Chickpea dish")], fail=(MEALDB_SEARCH,))
    assert find_photo("Chana masala", "Vegetarian", client=broken).source == "Wikimedia Commons"
    monkeypatch.setenv("CHEFNOVA_DISH_PHOTOS", "0")
    client = FakeClient(pages=[page("Chana masala", "Chickpea dish")])
    assert find_photo("Chana masala", "Vegetarian", client=client) is None and client.calls == []


def test_a_half_match_is_not_enough_and_the_closest_dish_wins():
    weak = FakeClient(pages=[page("Fried egg", "Egg dish", "Fried_egg.jpg")])
    assert find_photo("Egg Spinach Fried Rice", "Vegetarian", client=weak) is None
    both = FakeClient(pages=[page("Fried egg", "Egg dish", "Fried_egg.jpg", 1),
                             page("Fried rice", "Rice dish", "Fried_rice.jpg", 2)])
    assert find_photo("Egg Spinach Fried Rice", "Vegetarian", client=both).name == "Fried rice"
    assert find_photo("Risotto", "Vegetarian", client=FakeClient(
        pages=[page("Risotto", "Rice dish", "Risotto_with_speck.jpg")])) is None
