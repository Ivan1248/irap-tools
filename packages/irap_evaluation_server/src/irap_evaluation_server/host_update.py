"""Updates of the server's container, run on its host by systemd (`deployment/quadlet/`).

The command `check` pulls the newest release and tells the app about it (`update_files`). The
command `update` installs it:

1. It pulls the newest release and runs it on a copy of the data, with the other mounts read-only.
   If the pages are not served (`server_check`), the update ends, and the server was not touched.
2. It stops the server, copies the data directory to `backups/`, and starts the new release. If that
   does not serve the pages, it restores the old release and the copied data, and keeps the data of
   the failed release for inspection.

The command `backup` copies the data of the running or stopped server.

The instance directory on the host has `data/` (`config.ServerConfig.data_dir`), `updates/`
(`update_files`), `backups/`, and `rehearsal/` while a release is tested.

It runs from a checkout, without an installation, since it uses only the standard library::

    PYTHONPATH=packages/irap_evaluation_server/src python3 -m irap_evaluation_server.host_update \\
        update --instance-dir ~/data/irap-eval
"""

import argparse
import contextlib
import dataclasses as dc
import json
import logging
import shutil
import sqlite3
import subprocess
import sys
import typing as T
from pathlib import Path

from .database import get_utc_now
from .update_files import (
    Release,
    UpdateResult,
    UpdateState,
    get_request_path,
    write_available_release,
    write_last_update,
)

_logger = logging.getLogger(__name__)

DEFAULT_IMAGE = "ghcr.io/ivan1248/irap-eval-server:latest"
#: The name of the container and of its systemd service (`irap-eval-server.container`).
SERVICE_NAME = "irap-eval-server"
#: The image that the service runs, and the one that it ran before the last update.
CURRENT_IMAGE = "localhost/irap-eval-server:current"
PREVIOUS_IMAGE = "localhost/irap-eval-server:previous"
REHEARSAL_CONTAINER_NAME = "irap-eval-rehearsal"
NUM_KEPT_BACKUPS = 3
_NUM_LOG_LINES = 40
_VERSION_LABEL = "org.opencontainers.image.version"
_REVISION_LABEL = "org.opencontainers.image.revision"


@dc.dataclass(frozen=True)
class Image:
    """
    Attributes:
        id: The ID of the local image, the hash of its configuration.
    """

    id: str
    release: Release


@dc.dataclass(frozen=True)
class Mount:
    """A bind mount of a container."""

    source: Path
    destination: str
    is_writable: bool

    def to_volume_option(self) -> str:
        return f"{self.source}:{self.destination}:{'rw' if self.is_writable else 'ro'}"


@dc.dataclass(frozen=True)
class ContainerSetup:
    """
    Attributes:
        arguments: The arguments of the server, i.e. the path of its configuration in the
            container.
    """

    mounts: tuple[Mount, ...]
    arguments: tuple[str, ...]


class CommandError(Exception):
    """A command of `podman` or `systemctl` failed, or the server does not serve its pages."""


