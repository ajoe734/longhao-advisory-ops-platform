"""Tests for tools/ux5-coverage-index/build_index.py using real receipt.py verification."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from uuid import UUID
import zlib

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD_INDEX_PATH = HERE / "build_index.py"
COVERAGE_INDEX_PATH = ROOT / "project/ux-v5-evidence/UX5-UAT/coverage-index.json"


def _load_build_index():
    spec = importlib.util.spec_from_file_location("ux5_build_index", BUILD_INDEX_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bi = _load_build_index()
receipt_mod = bi.load_receipt_module(ROOT)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_json(path: Path, obj: dict) -> str:
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    path.write_bytes(raw)
    return _sha256(raw)


def _png(width: int, shade: int = 0) -> bytes:
    """Create a minimal valid PNG in memory for receipt integrity tests only."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, 900, 8, 0, 0, 0, 0)
    pixels = zlib.compress((b"\0" + bytes([shade]) * width) * 900)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


@pytest.fixture(scope="module")
def mini_repo(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """Create a temporary git repo with two distinct commits for real receipt.py checks."""
    repo = tmp_path_factory.mktemp("ux5-mini-repo")
    _git(repo, "init", "-q")

    rel_paths = [
        "tests/e2e/ux5_uat/receipt.py",
        "tests/e2e/ux5_uat/run.py",
        "tests/e2e/ux5_uat/test_runner.py",
        *(f"tests/e2e/ux5_uat/{p.script}" for p in receipt_mod.PROBES.values()),
        receipt_mod.FIXTURE,
        *(f"project/reviews/2026-12-15-ux5/{name}" for name in receipt_mod.SOURCES),
    ]
    for rel in rel_paths:
        src = ROOT / rel
        dst = repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)

    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "v1")
    sha1 = _git(repo, "rev-parse", "HEAD")

    # Second distinct product commit (changes fixture bytes only).
    fixture_path = repo / receipt_mod.FIXTURE
    fixture_path.write_text(fixture_path.read_text(encoding="utf-8") + "\n# rev2\n", encoding="utf-8")
    _git(repo, "add", receipt_mod.FIXTURE)
    _git(repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "v2")
    sha2 = _git(repo, "rev-parse", "HEAD")

    return {"repo": repo, "sha1": sha1, "sha2": sha2}


def _make_s00_receipt(
    repo: Path,
    folder: Path,
    *,
    product_sha: str,
    tool_sha: str,
    run_id: str,
    channel: str = "chrome",
    negative: bool = False,
) -> dict:
    """Build a real verifiable UX5-UAT/1 S00.1 receipt matching receipt.py rules."""
    folder.mkdir(parents=True, exist_ok=True)
    raw_sources = {name: (repo / "project/reviews/2026-12-15-ux5" / name).read_bytes() for name in receipt_mod.SOURCES}
    rows = receipt_mod.ledger(raw_sources)
    fixture_bytes = subprocess.check_output(["git", "show", f"{product_sha}:{receipt_mod.FIXTURE}"], cwd=repo)
    selected = ["S00.1"]
    binding = {
        "product_sha": product_sha,
        "tool_sha": tool_sha,
        "run_id": run_id,
        "tenant_id": receipt_mod.TENANT,
        "channel": channel,
        "negative": negative,
        "fixture_sha256": _sha256(fixture_bytes),
        "design_sha": receipt_mod.DESIGN,
        "source_sha256": {k: _sha256(v) for k, v in raw_sources.items()},
        "provider_mode": "synthetic",
        "persistence_mode": "memory",
        "selected": selected,
    }
    edge = channel == "msedge"
    ids = [f"support:{UUID(int=i)}" for i in range(12)]
    snapshot = {"ids": ids, "relayed_events": 18, "outbox": 3}
    trace = {
        "binding": binding,
        "entry": receipt_mod.PROBES["S00.1"].entry,
        "platform": "win32" if edge else "linux",
        "os_version": "synthetic-test-os",
        "headed": edge,
        "checks": [],
        "result": "PASS",
    }
    commands = dict.fromkeys((*receipt_mod.SETUP, "browser"), 0)
    for width in receipt_mod.WIDTHS:
        image = _png(width)
        (folder / f"work-{width}.png").write_bytes(image)
        _write_json(
            folder / f"effects-{width}.json",
            {
                "binding": binding,
                "width": width,
                "screenshot_sha256": _sha256(image),
                "before": snapshot,
                "after": snapshot,
                "write_requests": 0,
            },
        )
        trace["checks"].append(
            {
                "width": width,
                "height": 900,
                "locale": "zh-TW",
                "timezone": "Asia/Taipei",
                "brand": "Microsoft Edge" if edge else "Google Chrome",
                "version": "133.0.1.2",
                "role": "service-agent",
                "filter": "completed",
                "search": "合成瀏覽器驗收案件",
                "ids": ids,
                "expected": 13 if negative else 12,
            }
        )
        if negative:
            trace.update(result="FAIL", reason="completed-count")
            commands["browser"] = 1
            break
    _write_json(folder / "browser.json", trace)
    report = receipt_mod.report(folder, binding, rows, selected, commands)
    digest = _write_json(folder / "receipt.json", report)
    return {
        "label": f"test-{run_id}",
        "source_ref": f"synthetic://test/{run_id}",
        "folder": str(folder),
        "product_sha": product_sha,
        "tool_sha": tool_sha,
        "run_id": run_id,
        "channel": channel,
        "negative": negative,
        "selected": selected,
        "receipt_sha256": digest,
    }


