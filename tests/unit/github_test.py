"""Synthetic, offline GitHub transport tests."""

import inspect
import json
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import httpx
import pytest

from merge_carlo.github import CredentialError, GitHubTransport, QueryName, TransportLimits

pytestmark = pytest.mark.unit


class BreakingStream(httpx.SyncByteStream):
    """Sends a body, then raises `error`, and raises again when it is closed."""

    def __init__(self, error: Exception, content: bytes = b"[") -> None:
        self.error, self.content, self.closed = error, content, False

    def __iter__(self) -> Iterator[bytes]:
        yield self.content
        raise self.error

    def close(self) -> None:
        self.closed = True
        raise httpx.CloseError("private-token")


@pytest.fixture(autouse=True)
def synthetic_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


def test_paginate_headers_and_manifest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "GET"
        assert request.url.scheme == "https"
        assert request.url.host == "api.github.com"
        assert request.headers["Authorization"] == "Bearer private-token"
        assert request.headers["X-GitHub-Api-Version"] == "2022-11-28"
        assert request.headers["Accept"] == "application/vnd.github+json"
        assert request.headers["User-Agent"] == "merge-carlo"
        if len(requests) == 1:
            return httpx.Response(200, json=[{"id": 7}], headers={"Link": '</repos/a/b/pulls?page=2>; rel="next"'})
        return httpx.Response(200, json=[{"id": 19}])

    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        result = github.collect("/repos/a/b/pulls")
    assert result.records == [{"id": 7}, {"id": 19}]
    assert result.status == "complete"
    assert result.api_version == "2022-11-28"
    assert len(requests) == 2


@pytest.mark.parametrize("kind", ["Link", "Location"])
def test_refuses_cross_origin(kind: str) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        target = "https://evil.example/steal"
        return httpx.Response(
            302 if kind == "Location" else 200,
            headers={kind: target if kind == "Location" else f'<{target}>; rel="next"'},
            json=[{"id": 1}],
        )

    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        result = github.collect("/repos/a/b/pulls")
    assert result.status != "complete"
    assert result.reason == "unsafe_url"
    assert len(requests) == 1


@pytest.mark.parametrize(
    "status,headers,delay",
    [
        (429, {"Retry-After": "3"}, 3),
        (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "105"}, 5),
        (429, {}, 60),
        (503, {}, 1),
    ],
)
def test_retry(status: int, headers: dict[str, str], delay: int) -> None:
    waits: list[float] = []
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, headers=headers) if calls == 1 else httpx.Response(200, json=[])

    with GitHubTransport(
        transport=httpx.MockTransport(respond), sleep=waits.append, clock=lambda: 100, jitter=lambda: 0.25
    ) as github:
        assert github.collect("/repos/a/b/pulls").status == "complete"
    assert waits == [delay + 0.25]
    assert calls == 2


@pytest.mark.parametrize("status,reason", [(401, "authentication"), (403, "permission"), (404, "unavailable")])
def test_denial_is_not_retried(
    status: int, reason: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, text="private-token")

    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        result = github.collect("/repos/a/b/pulls")
    assert result.status == "unavailable"
    assert result.reason == reason
    assert calls == 1
    assert "private-token" not in repr(result) + caplog.text + repr(github)


@pytest.mark.parametrize(
    "limits,reason",
    [
        (TransportLimits(max_requests=1), "request_limit"),
        (TransportLimits(max_pages=1), "page_limit"),
        (TransportLimits(max_records=1), "record_limit"),
        (TransportLimits(max_payload_bytes=1), "payload_limit"),
    ],
)
def test_limits(limits: TransportLimits, reason: str) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"id": 1}, {"id": 2}], headers={"Link": '</next>; rel="next"'})

    with GitHubTransport(limits=limits, transport=httpx.MockTransport(respond)) as github:
        result = github.collect("/repos/a/b/pulls")
    assert result.status == "partial"
    assert result.reason == reason


