"""Shared pytest fixtures."""

import sys

import pytest

# Coverage's tracer, measuring branches, runs this package's code about 4-5x
# slower (measured on Python 3.12, coverage 7.18). Wall-clock budgets in the
# "linear time" tests get this much more room while coverage is measuring,
# so `python -m pytest --cov` (CI's 3.12 leg, #79) still catches a quadratic
# regression without failing on tracing overhead. Without coverage the
# budgets are exactly as written.
COVERAGE_SLOWDOWN = 6


def _measuring_coverage():
    coverage = sys.modules.get("coverage")
    return coverage is not None and coverage.Coverage.current() is not None


@pytest.fixture
def time_budget():
    """Return budget(seconds): `seconds`, scaled up while coverage measures."""
    scale = COVERAGE_SLOWDOWN if _measuring_coverage() else 1
    return lambda seconds: seconds * scale
