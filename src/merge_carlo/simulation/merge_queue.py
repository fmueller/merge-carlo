"""Merge queue: entry order, speculative group builds, isolation and ejection.

An entry is an item and a revision; the queue does not know what the item is.
Times are exact seconds from the run start. At one time, the caller withdraws items, then
enters every due item and calls advance. After each departure, it enters the items that
have become due and calls advance again, until nothing leaves.
"""

import math
from bisect import insort
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from fractions import Fraction
from typing import Literal

from merge_carlo.simulation.randomness import random_stream

# Item, revision, and the attempt of that revision, counted from one.
type EntryKey = tuple[str, int, int]

# Why a build started. After an ejection, member_left marks the rest of the build that lost a member
# and earlier_ejection a later group. The same two follow a member that loses a part of itself.
type BuildCause = Literal["new_group", "bisect", "flaky_retry", "member_left", "earlier_ejection"]
type BuildOutcome = Literal["passed", "failed", "flaked", "invalidated"]


class QueueOutcome(StrEnum):
    """How an entry left the queue; every value except merged is an ejection reason."""

    MERGED = "merged"
    MEMBER_FAILURE = "member_failure"
    MERGE_CONFLICT = "merge_conflict"
    RETRY_EXHAUSTED = "retry_exhausted"
    ABANDONED = "abandoned"
    SUPERSEDED = "superseded"


@dataclass(frozen=True, slots=True)
class MergeQueuePolicy:
    """Assumed queue policy and failure probabilities, not a hosting product's settings.

    Build durations are equally weighted elapsed-second samples without runner
    capacity; a singleton is constant. Never supply observed enqueue-to-merge delay.
    `oracle_isolation` finds every failing member at once, which is an optimistic bound.
    `bisect` rebuilds the halves of a failed group one after the other until each failing
    member has failed alone. `max_build_attempts` counts the first build and its retries.
    `max_queue_attempts` and `max_builds` are inclusive per item across all revisions.
    """

    build_seconds: tuple[float, ...]
    max_group_size: int = 1
    min_group_size: int = 1
    max_wait_seconds: float = 0
    max_concurrent_builds: int = 1
    member_failure_probability: float = 0
    merge_conflict_probability: float = 0
    isolation: Literal["oracle_isolation", "bisect"] = "oracle_isolation"
    flake_probability: float = 0
    max_build_attempts: int = 3
    max_queue_attempts: int = 100
    max_builds: int = 100

    def __post_init__(self) -> None:
        if self.isolation not in ("oracle_isolation", "bisect"):
            raise ValueError("isolation must be 'oracle_isolation' or 'bisect'")
        if (
            not isinstance(self.build_seconds, tuple)
            or not self.build_seconds
            or any(not math.isfinite(t) or t < 0 for t in self.build_seconds)
        ):
            raise ValueError("build_seconds must be a nonempty tuple of finite, nonnegative seconds")
        if not math.isfinite(self.max_wait_seconds) or self.max_wait_seconds < 0:
            raise ValueError("max_wait_seconds must be finite and nonnegative")
        for name in ("member_failure_probability", "merge_conflict_probability", "flake_probability"):
            if not 0 <= getattr(self, name) <= 1:
                raise ValueError(f"{name} must be between zero and one")
        for name in (
            "max_group_size",
            "min_group_size",
            "max_concurrent_builds",
            "max_build_attempts",
            "max_queue_attempts",
            "max_builds",
        ):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.min_group_size > self.max_group_size:
            raise ValueError("min_group_size must not exceed max_group_size")


@dataclass(frozen=True, slots=True)
class ItemOutcomes:
    """What the caller decides about its items, in place of the probabilities of the policy.

    `conflicts` is asked once per entry, when its group starts. `fails` and `flake_probability` are asked when a
    build ends, `fails` also again for the same entry, whose answer must not change unless the item does.
    """

    conflicts: Callable[[str, Fraction], bool]
    fails: Callable[[str], bool]
    # Of a build with these items, none of which fails.
    flake_probability: Callable[[tuple[str, ...], Fraction], float]


