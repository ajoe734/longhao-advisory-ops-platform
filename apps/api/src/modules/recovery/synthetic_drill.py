"""UC-21-G restore of this process's synthetic business records into an isolated copy.

A batch is stored as canonical JSON (never pickle) and bound by its integrity digest and
all eight expected business-check baselines in the authoritative DrillAttemptStore.
A drill decodes only a verified synthetic original and records monotonic provider-call
and state-mutation probes across all four G17 axes.
"""
from __future__ import annotations

import functools
import json
import os
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, is_dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import UUID, uuid4, uuid5

from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import PlatformError, utc_now

from .drill_ports import (
    EXPECTED_CHECK_CODES,
    SIDE_EFFECT_AXES,
    AttemptRecord,
    BatchManifest,
    Check,
    DrillAttemptStore,
    RecoveryPoint,
    Report,
    Targets,
)
from .drill_repository import (
    InMemoryDrillAttemptStore,
    validate_attempt_key,
    validate_batch_manifest,
    validate_expected_checks,
    validate_recovery_point,
)

_NAMESPACE = UUID("9f2d6b0e-6a0c-5d0b-8f43-0d8f0f2d9c11")
_BATCH_FORMAT = "uc21g-synthetic-batch-v1"
# Records whose loss or repetition UC-21-G names: signatures, reports, deliveries, money and entitlements.
DATASETS = {"M02": "契約與權益", "M07": "研究版本與簽署證據", "M08": "發布", "M09": "交付", "M14": "收款、退款與分錄"}
_UNSENT = {"queued", "unknown"}
_UNPAID = {"approved", "submitted", "reconciliation_required"}

_STATE_SOURCES: dict[str, tuple[tuple[str, str], ...]] = {
    "signing": (
        ("M02", "sessions"),
        ("M02", "signatures"),
        ("M07", "signature_requests"),
        ("M07", "signatures"),
    ),
    "payout": (
        ("M14", "refunds"),
        ("M14", "refund_intents"),
        ("M12", "payout_batches"),
        ("M12", "payout_lines"),
    ),
    "delivery": (
        ("M09", "deliveries"),
        ("M09", "attempts"),
        ("M09", "jobs"),
        ("M08", "publications"),
    ),
    "entitlement": (
        ("M02", "entitlements"),
        ("M02", "entitlement_decisions"),
    ),
}

_PROBE_LOCK = RLock()


@dataclass(frozen=True, slots=True)
class AxisSnapshot:
    provider_calls: int
    action_records: int
    state_fingerprints: dict[str, str]


def _counts(state: Any) -> dict[str, int]:
    return {name: len(value) for name, value in sorted(vars(state).items()) if isinstance(value, (dict, list))}


def _extract_snapshot(world: SyntheticWorld) -> dict[str, Any]:
    """Build a deterministic JSON-serializable snapshot of synthetic business state."""
    counts: dict[str, dict[str, int]] = {}
    for key in DATASETS:
        binding = world.modules.get(key)
        if binding is not None:
            counts[key] = binding.repository.read(_counts)

    m02 = world.modules["M02"].repository.read(
        lambda state: {"entitlement_statuses": sorted(row.status for row in state.entitlements.values())}
    )
    m07 = world.modules["M07"].repository.read(
        lambda state: {
            "versions": sorted(f"{row.id}:{row.status}:{row.version}" for row in state.versions.values()),
            "signatures": sorted(
                f"{row.id}:{row.content_sha256}:{row.signed_file_sha256}" for row in state.signatures.values()
            ),
        }
    )
    m09 = world.modules["M09"].repository.read(
        lambda state: {"delivery_statuses": sorted(row.status for row in state.deliveries.values())}
    )
    m14 = world.modules["M14"].repository.read(
        lambda state: {
            "paid_amounts": sorted(str(row.amount) for row in state.payments.values() if row.status == "paid"),
            "refund_statuses": sorted(row.status for row in state.refunds.values()),
            "journal_lines": sorted(
                [str(line.debit), str(line.credit)]
                for row in state.journals.values()
                for line in row.lines
            ),
        }
    )
    return {"counts": counts, "M02": m02, "M07": m07, "M09": m09, "M14": m14}


