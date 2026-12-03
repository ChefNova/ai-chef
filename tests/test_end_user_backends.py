"""The end-user storage features on SQLite and on Postgres (Supabase), the same way
test_storage_backends.py checks the core features.

Postgres runs only when CHEFNOVA_TEST_DATABASE_URL is set; each run uses its own throwaway schema.
"""

import os
import uuid
from datetime import date, timedelta

import pytest

from app import storage
from app.storage import LoginLockedError, PantryStore, TokenError
from app.storage_models import PantryItemCreate, PreferencesUpdate, ShoppingItemCreate

TEST_URL = os.getenv("CHEFNOVA_TEST_DATABASE_URL", "").strip()
PASSWORD = "correct horse battery"


@pytest.fixture(params=["sqlite", "postgres"])
def store(request, isolated_database):
    if request.param == "sqlite":
        yield PantryStore(isolated_database)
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
        pytest.fail(f"Cannot connect to CHEFNOVA_TEST_DATABASE_URL ({type(exc).__name__}).", pytrace=False)
    url = make_conninfo(TEST_URL, options=f"-c search_path={schema}")
    try:
        yield PantryStore(url=url)
    finally:
        storage._PG_MIGRATED.discard(url)
        if url in storage._PG_POOLS:
            storage._PG_POOLS.pop(url).close()
        with psycopg.connect(TEST_URL, autocommit=True) as conn:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")


def versions(store):
    """(core version, extension version) as stored."""
    with store._transaction() as conn:
        if store.url:
            core = conn.execute("SELECT version FROM chefnova_schema").fetchone()["version"]
        else:
            core = conn.execute("PRAGMA user_version").fetchone()[0]
        ext = conn.execute(f"SELECT version FROM {storage._EXTENSION_TABLE}").fetchone()["version"]
    return core, ext


def test_core_version_stays_where_older_code_expects_it(store):
    assert versions(store) == (len(storage.MIGRATIONS), len(storage.EXTENSIONS))


def test_lockout_and_password_reset(store):
    store.create_account("priya", "priya@example.com", PASSWORD)
    for _ in range(storage.MAX_LOGIN_FAILURES):
        assert store.check_password("priya", "wrong") is None
    with pytest.raises(LoginLockedError):
        store.check_password("priya", PASSWORD)
    code, _ = store.issue_code("reset_password", email="priya@example.com")
    with pytest.raises(LoginLockedError):  # a locked account cannot be reset by guessing either
        store.reset_password("priya@example.com", code, "new password 1")


def test_codes_verify_email_once(store):
    store.create_account("priya", "priya@example.com", PASSWORD)
    code, _ = store.issue_code("verify_email", username="priya")
    store.verify_email("priya", code)
    with pytest.raises(TokenError):
        store.verify_email("priya", code)
    assert store.get_account("priya")["email_verified"] is True


def test_pantry_expiry_units_and_cooking(store):
    store.ensure_user("me")
    soon = date.today() + timedelta(days=1)
    store.add_items("me", [PantryItemCreate(name="Rice", quantity=2, unit="cup", expires_on=soon),
                           PantryItemCreate(name="rice", quantity=8, unit="tbsp")])
    store.consume("me", [("rice", "cup", 1)])
    [rice] = store.list_pantry("me")
    assert rice.expires_on == soon.isoformat() and rice.quantity == pytest.approx(1.5, rel=1e-3)
    store.record_receipt("me", ["file:abc"])
    assert store.receipt_added_at("me", ["file:abc", "text:x"]) is not None


def test_recipes_shopping_reports_labels_and_export(store):
    store.create_account("priya", "priya@example.com", PASSWORD)
    store.update_preferences("priya", PreferencesUpdate(needs=["Kosher"]))
    store.save_recipe("priya", {"title": "Bowl", "ingredient_amounts": {"rice": (1, "cup")}})
    store.record_cooked("priya", {"title": "Bowl"}, servings=2)
    store.rate_recipe("priya", "Bowl", "loved", ["Too spicy"])
    store.add_shopping_items("priya", [ShoppingItemCreate(name="Milk", quantity=1, unit="cup"),
                                       ShoppingItemCreate(name="milk", quantity=4, unit="tbsp")])
    [milk] = store.list_shopping("priya")
    store.set_shopping_checked("priya", milk.id, True)
    assert store.move_checked_to_pantry("priya") == ["Milk"]
    store.add_diet_report("priya", "Bowl", "Soy sauce", "Gluten-free")
    assert [r.ingredient for r in store.list_diet_reports("open")] == ["soy sauce"]
    store.resolve_diet_report(store.list_diet_reports(None)[0].id)
    assert store.list_diet_reports("open") == []
    store.acknowledge_label("priya", "Soy sauce")
    store.save_ingredient_labels({"soy sauce": {"non_vegetarian": "no", "non_vegan": "no", "contains_peanut": "no",
                                                "contains_gluten": "disputed"}})
    store.count_label_use(["soy sauce"])
    assert store.list_ingredient_labels("soy")[0]["use_count"] == 1
    exported = store.export_user("priya")
    assert exported["preferences"]["needs"] == ["Kosher"] and exported["ratings"][0]["tags"] == ["Too spicy"]
    store.delete_user("priya")
    assert store.list_diet_reports(None) == []
