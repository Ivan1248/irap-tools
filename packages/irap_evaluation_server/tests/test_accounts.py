import concurrent.futures
import contextlib
import sqlite3

import pytest

from irap_evaluation_server import accounts as accounts_module
from irap_evaluation_server.accounts import (
    MIN_PASSWORD_LENGTH,
    AccountStore,
    can_write,
    hash_password,
    is_admin,
    is_owner,
    is_password_correct,
)
from irap_evaluation_server.components.request_checks import is_same_origin
from irap_evaluation_server.components.routes import to_local_path
from irap_evaluation_server.database import NotFoundError

PASSWORD = "correct horse battery"


def test_hash_password():
    password_hash = hash_password(PASSWORD)
    assert is_password_correct(PASSWORD, password_hash)
    assert not is_password_correct(PASSWORD + "!", password_hash)
    assert hash_password(PASSWORD) != password_hash  # A new salt.
    with pytest.raises(ValueError, match="not of the form"):
        is_password_correct(PASSWORD, "plain")


def test_register_and_verify(tmp_path):
    store = AccountStore(tmp_path)
    assert store.list_accounts() == []
    owner = store.register(" Al ", PASSWORD)
    assert (owner.name, owner.permission) == ("Al", "owner")
    viewer = store.register("Bo", PASSWORD)
    assert viewer.permission == "view" and not can_write(viewer) and not can_write(None)
    assert store.list_accounts() == [owner, viewer]
    assert store.verify("Al", PASSWORD) == owner
    assert store.verify("al", PASSWORD) == owner  # The stored name.
    assert store.verify("Al", "wrong password") is None
    assert store.verify("Cid", PASSWORD) is None
    with pytest.raises(ValueError, match="taken"):
        store.register("AL", PASSWORD)


@pytest.mark.parametrize("name, password, message", [
    ("", PASSWORD, "printable"),
    ("A\nl", PASSWORD, "printable"),
    ("A" * 65, PASSWORD, "printable"),
    ("Al", "x" * (MIN_PASSWORD_LENGTH - 1), "at least"),
])
def test_register_refuses(tmp_path, name, password, message):
    with pytest.raises(ValueError, match=message):
        AccountStore(tmp_path).register(name, password)


def test_concurrent_first_registrations_make_one_owner(tmp_path):
    store = AccountStore(tmp_path)
    with concurrent.futures.ThreadPoolExecutor(4) as executor:
        accounts = list(executor.map(lambda name: store.register(name, PASSWORD),
                                     ["A", "B", "C", "D"]))
    assert sorted(a.permission for a in accounts) == ["owner", "view", "view", "view"]


def test_admin_changes_accounts(tmp_path):
    store = AccountStore(tmp_path)
    store.register("Al", PASSWORD)
    bo = store.register("Bo", PASSWORD)
    with pytest.raises(ValueError, match="Only admins"):
        store.set_permission("Bo", "write", actor="Bo")
    assert can_write(store.set_permission("Bo", "write", actor="Al"))
    assert store.find_account("Bo").permission == "write"
    with pytest.raises(ValueError, match="Only admins"):  # Write is not enough.
        store.remove_account("Al", actor="Bo")
    with pytest.raises(ValueError, match="one of"):
        store.set_permission("Bo", "superuser", actor="Al")
    with pytest.raises(NotFoundError, match="no account"):
        store.set_permission("Cid", "write", actor="Al")

    store.remove_account("Bo", actor="Al")
    assert store.find_account("Bo") is None
    # A new account of the same name does not continue the sessions of the removed one.
    assert store.register("Bo", PASSWORD).session_key != bo.session_key