def _totals(snapshot: dict[str, Any]) -> dict[str, str]:
    """Business facts that must survive a restore, as text so a difference can be shown."""
    counts, contracts, reports, delivery, finance = (
        snapshot["counts"], snapshot["M02"], snapshot["M07"], snapshot["M09"], snapshot["M14"],
    )
    paid = sum((Decimal(amount) for amount in finance["paid_amounts"]), Decimal())
    refunds = Counter(finance["refund_statuses"])
    balance = sum((Decimal(debit) - Decimal(credit) for debit, credit in finance["journal_lines"]), Decimal())
    return {
        "record_counts": str(sum(sum(module_counts.values()) for module_counts in counts.values())),
        "research_versions": sha256("".join(sorted(reports["versions"])).encode()).hexdigest(),
        "signature_evidence": sha256("".join(sorted(reports["signatures"])).encode()).hexdigest(),
        "entitlements": str(dict(sorted(Counter(contracts["entitlement_statuses"]).items()))),
        "deliveries": str(dict(sorted(Counter(delivery["delivery_statuses"]).items()))),
        "payments_paid": str(paid),
        "refunds": str(dict(sorted(refunds.items()))),
        "journal_balance": str(balance),
    }


def _blocked_actions(snapshot: dict[str, Any]) -> int:
    return (
        sum(status in _UNSENT for status in snapshot["M09"]["delivery_statuses"])
        + sum(status in _UNPAID for status in snapshot["M14"]["refund_statuses"])
    )


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _row_digest(row: Any) -> str:
    payload = asdict(row) if is_dataclass(row) and not isinstance(row, type) else repr(row)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(encoded.encode("utf-8")).hexdigest()


def _providers(world: SyntheticWorld):
    from modules.contracts_entitlements.ports import FakeSignatureProvider as ContractSigning
    from modules.finance_control.ports import FakeRefundProvider
    from modules.legendflow_delivery.ports import FakeChannelSendPort
    from modules.report_signature.ports import FakeSignatureProvider as ReportSigning

    contracts = world.service("M02", "service")
    return (
        (world.service("M07", "signature_provider"), ReportSigning, "create_session", "signing"),
        (getattr(contracts, "signature_provider", None), ContractSigning, "create_session", "signing"),
        (world.service("M14", "refund_provider"), FakeRefundProvider, "submit", "payout"),
        (world.service("M09", "channel_send"), FakeChannelSendPort, "send", "delivery"),
    )


def require_isolated_providers(world: SyntheticWorld) -> None:
    if (not DATASETS.keys() <= world.modules.keys()
            or any(type(provider) is not fake for provider, fake, _, _ in _providers(world))):
        raise PlatformError(500, "GOVERNANCE_RUNTIME_INVALID")


def _install_provider_probes(world: SyntheticWorld) -> dict[str, int]:
    """Count calls since binding, including duplicate and rejected requests."""
    with _PROBE_LOCK:
        counts = getattr(world, "_drill_provider_call_counts", None)
        if counts is None:
            counts = {"signing": 0, "payout": 0, "delivery": 0}
            world._drill_provider_call_counts = counts

        def wrap(provider: Any, method: str, axis: str) -> None:
            original = getattr(provider, method)
            if getattr(original, "_drill_counts", None) is counts:
                return

            @functools.wraps(original)
            def wrapped(*args: Any, **kwargs: Any) -> Any:
                with _PROBE_LOCK:
                    counts[axis] += 1
                return original(*args, **kwargs)

            wrapped._drill_counts = counts
            setattr(provider, method, wrapped)

        for provider, fake, method, axis in _providers(world):
            if type(provider) is fake:
                wrap(provider, method, axis)
        return counts.copy()


