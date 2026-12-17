import http.server
import threading

import pytest

from irap_evaluation_server import server_check
from irap_evaluation_server.components import routes
from irap_evaluation_server.server_check import find_problems, list_checked_paths


@pytest.fixture
def base_url(monkeypatch):
    """The URL of a server with '/good', '/slow', which works from the third request on, and no
    other pages."""
    monkeypatch.setattr(server_check, "_RETRY_INTERVAL_S", 0.01)
    num_slow_requests = 0

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal num_slow_requests
            num_slow_requests += self.path == "/slow"
            is_served = self.path == "/good" or (self.path == "/slow" and num_slow_requests >= 3)
            self.send_response(200 if is_served else 500)
            self.end_headers()

        def log_message(self, *args):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}"
        server.shutdown()


def test_find_problems(base_url):
    assert find_problems(base_url, ["/good", "/slow"], timeout_s=20) == {}
    assert find_problems(base_url, ["/good", "/broken"], timeout_s=0.05) == {
        "/broken": "status 500"}
    assert find_problems("http://127.0.0.1:9", ["/good"], timeout_s=0.05)["/good"]  # No server.


def test_all_pages_are_checked():
    """Except those whose path needs a model or a method."""
    page_paths = {value for name, value in vars(routes).items() if name.endswith("_PAGE_PATH")}
    checked = {path.partition("?")[0] for path in list_checked_paths(["d"])}
    assert page_paths - checked == {routes.MODEL_PAGE_PATH, routes.METHOD_PAGE_PATH}
