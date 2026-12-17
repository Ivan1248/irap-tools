import contextlib
import functools
import logging
import sqlite3

import pytest

from irap_evaluation_server.accounts import AccountStore
from irap_evaluation_server.display_settings import (
    DATABASE_FILE_NAME,
    SCHEMA_VERSION,
    DisplaySettingsStore,
)
from irap_evaluation_server.method_ranking import (
    DEFAULT_HIDDEN_METRIC_NAMES,
    DEFAULT_MAIN_METRIC,
    RANKING_METRIC_NAMES,
)
from irap_evaluation_server.pages.display_settings import make_metric_label_html
from irap_evaluation_server.view_defaults import ViewDefaults

PASSWORD = "correct horse battery"
DATASET_TO_SPLITS = {"a": ("train", "val", "test"), "b": ("train", "test", "extra")}


@pytest.fixture
def accounts(tmp_path):
    accounts = AccountStore(tmp_path)
    accounts.register("Al", PASSWORD)  # The admin.
    accounts.register("Bo", PASSWORD)
    accounts.set_permission("Bo", "write", "Al")
    return accounts


@pytest.fixture
def open_store(tmp_path, accounts):
    return functools.partial(DisplaySettingsStore, tmp_path, accounts, DATASET_TO_SPLITS)


def test_choose_view_defaults(tmp_path, accounts, open_store, caplog):
    store = open_store()
    assert store.get_view_defaults() == ViewDefaults(None, None, "full")
    store.set_view_default("dataset", "b", "Al")
    store.set_view_default("split", "val", "Al")
    store.set_view_default("split", "test", "Al")  # Replaces the choice.
    store.set_view_default("evaluation_set", "reference", "Al")
    for name, value, actor, message in [
            ("dataset", "a", "Bo", "Only admins"),
            ("dataset", "c", "Al", "cannot be the default dataset"),
            ("split", "unknown", "Al", "cannot be the default split"),
            ("evaluation_set", "compatible", "Al", "cannot be the default evaluation set")]:
        with pytest.raises(ValueError, match=message):
            store.set_view_default(name, value, actor)
    chosen = ViewDefaults("b", "test", "reference")
    # Opened again, e.g. after a restart.
    assert open_store().get_view_defaults() == chosen
    # A dataset that is no longer configured is ignored, and is the default again once it is.
    other_store = DisplaySettingsStore(tmp_path, accounts, {"a": DATASET_TO_SPLITS["a"]})
    with caplog.at_level(logging.WARNING):
        other_store.warn_about_ignored_choices()
    assert "default dataset b" in caplog.text
    assert other_store.get_view_defaults() == ViewDefaults(None, "test", "reference")
    assert store.get_view_defaults() == chosen
    store.set_view_default("split", None, "Al")
    assert store.get_view_defaults().split is None


def test_select_view_defaults():
    defaults = ViewDefaults()
    assert defaults.select_dataset(["a", "b"]) == "a"
    assert defaults.select_split(["train", "val", "test"]) == "val"
    assert defaults.select_split(["train"]) == "train"
    defaults = ViewDefaults("b", "test")
    assert defaults.select_dataset(["a", "b"]) == "b" and defaults.select_dataset(["a"]) == "a"
    assert defaults.select_split(["train", "val", "test"]) == "test"
    assert defaults.select_split(["train", "val"]) == "val"  # E.g. if test is private.


def test_migration_from_schema_version_3_keeps_the_main_metric(tmp_path, open_store):
    with contextlib.closing(sqlite3.connect(tmp_path / DATABASE_FILE_NAME)) as connection:
        connection.executescript(
            "CREATE TABLE metric_choices (metric_name TEXT PRIMARY KEY,"
            " is_shown INTEGER NOT NULL CHECK (is_shown IN (0, 1)));"
            " CREATE TABLE main_metric (id INTEGER PRIMARY KEY CHECK (id = 1),"
            " metric_name TEXT NOT NULL);"
            " INSERT INTO main_metric VALUES (1, 'amF1_lp');"
            " PRAGMA user_version = 3;")
    store = open_store()
    assert store.get_main_metric() == "amF1_lp"
    assert store.get_view_defaults() == ViewDefaults()