def _rehash(entry: dict, receipt_data: dict) -> dict:
    updated = dict(entry)
    updated["receipt_sha256"] = _write_json(Path(entry["folder"]) / "receipt.json", receipt_data)
    return updated


def test_ledger_completeness_and_probe_registry():
    rows, source_hashes, design_sha = bi.load_ledger(ROOT)
    assert design_sha == receipt_mod.DESIGN
    assert len(source_hashes) == 4
    counts = {k: sum(1 for r in rows.values() if r["kind"] == k) for k in ("normal", "exception", "screen", "journey")}
    assert counts == {"normal": 89, "exception": 199, "screen": 60, "journey": 7}
    assert len(rows) == 355

    expected_probes = set(receipt_mod.PROBES.keys()) | set(receipt_mod.REFUND_CASES)
    registered = {cid for cid, r in rows.items() if r["registered_probe"] is not None}
    assert registered == expected_probes
    assert len(rows) - len(registered) == 335

    for cid, row in rows.items():
        if row["registered_probe"] is None:
            assert row["verified_assertions"] == []
            assert row["side_effect_verification"]["status"] == "unverified"
        else:
            assert row["registered_probe"]["partial_only"] is True
            assert len(row["verified_assertions"]) >= 1
            assert row["side_effect_verification"]["full_acceptance_verified"] is False


def test_reproducible_commands_use_valid_run_ids():
    import re

    rows, _, _ = bi.load_ledger(ROOT)
    assert len(rows) == 355
    for cid, meta in rows.items():
        cmd = bi.reproducible_command_for(cid, meta["kind"])
        match = re.search(r"--run-id\s+(\S+)", cmd)
        assert match is not None, f"missing --run-id for {cid}: {cmd}"
        run_id = match.group(1)
        assert bi.RUN_ID_RE.fullmatch(run_id), f"invalid --run-id {run_id!r} for {cid}"
        assert "." not in run_id
    assert "--run-id ux5-s00-1-01" in bi.reproducible_command_for("S00.1", "screen")