def test_conditional_and_custom_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def respond(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        assert request.headers["X-GitHub-Api-Version"] == "2026-03-10"
        assert request.headers["If-None-Match"] == '"abc"'
        assert request.headers["If-Modified-Since"] == "yesterday"
        assert request.extensions["timeout"] == {"connect": 4, "read": 4, "write": 4, "pool": 4}
        return httpx.Response(304)

    with GitHubTransport(
        api_version="2026-03-10", limits=TransportLimits(timeout=4), transport=httpx.MockTransport(respond)
    ) as github:
        result = github.collect("/pulls", etag='"abc"', last_modified="yesterday")
    assert result.status == "unavailable"
    assert result.reason == "not_modified"
    assert result.records == []
    assert result.api_version == "2026-03-10"


@pytest.mark.parametrize(
    "path",
    [
        "http://api.github.com/x",
        "https://api.github.com:444/x",
        "https://user@api.github.com/x",
        "https://evil.test/x",
        "/x#fragment",
    ],
)
def test_invalid_target_never_sends(path: str) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        pytest.fail("unsafe request sent")

    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        assert github.collect(path).reason == "unsafe_url"


def test_origin_is_not_configurable() -> None:
    assert "api_origin" not in inspect.signature(GitHubTransport).parameters


@pytest.mark.parametrize("version", ["", "hello", "2022\n", "é"])
def test_invalid_version(version: str) -> None:
    with pytest.raises(ValueError, match="invalid API version"):
        GitHubTransport(api_version=version)


# A server error is never taken for a refusal, whatever its number.
@pytest.mark.parametrize("status", [429, 500, 501, 502, 503, 504, 520])
def test_retry_exhaustion(status: int) -> None:
    calls = 0
    waits: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status)

    with GitHubTransport(
        limits=TransportLimits(max_retries=2),
        transport=httpx.MockTransport(respond),
        sleep=waits.append,
        clock=lambda: 0,
        jitter=lambda: 0.5,
    ) as github:
        result = github.collect("/pulls")
    assert result.reason == "retry_limit"
    assert calls == 3
    assert waits == ([60.5, 120.5] if status == 429 else [1.5, 2.5])


@pytest.mark.parametrize(
    "headers,delay",
    [
        ({"Retry-After": "Thu, 01 Jan 1970 00:02:00 GMT"}, 20),
        ({"Retry-After": "invalid"}, 60),
        ({"Retry-After": "-1"}, 60),
        ({"Retry-After": "1.5"}, 60),
        ({"Retry-After": "+1"}, 60),
        ({"Retry-After": "1e1"}, 60),
        ({"x-ratelimit-remaining": "0"}, 60),
        ({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "invalid"}, 60),
        ({"Retry-After": "3", "x-ratelimit-remaining": "0", "x-ratelimit-reset": "108"}, 8),
    ],
)
def test_retry_header_variants(headers: dict[str, str], delay: int) -> None:
    calls = 0
    waits: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers=headers) if calls == 1 else httpx.Response(200, json=[])

    with GitHubTransport(
        transport=httpx.MockTransport(respond), sleep=waits.append, clock=lambda: 100, jitter=lambda: 0
    ) as github:
        assert github.collect("/pulls").status == "complete"
    assert waits == [delay]


@pytest.mark.parametrize("retry_after", ["9999", "nan", "inf"])
def test_excessive_wait_stops(retry_after: str) -> None:
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": retry_after})

    with GitHubTransport(transport=httpx.MockTransport(respond), clock=lambda: 0, jitter=lambda: 0) as github:
        assert github.collect("/pulls").reason == "wait_limit"
    assert calls == 1


