"""Tests for migrate-before-rollout release ordering (issue #2823)."""

import unittest

from src.orchestrator.deploy import (
    Migration,
    MigrationCompatibility,
    ReleaseOrchestrator,
    ReleaseState,
    is_backward_compatible,
    incompatible_migrations,
)


# ---------------------------------------------------------------------------
# Helpers — recorders for ordering assertions
# ---------------------------------------------------------------------------

class CallLog:
    def __init__(self):
        self.events = []

    def migration(self, mid):
        def _apply():
            self.events.append(f"migrate:{mid}")
        return _apply

    def failing_migration(self, mid, exc=RuntimeError("boom")):
        def _apply():
            self.events.append(f"migrate-attempt:{mid}")
            raise exc
        return _apply

    def rollout(self):
        self.events.append("rollout")

    def failing_rollout(self):
        self.events.append("rollout-attempt")
        raise RuntimeError("pods failed")


# ---------------------------------------------------------------------------
# Compatibility release checks
# ---------------------------------------------------------------------------

class TestCompatibilityChecks(unittest.TestCase):
    def test_all_backward_compatible(self):
        migs = [
            Migration("m1", lambda: None, MigrationCompatibility.BACKWARD_COMPATIBLE),
            Migration("m2", lambda: None, MigrationCompatibility.BACKWARD_COMPATIBLE),
        ]
        self.assertTrue(is_backward_compatible(migs))
        self.assertEqual(incompatible_migrations(migs), [])

    def test_forward_only_makes_set_incompatible(self):
        migs = [
            Migration("m1", lambda: None, MigrationCompatibility.BACKWARD_COMPATIBLE),
            Migration("m2", lambda: None, MigrationCompatibility.FORWARD_ONLY),
        ]
        self.assertFalse(is_backward_compatible(migs))
        self.assertEqual(incompatible_migrations(migs), ["m2"])

    def test_unknown_makes_set_incompatible(self):
        migs = [Migration("m1", lambda: None, MigrationCompatibility.UNKNOWN)]
        self.assertFalse(is_backward_compatible(migs))
        self.assertEqual(incompatible_migrations(migs), ["m1"])

    def test_empty_set_is_trivially_compatible(self):
        self.assertTrue(is_backward_compatible([]))


# ---------------------------------------------------------------------------
# Migrations run BEFORE rollout
# ---------------------------------------------------------------------------

class TestMigrationOrdering(unittest.TestCase):
    def test_migrations_run_before_rollout(self):
        log = CallLog()
        migs = [
            Migration("m1", log.migration("m1"), MigrationCompatibility.BACKWARD_COMPATIBLE),
            Migration("m2", log.migration("m2"), MigrationCompatibility.BACKWARD_COMPATIBLE),
        ]
        orch = ReleaseOrchestrator()
        result = orch.release(migs, log.rollout)

        self.assertTrue(result.succeeded)
        self.assertEqual(log.events, ["migrate:m1", "migrate:m2", "rollout"])
        self.assertEqual(result.applied, ["m1", "m2"])
        self.assertTrue(result.rolled_out)
        self.assertEqual(orch.state, ReleaseState.COMPLETED)

    def test_rollout_not_called_until_all_migrations_done(self):
        log = CallLog()
        migs = [Migration("only", log.migration("only"),
                          MigrationCompatibility.BACKWARD_COMPATIBLE)]
        orch = ReleaseOrchestrator()
        orch.release(migs, log.rollout)
        # rollout must appear strictly after the migration
        self.assertLess(log.events.index("migrate:only"), log.events.index("rollout"))


# ---------------------------------------------------------------------------
# Migration failure stops rollout / keeps prior version
# ---------------------------------------------------------------------------

