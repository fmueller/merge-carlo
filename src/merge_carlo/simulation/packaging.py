"""Package latent work increments into integration batches.

Times are seconds from the run start. At one time, abandoned increments leave first,
then ready increments join in identifier order, then age and cadence limits apply.
Nothing happens at the horizon itself: a batch that is still open there stays open.
"""

import math
from collections.abc import Iterable
from dataclasses import astuple, dataclass, field
from fractions import Fraction
from typing import Literal, Self, get_args

from merge_carlo.attribution import ProvenanceBasis
from merge_carlo.simulation.domain import PullRequest, PullRequestState, WorkOrigin
from merge_carlo.simulation.randomness import random_stream

type CloseReason = Literal["count", "age", "cadence", "abandonment"]


@dataclass(frozen=True, slots=True)
class WorkIncrement:
    """The smallest unit of work that paired scenarios share.

    At the deadline its author gives up on it, if it has not integrated before.
    """

    increment_id: str
    author_id: str
    origin: WorkOrigin
    ready_at: float
    abandonment_deadline: float | None = None
    # The operator's label for a review bypass without an eligible fraction.
    bypass_eligible: bool = False

    def __post_init__(self) -> None:
        if not self.increment_id or not self.author_id:
            raise ValueError("increment and author identifiers must not be empty")
        if not math.isfinite(self.ready_at) or self.ready_at < 0:
            raise ValueError("ready_at must be finite and nonnegative")
        if self.abandonment_deadline is not None and not self.ready_at < self.abandonment_deadline < math.inf:
            raise ValueError("abandonment_deadline must be finite and after readiness")

    @classmethod
    def from_arrival(cls, arrival: PullRequest) -> Self:
        """Each pull-request arrival is one increment and keeps its identifier."""
        if arrival.state is not PullRequestState.READY:
            raise ValueError("an increment requires a fresh pull-request arrival")
        return cls(
            arrival.pr_id,
            arrival.author_id,
            arrival.origin,
            arrival.ready_at,
            arrival.abandonment_deadline,
            arrival.bypass_eligible,
        )


def check_basis(values: Iterable[str]) -> None:
    if any(basis not in get_args(ProvenanceBasis) for basis in values):
        raise ValueError(f"basis must be one of {', '.join(get_args(ProvenanceBasis))}")


@dataclass(frozen=True, slots=True)
class PackagingBasis:
    """Where each value of a bounded rule comes from; packaging never reads it."""

    batch_sizes: ProvenanceBasis
    max_batch_size: ProvenanceBasis
    batch_age_seconds: ProvenanceBasis
    max_batch_age_seconds: ProvenanceBasis
    cadence_seconds: ProvenanceBasis

    def __post_init__(self) -> None:
        check_basis(astuple(self))


@dataclass(frozen=True, slots=True)
class OneIncrementPerBatch:
    """Close every batch with its first increment."""


@dataclass(frozen=True, slots=True)
class BoundedPackaging:
    """Close a batch at its increment count, its age or a cadence boundary, whichever comes first.

    Sizes and ages are equally weighted samples, drawn once per batch; a singleton is
    constant. The two maximums cap what is drawn. Cadence boundaries are whole multiples of
    `cadence_seconds` after the run start, the same for every author; None means no cadence.
    """

    batch_sizes: tuple[int, ...]
    max_batch_size: int
    batch_age_seconds: tuple[float, ...]
    max_batch_age_seconds: float
    cadence_seconds: int | None
    basis: PackagingBasis

    def __post_init__(self) -> None:
        if (
            not isinstance(self.batch_sizes, tuple)
            or not self.batch_sizes
            or any(type(size) is not int or size < 1 for size in self.batch_sizes)
        ):
            raise ValueError("batch_sizes must be a nonempty tuple of positive integers")
        if type(self.max_batch_size) is not int or self.max_batch_size < 1:
            raise ValueError("max_batch_size must be a positive integer")
        if (
            not isinstance(self.batch_age_seconds, tuple)
            or not self.batch_age_seconds
            or any(isinstance(age, bool) or not 0 < age < math.inf for age in self.batch_age_seconds)
        ):
            raise ValueError("batch_age_seconds must be a nonempty tuple of finite, positive seconds")
        if isinstance(self.max_batch_age_seconds, bool) or not 0 < self.max_batch_age_seconds < math.inf:
            raise ValueError("max_batch_age_seconds must be finite and positive")
        if self.cadence_seconds is not None and (type(self.cadence_seconds) is not int or self.cadence_seconds < 1):
            raise ValueError("cadence_seconds must be a positive whole number or None")


type PackagingRule = OneIncrementPerBatch | BoundedPackaging


