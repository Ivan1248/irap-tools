"""Updates with a fake of Podman and systemd, whose new release changes the data when it starts."""

import contextlib
import sqlite3
from pathlib import Path

import pytest

from irap_evaluation_server.host_update import (
    CURRENT_IMAGE,
    NUM_KEPT_BACKUPS,
    PREVIOUS_IMAGE,
    REHEARSAL_CONTAINER_NAME,
    SERVICE_NAME,
    CommandError,
    ContainerSetup,
    Image,
    Instance,
    Mount,
    ServerUpdate,
    main,
)
from irap_evaluation_server.update_files import (
    Release,
    read_available_release,
    read_last_update,
)

NEWEST_IMAGE = "registry/server:latest"
OLD = Image("old-id", Release("0.2.0", "a" * 40))
NEW = Image("new-id", Release("0.3.0", "b" * 40))


def read_rows(data_dir: Path) -> list[str]:
    with contextlib.closing(sqlite3.connect(data_dir / "archive.sqlite3")) as connection:
        return [row[0] for row in connection.execute("SELECT name FROM models")]


def add_row(data_dir: Path, name: str) -> None:
    with contextlib.closing(sqlite3.connect(data_dir / "archive.sqlite3")) as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS models (name TEXT)")
        connection.execute("INSERT INTO models VALUES (?)", (name,))
        connection.commit()


class FakeHost:
    """
    Attributes:
        failing: (Container name, image ID) of the servers that do not serve their pages.
        rehearsal_setup: The setup of the last rehearsal.
    """

    def __init__(self, instance: Instance):
        self.instance = instance
        self.names = {CURRENT_IMAGE: OLD, NEWEST_IMAGE: NEW}
        self.failing: set[tuple[str, str]] = set()
        self.is_service_running = True
        self.num_service_stops = 0
        self.rehearsal_setup: ContainerSetup | None = None
        self.rehearsal_image_id: str | None = None

    def get_image(self, name):
        return self.names[name]

    pull_image = get_image

    def tag_image(self, image_id, name):
        self.names[name] = {i.id: i for i in (OLD, NEW)}[image_id]

    def get_server_setup(self):
        return ContainerSetup(
            mounts=(Mount(self.instance.directory, "/irap-eval", False),
                    Mount(self.instance.data_dir, "/irap-eval/data", True),
                    Mount(self.instance.updates_dir / "requests", "/irap-eval/updates/requests",
                          True)),
            arguments=("/irap-eval/server.toml",))

    def start_rehearsal(self, image_id, setup):
        self.rehearsal_image_id, self.rehearsal_setup = image_id, setup
        [data_dir] = [m.source for m in setup.mounts if m.is_writable]
        add_row(data_dir, f"rehearsal of {image_id}")

    def remove_rehearsal(self):
        self.rehearsal_image_id = None

    def check_server(self, container_name, arguments):
        assert arguments == ("/irap-eval/server.toml",)
        if container_name == SERVICE_NAME:
            assert self.is_service_running
            image_id = self.names[CURRENT_IMAGE].id
        else:
            image_id = self.rehearsal_image_id
        if (container_name, image_id) in self.failing:
            raise CommandError(f"{container_name} is not served")

    def get_rehearsal_log(self):
        return "rehearsal log"

    def get_service_log(self):
        return "service log"

    def start_service(self):
        self.is_service_running = True
        if self.names[CURRENT_IMAGE] == NEW:
            add_row(self.instance.data_dir, "migrated")

    def stop_service(self):
        self.is_service_running = False
        self.num_service_stops += 1


@pytest.fixture
def instance(tmp_path) -> Instance:
    instance = Instance(tmp_path)
    (instance.updates_dir / "requests").mkdir(parents=True)
    (instance.data_dir / "submissions" / "1").mkdir(parents=True)
    (instance.data_dir / "submissions" / "1" / "predictions.parquet").write_text("predictions")
    (instance.data_dir / "uploads").mkdir()
    (instance.data_dir / "uploads" / "pending").write_text("upload")
    add_row(instance.data_dir, "m")
    return instance


@pytest.fixture
def host(instance) -> FakeHost:
    return FakeHost(instance)


def run_update(instance, host):
    result = ServerUpdate(instance, host, NEWEST_IMAGE).run()
    assert read_last_update(instance.updates_dir) == result  # What the app shows.
    assert result.old == OLD.release and result.finished_at is not None
    assert host.is_service_running and host.rehearsal_image_id is None
    assert not instance.rehearsal_dir.exists()
    return result


