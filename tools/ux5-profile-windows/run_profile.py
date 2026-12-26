#!/usr/bin/env python3
"""Hosted Windows Edge collector and offline receipt verifier for UX5-PROFILE-DEV-14.

Records a standalone evidence schema (`UX5-Profile-Windows/1`) bound separately to
the pinned product commit (`8bc154624188388ec47adf48dc0da7a42c115e99`) and the tool
commit (`--tool-sha`). Completing this evidence run does not mark UX5-PROFILE accepted.
"""
from __future__ import annotations

import argparse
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
import threading
import time
from uuid import uuid4

SCHEMA = "UX5-Profile-Windows/1"
EXPECTED_PRODUCT_SHA = "8bc154624188388ec47adf48dc0da7a42c115e99"
EXPECTED_TENANT_ID = "3e624789-e990-5c6b-bf39-82de2afce2c8"
VIEWPORT = {"width": 1440, "height": 900}

SCOPES: dict[str, tuple[str, ...]] = {
    "s01-1-reviewable": ("S01.1.reviewable",),
    "full": (
        "S00.2.multi_contract",
        "S00.2.restricted_processing",
        "S00.2.stale_data",
        "S00.2.suspected_duplicate",
        "S01.1.reviewable",
        "S01.1.no_pending",
        "S01.1.unreadable_document",
        "S01.1.insufficient_permission",
        "S01.1.version_updated",
        "S01.2.pending_submit",
        "S01.2.open_request_exists",
        "S01.2.customer_returned_new_version",
        "S01.2.identity_unresolved",
        "S01.2.notification_pending",  # MUST remain last
    ),
}

VALID_STATUSES = ("passed", "failed", "not_run")
VALID_INTERACTION_TYPES = ("click", "fill", "select", "keyboard", "dialog_accept")
VALID_DEFECT_CLASSES = ("product", "operation", "environment")
WRITE_METHODS = frozenset({"POST", "PATCH", "PUT", "DELETE"})
FORBIDDEN_BROAD_TARGETS = frozenset({"main", "body", "html", "document"})
CORRECTION_PROVIDER_MECHANISM = "tool_serve_correction_adapter_mode"
CORRECTION_ADAPTER_NAME = "LocalLegendFlowCorrectionAdapter"
ALLOWED_FAILURE_MODES = (None, "timeout", "unknown")

VERSIONED_WRITE_SUFFIXES = (
    "/reviews",
    "/correction-requests",
    "/sync-investigations",
    "/resolution",
    "/decision",
    "/withdrawal",
)

CORRECTION_REQUEST_ITEMS = frozenset({
    "S01.2.pending_submit",
    "S01.2.open_request_exists",
    "S01.2.notification_pending",
})

PNG_HEADER = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84"
PNG_FOOTER = b"\0\0\0\0IEND\xaeB\x60\x82"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
SAFE_IMAGE_NAME = re.compile(r"^[A-Za-z0-9._-]+\.png$")
IF_MATCH_RE = re.compile(r'^"[1-9][0-9]*"$')


def require(ok: object, message: str) -> None:
    if not ok:
        raise ValueError(message)


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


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


def _is_broad_target(target: object) -> bool:
    if not _is_non_empty_str(target):
        return True
    return str(target).strip().lower() in FORBIDDEN_BROAD_TARGETS


def has_original_id(original_ids: dict[str, object]) -> bool:
    for key in ("customer_id", "registration_id"):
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


def is_versioned_write_path(path: str) -> bool:
    clean = path.split("?", 1)[0]
    return any(clean.endswith(suffix) for suffix in VERSIONED_WRITE_SUFFIXES)


def _validate_screenshot_ref(
    ref: object,
    label: str,
    images: dict[str, str],
    referenced: set[str],
    folder: Path | None,
) -> tuple[str, str]:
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
    return name, digest


def _validate_viewport_check(
    check: object,
    label: str,
    images: dict[str, str],
    dom_assertion_ids: set[str],
    item_shot_files: dict[str, str],
    strict_ownership: bool,
) -> None:
    require(isinstance(check, dict), f"{label}: viewport check must be object")
    vc_id = check.get("id")
    require(_is_non_empty_str(vc_id), f"{label}: viewport check missing id")
    require(_is_non_empty_str(check.get("label")), f"{label}: viewport check missing label")
    target = check.get("target")
    require(_is_non_empty_str(target), f"{label}: viewport check missing target")
    if strict_ownership:
        require(not _is_broad_target(target), f"{label}: viewport check target too broad ({target})")
    require(check.get("in_viewport") is True, f"{label}: element not in viewport ({check.get('label')})")
    shot = check.get("screenshot")
    require(
        isinstance(shot, str) and SAFE_IMAGE_NAME.fullmatch(shot) and shot in images,
        f"{label}: screenshot ref invalid or missing from images: {shot}",
    )
    shot_sha = check.get("screenshot_sha256")
    require(
        isinstance(shot_sha, str) and HEX64.fullmatch(shot_sha),
        f"{label}: viewport check missing valid screenshot_sha256 ({check.get('label')})",
    )
    require(
        images[shot] == shot_sha,
        f"{label}: viewport check screenshot digest mismatch ({shot})",
    )
    if strict_ownership:
        require(
            shot in item_shot_files,
            f"{label}: viewport check screenshot {shot} does not belong to this item",
        )
        require(
            item_shot_files[shot] == shot_sha,
            f"{label}: viewport check screenshot_sha256 mismatch for {shot}",
        )
    assertion_ids = check.get("assertion_ids")
    require(
        isinstance(assertion_ids, list) and len(assertion_ids) > 0,
        f"{label}: viewport check {vc_id} missing assertion_ids",
    )
    seen_ids: set[str] = set()
    for aid in assertion_ids:
        require(_is_non_empty_str(aid), f"{label}: viewport check {vc_id} contains invalid assertion id")
        require(aid not in seen_ids, f"{label}: viewport check {vc_id} contains duplicate assertion id {aid}")
        seen_ids.add(aid)
        if strict_ownership:
            require(
                aid in dom_assertion_ids,
                f"{label}: viewport check {vc_id} references unknown DOM assertion {aid}",
            )
    vp = check.get("viewport")
    require(vp == VIEWPORT, f"{label}: viewport check must be 1440x900, got {vp}")
    box = check.get("box")
    require(isinstance(box, dict), f"{label}: viewport check missing box")
    for k in ("x", "y", "width", "height"):
        val = box.get(k)
        require(isinstance(val, (int, float)) and not isinstance(val, bool), f"{label}: invalid box.{k}")
    x, y, w, h = float(box["x"]), float(box["y"]), float(box["width"]), float(box["height"])
    require(w > 0 and h > 0, f"{label}: zero-sized bounding box")
    require(
        x >= -1 and y >= -1 and x + w <= VIEWPORT["width"] + 1 and y + h <= VIEWPORT["height"] + 1,
        f"{label}: bounding box outside 1440x900 viewport: {box}",
    )


