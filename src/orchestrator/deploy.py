"""Release orchestration — gate application rollout behind database migrations.

Guarantees the database release order required by issue #2823:

1. Migrations run *before* any new application pod receives traffic.
2. A migration failure stops the rollout and leaves the prior version serving
   (the rollout callback is never invoked).
3. Release checks identify whether the migration set is backward compatible,
   so reversible/rolling deploys can be gated appropriately.

Migration execution and pod rollout are injected as callables so the logic is
unit-testable without a real database or orchestrator.
"""

import logging
from enum import Enum
from typing import Callable, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)


class MigrationCompatibility(str, Enum):
    """How a migration relates to the currently-running app version."""

    BACKWARD_COMPATIBLE = "backward_compatible"  # old + new code both work — safe for rolling deploy
    FORWARD_ONLY = "forward_only"                # breaks old code — requires full cutover
    UNKNOWN = "unknown"


class ReleaseState(str, Enum):
    PENDING = "pending"
    MIGRATING = "migrating"
    MIGRATED = "migrated"
    ROLLING_OUT = "rolling_out"
    COMPLETED = "completed"
    MIGRATION_FAILED = "migration_failed"
    ROLLOUT_FAILED = "rollout_failed"


class Migration:
    """A single schema migration.

    ``apply`` is a zero-arg callable that performs the migration and raises on
    failure. ``compatibility`` declares whether the migration keeps the prior
    app version working.
    """

    def __init__(
        self,
        migration_id: str,
        apply: Callable[[], None],
        compatibility: MigrationCompatibility = MigrationCompatibility.UNKNOWN,
    ) -> None:
        self.migration_id = migration_id
        self.apply = apply
        self.compatibility = compatibility


class ReleaseResult:
    """Outcome of a release attempt."""

    def __init__(
        self,
        state: ReleaseState,
        applied: Sequence[str],
        rolled_out: bool,
        detail: str = "",
    ) -> None:
        self.state = state
        self.applied = list(applied)
        self.rolled_out = rolled_out
        self.detail = detail

    @property
    def succeeded(self) -> bool:
        return self.state == ReleaseState.COMPLETED

    def to_dict(self) -> Dict:
        return {
            "state": self.state.value,
            "applied": self.applied,
            "rolled_out": self.rolled_out,
            "detail": self.detail,
        }


def is_backward_compatible(migrations: Sequence[Migration]) -> bool:
    """Release check: True only if *every* migration is backward compatible.

    A single forward-only or unknown migration makes the set unsafe for a
    rolling deploy where old and new pods run concurrently.
    """
    return all(
        m.compatibility == MigrationCompatibility.BACKWARD_COMPATIBLE
        for m in migrations
    )


def incompatible_migrations(migrations: Sequence[Migration]) -> List[str]:
    """IDs of migrations that are not backward compatible (for release reports)."""
    return [
        m.migration_id
        for m in migrations
        if m.compatibility != MigrationCompatibility.BACKWARD_COMPATIBLE
    ]


class ReleaseOrchestrator:
    """Coordinates migrate-then-rollout with fail-closed ordering."""

    def __init__(self) -> None:
        self.state = ReleaseState.PENDING

    def release(
        self,
        migrations: Sequence[Migration],
        rollout: Callable[[], None],
        require_backward_compatible: bool = False,
    ) -> ReleaseResult:
        """Run migrations, then roll out the application.

        Args:
            migrations: ordered migrations to apply before rollout.
            rollout: zero-arg callable that shifts traffic to new pods. It is
                invoked **only** after every migration succeeds.
            require_backward_compatible: when True, a non-backward-compatible
                migration set blocks the release before anything is applied
                (used for reversible/rolling deploys).
        """
        # --- Release check: backward compatibility gate. ---
        if require_backward_compatible and not is_backward_compatible(migrations):
            bad = incompatible_migrations(migrations)
            detail = f"release blocked: migrations not backward compatible: {bad}"
            logger.error(detail)
            self.state = ReleaseState.MIGRATION_FAILED
            return ReleaseResult(self.state, applied=[], rolled_out=False, detail=detail)

        # --- Run migrations first. ---
        self.state = ReleaseState.MIGRATING
        applied: List[str] = []
        for migration in migrations:
            try:
                migration.apply()
                applied.append(migration.migration_id)
                logger.info("Migration %s applied", migration.migration_id)
            except Exception as exc:
                # Fail closed: stop the rollout, keep the prior version serving.
                detail = f"migration {migration.migration_id} failed: {exc}"
                logger.error("%s — rollout aborted, prior version stays live", detail)
                self.state = ReleaseState.MIGRATION_FAILED
                return ReleaseResult(self.state, applied=applied,
                                     rolled_out=False, detail=detail)

        self.state = ReleaseState.MIGRATED

        # --- Only now do new pods receive traffic. ---
        self.state = ReleaseState.ROLLING_OUT
        try:
            rollout()
        except Exception as exc:
            detail = f"rollout failed after migrations applied: {exc}"
            logger.error(detail)
            self.state = ReleaseState.ROLLOUT_FAILED
            return ReleaseResult(self.state, applied=applied,
                                 rolled_out=False, detail=detail)

        self.state = ReleaseState.COMPLETED
        return ReleaseResult(self.state, applied=applied, rolled_out=True,
                             detail="release completed")
