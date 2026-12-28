"""Serial, bounded, read-only GitHub transport: REST GETs and a fixed set of GraphQL queries. No payload persistence."""

import json
import logging
import math
import os
import random
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Literal, Self, cast

import httpx
from pydantic import BaseModel, ConfigDict, Field

QueryName = Literal["merge_queue_events", "merge_queue_configuration"]
# The only GraphQL operations. Callers choose one by name and supply variables, which GraphQL never runs as code.
_QUERIES: dict[QueryName, str] = {
    "merge_queue_events": """query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      timelineItems(
        first: 100, after: $after, itemTypes: [ADDED_TO_MERGE_QUEUE_EVENT, REMOVED_FROM_MERGE_QUEUE_EVENT]
      ) {
        pageInfo { hasNextPage endCursor }
        nodes {
          __typename
          ... on AddedToMergeQueueEvent { id createdAt }
          ... on RemovedFromMergeQueueEvent { id createdAt reason beforeCommit { oid } }
        }
      }
    }
  }
}""",
    "merge_queue_configuration": """query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    mergeQueue {
      id
      configuration {
        checkResponseTimeout maximumEntriesToBuild maximumEntriesToMerge mergeMethod mergingStrategy
        minimumEntriesToMerge minimumEntriesToMergeWaitTime
      }
    }
  }
}""",
}


# After so many collections in a row that end in a rate limit, a transport sends nothing more.
_MAX_REFUSED = 3


def _query_page(name: QueryName, data: object) -> tuple[list[object] | None, str | None]:
    """Return the records of one answer and the cursor of the next page, or None for an unexpected form."""

    def child(value: object, key: str) -> object:
        return value.get(key) if isinstance(value, dict) else None

    repository = child(data, "repository")
    if name == "merge_queue_configuration":
        if not isinstance(repository, dict) or "mergeQueue" not in repository:
            return None, None
        queue = repository["mergeQueue"]
        return ([] if queue is None else [queue]), None
    items = child(child(repository, "pullRequest"), "timelineItems")
    nodes, page = child(items, "nodes"), child(items, "pageInfo")
    more, cursor = child(page, "hasNextPage"), child(page, "endCursor")
    if not isinstance(nodes, list) or not (more is False or (more is True and isinstance(cursor, str) and cursor)):
        return None, None
    return nodes, cast(str, cursor) if more else None


def _names_limit(headers: httpx.Headers) -> bool:
    return "retry-after" in headers or headers.get("x-ratelimit-remaining") == "0"


class _UnsafeURL(ValueError):
    """A static diagnostic for refused URLs."""


@contextmanager
def _private_diagnostics() -> Iterator[None]:
    # HTTPTransport uses HTTP/1.1 without proxies. httpcore DEBUG traces include
    # remote headers and exception text. Suppress only this thread's low-level
    # traces during transport operations, leaving application logging untouched.
    thread = threading.get_ident()

    def other_thread(record: logging.LogRecord) -> bool:
        return record.thread != thread

    loggers = [logging.getLogger(name) for name in ("httpcore.connection", "httpcore.http11")]
    for logger in loggers:
        logger.addFilter(other_thread)
    try:
        yield
    finally:
        for logger in loggers:
            logger.removeFilter(other_thread)


