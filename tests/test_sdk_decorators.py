"""Tests for SDK task decorator timeout and retries validation (#2623)."""

import asyncio
import pytest
from src.sdk.decorators import task, agent, on_event


class TestTaskDecoratorTimeoutValidation:
    """Validate that @task rejects invalid timeout values at decoration time."""

    # ── TypeError cases ────────────────────────────────────────────────────────

    def test_timeout_float_raises_typeerror(self):
        with pytest.raises(TypeError, match="timeout must be a positive integer"):
            @task(timeout=30.0)
            async def fn(): pass

    def test_timeout_string_raises_typeerror(self):
        with pytest.raises(TypeError, match="timeout must be a positive integer"):
            @task(timeout="300")
            async def fn(): pass

    def test_timeout_none_raises_typeerror(self):
        with pytest.raises(TypeError, match="timeout must be a positive integer"):
            @task(timeout=None)
            async def fn(): pass

    def test_timeout_bool_raises_typeerror(self):
        # bool is a subclass of int; True == 1, but booleans are not valid timeouts
        with pytest.raises(TypeError, match="timeout must be a positive integer"):
            @task(timeout=True)
            async def fn(): pass

    # ── ValueError cases ───────────────────────────────────────────────────────

    def test_timeout_zero_raises_valueerror(self):
        with pytest.raises(ValueError, match="timeout must be a positive integer greater than 0"):
            @task(timeout=0)
            async def fn(): pass

    def test_timeout_negative_raises_valueerror(self):
        with pytest.raises(ValueError, match="timeout must be a positive integer greater than 0"):
            @task(timeout=-1)
            async def fn(): pass

    def test_timeout_large_negative_raises_valueerror(self):
        with pytest.raises(ValueError):
            @task(timeout=-9999)
            async def fn(): pass

    # ── Valid timeout cases ────────────────────────────────────────────────────

    def test_timeout_one_is_valid(self):
        @task(timeout=1)
        async def fn(): pass
        assert fn.__task_config__["timeout"] == 1

    def test_default_timeout_300_is_valid(self):
        @task()
        async def fn(): pass
        assert fn.__task_config__["timeout"] == 300

    def test_timeout_large_value_is_valid(self):
        @task(timeout=86400)
        async def fn(): pass
        assert fn.__task_config__["timeout"] == 86400


class TestTaskDecoratorRetriesValidation:
    """Validate that @task rejects invalid retries values at decoration time."""

    def test_retries_float_raises_typeerror(self):
        with pytest.raises(TypeError, match="retries must be a non-negative integer"):
            @task(retries=1.5)
            async def fn(): pass

    def test_retries_string_raises_typeerror(self):
        with pytest.raises(TypeError, match="retries must be a non-negative integer"):
            @task(retries="3")
            async def fn(): pass

    def test_retries_none_raises_typeerror(self):
        with pytest.raises(TypeError, match="retries must be a non-negative integer"):
            @task(retries=None)
            async def fn(): pass

    def test_retries_bool_raises_typeerror(self):
        with pytest.raises(TypeError, match="retries must be a non-negative integer"):
            @task(retries=True)
            async def fn(): pass

    def test_retries_negative_raises_valueerror(self):
        with pytest.raises(ValueError, match="retries must be a non-negative integer"):
            @task(retries=-1)
            async def fn(): pass

    def test_retries_zero_is_valid(self):
        @task(retries=0)
        async def fn(): pass
        assert fn.__task_config__["retries"] == 0

    def test_retries_positive_is_valid(self):
        @task(retries=5)
        async def fn(): pass
        assert fn.__task_config__["retries"] == 5


class TestTaskDecoratorFunctionality:
    """Verify the decorator still works correctly for valid inputs."""

    def test_task_config_stored_on_func(self):
        @task(name="my_task", timeout=60, retries=3)
        async def process(): pass
        assert process.__task_config__ == {
            "name": "my_task",
            "timeout": 60,
            "retries": 3,
        }

    def test_default_name_from_function(self):
        @task()
        async def compute_result(): pass
        assert compute_result.__task_config__["name"] == "compute_result"

    def test_wrapped_function_executes(self):
        @task(timeout=5)
        async def add(a, b):
            return a + b

        result = asyncio.run(add(2, 3))
        assert result == 5

    def test_functools_wraps_preserves_name(self):
        @task(timeout=10)
        async def my_handler(): pass
        assert my_handler.__name__ == "my_handler"

    def test_timeout_enforced_on_slow_function(self):
        @task(timeout=1)
        async def slow():
            await asyncio.sleep(10)

        with pytest.raises(TimeoutError, match="timed out after 1s"):
            asyncio.run(slow())

    def test_combined_valid_params(self):
        @task(name="pipeline_step", timeout=120, retries=2)
        async def pipeline_step(): return "ok"
        assert asyncio.run(pipeline_step()) == "ok"
