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
import os
import re
import secrets
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

from app.recipe_recommendations import normalize_name
from app.storage_models import (
    DEFAULT_PREFERENCES,
    PantryItem,
    PantryItemCreate,
    PantryItemUpdate,
    Preferences,
    PreferencesUpdate,
    User,
    normalize_username,
)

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
LABEL_VALUES = ("yes", "no", "disputed")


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
            if version == latest:
                return
            if version > latest:
                raise StorageError(
                    f"{self.path} uses schema version {version}, but this code only knows {latest}. "
                    "Update the code, or set CHEFNOVA_DB_PATH to a different file."
                )
            conn.execute("BEGIN IMMEDIATE")
            try:
                # Another process may have migrated while this one waited for the lock.
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                for number, statements in enumerate(MIGRATIONS[version:], start=version + 1):
                    for statement in statements:
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {number}")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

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
        """The account if the password is right. None for a wrong password, unknown name, or Google profile."""
        try:
            name = normalize_username(username)
        except ValueError:
            return None
        with self._transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()
        if row is None or row["password_hash"] is None:
            return None
        if not password_matches(password[:MAX_PASSWORD_LENGTH], row["password_hash"]):
            return None
        return User.model_validate(dict(row))

    def get_user(self, username: str) -> User:
        with self._transaction() as conn:
            user_id = self._user_id(conn, username)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return User.model_validate(dict(row))

    def delete_user(self, username: str) -> None:
        """Erase a profile. Its pantry, preferences, and restrictions cascade."""
        with self._transaction(write=True) as conn:
            conn.execute("DELETE FROM users WHERE id = ?", (self._user_id(conn, username),))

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
            if (name, quantity, unit) == (current.name, current.quantity, current.unit):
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
                SET name = ?, normalized_name = ?, quantity = ?, unit = ?, normalized_unit = ?, updated_at = {_NOW}
                WHERE id = ?
                """,
                (name, normalize_name(name), quantity, unit, normalize_name(unit), item_id),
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
                elif (row["name"], row["quantity"], row["unit"]) != (item.name, item.quantity, item.unit):
                    conn.execute(
                        f"UPDATE pantry_items SET name = ?, quantity = ?, unit = ?, updated_at = {_NOW} WHERE id = ?",
                        (item.name, item.quantity, item.unit, row["id"]),
                    )
            return self._list_pantry(conn, user_id)

    # ---------- Preferences ----------
    def get_preferences(self, username: str) -> Preferences:
        with self._transaction() as conn:
            return self._read_preferences(conn, self._user_id(conn, username))

    def update_preferences(self, username: str, changes: PreferencesUpdate) -> Preferences:
        fields = changes.model_dump(exclude_unset=True)
        restrictions = fields.pop("dietary_restrictions", None)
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
        """Saved labels by normalized name. Names never labelled are simply absent."""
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
                found.update({row["name"]: {field: row[field] for field in LABEL_FIELDS} for row in rows})
        return found

    def save_ingredient_labels(self, labels: dict[str, dict[str, str]], source: str = "llm",
                               model: str | None = None) -> None:
        """Insert or refresh labels. A human label is never overwritten by an LLM label."""
        rows = [
            (normalize_name(name), *(label[field] for field in LABEL_FIELDS), source, model)
            for name, label in labels.items() if str(name).strip()
        ]
        if not rows:
            return
        with self._transaction(write=True) as conn:
            conn.executemany(
                f"""
                INSERT INTO ingredient_labels (name, {', '.join(LABEL_FIELDS)}, source, model) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (name) DO UPDATE SET
                    {', '.join(f'{field} = excluded.{field}' for field in LABEL_FIELDS)},
                    source = excluded.source, model = excluded.model, labeled_at = {_NOW}
                WHERE ingredient_labels.source = 'llm' OR excluded.source = 'human'
                """,
                rows,
            )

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
        return [PantryItem.model_validate(dict(row)) for row in rows]

    @staticmethod
    def _require_item(conn: sqlite3.Connection, user_id: int, item_id: int) -> PantryItem:
        # Filtering on user_id keeps one profile from reaching another profile's rows by id.
        row = conn.execute(
            "SELECT * FROM pantry_items WHERE id = ? AND user_id = ?",
            (item_id, user_id),
        ).fetchone()
        if row is None:
            raise ItemNotFoundError(f"No pantry item with id {item_id}.")
        return PantryItem.model_validate(dict(row))

    @staticmethod
    def _insert_item(conn: sqlite3.Connection, user_id: int, item: PantryItemCreate) -> int:
        return conn.execute(
            """
            INSERT INTO pantry_items (user_id, name, normalized_name, quantity, unit, normalized_unit)
            VALUES (?, ?, ?, ?, ?, ?) RETURNING id
            """,
            (user_id, item.name, normalize_name(item.name), item.quantity, item.unit, normalize_name(item.unit)),
        ).fetchone()["id"]

    def _add_or_merge(self, conn: sqlite3.Connection, user_id: int, item: PantryItemCreate) -> tuple[PantryItem, bool]:
        row = conn.execute(
            "SELECT id FROM pantry_items WHERE user_id = ? AND normalized_name = ? AND normalized_unit = ?",
            (user_id, normalize_name(item.name), normalize_name(item.unit)),
        ).fetchone()
        if row is None:
            item_id = self._insert_item(conn, user_id, item)
            return self._require_item(conn, user_id, item_id), True
        # ROUND keeps binary float noise out of the table, such as 0.1 + 0.2 = 0.30000000000000004.
        conn.execute(
            # The NUMERIC cast is a no-op for SQLite; Postgres only rounds NUMERIC to a number of places.
            f"UPDATE pantry_items SET quantity = ROUND(CAST(quantity + ? AS NUMERIC), 6), updated_at = {_NOW} WHERE id = ?",
            (item.quantity, row["id"]),
        )
        return self._require_item(conn, user_id, row["id"]), False

    @staticmethod
    def _read_preferences(conn: sqlite3.Connection, user_id: int) -> Preferences:
        row = conn.execute("SELECT * FROM user_preferences WHERE user_id = ?", (user_id,)).fetchone()
        terms = conn.execute(
            "SELECT term FROM dietary_restrictions WHERE user_id = ? ORDER BY id",
            (user_id,),
        ).fetchall()
        return Preferences.model_validate({**dict(row), "dietary_restrictions": [term["term"] for term in terms]})
