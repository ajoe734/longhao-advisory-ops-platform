#!/usr/bin/env python3
"""Hosted Windows Edge collector and offline receipt verifier for UX5-DECISION-DEV-12.

Records a standalone evidence schema (`UX5-Decision-Windows/1`) bound separately to
the pinned product commit (`5af322fbb05a061fa95d67bbf01f0302f9c6b218`) and the tool
commit (`--tool-sha`). Completing this evidence run does not mark UX5-DECISION accepted.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

SCHEMA = "UX5-Decision-Windows/1"
EXPECTED_PRODUCT_SHA = "5af322fbb05a061fa95d67bbf01f0302f9c6b218"
EXPECTED_TENANT_ID = "3e624789-e990-5c6b-bf39-82de2afce2c8"
VIEWPORT = {"width": 1440, "height": 900}

SCOPES: dict[str, tuple[str, ...]] = {
    "s05-1-reviewable": ("S05.1.reviewable",),
    "full": (
        "S05.1.reviewable",
        "S05.1.no_todo",
        "S05.1.load_failed",
        "S05.1.event_updated",
        "S05.intake_quarantine_recovery",
        "S05.quarantine_rbac",
        "S05.1.source_conflict",
        "S05.2.source_not_found",
        "S05.2.conflict_resolved",
        "S05.2.awaiting_source",
        "S05.2.source_withdrawn",  # MUST remain last
    ),
}

VALID_STATUSES = ("passed", "failed", "not_run")
VALID_INTERACTION_TYPES = ("click", "fill", "select", "keyboard")
VALID_DEFECT_CLASSES = ("product", "operation", "environment")
WITHDRAWAL_TRIGGER_MECHANISM = "tool_serve_source_condition"

PNG_HEADER = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84"
PNG_FOOTER = b"\0\0\0\0IEND\xaeB\x60\x82"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
SAFE_IMAGE_NAME = re.compile(r"^[A-Za-z0-9._-]+\.png$")
UTC_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")


def require(ok: object, message: str) -> None:
    if not ok:
        raise ValueError(message)


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def unique_object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def decode_json(data: bytes) -> object:
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_object_pairs)


def write_json(path: Path, obj: object) -> bytes:
    raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)
    return raw


def check_regular_file(path: Path, label: str) -> bytes:
    is_junction = getattr(path, "is_junction", lambda: False)()
    require(
        not path.is_symlink() and not is_junction and path.is_file(),
        f"missing or unsafe file: {label}",
    )
    return path.read_bytes()


def check_png_bytes(raw: bytes, label: str) -> None:
    require(raw.startswith(PNG_HEADER), f"PNG is not 1440x900: {label}")
    require(raw.endswith(PNG_FOOTER), f"PNG truncated or invalid footer: {label}")


def _is_non_empty_str(value: object) -> bool:
    return isinstance(value, str) and value.strip() != ""


def has_original_id(original_ids: dict[str, object]) -> bool:
    for key in ("event_id", "case_id"):
        if _is_non_empty_str(original_ids.get(key)):
            return True
    return False


def has_original_version(original_ids: dict[str, object]) -> bool:
    for key, value in original_ids.items():
        if key.endswith("_version_id"):
            continue
        is_version_key = key == "version" or key.endswith("_version")
        if not is_version_key:
            continue
        if type(value) is int and value >= 1:
            return True
    return False


def _validate_screenshot_ref(
    ref: object,
    label: str,
    images: dict[str, str],
    referenced: set[str],
    folder: Path | None,
) -> None:
    require(isinstance(ref, dict) and set(ref) == {"file", "sha256"}, f"invalid screenshot ref: {label}")
    name = ref["file"]
    digest = ref["sha256"]
    require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe screenshot name: {label}")
    require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid screenshot sha256: {label}")
    require(name in images, f"screenshot missing from images map: {name}")
    require(images[name] == digest, f"screenshot digest mismatch in images map: {name}")
    referenced.add(name)
    if folder is not None:
        raw = check_regular_file(folder / name, name)
        check_png_bytes(raw, name)
        actual = sha256_hex(raw)
        require(actual == digest, f"screenshot digest mismatch on disk for {name}: expected {digest}, got {actual}")


def _validate_viewport_check(check: object, label: str, images: dict[str, str]) -> None:
    require(isinstance(check, dict), f"{label}: viewport check must be object")
    require(_is_non_empty_str(check.get("label")), f"{label}: viewport check missing label")
    require(check.get("in_viewport") is True, f"{label}: element not in viewport ({check.get('label')})")
    if "screenshot" in check:
        shot = check.get("screenshot")
        require(isinstance(shot, str) and SAFE_IMAGE_NAME.fullmatch(shot) and shot in images,
                f"{label}: screenshot ref invalid or missing from images: {shot}")
    vp = check.get("viewport")
    require(vp == VIEWPORT, f"{label}: viewport check must be 1440x900, got {vp}")
    box = check.get("box")
    require(isinstance(box, dict), f"{label}: viewport check missing box")
    for k in ("x", "y", "width", "height"):
        val = box.get(k)
        require(isinstance(val, (int, float)) and not isinstance(val, bool), f"{label}: invalid box.{k}")
    x, y, w, h = float(box["x"]), float(box["y"]), float(box["width"]), float(box["height"])
    require(w > 0 and h > 0, f"{label}: zero-sized bounding box")
    require(x >= -1 and y >= -1 and x + w <= VIEWPORT["width"] + 1 and y + h <= VIEWPORT["height"] + 1,
            f"{label}: bounding box outside 1440x900 viewport: {box}")


def _validate_synthetic_source_trigger(
    trigger: object,
    item_id: str,
    original_ids: dict[str, object],
) -> None:
    if trigger is None:
        return
    require(isinstance(trigger, dict), f"{item_id}: synthetic_source_trigger must be object or null")
    require(
        trigger.get("mechanism") == WITHDRAWAL_TRIGGER_MECHANISM,
        f"{item_id}: synthetic_source_trigger.mechanism must be {WITHDRAWAL_TRIGGER_MECHANISM}",
    )
    require(
        trigger.get("state") == "withdrawn",
        f"{item_id}: synthetic_source_trigger.state must be withdrawn",
    )
    event_id = trigger.get("event_id")
    require(
        _is_non_empty_str(event_id) and event_id == original_ids.get("event_id"),
        f"{item_id}: synthetic_source_trigger.event_id must match original_ids.event_id",
    )
    event_version = trigger.get("event_version")
    require(
        type(event_version) is int and event_version >= 1 and event_version == original_ids.get("event_version"),
        f"{item_id}: synthetic_source_trigger.event_version must match original_ids.event_version",
    )
    source_version = trigger.get("source_version")
    require(
        type(source_version) is int and source_version >= 1,
        f"{item_id}: synthetic_source_trigger.source_version must be positive int",
    )
    source_time = trigger.get("source_time")
    require(
        isinstance(source_time, str) and UTC_ISO_RE.fullmatch(source_time) is not None,
        f"{item_id}: synthetic_source_trigger.source_time must be UTC Z ISO string",
    )
    require(
        _is_non_empty_str(trigger.get("closure_operation")),
        f"{item_id}: synthetic_source_trigger.closure_operation missing",
    )
    require(
        _is_non_empty_str(trigger.get("note")),
        f"{item_id}: synthetic_source_trigger.note missing",
    )


def validate_item_record(
    item: object,
    expected_ids: set[str],
    images: dict[str, str],
    referenced: set[str],
    folder: Path | None,
) -> None:
    require(isinstance(item, dict), "item must be an object")
    item_id = item.get("id")
    require(_is_non_empty_str(item_id) and item_id in expected_ids, f"unexpected or missing item id: {item_id}")
    status = item.get("status")
    require(status in VALID_STATUSES, f"{item_id}: invalid status {status}")

    roles_used = item.get("roles_used")
    require(isinstance(roles_used, list) and all(_is_non_empty_str(r) for r in roles_used),
            f"{item_id}: roles_used must be list of non-empty strings")

    interactions = item.get("ui_interactions")
    require(isinstance(interactions, list), f"{item_id}: ui_interactions must be list")
    for idx, step in enumerate(interactions):
        require(
            isinstance(step, dict)
            and step.get("type") in VALID_INTERACTION_TYPES
            and _is_non_empty_str(step.get("target")),
            f"{item_id}: invalid ui_interactions[{idx}]",
        )

    assertions = item.get("assertions")
    require(isinstance(assertions, list), f"{item_id}: assertions must be list")
    for idx, a in enumerate(assertions):
        require(isinstance(a, dict), f"{item_id}: invalid assertions[{idx}]")
        require(type(a.get("passed")) is bool, f"{item_id}: assertions[{idx}].passed must be bool")
        require(a.get("source") in ("dom", "api"), f"{item_id}: assertions[{idx}].source must be dom or api")
        require(_is_non_empty_str(a.get("expected")), f"{item_id}: assertions[{idx}].expected missing")
        require("actual" in a and a.get("actual") is not None and str(a.get("actual")).strip() != "",
                f"{item_id}: assertions[{idx}].actual missing")

    viewport_checks = item.get("viewport_checks")
    require(isinstance(viewport_checks, list), f"{item_id}: viewport_checks must be list")
    for idx, vc in enumerate(viewport_checks):
        _validate_viewport_check(vc, f"{item_id}:viewport_checks[{idx}]", images)

    http_responses = item.get("http_responses")
    require(isinstance(http_responses, list), f"{item_id}: http_responses must be list")
    for idx, resp in enumerate(http_responses):
        require(isinstance(resp, dict), f"{item_id}: invalid http_responses[{idx}]")
        require(_is_non_empty_str(resp.get("method")), f"{item_id}: http_responses[{idx}].method missing")
        require(_is_non_empty_str(resp.get("path")), f"{item_id}: http_responses[{idx}].path missing")
        code = resp.get("status")
        require(type(code) is int and 100 <= code <= 599, f"{item_id}: http_responses[{idx}].status invalid")

    original_ids = item.get("original_ids")
    require(isinstance(original_ids, dict), f"{item_id}: original_ids must be object")

    trigger = item.get("synthetic_source_trigger")
    _validate_synthetic_source_trigger(trigger, item_id, original_ids)

    shots = item.get("screenshots")
    require(isinstance(shots, dict), f"{item_id}: screenshots must be object")
    for slot in ("before", "after", "failure"):
        if shots.get(slot) is not None:
            _validate_screenshot_ref(shots[slot], f"{item_id}.{slot}", images, referenced, folder)
    extras = shots.get("extra", [])
    require(isinstance(extras, list), f"{item_id}: screenshots.extra must be list")
    for idx, ref in enumerate(extras):
        _validate_screenshot_ref(ref, f"{item_id}.extra[{idx}]", images, referenced, folder)

    if status == "passed":
        require(len(roles_used) > 0, f"{item_id}: passed requires roles_used")
        require(len(interactions) > 0, f"{item_id}: passed requires ui_interactions")
        require(len(assertions) > 0 and all(a["passed"] is True for a in assertions),
                f"{item_id}: passed requires all assertions to pass")
        require(any(a["source"] == "dom" for a in assertions),
                f"{item_id}: passed requires at least one DOM assertion (API-only passed forbidden)")
        require(len(viewport_checks) > 0, f"{item_id}: passed requires viewport_checks")
        require(len(http_responses) > 0, f"{item_id}: passed requires http_responses")
        require(has_original_id(original_ids), f"{item_id}: passed requires event_id or case_id in original_ids")
        require(has_original_version(original_ids),
                f"{item_id}: passed requires integer original version in original_ids")
        require(shots.get("before") is not None and shots.get("after") is not None,
                f"{item_id}: passed requires before and after screenshots")
        if item_id == "S05.2.source_withdrawn":
            require(
                trigger is not None,
                f"{item_id}: passed requires synthetic_source_trigger",
            )
            require(
                not any(
                    "=decline" in step["target"] or "不採用並結案" in step["target"]
                    for step in interactions
                ),
                f"{item_id}: manual decline cannot substitute for source withdrawal",
            )
            require(
                any(
                    a["source"] == "dom" and ("已撤回" in str(a["actual"]) or "來源已撤銷" in str(a["actual"]))
                    for a in assertions
                ),
                f"{item_id}: passed requires DOM assertion for 已撤回 or 來源已撤銷",
            )
            has_409_action = any(
                r["method"] == "POST" and "/actions" in r["path"] and r["status"] == 409
                for r in http_responses
            )
            accepted_event_posts = sum(
                1 for r in http_responses
                if r["method"] == "POST" and r["path"] == "/api/v1/decision-events" and r["status"] == 202
            )
            require(
                has_409_action or accepted_event_posts >= 2,
                f"{item_id}: passed requires formal closure HTTP evidence (POST /actions 409 or >=2 POST decision-events 202)",
            )
        elif item_id == "S05.2.awaiting_source":
            has_200_action = any(
                r["method"] == "POST" and "/actions" in r["path"] and r["status"] == 200
                for r in http_responses
            )
            require(
                has_200_action,
                f"{item_id}: passed requires POST /actions 200 HTTP evidence",
            )
            has_utc_due_assertion = any(
                a["source"] == "api" and UTC_ISO_RE.fullmatch(str(a["actual"]).strip()) is not None
                for a in assertions
            )
            require(
                has_utc_due_assertion,
                f"{item_id}: passed requires API assertion proving UTC Z due_at",
            )
    elif status == "failed":
        require(_is_non_empty_str(item.get("first_failure_assertion")),
                f"{item_id}: failed requires first_failure_assertion")
        require(item.get("defect_classification") in VALID_DEFECT_CLASSES,
                f"{item_id}: failed requires valid defect_classification")
        require(any(shots.get(slot) is not None for slot in ("before", "after", "failure")),
                f"{item_id}: failed requires at least one screenshot")
    elif status == "not_run":
        require(_is_non_empty_str(item.get("not_run_reason")),
                f"{item_id}: not_run requires not_run_reason")
        prereqs = item.get("missing_prerequisites")
        require(isinstance(prereqs, list) and len(prereqs) > 0 and all(_is_non_empty_str(p) for p in prereqs),
                f"{item_id}: not_run requires non-empty missing_prerequisites")


def verify_receipt(
    folder: Path,
    product_sha: str,
    tool_sha: str,
    scope: str,
    expected_receipt_sha256: str,
    *,
    allow_item_failures: bool = False,
) -> dict[str, object]:
    require(scope in SCOPES, f"unknown scope: {scope}")
    require(HEX40.fullmatch(product_sha) is not None, "invalid product_sha format")
    require(product_sha == EXPECTED_PRODUCT_SHA,
            f"product_sha mismatch: expected {EXPECTED_PRODUCT_SHA}, got {product_sha}")
    require(HEX40.fullmatch(tool_sha) is not None, "invalid tool_sha format")
    require(HEX64.fullmatch(expected_receipt_sha256) is not None, "invalid receipt sha256 format")

    receipt_raw = check_regular_file(folder / "receipt.json", "receipt.json")
    actual_receipt_sha = sha256_hex(receipt_raw)
    require(actual_receipt_sha == expected_receipt_sha256,
            f"receipt.json sha256 mismatch: expected {expected_receipt_sha256}, got {actual_receipt_sha}")
    receipt = decode_json(receipt_raw)
    require(isinstance(receipt, dict), "receipt.json must be object")

    require(receipt.get("schema") == SCHEMA, f"unexpected schema: {receipt.get('schema')}")
    require(receipt.get("product_sha") == EXPECTED_PRODUCT_SHA, "receipt product_sha mismatch")
    require(receipt.get("tool_sha") == tool_sha, "receipt tool_sha mismatch")
    require(receipt.get("scope") == scope, "receipt scope mismatch")
    require(_is_non_empty_str(receipt.get("run_id")), "receipt missing run_id")
    require(_is_non_empty_str(receipt.get("attempt")), "receipt missing attempt")
    require(_is_non_empty_str(receipt.get("fixture_session_id")), "receipt missing fixture_session_id")
    require(receipt.get("decision_file") == "decision.json", "receipt decision_file must be decision.json")

    decision_raw = check_regular_file(folder / "decision.json", "decision.json")
    decision_sha = sha256_hex(decision_raw)
    require(receipt.get("decision_sha256") == decision_sha,
            f"decision.json sha256 mismatch: expected {receipt.get('decision_sha256')}, got {decision_sha}")
    decision = decode_json(decision_raw)
    require(isinstance(decision, dict), "decision.json must be object")

    for field in ("schema", "product_sha", "tool_sha", "scope", "run_id", "attempt", "fixture_session_id"):
        require(decision.get(field) == receipt.get(field),
                f"cross-run mismatch on {field}: decision={decision.get(field)} receipt={receipt.get(field)}")

    images = receipt.get("images")
    require(isinstance(images, dict), "receipt.images must be object")
    for name, digest in images.items():
        require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe image key: {name}")
        require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid image digest for {name}")

    expected_list = SCOPES[scope]
    expected_set = set(expected_list)
    items = decision.get("items")
    require(isinstance(items, list), "decision.items must be list")

    seen: set[str] = set()
    referenced: set[str] = set()
    counts = {"total": 0, "passed": 0, "failed": 0, "not_run": 0}
    for item in items:
        item_id = item.get("id") if isinstance(item, dict) else None
        require(_is_non_empty_str(item_id), f"item missing id: {item}")
        require(item_id not in seen, f"duplicate item id: {item_id}")
        seen.add(item_id)
        validate_item_record(item, expected_set, images, referenced, folder)
        counts["total"] += 1
        counts[item["status"]] += 1

    missing = [item_id for item_id in expected_list if item_id not in seen]
    require(not missing, f"missing item ids: {missing}")

    # No unreferenced or leftover PNGs allowed in the evidence directory (prevents splicing).
    actual_pngs = {p.name for p in folder.iterdir() if p.suffix.lower() == ".png"}
    extra_images_map = set(images.keys()) - referenced
    require(not extra_images_map, f"unreferenced entries in receipt.images: {sorted(extra_images_map)}")
    extra_disk_pngs = actual_pngs - referenced
    require(not extra_disk_pngs, f"unreferenced PNG files on disk: {sorted(extra_disk_pngs)}")

    require(receipt.get("counts") == counts, f"receipt counts mismatch: {receipt.get('counts')} != {counts}")
    summary = {
        "verified": True,
        "schema": SCHEMA,
        "product_sha": product_sha,
        "tool_sha": tool_sha,
        "scope": scope,
        "run_id": receipt["run_id"],
        "attempt": receipt["attempt"],
        "fixture_session_id": receipt["fixture_session_id"],
        "receipt_sha256": actual_receipt_sha,
        "decision_sha256": decision_sha,
        "images_verified": len(referenced),
        "counts": counts,
        "visual_review_required": True,
        "acceptance": "pending",
    }
    if counts["failed"] > 0 and not allow_item_failures:
        raise ValueError(f"verification found {counts['failed']} failed item(s): {json.dumps(summary, ensure_ascii=False)}")
    return summary


def sanitized_env(product_dir: Path | None = None) -> dict[str, str]:
    keep = {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
        "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA",
        "USERPROFILE", "LOCALAPPDATA", "APPDATA", "HOMEDRIVE", "HOMEPATH",
        "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "HOME",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(
        LONGHAO_ENV="test",
        LONGHAO_SYNTHETIC_PROVIDERS="true",
        LONGHAO_ALLOW_MISSING_MODULES="false",
        LONGHAO_BIND_HOST="127.0.0.1",
        LONGHAO_DECISION_SQLITE_PATH=":memory:",
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        GIT_TERMINAL_PROMPT="0",
        PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1",
    )
    if product_dir is not None:
        env["PYTHONPATH"] = os.pathsep.join(
            (str(product_dir / "apps/api/src"), str(product_dir))
        )
        env["LONGHAO_ADMIN_ROOT"] = str(product_dir / "apps/admin/dist")
    return env


def apply_withdrawn_condition(
    authority: object,
    request_obj: object,
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Write a single withdrawn SourceCondition into the in-memory synthetic authority.

    Only called inside the tool's own `_serve` process. Does not modify cases,
    databases, permissions, product files, or add HTTP routes.
    """
    require(isinstance(request_obj, dict), "withdraw request must be object")
    require(request_obj.get("tenant_id") == EXPECTED_TENANT_ID, "withdraw request tenant_id mismatch")
    require(request_obj.get("state", "withdrawn") == "withdrawn", "withdraw request state must be withdrawn")

    event_id = request_obj.get("event_id")
    require(_is_non_empty_str(event_id), "withdraw request missing event_id")
    event_version = request_obj.get("event_version")
    require(type(event_version) is int and event_version >= 1, "withdraw request event_version must be positive int")
    source_version = request_obj.get("source_version")
    require(type(source_version) is int and source_version >= 1, "withdraw request source_version must be positive int")

    portfolio = request_obj.get("portfolio")
    require(isinstance(portfolio, dict), "withdraw request portfolio must be object")
    for field in ("kind", "portfolio_ref", "owner_ref", "agent_ref"):
        require(_is_non_empty_str(portfolio.get(field)), f"withdraw request portfolio.{field} missing")
    pool_ref = portfolio.get("pool_ref")
    require(pool_ref is None or _is_non_empty_str(pool_ref), "withdraw request portfolio.pool_ref invalid")
    agent_ref_version = portfolio.get("agent_ref_version")
    require(
        agent_ref_version is None or _is_non_empty_str(agent_ref_version),
        "withdraw request portfolio.agent_ref_version invalid",
    )

    conditions = getattr(authority, "conditions", None)
    require(isinstance(conditions, dict), "source authority does not expose mutable conditions dict")

    from modules.decision.source_authority import EventKey, SourceCondition

    key = EventKey(
        tenant_id=EXPECTED_TENANT_ID,
        kind=str(portfolio["kind"]),
        portfolio_ref=str(portfolio["portfolio_ref"]),
        owner_ref=str(portfolio["owner_ref"]),
        agent_ref=str(portfolio["agent_ref"]),
        pool_ref=None if pool_ref is None else str(pool_ref),
        event_id=str(event_id),
        event_version=event_version,
        agent_ref_version=None if agent_ref_version is None else str(agent_ref_version),
    )
    current_now = now if now is not None else datetime.now(timezone.utc)
    source_time = (current_now - timedelta(seconds=5)).replace(microsecond=0)
    conditions[key] = SourceCondition(
        key=key,
        state="withdrawn",
        version=source_version,
        source_time=source_time,
    )
    return {
        "ok": True,
        "event_id": str(event_id),
        "event_version": event_version,
        "state": "withdrawn",
        "source_version": source_version,
        "source_time": source_time.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def process_source_notice_file(authority: object, trigger_path: Path, ack_path: Path) -> bool:
    if not trigger_path.is_file():
        return False
    try:
        raw = trigger_path.read_bytes()
    except OSError:
        # Tolerate transient Windows sharing/rename races and retry on the next tick.
        return False
    try:
        req = decode_json(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return False
    try:
        ack = apply_withdrawn_condition(authority, req)
    except Exception as exc:
        ack = {
            "ok": False,
            "event_id": req.get("event_id") if isinstance(req, dict) else None,
            "error": str(exc),
        }
    write_json(ack_path, ack)
    trigger_path.unlink(missing_ok=True)
    return True


def watch_source_notice_dir(authority: object, notice_dir: Path, stop_event: threading.Event) -> None:
    trigger_path = notice_dir / "withdraw-request.json"
    ack_path = notice_dir / "withdraw-ack.json"
    while not stop_event.is_set():
        process_source_notice_file(authority, trigger_path, ack_path)
        stop_event.wait(0.05)


def serve(source_notice_dir: Path | None = None) -> None:
    """Start the pinned product's synthetic workbench on 127.0.0.1:0 until stdin EOF."""
    import uvicorn

    product_dir = Path.cwd()
    sys.path.insert(0, str((product_dir / "tests/e2e/ux4_uat/windows").resolve()))
    from run_windows import build_fixture as load_workbench

    app, _, _ = load_workbench("smoke")
    stop_event = threading.Event()
    if source_notice_dir is not None:
        authority = app.state.runtime.decision_inbox.intake.source_authority
        threading.Thread(
            target=watch_source_notice_dir,
            args=(authority, source_notice_dir, stop_event),
            daemon=True,
        ).start()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))

        def stop_on_eof() -> None:
            os.read(0, 1)
            stop_event.set()
            server.should_exit = True

        threading.Thread(target=stop_on_eof, daemon=True).start()
        Path("listener.tmp").write_text(str(sock.getsockname()[1]), encoding="ascii")
        Path("listener.tmp").replace("listener.port")
        server.run(sockets=[sock])


