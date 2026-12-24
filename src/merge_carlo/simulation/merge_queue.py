"""Merge queue: entry order, speculative group builds, isolation and ejection.

An entry is an item and a revision; the queue does not know what the item is.
Times are exact seconds from the run start. At one time, the caller enters every due
item and calls advance. After each departure, it enters the items that have become
due and calls advance again, until nothing leaves.
"""

import math
from bisect import insort
from collections import Counter
from dataclasses import dataclass, field, replace
from enum import StrEnum
from fractions import Fraction
from typing import Literal

from merge_carlo.simulation.randomness import random_stream

# Item, revision, and the attempt of that revision, counted from one.
type EntryKey = tuple[str, int, int]


class QueueOutcome(StrEnum):
    """How an entry left the queue; every value except merged is an ejection reason."""

    MERGED = "merged"
    MEMBER_FAILURE = "member_failure"
    MERGE_CONFLICT = "merge_conflict"
    SUPERSEDED = "superseded"


@dataclass(frozen=True, slots=True)
class MergeQueuePolicy:
    """Assumed queue policy and failure probabilities, not a hosting product's settings.

    Build durations are equally weighted elapsed-second samples without runner
    capacity; a singleton is constant. Never supply observed enqueue-to-merge delay.
    `oracle_isolation` finds every failing member at once, which is an optimistic bound.
    Limits are inclusive per item across all revisions.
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
    max_queue_attempts: int = 100
    max_builds: int = 100

    def __post_init__(self) -> None:
        if self.isolation != "oracle_isolation":
            raise ValueError(f"isolation rule {self.isolation!r} is not supported yet; use 'oracle_isolation'")
        if self.flake_probability != 0:
            raise ValueError("flaky builds are not supported yet; leave the flake probability at zero")
        if not self.build_seconds or any(not math.isfinite(t) or t < 0 for t in self.build_seconds):
            raise ValueError("build durations must be nonempty, finite and nonnegative")
        if not math.isfinite(self.max_wait_seconds) or self.max_wait_seconds < 0:
            raise ValueError("minimum-size wait must be finite and nonnegative")
        if not 0 <= self.member_failure_probability <= 1 or not 0 <= self.merge_conflict_probability <= 1:
            raise ValueError("queue probabilities must be between zero and one")
        for limit in (
            self.max_group_size,
            self.min_group_size,
            self.max_concurrent_builds,
            self.max_queue_attempts,
            self.max_builds,
        ):
            if type(limit) is not int or limit < 1:
                raise ValueError("queue sizes and limits must be positive integers")
        if self.min_group_size > self.max_group_size:
            raise ValueError("minimum group size must not exceed the maximum")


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
    """One build of a group; without an outcome it was still running at the end.

    An invalidated build ended without a result because an earlier group lost a member.
    A passed group that has to build again keeps its passed build.
    """

    group: int
    members: tuple[EntryKey, ...]
    started_at: float
    ended_at: float | None = None
    outcome: Literal["passed", "failed", "invalidated"] | None = None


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
    entries: list[_Entry]
    # The index of the running build in the log and its end; both are None while no build runs.
    build: int | None = None
    ends_at: Fraction | None = None
    passed: bool = False


class MergeQueue:
    """Mutable queue of one replication."""

    def __init__(self, policy: MergeQueuePolicy, *, root_seed: int, replication: int) -> None:
        self.limit_reached = False
        self._policy = policy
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

        def fires(purpose: str, probability: float) -> bool:
            # Keyed by the entry alone, so that every group size and concurrency shares the draw.
            return random_stream(*self._seed, *key, purpose).random() < probability

        entry = _Entry(
            at,
            *key,
            conflicts=fires("queue-conflict", self._policy.merge_conflict_probability),
            fails=fires("queue-failure", self._policy.member_failure_probability),
        )
        insort(self._waiting, entry)
        self._visits[key] = QueueVisit(*key, float(at))

    def supersede(self, item_id: str, at: Fraction) -> None:
        """Remove a waiting entry because its item has a new revision."""
        for entry in self._waiting:
            if entry.item_id == item_id:
                self._waiting.remove(entry)
                self._leave(entry, QueueOutcome.SUPERSEDED, at)
                return
        if any(entry.item_id == item_id for entry in self._entries()):
            raise ValueError(f"replacing {item_id!r} after its group has started is not supported yet")
        raise ValueError(f"{item_id!r} is not queued")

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
        return [entry for group in self._groups for entry in group.entries] + self._waiting

    def _slot_free(self) -> bool:
        return sum(group.ends_at is not None for group in self._groups) < self._policy.max_concurrent_builds

    def _wait_ends(self) -> Fraction:
        return self._waiting[0].enqueued_at + Fraction(self._policy.max_wait_seconds)

    def _leave(self, entry: _Entry, outcome: QueueOutcome, at: Fraction) -> None:
        self._visits[entry.key()] = replace(self._visits[entry.key()], left_at=float(at), outcome=outcome)

    def _finish_builds(self, at: Fraction) -> list[tuple[_Entry, QueueOutcome]]:
        ejected: list[_Entry] = []
        for index, group in enumerate(self._groups):
            if group.ends_at is None or group.ends_at > at:
                continue
            ejected = [entry for entry in group.entries if entry.fails]
            self._stop(group, "failed" if ejected else "passed", at)
            group.passed = not ejected
            if ejected:
                group.entries = [entry for entry in group.entries if not entry.fails]
                # Later groups built on the ejected members, even those that passed or end now.
                for later in self._groups[index + 1 :]:
                    self._stop(later, "invalidated", at)
                    later.passed = False
                if not group.entries:
                    del self._groups[index]
                break
        merged: list[_Entry] = []
        while self._groups and self._groups[0].passed:
            merged += self._groups.pop(0).entries
        return [(entry, QueueOutcome.MERGED) for entry in merged] + [
            (entry, QueueOutcome.MEMBER_FAILURE) for entry in ejected
        ]

    def _start_builds(self, at: Fraction) -> list[tuple[_Entry, QueueOutcome]]:
        for group in self._groups:
            if group.ends_at is None and not group.passed and self._slot_free() and not self.limit_reached:
                self._build(group, at)
        while (
            self._waiting
            and self._slot_free()
            and not self.limit_reached
            and (len(self._waiting) >= self._policy.min_group_size or at >= self._wait_ends())
        ):
            size = self._policy.max_group_size
            entries, self._waiting = self._waiting[:size], self._waiting[size:]
            conflicting = [entry for entry in entries if entry.conflicts]
            mergeable = [entry for entry in entries if not entry.conflicts]
            if mergeable:
                self._formed += 1
                group = _Group(self._formed, mergeable)
                self._groups.append(group)
                self._build(group, at)
            if conflicting:
                return [(entry, QueueOutcome.MERGE_CONFLICT) for entry in conflicting]
        return []

    def _build(self, group: _Group, at: Fraction) -> None:
        if any(self._item_builds[entry.item_id] >= self._policy.max_builds for entry in group.entries):
            self.limit_reached = True
            return
        self._item_builds.update(entry.item_id for entry in group.entries)
        head = group.entries[0].key()
        self._headed_builds[head] += 1
        durations = self._policy.build_seconds
        stream = random_stream(*self._seed, *head, self._headed_builds[head], "queue-build")
        group.ends_at = at + Fraction(durations[int(stream.integers(len(durations)))])
        group.build = len(self._builds)
        self._builds.append(QueueBuild(group.number, tuple(entry.key() for entry in group.entries), float(at)))

    def _stop(self, group: _Group, outcome: Literal["passed", "failed", "invalidated"], at: Fraction) -> None:
        if group.build is not None:
            self._builds[group.build] = replace(self._builds[group.build], ended_at=float(at), outcome=outcome)
        group.build = group.ends_at = None
