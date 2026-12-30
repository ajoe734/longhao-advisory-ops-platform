"""Real M03 HTTP exchanges with socket binding forbidden. UI examples give no browser credit."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
import json
import os
import socket
import subprocess
import sys
from unittest.mock import patch

import pytest

import receipt
import run
from test_receipt import png, validate, write_json


SCREEN = "S03.1"
ENTRY = "/admin/?as=suitability-reviewer#/suitability/assessments/:id"
IMAGES = ("result", "reasons", "reload", "denied")


def exercise(client, world, width):
    from qa.test_ux_v4_matching import REVIEWER, auth, command, staff_path

    def counters():
        admin = auth("platform-admin")
        status = client.get("/internal/platform/world", headers=admin).json()
        return dict(outbox=len(client.get("/internal/platform/outbox", headers=admin).json()["items"]),
                    relayed_events=status["relayed_events"], pending_retries=len(status["pending_retries"]),
                    assets=len(status["assets"]))

    subject = world.assessment
    staff = staff_path(world.customer)
    assessment = "/api/v1/suitability-assessments/" + subject["id"]
    steps = []

    def record(response, actor=REVIEWER):
        body = response.json()
        request = response.request
        assert request.headers["authorization"] == auth(actor)["Authorization"]
        step = dict(actor=actor, method=request.method, path=request.url.path, status=response.status_code)
        steps.append(step)
        if actor == "sales":
            assert response.status_code == 403
            assert subject["id"] not in response.text and subject["customer_id"] not in response.text
            assert "model-a" not in response.text and "candidates" not in body and "profile_version" not in body
            step.update(code=body["code"])
            if request.url.path == assessment:
                step.update(message="此評估不存在或不在你的授權範圍。", matching_requests=0, cleared=True)
            return
        assert response.status_code == 200
        step.update(etag=response.headers["ETag"])
        if request.url.path == assessment:
            step.update(assessment={k: body[k] for k in receipt.ASSESSMENT_FIELDS},
                        entry=ENTRY.replace(":id", body["id"]), lookup=body["customer_id"])
        else:
            step.update(view=body)
        if request.method == "POST":
            step.update(request=json.loads(request.content), if_match=request.headers["If-Match"],
                        correlation=response.headers["X-Correlation-Id"],
                        key_sha256=receipt.digest(request.headers["Idempotency-Key"].encode()),
                        replayed=response.headers["Idempotency-Replayed"])
        return response

    def lookup():
        record(client.get(assessment, headers=auth(REVIEWER)))
        return record(client.get(staff, headers=auth(REVIEWER)))

    def display(view):
        # Illustrative DOM fields only. Hosted Chrome must read these from the actual App.
        disabled = dict(disabled=True, reason="尚無新資料、新規則或核定重評事件，暫不需重新評估。")
        steps.append(dict(profile=f"Profile 版本 {view['profile_version']} · 評估 {view['evaluation_version']}",
                          fields={"客戶 ID": subject["customer_id"], "目前匹配資料版本": str(view["version"]),
                                  "Profile 版本": view["profile_version"], "適合度評估引用": view["assessment_ref"],
                                  "評估版本": str(view["evaluation_version"]), "規則版本": view["rule_version"]},
                          reevaluation=disabled, drawer_reevaluation=disabled.copy(),
                          subscribable=[row["name"] for row in view["candidates"]
                                        if row["state"] == "eligible" and row.get("sale_status") == "available"],
                          visible=[[row["name"], model[4]] for row, model in zip(view["candidates"], receipt.MODELS, strict=True)],
                          reasons=[[model[0], f"{model[4]} · {model[5]}"] for model in receipt.MODELS]))

    started = datetime.now(UTC).isoformat()
    before = counters()
    initial = lookup()
    assert initial.json()["stale"] is (width == 1280)
    view = initial.json()
    writes = int(view["stale"])
    if writes:
        view = record(command(client, staff + "/evaluations", REVIEWER, initial, {"action": "evaluate"},
                              key=f"portfolio-matching:offline-{width}")).json()
    assert not view["stale"]
    assert view["assessment_ref"] == subject["id"] and view["evaluation_version"] == 2
    assert [c["portfolio_ref"] for c in view["candidates"] if c["state"] == "eligible"] == ["model-a", "model-b"]
    display(view)
    committed = counters()
    newly_relayed = world.relay()[before["relayed_events"] - world.relay_start:]
    assert committed == dict(before, relayed_events=before["relayed_events"] + len(newly_relayed))
    assert [event["correlation"] for event in newly_relayed if event["aggregate"] == "portfolio_matching"] == (
        [steps[2]["correlation"]] if writes else [])
    if not writes:
        assert committed == before
    after_command = world.snapshot()
    reloaded = lookup().json()
    assert view == reloaded
    display(reloaded)
    for path in (assessment, staff):
        record(client.get(path, headers=auth("sales")), "sales")
    assert after_command == world.snapshot()
    after = counters()
    assert committed == after
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", steps=steps, before=before, committed=committed, after=after,
                started=started, finished=datetime.now(UTC).isoformat(), result="PASS", write_requests=writes,
                external_requests=0, screenshots={state: receipt.digest(png(width, i)) for i, state in enumerate(IMAGES)})


@pytest.fixture(scope="module")
def matching_observations(tmp_path_factory):
    from fastapi.testclient import TestClient

    directory = tmp_path_factory.mktemp("matching")
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        world = run.MatchingWorld()
        world.prepare(directory)
        assert receipt.decode((directory / "matching-subject.json").read_bytes()) == world.assessment
        with TestClient(world.app) as client:
            checks = [exercise(client, world, width) for width in receipt.WIDTHS]
        originals = world.evidence(context)
        assert "authorization" not in json.dumps(originals).lower() and "offline-1280" not in json.dumps(originals)
    trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                 headed=False, checks=checks, result="PASS")
    return context, rows, trace, originals


def artifacts(folder, trace, world):
    write_json(folder / "matching.json", trace)
    write_json(folder / "matching-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(check["screenshots"]):
            (folder / f"matching-{state}-{check['width']}.png").write_bytes(png(check["width"], i))


def test_commands_and_deliberate_reason_failure(matching_observations):
    _, _, trace, world = matching_observations
    assert world["before"]["runs"] == 1 and world["counts"]["runs"] == 2
    assert [item["write_requests"] for item in trace["checks"]] == [1, 0, 0]
    assert world["counts"]["receipts"] == 1 and world["counts"]["audits"] == world["counts"]["outbox"] == 2
    assert all("sale_status" not in c for c in world["commands"][0]["view"]["candidates"])
    module = (receipt.HERE / "matching.mjs").as_uri()
    script = f'''import {{ assertMatching }} from "{module}";
        import {{ readFileSync }} from "node:fs";
        assertMatching(...JSON.parse(readFileSync(0, "utf8")));'''
    view = deepcopy(trace["checks"][0]["steps"][2]["view"])
    for incorrect in (False, True):
        if incorrect:
            view["candidates"][0]["reason"] = "market_restricted"
        result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True,
                                input=json.dumps([view, world["assessment"]]).encode())
        assert result.returncode == int(incorrect)
        if incorrect:
            assert b"ERR_ASSERTION" in result.stderr and b"candidate states and reasons" in result.stderr


@pytest.mark.parametrize("fault", [
    "product", "tool", "short", "world_run", "world_selection", "world_subject", "entry", "empty_lookup", "other_lookup", "width", "step",
    "actor", "assessment", "profile", "evaluation", "rule", "candidate", "reason", "mixed_view", "if_match",
    "key", "correlation", "replayed", "action", "reload", "drawer", "leak", "denial", "writes", "external",
    "before", "committed", "after", "duplicate_event", "missing_audit", "extra_run", "missing_command",
    "before_reassessment", "overlapping_widths", "missing_offset",
    "second_write", "enabled", "hidden_reason", "sale", "receipt_sale",
    "missing_filter", "paused_in_filter", "missing_drawer_gate", "drawer_enabled", "late_duplicate_relay",
    "missing_trace", "missing_original", "missing_image", "image_digest", "reused_image", "skip", "false_pass",
])
def test_reject_incomplete_or_mixed_matching(tmp_path, matching_observations, fault):
    binding, rows, original, stored = matching_observations
    context, trace, world = deepcopy(binding), deepcopy(original), deepcopy(stored)
    check = trace["checks"][1]
    steps = check["steps"]
    post = trace["checks"][0]["steps"][2]
    codes = dict.fromkeys((*receipt.SETUP, "matching"), 0)
    if fault == "product":
        context["product_sha"] = "0" * 40
    elif fault == "tool":
        trace["binding"]["tool_sha"] = "0" * 40
    elif fault == "short":
        context["product_sha"] = context["tool_sha"] = "1234567"
    elif fault == "world_run":
        world["binding"]["run_id"] = "other"
    elif fault == "world_selection":
        world["binding"]["selected"] = ["S00.1"]
    elif fault == "world_subject":
        world["assessment"]["customer_id"] = world["assessment"]["id"]
    elif fault == "entry":
        steps[0]["entry"] = "/admin/#/work"
    elif fault == "empty_lookup":
        steps[0]["lookup"] = ""
    elif fault == "other_lookup":
        steps[3]["lookup"] = world["assessment"]["id"]
    elif fault == "width":
        trace["checks"].pop()
    elif fault == "step":
        steps.pop()
    elif fault == "before_reassessment":
        check["started"] = check["finished"] = post["view"]["history"][-1]["evaluated_at"]
    elif fault == "overlapping_widths":
        trace["checks"][2]["started"] = check["started"]
    elif fault == "missing_offset":
        for field in ("started", "finished"):
            check[field] = datetime.fromisoformat(check[field]).replace(tzinfo=None).isoformat()
    elif fault == "second_write":
        steps.insert(2, deepcopy(post))
        check["write_requests"] = 1
    elif fault == "enabled":
        steps[2]["reevaluation"]["disabled"] = False
    elif fault == "hidden_reason":
        del steps[2]["reevaluation"]["reason"]
    elif fault == "sale":
        steps[1]["view"]["candidates"][0]["sale_status"] = "unknown"
    elif fault == "receipt_sale":
        world["commands"][0]["view"]["candidates"][0]["sale_status"] = "available"
    elif fault == "missing_filter":
        del steps[5]["subscribable"]
    elif fault == "paused_in_filter":
        steps[2]["subscribable"].append("已暫停模型")
    elif fault == "missing_drawer_gate":
        del steps[5]["drawer_reevaluation"]
    elif fault == "drawer_enabled":
        steps[2]["drawer_reevaluation"]["disabled"] = False
    elif fault == "late_duplicate_relay":
        world["relay"].append(next(row for row in world["relay"] if row["aggregate"] == "portfolio_matching"))
    elif fault == "actor":
        post["actor"] = "sales"
    elif fault == "assessment":
        steps[0]["assessment"]["version"] += 1
    elif fault == "profile":
        post["view"]["profile_version"] = "old"
    elif fault == "evaluation":
        post["view"]["evaluation_version"] = 1
    elif fault == "rule":
        world["commands"][0]["view"]["rule_version"] = "old"
    elif fault == "candidate":
        post["view"]["candidates"].reverse()
    elif fault == "reason":
        post["view"]["candidates"][0]["reason"] = "market_restricted"
    elif fault == "mixed_view":
        for row in world["commands"]:
            row["view"]["candidates"][1]["reason"] = "market_restricted"
        for item in trace["checks"]:
            for step in item["steps"]:
                if step.get("view", {}).get("candidates"):
                    step["view"]["candidates"][1]["reason"] = "market_restricted"
    elif fault == "if_match":
        post["if_match"] = '"3"'
    elif fault == "key":
        post["key_sha256"] = "0" * 64
    elif fault == "correlation":
        post["correlation"] = world["assessment"]["id"]
    elif fault == "replayed":
        post["replayed"] = "true"
    elif fault == "action":
        post["request"]["action"] = "request_clarification"
    elif fault == "reload":
        steps[4]["view"]["stale"] = True
    elif fault == "drawer":
        steps[5]["reasons"].pop()
    elif fault == "leak":
        steps[6]["matching_requests"] = 1
    elif fault == "denial":
        steps[7]["status"] = 200
    elif fault in ("writes", "external"):
        check["write_requests" if fault == "writes" else "external_requests"] += 1
    elif fault in ("before", "committed", "after"):
        check[fault]["relayed_events"] += 1
    elif fault == "duplicate_event":
        world["events"].append(world["events"][0])
    elif fault == "missing_audit":
        world["audits"].pop()
    elif fault == "extra_run":
        world["counts"]["runs"] += 1
    elif fault == "missing_command":
        del codes["matching"]
    elif fault == "image_digest":
        check["screenshots"]["result"] = "0" * 64
    elif fault == "reused_image":
        check["screenshots"]["reload"] = check["screenshots"]["result"]
    elif fault == "skip":
        check["result"] = "SKIP"
    elif fault == "false_pass":
        codes["matching"] = 1
    artifacts(tmp_path, trace, world)
    if fault == "reused_image":
        (tmp_path / "matching-reload-1440.png").write_bytes(png(1440))
    if fault in ("missing_trace", "missing_original", "missing_image"):
        (tmp_path / {"missing_trace": "matching.json", "missing_original": "matching-world.json",
                     "missing_image": "matching-reasons-1600.png"}[fault]).unlink()
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], codes)


@pytest.mark.parametrize("outcome", ["partial", "failure", "missing"])
def test_matching_dispatch_and_cli(tmp_path, monkeypatch, matching_observations, outcome):
    """Keep real CLI selection, runner and verifier. Stand in only for build, listener and browser."""
    context, rows, original, world = matching_observations
    head = context["tool_sha"]
    folder = tmp_path / "output"
    args = [str(folder), "--product-sha", head, "--tool-sha", head, "--run-id", "offline", "--case", SCREEN]
    invoke = subprocess.run

    @contextmanager
    def fixture(repo, env, commands):
        assert receipt.decode((repo / "matching-binding.json").read_bytes()) == context
        assert not (repo / "audit-binding.json").exists()
        yield "offline"
        if outcome != "missing":
            write_json(repo / "matching-world.json", world)
        commands["fixture"] = 0

    def dispatch(command, **kwargs):
        if command[0] != "node":
            return invoke(command, **kwargs)
        assert command == ["node", receipt.HERE / "matching.mjs", "offline", folder]
        assert receipt.decode(kwargs["input"]) == dict(binding=context, entry=ENTRY, widths=receipt.WIDTHS)
        trace = deepcopy(original)
        if outcome == "failure":
            trace["result"] = "FAIL"
            trace["checks"][1].update(result="FAIL", stage="compare", failure="interaction",
                                      screenshots={"failure": receipt.digest(png(1440))})
        artifacts(folder, trace, world)
        (folder / "matching-world.json").unlink()  # only the fixture can supply it
        return subprocess.CompletedProcess(command, int(outcome == "failure"))

    monkeypatch.setattr(run, "prepare", lambda repo, ctx, log, env: log.update(dict.fromkeys(receipt.SETUP[:-1], 0)))
    monkeypatch.setattr(run, "fixture", fixture)
    monkeypatch.setattr(subprocess, "run", dispatch)
    monkeypatch.setattr(sys, "argv", ["run.py", *args])
    code = {"partial": 0, "failure": 1, "missing": 2}[outcome]
    assert run.main() == code
    raw = receipt.artifact(folder, "receipt.json")
    report = receipt.decode(raw)
    row, = [case for case in report["cases"] if case["case_id"] == SCREEN]
    assert row["result"] == ("PASS", "FAIL", "BLOCKED")[code]
    assert row["executed"] == int(code < 2) and row["skipped"] == 0
    assert report["coverage"] == "PARTIAL" and report["acceptance"] == "NOT_RUN"
    assert report["totals"]["NOT_RUN"] == 354
    assert row["test_id"] == "matching.mjs::matching" and row["entry"] == ENTRY
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert invoke(verify).returncode == code
    if code == 1:
        assert row["reason"] == "1440 compare interaction" and "matching-failure-1440.png" in row["evidence"]
    if code == 0:
        assert len(row["evidence"]) == 2 + len(IMAGES) * len(receipt.WIDTHS)
        assert invoke([*verify, "--require-full"]).returncode == 2
        for change in (dict(executed=0), dict(skipped=1), dict(evidence={})):
            with pytest.raises(ValueError, match="receipt differs"):
                validate(folder, context, rows, [SCREEN], dict(report, cases=[
                    dict(case, **change) if case is row else case for case in report["cases"]
                ]))
        (folder / "receipt.json").write_bytes(raw)
        (folder / "matching-world.json").unlink()
        assert invoke(verify).returncode == 2


@pytest.mark.parametrize("kind", ["delivery", "matching", "other", "no_proof", "same_command"])
def test_shared_tick_requires_proof_of_independent_delivery(tmp_path, matching_observations, kind):
    from uuid import uuid4

    context, rows, original, stored = matching_observations
    trace, world = deepcopy(original), deepcopy(stored)
    check = trace["checks"][0]
    check["committed"]["relayed_events"] += 1
    check["after"]["relayed_events"] += 1
    for later in trace["checks"][1:]:
        for phase in ("before", "committed", "after"):
            later[phase]["relayed_events"] += 1
    additional = dict(type="delivery.status_changed", aggregate="delivery", correlation=str(uuid4()))
    if kind == "matching":
        additional = next(event for event in world["relay"] if event["aggregate"] == "portfolio_matching")
    if kind == "other":
        additional["type"] = "unexpected"
    if kind == "same_command":
        additional["correlation"] = check["steps"][2]["correlation"]
    if kind != "no_proof":
        world["relay"].append(additional)
    artifacts(tmp_path, trace, world)
    codes = dict.fromkeys((*receipt.SETUP, "matching"), 0)
    if kind == "delivery":
        assert receipt.report(tmp_path, context, rows, [SCREEN], codes)["result"] == "PARTIAL"
    else:
        with pytest.raises(ValueError, match="unexpected matching"):
            receipt.report(tmp_path, context, rows, [SCREEN], codes)
