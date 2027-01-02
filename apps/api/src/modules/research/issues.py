"""Return issues of one research case, folded from append-only evidence.

Every round stays on record. A new version never closes an issue. Only the side that raised it can,
and only after the issue has an answer.
"""
from __future__ import annotations

from typing import Any, Iterable
from uuid import uuid4

from longhao_platform.types import PlatformError

LABEL = "ux5-research-issues"


def fold(entries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    issues: dict[str, dict[str, Any]] = {}
    for entry in entries:
        key, kind = entry["issue_id"], entry["kind"]
        if kind == "raised":
            issues[key] = {
                "id": key, "raised_as": entry["raised_as"], "category": entry["category"],
                "description": entry["text"], "responsible_role": entry["responsible_role"],
                "version_id": entry["version_id"], "version_number": entry["version_number"], "rounds": [],
            }
        issue = issues[key]
        if kind == "returned":
            issue["responsible_role"] = entry["responsible_role"]
        issue["state"] = {"raised": "open", "returned": "open", "answered": "answered", "resolved": "resolved"}[kind]
        issue["rounds"].append({name: entry[name] for name in ("kind", "text", "version_number", "actor_id", "at")})
    return list(issues.values())


def unresolved(issues: list[dict[str, Any]], raised_as: str | None = None) -> list[dict[str, Any]]:
    return [row for row in issues if row["state"] != "resolved" and raised_as in (None, row["raised_as"])]


def needs_response(issues: Iterable[dict[str, Any]]) -> bool:
    return any(row["state"] == "open" for row in issues)


def raised(issues: list[dict[str, Any]], asked: list[dict[str, Any]], raised_as: str, version: Any) -> list[dict[str, Any]]:
    """New issues, or another round of one this side already raised."""
    own = {row["id"] for row in unresolved(issues, raised_as)}
    entries = []
    for item in asked:
        key = item.get("issue_id")
        if key is not None and key not in own:
            raise PlatformError(409, "RESEARCH_ISSUE_UNAVAILABLE", "指定的退修問題已解決或不屬於此覆核職務，請重新載入。")
        entries.append({
            "issue_id": key or str(uuid4()), "kind": "returned" if key else "raised", "raised_as": raised_as,
            "category": item["category"], "responsible_role": item["responsible_role"], "text": item["description"],
            **_where(version),
        })
    return entries


def answered(issues: list[dict[str, Any]], responses: list[dict[str, Any]], version: Any) -> list[dict[str, Any]]:
    current = {row["id"] for row in unresolved(issues)}
    if len({row["issue_id"] for row in responses}) != len(responses) or any(row["issue_id"] not in current for row in responses):
        raise PlatformError(409, "RESEARCH_ISSUE_UNAVAILABLE", "指定的退修問題已解決或不存在，請重新載入。")
    return [{"issue_id": row["issue_id"], "kind": "answered", "text": row["response"], **_where(version)} for row in responses]


def resolved(
    issues: list[dict[str, Any]], ids: list[str], raised_as: str, note: str, version: Any, *, all_required: bool,
) -> list[dict[str, Any]]:
    """Only an answered issue closes. An unrelated supplement leaves it open."""
    own = {row["id"]: row for row in unresolved(issues, raised_as)}
    if any(key not in own for key in ids):
        raise PlatformError(409, "RESEARCH_ISSUE_UNAVAILABLE", "指定的退修問題已解決或不屬於此覆核職務，請重新載入。")
    if any(own[key]["state"] != "answered" for key in ids):
        raise PlatformError(422, "RESEARCH_ISSUE_UNANSWERED", "問題尚未回覆，不能標為已解決。")
    if all_required and set(ids) != set(own):
        raise PlatformError(422, "RESEARCH_ISSUES_OPEN", "仍有未解問題，請逐項確認已解決，或再次退回同一問題。")
    return [{"issue_id": key, "kind": "resolved", "text": note, **_where(version)} for key in dict.fromkeys(ids)]


def _where(version: Any) -> dict[str, Any]:
    return {"version_id": version.id if version else None, "version_number": version.version_number if version else None}
