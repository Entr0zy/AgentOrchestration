"""Tests for histogram min/max in MetricsCollector snapshots (#2559)."""

import time
import pytest
from src.common.metrics import MetricsCollector


class TestHistogramMinMax:
    """snapshot() must include min and max for every histogram metric."""

    def setup_method(self):
        self.mc = MetricsCollector()

    # ── min and max are present in snapshots ──────────────────────────────────

    def test_single_observation_min_equals_value(self):
        self.mc.observe("latency", 42.0)
        snap = self.mc.snapshot()
        assert snap["histograms"]["latency"]["min"] == 42.0

    def test_single_observation_max_equals_value(self):
        self.mc.observe("latency", 42.0)
        snap = self.mc.snapshot()
        assert snap["histograms"]["latency"]["max"] == 42.0

    def test_multiple_observations_min_correct(self):
        for v in [10.0, 3.0, 7.5, 0.5, 99.0]:
            self.mc.observe("rtt", v)
        assert self.mc.snapshot()["histograms"]["rtt"]["min"] == 0.5

    def test_multiple_observations_max_correct(self):
        for v in [10.0, 3.0, 7.5, 0.5, 99.0]:
            self.mc.observe("rtt", v)
        assert self.mc.snapshot()["histograms"]["rtt"]["max"] == 99.0

    def test_min_and_max_same_for_identical_observations(self):
        for _ in range(5):
            self.mc.observe("constant", 5.0)
        snap = self.mc.snapshot()["histograms"]["constant"]
        assert snap["min"] == 5.0
        assert snap["max"] == 5.0

    def test_negative_values_tracked_correctly(self):
        for v in [-3.0, -1.0, 0.0, 2.0]:
            self.mc.observe("delta", v)
        snap = self.mc.snapshot()["histograms"]["delta"]
        assert snap["min"] == -3.0
        assert snap["max"] == 2.0

    def test_float_precision_preserved(self):
        self.mc.observe("precise", 0.001)
        self.mc.observe("precise", 999.999)
        snap = self.mc.snapshot()["histograms"]["precise"]
        assert snap["min"] == pytest.approx(0.001)
        assert snap["max"] == pytest.approx(999.999)

    # ── existing count / sum / avg still correct ──────────────────────────────

    def test_count_still_correct(self):
        for v in [1.0, 2.0, 3.0]:
            self.mc.observe("m", v)
        assert self.mc.snapshot()["histograms"]["m"]["count"] == 3

    def test_sum_still_correct(self):
        for v in [1.0, 2.0, 3.0]:
            self.mc.observe("m", v)
        assert self.mc.snapshot()["histograms"]["m"]["sum"] == 6.0

    def test_avg_still_correct(self):
        for v in [1.0, 2.0, 3.0]:
            self.mc.observe("m", v)
        assert self.mc.snapshot()["histograms"]["m"]["avg"] == 2.0

    # ── timer-backed histogram observations include min/max ───────────────────

    def test_stop_timer_observation_has_min_max(self):
        self.mc.start_timer("request")
        time.sleep(0.005)
        self.mc.stop_timer("request")
        snap = self.mc.snapshot()["histograms"]["request"]
        assert snap["min"] is not None
        assert snap["max"] is not None
        assert snap["min"] > 0
        assert snap["max"] >= snap["min"]

    def test_multiple_timer_observations_min_max_consistent(self):
        for _ in range(3):
            self.mc.start_timer("op")
            time.sleep(0.001)
            self.mc.stop_timer("op")
        snap = self.mc.snapshot()["histograms"]["op"]
        assert snap["min"] <= snap["avg"] <= snap["max"]

    # ── independent metrics don't bleed into each other ───────────────────────

    def test_separate_metrics_have_independent_min_max(self):
        self.mc.observe("a", 1.0)
        self.mc.observe("b", 100.0)
        snap = self.mc.snapshot()["histograms"]
        assert snap["a"]["min"] == 1.0
        assert snap["a"]["max"] == 1.0
        assert snap["b"]["min"] == 100.0
        assert snap["b"]["max"] == 100.0

    # ── counters and gauges unaffected ────────────────────────────────────────

    def test_counters_unaffected(self):
        self.mc.increment("req", 5)
        snap = self.mc.snapshot()
        assert snap["counters"]["req"] == 5

    def test_gauges_unaffected(self):
        self.mc.gauge("cpu", 0.72)
        snap = self.mc.snapshot()
        assert snap["gauges"]["cpu"] == 0.72
