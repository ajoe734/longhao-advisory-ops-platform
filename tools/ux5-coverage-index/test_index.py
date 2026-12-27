"""Tests for tools/ux5-coverage-index/build_index.py using real receipt.py verification."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import re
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


def _case(index: dict, case_id: str) -> dict:
    return next(c for c in index["cases"] if c["case_id"] == case_id)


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
    interaction_fail: bool = False,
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
        if interaction_fail:
            trace.update(result="FAIL", reason="workbench-interaction")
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
            assert row["unverified_scope"] == ["No registered official browser or E2E probe"]
        else:
            assert row["registered_probe"]["partial_only"] is True
            assert len(row["registered_probe"]["defined_assertions"]) >= 1

    # S03.1 must NOT claim 412 or 404 in its probe definition.
    assert rows["S03.1"]["registered_probe"]["defined_http_statuses"] == [200, 403]
    # S09.1 checks 404 only (no 403).
    assert rows["S09.1"]["registered_probe"]["defined_http_statuses"] == [200, 404]


def test_reproducible_commands_use_valid_run_ids():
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
    res_full = bi.validate_index(index, repo_root=repo, receipt_entries=[e1, e2, e3])
    assert res_full == {
        "valid": True,
        "verification_mode": "originals_reverified",
        "structure_valid": True,
        "originals_verified": True,
        "total_cases": 355,
        "runs": 3,
        "distinct_product_shas": 2,
        "acceptance": False,
    }
    res_offline = bi.validate_index(index, repo_root=repo)
    assert res_offline["verification_mode"] == "structure_only_unverified_originals"
    assert res_offline["structure_valid"] is True
    assert res_offline["originals_verified"] is False
    assert "valid" not in res_offline

    assert set(index["by_product_sha"].keys()) == {sha1, sha2}
    assert len(index["by_product_sha"][sha1]["runs"]) == 2
    assert len(index["by_product_sha"][sha2]["runs"]) == 1
    for bucket in index["by_product_sha"].values():
        assert bucket["same_run_complete"] is False
        assert bucket["can_stitch_runs_for_acceptance"] is False

    s00 = _case(index, "S00.1")
    assert len(s00["observations"]) == 3
    assert all(o["partial_only"] is True for o in s00["observations"])
    assert s00["observation_counts"] == {"total": 3, "pass": 2, "fail": 0, "negative_fail": 1, "negative_unexpected_fail": 0, "blocked": 0}
    assert s00["acceptance_status"] == "NOT_RUN"
    assert s00["formal_entry"] == receipt_mod.PROBES["S00.1"].entry
    assert s00["executed_count"] == 3
    assert s00["skipped_count"] == 0
    assert s00["observed_product_shas"] == sorted([sha1, sha2])
    assert s00["observed_tool_shas"] == sorted([sha1, sha2])
    assert s00["evidence_locations"] == [e1["source_ref"], e2["source_ref"], e3["source_ref"]]

    # Unexecuted registered probe MUST NOT carry verified assertions or side-effect controls.
    s03 = _case(index, "S03.1")
    assert s03["registered_probe"] is not None
    assert s03["verified_assertions"] == []
    assert s03["side_effect_controls"] == []
    assert s03["side_effect_verification"]["status"] == "unverified"
    assert all(v == "unverified" for v in s03["side_effect_verification"]["four_side_effect_categories"].values())

    unmapped = _case(index, "UX5-UC-01-A-N01")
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

    verdict = bi.evaluate_same_version_acceptance(index["runs"], sha1)
    assert verdict["eligible"] is False
    with pytest.raises(ValueError, match="rejected operational_acceptance_sha"):
        bi.build_index([e1, e2, e3], repo_root=repo, operational_acceptance_sha=sha1)


@pytest.mark.parametrize("bad_case_id", [
    "UX5-UC-01-A-N0",
    "UX5-UC-01-A-E0",
    "S00",
    "E2E-0",
    "UC-01-A",
    "S01.10",
    "S00.10",
    "UX5-UC-01-A-E010",
    "UX5-UC-01-A-N010",
    "E2E-010",
    "test_ux_v4_profile.py",
])
def test_reject_truncated_shorthand_and_prefix_confused_ids(mini_repo, tmp_path, bad_case_id):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    e = _make_s00_receipt(repo, tmp_path / "r", product_sha=sha1, tool_sha=sha1, run_id="run-bad-id")
    e["selected"] = [bad_case_id]
    with pytest.raises(ValueError, match="unknown, truncated, shorthand, or prefix-confused"):
        bi.build_index([e], repo_root=repo)


def test_reject_missing_row_and_duplicate_rows(mini_repo, tmp_path):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]

    e_miss = _make_s00_receipt(repo, tmp_path / "miss", product_sha=sha1, tool_sha=sha1, run_id="run-miss")
    data = json.loads((Path(e_miss["folder"]) / "receipt.json").read_text())
    data["cases"].pop()
    e_miss = _rehash(e_miss, data)
    with pytest.raises(ValueError, match="355"):
        bi.build_index([e_miss], repo_root=repo)

    e_dup = _make_s00_receipt(repo, tmp_path / "dup", product_sha=sha1, tool_sha=sha1, run_id="run-dup")
    data = json.loads((Path(e_dup["folder"]) / "receipt.json").read_text())
    data["cases"][1] = copy.deepcopy(data["cases"][0])
    e_dup = _rehash(e_dup, data)
    with pytest.raises(ValueError, match="duplicate case_id"):
        bi.build_index([e_dup], repo_root=repo)

    e_sel = _make_s00_receipt(repo, tmp_path / "sel", product_sha=sha1, tool_sha=sha1, run_id="run-sel")
    e_sel["selected"] = ["S00.1", "S00.1"]
    with pytest.raises(ValueError, match="duplicate selected"):
        bi.build_index([e_sel], repo_root=repo)

    e_a = _make_s00_receipt(repo, tmp_path / "a", product_sha=sha1, tool_sha=sha1, run_id="dup-run")
    e_b = dict(e_a, label="test-dup-run-2")
    with pytest.raises(ValueError, match="duplicate manifest run_id"):
        bi.build_index([e_a, e_b], repo_root=repo)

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
    e2 = _make_s00_receipt(repo, tmp_path / "ok2", product_sha=sha1, tool_sha=sha1, run_id="ok-run-neg", negative=True)
    e3 = _make_s00_receipt(repo, tmp_path / "ok3", product_sha=sha2, tool_sha=sha2, run_id="ok-run-v2", channel="msedge")
    base = bi.build_index(
        [e1, e2, e3],
        excluded_sources=[{"source_ref": "synthetic://excluded", "kind": "test", "reason": "not official"}],
        repo_root=repo,
    )

    bad1 = copy.deepcopy(base)
    bad1["acceptance_gate"]["operational_acceptance_sha"] = sha1
    with pytest.raises(ValueError, match="operational_acceptance_sha"):
        bi.validate_index(bad1, repo_root=repo)

    bad2 = copy.deepcopy(base)
    bad2["acceptance_gate"]["parent_acceptance_granted"] = True
    with pytest.raises(ValueError, match="parent_acceptance_granted"):
        bi.validate_index(bad2, repo_root=repo)

    bad3 = copy.deepcopy(base)
    bad3["cases"][0]["acceptance_status"] = "PASS"
    with pytest.raises(ValueError, match="acceptance_status|recomputation"):
        bi.validate_index(bad3, repo_root=repo)

    bad4 = copy.deepcopy(base)
    unmapped = next(c for c in bad4["cases"] if c["registered_probe"] is None)
    unmapped["observations"] = [{"run_id": "ok-run", "partial_only": True}]
    with pytest.raises(ValueError, match="observation keys|unmapped|not selected"):
        bi.validate_index(bad4, repo_root=repo)

    bad5 = copy.deepcopy(base)
    bad5["cases"].pop()
    with pytest.raises(ValueError, match="355"):
        bi.validate_index(bad5, repo_root=repo)

    bad6 = copy.deepcopy(base)
    bad6["by_product_sha"][sha1]["run_ids"].append("ok-run-v2")
    bad6["by_product_sha"][sha1]["runs"].append(copy.deepcopy(bad6["by_product_sha"][sha2]["runs"][0]))
    with pytest.raises(ValueError, match="by_product_sha"):
        bi.validate_index(bad6, repo_root=repo)

    bad7 = copy.deepcopy(base)
    s00_obs = _case(bad7, "S00.1")["observations"][0]
    _case(bad7, "S02.1")["observations"] = [copy.deepcopy(s00_obs)]
    with pytest.raises(ValueError, match="not selected in run"):
        bi.validate_index(bad7, repo_root=repo)

    bad8 = copy.deepcopy(base)
    _case(bad8, "S00.1")["observations"][0]["evidence_files"] = {}
    with pytest.raises(ValueError, match="missing evidence_files"):
        bi.validate_index(bad8, repo_root=repo)

    bad9 = copy.deepcopy(base)
    bad9["excluded_non_official_sources"][0]["imported"] = True
    with pytest.raises(ValueError, match="imported!=false"):
        bi.validate_index(bad9, repo_root=repo)

    bad10 = copy.deepcopy(base)
    _case(bad10, "S00.1")["executed_count"] = 99
    with pytest.raises(ValueError, match="recomputation"):
        bi.validate_index(bad10, repo_root=repo)

    bad11 = copy.deepcopy(base)
    _case(bad11, "S00.1")["skipped_count"] = 1
    with pytest.raises(ValueError, match="recomputation"):
        bi.validate_index(bad11, repo_root=repo)

    # Codex2 regression (c): zeroed browser.json SHA-256 is NOT returned as valid offline
    # and MUST be rejected with receipt_entries re-verification.
    bad_digest = copy.deepcopy(base)
    _case(bad_digest, "S00.1")["observations"][1]["evidence_files"]["browser.json"] = "0" * 64
    off = bi.validate_index(bad_digest, repo_root=repo)
    assert off["originals_verified"] is False
    assert off["verification_mode"] == "structure_only_unverified_originals"
    assert "valid" not in off
    with pytest.raises(ValueError, match="differs from full rebuild"):
        bi.validate_index(bad_digest, repo_root=repo, receipt_entries=[e1, e2, e3])

    # --index-sha256 pin mismatch must be rejected.
    raw = json.dumps(base, ensure_ascii=False).encode("utf-8")
    with pytest.raises(ValueError, match="index SHA-256 mismatch"):
        bi.validate_index(base, repo_root=repo, expected_index_sha256="0" * 64, raw_index_bytes=raw)


def test_codex2_six_tamper_and_cross_case_regressions_on_saved_index():
    """Reproduce all 6 Codex2 Finding-1 mutations plus same-run cross-case misattribution."""
    assert COVERAGE_INDEX_PATH.is_file(), "coverage-index.json must exist"
    orig = json.loads(COVERAGE_INDEX_PATH.read_text(encoding="utf-8"))

    # (a) S00.1 negative obs FAIL -> PASS while run remains FAIL.
    mut_a = copy.deepcopy(orig)
    s00_neg = next(o for o in _case(mut_a, "S00.1")["observations"] if o["negative"])
    s00_neg["result"] = "PASS"
    with pytest.raises(ValueError, match="negative run observation cannot be PASS"):
        bi.validate_index(mut_a)

    # (a2) Also reject flipping negative run itself to PARTIAL/PASS.
    mut_a2 = copy.deepcopy(orig)
    neg_run = next(r for r in mut_a2["runs"] if r["negative"])
    neg_run["totals"]["PASS"] = 1
    neg_run["totals"]["FAIL"] = 0
    neg_run["result"] = "PARTIAL"
    neg_run["exit_code"] = 0
    with pytest.raises(ValueError, match="negative run cannot report PASS"):
        bi.validate_index(mut_a2)

    # (b) Delete S00.1 negative observation and sync executed_count + evidence_locations.
    mut_b = copy.deepcopy(orig)
    s00_b = _case(mut_b, "S00.1")
    removed = next(o for o in s00_b["observations"] if o["negative"])
    s00_b["observations"].remove(removed)
    s00_b["executed_count"] -= removed["executed"]
    s00_b["evidence_locations"] = [o["source_ref"] for o in s00_b["observations"]]
    with pytest.raises(ValueError, match="selected vs observations bijection mismatch"):
        bi.validate_index(mut_b)

    # (c) Mutate evidence_files.browser.json to 64 zeros: offline check MUST NOT claim valid=True.
    mut_c = copy.deepcopy(orig)
    s00_c_neg = next(o for o in _case(mut_c, "S00.1")["observations"] if o["negative"])
    s00_c_neg["evidence_files"]["browser.json"] = "0" * 64
    res_c = bi.validate_index(mut_c)
    assert res_c["originals_verified"] is False
    assert res_c["verification_mode"] == "structure_only_unverified_originals"
    assert "valid" not in res_c

    # (d) by_product_sha first bucket first run skipped_total -> 99.
    mut_d = copy.deepcopy(orig)
    first_key = next(iter(mut_d["by_product_sha"]))
    mut_d["by_product_sha"][first_key]["runs"][0]["skipped_total"] = 99
    with pytest.raises(ValueError, match="by_product_sha"):
        bi.validate_index(mut_d)

    # (e) gap_summary.screens.with_full_11_states_3_widths_keyboard_verified -> 60.
    mut_e = copy.deepcopy(orig)
    mut_e["gap_summary"]["screens"]["with_full_11_states_3_widths_keyboard_verified"] = 60
    with pytest.raises(ValueError, match="gap_summary"):
        bi.validate_index(mut_e)

    # (f) S00.1 gap.responsible_tasks -> ["UX5-LEDGER"].
    mut_f = copy.deepcopy(orig)
    _case(mut_f, "S00.1")["gap"]["responsible_tasks"] = ["UX5-LEDGER"]
    with pytest.raises(ValueError, match="recomputation"):
        bi.validate_index(mut_f)

    # Same-run cross-case misattribution 1: swap S00.2 & S07.1 inside ci-52059164556-1-chrome-diagnostics.
    mut_swap1 = copy.deepcopy(orig)
    c_s002 = _case(mut_swap1, "S00.2")
    c_s071 = _case(mut_swap1, "S07.1")
    i1 = next(i for i, o in enumerate(c_s002["observations"]) if o["run_id"] == "ci-52059164556-1-chrome-diagnostics")
    i2 = next(i for i, o in enumerate(c_s071["observations"]) if o["run_id"] == "ci-52059164556-1-chrome-diagnostics")
    c_s002["observations"][i1], c_s071["observations"][i2] = c_s071["observations"][i2], c_s002["observations"][i1]
    with pytest.raises(ValueError, match="cross-case misattribution"):
        bi.validate_index(mut_swap1)

    # Same-run cross-case misattribution 2: swap S16.2 & S21.2 inside ci-52059164556-1-chrome-refund.
    mut_swap2 = copy.deepcopy(orig)
    c_s162 = _case(mut_swap2, "S16.2")
    c_s212 = _case(mut_swap2, "S21.2")
    j1 = next(i for i, o in enumerate(c_s162["observations"]) if o["run_id"] == "ci-52059164556-1-chrome-refund")
    j2 = next(i for i, o in enumerate(c_s212["observations"]) if o["run_id"] == "ci-52059164556-1-chrome-refund")
    c_s162["observations"][j1], c_s212["observations"][j2] = c_s212["observations"][j2], c_s162["observations"][j1]
    with pytest.raises(ValueError, match="cross-case misattribution"):
        bi.validate_index(mut_swap2)

    # Same-run cross-case misattribution 3: attach S16.2 payload onto UX5-UC-16-C-N01.
    mut_swap3 = copy.deepcopy(orig)
    s162_obs = next(o for o in _case(mut_swap3, "S16.2")["observations"] if o["run_id"] == "ci-52059164556-1-chrome-refund")
    n01 = _case(mut_swap3, "UX5-UC-16-C-N01")
    k1 = next(i for i, o in enumerate(n01["observations"]) if o["run_id"] == "ci-52059164556-1-chrome-refund")
    n01["observations"][k1] = copy.deepcopy(s162_obs)
    with pytest.raises(ValueError, match="refund chain test_id mismatch"):
        bi.validate_index(mut_swap3)

    # Tampered observation source_ref / label / verifier.
    for field in ("source_ref", "label", "verifier"):
        mut_field = copy.deepcopy(orig)
        _case(mut_field, "S00.1")["observations"][0][field] = "tampered-value"
        with pytest.raises(ValueError, match=f"observation {field} mismatch"):
            bi.validate_index(mut_field)


def test_finding2_version_scoped_assertions_and_side_effects():
    orig = json.loads(COVERAGE_INDEX_PATH.read_text(encoding="utf-8"))

    # S14.2 strictly separates 4a331bb4 (read-only 3-width) from f4e9c65b (+1440px service_flow).
    s14 = _case(orig, "S14.2")
    obs_4a = next(o for o in s14["observations"] if o["product_sha"].startswith("4a331bb4"))
    obs_f4 = next(o for o in s14["observations"] if o["product_sha"].startswith("f4e9c65b"))
    assert obs_4a["probe_revision_profile"] == "read_only_3width_only"
    assert obs_4a["observed_http_statuses"] == [200, 403]
    assert 412 not in obs_4a["observed_http_statuses"]
    assert "no 1440px service_flow" in obs_4a["observed_assertions"][0]
    assert all("13 SERVICE_WRITES" not in a and "26 UI stage screenshots" not in a for a in obs_4a["observed_assertions"])

    assert obs_f4["probe_revision_profile"] == "read_only_3width_plus_service_flow_1440"
    assert obs_f4["observed_http_statuses"] == [200, 201, 403, 412]
    assert any("pre-423b9079" in a for a in obs_f4["observed_assertions"])
    assert all(v == "unverified" for v in s14["side_effect_verification"]["four_side_effect_categories"].values())

    # S03.1 has 200 and 403 only — NO 412 and NO 404.
    s03 = _case(orig, "S03.1")
    for o in s03["observations"]:
        assert o["observed_http_statuses"] == [200, 403]
    assert all(v == "unverified" for v in s03["side_effect_verification"]["four_side_effect_categories"].values())

    # E2E-05 / UC-16-C mark payout partial_only; signing, delivery, activation remain unverified.
    e05 = _case(orig, "E2E-05")
    cats = e05["side_effect_verification"]["four_side_effect_categories"]
    assert cats["payout"].startswith("partial_only")
    assert cats["signing"] == "unverified"
    assert cats["delivery"] == "unverified"
    assert cats["activation"] == "unverified"

    # Unregistered case stays completely unverified.
    u = _case(orig, "UX5-UC-01-A-N01")
    assert u["verified_assertions"] == []
    assert u["side_effect_verification"]["status"] == "unverified"


def test_finding3_e2e_nodes_screen_gaps_and_unmerged_markdown(mini_repo, tmp_path):
    orig = json.loads(COVERAGE_INDEX_PATH.read_text(encoding="utf-8"))

    # All 7 journeys have concrete nodes and exception/recovery paths.
    for i in range(1, 8):
        j = _case(orig, f"E2E-{i:02d}")
        jd = j["journey_detail"]
        assert len(jd["nodes"]) >= 3
        assert len(jd["exception_and_recovery_paths"]) >= 2
        assert jd["full_journey_verified"] is False
    e05_axes = {n["axis"] for n in _case(orig, "E2E-05")["journey_detail"]["nodes"]}
    assert "axis_1_termination_entitlement" in e05_axes
    assert "axis_2_refund_payout_reconciliation" in e05_axes

    # All 60 screens expose structured gap details with physical Windows Edge UX4-UAT entry.
    screens = [c for c in orig["cases"] if c["kind"] == "screen"]
    assert len(screens) == 60
    for s in screens:
        sgd = s["screen_gap_detail"]
        assert set(sgd["widths"].keys()) == {"1280", "1440", "1600", "all_3_widths_full_mode_verified", "missing_width_notes"}
        assert sgd["keyboard"]["full_keyboard_verified"] is False
        assert sgd["common_states"]["required_count"] == 11
        assert sgd["common_states"]["all_11_states_verified"] is False
        be = sgd["browsers_and_environments"]
        assert be["physical_windows_edge_verified"] is False
        assert be["windows_edge_physical_entry"] == "tests/e2e/ux4_uat/windows/run_windows.py"

    # S14.2 has Chrome (f4e9c65b) and hosted Edge (4a331bb4) on DIFFERENT SHAs -> MUST stay split!
    s14 = _case(orig, "S14.2")
    be14 = s14["screen_gap_detail"]["browsers_and_environments"]
    assert be14["same_product_sha_dual_browser_verified"] is False
    assert be14["split_sha_chrome_and_hosted_edge_only"] is True
    assert "missing_same_product_sha_chrome_and_edge_pair" in s14["gap"]["gap_reasons"]
    assert "missing_physical_windows_edge_desktop_via_ux4_uat_entry" in s14["gap"]["gap_reasons"]
    assert "service_flow_1440px_only_missing_1280_1600_and_same_sha_edge" in s14["gap"]["gap_reasons"]

    # Same split-SHA rule on synthetic mini_repo index.
    repo, sha1, sha2 = mini_repo["repo"], mini_repo["sha1"], mini_repo["sha2"]
    e1 = _make_s00_receipt(repo, tmp_path / "c1", product_sha=sha1, tool_sha=sha1, run_id="split-chrome", channel="chrome")
    e2 = _make_s00_receipt(repo, tmp_path / "c2", product_sha=sha2, tool_sha=sha2, run_id="split-edge", channel="msedge")
    idx = bi.build_index([e1, e2], repo_root=repo)
    assert _case(idx, "S00.1")["screen_gap_detail"]["browsers_and_environments"]["same_product_sha_dual_browser_verified"] is False
    assert "missing_physical_windows_edge_desktop_via_ux4_uat_entry" in _case(idx, "S00.1")["gap"]["gap_reasons"]

    # Markdown must NOT merge UC-16-C cases or runs, and must list UX5-UC-16-C-N01/E01/E02 individually.
    md = bi.render_markdown_tables(orig)
    assert "PASS[chrome,chrome,msedge,msedge]" not in md
    for cid in ("UX5-UC-16-C-N01", "UX5-UC-16-C-E01"):
        row = next(line for line in md.splitlines() if line.startswith(f"| `{cid}` |"))
        assert "ci-52059164556-1-chrome-refund" in row
        assert "ci-52059164556-1-msedge-refund" in row
    e02_row = next(line for line in md.splitlines() if line.startswith("| `UX5-UC-16-C-E02` |"))
    assert "無（NOT_RUN）" in e02_row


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
    assert bi.validate_index(index, repo_root=repo, receipt_entries=[entry])["valid"] is True
    case = _case(index, "UX5-UC-01-A-N01")
    assert case["acceptance_status"] == "NOT_RUN"
    assert case["executed_count"] == 0
    assert len(case["observations"]) == 1
    assert case["observations"][0]["result"] == "BLOCKED"
    assert case["observations"][0]["executed"] == 0
    assert case["observations"][0]["observation_kind"] == "blocked_zero_executed"
    assert case["observations"][0]["partial_only"] is False

    # Finding 4: BLOCKED zero-executed must NOT increment with_verified_partial_observation
    # and must NOT be tagged partial_probe_only_not_full_acceptance.
    assert index["gap_summary"]["cases_with_verified_partial_observation"] == 0
    assert index["gap_summary"]["cases_with_blocked_observation"] == 1
    assert index["gap_summary"]["cases_with_any_observation_record"] == 1
    profile_stats = index["gap_summary"]["by_task"]["UX5-PROFILE"]
    assert profile_stats["with_verified_partial_observation"] == 0
    assert profile_stats["with_blocked_observation"] == 1
    assert "partial_probe_only_not_full_acceptance" not in case["gap"]["gap_reasons"]
    assert "blocked_receipt_zero_executed" in case["gap"]["gap_reasons"]
    assert case["gap"]["blocked_reasons"] == ["run-unmapped-blocked: no registered browser test"]

    tampered = copy.deepcopy(index)
    tampered_case = _case(tampered, "UX5-UC-01-A-N01")
    tampered_case["observations"][0]["result"] = "PASS"
    tampered_case["observations"][0]["executed"] = 1
    with pytest.raises(ValueError, match="observation_kind|partial_only|unmapped"):
        bi.validate_index(tampered, repo_root=repo)


def test_fail_and_negative_obs_separated_from_verified_partial(mini_repo, tmp_path):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    e_fail = _make_s00_receipt(
        repo, tmp_path / "fail", product_sha=sha1, tool_sha=sha1, run_id="run-s00-fail", interaction_fail=True
    )
    e_neg = _make_s00_receipt(
        repo, tmp_path / "neg", product_sha=sha1, tool_sha=sha1, run_id="run-s00-neg", negative=True
    )

    idx_fail = bi.build_index([e_fail], repo_root=repo, base_sha=sha1)
    assert bi.validate_index(idx_fail, repo_root=repo, receipt_entries=[e_fail])["valid"] is True
    assert idx_fail["gap_summary"]["cases_with_verified_partial_observation"] == 0
    assert idx_fail["gap_summary"]["cases_with_fail_observation"] == 1
    assert idx_fail["gap_summary"]["cases_with_negative_observation"] == 0
    assert idx_fail["gap_summary"]["by_task"]["UX5-FOUNDATION"]["with_verified_partial_observation"] == 0
    assert idx_fail["gap_summary"]["by_task"]["UX5-FOUNDATION"]["with_fail_observation"] == 1
    s00_f = _case(idx_fail, "S00.1")
    assert "partial_probe_only_not_full_acceptance" not in s00_f["gap"]["gap_reasons"]
    assert "observed_probe_failed" in s00_f["gap"]["gap_reasons"]
    assert s00_f["verified_assertions"] == []
    assert s00_f["gap"]["fail_reasons"] == ["run-s00-fail: workbench-interaction"]

    idx_neg = bi.build_index([e_neg], repo_root=repo, base_sha=sha1)
    assert bi.validate_index(idx_neg, repo_root=repo, receipt_entries=[e_neg])["valid"] is True
    assert idx_neg["gap_summary"]["cases_with_verified_partial_observation"] == 0
    assert idx_neg["gap_summary"]["cases_with_fail_observation"] == 0
    assert idx_neg["gap_summary"]["cases_with_negative_observation"] == 1
    assert idx_neg["gap_summary"]["by_task"]["UX5-FOUNDATION"]["with_verified_partial_observation"] == 0
    assert idx_neg["gap_summary"]["by_task"]["UX5-FOUNDATION"]["with_negative_observation"] == 1
    s00_n = _case(idx_neg, "S00.1")
    assert "partial_probe_only_not_full_acceptance" not in s00_n["gap"]["gap_reasons"]
    assert "negative_probe_only_no_positive_observation" in s00_n["gap"]["gap_reasons"]
    assert s00_n["verified_assertions"] == []
    assert s00_n["observations"][0]["probe_revision_profile"] == "negative_completed_count"
    assert s00_n["gap"]["negative_fail_reasons"] == ["run-s00-neg: completed-count"]


def test_cli_build_verify_render_and_option_enforcement(mini_repo, tmp_path):
    repo, sha1, sha2 = mini_repo["repo"], mini_repo["sha1"], mini_repo["sha2"]
    e = _make_s00_receipt(repo, tmp_path / "cli-run", product_sha=sha1, tool_sha=sha1, run_id="cli-s00-01")
    manifest = tmp_path / "manifest.json"
    _write_json(manifest, {"receipts": [e], "excluded_non_official_sources": []})
    out_path = tmp_path / "out-index.json"

    built = subprocess.run(
        [
            sys.executable,
            str(BUILD_INDEX_PATH),
            "--manifest", str(manifest),
            "--output", str(out_path),
            "--repo-root", str(repo),
            "--base-sha", sha1,
        ],
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    build_meta = json.loads(built.stdout)
    assert build_meta["verification_mode"] == "originals_reverified"
    idx_sha = build_meta["index_sha256"]

    # Missing both --manifest and --structure-only must fail with exit 2.
    no_mode = subprocess.run(
        [sys.executable, str(BUILD_INDEX_PATH), "--verify-index", str(out_path)],
        capture_output=True,
        text=True,
    )
    assert no_mode.returncode == 2

    no_mode_render = subprocess.run(
        [sys.executable, str(BUILD_INDEX_PATH), "--render-markdown", str(out_path)],
        capture_output=True,
        text=True,
    )
    assert no_mode_render.returncode == 2

    # --verify-index with --operational-acceptance-sha MUST fail with exit 2.
    bad_acc = subprocess.run(
        [
            sys.executable, str(BUILD_INDEX_PATH),
            "--verify-index", str(out_path),
            "--structure-only",
            "--operational-acceptance-sha", "0" * 40,
        ],
        capture_output=True,
        text=True,
    )
    assert bad_acc.returncode == 2

    bad_acc_render = subprocess.run(
        [
            sys.executable, str(BUILD_INDEX_PATH),
            "--render-markdown", str(out_path),
            "--structure-only",
            "--operational-acceptance-sha", "0" * 40,
        ],
        capture_output=True,
        text=True,
    )
    assert bad_acc_render.returncode == 2

    # Wrong --base-sha must fail.
    bad_base = subprocess.run(
        [
            sys.executable, str(BUILD_INDEX_PATH),
            "--verify-index", str(out_path),
            "--manifest", str(manifest),
            "--repo-root", str(repo),
            "--base-sha", sha2,
        ],
        capture_output=True,
        text=True,
    )
    assert bad_base.returncode == 2

    # Full originals re-verification succeeds with matching --index-sha256.
    ver_full = subprocess.run(
        [
            sys.executable, str(BUILD_INDEX_PATH),
            "--verify-index", str(out_path),
            "--manifest", str(manifest),
            "--repo-root", str(repo),
            "--index-sha256", idx_sha,
            "--base-sha", sha1,
        ],
        capture_output=True,
        text=True,
    )
    assert ver_full.returncode == 0, ver_full.stderr
    assert json.loads(ver_full.stdout)["valid"] is True
    assert json.loads(ver_full.stdout)["originals_verified"] is True

    # Tampered evidence_files digest rejected in manifest mode.
    tampered = json.loads(out_path.read_text(encoding="utf-8"))
    _case(tampered, "S00.1")["observations"][0]["evidence_files"]["browser.json"] = "0" * 64
    t_path = tmp_path / "tampered-index.json"
    t_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    ver_tampered = subprocess.run(
        [
            sys.executable, str(BUILD_INDEX_PATH),
            "--verify-index", str(t_path),
            "--manifest", str(manifest),
            "--repo-root", str(repo),
        ],
        capture_output=True,
        text=True,
    )
    assert ver_tampered.returncode == 2

    # Offline --structure-only explicitly marks originals_verified=false (not valid=true).
    ver_off = subprocess.run(
        [sys.executable, str(BUILD_INDEX_PATH), "--verify-index", str(out_path), "--structure-only"],
        capture_output=True,
        text=True,
    )
    assert ver_off.returncode == 0, ver_off.stderr
    off_json = json.loads(ver_off.stdout)
    assert off_json["originals_verified"] is False
    assert off_json["verification_mode"] == "structure_only_unverified_originals"
    assert "valid" not in off_json

    # --render-markdown --structure-only emits offline warning banner.
    ren_off = subprocess.run(
        [sys.executable, str(BUILD_INDEX_PATH), "--render-markdown", str(out_path), "--structure-only"],
        capture_output=True,
        text=True,
    )
    assert ren_off.returncode == 0, ren_off.stderr
    assert "離線結構檢查模式" in ren_off.stdout
    assert "originals_verified=false" in ren_off.stdout

    # --render-markdown --manifest succeeds cleanly without offline warning.
    ren_full = subprocess.run(
        [
            sys.executable, str(BUILD_INDEX_PATH),
            "--render-markdown", str(out_path),
            "--manifest", str(manifest),
            "--repo-root", str(repo),
        ],
        capture_output=True,
        text=True,
    )
    assert ren_full.returncode == 0, ren_full.stderr
    assert "離線結構檢查模式" not in ren_full.stdout
    assert "cli-s00-01" in ren_full.stdout


def test_cli_verify_and_reject_invalid_index(tmp_path):
    assert COVERAGE_INDEX_PATH.is_file(), "coverage-index.json must exist"
    ok = subprocess.run(
        [sys.executable, str(BUILD_INDEX_PATH), "--verify-index", str(COVERAGE_INDEX_PATH), "--structure-only"],
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 0, ok.stderr
    summary = json.loads(ok.stdout)
    assert summary["structure_valid"] is True
    assert summary["originals_verified"] is False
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
        [sys.executable, str(BUILD_INDEX_PATH), "--verify-index", str(bad_path), "--structure-only"],
        capture_output=True,
        text=True,
    )
    assert bad.returncode == 2


def _resign(repo: Path, entry: dict, selected: list[str], commands: dict, problem: str | None = None, **binding_changes) -> dict:
    """Rebuild receipt.json from the folder's raw files with the official receipt.report."""
    folder = Path(entry["folder"])
    raw_sources = {name: (repo / "project/reviews/2026-12-15-ux5" / name).read_bytes() for name in receipt_mod.SOURCES}
    rows = receipt_mod.ledger(raw_sources)
    binding = dict(json.loads((folder / "receipt.json").read_text())["binding"], selected=selected, **binding_changes)
    report = receipt_mod.report(folder, binding, rows, selected, commands, problem)
    return dict(_rehash(entry, report), selected=selected)