@pytest.mark.parametrize("recover", [True, False])
def test_network_retry_and_secret_error(
    recover: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    calls = 0
    waits: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if recover and calls == 2:
            return httpx.Response(200, json=[])
        raise httpx.ConnectError("private-token", request=request)

    with GitHubTransport(
        limits=TransportLimits(max_retries=1),
        transport=httpx.MockTransport(respond),
        sleep=waits.append,
        clock=lambda: 0,
        jitter=lambda: 0,
    ) as github:
        result = github.collect("/pulls")
    assert calls == 2
    assert waits == [1]
    assert result.reason == (None if recover else "network_error")
    assert "private-token" not in str(result) + caplog.text


@pytest.mark.parametrize(
    "recover,error", [(True, httpx.ReadError), (True, httpx.ReadTimeout), (False, httpx.RemoteProtocolError)]
)
def test_a_page_that_breaks_off_is_retried_and_never_stored(
    recover: bool,
    error: type[httpx.TransportError],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    caplog.set_level(logging.DEBUG)
    broken: list[BreakingStream] = []
    waits: list[float] = []
    times = [datetime(2026, 1, 1, 0, minute, tzinfo=UTC) for minute in range(3)]
    stamps = iter(times)

    def respond(request: httpx.Request) -> httpx.Response:
        assert all(stream.closed for stream in broken)
        if request.url.path == "/pulls":
            return httpx.Response(200, json=[{"id": 1}], headers={"Link": '</next>; rel="next"'})
        if recover and broken:
            return httpx.Response(200, json=[{"id": 2}])
        # The content alone is a valid page, so only the error shows that something is missing.
        broken.append(BreakingStream(error("private-token"), b'[{"id":3}]'))
        return httpx.Response(200, stream=broken[-1])

    with GitHubTransport(
        limits=TransportLimits(max_retries=1),
        transport=httpx.MockTransport(respond),
        sleep=waits.append,
        clock=lambda: 0,
        jitter=lambda: 0,
    ) as github:
        result = github.collect("/pulls", stamp=lambda: next(stamps))
        assert github.requests_sent == 3
    assert waits == [1]
    assert all(stream.closed for stream in broken)
    if recover:
        assert (result.status, result.reason) == ("complete", None)
        assert result.records == [{"id": 1}, {"id": 2}]
        assert result.requested_at == [times[0], times[2]]
    else:
        assert (result.status, result.reason) == ("partial", "network_error")
        assert result.records == [{"id": 1}]
        assert result.requested_at == [times[0]]
    assert "private-token" not in str(result) + caplog.text


@pytest.mark.parametrize(
    "status,headers,expected_waits",
    [
        (200, {"Retry-After": "30"}, [30, 30]),
        (200, {"Retry-After": "0"}, [1, 2]),
        (200, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "108"}, [8, 8]),
        (403, {"Retry-After": "3"}, [3, 3]),
        # The lost part of the body could have named a secondary rate limit.
        (403, {}, [60, 120]),
        (200, {"Retry-After": "9999"}, []),
    ],
)
def test_a_broken_answer_waits_as_long_as_its_rate_limit(
    status: int, headers: dict[str, str], expected_waits: list[int]
) -> None:
    calls = 0
    waits: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 3:
            return httpx.Response(200, json=[])
        return httpx.Response(status, headers=headers, stream=BreakingStream(httpx.ReadError("")))

    with GitHubTransport(
        transport=httpx.MockTransport(respond), sleep=waits.append, clock=lambda: 100, jitter=lambda: 0.25
    ) as github:
        assert github.collect("/pulls").reason == (None if expected_waits else "wait_limit")
    assert waits == [wait + 0.25 for wait in expected_waits]


# Without a status the connection fails, without content the body breaks off, and without a wait nothing is sent.
@pytest.mark.parametrize(
    "status,headers,content,reason,expected_wait",
    [
        (429, {"Retry-After": "600"}, b"", "retry_limit", 600),
        (503, {"Retry-After": "30"}, b"", "retry_limit", 30),
        (200, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "401"}, None, "network_error", 300),
        # A deadline that has passed or cannot be read counts as in a first refusal.
        (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "50"}, b"", "retry_limit", 1),
        (503, {"Retry-After": "invalid"}, b"", "retry_limit", 1),
        # A limit without a deadline asks for a minute. A failure that names no limit asks for nothing.
        (403, {}, b"You have exceeded a secondary rate limit.", "retry_limit", 60),
        (403, {}, None, "network_error", 60),
        (503, {}, b"", "retry_limit", 0),
        (200, {}, None, "network_error", 0),
        (None, {}, None, "network_error", 0),
        # Too long a wait stops every later collection without a request.
        (429, {"Retry-After": "3700"}, b"", "retry_limit", None),
        (429, {"Retry-After": "inf"}, b"", "retry_limit", None),
    ],
)
def test_the_last_answer_of_a_failed_collection_delays_the_next_one(
    status: int | None, headers: dict[str, str], content: bytes | None, reason: str, expected_wait: int | None
) -> None:
    now = 99.75
    sent: list[tuple[str, float]] = []

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, now))
        if request.url.path == "/b":
            return httpx.Response(200, json=[])
        if len(sent) == 1 or status is None:
            raise httpx.ConnectError("")
        stream = BreakingStream(httpx.ReadError("")) if content is None else httpx.ByteStream(content)
        return httpx.Response(status, headers=headers, stream=stream)

    with GitHubTransport(
        limits=TransportLimits(max_retries=1),
        transport=httpx.MockTransport(respond),
        sleep=sleep,
        clock=lambda: now,
        jitter=lambda: 0.25,
    ) as github:
        assert github.collect("/a").reason == reason
        following = [github.collect("/b").reason]
        now += 2  # Local work between two collections takes time.
        following.append(github.collect("/b").reason)
    # The first request of /a fails, so its last one is sent after the usual second and the jitter.
    failed = [("/a", 99.75), ("/a", 101)]
    if expected_wait is None:
        assert (following, sent) == (["wait_limit"] * 2, failed)
    else:
        resumed = 101 + expected_wait + (0.25 if expected_wait else 0)
        assert (following, sent) == ([None] * 2, [*failed, ("/b", resumed), ("/b", resumed + 2)])


