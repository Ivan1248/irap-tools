"""The accounts of the users, who register in the app.

Anyone can view the archive, also without an account. The permission of an account
(`Permission`) says what else it may do: 'view' nothing else, 'write' also change the archive,
review labels (`label_reviews`) and see the action log, 'admin' also see the details of the
private splits (`can_see_private_splits`), change the
permissions of the accounts and remove them, and change the display settings (`display_settings`),
and 'owner' also update the server (`server_updates`). Only owners can make an account an owner,
or change or remove the account of an owner. The first account to register is an owner, and later
ones can view until an admin gives them more. There is always an owner.

The accounts are in `accounts.sqlite3` in the data directory, apart from the archive, with their
download grants and tokens (`download_access`) and the log of the requested server updates
(`server_updates`). Passwords are stored as scrypt hashes. Account names are unique regardless of
the case of ASCII letters.
"""

import dataclasses as dc
import hashlib
import hmac
import secrets
import sqlite3
import typing as T
from datetime import datetime
from pathlib import Path

from .config import DOWNLOAD_LEVELS
from .database import (
    Migration,
    NotFoundError,
    begin_write,
    connect,
    get_utc_now,
    initialize_schema,
)

Permission = T.Literal["view", "write", "admin", "owner"]
#: From the least to the most.
PERMISSIONS: tuple[Permission, ...] = T.get_args(Permission)
PERMISSION_DESCRIPTIONS: T.Mapping[Permission, str] = {
    "view": "Can view, like visitors without an account.",
    "write": "Can also upload, replace and delete files, delete models and methods, edit"
             " descriptions, create ensembles, add baselines, review labels and see the action"
             " log.",
    "admin": "Can also see the per-class scores, the Analysis page and the images of the private"
             " splits, e.g. test, download every offered dataset in full, grant downloads, change"
             " the permissions of the accounts and remove them, and change the display settings.",
    "owner": "Can also update the server, make other accounts owners, and change or remove the"
             " accounts of owners.",
}

DATABASE_FILE_NAME = "accounts.sqlite3"
MIN_PASSWORD_LENGTH = 8
MAX_ACCOUNT_NAME_LENGTH = 64
#: The version of the database schema (`PRAGMA user_version`). A database of an older version is
#: migrated (`_MIGRATIONS`).
SCHEMA_VERSION = 3
# The scrypt costs (RFC 7914), about 16 MiB and 50 ms per hash.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
_SCRYPT_MAX_MEMORY = 64 * 2 ** 20
_HASH_LENGTH = 32
#: The hash of a random password that no account has, checked for an unknown name (`verify`).
_DUMMY_HASH = ("scrypt$16384$8$1$e00ff21556850a8850592442ecbced8b"
               "$5fb435b9ca946bd7a9823a413bb5680274aa86ef47420783e3353d5f79cf9c30")

_ACCOUNTS_COLUMNS = f"""(
    name TEXT PRIMARY KEY COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    permission TEXT NOT NULL CHECK (permission IN {PERMISSIONS}),
    registered_at TEXT NOT NULL
)"""
_ACCOUNTS_TABLE = f"CREATE TABLE accounts {_ACCOUNTS_COLUMNS}"
#: The tables of the dataset downloads (`download_access`), since version 2. The grants and
#: tokens go with their account. The logs have no foreign key, so that they keep the rows of
#: removed accounts.
_DOWNLOAD_TABLES = (
    f"""CREATE TABLE download_grants (
    account_name TEXT NOT NULL COLLATE NOCASE
        REFERENCES accounts (name) ON DELETE CASCADE ON UPDATE CASCADE,
    dataset TEXT NOT NULL,
    level TEXT NOT NULL CHECK (level IN {DOWNLOAD_LEVELS}),
    granted_by TEXT NOT NULL,
    granted_at TEXT NOT NULL,
    PRIMARY KEY (account_name, dataset)
)""",
    f"""CREATE TABLE download_grant_log (
    account_name TEXT NOT NULL,
    dataset TEXT NOT NULL,
    level TEXT CHECK (level IN {DOWNLOAD_LEVELS}),
    actor TEXT NOT NULL,
    note TEXT NOT NULL,
    time TEXT NOT NULL
)""",
    """CREATE TABLE download_tokens (
    id INTEGER PRIMARY KEY,
    token_sha256 TEXT NOT NULL UNIQUE,
    account_name TEXT NOT NULL COLLATE NOCASE
        REFERENCES accounts (name) ON DELETE CASCADE ON UPDATE CASCADE,
    label TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
)""",
    """CREATE TABLE download_log (
    account_name TEXT NOT NULL,
    dataset TEXT NOT NULL,
    file TEXT NOT NULL,
    method TEXT NOT NULL,
    range TEXT,
    is_via_token INTEGER NOT NULL,
    time TEXT NOT NULL
)""",
)
#: The log of the requested server updates (`server_updates`), since version 3.
_UPDATE_REQUEST_LOG_TABLE = """CREATE TABLE update_request_log (
    actor TEXT NOT NULL,
    time TEXT NOT NULL
)"""
_SCHEMA = "".join(f"{statement};\n" for statement in (
    _ACCOUNTS_TABLE, *_DOWNLOAD_TABLES, _UPDATE_REQUEST_LOG_TABLE))


