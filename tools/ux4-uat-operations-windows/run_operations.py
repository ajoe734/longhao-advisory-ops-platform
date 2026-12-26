"""Run and verify UX4-UAT UC-01..UC-07 UI operations on hosted Windows Edge.

Uses the pinned UX4-UAT tool checkout (6d0f8743...) and product commit
(7253c900...) without modifying any pinned files. Writes its own closed
receipt schema (`UX4-UAT-Operations-Windows/1`) and never impersonates
`UX4-UAT-Edge/2` or grants UX4-UAT acceptance.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time
import tomllib

SCHEMA = "UX4-UAT-Operations-Windows/1"
EXPECTED_PRODUCT_SHA = "7253c90065bbc2c5591360c4e25bb14255fe3efa"
EXPECTED_TOOL_SHA = "6d0f8743eeb086827dec7559f3f8f829a19edeec"
EXPECTED_UAT_PR = 120
TOTAL_MANUAL_MATRIX_ITEMS = 159
TOTAL_PROTOTYPE_NAV_ITEMS = 231
README_REL_PATH = "tools/ux4-uat-operations-windows/README.md"

STATES = ("entry", "normal", "exception", "return", "recovered")
SCOPES: dict[str, tuple[str, ...]] = {
    "uc01": tuple(f"UC-01.{state}" for state in STATES),
    "uc01-uc07": tuple(
        f"UC-{uc:02}.{state}" for uc in range(1, 8) for state in STATES
    ),
}
SETUP_COMMANDS = (
    "node",
    "npm",
    "product",
    "archive",
    "venv",
    "dependencies",
    "admin",
    "build",
    "fixture",
    "browser",
)
VALID_STATUSES = ("passed", "failed", "not_run")
VALID_INTERACTION_TYPES = (
    "click",
    "fill",
    "select",
    "keyboard",
    "file_upload",
    "dialog",
)
VALID_DEFECT_CLASSES = ("product", "operation", "environment")
PNG_HEADER = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84"
PNG_FOOTER = b"\0\0\0\0IEND\xaeB\x60\x82"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
SAFE_IMAGE_NAME = re.compile(r"^[A-Za-z0-9._-]+\.png$")


@dataclass(frozen=True)
class BatchConfig:
    task_id: str
    description: str
    scopes: dict[str, tuple[str, ...]]
    full_scope: str
    operations_mjs: Path
    readme_rel_path: str
    item_id_pattern: str
    sibling_readme_rel_paths: tuple[str, ...] = ()


DEV7_CONFIG = BatchConfig(
    task_id="UX4-UAT-DEV-7",
    description=__doc__ or "",
    scopes=SCOPES,
    full_scope="uc01-uc07",
    operations_mjs=Path(__file__).resolve().with_name("operations.mjs"),
    readme_rel_path=README_REL_PATH,
    item_id_pattern=r"UC-0[1-7]\.(?:entry|normal|exception|return|recovered)",
    sibling_readme_rel_paths=("tools/ux4-uat-operations-uc08-14/README.md",),
)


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


def check_loopback(origin: object) -> str:
    require(isinstance(origin, str), "invalid loopback origin")
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", origin)
    require(match and 1024 <= int(match[1]) <= 65535, "invalid loopback origin")
    return origin


def check_regular_file(path: Path, name: str) -> bytes:
    is_junction = getattr(path, "is_junction", lambda: False)()
    require(
        not path.is_symlink() and not is_junction and path.is_file(),
        f"missing or unsafe file: {name}",
    )
    return path.read_bytes()


def check_sha_binding(candidate_sha: str, product_sha: str, uat_pr: int) -> None:
    require(HEX40.fullmatch(candidate_sha) is not None, "invalid candidate_sha format")
    require(HEX40.fullmatch(product_sha) is not None, "invalid product_sha format")
    require(
        candidate_sha == EXPECTED_TOOL_SHA,
        f"candidate_sha mismatch: expected {EXPECTED_TOOL_SHA}, got {candidate_sha}",
    )
    require(
        product_sha == EXPECTED_PRODUCT_SHA,
        f"product_sha mismatch: expected {EXPECTED_PRODUCT_SHA}, got {product_sha}",
    )
    require(
        uat_pr == EXPECTED_UAT_PR,
        f"uat_pr mismatch: expected {EXPECTED_UAT_PR}, got {uat_pr}",
    )


def _check_non_empty_str(value: object, label: str) -> str:
    require(isinstance(value, str) and value.strip() != "", f"missing/empty {label}")
    return value


def _has_original_version(original_ids: dict[str, object]) -> bool:
    for key, value in original_ids.items():
        is_version_key = (
            key == "version"
            or key.endswith("_version")
            or key.endswith("_version_number")
        )
        if not is_version_key:
            continue
        if type(value) is int and value >= 1:
            return True
        if isinstance(value, str) and value.strip() != "":
            return True
    return False


def _check_screenshot_ref(
    ref: object, label: str, images: dict[str, str], folder: Path | None
) -> str:
    require(isinstance(ref, dict) and set(ref) == {"file", "sha256"}, f"invalid screenshot ref: {label}")
    name = ref["file"]
    digest = ref["sha256"]
    require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe screenshot name: {label}")
    require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid screenshot sha256: {label}")
    require(name in images, f"screenshot missing from images map: {name}")
    require(images[name] == digest, f"screenshot digest mismatch in images map: {name}")
    if folder is not None:
        png = check_regular_file(folder / name, name)
        require(sha256_hex(png) == digest, f"screenshot file sha256 mismatch: {name}")
    return name


def _validate_item(
    item: object,
    expected_ids: set[str],
    images: dict[str, str],
    folder: Path | None,
) -> tuple[str, str]:
    require(isinstance(item, dict), "item must be an object")
    item_id = _check_non_empty_str(item.get("id"), "item.id")
    require(item_id in expected_ids, f"unexpected item id: {item_id}")
    status = item.get("status")
    require(status in VALID_STATUSES, f"invalid item status for {item_id}: {status!r}")

    for field in ("frame", "role", "action", "expected", "start_ref"):
        _check_non_empty_str(item.get(field), f"{item_id}.{field}")

    ui_interactions = item.get("ui_interactions")
    require(isinstance(ui_interactions, list), f"{item_id}.ui_interactions must be a list")
    for idx, step in enumerate(ui_interactions):
        require(isinstance(step, dict), f"{item_id}.ui_interactions[{idx}] must be an object")
        require(
            step.get("type") in VALID_INTERACTION_TYPES,
            f"{item_id}.ui_interactions[{idx}].type invalid: {step.get('type')!r}",
        )
        _check_non_empty_str(step.get("target"), f"{item_id}.ui_interactions[{idx}].target")

    assertions = item.get("assertions")
    require(isinstance(assertions, list), f"{item_id}.assertions must be a list")
    for idx, check in enumerate(assertions):
        require(isinstance(check, dict), f"{item_id}.assertions[{idx}] must be an object")
        _check_non_empty_str(check.get("check"), f"{item_id}.assertions[{idx}].check")
        require(isinstance(check.get("passed"), bool), f"{item_id}.assertions[{idx}].passed must be bool")
        require("expected" in check and "actual" in check, f"{item_id}.assertions[{idx}] missing expected/actual")

    http_responses = item.get("http_responses")
    require(isinstance(http_responses, list), f"{item_id}.http_responses must be a list")
    for idx, resp in enumerate(http_responses):
        require(isinstance(resp, dict), f"{item_id}.http_responses[{idx}] must be an object")
        _check_non_empty_str(resp.get("method"), f"{item_id}.http_responses[{idx}].method")
        path = _check_non_empty_str(resp.get("path"), f"{item_id}.http_responses[{idx}].path")
        require("?" not in path and "#" not in path, f"{item_id}.http_responses[{idx}].path must omit query/fragment")
        require(type(resp.get("status")) is int and 100 <= resp["status"] <= 599,
                f"{item_id}.http_responses[{idx}].status invalid")
        if "expected" in resp:
            require(isinstance(resp["expected"], bool), f"{item_id}.http_responses[{idx}].expected must be bool")
        if "if_match" in resp:
            require(
                resp["if_match"] is None or isinstance(resp["if_match"], str),
                f"{item_id}.http_responses[{idx}].if_match must be str or null",
            )

    original_ids = item.get("original_ids")
    require(isinstance(original_ids, dict), f"{item_id}.original_ids must be an object")

    screenshots = item.get("screenshots")
    require(isinstance(screenshots, dict), f"{item_id}.screenshots must be an object")
    for slot in ("before", "after", "failure"):
        if screenshots.get(slot) is not None:
            _check_screenshot_ref(screenshots[slot], f"{item_id}.screenshots.{slot}", images, folder)
    extras = screenshots.get("extra", [])
    require(isinstance(extras, list), f"{item_id}.screenshots.extra must be a list")
    for idx, extra in enumerate(extras):
        _check_screenshot_ref(extra, f"{item_id}.screenshots.extra[{idx}]", images, folder)

    roles_used = item.get("roles_used")
    require(
        isinstance(roles_used, list) and all(isinstance(r, str) and r.strip() for r in roles_used),
        f"{item_id}.roles_used must be list of non-empty strings",
    )

    if status == "passed":
        require(len(ui_interactions) >= 1, f"{item_id}: passed item requires real UI interaction")
        require(len(assertions) >= 1, f"{item_id}: passed item requires at least one assertion")
        require(all(a["passed"] is True for a in assertions), f"{item_id}: passed item has failing assertion")
        require(len(http_responses) >= 1, f"{item_id}: passed item requires observed HTTP status")
        unexpected_4xx = [
            r for r in http_responses
            if 400 <= r["status"] < 500 and r.get("expected") is not True
        ]
        require(
            not unexpected_4xx,
            f"{item_id}: passed item has unexpected 4xx HTTP response: "
            f"{unexpected_4xx[0]['method']} {unexpected_4xx[0]['path']} -> {unexpected_4xx[0]['status']}"
            if unexpected_4xx else "",
        )
        require(len(original_ids) >= 1, f"{item_id}: passed item requires original_ids")
        require(
            _has_original_version(original_ids),
            f"{item_id}: passed item original_ids requires a non-empty original version (version / *_version / *_version_number)",
        )
        require(len(roles_used) >= 1, f"{item_id}: passed item requires roles_used")
        require(screenshots.get("before") is not None, f"{item_id}: passed item missing before screenshot")
        require(screenshots.get("after") is not None, f"{item_id}: passed item missing after screenshot")
    elif status == "failed":
        _check_non_empty_str(item.get("first_failure_assertion"), f"{item_id}.first_failure_assertion")
        defect_class = item.get("defect_classification")
        require(
            defect_class in VALID_DEFECT_CLASSES,
            f"{item_id}.defect_classification invalid: {defect_class!r}",
        )
        has_shot = any(screenshots.get(slot) is not None for slot in ("before", "after", "failure"))
        require(has_shot, f"{item_id}: failed item requires at least one screenshot")
        if defect_class == "product":
            _check_non_empty_str(item.get("product_card"), f"{item_id}.product_card")
    elif status == "not_run":
        _check_non_empty_str(item.get("not_run_reason"), f"{item_id}.not_run_reason")
        missing = item.get("missing_prerequisites")
        require(
            isinstance(missing, list) and len(missing) >= 1 and all(isinstance(m, str) and m.strip() for m in missing),
            f"{item_id}.missing_prerequisites must be a non-empty list of strings",
        )

    return item_id, status


def validate_operations_data(
    ops: object,
    *,
    expected_ids: tuple[str, ...],
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    folder: Path | None = None,
) -> dict[str, object]:
    require(isinstance(ops, dict), "operations.json must be an object")
    require(ops.get("schema") == SCHEMA, f"unexpected operations schema: {ops.get('schema')!r}")
    require(ops.get("product_sha") == product_sha, "operations product_sha mismatch")
    require(ops.get("tool_sha") == candidate_sha, "operations tool_sha mismatch")
    require(ops.get("uat_pr") == uat_pr, "operations uat_pr mismatch")
    check_loopback(ops.get("origin"))
    require(ops.get("platform") == "win32", "operations platform must be win32")
    require(ops.get("channel") == "msedge", "operations channel must be msedge")
    require(ops.get("viewport") == [1440, 900], "operations viewport must be [1440, 900]")
    require(
        isinstance(ops.get("edge"), str) and re.fullmatch(r"[1-9]\d*\.\d+\.\d+\.\d+", ops["edge"]),
        "invalid Edge version in operations.json",
    )
    require(
        ops.get("ready") == {"environment": "test", "provider_mode": "synthetic", "loaded_modules": 14},
        "invalid readiness metadata in operations.json",
    )
    require(
        isinstance(ops.get("records_sha256"), str) and HEX64.fullmatch(ops["records_sha256"]),
        "invalid records_sha256 in operations.json",
    )
    require(ops.get("outcome") == "finished", f"operations outcome incomplete: {ops.get('outcome')!r}")

    images = ops.get("images")
    require(isinstance(images, dict), "operations.images must be an object")
    for name, digest in images.items():
        require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe image filename: {name!r}")
        require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid image digest for {name}")
        if folder is not None:
            png = check_regular_file(folder / name, name)
            require(sha256_hex(png) == digest, f"image sha256 mismatch: {name}")
            require(
                len(png) > 100 and png.startswith(PNG_HEADER) and png.endswith(PNG_FOOTER),
                f"invalid 1440x900 PNG: {name}",
            )

    items = ops.get("items")
    require(isinstance(items, list), "operations.items must be a list")
    expected_set = set(expected_ids)
    seen: dict[str, str] = {}
    for entry in items:
        item_id, status = _validate_item(entry, expected_set, images, folder)
        require(item_id not in seen, f"duplicate item id: {item_id}")
        seen[item_id] = status

    missing_ids = [item_id for item_id in expected_ids if item_id not in seen]
    require(not missing_ids, f"missing item ids: {missing_ids}")

    counts = {
        "total": len(expected_ids),
        "passed": sum(1 for s in seen.values() if s == "passed"),
        "failed": sum(1 for s in seen.values() if s == "failed"),
        "not_run": sum(1 for s in seen.values() if s == "not_run"),
        "remaining_manual_matrix_not_run": TOTAL_MANUAL_MATRIX_ITEMS - len(expected_ids),
        "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS,
    }
    return {
        "item_statuses": {item_id: seen[item_id] for item_id in expected_ids},
        "summary": counts,
        "images": images,
    }


def verify_bundle(
    folder: Path,
    receipt_sha256: str,
    *,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str,
    allow_item_failures: bool = False,
    config: BatchConfig = DEV7_CONFIG,
) -> dict[str, object]:
    check_sha_binding(candidate_sha, product_sha, uat_pr)
    require(scope in config.scopes, f"unknown scope: {scope}")
    require(HEX64.fullmatch(receipt_sha256) is not None, "invalid receipt sha256")
    require(folder.is_dir(), f"evidence folder not found: {folder}")

    receipt_raw = check_regular_file(folder / "operations-receipt.json", "operations-receipt.json")
    require(sha256_hex(receipt_raw) == receipt_sha256, "operations-receipt.json sha256 mismatch")
    receipt = decode_json(receipt_raw)
    require(isinstance(receipt, dict), "operations-receipt.json must be an object")

    expected_keys = {
        "schema",
        "uat_pr",
        "product_sha",
        "tool_sha",
        "runner_sha",
        "scope",
        "expected_ids",
        "matrix_sha256",
        "records_sha256",
        "operations_sha256",
        "system",
        "windows",
        "python",
        "node",
        "edge",
        "origin",
        "started_utc",
        "ended_utc",
        "stage",
        "commands",
        "summary",
        "item_statuses",
        "visual_review_required",
        "acceptance",
    }
    require(set(receipt) == expected_keys, "unexpected operations-receipt.json fields")
    require(receipt["schema"] == SCHEMA, f"wrong receipt schema: {receipt['schema']!r}")
    require(receipt["visual_review_required"] is True, "visual_review_required must be true")
    require(receipt["acceptance"] == "pending", "acceptance must remain pending")
    require(receipt["uat_pr"] == uat_pr and type(receipt["uat_pr"]) is int, "uat_pr mismatch")
    require(receipt["product_sha"] == product_sha, "receipt product_sha mismatch")
    require(receipt["tool_sha"] == candidate_sha, "receipt tool_sha mismatch")
    require(receipt["scope"] == scope, "receipt scope mismatch")

    expected_ids = config.scopes[scope]
    require(receipt["expected_ids"] == list(expected_ids), "receipt expected_ids mismatch")
    require(isinstance(receipt["matrix_sha256"], str) and HEX64.fullmatch(receipt["matrix_sha256"]),
            "invalid matrix_sha256")
    require(isinstance(receipt["records_sha256"], str) and HEX64.fullmatch(receipt["records_sha256"]),
            "invalid records_sha256")
    require(isinstance(receipt["operations_sha256"], str) and HEX64.fullmatch(receipt["operations_sha256"]),
            "invalid operations_sha256")
    require(receipt["system"] == "Windows", "system must be Windows")
    require(
        isinstance(receipt["windows"], str) and re.fullmatch(r"[1-9]\d*\.\d+\.\d+(\.\d+)?", receipt["windows"]),
        "invalid windows version",
    )
    require(
        isinstance(receipt["python"], str) and re.fullmatch(r"3\.12\.\d+", receipt["python"]),
        "invalid python version",
    )
    require(
        isinstance(receipt["node"], str) and re.fullmatch(r"v\d+\.\d+\.\d+", receipt["node"]),
        "invalid node version",
    )
    require(tuple(map(int, receipt["node"][1:].split("."))) >= (22, 12, 0), "unsupported Node version")
    require(
        isinstance(receipt["edge"], str) and re.fullmatch(r"[1-9]\d*\.\d+\.\d+\.\d+", receipt["edge"]),
        "invalid edge version",
    )
    check_loopback(receipt["origin"])
    start = datetime.fromisoformat(receipt["started_utc"])
    end = datetime.fromisoformat(receipt["ended_utc"])
    require(start.utcoffset() == timedelta(0) and end.utcoffset() == timedelta(0) and start < end,
            "invalid UTC timestamps")
    commands = receipt["commands"]
    setup_only = tuple(k for k in SETUP_COMMANDS if k != "browser")
    require(
        isinstance(commands, dict)
        and set(commands) == set(SETUP_COMMANDS)
        and all(type(commands[k]) is int and commands[k] == 0 for k in setup_only)
        and type(commands["browser"]) is int
        and commands["browser"] in (0, 1),
        "setup commands incomplete or failed",
    )

    ops_raw = check_regular_file(folder / "operations.json", "operations.json")
    require(sha256_hex(ops_raw) == receipt["operations_sha256"], "operations.json sha256 mismatch")
    ops = decode_json(ops_raw)
    checked = validate_operations_data(
        ops,
        expected_ids=expected_ids,
        candidate_sha=candidate_sha,
        product_sha=product_sha,
        uat_pr=uat_pr,
        folder=folder,
    )
    require(ops["origin"] == receipt["origin"], "origin mismatch between receipt and operations")
    require(ops["records_sha256"] == receipt["records_sha256"], "records_sha256 mismatch")
    require(ops["edge"] == receipt["edge"], "edge mismatch between receipt and operations")
    require(receipt["item_statuses"] == checked["item_statuses"], "receipt item_statuses mismatch")
    require(receipt["summary"] == checked["summary"], "receipt summary mismatch")

    expected_files = {"operations-receipt.json", "operations.json"} | set(checked["images"].keys())
    actual_files = {p.name for p in folder.iterdir()}
    require(actual_files == expected_files, f"unexpected or missing files: {sorted(actual_files ^ expected_files)}")

    summary = checked["summary"]
    require(isinstance(summary, dict), "internal summary error")
    if commands["browser"] != 0 and summary["failed"] == 0:
        raise ValueError("browser exited non-zero without recording a failed item")
    if not allow_item_failures and (summary["failed"] > 0 or commands["browser"] != 0):
        raise ValueError(f"bundle contains {summary['failed']} failed item(s)")

    return {
        "schema": SCHEMA,
        "scope": scope,
        **summary,
        "images_verified": len(checked["images"]),
        "visual_review_required": True,
        "acceptance": "pending",
    }


def _load_pinned_modules(tool_root: Path):
    tool_windows = tool_root.resolve() / "tests/e2e/ux4_uat/windows"
    require(tool_windows.is_dir(), f"pinned tool windows dir not found: {tool_windows}")
    sys.path.insert(0, str(tool_windows))
    import inspect_receipt  # type: ignore[import-not-found]
    import product_binding  # type: ignore[import-not-found]
    import run_windows  # type: ignore[import-not-found]

    return tool_windows, inspect_receipt, product_binding, run_windows


def _run_capture_command(
    name: str,
    args: list[str] | tuple[str, ...],
    cwd: Path,
    env: dict[str, str],
    commands: dict[str, int | None],
    *,
    timeout: int = 900,
    read_stdout: bool = False,
) -> str | None:
    print(f"Running {name}", flush=True)
    proc = subprocess.Popen(
        [str(a) for a in args],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if read_stdout else None,
        stderr=None,
    )
    try:
        stdout, _ = proc.communicate(timeout=timeout)
    finally:
        if proc.poll() is None:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                )
            else:
                proc.kill()
            proc.wait(timeout=10)
        commands[name] = proc.returncode
    require(proc.returncode == 0, f"{name} exited {proc.returncode}")
    return stdout.decode("utf-8").strip() if read_stdout and stdout is not None else None


def collect(
    output: Path,
    tool_root: Path,
    *,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str,
    runner_sha: str | None,
    config: BatchConfig = DEV7_CONFIG,
) -> int:
    check_sha_binding(candidate_sha, product_sha, uat_pr)
    require(scope in config.scopes, f"unknown scope: {scope}")
    output = output.resolve()
    tool_root = tool_root.resolve()
    runner_root = Path(__file__).resolve().parents[2]
    require(not output.exists(), f"output already exists: {output}")
    require(not output.is_relative_to(tool_root), "output must be outside tool checkout")
    require(not output.is_relative_to(runner_root), "output must be outside runner checkout")

    expected_ids = config.scopes[scope]
    output.mkdir(parents=True, exist_ok=False)
    receipt_path = output / "operations-receipt.json"
    commands: dict[str, int | None] = dict.fromkeys(SETUP_COMMANDS)
    report: dict[str, object] = {
        "schema": SCHEMA,
        "uat_pr": uat_pr,
        "product_sha": product_sha,
        "tool_sha": None,
        "runner_sha": runner_sha,
        "scope": scope,
        "expected_ids": list(expected_ids),
        "matrix_sha256": None,
        "records_sha256": None,
        "operations_sha256": None,
        "system": platform.system(),
        "windows": platform.version(),
        "python": platform.python_version(),
        "node": None,
        "edge": None,
        "origin": None,
        "started_utc": now_utc(),
        "ended_utc": None,
        "stage": "preflight",
        "commands": commands,
        "summary": {
            "total": len(expected_ids),
            "passed": 0,
            "failed": 0,
            "not_run": len(expected_ids),
            "remaining_manual_matrix_not_run": TOTAL_MANUAL_MATRIX_ITEMS - len(expected_ids),
            "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS,
        },
        "item_statuses": dict.fromkeys(expected_ids, "not_run"),
        "visual_review_required": True,
        "acceptance": "pending",
    }
    write_json(receipt_path, report)

    exit_code = 1
    try:
        tool_windows, inspect_receipt, product_binding, run_windows = _load_pinned_modules(tool_root)
        run_windows.preflight()
        tool_sha = inspect_receipt.tool_revision()
        require(tool_sha == EXPECTED_TOOL_SHA, f"pinned tool revision mismatch: {tool_sha}")
        product_binding.Binding(candidate_sha, product_sha, uat_pr).verify(inspect_receipt.ROOT, tool_sha)
        run_windows.verify_manual_tools(candidate_sha)
        report["tool_sha"] = tool_sha

        matrix_hash, cases = inspect_receipt.matrix()
        guide = run_windows.instructions(cases)
        require(all(item_id in guide for item_id in expected_ids), "scope ID missing from manual_matrix.json")
        report["matrix_sha256"] = matrix_hash
        write_json(receipt_path, report)

        env = run_windows.environment()
        with tempfile.TemporaryDirectory(prefix="ux4-ops-") as work:
            repo = Path(work) / "product"
            repo.mkdir()

            report["stage"] = "node"
            node_ver = _run_capture_command("node", ("node", "--version"), repo, env, commands, read_stdout=True)
            assert node_ver is not None
            report["node"] = node_ver
            require(tuple(map(int, node_ver.removeprefix("v").split("."))) >= (22, 12, 0), "Node >=22.12.0 required")

            report["stage"] = "npm"
            _run_capture_command("npm", ("npm.cmd", "--version"), repo, env, commands)

            # Reuse pinned export logic via a shim report dictionary (never written to evidence/).
            shim_receipt = Path(work) / "shim-receipt.json"
            shim_report: dict[str, object] = {
                "target": product_sha,
                "product_sha": None,
                "stage": "product",
                "commands": commands,
            }
            report["stage"] = "product"
            run_windows.export_product(repo, env, shim_report, shim_receipt)
            require(shim_report["product_sha"] == product_sha, "exported product SHA mismatch")

            venv = Path(work) / "venv"
            report["stage"] = "venv"
            _run_capture_command("venv", (sys.executable, "-m", "venv", venv), repo, env, commands)
            python_exe = venv / "Scripts/python.exe"

            pyproject = tomllib.loads((repo / "apps/api/pyproject.toml").read_text(encoding="utf-8"))
            deps = list(pyproject["project"]["dependencies"])
            deps.append("pytest==9.2.0")
            report["stage"] = "dependencies"
            _run_capture_command(
                "dependencies",
                (
                    python_exe,
                    "-m",
                    "pip",
                    "--isolated",
                    "install",
                    "--disable-pip-version-check",
                    *deps,
                    "PyYAML==6.0.3",
                    "tzdata==2026.6",
                ),
                repo,
                env,
                commands,
                timeout=900,
            )

            report["stage"] = "admin"
            _run_capture_command(
                "admin",
                ("npm.cmd", "install", "--prefix", "apps/admin", "--ignore-scripts",
                 "--no-package-lock", "--no-audit", "--no-fund"),
                repo,
                env,
                commands,
                timeout=900,
            )
            report["stage"] = "build"
            _run_capture_command(
                "build", ("npm.cmd", "run", "build", "--prefix", "apps/admin"), repo, env, commands, timeout=900
            )
            require((repo / "apps/admin/dist/index.html").is_file(), "admin build missing")

            env.update(
                PYTHONPATH=os.pathsep.join(map(str, (repo / "apps/api/src", repo, tool_windows))),
                LONGHAO_ADMIN_ROOT=str(repo / "apps/admin/dist"),
            )
            report["stage"] = "fixture"
            write_json(receipt_path, report)
            server = subprocess.Popen(
                [
                    str(python_exe),
                    "-B",
                    "-c",
                    "from run_windows import serve_fixture; import sys; serve_fixture(sys.argv[1])",
                    "manual",
                ],
                cwd=repo,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.monotonic() + 600
                listener = repo / "listener.json"
                while not listener.exists():
                    require(server.poll() is None and time.monotonic() < deadline,
                            "Workbench fixture failed or timed out")
                    time.sleep(0.2)
                origin = check_loopback(decode_json(listener.read_bytes()))
                report["origin"] = origin

                records_bytes = (repo / "records.json").read_bytes()
                records = decode_json(records_bytes)
                records_hash = sha256_hex(records_bytes)
                report["records_sha256"] = records_hash
                bound_guide = run_windows.bind_instructions(guide, records)
                write_json(repo / "instructions.json", bound_guide)

                ops_mjs = config.operations_mjs.resolve()
                require(ops_mjs.is_file(), f"operations script not found: {ops_mjs}")
                report["stage"] = "browser"
                write_json(receipt_path, report)
                browser_cmd = [
                    "node",
                    str(ops_mjs),
                    "--origin", origin,
                    "--output", str(output),
                    "--tool-dir", str(tool_windows),
                    "--repo-dir", str(repo),
                    "--scope", scope,
                    "--candidate-sha", candidate_sha,
                    "--product-sha", product_sha,
                    "--uat-pr", str(uat_pr),
                    "--records-sha256", records_hash,
                ]
                proc = subprocess.Popen(
                    browser_cmd,
                    cwd=repo,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=None,
                    stderr=None,
                )
                try:
                    proc.communicate(timeout=1200)
                finally:
                    if proc.poll() is None:
                        if sys.platform == "win32":
                            subprocess.run(
                                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                timeout=20,
                            )
                        else:
                            proc.kill()
                        proc.wait(timeout=10)
                    commands["browser"] = proc.returncode
                require(server.poll() is None, "fixture stopped early")
            finally:
                if server.stdin is not None:
                    server.stdin.close()
                try:
                    server.wait(timeout=15)
                finally:
                    if server.poll() is None:
                        run_windows.stop_tree(server)
                    commands["fixture"] = server.returncode
            require(commands["fixture"] == 0, f"fixture shutdown failed: {commands['fixture']}")
            require(commands["browser"] in (0, 1), f"browser exited unexpectedly: {commands['browser']}")
        report["stage"] = "closed"
    except Exception as exc:
        print(f"Stopped at {report['stage']}: {exc}", flush=True)
    finally:
        report["ended_utc"] = now_utc()
        ops_path = output / "operations.json"
        if ops_path.is_file():
            try:
                ops_raw = ops_path.read_bytes()
                report["operations_sha256"] = sha256_hex(ops_raw)
                ops = decode_json(ops_raw)
                if isinstance(ops, dict):
                    report["edge"] = ops.get("edge")
                    if report["stage"] == "closed":
                        checked = validate_operations_data(
                            ops,
                            expected_ids=expected_ids,
                            candidate_sha=candidate_sha,
                            product_sha=product_sha,
                            uat_pr=uat_pr,
                            folder=output,
                        )
                        report["item_statuses"] = checked["item_statuses"]
                        report["summary"] = checked["summary"]
            except Exception as exc:
                print(f"Operations evidence validation error: {exc}", flush=True)
                report["stage"] = "validation_failed"
        receipt_bytes = write_json(receipt_path, report)
        receipt_hash = sha256_hex(receipt_bytes)

    if report["stage"] == "closed":
        try:
            verify_summary = verify_bundle(
                output,
                receipt_hash,
                candidate_sha=candidate_sha,
                product_sha=product_sha,
                uat_pr=uat_pr,
                scope=scope,
                allow_item_failures=False,
                config=config,
            )
            exit_code = 0 if verify_summary["failed"] == 0 else 1
        except Exception as exc:
            print(f"Receipt verification reported: {exc}", flush=True)
            exit_code = 1
    else:
        exit_code = 1

    print(f"Operations Receipt SHA-256 {receipt_hash}", flush=True)
    print(
        json.dumps(
            {
                "stage": report["stage"],
                "commands": commands,
                "summary": report["summary"],
                "acceptance": "pending",
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return exit_code


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
    )


def _extract_single_match(pattern: str, text: str, label: str) -> re.Match[str]:
    matches = list(re.finditer(pattern, text, flags=re.MULTILINE))
    require(len(matches) == 1, f"expected exactly 1 {label} row in README, found {len(matches)}")
    return matches[0]


def parse_readme_evidence_record(
    readme_text: str,
    *,
    config: BatchConfig = DEV7_CONFIG,
) -> dict[str, object]:
    tool_match = _extract_single_match(
        r"^\|\s*工具基準／PR #120 候選 `C`\s*\|\s*`([0-9a-fA-F]+)`",
        readme_text,
        "pinned tool SHA",
    )
    tool_sha = tool_match.group(1)
    require(
        tool_sha == EXPECTED_TOOL_SHA,
        f"README tool SHA mismatch: expected {EXPECTED_TOOL_SHA}, got {tool_sha}",
    )

    product_match = _extract_single_match(
        r"^\|\s*受測產品合併版 `M`\s*\|\s*`([0-9a-fA-F]+)`",
        readme_text,
        "pinned product SHA",
    )
    product_sha = product_match.group(1)
    require(
        product_sha == EXPECTED_PRODUCT_SHA,
        f"README product SHA mismatch: expected {EXPECTED_PRODUCT_SHA}, got {product_sha}",
    )

    commit_a_match = _extract_single_match(
        r"^\|\s*收證提交（Commit A）\s*\|\s*`([^`]+)`\s*\|$",
        readme_text,
        "Commit A SHA",
    )
    evidence_sha = commit_a_match.group(1)

    run_match = _extract_single_match(
        r"^\|\s*Run／attempt\s*\|\s*\[(\d+)\]\([^)]+\)／(\d+)\s*\|$",
        readme_text,
        "Run/attempt",
    )
    run_id = int(run_match.group(1))
    attempt = int(run_match.group(2))
    require(run_id > 0 and attempt > 0, "README run_id and attempt must be positive integers")

    receipt_match = _extract_single_match(
        r"^\|\s*主控台 Operations Receipt SHA-256\s*\|\s*`([0-9a-f]{64})`\s*\|$",
        readme_text,
        "receipt SHA-256",
    )
    receipt_sha256 = receipt_match.group(1)

    expected_ids = config.scopes[config.full_scope]
    summary_match = _extract_single_match(
        rf"^\|\s*{len(expected_ids)} 項結果統計\s*\|\s*\*\*`passed: (\d+)`、`failed: (\d+)`、`not_run: (\d+)`\*\*\s*\|$",
        readme_text,
        f"{len(expected_ids)}-item summary",
    )
    passed = int(summary_match.group(1))
    failed = int(summary_match.group(2))
    not_run = int(summary_match.group(3))
    require(
        passed + failed + not_run == len(expected_ids),
        f"README summary total mismatch: {passed}+{failed}+{not_run} != {len(expected_ids)}",
    )

    exit_match = _extract_single_match(
        r"^\|\s*`collect` 退出碼\s*\|\s*`([01])`（[^）]+）\s*\|$",
        readme_text,
        "collect exit code",
    )
    collect_exit_code = int(exit_match.group(1))
    expected_exit = 1 if failed > 0 else 0
    require(
        collect_exit_code == expected_exit,
        f"README collect exit code mismatch: failed={failed} requires exit {expected_exit}, got {collect_exit_code}",
    )

    row_pattern = re.compile(
        rf"^\|[ \t]*`({config.item_id_pattern})`[ \t]*\|[ \t]*`(passed|failed|not_run)`[ \t]*\|[^\r\n]*\|[ \t]*([^|\r\n]+?)[ \t]*\|$"
    )
    item_statuses: dict[str, str] = {}
    failed_items: list[dict[str, str]] = []
    for line in readme_text.splitlines():
        match = row_pattern.match(line)
        if match is None:
            continue
        item_id, status, notes = match.group(1), match.group(2), match.group(3)
        require(item_id not in item_statuses, f"duplicate item ID in README table: {item_id}")
        item_statuses[item_id] = status
        if status == "failed":
            card_match = re.search(r"產品缺陷（`([^`]+)`）", notes)
            require(
                card_match is not None and card_match.group(1).strip() != "",
                f"README failed item missing product card: {item_id}",
            )
            failed_items.append({"id": item_id, "product_card": card_match.group(1).strip()})

    expected_set = set(expected_ids)
    actual_set = set(item_statuses)
    require(
        actual_set == expected_set,
        f"README {len(expected_ids)}-item table mismatch: missing={sorted(expected_set - actual_set)}, extra={sorted(actual_set - expected_set)}",
    )
    table_passed = sum(1 for s in item_statuses.values() if s == "passed")
    table_failed = sum(1 for s in item_statuses.values() if s == "failed")
    table_not_run = sum(1 for s in item_statuses.values() if s == "not_run")
    require(
        (table_passed, table_failed, table_not_run) == (passed, failed, not_run),
        (
            f"README summary ({passed}/{failed}/{not_run}) disagrees with item table "
            f"({table_passed}/{table_failed}/{table_not_run})"
        ),
    )

    return {
        "evidence_sha": evidence_sha,
        "tool_sha": tool_sha,
        "product_sha": product_sha,
        "run_id": run_id,
        "attempt": attempt,
        "receipt_sha256": receipt_sha256,
        "collect_exit_code": collect_exit_code,
        "summary": {
            "total": len(expected_ids),
            "passed": passed,
            "failed": failed,
            "not_run": not_run,
            "remaining_manual_matrix_not_run": TOTAL_MANUAL_MATRIX_ITEMS - len(expected_ids),
            "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS,
        },
        "failed_items": failed_items,
    }


def evaluate_readme_only_skip(
    repo_root: Path,
    *,
    head_sha: str,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str | None = None,
    event_name: str = "pull_request",
    evidence_sha: str | None = None,
    config: BatchConfig = DEV7_CONFIG,
) -> dict[str, object]:
    if scope is None:
        scope = config.full_scope
    readme_rel_path = config.readme_rel_path
    check_sha_binding(candidate_sha, product_sha, uat_pr)
    require(scope in config.scopes, f"unknown scope: {scope}")

    def _no_skip(
        reason: str,
        *,
        ev_sha: str | None = None,
        changed: list[str] | None = None,
        record: dict[str, object] | None = None,
    ) -> dict[str, object]:
        return {
            "skip": False,
            "reason": reason,
            "head_sha": head_sha,
            "evidence_sha": ev_sha,
            "changed_files": changed if changed is not None else [],
            "record": record,
        }

    if event_name != "pull_request":
        return _no_skip(f"event_name {event_name!r} is not pull_request; never skip")
    if scope != config.full_scope:
        return _no_skip(f"scope {scope!r} is not {config.full_scope}; never skip")
    if HEX40.fullmatch(head_sha) is None:
        return _no_skip(f"invalid head_sha format: {head_sha!r}")

    shallow_proc = _run_git(repo_root, "rev-parse", "--is-shallow-repository")
    if shallow_proc.returncode != 0 or shallow_proc.stdout.strip() != b"false":
        return _no_skip("repository is shallow; full PR head history required")

    current_head_proc = _run_git(repo_root, "rev-parse", "HEAD")
    if current_head_proc.returncode != 0:
        return _no_skip(f"failed to resolve HEAD: {current_head_proc.stderr.decode('utf-8', 'replace').strip()}")
    current_head = current_head_proc.stdout.decode("utf-8", "replace").strip()
    if current_head != head_sha:
        return _no_skip(f"checked-out HEAD {current_head} does not match head_sha {head_sha}")

    head_type_proc = _run_git(repo_root, "cat-file", "-t", head_sha)
    if head_type_proc.returncode != 0 or head_type_proc.stdout.strip() != b"commit":
        return _no_skip(f"head_sha is not a commit object: {head_sha}")

    if evidence_sha is not None and HEX40.fullmatch(evidence_sha) is None:
        return _no_skip(f"invalid evidence_sha format: {evidence_sha!r}", ev_sha=evidence_sha)

    show_proc = _run_git(repo_root, "show", f"{head_sha}:{readme_rel_path}")
    if show_proc.returncode != 0:
        return _no_skip(f"unable to read {readme_rel_path} at {head_sha}")
    try:
        readme_text = show_proc.stdout.decode("utf-8")
        record = parse_readme_evidence_record(readme_text, config=config)
    except (UnicodeDecodeError, ValueError) as exc:
        return _no_skip(f"invalid README evidence record: {exc}", ev_sha=evidence_sha)

    target_evidence_sha = evidence_sha if evidence_sha is not None else str(record["evidence_sha"])
    if HEX40.fullmatch(target_evidence_sha) is None:
        return _no_skip(
            f"invalid evidence_sha format: {target_evidence_sha!r}",
            ev_sha=target_evidence_sha,
            record=record,
        )
    if target_evidence_sha == head_sha:
        return _no_skip(
            "evidence_sha equals head_sha; must be strict ancestor",
            ev_sha=target_evidence_sha,
            record=record,
        )

    ev_type_proc = _run_git(repo_root, "cat-file", "-t", target_evidence_sha)
    if ev_type_proc.returncode != 0 or ev_type_proc.stdout.strip() != b"commit":
        return _no_skip(
            f"evidence_sha not found as commit: {target_evidence_sha}",
            ev_sha=target_evidence_sha,
            record=record,
        )

    anc_proc = _run_git(repo_root, "merge-base", "--is-ancestor", target_evidence_sha, head_sha)
    if anc_proc.returncode != 0:
        return _no_skip(
            f"evidence_sha {target_evidence_sha} is not an ancestor of head_sha {head_sha}",
            ev_sha=target_evidence_sha,
            record=record,
        )

    diff_proc = _run_git(repo_root, "diff", "--name-only", "--no-renames", "-z", target_evidence_sha, head_sha)
    if diff_proc.returncode != 0:
        return _no_skip(
            f"git diff failed between {target_evidence_sha} and {head_sha}",
            ev_sha=target_evidence_sha,
            record=record,
        )
    changed_files = [p for p in diff_proc.stdout.decode("utf-8").split("\x00") if p]
    allowed_readmes = {readme_rel_path, *config.sibling_readme_rel_paths}
    if not changed_files:
        return _no_skip(
            "no changed files between evidence_sha and head_sha",
            ev_sha=target_evidence_sha,
            changed=changed_files,
            record=record,
        )
    non_readme = [p for p in changed_files if p not in allowed_readmes]
    if non_readme:
        return _no_skip(
            f"non-README changes between evidence_sha and head_sha: {non_readme}",
            ev_sha=target_evidence_sha,
            changed=changed_files,
            record=record,
        )
    if readme_rel_path not in changed_files:
        return _no_skip(
            f"diff between evidence_sha and head_sha does not include {readme_rel_path}",
            ev_sha=target_evidence_sha,
            changed=changed_files,
            record=record,
        )

    return {
        "skip": True,
        "reason": f"evidence_sha {target_evidence_sha} is an ancestor of head_sha {head_sha} and diff contains only allowed batch README(s): {changed_files}",
        "head_sha": head_sha,
        "evidence_sha": target_evidence_sha,
        "changed_files": changed_files,
        "record": record,
    }


def format_skip_summary(
    decision: dict[str, object],
    *,
    scope: str,
    uat_pr: int,
    candidate_sha: str,
    product_sha: str,
    config: BatchConfig = DEV7_CONFIG,
) -> str:
    record = decision["record"]
    require(isinstance(record, dict), "missing README evidence record for skip summary")
    summary = record["summary"]
    require(isinstance(summary, dict), "missing summary in README evidence record")
    failed_items = record["failed_items"]
    require(isinstance(failed_items, list), "missing failed_items in README evidence record")
    collect_exit = record["collect_exit_code"]
    status_label = "失敗／紅燈" if collect_exit != 0 else "無失敗項"

    changed_files = decision.get("changed_files") or [config.readme_rel_path]
    changed_desc = "、".join(f"`{p}`" for p in changed_files)
    lines = [
        f"### {config.task_id} operations on hosted Windows Edge ({scope}) — 已略過重複收證",
        "",
        "> **本次為略過重複收證（README-only 結果紀錄提交），略過不算通過。**",
        "",
        f"- PR head（Commit B）：`{decision['head_sha']}`",
        f"- 依據收證提交（Commit A）：`{decision['evidence_sha']}`",
        f"- 完整歷史核對：Commit A 為 PR head 祖先，且 `A..head` 差異僅含核准批次 README（必含 `{config.readme_rel_path}`）：{changed_desc}",
        f"- Commit A Run／attempt：`{record['run_id']}`／`{record['attempt']}`",
        f"- Commit A Operations Receipt SHA-256：`{record['receipt_sha256']}`",
        f"- Tool / PR 120 candidate C：`{candidate_sha}`",
        f"- Product M：`{product_sha}`",
        f"- UAT PR：#{uat_pr}",
        f"- Commit A 實際 `collect` 退出碼：`{collect_exit}`（**收證工作{status_label}**）",
        (
            f"- Commit A {summary['total']} 項統計：`passed: {summary['passed']}`、`failed: {summary['failed']}`、"
            f"`not_run: {summary['not_run']}`（其餘 `{summary['remaining_manual_matrix_not_run']}` 項人工矩陣與 "
            f"`{summary['remaining_prototype_nav_not_run']}` 項原型導覽仍為 `not_run`）"
        ),
    ]
    if failed_items:
        lines.append("- Commit A 失敗項目與對應原產品卡：")
        for item in failed_items:
            lines.append(f"  - `{item['id']}` — `{item['product_card']}`")
    lines.append("")
    return "\n".join(lines)


def run_cli(config: BatchConfig = DEV7_CONFIG, argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=config.description, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--validate-ops", type=Path, metavar="OPERATIONS_JSON", help="validate an operations.json file offline")
    mode.add_argument("--verify", type=Path, help="verify an operations evidence folder offline")
    mode.add_argument("--output", type=Path, help="new output folder outside checkouts for capture")
    mode.add_argument("--check-skip", type=Path, metavar="REPO_ROOT", help="check whether PR head is a README-only follow-up commit")

    parser.add_argument("--tool-root", type=Path, help="path to pinned tool checkout (capture mode)")
    parser.add_argument("--folder", type=Path, help="optional screenshot directory for --validate-ops")
    parser.add_argument("--candidate-sha", required=True, help="pinned tool commit SHA")
    parser.add_argument("--product-sha", required=True, help="pinned product commit SHA")
    parser.add_argument("--uat-pr", required=True, type=int, help="pinned UX4-UAT PR number")
    parser.add_argument("--scope", choices=sorted(config.scopes), default=config.full_scope)
    parser.add_argument("--runner-sha", help="optional runner commit SHA recorded in receipt")
    parser.add_argument("--sha256", help="trusted Operations Receipt SHA-256 (verify mode)")
    parser.add_argument(
        "--allow-item-failures",
        action="store_true",
        help="verify integrity even when one or more items are recorded as failed",
    )
    parser.add_argument("--head-sha", help="PR head commit SHA (--check-skip mode)")
    parser.add_argument("--event-name", default="pull_request", help="GitHub event name (--check-skip mode)")
    parser.add_argument("--evidence-sha", help="optional explicit Commit A SHA override (--check-skip mode)")
    parser.add_argument("--summary-file", type=Path, help="append Markdown skip summary when skipping (--check-skip mode)")
    args = parser.parse_args(argv)

    if args.validate_ops is not None:
        try:
            check_sha_binding(args.candidate_sha, args.product_sha, args.uat_pr)
            ops_raw = check_regular_file(args.validate_ops.resolve(), args.validate_ops.name)
            ops = decode_json(ops_raw)
            checked = validate_operations_data(
                ops,
                expected_ids=config.scopes[args.scope],
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                folder=args.folder.resolve() if args.folder is not None else None,
            )
            print(
                json.dumps(
                    {
                        "schema": SCHEMA,
                        "scope": args.scope,
                        "summary": checked["summary"],
                        "item_statuses": checked["item_statuses"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as exc:
            print(f"Rejected: {exc}", file=sys.stderr)
            return 1

    if args.check_skip is not None:
        if not args.head_sha:
            parser.error("--check-skip requires --head-sha")
        try:
            decision = evaluate_readme_only_skip(
                args.check_skip.resolve(),
                head_sha=args.head_sha,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                scope=args.scope,
                event_name=args.event_name,
                evidence_sha=args.evidence_sha,
                config=config,
            )
            if decision["skip"] is True and args.summary_file is not None:
                summary_md = format_skip_summary(
                    decision,
                    scope=args.scope,
                    uat_pr=args.uat_pr,
                    candidate_sha=args.candidate_sha,
                    product_sha=args.product_sha,
                    config=config,
                )
                with args.summary_file.open("a", encoding="utf-8") as fh:
                    fh.write(summary_md)
            print(json.dumps(decision, ensure_ascii=False))
            return 0
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
            print(f"Rejected: {exc}", file=sys.stderr)
            return 1

    if args.verify is not None:
        if not args.sha256:
            parser.error("--verify requires --sha256")
        try:
            result = verify_bundle(
                args.verify.resolve(),
                args.sha256,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                scope=args.scope,
                allow_item_failures=args.allow_item_failures,
                config=config,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as exc:
            print(f"Rejected: {exc}", file=sys.stderr)
            return 1

    if args.tool_root is None:
        parser.error("capture mode requires --tool-root")
    return collect(
        args.output,
        args.tool_root,
        candidate_sha=args.candidate_sha,
        product_sha=args.product_sha,
        uat_pr=args.uat_pr,
        scope=args.scope,
        runner_sha=args.runner_sha,
        config=config,
    )


if __name__ == "__main__":
    raise SystemExit(run_cli(DEV7_CONFIG))
