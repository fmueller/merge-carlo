# Read-only GitHub transport

`merge_carlo.github.GitHubTransport` is the serial, read-only Python API that
[`collect`](cohort-collection.md) uses: REST GETs and two fixed GraphQL queries. It stores
nothing itself.
Only use it with a repository you are authorized to read. It reads
`GITHUB_TOKEN` from the environment; never put a token in a URL or command line.
An absent or empty token permits unauthenticated public reads. Creating the transport with a
token that holds a space, a line break, another control character or a character outside ASCII
raises `CredentialError`, a `ValueError`. Nothing is removed from the token, not even at its ends.

```python
from merge_carlo.github import GitHubTransport, TransportLimits

with GitHubTransport(limits=TransportLimits(max_pages=10)) as github:
    collection = github.collect("/repos/OWNER/REPO/pulls?state=all&per_page=100")
```

The approved origin is fixed to `https://api.github.com`; enterprise and custom
origins are not supported. Initial URLs, redirects, and Link `rel=next` targets
must have that exact scheme, host, and port, without user information or
fragments. All requests use the GitHub JSON
Accept header, `merge-carlo` User-Agent, and configurable `api_version`
(default `2022-11-28`). The version is attached to every `Collection`, including
failures; extraction writers must carry it into every extraction manifest.
No cookie jar, environment proxies, automatic redirects, or write methods exist.

`Collection.requested_at` holds one time per record: just before the request that supplied
its page was sent, after any wait, retry or redirect. `collect` takes it from the clock
passed as `stamp`, which is the current time by default.

`Collection.status` is `complete`, `partial`, or `unavailable`. Earlier pages
are retained after a later failure. Limits yield `partial`, never a falsely
complete empty history. `reason` contains a fixed diagnostic code, not server
text. `records_key` names the list in a response that wraps it in an object, such as
`check_runs`; `total_count` is not checked. Raw record lists are transient and excluded from representations; callers
must project them before persistence. Validators are available only for a
single-page completed collection. Pass `etag` and/or `last_modified` to recheck
that resource; these conditional headers are removed on pagination/redirects.
A `304` yields `unavailable` with `not_modified`, requiring the caller's cached
representation, rather than silently fabricating an empty complete result.

`requests_sent` counts all requests of the transport, including retries, redirects and pages. A
caller can use it to bound several collections together.

## GraphQL queries

GitHub documents the history of merge queue events only in GraphQL, where a query is also a
POST. The queue settings are read there too, because REST shows only those set by a ruleset:

```python
with GitHubTransport() as github:
    events = github.query("merge_queue_events", {"owner": "OWNER", "name": "REPO", "number": 7})
    settings = github.query("merge_queue_configuration", {"owner": "OWNER", "name": "REPO"})
```

The two query texts are constants. A caller chooses one by name and supplies variables, which
GraphQL treats as data, so no caller can send a mutation or another query. `query` returns a
`Collection` under the same origin, redaction, budgets and retries as `collect`, with these
differences:

- GraphQL needs a token. Without one the result is `unavailable` with `authentication`, and
  nothing is sent.
- A redirect is refused with `unsafe_url`.
- An answer with the status 200 can hold `errors`. It is never `complete`: records that came
  with it are kept as `partial`. A denied field gives the reason `permission`, any other error
  `unavailable`. A rate-limit error is retried like a `429`.
