"""Shared test helpers."""

import os
import sys
import time
from collections.abc import Callable, Generator, Iterator
from socket import AF_UNIX
from typing import Any

import pytest
from hypothesis import settings
from typer.testing import CliRunner

# A property test must not fail because one example ran slowly. Hypothesis's own "ci" profile has no deadline either.
settings.register_profile("default", settings.get_profile("default"), deadline=None)

# No test may see a real token, not even while its module is imported. Tests set a made-up one themselves.
for _name in ("GITHUB_TOKEN", "GH_TOKEN"):
    os.environ.pop(_name, None)

# In a second worktree, git gives its hooks a GIT_DIR. With it, the repositories that tests build would be the real one.
for _name in [name for name in os.environ if name.startswith("GIT_")]:
    del os.environ[_name]

_LOOKUPS = {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo"}
_blocked: list[str] = []


def _block_network(event: str, args: tuple[Any, ...]) -> None:
    """Stop the call before it reaches the network. Python raises these events in C, below anything a test replaces.

    Only a Unix socket may exist: connecting another one looks up its host name before Python raises an event.
    pytest's failure is a BaseException, so the transport does not retry it as a connection error.
    """
    if event in _LOOKUPS:
        target = args[0]
    elif event == "socket.__new__" and args[1] != AF_UNIX:
        target = args[1:]
    else:
        return
    message = f"tests must not use the network: {event} {target!r}"
    _blocked.append(message)
    pytest.fail(message)


# An audit hook lasts as long as the process and its forks, so it also covers imports, fixtures and mutmut's workers.
sys.addaudithook(_block_network)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport() -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Fail a test whose code caught the failure of a blocked call, or made the call in another thread."""
    report = yield
    if _blocked:
        # pytest does not count the failure of an xfail test in its exit code.
        report.__dict__.pop("wasxfail", None)
        report.sections.append(("Blocked network access", _blocked[0]))
        if not report.failed:
            report.outcome, report.longrepr = "failed", _blocked[0]
        _blocked.clear()
    return report


@pytest.fixture
def runner() -> CliRunner:
    """A Typer CLI runner for exercising the command surface."""
    return CliRunner()


@pytest.fixture
def pin_host_timezone(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], None]]:
    """Pin the process timezone for tests that must not inherit the host zone."""
    previous = os.environ.get("TZ")

    def pin(name: str) -> None:
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield pin
    if previous is None:
        monkeypatch.delenv("TZ", raising=False)
    else:
        monkeypatch.setenv("TZ", previous)
    time.tzset()