def test_positive_import_and_multi_version_run_separation(mini_repo, tmp_path):
    repo, sha1, sha2 = mini_repo["repo"], mini_repo["sha1"], mini_repo["sha2"]
    e1 = _make_s00_receipt(repo, tmp_path / "r1", product_sha=sha1, tool_sha=sha1, run_id="run-v1-pos", channel="chrome", negative=False)
    e2 = _make_s00_receipt(repo, tmp_path / "r2", product_sha=sha1, tool_sha=sha1, run_id="run-v1-neg", channel="chrome", negative=True)
    e3 = _make_s00_receipt(repo, tmp_path / "r3", product_sha=sha2, tool_sha=sha2, run_id="run-v2-edge", channel="msedge", negative=False)

    index = bi.build_index([e1, e2, e3], repo_root=repo)
    res = bi.validate_index(index, repo_root=repo)
    assert res == {"valid": True, "total_cases": 355, "runs": 3, "distinct_product_shas": 2, "acceptance": False}

    assert set(index["by_product_sha"].keys()) == {sha1, sha2}
    assert len(index["by_product_sha"][sha1]["runs"]) == 2
    assert len(index["by_product_sha"][sha2]["runs"]) == 1
    for bucket in index["by_product_sha"].values():
        assert bucket["same_run_complete"] is False
        assert bucket["can_stitch_runs_for_acceptance"] is False

    s00 = next(c for c in index["cases"] if c["case_id"] == "S00.1")
    assert len(s00["observations"]) == 3
    assert all(o["partial_only"] is True for o in s00["observations"])
    assert s00["acceptance_status"] == "NOT_RUN"
    assert s00["formal_entry"] == receipt_mod.PROBES["S00.1"].entry
    assert s00["executed_count"] == 3
    assert s00["skipped_count"] == 0
    assert s00["observed_product_shas"] == sorted([sha1, sha2])
    assert s00["observed_tool_shas"] == sorted([sha1, sha2])
    assert s00["evidence_locations"] == [e1["source_ref"], e2["source_ref"], e3["source_ref"]]

    unmapped = next(c for c in index["cases"] if c["case_id"] == "UX5-UC-01-A-N01")
    assert unmapped["formal_entry"] is None
    assert unmapped["executed_count"] == 0
    assert unmapped["skipped_count"] == 0
    assert unmapped["observed_product_shas"] == []
    assert unmapped["observed_tool_shas"] == []
    assert unmapped["evidence_locations"] == []

    assert index["acceptance_gate"]["operational_acceptance_sha"] is None
    assert index["acceptance_gate"]["ux_v5_acceptance_report"] is None
    assert index["acceptance_gate"]["parent_acceptance_granted"] is False
    assert len(index["parent_dependencies_preserved"]) == 23

    # Refuse stitching multi-SHA or multi-run partial evidence into same-version acceptance.
    verdict = bi.evaluate_same_version_acceptance(index["runs"], sha1)
    assert verdict["eligible"] is False
    with pytest.raises(ValueError, match="rejected operational_acceptance_sha"):
        bi.build_index([e1, e2, e3], repo_root=repo, operational_acceptance_sha=sha1)


@pytest.mark.parametrize("bad_case_id", [
    "UX5-UC-01-A-N0",      # truncated normal ID
    "UX5-UC-01-A-E0",      # truncated exception ID
    "S00",                 # truncated screen ID
    "E2E-0",               # truncated journey ID
    "UC-01-A",             # flow shorthand instead of exact case ID
    "S01.10",              # prefix-confused screen ID
    "S00.10",              # prefix-confused screen ID
    "UX5-UC-01-A-E010",    # prefix-confused exception ID
    "UX5-UC-01-A-N010",    # prefix-confused normal ID
    "E2E-010",             # prefix-confused journey ID
    "test_ux_v4_profile.py",  # filename inference rejected
])
def test_reject_truncated_shorthand_and_prefix_confused_ids(mini_repo, tmp_path, bad_case_id):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    e = _make_s00_receipt(repo, tmp_path / "r", product_sha=sha1, tool_sha=sha1, run_id="run-bad-id")
    e["selected"] = [bad_case_id]
    with pytest.raises(ValueError, match="unknown, truncated, shorthand, or prefix-confused"):
        bi.build_index([e], repo_root=repo)


