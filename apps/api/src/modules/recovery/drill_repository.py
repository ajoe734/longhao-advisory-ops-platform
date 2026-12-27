"""Shared validators, JSON codecs, and default in-memory store for UC-21-G drill attempts."""
from __future__ import annotations

import re
from datetime import datetime
from threading import RLock
from typing import Any
from uuid import UUID

from longhao_platform.types import PlatformError

from .cases import wire
from .drill_ports import (
    EXPECTED_CHECK_CODES,
    AttemptRecord,
    BatchManifest,
    Check,
    RecoveryPoint,
    Report,
)

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def _is_hash(value: object) -> bool:
    return isinstance(value, str) and _HASH_RE.fullmatch(value) is not None


def _is_aware(value: object) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def _is_nonzero_uuid(value: object) -> bool:
    return isinstance(value, UUID) and bool(value.int)


def validate_attempt_key(tenant_id: UUID, drill_id: UUID, attempt: int) -> None:
    if (not _is_nonzero_uuid(tenant_id) or not _is_nonzero_uuid(drill_id)
            or type(attempt) is not int or attempt < 1):
        raise PlatformError(422, "DRILL_INPUT_INVALID")


def validate_recovery_point(tenant_id: UUID, point: RecoveryPoint) -> None:
    if (type(point) is not RecoveryPoint or point.synthetic is not True
            or point.tenant_id != tenant_id or not _is_nonzero_uuid(point.point_id)
            or not _is_hash(point.batch_sha256) or not _is_aware(point.taken_at)
            or not isinstance(point.label, str) or not point.label.strip()
            or not isinstance(point.datasets, tuple) or not point.datasets
            or any(not isinstance(item, str) or not item for item in point.datasets)):
        raise PlatformError(412, "DRILL_PLAN_CHANGED")


def validate_expected_checks(expected: object) -> dict[str, str]:
    if not isinstance(expected, dict) or set(expected.keys()) != set(EXPECTED_CHECK_CODES):
        raise PlatformError(412, "DRILL_PLAN_CHANGED")
    for code in EXPECTED_CHECK_CODES:
        if not isinstance(expected[code], str) or not expected[code].strip():
            raise PlatformError(412, "DRILL_PLAN_CHANGED")
    return {code: expected[code] for code in EXPECTED_CHECK_CODES}


def validate_batch_manifest(tenant_id: UUID, manifest: BatchManifest) -> dict[str, str]:
    if (type(manifest) is not BatchManifest or not _is_hash(manifest.stored_sha256)
            or not isinstance(manifest.expected_checks, tuple)
            or len(manifest.expected_checks) != len(EXPECTED_CHECK_CODES)):
        raise PlatformError(412, "DRILL_PLAN_CHANGED")
    validate_recovery_point(tenant_id, manifest.point)
    mapping: dict[str, str] = {}
    for pair in manifest.expected_checks:
        if not isinstance(pair, tuple) or len(pair) != 2:
            raise PlatformError(412, "DRILL_PLAN_CHANGED")
        key, value = pair
        if not isinstance(key, str) or not isinstance(value, str) or key in mapping:
            raise PlatformError(412, "DRILL_PLAN_CHANGED")
        mapping[key] = value
    return validate_expected_checks(mapping)


def report_to_json(report: Report) -> dict[str, Any]:
    if type(report) is not Report or report.synthetic is not True:
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    validate_attempt_key(report.tenant_id, report.drill_id, report.attempt)
    if (not _is_nonzero_uuid(report.point_id) or not _is_hash(report.batch_sha256)
            or not _is_aware(report.started_at) or not _is_aware(report.finished_at)
            or report.started_at > report.finished_at
            or not isinstance(report.checks, tuple) or not report.checks
            or any(type(item) is not Check or not isinstance(item.code, str)
                   or type(item.passed) is not bool
                   or not isinstance(item.expected, str) or not isinstance(item.actual, str)
                   for item in report.checks)
            or type(report.blocked_actions) is not int or report.blocked_actions < 0
            or type(report.external_effects) is not int or report.external_effects < 0):
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    return {
        "tenant_id": str(report.tenant_id),
        "drill_id": str(report.drill_id),
        "attempt": report.attempt,
        "point_id": str(report.point_id),
        "batch_sha256": report.batch_sha256,
        "started_at": wire(report.started_at),
        "finished_at": wire(report.finished_at),
        "checks": [
            {"code": item.code, "passed": item.passed, "expected": item.expected, "actual": item.actual}
            for item in report.checks
        ],
        "blocked_actions": report.blocked_actions,
        "external_effects": report.external_effects,
        "synthetic": True,
    }


def _parse_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PlatformError(409, "DRILL_REPORT_INVALID") from exc
    if not _is_aware(parsed):
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    return parsed


def _parse_uuid(value: object) -> UUID:
    if not isinstance(value, str):
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    try:
        uid = UUID(value)
    except ValueError as exc:
        raise PlatformError(409, "DRILL_REPORT_INVALID") from exc
    if not uid.int or str(uid) != value:
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    return uid


