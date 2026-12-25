"""Packaging fixtures calculated by hand from the spec, and its invariants."""

from dataclasses import replace
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from merge_carlo.simulation.domain import LifecycleEvent, PullRequest, WorkOrigin
from merge_carlo.simulation.packaging import (
    Batch,
    BoundedPackaging,
    OneIncrementPerBatch,
    PackagingBasis,
    PackagingRule,
    WorkIncrement,
    package_increments,
)
from merge_carlo.simulation.randomness import random_stream

pytestmark = pytest.mark.unit

ASSUMED = PackagingBasis("assumed", "assumed", "assumed", "assumed", "assumed")


def increment(name: str, ready: float, deadline: float | None = None) -> WorkIncrement:
    """The first letter of the name is the author."""
    return WorkIncrement(name, name[0], WorkOrigin.HUMAN, ready, deadline)


def bounded(count: int = 99, age: float = 9000, cadence: int | None = None) -> BoundedPackaging:
    return BoundedPackaging((count,), count, (age,), age, cadence, ASSUMED)


def package(rule: PackagingRule, *work: WorkIncrement, until: float = 1000) -> tuple[Batch, ...]:
    return package_increments(work, rule, horizon=until, root_seed=7, replication=3)


def summary(batches: tuple[Batch, ...]) -> list[tuple[str, float | None, str | None]]:
    """The increments that each batch holds, when it closed and why."""
    return [(" ".join(i.increment_id for i in b.increments), b.closed_at, b.closed_by) for b in batches]


@pytest.mark.parametrize(
    "rule,work,expected",
    [
        pytest.param(
            bounded(count=2),
            [("a1", 0), ("b1", 10), ("a2", 20)],
            [("a1 a2", 20, "count"), ("b1", None, None)],
            id="each author has an open batch",
        ),
        pytest.param(
            bounded(count=2),
            [("b1", 5), ("a2", 5), ("b2", 5), ("a1", 5)],
            [("a1 a2", 5, "count"), ("b1 b2", 5, "count")],
            id="two authors ready at the same time",
        ),
        pytest.param(
            bounded(count=2),
            [("a5", 5), ("a3", 5), ("a1", 5), ("a4", 5), ("a2", 5)],
            [("a1 a2", 5, "count"), ("a3 a4", 5, "count"), ("a5", None, None)],
            id="simultaneous increments beyond the count start new batches",
        ),
        pytest.param(
            bounded(age=100),
            [("a1", 10), ("a2", 110), ("a3", 110.5)],
            [("a1 a2", 110, "age"), ("a3", 210.5, "age")],
            id="ready on the age boundary",
        ),
        pytest.param(
            bounded(cadence=100),
            [("a1", 0), ("a2", 100), ("b1", 100), ("a3", 100.5)],
            [("a1 a2", 100, "cadence"), ("b1", 100, "cadence"), ("a3", 200, "cadence")],
            id="ready on a cadence boundary, and at the run start",
        ),
        pytest.param(
            bounded(age=100, cadence=250),
            [("a1", 0), ("a2", 200), ("b1", 150)],
            [("a1", 100, "age"), ("b1", 250, "age"), ("a2", 250, "cadence")],
            id="the earlier limit applies, and age is named when both fall together",
        ),
        pytest.param(
            bounded(count=2, age=100, cadence=100),
            [("a1", 0), ("a2", 100), ("a3", 100)],
            [("a1 a2", 100, "count"), ("a3", 100, "cadence")],
            id="count, age and cadence at the same moment",
        ),
        pytest.param(
            bounded(count=2, age=180),
            [("a1", 0, 50), ("a2", 100), ("a3", 200)],
            [("", 50, "abandonment"), ("a2 a3", 200, "count")],
            id="an emptied batch passes on neither its count nor its age",
        ),
        pytest.param(
            bounded(count=3, age=300),
            [("a1", 0, 50), ("a2", 10), ("a3", 60)],
            [("a2 a3", 300, "age")],
            id="a batch keeps its age when its first increment leaves",
        ),
        pytest.param(
            bounded(age=100),
            [("a1", 0, 100), ("b1", 0, 100), ("b2", 10)],
            [("", 100, "abandonment"), ("b2", 100, "age")],
            id="abandoned at the moment the batch would close",
        ),
        pytest.param(
            bounded(count=3, age=100),
            [("a1", 0, 50), ("a2", 50), ("b1", 0), ("b2", 10, 50), ("b3", 50), ("b4", 60)],
            [("", 50, "abandonment"), ("b1 b3 b4", 60, "count"), ("a2", 150, "age")],
            id="abandoned when another increment becomes ready, which gets its own age",
        ),
        pytest.param(
            bounded(age=100),
            [("a1", 0, 150), ("a2", 50, 101), ("a3", 120)],
            [("a1 a2", 100, "age"), ("a3", 220, "age")],
            id="abandoned only after the batch closed",
        ),
        pytest.param(
            bounded(age=500),
            [("a1", 499), ("b1", 500), ("c1", 600, 1000), ("c2", 600, 999)],
            [("a1", 999, "age"), ("b1", None, None), ("c1", None, None)],
            id="nothing closes or leaves at the horizon",
        ),
        pytest.param(
            OneIncrementPerBatch(),
            [("a2", 5), ("a1", 5, 6), ("b1", 0)],
            [("b1", 0, "count"), ("a1", 5, "count"), ("a2", 5, "count")],
            id="one increment per batch",
        ),
    ],
)
def test_what_closes_a_batch(rule: PackagingRule, work: list[Any], expected: list[Any]) -> None:
    assert summary(package(rule, *(increment(*item) for item in work))) == expected