def test_reject_missing_row_and_duplicate_rows(mini_repo, tmp_path):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]

    # Missing row (354 instead of 355)
    e_miss = _make_s00_receipt(repo, tmp_path / "miss", product_sha=sha1, tool_sha=sha1, run_id="run-miss")
    data = json.loads((Path(e_miss["folder"]) / "receipt.json").read_text())
    data["cases"].pop()
    e_miss = _rehash(e_miss, data)
    with pytest.raises(ValueError, match="355"):
        bi.build_index([e_miss], repo_root=repo)

    # Duplicate row inside receipt
    e_dup = _make_s00_receipt(repo, tmp_path / "dup", product_sha=sha1, tool_sha=sha1, run_id="run-dup")
    data = json.loads((Path(e_dup["folder"]) / "receipt.json").read_text())
    data["cases"][1] = copy.deepcopy(data["cases"][0])
    e_dup = _rehash(e_dup, data)
    with pytest.raises(ValueError, match="duplicate case_id"):
        bi.build_index([e_dup], repo_root=repo)

    # Duplicate selected ID
    e_sel = _make_s00_receipt(repo, tmp_path / "sel", product_sha=sha1, tool_sha=sha1, run_id="run-sel")
    e_sel["selected"] = ["S00.1", "S00.1"]
    with pytest.raises(ValueError, match="duplicate selected"):
        bi.build_index([e_sel], repo_root=repo)

    # Duplicate run_id in manifest
    e_a = _make_s00_receipt(repo, tmp_path / "a", product_sha=sha1, tool_sha=sha1, run_id="dup-run")
    e_b = dict(e_a, label="test-dup-run-2")
    with pytest.raises(ValueError, match="duplicate manifest run_id"):
        bi.build_index([e_a, e_b], repo_root=repo)

    # Duplicate JSON key in receipt
    e_key = _make_s00_receipt(repo, tmp_path / "key", product_sha=sha1, tool_sha=sha1, run_id="dup-key")
    rp = Path(e_key["folder"]) / "receipt.json"
    raw = '{"schema":"UX5-UAT/1","schema":"UX5-UAT/1"}'.encode()
    rp.write_bytes(raw)
    e_key["receipt_sha256"] = _sha256(raw)
    with pytest.raises(ValueError, match="duplicate JSON key"):
        bi.build_index([e_key], repo_root=repo)


@pytest.mark.parametrize("fault", ["short_sha", "upper_sha", "missing_commit", "mismatch_product", "mismatch_tool", "same_revision_split"])
def test_reject_wrong_sha(mini_repo, tmp_path, fault):
    repo, sha1, sha2 = mini_repo["repo"], mini_repo["sha1"], mini_repo["sha2"]
    e = _make_s00_receipt(repo, tmp_path / fault, product_sha=sha1, tool_sha=sha1, run_id=f"sha-{fault}")
    if fault == "short_sha":
        e["product_sha"] = sha1[:12]
    elif fault == "upper_sha":
        e["product_sha"] = sha1.upper()
    elif fault == "missing_commit":
        e["product_sha"] = "f" * 40
    elif fault == "mismatch_product":
        e["product_sha"] = sha2
    elif fault == "mismatch_tool":
        e["tool_sha"] = sha2
    elif fault == "same_revision_split":
        # S21.2 requires same_revision; binding rejects product_sha != tool_sha
        e["selected"] = ["S21.2"]
        e["product_sha"] = sha1
        e["tool_sha"] = sha2
    with pytest.raises(ValueError):
        bi.build_index([e], repo_root=repo)


@pytest.mark.parametrize("fault", ["digest_mismatch", "tampered_browser", "tampered_png", "tampered_effects", "missing_png", "missing_receipt", "symlink_receipt"])
def test_reject_tampered_digest_or_missing_artifact(mini_repo, tmp_path, fault):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    e = _make_s00_receipt(repo, tmp_path / fault, product_sha=sha1, tool_sha=sha1, run_id=f"tamper-{fault}")
    folder = Path(e["folder"])
    if fault == "digest_mismatch":
        e["receipt_sha256"] = "0" * 64
    elif fault == "tampered_browser":
        p = folder / "browser.json"
        p.write_bytes(p.read_bytes() + b" ")
    elif fault == "tampered_png":
        p = folder / "work-1440.png"
        p.write_bytes(p.read_bytes() + b"x")
    elif fault == "tampered_effects":
        p = folder / "effects-1280.json"
        d = json.loads(p.read_text())
        d["write_requests"] = 1
        _write_json(p, d)
    elif fault == "missing_png":
        (folder / "work-1440.png").unlink()
    elif fault == "missing_receipt":
        (folder / "receipt.json").unlink()
    elif fault == "symlink_receipt":
        target = tmp_path / "real-receipt.json"
        shutil.move(folder / "receipt.json", target)
        (folder / "receipt.json").symlink_to(target)
    with pytest.raises(ValueError):
        bi.build_index([e], repo_root=repo)