- GitHub [documents](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/choosing-permissions-for-a-github-app#choosing-permissions-for-graphql-api-access)
  a `401` for a GitHub App that lacks a permission. So `authentication` can also mean that here.
- An unexpected form gives `invalid_payload`. A `null` queue is a complete answer without
  records.

## Bounds and retries

`TransportLimits` rejects unknown settings and invalid bounds:

| Setting | Default | Scope |
|---|---:|---|
| `max_requests` | 1000 | Each collection, including redirects/retries |
| `max_pages` | 100 | Successful pages per collection |
| `max_payload_bytes` | 8,000,000 | Each response read, streamed before JSON parsing |
| `max_records` | 100,000 | Each collection |
| `max_retries` | 3 | Each page (shared with redirects) |
| `timeout` | 30 seconds | Each connect/read/write/pool operation |
| `max_wait` | 3600 seconds | Maximum permitted rate-limit wait |

Compressed responses are refused (requests advertise `Accept-Encoding:
identity`) to avoid decompression before the byte budget can be checked.
Timeouts bound individual I/O operations, not total extraction wall time.

Authentication (`401`), permission (`403` without rate-limit evidence), and
inaccessibility (`404`) are not retried. `429`, rate-limited `403`, and every
server error (`500` and above) are retried, as are connection-level transport failures: a
connection that fails or times out before the answer, or while its body arrives.
If they keep failing, the reason is `network_error`. Nothing of a body that broke
off is parsed or stored. Its rate-limit headers still count, and a `403` that broke
off without them waits at least 60 seconds, because the lost part could have named a
secondary limit. A complete body that is not valid JSON gives `invalid_response` and
is not retried.
`Retry-After` seconds or HTTP dates and primary `x-ratelimit-reset` epoch seconds
are honored; where both apply, the later deadline wins. Secondary limits without
a deadline wait at least 60 seconds. Exponential fallback plus random jitter
prevents synchronized retries. Any other answer with a readable `Retry-After`
or `x-ratelimit-remaining: 0`, such as data, a redirect or a `404`, delays the next
request too, including that of the next collection. Excessive waits stop with
`wait_limit`, never retry early. Missing/malformed deadlines fall back
conservatively; after a non-finite deadline, nothing more is sent.

The last allowed attempt for a page also delays the next collection on the same transport,
although the collection itself has ended with `retry_limit` or `network_error`:

| Last answer | Wait before the next request, plus jitter |
|---|---|
| `Retry-After`, or `x-ratelimit-remaining: 0` with a reset time, also on a server error or an answer that broke off | Until that time, at least 1 second |
| A rate limit without a readable deadline, or a `403` that broke off without one | 60 seconds |
| A server error, a broken connection or another answer that broke off, without these headers | None |

GitHub asks clients to wait [at least one
minute](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api#handle-rate-limit-errors-appropriately)
after a limit without a deadline. The other failures ask for nothing, and the next
collection has its own retries. A server error, or a `200` that broke off, with an
unreadable `Retry-After` waits 1 second. If the wait is longer than `max_wait`, the
following collections end with `wait_limit` and send nothing until it is short enough.

### When GitHub keeps refusing

After three collections in a row that a rate limit ended, the transport sends nothing more, because
GitHub can [ban an integration that goes
on](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api#handle-rate-limit-errors-appropriately).
Every later collection is `unavailable` with the reason `rate_limit_stop`. This lasts until you call
`reset_refusals()`, for example before another repository. It starts both counts below again but keeps the
wait that GitHub asked for, which a new transport would not know. The number is fixed. The last answer that a collection
gets decides whether it counts:

| Last answer | Effect on the count |
|---|---|
| `429`, a `403` or a GraphQL error that names a rate limit, or a `403` that broke off after such headers | Counts |
| Any other answer to the request itself, such as data, `401`, `403` for a missing permission, or `404` | Starts again at zero |
| A server error, also with `Retry-After`; a lost connection; an answer that broke off without proof of a limit; an answer that merge-carlo refuses or cannot read, such as one that is too large, holds your token or is not valid JSON | None |
| No request, for example after `wait_limit` or for a query without a token | None |

A refusal that a retry overcomes therefore starts the count again. So does a page that arrives before the
next one is refused, and that collection then counts as the first. A redirect does not, because GitHub
redirects every request to a renamed repository, also during a limit.

Most of GitHub's limits are [separate for REST and
GraphQL](https://docs.github.com/en/graphql/overview/rate-limits-and-query-limits-for-the-graphql-api), so each
has its own count, which an answer from the other leaves alone. Three refused queries stop only later queries.
Three refused REST collections stop both: a run gets nearly all its data through REST, and some limits
are shared.

Without a stated deadline, the three collections take about 23 minutes. If GitHub names a wait each time,
they take up to eleven such waits. The stop does not limit a run in which GitHub answers again in between.
Server errors with a long `Retry-After` do not stop it either: each collection still waits for its retries.

Injected clock, sleep, jitter and `httpx.MockTransport` support deterministic offline
tests. The rate-limit rules and the GraphQL queries were tested only this way.

The adapter emits no remote diagnostics. It also suppresses the current thread's
httpcore HTTP/1.1 and connection traces during transport work, because DEBUG
traces can contain reflected credentials in response headers and errors. Other
threads and application logging are unchanged. Injected transports are trusted
test infrastructure, not an untrusted extension API.

See GitHub's [GraphQL limits](https://docs.github.com/en/graphql/overview/rate-limits-and-query-limits-for-the-graphql-api) and [REST best practices](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api).