def _validate_dom_assertion_linkage(
    item_id: str,
    assertion: dict[str, object],
    vc_by_id: dict[str, dict[str, object]],
    item_shot_files: dict[str, str],
    images: dict[str, str],
) -> None:
    aid = str(assertion["id"])
    target = assertion.get("target")
    require(_is_non_empty_str(target), f"{item_id}: DOM assertion {aid} missing target")
    require(not _is_broad_target(target), f"{item_id}: DOM assertion {aid} target too broad ({target})")
    vc_id = assertion.get("viewport_check_id")
    require(_is_non_empty_str(vc_id), f"{item_id}: DOM assertion {aid} missing viewport_check_id")
    vc = vc_by_id.get(str(vc_id))
    require(vc is not None, f"{item_id}: DOM assertion {aid} references missing viewport_check_id {vc_id}")
    vc_aids = vc.get("assertion_ids")
    require(
        isinstance(vc_aids, list) and aid in vc_aids,
        f"{item_id}: viewport check {vc_id} does not list assertion {aid} in assertion_ids",
    )
    ref = assertion.get("screenshot")
    require(isinstance(ref, dict) and set(ref) == {"file", "sha256"}, f"{item_id}: DOM assertion {aid} missing screenshot ref")
    name = ref["file"]
    digest = ref["sha256"]
    require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"{item_id}: DOM assertion {aid} has unsafe screenshot file name")
    require(isinstance(digest, str) and HEX64.fullmatch(digest), f"{item_id}: DOM assertion {aid} has invalid screenshot sha256")
    require(
        name == vc.get("screenshot"),
        f"{item_id}: DOM assertion {aid} screenshot mismatch with viewport check {vc_id} ({name} != {vc.get('screenshot')})",
    )
    require(
        digest == vc.get("screenshot_sha256"),
        f"{item_id}: DOM assertion {aid} screenshot_sha256 mismatch with viewport check {vc_id}",
    )
    require(name in item_shot_files, f"{item_id}: DOM assertion {aid} screenshot {name} missing from item screenshots")
    require(
        item_shot_files[name] == digest,
        f"{item_id}: DOM assertion {aid} screenshot digest mismatch with item screenshots ({name})",
    )
    if name in images:
        require(
            images[name] == digest,
            f"{item_id}: DOM assertion {aid} screenshot digest mismatch in images map ({name})",
        )