@pytest.mark.parametrize("fault", [
    "skipped_case",
    "skipped_counted_as_pass",
    "not_run_with_executed_1",
    "pass_not_executed",
    "browser_skip_marker",
    "mixed_effects_run_id",
    "mixed_case_run_id",
    "mixed_browser_run_id",
    "fake_full_coverage",
    "fake_acceptance_pass",
])
def test_reject_skipped_mixed_and_fake_pass(mini_repo, tmp_path, fault):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    e = _make_s00_receipt(repo, tmp_path / fault, product_sha=sha1, tool_sha=sha1, run_id=f"bad-{fault}")
    folder = Path(e["folder"])
    data = json.loads((folder / "receipt.json").read_text())
    s00 = next(c for c in data["cases"] if c["case_id"] == "S00.1")
    if fault == "skipped_case":
        s00["skipped"] = 1
        e = _rehash(e, data)
    elif fault == "skipped_counted_as_pass":
        s00["result"] = "PASS"
        s00["executed"] = 1
        s00["skipped"] = 1
        e = _rehash(e, data)
    elif fault == "not_run_with_executed_1":
        other = next(c for c in data["cases"] if c["result"] == "NOT_RUN")
        other["executed"] = 1
        e = _rehash(e, data)
    elif fault == "pass_not_executed":
        s00["executed"] = 0
        e = _rehash(e, data)
    elif fault == "browser_skip_marker":
        bp = folder / "browser.json"
        b = json.loads(bp.read_text())
        b["checks"][0]["skipped"] = 1
        _write_json(bp, b)
    elif fault == "mixed_effects_run_id":
        ep = folder / "effects-1280.json"
        ef = json.loads(ep.read_text())
        ef["binding"]["run_id"] = "other-run"
        _write_json(ep, ef)
    elif fault == "mixed_case_run_id":
        s00["run_id"] = "other-run"
        e = _rehash(e, data)
    elif fault == "mixed_browser_run_id":
        bp = folder / "browser.json"
        b = json.loads(bp.read_text())
        b["binding"]["run_id"] = "other-run"
        _write_json(bp, b)
    elif fault == "fake_full_coverage":
        data["coverage"] = "FULL"
        e = _rehash(e, data)
    elif fault == "fake_acceptance_pass":
        data["acceptance"] = "PASS"
        e = _rehash(e, data)
    with pytest.raises(ValueError):
        bi.build_index([e], repo_root=repo)


@pytest.mark.parametrize("payload", [
    {"workflow": "success", "pytest_passed": 1182, "node_passed": 3418},
    {"schema": "custom-local-receipt/1", "results": [{"id": "S00.2.multi_contract", "status": "passed"}]},
    {"precheck": "PASS", "skipped": 0},
])
def test_reject_workflow_summary_totals_and_non_official_receipt(mini_repo, tmp_path, payload):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    folder = tmp_path / "fake"
    folder.mkdir()
    digest = _write_json(folder / "receipt.json", payload)
    entry = {
        "label": "fake-summary",
        "source_ref": "synthetic://fake",
        "folder": str(folder),
        "product_sha": sha1,
        "tool_sha": sha1,
        "run_id": "fake-run",
        "channel": "chrome",
        "negative": False,
        "selected": ["S00.1"],
        "receipt_sha256": digest,
    }
    with pytest.raises(ValueError, match="non-official receipt schema"):
        bi.build_index([entry], repo_root=repo)


