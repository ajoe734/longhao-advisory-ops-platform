"""Socket-free UC-20 commands and receipt regression tests. No browser credit."""
from contextlib import contextmanager
from copy import deepcopy
import json
import os
import socket
import subprocess
import sys
from unittest.mock import patch

import pytest

import receipt
import run
from test_receipt import png, sample as workbench, validate, write_json


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    from fastapi.testclient import TestClient

    directory = tmp_path_factory.mktemp("audit")
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app = run.build_fixture()
        world = run.AuditWorld(app, directory)
        with TestClient(app) as client:
            head = receipt.git("rev-parse", "HEAD").decode().strip()
            binding, rows = receipt.binding(head, head, "offline", "chrome", False)
            binding["selected"] = ["S20.1"]
            trace = dict(binding=binding, entry="/admin/?as=internal-auditor#/audit/evidence", platform="linux",
                         os_version="offline", headed=False, checks=[], result="PASS")
            for width in receipt.WIDTHS:
                plan, snapshots = exercise(client, world, f"合成抽樣 offline {width}")
                trace["checks"].append(format_check(width, plan, snapshots))
            return binding, rows, trace, world.evidence(binding)


def exercise(client, world, title):
    from qa.test_ux_v4_audit import PLAN_DETAILS, REVIEWER, get, identity, post

    marker = world.directory / "audit-complete"
    marker.unlink(missing_ok=True)
    draft = dict(world.scope, **PLAN_DETAILS, title=title, kind="annual", objective="合成稽核", reviewer_id=identity(client, REVIEWER))
    created = post(client, "/plans", draft)
    assert created.status_code == 201
    assert all(created.json()[key] == value for key, value in PLAN_DETAILS.items())
    path = "/plans/" + created.json()["id"]
    approval = post(client, path + "/approval", {"note": "合成核定"}, REVIEWER, version=1)
    assert approval.status_code == 200
    approved = get(client, path).json()
    short = get(client, path + "/source-events").json()["items"]
    assert [r["outcome"] for r in short] == ["success", "failed"]

    def sample(row, version):
        return post(client, path + "/samples", dict(source_event_id=row["id"], selection_reason="合成選樣",
                                                   collection_minutes=10), version=version)

    blocked = sample(short[0], 2)
    assert blocked.status_code == 409 and blocked.json()["code"] == "AUDIT_POPULATION_INSUFFICIENT"
    assert get(client, path).json() == approved
    marker.touch()
    full = get(client, path + "/source-events").json()["items"]
    assert full[:2] == short and [r["outcome"] for r in full] == ["success", "failed", "denied"]
    for i, row in enumerate(full):
        response = sample(row, 2 + i)
        assert response.status_code == 201
        assert ("seal_audit_evidence_pack" in response.json()["allowed_actions"]) == (i == 2)
    sealed = post(client, path + "/evidence-pack", {"note": "合成鎖樣"}, version=5)
    assert sealed.status_code == 200
    plan = get(client, path).json()
    assert plan == sealed.json() and plan["state"] == "evidence_ready"
    assert not {"population", "sample_lock"}.intersection(plan)
    snapshots = [get(client, path + f"/samples/{s['id']}/evidence").json() for s in plan["samples"]]
    assert [s["id"] for s in snapshots] == [r["id"] for r in full]
    return plan, snapshots


def format_check(width, plan, snapshots):
    """Illustrative UI observations over real HTTP/store data. Never launch a browser here."""
    ids = [s["id"] for s in snapshots]

    def step(action, status, actor="internal-auditor", **fields):
        return dict(action=action, actor=actor, status=status, **fields)

    steps = [
        step("create", 201, version=1, expected_version=0),
        step("approve", 200, "audit-reviewer", version=2, expected_version=1),
        step("initial", 200, ids=ids[:2]),
        step("reject", 409, expected_version=2, code="AUDIT_POPULATION_INSUFFICIENT",
             message=receipt.GAP, source_id=ids[0]),
        step("unchanged", 200, version=2),
        step("supplement", 200, ids=ids),
    ]
    for i, sample in enumerate(plan["samples"]):
        steps.append(step("sample", 201, expected_version=i + 2, version=i + 3, source_id=ids[i],
                          sample_id=sample["id"], source_sha256=sample["source_sha256"]))
    steps += [step("lock", 200, expected_version=5, version=6),
              step("reload", 200, version=6, pack_sha256=plan["evidence_pack"]["sha256"])]
    for sample, original in zip(plan["samples"], snapshots, strict=True):
        steps.append(step("original", 200, sample_id=sample["id"], snapshot=original, readonly=True))
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="133.0.1.2", result="PASS", plan_id=plan["id"], steps=steps,
                screenshots=dict.fromkeys(("gap", "locked"), receipt.digest(png(width))))