def lose_connection() -> httpx.Response:
    raise httpx.ConnectError("")


REFUSED = httpx.Response(429, headers={"Retry-After": "5"})
# What one collection is answered. A callable raises or gives a body that can be read only once.
ANSWERS: dict[str, list[httpx.Response | Callable[[], httpx.Response]]] = {
    "refused": [REFUSED],
    "secondary": [httpx.Response(403, text="You have exceeded a secondary rate limit.")],
    "moved, refused": [httpx.Response(301, headers={"location": "/moved"}), REFUSED],
    "page, refused": [httpx.Response(200, json=[], headers={"Link": '</next>; rel="next"'}), REFUSED],
    "long": [httpx.Response(429, headers={"Retry-After": "4000"})],
    "broken 403": [lambda: httpx.Response(403, stream=BreakingStream(httpx.ReadError("")))],
    "broken limit": [
        lambda: httpx.Response(403, headers={"Retry-After": "5"}, stream=BreakingStream(httpx.ReadError("")))
    ],
    "500": [httpx.Response(500)],
    "503": [httpx.Response(503, headers={"Retry-After": "5"})],
    "lost": [lose_connection],
    "200": [httpx.Response(200, json=[])],
    "401": [httpx.Response(401)],
    "403": [httpx.Response(403)],
    "404": [httpx.Response(404)],
    # The only one with a retry.
    "refused, lost": [REFUSED, lose_connection],
}