@dataclass(frozen=True, slots=True)
class QueueVisit:
    """One entry from enqueue to departure; without an outcome it was still in the queue at the end."""

    item_id: str
    revision: int
    attempt: int
    enqueued_at: float
    left_at: float | None = None
    outcome: QueueOutcome | None = None


@dataclass(frozen=True, slots=True)
class QueueBuild:
    """One build of a group or, under bisect, of a part of it.

    Without an outcome it was still running at the end. A failed build has a failing member, a
    flaked one has none. An invalidated build ended without a result because one of its members
    or a member of an earlier group left. A passed group that has to build again keeps its
    passed build.
    """

    group: int
    members: tuple[EntryKey, ...]
    started_at: float
    cause: BuildCause
    ended_at: float | None = None
    outcome: BuildOutcome | None = None


@dataclass(frozen=True, slots=True)
class MergeQueueLog:
    """Visits in the order of enqueue calls and builds in start order, over the whole run."""

    visits: tuple[QueueVisit, ...]
    builds: tuple[QueueBuild, ...]


@dataclass(frozen=True, slots=True, order=True)
class _Entry:
    enqueued_at: Fraction
    item_id: str
    revision: int
    attempt: int
    conflicts: bool = field(compare=False)
    fails: bool = field(compare=False)

    def key(self) -> EntryKey:
        return self.item_id, self.revision, self.attempt


@dataclass(slots=True)
class _Group:
    number: int
    # What still has to pass, in queue order: the whole group or, under bisect, its open halves.
    # Only the first part builds.
    parts: list[list[_Entry]]
    # Members that passed and wait for earlier entries.
    passed: list[_Entry] = field(default_factory=list)
    # The cause of the first part's next build, and how many of its builds flaked in a row.
    cause: BuildCause = "new_group"
    flakes: int = 0
    # The index of the running build in the log and its end; both are None while no build runs.
    build: int | None = None
    ends_at: Fraction | None = None

    def entries(self) -> list[_Entry]:
        return [*self.passed, *(entry for part in self.parts for entry in part)]