def test_same_fixture_gap_recovery_and_stored_lock(observations):
    _, _, trace, world = observations
    for check in trace["checks"]:
        state = world["plans"][check["plan_id"]]
        assert state["sample_lock"]["lock_version"] == state["version"] == 6
        assert state["population"]["source_version"] == "synthetic-controls-v2"
        for sample, step in zip(state["samples"], check["steps"][-3:], strict=True):
            assert step["snapshot"] == dict(sample["snapshot"], source_sha256=sample["source_sha256"],
                                            captured_at=sample["captured_at"])


def artifacts(folder, trace, world):
    write_json(folder / "audit.json", trace)
    write_json(folder / "audit-world.json", world)
    for check in trace["checks"]:
        for state in check["screenshots"]:
            (folder / f"audit-{state}-{check['width']}.png").write_bytes(png(check["width"]))


def commands():
    return dict.fromkeys((*receipt.SETUP, "audit"), 0)


@pytest.mark.parametrize("fault", [
    "wrong_sha", "mixed_run", "wrong_fixture", "selection", "mixed_case", "width", "brand", "role",
    "empty", "skip", "missing_step", "wrong_code", "missing_message", "wrong_version", "editable",
    "missing_snapshot", "empty_samples", "wrong_sample", "source_hash", "source_version", "proof", "time",
    "lock", "pack", "wrong_plan", "duplicate_plan", "exit", "no_world", "no_image", "wrong_image",
])
def test_refuse_invalid_audit_evidence(tmp_path, observations, fault):
    context, rows, original, stored = observations
    trace, world = deepcopy(original), deepcopy(stored)
    check = trace["checks"][1]
    steps = check["steps"]
    plan = world["plans"][check["plan_id"]]
    codes = commands()
    selected = ["S20.1"]
    if fault == "wrong_sha":
        context = dict(context, product_sha="f" * 40)
        trace["binding"] = world["binding"] = context
    elif fault == "mixed_run":
        world["binding"]["run_id"] = "other"
    elif fault == "wrong_fixture":
        trace["binding"]["fixture_sha256"] = "0" * 64
    elif fault == "selection":
        trace["binding"]["selected"] = ["S00.1"]
    elif fault == "mixed_case":
        selected.append("S00.1")
    elif fault == "width":
        trace["checks"].pop()
    elif fault == "brand":
        check["brand"] = "Chromium"
    elif fault == "role":
        steps[1]["actor"] = "internal-auditor"
    elif fault == "empty":
        trace["checks"] = []
    elif fault == "skip":
        check["skipped"] = 1
    elif fault == "missing_step":
        steps.pop(4)
    elif fault == "wrong_code":
        steps[3]["code"] = "AUDIT_EVIDENCE_UNAVAILABLE"
    elif fault == "missing_message":
        steps[3]["message"] = ""
    elif fault == "wrong_version":
        steps[6]["version"] = 4
    elif fault == "editable":
        steps[-1]["readonly"] = False
    elif fault == "missing_snapshot":
        steps[-1]["snapshot"] = {}
    elif fault == "empty_samples":
        plan["samples"] = []
    elif fault == "wrong_sample":
        steps[7]["sample_id"] = steps[6]["sample_id"]
    elif fault == "source_hash":
        plan["samples"][0]["source_sha256"] = "0" * 64
    elif fault == "source_version":
        plan["population"]["source_version"] = "synthetic-controls-v1"
    elif fault == "proof":
        world["proofs"].pop()
    elif fault == "time":
        world["proofs"][0]["as_of"] = plan["approval"]["at"]
    elif fault == "lock":
        plan["sample_lock"]["source_ids"].reverse()
    elif fault == "pack":
        plan["evidence_pack"]["sample_ids"].pop()
    elif fault == "wrong_plan":
        plan["title"] = "other"
    elif fault == "duplicate_plan":
        check["plan_id"] = trace["checks"][0]["plan_id"]
    elif fault == "exit":
        codes["audit"] = 1
    elif fault == "wrong_image":
        check["screenshots"]["gap"] = "0" * 64
    artifacts(tmp_path, trace, world)
    if fault == "no_image":
        (tmp_path / "audit-locked-1440.png").unlink()
    if fault == "no_world":
        (tmp_path / "audit-world.json").write_bytes(b"")
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, selected, codes)