@pytest.mark.parametrize(
    "parts,reason",
    [
        (["refused", "secondary"], None),
        (["refused", "secondary", "broken limit"], "rate_limit_stop"),
        # A renamed repository redirects every request, which does not show that the limit has ended.
        (["moved, refused"] * 3, "rate_limit_stop"),
        # Any answer to the request itself does, also one inside a collection that is then refused.
        *((["refused", "refused", answer, "refused"], None) for answer in ("200", "401", "403", "404")),
        (["refused", "refused", "page, refused"], None),
        (["page, refused", "refused", "refused"], "rate_limit_stop"),
        # These failures show neither, so they do not count and do not start the count again.
        *(([failure] * 4, None) for failure in ("500", "503", "lost", "broken 403")),
        *((["refused", "refused", failure, "refused"], "rate_limit_stop") for failure in ("500", "503", "lost")),
        # The last answer decides.
        (["refused, lost"] * 4, None),
        (["long"] * 4, "wait_limit"),
    ],
)
def test_three_collections_in_a_row_that_end_in_a_rate_limit_stop_all_later_ones(
    parts: list[str], reason: str | None
) -> None:
    now = 100.0
    answers = [answer for part in parts for answer in ANSWERS[part]]
    paths: list[str] = []

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    def respond(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/last":
            return httpx.Response(200, json=[])
        answer = answers.pop(0)
        return answer() if callable(answer) else answer

    with GitHubTransport(
        limits=TransportLimits(max_retries=int("refused, lost" in parts)),
        transport=httpx.MockTransport(respond),
        sleep=sleep,
        clock=lambda: now,
        jitter=lambda: 0,
    ) as github:
        for _ in parts:
            assert github.collect("/part").reason != "rate_limit_stop"
        last = github.collect("/last")
    assert (last.reason, last.status == "complete") == (reason, reason is None)
    assert ("/last" in paths) == (reason is None)


@pytest.mark.parametrize("refused_api", ["graphql", "rest"])
def test_refused_queries_stop_only_queries_and_refused_rest_requests_stop_both_until_the_reset(
    monkeypatch: pytest.MonkeyPatch, refused_api: str
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    refusing = True
    sent = {"graphql": 0, "rest": 0}

    def respond(request: httpx.Request) -> httpx.Response:
        api = "graphql" if request.url.path == "/graphql" else "rest"
        sent[api] += 1
        if refusing and api == refused_api:
            return httpx.Response(429)
        if api == "rest":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"data": {"repository": {"mergeQueue": None}}})

    with GitHubTransport(
        limits=TransportLimits(max_retries=0),
        transport=httpx.MockTransport(respond),
        sleep=lambda _: None,
        clock=lambda: 0,
        jitter=lambda: 0,
    ) as github:
        # Each API has its own limits, so an answer from the other one does not start the count again.
        for _ in range(3):
            github.query("merge_queue_configuration", {})
            github.collect("/a")
        refusing = False
        query, rest = github.query("merge_queue_configuration", {}), github.collect("/a")
        assert sent == {"graphql": 3, "rest": 3 if refused_api == "rest" else 4}
        github.reset_refusals()
        assert github.query("merge_queue_configuration", {}).status == github.collect("/a").status == "complete"
    stopped = ("unavailable", "rate_limit_stop")
    assert (query.status, query.reason) == stopped
    assert (rest.status, rest.reason) == (stopped if refused_api == "rest" else ("complete", None))


@pytest.mark.parametrize(
    "limits,reason,expected_waits",
    [
        (TransportLimits(max_retries=4), None, [1, 2, 4, 8]),
        (TransportLimits(max_retries=2), "network_error", [1, 2]),
        (TransportLimits(max_requests=3), "request_limit", [1, 2]),
    ],
)
def test_all_failures_of_a_page_share_one_budget(
    limits: TransportLimits, reason: str | None, expected_waits: list[int]
) -> None:
    calls = 0
    waits: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("")
        if calls < 5:
            return httpx.Response(503 if calls == 4 else 200, stream=BreakingStream(httpx.ReadError("")))
        return httpx.Response(200, json=[])

    with GitHubTransport(
        limits=limits, transport=httpx.MockTransport(respond), sleep=waits.append, clock=lambda: 0, jitter=lambda: 0
    ) as github:
        assert github.collect("/pulls").reason == reason
    assert waits == expected_waits


@pytest.mark.parametrize(
    "payload,reason",
    [
        (b"not json", "invalid_response"),
        (BreakingStream(httpx.DecodingError("private-token")), "invalid_response"),
        (b"{}", "invalid_payload"),
        (b"[1]", "invalid_payload"),
        (b'[{"body":"private-token"}]', "credential_in_response"),
    ],
)
def test_invalid_payload(payload: bytes | httpx.SyncByteStream, reason: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    with GitHubTransport(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=payload))) as github:
        result = github.collect("/pulls")
        assert github.requests_sent == 1
    assert result.status == "unavailable"
    assert result.reason == reason
    assert result.records == []


@pytest.mark.parametrize("payload", [b"[]", b"{}"])
def test_a_wrapped_list_must_be_under_its_key(payload: bytes) -> None:
    with GitHubTransport(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=payload))) as github:
        result = github.collect("/check-runs", records_key="check_runs")
    assert (result.status, result.reason, result.records) == ("unavailable", "invalid_payload", [])


