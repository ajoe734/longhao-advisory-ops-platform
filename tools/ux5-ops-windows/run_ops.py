"""Run only on a hosted Windows runner with two pinned checkouts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

HERE = Path(__file__).resolve().parent
PINNED_PRODUCT_SHA = "7f6a5ce403f11a540ae6f7ed5ec7c5f29bafea70"
JOURNEYS_REL_PATH = "apps/admin/tests/ux5/UX5-OPS/journeys.mjs"
EXPECTED_PROVIDER = {"original_lookups": 1, "sends": 0, "reference": "synthetic-ops-original"}
DENIALS = ["此身分沒有原業務的恢復權限", "此身分沒有可查的資安事件清單", "此區內容需要授權角色"]
CASES = {
    "denied": (len(DENIALS), []),
    "delivery": (3, ["query_original", "close"]),
    "vendor": (4, ["submit", "approve", "begin_exit", "check_exit"]),
    "incident": (2, ["assess", "contain", "preserve"]),
    "privacy": (2, ["receive", "refresh"]),
    "returned": (2, ["request", "return"]),
    "drill": (9, ["request", "approve", "run", "request", "approve", "run", "verify"]),
}
TRACE_FIELDS = ("status", "steps", "writes", "blocked_reasons", "failure", "failure_screenshot", "tool_error")
FAILURE_KINDS = ("product_failure", "journey_timeout")
DEFECT_ATTRIBUTIONS = ("journey_script", "product")
ALLOWED_DEFECT_KEYS = {
    "defect_id",
    "attribution",
    "repro",
    "summary",
    "journeys_sha256",
    "product_sha",
    "failure_kind",
    "failure_name",
    "step_index",
    "step_labels",
    "writes_actions",
    "message_pattern",
    "message_contains",
}
# Registered reproducible defects that may not block tool-only merges.
# Entries must map case_name -> {"defect_id": str, "attribution": str, "repro": str, "summary": str}
# and include strict scope predicates so unrelated failures still block.
KNOWN_DEFECTS = {
    "vendor": {
        "defect_id": "UX5-OPS-JOURNEYS-VENDOR-ELIGIBILITY",
        "attribution": "journey_script",
        "repro": (
            "apps/admin/tests/ux5/UX5-OPS/journeys.mjs:82 omits clicking "
            "\"查核本版取用資格\" before \"啟動退出查證\" (required by "
            "VendorGovernanceWorkbench.tsx:84,347-349 and exercised in "
            "tests/modules/recovery/ux5-governance-queues.test.mjs:175). "
            "Reproduced in PR #769 run 53009901473 attempt 1 (vendor-failure.png)."
        ),
        "summary": (
            "Pinned journeys.mjs omission (NOT a product defect in "
            "VendorGovernanceWorkbench.tsx). Outside UX5-OPS-DEV-30 write scope; "
            "handed back to UX5-OPS."
        ),
        "journeys_sha256": "1c98ad3ff1d32b607e00d6beb2a911e43ae7089071763753bffcc8a8aee9af2c",
        "failure_kind": "journey_timeout",
        "failure_name": "TimeoutError",
        "step_index": 2,
        "step_labels": ["待異人核定 · v1", "已核定 · v2"],
        "writes_actions": ["submit", "approve"],
        "message_pattern": r'^page\.waitForResponse: Timeout \d+ms exceeded while waiting for event "response"(?:\n|$)',
    }
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha256_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unique_object(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "duplicate JSON key")
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def verify_png(path):
    """Validate an 8-bit 1440x900 PNG, including chunk CRCs, trailer, and IDAT scanlines."""
    require(path.is_file() and not path.is_symlink(), "missing or symlink PNG")
    data = path.read_bytes()
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "PNG signature")
    pos, compressed, stride = 8, bytearray(), 0
    while pos < len(data):
        require(pos + 8 <= len(data), "PNG truncated header")
        n, tag = struct.unpack_from(">I4s", data, pos)
        start = pos + 8
        end = start + n
        require(end + 4 <= len(data), "PNG truncated chunk")
        expected_crc = int.from_bytes(data[end:end + 4], "big")
        actual_crc = zlib.crc32(data[pos + 4:end]) & 0xffffffff
        require(actual_crc == expected_crc, "PNG CRC")
        payload = data[start:end]
        if tag == b"IHDR":
            require(pos == 8 and n == 13, "PNG IHDR")
            w, h, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            require((w, h, depth, compression, filtering, interlace) == (1440, 900, 8, 0, 0, 0)
                    and color in (2, 6), "PNG viewport")
            stride = w * (3 if color == 2 else 4) + 1
        elif tag == b"IDAT":
            compressed.extend(payload)
        elif tag == b"IEND":
            require(end + 4 == len(data) and n == 0, "PNG trailer")
            break
        pos = end + 4
    else:
        raise ValueError("missing PNG trailer")
    require(stride > 0, "missing PNG IHDR")
    decoder = zlib.decompressobj()
    try:
        pixels = decoder.decompress(compressed, stride * 900 + 1)
    except zlib.error as exc:
        raise ValueError("PNG zlib") from exc
    require(decoder.eof and not decoder.unused_data and len(pixels) == stride * 900
            and all(f <= 4 for f in pixels[::stride]), "PNG scanlines")


def _validate_known_defects(known_defects):
    require(isinstance(known_defects, dict), "known_defects must be dict")
    for case_name, info in known_defects.items():
        require(case_name in CASES, f"unknown defect case: {case_name}")
        require(isinstance(info, dict), f"invalid defect entry: {case_name}")
        unknown = set(info) - ALLOWED_DEFECT_KEYS
        require(not unknown, f"defect {case_name} unknown keys: {sorted(unknown)}")
        for field in ("defect_id", "repro", "summary"):
            val = info.get(field)
            require(isinstance(val, str) and bool(val.strip()), f"defect {case_name} missing {field}")
        require(info.get("attribution") in DEFECT_ATTRIBUTIONS,
                f"defect {case_name} invalid attribution")
        if "journeys_sha256" in info:
            require(isinstance(info["journeys_sha256"], str)
                    and re.fullmatch("[0-9a-f]{64}", info["journeys_sha256"]) is not None,
                    f"defect {case_name} invalid journeys_sha256")
        if "product_sha" in info:
            require(isinstance(info["product_sha"], str)
                    and re.fullmatch("[0-9a-f]{40}", info["product_sha"]) is not None,
                    f"defect {case_name} invalid product_sha")
        if "failure_kind" in info:
            require(info["failure_kind"] in FAILURE_KINDS,
                    f"defect {case_name} invalid failure_kind")
        if "failure_name" in info:
            require(isinstance(info["failure_name"], str) and bool(info["failure_name"].strip()),
                    f"defect {case_name} invalid failure_name")
        if "step_index" in info:
            require(type(info["step_index"]) is int and info["step_index"] >= 0,
                    f"defect {case_name} invalid step_index")
        if "step_labels" in info:
            require(isinstance(info["step_labels"], list)
                    and all(isinstance(lbl, str) and bool(lbl.strip()) for lbl in info["step_labels"]),
                    f"defect {case_name} invalid step_labels")
        if "writes_actions" in info:
            require(isinstance(info["writes_actions"], list)
                    and all(isinstance(a, str) for a in info["writes_actions"]),
                    f"defect {case_name} invalid writes_actions")
        if "message_pattern" in info:
            require(isinstance(info["message_pattern"], str) and bool(info["message_pattern"].strip()),
                    f"defect {case_name} invalid message_pattern")
            try:
                re.compile(info["message_pattern"])
            except re.error as exc:
                raise ValueError(f"defect {case_name} invalid message_pattern regex: {exc}") from exc
        if "message_contains" in info:
            require(isinstance(info["message_contains"], str) and bool(info["message_contains"].strip()),
                    f"defect {case_name} invalid message_contains")


def _defect_matches(receipt, row, entry):
    if row.get("blocked_reasons") != []:
        return False
    if "journeys_sha256" in entry:
        if receipt.get("journeys", {}).get("tool_sha256") != entry["journeys_sha256"]:
            return False
    if "product_sha" in entry:
        if receipt.get("product") != entry["product_sha"]:
            return False
    failure = row.get("failure") or {}
    if "failure_kind" in entry and failure.get("kind") != entry["failure_kind"]:
        return False
    if "failure_name" in entry and failure.get("name") != entry["failure_name"]:
        return False
    if "step_index" in entry and failure.get("step_index") != entry["step_index"]:
        return False
    if "step_labels" in entry and [s.get("label") for s in row.get("steps", [])] != entry["step_labels"]:
        return False
    if "writes_actions" in entry and [w.get("action") for w in row.get("writes", [])] != entry["writes_actions"]:
        return False
    if "message_pattern" in entry and re.search(entry["message_pattern"], str(failure.get("message", ""))) is None:
        return False
    if "message_contains" in entry and entry["message_contains"] not in str(failure.get("message", "")):
        return False
    return True


def _verify_identity_and_journeys(receipt, product, tool, run_id, attempt):
    for name, sha in (("product", product), ("tool", tool)):
        require(isinstance(sha, str) and re.fullmatch("[0-9a-f]{40}", sha) is not None and receipt.get(name) == sha, name)
    for name, val in (("run", run_id), ("attempt", attempt)):
        require(isinstance(val, str) and re.fullmatch("[1-9][0-9]*", val) is not None and receipt.get(name) == val, name)
    require(receipt.get("product_is_dev_ancestor") is True, "product not verified as dev ancestor")
    journeys = receipt.get("journeys")
    require(isinstance(journeys, dict), "missing journeys metadata")
    require(journeys.get("path") == JOURNEYS_REL_PATH, "journeys path")
    require(journeys.get("loaded_from") == "tool", "journeys loaded_from")
    require(journeys.get("tool_sha") == tool and journeys.get("product_sha") == product, "journeys SHA binding")
    require(journeys.get("source_sha") == tool, "journeys source_sha mismatch")
    for field in ("tool_sha256", "product_sha256"):
        require(isinstance(journeys.get(field), str) and re.fullmatch("[0-9a-f]{64}", journeys[field]) is not None,
                f"journeys {field}")
    expected_same = journeys["tool_sha256"] == journeys["product_sha256"]
    require(journeys.get("same_as_product") is expected_same, "journeys version parity mismatch")


def _verify_browser(folder, receipt, files_map, product, tool, run_id, attempt):
    browser_path = folder / "browser.json"
    require(browser_path.is_file() and not browser_path.is_symlink(), "missing browser.json")
    require(files_map.get("browser.json") == sha256_file(browser_path), "browser.json digest mismatch")
    browser = read_json(browser_path)
    require(receipt.get("browser") == browser, "browser metadata mismatch")
    require(browser.get("product") == product and browser.get("tool") == tool
            and browser.get("run") == run_id and browser.get("attempt") == attempt, "browser identity mismatch")
    require(browser.get("os") == "win32" and browser.get("channel") == "msedge", "browser target mismatch")
    require(browser.get("viewport") == [1440, 900] and browser.get("locale") == "zh-TW"
            and browser.get("timezone") == "Asia/Taipei", "browser viewport/locale mismatch")
    require(isinstance(browser.get("version"), str) and bool(browser["version"].strip()), "browser version missing")


def verify_integrity(folder, product, tool, run_id, attempt, expected_sha256=None, known_defects=KNOWN_DEFECTS):
    """Validate receipt completeness, bindings, traces, PNGs, and tamper resistance."""
    _validate_known_defects(known_defects)
    folder = Path(folder)
    receipt_path = folder / "receipt.json"
    require(receipt_path.is_file() and not receipt_path.is_symlink(), "missing receipt.json")
    if expected_sha256 is not None:
        require(isinstance(expected_sha256, str) and re.fullmatch("[0-9a-f]{64}", expected_sha256) is not None,
                "invalid console sha256")
        require(sha256_file(receipt_path) == expected_sha256, "console sha256 mismatch")
    receipt = read_json(receipt_path)
    _verify_identity_and_journeys(receipt, product, tool, run_id, attempt)
    require("known_defects" in receipt, "missing known_defects")
    _validate_known_defects(receipt["known_defects"])
    require(receipt["known_defects"] == known_defects, "known_defects mismatch")

    files_map = receipt.get("files")
    require(isinstance(files_map, dict), "missing files digest map")
    actual_entries = {}
    for entry in sorted(folder.iterdir()):
        require(entry.is_file() and not entry.is_symlink(), f"invalid entry type: {entry.name}")
        if entry.name == "receipt.json":
            continue
        actual_entries[entry.name] = sha256_file(entry)
    require(actual_entries == files_map, "evidence files digest map mismatch")

    _verify_browser(folder, receipt, files_map, product, tool, run_id, attempt)

    tool_errors = receipt.get("tool_errors")
    require(isinstance(tool_errors, list), "missing tool_errors list")
    require(len(tool_errors) == 0, f"tool errors present: {tool_errors}")

    cases = receipt.get("cases")
    require(isinstance(cases, dict) and set(cases) == set(CASES), "incomplete inventory")

    referenced_pngs = set()
    counts = {"passed": 0, "failed": 0, "not_run": 0}
    for name, (count, actions) in CASES.items():
        row = cases[name]
        require(isinstance(row, dict), f"invalid case row: {name}")
        trace_name = f"{name}.json"
        trace_path = folder / trace_name
        require(trace_path.is_file() and not trace_path.is_symlink(), f"missing trace: {trace_name}")
        require(files_map.get(trace_name) == sha256_file(trace_path), f"trace digest mismatch: {trace_name}")
        trace = read_json(trace_path)
        require(trace.get("case") == name and trace.get("product") == product and trace.get("tool") == tool
                and trace.get("run") == run_id and trace.get("attempt") == attempt, f"trace identity mismatch: {name}")
        for field in TRACE_FIELDS:
            require(field in row and field in trace and row[field] == trace[field],
                    f"receipt/trace mismatch for {name}.{field}")

        require(row["tool_error"] is None, f"case {name} has tool_error")
        status = row["status"]
        require(status in ("passed", "failed"), f"incomplete or invalid status for {name}: {status}")
        counts[status] += 1

        steps = row["steps"]
        writes = row["writes"]
        require(isinstance(steps, list) and isinstance(writes, list), f"invalid steps/writes for {name}")
        for index, step in enumerate(steps):
            require(isinstance(step, dict) and isinstance(step.get("label"), str) and bool(step["label"].strip()),
                    f"label missing for {name}-{index}")
            png_name = f"{name}-{index}.png"
            png_path = folder / png_name
            verify_png(png_path)
            digest = sha256_file(png_path)
            require(step.get("sha256") == digest and files_map.get(png_name) == digest,
                    f"screenshot digest mismatch: {png_name}")
            referenced_pngs.add(png_name)

        failure_png_name = f"{name}-failure.png"
        if status == "passed":
            require(row["failure"] is None, f"passed case has failure: {name}")
            require(row["failure_screenshot"] is None, f"passed case has failure_screenshot: {name}")
            require(row["blocked_reasons"] == [], f"passed case has blocked_reasons: {name}")
            require(not (folder / failure_png_name).exists(), f"unexpected failure screenshot: {failure_png_name}")
            require(len(steps) == count, f"step count mismatch: {name}")
            require([w.get("action") for w in writes] == actions, f"write actions mismatch: {name}")
            require(len({w.get("id") for w in writes}) == int(bool(actions)), f"write object id mismatch: {name}")
            if name == "denied":
                require([s["label"] for s in steps] == DENIALS, "denial coverage")
            if name == "delivery":
                provider_path = folder / "provider.json"
                require(provider_path.is_file() and not provider_path.is_symlink(), "missing provider.json")
                require(files_map.get("provider.json") == sha256_file(provider_path), "provider.json digest mismatch")
                provider = read_json(provider_path)
                require(row.get("provider") == provider == EXPECTED_PROVIDER, "delivery provider evidence")
        else:
            require(isinstance(row["blocked_reasons"], list)
                    and all(isinstance(r, str) for r in row["blocked_reasons"]),
                    f"invalid blocked_reasons: {name}")
            failure = row["failure"]
            require(isinstance(failure, dict) and failure.get("kind") in FAILURE_KINDS,
                    f"failed case missing valid failure kind: {name}")
            require(isinstance(failure.get("name"), str) and bool(failure["name"].strip()),
                    f"failed case missing error name: {name}")
            require(isinstance(failure.get("message"), str) and bool(failure["message"].strip()),
                    f"failed case missing message: {name}")
            require(failure.get("step_index") == len(steps), f"failed case step_index mismatch: {name}")
            shot = row["failure_screenshot"]
            require(isinstance(shot, dict) and shot.get("file") == failure_png_name,
                    f"failed case missing failure_screenshot: {name}")
            failure_png_path = folder / failure_png_name
            verify_png(failure_png_path)
            digest = sha256_file(failure_png_path)
            require(shot.get("sha256") == digest and files_map.get(failure_png_name) == digest,
                    f"failure screenshot digest mismatch: {failure_png_name}")
            referenced_pngs.add(failure_png_name)
            if name == "delivery" and (folder / "provider.json").exists():
                provider = read_json(folder / "provider.json")
                require(row.get("provider") == provider, "delivery provider mismatch")
                require(provider.get("sends") == 0, "delivery replay")

    actual_pngs = {name for name in actual_entries if name.endswith(".png")}
    require(actual_pngs == referenced_pngs, "unbound or missing PNG files")

    expected_verdict = "passed" if counts["failed"] == 0 and counts["not_run"] == 0 else "failed"
    require(receipt.get("counts") == counts, "counts mismatch")
    require(receipt.get("verdict") == expected_verdict, "verdict mismatch")
    return receipt


def evaluate_verdict(receipt, known_defects=KNOWN_DEFECTS):
    """Separate product verdict and merge eligibility without altering failed statuses."""
    _validate_known_defects(known_defects)
    passed = [name for name, row in receipt["cases"].items() if row["status"] == "passed"]
    failed = [name for name, row in receipt["cases"].items() if row["status"] == "failed"]
    registered = [
        name for name in failed
        if name in known_defects and _defect_matches(receipt, receipt["cases"][name], known_defects[name])
    ]
    unregistered = [name for name in failed if name not in registered]
    registered_attributions = {name: known_defects[name]["attribution"] for name in registered}
    return {
        "verdict": receipt["verdict"],
        "passed": passed,
        "failed": failed,
        "registered_failures": registered,
        "registered_attributions": registered_attributions,
        "unregistered_failures": unregistered,
        "product_ok": not failed,
        "merge_allowed": not unregistered,
    }


def verify(folder, product, tool, run_id=None, attempt=None, expected_sha256=None, known_defects=KNOWN_DEFECTS):
    receipt = verify_integrity(folder, product, tool, run_id, attempt,
                               expected_sha256=expected_sha256, known_defects=known_defects)
    verdict = evaluate_verdict(receipt, known_defects=known_defects)
    return receipt, verdict


def _check_clean_checkout(folder, expected_sha):
    head = subprocess.check_output(["git", "-C", str(folder), "rev-parse", "HEAD"], text=True).strip()
    require(head == expected_sha, f"{folder} checkout HEAD {head} != {expected_sha}")
    dirty = subprocess.check_output(
        ["git", "-C", str(folder), "status", "--porcelain", "--untracked-files=all"], text=True
    ).strip()
    require(not dirty, f"{folder} checkout dirty: {dirty}")


def _journeys_metadata(product_dir, tool_dir, product_sha, tool_sha):
    tool_file = tool_dir / JOURNEYS_REL_PATH
    product_file = product_dir / JOURNEYS_REL_PATH
    require(tool_file.is_file(), f"missing tool journeys: {tool_file}")
    require(product_file.is_file(), f"missing product journeys: {product_file}")
    tool_hash = sha256_file(tool_file)
    product_hash = sha256_file(product_file)
    return {
        "path": JOURNEYS_REL_PATH,
        "loaded_from": "tool",
        "source_sha": tool_sha,
        "tool_sha": tool_sha,
        "product_sha": product_sha,
        "tool_sha256": tool_hash,
        "product_sha256": product_hash,
        "same_as_product": tool_hash == product_hash,
    }


def _build_files_map(output):
    return {
        entry.name: sha256_file(entry)
        for entry in sorted(output.iterdir())
        if entry.is_file() and not entry.is_symlink() and entry.name != "receipt.json"
    }


def _compute_counts(cases):
    counts = {"passed": 0, "failed": 0, "not_run": 0}
    for row in cases.values():
        status = row.get("status")
        if status in counts:
            counts[status] += 1
        else:
            counts["not_run"] += 1
    return counts


def serve(runtime_dir=None):
    import run_windows
    from longhao_platform.synthetic_world import existing_world
    from unittest.mock import Mock, patch

    build = run_windows.build_fixture
    observations = {}
    rt_path = Path(runtime_dir).resolve() if runtime_dir is not None else None

    def seeded(mode):
        app, scenarios, records = build(mode)
        if rt_path is not None:
            rt_path.mkdir(parents=True, exist_ok=True)
            os.chdir(rt_path)
        world = existing_world(app.state.runtime)
        channel = world.service("M09", "channel_send")
        if not channel.is_fake:
            raise RuntimeError("synthetic delivery required")
        messages = world.modules["M09"].repository.read(
            lambda state: [m for m in state.deliveries.values() if m.status == "unknown"])
        if len(messages) != 1:
            raise RuntimeError("missing unknown original")
        target = messages[0]
        channel.seed_accepted(target.provider_idempotency_key, "synthetic-ops-original")
        channel.lookup = Mock(wraps=channel.lookup)
        observations.update(channel=channel, target=target, repository=world.modules["M09"].repository)
        # Fail the run even when a product caller catches the unexpected send.
        def forbidden_send(*args, **kwargs):
            Path("unexpected-send").touch()
            raise RuntimeError("delivery replay")
        channel.send = forbidden_send
        Path("delivery.txt").write_text(target.id, encoding="ascii")
        return app, scenarios, records

    with patch.object(run_windows, "build_fixture", seeded):
        run_windows.serve_fixture("smoke")
    # Check after shutdown so late calls count too. Never export the provider key.
    target = observations["target"]
    channel = observations["channel"]
    sends = int(Path("unexpected-send").exists())
    ref = observations["repository"].read(
        lambda state: state.deliveries[target.tenant_id, target.id].provider_message_ref)
    Path("provider.json").write_text(json.dumps({
        "original_lookups": channel.lookup.call_count,
        "sends": sends,
        "reference": ref,
    }), encoding="utf8")
    channel.lookup.assert_called_once_with(target.channel, target.provider_idempotency_key)
    if sends:
        raise RuntimeError("delivery replay")
    if ref != "synthetic-ops-original":
        raise RuntimeError("wrong delivery reference")


def collect(output, product_sha, tool_sha, run_id, attempt):
    if sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("hosted Windows only")
    require(run_id == os.environ["GITHUB_RUN_ID"] and attempt == os.environ["GITHUB_RUN_ATTEMPT"], "run/attempt env mismatch")
    require(re.fullmatch("[0-9a-f]{40}", product_sha) is not None, "product sha")
    require(re.fullmatch("[0-9a-f]{40}", tool_sha) is not None, "tool sha")
    product = Path("product").resolve()
    tool = Path("tool").resolve()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)

    _check_clean_checkout(product, product_sha)
    _check_clean_checkout(tool, tool_sha)
    ancestor_rc = subprocess.run(
        ["git", "-C", str(product), "merge-base", "--is-ancestor", product_sha, "refs/remotes/origin/dev"],
    ).returncode
    product_is_dev_ancestor = ancestor_rc == 0
    require(product_is_dev_ancestor, f"product SHA {product_sha} is not an ancestor of origin/dev")

    journeys = _journeys_metadata(product, tool, product_sha, tool_sha)
    receipt = {
        "product": product_sha,
        "tool": tool_sha,
        "run": run_id,
        "attempt": attempt,
        "product_is_dev_ancestor": product_is_dev_ancestor,
        "journeys": journeys,
        "browser": None,
        "cases": {
            key: {
                "status": "not_run",
                "steps": [],
                "writes": [],
                "blocked_reasons": [],
                "failure": None,
                "failure_screenshot": None,
                "tool_error": None,
            }
            for key in CASES
        },
        "tool_errors": [],
        "known_defects": KNOWN_DEFECTS,
        "counts": {"passed": 0, "failed": 0, "not_run": len(CASES)},
        "verdict": "failed",
        "files": {},
    }
    receipt_path = output / "receipt.json"
    write_json(receipt_path, receipt)

    helpers = product / "tests/e2e/ux4_uat/windows"
    sys.path.insert(0, str(helpers))
    import run_windows
    env = run_windows.environment()
    env.update(
        PYTHONPATH=os.pathsep.join(map(str, (product / "apps/api/src", product, helpers))),
        LONGHAO_ADMIN_ROOT=str(product / "apps/admin/dist"),
    )

    with tempfile.TemporaryDirectory(prefix="ux5-ops-runtime-") as rt_tmp:
        rt_dir = Path(rt_tmp).resolve()
        proc = subprocess.Popen(
            [sys.executable, "-B", __file__, "--fixture", str(rt_dir)],
            cwd=product, env=env, stdin=subprocess.PIPE,
        )
        node_rc = None
        try:
            port_file = rt_dir / "listener.json"
            delivery_file = rt_dir / "delivery.txt"
            for _ in range(600):
                if proc.poll() is not None:
                    raise RuntimeError(f"fixture stopped early with code {proc.returncode}")
                if port_file.exists() and delivery_file.exists():
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError("fixture startup timed out")
            origin = json.loads(port_file.read_text(encoding="utf-8"))
            node_proc = subprocess.run(
                ["node", str(HERE / "ops.mjs"), origin, str(output), str(delivery_file)],
                cwd=product, env=env, timeout=1200,
            )
            node_rc = node_proc.returncode
        finally:
            if proc.stdin:
                proc.stdin.close()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                run_windows.stop_tree(proc)

        collected = read_json(receipt_path)
        tool_errors = list(collected.get("tool_errors", []))
        if node_rc not in (0, None):
            tool_errors.append(f"ops.mjs exited {node_rc}")
        browser_file = output / "browser.json"
        if browser_file.is_file():
            collected["browser"] = read_json(browser_file)
        provider_src = rt_dir / "provider.json"
        provider_data = None
        if provider_src.is_file():
            shutil.copyfile(provider_src, output / "provider.json")
            provider_data = read_json(output / "provider.json")
            collected["cases"]["delivery"]["provider"] = provider_data
        if (rt_dir / "unexpected-send").exists():
            tool_errors.append("delivery replay")
        delivery_status = collected["cases"]["delivery"]["status"]
        if proc.returncode:
            sends = provider_data.get("sends") if isinstance(provider_data, dict) else None
            if not (delivery_status == "failed" and provider_data is not None and sends == 0):
                tool_errors.append(f"fixture shutdown exited {proc.returncode}")
        collected["tool_errors"] = tool_errors
        collected["product"] = product_sha
        collected["tool"] = tool_sha
        collected["run"] = run_id
        collected["attempt"] = attempt
        collected["product_is_dev_ancestor"] = product_is_dev_ancestor
        collected["journeys"] = journeys
        collected["known_defects"] = KNOWN_DEFECTS
        collected["counts"] = _compute_counts(collected["cases"])
        collected["verdict"] = "passed" if collected["counts"]["failed"] == 0 and collected["counts"]["not_run"] == 0 else "failed"
        collected["files"] = _build_files_map(output)
        write_json(receipt_path, collected)

    digest = sha256_file(receipt_path)
    print("OPS receipt SHA-256", digest, flush=True)
    _check_clean_checkout(product, product_sha)
    _check_clean_checkout(tool, tool_sha)
    return _cli_verify(output, product_sha, tool_sha, run_id, attempt, digest)


def _cli_verify(output, product_sha, tool_sha, run_id, attempt, expected_sha256):
    try:
        receipt, verdict = verify(output, product_sha, tool_sha, run_id, attempt, expected_sha256=expected_sha256)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as exc:
        print(f"INTEGRITY ERROR: {exc}", flush=True)
        return 2
    print(f"counts={receipt['counts']} verdict={verdict['verdict']} "
          f"registered={verdict['registered_failures']} "
          f"registered_attributions={verdict['registered_attributions']} "
          f"unregistered={verdict['unregistered_failures']}",
          flush=True)
    return 0 if verdict["merge_allowed"] else 1


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--fixture" and sys.platform == "win32":
        rt = sys.argv[2] if len(sys.argv) >= 3 else None
        serve(rt)
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["collect", "verify"])
    parser.add_argument("--product-sha", required=True)
    parser.add_argument("--tool-sha", required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--output", type=Path, default=Path("evidence"))
    parser.add_argument("--sha256")
    args = parser.parse_args()
    if args.command == "collect":
        return collect(args.output, args.product_sha, args.tool_sha, args.run, args.attempt)
    if not args.sha256:
        print("INTEGRITY ERROR: --sha256 is required for verify", flush=True)
        return 2
    return _cli_verify(args.output, args.product_sha, args.tool_sha, args.run, args.attempt, args.sha256)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"Evidence tool error: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        sys.exit(2)
