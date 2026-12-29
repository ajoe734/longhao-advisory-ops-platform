"""UTF-8 synthetic artifacts and bounded, evidence-preserving comparison."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any
from uuid import uuid4

from longhao_platform.synthetic_world import AssetRecord, SyntheticWorld
from longhao_platform.types import PlatformError

FORMATS = {".txt": "text/plain", ".md": "text/markdown", ".csv": "text/csv"}
MAX_BYTES = 65_536
MAX_LINES = 1_200
MAX_CHANGES = 200
NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)*%?")
# What a reviewer must see first. A line can carry several topics.
TOPICS = {
    "direction": re.compile(r"買進|賣出|增持|減持|加碼|減碼|進場|出場|持有|看多|看空|多方|空方|方向"),
    "source": re.compile(r"來源|出處|資料時點|引用|財報|公告|https?://"),
    "risk": re.compile(r"風險|波動|下檔|停損|流動性|不確定"),
    "conclusion": re.compile(r"結論|建議|評等|目標價|估值|假設"),
}
# Synthetic formats a shared research file must not carry.
PRIVATE = {
    "身分證或居留證號": re.compile(r"(?<![A-Za-z0-9])[A-Z][A-D1289]\d{8}(?!\d)"),
    "手機號碼": re.compile(r"(?<!\d)09\d{2}[- ]?\d{3}[- ]?\d{3}(?!\d)"),
    "電子郵件": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"),
}
MEMBER_ID = "會員識別碼"


@dataclass(frozen=True)
class PrivacyRules:
    """What stops a shared research file. The de-identification policy is not decided, so a host replaces
    these formats without a code change. A known member identifier always stops the file."""

    version: str = "synthetic-format-1"
    kinds: Mapping[str, re.Pattern[str]] = field(default_factory=lambda: dict(PRIVATE))

    def to_api(self) -> dict[str, Any]:
        return {"kinds": [*self.kinds, MEMBER_ID], "policy_version": self.version, "policy_status": "pending_approval"}


def check_file(filename: str, content: str) -> str:
    if not filename.strip() or any(char in filename for char in "/\\\r\n") or not filename.isprintable():
        raise PlatformError(422, "RESEARCH_FILE_NAME_INVALID", "請提供有效檔名。")
    media_type = FORMATS.get(PurePosixPath(filename).suffix.lower())
    if media_type is None:
        raise PlatformError(422, "RESEARCH_FILE_FORMAT_INVALID", "合成編修支援 UTF-8 TXT、Markdown 或 CSV。")
    try:
        size = len(content.encode("utf-8"))
    except UnicodeError as exc:
        raise PlatformError(422, "RESEARCH_FILE_FORMAT_INVALID", "文件必須是有效的 UTF-8 文字。") from exc
    if (
        not content.strip() or size > MAX_BYTES or len(content.splitlines()) > MAX_LINES
        or any(not (char.isprintable() or char in "\r\n\t") for char in content.removeprefix("\ufeff"))
    ):
        raise PlatformError(422, "RESEARCH_FILE_INVALID", "文件須有內容，且不得超過 64 KiB 或包含非文字控制字元。")
    return media_type


def check_private(rules: PrivacyRules, parts: dict[str, str], members: frozenset[str]) -> None:
    """Name the place and the kind of data. Never repeat the data itself."""
    found = []
    for name, text in parts.items():
        for number, line in enumerate(text.splitlines(), 1):
            kinds = [kind for kind, pattern in rules.kinds.items() if pattern.search(line)]
            if any(member in line for member in members):
                kinds.append(MEMBER_ID)
            if kinds:
                found.append(f"{name}第 {number} 行：{'、'.join(kinds)}")
    if found:
        more = f"，另有 {len(found) - 10} 處" if len(found) > 10 else ""
        raise PlatformError(422, "RESEARCH_PRIVATE_CONTENT",
                            f"共用研究不可含會員個人資料。{'；'.join(found[:10])}{more}。請去識別後重新上傳，原稿不受影響。")


def save_file(world: SyntheticWorld, filename: str, content: str, customer_id: str | None = None) -> AssetRecord:
    return world.register_asset(
        filename, content=content, classification="customer_confidential" if customer_id else "research_confidential",
        customer_id=customer_id, asset_id=str(uuid4()),
    )


def evidence(world: SyntheticWorld, name: str, body: dict, customer_id: str | None = None) -> AssetRecord:
    return world.register_asset(
        name, content=json.dumps(body, ensure_ascii=False, sort_keys=True),
        classification="customer_confidential" if customer_id else "research_confidential",
        customer_id=customer_id, asset_id=str(uuid4()),
    )


def shared_asset(asset: AssetRecord | None, expected_hash: str) -> AssetRecord | None:
    if asset is None or asset.customer_id is not None or asset.classification not in {"internal", "research_confidential"}:
        return None
    raw = asset.content.encode("utf-8")
    if asset.sha256 != expected_hash or len(raw) > MAX_BYTES or sha256(raw).hexdigest() != expected_hash:
        return None
    return asset


def candidate_scope(world: SyntheticWorld, report) -> str | None:
    """Check the signed source reference and live distribution licence in M05."""
    from modules.decision.research import MEMBER_REVIEW_SCOPE, MODEL_REVIEW_SCOPE, SHARED_DISTRIBUTION_SCOPE

    tenant = report.tenant_id
    source = world.modules["M05"].repository.read(
        lambda state: state.candidates.get((tenant, report.source_candidate_id)))
    if (not source or (source.tenant_id, source.id) != (tenant, report.source_candidate_id)
            or source.superseded_by_candidate_id is not None):
        return None
    scope = report.decision_scope
    # Rejecting an intake candidate does not withdraw a separately signed report.
    # Keep the original validation, distribution licence and lineage requirements.
    if source.status != "ready" and not (
        source.status == "rejected" and source.validation_failure_codes == ["rejected"]
        and source.validated_snapshot_asset_id and scope is None
        and report.frozen_at and report.signature_id and report.status == "signed"
    ):
        return None
    origin = report.source_artifact_ref
    if scope is None:
        if (origin["kind"] not in {"research_candidate", "report"}
                or origin["system"] != source.artifact_ref["system"]
                or origin["external_id"] != source.artifact_ref["external_id"]
                or source.customer_distribution_allowed is not True
                or source.license_scope_ref != SHARED_DISTRIBUTION_SCOPE):
            return None
        kind = "research"
    else:
        kind = scope["portfolio_kind"]
        licenses = {"model": MODEL_REVIEW_SCOPE, "member": MEMBER_REVIEW_SCOPE}
        if (kind not in licenses or source.license_scope_ref != licenses[kind]
                or source.external_event_id != scope["decision_case_id"]
                or (origin["system"], origin["kind"], origin["external_id"], origin["checksum_sha256"])
                != ("pantheon", "decision_event", scope["event_id"], scope["event_sha256"])):
            return None
    return kind


def signed_assets_intact(world: SyntheticWorld, report, customer_id: str | None) -> bool | None:
    """None means an original or its digest is unavailable. False is a definite mismatch."""
    if not report.evidence_snapshot_asset_ids or report.evidence_snapshot_asset_ids != report.bundle_manifest.get("evidence_snapshot_asset_ids"):
        return False
    store = world.service("M07", "service").assets
    for key in [report.report_asset_id, *report.evidence_snapshot_asset_ids]:
        asset = world.assets.get(key)
        if asset is None:
            return None
        if (asset.asset_id != key or asset.sha256 != sha256(asset.content.encode()).hexdigest()
                or (key == report.report_asset_id and asset.sha256 != report.report_content_sha256)):
            return False
        if (report.decision_scope or {}).get("portfolio_kind") == "member":
            if not customer_id or asset.customer_id != customer_id or asset.classification != "customer_confidential":
                return False
        elif shared_asset(asset, asset.sha256) is None:
            return False
        digest = store.sha256_of(report.tenant_id, key)
        if digest is None:
            return None
        if digest != asset.sha256:
            return False
    return True


def metadata(asset: AssetRecord, filename: str) -> dict:
    return {
        "id": asset.asset_id, "filename": filename, "sha256": asset.sha256,
        "media_type": FORMATS.get(PurePosixPath(filename).suffix.lower(), "text/plain"),
        "size_bytes": len(asset.content.encode("utf-8")),
    }


def _topics(text: str) -> list[str]:
    return [name for name, pattern in TOPICS.items() if pattern.search(text)]


def _channel_lines(channel_texts: Sequence[dict[str, Any]]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for item in sorted(channel_texts, key=lambda entry: (str(entry.get("channel", "")), str(entry.get("locale", "")))):
        prefix = f"[對客訊號 {item.get('channel', '')}/{item.get('locale', '')}] "
        body_lines = str(item.get("body", "")).splitlines() or [""]
        pairs.extend((f"{prefix}{line}", line) for line in body_lines)
    return pairs


def _diff_section(
    old_pairs: list[tuple[str, str]],
    new_pairs: list[tuple[str, str]],
    rows: list[dict[str, Any]],
    *,
    before_offset: int,
    after_offset: int,
    part: str,
    csv_document: bool,
) -> None:
    old_rendered = [rendered for rendered, _ in old_pairs]
    new_rendered = [rendered for rendered, _ in new_pairs]
    for tag, a, b, c, d in SequenceMatcher(a=old_rendered, b=new_rendered).get_opcodes():
        if tag == "equal":
            continue
        for offset in range(max(b - a, d - c)):
            before_pair = old_pairs[a + offset] if a + offset < b else None
            after_pair = new_pairs[c + offset] if c + offset < d else None
            before_rendered, before_raw = before_pair if before_pair is not None else (None, "")
            after_rendered, after_raw = after_pair if after_pair is not None else (None, "")
            changed_numbers = NUMBER.findall(before_raw) != NUMBER.findall(after_raw)
            table = csv_document or any("|" in text or "\t" in text for text in (before_raw, after_raw))
            rows.append({
                "before_line": before_offset + a + offset + 1 if before_rendered is not None else None,
                "after_line": after_offset + c + offset + 1 if after_rendered is not None else None,
                "before": before_rendered,
                "after": after_rendered,
                "changed_numbers": changed_numbers,
                "classification": "table" if table else "text",
                "part": part,
                "topics": [*(["figure"] if changed_numbers else []), *_topics(before_raw + "\n" + after_raw)],
            })


def compare(
    before: AssetRecord,
    after: AssetRecord,
    *,
    before_channel_texts: Sequence[dict[str, Any]] = (),
    after_channel_texts: Sequence[dict[str, Any]] = (),
) -> dict:
    old_body = [(line, line) for line in before.content.splitlines()]
    new_body = [(line, line) for line in after.content.splitlines()]
    old_channels = _channel_lines(before_channel_texts)
    new_channels = _channel_lines(after_channel_texts)
    rows: list[dict[str, Any]] = []
    # Emit channel_texts (client signal/direction/risk) diffs first so they are
    # prioritized and never lost when body diffs exceed MAX_CHANGES (200).
    # Number channel lines strictly after body lines so body line numbers remain
    # 1-based file lines and (before_line, after_line) pairs are disjoint and unique.
    _diff_section(
        old_channels, new_channels, rows,
        before_offset=len(old_body), after_offset=len(new_body), part="signal", csv_document=False,
    )
    csv_document = any(asset.label.lower().endswith(".csv") for asset in (before, after))
    _diff_section(
        old_body, new_body, rows,
        before_offset=0, after_offset=0, part="report", csv_document=csv_document,
    )
    # Over the limit, drop plain wording before the client signal or a changed
    # figure, direction, source, risk or conclusion.
    kept = rows
    if len(rows) > MAX_CHANGES:
        chosen = sorted(range(len(rows)), key=lambda index: (
            rows[index]["part"] != "signal", not rows[index]["topics"], index))[:MAX_CHANGES]
        kept = [rows[index] for index in sorted(chosen)]
    return {
        "before_sha256": before.sha256,
        "after_sha256": after.sha256,
        "change_count": len(rows),
        "truncated": len(rows) > len(kept),
        "lines": kept,
    }