def test_redirect_validators_and_exact_limits() -> None:
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(301, headers={"Location": "/new"})
        assert request.url.path == "/new"
        assert "if-none-match" not in request.headers
        assert "if-modified-since" not in request.headers
        return httpx.Response(200, content=b'[{"id":3}]', headers={"ETag": '"new"', "Last-Modified": "today"})

    with GitHubTransport(
        limits=TransportLimits(max_requests=2, max_pages=1, max_records=1, max_payload_bytes=10),
        transport=httpx.MockTransport(respond),
    ) as github:
        result = github.collect("/old", etag='"old"', last_modified="yesterday")
    assert result.status == "complete"
    assert result.records == [{"id": 3}]
    assert result.etag == '"new"'
    assert result.last_modified == "today"


def test_partial_preserves_records_and_clears_validators() -> None:
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json=[{"id": 9}], headers={"Link": '</next>; rel="next"', "ETag": '"old"'})
        assert "if-none-match" not in request.headers
        assert "if-modified-since" not in request.headers
        return httpx.Response(403)

    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        result = github.collect("/old", etag='"old"', last_modified="yesterday")
    assert result.status == "partial"
    assert result.reason == "permission"
    assert result.records == [{"id": 9}]
    assert result.etag is None


def test_pagination_cycle() -> None:
    with GitHubTransport(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=[], headers={"Link": '</pulls>; rel="next"'})
        )
    ) as github:
        assert github.collect("/pulls").reason == "pagination_cycle"


@pytest.mark.parametrize(
    "status,headers,reason",
    [
        (200, {}, None),
        (404, {}, "unavailable"),
        # Refused before its body is read, or before the redirect is followed.
        (200, {"Content-Encoding": "gzip"}, "unsupported_encoding"),
        (302, {"location": "https://example.com/"}, "unsafe_url"),
    ],
)
@pytest.mark.parametrize("limit", [{"x-ratelimit-remaining": "0", "x-ratelimit-reset": "107"}, {"Retry-After": "7"}])
def test_an_answer_that_names_a_limit_delays_the_next_collection_even_if_it_is_no_refusal(
    status: int, headers: dict[str, str], reason: str | None, limit: dict[str, str]
) -> None:
    waits: list[float] = []
    with GitHubTransport(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(status, stream=httpx.ByteStream(b"[]"), headers={**headers, **limit})
        ),
        clock=lambda: 100,
        sleep=waits.append,
    ) as github:
        assert github.collect("/pulls").reason == reason
        assert github.collect("/reviews").reason == reason
    assert waits == [7]


def test_secondary_limit_without_headers() -> None:
    calls = 0
    waits: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return (
            httpx.Response(403, json={"message": "You have exceeded a secondary rate limit."})
            if calls == 1
            else httpx.Response(200, json=[])
        )

    with GitHubTransport(
        transport=httpx.MockTransport(respond), clock=lambda: 0, sleep=waits.append, jitter=lambda: 0
    ) as github:
        assert github.collect("/pulls").status == "complete"
    assert waits == [60]


def test_dependency_diagnostics_are_private(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    caplog.set_level(logging.DEBUG)

    def respond(request: httpx.Request) -> httpx.Response:
        for name in ("httpcore.connection", "httpcore.http11"):
            logging.getLogger(name).debug("receive_response_headers.complete %r", {"echo": "private-token"})
        return httpx.Response(200, json=[])

    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        assert github.collect("/pulls").status == "complete"
    assert "private-token" not in caplog.text
    logging.getLogger("httpcore.http11").debug("outside transport")
    assert "outside transport" in caplog.text


@pytest.mark.parametrize("validator", ["bad\r\nheader", "é", "\x7f"])
def test_invalid_validators_never_send(validator: str) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        pytest.fail("invalid header sent")

    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        result = github.collect("/pulls", etag=validator)
    assert result.reason == "invalid_validator"
    assert result.status == "unavailable"


@pytest.mark.parametrize("token", ["bad token", "bad\nheader", "é", "\x7f"])
def test_invalid_credential_is_refused(token: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", token)
    with pytest.raises(CredentialError):
        GitHubTransport()


def test_token_url_and_validators_are_not_exposed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    with GitHubTransport(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, json=[], headers={"ETag": "private-token", "Last-Modified": "private-token"}
            )
        )
    ) as github:
        assert github.collect("/pulls?token=private-token").reason == "unsafe_url"
        result = github.collect("/pulls")
    assert result.status == "complete"
    assert result.etag is None
    assert result.last_modified is None