def _workbench_failure(repo: Path, folder: Path, sha: str, *, negative: bool, reached: int) -> dict:
    """S00.1 run interrupted by workbench-interaction after `reached` recorded widths."""
    run_id = f"wb-{'neg' if negative else 'pos'}-{reached}"
    entry = _make_s00_receipt(repo, folder, product_sha=sha, tool_sha=sha, run_id=run_id)
    binding = dict(json.loads((folder / "receipt.json").read_text())["binding"], negative=negative)
    trace = json.loads((folder / "browser.json").read_text())
    trace.update(binding=binding, checks=trace["checks"][:reached], reason="workbench-interaction", result="FAIL")
    for check in trace["checks"]:
        check["expected"] = 13 if negative else 12
    _write_json(folder / "browser.json", trace)
    for width in receipt_mod.WIDTHS:
        effects = folder / f"effects-{width}.json"
        if width in receipt_mod.WIDTHS[:reached]:
            _write_json(effects, dict(json.loads(effects.read_text()), binding=binding))
        else:
            effects.unlink()
            (folder / f"work-{width}.png").unlink()
    commands = dict.fromkeys((*receipt_mod.SETUP, "browser"), 0) | {"browser": 1}
    return dict(_resign(repo, entry, ["S00.1"], commands, negative=negative), negative=negative)


