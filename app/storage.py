"""Storage for profiles, pantries, and preferences: SQLite locally, Postgres (Supabase) when deployed.

All SQL lives here. Both the FastAPI backend and the Streamlit UI call PantryStore,
so they apply the same rules to the same database. See docs/ARCHITECTURE.md.

Set CHEFNOVA_DATABASE_URL to a Postgres connection string to use Postgres. Otherwise
the store uses the SQLite file at CHEFNOVA_DB_PATH, or data/chefnova.db.

Every operation runs in its own short transaction, so a store can be shared
between threads, and between the UI and API processes.
"""

import atexit
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

from app.recipe_recommendations import normalize_name
from app.storage_models import (
    DEFAULT_PREFERENCES,
    DietReport,
    PantryItem,
    PantryItemCreate,
    PantryItemUpdate,
    PantryRecord,
    Preferences,
    PreferencesUpdate,
    ProductCheck,
    Rating,
    SavedRecipe,
    ShoppingItem,
    ShoppingItemCreate,
    User,
    normalize_username,
)
from app.units import clean_unit, convert

_APP_DIR = Path(__file__).resolve().parent

# The UI also loads this file, through the receipt extractor. Loading it here keeps the
# API on the same database when CHEFNOVA_DB_PATH is set in .env.
load_dotenv(_APP_DIR / ".env")

# Anchored to the repo, not the working directory, so the UI and API always find the same file.
DEFAULT_DB_PATH = _APP_DIR.parent / "data" / "chefnova.db"
BUSY_TIMEOUT_SECONDS = 10
DATABASE_URL_ENV = "CHEFNOVA_DATABASE_URL"
_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
# The same text timestamp format, so both backends store identical values.
_PG_NOW = """to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')"""
# Any fixed number; Postgres writers and migrations take this lock, like SQLite's BEGIN IMMEDIATE.
_PG_LOCK_ID = 492_2026


# One answer per field: "yes" (breaks it), "no", or "disputed" (depends on brand or recipe).
LABEL_FIELDS = ("non_vegetarian", "non_vegan", "contains_peanut")
# Fields added for more dietary needs. Older saved labels lack them, so they may be NULL; a name
# missing a field that a user's limits need is labelled again (only the missing fields are filled).
EXTRA_LABEL_FIELDS = (
    "contains_gluten", "contains_dairy", "contains_pork", "contains_shellfish", "contains_alcohol", "high_sodium",
)
ALL_LABEL_FIELDS = LABEL_FIELDS + EXTRA_LABEL_FIELDS
LABEL_VALUES = ("yes", "no", "disputed")
TOKEN_PURPOSES = ("verify_email", "reset_password")
RATINGS = ("loved", "okay", "disliked")
# Five wrong passwords lock a username (existing or not) for 15 minutes.
MAX_LOGIN_FAILURES = 5
LOCKOUT_MINUTES = 15


class StorageError(Exception):
    """A storage rule was broken or the database cannot be used."""


class UserNotFoundError(StorageError):
    pass


class ItemNotFoundError(StorageError):
    pass


class AccountExistsError(StorageError):
    pass


class DuplicateItemError(StorageError):
    pass


class LoginLockedError(StorageError):
    """Too many wrong passwords for this username. `minutes` is how long until it opens again."""

    def __init__(self, minutes: int):
        super().__init__(f"Too many sign-in attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.")
        self.minutes = minutes


class TokenError(StorageError):
    """A verification or reset code is wrong, used, or expired."""


def _label_column(field: str, now: str) -> str:
    return f"ALTER TABLE ingredient_labels ADD COLUMN {field} TEXT CHECK ({field} IS NULL OR {field} IN ('yes', 'no', 'disputed'))"


def _end_user_tables(pk: str, ref: str, real: str, now: str) -> tuple[str, ...]:
    """Migration 4, written once for both databases: pk/ref/real/now are the dialect's spellings."""
    strict = " STRICT" if "AUTOINCREMENT" in pk else ""
    return (
        "ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN onboarded INTEGER NOT NULL DEFAULT 0",
        # Accounts that existed before onboarding was added have already set themselves up.
        "UPDATE users SET onboarded = 1",
        "ALTER TABLE user_preferences ADD COLUMN needs TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE pantry_items ADD COLUMN expires_on TEXT",
        *(_label_column(field, now) for field in EXTRA_LABEL_FIELDS),
        "ALTER TABLE ingredient_labels ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0",
        # Keyed by the normalized username typed, whether or not it exists, so a lockout reveals nothing.
        f"""
        CREATE TABLE login_attempts (
            username TEXT PRIMARY KEY,
            failures INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT
        ){strict}
        """,
        f"""
        CREATE TABLE auth_tokens (
            id {pk},
            user_id {ref},
            purpose TEXT NOT NULL CHECK (purpose IN ('verify_email', 'reset_password')),
            token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT ({now}),
            expires_at TEXT NOT NULL,
            used_at TEXT
        ){strict}
        """,
        f"""
        CREATE TABLE receipt_uploads (
            id {pk},
            user_id {ref},
            fingerprint TEXT NOT NULL,
            added_at TEXT NOT NULL DEFAULT ({now}),
            UNIQUE (user_id, fingerprint)
        ){strict}
        """,
        f"""
        CREATE TABLE saved_recipes (
            id {pk},
            user_id {ref},
            recipe_key TEXT NOT NULL,
            title TEXT NOT NULL,
            recipe_json TEXT NOT NULL,
            saved_at TEXT NOT NULL DEFAULT ({now}),
            UNIQUE (user_id, recipe_key)
        ){strict}
        """,
        f"""
        CREATE TABLE cooked_recipes (
            id {pk},
            user_id {ref},
            recipe_key TEXT NOT NULL,
            title TEXT NOT NULL,
            recipe_json TEXT NOT NULL,
            servings {real},
            cooked_at TEXT NOT NULL DEFAULT ({now})
        ){strict}
        """,
        f"""
        CREATE TABLE recipe_ratings (
            user_id {ref},
            recipe_key TEXT NOT NULL,
            title TEXT NOT NULL,
            rating TEXT NOT NULL CHECK (rating IN ('loved', 'okay', 'disliked')),
            tags TEXT NOT NULL DEFAULT '',
            rated_at TEXT NOT NULL DEFAULT ({now}),
            PRIMARY KEY (user_id, recipe_key)
        ){strict}
        """,
        f"""
        CREATE TABLE shopping_items (
            id {pk},
            user_id {ref},
            name TEXT NOT NULL CHECK (length(name) > 0),
            normalized_name TEXT NOT NULL,
            quantity {real} CHECK (quantity IS NULL OR quantity >= 0),
            unit TEXT NOT NULL DEFAULT '',
            normalized_unit TEXT NOT NULL DEFAULT '',
            checked INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ({now}),
            UNIQUE (user_id, normalized_name, normalized_unit)
        ){strict}
        """,
        f"""
        CREATE TABLE diet_reports (
            id {pk},
            user_id {ref},
            recipe_title TEXT NOT NULL,
            ingredient TEXT NOT NULL,
            rule TEXT NOT NULL,
            comment TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
            created_at TEXT NOT NULL DEFAULT ({now})
        ){strict}
        """,
        # "I checked the brand I buy": a disputed ingredient stops warning this one user.
        f"""
        CREATE TABLE label_acknowledgements (
            user_id {ref},
            name TEXT NOT NULL,
            PRIMARY KEY (user_id, name)
        ){strict}
        """,
    )


def _kitchen_tables(ref: str, real: str, now: str) -> tuple[str, ...]:
    """Extension 2: what groceries cost, what a cooked meal cost, and package labels a user checked."""
    strict = " STRICT" if "INTEGER" in ref else ""
    return (
        # Price per one of the row's own unit, from the receipt or typed by the user. NULL = unknown.
        f"ALTER TABLE pantry_items ADD COLUMN unit_cost {real} CHECK (unit_cost IS NULL OR unit_cost >= 0)",
        f"ALTER TABLE cooked_recipes ADD COLUMN cost {real}",
        # One user's reading of the package they buy. It overrides the shared label for that user only.
        f"""
        CREATE TABLE product_checks (
            user_id {ref},
            name TEXT NOT NULL CHECK (length(name) > 0),
            labels TEXT NOT NULL,
            evidence TEXT NOT NULL DEFAULT '',
            product TEXT NOT NULL DEFAULT '',
            checked_at TEXT NOT NULL DEFAULT ({now}),
            PRIMARY KEY (user_id, name)
        ){strict}
        """,
    )


