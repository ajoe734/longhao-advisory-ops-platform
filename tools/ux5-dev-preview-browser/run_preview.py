#!/usr/bin/env python3
"""Hosted Chrome collector and strict offline receipt verifier for UX5 dev preview.

NOTE: The GitHub-hosted runner is a SEPARATE execution instance from VM 127.0.0.1:8181.
It verifies the same pinned product SHA (ba92e176...), 936/936 source files from the
VM inventory, and byte-identical built dist assets (index.html, CSS, JS), without
claiming direct browser connectivity to VM 127.0.0.1:8181.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit
import zlib

HERE = Path(__file__).resolve().parent
REPO = "ajoe734/longhao-advisory-ops-platform"
PINNED_PRODUCT_SHA = "ba92e17602bb4f66f6f757eb70810345b0fa29fb"
VM_PREVIEW_ORIGIN = "http://127.0.0.1:8181"
VM_INVENTORY_SHA256 = "75577c91467de8bcaf027fecc561108dfa9be7f65fda415fb7cf4f5cc5dc4fb8"
VM_SOURCE_COUNT = 936
VM_DIST_COUNT = 4
VM_DIST_SHA256 = {
    "apps/admin/dist/index.html": "d6fe06c938402024987c549373a41445061f18b84a91605d21b37e121ac591e4",
    "apps/admin/dist/assets/index-C_h7sKW3.css": "7bc27303656c543d0088a0e75bba0f6df38e360f879ec56f105fdcf46f6ccdee",
    "apps/admin/dist/assets/index-DkeVC8xu.js": "18ab3d027d2f1572abb092ff02446bc2850fb314d724ceff487179a70cce2565",
}
VM_MAP_REL = "apps/admin/dist/assets/index-DkeVC8xu.js.map"
VM_MAP_SHA256 = "cfc30cbc3658751630c5a6d7de3794186bc5fa0f33ad54ad65f340d87e57d87c"
EXPECTED_ENTRY_URL = "/admin/"
EXPECTED_JS_URL = "/admin/assets/index-DkeVC8xu.js"
EXPECTED_CSS_URL = "/admin/assets/index-C_h7sKW3.css"
ARCHIVE_PATHS = ("apps/api", "apps/admin", "workers", "project/module-manifest.json", "events", "api")
DIST_PREFIX = "apps/admin/dist/"
TOOL_FILES = (
    ".github/workflows/ux5-dev-preview-browser.yml",
    "tools/ux5-dev-preview-browser/run_preview.py",
    "tools/ux5-dev-preview-browser/preview.mjs",
    "tools/ux5-dev-preview-browser/test_receipt.py",
)
SCREENS = ("S00.2", "S05.1", "S14.1")
VIEWPORT = [1440, 900]
SENSITIVE_HEADERS = {"authorization", "cookie", "set-cookie", "proxy-authorization", "x-api-key"}
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.I)
BASIC_RE = re.compile(r"Basic\s+[A-Za-z0-9+/=]+", re.I)
DEV_TOKEN_RE = re.compile(r"(?:\"value\"\s*:\s*\")dev-[A-Za-z0-9._:-]+", re.I)
LOOPBACK_ORIGIN_RE = re.compile(r"^http://127\.0\.0\.1:[1-9]\d{3,4}$")


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    require(path.is_file() and not path.is_symlink(), f"missing or symlink file: {path.name}")
    return sha256_bytes(path.read_bytes())


def compute_tool_files_sha256(tool_root: Path) -> str:
    lines = []
    for rel in sorted(TOOL_FILES):
        target = tool_root / rel
        lines.append(f"{sha256_file(target)}  {rel}\n")
    return sha256_bytes("".join(lines).encode("utf-8"))


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def verify_checkout(root: Path, expected_sha: str) -> str:
    require(bool(SHA40_RE.fullmatch(expected_sha)), f"invalid full SHA: {expected_sha}")
    actual = git(root, "rev-parse", "HEAD")
    require(actual == expected_sha, f"checkout SHA mismatch: actual={actual} expected={expected_sha}")
    status = git(root, "status", "--porcelain", "--untracked-files=no")
    require(status == "", f"dirty tracked checkout at {root}: {status}")
    return git(root, "rev-parse", "HEAD^{tree}")


def parse_vm_inventory(doc_path: Path, expected_sha256: str = VM_INVENTORY_SHA256) -> tuple[dict[str, str], dict[str, str]]:
    text = doc_path.read_text(encoding="utf-8")
    match = re.search(r"<!-- BEGIN inventory -->\n+```text\n(.*?)```", text, re.S)
    require(match is not None, "inventory block missing in evidence document")
    raw = match.group(1).encode("utf-8")
    actual_digest = sha256_bytes(raw)
    require(actual_digest == expected_sha256, f"inventory SHA-256 mismatch: actual={actual_digest} expected={expected_sha256}")
    sources: dict[str, str] = {}
    dist: dict[str, str] = {}
    for line in match.group(1).splitlines():
        digest, rel = line.split("  ", 1)
        require(bool(SHA64_RE.fullmatch(digest)), f"invalid inventory digest for {rel}")
        if rel.startswith(DIST_PREFIX):
            dist[rel] = digest
        else:
            sources[rel] = digest
    require(len(sources) == VM_SOURCE_COUNT, f"expected {VM_SOURCE_COUNT} source entries, got {len(sources)}")
    require(len(dist) == VM_DIST_COUNT, f"expected {VM_DIST_COUNT} dist entries, got {len(dist)}")
    return sources, dist


def archive_sources(product_root: Path, product_sha: str) -> dict[str, str]:
    raw = subprocess.check_output(
        ["git", "-C", str(product_root), "archive", "--format=tar", product_sha, "--", *ARCHIVE_PATHS]
    )
    out: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        for member in tar.getmembers():
            if member.isfile():
                fh = tar.extractfile(member)
                require(fh is not None, f"unreadable tar member: {member.name}")
                out[member.name] = sha256_bytes(fh.read())
    return out


def sanitize_har(har: dict, secret_values: list[str] | None = None) -> tuple[dict, str]:
    """Strip auth/cookies/payloads from a HAR 1.2 dict and verify zero credential leakage."""
    cleaned = copy.deepcopy(har)
    entries = cleaned.get("log", {}).get("entries")
    require(isinstance(entries, list), "HAR log.entries must be a list")
    for entry in entries:
        req = entry.get("request")
        if isinstance(req, dict):
            for header in req.get("headers", []):
                if isinstance(header, dict) and str(header.get("name", "")).lower() in SENSITIVE_HEADERS:
                    header["value"] = "[REDACTED]"
            req.pop("cookies", None)
            req.pop("postData", None)
        resp = entry.get("response")
        if isinstance(resp, dict):
            for header in resp.get("headers", []):
                if isinstance(header, dict) and str(header.get("name", "")).lower() in SENSITIVE_HEADERS:
                    header["value"] = "[REDACTED]"
            resp.pop("cookies", None)
            content = resp.get("content")
            if isinstance(content, dict):
                content.pop("text", None)
    serialized = json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n"
    require(not BEARER_RE.search(serialized), "sanitized HAR leaked Bearer token")
    require(not BASIC_RE.search(serialized), "sanitized HAR leaked Basic token")
    for secret in secret_values or []:
        require(not secret or secret not in serialized, "sanitized HAR leaked secret value")
    return cleaned, serialized


def check_png(data: bytes, expected_size: tuple[int, int] = (1440, 900)) -> None:
    """Verify full PNG structure, CRC32 checksums, dimensions, zlib stream, and non-blank pixels."""
    exp_w, exp_h = expected_size
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "PNG signature invalid")
    offset = 8
    compressed = bytearray()
    channels = None
    saw_iend = False
    while offset < len(data):
        require(offset + 12 <= len(data), "PNG chunk truncated")
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + size
        require(end + 4 <= len(data), "PNG chunk payload truncated")
        actual_crc = zlib.crc32(data[offset + 4:end]) & 0xFFFFFFFF
        expected_crc = struct.unpack_from(">I", data, end)[0]
        require(actual_crc == expected_crc, f"PNG CRC32 mismatch in {kind!r}")
        payload = data[offset + 8:end]
        if offset == 8:
            require(kind == b"IHDR" and size == 13, "PNG IHDR invalid")
            w, h, depth, color, compression, filters, interlace = struct.unpack(">IIBBBBB", payload)
            require(
                (w, h, depth, compression, filters, interlace) == (exp_w, exp_h, 8, 0, 0, 0) and color in (2, 6),
                f"PNG viewport/format mismatch: {(w, h, depth, color, compression, filters, interlace)}",
            )
            channels = 3 if color == 2 else 4
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            require(size == 0 and end + 4 == len(data), "PNG IEND tail invalid")
            saw_iend = True
            break
        offset = end + 4
    require(saw_iend and channels is not None, "PNG incomplete (missing IEND or IHDR)")
    expected_len = (exp_w * channels + 1) * exp_h
    decoder = zlib.decompressobj()
    try:
        pixels = decoder.decompress(bytes(compressed), expected_len + 1)
    except zlib.error as exc:
        raise ValueError(f"PNG zlib stream invalid: {exc}") from exc
    require(len(pixels) == expected_len and decoder.eof and not decoder.unused_data, "PNG pixel stream length mismatch")
    stride = exp_w * channels + 1
    require(max(pixels[::stride]) <= 4, "PNG filter bytes invalid")
    # Ensure screenshot is not a completely blank single-color canvas.
    require(len(set(pixels[::97])) > 8, "PNG screenshot appears blank/uniform")


def _check_har_file(screen_id: str, har_path: Path, expected_origin: str, screen: dict) -> list[dict]:
    raw_text = har_path.read_text(encoding="utf-8")
    require(not BEARER_RE.search(raw_text), f"{screen_id}: HAR leaked Bearer token")
    require(not BASIC_RE.search(raw_text), f"{screen_id}: HAR leaked Basic token")
    require(not DEV_TOKEN_RE.search(raw_text), f"{screen_id}: HAR leaked dev-* header token")
    har = json.loads(raw_text)
    entries = har.get("log", {}).get("entries")
    require(isinstance(entries, list) and len(entries) > 0, f"{screen_id}: HAR entries empty")

    favicon = screen.get("favicon")
    require(isinstance(favicon, dict), f"{screen_id}: missing favicon section")
    favicon_404_seen = False
    ok_paths: set[str] = set()
    ok_urls: list[tuple[str, str, int]] = []

    for idx, entry in enumerate(entries):
        req = entry.get("request", {})
        resp = entry.get("response", {})
        for side_name, side in (("request", req), ("response", resp)):
            require(not side.get("cookies"), f"{screen_id}: HAR entry {idx} {side_name} contains cookies")
            for header in side.get("headers", []):
                name = str(header.get("name", "")).lower()
                value = str(header.get("value", ""))
                if name in SENSITIVE_HEADERS:
                    require(value == "[REDACTED]", f"{screen_id}: HAR entry {idx} unsanitized header {name}")
        require("postData" not in req, f"{screen_id}: HAR entry {idx} contains request.postData")
        content = resp.get("content")
        if isinstance(content, dict):
            require("text" not in content, f"{screen_id}: HAR entry {idx} contains response.content.text")

        url_str = req.get("url", "")
        parsed = urlsplit(url_str)
        actual_origin = f"{parsed.scheme}://{parsed.netloc}"
        require(actual_origin == expected_origin, f"{screen_id}: HAR contains non-runner origin {actual_origin}")
        status = resp.get("status")
        require(isinstance(status, int), f"{screen_id}: HAR entry {idx} invalid HTTP status")

        if parsed.path == "/favicon.ico" and status == 404:
            favicon_404_seen = True
            require(
                favicon.get("requested") is True and favicon.get("status") == 404,
                f"{screen_id}: /favicon.ico 404 present in HAR but not separated in receipt.favicon",
            )
            continue

        require(200 <= status < 400, f"{screen_id}: blocking HTTP {status} on {parsed.path}")
        if status == 200:
            ok_paths.add(parsed.path)
            ok_urls.append((parsed.path, parsed.query, status))

    if favicon.get("requested") is True and favicon.get("status") == 404:
        require(favicon_404_seen, f"{screen_id}: receipt.favicon claims 404 but HAR has no /favicon.ico 404")

    for required_path in (EXPECTED_ENTRY_URL, EXPECTED_JS_URL, EXPECTED_CSS_URL):
        require(required_path in ok_paths, f"{screen_id}: HAR missing HTTP 200 for {required_path}")

    return ok_urls


def _check_console_file(screen_id: str, console_path: Path, screen: dict) -> None:
    require(screen.get("blocking_console_errors") == [], f"{screen_id}: blocking_console_errors not empty")
    require(screen.get("pageerrors") == [], f"{screen_id}: pageerrors not empty")
    require(screen.get("request_failures") == [], f"{screen_id}: request_failures not empty")
    require(screen.get("blocked_external_requests") == [], f"{screen_id}: blocked_external_requests not empty")

    text = console_path.read_text(encoding="utf-8")
    require("blocking_console_errors=0" in text, f"{screen_id}: console log missing blocking_console_errors=0")
    require("pageerrors=0" in text, f"{screen_id}: console log missing pageerrors=0")
    require("request_failures=0" in text, f"{screen_id}: console log missing request_failures=0")
    require("blocked_external_requests=0" in text, f"{screen_id}: console log missing blocked_external_requests=0")

    favicon = screen.get("favicon", {})
    for line in text.splitlines():
        if "[pageerror]" in line or "[requestfailed]" in line or "[blocked_external]" in line:
            raise ValueError(f"{screen_id}: blocking entry in console log: {line}")
        if "[error]" in line:
            require(
                "[FAVICON_404_SEPARATED]" in line
                and favicon.get("requested") is True
                and favicon.get("status") == 404,
                f"{screen_id}: non-favicon console error in log: {line}",
            )


def _check_screen_contract(screen_id: str, screen: dict, ok_urls: list[tuple[str, str, int]]) -> None:
    assertions = screen.get("assertions", {})
    excerpt = screen.get("visible_excerpt", "")
    require(isinstance(excerpt, str) and bool(excerpt.strip()), f"{screen_id}: empty visible_excerpt")

    if screen_id == "S00.2":
        cid = screen.get("customer_id", "")
        require(bool(UUID_RE.fullmatch(cid)), f"S00.2: invalid customer_id {cid!r}")
        require(screen.get("start_hash") == "#/customers", "S00.2: wrong start_hash")
        require(screen.get("end_hash") == f"#/customers/{cid}", "S00.2: wrong end_hash")
        require(
            any(p == "/api/v1/customers" and parse_qs(q).get("limit") == ["50"] for p, q, _ in ok_urls),
            "S00.2: HAR missing 200 GET /api/v1/customers?limit=50",
        )
        require(
            any(p == f"/api/v1/customers/{cid}/360" for p, _, _ in ok_urls),
            f"S00.2: HAR missing 200 GET /api/v1/customers/{cid}/360",
        )
        require(assertions.get("customer_360_status") == 200, "S00.2: customer_360_status != 200")
        require("合成客戶甲" in excerpt, "S00.2: visible_excerpt missing 合成客戶甲")

    elif screen_id == "S05.1":
        require(screen.get("start_hash") == "#/research/candidates", "S05.1: wrong start_hash")
        require(screen.get("end_hash") == "#/research/candidates/decision-inbox", "S05.1: wrong end_hash")
        require(
            any(p == "/api/v1/research-candidates" and parse_qs(q).get("limit") == ["50"] for p, q, _ in ok_urls),
            "S05.1: HAR missing 200 GET /api/v1/research-candidates?limit=50",
        )
        require(
            any(p == "/api/v1/decision-cases" for p, _, _ in ok_urls),
            "S05.1: HAR missing 200 GET /api/v1/decision-cases",
        )
        require(assertions.get("decision_cases_status") == 200, "S05.1: decision_cases_status != 200")
        require(assertions.get("item_count") == 2, "S05.1: item_count != 2")
        require(assertions.get("visible_row_count") == 2, "S05.1: visible_row_count != 2")
        require("決策收件與事件工作頁" in excerpt, "S05.1: visible_excerpt missing 決策收件與事件工作頁")

    elif screen_id == "S14.1":
        require(screen.get("start_hash") == "#/support", "S14.1: wrong start_hash")
        require(screen.get("end_hash") == "#/support", "S14.1: end_hash must remain #/support")
        require(
            any(p == "/api/v1/service-cases" and parse_qs(q).get("queue") == ["support"] for p, q, _ in ok_urls),
            "S14.1: HAR missing 200 GET /api/v1/service-cases?queue=support",
        )
        require(
            any(
                p == "/api/v1/service-schedule"
                and parse_qs(q).get("limit") == ["25"]
                and parse_qs(q).get("view") == ["unscheduled"]
                for p, q, _ in ok_urls
            ),
            "S14.1: HAR missing 200 GET /api/v1/service-schedule?limit=25&view=unscheduled",
        )
        require(assertions.get("service_schedule_status") == 200, "S14.1: service_schedule_status != 200")
        require(assertions.get("item_count") == 0, "S14.1: item_count != 0")
        require(assertions.get("source_state") == "complete", "S14.1: source_state != complete")
        require("目前沒有待安排的到期義務" in excerpt, "S14.1: visible_excerpt missing empty schedule heading")


def verify_receipt(
    folder: Path,
    *,
    expected_product_sha: str,
    expected_tool_sha: str,
    expected_run_id: str,
    expected_channel: str,
    expected_receipt_sha256: str,
    vm_doc: Path | None = None,
) -> dict:
    """Strictly verify receipt.json and all 9 original artifacts offline."""
    receipt_path = folder / "receipt.json"
    require(receipt_path.is_file() and not receipt_path.is_symlink(), "missing or symlink receipt.json")
    raw_receipt = receipt_path.read_bytes()
    actual_sha = sha256_bytes(raw_receipt)
    require(
        bool(SHA64_RE.fullmatch(expected_receipt_sha256)) and actual_sha == expected_receipt_sha256,
        f"receipt SHA-256 mismatch: actual={actual_sha} expected={expected_receipt_sha256}",
    )
    trace = json.loads(raw_receipt.decode("utf-8"))

    # 1. Binding
    binding = trace.get("binding", {})
    require(binding.get("repository") == REPO, f"unexpected repository: {binding.get('repository')}")
    require(binding.get("product_sha") == expected_product_sha == PINNED_PRODUCT_SHA, "product_sha mismatch")
    require(binding.get("tool_sha") == expected_tool_sha and bool(SHA40_RE.fullmatch(expected_tool_sha)), "tool_sha mismatch")
    require(binding.get("run_id") == expected_run_id and bool(expected_run_id), "run_id mismatch")
    require(binding.get("channel") == expected_channel == "chrome", "channel mismatch")
    require(bool(SHA40_RE.fullmatch(str(binding.get("product_tree", "")))), "invalid product_tree")
    require(bool(SHA40_RE.fullmatch(str(binding.get("tool_tree", "")))), "invalid tool_tree")
    require(bool(SHA64_RE.fullmatch(str(binding.get("tool_files_sha256", "")))), "invalid tool_files_sha256")

    # 2. Instance boundary (runner != VM 8181)
    boundary = trace.get("instance_boundary", {})
    require(boundary.get("same_instance_as_vm_8181") is False, "must declare same_instance_as_vm_8181=False")
    require(boundary.get("direct_vm_8181_verification") is False, "must declare direct_vm_8181_verification=False")
    require(boundary.get("vm_preview_origin") == VM_PREVIEW_ORIGIN, "vm_preview_origin mismatch")
    runner_origin = str(boundary.get("runner_origin", ""))
    require(bool(LOOPBACK_ORIGIN_RE.fullmatch(runner_origin)), f"invalid runner_origin: {runner_origin}")

    # 3. VM version & asset comparison
    if vm_doc is not None:
        parse_vm_inventory(vm_doc, VM_INVENTORY_SHA256)
    vm_cmp = trace.get("vm_comparison", {})
    require(vm_cmp.get("vm_product_sha") == PINNED_PRODUCT_SHA, "vm_product_sha mismatch")
    require(vm_cmp.get("vm_inventory_sha256") == VM_INVENTORY_SHA256, "vm_inventory_sha256 mismatch")
    require(vm_cmp.get("source_files_matched") == VM_SOURCE_COUNT, "source_files_matched != 936")
    require(vm_cmp.get("source_mismatches") == 0, "source_mismatches != 0")
    core_assets = vm_cmp.get("core_dist_assets", {})
    for rel, expected_digest in VM_DIST_SHA256.items():
        row = core_assets.get(rel, {})
        require(row.get("vm_sha256") == expected_digest, f"vm_sha256 mismatch for {rel}")
        require(row.get("runner_built_sha256") == expected_digest, f"runner_built_sha256 mismatch for {rel}")
        require(row.get("runner_http_sha256") == expected_digest, f"runner_http_sha256 mismatch for {rel}")
        require(row.get("matches_vm_8181") is True, f"matches_vm_8181 must be True for {rel}")

    # 4. Health, seed summary & API negative checks
    health = trace.get("health", {})
    require(health.get("live_status") == 200 and health.get("ready_status") == 200, "health status != 200")
    require(health.get("admin_redirect_status") == 307, "/admin redirect != 307")
    ready = health.get("ready", {})
    require(ready.get("status") == "ready", "readiness status != ready")
    require(ready.get("environment") == "development", "environment != development")
    require(ready.get("provider_mode") == "synthetic", "provider_mode != synthetic")
    require(ready.get("module_count") == 14 and ready.get("loaded_modules") == 14, "loaded modules != 14/14")
    require(ready.get("event_contracts") == 83, "event_contracts != 83")
    require(ready.get("release_gate_passed") is True, "release_gate_passed != True")

    seed = trace.get("seed_summary", {})
    require(seed.get("failures") == 0, f"seed failures != 0: {seed.get('failures')}")
    require(seed.get("requests") == 94, f"seed requests != 94: {seed.get('requests')}")
    require(seed.get("relayed_events") == 41, f"seed relayed_events != 41: {seed.get('relayed_events')}")

    neg = trace.get("api_negative_checks", {})
    require(neg.get("platform_admin_modules_status") == 200, "platform-admin modules != 200")
    require(neg.get("sales_modules_status") == 403, "sales modules != 403")
    require(neg.get("unauthenticated_customers_status") == 401, "unauthenticated customers != 401")

    # 5. Exact 3 screens and all 9 original artifacts
    screens = trace.get("screens")
    require(isinstance(screens, list), "screens must be a list")
    require(tuple(s.get("id") for s in screens) == SCREENS, f"expected exact screens {SCREENS}")

    for screen in screens:
        sid = screen["id"]
        require(screen.get("status") == "passed", f"{sid}: status != passed")
        require(screen.get("viewport") == VIEWPORT, f"{sid}: viewport != {VIEWPORT}")
        require(screen.get("locale") == "zh-TW", f"{sid}: locale != zh-TW")
        browser = screen.get("browser", {})
        require(browser.get("brand") == "Google Chrome" and bool(browser.get("version")), f"{sid}: invalid browser info")

        files = screen.get("files", {})
        expected_files = {
            "har": f"{sid}.har",
            "console": f"{sid}.console.txt",
            "screenshot": f"{sid}.png",
        }
        for key, filename in expected_files.items():
            meta = files.get(key)
            require(isinstance(meta, dict) and meta.get("path") == filename, f"{sid}: wrong {key} filename")
            target = folder / filename
            require(target.is_file() and not target.is_symlink(), f"{sid}: missing or symlink {filename}")
            data = target.read_bytes()
            require(len(data) == meta.get("bytes"), f"{sid}: byte length mismatch for {filename}")
            require(sha256_bytes(data) == meta.get("sha256"), f"{sid}: SHA-256 mismatch for {filename}")

        check_png((folder / f"{sid}.png").read_bytes(), tuple(VIEWPORT))
        ok_urls = _check_har_file(sid, folder / f"{sid}.har", runner_origin, screen)
        _check_console_file(sid, folder / f"{sid}.console.txt", screen)
        _check_screen_contract(sid, screen, ok_urls)

    return trace


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _compare_dist(product_root: Path) -> tuple[dict[str, dict], dict]:
    core: dict[str, dict] = {}
    for rel, vm_sha in VM_DIST_SHA256.items():
        target = product_root / rel
        built_sha = sha256_file(target)
        require(
            built_sha == vm_sha,
            f"built dist mismatch vs VM 8181 for {rel}: built={built_sha} vm={vm_sha}",
        )
        core[rel] = {
            "vm_sha256": vm_sha,
            "runner_built_sha256": built_sha,
            "matches_vm_8181": True,
        }
    map_path = product_root / VM_MAP_REL
    map_sha = sha256_file(map_path)
    map_info = {
        "path": VM_MAP_REL,
        "vm_sha256": VM_MAP_SHA256,
        "runner_built_sha256": map_sha,
        "matches_vm_8181": map_sha == VM_MAP_SHA256,
        "note": (
            "byte-identical"
            if map_sha == VM_MAP_SHA256
            else "sourcemap path prefixes differ across build directories; core html/css/js match VM 8181 byte-for-byte"
        ),
    }
    return core, map_info


def cmd_collect(args: argparse.Namespace) -> int:
    product_root = Path(args.product).resolve()
    tool_root = Path(args.tool).resolve()
    out_dir = Path(args.out).resolve()
    vm_doc = Path(args.vm_doc).resolve()

    product_tree = verify_checkout(product_root, args.product_sha)
    tool_tree = verify_checkout(tool_root, args.tool_sha)
    require(args.product_sha == PINNED_PRODUCT_SHA, f"product_sha must match pinned VM SHA {PINNED_PRODUCT_SHA}")
    tool_files_sha256 = compute_tool_files_sha256(tool_root)

    vm_sources, _vm_dist = parse_vm_inventory(vm_doc, VM_INVENTORY_SHA256)
    product_sources = archive_sources(product_root, args.product_sha)
    mismatches = sorted(set(vm_sources.items()) ^ set(product_sources.items()))
    require(not mismatches, f"product archive differs from VM inventory: {mismatches[:4]}")

    core_dist, map_info = _compare_dist(product_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    port = _find_free_port()
    origin = f"http://127.0.0.1:{port}"

    binding = {
        "repository": REPO,
        "product_sha": args.product_sha,
        "tool_sha": args.tool_sha,
        "product_tree": product_tree,
        "tool_tree": tool_tree,
        "tool_files_sha256": tool_files_sha256,
        "run_id": args.run_id,
        "channel": args.channel,
    }
    expected_assets = {
        EXPECTED_ENTRY_URL: VM_DIST_SHA256["apps/admin/dist/index.html"],
        EXPECTED_CSS_URL: VM_DIST_SHA256["apps/admin/dist/assets/index-C_h7sKW3.css"],
        EXPECTED_JS_URL: VM_DIST_SHA256["apps/admin/dist/assets/index-DkeVC8xu.js"],
    }

    seed_summary: dict | None = None
    captured_lines: list[str] = []

    with tempfile.TemporaryDirectory(prefix="ux5-dev-preview-") as state_tmp:
        env = os.environ.copy()
        env.update(
            {
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1",
                "PYTHONPATH": str(product_root / "apps/api/src"),
                "LONGHAO_ENV": "development",
                "LONGHAO_SYNTHETIC_PROVIDERS": "true",
                "LONGHAO_BIND_HOST": "127.0.0.1",
                "LONGHAO_PORT": str(port),
                "LONGHAO_ADMIN_ROOT": str(product_root / "apps/admin/dist"),
                "LONGHAO_MODULE_MANIFEST": str(product_root / "project/module-manifest.json"),
                "LONGHAO_EVENT_REGISTRY": str(product_root / "events/registry.json"),
                "LONGHAO_DECISION_SQLITE_PATH": str(Path(state_tmp) / "m05-decision-inbox.sqlite"),
                "XDG_STATE_HOME": state_tmp,
            }
        )
        proc = subprocess.Popen(
            [sys.executable, "-B", "-m", "longhao_platform.main", "--port", str(port), "--seed", "demo"],
            cwd=product_root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

        def _reader() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                captured_lines.append(line.rstrip("\n"))

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()
        try:
            # Wait briefly for seed summary line before launching browser.
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"runner preview server exited early ({proc.returncode}): {captured_lines[-10:]}")
                for line in captured_lines:
                    if line.startswith("{") and '"seeded_customers"' in line:
                        seed_summary = json.loads(line)
                        break
                if seed_summary is not None:
                    break
                time.sleep(0.25)
            require(seed_summary is not None, f"timed out waiting for seed summary: {captured_lines[-10:]}")
            require(seed_summary.get("failures") == 0, f"seed failures != 0: {seed_summary}")

            node_input = json.dumps(
                {
                    "binding": binding,
                    "expected_assets": expected_assets,
                    "vm_preview_origin": VM_PREVIEW_ORIGIN,
                }
            )
            node_res = subprocess.run(
                ["node", str(HERE / "preview.mjs"), origin, str(out_dir), str(product_root)],
                cwd=product_root,
                input=node_input,
                text=True,
                env=env,
            )
            require(node_res.returncode == 0, f"preview.mjs exited {node_res.returncode}")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            reader_thread.join(timeout=5)

    browser_result_path = out_dir / "browser-result.json"
    browser_result = json.loads(browser_result_path.read_text(encoding="utf-8"))
    browser_result_path.unlink()

    served = browser_result["served_assets"]
    core_dist["apps/admin/dist/index.html"]["runner_http_sha256"] = served[EXPECTED_ENTRY_URL]["sha256"]
    core_dist["apps/admin/dist/assets/index-C_h7sKW3.css"]["runner_http_sha256"] = served[EXPECTED_CSS_URL]["sha256"]
    core_dist["apps/admin/dist/assets/index-DkeVC8xu.js"]["runner_http_sha256"] = served[EXPECTED_JS_URL]["sha256"]

    trace = {
        "schema": "ux5-dev-preview-browser-receipt/v1",
        "binding": binding,
        "instance_boundary": {
            "same_instance_as_vm_8181": False,
            "direct_vm_8181_verification": False,
            "vm_preview_origin": VM_PREVIEW_ORIGIN,
            "runner_origin": origin,
            "note": (
                "GitHub-hosted Chrome runner executed an isolated loopback instance built from the same pinned "
                "product SHA and matching all 936 source files plus byte-identical index.html/CSS/JS digests; "
                "it did not connect directly to VM 127.0.0.1:8181."
            ),
        },
        "vm_comparison": {
            "vm_product_sha": PINNED_PRODUCT_SHA,
            "vm_inventory_sha256": VM_INVENTORY_SHA256,
            "source_files_matched": len(product_sources),
            "source_mismatches": 0,
            "core_dist_assets": core_dist,
            "sourcemap": map_info,
        },
        "platform": browser_result["platform"],
        "os_version": browser_result["os_version"],
        "health": browser_result["health"],
        "seed_summary": seed_summary,
        "api_negative_checks": browser_result["api_negative_checks"],
        "screens": browser_result["screens"],
    }

    receipt_path = out_dir / "receipt.json"
    receipt_bytes = (json.dumps(trace, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    receipt_path.write_bytes(receipt_bytes)
    digest = sha256_bytes(receipt_bytes)
    print(f"Receipt SHA256 {digest}")
    print(
        f"PASS collect: product={args.product_sha} tool={args.tool_sha} "
        f"sources={len(product_sources)} screens={len(trace['screens'])}"
    )
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    vm_doc = Path(args.vm_doc).resolve() if args.vm_doc else None
    trace = verify_receipt(
        Path(args.dir).resolve(),
        expected_product_sha=args.product_sha,
        expected_tool_sha=args.tool_sha,
        expected_run_id=args.run_id,
        expected_channel=args.channel,
        expected_receipt_sha256=args.receipt_sha256,
        vm_doc=vm_doc,
    )
    print(
        f"PASS verify: product={trace['binding']['product_sha']} tool={trace['binding']['tool_sha']} "
        f"screens={len(trace['screens'])} same_instance_as_vm_8181={trace['instance_boundary']['same_instance_as_vm_8181']}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_collect = sub.add_parser("collect", help="Run hosted Chrome collector against pinned product SHA")
    p_collect.add_argument("--product", required=True)
    p_collect.add_argument("--tool", required=True)
    p_collect.add_argument("--out", required=True)
    p_collect.add_argument("--product-sha", required=True)
    p_collect.add_argument("--tool-sha", required=True)
    p_collect.add_argument("--run-id", required=True)
    p_collect.add_argument("--channel", default="chrome")
    p_collect.add_argument("--vm-doc", required=True)
    p_collect.set_defaults(func=cmd_collect)

    p_verify = sub.add_parser("verify", help="Verify downloaded receipt and originals strictly offline")
    p_verify.add_argument("--dir", required=True)
    p_verify.add_argument("--product-sha", required=True)
    p_verify.add_argument("--tool-sha", required=True)
    p_verify.add_argument("--run-id", required=True)
    p_verify.add_argument("--channel", default="chrome")
    p_verify.add_argument("--receipt-sha256", required=True)
    p_verify.add_argument("--vm-doc")
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