def _validate_synthetic_provider_trigger(trigger: object, item_id: str) -> None:
    if trigger is None:
        return
    require(isinstance(trigger, dict), f"{item_id}: synthetic_provider_trigger must be object or null")
    require(
        trigger.get("mechanism") == CORRECTION_PROVIDER_MECHANISM,
        f"{item_id}: synthetic_provider_trigger.mechanism must be {CORRECTION_PROVIDER_MECHANISM}",
    )
    require(
        trigger.get("adapter") == CORRECTION_ADAPTER_NAME,
        f"{item_id}: synthetic_provider_trigger.adapter must be {CORRECTION_ADAPTER_NAME}",
    )
    require(
        trigger.get("failure_mode") == "timeout",
        f"{item_id}: synthetic_provider_trigger.failure_mode must be timeout",
    )
    require(
        _is_non_empty_str(trigger.get("note")),
        f"{item_id}: synthetic_provider_trigger.note missing",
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
    require(
        isinstance(roles_used, list) and all(_is_non_empty_str(r) for r in roles_used),
        f"{item_id}: roles_used must be list of non-empty strings",
    )

    interactions = item.get("ui_interactions")
    require(isinstance(interactions, list), f"{item_id}: ui_interactions must be list")
    for step in interactions:
        require(isinstance(step, dict), f"{item_id}: interaction must be object")
        require(step.get("type") in VALID_INTERACTION_TYPES, f"{item_id}: invalid interaction type {step.get('type')}")
        require(_is_non_empty_str(step.get("target")), f"{item_id}: interaction missing target")

    assertions = item.get("assertions")
    require(isinstance(assertions, list), f"{item_id}: assertions must be list")
    assertion_ids: set[str] = set()
    dom_assertions: list[dict[str, object]] = []
    dom_assertion_ids: set[str] = set()
    for a in assertions:
        require(isinstance(a, dict), f"{item_id}: assertion must be object")
        require(a.get("source") in ("dom", "api", "dialog"), f"{item_id}: invalid assertion source {a.get('source')}")
        require(_is_non_empty_str(a.get("description")), f"{item_id}: assertion missing description")
        require(isinstance(a.get("passed"), bool), f"{item_id}: assertion passed must be boolean")
        aid = a.get("id")
        require(_is_non_empty_str(aid), f"{item_id}: assertion missing id")
        require(aid not in assertion_ids, f"{item_id}: duplicate assertion id {aid}")
        assertion_ids.add(str(aid))
        if a["source"] == "dom":
            dom_assertions.append(a)
            dom_assertion_ids.add(str(aid))
        if a.get("screenshot") is not None:
            _validate_screenshot_ref(a["screenshot"], f"{item_id}.assertion[{aid}].screenshot", images, referenced, folder)

    http_responses = item.get("http_responses")
    require(isinstance(http_responses, list), f"{item_id}: http_responses must be list")
    for resp in http_responses:
        require(isinstance(resp, dict), f"{item_id}: http_response must be object")
        require(_is_non_empty_str(resp.get("method")), f"{item_id}: http_response missing method")
        require(_is_non_empty_str(resp.get("path")), f"{item_id}: http_response missing path")
        require(type(resp.get("status")) is int, f"{item_id}: http_response status must be int")

    original_ids = item.get("original_ids")
    require(isinstance(original_ids, dict), f"{item_id}: original_ids must be object")

    trigger = item.get("synthetic_provider_trigger")
    _validate_synthetic_provider_trigger(trigger, item_id)

    shots = item.get("screenshots")
    require(isinstance(shots, dict), f"{item_id}: screenshots must be object")
    item_shot_files: dict[str, str] = {}
    for slot in ("before", "after", "failure"):
        val = shots.get(slot)
        if val is not None:
            name, digest = _validate_screenshot_ref(val, f"{item_id}.{slot}", images, referenced, folder)
            item_shot_files[name] = digest
    extras = shots.get("extra", [])
    require(isinstance(extras, list), f"{item_id}: screenshots.extra must be list")
    for idx, extra in enumerate(extras):
        name, digest = _validate_screenshot_ref(extra, f"{item_id}.extra[{idx}]", images, referenced, folder)
        item_shot_files[name] = digest

    viewport_checks = item.get("viewport_checks")
    require(isinstance(viewport_checks, list), f"{item_id}: viewport_checks must be list")
    strict_ownership = status == "passed"
    vc_by_id: dict[str, dict[str, object]] = {}
    for vc in viewport_checks:
        _validate_viewport_check(vc, item_id, images, dom_assertion_ids, item_shot_files, strict_ownership)
        vc_id = str(vc["id"])
        require(vc_id not in vc_by_id, f"{item_id}: duplicate viewport check id {vc_id}")
        vc_by_id[vc_id] = vc

    if status == "passed":
        require(len(roles_used) > 0, f"{item_id}: passed requires non-empty roles_used")
        require(
            any(a["passed"] is True for a in dom_assertions),
            f"{item_id}: passed requires at least one passing DOM assertion (API-only passed forbidden)",
        )
        require(
            all(a["passed"] is True for a in assertions),
            f"{item_id}: passed cannot contain failed assertions",
        )
        require(len(viewport_checks) > 0, f"{item_id}: passed requires viewport_checks")
        for a in dom_assertions:
            _validate_dom_assertion_linkage(item_id, a, vc_by_id, item_shot_files, images)
        require(len(http_responses) > 0, f"{item_id}: passed requires http_responses")
        require(
            has_original_id(original_ids),
            f"{item_id}: passed requires customer_id or registration_id in original_ids",
        )
        require(
            has_original_version(original_ids),
            f"{item_id}: passed requires positive integer version in original_ids",
        )
        require(
            shots.get("before") is not None and shots.get("after") is not None,
            f"{item_id}: passed requires before and after screenshots",
        )
        for resp in http_responses:
            method = str(resp["method"]).upper()
            path = str(resp["path"])
            code = resp["status"]
            if method in WRITE_METHODS:
                require(
                    isinstance(resp.get("request_body"), dict),
                    f"{item_id}: UI write {method} {path} must record request_body object",
                )
                if is_versioned_write_path(path):
                    if_match = resp.get("if_match")
                    require(
                        isinstance(if_match, str) and IF_MATCH_RE.fullmatch(if_match) is not None,
                        f"{item_id}: versioned UI write {method} {path} must record strong If-Match ETag",
                    )
                if code >= 400:
                    is_expected_stale = (
                        item_id == "S01.1.version_updated"
                        and method == "POST"
                        and path.split("?", 1)[0].endswith("/reviews")
                        and code == 412
                    )
                    require(
                        is_expected_stale,
                        f"{item_id}: passed cannot have unexpected write failure {method} {path} -> {code}",
                    )
        if item_id in CORRECTION_REQUEST_ITEMS:
            corr_writes = [
                r for r in http_responses
                if str(r["method"]).upper() == "POST"
                and r["path"].split("?", 1)[0].endswith("/correction-requests")
                and r["status"] == 202
                and isinstance(r.get("request_body"), dict)
                and isinstance(r["request_body"].get("requested_fields"), list)
                and len(r["request_body"]["requested_fields"]) > 0
                and _is_non_empty_str(r["request_body"].get("reason_code"))
            ]
            require(
                len(corr_writes) > 0,
                f"{item_id}: passed requires UI POST /correction-requests -> 202 with requested_fields and reason_code",
            )
        if item_id == "S01.2.identity_unresolved":
            merge_writes = [
                r for r in http_responses
                if str(r["method"]).upper() == "POST"
                and "/customer-merges/" in r["path"]
                and r["path"].split("?", 1)[0].endswith("/decision")
            ]
            require(len(merge_writes) > 0, f"{item_id}: passed requires UI POST /customer-merges/.../decision")
            for mw in merge_writes:
                require(
                    mw["request_body"].get("decision") == "request_changes",
                    f"{item_id}: auto-merge forbidden; decision must be request_changes, got {mw['request_body'].get('decision')}",
                )
                require(mw["status"] == 200, f"{item_id}: expected 200 on request_changes decision, got {mw['status']}")
        if item_id == "S01.2.notification_pending":
            require(
                trigger is not None,
                f"{item_id}: passed requires synthetic_provider_trigger",
            )
            require(
                any(
                    a["source"] == "dom" and a["passed"] is True and "通知結果待查" in str(a.get("actual", ""))
                    for a in assertions
                ),
                f"{item_id}: passed requires DOM assertion showing 通知結果待查",
            )
    elif status == "failed":
        require(
            _is_non_empty_str(item.get("first_failure_assertion")),
            f"{item_id}: failed requires first_failure_assertion",
        )
        require(
            item.get("defect_classification") in VALID_DEFECT_CLASSES,
            f"{item_id}: failed requires valid defect_classification",
        )
        require(
            any(shots.get(slot) is not None for slot in ("before", "after", "failure")),
            f"{item_id}: failed requires at least one screenshot",
        )
    elif status == "not_run":
        require(
            _is_non_empty_str(item.get("not_run_reason")),
            f"{item_id}: not_run requires not_run_reason",
        )
        prereqs = item.get("missing_prerequisites")
        require(
            isinstance(prereqs, list) and len(prereqs) > 0 and all(_is_non_empty_str(p) for p in prereqs),
            f"{item_id}: not_run requires non-empty missing_prerequisites",
        )
        for a in dom_assertions:
            if a["passed"] is True:
                _validate_dom_assertion_linkage(item_id, a, vc_by_id, item_shot_files, images)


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
    require(
        product_sha == EXPECTED_PRODUCT_SHA,
        f"product_sha mismatch: expected {EXPECTED_PRODUCT_SHA}, got {product_sha}",
    )
    require(HEX40.fullmatch(tool_sha) is not None, "invalid tool_sha format")
    require(HEX64.fullmatch(expected_receipt_sha256) is not None, "invalid receipt sha256 format")

    receipt_raw = check_regular_file(folder / "receipt.json", "receipt.json")
    actual_receipt_sha = sha256_hex(receipt_raw)
    require(
        actual_receipt_sha == expected_receipt_sha256,
        f"receipt.json sha256 mismatch: expected {expected_receipt_sha256}, got {actual_receipt_sha}",
    )
    receipt = decode_json(receipt_raw)
    require(isinstance(receipt, dict), "receipt.json must be object")

    require(receipt.get("schema") == SCHEMA, f"unexpected schema: {receipt.get('schema')}")
    require(receipt.get("product_sha") == EXPECTED_PRODUCT_SHA, "receipt product_sha mismatch")
    require(receipt.get("tool_sha") == tool_sha, "receipt tool_sha mismatch")
    require(receipt.get("scope") == scope, "receipt scope mismatch")
    require(_is_non_empty_str(receipt.get("run_id")), "receipt missing run_id")
    require(_is_non_empty_str(receipt.get("attempt")), "receipt missing attempt")
    require(_is_non_empty_str(receipt.get("fixture_session_id")), "receipt missing fixture_session_id")
    require(receipt.get("profile_file") == "profile.json", "receipt profile_file must be profile.json")

    profile_raw = check_regular_file(folder / "profile.json", "profile.json")
    profile_sha = sha256_hex(profile_raw)
    require(
        receipt.get("profile_sha256") == profile_sha,
        f"profile.json sha256 mismatch: expected {receipt.get('profile_sha256')}, got {profile_sha}",
    )
    profile = decode_json(profile_raw)
    require(isinstance(profile, dict), "profile.json must be object")

    for field in ("schema", "product_sha", "tool_sha", "scope", "run_id", "attempt", "fixture_session_id"):
        require(
            profile.get(field) == receipt.get(field),
            f"cross-run mismatch on {field}: profile={profile.get(field)} receipt={receipt.get(field)}",
        )

    images = receipt.get("images")
    require(isinstance(images, dict), "receipt.images must be object")
    for name, digest in images.items():
        require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe image key: {name}")
        require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid image digest for {name}")
    require(profile.get("images") == images, "profile.images and receipt.images mismatch")

    expected_list = SCOPES[scope]
    expected_set = set(expected_list)
    items = profile.get("items")
    require(isinstance(items, list), "profile.items must be list")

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
        "profile_sha256": profile_sha,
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


def apply_correction_adapter_mode(adapter: object, request_obj: object) -> dict[str, object]:
    """Toggle only the synthetic external LocalLegendFlowCorrectionAdapter.failure_mode.

    Never touches M01 StoreState, repository records, permissions, or product files.
    """
    require(isinstance(request_obj, dict), "correction mode request must be object")
    require(request_obj.get("tenant_id") == EXPECTED_TENANT_ID, "correction mode request tenant_id mismatch")
    require("failure_mode" in request_obj, "correction mode request missing failure_mode")
    mode = request_obj["failure_mode"]
    require(mode in ALLOWED_FAILURE_MODES, f"unsupported failure_mode: {mode!r}")
    require(getattr(adapter, "is_fake", False) is True, "refusing to modify non-fake correction adapter")
    adapter.failure_mode = mode
    return {"ok": True, "adapter": CORRECTION_ADAPTER_NAME, "failure_mode": mode}


def process_correction_mode_file(adapter: object, trigger_path: Path, ack_path: Path) -> bool:
    if not trigger_path.is_file():
        return False
    try:
        raw = trigger_path.read_bytes()
    except OSError:
        return False
    try:
        req = decode_json(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return False
    try:
        ack = apply_correction_adapter_mode(adapter, req)
    except Exception as exc:
        ack = {"ok": False, "error": str(exc)}
    write_json(ack_path, ack)
    trigger_path.unlink(missing_ok=True)
    return True


def watch_provider_control_dir(adapter: object, control_dir: Path, stop_event: threading.Event) -> None:
    trigger_path = control_dir / "correction-mode-request.json"
    ack_path = control_dir / "correction-mode-ack.json"
    while not stop_event.is_set():
        process_correction_mode_file(adapter, trigger_path, ack_path)
        stop_event.wait(0.05)


def _register_proof(world: object, *, subject: str, display_name: str, email: str, phone: str) -> str:
    from modules.customer_identity_application.ports import VerifiedIdentity

    proof_ref = str(uuid4())
    now = datetime.now(timezone.utc)
    world.service("M01", "identity_provider").register(
        proof_ref,
        VerifiedIdentity(
            "legendflow",
            subject,
            "https://legendflow.example.invalid",
            "longhao-ops",
            now,
            now + timedelta(hours=2),
            "aal2",
            display_name,
            email,
            phone,
        ),
    )
    return proof_ref


def _seed_second_contract(seeder: object, world: object, cfg: dict[str, object], member: str, customer: str) -> str:
    from longhao_platform.synthetic_seed import SERVICE_CODE, TAX_CODE, TAX_MAPPING_VERSION, _consent, iso
    from longhao_platform.synthetic_world import latest_event

    app2 = seeder.call("cms-operator", "POST", "/applications", {
        "customer_id": customer,
        "package_version_id": cfg["package_id"],
        "intent": "new",
        "service_selections": [{
            "service_code": SERVICE_CODE,
            "offer_version": "offer-2026.11",
            "quantity": 1,
            "billing_interval": "year",
            "quoted_price": {"amount": "36000.00", "currency": "TWD"},
            "tax_mapping_version": TAX_MAPPING_VERSION,
        }],
    }).body["id"]
    esign = _consent(seeder, customer, "electronic_signing", "esign second contract")
    cur = seeder.call("cms-operator", "GET", f"/applications/{app2}")
    sess = seeder.call("contract-operator", "POST", f"/applications/{app2}/customer-signature", {
        "package_version_id": cfg["package_id"],
        "package_sha256": cfg["package_sha256"],
        "electronic_signing_consent_id": esign,
        "return_route": "application_progress",
    }, etag=cur.etag).body
    signed = seeder.asset(f"signed contract {app2}", content=f"synthetic signed {app2}", customer_id=customer)
    ver = seeder.asset(f"sig verify {app2}")
    seeder.call("signature-adapter", "POST", "/webhooks/customer-signatures", {
        "event_id": str(uuid4()),
        "provider_session_ref": sess["provider_session_ref"],
        "application_id": app2,
        "package_version_id": cfg["package_id"],
        "document_sha256": cfg["package_sha256"],
        "result": "signed",
        "signed_asset_id": signed.asset_id,
        "signed_file_sha256": signed.sha256,
        "provider_signed_at": iso(seeder.now),
        "verification_evidence_asset_id": ver.asset_id,
    }, headers=seeder.webhook_headers("m02-signature-provider", signature="valid"))
    sig2 = latest_event(world, "application.customer_signed", application_id=app2)["payload"]["customer_signature_id"]
    cur = seeder.call("cms-operator", "GET", f"/applications/{app2}")
    sub = seeder.call(member, "POST", f"/applications/{app2}/kyc-submissions", {
        "form_version": "m03-kyc-form-v1",
        "customer_signature_id": sig2,
    }, etag=cur.etag)
    kyc2 = sub.body["id"]
    ident = seeder.asset(f"{member} id2", content="synthetic id2", customer_id=customer, classification="customer_confidential")
    up = seeder.call(member, "POST", f"/kyc-submissions/{kyc2}/document-uploads", {
        "document_type": "identity_front",
        "filename_extension": "png",
        "media_type": "image/png",
        "size_bytes": 20480,
        "sha256": ident.sha256,
    }, etag=sub.etag)
    doc2 = up.body["asset_id"]
    world.tick()
    decl = _consent(seeder, customer, "suitability_declaration", "kyc decl second contract")
    sub2 = seeder.call(member, "POST", f"/kyc-submissions/{kyc2}/submit", {
        "form_version": "m03-kyc-form-v1",
        "document_ids": [doc2],
        "declaration_consent_id": decl,
        "answers": [
            {"question_id": "occupation", "answer_type": "text", "text_value": "工程師"},
            {"question_id": "identity_basis", "answer_type": "choice", "choice_codes": ["national_id"]},
        ],
    }, etag=up.etag)
    seeder.call("kyc-reviewer", "POST", f"/kyc-submissions/{kyc2}/decision", {
        "decision": "approve",
        "identity_verification_method": "manual_document_review",
        "verification_evidence_ids": [doc2],
        "reason_code": "evidence_confirmed",
        "next_review_due_at": iso(seeder.now + timedelta(days=365)),
    }, etag=sub2.etag)
    cur = seeder.call("cms-operator", "GET", f"/applications/{app2}")
    assess2 = seeder.call("suitability-reviewer", "POST", f"/applications/{app2}/suitability-assessments", {
        "kyc_submission_id": kyc2,
        "questionnaire_version": "m03-suitability-questionnaire-v1",
        "rule_version": "m03-suitability-rule-v1",
        "service_codes": [SERVICE_CODE],
        "decision": "suitable",
        "answers": [
            {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]},
            {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"},
        ],
        "conditions": [],
        "reason_code": "rule_pass",
        "next_review_due_at": iso(seeder.now + timedelta(days=180)),
    }, etag=cur.etag).body["id"]
    aml_c = _consent(seeder, customer, "aml_declaration", "aml decl second contract")
    aml_a = seeder.asset(f"{member} aml2", content="synthetic aml2", customer_id=customer, classification="aml_restricted")
    seeder.call(member, "POST", f"/applications/{app2}/aml-declarations", {
        "form_version": "aml-decl-v1",
        "declaration_consent_id": aml_c,
        "restricted_answer_asset_id": aml_a.asset_id,
        "restricted_document_ids": [ident.asset_id],
        "customer_signature_id": sig2,
    })
    scr2 = seeder.call("aml-officer", "POST", "/aml/screenings", {
        "application_id": app2,
        "customer_id": customer,
        "kyc_submission_id": kyc2,
        "screening_policy_version": "policy-v1",
        "scope": ["sanctions", "pep"],
        "restricted_identity_asset_id": ident.asset_id,
        "reason_code": "application_intake",
    }).body["id"]
    world.tick()
    res2 = seeder.asset(f"scr res {scr2}", content=f"clear {scr2}", classification="aml_restricted")
    seeder.call("aml-adapter", "POST", "/webhooks/aml-screenings", {
        "event_id": str(uuid4()),
        "screening_id": scr2,
        "provider_ref": "synthetic-watchlist:sanctions",
        "list_version": "list-2026.11",
        "screened_at": iso(seeder.now),
        "result": "clear",
        "restricted_result_asset_id": res2.asset_id,
        "result_sha256": res2.sha256,
    }, headers=seeder.webhook_headers("integration-adapter-001", epoch=True))
    clr2 = latest_event(world, "business_clearance.changed", application_id=app2)["payload"]["clearance_id"]
    cur = seeder.call("cms-operator", "GET", f"/applications/{app2}")
    acc2 = seeder.call("company-acceptor", "POST", f"/applications/{app2}/company-acceptance", {
        "decision": "accept",
        "package_version_id": cfg["package_id"],
        "customer_signature_id": sig2,
        "reason_code": "all_gates_passed",
        "kyc_submission_id": kyc2,
        "suitability_assessment_id": assess2,
        "business_clearance_id": clr2,
        "intended_effective_at": iso(seeder.now),
        "payment_condition_version": "payment-terms-2026.11",
    }, etag=cur.etag)
    c2 = acc2.body["contract_id"]
    contract2 = seeder.call("contract-operator", "GET", f"/contracts/{c2}").body
    srv = contract2["services"][0]
    inv2 = seeder.call("finance-operator", "POST", "/finance/invoices", {
        "customer_id": customer,
        "contract_id": c2,
        "invoice_date": seeder.now.date().isoformat(),
        "due_date": (seeder.now + timedelta(days=14)).date().isoformat(),
        "invoice_type": "service",
        "lines": [{
            "contract_service_id": srv["contract_service_id"],
            "service_code": srv["service_code"],
            "service_period_start": srv["service_period_start"][:10],
            "service_period_end": srv["service_period_end"][:10],
            "quantity": 1,
            "untaxed_service_amount": {"amount": "34285.71", "currency": "TWD"},
            "tax_amount": {"amount": "1714.29", "currency": "TWD"},
            "tax_code": TAX_CODE,
            "tax_mapping_version": TAX_MAPPING_VERSION,
        }],
    }).body["id"]
    pi2 = seeder.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": app2,
        "invoice_id": inv2,
        "amount": {"amount": "36000.00", "currency": "TWD"},
        "method": "card",
        "return_route": "application_progress",
    }).body["id"]
    rcpt2 = seeder.asset(f"pay rcpt {pi2}", content=f"paid {pi2}")
    seeder.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()),
        "provider_transaction_ref": f"ptx-{pi2[:8]}",
        "payment_intent_id": pi2,
        "status": "paid",
        "amount": {"amount": "36000.00", "currency": "TWD"},
        "provider_occurred_at": iso(seeder.now),
        "evidence_asset_id": rcpt2.asset_id,
    }, headers=seeder.webhook_headers("payment-provider-01"))
    world.tick()
    return c2


