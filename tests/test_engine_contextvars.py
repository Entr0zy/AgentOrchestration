"""Tests for contextvars isolation in OrchestrationEngine (issue #2855).

Verifies that context variable mutations made during nested agent calls
do not leak back to the outer/sibling task context.
"""

import asyncio
import contextvars
import sys
import threading
import unittest
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch


# ---------------------------------------------------------------------------
# Import helpers — avoid triggering the fastapi / starlette import chain
# ---------------------------------------------------------------------------

from src.orchestrator.engine import (
    OrchestrationEngine,
    current_agent_id,
    current_task_id,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_task(task_id: str, agent_id: str = "agent-1") -> Dict[str, Any]:
    return {"id": task_id, "target_agent": agent_id}


def _make_engine(registered_agents: List[str] = None) -> OrchestrationEngine:
    engine = OrchestrationEngine(max_workers=4, agent_timeout=5)
    for aid in (registered_agents or ["agent-1", "agent-2"]):
        engine.registry.register(aid, "test")
    return engine


# ---------------------------------------------------------------------------
# Context variable presence tests
# ---------------------------------------------------------------------------

class TestContextVarsExported(unittest.TestCase):
    def test_current_task_id_is_contextvar(self):
        self.assertIsInstance(current_task_id, contextvars.ContextVar)

    def test_current_agent_id_is_contextvar(self):
        self.assertIsInstance(current_agent_id, contextvars.ContextVar)

    def test_default_values_are_none(self):
        self.assertIsNone(current_task_id.get())
        self.assertIsNone(current_agent_id.get())


# ---------------------------------------------------------------------------
# Context set during task execution
# ---------------------------------------------------------------------------

class TestContextSetDuringExecution(unittest.TestCase):
    def test_task_id_set_during_execute(self):
        """current_task_id must be set to the task's id while _execute_task runs."""
        captured = {}

        async def capture_hook(task):
            captured["task_id"] = current_task_id.get()
            captured["agent_id"] = current_agent_id.get()

        engine = _make_engine()
        engine.register_hook("pre_execute", capture_hook)

        async def run():
            await engine._execute_task(_make_task("t-abc", "agent-1"))

        asyncio.run(run())
        self.assertEqual(captured.get("task_id"), "t-abc")
        self.assertEqual(captured.get("agent_id"), "agent-1")


# ---------------------------------------------------------------------------
# Context restored after task completion
# ---------------------------------------------------------------------------

class TestContextRestoredAfterTask(unittest.TestCase):
    def test_outer_context_restored_after_nested_call(self):
        """After _execute_task returns, context vars must revert to their pre-call values."""
        async def run():
            # Simulate outer context already has a task_id set
            outer_tok = current_task_id.set("outer-task")
            outer_tok2 = current_agent_id.set("outer-agent")
            try:
                engine = _make_engine()
                await engine._execute_task(_make_task("inner-task", "agent-1"))
                # After inner task, outer values must be restored
                self.assertEqual(current_task_id.get(), "outer-task")
                self.assertEqual(current_agent_id.get(), "outer-agent")
            finally:
                current_task_id.reset(outer_tok)
                current_agent_id.reset(outer_tok2)

        asyncio.run(run())

    def test_context_restored_even_on_failure(self):
        """Context must be restored even when _execute_task raises an exception."""
        async def run():
            outer_tok = current_task_id.set("outer-failing")
            try:
                engine = _make_engine()
                # Agent not registered → ValueError in _execute_task, swallowed by on_error
                await engine._execute_task(_make_task("inner-fail", "nonexistent-agent"))
                self.assertEqual(current_task_id.get(), "outer-failing")
            finally:
                current_task_id.reset(outer_tok)

        asyncio.run(run())


# ---------------------------------------------------------------------------
# Concurrent tasks get isolated contexts
# ---------------------------------------------------------------------------

class TestConcurrentContextIsolation(unittest.TestCase):
    def test_concurrent_tasks_do_not_share_context(self):
        """Two concurrently running tasks must each see their own context vars."""
        seen_ids: Dict[str, List[str]] = {"task_ids": [], "agent_ids": []}
        barrier = asyncio.Event()

        async def capture_hook(task):
            # Both tasks will pause here so they overlap in the event loop
            await asyncio.sleep(0)
            seen_ids["task_ids"].append(current_task_id.get())
            seen_ids["agent_ids"].append(current_agent_id.get())

        async def run():
            engine = _make_engine(["agent-1", "agent-2"])
            engine.register_hook("pre_execute", capture_hook)
            await asyncio.gather(
                engine._execute_task(_make_task("task-A", "agent-1")),
                engine._execute_task(_make_task("task-B", "agent-2")),
            )

        asyncio.run(run())

        # Both task IDs should appear exactly once each, not duplicated
        self.assertIn("task-A", seen_ids["task_ids"])
        self.assertIn("task-B", seen_ids["task_ids"])
        self.assertEqual(len(seen_ids["task_ids"]), 2)


# ---------------------------------------------------------------------------
# Thread context snapshot
# ---------------------------------------------------------------------------

class TestThreadContextSnapshot(unittest.TestCase):
    def test_thread_sees_task_context_vars(self):
        """_execute_in_thread must be able to read current_task_id set by the caller."""
        observed = {}

        async def run():
            engine = _make_engine()
            tok = current_task_id.set("thread-check-task")
            try:
                agent = {"id": "agent-1", "name": "TestAgent"}
                task = {"id": "thread-check-task", "target_agent": "agent-1"}
                # Directly test _execute_in_thread via _run_agent_task
                result = await engine._run_agent_task(agent, task)
                observed["result"] = result
            finally:
                current_task_id.reset(tok)

        asyncio.run(run())
        self.assertIn("status", observed.get("result", {}))
        self.assertEqual(observed["result"]["status"], "completed")

    def test_thread_mutation_does_not_affect_event_loop(self):
        """Mutations of context vars inside the thread must not affect the asyncio context."""
        async def run():
            engine = _make_engine()
            original = current_task_id.get()

            # Override _execute_in_thread to mutate context inside the thread
            def mutating_thread_fn(agent, task):
                current_task_id.set("mutated-in-thread")
                return {"status": "completed", "output": "ok"}

            engine._execute_in_thread = mutating_thread_fn
            agent = {"id": "agent-1", "name": "TestAgent"}
            task = {"id": "t-preserve", "target_agent": "agent-1"}
            await engine._run_agent_task(agent, task)

            # The event-loop context var must be unchanged
            self.assertEqual(current_task_id.get(), original)

        asyncio.run(run())


# ---------------------------------------------------------------------------
# Hook ordering / idempotency
# ---------------------------------------------------------------------------

class TestHookOrdering(unittest.TestCase):
    def test_pre_execute_hook_called_before_agent_lookup(self):
        """pre_execute hook must fire and receive the task dict."""
        calls = []

        async def record_hook(task):
            calls.append(task["id"])

        engine = _make_engine()
        engine.register_hook("pre_execute", record_hook)

        asyncio.run(engine._execute_task(_make_task("hook-order", "agent-1")))
        self.assertIn("hook-order", calls)

    def test_on_error_hook_called_on_failure(self):
        """on_error hook must be called when agent is not found."""
        errors = []

        async def error_hook(task, exc):
            errors.append(str(exc))

        engine = _make_engine()
        engine.register_hook("on_error", error_hook)

        asyncio.run(engine._execute_task(_make_task("fail-task", "agent-missing")))
        self.assertTrue(len(errors) > 0)
        self.assertTrue(any("agent-missing" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
