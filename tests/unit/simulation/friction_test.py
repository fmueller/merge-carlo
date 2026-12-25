"""Response curves between, on and beyond their points, and the friction that is rejected."""

from collections.abc import Callable
from datetime import UTC, datetime
from fractions import Fraction
from typing import Any

import pytest

from merge_carlo.simulation.friction import (
    Conflicts,
    ConflictsBasis,
    CurveFit,
    CurvePoint,
    FlakyVerification,
    Friction,
    ResponseCurve,
    RetriesBasis,
)

pytestmark = pytest.mark.unit


def curve(*points: tuple[float, float], fit: CurveFit | None = None) -> ResponseCurve:
    return ResponseCurve("batch_size", tuple(CurvePoint(*point) for point in points), fit)


def fit(**changes: Any) -> CurveFit:
    supplied: dict[str, Any] = {
        "evidence": "study",
        "training_cutoff": datetime(2026, 1, 1, tzinfo=UTC),
        "holdout_end": datetime(2026, 2, 1, tzinfo=UTC),
        "holdout_status": "pass",
    }
    return CurveFit(**(supplied | changes))


@pytest.mark.parametrize(
    "at,value,extrapolated",
    [
        pytest.param(1, 10, True, id="below"),
        pytest.param(2, 10, False, id="on the first point"),
        pytest.param(3, 20, False, id="on the way up"),
        pytest.param(4, 30, False, id="on a point between"),
        pytest.param(6, 24, False, id="on the way down"),
        pytest.param(14, 0, False, id="on the last point"),
        pytest.param(Fraction(14) + Fraction(1, 10**9), 0, True, id="just above"),
    ],
)
def test_a_curve_is_straight_between_points_and_flat_beyond_them(at: Any, value: float, extrapolated: bool) -> None:
    assert curve((2, 10), (4, 30), (14, 0)).read(Fraction(at)) == (value, extrapolated)


@pytest.mark.parametrize("basis", ["observed", "derived", "proxy"])
def test_a_curve_from_history_needs_evidence_and_a_holdout(basis: Any) -> None:
    sources = RetriesBasis(basis, "assumed")
    with pytest.raises(ValueError, match="^flake_probability is a curve .* unsupported unless fit supplies"):
        FlakyVerification(curve((0, 0), (1, 1)), 1, sources)
    with pytest.raises(ValueError, match="^delay_seconds is a curve .* unsupported unless fit supplies"):
        Conflicts(0.1, curve((0, 0), (1, 1)), ConflictsBasis("assumed", basis))
    FlakyVerification(curve((0, 0), (1, 1), fit=fit()), 1, sources)
    # A fixed value is no curve, so it needs no fit.
    FlakyVerification(0.1, 1, sources)


def test_every_curve_is_found_under_the_name_of_its_parameter() -> None:
    flake, conflict, delay = (curve((0, 0), (at, 1)) for at in (1, 2, 3))
    friction = Friction(
        FlakyVerification(flake, 1, RetriesBasis("assumed", "assumed")),
        Conflicts(conflict, delay, ConflictsBasis("assumed", "assumed")),
    )
    assert friction.curves() == {
        "flake_probability": flake,
        "conflict_probability": conflict,
        "conflict_delay_seconds": delay,
    }


@pytest.mark.parametrize(
    "build,error",
    [
        (lambda: curve((1, 0)), "at least two points"),
        (lambda: curve((1, 0), (1, 1)), "increasing order"),
        (lambda: curve((0, 0), (float("inf"), 1)), "finite and nonnegative"),
        (lambda: curve((0, -1), (1, 1)), "finite and nonnegative"),
        (lambda: ResponseCurve("age", ()), "input must be one of"),  # type: ignore[arg-type]
        (lambda: fit(evidence=" "), "evidence of a fitted curve"),
        (lambda: fit(training_cutoff=datetime(2026, 1, 1)), "UTC offset"),
        (lambda: fit(holdout_end=datetime(2026, 1, 1, tzinfo=UTC)), "must end after training_cutoff"),
        (lambda: fit(holdout_status="fail"), "did not pass its temporal holdout"),
        (
            lambda: FlakyVerification(curve((0, 0), (1, 1), fit=fit()), 1, RetriesBasis("assumed", "assumed")),
            "basis must be observed, derived or proxy",
        ),
        (lambda: FlakyVerification(curve((0, 0), (1, 1.1)), 1, RetriesBasis("assumed", "assumed")), "zero and one"),
        (lambda: FlakyVerification(0.1, 0, RetriesBasis("assumed", "assumed")), "max_attempts"),
        (lambda: Conflicts(1.1, None, ConflictsBasis("assumed", "assumed")), "^probability must be"),
        (lambda: Conflicts(0.1, (), ConflictsBasis("assumed", "assumed")), "delay_seconds must be"),
        (lambda: Conflicts(0.1, (float("inf"),), ConflictsBasis("assumed", "assumed")), "delay_seconds must be"),
        (lambda: Conflicts(0.1, (-1,), ConflictsBasis("assumed", "assumed")), "delay_seconds must be"),
        (lambda: Friction(), "needs retries, conflicts or both"),
    ],
)
def test_friction_that_cannot_be_used_is_rejected(build: Callable[[], object], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        build()
