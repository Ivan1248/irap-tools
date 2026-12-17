"""Checks a container image of the evaluation server with a small synthetic dataset, and the update
from a previous image (`.github/workflows/evaluation-server.yml`).

It makes a data directory with models, an ensemble and accounts with the previous image, then runs
the new image on it, which migrates the databases. It checks that the new image serves the pages,
also those for owners, scores all files and knows the accounts, and that no server logs a traceback.
Without a previous image, the new one makes the data directory.

Usage, from the irap-tools checkout:
    uv run --project packages/irap_evaluation_server --extra test python \\
        packages/irap_evaluation_server/deployment/check_image.py <image> \\
        [--previous-image <image>] [--engine podman]
"""

import argparse
import contextlib
import http.cookiejar
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import typing as T
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from irap_data.attrs import get_attrs_to_include
from irap_evaluation import REFERENCE_SET_NAME

from irap_evaluation_server.archive import DATABASE_FILE_NAME
from irap_evaluation_server.components.routes import (
    ACCOUNTS_PAGE_PATH,
    REGISTER_ENDPOINT_PATH,
    SCORES_PAGE_PATH,
    SIGN_IN_ENDPOINT_PATH,
    get_method_page_path,
    get_model_page_path,
    get_predictions_download_path,
    get_scores_download_path,
)
from irap_evaluation_server.config import DEFAULT_PORT
from irap_evaluation_server.server_check import find_problems, list_checked_paths, make_opener

PACKAGES_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PACKAGES_DIR / "irap_evaluation" / "tests"))

from synthetic_vietnam import DATASET, write_metadata_dir

CONTAINER_NAME = "irap-eval-image-check"
PORT = 8610
CONFIG_PATH = "/irap-eval/server.toml"
CONFIG = f"""
data_dir = "data"
host = "0.0.0.0"

[datasets.{DATASET}]
dataset_dir = "/datasets/{DATASET}"
"""
ACCOUNT_NAMES = ("First", "Second")
PASSWORD = "a password of the image check"
START_TIMEOUT_S = 120
SCORING_TIMEOUT_S = 600


def run_command(*command: str) -> str:
    """Run a command and return its standard output. Its standard error is shown."""
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True).stdout


def make_volume_options(work_dir: Path) -> list[str]:
    return ["--volume", f"{work_dir}/instance:/irap-eval",
            "--volume", f"{work_dir}/datasets:/datasets:ro"]


def get_log(engine: str) -> str:
    return subprocess.run([engine, "logs", CONTAINER_NAME], check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True).stdout


@contextlib.contextmanager
def run_server(engine: str, image: str, work_dir: Path) -> T.Iterator[str]:
    """Run the server of an image while the block runs. Yield its URL.

    Raises:
        RuntimeError: If the log has a traceback at the end of the block.
    """
    run_command(engine, "run", "--detach", "--init", "--name", CONTAINER_NAME,
                "--publish", f"127.0.0.1:{PORT}:{DEFAULT_PORT}", *make_volume_options(work_dir),
                image, CONFIG_PATH)
    try:
        yield f"http://127.0.0.1:{PORT}"
        if "Traceback (most recent call last)" in get_log(engine):
            raise RuntimeError("The log of the server has a traceback.")
    except BaseException:
        print(f"The log of {image}:\n{get_log(engine)}", file=sys.stderr)
        raise
    finally:
        run_command(engine, "rm", "--force", CONTAINER_NAME)


def check_served(url: str, paths: T.Iterable[str], timeout_s: float,
                 opener: urllib.request.OpenerDirector | None = None) -> None:
    """
    Raises:
        RuntimeError: If a path is not served before the time is over.
    """
    if problems := find_problems(url, paths, timeout_s, opener):
        raise RuntimeError(f"Not served: {problems}")


def submit_account_form(url: str, name: str, **fields: str) -> urllib.request.OpenerDirector:
    """Register or sign in with a form of the server. Return an opener that is signed in.

    Raises:
        RuntimeError: If the server refuses it.
    """
    opener = make_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    data = urllib.parse.urlencode({"name": name, "password": PASSWORD, **fields}).encode("ascii")
    with opener.open(url, data=data) as response:
        if urllib.parse.urlsplit(response.url).path != SCORES_PAGE_PATH:
            raise RuntimeError(f"{url} refused the account {name}.")
    return opener


