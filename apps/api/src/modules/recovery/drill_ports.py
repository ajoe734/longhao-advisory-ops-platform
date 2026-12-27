"""UC-21-G local ports. A drill reads a pinned batch and never reaches a provider."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from longhao_platform.types import Principal

EXPECTED_CHECK_CODES = (
    "record_counts",
    "research_versions",
    "signature_evidence",
    "entitlements",
    "deliveries",
    "payments_paid",
    "refunds",
    "journal_balance",
)
SIDE_EFFECT_AXES = ("signing", "payout", "delivery", "entitlement")


@dataclass(frozen=True)
class RecoveryPoint:
    """One backup batch. A successful backup job is not evidence that it restores."""
    tenant_id: UUID
    point_id: UUID
    label: str
    datasets: tuple[str, ...]
    batch_sha256: str
    taken_at: datetime
    synthetic: bool


@dataclass(frozen=True)
class BatchManifest:
    """Immutable metadata binding one synthetic batch to its expected business checks."""
    point: RecoveryPoint
    stored_sha256: str
    expected_checks: tuple[tuple[str, str], ...]

    def expected_map(self) -> dict[str, str]:
        return dict(self.expected_checks)


@dataclass(frozen=True)
class Check:
    code: str
    passed: bool
    expected: str
    actual: str


@dataclass(frozen=True)
class Report:
    """The original result of one isolated attempt. It is read again, never run again."""
    tenant_id: UUID
    drill_id: UUID
    attempt: int
    point_id: UUID
    batch_sha256: str
    started_at: datetime
    finished_at: datetime
    checks: tuple[Check, ...]
    # Work that the batch shows as unfinished. It stays blocked until its original result is known.
    blocked_actions: int
    external_effects: int
    synthetic: bool


@dataclass(frozen=True)
class AttemptRecord:
    """Persisted claim for one isolated drill attempt. report=None means outcome is unknown."""
    tenant_id: UUID
    drill_id: UUID
    attempt: int
    point_id: UUID
    batch_sha256: str
    started_at: datetime
    synthetic: bool
    report: Report | None = None

    @property
    def outcome_known(self) -> bool:
        return self.report is not None


@dataclass(frozen=True)
class Targets:
    """Approved recovery targets. None from the port means OPS-01 has not approved any."""
    policy_version: str
    recovery_time_seconds: int
    recovery_point_seconds: int


class DrillAccess(Protocol):
    def allowed(self, actor: Principal, drill_id: UUID, action: str) -> bool:
        """Current duty for this drill and action."""
        ...


class DrillAttemptStore(Protocol):
    def save_batch(self, manifest: BatchManifest) -> None:
        """Persist immutable metadata and expected business checks for one synthetic batch."""
        ...

    def list_batches(self, tenant_id: UUID) -> tuple[BatchManifest, ...]: ...

    def get_batch(self, tenant_id: UUID, point_id: UUID) -> BatchManifest | None: ...

    def claim_attempt(
        self, tenant_id: UUID, drill_id: UUID, attempt: int, point: RecoveryPoint, started_at: datetime
    ) -> bool:
        """Atomically reserve an attempt before restoring. Returns True only for the first claim."""
        ...

    def save_report(self, report: Report) -> None:
        """Persist the immutable original report for a claimed attempt."""
        ...

    def get_attempt(self, tenant_id: UUID, drill_id: UUID, attempt: int) -> AttemptRecord | None: ...

    def get_report(self, tenant_id: UUID, drill_id: UUID, attempt: int) -> Report | None: ...


class DrillSource(Protocol):
    def points(self, tenant_id: UUID) -> tuple[RecoveryPoint, ...]: ...

    def targets(self, tenant_id: UUID) -> Targets | None: ...

    def run(self, tenant_id: UUID, drill_id: UUID, attempt: int, point: RecoveryPoint) -> None:
        """Restore into isolation once for this attempt. A repeated call has no effect."""
        ...

    def report(self, tenant_id: UUID, drill_id: UUID, attempt: int) -> Report | None: ...