def test_stream_limit_closes_without_reading_rest() -> None:
    class Stream(httpx.SyncByteStream):
        closed = False

        def __iter__(self) -> Iterator[bytes]:
            yield b"x" * 65536
            pytest.fail("read beyond payload budget")

        def close(self) -> None:
            self.closed = True

    stream = Stream()
    with GitHubTransport(
        limits=TransportLimits(max_payload_bytes=10),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=stream)),
    ) as github:
        result = github.collect("/pulls")
    assert result.status == "partial"
    assert result.reason == "payload_limit"
    assert stream.closed


def test_compression_refused_before_stream_read() -> None:
    class Stream(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            pytest.fail("compressed response consumed")
            yield b""

    with GitHubTransport(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=Stream())
        )
    ) as github:
        result = github.collect("/pulls")
    assert result.status == "partial"
    assert result.reason == "unsupported_encoding"


def test_record_limit_preserves_prefix() -> None:
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200, json=[{"id": calls * 10 + 1}, {"id": calls * 10 + 2}], headers={"Link": '</next>; rel="next"'}
        )

    with GitHubTransport(limits=TransportLimits(max_records=3), transport=httpx.MockTransport(respond)) as github:
        result = github.collect("/pulls")
    assert result.status == "partial"
    assert result.reason == "record_limit"
    assert result.records == [{"id": 11}, {"id": 12}, {"id": 21}]
    assert len(result.requested_at) == 3
    assert calls == 2


def test_retry_budget_resets_per_page_and_multi_page_has_no_validators() -> None:
    calls, now = 0, 0.0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls, now
        calls += 1
        now += 10
        if calls in (1, 3):
            return httpx.Response(503)
        if calls == 4:
            return httpx.Response(302, headers={"Location": "/moved"})
        return httpx.Response(
            200,
            json=[{"id": calls}],
            headers={"ETag": "tag", "Last-Modified": "now", **({"Link": '</next>; rel="next"'} if calls == 2 else {})},
        )

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    with GitHubTransport(
        limits=TransportLimits(max_retries=1),
        transport=httpx.MockTransport(respond),
        sleep=sleep,
        clock=lambda: now,
        jitter=lambda: 0,
    ) as github:
        result = github.collect("/pulls", stamp=lambda: datetime.fromtimestamp(now, UTC))
    assert result.status == "complete"
    assert result.records == [{"id": 2}, {"id": 5}]
    # Ten seconds per request and one before each retry: sent at 0, 11, 21, 32 and 42.
    assert [at.timestamp() for at in result.requested_at] == [11, 42]
    assert result.etag is None
    assert result.last_modified is None
    assert calls == 5


EVENTS_CALL: tuple[QueryName, dict[str, str | int]] = ("merge_queue_events", {"owner": "a", "name": "b", "number": 7})


def queue_page(nodes: list[object], cursor: str | None = None) -> dict[str, object]:
    # The last page has a cursor too. An empty one is of no use for a next page.
    page = {"hasNextPage": cursor is not None, "endCursor": "last" if cursor is None else cursor}
    return {"repository": {"pullRequest": {"timelineItems": {"pageInfo": page, "nodes": nodes}}}}