# Each entry upgrades the schema by one version. Add new entries. Never edit one that has
# shipped, because existing databases have already applied it.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        f"""
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT ({_NOW})
        ) STRICT
        """,
        # AUTOINCREMENT keeps a deleted item's id from being reused, so a client
        # holding an old id cannot edit a different ingredient by accident.
        f"""
        CREATE TABLE pantry_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL CHECK (length(name) > 0),
            normalized_name TEXT NOT NULL,
            quantity REAL NOT NULL CHECK (quantity >= 0),
            unit TEXT NOT NULL CHECK (length(unit) > 0),
            normalized_unit TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT ({_NOW}),
            updated_at TEXT NOT NULL DEFAULT ({_NOW}),
            UNIQUE (user_id, normalized_name, normalized_unit)
        ) STRICT
        """,
        f"""
        CREATE TABLE user_preferences (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            diet TEXT NOT NULL,
            cuisine TEXT NOT NULL,
            max_minutes INTEGER CHECK (max_minutes IS NULL OR max_minutes > 0),
            priority TEXT NOT NULL,
            high_protein INTEGER NOT NULL CHECK (high_protein IN (0, 1)),
            updated_at TEXT NOT NULL DEFAULT ({_NOW})
        ) STRICT
        """,
        """
        CREATE TABLE dietary_restrictions (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            term TEXT NOT NULL CHECK (length(term) > 0),
            normalized_term TEXT NOT NULL,
            UNIQUE (user_id, normalized_term)
        ) STRICT
        """,
    ),
    # Email/password accounts. NULL means the profile has no password (Google or older profiles).
    (
        "ALTER TABLE users ADD COLUMN password_hash TEXT",
        "ALTER TABLE users ADD COLUMN email TEXT",
        # SQLite cannot add a UNIQUE column, so the index enforces it. NULLs (Google accounts) may repeat.
        "CREATE UNIQUE INDEX users_email ON users (email)",
    ),
    # Diet labels per ingredient name, shared by all users: an LLM labels a name once, code enforces it.
    (
        f"""
        CREATE TABLE ingredient_labels (
            name TEXT PRIMARY KEY CHECK (length(name) > 0),
            non_vegetarian TEXT NOT NULL CHECK (non_vegetarian IN ('yes', 'no', 'disputed')),
            non_vegan TEXT NOT NULL CHECK (non_vegan IN ('yes', 'no', 'disputed')),
            contains_peanut TEXT NOT NULL CHECK (contains_peanut IN ('yes', 'no', 'disputed')),
            source TEXT NOT NULL CHECK (source IN ('llm', 'human')),
            model TEXT,
            labeled_at TEXT NOT NULL DEFAULT ({_NOW})
        ) STRICT
        """,
    ),
)

_NEW_TABLES = ("login_attempts", "auth_tokens", "receipt_uploads", "saved_recipes", "cooked_recipes",
               "recipe_ratings", "shopping_items", "diet_reports", "label_acknowledgements")

# Additive migrations, tracked apart from the core version above (PRAGMA user_version / chefnova_schema).
#
# They only add tables and nullable or defaulted columns, so code that knows only the core migrations
# keeps working on an extended database: it still sees core version 3, never reads the new columns, and
# its inserts get the defaults. That keeps a deployed older build running while a newer build shares
# its database, and makes rolling back a deploy safe. Never edit an entry that has shipped; add one.
EXTENSIONS: tuple[tuple[str, ...], ...] = (
    # End-user features: account recovery, lockout, onboarding, expiry, saved/cooked recipes,
    # ratings, shopping list, diet reports, and more dietary needs.
    _end_user_tables(
        pk="INTEGER PRIMARY KEY AUTOINCREMENT",
        ref="INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE",
        real="REAL",
        now=_NOW,
    ),
    # Grocery prices and meal cost; package labels checked by the user.
    _kitchen_tables(ref="INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE", real="REAL", now=_NOW),
)
_EXTENSION_TABLE = "chefnova_extensions"

# The same schema for Postgres, one entry per entry in MIGRATIONS. Add both together.
PG_MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        f"""
        CREATE TABLE users (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT ({_PG_NOW})
        )
        """,
        # An identity sequence never reuses a number, like SQLite's AUTOINCREMENT.
        f"""
        CREATE TABLE pantry_items (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL CHECK (length(name) > 0),
            normalized_name TEXT NOT NULL,
            quantity DOUBLE PRECISION NOT NULL CHECK (quantity >= 0),
            unit TEXT NOT NULL CHECK (length(unit) > 0),
            normalized_unit TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT ({_PG_NOW}),
            updated_at TEXT NOT NULL DEFAULT ({_PG_NOW}),
            UNIQUE (user_id, normalized_name, normalized_unit)
        )
        """,
        f"""
        CREATE TABLE user_preferences (
            user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            diet TEXT NOT NULL,
            cuisine TEXT NOT NULL,
            max_minutes INTEGER CHECK (max_minutes IS NULL OR max_minutes > 0),
            priority TEXT NOT NULL,
            high_protein INTEGER NOT NULL CHECK (high_protein IN (0, 1)),
            updated_at TEXT NOT NULL DEFAULT ({_PG_NOW})
        )
        """,
        """
        CREATE TABLE dietary_restrictions (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            term TEXT NOT NULL CHECK (length(term) > 0),
            normalized_term TEXT NOT NULL,
            UNIQUE (user_id, normalized_term)
        )
        """,
        # Supabase publishes tables in the public schema through its REST API. Row-level security
        # with no policies closes that door; the app connects as the table owner, which RLS does not limit.
        *(
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"
            for table in ("users", "pantry_items", "user_preferences", "dietary_restrictions")
        ),
    ),
    (
        "ALTER TABLE users ADD COLUMN password_hash TEXT",
        "ALTER TABLE users ADD COLUMN email TEXT",
        "CREATE UNIQUE INDEX users_email ON users (email)",
    ),
    (
        f"""
        CREATE TABLE ingredient_labels (
            name TEXT PRIMARY KEY CHECK (length(name) > 0),
            non_vegetarian TEXT NOT NULL CHECK (non_vegetarian IN ('yes', 'no', 'disputed')),
            non_vegan TEXT NOT NULL CHECK (non_vegan IN ('yes', 'no', 'disputed')),
            contains_peanut TEXT NOT NULL CHECK (contains_peanut IN ('yes', 'no', 'disputed')),
            source TEXT NOT NULL CHECK (source IN ('llm', 'human')),
            model TEXT,
            labeled_at TEXT NOT NULL DEFAULT ({_PG_NOW})
        )
        """,
        "ALTER TABLE ingredient_labels ENABLE ROW LEVEL SECURITY",
    ),
)
assert len(PG_MIGRATIONS) == len(MIGRATIONS), "Every SQLite migration needs a Postgres twin."

PG_EXTENSIONS: tuple[tuple[str, ...], ...] = (
    (
        *_end_user_tables(
            pk="BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY",
            ref="BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE",
            real="DOUBLE PRECISION",
            now=_PG_NOW,
        ),
        *(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" for table in _NEW_TABLES),
    ),
    (
        *_kitchen_tables(ref="BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE", real="DOUBLE PRECISION",
                         now=_PG_NOW),
        "ALTER TABLE product_checks ENABLE ROW LEVEL SECURITY",
    ),
)
assert len(PG_EXTENSIONS) == len(EXTENSIONS), "Every SQLite extension needs a Postgres twin."
# An early build of this branch stored the first extension as core version 4. Such a database is read
# as core version 3 plus extension 1, and its core number is set back to 3 for older code.
_EARLY_BUILD_CORE_VERSION = len(MIGRATIONS) + 1

# Profiles made by Google sign-in. A password account may not take a name in this space.
GOOGLE_PREFIX = "google-"
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
# scrypt cost settings (OWASP minimum: N=2^17, r=8, p=1). Stored with each hash so they can be raised later.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**17, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, maxmem=256 * 1024 * 1024
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def password_matches(password: str, stored: str) -> bool:
    _, n, r, p, salt, expected = stored.split("$")
    digest = hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), maxmem=256 * 1024 * 1024
    )
    return hmac.compare_digest(digest.hex(), expected)


# shortcut: shape check only, no confirmation email; add a verification link if email is used for resets.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(value: str) -> str:
    cleaned = str(value).strip().lower()
    if len(cleaned) > 254 or not _EMAIL_RE.fullmatch(cleaned):
        raise ValueError("Enter a valid email address, like name@example.com.")
    return cleaned


def check_new_password(password: str) -> None:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f"Passwords must be {MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters.")


def _utc_text(minutes: float = 0) -> str:
    """Now (plus minutes) in the stored timestamp format, which sorts as text."""
    moment = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _minutes_until(stamp: str) -> int:
    moment = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    seconds = (moment - datetime.now(timezone.utc)).total_seconds()
    return max(1, -int(-seconds // 60))


def _iso(value) -> str | None:
    if value in (None, ""):
        return None
    return value.isoformat() if isinstance(value, date) else str(value)


# Codes people type from an email: no 0/O or 1/I/L.
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
TOKEN_MINUTES = {"verify_email": 24 * 60, "reset_password": 30}
MAX_CODES_PER_HOUR = 3


def _new_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(CODE_LENGTH))


def _code_hash(code: str) -> str:
    cleaned = re.sub(r"[\s-]", "", str(code)).upper()
    return hashlib.sha256(cleaned.encode()).hexdigest()


def _merged_unit_cost(have: float, have_cost: float | None, added: float, added_in_row_unit: float,
                      added_cost: float | None) -> float | None:
    """Price per row unit after adding `added` (in its own unit, priced per that unit) to a row holding
    `have`. Both priced: the average weighted by amount. One priced: that price. Neither: unknown."""
    added_total = None if added_cost is None else added_cost * added
    added_per_row_unit = None if added_total is None or added_in_row_unit <= 0 else added_total / added_in_row_unit
    if have_cost is None or have <= 0:
        return None if added_per_row_unit is None else round(added_per_row_unit, 6)
    if added_per_row_unit is None:
        return have_cost
    return round((have * have_cost + added_total) / (have + added_in_row_unit), 6)


def _recipe_json(recipe: dict) -> str:
    """A recipe as stored: JSON-safe (amount tuples become lists) and without ranking-only fields."""
    def plain(value):
        if isinstance(value, dict):
            return {str(k): plain(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(v) for v in value]
        return value if isinstance(value, (str, int, float, bool)) or value is None else str(value)
    return json.dumps(plain(recipe), ensure_ascii=False)


def recipe_key(title: str) -> str:
    """One key per recipe title, so a saved or rated recipe is recognized when it is suggested again."""
    return re.sub(r"[^a-z0-9]+", " ", str(title).lower()).strip() or "untitled recipe"


def resolve_db_path() -> Path:
    override = os.getenv("CHEFNOVA_DB_PATH", "").strip()
    return Path(override).expanduser().resolve() if override else DEFAULT_DB_PATH


class _PostgresConnection:
    """psycopg behind the sqlite3 calls PantryStore makes, so the SQL above is written once."""

    def __init__(self, conn):
        self._conn = conn

    @staticmethod
    def _convert(sql: str, params: Iterable) -> tuple[str, tuple]:
        # Postgres has no 0/1 booleans, so pass Python bools as SQLite stores them.
        values = tuple(int(value) if isinstance(value, bool) else value for value in params)
        return sql.replace(_NOW, _PG_NOW).replace("?", "%s"), values

    def execute(self, sql: str, params: Iterable = ()):
        return self._conn.execute(*self._convert(sql, params))

    def executemany(self, sql: str, rows: Iterable[Iterable]) -> None:
        rows = [self._convert(sql, row)[1] for row in rows]
        with self._conn.cursor() as cursor:
            cursor.executemany(self._convert(sql, ())[0], rows)


_PG_POOLS: dict = {}
_PG_MIGRATED: set[str] = set()


def _postgres_pool(url: str):
    """One small pool per URL per process; opening a TLS connection to Supabase per query is slow."""
    if url not in _PG_POOLS:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        _PG_POOLS[url] = ConnectionPool(
            url,
            min_size=1,
            max_size=4,
            timeout=BUSY_TIMEOUT_SECONDS,
            # Supabase's pooler closes idle connections; check each one before use.
            check=ConnectionPool.check_connection,
            # prepare_threshold=None: Supabase's transaction pooler cannot keep prepared statements.
            kwargs={"row_factory": dict_row, "prepare_threshold": None, "connect_timeout": BUSY_TIMEOUT_SECONDS},
            open=True,
        )
        # Close before interpreter shutdown, or the pool's worker threads print errors on exit.
        atexit.register(_PG_POOLS[url].close)
    return _PG_POOLS[url]


class PantryStore:
    def __init__(self, path: str | Path | None = None, url: str | None = None):
        """An explicit path means SQLite. Otherwise CHEFNOVA_DATABASE_URL, if set, means Postgres."""
        self.url = url or (None if path is not None else os.getenv(DATABASE_URL_ENV, "").strip() or None)
        if self.url:
            self.path = None
        else:
            self.path = Path(path) if path is not None else resolve_db_path()
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    # ---------- Connections ----------
    @contextmanager
    def _transaction(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        """One transaction. Commits on success and rolls back on error.

        Writers take the write lock up front, so a read-then-write inside the block
        cannot race another writer.
        """
        if self.url:
            # Reads skip BEGIN/COMMIT: two of their four network round trips. Under Postgres's default
            # READ COMMITTED a transaction gave reads no extra consistency anyway.
            with self._postgres(write) as conn:
                if write:
                    conn.execute("SELECT pg_advisory_xact_lock(?)", (_PG_LOCK_ID,))
                yield conn
            return
        conn = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            # SQLite does not keep this setting between connections.
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    @contextmanager
    def _postgres(self, transaction: bool = True) -> Iterator[_PostgresConnection]:
        """A pooled connection, in one transaction unless transaction is False. Driver errors become
        StorageError, without the URL (it holds the password)."""
        import psycopg
        from psycopg_pool import PoolTimeout

        try:
            with _postgres_pool(self.url).connection() as conn:
                conn.autocommit = not transaction
                yield _PostgresConnection(conn)
        except (psycopg.Error, PoolTimeout) as exc:
            raise StorageError(f"The database could not complete the request ({type(exc).__name__}).") from exc

    def _migrate_postgres(self) -> None:
        latest = len(PG_MIGRATIONS)
        with self._postgres() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(?)", (_PG_LOCK_ID,))
            conn.execute("CREATE TABLE IF NOT EXISTS chefnova_schema (version INTEGER NOT NULL)")
            conn.execute("ALTER TABLE chefnova_schema ENABLE ROW LEVEL SECURITY")
            row = conn.execute("SELECT version FROM chefnova_schema").fetchone()
            version = row["version"] if row else 0
            early_build = version == _EARLY_BUILD_CORE_VERSION and self._is_early_build(conn, postgres=True)
            if early_build:
                version = latest
                conn.execute("UPDATE chefnova_schema SET version = ?", (latest,))
            if version > latest:
                raise StorageError(
                    f"The database uses schema version {version}, but this code only knows {latest}. Update the code."
                )
            for statements in PG_MIGRATIONS[version:]:
                for statement in statements:
                    conn.execute(statement)
            if row is None:
                conn.execute("INSERT INTO chefnova_schema (version) VALUES (?)", (latest,))
            elif version != latest:
                conn.execute("UPDATE chefnova_schema SET version = ?", (latest,))
            self._apply_extensions(conn, PG_EXTENSIONS, early_build, postgres=True)

    @staticmethod
    def _has_table(conn, name: str, postgres: bool = False) -> bool:
        if postgres:
            return conn.execute("SELECT to_regclass(?) IS NOT NULL AS found", (name,)).fetchone()["found"]
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None

    @classmethod
    def _is_early_build(cls, conn, postgres: bool = False) -> bool:
        """Core version 4 written by the early build: it has the extension's tables but no extension
        tracker. Any other version above the core is genuinely newer code and is refused."""
        return cls._has_table(conn, "saved_recipes", postgres) and not cls._has_table(conn, _EXTENSION_TABLE, postgres)

    @staticmethod
    def _apply_extensions(conn, extensions, early_build: bool, postgres: bool = False) -> None:
        """Run the additive extensions not applied yet. The caller holds the migration lock."""
        conn.execute(f"CREATE TABLE IF NOT EXISTS {_EXTENSION_TABLE} (version INTEGER NOT NULL)")
        if postgres:
            conn.execute(f"ALTER TABLE {_EXTENSION_TABLE} ENABLE ROW LEVEL SECURITY")
        row = conn.execute(f"SELECT version FROM {_EXTENSION_TABLE}").fetchone()
        done = row["version"] if row else (1 if early_build else 0)
        if done > len(extensions):
            raise StorageError(
                f"The database has extension version {done}, but this code only knows {len(extensions)}. Update the code."
            )
        for statements in extensions[done:]:
            for statement in statements:
                conn.execute(statement)
        if row is None:
            conn.execute(f"INSERT INTO {_EXTENSION_TABLE} (version) VALUES (?)", (len(extensions),))
        elif done != len(extensions):
            conn.execute(f"UPDATE {_EXTENSION_TABLE} SET version = ?", (len(extensions),))

    def _migrate(self) -> None:
        if self.url:
            # The UI builds a store on every rerun; check the remote schema once per process.
            if self.url not in _PG_MIGRATED:
                self._migrate_postgres()
                _PG_MIGRATED.add(self.url)
            return
        latest = len(MIGRATIONS)
        conn = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
        try:
            self._enable_wal(conn)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == latest and self._extensions_current(conn):
                return
            if version > latest and not (version == _EARLY_BUILD_CORE_VERSION and self._is_early_build(conn)):
                raise StorageError(
                    f"{self.path} uses schema version {version}, but this code only knows {latest}. "
                    "Update the code, or set CHEFNOVA_DB_PATH to a different file."
                )
            conn.execute("BEGIN IMMEDIATE")
            try:
                # Another process may have migrated while this one waited for the lock.
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                early_build = version == _EARLY_BUILD_CORE_VERSION and self._is_early_build(conn)
                if early_build:
                    version = latest
                    conn.execute(f"PRAGMA user_version = {latest}")
                for number, statements in enumerate(MIGRATIONS[version:], start=version + 1):
                    for statement in statements:
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {number}")
                conn.row_factory = sqlite3.Row
                self._apply_extensions(conn, EXTENSIONS, early_build)
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    @staticmethod
    def _extensions_current(conn: sqlite3.Connection) -> bool:
        """True when every extension is applied, checked without taking the write lock."""
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (_EXTENSION_TABLE,)
        ).fetchone()
        if not exists:
            return False
        row = conn.execute(f"SELECT version FROM {_EXTENSION_TABLE}").fetchone()
        return row is not None and row[0] == len(EXTENSIONS)

    @staticmethod
    def _enable_wal(conn: sqlite3.Connection) -> None:
        """WAL lets the UI read while the API writes. It only improves concurrency, so a failed switch is not fatal."""
        try:
            if conn.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError:
            pass

    # ---------- Profiles ----------
    def ensure_user(self, username: str, seed_items: Iterable[PantryItemCreate] = ()) -> tuple[User, bool]:
        """Return (user, created). seed_items are added only when the profile is new.

        Seeding is tied to profile creation, not to an empty pantry, so a user who
        deletes every item does not get the starter rows back.
        """
        name = normalize_username(username)
        with self._transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()
        if row is not None:
            return User.model_validate(dict(row)), False

        with self._transaction(write=True) as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()
            if row is not None:
                return User.model_validate(dict(row)), False
            return self._create_profile(conn, name, seed_items), True

    def create_account(
        self, username: str, email: str, password: str, seed_items: Iterable[PantryItemCreate] = ()
    ) -> User:
        """Make a username/password account with the same starting pantry and preferences as any new profile."""
        name = normalize_username(username)
        if name.startswith(GOOGLE_PREFIX):
            raise ValueError(f"Usernames may not start with '{GOOGLE_PREFIX}'.")
        email = normalize_email(email)
        check_new_password(password)
        password_hash = hash_password(password)  # Slow on purpose, so done before taking the write lock.
        with self._transaction(write=True) as conn:
            if conn.execute("SELECT 1 FROM users WHERE username = ?", (name,)).fetchone():
                raise AccountExistsError(f"The username '{name}' is taken.")
            if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                raise AccountExistsError("An account with that email already exists.")
            return self._create_profile(conn, name, seed_items, password_hash, email)

    def check_password(self, username: str, password: str) -> User | None:
        """The account if the password is right. None for a wrong password, unknown name, or Google profile.

        Raises LoginLockedError after MAX_LOGIN_FAILURES wrong tries for the same name, known or not,
        so the lockout cannot be used to learn which usernames exist.
        """
        try:
            name = normalize_username(username)
        except ValueError:
            return None
        with self._transaction() as conn:
            attempt = conn.execute("SELECT * FROM login_attempts WHERE username = ?", (name,)).fetchone()
            row = conn.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()
        if attempt is not None and attempt["locked_until"] and attempt["locked_until"] > _utc_text():
            raise LoginLockedError(_minutes_until(attempt["locked_until"]))
        ok = (row is not None and row["password_hash"] is not None
              and password_matches(password[:MAX_PASSWORD_LENGTH], row["password_hash"]))
        self._record_login(name, ok)
        return User.model_validate(dict(row)) if ok else None

    def _record_login(self, name: str, ok: bool) -> None:
        with self._transaction(write=True) as conn:
            if ok:
                conn.execute("DELETE FROM login_attempts WHERE username = ?", (name,))
                return
            row = conn.execute("SELECT failures FROM login_attempts WHERE username = ?", (name,)).fetchone()
            failures = (row["failures"] if row else 0) + 1
            locked = _utc_text(minutes=LOCKOUT_MINUTES) if failures >= MAX_LOGIN_FAILURES else None
            conn.execute(
                """
                INSERT INTO login_attempts (username, failures, locked_until) VALUES (?, ?, ?)
                ON CONFLICT (username) DO UPDATE SET failures = excluded.failures, locked_until = excluded.locked_until
                """,
                (name, 0 if locked else failures, locked),
            )

    def get_user(self, username: str) -> User:
        with self._transaction() as conn:
            user_id = self._user_id(conn, username)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return User.model_validate(dict(row))

    def delete_user(self, username: str) -> None:
        """Erase a profile. Everything it owns (pantry, preferences, recipes, list, reports) cascades."""
        with self._transaction(write=True) as conn:
            conn.execute("DELETE FROM users WHERE id = ?", (self._user_id(conn, username),))
            conn.execute("DELETE FROM login_attempts WHERE username = ?", (normalize_username(username),))

    # ---------- Pantry ----------
    def list_pantry(self, username: str) -> list[PantryItem]:
        with self._transaction() as conn:
            return self._list_pantry(conn, self._user_id(conn, username))

    def get_item(self, username: str, item_id: int) -> PantryItem:
        with self._transaction() as conn:
            return self._require_item(conn, self._user_id(conn, username), item_id)

    def add_item(self, username: str, item: PantryItemCreate) -> tuple[PantryItem, bool]:
        """Return (item, created). The same name and unit add to the existing row."""
        with self._transaction(write=True) as conn:
            return self._add_or_merge(conn, self._user_id(conn, username), item)

    def add_items(self, username: str, items: Iterable[PantryItemCreate]) -> list[PantryItem]:
        """Add several items in one transaction. If one fails, none are saved."""
        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            return [self._add_or_merge(conn, user_id, item)[0] for item in items]

    def update_item(self, username: str, item_id: int, changes: PantryItemUpdate) -> PantryItem:
        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            current = self._require_item(conn, user_id, item_id)
            fields = changes.model_dump(exclude_unset=True)
            name = fields.get("name", current.name)
            quantity = fields.get("quantity", current.quantity)
            unit = fields.get("unit", current.unit)
            expires = _iso(fields["expires_on"]) if "expires_on" in fields else current.expires_on
            if (name, quantity, unit, expires) == (current.name, current.quantity, current.unit, current.expires_on):
                return current

            clash = conn.execute(
                """
                SELECT id FROM pantry_items
                WHERE user_id = ? AND normalized_name = ? AND normalized_unit = ? AND id != ?
                """,
                (user_id, normalize_name(name), normalize_name(unit), item_id),
            ).fetchone()
            if clash is not None:
                raise DuplicateItemError(
                    f"The pantry already has {name} measured in {unit} (item {clash['id']}). "
                    "Change that item instead, or delete one of them."
                )
            conn.execute(
                f"""
                UPDATE pantry_items
                SET name = ?, normalized_name = ?, quantity = ?, unit = ?, normalized_unit = ?, expires_on = ?,
                    updated_at = {_NOW}
                WHERE id = ?
                """,
                (name, normalize_name(name), quantity, unit, normalize_name(unit), expires, item_id),
            )
            return self._require_item(conn, user_id, item_id)

    def delete_item(self, username: str, item_id: int) -> None:
        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            self._require_item(conn, user_id, item_id)
            conn.execute("DELETE FROM pantry_items WHERE id = ?", (item_id,))

    def replace_pantry(self, username: str, items: Iterable[PantryItemCreate]) -> list[PantryItem]:
        """Make the pantry match items exactly, in one transaction.

        Rows in items that share a name and unit are added together. A row that is
        kept keeps its id and created_at, so only real changes touch the database.
        """
        wanted: dict[tuple[str, str], PantryItemCreate] = {}
        for item in items:
            key = (normalize_name(item.name), normalize_name(item.unit))
            if key in wanted:
                total = round(wanted[key].quantity + item.quantity, 6)
                wanted[key] = wanted[key].model_copy(update={"quantity": total})
            else:
                wanted[key] = item

        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            existing = {
                (row["normalized_name"], row["normalized_unit"]): row
                for row in conn.execute("SELECT * FROM pantry_items WHERE user_id = ?", (user_id,))
            }
            for key, row in existing.items():
                if key not in wanted:
                    conn.execute("DELETE FROM pantry_items WHERE id = ?", (row["id"],))
            for key, item in wanted.items():
                row = existing.get(key)
                if row is None:
                    self._insert_item(conn, user_id, item)
                elif (row["name"], row["quantity"], row["unit"], row["expires_on"], row["unit_cost"]) != (
                    item.name, item.quantity, item.unit, _iso(item.expires_on), item.unit_cost
                ):
                    conn.execute(
                        f"""UPDATE pantry_items SET name = ?, quantity = ?, unit = ?, expires_on = ?, unit_cost = ?,
                        updated_at = {_NOW} WHERE id = ?""",
                        (item.name, item.quantity, item.unit, _iso(item.expires_on), item.unit_cost, row["id"]),
                    )
            return self._list_pantry(conn, user_id)

    # ---------- Preferences ----------
    def get_preferences(self, username: str) -> Preferences:
        with self._transaction() as conn:
            return self._read_preferences(conn, self._user_id(conn, username))

    def update_preferences(self, username: str, changes: PreferencesUpdate) -> Preferences:
        fields = changes.model_dump(exclude_unset=True)
        restrictions = fields.pop("dietary_restrictions", None)
        if "needs" in fields:
            fields["needs"] = ",".join(dict.fromkeys(fields["needs"]))
        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            if fields:
                # Column names come from the model's fixed field list, never from the request.
                assignments = ", ".join(f"{column} = ?" for column in fields)
                conn.execute(
                    f"UPDATE user_preferences SET {assignments}, updated_at = {_NOW} WHERE user_id = ?",
                    (*fields.values(), user_id),
                )
            if restrictions is not None:
                conn.execute("DELETE FROM dietary_restrictions WHERE user_id = ?", (user_id,))
                conn.executemany(
                    """
                    INSERT INTO dietary_restrictions (user_id, term, normalized_term) VALUES (?, ?, ?)
                    ON CONFLICT (user_id, normalized_term) DO NOTHING
                    """,
                    [(user_id, term, normalize_name(term)) for term in restrictions],
                )
                conn.execute(f"UPDATE user_preferences SET updated_at = {_NOW} WHERE user_id = ?", (user_id,))
            return self._read_preferences(conn, user_id)

    # ---------- Ingredient labels (shared, not per user) ----------
    def get_ingredient_labels(self, names: Iterable[str]) -> dict[str, dict[str, str]]:
        """Saved labels by normalized name. Names never labelled are absent, and so is any field
        a saved label does not have yet (labels saved before a field existed)."""
        keys = sorted({normalize_name(name) for name in names if str(name).strip()})
        if not keys:
            return {}
        found = {}
        with self._transaction() as conn:
            # Chunks stay under SQLite's limit on query parameters.
            for start in range(0, len(keys), 500):
                chunk = keys[start:start + 500]
                rows = conn.execute(
                    f"SELECT * FROM ingredient_labels WHERE name IN ({', '.join('?' * len(chunk))})", chunk
                ).fetchall()
                found.update({
                    row["name"]: {field: row[field] for field in ALL_LABEL_FIELDS if row[field] is not None}
                    for row in rows
                })
        return found

    def save_ingredient_labels(self, labels: dict[str, dict[str, str]], source: str = "llm",
                               model: str | None = None) -> None:
        """Insert or refresh labels.

        A human label overwrites every field it gives. A model label replaces an older model label but only
        fills empty fields of a human one, so a model never overrides a person.
        """
        rows = []
        for name, label in labels.items():
            if not str(name).strip():
                continue
            if any(label.get(field) not in LABEL_VALUES for field in LABEL_FIELDS):
                raise ValueError(f"Label for {name!r} needs {', '.join(LABEL_FIELDS)}.")
            values = [label.get(field) if label.get(field) in LABEL_VALUES else None for field in ALL_LABEL_FIELDS]
            rows.append((normalize_name(name), *values, source, model))
        if not rows:
            return
        if source == "human":
            assign = ", ".join(f"{field} = COALESCE(excluded.{field}, ingredient_labels.{field})"
                               for field in ALL_LABEL_FIELDS)
            assign += ", source = 'human', model = excluded.model"
        else:
            # On a human row a model only fills empty fields; on a model row a newer model answer wins.
            assign = ", ".join(
                f"{field} = CASE WHEN ingredient_labels.source = 'human' "
                f"THEN COALESCE(ingredient_labels.{field}, excluded.{field}) "
                f"ELSE COALESCE(excluded.{field}, ingredient_labels.{field}) END"
                for field in ALL_LABEL_FIELDS
            )
            assign += ", model = CASE WHEN ingredient_labels.source = 'human' THEN ingredient_labels.model ELSE excluded.model END"
        with self._transaction(write=True) as conn:
            conn.executemany(
                f"""
                INSERT INTO ingredient_labels (name, {', '.join(ALL_LABEL_FIELDS)}, source, model)
                VALUES ({', '.join('?' * (len(ALL_LABEL_FIELDS) + 3))})
                ON CONFLICT (name) DO UPDATE SET {assign}, labeled_at = {_NOW}
                """,
                rows,
            )

    def count_label_use(self, names: Iterable[str]) -> None:
        """Count how many recipe checks used each name, so reviewers start with the names that decide most."""
        keys = sorted({normalize_name(name) for name in names if str(name).strip()})
        if not keys:
            return
        with self._transaction(write=True) as conn:
            for start in range(0, len(keys), 500):
                chunk = keys[start:start + 500]
                conn.execute(
                    f"UPDATE ingredient_labels SET use_count = use_count + 1 WHERE name IN ({', '.join('?' * len(chunk))})",
                    chunk,
                )

    def list_ingredient_labels(self, search: str = "", limit: int = 200) -> list[dict]:
        """Labels for the review screen, most used first."""
        pattern = f"%{normalize_name(search)}%" if search.strip() else "%"
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM ingredient_labels WHERE name LIKE ? ORDER BY use_count DESC, name LIMIT ?",
                (pattern, int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    # ---------- Account recovery and setup ----------
    def get_account(self, username: str) -> dict:
        """What the account screen shows. The password hash never leaves the store."""
        with self._transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (self._user_id(conn, username),)).fetchone()
        return {
            "username": row["username"], "email": row["email"], "email_verified": bool(row["email_verified"]),
            "has_password": row["password_hash"] is not None, "onboarded": bool(row["onboarded"]),
            "created_at": row["created_at"],
        }

    def set_onboarded(self, username: str) -> None:
        with self._transaction(write=True) as conn:
            conn.execute("UPDATE users SET onboarded = 1 WHERE id = ?", (self._user_id(conn, username),))

    def issue_code(self, purpose: str, *, username: str | None = None, email: str | None = None) -> tuple[str, str] | None:
        """A one-time code for verify_email (by username) or reset_password (by email).

        Returns (code, email to send it to), or None when there is no such password account, so the
        caller can show the same message either way. At most MAX_CODES_PER_HOUR per account and purpose.
        """
        if purpose not in TOKEN_PURPOSES:
            raise ValueError(f"Unknown code purpose: {purpose}")
        with self._transaction(write=True) as conn:
            if username is not None:
                row = conn.execute("SELECT * FROM users WHERE username = ?", (normalize_username(username),)).fetchone()
            else:
                try:
                    row = conn.execute("SELECT * FROM users WHERE email = ?", (normalize_email(email),)).fetchone()
                except ValueError:
                    row = None
            if row is None or not row["email"] or row["password_hash"] is None:
                return None
            recent = conn.execute(
                "SELECT COUNT(*) AS n FROM auth_tokens WHERE user_id = ? AND purpose = ? AND created_at > ?",
                (row["id"], purpose, _utc_text(minutes=-60)),
            ).fetchone()["n"]
            if recent >= MAX_CODES_PER_HOUR:
                raise TokenError("Too many codes were sent in the last hour. Use the latest one, or wait an hour.")
            # A new code replaces any older unused one.
            conn.execute(
                f"UPDATE auth_tokens SET used_at = {_NOW} WHERE user_id = ? AND purpose = ? AND used_at IS NULL",
                (row["id"], purpose),
            )
            code = _new_code()
            conn.execute(
                "INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at) VALUES (?, ?, ?, ?)",
                (row["id"], purpose, _code_hash(code), _utc_text(minutes=TOKEN_MINUTES[purpose])),
            )
            return code, row["email"]

    def _use_code(self, conn, user_id: int, purpose: str, code: str) -> None:
        token = conn.execute(
            "SELECT * FROM auth_tokens WHERE user_id = ? AND purpose = ? AND token_hash = ?",
            (user_id, purpose, _code_hash(code)),
        ).fetchone()
        if token is None or token["used_at"] is not None or token["expires_at"] <= _utc_text():
            raise TokenError("That code is wrong or has expired. Ask for a new one.")
        conn.execute(f"UPDATE auth_tokens SET used_at = {_NOW} WHERE id = ?", (token["id"],))

    def verify_email(self, username: str, code: str) -> None:
        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            self._use_code(conn, user_id, "verify_email", code)
            conn.execute("UPDATE users SET email_verified = 1 WHERE id = ?", (user_id,))

    def reset_password(self, email: str, code: str, new_password: str) -> User:
        """Set a new password with an emailed code. Wrong guesses count toward the account's lockout."""
        check_new_password(new_password)
        password_hash = hash_password(new_password)
        try:
            email = normalize_email(email)
        except ValueError as exc:
            raise TokenError("That code is wrong or has expired. Ask for a new one.") from exc
        with self._transaction(write=True) as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if row is None:
                raise TokenError("That code is wrong or has expired. Ask for a new one.")
            attempt = conn.execute("SELECT * FROM login_attempts WHERE username = ?", (row["username"],)).fetchone()
            if attempt is not None and attempt["locked_until"] and attempt["locked_until"] > _utc_text():
                raise LoginLockedError(_minutes_until(attempt["locked_until"]))
        try:
            with self._transaction(write=True) as conn:
                self._use_code(conn, row["id"], "reset_password", code)
                # The code came through the email, so the address is now proven.
                conn.execute("UPDATE users SET password_hash = ?, email_verified = 1 WHERE id = ?",
                             (password_hash, row["id"]))
        except TokenError:
            self._record_login(row["username"], False)
            raise
        self._record_login(row["username"], True)
        return self.get_user(row["username"])

    def change_password(self, username: str, current: str, new_password: str) -> None:
        check_new_password(new_password)
        if self.check_password(username, current) is None:
            raise ValueError("The current password is wrong.")
        password_hash = hash_password(new_password)
        with self._transaction(write=True) as conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, self._user_id(conn, username)))

    # ---------- Pantry upkeep ----------
    def consume(self, username: str, uses: Iterable[tuple[str, str, float]]) -> list[PantryItem]:
        """Take cooked amounts out of the pantry: (name, unit, amount) each, in that row's own unit when it
        converts. A row that reaches zero is removed. Names not in the pantry are skipped."""
        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            for name, unit, amount in uses:
                if not amount or amount <= 0:
                    continue
                rows = conn.execute(
                    "SELECT id, quantity, unit FROM pantry_items WHERE user_id = ? AND normalized_name = ? ORDER BY id",
                    (user_id, normalize_name(name)),
                ).fetchall()
                left = float(amount)
                for row in rows:
                    if left <= 1e-9:
                        break
                    in_row_unit = convert(left, unit, row["unit"])
                    if in_row_unit is None:
                        continue
                    remaining = round(row["quantity"] - in_row_unit, 6)
                    if remaining <= 1e-9:
                        conn.execute("DELETE FROM pantry_items WHERE id = ?", (row["id"],))
                        left = convert(-remaining, row["unit"], unit) or 0.0
                    else:
                        conn.execute(f"UPDATE pantry_items SET quantity = ?, updated_at = {_NOW} WHERE id = ?",
                                     (remaining, row["id"]))
                        left = 0.0
            return self._list_pantry(conn, user_id)

    def receipt_added_at(self, username: str, fingerprints: Iterable[str]) -> str | None:
        """When a receipt with any of these fingerprints was added before, or None."""
        prints = [fp for fp in fingerprints if fp]
        if not prints:
            return None
        with self._transaction() as conn:
            row = conn.execute(
                f"""SELECT MIN(added_at) AS first_added FROM receipt_uploads
                WHERE user_id = ? AND fingerprint IN ({', '.join('?' * len(prints))})""",
                (self._user_id(conn, username), *prints),
            ).fetchone()
        return row["first_added"] if row else None

    def record_receipt(self, username: str, fingerprints: Iterable[str]) -> None:
        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            conn.executemany(
                "INSERT INTO receipt_uploads (user_id, fingerprint) VALUES (?, ?) ON CONFLICT (user_id, fingerprint) DO NOTHING",
                [(user_id, fp) for fp in fingerprints if fp],
            )

    # ---------- Recipes: saved, cooked, rated ----------
    def save_recipe(self, username: str, recipe: dict) -> None:
        title = str(recipe.get("title") or "Untitled recipe")
        with self._transaction(write=True) as conn:
            conn.execute(
                f"""
                INSERT INTO saved_recipes (user_id, recipe_key, title, recipe_json) VALUES (?, ?, ?, ?)
                ON CONFLICT (user_id, recipe_key) DO UPDATE SET title = excluded.title,
                    recipe_json = excluded.recipe_json, saved_at = {_NOW}
                """,
                (self._user_id(conn, username), recipe_key(title), title, _recipe_json(recipe)),
            )

    def unsave_recipe(self, username: str, key: str) -> None:
        with self._transaction(write=True) as conn:
            conn.execute("DELETE FROM saved_recipes WHERE user_id = ? AND recipe_key = ?",
                         (self._user_id(conn, username), key))

    def list_saved_recipes(self, username: str) -> list[SavedRecipe]:
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM saved_recipes WHERE user_id = ? ORDER BY saved_at DESC, id DESC",
                (self._user_id(conn, username),),
            ).fetchall()
        return [SavedRecipe(recipe_key=r["recipe_key"], title=r["title"], recipe=json.loads(r["recipe_json"]),
                            at=r["saved_at"]) for r in rows]

    def record_cooked(self, username: str, recipe: dict, servings: float | None = None,
                      cost: float | None = None) -> None:
        """Log a cooked recipe. cost is what its pantry ingredients cost, when their prices are known."""
        title = str(recipe.get("title") or "Untitled recipe")
        with self._transaction(write=True) as conn:
            conn.execute(
                "INSERT INTO cooked_recipes (user_id, recipe_key, title, recipe_json, servings, cost) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (self._user_id(conn, username), recipe_key(title), title, _recipe_json(recipe), servings,
                 None if cost is None else round(float(cost), 2)),
            )

    def list_cooked(self, username: str, limit: int = 100) -> list[SavedRecipe]:
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM cooked_recipes WHERE user_id = ? ORDER BY cooked_at DESC, id DESC LIMIT ?",
                (self._user_id(conn, username), int(limit)),
            ).fetchall()
        return [SavedRecipe(recipe_key=r["recipe_key"], title=r["title"], recipe=json.loads(r["recipe_json"]),
                            at=r["cooked_at"], servings=r["servings"], cost=r["cost"]) for r in rows]

    def rate_recipe(self, username: str, title: str, rating: str, tags: Iterable[str] = ()) -> None:
        if rating not in RATINGS:
            raise ValueError(f"Rating must be one of {', '.join(RATINGS)}.")
        clean_tags = ",".join(dict.fromkeys(str(tag).strip().replace(",", " ") for tag in tags if str(tag).strip()))
        with self._transaction(write=True) as conn:
            conn.execute(
                f"""
                INSERT INTO recipe_ratings (user_id, recipe_key, title, rating, tags) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (user_id, recipe_key) DO UPDATE SET title = excluded.title, rating = excluded.rating,
                    tags = excluded.tags, rated_at = {_NOW}
                """,
                (self._user_id(conn, username), recipe_key(title), str(title), rating, clean_tags),
            )

    def list_ratings(self, username: str) -> list[Rating]:
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM recipe_ratings WHERE user_id = ? ORDER BY rated_at DESC",
                (self._user_id(conn, username),),
            ).fetchall()
        return [Rating(recipe_key=r["recipe_key"], title=r["title"], rating=r["rating"],
                       tags=[tag for tag in r["tags"].split(",") if tag], rated_at=r["rated_at"]) for r in rows]

    # ---------- Shopping list ----------
    def list_shopping(self, username: str) -> list[ShoppingItem]:
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM shopping_items WHERE user_id = ? ORDER BY checked, normalized_name",
                (self._user_id(conn, username),),
            ).fetchall()
        return [ShoppingItem(id=r["id"], name=r["name"], quantity=r["quantity"], unit=r["unit"],
                             checked=bool(r["checked"]), note=r["note"], created_at=r["created_at"]) for r in rows]

    def add_shopping_items(self, username: str, items: Iterable[ShoppingItemCreate]) -> list[ShoppingItem]:
        """Add items; the same name in a convertible unit adds to the existing line, and unchecks it."""
        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            for item in items:
                rows = conn.execute(
                    "SELECT * FROM shopping_items WHERE user_id = ? AND normalized_name = ?",
                    (user_id, normalize_name(item.name)),
                ).fetchall()
                target, amount = None, item.quantity
                for row in rows:
                    if row["normalized_unit"] == clean_unit(item.unit):
                        target = row
                        break
                    if item.quantity is not None and row["quantity"] is not None:
                        converted = convert(item.quantity, item.unit, row["unit"])
                        if converted is not None:
                            target, amount = row, converted
                            break
                if target is None:
                    conn.execute(
                        """INSERT INTO shopping_items (user_id, name, normalized_name, quantity, unit, normalized_unit, note)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (user_id, item.name, normalize_name(item.name), item.quantity, item.unit,
                         clean_unit(item.unit), item.note),
                    )
                    continue
                quantity = target["quantity"]
                if amount is not None:
                    quantity = round((quantity or 0) + amount, 6)
                note = "; ".join(dict.fromkeys(part for part in (target["note"], item.note) if part))
                conn.execute("UPDATE shopping_items SET quantity = ?, note = ?, checked = 0 WHERE id = ?",
                             (quantity, note[:200], target["id"]))
        return self.list_shopping(username)

    def set_shopping_checked(self, username: str, item_id: int, checked: bool) -> None:
        with self._transaction(write=True) as conn:
            conn.execute("UPDATE shopping_items SET checked = ? WHERE id = ? AND user_id = ?",
                         (int(checked), item_id, self._user_id(conn, username)))

    def delete_shopping_items(self, username: str, item_ids: Iterable[int]) -> None:
        ids = list(item_ids)
        if not ids:
            return
        with self._transaction(write=True) as conn:
            conn.execute(
                f"DELETE FROM shopping_items WHERE user_id = ? AND id IN ({', '.join('?' * len(ids))})",
                (self._user_id(conn, username), *ids),
            )

    def move_checked_to_pantry(self, username: str) -> list[str]:
        """Bought: every checked line goes into the pantry (1 count when no amount was listed) and off the list."""
        with self._transaction(write=True) as conn:
            user_id = self._user_id(conn, username)
            rows = conn.execute("SELECT * FROM shopping_items WHERE user_id = ? AND checked = 1",
                                (user_id,)).fetchall()
            for row in rows:
                quantity = row["quantity"] if row["quantity"] else 1
                self._add_or_merge(conn, user_id, PantryItemCreate(name=row["name"], quantity=float(quantity),
                                                                   unit=row["unit"] or "count"))
            conn.execute("DELETE FROM shopping_items WHERE user_id = ? AND checked = 1", (user_id,))
        return [row["name"] for row in rows]

    # ---------- Diet reports and per-user label checks ----------
    def add_diet_report(self, username: str, recipe_title: str, ingredient: str, rule: str, comment: str = "") -> None:
        with self._transaction(write=True) as conn:
            conn.execute(
                "INSERT INTO diet_reports (user_id, recipe_title, ingredient, rule, comment) VALUES (?, ?, ?, ?, ?)",
                (self._user_id(conn, username), str(recipe_title)[:200], normalize_name(ingredient)[:120],
                 str(rule)[:60], str(comment)[:1000]),
            )

    def list_diet_reports(self, status: str | None = "open") -> list[DietReport]:
        # Two fixed queries rather than "? IS NULL": Postgres cannot type a bare NULL parameter.
        where, params = ("WHERE r.status = ?", (status,)) if status is not None else ("", ())
        with self._transaction() as conn:
            rows = conn.execute(
                f"""SELECT r.*, u.username FROM diet_reports r JOIN users u ON u.id = r.user_id
                {where} ORDER BY r.created_at DESC, r.id DESC""",
                params,
            ).fetchall()
        return [DietReport.model_validate(dict(row)) for row in rows]

    def resolve_diet_report(self, report_id: int) -> None:
        with self._transaction(write=True) as conn:
            conn.execute("UPDATE diet_reports SET status = 'resolved' WHERE id = ?", (report_id,))

    def acknowledge_label(self, username: str, name: str) -> None:
        with self._transaction(write=True) as conn:
            conn.execute(
                "INSERT INTO label_acknowledgements (user_id, name) VALUES (?, ?) ON CONFLICT (user_id, name) DO NOTHING",
                (self._user_id(conn, username), normalize_name(name)),
            )

    def forget_acknowledgement(self, username: str, name: str) -> None:
        with self._transaction(write=True) as conn:
            conn.execute("DELETE FROM label_acknowledgements WHERE user_id = ? AND name = ?",
                         (self._user_id(conn, username), normalize_name(name)))

    def list_acknowledged(self, username: str) -> list[str]:
        with self._transaction() as conn:
            rows = conn.execute("SELECT name FROM label_acknowledgements WHERE user_id = ? ORDER BY name",
                                (self._user_id(conn, username),)).fetchall()
        return [row["name"] for row in rows]

    # ---------- Package labels the user checked ----------
    def save_product_check(self, username: str, name: str, labels: dict[str, str],
                           evidence: dict[str, str] | None = None, product: str = "") -> None:
        """The user's reading of a package's ingredient list. For this user only, it replaces the
        shared label of that ingredient name in every field it answers."""
        clean = {field: value for field, value in labels.items() if field in ALL_LABEL_FIELDS and value in LABEL_VALUES}
        if not clean:
            raise ValueError("A product check needs at least one yes, no, or disputed answer.")
        notes = {field: str(text)[:200] for field, text in (evidence or {}).items() if field in clean and text}
        with self._transaction(write=True) as conn:
            conn.execute(
                f"""
                INSERT INTO product_checks (user_id, name, labels, evidence, product) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (user_id, name) DO UPDATE SET labels = excluded.labels, evidence = excluded.evidence,
                    product = excluded.product, checked_at = {_NOW}
                """,
                (self._user_id(conn, username), normalize_name(name), json.dumps(clean, sort_keys=True),
                 json.dumps(notes, sort_keys=True), str(product or "")[:120]),
            )

    def list_product_checks(self, username: str) -> list[ProductCheck]:
        with self._transaction() as conn:
            rows = conn.execute("SELECT * FROM product_checks WHERE user_id = ? ORDER BY name",
                                (self._user_id(conn, username),)).fetchall()
        return [ProductCheck(name=r["name"], labels=json.loads(r["labels"]), evidence=json.loads(r["evidence"] or "{}"),
                             product=r["product"], checked_at=r["checked_at"]) for r in rows]

    def forget_product_check(self, username: str, name: str) -> None:
        with self._transaction(write=True) as conn:
            conn.execute("DELETE FROM product_checks WHERE user_id = ? AND name = ?",
                         (self._user_id(conn, username), normalize_name(name)))

    # ---------- Export ----------
    def export_user(self, username: str) -> dict:
        """Everything stored about one account, for the user to download. No password hash or codes."""
        account = self.get_account(username)
        account.pop("has_password", None)
        return {
            "account": account,
            "preferences": self.get_preferences(username).model_dump(),
            "pantry": [item.model_dump() for item in self.list_pantry(username)],
            "shopping_list": [item.model_dump() for item in self.list_shopping(username)],
            "saved_recipes": [item.model_dump() for item in self.list_saved_recipes(username)],
            "cooked_recipes": [item.model_dump() for item in self.list_cooked(username, limit=10_000)],
            "ratings": [item.model_dump() for item in self.list_ratings(username)],
            "checked_ingredient_labels": self.list_acknowledged(username),
            "checked_products": [check.model_dump() for check in self.list_product_checks(username)],
            "diet_reports": [report.model_dump(exclude={"username"}) for report in self.list_diet_reports(None)
                             if report.username == normalize_username(username)],
        }

    # ---------- Helpers that run inside an open transaction ----------
    def _create_profile(
        self,
        conn: sqlite3.Connection,
        name: str,
        seed_items: Iterable[PantryItemCreate],
        password_hash: str | None = None,
        email: str | None = None,
    ) -> User:
        user_id = conn.execute(
            "INSERT INTO users (username, password_hash, email) VALUES (?, ?, ?) RETURNING id",
            (name, password_hash, email),
        ).fetchone()["id"]
        columns = ("diet", "cuisine", "max_minutes", "priority", "high_protein")
        conn.execute(
            f"INSERT INTO user_preferences (user_id, {', '.join(columns)}) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, *(DEFAULT_PREFERENCES[column] for column in columns)),
        )
        for item in seed_items:
            self._add_or_merge(conn, user_id, item)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return User.model_validate(dict(row))

    @staticmethod
    def _user_id(conn: sqlite3.Connection, username: str) -> int:
        name = normalize_username(username)
        row = conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()
        if row is None:
            raise UserNotFoundError(f"No profile named '{name}'.")
        return row["id"]

    @staticmethod
    def _list_pantry(conn: sqlite3.Connection, user_id: int) -> list[PantryItem]:
        rows = conn.execute(
            "SELECT * FROM pantry_items WHERE user_id = ? ORDER BY normalized_name, normalized_unit",
            (user_id,),
        ).fetchall()
        return [PantryRecord.model_validate(dict(row)) for row in rows]

    @staticmethod
    def _require_item(conn: sqlite3.Connection, user_id: int, item_id: int) -> PantryItem:
        # Filtering on user_id keeps one profile from reaching another profile's rows by id.
        row = conn.execute(
            "SELECT * FROM pantry_items WHERE id = ? AND user_id = ?",
            (item_id, user_id),
        ).fetchone()
        if row is None:
            raise ItemNotFoundError(f"No pantry item with id {item_id}.")
        return PantryRecord.model_validate(dict(row))

    @staticmethod
    def _insert_item(conn: sqlite3.Connection, user_id: int, item: PantryItemCreate) -> int:
        return conn.execute(
            """
            INSERT INTO pantry_items (user_id, name, normalized_name, quantity, unit, normalized_unit, expires_on,
                                      unit_cost)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
            """,
            (user_id, item.name, normalize_name(item.name), item.quantity, item.unit, normalize_name(item.unit),
             _iso(getattr(item, "expires_on", None)), getattr(item, "unit_cost", None)),
        ).fetchone()["id"]

    def _add_or_merge(self, conn: sqlite3.Connection, user_id: int, item: PantryItemCreate) -> tuple[PantryItem, bool]:
        """Add to the row with the same name and unit, else to one whose unit converts (1 lb onto 200 g),
        else insert. A merged row keeps the earlier of the two expiry dates."""
        rows = conn.execute(
            "SELECT id, quantity, unit, normalized_unit, expires_on, unit_cost FROM pantry_items "
            "WHERE user_id = ? AND normalized_name = ?",
            (user_id, normalize_name(item.name)),
        ).fetchall()
        target, amount = None, item.quantity
        for row in rows:
            if row["normalized_unit"] == normalize_name(item.unit):
                target = row
                break
        if target is None:
            for row in rows:
                converted = convert(item.quantity, item.unit, row["unit"])
                if converted is not None:
                    target, amount = row, round(converted, 6)
                    break
        if target is None:
            item_id = self._insert_item(conn, user_id, item)
            return self._require_item(conn, user_id, item_id), True
        expires = min(filter(None, (target["expires_on"], _iso(getattr(item, "expires_on", None)))), default=None)
        cost = _merged_unit_cost(target["quantity"], target["unit_cost"], item.quantity, amount,
                                 getattr(item, "unit_cost", None))
        # ROUND keeps binary float noise out of the table, such as 0.1 + 0.2 = 0.30000000000000004.
        conn.execute(
            # The NUMERIC cast is a no-op for SQLite; Postgres only rounds NUMERIC to a number of places.
            f"""UPDATE pantry_items SET quantity = ROUND(CAST(quantity + ? AS NUMERIC), 6), expires_on = ?,
            unit_cost = ?, updated_at = {_NOW} WHERE id = ?""",
            (amount, expires, cost, target["id"]),
        )
        return self._require_item(conn, user_id, target["id"]), False

    @staticmethod
    def _read_preferences(conn: sqlite3.Connection, user_id: int) -> Preferences:
        row = conn.execute("SELECT * FROM user_preferences WHERE user_id = ?", (user_id,)).fetchone()
        terms = conn.execute(
            "SELECT term FROM dietary_restrictions WHERE user_id = ? ORDER BY id",
            (user_id,),
        ).fetchall()
        values = dict(row)
        values["needs"] = [need for need in (values.get("needs") or "").split(",") if need]
        return Preferences.model_validate({**values, "dietary_restrictions": [term["term"] for term in terms]})