class ContainerHost:
    """The commands of Podman and systemd that an update needs."""

    @staticmethod
    def _run(*command: str) -> str:
        """Run a command and return its output.

        Raises:
            CommandError: If it fails.
        """
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise CommandError(f"{' '.join(command[:3])} failed with status {result.returncode}:"
                               f" {result.stderr.strip() or result.stdout.strip()}")
        return result.stdout

    @staticmethod
    def _read_log(*command: str) -> str:
        """Run a command that prints a log. Return both of its streams in order, which `_run` does
        not do."""
        return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True).stdout

    def get_image(self, name: str) -> Image:
        """
        Raises:
            CommandError: If there is no such local image, or it lacks the labels of a release.
        """
        [description] = json.loads(self._run("podman", "image", "inspect", name))
        labels = description["Labels"] or {}
        if not (labels.get(_VERSION_LABEL) and labels.get(_REVISION_LABEL)):
            raise CommandError(f"The image {name} has no labels {_VERSION_LABEL} and"
                               f" {_REVISION_LABEL}.")
        return Image(description["Id"], Release(labels[_VERSION_LABEL], labels[_REVISION_LABEL]))

    def pull_image(self, name: str) -> Image:
        self._run("podman", "pull", "--quiet", name)
        return self.get_image(name)

    def tag_image(self, image_id: str, name: str) -> None:
        self._run("podman", "tag", image_id, name)

    def get_server_setup(self) -> ContainerSetup:
        """Return the mounts and arguments of the running server.

        Raises:
            CommandError: If it is not running.
        """
        [description] = json.loads(self._run("podman", "container", "inspect", SERVICE_NAME))
        return ContainerSetup(
            mounts=tuple(Mount(Path(m["Source"]).resolve(), m["Destination"], m["RW"])
                         for m in description["Mounts"] if m["Type"] == "bind"),
            arguments=tuple(description["Config"]["Cmd"]))

    def start_rehearsal(self, image_id: str, setup: ContainerSetup) -> None:
        """Start a server with the restrictions of the service (`irap-eval-server.container`), but
        without a published port."""
        volume_options = [o for m in setup.mounts for o in ("--volume", m.to_volume_option())]
        self._run("podman", "run", "--detach", "--init", "--cap-drop", "all",
                  "--security-opt", "no-new-privileges", "--name", REHEARSAL_CONTAINER_NAME,
                  *volume_options, image_id, *setup.arguments)

    def remove_rehearsal(self) -> None:
        self._run("podman", "rm", "--force", "--ignore", REHEARSAL_CONTAINER_NAME)

    def check_server(self, container_name: str, arguments: T.Sequence[str]) -> None:
        """Wait until the server in a container serves its pages (`server_check`).

        Raises:
            CommandError: If it does not, or has stopped.
        """
        self._run("podman", "exec", container_name, "irap-eval-server-check", *arguments)

    def get_rehearsal_log(self) -> str:
        return self._read_log("podman", "logs", "--tail", str(_NUM_LOG_LINES),
                              REHEARSAL_CONTAINER_NAME)

    def get_service_log(self) -> str:
        return self._read_log("journalctl", "--user", "--unit", SERVICE_NAME, "--output", "cat",
                              "--no-pager", "--lines", str(_NUM_LOG_LINES))

    def start_service(self) -> None:
        # A service that failed several times in a row does not start otherwise. This fails if
        # systemd has not loaded the service, which then has not failed either.
        subprocess.run(["systemctl", "--user", "reset-failed", SERVICE_NAME], capture_output=True)
        self._run("systemctl", "--user", "start", SERVICE_NAME)

    def stop_service(self) -> None:
        self._run("systemctl", "--user", "stop", SERVICE_NAME)


@dc.dataclass(frozen=True)
class Instance:
    """The directory of a server on its host (see the module docstring)."""

    directory: Path

    @property
    def data_dir(self) -> Path:
        return self.directory / "data"

    @property
    def updates_dir(self) -> Path:
        return self.directory / "updates"

    @property
    def backups_dir(self) -> Path:
        return self.directory / "backups"

    @property
    def rehearsal_dir(self) -> Path:
        return self.directory / "rehearsal"


def copy_live_data(data_dir: Path, target_dir: Path) -> None:
    """Copy the data of a running server without the uploads, the sessions and the backups of
    migrations.

    The databases are copied with the SQLite backup API, so that each copy is consistent, and
    before the prediction files, so that the files of all submissions are in the copy, unless they
    are deleted meanwhile.
    """
    target_dir.mkdir(mode=0o700)  # The data has the password hashes.
    for path in sorted(data_dir.glob("*.sqlite3")):
        if ".backup" in path.suffixes:
            continue
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as source, \
                contextlib.closing(sqlite3.connect(target_dir / path.name)) as target:
            source.backup(target)
    shutil.copytree(data_dir, target_dir, dirs_exist_ok=True, symlinks=True,
                    ignore=shutil.ignore_patterns("*.sqlite3", "*.sqlite3-*", "*.backup*",
                                                  "uploads", "nicegui_storage"))


