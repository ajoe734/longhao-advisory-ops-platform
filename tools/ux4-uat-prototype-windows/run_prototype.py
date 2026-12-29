"""Run and verify UX4-UAT 231 prototype navigation checks on Windows Edge.

Safety guarantees:
- Loads all 231 authoritative IDs from `tests/e2e/ux4_uat/windows/coverage.json`.
- Never reads credentials, cookies, tokens, or `.env` files, and never performs
  logins, CAPTCHA bypasses, or paid actions.
- Only operates on an existing operator-authorized Edge session via loopback
  `--cdp-url http://127.0.0.1:<port>`. Without `--cdp-url` (e.g. hosted GitHub
  `windows-latest`), records all items as `not_run` with explicit missing
  prerequisites — never faking passes or impersonating `UX4-UAT-Edge/2`.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from uuid import UUID, uuid4

SCHEMA = "UX4-UAT-Prototype-Windows/1"
EXPECTED_PRODUCT_SHA = "7253c90065bbc2c5591360c4e25bb14255fe3efa"
EXPECTED_TOOL_SHA = "6d0f8743eeb086827dec7559f3f8f829a19edeec"
MATRIX_BASE = "aac0ca10cd5289f4028e986dd6cdf77168df2b08"
EXPECTED_UAT_PR = 120
EXPECTED_PROTOTYPE_FILE_KEY = "GSwi3e3SsSYtPKmw8ISYVe"
EXPECTED_PROTOTYPE_URL = f"https://www.figma.com/design/{EXPECTED_PROTOTYPE_FILE_KEY}"
EXPECTED_PROTOTYPE_DOC_REF = "0931ca7e4a5a62f2fe278617810eb6d373ec976d:docs/ux-v4/05-prototype-map-and-coverage.md"
TOTAL_PROTOTYPE_NAV_ITEMS = 231
README_REL_PATH = "tools/ux4-uat-prototype-windows/README.md"
SIBLING_README_REL_PATHS = ("tools/ux4-uat-remaining-windows/README.md",)

FORBIDDEN_ENV_PREFIXES = ("FIGMA_", "LONGHAO_")
VALID_SESSION_MODES = ("unauthenticated_probe", "existing_authorized_cdp")
VALID_STATUSES = ("passed", "failed", "not_run")
VALID_INTERACTION_TYPES = ("click", "keyboard")
VALID_DEFECT_CLASSES = ("product", "operation", "environment")
PNG_HEADER = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84"
PNG_FOOTER = b"\0\0\0\0IEND\xaeB\x60\x82"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
SAFE_IMAGE_NAME = re.compile(r"^[A-Za-z0-9._-]+\.png$")
FIGMA_NODE_ID_RE = re.compile(r"^\d+:\d+$")
OPERATOR_SESSION_RE = re.compile(r"^cdp-target:[A-Za-z0-9._-]+$")
FIGMA_FILE_URL_RE = re.compile(
    rf"^https://www\.figma\.com/(?:design|proto|file)/{EXPECTED_PROTOTYPE_FILE_KEY}(?:[/?#]|$)"
)
VALID_INDEX_FRAME_RE = re.compile(r"^00[\s｜|·\-–—]+索引(?:[\s｜|·\-–—]+[^\s<>][^<>]{0,59})?$")
VALID_UC_STATE_FRAME_RE = re.compile(
    r"^(UC-(?:0[1-9]|1[0-9]|2[01]))[\s｜|·\-–—]+(入口|正常|例外|退回|恢復)(?:[\s｜|·\-–—]+[^\s<>][^<>]{0,59})?$"
)
NON_DOM_CHECK_RE = re.compile(
    r"^(?:api_only_|http_status$|status_code$|response_json$|response_body$|api_|http_|json_|(?:GET|POST|PUT|PATCH|DELETE)\s+/|query:)",
    re.IGNORECASE,
)
ITEM_ID_PATTERN = r"UC-(?:0[1-9]|1[0-9]|2[01])\.nav-(?:index|0[1-9]|10)"

_STATE_LABEL = {
    "index": "索引",
    "entry": "入口",
    "normal": "正常",
    "exception": "例外",
    "return": "退回",
    "recovered": "恢復",
}


def _is_index_frame(frame: str) -> bool:
    return VALID_INDEX_FRAME_RE.fullmatch(frame.strip()) is not None


def _is_uc_state_frame(frame: str, uc: str, state_key: str) -> bool:
    m = VALID_UC_STATE_FRAME_RE.fullmatch(frame.strip())
    return m is not None and m.group(1) == uc and m.group(2) == _STATE_LABEL[state_key]


def _is_any_uc_frame_for(frame: str, uc: str) -> bool:
    m = VALID_UC_STATE_FRAME_RE.fullmatch(frame.strip())
    return m is not None and m.group(1) == uc


def _is_any_valid_proto_frame(frame: str) -> bool:
    s = frame.strip()
    return VALID_INDEX_FRAME_RE.fullmatch(s) is not None or VALID_UC_STATE_FRAME_RE.fullmatch(s) is not None


def expected_roles_for_nav(uc: str, nav_key: str) -> tuple[str, str]:
    """Mirror prototype.mjs expectedRolesForNav exactly for expected binding."""
    uc_num = int(uc[3:])
    next_uc = f"UC-{uc_num + 1:02}" if uc_num < 21 else None
    if nav_key == "index":
        return ("00:索引", f"{uc}:入口")
    if nav_key == "01":
        return (f"{uc}:入口", f"{uc}:正常")
    if nav_key == "02":
        return (f"{uc}:入口", f"{uc}:例外")
    if nav_key == "03":
        return (f"{uc}:例外", f"{uc}:退回")
    if nav_key == "04":
        return (f"{uc}:退回", f"{uc}:恢復")
    if nav_key == "05":
        return (f"{uc}:正常", f"{uc}:入口")
    if nav_key == "06":
        return (f"{uc}:正常", f"{next_uc}:入口" if next_uc is not None else "INDEX_OR_ANY_UC_NOT_UC-21_NORMAL")
    if nav_key == "07":
        return (f"{uc}:恢復", f"{uc}:入口")
    if nav_key == "08":
        return (f"{uc}:恢復", f"{next_uc}:入口" if next_uc is not None else "INDEX_OR_ANY_UC_NOT_UC-21_RECOVERED")
    if nav_key in ("09", "10"):
        return (f"{uc}:ANY", "VALID_FRAME_DIFFERENT_FROM_SOURCE")
    raise ValueError(f"unknown nav_key {nav_key!r}")


def validate_graph_transition(item_id: str, observed_source: str, observed_dest: str) -> None:
    """Validate observed source/destination frames against coverage.json + 05-prototype-map."""
    meta = PROTOTYPE_ENTRIES[item_id]
    uc = str(meta["uc"])
    nav_key = str(meta["nav_key"])
    uc_num = int(uc[3:])
    next_uc = f"UC-{uc_num + 1:02}" if uc_num < 21 else None
    src = observed_source.strip()
    dst = observed_dest.strip()

    if nav_key == "index":
        require(_is_index_frame(src), f"{item_id}: source frame must be 00 索引, got {src!r}")
        require(_is_uc_state_frame(dst, uc, "entry"), f"{item_id}: destination frame must be {uc} 入口, got {dst!r}")
    elif nav_key == "01":
        require(_is_uc_state_frame(src, uc, "entry"), f"{item_id}: source frame must be {uc} 入口, got {src!r}")
        require(_is_uc_state_frame(dst, uc, "normal"), f"{item_id}: destination frame must be {uc} 正常, got {dst!r}")
    elif nav_key == "02":
        require(_is_uc_state_frame(src, uc, "entry"), f"{item_id}: source frame must be {uc} 入口, got {src!r}")
        require(_is_uc_state_frame(dst, uc, "exception"), f"{item_id}: destination frame must be {uc} 例外, got {dst!r}")
    elif nav_key == "03":
        require(_is_uc_state_frame(src, uc, "exception"), f"{item_id}: source frame must be {uc} 例外, got {src!r}")
        require(_is_uc_state_frame(dst, uc, "return"), f"{item_id}: destination frame must be {uc} 退回, got {dst!r}")
    elif nav_key == "04":
        require(_is_uc_state_frame(src, uc, "return"), f"{item_id}: source frame must be {uc} 退回, got {src!r}")
        require(_is_uc_state_frame(dst, uc, "recovered"), f"{item_id}: destination frame must be {uc} 恢復, got {dst!r}")
    elif nav_key == "05":
        require(_is_uc_state_frame(src, uc, "normal"), f"{item_id}: source frame must be {uc} 正常, got {src!r}")
        require(_is_uc_state_frame(dst, uc, "entry"), f"{item_id}: destination frame must be {uc} 入口, got {dst!r}")
    elif nav_key == "06":
        require(_is_uc_state_frame(src, uc, "normal"), f"{item_id}: source frame must be {uc} 正常, got {src!r}")
        if next_uc is not None:
            require(_is_uc_state_frame(dst, next_uc, "entry"), f"{item_id}: destination frame must be {next_uc} 入口, got {dst!r}")
        else:
            require(
                _is_any_valid_proto_frame(dst) and not _is_uc_state_frame(dst, "UC-21", "normal"),
                f"{item_id}: UC-21.nav-06 destination must be valid index/UC frame other than UC-21 正常, got {dst!r}",
            )
    elif nav_key == "07":
        require(_is_uc_state_frame(src, uc, "recovered"), f"{item_id}: source frame must be {uc} 恢復, got {src!r}")
        require(_is_uc_state_frame(dst, uc, "entry"), f"{item_id}: destination frame must be {uc} 入口, got {dst!r}")
    elif nav_key == "08":
        require(_is_uc_state_frame(src, uc, "recovered"), f"{item_id}: source frame must be {uc} 恢復, got {src!r}")
        if next_uc is not None:
            require(_is_uc_state_frame(dst, next_uc, "entry"), f"{item_id}: destination frame must be {next_uc} 入口, got {dst!r}")
        else:
            require(
                _is_any_valid_proto_frame(dst) and not _is_uc_state_frame(dst, "UC-21", "recovered"),
                f"{item_id}: UC-21.nav-08 destination must be valid index/UC frame other than UC-21 恢復, got {dst!r}",
            )
    elif nav_key in ("09", "10"):
        require(_is_any_uc_frame_for(src, uc), f"{item_id}: source frame must be valid {uc} state frame, got {src!r}")
        require(_is_any_valid_proto_frame(dst), f"{item_id}: destination frame must be valid prototype frame, got {dst!r}")
        require(dst != src, f"{item_id}: destination frame must differ from source frame {src!r}")
    else:
        raise ValueError(f"{item_id}: unknown nav_key {nav_key!r}")

REPO_ROOT = Path(__file__).resolve().parents[2]
COVERAGE_PATH = REPO_ROOT / "tests/e2e/ux4_uat/windows/coverage.json"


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


def check_uuid(value: object, label: str) -> str:
    require(isinstance(value, str) and value.strip() != "", f"missing/empty {label}")
    parsed = UUID(value)
    require(str(parsed) == value, f"non-canonical UUID for {label}: {value!r}")
    return value


def check_loopback_cdp(url: str) -> str:
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", url)
    require(match and 1024 <= int(match[1]) <= 65535, f"invalid loopback CDP URL: {url!r}")
    return url


def check_no_forbidden_env(environ: dict[str, str] | os._Environ[str] = os.environ) -> None:
    found = sorted(k for k in environ if k.upper().startswith(FORBIDDEN_ENV_PREFIXES))
    require(not found, f"forbidden credential/override env vars present: {found}")


def check_regular_file(path: Path, name: str) -> bytes:
    is_junction = getattr(path, "is_junction", lambda: False)()
    require(not path.is_symlink() and not is_junction and path.is_file(), f"missing or unsafe file: {name}")
    return path.read_bytes()


def check_sha_binding(
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    *,
    runner_sha: str | None = None,
    require_runner_sha: bool = False,
) -> None:
    require(HEX40.fullmatch(candidate_sha) is not None, "invalid candidate_sha format")
    require(HEX40.fullmatch(product_sha) is not None, "invalid product_sha format")
    require(product_sha != MATRIX_BASE, f"product_sha must not be legacy MATRIX_BASE {MATRIX_BASE}")
    require(candidate_sha == EXPECTED_TOOL_SHA, f"candidate_sha mismatch: expected {EXPECTED_TOOL_SHA}, got {candidate_sha}")
    require(product_sha == EXPECTED_PRODUCT_SHA, f"product_sha mismatch: expected {EXPECTED_PRODUCT_SHA}, got {product_sha}")
    require(uat_pr == EXPECTED_UAT_PR and type(uat_pr) is int, f"uat_pr mismatch: expected {EXPECTED_UAT_PR}, got {uat_pr}")
    if require_runner_sha or runner_sha is not None:
        require(runner_sha not in (candidate_sha, product_sha), "runner_sha must identify the independent DEV-9 runner")
        require(isinstance(runner_sha, str) and HEX40.fullmatch(runner_sha) is not None, f"invalid runner_sha: {runner_sha!r}")
        require(runner_sha != MATRIX_BASE, f"runner_sha must not be legacy MATRIX_BASE {MATRIX_BASE}")


def _check_non_empty_str(value: object, label: str) -> str:
    require(isinstance(value, str) and value.strip() != "", f"missing/empty {label}")
    return value


def load_prototype_scopes(coverage_path: Path = COVERAGE_PATH) -> tuple[str, dict[str, tuple[str, ...]], dict[str, dict[str, object]]]:
    raw = coverage_path.read_bytes()
    spec = decode_json(raw)
    require(isinstance(spec, dict), "coverage.json must be an object")
    require(spec.get("product_sha") == MATRIX_BASE, "wrong coverage.json product_sha")
    manual = spec["manual"]
    use_cases = manual["use_cases"]
    nav_per_uc = manual["navigation_per_uc"]
    require(list(use_cases) == [f"UC-{i:02}" for i in range(1, 22)], "incomplete use_cases")
    require(list(nav_per_uc) == ["index"] + [f"{i:02}" for i in range(1, 11)], "incomplete navigation_per_uc")

    entries: dict[str, dict[str, object]] = {}
    all_ids: list[str] = []
    for uc, row in use_cases.items():
        for number, action in nav_per_uc.items():
            item_id = f"{uc}.nav-{number}"
            all_ids.append(item_id)
            entries[item_id] = {
                "uc": uc,
                "nav_key": number,
                "frames": row["frames"],
                "action": action,
                "prototype": True,
            }
    require(len(all_ids) == TOTAL_PROTOTYPE_NAV_ITEMS and len(set(all_ids)) == TOTAL_PROTOTYPE_NAV_ITEMS,
            "expected 231 unique prototype navigation IDs")
    scopes: dict[str, tuple[str, ...]] = {
        "uc01-nav": tuple(i for i in all_ids if i.startswith("UC-01.")),
        "prototype-all": tuple(all_ids),
    }
    return sha256_hex(raw), scopes, entries


COVERAGE_SHA256, SCOPES, PROTOTYPE_ENTRIES = load_prototype_scopes()
FULL_SCOPE = "prototype-all"


def _check_screenshot_ref(
    ref: object, label: str, images: dict[str, str], folder: Path | None, seen_images: dict[str, str], item_id: str,
) -> str:
    require(isinstance(ref, dict) and set(ref) == {"file", "sha256"}, f"invalid screenshot ref: {label}")
    name, digest = ref["file"], ref["sha256"]
    require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe screenshot name: {label}")
    require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid screenshot sha256: {label}")
    require(name in images and images[name] == digest, f"screenshot digest mismatch in images map: {name}")
    owner = seen_images.get(name)
    require(owner is None or owner == item_id, f"screenshot reused across items (mixed run): {name} ({owner}, {item_id})")
    seen_images[name] = item_id
    if folder is not None:
        png = check_regular_file(folder / name, name)
        require(sha256_hex(png) == digest, f"screenshot file sha256 mismatch: {name}")
    return name


def _validate_item(
    item: object,
    expected_ids: set[str],
    images: dict[str, str],
    folder: Path | None,
    seen_images: dict[str, str],
    session_mode: str,
    run_prototype_version: str | None = None,
    run_operator_session: str | None = None,
) -> tuple[str, str]:
    require(isinstance(item, dict), "item must be an object")
    item_id = _check_non_empty_str(item.get("id"), "item.id")
    require(item_id in expected_ids, f"unexpected item id: {item_id}")
    status = item.get("status")
    require(status in VALID_STATUSES, f"invalid item status for {item_id}: {status!r}")
    expected_meta = PROTOTYPE_ENTRIES[item_id]
    for field in ("uc", "action"):
        _check_non_empty_str(item.get(field), f"{item_id}.{field}")
    require(item["uc"] == expected_meta["uc"], f"{item_id}.uc mismatch: expected {expected_meta['uc']!r}, got {item['uc']!r}")
    require(
        item["action"] == expected_meta["action"],
        f"{item_id}.action mismatch: expected {expected_meta['action']!r}, got {item['action']!r}",
    )

    ui_interactions = item.get("ui_interactions")
    require(isinstance(ui_interactions, list), f"{item_id}.ui_interactions must be a list")
    for idx, step in enumerate(ui_interactions):
        require(isinstance(step, dict), f"{item_id}.ui_interactions[{idx}] must be an object")
        require(step.get("type") in VALID_INTERACTION_TYPES, f"{item_id}.ui_interactions[{idx}].type invalid")
        _check_non_empty_str(step.get("target"), f"{item_id}.ui_interactions[{idx}].target")

    assertions = item.get("assertions")
    require(isinstance(assertions, list), f"{item_id}.assertions must be a list")
    for idx, check in enumerate(assertions):
        require(isinstance(check, dict), f"{item_id}.assertions[{idx}] must be an object")
        check_name = _check_non_empty_str(check.get("check"), f"{item_id}.assertions[{idx}].check")
        require(isinstance(check.get("passed"), bool), f"{item_id}.assertions[{idx}].passed must be bool")
        require("expected" in check and "actual" in check, f"{item_id}.assertions[{idx}] missing expected/actual")
        require(
            "kind" in check and check["kind"] in ("dom", "http", "data"),
            f"{item_id}.assertions[{idx}].kind missing or invalid: {check.get('kind')!r}",
        )
        if check["kind"] == "dom" and NON_DOM_CHECK_RE.match(check_name.strip()):
            raise ValueError(f"{item_id}.assertions[{idx}]: non-DOM check {check_name!r} cannot claim kind='dom'")

    screenshots = item.get("screenshots")
    require(isinstance(screenshots, dict), f"{item_id}.screenshots must be an object")
    for slot in ("before", "after", "failure"):
        if screenshots.get(slot) is not None:
            _check_screenshot_ref(screenshots[slot], f"{item_id}.screenshots.{slot}", images, folder, seen_images, item_id)
    for idx, extra in enumerate(screenshots.get("extra", [])):
        _check_screenshot_ref(extra, f"{item_id}.screenshots.extra[{idx}]", images, folder, seen_images, item_id)

    if status == "passed":
        require(session_mode == "existing_authorized_cdp",
                f"{item_id}: passed item is forbidden under session_mode={session_mode!r}")
        require(len(ui_interactions) >= 1, f"{item_id}: passed item requires real UI interaction")
        require(len(assertions) >= 1 and all(a["passed"] is True for a in assertions),
                f"{item_id}: passed item requires passing visible assertions")
        visible_dom = [
            a for a in assertions
            if a["passed"] is True
            and not NON_DOM_CHECK_RE.match(str(a["check"]).strip())
            and a["kind"] == "dom"
        ]
        require(len(visible_dom) >= 1, f"{item_id}: passed item requires visible DOM assertion")
        seen_check_names: set[str] = set()
        for idx, check in enumerate(assertions):
            cname = str(check["check"])
            require(cname not in seen_check_names, f"{item_id}: duplicate assertion check name: {cname!r}")
            seen_check_names.add(cname)
            for val_field in ("expected", "actual"):
                val = check[val_field]
                require(val is not None, f"{item_id}.assertions[{idx}] ({cname!r}): {val_field} must not be null")
                if isinstance(val, str):
                    require(val.strip() != "", f"{item_id}.assertions[{idx}] ({cname!r}): {val_field} must not be empty/whitespace")
                elif isinstance(val, (list, dict)):
                    require(len(val) > 0, f"{item_id}.assertions[{idx}] ({cname!r}): {val_field} must not be empty")
        dom_by_name = {str(a["check"]): a for a in visible_dom}
        required_checks = {
            "file_key_matches",
            "prototype_version_matches",
            "no_midrun_security_gate",
            "source_frame_matches_graph",
            "destination_frame_matches_graph",
            "frame_transition_occurred",
        }
        if expected_meta["nav_key"] in ("09", "10"):
            required_checks.add("independent_transition_distinct")
        missing_checks = sorted(required_checks - set(dom_by_name))
        require(
            not missing_checks,
            f"{item_id}: passed item missing required passing DOM assertions: {missing_checks}",
        )
        op_session = _check_non_empty_str(item.get("operator_session"), f"{item_id}.operator_session")
        require(
            OPERATOR_SESSION_RE.fullmatch(op_session) is not None,
            f"{item_id}.operator_session invalid format: {op_session!r}",
        )
        require(
            run_operator_session is not None and op_session == run_operator_session,
            f"{item_id}.operator_session mismatch: expected {run_operator_session!r}, got {op_session!r}",
        )
        proto_ver = _check_non_empty_str(item.get("prototype_version"), f"{item_id}.prototype_version")
        require(
            run_prototype_version is not None and proto_ver == run_prototype_version,
            f"{item_id}.prototype_version mismatch: expected {run_prototype_version!r}, got {proto_ver!r}",
        )
        node_id = _check_non_empty_str(item.get("node_id"), f"{item_id}.node_id")
        require(FIGMA_NODE_ID_RE.fullmatch(node_id) is not None, f"{item_id}: invalid Figma node_id {node_id!r}")
        src_node_id = _check_non_empty_str(item.get("observed_source_node_id"), f"{item_id}.observed_source_node_id")
        dst_node_id = _check_non_empty_str(item.get("observed_destination_node_id"), f"{item_id}.observed_destination_node_id")
        require(FIGMA_NODE_ID_RE.fullmatch(src_node_id) is not None, f"{item_id}: invalid observed_source_node_id {src_node_id!r}")
        require(FIGMA_NODE_ID_RE.fullmatch(dst_node_id) is not None, f"{item_id}: invalid observed_destination_node_id {dst_node_id!r}")
        require(dst_node_id != src_node_id, f"{item_id}: observed_destination_node_id must differ from observed_source_node_id ({src_node_id!r})")
        src_frame = _check_non_empty_str(item.get("observed_source_frame"), f"{item_id}.observed_source_frame")
        dst_frame = _check_non_empty_str(item.get("observed_destination_frame"), f"{item_id}.observed_destination_frame")
        require(dst_frame.strip() != src_frame.strip(), f"{item_id}: observed_destination_frame must differ from observed_source_frame ({src_frame!r})")
        validate_graph_transition(item_id, src_frame, dst_frame)

        # Verify assertion `actual` values strictly match observed facts (never trust passed=True alone)
        fk_chk = dom_by_name["file_key_matches"]
        require(
            fk_chk["expected"] == EXPECTED_PROTOTYPE_FILE_KEY
            and isinstance(fk_chk["actual"], str)
            and FIGMA_FILE_URL_RE.match(fk_chk["actual"]) is not None,
            f"{item_id}: file_key_matches actual must match target Figma URL, got {fk_chk['actual']!r}",
        )
        ver_chk = dom_by_name["prototype_version_matches"]
        require(
            ver_chk["expected"] == proto_ver and ver_chk["actual"] == proto_ver,
            f"{item_id}: prototype_version_matches mismatch: expected={ver_chk['expected']!r} actual={ver_chk['actual']!r}",
        )
        gate_chk = dom_by_name["no_midrun_security_gate"]
        require(
            gate_chk["expected"] == "none" and gate_chk["actual"] == "none",
            f"{item_id}: no_midrun_security_gate mismatch: expected={gate_chk['expected']!r} actual={gate_chk['actual']!r}",
        )
        exp_src_role, exp_dst_role = expected_roles_for_nav(str(expected_meta["uc"]), str(expected_meta["nav_key"]))
        src_chk = dom_by_name["source_frame_matches_graph"]
        require(
            src_chk["actual"] == src_frame
            and src_chk["expected"] in (exp_src_role, src_frame),
            f"{item_id}: source_frame_matches_graph expected={src_chk['expected']!r} actual={src_chk['actual']!r} "
            f"disagrees with expected_source_role={exp_src_role!r} or observed_source_frame={src_frame!r}",
        )
        dst_chk = dom_by_name["destination_frame_matches_graph"]
        require(
            dst_chk["actual"] == dst_frame
            and dst_chk["expected"] in (exp_dst_role, dst_frame),
            f"{item_id}: destination_frame_matches_graph expected={dst_chk['expected']!r} actual={dst_chk['actual']!r} "
            f"disagrees with expected_dest_role={exp_dst_role!r} or observed_destination_frame={dst_frame!r}",
        )
        expected_transition = f"{src_frame} ({src_node_id}) -> {dst_frame} ({dst_node_id})"
        tr_chk = dom_by_name["frame_transition_occurred"]
        require(
            tr_chk["actual"] == expected_transition,
            f"{item_id}: frame_transition_occurred actual={tr_chk['actual']!r} disagrees with {expected_transition!r}",
        )
        if expected_meta["nav_key"] in ("09", "10"):
            expected_sig = f"{node_id}|{src_frame}|{dst_frame}"
            ind_chk = dom_by_name["independent_transition_distinct"]
            require(
                ind_chk["actual"] == expected_sig,
                f"{item_id}: independent_transition_distinct actual={ind_chk['actual']!r} disagrees with {expected_sig!r}",
            )
        checked_special = {
            "file_key_matches", "prototype_version_matches", "no_midrun_security_gate",
            "source_frame_matches_graph", "destination_frame_matches_graph",
            "frame_transition_occurred", "independent_transition_distinct",
            "node_id_valid", "source_frame_matches_map", "source_node_matches_map",
        }
        require(
            tr_chk["expected"] == "destination frame and node_id must differ from source",
            f"{item_id}: frame_transition_occurred expected mismatch: {tr_chk['expected']!r}",
        )
        if expected_meta["nav_key"] in ("09", "10"):
            require(
                ind_chk["expected"] == "distinct from nav-index..08 and sibling 09/10",
                f"{item_id}: independent_transition_distinct expected mismatch: {ind_chk['expected']!r}",
            )
        for chk in assertions:
            cname = str(chk["check"])
            if cname in checked_special:
                continue
            require(
                chk["expected"] == chk["actual"],
                f"{item_id}: passed assertion {cname!r} has inconsistent expected={chk['expected']!r} vs actual={chk['actual']!r}",
            )
        if "node_id_valid" in dom_by_name:
            require(
                dom_by_name["node_id_valid"]["expected"] == "Figma node_id (<digits>:<digits>)"
                and dom_by_name["node_id_valid"]["actual"] == node_id,
                f"{item_id}: node_id_valid disagrees with node_id {node_id!r}",
            )
        if "source_frame_matches_map" in dom_by_name:
            require(
                dom_by_name["source_frame_matches_map"]["expected"] == src_frame
                and dom_by_name["source_frame_matches_map"]["actual"] == src_frame,
                f"{item_id}: source_frame_matches_map disagrees with observed_source_frame {src_frame!r}",
            )
        if "source_node_matches_map" in dom_by_name:
            require(
                dom_by_name["source_node_matches_map"]["expected"] == src_node_id
                and dom_by_name["source_node_matches_map"]["actual"] == src_node_id,
                f"{item_id}: source_node_matches_map disagrees with observed_source_node_id {src_node_id!r}",
            )
        require(screenshots.get("before") is not None, f"{item_id}: passed item missing before screenshot")
        require(screenshots.get("after") is not None, f"{item_id}: passed item missing after screenshot")
    elif status == "failed":
        _check_non_empty_str(item.get("first_failure_assertion"), f"{item_id}.first_failure_assertion")
        require(item.get("defect_classification") in VALID_DEFECT_CLASSES, f"{item_id}.defect_classification invalid")
        has_shot = any(screenshots.get(slot) is not None for slot in ("before", "after", "failure"))
        require(has_shot, f"{item_id}: failed item requires at least one screenshot")
    elif status == "not_run":
        _check_non_empty_str(item.get("not_run_reason"), f"{item_id}.not_run_reason")
        missing = item.get("missing_prerequisites")
        require(isinstance(missing, list) and len(missing) >= 1 and all(isinstance(m, str) and m.strip() for m in missing),
                f"{item_id}.missing_prerequisites must be a non-empty list")
        failing_assertions = [a for a in assertions if a["passed"] is False]
        require(
            not failing_assertions,
            f"{item_id}: not_run item masked failing assertion: {failing_assertions[0]['check']}"
            if failing_assertions else "",
        )

    return item_id, status


def validate_prototype_data(
    proto: object,
    *,
    expected_ids: tuple[str, ...],
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    runner_sha: str | None = None,
    folder: Path | None = None,
) -> dict[str, object]:
    check_sha_binding(candidate_sha, product_sha, uat_pr, runner_sha=runner_sha, require_runner_sha=True)
    require(isinstance(proto, dict), "prototype.json must be an object")
    require(proto.get("schema") == SCHEMA, f"unexpected prototype schema: {proto.get('schema')!r}")
    require(proto.get("product_sha") == product_sha, "prototype product_sha mismatch")
    require(proto.get("target") == product_sha, "prototype target mismatch")
    require(proto.get("tool_sha") == candidate_sha, "prototype tool_sha mismatch")
    require(proto.get("uat_pr") == uat_pr, "prototype uat_pr mismatch")
    require(proto.get("prototype_file_key") == EXPECTED_PROTOTYPE_FILE_KEY, "prototype_file_key mismatch")
    check_uuid(proto.get("run_id"), "prototype.run_id")
    require(isinstance(proto.get("runner_sha"), str) and HEX40.fullmatch(proto["runner_sha"]) is not None,
            "invalid prototype.runner_sha")
    require(proto["runner_sha"] == runner_sha, "prototype runner_sha mismatch")
    session_mode = proto.get("session_mode")
    require(session_mode in VALID_SESSION_MODES, f"invalid session_mode: {session_mode!r}")
    require(proto.get("credentials_read") is False, "credentials_read must be false")
    require(proto.get("paid_action_attempted") is False, "paid_action_attempted must be false")
    require(proto.get("platform") == "win32", "prototype platform must be win32")
    require(proto.get("channel") == "msedge", "prototype channel must be msedge")
    require(proto.get("viewport") == [1440, 900], "prototype viewport must be [1440, 900]")
    require(isinstance(proto.get("edge"), str) and re.fullmatch(r"[1-9]\d*\.\d+\.\d+\.\d+", proto["edge"]),
            "invalid Edge version in prototype.json")
    require(proto.get("outcome") == "finished", f"prototype outcome incomplete: {proto.get('outcome')!r}")

    images = proto.get("images")
    require(isinstance(images, dict), "prototype.images must be an object")
    for name, digest in images.items():
        require(isinstance(name, str) and SAFE_IMAGE_NAME.fullmatch(name), f"unsafe image filename: {name!r}")
        require(isinstance(digest, str) and HEX64.fullmatch(digest), f"invalid image digest for {name}")
        if folder is not None:
            png = check_regular_file(folder / name, name)
            require(sha256_hex(png) == digest, f"image sha256 mismatch: {name}")
            require(len(png) > 100 and png.startswith(PNG_HEADER) and png.endswith(PNG_FOOTER),
                    f"invalid 1440x900 PNG: {name}")

    proto_version_top = proto.get("prototype_version")
    if proto_version_top is not None:
        _check_non_empty_str(proto_version_top, "prototype.prototype_version")

    op_session_top = proto.get("operator_session")
    if session_mode == "unauthenticated_probe":
        require(op_session_top is None, "unauthenticated_probe must have operator_session=null")
    elif op_session_top is not None:
        require(
            isinstance(op_session_top, str) and OPERATOR_SESSION_RE.fullmatch(op_session_top) is not None,
            f"invalid prototype.operator_session: {op_session_top!r}",
        )

    items = proto.get("items")
    require(isinstance(items, list), "prototype.items must be a list")
    expected_set = set(expected_ids)
    seen: dict[str, str] = {}
    seen_images: dict[str, str] = {}
    std_transitions: dict[str, set[tuple[str, str, str]]] = {}
    ind_transitions: dict[str, set[tuple[str, str, str]]] = {}
    parsed_passed: dict[str, dict[str, object]] = {}
    for entry in items:
        item_id, status = _validate_item(
            entry,
            expected_set,
            images,
            folder,
            seen_images,
            session_mode,
            run_prototype_version=proto_version_top if isinstance(proto_version_top, str) else None,
            run_operator_session=op_session_top if isinstance(op_session_top, str) else None,
        )
        require(item_id not in seen, f"duplicate item id: {item_id}")
        seen[item_id] = status
        if status == "passed":
            assert isinstance(entry, dict)
            parsed_passed[item_id] = entry
            meta = PROTOTYPE_ENTRIES[item_id]
            uc = str(meta["uc"])
            sig = (str(entry["node_id"]), str(entry["observed_source_frame"]).strip(), str(entry["observed_destination_frame"]).strip())
            if meta["nav_key"] not in ("09", "10"):
                std_transitions.setdefault(uc, set()).add(sig)
    for item_id, entry in parsed_passed.items():
        meta = PROTOTYPE_ENTRIES[item_id]
        if meta["nav_key"] in ("09", "10"):
            uc = str(meta["uc"])
            sig = (str(entry["node_id"]), str(entry["observed_source_frame"]).strip(), str(entry["observed_destination_frame"]).strip())
            require(
                sig not in std_transitions.get(uc, set()),
                f"{item_id}: independent transition duplicates nav-index..08 transition {sig!r}",
            )
            require(
                sig not in ind_transitions.get(uc, set()),
                f"{item_id}: independent transition duplicates sibling nav-09/10 transition {sig!r}",
            )
            ind_transitions.setdefault(uc, set()).add(sig)
    missing_ids = [item_id for item_id in expected_ids if item_id not in seen]
    require(not missing_ids, f"missing item ids: {missing_ids}")

    summary = {
        "total": len(expected_ids),
        "passed": sum(1 for s in seen.values() if s == "passed"),
        "failed": sum(1 for s in seen.values() if s == "failed"),
        "not_run": sum(1 for s in seen.values() if s == "not_run"),
        "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS - len(expected_ids),
    }
    return {
        "item_statuses": {item_id: seen[item_id] for item_id in expected_ids},
        "summary": summary,
        "images": images,
        "run_id": proto["run_id"],
        "runner_sha": proto["runner_sha"],
        "session_mode": session_mode,
    }


def verify_bundle(
    folder: Path,
    receipt_sha256: str,
    *,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str,
    runner_sha: str | None = None,
    allow_item_failures: bool = False,
    reject_not_run: bool = False,
) -> dict[str, object]:
    check_sha_binding(candidate_sha, product_sha, uat_pr, runner_sha=runner_sha, require_runner_sha=True)
    require(scope in SCOPES, f"unknown scope: {scope}")
    require(HEX64.fullmatch(receipt_sha256) is not None, "invalid receipt sha256")
    require(folder.is_dir(), f"evidence folder not found: {folder}")

    receipt_raw = check_regular_file(folder / "prototype-receipt.json", "prototype-receipt.json")
    require(sha256_hex(receipt_raw) == receipt_sha256, "prototype-receipt.json sha256 mismatch")
    receipt = decode_json(receipt_raw)
    require(isinstance(receipt, dict), "prototype-receipt.json must be an object")

    expected_keys = {
        "schema",
        "run_id",
        "uat_pr",
        "product_sha",
        "target",
        "tool_sha",
        "runner_sha",
        "scope",
        "expected_ids",
        "coverage_sha256",
        "prototype_file_key",
        "prototype_doc_ref",
        "session_mode",
        "credentials_read",
        "paid_action_attempted",
        "prototype_sha256",
        "system",
        "windows",
        "python",
        "node",
        "edge",
        "started_utc",
        "ended_utc",
        "stage",
        "commands",
        "summary",
        "item_statuses",
        "visual_review_required",
        "acceptance",
    }
    require(set(receipt) == expected_keys, "unexpected prototype-receipt.json fields")
    require(receipt["schema"] == SCHEMA, f"wrong receipt schema: {receipt['schema']!r}")
    check_uuid(receipt["run_id"], "receipt.run_id")
    require(receipt["visual_review_required"] is True, "visual_review_required must be true")
    require(receipt["acceptance"] == "pending", "acceptance must remain pending")
    require(receipt["credentials_read"] is False, "credentials_read must be false")
    require(receipt["paid_action_attempted"] is False, "paid_action_attempted must be false")
    require(receipt["prototype_file_key"] == EXPECTED_PROTOTYPE_FILE_KEY, "prototype_file_key mismatch")
    require(receipt["prototype_doc_ref"] == EXPECTED_PROTOTYPE_DOC_REF, "prototype_doc_ref mismatch")
    require(receipt["session_mode"] in VALID_SESSION_MODES, "invalid receipt session_mode")
    require(receipt["uat_pr"] == uat_pr and type(receipt["uat_pr"]) is int, "uat_pr mismatch")
    require(receipt["product_sha"] == product_sha, "receipt product_sha mismatch")
    require(receipt["target"] == product_sha, "receipt target mismatch")
    require(receipt["tool_sha"] == candidate_sha, "receipt tool_sha mismatch")
    require(isinstance(receipt["runner_sha"], str) and HEX40.fullmatch(receipt["runner_sha"]) is not None,
            "invalid receipt runner_sha")
    require(receipt["runner_sha"] == runner_sha, "receipt runner_sha mismatch")
    require(receipt["scope"] == scope, "receipt scope mismatch")
    require(receipt["expected_ids"] == list(SCOPES[scope]), "receipt expected_ids mismatch")
    require(receipt["coverage_sha256"] == COVERAGE_SHA256, "receipt coverage_sha256 mismatch")
    require(isinstance(receipt["prototype_sha256"], str) and HEX64.fullmatch(receipt["prototype_sha256"]),
            "invalid prototype_sha256")
    require(receipt["system"] == "Windows", "system must be Windows")
    require(isinstance(receipt["windows"], str) and re.fullmatch(r"[1-9]\d*\.\d+\.\d+(\.\d+)?", receipt["windows"]),
            "invalid windows version")
    require(isinstance(receipt["python"], str) and re.fullmatch(r"3\.12\.\d+", receipt["python"]),
            "invalid python version")
    require(isinstance(receipt["node"], str) and re.fullmatch(r"v\d+\.\d+\.\d+", receipt["node"]),
            "invalid node version")
    require(tuple(map(int, receipt["node"][1:].split("."))) >= (22, 12, 0), "unsupported Node version")
    require(isinstance(receipt["edge"], str) and re.fullmatch(r"[1-9]\d*\.\d+\.\d+\.\d+", receipt["edge"]),
            "invalid edge version")
    start = datetime.fromisoformat(receipt["started_utc"])
    end = datetime.fromisoformat(receipt["ended_utc"])
    require(start.utcoffset() == timedelta(0) and end.utcoffset() == timedelta(0) and start < end,
            "invalid UTC timestamps")
    require(receipt["stage"] == "closed", f"incomplete run stage: {receipt['stage']!r}")
    commands = receipt["commands"]
    require(isinstance(commands, dict) and set(commands) == {"node", "browser"}
            and type(commands["node"]) is int and commands["node"] == 0
            and type(commands["browser"]) is int and commands["browser"] in (0, 1),
            "commands incomplete or failed")

    proto_raw = check_regular_file(folder / "prototype.json", "prototype.json")
    require(sha256_hex(proto_raw) == receipt["prototype_sha256"], "prototype.json sha256 mismatch")
    proto = decode_json(proto_raw)
    checked = validate_prototype_data(
        proto,
        expected_ids=SCOPES[scope],
        candidate_sha=candidate_sha,
        product_sha=product_sha,
        uat_pr=uat_pr,
        runner_sha=runner_sha,
        folder=folder,
    )
    require(proto["run_id"] == receipt["run_id"], "run_id mismatch (mixed run)")
    require(proto["edge"] == receipt["edge"], "edge mismatch (mixed run)")
    require(proto["session_mode"] == receipt["session_mode"], "session_mode mismatch (mixed run)")
    require(proto["scope"] == receipt["scope"], "scope mismatch")
    require(receipt["item_statuses"] == checked["item_statuses"], "receipt item_statuses mismatch")
    require(receipt["summary"] == checked["summary"], "receipt summary mismatch")

    expected_files = {"prototype-receipt.json", "prototype.json"} | set(checked["images"].keys())
    actual_files = {p.name for p in folder.iterdir()}
    require(actual_files == expected_files, f"unexpected or missing files: {sorted(actual_files ^ expected_files)}")

    summary = checked["summary"]
    assert isinstance(summary, dict)
    if commands["browser"] != 0 and summary["failed"] == 0:
        raise ValueError("browser exited non-zero without recording a failed item")
    if reject_not_run and summary["not_run"] > 0:
        raise ValueError(f"bundle contains {summary['not_run']} not_run item(s); required items cannot be skipped")
    if not allow_item_failures and (summary["failed"] > 0 or commands["browser"] != 0):
        raise ValueError(f"bundle contains {summary['failed']} failed item(s)")

    browser_pass = bool(summary["failed"] == 0 and summary["not_run"] == 0 and commands["browser"] == 0)
    return {
        "schema": SCHEMA,
        "run_id": receipt["run_id"],
        "scope": scope,
        "session_mode": receipt["session_mode"],
        "product_sha": product_sha,
        "tool_sha": candidate_sha,
        "runner_sha": receipt["runner_sha"],
        **summary,
        "images_verified": len(checked["images"]),
        "integrity_only": bool(allow_item_failures),
        "browser_pass": browser_pass and not allow_item_failures,
        "visual_review_required": True,
        "acceptance": "pending",
    }


def collect(
    output: Path,
    *,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str,
    runner_sha: str,
    cdp_url: str | None = None,
    node_map: Path | None = None,
    prototype_version: str | None = None,
) -> int:
    check_no_forbidden_env()
    check_sha_binding(candidate_sha, product_sha, uat_pr, runner_sha=runner_sha, require_runner_sha=True)
    require(scope in SCOPES, f"unknown scope: {scope}")
    if cdp_url is not None:
        check_loopback_cdp(cdp_url)
    session_mode = "existing_authorized_cdp" if cdp_url else "unauthenticated_probe"

    output = output.resolve()
    require(not output.exists(), f"output already exists: {output}")
    require(not output.is_relative_to(REPO_ROOT), "output must be outside repository")

    expected_ids = SCOPES[scope]
    run_id = str(uuid4())
    output.mkdir(parents=True, exist_ok=False)
    receipt_path = output / "prototype-receipt.json"
    commands: dict[str, int | None] = {"node": None, "browser": None}
    report: dict[str, object] = {
        "schema": SCHEMA,
        "run_id": run_id,
        "uat_pr": uat_pr,
        "product_sha": product_sha,
        "target": product_sha,
        "tool_sha": candidate_sha,
        "runner_sha": runner_sha,
        "scope": scope,
        "expected_ids": list(expected_ids),
        "coverage_sha256": COVERAGE_SHA256,
        "prototype_file_key": EXPECTED_PROTOTYPE_FILE_KEY,
        "prototype_doc_ref": EXPECTED_PROTOTYPE_DOC_REF,
        "session_mode": session_mode,
        "credentials_read": False,
        "paid_action_attempted": False,
        "prototype_sha256": None,
        "system": platform.system(),
        "windows": platform.version(),
        "python": platform.python_version(),
        "node": None,
        "edge": None,
        "started_utc": now_utc(),
        "ended_utc": None,
        "stage": "preflight",
        "commands": commands,
        "summary": {
            "total": len(expected_ids),
            "passed": 0,
            "failed": 0,
            "not_run": len(expected_ids),
            "remaining_prototype_nav_not_run": TOTAL_PROTOTYPE_NAV_ITEMS - len(expected_ids),
        },
        "item_statuses": dict.fromkeys(expected_ids, "not_run"),
        "visual_review_required": True,
        "acceptance": "pending",
    }
    write_json(receipt_path, report)

    exit_code = 1
    try:
        node_proc = subprocess.run(
            ["node", "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
        commands["node"] = node_proc.returncode
        require(node_proc.returncode == 0, "node --version failed")
        node_ver = node_proc.stdout.decode("utf-8").strip()
        report["node"] = node_ver
        require(tuple(map(int, node_ver.removeprefix("v").split("."))) >= (22, 12, 0), "Node >=22.12.0 required")

        proto_mjs = Path(__file__).resolve().with_name("prototype.mjs")
        require(proto_mjs.is_file(), f"prototype script not found: {proto_mjs}")
        cmd = [
            "node",
            str(proto_mjs),
            "--output", str(output),
            "--scope", scope,
            "--candidate-sha", candidate_sha,
            "--product-sha", product_sha,
            "--runner-sha", runner_sha,
            "--run-id", run_id,
            "--uat-pr", str(uat_pr),
            "--session-mode", session_mode,
        ]
        if cdp_url:
            cmd.extend(["--cdp-url", cdp_url])
        if node_map is not None:
            cmd.extend(["--node-map", str(node_map.resolve())])
        if prototype_version:
            cmd.extend(["--prototype-version", prototype_version])

        report["stage"] = "browser"
        write_json(receipt_path, report)
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=None, stderr=None)
        try:
            proc.communicate(timeout=1800)
        finally:
            if proc.poll() is None:
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
                else:
                    proc.kill()
                proc.wait(timeout=10)
            commands["browser"] = proc.returncode
        require(commands["browser"] in (0, 1), f"prototype browser exited unexpectedly: {commands['browser']}")
        report["stage"] = "closed"
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Stopped at {report['stage']}: {exc}", flush=True)
    finally:
        report["ended_utc"] = now_utc()
        proto_path = output / "prototype.json"
        if proto_path.is_file():
            try:
                proto_raw = proto_path.read_bytes()
                report["prototype_sha256"] = sha256_hex(proto_raw)
                proto = decode_json(proto_raw)
                if isinstance(proto, dict):
                    report["edge"] = proto.get("edge")
                    if report["stage"] == "closed":
                        checked = validate_prototype_data(
                            proto,
                            expected_ids=expected_ids,
                            candidate_sha=candidate_sha,
                            product_sha=product_sha,
                            uat_pr=uat_pr,
                            runner_sha=runner_sha,
                            folder=output,
                        )
                        report["item_statuses"] = checked["item_statuses"]
                        report["summary"] = checked["summary"]
            except Exception as exc:
                print(f"Prototype evidence validation error: {exc}", flush=True)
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
                runner_sha=runner_sha,
                allow_item_failures=False,
            )
            exit_code = 0 if verify_summary["failed"] == 0 else 1
        except Exception as exc:
            print(f"Receipt verification reported: {exc}", flush=True)
            exit_code = 1
    else:
        exit_code = 1

    print(f"Prototype Receipt SHA-256 {receipt_hash}", flush=True)
    print(json.dumps({
        "stage": report["stage"],
        "run_id": run_id,
        "session_mode": session_mode,
        "commands": commands,
        "summary": report["summary"],
        "acceptance": "pending",
    }, ensure_ascii=False), flush=True)
    return exit_code


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
    )


def evaluate_readme_only_skip(
    repo_root: Path,
    *,
    head_sha: str,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str = FULL_SCOPE,
    event_name: str = "pull_request",
    evidence_sha: str | None = None,
) -> dict[str, object]:
    check_sha_binding(candidate_sha, product_sha, uat_pr)
    require(scope in SCOPES, f"unknown scope: {scope}")

    def _no_skip(reason: str) -> dict[str, object]:
        return {"skip": False, "reason": reason, "head_sha": head_sha, "evidence_sha": evidence_sha, "changed_files": []}

    if event_name != "pull_request":
        return _no_skip(f"event_name {event_name!r} is not pull_request; never skip")
    if scope != FULL_SCOPE:
        return _no_skip(f"scope {scope!r} is not {FULL_SCOPE}; never skip")
    if HEX40.fullmatch(head_sha) is None:
        return _no_skip(f"invalid head_sha format: {head_sha!r}")
    if _run_git(repo_root, "rev-parse", "--is-shallow-repository").stdout.strip() != b"false":
        return _no_skip("repository is shallow")
    if _run_git(repo_root, "rev-parse", "HEAD").stdout.decode("utf-8", "replace").strip() != head_sha:
        return _no_skip("HEAD does not match head_sha")

    show_proc = _run_git(repo_root, "show", f"{head_sha}:{README_REL_PATH}")
    if show_proc.returncode != 0:
        return _no_skip(f"unable to read {README_REL_PATH}")
    text = show_proc.stdout.decode("utf-8", "replace")
    m = re.search(r"^\|\s*收證提交（Commit A）\s*\|\s*`([0-9a-f]{40})`\s*\|$", text, flags=re.MULTILINE)
    target_ev = evidence_sha or (m.group(1) if m else None)
    if not target_ev or HEX40.fullmatch(target_ev) is None or target_ev == head_sha:
        return _no_skip("missing or invalid Commit A SHA in README")
    if _run_git(repo_root, "merge-base", "--is-ancestor", target_ev, head_sha).returncode != 0:
        return _no_skip("Commit A is not ancestor of head_sha")
    diff_proc = _run_git(repo_root, "diff", "--name-only", "--no-renames", "-z", target_ev, head_sha)
    if diff_proc.returncode != 0:
        return _no_skip("git diff failed")
    changed = [p for p in diff_proc.stdout.decode("utf-8").split("\x00") if p]
    allowed = {README_REL_PATH, *SIBLING_README_REL_PATHS}
    if not changed or any(p not in allowed for p in changed) or README_REL_PATH not in changed:
        return _no_skip(f"diff contains disallowed files or lacks {README_REL_PATH}: {changed}")
    return {
        "skip": True,
        "reason": f"README-only follow-up to {target_ev}: {changed}",
        "head_sha": head_sha,
        "evidence_sha": target_ev,
        "changed_files": changed,
    }


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--validate-proto", type=Path, metavar="PROTOTYPE_JSON")
    mode.add_argument("--verify", type=Path)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--check-skip", type=Path, metavar="REPO_ROOT")

    parser.add_argument("--folder", type=Path)
    parser.add_argument("--candidate-sha", default=EXPECTED_TOOL_SHA)
    parser.add_argument("--product-sha", default=EXPECTED_PRODUCT_SHA)
    parser.add_argument("--uat-pr", type=int, default=EXPECTED_UAT_PR)
    parser.add_argument("--scope", choices=sorted(SCOPES), default=FULL_SCOPE)
    parser.add_argument("--runner-sha")
    parser.add_argument("--cdp-url")
    parser.add_argument("--node-map", type=Path)
    parser.add_argument("--prototype-version")
    parser.add_argument("--sha256")
    parser.add_argument("--allow-item-failures", action="store_true")
    parser.add_argument("--reject-not-run", action="store_true")
    parser.add_argument("--head-sha")
    parser.add_argument("--event-name", default="pull_request")
    parser.add_argument("--evidence-sha")
    args = parser.parse_args(argv)

    try:
        if args.validate_proto is not None:
            check_sha_binding(args.candidate_sha, args.product_sha, args.uat_pr, runner_sha=args.runner_sha)
            proto = decode_json(check_regular_file(args.validate_proto.resolve(), args.validate_proto.name))
            checked = validate_prototype_data(
                proto,
                expected_ids=SCOPES[args.scope],
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                runner_sha=args.runner_sha,
                folder=args.folder.resolve() if args.folder is not None else None,
            )
            print(json.dumps({
                "schema": SCHEMA,
                "scope": args.scope,
                "session_mode": checked["session_mode"],
                "summary": checked["summary"],
            }, ensure_ascii=False))
            return 0

        if args.check_skip is not None:
            if not args.head_sha:
                parser.error("--check-skip requires --head-sha")
            decision = evaluate_readme_only_skip(
                args.check_skip.resolve(),
                head_sha=args.head_sha,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                scope=args.scope,
                event_name=args.event_name,
                evidence_sha=args.evidence_sha,
            )
            print(json.dumps(decision, ensure_ascii=False))
            return 0

        if args.verify is not None:
            if not args.sha256:
                parser.error("--verify requires --sha256")
            result = verify_bundle(
                args.verify.resolve(),
                args.sha256,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                scope=args.scope,
                runner_sha=args.runner_sha,
                allow_item_failures=args.allow_item_failures,
                reject_not_run=args.reject_not_run,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0

        if not args.runner_sha:
            parser.error("capture mode requires --runner-sha")
        return collect(
            args.output,
            candidate_sha=args.candidate_sha,
            product_sha=args.product_sha,
            uat_pr=args.uat_pr,
            scope=args.scope,
            runner_sha=args.runner_sha,
            cdp_url=args.cdp_url,
            node_map=args.node_map,
            prototype_version=args.prototype_version,
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(f"Rejected: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run_cli())
