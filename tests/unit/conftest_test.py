"""The guards of tests/conftest.py, exercised in a pytest run of its own."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

# Only loopback addresses, so that a broken guard sends nothing off a machine whose hosts file names 127.0.0.1.
_SUITE = """
import _socket
import os
import socket
import threading
from contextlib import suppress

import pytest

ADDRESS = ("127.0.0.1", 9)
HIDDEN = {"GITHUB_TOKEN", "GH_TOKEN", "GIT_DIR", "GIT_INDEX_FILE"}
SEEN_AT_IMPORT = HIDDEN & os.environ.keys()


def connect():
    with socket.socket() as client:
        client.connect(ADDRESS)


def swallow():
    with suppress(BaseException):
        connect()


swallow()


def test_blocked_at_import():
    pass  # The first test reports the call above.


def test_blocked_connect():
    connect()


def test_blocked_with_no_ordinary_error():
    with pytest.raises(BaseException) as failure:
        connect()
    assert not isinstance(failure.value, Exception)


# The guard blocks the socket itself, because connect() looks up a host name before Python raises an event.
@pytest.mark.parametrize(
    "create",
    [
        lambda: socket.socket(socket.AF_INET6, socket.SOCK_DGRAM),
        lambda: _socket.socket(),
    ],
)
def test_blocked_socket(create):
    create().close()


@pytest.mark.parametrize(
    "lookup",
    [
        lambda: socket.getaddrinfo("127.0.0.1", 9),
        lambda: socket.gethostbyname("127.0.0.1"),
        lambda: socket.gethostbyaddr("127.0.0.1"),
        lambda: socket.getnameinfo(ADDRESS, socket.NI_NUMERICHOST),
    ],
)
def test_blocked_lookup(lookup):
    lookup()


def test_blocked_thread():
    thread = threading.Thread(target=swallow)
    thread.start()
    thread.join()


def test_allowed_unix_socket(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # A Unix socket's path must be short.
    address = "s"
    with socket.socket(socket.AF_UNIX) as server, socket.socket(socket.AF_UNIX) as client:
        server.bind(address)
        server.listen()
        client.connect(address)
    left, right = socket.socketpair()
    with left, right:
        left.sendmsg([b"x"])
        assert right.recv(1) == b"x"


def test_allowed_without_a_token_or_the_real_repository():
    assert not SEEN_AT_IMPORT
    assert not HIDDEN & os.environ.keys()
"""


def test_guard_blocks_the_network_and_hides_real_tokens_and_the_real_repository(tmp_path: Path) -> None:
    shutil.copy(Path(__file__).parents[1] / "conftest.py", tmp_path)
    (tmp_path / "suite_test.py").write_text(_SUITE, encoding="utf-8")

    hidden = {"GITHUB_TOKEN": "real-token", "GH_TOKEN": "real-token", "GIT_DIR": "real.git", "GIT_INDEX_FILE": "index"}
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-rA", "--tb=no", "--color=no", "-p", "no:cacheprovider", "suite_test.py"],
        cwd=tmp_path,
        env={**os.environ, **hidden, "COLUMNS": "200"},
        capture_output=True,
        text=True,
        timeout=60,
    )

    outcomes = re.findall(r"^(PASSED|FAILED|ERROR) suite_test\.py::test_(blocked|allowed)(.*)$", result.stdout, re.M)
    assert len(outcomes) == 12, result.stdout + result.stderr
    for outcome, kind, rest in outcomes:
        assert (outcome == "PASSED") == (kind == "allowed"), rest
        assert kind == "allowed" or "tests must not use the network" in rest, rest
