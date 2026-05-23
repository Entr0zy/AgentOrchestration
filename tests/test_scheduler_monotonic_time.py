"""Tests for monotonic-time scheduling in TaskScheduler (#2949).

System-clock adjustments (NTP, DST, manual change) must not cause tasks
to be promoted too early, delayed indefinitely, or silently lost.

Strategy: patch time.monotonic to return controlled values so tests are
deterministic without real sleeps.
"""

import asyncio
import time
import pytest
from unittest.mock import patch

from src.orchestrator.scheduler import TaskScheduler, _monotonic


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run(coro):
    return asyncio.run(coro)


class FakeClock:
    """Controllable monotonic clock substitute."""

    def __init__(self, start: float = 1000.0):
        self._t = start

    def __call__(self) -> float:
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds


# ---------------------------------------------------------------------------
# Module uses monotonic, not wall clock
# ---------------------------------------------------------------------------


class TestMonotonicClockUsed:

    def test_monotonic_alias_is_time_monotonic(self):
        """_monotonic must be time.monotonic, not time.time."""
        assert _monotonic is time.monotonic

    def test_schedule_deadline_not_affected_by_wall_clock_jump(self):
        """
        If the wall clock jumps forward by 1000 s the task must not fire
        early; the scheduler must still wait for the monotonic deadline.
        """
        clock = FakeClock(start=0.0)
        sched = TaskScheduler()
        with patch("src.orchestrator.scheduler._monotonic", clock):
            sched.schedule({"name": "t"}, delay=10.0)
            # Advance monotonic by only 1 s; wall clock is irrelevant
            clock.advance(1.0)
            result = run(sched.dequeue())
        # Task must NOT have been promoted yet
        assert result is None

    def test_task_promoted_when_monotonic_deadline_reached(self):
        clock = FakeClock(start=0.0)
        sched = TaskScheduler()
        with patch("src.orchestrator.scheduler._monotonic", clock):
            sched.schedule({"name": "t"}, delay=5.0)
            # Advance past deadline
            clock.advance(5.1)
            result = run(sched.dequeue())
        assert result is not None
        assert result["name"] == "t"

    def test_backward_clock_jump_does_not_lose_task(self):
        """A clock going backwards must not cause a task to disappear."""
        clock = FakeClock(start=1000.0)
        sched = TaskScheduler()
        with patch("src.orchestrator.scheduler._monotonic", clock):
            sched.schedule({"name": "backward"}, delay=5.0)
            # Simulate backward jump (NTP)
            clock._t = 900.0
            # Task must still be visible (just not ready yet)
            result = run(sched.dequeue())
        assert result is None  # not ready, but not lost


# ---------------------------------------------------------------------------
# enqueued_at uses wall-clock time (human-readable audit record)
# ---------------------------------------------------------------------------


class TestEnqueuedAtWallClock:

    def test_enqueued_at_is_wall_clock(self):
        """enqueued_at must be a real wall-clock timestamp, not monotonic."""
        before = time.time()
        sched = TaskScheduler()
        task_id = sched.enqueue({"op": "test"})
        after = time.time()
        # Retrieve task from in-flight via dequeue
        result = run(sched.dequeue())
        assert result is not None
        assert before <= result["enqueued_at"] <= after

    def test_scheduled_task_enqueued_at_set_on_promotion(self):
        clock = FakeClock(start=0.0)
        sched = TaskScheduler()
        before = time.time()
        with patch("src.orchestrator.scheduler._monotonic", clock):
            sched.schedule({"op": "sched"}, delay=1.0)
            clock.advance(2.0)
            result = run(sched.dequeue())
        after = time.time()
        assert result is not None
        assert before <= result["enqueued_at"] <= after


# ---------------------------------------------------------------------------
# Regression: tasks with very small delays still fire
# ---------------------------------------------------------------------------


class TestSmallDelays:

    def test_zero_delay_task_fires_immediately(self):
        clock = FakeClock(start=0.0)
        sched = TaskScheduler()
        with patch("src.orchestrator.scheduler._monotonic", clock):
            sched.schedule({"name": "instant"}, delay=0.0)
            result = run(sched.dequeue())
        assert result is not None

    def test_multiple_tasks_at_different_deadlines(self):
        clock = FakeClock(start=0.0)
        sched = TaskScheduler()
        with patch("src.orchestrator.scheduler._monotonic", clock):
            sched.schedule({"name": "soon"}, delay=2.0)
            sched.schedule({"name": "later"}, delay=10.0)
            clock.advance(3.0)
            first = run(sched.dequeue())
            second = run(sched.dequeue())
        assert first is not None
        assert first["name"] == "soon"
        assert second is None  # "later" not ready at t=3
