"""The `irap-eval-server-check <config.toml>` command, which checks that a running server serves its
pages, e.g. after an update (`host_update`). It runs on the computer, or in the container, of the
server.

It requests the pages without a browser and an account. This runs the code that builds a page, but
not the loading of data that starts when a browser connects. The pages for admins and owners only
show that they are restricted. `deployment/check_image.py` checks them with an account.
"""

import argparse
import http.client
import sys
import time
import typing as T
import urllib.error
import urllib.request
from pathlib import Path

from .components.routes import (
    ACCOUNTS_PAGE_PATH,
    ACTION_LOG_PAGE_PATH,
    ANALYSIS_PAGE_PATH,
    DATASETS_PAGE_PATH,
    DISPLAY_SETTINGS_PAGE_PATH,
    METHODOLOGY_PAGE_PATH,
    MODELS_PAGE_PATH,
    REGISTER_PAGE_PATH,
    SCORES_PAGE_PATH,
    SERVER_UPDATE_PAGE_PATH,
    SIGN_IN_PAGE_PATH,
    make_query_path,
)
from .config import load_server_config

DEFAULT_TIMEOUT_S = 300
_REQUEST_TIMEOUT_S = 30
_RETRY_INTERVAL_S = 1

#: The pages with the query parameter `dataset`.
_DATASET_PAGE_PATHS = (SCORES_PAGE_PATH, ANALYSIS_PAGE_PATH, MODELS_PAGE_PATH, DATASETS_PAGE_PATH)
_OTHER_PAGE_PATHS = (METHODOLOGY_PAGE_PATH, ACTION_LOG_PAGE_PATH, ACCOUNTS_PAGE_PATH,
                     DISPLAY_SETTINGS_PAGE_PATH, SERVER_UPDATE_PAGE_PATH, SIGN_IN_PAGE_PATH,
                     REGISTER_PAGE_PATH)


def list_checked_paths(datasets: T.Iterable[str]) -> list[str]:
    return [*(make_query_path(path, {"dataset": dataset})
              for dataset in datasets for path in _DATASET_PAGE_PATHS), *_OTHER_PAGE_PATHS]


def make_opener(*handlers: urllib.request.BaseHandler) -> urllib.request.OpenerDirector:
    """Make an opener of URLs on this computer, without the proxy of the environment."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), *handlers)


def _find_problem(url: str, opener: urllib.request.OpenerDirector) -> str | None:
    """Request a page. Return why it is not served, or None."""
    try:
        with opener.open(url, timeout=_REQUEST_TIMEOUT_S) as response:
            response.read()
    except urllib.error.HTTPError as e:
        return f"status {e.code}"
    except (OSError, http.client.HTTPException) as e:
        return str(e)
    return None


def find_problems(base_url: str, paths: T.Iterable[str], timeout_s: float,
                  opener: urllib.request.OpenerDirector | None = None) -> dict[str, str]:
    """Request pages until each was served or the time is over. A page is requested again after an
    error, since the server may be starting, or too busy with scoring to build the page in time.

    Args:
        opener: From `make_opener`, e.g. with the cookies of a signed-in account. None stands for
            one without an account.

    Returns:
        The path -> the last problem of the pages that were not served.
    """
    opener = opener or make_opener()
    end_time_s = time.monotonic() + timeout_s
    problems = {}
    for path in paths:
        while (problem := _find_problem(base_url + path, opener)) is not None:
            if time.monotonic() > end_time_s:
                problems[path] = problem
                break
            time.sleep(_RETRY_INTERVAL_S)
    return problems


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Checks that the running server of a configuration serves its pages.")
    parser.add_argument("config", type=Path, help="The configuration file (TOML) of the server.")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, metavar="SECONDS",
                        help="How long to wait for the server to start and serve the pages"
                             " (default: %(default)s).")
    args = parser.parse_args(argv)
    config = load_server_config(args.config)
    paths = list_checked_paths(config.datasets)
    if problems := find_problems(f"http://127.0.0.1:{config.port}", paths, args.timeout):
        sys.exit("Not served: " + ", ".join(f"{p} ({e})" for p, e in problems.items()))
    print(f"The server serves the {len(paths)} checked pages.")


if __name__ == "__main__":
    main()