def _interrupted_revenue(repo: Path, folder: Path, sha: str) -> dict:
    """Official S15.2 interruption: first width times out, a later width still finishes."""
    entry = _make_s00_receipt(repo, folder, product_sha=sha, tool_sha=sha, run_id="revenue-interrupted")
    selected = ["S15.2"]
    binding = dict(json.loads((folder / "receipt.json").read_text())["binding"], selected=selected)
    image = _png(1280)
    (folder / "revenue-failure-1280.png").write_bytes(image)
    _write_json(folder / "revenue-world.json", {"binding": binding})
    _write_json(folder / "revenue.json", {
        "binding": binding,
        "entry": receipt_mod.PROBES["S15.2"].entry,
        "platform": "linux",
        "os_version": "synthetic-test-os",
        "headed": False,
        "result": "FAIL",
        "checks": [
            {"width": 1280, "steps": [{}, {}, {}], "failures": [], "result": "FAIL", "failure": "timeout",
             "screenshots": {"failure": _sha256(image)}},
            {"width": 1440, "height": 900, "locale": "zh-TW", "timezone": "Asia/Taipei",
             "brand": "Google Chrome", "version": "133.0.1.2", "failures": [], "result": "PASS"},
        ],
    })
    return _resign(repo, entry, selected, dict.fromkeys((*receipt_mod.SETUP, "revenue"), 0) | {"revenue": 1})


