import pytest

from irap_evaluation_server.accounts import AccountStore
from irap_evaluation_server.server_updates import ServerUpdates
from irap_evaluation_server.update_files import get_request_path

PASSWORD = "correct horse battery"


@pytest.fixture
def accounts(tmp_path) -> AccountStore:
    accounts = AccountStore(tmp_path)
    for name in ("Owner", "Admin"):
        accounts.register(name, PASSWORD)
    accounts.set_permission("Admin", "admin", actor="Owner")
    return accounts


@pytest.fixture
def updates(tmp_path, accounts) -> ServerUpdates:
    get_request_path(tmp_path / "updates").parent.mkdir(parents=True)
    return ServerUpdates(tmp_path / "updates", accounts)


def test_owner_requests_update(updates):
    assert not updates.is_update_requested() and updates.list_requests() == []
    request = updates.request_update(PASSWORD, "Owner")
    assert updates.is_update_requested()
    with pytest.raises(ValueError, match="already requested"):
        updates.request_update(PASSWORD, "Owner")
    assert updates.list_requests() == [request]  # The refused one is not logged.


@pytest.mark.parametrize("password, actor, message", [
    (PASSWORD, "Admin", "Only owners"),
    ("wrong password", "Owner", "password is wrong"),
    (PASSWORD, "Nobody", "password is wrong"),
])
def test_update_request_is_refused(updates, password, actor, message):
    with pytest.raises(ValueError, match=message):
        updates.request_update(password, actor)
    assert not updates.is_update_requested() and updates.list_requests() == []


def test_request_without_directory_is_not_logged(tmp_path, accounts):
    updates = ServerUpdates(tmp_path / "missing", accounts)
    assert "no directory" in updates.describe_problem()
    with pytest.raises(FileNotFoundError):
        updates.request_update(PASSWORD, "Owner")
    assert updates.list_requests() == []