def side_effect_deltas(before: dict[str, AxisSnapshot], after: dict[str, AxisSnapshot]) -> dict[str, int]:
    """Compute per-axis G17 deltas covering provider calls, action rows, and in-place mutations."""
    deltas: dict[str, int] = {}
    for axis in SIDE_EFFECT_AXES:
        b, a = before[axis], after[axis]
        call_delta = max(0, a.provider_calls - b.provider_calls)
        record_delta = abs(a.action_records - b.action_records)
        keys = b.state_fingerprints.keys() | a.state_fingerprints.keys()
        mutation_delta = sum(1 for key in keys if b.state_fingerprints.get(key) != a.state_fingerprints.get(key))
        deltas[axis] = call_delta + max(record_delta, mutation_delta)
    return deltas


def _read_batch_file(batch_dir: Path, tenant_id: UUID, point_id: UUID) -> bytes:
    path = batch_dir / f"{tenant_id}_{point_id}.json"
    try:
        if batch_dir.is_symlink() or path.is_symlink() or not path.resolve().is_relative_to(batch_dir.resolve()):
            raise PlatformError(412, "DRILL_PLAN_CHANGED")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise PlatformError(412, "DRILL_PLAN_CHANGED") from exc
    try:
        with os.fdopen(fd, "rb") as handle:
            return handle.read()
    except OSError as exc:
        raise PlatformError(412, "DRILL_PLAN_CHANGED") from exc


def _write_batch_file(batch_dir: Path, tenant_id: UUID, point_id: UUID, data: bytes) -> None:
    target = batch_dir / f"{tenant_id}_{point_id}.json"
    if batch_dir.is_symlink() or target.is_symlink() or not target.resolve().is_relative_to(batch_dir.resolve()):
        raise PlatformError(412, "DRILL_PLAN_CHANGED")
    fd, tmp_name = tempfile.mkstemp(prefix=".batch-", dir=str(batch_dir))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        # A concurrent capture can never replace the original of a committed batch.
        os.link(tmp_name, target)
    finally:
        os.unlink(tmp_name)


def _decode_and_verify_envelope(
    raw_bytes: bytes,
    tenant_id: UUID,
    point: RecoveryPoint,
    expected: dict[str, str],
) -> dict[str, Any]:
    try:
        envelope = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise PlatformError(412, "DRILL_PLAN_CHANGED") from exc
    if (not isinstance(envelope, dict)
            or envelope.get("format") != _BATCH_FORMAT
            or envelope.get("synthetic") is not True
            or envelope.get("tenant_id") != str(tenant_id)
            or envelope.get("point_id") != str(point.point_id)
            or envelope.get("label") != point.label
            or envelope.get("datasets") != list(point.datasets)
            or not isinstance(envelope.get("snapshot"), dict)):
        raise PlatformError(412, "DRILL_PLAN_CHANGED")
    if validate_expected_checks(envelope.get("expected")) != expected:
        raise PlatformError(412, "DRILL_PLAN_CHANGED")
    return envelope