def make_rehearsal_setup(setup: ContainerSetup, data_dir: Path,
                         copied_data_dir: Path) -> ContainerSetup:
    """Make the setup of a rehearsal, which has the copied data and can write nothing else.

    Raises:
        CommandError: If the server does not have `data_dir` as a mount of its own.
    """
    if data_dir not in [m.source for m in setup.mounts]:
        raise CommandError(f"The container of the server has no mount of {data_dir}.")
    return dc.replace(setup, mounts=tuple(
        dc.replace(m, source=copied_data_dir) if m.source == data_dir
        else dc.replace(m, is_writable=False) for m in setup.mounts))


def _write_directory_atomically(target_dir: Path, write: T.Callable[[Path], None]) -> None:
    """Write a directory with `write` under a temporary name, and rename it to `target_dir` when it
    is complete. So `target_dir` does not exist with incomplete content, also if the process is
    killed."""
    partial_dir = target_dir.with_name(f"partial.{target_dir.name}")
    try:
        write(partial_dir)
    except BaseException:
        shutil.rmtree(partial_dir, ignore_errors=True)
        raise
    partial_dir.rename(target_dir)


def back_up_live_data(data_dir: Path, target_dir: Path) -> None:
    """Copy the data of a running or stopped server (`copy_live_data`) to a new directory, and
    create its parent directories if needed.

    Raises:
        FileExistsError: If `target_dir` exists.
    """
    if target_dir.exists():
        raise FileExistsError(f"{target_dir} exists.")
    target_dir.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_directory_atomically(target_dir, lambda d: copy_live_data(data_dir, d))


def _back_up_data(data_dir: Path, backup_dir: Path) -> None:
    """Copy the data of a stopped server without the uploads. `backup_dir` exists only once the copy
    is complete, so that incomplete data are never restored, also if the update is killed."""
    backup_dir.parent.mkdir(mode=0o700, exist_ok=True)
    _write_directory_atomically(backup_dir, lambda d: shutil.copytree(
        data_dir, d, symlinks=True, ignore=shutil.ignore_patterns("uploads")))


def _remove_old_backups(backups_dir: Path) -> None:
    """Keep the latest `NUM_KEPT_BACKUPS` backups. The data of failed releases is kept."""
    for path in sorted(backups_dir.glob("data.*"))[:-NUM_KEPT_BACKUPS]:
        shutil.rmtree(path)