def test_admin_cannot_change_owners(tmp_path):
    store = AccountStore(tmp_path)
    for name in ("Al", "Bo", "Cid"):
        store.register(name, PASSWORD)
    bo = store.set_permission("Bo", "admin", actor="Al")
    assert is_admin(bo) and not is_owner(bo)
    store.set_permission("Cid", "admin", actor="Bo")
    for change in (lambda: store.set_permission("Bo", "owner", actor="Bo"),
                   lambda: store.set_permission("Cid", "owner", actor="Bo"),
                   lambda: store.set_permission("Al", "view", actor="Bo"),
                   lambda: store.remove_account("Al", actor="Bo")):
        with pytest.raises(ValueError, match="Only owners"):
            change()
    assert [a.permission for a in store.list_accounts()] == ["owner", "admin", "admin"]

    assert is_owner(store.set_permission("Bo", "owner", actor="Al"))  # There can be several.
    store.remove_account("Al", actor="Bo")
    assert store.find_account("Al") is None


def test_migration_makes_first_admin_owner(tmp_path):
    """The database of version 2 has the tables of version 2, with rows that refer to accounts."""
    old_accounts_table = accounts_module._ACCOUNTS_TABLE.replace(", 'owner'", "")
    assert "owner" not in old_accounts_table
    path = tmp_path / accounts_module.DATABASE_FILE_NAME
    with contextlib.closing(sqlite3.connect(path)) as connection:
        for statement in (old_accounts_table, *accounts_module._DOWNLOAD_TABLES):
            connection.execute(statement)
        password_hash, time = hash_password(PASSWORD), "2026-10-05T20:37:48+00:00"
        connection.executemany(
            "INSERT INTO accounts (rowid, name, password_hash, permission, registered_at)"
            " VALUES (?, ?, ?, ?, ?)",
            [(2, "Zoe", password_hash, "write", time), (5, "Bo", password_hash, "admin", time),
             (9, "Al", password_hash, "admin", time)])
        connection.execute("INSERT INTO download_grants VALUES (?, ?, ?, ?, ?)",
                           ("Zoe", "d", "full", "Bo", time))
        connection.execute("PRAGMA user_version = 2")
        connection.commit()

    store = AccountStore(tmp_path)
    assert [(a.name, a.permission) for a in store.list_accounts()] == [
        ("Zoe", "write"), ("Bo", "owner"), ("Al", "admin")]
    assert store.verify("Bo", PASSWORD) is not None
    store.remove_account("Zoe", actor="Bo")  # The grants still refer to the accounts.
    with contextlib.closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM download_grants").fetchone() == (0,)


def test_last_owner_remains(tmp_path):
    store = AccountStore(tmp_path)
    store.register("Al", PASSWORD)
    store.register("Bo", PASSWORD)
    store.set_permission("Bo", "admin", actor="Al")
    for change in (lambda: store.set_permission("Al", "write", actor="Al"),
                   lambda: store.remove_account("Al", actor="Al")):
        with pytest.raises(ValueError, match="remain an owner"):
            change()
    assert is_owner(store.find_account("Al"))  # Rolled back.

    store.set_permission("Bo", "owner", actor="Al")
    store.set_permission("Al", "view", actor="Al")
    with pytest.raises(ValueError, match="Only admins"):  # Al is no longer one.
        store.set_permission("Al", "admin", actor="Al")


@pytest.mark.parametrize("url, expected", [
    ("/models/3?split=val", "/models/3?split=val"),
    ("", "/scores"),
    ("models", "/scores"),
    ("https://example.com/", "/scores"),
    ("//example.com/", "/scores"),
    ("/\\example.com/", "/scores"),
    ("/\t/example.com/", "/scores"),
])
def test_to_local_path(url, expected):
    assert to_local_path(url, "/scores") == expected


@pytest.mark.parametrize("origin, expected", [
    (None, True),
    ("https://eval.example", True),
    ("https://EVAL.example", True),
    ("http://localhost:8600", False),
    ("https://other.eval.example", False),
    ("https://eval.example.evil", False),
    ("null", False),
])
def test_is_same_origin(origin, expected):
    assert is_same_origin(origin, "eval.example") == expected