def check_accounts(url: str) -> None:
    """Check that the accounts can sign in, and that the first one, which is an owner, is served the
    restricted pages."""
    owner_opener = [submit_account_form(url + SIGN_IN_ENDPOINT_PATH, name)
                    for name in ACCOUNT_NAMES][0]
    check_served(url, list_checked_paths([DATASET]), START_TIMEOUT_S, owner_opener)
    with owner_opener.open(url + ACCOUNTS_PAGE_PATH) as response:
        if ACCOUNT_NAMES[1] not in response.read().decode("utf-8"):
            raise RuntimeError("The Accounts page does not show the accounts to the first one.")


def list_values(archive_path: Path, table: str, column: str = "id") -> list[T.Any]:
    with contextlib.closing(sqlite3.connect(f"{archive_path.as_uri()}?mode=ro",
                                            uri=True)) as connection:
        return [row[0] for row in connection.execute(
            f"SELECT DISTINCT {column} FROM {table} ORDER BY {column}")]


def check_scores(url: str, submission_ids: T.Iterable[int]) -> None:
    """Wait until all files are scored, and check that their scores have values."""
    paths = [get_scores_download_path(i, REFERENCE_SET_NAME) for i in submission_ids]
    check_served(url, paths, SCORING_TIMEOUT_S)
    for path in paths:
        with urllib.request.urlopen(url + path) as response:
            if not json.load(response)["metrics"]:
                raise RuntimeError(f"{path} has no metrics.")


def check_image(engine: str, image: str, previous_image: str, work_dir: Path) -> None:
    (work_dir / "instance").mkdir()
    (work_dir / "instance" / "server.toml").write_text(CONFIG, encoding="utf-8")
    write_metadata_dir(work_dir / "datasets" / DATASET, num_training_roads=4, num_test_roads=4,
                       attribute_to_codes={a: (1, 2, 3) for a in get_attrs_to_include()})

    print(f"Making a data directory with {previous_image}.")
    run_command(engine, "run", "--rm", "--entrypoint", "python", *make_volume_options(work_dir),
                previous_image,
                "/app/packages/irap_evaluation_server/scripts/add_synthetic_predictions.py",
                CONFIG_PATH, DATASET)
    with run_server(engine, previous_image, work_dir) as url:
        check_served(url, [SCORES_PAGE_PATH], START_TIMEOUT_S)
        for name in ACCOUNT_NAMES:
            submit_account_form(url + REGISTER_ENDPOINT_PATH, name, repeated_password=PASSWORD)
    archive_path = work_dir / "instance" / "data" / DATABASE_FILE_NAME
    submission_ids, model_ids = (list_values(archive_path, t) for t in ("submissions", "models"))
    method_names = list_values(archive_path, "models", "method_name")

    print(f"Running {image} on it.")
    start_time_s = time.monotonic()
    with run_server(engine, image, work_dir) as url:
        print(run_command(engine, "exec", CONTAINER_NAME, "irap-eval-server-check", "--timeout",
                          str(START_TIMEOUT_S), CONFIG_PATH).strip())
        check_accounts(url)
        check_scores(url, submission_ids)
        check_served(url, [*map(get_model_page_path, model_ids),
                           *(get_method_page_path(DATASET, name) for name in method_names),
                           *map(get_predictions_download_path, submission_ids)], START_TIMEOUT_S)
        if (new_ids := list_values(archive_path, "submissions")) != submission_ids:
            raise RuntimeError(f"The files {submission_ids} became {new_ids}.")
    print(f"{image} serves {len(model_ids)} models with {len(submission_ids)} scored files"
          f" ({time.monotonic() - start_time_s:.0f} s).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Checks a container image of the server.")
    parser.add_argument("image", help="The image to check.")
    parser.add_argument("--previous-image", help="The image that makes the data directory"
                                                 " (default: the checked image).")
    parser.add_argument("--engine", default="docker", choices=("docker", "podman"))
    args = parser.parse_args()
    # With Docker, the files of the server belong to root, so they may not be removable.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work_dir:
        check_image(args.engine, args.image, args.previous_image or args.image,
                    Path(work_dir).resolve())


if __name__ == "__main__":
    main()