def _add_download_tables(connection: sqlite3.Connection) -> None:
    for statement in _DOWNLOAD_TABLES:
        connection.execute(statement)


def _add_owners(connection: sqlite3.Connection) -> None:
    """Allow the permission 'owner', make the admin who registered first an owner, and add the log
    of the requested updates. The table is made again, since SQLite cannot change a CHECK
    constraint. The row ids are kept, since they are the order of registration."""
    connection.execute(f"CREATE TABLE new_accounts {_ACCOUNTS_COLUMNS}")
    columns = "rowid, name, password_hash, permission, registered_at"
    connection.execute(f"INSERT INTO new_accounts ({columns}) SELECT {columns} FROM accounts")
    connection.execute("DROP TABLE accounts")
    connection.execute("ALTER TABLE new_accounts RENAME TO accounts")
    connection.execute("UPDATE accounts SET permission = 'owner' WHERE rowid ="
                       " (SELECT MIN(rowid) FROM accounts WHERE permission = 'admin')")
    connection.execute(_UPDATE_REQUEST_LOG_TABLE)


#: Version v -> the migration from v to v + 1 (`database.initialize_schema`).
_MIGRATIONS: dict[int, Migration] = {1: _add_download_tables, 2: _add_owners}


@dc.dataclass(frozen=True)
class Account:
    """
    Attributes:
        name: The name in the action log.
        password_hash: See `hash_password`.
        registered_at: In UTC.
    """

    name: str
    password_hash: str
    permission: Permission
    registered_at: datetime

    @property
    def session_key(self) -> str:
        """Identifies the password without revealing its hash, so that a session ends when the
        account is removed, also if an account of the same name registers again."""
        return hashlib.sha256(self.password_hash.encode("ascii")).hexdigest()


def _has_permission(account: Account | None, permission: Permission) -> bool:
    """Return whether an account, or a visitor (None), has a permission or one above it."""
    return (account is not None
            and PERMISSIONS.index(account.permission) >= PERMISSIONS.index(permission))


def can_write(account: Account | None) -> bool:
    """Return whether an account, or a visitor (None), may change the archive."""
    return _has_permission(account, "write")


def is_admin(account: Account | None) -> bool:
    """Return whether an account, or a visitor (None), is an admin. An owner is one too."""
    return _has_permission(account, "admin")


def is_owner(account: Account | None) -> bool:
    return _has_permission(account, "owner")


def get_assignable_permissions(actor: Account | None, account: Account) -> tuple[Permission, ...]:
    """Return the permissions that `actor` may give to an account: for an admin, those up to its
    own. Return () if `actor` may not change or remove the account, i.e. is not an admin, or the
    account has a permission above that of `actor`."""
    if not is_admin(actor) or not _has_permission(actor, account.permission):
        return ()
    return PERMISSIONS[:PERMISSIONS.index(actor.permission) + 1]


def can_see_private_splits(account: Account | None) -> bool:
    """Return whether an account, or a visitor (None), can see the details of the private splits
    (`datasets.DatasetContext.is_private_split`) that reveal their labels: their per-class scores
    and class counts, their Analysis page and their segment images. Only admins can."""
    return is_admin(account)


def can_see_split_details(account: Account | None, is_split_private: bool) -> bool:
    """Return whether an account, or a visitor (None), can see the details of a split that reveal
    its labels (`can_see_private_splits`)."""
    return not is_split_private or can_see_private_splits(account)