@dataclass(frozen=True, slots=True)
class Batch:
    """One author's increments, named after the increment that opened the batch.

    `increments` are those it closed with, or still holds at the horizon if `closed_at` is
    None. They can have a later deadline. `abandoned` are those that left while it was open.
    A batch that lost all its increments closed by abandonment and has nothing to integrate.
    """

    batch_id: str
    author_id: str
    opened_at: float
    size_limit: int
    age_limit_seconds: float | None
    increments: tuple[WorkIncrement, ...]
    abandoned: tuple[WorkIncrement, ...]
    closed_at: float | None = None
    closed_by: CloseReason | None = None


@dataclass(slots=True)
class _OpenBatch:
    first: WorkIncrement
    size_limit: int
    age_limit_seconds: float | None
    # The earlier of the age limit and the first cadence boundary, both known when the batch opens.
    # Unused for one increment per batch, which closes as it opens.
    due_at: float
    due_by: CloseReason
    # In the order (ready_at, increment_id), with the increments that left.
    joined: list[WorkIncrement] = field(default_factory=list)


def package_increments(
    increments: Iterable[WorkIncrement],
    rule: PackagingRule,
    *,
    horizon: float,
    root_seed: int,
    replication: int,
) -> tuple[Batch, ...]:
    """Put every increment into exactly one batch; return the batches by opening time and identifier.

    Size and age limits are keyed by the batch's first increment, so scenarios in which the
    same increment opens a batch share both draws. Increments that are ready at or after
    the horizon raise ValueError.
    """
    ordered = sorted(increments, key=lambda increment: (increment.ready_at, increment.increment_id))
    if len({increment.increment_id for increment in ordered}) != len(ordered):
        raise ValueError("increment identifiers must be unique")
    if not 0 < horizon < math.inf:
        raise ValueError("horizon must be finite and positive")
    if any(increment.ready_at >= horizon for increment in ordered):
        raise ValueError("increments must be ready before the horizon")

    batches: list[Batch] = []
    open_batches: dict[str, _OpenBatch] = {}

    def left(increment: WorkIncrement, at: float) -> bool:
        deadline = increment.abandonment_deadline
        return deadline is not None and deadline <= at and deadline < horizon

    def finish(batch: _OpenBatch, at: float, reason: CloseReason | None) -> None:
        batches.append(
            Batch(
                batch.first.increment_id,
                batch.first.author_id,
                batch.first.ready_at,
                batch.size_limit,
                batch.age_limit_seconds,
                increments=tuple(increment for increment in batch.joined if not left(increment, at)),
                abandoned=tuple(increment for increment in batch.joined if left(increment, at)),
                closed_at=None if reason is None else at,
                closed_by=reason,
            )
        )
        del open_batches[batch.first.author_id]

    def settle(batch: _OpenBatch, at: float) -> None:
        """Close the batch if it emptied by this time or was due before it."""
        until = min(at, batch.due_at)
        if all(left(increment, until) for increment in batch.joined):
            finish(batch, max(increment.abandonment_deadline or 0 for increment in batch.joined), "abandonment")
        elif batch.due_at < at:
            finish(batch, batch.due_at, batch.due_by)

    for increment in ordered:
        now, author = increment.ready_at, increment.author_id
        if author in open_batches:
            settle(open_batches[author], now)
        if author not in open_batches:
            open_batches[author] = _open(increment, rule, root_seed, replication)
        batch = open_batches[author]
        batch.joined.append(increment)
        if sum(not left(member, now) for member in batch.joined) == batch.size_limit:
            finish(batch, now, "count")
    for batch in list(open_batches.values()):
        settle(batch, horizon)
    for batch in list(open_batches.values()):
        finish(batch, horizon, None)
    return tuple(sorted(batches, key=lambda batch: (batch.opened_at, batch.batch_id)))


def _open(first: WorkIncrement, rule: PackagingRule, root_seed: int, replication: int) -> _OpenBatch:
    if isinstance(rule, OneIncrementPerBatch):
        return _OpenBatch(first, 1, None, first.ready_at, "count")

    def draw[T](samples: tuple[T, ...], purpose: str) -> T:
        stream = random_stream(root_seed, replication, first.increment_id, purpose)
        return samples[int(stream.integers(len(samples)))]

    size = min(draw(rule.batch_sizes, "batch-size"), rule.max_batch_size)
    age = min(draw(rule.batch_age_seconds, "batch-age"), rule.max_batch_age_seconds)
    due_at = first.ready_at + age
    due_by: CloseReason = "age"
    if rule.cadence_seconds is not None:
        # The run start is no boundary, so work that is ready at 0 waits for the first one.
        boundary = max(1, math.ceil(Fraction(first.ready_at) / rule.cadence_seconds)) * rule.cadence_seconds
        if boundary < due_at:
            due_at, due_by = float(boundary), "cadence"
    return _OpenBatch(first, size, age, due_at, due_by)
