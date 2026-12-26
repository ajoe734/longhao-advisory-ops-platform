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
# What a reviewer must see first. A line can carry several topics.
TOPICS = {
    "direction": re.compile(r"買進|賣出|增持|減持|加碼|減碼|進場|出場|持有|看多|看空|多方|空方|方向"),
    "source": re.compile(r"來源|出處|資料時點|引用|財報|公告|https?://"),
    "risk": re.compile(r"風險|波動|下檔|停損|流動性|不確定"),
    "conclusion": re.compile(r"結論|建議|評等|目標價|估值|假設"),
}
# A shared research file must not carry a member's personal data.
PRIVATE = {
    "身分證或居留證號": re.compile(r"(?<![A-Za-z0-9])[A-Z][A-D1289]\d{8}(?!\d)"),
    "手機號碼": re.compile(r"(?<!\d)09\d{2}[- ]?\d{3}[- ]?\d{3}(?!\d)"),
    "電子郵件": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"),
}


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


def check_private(parts: dict[str, str], members: frozenset[str]) -> None:
    """Name the place and the kind of data. Never repeat the data itself."""
    found = []
    for name, text in parts.items():
        for number, line in enumerate(text.splitlines(), 1):
            kinds = [kind for kind, pattern in PRIVATE.items() if pattern.search(line)]
            if any(member in line for member in members):
                kinds.append("會員識別碼")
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


def metadata(asset: AssetRecord, filename: str) -> dict:
    return {
        "id": asset.asset_id, "filename": filename, "sha256": asset.sha256,
        "media_type": FORMATS.get(PurePosixPath(filename).suffix.lower(), "text/plain"),
        "size_bytes": len(asset.content.encode("utf-8")),
    }


def compare(before: AssetRecord, after: AssetRecord, before_signal: str | None = None, after_signal: str | None = None) -> dict:
    old, new = before.content.splitlines(), after.content.splitlines()
    rows = []
    csv_document = any(asset.label.lower().endswith(".csv") for asset in (before, after))
    for tag, a, b, c, d in SequenceMatcher(a=old, b=new).get_opcodes():
        if tag == "equal":
            continue
        for offset in range(max(b - a, d - c)):
            before_line = old[a + offset] if a + offset < b else None
            after_line = new[c + offset] if c + offset < d else None
            before_text, after_text = before_line or "", after_line or ""
            changed_numbers = NUMBER.findall(before_text) != NUMBER.findall(after_text)
            table = csv_document or any("|" in text or "\t" in text for text in (before_text, after_text))
            rows.append({
                "before_line": a + offset + 1 if before_line is not None else None,
                "after_line": c + offset + 1 if after_line is not None else None,
                "before": before_line, "after": after_line,
                "changed_numbers": changed_numbers, "classification": "table" if table else "text",
                "topics": [*(["figure"] if changed_numbers else []), *_topics(before_text + "\n" + after_text)],
            })
    # Over the limit, drop plain wording before a changed figure, direction, source, risk or conclusion.
    kept = rows
    if len(rows) > MAX_CHANGES:
        chosen = sorted(range(len(rows)), key=lambda index: (not rows[index]["topics"], index))[:MAX_CHANGES]
        kept = [rows[index] for index in sorted(chosen)]
    signal = None
    if after_signal is not None:
        signal = {
            "before": before_signal, "after": after_signal, "changed": before_signal != after_signal,
            "topics": [] if before_signal == after_signal else [
                *(["figure"] if NUMBER.findall(before_signal or "") != NUMBER.findall(after_signal) else []),
                *_topics(f"{before_signal or ''}\n{after_signal}"),
            ],
        }
    return {"before_sha256": before.sha256, "after_sha256": after.sha256, "signal": signal,
            "change_count": len(rows), "truncated": len(rows) > len(kept), "lines": kept}


def _topics(text: str) -> list[str]:
    return [name for name, pattern in TOPICS.items() if pattern.search(text)]
