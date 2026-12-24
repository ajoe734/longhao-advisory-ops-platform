"""UTF-8 synthetic artifacts and bounded, evidence-preserving comparison."""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import PurePosixPath
from uuid import uuid4

from longhao_platform.synthetic_world import AssetRecord, SyntheticWorld
from longhao_platform.types import PlatformError

FORMATS = {".txt": "text/plain", ".md": "text/markdown", ".csv": "text/csv"}
MAX_BYTES = 65_536
MAX_LINES = 1_200
MAX_CHANGES = 200
NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)*%?")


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


def metadata(asset: AssetRecord, filename: str) -> dict:
    return {
        "id": asset.asset_id, "filename": filename, "sha256": asset.sha256,
        "media_type": FORMATS.get(PurePosixPath(filename).suffix.lower(), "text/plain"),
        "size_bytes": len(asset.content.encode("utf-8")),
    }


def compare(before: AssetRecord, after: AssetRecord) -> dict:
    old, new = before.content.splitlines(), after.content.splitlines()
    rows = []
    changed_count = 0
    csv_document = any(asset.label.lower().endswith(".csv") for asset in (before, after))
    for tag, a, b, c, d in SequenceMatcher(a=old, b=new).get_opcodes():
        if tag == "equal":
            continue
        for offset in range(max(b - a, d - c)):
            changed_count += 1
            if len(rows) >= MAX_CHANGES:
                continue
            before_line = old[a + offset] if a + offset < b else None
            after_line = new[c + offset] if c + offset < d else None
            before_text, after_text = before_line or "", after_line or ""
            changed_numbers = NUMBER.findall(before_text) != NUMBER.findall(after_text)
            table = csv_document or any("|" in text or "\t" in text for text in (before_text, after_text))
            classification = "table" if table else "text"
            rows.append({
                "before_line": a + offset + 1 if before_line is not None else None,
                "after_line": c + offset + 1 if after_line is not None else None,
                "before": before_line, "after": after_line,
                "changed_numbers": changed_numbers, "classification": classification,
            })
    return {"before_sha256": before.sha256, "after_sha256": after.sha256,
            "change_count": changed_count, "truncated": changed_count > len(rows), "lines": rows}