def hash_password(password: str) -> str:
    """Hash a password with a new salt, as 'scrypt$N$r$p$<salt hex>$<hash hex>'."""
    salt = secrets.token_bytes(16)
    password_hash = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R,
                                   p=_SCRYPT_P, maxmem=_SCRYPT_MAX_MEMORY, dklen=_HASH_LENGTH)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${password_hash.hex()}"


def is_password_correct(password: str, password_hash: str) -> bool:
    """
    Raises:
        ValueError: If `password_hash` is not of the form of `hash_password`.
    """
    try:
        kind, n, r, p, salt, expected = password_hash.split("$")
        if kind != "scrypt":
            raise ValueError
        expected_bytes = bytes.fromhex(expected)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n),
                                r=int(r), p=int(p), maxmem=_SCRYPT_MAX_MEMORY,
                                dklen=len(expected_bytes))
    except ValueError:
        raise ValueError("The password hash is not of the form"
                         " 'scrypt$N$r$p$<salt hex>$<hash hex>'.") from None
    return hmac.compare_digest(actual, expected_bytes)


def check_account_name(name: str) -> str:
    """Strip an account name.

    Raises:
        ValueError: If it is empty, longer than `MAX_ACCOUNT_NAME_LENGTH`, or has characters
            that are not printable.
    """
    name = name.strip()
    if not name or len(name) > MAX_ACCOUNT_NAME_LENGTH or not name.isprintable():
        raise ValueError(f"An account name must have 1 to {MAX_ACCOUNT_NAME_LENGTH} printable"
                         f" characters, got {name!r}.")
    return name


def check_new_password(password: str) -> None:
    """
    Raises:
        ValueError: If it is shorter than `MIN_PASSWORD_LENGTH`.
    """
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"A password must have at least {MIN_PASSWORD_LENGTH} characters.")


def _to_account(row: sqlite3.Row) -> Account:
    return Account(name=row["name"], password_hash=row["password_hash"],
                   permission=row["permission"],
                   registered_at=datetime.fromisoformat(row["registered_at"]))


def _find_account(connection: sqlite3.Connection, name: str) -> Account | None:
    row = connection.execute("SELECT * FROM accounts WHERE name = ?", (name,)).fetchone()
    return None if row is None else _to_account(row)


def _check_name_is_free(connection: sqlite3.Connection, name: str) -> None:
    """
    Raises:
        ValueError: If an account has the name.
    """
    if _find_account(connection, name) is not None:
        raise ValueError(f"The account name {name!r} is taken.")


def get_account(connection: sqlite3.Connection, name: str) -> Account:
    """Return an account, whose name may differ from `name` in case.

    Raises:
        NotFoundError: If there is no such account.
    """
    if (account := _find_account(connection, name)) is None:
        raise NotFoundError(f"There is no account {name!r}.")
    return account


def check_is_owner(connection: sqlite3.Connection, actor: str, refusal: str) -> None:
    """
    Args:
        refusal: The message of the error.

    Raises:
        ValueError: If `actor` is not an owner, e.g. after another owner changed it.
    """
    if not is_owner(_find_account(connection, actor)):
        raise ValueError(refusal)


def get_account_changed_by_admin(connection: sqlite3.Connection, name: str, actor: str,
                                 refusal: str = "Only admins can change accounts.") -> Account:
    """Return the account that the admin `actor` changes.

    Args:
        refusal: The message of the error if `actor` is not an admin.

    Raises:
        ValueError: If `actor` is not an admin, e.g. after another admin changed it.
        NotFoundError: If there is no such account.
    """
    if not is_admin(_find_account(connection, actor)):
        raise ValueError(refusal)
    return get_account(connection, name)


def _has_accounts(connection: sqlite3.Connection) -> bool:
    return connection.execute("SELECT 1 FROM accounts").fetchone() is not None


def _check_can_change_permission(connection: sqlite3.Connection, account: Account, actor: str,
                                 permission: Permission | None) -> None:
    """Check that the admin `actor` may give an account a permission, or remove it (None).

    Raises:
        ValueError: If not (see `get_assignable_permissions`).
    """
    assignable = get_assignable_permissions(get_account(connection, actor), account)
    if not assignable or (permission is not None and permission not in assignable):
        raise ValueError("Only owners can make an account an owner, or change or remove the"
                         " account of an owner.")


