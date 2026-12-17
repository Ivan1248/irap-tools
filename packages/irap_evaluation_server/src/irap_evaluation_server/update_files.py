"""The files with which the app and the host of its container exchange server updates.

The directory of the updates (`config.ServerConfig.updates_dir`) has:

- `requests/update`: the request of an owner (`server_updates`), which the app creates and the host
  deletes. Its existence is the request. The host does not read it, so that a compromised app can
  only start an update to the newest release.
- `available_release.json` (`AvailableRelease`) and `last_update.json` (`UpdateResult`): what the
  host tells the app (`host_update`). The container can only read them.

This module, `database` and `host_update` use only the standard library, since the host runs them
outside the container, without the dependencies of the app. The host and the app can have different
versions of this module, so a new field needs a default for files without it.
"""

import dataclasses as dc
import json
import os
import typing as T
from datetime import datetime
from pathlib import Path

from .database import get_utc_now

_REQUESTS_DIR_NAME = "requests"
_REQUEST_FILE_NAME = "update"
_AVAILABLE_RELEASE_FILE_NAME = "available_release.json"
_LAST_UPDATE_FILE_NAME = "last_update.json"

UpdateState = T.Literal["running", "updated", "unchanged", "rejected", "rolled_back", "failed"]


@dc.dataclass(frozen=True)
class Release:
    """A container image of the server.

    Attributes:
        version: The version of irap-evaluation-server.
        revision: The hash of the Git commit that it was built from.
    """

    version: str
    revision: str

    @property
    def label(self) -> str:
        """E.g. '0.3.0 (1a0174e)'."""
        return f"{self.version} ({self.revision[:7]})"


@dc.dataclass(frozen=True)
class AvailableRelease:
    """The newest release.

    Attributes:
        checked_at: When the host asked the registry, in UTC.
    """

    release: Release
    checked_at: datetime


@dc.dataclass(frozen=True)
class UpdateResult:
    """The state of the last update.

    Attributes:
        new: The release of the update, or None if it is not known, e.g. without a connection to
            the registry.
        message: Why the update was not done, or ''.
        log: The end of the log of the version that did not work, or ''.
        finished_at: None while the update is running, or if the host stopped during it.
    """

    state: UpdateState
    old: Release
    new: Release | None
    started_at: datetime
    finished_at: datetime | None = None
    message: str = ""
    log: str = ""


def get_request_path(updates_dir: Path) -> Path:
    return updates_dir / _REQUESTS_DIR_NAME / _REQUEST_FILE_NAME


def _write_json(path: Path, value: AvailableRelease | UpdateResult) -> None:
    """Replace the file at once, so that a reader does not see a part of it."""
    temporary_path = path.with_name(f"{path.name}.new")
    temporary_path.write_text(json.dumps(dc.asdict(value), default=datetime.isoformat, indent=2),
                              encoding="utf-8")
    os.replace(temporary_path, path)


def _read_json(path: Path) -> dict[str, T.Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def write_available_release(updates_dir: Path, release: Release) -> None:
    _write_json(updates_dir / _AVAILABLE_RELEASE_FILE_NAME,
                AvailableRelease(release, get_utc_now()))


def read_available_release(updates_dir: Path) -> AvailableRelease | None:
    """Return the newest release, or None if the host has not looked for it yet."""
    if (table := _read_json(updates_dir / _AVAILABLE_RELEASE_FILE_NAME)) is None:
        return None
    return AvailableRelease(Release(**table["release"]),
                            datetime.fromisoformat(table["checked_at"]))


def write_last_update(updates_dir: Path, result: UpdateResult) -> None:
    _write_json(updates_dir / _LAST_UPDATE_FILE_NAME, result)


def read_last_update(updates_dir: Path) -> UpdateResult | None:
    """Return the state of the last update, or None if there was none."""
    if (table := _read_json(updates_dir / _LAST_UPDATE_FILE_NAME)) is None:
        return None
    new, finished_at = table["new"], table["finished_at"]
    return UpdateResult(
        state=table["state"], old=Release(**table["old"]),
        new=None if new is None else Release(**new),
        started_at=datetime.fromisoformat(table["started_at"]),
        finished_at=None if finished_at is None else datetime.fromisoformat(finished_at),
        message=table["message"], log=table["log"])