class TestMigrationFailureStopsRollout(unittest.TestCase):
    def test_failed_migration_blocks_rollout(self):
        log = CallLog()
        migs = [
            Migration("m1", log.migration("m1"), MigrationCompatibility.BACKWARD_COMPATIBLE),
            Migration("m2", log.failing_migration("m2"), MigrationCompatibility.BACKWARD_COMPATIBLE),
            Migration("m3", log.migration("m3"), MigrationCompatibility.BACKWARD_COMPATIBLE),
        ]
        orch = ReleaseOrchestrator()
        result = orch.release(migs, log.rollout)

        self.assertFalse(result.succeeded)
        self.assertEqual(result.state, ReleaseState.MIGRATION_FAILED)
        self.assertFalse(result.rolled_out)
        # rollout must NOT have run; m3 must NOT have run after m2 failed
        self.assertNotIn("rollout", log.events)
        self.assertNotIn("migrate:m3", log.events)
        self.assertEqual(result.applied, ["m1"])

    def test_failed_migration_detail_reports_migration_id(self):
        log = CallLog()
        migs = [Migration("bad", log.failing_migration("bad"),
                          MigrationCompatibility.BACKWARD_COMPATIBLE)]
        orch = ReleaseOrchestrator()
        result = orch.release(migs, log.rollout)
        self.assertIn("bad", result.detail)
        self.assertNotIn("rollout", log.events)


# ---------------------------------------------------------------------------
# Backward-compat gate blocks before applying anything
# ---------------------------------------------------------------------------

class TestBackwardCompatGate(unittest.TestCase):
    def test_incompatible_blocks_release_without_applying(self):
        log = CallLog()
        migs = [
            Migration("m1", log.migration("m1"), MigrationCompatibility.BACKWARD_COMPATIBLE),
            Migration("m2", log.migration("m2"), MigrationCompatibility.FORWARD_ONLY),
        ]
        orch = ReleaseOrchestrator()
        result = orch.release(migs, log.rollout, require_backward_compatible=True)

        self.assertFalse(result.succeeded)
        self.assertEqual(result.state, ReleaseState.MIGRATION_FAILED)
        # Nothing applied, nothing rolled out
        self.assertEqual(log.events, [])
        self.assertEqual(result.applied, [])
        self.assertIn("m2", result.detail)

    def test_compatible_set_passes_gate(self):
        log = CallLog()
        migs = [Migration("m1", log.migration("m1"),
                          MigrationCompatibility.BACKWARD_COMPATIBLE)]
        orch = ReleaseOrchestrator()
        result = orch.release(migs, log.rollout, require_backward_compatible=True)
        self.assertTrue(result.succeeded)
        self.assertIn("rollout", log.events)


# ---------------------------------------------------------------------------
# Rollout failure after successful migrations
# ---------------------------------------------------------------------------

class TestRolloutFailure(unittest.TestCase):
    def test_rollout_failure_reported_migrations_kept(self):
        log = CallLog()
        migs = [Migration("m1", log.migration("m1"),
                          MigrationCompatibility.BACKWARD_COMPATIBLE)]
        orch = ReleaseOrchestrator()
        result = orch.release(migs, log.failing_rollout)

        self.assertEqual(result.state, ReleaseState.ROLLOUT_FAILED)
        self.assertFalse(result.rolled_out)
        # Migration still applied (forward migration already ran)
        self.assertEqual(result.applied, ["m1"])
        self.assertIn("migrate:m1", log.events)
        self.assertIn("rollout-attempt", log.events)


# ---------------------------------------------------------------------------
# Result serialization
# ---------------------------------------------------------------------------

class TestResultSerialization(unittest.TestCase):
    def test_to_dict(self):
        log = CallLog()
        migs = [Migration("m1", log.migration("m1"),
                          MigrationCompatibility.BACKWARD_COMPATIBLE)]
        orch = ReleaseOrchestrator()
        d = orch.release(migs, log.rollout).to_dict()
        self.assertEqual(d["state"], "completed")
        self.assertEqual(d["applied"], ["m1"])
        self.assertTrue(d["rolled_out"])

    def test_empty_migrations_still_rolls_out(self):
        log = CallLog()
        orch = ReleaseOrchestrator()
        result = orch.release([], log.rollout)
        self.assertTrue(result.succeeded)
        self.assertEqual(log.events, ["rollout"])


if __name__ == "__main__":
    unittest.main()
