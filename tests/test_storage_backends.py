"""The same storage behavior on SQLite and on Postgres (Supabase).

Postgres runs only when CHEFNOVA_TEST_DATABASE_URL is set. Each run works in its own
throwaway schema, which is dropped afterwards, so it never touches the app's tables.
"""

import os
import uuid

import pytest

from app.storage import AccountExistsError, DuplicateItemError, ItemNotFoundError, PantryStore, UserNotFoundError
from app.storage_models import PantryItemCreate, PantryItemUpdate, PreferencesUpdate

TEST_URL = os.getenv("CHEFNOVA_TEST_DATABASE_URL", "").strip()


@pytest.fixture(params=["sqlite", "postgres"])
def make_store(request, isolated_database):
    if request.param == "sqlite":
        yield lambda: PantryStore(isolated_database)
        return
    if not TEST_URL:
        pytest.skip("Set CHEFNOVA_TEST_DATABASE_URL to run the Postgres tests.")
    import psycopg
    from psycopg.conninfo import make_conninfo

    schema = f"chefnova_test_{uuid.uuid4().hex[:12]}"
    try:
        with psycopg.connect(TEST_URL, autocommit=True) as conn:
            conn.execute(f"CREATE SCHEMA {schema}")
    except psycopg.Error as exc:
        # `from None` and no message text: a traceback here would print the parsed password.
        pytest.fail(f"Cannot connect to CHEFNOVA_TEST_DATABASE_URL ({type(exc).__name__}).", pytrace=False)
    url = make_conninfo(TEST_URL, options=f"-c search_path={schema}")
    try:
        yield lambda: PantryStore(url=url)
    finally:
        from app import storage

        if url in storage._PG_POOLS:
            storage._PG_POOLS.pop(url).close()
        with psycopg.connect(TEST_URL, autocommit=True) as conn:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")


def item(name, quantity=1.0, unit="count"):
    return PantryItemCreate(name=name, quantity=quantity, unit=unit)


def test_accounts_and_passwords(make_store):
    store = make_store()
    user = store.create_account("Ana", "ana@example.com", "correct horse", seed_items=[item("Rice")])
    assert store.check_password("ana", "correct horse").id == user.id
    assert store.check_password("ana", "wrong password") is None
    with pytest.raises(AccountExistsError):
        store.create_account("other", "ANA@example.com", "correct horse")
    assert [i.name for i in store.list_pantry("ana")] == ["Rice"]


def test_pantry_merges_rounds_and_isolates_users(make_store):
    store = make_store()
    store.ensure_user("ana")
    store.ensure_user("ben")
    store.add_item("ana", item("Milk", 0.1, "l"))
    merged, created = store.add_item("ana", item("milk", 0.2, "L"))
    assert not created and merged.quantity == 0.3
    with pytest.raises(ItemNotFoundError):
        store.get_item("ben", merged.id)

    eggs, _ = store.add_item("ana", item("Eggs", 6))
    with pytest.raises(DuplicateItemError):
        store.update_item("ana", eggs.id, PantryItemUpdate(name="Milk", unit="l"))
    store.delete_item("ana", eggs.id)
    replacement, _ = store.add_item("ana", item("Eggs", 12))
    assert replacement.id != eggs.id, "a deleted item's id must not be reused"

    kept = store.replace_pantry("ana", [item("Milk", 1, "l"), item("Oats", 2), item("oats", 1)])
    assert [(i.name, i.quantity) for i in kept] == [("Milk", 1.0), ("Oats", 3.0)]
    assert kept[0].id == merged.id


def test_preferences_and_restrictions(make_store):
    store = make_store()
    store.ensure_user("ana")
    prefs = store.update_preferences(
        "ana", PreferencesUpdate(diet="Vegan", high_protein=False, max_minutes=None,
                                 dietary_restrictions=["Peanut", "peanut", "Shellfish"])
    )
    assert (prefs.diet, prefs.high_protein, prefs.max_minutes) == ("Vegan", False, None)
    assert prefs.dietary_restrictions == ["Peanut", "Shellfish"]


def test_ingredient_labels_upsert_and_keep_human_labels(make_store):
    store = make_store()
    meat = {"non_vegetarian": "yes", "non_vegan": "yes", "contains_peanut": "no"}
    plant = {"non_vegetarian": "no", "non_vegan": "no", "contains_peanut": "no"}
    store.save_ingredient_labels({"Lard": meat, "tofu": plant}, source="llm", model="m")
    store.save_ingredient_labels({"tofu": meat}, source="human")
    store.save_ingredient_labels({"tofu": plant, "lard": plant}, source="llm", model="m")
    assert store.get_ingredient_labels(["lard", "TOFU", "unknown"]) == {"lard": plant, "tofu": meat}


def test_data_survives_a_new_store_and_deletes_cascade(make_store):
    make_store().create_account("ana", "ana@example.com", "correct horse", seed_items=[item("Rice")])
    reopened = make_store()
    assert reopened.check_password("ana", "correct horse") is not None
    assert [i.name for i in reopened.list_pantry("ana")] == ["Rice"]
    reopened.delete_user("ana")
    with pytest.raises(UserNotFoundError):
        reopened.list_pantry("ana")