def build_fixture_manifest(app: object, world: object, scope: str) -> dict[str, object]:
    """Prepare external synthetic providers and HTTP-seeded customers without touching M01 StoreState."""
    from fastapi.testclient import TestClient
    from longhao_platform.synthetic_seed import Seeder, onboard_customer, seed_configuration

    proofs = {
        "reviewable": _register_proof(
            world, subject="lf-ux5-reviewable", display_name="合成核對可核客戶",
            email="reviewable@synthetic.invalid", phone="+886911770011",
        ),
        "unreadable": _register_proof(
            world, subject="lf-ux5-unreadable", display_name="合成文件不可讀客戶",
            email="unreadable@synthetic.invalid", phone="+886911770012",
        ),
        "perm": _register_proof(
            world, subject="lf-ux5-perm", display_name="合成權限核對客戶",
            email="perm@synthetic.invalid", phone="+886911770013",
        ),
        "ver_upd": _register_proof(
            world, subject="lf-ux5-ver-upd", display_name="合成改版核對客戶",
            email="verupd@synthetic.invalid", phone="+886911770014",
        ),
        "corr": _register_proof(
            world, subject="lf-ux5-corr", display_name="合成更正要求客戶",
            email="corr@synthetic.invalid", phone="+886911770015",
        ),
        "notif": _register_proof(
            world, subject="lf-ux5-notif", display_name="合成通知待查客戶",
            email="notif@synthetic.invalid", phone="+886911770016",
        ),
        "dup_a": _register_proof(
            world, subject="lf-ux5-dup-a", display_name="合成疑似重複甲",
            email="dupa@synthetic.invalid", phone="+886911770001",
        ),
        "dup_b": _register_proof(
            world, subject="lf-ux5-dup-b", display_name="合成疑似重複乙",
            email="dupb@synthetic.invalid", phone="+886911770001",
        ),
        "restricted_probe": _register_proof(
            world, subject="lf-ux5-restricted-probe", display_name="合成限制狀態探針",
            email="restricted-probe@synthetic.invalid", phone="+886911770017",
        ),
    }

    manifest: dict[str, object] = {
        "tenant_id": world.tenant_id,
        "proofs": proofs,
    }

    if scope == "full":
        with TestClient(app) as client:
            seeder = Seeder(client, world)
            restricted_cust = seeder.call("cms-operator", "POST", "/customers", {
                "external_system": "legendflow",
                "verified_identity_proof_ref": proofs["restricted_probe"],
                "display_name": "合成限制狀態探針",
            }).body["id"]
            cfg = seed_configuration(seeder)
            first = onboard_customer(seeder, cfg, "member-a", "合成多契約客戶", "+886911880001")
            c2 = _seed_second_contract(seeder, world, cfg, "member-a", first["customer_id"])
            stale_member = onboard_customer(seeder, cfg, "member-b", "合成過期核對客戶", "+886911880002")
            stale_proof = _register_proof(
                world, subject="synthetic:member-b", display_name="合成過期核對客戶",
                email="member-b@example.invalid", phone="+886911880002",
            )
            manifest["restricted_probe"] = {
                "customer_id": restricted_cust,
                "display_name": "合成限制狀態探針",
            }
            manifest["multi_contract"] = {
                "customer_id": first["customer_id"],
                "display_name": "合成多契約客戶",
                "contract_ids": [first["contract_id"], c2],
            }
            manifest["stale_data"] = {
                "customer_id": stale_member["customer_id"],
                "display_name": "合成過期核對客戶",
                "proof_ref": stale_proof,
            }

    return manifest


