"""UC-21-G restore of this process's synthetic business records into an isolated copy.

A batch is pinned by its hash when taken. A drill decodes only that batch, compares it with
the totals recorded at the time and holds no provider adapter, so it cannot pay, send or notify.
"""
from __future__ import annotations

import pickle
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from threading import RLock
from typing import Any
from uuid import UUID, uuid5

from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import PlatformError, utc_now

from .drill_ports import AttemptRecord, Check, DrillAttemptStore, RecoveryPoint, Report, Targets
from .drill_repository import InMemoryDrillAttemptStore, validate_attempt_key, validate_recovery_point

_NAMESPACE = UUID("9f2d6b0e-6a0c-5d0b-8f43-0d8f0f2d9c11")
# Records whose loss or repetition UC-21-G names: signatures, reports, deliveries, money and entitlements.
DATASETS = {"M02": "契約與權益", "M07": "研究版本與簽署證據", "M08": "發布", "M09": "交付", "M14": "收款、退款與分錄"}
_UNSENT = {"queued", "unknown"}
_UNPAID = {"approved", "submitted", "reconciliation_required"}


def _counts(state: Any) -> dict[str, int]:
    return {name: len(value) for name, value in sorted(vars(state).items()) if isinstance(value, (dict, list))}


def _totals(states: dict[str, Any]) -> dict[str, str]:
    """Business facts that must survive a restore, as text so a difference can be shown."""
    contracts, reports, delivery, finance = (states[key] for key in ("M02", "M07", "M09", "M14"))
    lines = [line for row in finance.journals.values() for line in row.lines]
    paid = sum((row.amount for row in finance.payments.values() if row.status == "paid"), Decimal())
    refunds = Counter(row.status for row in finance.refunds.values())
    return {
        "record_counts": str(sum(sum(_counts(state).values()) for state in states.values())),
        "research_versions": sha256("".join(sorted(
            f"{row.id}:{row.status}:{row.version}" for row in reports.versions.values())).encode()).hexdigest(),
        "signature_evidence": sha256("".join(sorted(
            f"{row.id}:{row.content_sha256}:{row.signed_file_sha256}" for row in reports.signatures.values()
        )).encode()).hexdigest(),
        "entitlements": str(dict(sorted(Counter(row.status for row in contracts.entitlements.values()).items()))),
        "deliveries": str(dict(sorted(Counter(row.status for row in delivery.deliveries.values()).items()))),
        "payments_paid": str(paid), "refunds": str(dict(sorted(refunds.items()))),
        "journal_balance": str(sum((line.debit - line.credit for line in lines), Decimal())),
    }


