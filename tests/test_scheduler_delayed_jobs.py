"""Regression tests for keeping delayed jobs out of ready scans (#2583)."""

import asyncio
import time
import pytest
from src.orchestrator.scheduler import TaskScheduler


class TestDelayedJobsNotInReadyScans:
    """Delayed jobs must stay in the scheduled registry until their delay elapses."""

    def setup_method(self):
        self.scheduler = TaskScheduler()

    # ── Core invariant: delayed tasks don't leak into ready queue early ────────

    def test_delayed_task_not_immediately_dequeued(self):
        """A task scheduled with a large delay must not appear in dequeue."""
        self.scheduler.schedule({"type": "delayed"}, delay=3600.0)
        task = asyncio.run(self.scheduler.dequeue())
        assert task is None, "Delayed task must not be in the ready queue"

    def test_delayed_task_stays_out_with_ready_tasks_present(self):
        """Delayed tasks must not be mixed in with ready tasks before their time."""
        self.scheduler.enqueue({"type": "ready"})
        self.scheduler.schedule({"type": "future"}, delay=3600.0)

        task = asyncio.run(self.scheduler.dequeue())
        assert task is not None
        assert task["type"] == "ready", "Only the ready task should be dequeued"

        # Second dequeue: delayed task still not due
        task2 = asyncio.run(self.scheduler.dequeue())
        assert task2 is None, "Delayed task must not appear yet"

    def test_multiple_delayed_tasks_all_excluded(self):
        """Multiple delayed tasks must all stay out of ready scans."""
        for i in range(5):
            self.scheduler.schedule({"type": f"future-{i}"}, delay=3600.0)
        task = asyncio.run(self.scheduler.dequeue())
        assert task is None

    def test_delayed_task_has_no_effect_on_ready_queue_length(self):
        """Scheduling delayed tasks must not inflate the ready queue."""
        for _ in range(3):
            self.scheduler.enqueue({"type": "ready"})
        for _ in range(5):
            self.scheduler.schedule({"type": "future"}, delay=3600.0)

        dequeued = []
        for _ in range(10):  # try to drain everything
            t = asyncio.run(self.scheduler.dequeue())
            if t:
                dequeued.append(t)

        assert len(dequeued) == 3, "Only 3 ready tasks should have been dequeued"
        assert all(t["type"] == "ready" for t in dequeued)

    # ── Promotion: delayed tasks do appear once their time has passed ──────────

    def test_expired_delayed_task_is_promoted_to_ready(self):
        """A task scheduled with delay=0 must appear in the next dequeue."""
        self.scheduler.schedule({"type": "due-now"}, delay=0.0)
        # Small sleep to ensure ready_at < time.time()
        time.sleep(0.01)
        task = asyncio.run(self.scheduler.dequeue())
        assert task is not None
        assert task["type"] == "due-now"

    def test_expired_task_promoted_with_correct_queue(self):
        """Promoted task lands on the correct named queue."""
        self.scheduler.schedule({"type": "premium"}, delay=0.0, queue="priority", priority=10)
        time.sleep(0.01)
        # Should not appear on default queue
        default_task = asyncio.run(self.scheduler.dequeue(queue="default"))
        assert default_task is None
        # Must appear on priority queue
        priority_task = asyncio.run(self.scheduler.dequeue(queue="priority"))
        assert priority_task is not None
        assert priority_task["type"] == "premium"

    def test_not_yet_due_task_stays_scheduled(self):
        """A task with a long delay must remain in the scheduled registry."""
        task_id = self.scheduler.schedule({"type": "far-future"}, delay=9999.0)
        assert task_id in self.scheduler._scheduled

    def test_expired_task_removed_from_scheduled_registry(self):
        """After promotion, a task must be removed from _scheduled."""
        task_id = self.scheduler.schedule({"type": "now"}, delay=0.0)
        time.sleep(0.01)
        asyncio.run(self.scheduler.dequeue())
        assert task_id not in self.scheduler._scheduled

    # ── schedule() idempotency of task IDs ────────────────────────────────────

    def test_schedule_returns_unique_task_ids(self):
        ids = {
            self.scheduler.schedule({"type": "t"}, delay=3600.0)
            for _ in range(20)
        }
        assert len(ids) == 20, "Each scheduled task must have a unique ID"

    # ── Existing enqueue/dequeue/complete/fail behaviour preserved ─────────────

    def test_existing_enqueue_dequeue_still_works(self):
        self.scheduler.enqueue({"type": "test", "payload": {}})
        task = asyncio.run(self.scheduler.dequeue())
        assert task is not None
        assert task["type"] == "test"

    def test_priority_ordering_preserved(self):
        self.scheduler.enqueue({"type": "low"}, priority=1)
        self.scheduler.enqueue({"type": "high"}, priority=10)
        task = asyncio.run(self.scheduler.dequeue())
        assert task["type"] == "high"

    def test_complete_task(self):
        self.scheduler.enqueue({"type": "work"})
        task = asyncio.run(self.scheduler.dequeue())
        assert self.scheduler.complete(task["id"])

    def test_fail_task_with_retry(self):
        self.scheduler.enqueue({"type": "retry-me"})
        task = asyncio.run(self.scheduler.dequeue())
        assert self.scheduler.fail(task["id"])