def _check_has_owner(connection: sqlite3.Connection) -> None:
    """
    Raises:
        ValueError: If no account is an owner, so that the change in the transaction is rolled
            back.
    """
    if connection.execute("SELECT 1 FROM accounts WHERE permission = 'owner'").fetchone() is None:
        raise ValueError("There must remain an owner. Make another account an owner first.")


class AccountStore:
    """The accounts database of a data directory (see the module docstring), created on first use.

    Each operation opens its own database connection, so the store can be used from several
    threads.

    A database of an older schema version is migrated (`database.initialize_schema`).

    Raises:
        ValueError: If the database cannot be migrated to `SCHEMA_VERSION`, or its tables differ
            from those of its version (see `database.initialize_schema`).
    """

    def __init__(self, data_dir: Path):
        self.database_path = data_dir / DATABASE_FILE_NAME
        initialize_schema(self.database_path, _SCHEMA, SCHEMA_VERSION, "accounts", _MIGRATIONS)

    def list_accounts(self) -> list[Account]:
        """Return the accounts in the order of registration."""
        with connect(self.database_path) as connection:
            rows = connection.execute("SELECT * FROM accounts ORDER BY rowid").fetchall()
        return [_to_account(row) for row in rows]

    def has_accounts(self) -> bool:
        with connect(self.database_path) as connection:
            return _has_accounts(connection)

    def find_account(self, name: str) -> Account | None:
        with connect(self.database_path) as connection:
            return _find_account(connection, name)

    def verify(self, name: str, password: str) -> Account | None:
        """Return the account if the password is correct, otherwise None. Take about as long
        for an unknown name, so that the time does not reveal which names exist."""
        account = self.find_account(name)
        if account is None:
            is_password_correct(password, _DUMMY_HASH)
            return None
        return account if is_password_correct(password, account.password_hash) else None

    def register(self, name: str, password: str) -> Account:
        """Add an account: an owner if it is the first one, otherwise one that can view.

        Raises:
            ValueError: See `check_account_name` and `check_new_password`, or if the name is
                taken.
        """
        name = check_account_name(name)
        check_new_password(password)
        with connect(self.database_path) as connection:  # Before the slow hashing.
            _check_name_is_free(connection, name)
        # Before the transaction, so that it does not hold the lock during the hashing.
        password_hash = hash_password(password)
        with begin_write(self.database_path) as connection:
            _check_name_is_free(connection, name)  # Also if it was registered meanwhile.
            account = Account(name, password_hash,
                              "view" if _has_accounts(connection) else "owner", get_utc_now())
            connection.execute(
                "INSERT INTO accounts (name, password_hash, permission, registered_at)"
                " VALUES (?, ?, ?, ?)",
                (account.name, account.password_hash, account.permission,
                 account.registered_at.isoformat()))
        return account

    def set_permission(self, name: str, permission: Permission, actor: str) -> Account:
        """Change the permission of an account. Its sessions get it on their next check.

        Args:
            actor: The name of the admin who changes it.

        Returns:
            The changed account.

        Raises:
            ValueError: If `permission` is not one of `PERMISSIONS`, `actor` is not an admin, or
                not an owner if the account is or becomes one, or no owner would remain.
            NotFoundError: If there is no such account.
        """
        if permission not in PERMISSIONS:
            raise ValueError(f"The permission must be one of {PERMISSIONS}, got {permission!r}.")
        with begin_write(self.database_path) as connection:
            account = get_account_changed_by_admin(connection, name, actor)
            _check_can_change_permission(connection, account, actor, permission)
            connection.execute("UPDATE accounts SET permission = ? WHERE name = ?",
                               (permission, account.name))
            _check_has_owner(connection)
        return dc.replace(account, permission=permission)

    def remove_account(self, name: str, actor: str) -> Account:
        """Remove an account, which ends its sessions. The action log keeps its name.

        Args:
            actor: The name of the admin who removes it.

        Returns:
            The removed account.

        Raises:
            ValueError: If `actor` is not an admin, or not an owner if the account is one, or no
                owner would remain.
            NotFoundError: If there is no such account.
        """
        with begin_write(self.database_path) as connection:
            account = get_account_changed_by_admin(connection, name, actor)
            _check_can_change_permission(connection, account, actor, None)
            connection.execute("DELETE FROM accounts WHERE name = ?", (account.name,))
            _check_has_owner(connection)
        return account