def test_update(instance, host):
    result = run_update(instance, host)
    assert (result.state, result.new, result.message) == ("updated", NEW.release, "")
    assert host.names[CURRENT_IMAGE] == NEW and host.names[PREVIOUS_IMAGE] == OLD
    assert read_rows(instance.data_dir) == ["m", "migrated"]  # Not by the rehearsal.
    assert read_available_release(instance.updates_dir).release == NEW.release
    [backup_dir] = instance.backups_dir.iterdir()
    assert read_rows(backup_dir) == ["m"]
    assert (backup_dir / "submissions" / "1" / "predictions.parquet").read_text() == "predictions"


def test_rehearsal_writes_only_to_copy(instance, host):
    run_update(instance, host)
    mounts = {m.destination: m for m in host.rehearsal_setup.mounts}
    assert [d for d, m in mounts.items() if m.is_writable] == ["/irap-eval/data"]
    assert mounts["/irap-eval/data"].source == instance.rehearsal_dir
    assert mounts["/irap-eval/data"].to_volume_option().endswith(":/irap-eval/data:rw")


def test_update_to_installed_release(instance, host):
    host.names[NEWEST_IMAGE] = OLD
    assert run_update(instance, host).state == "unchanged"
    assert host.num_service_stops == 0


def test_update_refused_by_rehearsal(instance, host):
    host.failing.add((REHEARSAL_CONTAINER_NAME, NEW.id))
    result = run_update(instance, host)
    assert (result.state, result.log) == ("rejected", "rehearsal log")
    assert "is not served" in result.message
    assert host.num_service_stops == 0 and host.names[CURRENT_IMAGE] == OLD
    assert read_rows(instance.data_dir) == ["m"]


def test_update_refused_without_data_mount(instance, host, monkeypatch):
    monkeypatch.setattr(host, "get_server_setup", lambda: ContainerSetup((), ()))
    result = run_update(instance, host)
    assert result.state == "rejected" and "no mount" in result.message
    assert host.num_service_stops == 0


def test_rollback(instance, host):
    host.failing.add((SERVICE_NAME, NEW.id))
    result = run_update(instance, host)
    assert (result.state, result.log) == ("rolled_back", "service log")
    assert host.names[CURRENT_IMAGE] == OLD
    assert read_rows(instance.data_dir) == ["m"]
    assert (instance.data_dir / "submissions" / "1" / "predictions.parquet").is_file()
    [failed_dir] = instance.backups_dir.iterdir()
    assert failed_dir.name.startswith("failed.")
    assert read_rows(failed_dir) == ["m", "migrated"]


def test_rollback_after_failed_backup(instance, host, monkeypatch):
    """Without a complete backup, the data stay, since the new release has not run."""
    def fail(*args, **kwargs):
        raise OSError("No space left on device")

    update = ServerUpdate(instance, host, NEWEST_IMAGE)
    monkeypatch.setattr(update, "_rehearse", lambda new, setup: None)
    monkeypatch.setattr("irap_evaluation_server.host_update.shutil.copytree", fail)
    result = update.run()
    assert result.state == "rolled_back" and "No space left" in result.message
    assert host.is_service_running and host.names[CURRENT_IMAGE] == OLD
    assert read_rows(instance.data_dir) == ["m"]


def test_failed_rollback(instance, host):
    host.failing |= {(SERVICE_NAME, NEW.id), (SERVICE_NAME, OLD.id)}
    with pytest.raises(CommandError):
        ServerUpdate(instance, host, NEWEST_IMAGE).run()
    result = read_last_update(instance.updates_dir)
    assert result.state == "failed" and "could not be restored" in result.message


def test_old_backups_are_removed(instance, host):
    names = [f"data.2026-01-0{i}T000000Z" for i in range(1, NUM_KEPT_BACKUPS + 2)]
    for name in [*names, "failed.2026-01-01T000000Z"]:
        (instance.backups_dir / name).mkdir(parents=True)
    run_update(instance, host)
    remaining = sorted(p.name for p in instance.backups_dir.iterdir())
    assert len(remaining) == NUM_KEPT_BACKUPS + 1
    assert remaining[:NUM_KEPT_BACKUPS - 1] == names[2:]
    assert remaining[-1] == "failed.2026-01-01T000000Z"


def run_backup(instance: Instance, target_dir: Path) -> None:
    main(["backup", "--instance-dir", str(instance.directory), "--target-dir", str(target_dir)])


def test_backup(instance, tmp_path):
    target_dir = instance.backups_dir / "copy"
    run_backup(instance, target_dir)
    assert read_rows(target_dir) == ["m"]
    assert (target_dir / "submissions" / "1" / "predictions.parquet").read_text() == "predictions"
    assert not (target_dir / "uploads").exists()
    assert [p.name for p in instance.backups_dir.iterdir()] == ["copy"]


def test_backup_refuses_existing_target(instance, tmp_path):
    target_dir = tmp_path / "copy"
    target_dir.mkdir()
    with pytest.raises(FileExistsError):
        run_backup(instance, target_dir)
    assert not any(target_dir.iterdir())