def test_graphql_sends_only_fixed_queries_to_the_approved_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        nodes: list[object] = [{"id": str(len(requests))}]
        return httpx.Response(200, json={"data": queue_page(nodes, "next" if len(requests) == 1 else None)})

    injected = "mutation { dequeuePullRequest(input: {id: 1}) { clientMutationId } }"
    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        result = github.query("merge_queue_events", {"owner": injected, "name": "b", "number": 7})
        with pytest.raises(ValueError, match="unknown query"):
            github.query(injected, {})  # type: ignore[arg-type]
    assert (result.status, [row["id"] for row in result.records], len(result.requested_at)) == (
        "complete",
        ["1", "2"],
        2,
    )
    assert {(request.method, str(request.url)) for request in requests} == {("POST", "https://api.github.com/graphql")}
    bodies = [json.loads(request.content) for request in requests]
    assert [body["variables"].get("after") for body in bodies] == [None, "next"]
    assert all(body["query"].startswith("query(") and "mutation" not in body["query"] for body in bodies)
    assert requests[0].headers["Authorization"] == "Bearer private-token"


@pytest.mark.parametrize(
    "body,expected",
    [
        ({"data": None, "errors": [{"type": "FORBIDDEN", "message": "PRIVATE"}]}, ("unavailable", "permission", 0)),
        ({"data": {"repository": None}, "errors": [{"type": "NOT_FOUND"}]}, ("unavailable", "unavailable", 0)),
        # What arrived is kept, but an answer with an error is never complete.
        ({"data": queue_page([{"id": "1"}, None]), "errors": [{"type": "FORBIDDEN"}]}, ("partial", "permission", 1)),
        ({"data": queue_page([{"id": "1"}]), "errors": [{"type": []}]}, ("partial", "unavailable", 1)),
        ({"data": queue_page([{"id": "1"}, None])}, ("unavailable", "invalid_payload", 0)),
        ({"data": {"repository": None}}, ("unavailable", "invalid_payload", 0)),
        ({"data": queue_page([{"id": "1"}], "")}, ("unavailable", "invalid_payload", 0)),
        ({"data": queue_page([]), "errors": "PRIVATE"}, ("unavailable", "invalid_payload", 0)),
        ({"data": queue_page([]), "errors": {}}, ("unavailable", "invalid_payload", 0)),
        ({"data": queue_page([{"id": "1"}], "same")}, ("partial", "pagination_cycle", 2)),
    ],
)
def test_graphql_errors_and_gaps_are_never_complete(
    body: dict[str, object], expected: tuple[str, str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    with GitHubTransport(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body))) as github:
        result = github.query(*EVENTS_CALL)
    assert (result.status, result.reason, len(result.records)) == expected
    assert "PRIVATE" not in repr(result)


def test_graphql_refuses_a_token_hidden_by_json_escapes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    content = json.dumps({"data": queue_page([{"id": "private-token"}])}).replace("private", "\\u0070rivate")
    with GitHubTransport(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=content))) as github:
        result = github.query(*EVENTS_CALL)
    assert (result.reason, result.records) == ("credential_in_response", [])


def test_graphql_waits_for_a_rate_limit_that_answers_200(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    waits: list[float] = []
    limited = [
        httpx.Response(200, json={"errors": [{"type": "RATE_LIMITED"}]}),
        httpx.Response(200, json={"errors": [{}]}, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "105"}),
        httpx.Response(200, json={"errors": [{"message": "You have exceeded a secondary rate limit"}]}),
    ]
    answers = iter([*limited, httpx.Response(200, json={"data": {"repository": {"mergeQueue": None}}})])
    with GitHubTransport(
        transport=httpx.MockTransport(lambda request: next(answers)),
        sleep=waits.append,
        clock=lambda: 100,
        jitter=lambda: 0,
    ) as github:
        result = github.query("merge_queue_configuration", {"owner": "a", "name": "b"})
    assert (result.status, result.records, waits) == ("complete", [], [60, 5, 240])


def test_graphql_never_sends_without_a_token_or_after_a_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(307, headers={"Location": "/graphql"})

    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        result = github.query(*EVENTS_CALL)
    assert (result.status, result.reason, calls) == ("unavailable", "authentication", 0)
    monkeypatch.setenv("GITHUB_TOKEN", "private-token")
    with GitHubTransport(transport=httpx.MockTransport(respond)) as github:
        assert (github.query(*EVENTS_CALL).reason, calls) == ("unsafe_url", 1)