def _build_verify_render(repo: Path, tmp_path: Path, entry: dict) -> tuple[dict, str]:
    """Run the public CLI build, originals verification and render for one receipt."""
    manifest, out = tmp_path / "manifest.json", tmp_path / "index.json"
    _write_json(manifest, {"receipts": [entry], "excluded_non_official_sources": []})
    common = [sys.executable, str(BUILD_INDEX_PATH), "--manifest", str(manifest), "--repo-root", str(repo)]
    outputs = []
    for mode in ("--output", "--verify-index", "--render-markdown"):
        proc = subprocess.run([*common, mode, str(out)], capture_output=True, text=True)
        assert proc.returncode == 0, f"{mode}: {proc.stderr}"
        outputs.append(proc.stdout)
    assert json.loads(outputs[1])["originals_verified"] is True
    index = json.loads(out.read_text(encoding="utf-8"))
    assert bi.validate_index(index, repo_root=repo)["structure_valid"] is True
    return index, outputs[2]


@pytest.mark.parametrize("negative", [True, False])
@pytest.mark.parametrize("reached", [0, 1, 2, 3])
def test_interaction_failure_claims_only_what_the_trace_reached(mini_repo, tmp_path, negative, reached):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    entry = _workbench_failure(repo, tmp_path / "run", sha1, negative=negative, reached=reached)
    index, markdown = _build_verify_render(repo, tmp_path, entry)
    case = _case(index, "S00.1")
    obs, = case["observations"]
    assert obs["result"] == "FAIL" and obs["executed"] == 1 and obs["reason"] == "workbench-interaction"
    assert obs["observation_kind"] == ("negative_unexpected_fail" if negative else "partial_fail")
    assert obs["observed_assertions"] == obs["observed_side_effect_controls"] == []
    assert case["verified_assertions"] == case["side_effect_controls"] == []
    assert case["side_effect_verification"]["status"] == "unverified"
    # The trace records which widths were captured, not which of them caused the interruption.
    widths = receipt_mod.WIDTHS[:reached]
    assert obs["width_results"] == [{"width": w, "result": "UNVERIFIED", "failures": []} for w in widths]
    listed = case["screen_gap_detail"]["widths"]
    assert [w for w in receipt_mod.WIDTHS if listed[str(w)]] == widths
    assert all(row["result"] == "FAIL" and row["width_result"] == "UNVERIFIED"
               for w in widths for row in listed[str(w)])
    counts = case["observation_counts"]
    assert counts["negative_fail"] == counts["pass"] == 0
    assert counts["negative_unexpected_fail" if negative else "fail"] == 1
    summary = index["gap_summary"]
    assert summary["cases_with_negative_observation"] == 0
    assert summary["cases_with_unexpected_negative_failure"] == int(negative)
    reason = [f"{entry['run_id']}: workbench-interaction"]
    assert case["gap"]["negative_unexpected_fail_reasons" if negative else "fail_reasons"] == reason
    assert case["gap"]["negative_fail_reasons"] == []
    row = next(line for line in markdown.splitlines() if line.startswith("| `S00.1` |"))
    assert "workbench-interaction" in row and ("非預期失敗" in row) is negative


