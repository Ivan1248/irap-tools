"""The Display settings page, on which admins choose the default dataset, split and evaluation set
of the pages, choose the main metric, and show or hide the other attribute aggregates (see
`display_settings`)."""

import html

import irap_evaluation as ie
from irap_data.metadata import TRAINING_SPLIT
from nicegui import ui

from ..accounts import is_admin
from ..components.account_sessions import AccountSessions
from ..components.changes import run_admin_change
from ..components.formatting import (
    EVALUATION_SET_LABELS,
    format_metric_name,
    make_metric_name_html,
)
from ..components.native_controls import create_native_checkbox, create_native_select
from ..components.page_frame import create_page_frame
from ..components.routes import DISPLAY_SETTINGS_PAGE_PATH
from ..display_settings import DisplaySettingsStore
from ..method_ranking import RANKING_METRIC_NAMES, is_shown_by_default
from ..view_defaults import ViewDefaultName


def make_metric_label_html(metric_name: str, main_name: str) -> str:
    """Make the name of an attribute aggregate with the description of its per-attribute
    metric, which the per-attribute view shows too, and whether it is the main metric or shown
    by default.

    Args:
        main_name: The main metric (`method_ranking.ShownMetrics.main_name`).
    """
    parsed = ie.parse_metric_name(metric_name)
    description = ie.describe_metric(
        metric_name if parsed.attribute_aggregation == "tot" else parsed.name)
    if metric_name == main_name:
        description += " The main metric, always shown."
    elif not is_shown_by_default(metric_name):
        description += " Hidden by default."
    return (f'<b>{make_metric_name_html(metric_name)}</b>'
            f' <span class="muted">{html.escape(description)}</span>')


def _create_view_default_settings(store: DisplaySettingsStore, sessions: AccountSessions) -> None:
    """Create a select for each part of the default view, which changes it at once."""
    options = store.view_default_options

    @ui.refreshable
    def show_settings() -> None:
        defaults = store.get_view_defaults()
        with ui.element("div").classes("form-row"):
            create_native_select("Dataset", {n: n for n in options["dataset"]},
                                 defaults.select_dataset(options["dataset"]),
                                 lambda v: on_changed("dataset", v))
            create_native_select("Split", {"": f"first split other than {TRAINING_SPLIT}",
                                           **{s: s for s in options["split"]}},
                                 defaults.split or "", lambda v: on_changed("split", v or None))
            create_native_select("Evaluation set",
                                 {n: EVALUATION_SET_LABELS[n] for n in options["evaluation_set"]},
                                 defaults.evaluation_set,
                                 lambda v: on_changed("evaluation_set", v))

    async def on_changed(name: ViewDefaultName, value: str | None) -> None:
        await run_admin_change(
            lambda actor: store.set_view_default(name, value, actor), sessions, status_label,
            f"Changed the default {name.replace('_', ' ')}.", show_settings.refresh)

    show_settings()
    status_label = ui.label().classes("muted")


def _create_metric_settings(store: DisplaySettingsStore, sessions: AccountSessions) -> None:
    """Create a select of the main metric and a checkbox per attribute aggregate, which change
    the setting at once. The store checks that the signed-in account is still an admin when a
    change runs."""
    @ui.refreshable
    def show_settings() -> None:
        shown = store.get_shown_metrics()
        create_native_select(
            "Main metric", {n: format_metric_name(n) for n in RANKING_METRIC_NAMES},
            shown.main_name, on_main_metric_changed)
        with ui.element("div").classes("flex flex-col gap-1"):
            for name in RANKING_METRIC_NAMES:
                checkbox = create_native_checkbox(
                    make_metric_label_html(name, shown.main_name), name in shown.aggregate_names,
                    lambda is_shown, n=name: on_shown_changed(n, is_shown), is_label_html=True)
                if name == shown.main_name:
                    checkbox.props["disabled"] = True

    async def on_main_metric_changed(metric_name: str) -> None:
        await run_admin_change(
            lambda actor: store.set_main_metric(metric_name, actor), sessions, status_label,
            f"{format_metric_name(metric_name)} is now the main metric. Open pages show the"
            f" change after a reload.", show_settings.refresh)

    async def on_shown_changed(metric_name: str, is_shown: bool) -> None:
        await run_admin_change(
            lambda actor: store.set_metric_shown(metric_name, is_shown, actor), sessions,
            status_label, f"{format_metric_name(metric_name)} is now"
                          f" {'shown' if is_shown else 'hidden'}. Open pages show the change"
                          f" after a reload.",
            show_settings.refresh)

    with ui.element("div").classes("flex flex-col gap-3"):
        show_settings()
    status_label = ui.label().classes("muted")


def register_display_settings_page(store: DisplaySettingsStore, sessions: AccountSessions) -> None:
    @ui.page(DISPLAY_SETTINGS_PAGE_PATH, title="Display settings · iRAP evaluation")
    def display_settings_page() -> None:
        account = sessions.get_account()
        with create_page_frame(DISPLAY_SETTINGS_PAGE_PATH, account):
            if not is_admin(account):
                with ui.element("section").classes("panel"):
                    ui.label("Display settings").classes("section-title")
                    ui.label("Only admins can change the display settings.").classes("error")
                return
            with ui.element("section").classes("panel"):
                ui.label("Default view").classes("section-title")
                ui.label("What a page shows if its link does not name the dataset, split or"
                         " evaluation set, e.g. when it is opened from the navigation. If a page"
                         " cannot show the default split, e.g. a private split on the Analysis"
                         f" page, it shows its first split other than {TRAINING_SPLIT}."
                         ).classes("muted")
                _create_view_default_settings(store, sessions)
            with ui.element("section").classes("panel"):
                ui.label("Shown metrics").classes("section-title")
                ui.label("The attribute averages and totals that the pages show, with their"
                         " per-attribute metrics, e.g. aBrier with Brier. A hidden metric is still"
                         " scored and in the downloaded scores, so showing it needs no"
                         " scoring.").classes("muted")
                ui.label("The main metric is the first column and the default sort of the Scores"
                         " page, orders the models on the Analysis page, and is the primary metric"
                         " of the Methodology page. Choose it before comparing methods, since"
                         " choosing it after seeing the scores makes its tests"
                         " optimistic.").classes("muted")
                _create_metric_settings(store, sessions)