class TransportLimits(BaseModel):
    """Per-collection budgets; retries and redirects consume request budget."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    max_requests: int = Field(default=1000, gt=0)
    max_pages: int = Field(default=100, gt=0)
    max_payload_bytes: int = Field(default=8_000_000, gt=0)
    max_records: int = Field(default=100_000, gt=0)
    max_retries: int = Field(default=3, ge=0, le=10)
    timeout: float = Field(default=30, gt=0, allow_inf_nan=False)
    max_wait: float = Field(default=3600, ge=0, allow_inf_nan=False)


@dataclass(frozen=True)
class Collection:
    """Extraction metadata includes the API version, even for failed collections.

    Records are transient raw JSON objects, not a projected dataset. A 304 has
    no records and requires the caller's previously stored representation.
    `requested_at` holds, for each record, the time just before the request that
    supplied its page was sent, after any wait, retry or redirect.
    """

    api_version: str
    status: Literal["complete", "partial", "unavailable"]
    reason: str | None
    records: list[dict[str, object]] = field(repr=False)
    requested_at: list[datetime] = field(repr=False)
    etag: str | None = None
    last_modified: str | None = None


class CredentialError(ValueError):
    """GITHUB_TOKEN cannot be a token. The message is fixed text that says what to do and reveals nothing about it."""


def github_token() -> str:
    """Return GITHUB_TOKEN, or an empty text for no token. Blanks around it are refused, not removed."""
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in token):
        raise CredentialError(
            "GITHUB_TOKEN holds a space, a line break or another character that is not allowed. Set it to the token "
            "alone. If you copied it, copy it again without the text around it. If it comes from a file or a CI "
            "variable, remove everything else there, such as spaces, line breaks and Windows line ends"
        )
    return token


class GitHubTransport:
    """Owns a connection pool; use as a context manager. Reads GITHUB_TOKEN.

    An injected transport is trusted infrastructure, intended for offline tests.
    No arbitrary request method, caller headers, cookies, proxy environment, or
    automatic redirects are exposed. A lock serializes complete collections.
    """

    def __init__(
        self,
        *,
        api_version: str = "2022-11-28",
        limits: TransportLimits | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._token = github_token()
        self._origin = httpx.URL("https://api.github.com")
        if not api_version or not api_version.isascii() or any(c not in "0123456789-" for c in api_version):
            raise ValueError("invalid API version")
        self.api_version = api_version
        self.limits = limits or TransportLimits()
        self._transport = transport if transport is not None else httpx.HTTPTransport(trust_env=False)
        self._sleep, self._clock, self._jitter = sleep, clock, jitter
        self._lock = threading.Lock()
        self._ready_at = 0.0
        # Collections in a row that a rate limit ended. Most of GitHub's limits are separate for its two APIs.
        self._refused = {"rest": 0, "graphql": 0}
        # All requests so far, with retries, redirects and pages, so a caller can bound several collections together.
        self.requests_sent = 0

    def _url(self, value: str) -> httpx.URL:
        try:
            url = httpx.URL(value)
            if (
                url.scheme != "https"
                or not url.host
                or url.userinfo
                or url.fragment
                or (self._token and self._token in str(url))
            ):
                raise ValueError
        except (ValueError, httpx.InvalidURL):
            raise _UnsafeURL("unsafe_url") from None
        return url

    def _target(self, current: httpx.URL, target: str) -> httpx.URL:
        url = self._url(str(current.join(target)))
        if (url.scheme, url.host, url.port) != (self._origin.scheme, self._origin.host, self._origin.port):
            raise _UnsafeURL("unsafe_url")
        return url

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        with self._lock, _private_diagnostics():
            self._transport.close()

    def reset_refusals(self) -> None:
        """Start the counts of refused collections again. The wait that GitHub asked for stays."""
        with self._lock:
            self._refused = dict.fromkeys(self._refused, 0)

    def _delay(self, headers: httpx.Headers, fallback: float) -> float:
        delays: list[float] = []
        retry = headers.get("retry-after")
        if retry is not None:
            try:
                delay = float(retry)
                if math.isfinite(delay) and not (retry.isascii() and retry.isdecimal()):
                    delay = fallback
            except ValueError:
                try:
                    delay = parsedate_to_datetime(retry).timestamp() - self._clock()
                except (ValueError, TypeError, OverflowError):
                    delay = fallback
            delays.append(delay)
        if headers.get("x-ratelimit-remaining") == "0":
            try:
                delays.append(float(headers["x-ratelimit-reset"]) - self._clock())
            except (KeyError, ValueError):
                delays.append(max(60, fallback))
        if any(not math.isfinite(delay) for delay in delays):
            return math.inf
        return max(0, max(delays, default=fallback))

    def _back_off(self, retries: int, headers: httpx.Headers, *, limited: bool) -> bool:
        """Delay the next request, also that of a later collection. Return whether the page has a retry left.

        After the last retry, delay only if the answer asks for it. `limited` marks a refusal, or a possible
        one, that asks for a slower pace even without a deadline.
        """
        last = retries >= self.limits.max_retries
        if last and not limited and not _names_limit(headers):
            return False
        # The backoff belongs to a page. After its last retry, the next collection waits as after a first refusal.
        step = 1 if last else 2**retries
        delay = max(step, self._delay(headers, (60 if limited else 1) * step))
        self._ready_at = self._clock() + delay + self._jitter()
        return not last

    def collect(
        self,
        path: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        single: bool = False,
        records_key: str | None = None,
        stamp: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> Collection:
        """Fetch a JSON object-array collection, following Link rel=next.

        Conditional headers apply only to the initial resource. `not_modified`
        is unavailable, never a falsely complete empty collection. Validators
        are returned only for a single-page complete response. `records_key` names
        the list in a response that wraps it in an object. `stamp` is the clock
        behind `Collection.requested_at`.

        After three REST collections in a row that a rate limit ended, this transport sends nothing
        more: every later collection and query is unavailable with `rate_limit_stop`. Three such
        queries stop only later queries. `reset_refusals` ends the stop.
        """
        with self._lock, _private_diagnostics():
            return self._collect(path, etag, last_modified, single, records_key, stamp)

    def query(
        self,
        name: QueryName,
        variables: dict[str, str | int],
        *,
        stamp: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> Collection:
        """Run one of the fixed read-only GraphQL queries under the same limits as `collect`.

        GraphQL can answer 200 with errors. Records that came with them are kept, but the
        collection is then never complete. A redirect is refused. GraphQL needs a token,
        so without one nothing is sent.
        """
        if name not in _QUERIES:
            raise ValueError("unknown query")
        if not self._token:
            return Collection(self.api_version, "unavailable", "authentication", [], [])
        with self._lock, _private_diagnostics():
            return self._collect("/graphql", None, None, False, None, stamp, name, variables)

    def _collect(
        self,
        path: str,
        etag: str | None,
        last_modified: str | None,
        single: bool,
        records_key: str | None,
        stamp: Callable[[], datetime],
        query: QueryName | None = None,
        variables: dict[str, str | int] | None = None,
    ) -> Collection:
        records: list[dict[str, object]] = []
        requested_at: list[datetime] = []
        pages = requests = retries = 0
        seen: set[str] = set()
        cursor: str | None = None
        api = "graphql" if query else "rest"
        # Whether the last answer was a refusal because of a rate limit.
        limited = False

        def failed(reason: str, *, partial: bool = False) -> Collection:
            status: Literal["partial", "unavailable"] = "partial" if pages or partial else "unavailable"
            return Collection(self.api_version, status, reason, records, requested_at)

        if max(self._refused["rest"], self._refused[api]) >= _MAX_REFUSED:
            return failed("rate_limit_stop")
        try:
            url = self._target(self._origin, path)
            headers = {
                "Accept": "application/vnd.github+json",
                "User-Agent": "merge-carlo",
                "X-GitHub-Api-Version": self.api_version,
                "Accept-Encoding": "identity",
            }
            if self._token:
                headers["Authorization"] = f"Bearer {self._token}"
            for name, value in (("If-None-Match", etag), ("If-Modified-Since", last_modified)):
                if value is not None:
                    if not value.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in value):
                        return failed("invalid_validator")
                    headers[name] = value
            while True:
                if pages >= self.limits.max_pages:
                    return failed("page_limit", partial=True)
                if requests >= self.limits.max_requests:
                    return failed("request_limit", partial=True)
                wait = max(0, self._ready_at - self._clock())
                if wait > self.limits.max_wait:
                    return failed("wait_limit", partial=True)
                if wait:
                    self._sleep(wait)
                requests += 1
                self.requests_sent += 1
                limited = False
                body: dict[str, object] | None = None
                if query:
                    after = {"after": cursor} if cursor else {}
                    body = {"query": _QUERIES[query], "variables": {**(variables or {}), **after}}
                request = httpx.Request(
                    "POST" if query else "GET",
                    url,
                    headers=headers,
                    json=body,
                    extensions={"timeout": dict.fromkeys(("connect", "read", "write", "pool"), self.limits.timeout)},
                )
                sent_at = stamp()
                try:
                    response = self._transport.handle_request(request)
                except httpx.TransportError:
                    if not self._back_off(retries, httpx.Headers(), limited=False):
                        return failed("network_error")
                    retries += 1
                    continue
                try:
                    response.request = request
                    status = response.status_code
                    if _names_limit(response.headers):
                        # Also for an answer that ends the collection without a retry, such as a 404.
                        self._ready_at = self._clock() + self._delay(response.headers, 0)
                    if 300 <= status < 400 and status != 304:
                        if query:
                            return failed("unsafe_url")
                        url = self._target(url, response.headers["location"])
                        headers.pop("If-None-Match", None)
                        headers.pop("If-Modified-Since", None)
                        continue
                    payload = bytearray()
                    if status in (200, 403):
                        if response.headers.get("content-encoding", "identity") != "identity":
                            return failed("unsupported_encoding", partial=True)
                        try:
                            for chunk in response.iter_bytes(chunk_size=65536):
                                if len(payload) + len(chunk) > self.limits.max_payload_bytes:
                                    return failed("payload_limit", partial=True)
                                payload.extend(chunk)
                        except httpx.TransportError:
                            # The lost part of a 403 could have named a secondary rate limit, so wait as for one.
                            # Only its headers prove one.
                            limited = status == 403 and _names_limit(response.headers)
                            if not self._back_off(retries, response.headers, limited=status == 403):
                                return failed("network_error")
                            retries += 1
                            continue
                    if status == 200 and self._token and self._token.encode() in payload:
                        return failed("credential_in_response")
                    data = json.loads(payload) if status == 200 else None
                    errors = data.get("errors") if query and isinstance(data, dict) else None
                    if query and self._token and self._token in json.dumps(data, ensure_ascii=False):
                        # The check above misses a token written with JSON escapes. GraphQL IDs are stored as text.
                        return failed("credential_in_response")
                    if errors is not None and (
                        not isinstance(errors, list) or any(not isinstance(item, dict) for item in errors)
                    ):
                        return failed("invalid_payload")
                    error_types = {str(item.get("type")) for item in errors or []}
                    limited = status == 429 or (
                        (status == 403 or bool(errors))
                        and (
                            _names_limit(response.headers)
                            or b"secondary rate limit" in payload.lower()
                            or "RATE_LIMITED" in error_types
                        )
                    )
                    if limited or status >= 500:
                        if not self._back_off(retries, response.headers, limited=limited):
                            return failed("retry_limit")
                        retries += 1
                        continue
                    # A redirect does not get here. GitHub can send one before it refuses the request itself.
                    self._refused[api] = 0
                    if status != 200:
                        return failed(
                            {401: "authentication", 403: "permission", 304: "not_modified"}.get(status, "unavailable")
                        )
                    if query:
                        data, cursor = _query_page(query, data.get("data") if isinstance(data, dict) else None)
                        if errors:
                            data = [item for item in data or [] if isinstance(item, dict)]
                    if single:
                        if not isinstance(data, dict):
                            return failed("invalid_payload")
                        data = [data]
                    if records_key is not None:
                        data = data.get(records_key) if isinstance(data, dict) else None
                    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
                        return failed("invalid_payload")
                    room = self.limits.max_records - len(records)
                    records.extend(data[:room])
                    requested_at.extend([sent_at] * len(data[:room]))
                    if errors:
                        denied = error_types & {"FORBIDDEN", "INSUFFICIENT_SCOPES"}
                        return failed("permission" if denied else "unavailable", partial=bool(records))
                    pages += 1
                    if len(data) > room:
                        return failed("record_limit", partial=True)
                    next_page = cursor if query else response.links.get("next", {}).get("url")
                    if not next_page:
                        etag = response.headers.get("etag") if pages == 1 else None
                        last_modified = response.headers.get("last-modified") if pages == 1 else None
                        if self._token:
                            etag = None if etag and self._token in etag else etag
                            last_modified = None if last_modified and self._token in last_modified else last_modified
                        return Collection(
                            self.api_version, "complete", None, records, requested_at, etag, last_modified
                        )
                    if query:
                        repeated = next_page in seen
                        seen.add(next_page)
                    else:
                        seen.add(str(url))
                        url = self._target(url, next_page)
                        repeated = str(url) in seen
                    if repeated:
                        return failed("pagination_cycle")
                    if len(records) >= self.limits.max_records:
                        return failed("record_limit", partial=True)
                    headers.pop("If-None-Match", None)
                    headers.pop("If-Modified-Since", None)
                    retries = 0
                finally:
                    # The outcome of this response is already decided, so an error from closing it must not replace it.
                    with suppress(Exception):
                        response.close()
        except _UnsafeURL:
            return failed("unsafe_url")
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, UnicodeError, RecursionError):
            # Never interpolate a URL, credential, response, or underlying error.
            return failed("invalid_response")
        finally:
            self._refused[api] += limited