def test_completed_count_negative_keeps_its_verified_count_and_effects(mini_repo, tmp_path):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    entry = _make_s00_receipt(repo, tmp_path / "run", product_sha=sha1, tool_sha=sha1, run_id="neg-count", negative=True)
    index, _ = _build_verify_render(repo, tmp_path, entry)
    case = _case(index, "S00.1")
    obs, = case["observations"]
    assert obs["observation_kind"] == "negative_expected_fail"
    assert obs["width_results"] == [{"width": 1280, "result": "FAIL", "failures": ["completed-count"]}]
    assert obs["observed_assertions"] and all("1280x900" in a for a in obs["observed_assertions"])
    assert any("write_requests == 0" in c for c in obs["observed_side_effect_controls"])
    listed = case["screen_gap_detail"]["widths"]
    assert [bool(listed[w]) for w in ("1280", "1440", "1600")] == [True, False, False]

    # An unexpected failure cannot be relabelled as the expected one, or vice versa, even offline.
    for field, value in (("reason", "workbench-interaction"), ("observation_kind", "negative_unexpected_fail"),
                         ("width_results", []), ("evidence_files", {"browser.json": "0" * 64})):
        bad = copy.deepcopy(index)
        _case(bad, "S00.1")["observations"][0][field] = value
        with pytest.raises(ValueError):
            bi.validate_index(bad, repo_root=repo)


