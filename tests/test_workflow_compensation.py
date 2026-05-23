"""Tests for workflow compensation and downstream blocking (#2591).

On step failure the WorkflowManager must:
  1. Run compensating actions for already-completed steps in reverse order.
  2. Mark all not-yet-started downstream steps as SKIPPED.
  3. Block re-execution of the workflow.
"""

import logging
import pytest
from unittest.mock import MagicMock, call

from src.orchestrator.workflow import (
    WorkflowManager,
    WorkflowStep,
    StepStatus,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_step(name="step", compensate=None, fail=False):
    handler = MagicMock(side_effect=RuntimeError("boom") if fail else None)
    comp = MagicMock() if compensate is True else compensate
    return WorkflowStep(name=name, handler=handler, compensate=comp), handler, comp


def simple_workflow(manager, n_steps=3, fail_at=None, with_compensate=False):
    """Create and return a workflow with n_steps steps.

    fail_at: 0-based index of step that raises; None means all succeed.
    with_compensate: if True all completed steps get a compensate mock.
    """
    wf = manager.create_workflow("test-wf")
    steps, handlers, comps = [], [], []
    for i in range(n_steps):
        fail = (fail_at is not None and i == fail_at)
        comp = True if with_compensate else None
        step, h, c = make_step(name=f"step-{i}", compensate=comp, fail=fail)
        wf.add_step(step)
        steps.append(step)
        handlers.append(h)
        comps.append(c)
    return wf, steps, handlers, comps


# ---------------------------------------------------------------------------
# Happy-path sanity
# ---------------------------------------------------------------------------


class TestWorkflowHappyPath:

    def test_all_steps_succeed(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("happy")
        h1, h2 = MagicMock(), MagicMock()
        wf.add_step(WorkflowStep("a", h1))
        wf.add_step(WorkflowStep("b", h2))
        assert mgr.execute_workflow(wf.id) is True
        h1.assert_called_once()
        h2.assert_called_once()

    def test_workflow_status_completed_on_success(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("ok")
        wf.add_step(WorkflowStep("a", MagicMock()))
        mgr.execute_workflow(wf.id)
        assert wf.status == StepStatus.COMPLETED

    def test_step_statuses_completed_on_success(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("ok")
        step = WorkflowStep("a", MagicMock())
        wf.add_step(step)
        mgr.execute_workflow(wf.id)
        assert step.status == StepStatus.COMPLETED


# ---------------------------------------------------------------------------
# Failure marking
# ---------------------------------------------------------------------------


class TestWorkflowFailure:

    def test_execute_returns_false_on_failure(self):
        mgr = WorkflowManager()
        wf, steps, _, _ = simple_workflow(mgr, n_steps=3, fail_at=1)
        assert mgr.execute_workflow(wf.id) is False

    def test_failed_step_status_is_failed(self):
        mgr = WorkflowManager()
        wf, steps, _, _ = simple_workflow(mgr, n_steps=3, fail_at=1)
        mgr.execute_workflow(wf.id)
        assert steps[1].status == StepStatus.FAILED

    def test_workflow_status_is_failed(self):
        mgr = WorkflowManager()
        wf, steps, _, _ = simple_workflow(mgr, n_steps=3, fail_at=0)
        mgr.execute_workflow(wf.id)
        assert wf.status == StepStatus.FAILED

    def test_failed_step_stores_error_message(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("err")
        step = WorkflowStep("boom-step", MagicMock(side_effect=ValueError("bad input")))
        wf.add_step(step)
        mgr.execute_workflow(wf.id)
        assert "bad input" in step.error


# ---------------------------------------------------------------------------
# Downstream blocking
# ---------------------------------------------------------------------------


class TestDownstreamBlocking:

    def test_downstream_steps_skipped_on_failure(self):
        mgr = WorkflowManager()
        wf, steps, _, _ = simple_workflow(mgr, n_steps=4, fail_at=1)
        mgr.execute_workflow(wf.id)
        assert steps[2].status == StepStatus.SKIPPED
        assert steps[3].status == StepStatus.SKIPPED

    def test_only_not_started_steps_are_skipped(self):
        """steps[0] completed, steps[1] failed — only steps[2+] skipped."""
        mgr = WorkflowManager()
        wf, steps, _, _ = simple_workflow(mgr, n_steps=4, fail_at=1)
        mgr.execute_workflow(wf.id)
        assert steps[0].status == StepStatus.COMPLETED
        assert steps[1].status == StepStatus.FAILED
        assert steps[2].status == StepStatus.SKIPPED
        assert steps[3].status == StepStatus.SKIPPED

    def test_downstream_handlers_not_called(self):
        mgr = WorkflowManager()
        wf, steps, handlers, _ = simple_workflow(mgr, n_steps=4, fail_at=1)
        mgr.execute_workflow(wf.id)
        handlers[2].assert_not_called()
        handlers[3].assert_not_called()

    def test_first_step_fails_all_rest_skipped(self):
        mgr = WorkflowManager()
        wf, steps, _, _ = simple_workflow(mgr, n_steps=5, fail_at=0)
        mgr.execute_workflow(wf.id)
        for step in steps[1:]:
            assert step.status == StepStatus.SKIPPED

    def test_last_step_fails_no_downstream(self):
        mgr = WorkflowManager()
        wf, steps, _, _ = simple_workflow(mgr, n_steps=3, fail_at=2)
        mgr.execute_workflow(wf.id)
        # No step after index 2 — just assert no crash
        assert steps[2].status == StepStatus.FAILED


# ---------------------------------------------------------------------------
# Compensation
# ---------------------------------------------------------------------------


class TestCompensation:

    def test_completed_steps_compensated_in_reverse(self):
        order = []
        mgr = WorkflowManager()
        wf = mgr.create_workflow("comp-wf")

        for i in range(3):
            idx = i  # capture

            def make_comp(n):
                def comp():
                    order.append(f"comp-{n}")
                return comp

            handler = MagicMock() if i < 2 else MagicMock(side_effect=RuntimeError("fail"))
            step = WorkflowStep(f"step-{i}", handler, compensate=make_comp(i))
            wf.add_step(step)

        mgr.execute_workflow(wf.id)
        # steps 0 and 1 completed; compensation runs in reverse: comp-1, comp-0
        assert order == ["comp-1", "comp-0"]

    def test_compensated_step_status_is_compensated(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("c-wf")

        comp_mock = MagicMock()
        step_a = WorkflowStep("a", MagicMock(), compensate=comp_mock)
        step_b = WorkflowStep("b", MagicMock(side_effect=RuntimeError("x")))
        wf.add_step(step_a)
        wf.add_step(step_b)

        mgr.execute_workflow(wf.id)
        assert step_a.status == StepStatus.COMPENSATED
        comp_mock.assert_called_once()

    def test_steps_without_compensate_are_not_called(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("no-comp")

        step_a = WorkflowStep("a", MagicMock())  # no compensate
        step_b = WorkflowStep("b", MagicMock(side_effect=RuntimeError("x")))
        wf.add_step(step_a)
        wf.add_step(step_b)

        # Should not raise; step_a still has COMPLETED status (no comp to run)
        mgr.execute_workflow(wf.id)
        assert step_a.status == StepStatus.COMPLETED

    def test_compensation_failure_does_not_stop_other_compensations(self):
        """A failing compensate must not prevent earlier steps from running."""
        called = []
        mgr = WorkflowManager()
        wf = mgr.create_workflow("bad-comp")

        def comp_a():
            called.append("a")

        def comp_b():
            raise RuntimeError("comp B exploded")

        step_a = WorkflowStep("a", MagicMock(), compensate=comp_a)
        step_b = WorkflowStep("b", MagicMock(), compensate=comp_b)
        step_c = WorkflowStep("c", MagicMock(side_effect=RuntimeError("step C fail")))
        wf.add_step(step_a)
        wf.add_step(step_b)
        wf.add_step(step_c)

        mgr.execute_workflow(wf.id)
        # comp_b failed, but comp_a must still have run
        assert "a" in called

    def test_failed_compensation_logged_as_warning(self, caplog):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("log-comp")

        step_a = WorkflowStep(
            "a",
            MagicMock(),
            compensate=MagicMock(side_effect=RuntimeError("comp-error")),
        )
        step_b = WorkflowStep("b", MagicMock(side_effect=RuntimeError("step-fail")))
        wf.add_step(step_a)
        wf.add_step(step_b)

        with caplog.at_level(logging.WARNING, logger="src.orchestrator.workflow"):
            mgr.execute_workflow(wf.id)

        assert any("comp-error" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# Re-execution guard
# ---------------------------------------------------------------------------


class TestReExecutionGuard:

    def test_completed_workflow_cannot_be_re_executed(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("done-wf")
        wf.add_step(WorkflowStep("a", MagicMock()))
        assert mgr.execute_workflow(wf.id) is True
        # Second call must return False immediately
        assert mgr.execute_workflow(wf.id) is False

    def test_failed_workflow_cannot_be_re_executed(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("fail-wf")
        wf.add_step(WorkflowStep("a", MagicMock(side_effect=RuntimeError("x"))))
        assert mgr.execute_workflow(wf.id) is False
        assert mgr.execute_workflow(wf.id) is False

    def test_re_execution_does_not_run_handlers_again(self):
        mgr = WorkflowManager()
        wf = mgr.create_workflow("re-exec")
        handler = MagicMock()
        wf.add_step(WorkflowStep("a", handler))
        mgr.execute_workflow(wf.id)  # first run
        mgr.execute_workflow(wf.id)  # must be blocked
        handler.assert_called_once()

    def test_nonexistent_workflow_returns_false(self):
        mgr = WorkflowManager()
        assert mgr.execute_workflow("does-not-exist") is False