def test_validate_index_rejects_tampered_saved_index(mini_repo, tmp_path):
    repo, sha1, sha2 = mini_repo["repo"], mini_repo["sha1"], mini_repo["sha2"]
    e1 = _make_s00_receipt(repo, tmp_path / "ok1", product_sha=sha1, tool_sha=sha1, run_id="ok-run")
    e2 = _make_s00_receipt(repo, tmp_path / "ok2", product_sha=sha2, tool_sha=sha2, run_id="ok-run-v2")
    base = bi.build_index(
        [e1, e2],
        excluded_sources=[{"source_ref": "synthetic://excluded", "kind": "test", "reason": "not official"}],
        repo_root=repo,
    )

    # Mutate operational_acceptance_sha
    bad1 = copy.deepcopy(base)
    bad1["acceptance_gate"]["operational_acceptance_sha"] = sha1
    with pytest.raises(ValueError, match="operational_acceptance_sha"):
        bi.validate_index(bad1, repo_root=repo)

    # Mutate parent_acceptance_granted
    bad2 = copy.deepcopy(base)
    bad2["acceptance_gate"]["parent_acceptance_granted"] = True
    with pytest.raises(ValueError, match="parent_acceptance_granted"):
        bi.validate_index(bad2, repo_root=repo)

    # Mutate case acceptance_status
    bad3 = copy.deepcopy(base)
    bad3["cases"][0]["acceptance_status"] = "PASS"
    with pytest.raises(ValueError, match="acceptance_status"):
        bi.validate_index(bad3, repo_root=repo)

    # Attach observation to unmapped case
    bad4 = copy.deepcopy(base)
    unmapped = next(c for c in bad4["cases"] if c["registered_probe"] is None)
    unmapped["observations"] = [{"run_id": "ok-run", "partial_only": True}]
    with pytest.raises(ValueError, match="unmapped case"):
        bi.validate_index(bad4, repo_root=repo)

    # Drop a case row
    bad5 = copy.deepcopy(base)
    bad5["cases"].pop()
    with pytest.raises(ValueError, match="355"):
        bi.validate_index(bad5, repo_root=repo)

    # Stitch a sha2 run into by_product_sha[sha1]
    bad6 = copy.deepcopy(base)
    bad6["by_product_sha"][sha1]["run_ids"].append("ok-run-v2")
    bad6["by_product_sha"][sha1]["runs"].append(copy.deepcopy(bad6["by_product_sha"][sha2]["runs"][0]))
    with pytest.raises(ValueError, match="run_count|run_ids"):
        bi.validate_index(bad6, repo_root=repo)

    # Cross-case observation attachment (S00.1 run attached to S02.1)
    bad7 = copy.deepcopy(base)
    s00_obs = next(c for c in bad7["cases"] if c["case_id"] == "S00.1")["observations"][0]
    s02 = next(c for c in bad7["cases"] if c["case_id"] == "S02.1")
    s02["observations"] = [copy.deepcopy(s00_obs)]
    with pytest.raises(ValueError, match="not selected in run"):
        bi.validate_index(bad7, repo_root=repo)

    # Empty evidence_files on a PASS observation
    bad8 = copy.deepcopy(base)
    s00_obs = next(c for c in bad8["cases"] if c["case_id"] == "S00.1")["observations"][0]
    s00_obs["evidence_files"] = {}
    with pytest.raises(ValueError, match="missing evidence_files"):
        bi.validate_index(bad8, repo_root=repo)

    # Excluded non-official source flipped to imported=True
    bad9 = copy.deepcopy(base)
    bad9["excluded_non_official_sources"][0]["imported"] = True
    with pytest.raises(ValueError, match="imported=false"):
        bi.validate_index(bad9, repo_root=repo)

    # Mutated executed_count / skipped_count
    bad10 = copy.deepcopy(base)
    s00 = next(c for c in bad10["cases"] if c["case_id"] == "S00.1")
    s00["executed_count"] = 99
    with pytest.raises(ValueError, match="executed_count"):
        bi.validate_index(bad10, repo_root=repo)

    bad11 = copy.deepcopy(base)
    s00 = next(c for c in bad11["cases"] if c["case_id"] == "S00.1")
    s00["skipped_count"] = 1
    with pytest.raises(ValueError, match="skipped_count"):
        bi.validate_index(bad11, repo_root=repo)