def test_three_width_pass_lists_all_widths(mini_repo, tmp_path):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    entry = _make_s00_receipt(repo, tmp_path / "run", product_sha=sha1, tool_sha=sha1, run_id="pos-three")
    index, _ = _build_verify_render(repo, tmp_path, entry)
    case = _case(index, "S00.1")
    assert [r["width"] for r in case["observations"][0]["width_results"]] == receipt_mod.WIDTHS
    for width in ("1280", "1440", "1600"):
        row, = case["screen_gap_detail"]["widths"][width]
        assert row["result"] == row["width_result"] == "PASS"
    bad = copy.deepcopy(index)
    _case(bad, "S00.1")["observations"][0]["width_results"].pop()
    with pytest.raises(ValueError, match="width_results"):
        bi.validate_index(bad, repo_root=repo)


@pytest.mark.parametrize("negative", [True, False])
def test_blocked_registered_probe_builds_verifies_and_renders(mini_repo, tmp_path, negative):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    entry = _make_s00_receipt(repo, tmp_path / "run", product_sha=sha1, tool_sha=sha1, run_id="s00-blocked", negative=negative)
    entry = _resign(repo, entry, ["S00.1"], {}, "missing browser")
    index, markdown = _build_verify_render(repo, tmp_path, entry)
    case = _case(index, "S00.1")
    obs, = case["observations"]
    assert (obs["result"], obs["executed"], obs["reason"]) == ("BLOCKED", 0, "missing browser")
    assert obs["observation_kind"] == "blocked_zero_executed" and obs["partial_only"] is False
    assert obs["evidence_files"] == {} and obs["width_results"] == []
    assert obs["observed_assertions"] == obs["observed_side_effect_controls"] == []
    assert not any(case["screen_gap_detail"]["widths"][w] for w in ("1280", "1440", "1600"))
    assert case["gap"]["blocked_reasons"] == ["s00-blocked: missing browser"]
    assert index["gap_summary"]["cases_with_blocked_observation"] == 1
    assert index["gap_summary"]["cases_with_verified_partial_observation"] == 0
    assert "missing browser" in markdown

    for change, error in (({"result": "PASS", "executed": 1}, "cannot be PASS" if negative else "observation_kind"),
                          ({"evidence_files": {"browser.json": "0" * 64}}, "evidence_files"),
                          ({"reason": "other"}, "reason")):
        bad = copy.deepcopy(index)
        _case(bad, "S00.1")["observations"][0].update(change)
        with pytest.raises(ValueError, match=error):
            bi.validate_index(bad, repo_root=repo)