@pytest.mark.parametrize("outcome", ["partial", "fail", "missing"])
def test_audit_cli_dispatch_and_recheck(tmp_path, monkeypatch, observations, outcome):
    # Keep run.capture, registry dispatch and real receipt CLI. Isolate browser, build and listener.
    context, rows, original, world = observations
    trace = deepcopy(original)
    folder = tmp_path / "output"
    head = context["tool_sha"]
    options = [str(folder), "--case", "S20.1", "--run-id", "offline", "--product-sha", head, "--tool-sha", head]

    @contextmanager
    def fixture(repo, env, codes):
        assert receipt.decode((repo / "audit-binding.json").read_bytes()) == context
        yield "offline"
        write_json(repo / "audit-world.json", world)
        codes["fixture"] = 0

    original_run = subprocess.run

    def dispatch(args, **kwargs):
        if args[0] != "node":
            return original_run(args, **kwargs)
        assert args[1:] == [receipt.HERE / "audit.mjs", "offline", folder]
        assert json.loads(kwargs["input"]) == dict(binding=context, entry=trace["entry"], widths=receipt.WIDTHS)
        if outcome == "fail":
            trace["result"] = "FAIL"
            check = trace["checks"][1]
            check.update(result="FAIL", failure="timeout", stage="lock", steps=check["steps"][:9])
            check["screenshots"] = {"failure": receipt.digest(png(1440))}
        if outcome == "missing":
            trace["checks"][1]["steps"].pop()
        artifacts(folder, trace, world)
        return subprocess.CompletedProcess(args, int(outcome == "fail"))

    monkeypatch.setattr(run, "fixture", fixture)
    monkeypatch.setattr(run, "prepare", lambda repo, ctx, log, env: log.update(dict.fromkeys(receipt.SETUP[:-1], 0)))
    monkeypatch.setattr(sys, "argv", ["run.py", *options])
    monkeypatch.setattr(subprocess, "run", dispatch)
    expected = {"partial": 0, "fail": 1, "missing": 2}[outcome]
    assert run.main() == expected
    raw = receipt.artifact(folder, "receipt.json")
    report = receipt.decode(raw)
    assert report["acceptance"] == "NOT_RUN" and report["coverage"] == "PARTIAL"
    row = next(r for r in report["cases"] if r["case_id"] == "S20.1")
    assert row["result"] == ["PASS", "FAIL", "BLOCKED"][expected] and row["skipped"] == 0
    assert row["executed"] == int(expected < 2) and report["totals"]["NOT_RUN"] == 354
    assert row["scope"] == "audit_population_lock"
    if outcome == "fail":
        assert "1440 lock timeout" in row["reason"] and "audit-failure-1440.png" in row["evidence"]
    verify = [sys.executable, receipt.HERE / "receipt.py", *options, "--receipt-sha256", receipt.digest(raw)]
    assert original_run(verify).returncode == expected
    if outcome == "partial":
        assert len(row["evidence"]) == 8 and original_run([*verify, "--require-full"]).returncode == 2
        row.update(skipped=1, executed=0)
        with pytest.raises(ValueError, match="receipt differs"):
            validate(folder, context, rows, ["S20.1"], report)


def test_workbench_and_audit_share_one_partial_selection(tmp_path, observations):
    context, rows, original, world = observations
    selected = ["S00.1", "S20.1"]
    binding = dict(context, selected=selected)
    _, _, codes = workbench(tmp_path)
    for path in tmp_path.glob("*.json"):
        write_json(path, dict(receipt.decode(path.read_bytes()), binding=binding))
    codes["audit"] = 0
    artifacts(tmp_path, dict(original, binding=binding), dict(world, binding=binding))
    report = receipt.report(tmp_path, binding, rows, selected, codes)
    assert report["totals"] == {"PASS": 2, "FAIL": 0, "BLOCKED": 0, "NOT_RUN": 353}
    assert report["coverage"] == "PARTIAL" and report["acceptance"] == "NOT_RUN"
    sha = write_json(tmp_path / "receipt.json", report)
    verify = [sys.executable, receipt.HERE / "receipt.py", tmp_path, "--receipt-sha256", sha,
              "--product-sha", binding["product_sha"], "--tool-sha", binding["tool_sha"],
              "--run-id", binding["run_id"], "--case", "S00.1", "--case", "S20.1"]
    assert subprocess.run(verify).returncode == 0
    assert subprocess.run([*verify, "--require-full"]).returncode == 2
    write_json(tmp_path / "audit.json", original)
    with pytest.raises(ValueError, match="mixed browser run"):
        receipt.report(tmp_path, binding, rows, selected, codes)