def report_from_json(payload: dict[str, Any]) -> Report:
    expected_keys = {
        "tenant_id", "drill_id", "attempt", "point_id", "batch_sha256",
        "started_at", "finished_at", "checks", "blocked_actions", "external_effects", "synthetic",
    }
    if not isinstance(payload, dict) or payload.keys() != expected_keys or payload.get("synthetic") is not True:
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    tenant_id = _parse_uuid(payload["tenant_id"])
    drill_id = _parse_uuid(payload["drill_id"])
    attempt = payload["attempt"]
    validate_attempt_key(tenant_id, drill_id, attempt)
    point_id = _parse_uuid(payload["point_id"])
    batch_sha256 = payload["batch_sha256"]
    if not _is_hash(batch_sha256):
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    started_at = _parse_datetime(payload["started_at"])
    finished_at = _parse_datetime(payload["finished_at"])
    if started_at > finished_at:
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    raw_checks = payload["checks"]
    if not isinstance(raw_checks, list) or not raw_checks:
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    checks = []
    for item in raw_checks:
        if (not isinstance(item, dict) or item.keys() != {"code", "passed", "expected", "actual"}
                or not isinstance(item["code"], str) or type(item["passed"]) is not bool
                or not isinstance(item["expected"], str) or not isinstance(item["actual"], str)):
            raise PlatformError(409, "DRILL_REPORT_INVALID")
        checks.append(Check(item["code"], item["passed"], item["expected"], item["actual"]))
    blocked_actions = payload["blocked_actions"]
    external_effects = payload["external_effects"]
    if (type(blocked_actions) is not int or blocked_actions < 0
            or type(external_effects) is not int or external_effects < 0):
        raise PlatformError(409, "DRILL_REPORT_INVALID")
    return Report(
        tenant_id, drill_id, attempt, point_id, batch_sha256,
        started_at, finished_at, tuple(checks), blocked_actions, external_effects, True,
    )


class InMemoryDrillAttemptStore:
    """Thread-safe single-process default store for synthetic development world drills."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._batches: dict[tuple[UUID, UUID], BatchManifest] = {}
        self._attempts: dict[tuple[UUID, UUID, int], AttemptRecord] = {}
        self._reports: dict[tuple[UUID, UUID, int], Report] = {}

    def save_batch(self, manifest: BatchManifest) -> None:
        if type(manifest) is not BatchManifest:
            raise PlatformError(412, "DRILL_PLAN_CHANGED")
        tenant_id = manifest.point.tenant_id if type(manifest.point) is RecoveryPoint else UUID(int=0)
        validate_batch_manifest(tenant_id, manifest)
        key = (manifest.point.tenant_id, manifest.point.point_id)
        with self._lock:
            existing = self._batches.get(key)
            if existing is not None:
                if existing != manifest:
                    raise PlatformError(412, "DRILL_PLAN_CHANGED")
                return
            self._batches[key] = manifest

    def list_batches(self, tenant_id: UUID) -> tuple[BatchManifest, ...]:
        if not _is_nonzero_uuid(tenant_id):
            return ()
        with self._lock:
            return tuple(
                manifest for (t_id, _), manifest in self._batches.items() if t_id == tenant_id
            )

    def get_batch(self, tenant_id: UUID, point_id: UUID) -> BatchManifest | None:
        if not _is_nonzero_uuid(tenant_id) or not _is_nonzero_uuid(point_id):
            return None
        with self._lock:
            return self._batches.get((tenant_id, point_id))

    def claim_attempt(
        self, tenant_id: UUID, drill_id: UUID, attempt: int, point: RecoveryPoint, started_at: datetime
    ) -> bool:
        validate_attempt_key(tenant_id, drill_id, attempt)
        validate_recovery_point(tenant_id, point)
        if not _is_aware(started_at):
            raise PlatformError(422, "DRILL_INPUT_INVALID")
        key = (tenant_id, drill_id, attempt)
        with self._lock:
            if key in self._attempts:
                return False
            self._attempts[key] = AttemptRecord(
                tenant_id, drill_id, attempt, point.point_id, point.batch_sha256, started_at, True, None,
            )
            return True

    def save_report(self, report: Report) -> None:
        # Validate identically to the PostgreSQL store.
        report_to_json(report)
        key = (report.tenant_id, report.drill_id, report.attempt)
        with self._lock:
            claimed = self._attempts.get(key)
            if (claimed is None or claimed.point_id != report.point_id
                    or claimed.batch_sha256 != report.batch_sha256):
                raise PlatformError(409, "DRILL_ATTEMPT_NOT_CLAIMED")
            if key in self._reports:
                raise PlatformError(409, "DRILL_REPORT_ALREADY_RECORDED")
            self._reports[key] = report
            self._attempts[key] = AttemptRecord(
                claimed.tenant_id, claimed.drill_id, claimed.attempt,
                claimed.point_id, claimed.batch_sha256, claimed.started_at,
                claimed.synthetic, report,
            )

    def get_attempt(self, tenant_id: UUID, drill_id: UUID, attempt: int) -> AttemptRecord | None:
        if not _is_nonzero_uuid(tenant_id) or not _is_nonzero_uuid(drill_id) or type(attempt) is not int or attempt < 1:
            return None
        with self._lock:
            return self._attempts.get((tenant_id, drill_id, attempt))

    def get_report(self, tenant_id: UUID, drill_id: UUID, attempt: int) -> Report | None:
        record = self.get_attempt(tenant_id, drill_id, attempt)
        return record.report if record is not None else None