class SyntheticDrills:
    """Implements DrillSource over the synthetic world."""

    def __init__(
        self,
        world: SyntheticWorld,
        *,
        targets: Targets | None = None,
        attempt_store: DrillAttemptStore | None = None,
    ) -> None:
        self.world = world
        self._approved_targets = targets
        self._batches: dict[UUID, tuple[RecoveryPoint, bytes, dict[str, str]]] = {}
        self._attempt_store: DrillAttemptStore = (
            attempt_store if attempt_store is not None else InMemoryDrillAttemptStore()
        )
        self._lock = RLock()

    def capture(self, label: str, *, damaged: bool = False) -> RecoveryPoint:
        with self._lock:
            modules = {key: self.world.modules[key] for key in DATASETS if key in self.world.modules}
            data = pickle.dumps({key: row.repository.read(pickle.dumps) for key, row in modules.items()})
            states = {key: pickle.loads(value) for key, value in pickle.loads(data).items()}
            tenant = UUID(self.world.tenant_id)
            point = RecoveryPoint(tenant, uuid5(_NAMESPACE, f"{tenant}:{len(self._batches)}"), label,
                                  tuple(DATASETS[key] for key in modules), sha256(data).hexdigest(), utc_now(), True)
            self._batches[point.point_id] = point, data[:len(data) // 2] if damaged else data, _totals(states)
            return point

    def export_batch(self, point_id: UUID) -> tuple[RecoveryPoint, bytes, dict[str, str]]:
        """Export one pinned synthetic batch for mounting the identical plan in another process."""
        with self._lock:
            point, data, expected = self._batches[point_id]
            return point, bytes(data), dict(expected)

    def load_batch(self, point: RecoveryPoint, data: bytes, expected: dict[str, str]) -> None:
        """Mount a previously captured synthetic batch in a fresh process. Never supplies attempt truth."""
        tenant = UUID(self.world.tenant_id)
        validate_recovery_point(tenant, point)
        if not isinstance(data, (bytes, bytearray)) or not isinstance(expected, dict):
            raise PlatformError(412, "DRILL_PLAN_CHANGED")
        with self._lock:
            self._batches[point.point_id] = point, bytes(data), dict(expected)

    def points(self, tenant_id: UUID) -> tuple[RecoveryPoint, ...]:
        if str(tenant_id) != self.world.tenant_id:
            return ()
        with self._lock:
            if not self._batches:
                self.capture("合成備份批次甲（內容不完整）", damaged=True)
                self.capture("合成備份批次乙")
            return tuple(point for point, _, _ in self._batches.values())

    def targets(self, tenant_id: UUID) -> Targets | None:
        return self._approved_targets

    def attempt(self, tenant_id: UUID, drill_id: UUID, attempt: int) -> AttemptRecord | None:
        if (str(tenant_id) != self.world.tenant_id or type(attempt) is not int
                or attempt < 1 or not isinstance(drill_id, UUID) or not drill_id.int):
            return None
        return self._attempt_store.get_attempt(tenant_id, drill_id, attempt)

    def report(self, tenant_id: UUID, drill_id: UUID, attempt: int) -> Report | None:
        if (str(tenant_id) != self.world.tenant_id or type(attempt) is not int
                or attempt < 1 or not isinstance(drill_id, UUID) or not drill_id.int):
            return None
        return self._attempt_store.get_report(tenant_id, drill_id, attempt)

    def run(self, tenant_id: UUID, drill_id: UUID, attempt: int, point: RecoveryPoint) -> None:
        with self._lock:
            if str(tenant_id) != self.world.tenant_id:
                return
            validate_attempt_key(tenant_id, drill_id, attempt)
            batch = self._batches.get(point.point_id) if type(point) is RecoveryPoint else None
            if batch is None or point.synthetic is not True or point.tenant_id != tenant_id or point != batch[0]:
                raise PlatformError(412, "DRILL_PLAN_CHANGED")
            _, data, expected = batch
            started = utc_now()
            # Reserve durably before decoding. On interruption, every retry (same key or new key)
            # sees the claimed attempt without a report and refuses to launch the restore again.
            if not self._attempt_store.claim_attempt(tenant_id, drill_id, attempt, point, started):
                return
            before = self.side_effect_counts()
            digest, blocked = sha256(data).hexdigest(), 0
            checks = [Check("batch_integrity", digest == point.batch_sha256, point.batch_sha256, digest)]
            if checks[0].passed:
                # These are this process's own bytes, matched to the hash pinned at capture.
                restored = {key: pickle.loads(value) for key, value in pickle.loads(data).items()}
                actual = _totals(restored)
                checks += [Check(code, actual[code] == value, value, actual[code]) for code, value in expected.items()]
                blocked = (sum(row.status in _UNSENT for row in restored["M09"].deliveries.values())
                           + sum(row.status in _UNPAID for row in restored["M14"].refunds.values()))
            after = self.side_effect_counts()
            deltas = {axis: abs(after[axis] - before[axis]) for axis in ("signing", "payout", "delivery", "entitlement")}
            checks += [Check(f"side_effects_{axis}", delta == 0, "0", str(delta)) for axis, delta in deltas.items()]
            report = Report(
                tenant_id, drill_id, attempt, point.point_id, point.batch_sha256, started, utc_now(),
                tuple(checks), blocked, sum(deltas.values()), True)
            self._attempt_store.save_report(report)

    def _repo_len(self, module_id: str, attr: str) -> int:
        binding = self.world.modules.get(module_id)
        reader = getattr(getattr(binding, "repository", None), "read", None)
        if not callable(reader):
            return 0
        return int(reader(lambda state: len(getattr(state, attr, ()))))

    def side_effect_counts(self) -> dict[str, int]:
        """G17 side-effect counters across signing, payout, delivery, and entitlement."""
        signing_provider = self.world.service("M07", "signature_provider")
        refund_provider = self.world.service("M14", "refund_provider")
        channel_provider = self.world.service("M09", "channel_send")
        return {
            "signing": (
                len(getattr(signing_provider, "_sessions", ()))
                + self._repo_len("M02", "sessions")
                + self._repo_len("M02", "signatures")
                + self._repo_len("M07", "signatures")
            ),
            "payout": (
                len(getattr(refund_provider, "submit_calls", ()))
                + self._repo_len("M14", "refunds")
                + self._repo_len("M12", "payout_batches")
            ),
            "delivery": (
                len(getattr(channel_provider, "_results", ()))
                + self._repo_len("M09", "deliveries")
                + self._repo_len("M08", "publications")
            ),
            "entitlement": (
                self._repo_len("M02", "entitlements")
                + self._repo_len("M02", "entitlement_decisions")
            ),
        }

    def _provider_calls(self) -> int:
        """External work the running fakes have done. Any increase during a drill fails it."""
        return sum(self.side_effect_counts().values())