def serve(scope: str, control_dir: Path, manifest_out: Path) -> None:
    """Start the pinned product runtime on 127.0.0.1:0 until stdin EOF."""
    import uvicorn
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_world import existing_world

    runtime = PlatformRuntime.bootstrap()
    app = create_app(runtime)
    world = existing_world(runtime)
    require(
        runtime.config.environment == "test"
        and runtime.config.synthetic_providers
        and world is not None
        and world.tenant_id == EXPECTED_TENANT_ID,
        "synthetic test runtime required",
    )
    adapter = world.service("M01", "correction_adapter")
    require(adapter is not None and getattr(adapter, "is_fake", False) is True, "fake correction adapter required")

    manifest = build_fixture_manifest(app, world, scope)
    write_json(manifest_out, manifest)

    stop_event = threading.Event()
    threading.Thread(
        target=watch_provider_control_dir,
        args=(adapter, control_dir, stop_event),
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
    scope: str,
    control_dir: Path,
    manifest_path: Path,
):
    listener = product_dir / "listener.port"
    listener.unlink(missing_ok=True)
    manifest_path.unlink(missing_ok=True)
    cmd = [
        sys.executable, "-s", "-B", str(tool_script), "_serve",
        "--scope", scope,
        "--provider-control-dir", str(control_dir),
        "--manifest-out", str(manifest_path),
    ]
    server = subprocess.Popen(
        cmd,
        cwd=product_dir,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 180
        while not (listener.exists() and manifest_path.exists()):
            if server.poll() is not None:
                err = server.stderr.read().decode("utf-8", errors="replace") if server.stderr else ""
                raise ValueError(f"synthetic fixture exited early ({server.returncode}): {err[-1200:]}")
            require(
                time.monotonic() < deadline,
                "synthetic fixture timed out waiting for listener.port and fixture-manifest.json",
            )
            time.sleep(0.2)
        port = int(listener.read_text(encoding="ascii").strip())
        require(1024 <= port <= 65535 and server.poll() is None, "invalid listener port")
        manifest = decode_json(manifest_path.read_bytes())
        require(isinstance(manifest, dict), "fixture-manifest.json must be object")
        yield f"http://127.0.0.1:{port}", manifest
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
        if server.stderr is not None:
            server.stderr.close()
        commands["fixture"] = server.returncode
    require(server.returncode == 0, f"fixture shutdown exited {server.returncode}")


def verify_git_checkout(repo_dir: Path, expected_sha: str, label: str, *, require_clean: bool) -> str:
    require(HEX40.fullmatch(expected_sha) is not None, f"invalid {label} sha format: {expected_sha}")
    head = subprocess.check_output(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"], text=True
    ).strip()
    require(head == expected_sha, f"{label} checkout SHA mismatch: expected {expected_sha}, got {head}")
    if require_clean:
        status = subprocess.check_output(
            ["git", "-C", str(repo_dir), "status", "--porcelain", "--untracked-files=no"],
            text=True,
        ).strip()
        require(status == "", f"{label} checkout has modified tracked files: {status}")
    return head


def build_and_write_receipt(
    output: Path,
    *,
    verified_product_sha: str,
    verified_tool_sha: str,
    scope: str,
    run_id: str,
    attempt: str,
    fixture_session_id: str,
    started_at: str,
    commands: dict[str, int],
) -> tuple[str, dict[str, object], dict[str, int]]:
    profile_path = output / "profile.json"
    require(profile_path.is_file(), f"profile.json missing (driver exit {commands.get('driver')})")
    profile_raw = check_regular_file(profile_path, "profile.json")
    profile_sha = sha256_hex(profile_raw)
    profile = decode_json(profile_raw)
    require(isinstance(profile, dict), "profile.json must be object")

    images: dict[str, str] = {}
    for entry in sorted(output.iterdir()):
        if entry.suffix.lower() == ".png":
            raw = check_regular_file(entry, entry.name)
            check_png_bytes(raw, entry.name)
            images[entry.name] = sha256_hex(raw)

    counts = {"total": 0, "passed": 0, "failed": 0, "not_run": 0}
    items_summary: list[dict[str, object]] = []
    for item in profile.get("items", []):
        if not isinstance(item, dict):
            continue
        status = item.get("status")
        counts["total"] += 1
        if status in counts and status != "total":
            counts[str(status)] += 1
        shots = item.get("screenshots") if isinstance(item.get("screenshots"), dict) else {}
        summary_entry: dict[str, object] = {
            "id": item.get("id"),
            "status": status,
            "roles_used": item.get("roles_used", []),
            "http_statuses": [
                f"{r.get('method')} {r.get('path')} -> {r.get('status')}"
                for r in item.get("http_responses", [])
                if isinstance(r, dict)
            ],
            "screenshots": [
                ref["file"]
                for slot in ("before", "after", "failure")
                for ref in ([shots.get(slot)] if isinstance(shots.get(slot), dict) and "file" in shots.get(slot) else [])
            ] + [
                ref["file"]
                for ref in (shots.get("extra") if isinstance(shots.get("extra"), list) else [])
                if isinstance(ref, dict) and "file" in ref
            ],
        }
        if item.get("synthetic_provider_trigger") is not None:
            summary_entry["synthetic_provider_trigger"] = item["synthetic_provider_trigger"]
        if item.get("first_failure_assertion") is not None:
            summary_entry["first_failure_assertion"] = item["first_failure_assertion"]
        if item.get("not_run_reason") is not None:
            summary_entry["not_run_reason"] = item["not_run_reason"]
        items_summary.append(summary_entry)

    receipt: dict[str, object] = {
        "schema": SCHEMA,
        "product_sha": verified_product_sha,
        "tool_sha": verified_tool_sha,
        "scope": scope,
        "run_id": run_id,
        "attempt": str(attempt),
        "fixture_session_id": fixture_session_id,
        "tenant_id": EXPECTED_TENANT_ID,
        "started_at": started_at,
        "finished_at": now_utc(),
        "platform": platform.platform(),
        "browser": profile.get("browser"),
        "commands": commands,
        "profile_file": "profile.json",
        "profile_sha256": profile_sha,
        "images": images,
        "counts": counts,
        "items_summary": items_summary,
        "visual_review_required": True,
        "acceptance": "pending",
    }
    receipt_raw = write_json(output / "receipt.json", receipt)
    receipt_sha = sha256_hex(receipt_raw)
    return receipt_sha, receipt, counts


def collect(args: argparse.Namespace) -> int:
    require(sys.platform == "win32", "hosted Windows Edge collection requires win32")
    require(args.scope in SCOPES, f"unknown scope: {args.scope}")
    require(
        args.product_sha == EXPECTED_PRODUCT_SHA,
        f"product_sha must be {EXPECTED_PRODUCT_SHA}, got {args.product_sha}",
    )
    require(HEX40.fullmatch(args.tool_sha) is not None, f"invalid tool_sha: {args.tool_sha}")
    require(shutil.which("node") is not None, "node not found on PATH")

    product_dir = Path(args.product_dir).resolve()
    tool_dir = Path(args.tool_dir).resolve()
    output = Path(args.output).resolve()
    tool_script = Path(__file__).resolve()
    driver_script = tool_script.with_name("profile.mjs")
    require(driver_script.is_file(), f"missing driver: {driver_script}")
    require((product_dir / "apps/admin/dist/index.html").is_file(), "missing product admin dist build")
    require(not output.exists(), f"output directory already exists: {output}")

    verified_product_sha = verify_git_checkout(product_dir, EXPECTED_PRODUCT_SHA, "product", require_clean=True)
    verified_tool_sha = verify_git_checkout(tool_dir, args.tool_sha, "tool", require_clean=False)

    output.mkdir(parents=True, exist_ok=False)
    control_dir = output.parent / "provider-control"
    control_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = control_dir / "fixture-manifest.json"
    started_at = now_utc()
    fixture_session_id = str(uuid4())
    env = sanitized_env(product_dir)
    commands: dict[str, int] = {}

    preflight = subprocess.run(
        ["node", str(driver_script), "--preflight", "--product-dir", str(product_dir)],
        cwd=tool_dir,
        env=env,
        check=False,
    )
    commands["preflight"] = preflight.returncode
    require(preflight.returncode == 0, f"node preflight failed with exit {preflight.returncode}")

    with start_fixture(
        product_dir,
        tool_script,
        env,
        commands,
        scope=args.scope,
        control_dir=control_dir,
        manifest_path=manifest_path,
    ) as (origin, manifest):
        config = {
            "origin": origin,
            "productDir": str(product_dir),
            "output": str(output),
            "productSha": verified_product_sha,
            "toolSha": verified_tool_sha,
            "scope": args.scope,
            "runId": args.run_id,
            "attempt": str(args.attempt),
            "fixtureSessionId": fixture_session_id,
            "providerControlDir": str(control_dir),
            "manifest": manifest,
        }
        proc = subprocess.run(
            ["node", str(driver_script)],
            input=json.dumps(config).encode("utf-8"),
            cwd=tool_dir,
            env=env,
            check=False,
        )
        commands["driver"] = proc.returncode

    receipt_sha, _receipt, counts = build_and_write_receipt(
        output,
        verified_product_sha=verified_product_sha,
        verified_tool_sha=verified_tool_sha,
        scope=args.scope,
        run_id=args.run_id,
        attempt=str(args.attempt),
        fixture_session_id=fixture_session_id,
        started_at=started_at,
        commands=commands,
    )
    print(f"Profile Receipt SHA-256 {receipt_sha}", flush=True)
    try:
        summary = verify_receipt(
            output,
            verified_product_sha,
            verified_tool_sha,
            args.scope,
            receipt_sha,
            allow_item_failures=True,
        )
        print(json.dumps(summary, ensure_ascii=False), flush=True)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 2
    if counts["failed"] > 0 or commands.get("driver") == 1:
        return 1
    if commands.get("driver") not in (0, 1):
        return 2
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="UX5-PROFILE-DEV-14 collector and verifier")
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
    if raw_argv and raw_argv[0] == "_serve":
        serve_parser = argparse.ArgumentParser(add_help=False)
        serve_parser.add_argument("--scope", choices=tuple(SCOPES.keys()), required=True)
        serve_parser.add_argument("--provider-control-dir", required=True)
        serve_parser.add_argument("--manifest-out", required=True)
        ns = serve_parser.parse_args(raw_argv[1:])
        serve(ns.scope, Path(ns.provider_control_dir).resolve(), Path(ns.manifest_out).resolve())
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