class SyntheticDrills:
    """Implements DrillSource over the synthetic world."""

    def __init__(
        self,
        world: SyntheticWorld,
        *,
        targets: Targets | None = None,
        attempt_store: DrillAttemptStore | None = None,
        batch_dir: Path | None = None,
    ) -> None:
        if batch_dir is not None:
            if not isinstance(batch_dir, Path) or batch_dir.is_symlink():
                raise PlatformError(500, "GOVERNANCE_PERSISTENCE_INVALID")
            try:
                batch_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            except OSError:
                raise PlatformError(500, "GOVERNANCE_PERSISTENCE_INVALID") from None
        else:
            self._batches: dict[UUID, tuple[RecoveryPoint, bytes, dict[str, str], str]] = {}
        self.world = world
        self._approved_targets = targets
        self._batch_dir = batch_dir
        self._attempt_store: DrillAttemptStore = (
            attempt_store if attempt_store is not None else InMemoryDrillAttemptStore()
        )
        self._lock = RLock()
        _install_provider_probes(world)

    def capture(self, label: str, *, damaged: bool = False) -> RecoveryPoint:
        with self._lock:
            tenant = UUID(self.world.tenant_id)
            datasets = tuple(DATASETS[key] for key in DATASETS if key in self.world.modules)
            # A process-local sequence is not unique across independent captures.
            point_id = uuid4() if self._batch_dir is not None else uuid5(_NAMESPACE, f"{tenant}:{len(self._batches)}")
            snapshot = _extract_snapshot(self.world)
            expected = validate_expected_checks(_totals(snapshot))
            envelope = {
                "format": _BATCH_FORMAT,
                "synthetic": True,
                "tenant_id": str(tenant),
                "point_id": str(point_id),
                "label": label,
                "datasets": list(datasets),
                "expected": expected,
                "snapshot": snapshot,
            }
            full_bytes = _canonical_json(envelope)
            batch_sha256 = sha256(full_bytes).hexdigest()
            stored_bytes = full_bytes[:len(full_bytes) // 2] if damaged else full_bytes
            stored_sha256 = sha256(stored_bytes).hexdigest()
            point = RecoveryPoint(tenant, point_id, label, datasets, batch_sha256, utc_now(), True)
            manifest = BatchManifest(point, stored_sha256, tuple(sorted(expected.items())))
            validate_batch_manifest(tenant, manifest)
            if self._batch_dir is not None:
                try:
                    _write_batch_file(self._batch_dir, tenant, point_id, stored_bytes)
                except OSError:
                    raise PlatformError(503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE", retryable=True) from None
                self._attempt_store.save_batch(manifest)
            else:
                self._batches[point.point_id] = (point, stored_bytes, expected, stored_sha256)
            return point

    def points(self, tenant_id: UUID) -> tuple[RecoveryPoint, ...]:
        if str(tenant_id) != self.world.tenant_id:
            return ()
        with self._lock:
            if self._batch_dir is not None:
                manifests = self._attempt_store.list_batches(tenant_id)
                if not manifests:
                    self.capture("合成備份批次甲（內容不完整）", damaged=True)
                    self.capture("合成備份批次乙")
                    manifests = self._attempt_store.list_batches(tenant_id)
                return tuple(manifest.point for manifest in manifests)
            if not self._batches:
                self.capture("合成備份批次甲（內容不完整）", damaged=True)
                self.capture("合成備份批次乙")
            return tuple(entry[0] for entry in self._batches.values())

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

    def _load_trusted_batch(self, tenant_id: UUID, point: RecoveryPoint) -> tuple[bytes, dict[str, str], str]:
        if self._batch_dir is not None:
            manifest = self._attempt_store.get_batch(tenant_id, point.point_id)
            if manifest is None or manifest.point != point:
                raise PlatformError(412, "DRILL_PLAN_CHANGED")
            expected = validate_batch_manifest(tenant_id, manifest)
            stored_bytes = _read_batch_file(self._batch_dir, tenant_id, point.point_id)
            stored_sha256 = manifest.stored_sha256
        else:
            entry = self._batches.get(point.point_id)
            if entry is None or entry[0] != point:
                raise PlatformError(412, "DRILL_PLAN_CHANGED")
            _, stored_bytes, raw_expected, stored_sha256 = entry
            expected = validate_expected_checks(raw_expected)
        actual_stored_sha = sha256(stored_bytes).hexdigest()
        if actual_stored_sha != stored_sha256:
            raise PlatformError(412, "DRILL_PLAN_CHANGED")
        return stored_bytes, expected, actual_stored_sha

    def run(self, tenant_id: UUID, drill_id: UUID, attempt: int, point: RecoveryPoint) -> None:
        with self._lock:
            if str(tenant_id) != self.world.tenant_id:
                return
            validate_attempt_key(tenant_id, drill_id, attempt)
            validate_recovery_point(tenant_id, point)
            # If this attempt was already claimed (e.g. interrupted earlier), short-circuit
            # immediately without touching batch bytes or re-running the restore.
            if self._attempt_store.get_attempt(tenant_id, drill_id, attempt) is not None:
                return
            stored_bytes, expected, stored_digest = self._load_trusted_batch(tenant_id, point)
            intact = stored_digest == point.batch_sha256
            envelope: dict[str, Any] | None = None
            if intact:
                envelope = _decode_and_verify_envelope(stored_bytes, tenant_id, point, expected)
            started = utc_now()
            # Reserve durably before restoring. On interruption, every retry (same key or new key)
            # sees the claimed attempt without a report and refuses to launch the restore again.
            if not self._attempt_store.claim_attempt(tenant_id, drill_id, attempt, point, started):
                return
            before = self.side_effect_snapshot()
            blocked = 0
            checks = [Check("batch_integrity", intact, point.batch_sha256, stored_digest)]
            if intact and envelope is not None:
                actual = _totals(envelope["snapshot"])
                checks += [
                    Check(code, actual[code] == expected[code], expected[code], actual[code])
                    for code in EXPECTED_CHECK_CODES
                ]
                blocked = _blocked_actions(envelope["snapshot"])
            after = self.side_effect_snapshot()
            deltas = side_effect_deltas(before, after)
            checks += [Check(f"side_effects_{axis}", deltas[axis] == 0, "0", str(deltas[axis])) for axis in SIDE_EFFECT_AXES]
            report = Report(
                tenant_id, drill_id, attempt, point.point_id, point.batch_sha256, started, utc_now(),
                tuple(checks), blocked, sum(deltas.values()), True)
            self._attempt_store.save_report(report)

    def _read_collection_snapshot(self, module_id: str, attr: str) -> tuple[int, dict[str, str]]:
        binding = self.world.modules.get(module_id)
        reader = getattr(getattr(binding, "repository", None), "read", None)
        if not callable(reader):
            return 0, {}

        def read_fn(state: Any) -> tuple[int, dict[str, str]]:
            collection = getattr(state, attr, None)
            if isinstance(collection, dict):
                return len(collection), {
                    f"{module_id}:{attr}:{key}": _row_digest(value)
                    for key, value in collection.items()
                }
            if isinstance(collection, list):
                return len(collection), {
                    f"{module_id}:{attr}:{idx}": _row_digest(value)
                    for idx, value in enumerate(collection)
                }
            return 0, {}

        return reader(read_fn)

    def _entitlement_outbox_count(self) -> int:
        binding = self.world.modules.get("M02")
        reader = getattr(getattr(binding, "repository", None), "read", None)
        if not callable(reader):
            return 0
        return int(reader(lambda state: sum(
            1 for event in getattr(state, "outbox", {}).values()
            if getattr(event, "event_type", None) == "entitlement.changed"
        )))

    def side_effect_snapshot(self) -> dict[str, AxisSnapshot]:
        """Full G17 snapshot per axis: provider calls, action rows, and mutable row fingerprints."""
        call_counts = _install_provider_probes(self.world)
        snapshots: dict[str, AxisSnapshot] = {}
        for axis in SIDE_EFFECT_AXES:
            fingerprints: dict[str, str] = {}
            record_count = 0
            for module_id, attr in _STATE_SOURCES[axis]:
                count, rows = self._read_collection_snapshot(module_id, attr)
                fingerprints.update(rows)
                if axis == "entitlement" and attr == "entitlements":
                    # Existing entitlement rows are tracked via fingerprints; new decisions/events are action rows.
                    continue
                record_count += count
            if axis == "entitlement":
                record_count += self._entitlement_outbox_count()
            snapshots[axis] = AxisSnapshot(
                provider_calls=int(call_counts.get(axis, 0)),
                action_records=record_count,
                state_fingerprints=fingerprints,
            )
        return snapshots

    def side_effect_counts(self) -> dict[str, int]:
        """Provider invocations for external actions, decision/event records for grants."""
        snap = self.side_effect_snapshot()
        return {axis: row.action_records if axis == "entitlement" else row.provider_calls
                for axis, row in snap.items()}