class MergeQueue:
    """Mutable queue of one replication."""

    def __init__(
        self, policy: MergeQueuePolicy, *, root_seed: int, replication: int, outcomes: ItemOutcomes | None = None
    ) -> None:
        self.limit_reached = False
        self._policy = policy
        # None draws every outcome from the entry itself.
        self._outcomes = outcomes
        self._seed = (root_seed, replication)
        self._waiting: list[_Entry] = []
        # Unmerged groups in queue order. Each one builds on trunk plus all groups before it.
        self._groups: list[_Group] = []
        self._formed = 0
        self._entered: Counter[str] = Counter()
        self._attempts: Counter[tuple[str, int]] = Counter()
        self._item_builds: Counter[str] = Counter()
        self._headed_builds: Counter[EntryKey] = Counter()
        self._visits: dict[EntryKey, QueueVisit] = {}
        self._builds: list[QueueBuild] = []

    def enqueue(self, item_id: str, revision: int, at: Fraction) -> None:
        if any(entry.item_id == item_id for entry in self._entries()):
            raise ValueError(f"{item_id!r} is already queued")
        if self._entered[item_id] >= self._policy.max_queue_attempts:
            self.limit_reached = True
            return
        self._entered[item_id] += 1
        self._attempts[item_id, revision] += 1
        key = (item_id, revision, self._attempts[item_id, revision])
        # Keyed by the entry alone, so that every group size, concurrency and isolation rule shares the draws.
        drawn = self._outcomes is None
        entry = _Entry(
            at,
            *key,
            conflicts=drawn and self._fires(self._policy.merge_conflict_probability, *key, "queue-conflict"),
            fails=drawn and self._fires(self._policy.member_failure_probability, *key, "queue-failure"),
        )
        insort(self._waiting, entry)
        self._visits[key] = QueueVisit(*key, float(at))

    def withdraw(
        self, item_id: str, reason: Literal[QueueOutcome.ABANDONED, QueueOutcome.SUPERSEDED], at: Fraction
    ) -> None:
        """Remove an item's entry, if it is queued. Call this before advance at the same time."""
        entry = next((entry for entry in self._entries() if entry.item_id == item_id), None)
        if entry is None:
            return
        if entry in self._waiting:
            self._waiting.remove(entry)
        else:
            group = next(group for group in self._groups if entry in group.entries())
            self._eject(group, [entry], "invalidated", at)
        self._leave(entry, reason, at)

    def change(self, item_id: str, at: Fraction) -> None:
        """Take note that a queued item lost a part of itself. Call this before advance at the same time.

        It keeps its entry. A running build with it starts again, and later groups were built on what left.
        """
        group = next((g for g in self._groups if any(entry.item_id == item_id for entry in g.entries())), None)
        if group is None:
            return
        if group.build is not None and any(entry.item_id == item_id for entry in group.parts[0]):
            group.cause = "member_left"
            group.flakes = 0
            self._stop(group, "invalidated", at)
        self._restart_after(group, at)

    def advance(self, at: Fraction) -> tuple[tuple[str, QueueOutcome], ...]:
        """Finish due builds and, if nothing leaves, start builds; return what leaves, in queue order.

        Call again after a departure, once the caller has entered items that are due.
        """
        while not self.limit_reached:
            left = self._finish_builds(at) or self._start_builds(at)
            if left or not any(group.ends_at is not None and group.ends_at <= at for group in self._groups):
                for entry, outcome in left:
                    self._leave(entry, outcome, at)
                return tuple((entry.item_id, outcome) for entry, outcome in left)
        return ()

    def next_event(self) -> Fraction | None:
        """The next time at which advance can have an effect without a new entry."""
        times = [group.ends_at for group in self._groups if group.ends_at is not None]
        if self._waiting and self._slot_free():
            times.append(self._wait_ends())
        return min(times, default=None)

    def log(self) -> MergeQueueLog:
        return MergeQueueLog(tuple(self._visits.values()), tuple(self._builds))

    def _entries(self) -> list[_Entry]:
        return [entry for group in self._groups for entry in group.entries()] + self._waiting

    def _fires(self, probability: float, *key: str | int) -> bool:
        return random_stream(*self._seed, *key).random() < probability

    def _slot_free(self) -> bool:
        return sum(group.ends_at is not None for group in self._groups) < self._policy.max_concurrent_builds

    def _wait_ends(self) -> Fraction:
        return self._waiting[0].enqueued_at + Fraction(self._policy.max_wait_seconds)

    def _leave(self, entry: _Entry, outcome: QueueOutcome, at: Fraction) -> None:
        self._visits[entry.key()] = replace(self._visits[entry.key()], left_at=float(at), outcome=outcome)

    def _finish_builds(self, at: Fraction) -> list[tuple[_Entry, QueueOutcome]]:
        ejected: list[tuple[_Entry, QueueOutcome]] = []
        for group in self._groups:
            if group.ends_at is None or group.ends_at > at:
                continue
            part = group.parts[0]
            failing = [entry for entry in part if self._fails(entry)]
            if failing and self._policy.isolation == "bisect" and len(part) > 1:
                self._stop(group, "failed", at)
                middle = (len(part) + 1) // 2
                self._replace_part(group, [part[:middle], part[middle:]])
            elif failing:
                self._eject(group, failing, "failed", at)
                ejected = [(entry, QueueOutcome.MEMBER_FAILURE) for entry in failing]
                break
            elif not self._flakes(part, at):
                self._stop(group, "passed", at)
                group.passed += part
                self._replace_part(group, [])
            elif group.flakes + 1 < self._policy.max_build_attempts:
                self._stop(group, "flaked", at)
                group.flakes += 1
                group.cause = "flaky_retry"
            else:
                self._eject(group, part, "flaked", at)
                ejected = [(entry, QueueOutcome.RETRY_EXHAUSTED) for entry in part]
                break
        merged: list[_Entry] = []
        while self._groups:
            first = self._groups[0]
            merged += first.passed
            first.passed = []
            if first.parts:
                break
            del self._groups[0]
        return [(entry, QueueOutcome.MERGED) for entry in merged] + ejected

    def _conflicts(self, entry: _Entry, at: Fraction) -> bool:
        return entry.conflicts if self._outcomes is None else self._outcomes.conflicts(entry.item_id, at)

    def _fails(self, entry: _Entry) -> bool:
        return entry.fails if self._outcomes is None else self._outcomes.fails(entry.item_id)

    def _flakes(self, part: list[_Entry], at: Fraction) -> bool:
        """Whether the build of this part that ends now flakes; keyed like the build's duration."""
        probability = (
            self._policy.flake_probability
            if self._outcomes is None
            else self._outcomes.flake_probability(tuple(entry.item_id for entry in part), at)
        )
        head = part[0].key()
        return self._fires(probability, *head, self._headed_builds[head], "queue-flake")

    def _replace_part(self, group: _Group, parts: list[list[_Entry]]) -> None:
        """Put these parts in place of the first one; the part that is now first has not built yet."""
        group.parts[:1] = parts
        group.cause = "bisect"
        group.flakes = 0

    def _eject(self, group: _Group, leaving: list[_Entry], outcome: BuildOutcome, at: Fraction) -> None:
        """Take entries out of a group, ending its build with this outcome if that build includes them."""
        if group.parts and leaving[0] in group.parts[0]:
            if leaving == group.parts[0]:
                # Nothing of this part is left, so the next build is of another half.
                group.cause = "bisect"
            elif group.build is not None:
                group.cause = "member_left"
            group.flakes = 0
            self._stop(group, outcome, at)
        group.passed = [entry for entry in group.passed if entry not in leaving]
        remaining = [[entry for entry in part if entry not in leaving] for part in group.parts]
        group.parts = [part for part in remaining if part]
        self._restart_after(group, at)
        if not group.entries():
            self._groups.remove(group)

    def _restart_after(self, group: _Group, at: Fraction) -> None:
        """Make the later groups build again. They built on what left this one, even if they passed or end now."""
        for later in self._groups[self._groups.index(group) + 1 :]:
            self._stop(later, "invalidated", at)
            later.parts = [later.entries()]
            later.passed = []
            later.cause = "earlier_ejection"
            later.flakes = 0

    def _start_builds(self, at: Fraction) -> list[tuple[_Entry, QueueOutcome]]:
        for group in self._groups:
            if group.ends_at is None and group.parts and self._slot_free() and not self.limit_reached:
                self._build(group, at)
        while (
            self._waiting
            and self._slot_free()
            and not self.limit_reached
            and (len(self._waiting) >= self._policy.min_group_size or at >= self._wait_ends())
        ):
            size = self._policy.max_group_size
            entries, self._waiting = self._waiting[:size], self._waiting[size:]
            conflicting = [entry for entry in entries if self._conflicts(entry, at)]
            mergeable = [entry for entry in entries if entry not in conflicting]
            if mergeable:
                self._formed += 1
                group = _Group(self._formed, [mergeable])
                self._groups.append(group)
                self._build(group, at)
            if conflicting:
                return [(entry, QueueOutcome.MERGE_CONFLICT) for entry in conflicting]
        return []

    def _build(self, group: _Group, at: Fraction) -> None:
        part = group.parts[0]
        if any(self._item_builds[entry.item_id] >= self._policy.max_builds for entry in part):
            self.limit_reached = True
            return
        self._item_builds.update(entry.item_id for entry in part)
        head = part[0].key()
        self._headed_builds[head] += 1
        durations = self._policy.build_seconds
        stream = random_stream(*self._seed, *head, self._headed_builds[head], "queue-build")
        group.ends_at = at + Fraction(durations[int(stream.integers(len(durations)))])
        group.build = len(self._builds)
        self._builds.append(QueueBuild(group.number, tuple(entry.key() for entry in part), float(at), group.cause))

    def _stop(self, group: _Group, outcome: BuildOutcome, at: Fraction) -> None:
        if group.build is not None:
            self._builds[group.build] = replace(self._builds[group.build], ended_at=float(at), outcome=outcome)
        group.build = group.ends_at = None
