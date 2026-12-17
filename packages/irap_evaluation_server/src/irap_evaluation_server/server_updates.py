"""The requests of server updates by owners, and what the host reports about them.

The app cannot update itself. An owner's request creates a file (`update_files`), and the host of
the container then runs the update (`host_update`), which tests the newest release on a copy of the
data, installs it, and restores the old version if it does not work.
"""

import dataclasses as dc
import importlib.metadata
import os
from datetime import datetime
from pathlib import Path

from .accounts import AccountStore, check_is_owner
from .database import begin_write, connect, get_utc_now
from .update_files import Release, get_request_path

#: The environment variable with the Git commit of the container image (`Containerfile`).
_REVISION_VARIABLE = "IRAP_EVAL_REVISION"


def get_running_version_label() -> str:
    """Return `Release.label` of this server, or only its version if it does not run in a container
    image with a known commit. An editable install updates the version only when it is installed
    again."""
    version = importlib.metadata.version("irap-evaluation-server")
    revision = os.environ.get(_REVISION_VARIABLE)
    return Release(version, revision).label if revision else version


@dc.dataclass(frozen=True)
class UpdateRequest:
    actor: str
    time: datetime


class ServerUpdates:
    """The updates of this server, whose requests are logged in the accounts database.

    Each operation opens its own database connection, so it can be used from several threads.
    """

    def __init__(self, updates_dir: Path, accounts: AccountStore):
        """
        Args:
            updates_dir: The directory of `update_files`.
        """
        self.updates_dir = updates_dir
        self.accounts = accounts

    def describe_problem(self) -> str | None:
        """Return why updates cannot be requested, or None."""
        requests_dir = get_request_path(self.updates_dir).parent
        return None if requests_dir.is_dir() else f"There is no directory {requests_dir}."

    def is_update_requested(self) -> bool:
        """Return whether a request waits for the host to start the update."""
        return get_request_path(self.updates_dir).exists()

    def request_update(self, password: str, actor: str) -> UpdateRequest:
        """Ask the host to update the server to the newest release, and log it.

        Args:
            password: The password of `actor`, so that an open session is not enough.
            actor: The name of the owner who requests it.

        Raises:
            ValueError: If the password is wrong, `actor` is not an owner, or an update is
                already requested.
        """
        if self.accounts.verify(actor, password) is None:
            raise ValueError("The password is wrong.")
        request = UpdateRequest(actor, get_utc_now())
        with begin_write(self.accounts.database_path) as connection:
            check_is_owner(connection, actor, "Only owners can update the server.")
            connection.execute("INSERT INTO update_request_log (actor, time) VALUES (?, ?)",
                               (request.actor, request.time.isoformat()))
            try:
                # In the transaction, so that a request that cannot be made is not logged.
                get_request_path(self.updates_dir).touch(exist_ok=False)
            except FileExistsError:
                raise ValueError("An update is already requested.") from None
        return request

    def list_requests(self) -> list[UpdateRequest]:
        """Return the log of the requests, the latest first."""
        with connect(self.accounts.database_path) as connection:
            rows = connection.execute("SELECT actor, time FROM update_request_log"
                                      " ORDER BY rowid DESC").fetchall()
        return [UpdateRequest(r["actor"], datetime.fromisoformat(r["time"])) for r in rows]