class ServerUpdate:
    """An update of the server to a release (see the module docstring). It writes its state for
    the app."""

    def __init__(self, instance: Instance, host: ContainerHost, image_name: str):
        self._instance = instance
        self._host = host
        self._image_name = image_name
        self._current = host.get_image(CURRENT_IMAGE)
        self._result = UpdateResult("running", self._current.release, None, get_utc_now())

    def _set_result(self, **changes: T.Any) -> None:
        self._result = dc.replace(self._result, **changes)
        write_last_update(self._instance.updates_dir, self._result)

    def _finish(self, state: UpdateState, **changes: T.Any) -> UpdateResult:
        self._set_result(state=state, finished_at=get_utc_now(), **changes)
        return self._result

    def run(self) -> UpdateResult:
        """Run the update. Return its result, also if it is refused or rolled back.

        Raises:
            Exception: If the old version could not be restored.
        """
        self._set_result()
        try:
            new = self._host.pull_image(self._image_name)
            write_available_release(self._instance.updates_dir, new.release)
            self._set_result(new=new.release)
            if new.id == self._current.id:
                return self._finish("unchanged")
            setup = self._host.get_server_setup()
            self._rehearse(new, setup)
        except Exception as e:
            _logger.exception("The update was refused.")
            return self._finish("rejected", message=str(e))
        return self._install(new, setup.arguments)

    def _remove_rehearsal(self) -> None:
        self._host.remove_rehearsal()
        shutil.rmtree(self._instance.rehearsal_dir, ignore_errors=True)

    def _rehearse(self, new: Image, setup: ContainerSetup) -> None:
        """Check that the new release serves its pages with a copy of the data.

        Raises:
            CommandError: If it does not.
        """
        copied_data_dir = self._instance.rehearsal_dir
        self._remove_rehearsal()  # Of an interrupted update.
        try:
            copy_live_data(self._instance.data_dir, copied_data_dir)
            self._host.start_rehearsal(new.id, make_rehearsal_setup(
                setup, self._instance.data_dir, copied_data_dir))
            try:
                self._host.check_server(REHEARSAL_CONTAINER_NAME, setup.arguments)
            except CommandError:
                self._set_result(log=self._host.get_rehearsal_log())
                raise
        finally:
            self._remove_rehearsal()

    def _install(self, new: Image, server_arguments: tuple[str, ...]) -> UpdateResult:
        """Replace the running version by the new release, or restore it."""
        backups_dir = self._instance.backups_dir
        time_text = f"{self._result.started_at:%Y-%m-%dT%H%M%SZ}"
        backup_dir = backups_dir / f"data.{time_text}"
        try:
            self._host.stop_service()
            _back_up_data(self._instance.data_dir, backup_dir)
            self._host.tag_image(self._current.id, PREVIOUS_IMAGE)
            self._host.tag_image(new.id, CURRENT_IMAGE)
            self._host.start_service()
            self._host.check_server(SERVICE_NAME, server_arguments)
        except Exception as e:  # The server must not stay stopped, also after a bug.
            _logger.exception("The installation failed.")
            self._set_result(message=str(e), log=self._host.get_service_log())
            try:
                self._restore(backup_dir, backups_dir / f"failed.{time_text}", server_arguments)
            except Exception as restore_error:
                self._finish("failed", message=f"{e} Then the old version could not be restored:"
                                               f" {restore_error}")
                raise
            return self._finish("rolled_back")
        result = self._finish("updated")
        _remove_old_backups(backups_dir)
        return result

    def _restore(self, backup_dir: Path, failed_data_dir: Path,
                 server_arguments: tuple[str, ...]) -> None:
        """Restore the old version, and its data if the new one may have changed them, i.e. if
        there is a backup."""
        self._host.stop_service()
        if backup_dir.exists():
            self._instance.data_dir.rename(failed_data_dir)
            backup_dir.rename(self._instance.data_dir)
        self._host.tag_image(self._current.id, CURRENT_IMAGE)
        self._host.start_service()
        self._host.check_server(SERVICE_NAME, server_arguments)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Updates and backups of the evaluation server's container.")
    common_parser = argparse.ArgumentParser(add_help=False)
    common_parser.add_argument("--instance-dir", type=Path, required=True,
                               help="The directory with data/ and updates/ of the server.")
    command_parsers = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (("check", "Look for a new release."),
                               ("update", "Install the newest release.")):
        command_parser = command_parsers.add_parser(command, parents=[common_parser],
                                                    help=help_text)
        command_parser.add_argument("--image", default=DEFAULT_IMAGE,
                                    help="The image of the newest release (default: %(default)s).")
    backup_parser = command_parsers.add_parser(
        "backup", parents=[common_parser], help="Copy the data of the running or stopped server.")
    backup_parser.add_argument("--target-dir", type=Path, required=True,
                               help="The directory of the copy, which must not exist.")
    args = parser.parse_args(argv)
    instance = Instance(args.instance_dir.resolve())
    if args.command == "backup":
        back_up_live_data(instance.data_dir, args.target_dir)
        print(f"The data are copied to {args.target_dir}.")
        return
    host = ContainerHost()
    if args.command == "check":
        release = host.pull_image(args.image).release
        write_available_release(instance.updates_dir, release)
        print(f"The newest release is {release.label}.")
        return
    # Before the update, so that systemd does not start it again if it fails, and a request during
    # the update starts another one.
    get_request_path(instance.updates_dir).unlink(missing_ok=True)
    result = ServerUpdate(instance, host, args.image).run()
    print("\n".join(filter(None, (f"{result.state}: {result.old.label} ->"
                                  f" {'unknown' if result.new is None else result.new.label}",
                                  result.message, result.log))))
    if result.state not in ("updated", "unchanged"):
        sys.exit(1)


if __name__ == "__main__":
    main()