def test_show_and_hide_metrics(open_store):
    store = open_store()
    assert store.get_metric_choices() == {}
    default_names = store.get_shown_metrics().aggregate_names
    assert not set(default_names) & set(DEFAULT_HIDDEN_METRIC_NAMES)
    assert store.set_metric_shown("aBrier", False, "Al") == {"aBrier": False}
    for _ in range(2):  # Showing a shown metric changes nothing.
        assert store.set_metric_shown("totnc_{R>0}", True, "Al") == {"aBrier": False,
                                                                     "totnc_{R>0}": True}
    # A choice equal to the default is kept, so that it holds if the default changes.
    assert store.set_metric_shown("aBrier", True, "Al") == {"aBrier": True, "totnc_{R>0}": True}
    assert store.set_metric_shown("aECE", False, "Al")["aECE"] is False
    # Opened again, e.g. after a restart.
    assert open_store().get_shown_metrics().aggregate_names == (*default_names, "totnc_{R>0}")


@pytest.mark.parametrize("metric_name, actor, message", [
    ("aBrier", "Bo", "Only admins"),
    ("aBrier", "Cid", "Only admins"),  # No such account.
    (DEFAULT_MAIN_METRIC, "Al", "always shown"),
    ("aUnknown", "Al", "Unknown metric"),
])
def test_set_metric_shown_refuses(open_store, metric_name, actor, message):
    store = open_store()
    with pytest.raises(ValueError, match=message):
        store.set_metric_shown(metric_name, False, actor)
    assert store.get_metric_choices() == {}


def test_choose_main_metric(tmp_path, open_store, caplog):
    store = open_store()
    assert store.get_main_metric() is None
    assert store.get_shown_metrics().main_name == DEFAULT_MAIN_METRIC
    store.set_metric_shown("amF1_lp", False, "Al")
    store.set_main_metric("amF1_lp", "Al")
    # The main metric is shown first, whatever its choice, and the old one can be hidden.
    shown = open_store().get_shown_metrics()
    assert shown.main_name == "amF1_lp" and shown.aggregate_names[:2] == ("amF1_lp", "amF1")
    with pytest.raises(ValueError, match="always shown"):
        store.set_metric_shown("amF1_lp", False, "Al")
    store.set_metric_shown(DEFAULT_MAIN_METRIC, False, "Al")
    assert DEFAULT_MAIN_METRIC not in store.get_shown_metrics().aggregate_names
    for metric_name, actor, message in [("amP", "Bo", "Only admins"),
                                        ("aUnknown", "Al", "cannot be the main metric")]:
        with pytest.raises(ValueError, match=message):
            store.set_main_metric(metric_name, actor)
    assert store.get_main_metric() == "amF1_lp"
    # A main metric that is no longer scored, e.g. after a library update, is replaced.
    with contextlib.closing(sqlite3.connect(tmp_path / DATABASE_FILE_NAME)) as connection, \
            connection:
        connection.execute("UPDATE main_metric SET metric_name = 'aUnknown'")
    with caplog.at_level(logging.WARNING):
        store.warn_about_ignored_choices()
    assert "main metric aUnknown" in caplog.text
    assert store.get_shown_metrics().main_name == DEFAULT_MAIN_METRIC


def test_hidden_metrics_of_schema_version_1_stay_hidden(tmp_path, open_store, caplog):
    # The database of schema version 1, in which the metrics that were not hidden were shown.
    with contextlib.closing(sqlite3.connect(tmp_path / DATABASE_FILE_NAME)) as connection:
        connection.executescript(
            "CREATE TABLE hidden_metrics (metric_name TEXT PRIMARY KEY);"
            " INSERT INTO hidden_metrics VALUES ('amP'), ('aBrier'), ('aUnknown');"
            " PRAGMA user_version = 1;")
    with caplog.at_level(logging.WARNING):
        store = open_store()
        store.warn_about_ignored_choices()
    assert "from schema version 1 to 4" in caplog.text
    assert "unknown metrics [aUnknown]" in caplog.text
    assert store.get_metric_choices() == {"amP": False, "aBrier": False, "aUnknown": False}
    # The other metrics keep their defaults.
    assert store.get_shown_metrics().aggregate_names == tuple(
        n for n in RANKING_METRIC_NAMES
        if n not in ("amP", "aBrier", *DEFAULT_HIDDEN_METRIC_NAMES))
    with contextlib.closing(sqlite3.connect(tmp_path / DATABASE_FILE_NAME)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 4
    assert list(tmp_path.glob("display_settings.v1.*.backup.sqlite3"))


def test_metric_labels_escape_metric_names():
    label_html = make_metric_label_html("totnc_{R>0}", DEFAULT_MAIN_METRIC)
    assert "totnc<sub>R&gt;0</sub>" in label_html and "R>0" not in label_html
