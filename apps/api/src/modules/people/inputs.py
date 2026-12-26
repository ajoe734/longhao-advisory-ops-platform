"""Strict application inputs shared by the workbench commands."""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
from uuid import UUID

from longhao_platform.types import PlatformError

from .policy import ACCESS_KINDS, MANAGED_ROLES, AccessPolicy, wire

SYMBOL = re.compile(r"^[A-Z0-9_]{1,16}:[A-Z0-9._-]{1,40}$")
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
FIELDS = {
    "hire": {"roles"},
    "transfer": {"roles"},
    "departure": set(),
    "qualification": {"credential_id", "valid_until"},
    "training": {"course_code", "valid_until"},
    "grant": {"role", "purpose", "classification", "resource_id", "valid_until"},
    "revoke": {"role", "resource_id"},
    "delegate": {"role", "delegator_id", "purpose", "classification", "resource_id", "valid_until"},
    "review": {"review_due_at"},
    "trade_declaration": {"period", "instruments"},
    "conflict_disclosure": {"instruments"},
    "clear_conflict": {"disclosure_id"},
}
OPTIONAL_FIELDS = {
    "revoke": {"resource_id"},
}


def invalid(detail: str):
    return PlatformError(422, "PEOPLE_VALIDATION_FAILED", detail)


def object_fields(value, fields, optional=frozenset()) -> dict[str, Any]:
    if not isinstance(value, dict) or (fields - optional) - value.keys() or value.keys() - fields:
        raise invalid(f"欄位應符合命令契約：{', '.join(sorted(fields))}")
    return value


def text(value, name, max_length=400) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise invalid(f"{name} 必須填寫，長度上限 {max_length}")
    return value.strip()


def uuid(value, name) -> str:
    try:
        if isinstance(value, str):
            return str(UUID(value))
    except ValueError:
        pass
    raise invalid(f"{name} 必須為 UUID")


def work_query(params: list[tuple[str, str]]) -> str | None:
    if not params:
        return None
    if len(params) != 1 or params[0][0] != "report_version_id":
        raise invalid("僅可指定一個 report_version_id。")
    return uuid(params[0][1], "report_version_id")


def timestamp(value, name) -> datetime:
    try:
        value = text(value, name, 40)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or "T" not in value:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except ValueError as exc:
        raise invalid(f"{name} 必須為有時區的 RFC 3339 時間") from exc


def cas(value: int, expected: int | None):
    if expected is None:
        raise PlatformError(428, "PEOPLE_VERSION_REQUIRED", "此操作需要 If-Match。")
    if value != expected:
        raise PlatformError(412, "PEOPLE_VERSION_STALE", f"請重新讀取，目前版本為 {value}。")


def parse_details(kind: str, body, at: datetime, policy: AccessPolicy) -> dict:
    details = object_fields(body, FIELDS[kind], OPTIONAL_FIELDS.get(kind, frozenset())).copy()
    if kind in {"hire", "transfer"}:
        roles = details["roles"]
        if not isinstance(roles, list) or any(not isinstance(role, str) or role not in MANAGED_ROLES for role in roles):
            raise invalid("請選擇核准範圍內的職務")
        details["roles"] = sorted(set(roles))
    if "role" in details and (not isinstance(details["role"], str) or details["role"] not in MANAGED_ROLES):
        raise invalid("職務超出可管理範圍")
    if kind in ACCESS_KINDS and details["resource_id"] is not None:
        details["resource_id"] = uuid(details["resource_id"], "resource_id")
    if kind == "revoke" and details.get("resource_id") is not None:
        details["resource_id"] = uuid(details["resource_id"], "resource_id")
    if "course_code" in details:
        details["course_code"] = text(details["course_code"], "course_code", 80)
    for name in ("credential_id", "delegator_id", "disclosure_id"):
        if name in details:
            details[name] = uuid(details[name], name)
    for name in ("valid_until", "review_due_at"):
        if name in details:
            expiry = timestamp(details[name], name)
            if expiry <= at:
                raise invalid(f"{name} 必須晚於生效時間")
            if kind in ACCESS_KINDS and not policy.allows(kind, details, at, expiry):
                raise invalid("職務、用途、資料分類、資源或期限不符合目前授權政策。")
            details[name] = wire(expiry)
    if "instruments" in details:
        symbols = details["instruments"]
        if not isinstance(symbols, list) or len(symbols) > 100 or any(not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol) for symbol in symbols):
            raise invalid("標的格式為市場:代號，例如 TWSE:2330")
        if kind == "conflict_disclosure" and not symbols:
            raise invalid("利益衝突必須關聯至少一個標的")
        details["instruments"] = sorted(set(symbols))
    if "period" in details and (not isinstance(details["period"], str) or not MONTH.fullmatch(details["period"])):
        raise invalid("申報月份格式為 YYYY-MM")
    return details