def test_batch_records_its_limits_and_abandoned_increments() -> None:
    first, second = increment("a1", 5, 50), increment("a2", 10)
    assert package(bounded(count=3, age=300), second, first) == (
        Batch("a1", "a", 5, 3, 300, increments=(second,), abandoned=(first,), closed_at=305, closed_by="age"),
    )


def test_limits_are_drawn_once_per_batch_and_capped() -> None:
    sizes, ages = (2, 3, 4, 5), (100.0, 200.0, 300.0, 400.0)
    rule = BoundedPackaging(sizes, 4, ages, 300, None, ASSUMED)
    # The second increment joins each batch. It draws nothing, even when the first one leaves at 20.
    firsts = [f"{author}1" for author in "abcdefghijklmnop"]
    work = [increment(name, 0, 20) for name in firsts] + [increment(f"{name[0]}2", 10) for name in firsts]
    batches = {b.batch_id: b for b in package(rule, *work)}
    drawn = {
        name: (
            sizes[int(random_stream(7, 3, name, "batch-size").integers(4))],
            ages[int(random_stream(7, 3, name, "batch-age").integers(4))],
        )
        for name in firsts
    }
    # The draws fall on both sides of both maximums.
    assert {2, 3, 5} <= {size for size, _ in drawn.values()}
    assert {200, 300, 400} <= {age for _, age in drawn.values()}
    assert {name: (batches[name].size_limit, batches[name].age_limit_seconds) for name in firsts} == {
        name: (min(size, 4), min(age, 300)) for name, (size, age) in drawn.items()
    }
    other_basis = PackagingBasis("observed", "derived", "proxy", "synthetic", "assumed")
    assert package(replace(rule, basis=other_basis), *work) == tuple(batches.values())


def test_an_arrival_becomes_one_increment() -> None:
    arrival = PullRequest("p", "ada", WorkOrigin.AI, 5, abandonment_deadline=9)
    assert WorkIncrement.from_arrival(arrival) == WorkIncrement("p", "ada", WorkOrigin.AI, 5, 9)
    with pytest.raises(ValueError, match="fresh"):
        WorkIncrement.from_arrival(arrival.transition(LifecycleEvent.START_VERIFICATION, at=5))


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"batch_sizes": 2}, "batch_sizes"),
        ({"batch_sizes": ()}, "batch_sizes"),
        ({"batch_sizes": (0,)}, "batch_sizes"),
        ({"batch_sizes": (1.5,)}, "batch_sizes"),
        ({"max_batch_size": 0}, "max_batch_size"),
        ({"batch_age_seconds": 60}, "batch_age_seconds"),
        ({"batch_age_seconds": ()}, "batch_age_seconds"),
        ({"batch_age_seconds": (0.0,)}, "batch_age_seconds"),
        ({"batch_age_seconds": (True,)}, "batch_age_seconds"),
        ({"batch_age_seconds": (float("inf"),)}, "batch_age_seconds"),
        ({"max_batch_age_seconds": float("nan")}, "max_batch_age_seconds"),
        ({"max_batch_age_seconds": float("inf")}, "max_batch_age_seconds"),
        ({"max_batch_age_seconds": 0}, "max_batch_age_seconds"),
        ({"max_batch_age_seconds": True}, "max_batch_age_seconds"),
        ({"cadence_seconds": 0}, "cadence_seconds"),
        ({"cadence_seconds": 0.5}, "cadence_seconds"),
    ],
)
def test_invalid_rules_are_rejected(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=f"^{message} must"):
        replace(bounded(), **changes)


