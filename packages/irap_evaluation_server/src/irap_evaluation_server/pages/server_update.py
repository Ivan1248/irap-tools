"""The Server update page, on which owners update the server to the newest release (see
`server_updates`)."""

import html
import typing as T

from nicegui import ui

from ..accounts import is_owner
from ..components.account_sessions import AccountSessions
from ..components.changes import run_admin_change
from ..components.confirmation_dialog import confirm_changes
from ..components.formatting import format_utc_time, make_table_html
from ..components.native_controls import create_native_input, create_native_text_form
from ..components.page_frame import create_key_values, create_page_frame
from ..components.routes import SERVER_UPDATE_PAGE_PATH
from ..server_updates import ServerUpdates, get_running_version_label
from ..update_files import UpdateResult, UpdateState, read_available_release, read_last_update

#: The time between checks of what the host reports.
_REFRESH_INTERVAL_S = 2.0
_STATE_DESCRIPTIONS: T.Mapping[UpdateState, str] = {
    "running": "Running. The server restarts during the update.",
    "updated": "Updated.",
    "unchanged": "The newest release was already installed.",
    "rejected": "Refused before the server was stopped. The server was not changed.",
    "rolled_back": "The installation failed. The old version and its data are restored.",
    "failed": "Failed, and the old version could not be restored. The server needs a repair, see"
              " docs/recovery.md of irap-evaluation-server.",
}
_CONSEQUENCES = (
    "The newest release is tested on a copy of the data first. If it does not work, the server is"
    " not changed.",
    "The server then stops, usually for less than a minute. Open pages reload, and uploads that"
    " are not stored yet are lost.",
    "If the scoring has changed, all files are scored again, which can take several minutes.",
)


def _get_update_rows(update: UpdateResult) -> dict[str, str]:
    finished = "–" if update.finished_at is None else format_utc_time(update.finished_at)
    rows = {"State": _STATE_DESCRIPTIONS[update.state],
            "From": update.old.label,
            "To": "unknown" if update.new is None else update.new.label,
            "Started": format_utc_time(update.started_at),
            "Finished": finished}
    return {**rows, "Reason": update.message} if update.message else rows


def _create_update_status(updates: ServerUpdates) -> T.Callable[[], None]:
    """Show the versions and the last update, which are read again every few seconds, and shown
    again if they have changed. Return the function that does this at once."""
    running_label = get_running_version_label()

    def load_status() -> tuple:
        return (updates.is_update_requested(), read_available_release(updates.updates_dir),
                read_last_update(updates.updates_dir))

    @ui.refreshable
    def show_status() -> None:
        is_requested, available, update = shown["status"]
        if available is None:
            newest = "unknown, since the host has not looked for it yet"
        else:
            is_running = available.release.label == running_label
            newest = (f"{available.release.label}{', which is running' if is_running else ''}"
                      f" (checked {format_utc_time(available.checked_at)})")
        create_key_values({"Running version": running_label, "Newest release": newest})
        if is_requested:
            ui.label("An update is requested. The host starts it within seconds.").classes("busy")
        if update is not None:
            ui.label("Last update").classes("subsection-title")
            create_key_values(_get_update_rows(update))
            if update.log:
                ui.html(f"<pre>{html.escape(update.log)}</pre>", sanitize=False)

    def refresh_if_changed() -> None:
        if (status := load_status()) != shown["status"]:
            shown["status"] = status
            show_status.refresh()

    shown = {"status": load_status()}
    show_status()
    ui.timer(_REFRESH_INTERVAL_S, refresh_if_changed)
    return refresh_if_changed


def _create_update_form(updates: ServerUpdates, sessions: AccountSessions,
                        refresh_status: T.Callable[[], None]) -> None:
    """Create the form that requests an update. `ServerUpdates` checks the password and that the
    signed-in account is still an owner."""
    async def on_update_clicked(password: str) -> None:
        if await confirm_changes("Update the server", _CONSEQUENCES, "Update"):
            await run_admin_change(lambda actor: updates.request_update(password, actor), sessions,
                                   status_label, "Requested the update.", refresh_status)

    create_native_text_form(create_native_input, "Your password", "",
                            "Update to the newest release", on_update_clicked,
                            input_type="password", autocomplete="current-password")
    status_label = ui.label().classes("muted")


def register_server_update_page(updates: ServerUpdates | None, sessions: AccountSessions) -> None:
    """
    Args:
        updates: None if the server has no `config.ServerConfig.updates_dir`.
    """
    @ui.page(SERVER_UPDATE_PAGE_PATH, title="Server update · iRAP evaluation")
    def server_update_page() -> None:
        account = sessions.get_account()
        with create_page_frame(SERVER_UPDATE_PAGE_PATH, account):
            with ui.element("section").classes("panel"):
                ui.label("Server update").classes("section-title")
                if not is_owner(account):
                    ui.label("Only owners can update the server.").classes("error")
                    return
                if updates is None:
                    ui.label("Updates from this page are not set up. See docs/deployment.md of"
                             " irap-evaluation-server.").classes("muted")
                    return
                refresh_status = _create_update_status(updates)
                if (problem := updates.describe_problem()) is not None:
                    ui.label(f"Updates cannot be requested: {problem}").classes("error")
                    return
                _create_update_form(updates, sessions, refresh_status)
            if requests := updates.list_requests():
                with ui.element("section").classes("panel"):
                    ui.label("Requested updates").classes("section-title")
                    ui.html(make_table_html(["Time", "Account"], [
                        f"<tr><td>{format_utc_time(r.time)}</td><td>{html.escape(r.actor)}</td>"
                        f"</tr>" for r in requests]), sanitize=False)
