"""Tests for MetricsCollector.reset() (#2840).

reset() must clear all counters, gauges, histograms, and in-flight timers
under the lock so that values from one run cannot pollute a subsequent run.
"""

import time
import threading
import pytest
from src.common.metrics import MetricsCollector


class TestMetricsReset:

    def setup_method(self):
        self.mc = MetricsCollector()

    # ── counters cleared ──────────────────────────────────────────────────

    def test_reset_clears_counters(self):
        self.mc.increment("req", 5)
        self.mc.reset()
        assert self.mc.snapshot()["counters"] == {}

    def test_counters_can_be_incremented_after_reset(self):
        self.mc.increment("req", 5)
        self.mc.reset()
        self.mc.increment("req", 1)
        assert self.mc.snapshot()["counters"]["req"] == 1

    # ── gauges cleared ────────────────────────────────────────────────────

    def test_reset_clears_gauges(self):
        self.mc.gauge("cpu", 0.9)
        self.mc.reset()
        assert self.mc.snapshot()["gauges"] == {}

    def test_gauges_can_be_set_after_reset(self):
        self.mc.gauge("cpu", 0.9)
        self.mc.reset()
        self.mc.gauge("cpu", 0.1)
        assert self.mc.snapshot()["gauges"]["cpu"] == pytest.approx(0.1)

    # ── histograms cleared ────────────────────────────────────────────────

    def test_reset_clears_histograms(self):
        self.mc.observe("latency", 42.0)
        self.mc.reset()
        assert self.mc.snapshot()["histograms"] == {}

    def test_histograms_can_be_observed_after_reset(self):
        self.mc.observe("latency", 42.0)
        self.mc.reset()
        self.mc.observe("latency", 1.0)
        snap = self.mc.snapshot()["histograms"]["latency"]
        assert snap["count"] == 1
        assert snap["sum"] == pytest.approx(1.0)

    # ── in-flight timers cleared ──────────────────────────────────────────

    def test_reset_clears_in_flight_timers(self):
        self.mc.start_timer("op")
        self.mc.reset()
        # stop_timer after reset must return 0.0 (timer was cleared)
        result = self.mc.stop_timer("op")
        assert result == 0.0

    def test_new_timer_works_after_reset(self):
        self.mc.start_timer("op")
        self.mc.reset()
        self.mc.start_timer("op")
        time.sleep(0.002)
        duration = self.mc.stop_timer("op")
        assert duration > 0

    # ── snapshot is empty after reset ─────────────────────────────────────

    def test_snapshot_empty_after_reset(self):
        self.mc.increment("a", 1)
        self.mc.gauge("b", 2.0)
        self.mc.observe("c", 3.0)
        self.mc.reset()
        snap = self.mc.snapshot()
        assert snap["counters"] == {}
        assert snap["gauges"] == {}
        assert snap["histograms"] == {}

    # ── multiple resets are idempotent ────────────────────────────────────

    def test_multiple_resets_are_idempotent(self):
        self.mc.increment("x", 99)
        self.mc.reset()
        self.mc.reset()  # second reset on empty collector
        assert self.mc.snapshot()["counters"] == {}

    # ── reset does not affect a fresh collector ───────────────────────────

    def test_reset_on_fresh_collector_is_safe(self):
        mc = MetricsCollector()
        mc.reset()  # must not raise
        assert mc.snapshot() == {"counters": {}, "gauges": {}, "histograms": {}}

    # ── thread safety ─────────────────────────────────────────────────────

    def test_reset_is_thread_safe(self):
        """Concurrent increments and a reset must not cause data corruption."""
        mc = MetricsCollector()
        errors = []

        def increment_loop():
            try:
                for _ in range(50):
                    mc.increment("t", 1)
            except Exception as exc:
                errors.append(exc)

        def reset_loop():
            try:
                for _ in range(10):
                    mc.reset()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=increment_loop) for _ in range(4)]
        threads.append(threading.Thread(target=reset_loop))
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == [], f"Thread errors: {errors}"

    # ── existing metrics unaffected by reset on *another* collector ───────

    def test_reset_is_scoped_to_instance(self):
        mc1 = MetricsCollector()
        mc2 = MetricsCollector()
        mc1.increment("shared", 7)
        mc2.increment("shared", 3)
        mc1.reset()
        assert mc2.snapshot()["counters"]["shared"] == 3