def test_invalid_increments_and_basis_are_rejected() -> None:
    with pytest.raises(ValueError, match="identifiers"):
        WorkIncrement("", "a", WorkOrigin.HUMAN, 0)
    for ready in (-1, float("nan")):
        with pytest.raises(ValueError, match="ready_at"):
            increment("a1", ready)
    for deadline in (5, float("inf")):
        with pytest.raises(ValueError, match="abandonment_deadline"):
            increment("a1", 5, deadline)
    with pytest.raises(ValueError, match="unique"):
        package(OneIncrementPerBatch(), increment("a1", 0), increment("a1", 5))
    # An increment that could never enter a batch would otherwise disappear.
    with pytest.raises(ValueError, match="before the horizon"):
        package(OneIncrementPerBatch(), increment("a1", 1000))
    for horizon in (0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="horizon must"):
            package(OneIncrementPerBatch(), until=horizon)
    with pytest.raises(ValueError, match="basis"):
        PackagingBasis("assumed", "assumed", "guessed", "assumed", "assumed")  # type: ignore[arg-type]


@st.composite
def workloads(draw: st.DrawFn) -> tuple[WorkIncrement, ...]:
    # A small time grid makes simultaneous events common.
    items = draw(
        st.lists(st.tuples(st.sampled_from("ab"), st.integers(0, 29), st.none() | st.integers(1, 20)), max_size=12)
    )
    return tuple(
        increment(f"{author}{index}", ready, None if patience is None else ready + patience)
        for index, (author, ready, patience) in enumerate(items)
    )


rules: st.SearchStrategy[PackagingRule] = st.just(OneIncrementPerBatch()) | st.builds(
    lambda sizes, largest, ages, cadence: BoundedPackaging(tuple(sizes), largest, tuple(ages), 15, cadence, ASSUMED),
    st.lists(st.integers(1, 4), min_size=1, max_size=3),
    st.integers(1, 4),
    st.lists(st.integers(1, 20), min_size=1, max_size=3),
    st.none() | st.integers(1, 20),
)


@pytest.mark.property
@settings(deadline=None)
@given(workloads(), rules)
def test_packaging_conserves_increments(work: tuple[WorkIncrement, ...], rule: PackagingRule) -> None:
    batches = package(rule, *work, until=30)
    packaged = [i for b in batches for i in b.increments + b.abandoned]
    assert sorted(packaged, key=lambda i: i.increment_id) == sorted(work, key=lambda i: i.increment_id)
    for batch in batches:
        assert {i.author_id for i in batch.increments + batch.abandoned} == {batch.author_id}
        assert len(batch.increments) <= batch.size_limit
        end = 30 if batch.closed_at is None else batch.closed_at
        assert end - batch.opened_at <= (batch.age_limit_seconds or 0)
        assert all(i.abandonment_deadline is not None and i.abandonment_deadline <= end for i in batch.abandoned)


@pytest.mark.property
@settings(deadline=None)
@given(workloads(), rules, st.integers(0, 29))
def test_packaging_does_not_look_ahead(work: tuple[WorkIncrement, ...], rule: PackagingRule, now: int) -> None:
    def known(increment: WorkIncrement) -> WorkIncrement:
        deadline = increment.abandonment_deadline
        return replace(increment, abandonment_deadline=None if deadline is None or deadline > now else deadline)

    def closed(batches: tuple[Batch, ...]) -> list[Batch]:
        return [
            replace(b, increments=tuple(map(known, b.increments)))
            for b in batches
            if b.closed_at is not None and b.closed_at <= now
        ]

    # Leaving out everything that happens after this moment changes nothing up to it.
    past = tuple(known(i) for i in work if i.ready_at <= now)
    assert closed(package(rule, *work, until=30)) == closed(package(rule, *past, until=30))