def test_official_blocked_receipt_on_unmapped_case(mini_repo, tmp_path):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    folder = tmp_path / "blocked-unmapped"
    folder.mkdir(parents=True, exist_ok=True)
    raw_sources = {name: (repo / "project/reviews/2026-12-15-ux5" / name).read_bytes() for name in receipt_mod.SOURCES}
    rows = receipt_mod.ledger(raw_sources)
    fixture_bytes = subprocess.check_output(["git", "show", f"{sha1}:{receipt_mod.FIXTURE}"], cwd=repo)
    selected = ["UX5-UC-01-A-N01"]
    binding = {
        "product_sha": sha1,
        "tool_sha": sha1,
        "run_id": "run-unmapped-blocked",
        "tenant_id": receipt_mod.TENANT,
        "channel": "chrome",
        "negative": False,
        "fixture_sha256": _sha256(fixture_bytes),
        "design_sha": receipt_mod.DESIGN,
        "source_sha256": {k: _sha256(v) for k, v in raw_sources.items()},
        "provider_mode": "synthetic",
        "persistence_mode": "memory",
        "selected": selected,
    }
    report = receipt_mod.report(folder, binding, rows, selected, {})
    digest = _write_json(folder / "receipt.json", report)
    entry = {
        "label": "blocked-unmapped",
        "source_ref": "synthetic://test/run-unmapped-blocked",
        "folder": str(folder),
        "product_sha": sha1,
        "tool_sha": sha1,
        "run_id": "run-unmapped-blocked",
        "channel": "chrome",
        "negative": False,
        "selected": selected,
        "receipt_sha256": digest,
    }
    index = bi.build_index([entry], repo_root=repo, base_sha=sha1)
    assert bi.validate_index(index, repo_root=repo)["valid"] is True
    case = next(c for c in index["cases"] if c["case_id"] == "UX5-UC-01-A-N01")
    assert case["acceptance_status"] == "NOT_RUN"
    assert case["executed_count"] == 0
    assert len(case["observations"]) == 1
    assert case["observations"][0]["result"] == "BLOCKED"
    assert case["observations"][0]["executed"] == 0

    tampered = copy.deepcopy(index)
    tampered_case = next(c for c in tampered["cases"] if c["case_id"] == "UX5-UC-01-A-N01")
    tampered_case["observations"][0]["result"] = "PASS"
    tampered_case["observations"][0]["executed"] = 1
    with pytest.raises(ValueError, match="unmapped case"):
        bi.validate_index(tampered, repo_root=repo)


def test_cli_build_with_base_sha_verify_and_render(mini_repo, tmp_path):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    e = _make_s00_receipt(repo, tmp_path / "cli-run", product_sha=sha1, tool_sha=sha1, run_id="cli-s00-01")
    manifest = tmp_path / "manifest.json"
    _write_json(manifest, {"receipts": [e], "excluded_non_official_sources": []})
    out_path = tmp_path / "out-index.json"

    # Build using mini_repo via Python subprocess (since build_index defaults repo_root=ROOT).
    build_code = (
        "import json, sys; from pathlib import Path; "
        f"sys.path.insert(0, {str(HERE)!r}); import build_index as bi; "
        f"m = json.loads(Path({str(manifest)!r}).read_text()); "
        f"idx = bi.build_index(m['receipts'], repo_root=Path({str(repo)!r}), base_sha={sha1!r}); "
        f"Path({str(out_path)!r}).write_text(json.dumps(idx, ensure_ascii=False))"
    )
    built = subprocess.run([sys.executable, "-c", build_code], capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["index_base_sha"] == sha1

    ver = subprocess.run(
        [sys.executable, str(BUILD_INDEX_PATH), "--verify-index", str(out_path)],
        capture_output=True,
        text=True,
    )
    assert ver.returncode == 0, ver.stderr
    assert json.loads(ver.stdout)["valid"] is True

    ren = subprocess.run(
        [sys.executable, str(BUILD_INDEX_PATH), "--render-markdown", str(out_path)],
        capture_output=True,
        text=True,
    )
    assert ren.returncode == 0, ren.stderr
    assert "### 1. 已匯入並經官方 `receipt.py` 核實之收據" in ren.stdout
    assert "cli-s00-01" in ren.stdout


def test_cli_verify_and_reject_invalid_index(tmp_path):
    assert COVERAGE_INDEX_PATH.is_file(), "coverage-index.json must exist"
    ok = subprocess.run(
        [sys.executable, str(BUILD_INDEX_PATH), "--verify-index", str(COVERAGE_INDEX_PATH)],
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 0, ok.stderr
    summary = json.loads(ok.stdout)
    assert summary["valid"] is True
    assert summary["total_cases"] == 355
    assert summary["runs"] >= 2
    assert summary["distinct_product_shas"] >= 2
    assert summary["acceptance"] is False

    # Saved index must never leak local user home directory paths.
    raw_text = COVERAGE_INDEX_PATH.read_text(encoding="utf-8")
    assert "/home/" not in raw_text

    # Tampered index must exit non-zero via CLI.
    tampered = json.loads(raw_text)
    tampered["acceptance_gate"]["operational_acceptance_sha"] = "a" * 40
    bad_path = tmp_path / "bad-index.json"
    bad_path.write_text(json.dumps(tampered), encoding="utf-8")
    bad = subprocess.run(
        [sys.executable, str(BUILD_INDEX_PATH), "--verify-index", str(bad_path)],
        capture_output=True,
        text=True,
    )
    assert bad.returncode == 2