def test_interrupted_revenue_keeps_evidence_without_credit(mini_repo, tmp_path):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    entry = _interrupted_revenue(repo, tmp_path / "run", sha1)
    index, markdown = _build_verify_render(repo, tmp_path, entry)
    case = _case(index, "S15.2")
    obs, = case["observations"]
    assert (obs["result"], obs["executed"], obs["reason"]) == ("BLOCKED", 0, "1280 timeout after 3 steps")
    assert set(obs["evidence_files"]) == {"revenue.json", "revenue-world.json", "revenue-failure-1280.png"}
    assert obs["width_results"] == [
        {"width": 1280, "result": "INTERRUPTED", "failures": ["timeout after 3 steps"]},
        {"width": 1440, "result": "UNVERIFIED", "failures": []},
    ]
    assert obs["observed_assertions"] == obs["observed_side_effect_controls"] == obs["observed_http_statuses"] == []
    widths = case["screen_gap_detail"]["widths"]
    assert not any(widths[w] for w in ("1280", "1440", "1600"))
    assert any("revenue-interrupted" in note and "timeout after 3 steps" in note for note in widths["missing_width_notes"])
    assert case["side_effect_verification"]["status"] == "unverified"
    assert index["gap_summary"]["cases_with_verified_partial_observation"] == 0
    assert "1280 timeout after 3 steps" in markdown

    evidence = obs["evidence_files"]
    for bad_evidence in (
        dict(evidence, **{"work-1280.png": "0" * 64}),
        dict(evidence, **{"revenue-failure-1440.png": "0" * 64}),
        {k: v for k, v in evidence.items() if k != "revenue-failure-1280.png"},
        {},
    ):
        bad = copy.deepcopy(index)
        _case(bad, "S15.2")["observations"][0]["evidence_files"] = bad_evidence
        with pytest.raises(ValueError, match="evidence_files"):
            bi.validate_index(bad, repo_root=repo)
    for reason in ("1440 timeout after 3 steps", "missing browser"):
        bad = copy.deepcopy(index)
        _case(bad, "S15.2")["observations"][0]["reason"] = reason
        with pytest.raises(ValueError, match="reason"):
            bi.validate_index(bad, repo_root=repo)