@contextmanager
def start_fixture(
    product_dir: Path,
    tool_script: Path,
    env: dict[str, str],
    commands: dict[str, int],
    *,
    source_notice_dir: Path | None = None,
):
    listener = product_dir / "listener.port"
    listener.unlink(missing_ok=True)
    cmd = [sys.executable, "-s", "-B", str(tool_script), "_serve"]
    if source_notice_dir is not None:
        cmd.extend(["--source-notice-dir", str(source_notice_dir)])
    server = subprocess.Popen(
        cmd,
        cwd=product_dir,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 120
        while not listener.exists():
            require(
                server.poll() is None and time.monotonic() < deadline,
                "synthetic fixture failed or timed out, check product Python dependencies",
            )
            time.sleep(0.2)
        port = int(listener.read_text(encoding="ascii").strip())
        require(1024 <= port <= 65535 and server.poll() is None, "invalid listener port")
        yield f"http://127.0.0.1:{port}"
        require(server.poll() is None, "fixture exited early")
    finally:
        listener.unlink(missing_ok=True)
        (product_dir / "listener.tmp").unlink(missing_ok=True)
        if server.stdin is not None:
            try:
                server.stdin.close()
            except OSError:
                pass
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
        commands["fixture"] = server.returncode
    require(server.returncode == 0, f"fixture shutdown exited {server.returncode}")


def read_synthetic_webhook_config(product_dir: Path, env: dict[str, str]) -> tuple[str, str]:
    """Read synthetic webhook signing config from the pinned product checkout in-memory only."""
    code = (
        "import base64, json; "
        "from modules.pantheon_intake.plugin import SYNTHETIC_PANTHEON_KEY_ID, SYNTHETIC_PANTHEON_SECRET; "
        "print(json.dumps({'key_id': SYNTHETIC_PANTHEON_KEY_ID, "
        "'secret_b64': base64.b64encode(SYNTHETIC_PANTHEON_SECRET).decode('ascii')}))"
    )
    out = subprocess.check_output(
        [sys.executable, "-s", "-B", "-c", code],
        cwd=product_dir,
        env=env,
        stderr=subprocess.PIPE,
    )
    parsed = json.loads(out.decode("utf-8"))
    key_id = parsed["key_id"]
    secret_b64 = parsed["secret_b64"]
    require(_is_non_empty_str(key_id) and _is_non_empty_str(secret_b64), "missing synthetic webhook config")
    # Sanity-check valid base64 without printing it.
    require(len(base64.b64decode(secret_b64)) >= 16, "synthetic webhook secret too short")
    return key_id, secret_b64


def verify_git_checkout(repo_dir: Path, expected_sha: str, label: str, *, require_clean: bool) -> str:
    require(HEX40.fullmatch(expected_sha) is not None, f"invalid {label} sha format: {expected_sha}")
    head = subprocess.check_output(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True
    ).strip()
    require(head == expected_sha, f"{label} checkout SHA mismatch: expected {expected_sha}, got {head}")
    if require_clean:
        # Ignore untracked build artifacts (e.g. dist/, node_modules/, *.egg-info/)
        # created by pip/npm prior to execution; tracked files must remain untouched.
        status = subprocess.check_output(
            ["git", "-C", str(repo_dir), "status", "--porcelain", "--untracked-files=no"],
            text=True,
        ).strip()
        require(status == "", f"{label} checkout has modified tracked files: {status}")
    return head


def collect(args: argparse.Namespace) -> int:
    require(sys.platform == "win32", "hosted Windows Edge collection requires win32")
    require(args.scope in SCOPES, f"unknown scope: {args.scope}")
    require(args.product_sha == EXPECTED_PRODUCT_SHA,
            f"product_sha must be {EXPECTED_PRODUCT_SHA}, got {args.product_sha}")
    require(HEX40.fullmatch(args.tool_sha) is not None, f"invalid tool_sha: {args.tool_sha}")
    require(shutil.which("node") is not None, "node not found on PATH")

    product_dir = Path(args.product_dir).resolve()
    tool_dir = Path(args.tool_dir).resolve()
    output = Path(args.output).resolve()
    tool_script = Path(__file__).resolve()
    driver_script = tool_script.with_name("decision.mjs")
    require(driver_script.is_file(), f"missing driver: {driver_script}")
    require((product_dir / "apps/admin/dist/index.html").is_file(), "missing product admin dist build")
    require(not output.exists(), f"output directory already exists: {output}")

    verified_product_sha = verify_git_checkout(product_dir, EXPECTED_PRODUCT_SHA, "product", require_clean=True)
    verified_tool_sha = verify_git_checkout(tool_dir, args.tool_sha, "tool", require_clean=False)

    output.mkdir(parents=True, exist_ok=False)
    started_at = now_utc()
    fixture_session_id = str(uuid4())
    env = sanitized_env(product_dir)
    commands: dict[str, int] = {}

    webhook_key_id, webhook_secret_b64 = read_synthetic_webhook_config(product_dir, env)
    preflight = subprocess.run(
        ["node", str(driver_script), "--preflight", "--product-dir", str(product_dir)],
        cwd=product_dir,
        env=env,
        timeout=60,
    )
    commands["playwright_preflight"] = preflight.returncode
    require(preflight.returncode == 0, f"playwright preflight exited {preflight.returncode}")

    with tempfile.TemporaryDirectory(prefix="ux5-dec-ctrl-") as ctrl_tmp:
        ctrl_dir = Path(ctrl_tmp).resolve()
        with start_fixture(product_dir, tool_script, env, commands, source_notice_dir=ctrl_dir) as origin:
            payload = {
                "origin": origin,
                "output": str(output),
                "productDir": str(product_dir),
                "scope": args.scope,
                "productSha": verified_product_sha,
                "toolSha": verified_tool_sha,
                "runId": args.run_id,
                "attempt": str(args.attempt),
                "fixtureSessionId": fixture_session_id,
                "webhookKeyId": webhook_key_id,
                "webhookSecretBase64": webhook_secret_b64,
                "sourceNoticeTriggerFile": str(ctrl_dir / "withdraw-request.json"),
                "sourceNoticeAckFile": str(ctrl_dir / "withdraw-ack.json"),
            }
            proc = subprocess.run(
                ["node", str(driver_script)],
                cwd=product_dir,
                env=env,
                input=json.dumps(payload).encode("utf-8"),
                timeout=900,
            )
            commands["decision_mjs"] = proc.returncode
            require(proc.returncode in (0, 1), f"decision.mjs exited unexpectedly with {proc.returncode}")

    decision_path = output / "decision.json"
    decision_raw = check_regular_file(decision_path, "decision.json")
    decision_sha = sha256_hex(decision_raw)
    decision = decode_json(decision_raw)
    require(isinstance(decision, dict), "decision.json must be object")

    images: dict[str, str] = {}
    for entry in sorted(output.iterdir()):
        if entry.suffix.lower() == ".png":
            raw = check_regular_file(entry, entry.name)
            check_png_bytes(raw, entry.name)
            images[entry.name] = sha256_hex(raw)

    counts = {"total": 0, "passed": 0, "failed": 0, "not_run": 0}
    items_summary: list[dict[str, object]] = []
    for item in decision.get("items", []):
        counts["total"] += 1
        counts[item["status"]] += 1
        summary_entry: dict[str, object] = {
            "id": item["id"],
            "status": item["status"],
            "roles_used": item.get("roles_used", []),
            "http_statuses": [
                f"{r['method']} {r['status']}" for r in item.get("http_responses", [])
            ],
            "screenshots": [
                ref["file"]
                for slot in ("before", "after", "failure")
                for ref in ([item.get("screenshots", {}).get(slot)] if item.get("screenshots", {}).get(slot) else [])
            ] + [ref["file"] for ref in item.get("screenshots", {}).get("extra", [])],
        }
        if item.get("synthetic_source_trigger") is not None:
            summary_entry["synthetic_source_trigger"] = item["synthetic_source_trigger"]
        if item.get("first_failure_assertion") is not None:
            summary_entry["first_failure_assertion"] = item["first_failure_assertion"]
        items_summary.append(summary_entry)

    receipt = {
        "schema": SCHEMA,
        "product_sha": verified_product_sha,
        "tool_sha": verified_tool_sha,
        "scope": args.scope,
        "run_id": args.run_id,
        "attempt": str(args.attempt),
        "fixture_session_id": fixture_session_id,
        "tenant_id": EXPECTED_TENANT_ID,
        "started_at": started_at,
        "finished_at": now_utc(),
        "platform": platform.platform(),
        "browser": decision.get("browser"),
        "commands": commands,
        "decision_file": "decision.json",
        "decision_sha256": decision_sha,
        "images": images,
        "counts": counts,
        "items_summary": items_summary,
        "visual_review_required": True,
        "acceptance": "pending",
    }
    receipt_raw = write_json(output / "receipt.json", receipt)
    receipt_sha = sha256_hex(receipt_raw)
    print(f"Decision Receipt SHA-256 {receipt_sha}", flush=True)
    summary = verify_receipt(
        output,
        verified_product_sha,
        verified_tool_sha,
        args.scope,
        receipt_sha,
        allow_item_failures=True,
    )
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 1 if counts["failed"] > 0 else 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="UX5-DECISION-DEV-12 collector and verifier")
    parser.add_argument("--verify", action="store_true", help="Offline verify an existing evidence directory")
    parser.add_argument("--product-dir", default="product")
    parser.add_argument("--tool-dir", default="tool")
    parser.add_argument("--output", required=True)
    parser.add_argument("--product-sha", required=True)
    parser.add_argument("--tool-sha", required=True)
    parser.add_argument("--scope", choices=tuple(SCOPES.keys()), default="full")
    parser.add_argument("--run-id", default="local")
    parser.add_argument("--attempt", default="1")
    parser.add_argument("--sha256", help="Expected receipt.json SHA-256 (required with --verify)")
    parser.add_argument("--allow-item-failures", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else argv
    if raw_argv == ["_serve"]:
        serve()
        return 0
    if len(raw_argv) == 3 and raw_argv[0] == "_serve" and raw_argv[1] == "--source-notice-dir":
        serve(Path(raw_argv[2]).resolve())
        return 0
    args = parse_args(raw_argv)
    try:
        if args.verify:
            require(_is_non_empty_str(args.sha256), "--sha256 is required with --verify")
            summary = verify_receipt(
                Path(args.output).resolve(),
                args.product_sha,
                args.tool_sha,
                args.scope,
                args.sha256.strip(),
                allow_item_failures=args.allow_item_failures,
            )
            print(json.dumps(summary, ensure_ascii=False), flush=True)
            return 0
        return collect(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