@pytest.mark.parametrize("key", ["skip", "skipped"])
@pytest.mark.parametrize("level", ["trace", "interrupted width", "other width"])
def test_interrupted_revenue_with_skip_marker_is_rejected(mini_repo, tmp_path, monkeypatch, level, key):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    entry = _interrupted_revenue(repo, tmp_path / "run", sha1)
    path = tmp_path / "run/revenue.json"
    trace = json.loads(path.read_text())
    marked = {"trace": trace, "interrupted width": trace["checks"][0], "other width": trace["checks"][1]}[level]
    marked[key] = level == "trace"  # the official rule rejects the key itself, even when it is false
    _write_json(path, trace)
    # receipt.py returns BLOCKED for the interruption before its own skip check, so the receipt is official.
    entry = _resign(repo, entry, ["S15.2"], dict.fromkeys(receipt_mod.SETUP, 0) | {"revenue": 1})
    manifest, out, saved = (tmp_path / name for name in ("manifest.json", "index.json", "saved.json"))
    _write_json(manifest, {"receipts": [entry], "excluded_non_official_sources": []})
    common = [sys.executable, str(BUILD_INDEX_PATH), "--repo-root", str(repo)]

    # An index saved without the check is structurally valid, so only the original can expose the marker.
    monkeypatch.setattr(bi, "_reject_skip_marker", lambda *_: None, raising=False)
    _write_json(saved, bi.build_index([entry], repo_root=repo))
    offline = subprocess.run([*common, "--structure-only", "--verify-index", str(saved)], capture_output=True, text=True)
    assert offline.returncode == 0, offline.stderr

    for mode, target in (("--output", out), ("--verify-index", saved), ("--render-markdown", saved)):
        proc = subprocess.run([*common, "--manifest", str(manifest), mode, str(target)], capture_output=True, text=True)
        assert proc.returncode == 2 and "S15.2: skip marker in revenue.json" in proc.stderr, f"{mode}: {proc.stderr}"
        assert proc.stdout == ""
    assert not out.exists()


@pytest.mark.parametrize("selected", [["E2E-05"], ["E2E-05", "S16.2", "S21.2"]])
def test_blocked_refund_case_with_and_without_its_screens(mini_repo, tmp_path, selected):
    repo, sha1 = mini_repo["repo"], mini_repo["sha1"]
    entry = _make_s00_receipt(repo, tmp_path / "run", product_sha=sha1, tool_sha=sha1, run_id="refund-blocked")
    entry = _resign(repo, entry, selected, {}, "missing browser")
    index, _ = _build_verify_render(repo, tmp_path, entry)
    obs, = _case(index, "E2E-05")["observations"]
    assert obs["result"] == "BLOCKED" and obs["evidence_files"] == {} and obs["width_results"] is None
    assert obs["scope"] == ("partial_refund_chain" if len(selected) == 3 else "unmapped")


def _screen_trace(name: str, checks: list[dict], reason: str, *, result: str = "FAIL") -> list[dict]:
    """Per-width reading of a trace whose digest the official verifier already bound."""
    raw = json.dumps({"checks": checks}).encode()
    return bi._width_results(raw, name, result=result, reason=reason)


def test_width_results_follow_each_official_failure_format():
    # screen_evidence / audit_evidence stop at the failed widths: other widths are not verified.
    staged = _screen_trace("S03.1", [
        {"width": 1280, "result": "PASS"},
        {"width": 1440, "result": "FAIL", "stage": "evaluate", "failure": "timeout"},
        {"width": 1600, "result": "PASS"},
    ], "1440 evaluate timeout")
    assert [(r["width"], r["result"], r["failures"]) for r in staged] == [
        (1280, "UNVERIFIED", []), (1440, "FAIL", ["evaluate timeout"]), (1600, "UNVERIFIED", [])]
    # Measured failures (S07.1/S15.1/S15.2) are recomputed for every width.
    measured = _screen_trace("S15.2", [
        {"width": 1280, "result": "PASS", "failures": []},
        {"width": 1440, "result": "FAIL", "failures": ["list", "posted"]},
        {"width": 1600, "result": "PASS", "failures": []},
    ], "1440 list, 1440 posted")
    assert [r["result"] for r in measured] == ["PASS", "FAIL", "PASS"]
    # S14.2 can fail in its 1440px flow after all three read widths were verified.
    flow = _screen_trace("S14.2", [{"width": w, "result": "PASS"} for w in receipt_mod.WIDTHS], "1440 flow schedule timeout")
    assert [r["result"] for r in flow] == ["PASS"] * 3
