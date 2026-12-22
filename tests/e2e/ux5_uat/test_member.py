"""S09.1 socket-free HTTP regression and receipt format tests. No browser credit."""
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


SCREEN = "S09.1"
ENTRY = "/admin/?as=member-b#/entitlements"
BASE = "/api/v1/member-portfolio-workspaces"
IMAGES = ("list", "initial", "reload", "denied")


def exercise(client, actors, world, width):
    def get(actor, path):
        return client.get(path, headers={"Authorization": actors[actor]["authorization"]})

    def counts():
        status = get("platform-admin", "/internal/platform/world").json()
        assert status["tenant_id"] == receipt.TENANT
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    relayed_events=status["relayed_events"], pending_retries=len(status["pending_retries"]),
                    assets=len(status["assets"]))

    steps = []

    def read(actor, path, status=200):
        response = get(actor, path)
        assert response.status_code == status
        step = dict(actor=actor, actor_id=actors[actor]["actor_id"], method=response.request.method,
                    path=response.request.url.path, status=response.status_code)
        body = response.json()
        if status == 200:
            step.update(etag=response.headers.get("etag"), body=body)
        else:
            assert "etag" not in response.headers and body["code"] == "MEMBER_WORKSPACE_NOT_FOUND"
            assert not any(value in response.text for value in (cid, world.contract["customer_id"],
                           world.source_id, world.entitlement["id"], receipt.MEMBER, view["member_portfolio_ref"]))
            step.update(code=body["code"], empty="目前沒有可檢視的親帶契約。", cleared=True, detail_requests=0)
        steps.append(step)
        return body

    before = counts()
    started = datetime.now(UTC).isoformat()
    cid = world.contract["id"]
    route = BASE + "/" + cid
    for phase in ("initial", "reload"):
        item, = read("member-b", BASE)["items"]
        grant, = read("member-b", BASE + "/withdrawable-authorizations")["items"]
        assert item["contract_id"] == grant["contract_id"] == cid
        assert item["customer_id"] == world.contract["customer_id"]
        assert item["version"] == grant["version"] == 3 and item["status"] == "active"
        assert grant["scopes"] == ["member_portfolio_analysis"] and grant["authorization_version"] == 1
        # These display observations and the PNGs are only inputs to the offline format tests.
        steps.append(dict(phase=phase, entry=ENTRY, contract=cid, status="專屬投組可使用",
                          grant=f"契約 {cid} · 授權第 1 版 · 專屬投組分析"))
        view = read("member-b", route)
        assert steps[-1]["etag"] == '"3"' and view["version"] == world.before["version"] + 1
        auth, source = view["authorization"], view["portfolio"]
        assert auth["member_id"] == actors["member-b"]["actor_id"]
        assert source["authorization_id"] == auth["analysis_grant_id"]
        assert source["source_snapshot_id"] == world.source_id
        assert view["entitlement_id"] == world.entitlement["id"]
        fields = {"授權用途": "專屬投組分析", "政策版次": view["policy_version"], "授權版本": str(auth["version"]),
                  "授權 Profile 版本": str(auth["profile_version"]), "最近變更": auth["recorded_at"],
                  "Member Portfolio reference": view["member_portfolio_ref"], "Pantheon Agent reference": source["agent_ref"],
                  "會員持倉來源": "會員授權來源・" + source["source_ref"], "投資條件引用": source["investment_condition_ref"],
                  "資料時點": source["source_as_of"], "來源收件時間": source["source_received_at"],
                  "關聯時間": source["bound_at"], "來源效期": source["source_valid_until"]}
        steps.append(dict(phase=phase, heading=f"契約 {cid}", status="專屬投組可使用・工作區版本 3",
                          valid_until=view["entitlement_valid_until"], fields=fields, reporting=False))
        assert view == steps[3]["body"] and counts() == before and world.snapshot() == world.before
    assert read("member-a", BASE)["items"] == []
    assert read("member-a", BASE + "/withdrawable-authorizations")["items"] == []
    read("member-a", route, 404)
    after = counts()
    assert before == after and world.snapshot() == world.before
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", steps=steps, before=before, after=after,
                started=started, finished=datetime.now(UTC).isoformat(), result="PASS", write_requests=0,
                external_requests=0, screenshots={state: receipt.digest(png(width, i)) for i, state in enumerate(IMAGES)})


@pytest.fixture(scope="module")
def member_observations(tmp_path_factory):
    from fastapi.testclient import TestClient

    directory = tmp_path_factory.mktemp("member")
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    write_json(directory / "member-binding.json", context)
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app, worlds = run.build_worlds(directory)
        assert worlds.keys() == {"member"}
        world = worlds["member"]
        with TestClient(app) as client:
            roster = client.get("/internal/platform/dev-identities").json()
            assert roster["tenant_id"] == receipt.TENANT
            actors = {a["key"]: a for a in roster["items"]}
            for actor in ("member-b", "member-a"):
                assert actors[actor]["actor_type"] == "customer" and "member" in actors[actor]["roles"]
            store = app.state.runtime.store
            prior = deepcopy(store._receipts), store.audits(), store.outbox()
            checks = [exercise(client, actors, world, width) for width in receipt.WIDTHS]
            assert prior == (store._receipts, store.audits(), store.outbox())
        originals = world.evidence(context)
        trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                     headed=False, checks=checks, result="PASS")
        assert all(a["authorization"] not in json.dumps([originals, trace]) for a in actors.values())
    return context, rows, trace, originals


def artifacts(folder, trace, world=None):
    write_json(folder / "member.json", trace)
    if world is not None:
        write_json(folder / "member-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(check["screenshots"]):
            (folder / f"member-{state}-{check['width']}.png").write_bytes(png(check["width"], i))


def test_member_reads_and_browser_assertion(tmp_path, member_observations):
    context, rows, trace, world = member_observations
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], dict.fromkeys((*receipt.SETUP, "member"), 0))
    assert validate(tmp_path, context, rows, [SCREEN], report)["result"] == "PARTIAL"
    module = (receipt.HERE / "member.mjs").as_uri()
    script = f'''import {{ assertMember }} from "{module}";
        import {{ readFileSync }} from "node:fs";
        assertMember(...JSON.parse(readFileSync(0, "utf8")));'''
    steps = deepcopy(trace["checks"][0]["steps"])
    for wrong in (False, True):
        if wrong:
            steps[3]["body"]["version"] = 2
        proc = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True,
                              input=json.dumps([receipt.MEMBER, steps[0], steps[1], steps[3]]).encode())
        assert proc.returncode == int(wrong), proc.stderr
        if wrong:
            assert b"workspace version" in proc.stderr


@pytest.mark.parametrize("index", range(13))
def test_missing_member_assertion(tmp_path, member_observations, index):
    context, rows, trace, world = member_observations
    trace = deepcopy(trace)
    trace["checks"][1]["steps"].pop(index)
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError, match="invalid member assertions at 1440"):
        receipt.report(tmp_path, context, rows, [SCREEN], dict.fromkeys((*receipt.SETUP, "member"), 0))


@pytest.mark.parametrize("fault", [
    "wrong_product", "wrong_tool", "short", "trace_sha", "original_sha", "original_selection",
    "different_run", "trace", "original", "image", "digest", "reuse", "entry", "width", "skip",
    "command", "actor", "etag", "contract", "entitlement", "profile", "purpose", "source",
    "version", "fields", "reporting", "other_list", "other_code", "stale_data", "detail_request",
    "post", "external", "outbox", "aggregate", "missing_event", "missing_audit", "receipt", "after",
])
def test_reject_member_evidence_before_credit(tmp_path, member_observations, fault):
    # Mutate the raw observations before producing any digest, not just the final JSON.
    context, rows, trace, world = (deepcopy(x) for x in member_observations)
    commands = dict.fromkeys((*receipt.SETUP, "member"), 0)
    check = trace["checks"][1]
    steps = check["steps"]
    if fault == "wrong_product":
        context["product_sha"] = "0" * 40
    elif fault == "wrong_tool":
        context["tool_sha"] = "0" * 40
    elif fault == "short":
        context["product_sha"] = context["tool_sha"] = "a" * 7
    elif fault == "trace_sha":
        trace["binding"]["product_sha"] = "0" * 40
    elif fault == "original_sha":
        world["binding"]["tool_sha"] = "0" * 40
    elif fault == "original_selection":
        world["binding"]["selected"] = ["S03.1", SCREEN]
    elif fault == "different_run":
        world["binding"]["run_id"] = "unrelated"
    elif fault == "digest":
        check["screenshots"]["initial"] = "0" * 64
    elif fault == "reuse":
        check["screenshots"]["reload"] = check["screenshots"]["initial"]
    elif fault == "entry":
        trace["entry"] = "/admin/?as=member-b#/work"
    elif fault == "width":
        trace["checks"].pop()
    elif fault == "skip":
        check["result"] = "SKIP"
    elif fault == "command":
        del commands["member"]
    elif fault == "actor":
        steps[0]["actor_id"] = receipt.OTHER_MEMBER
    elif fault == "etag":
        steps[8]["etag"] = '"2"'
    elif fault == "contract":
        world["contract"]["state"] = "accepted"
    elif fault == "entitlement":
        world["entitlement"]["id"] = world["contract"]["id"]
    elif fault == "profile":
        steps[3]["body"]["authorization"]["profile_version"] += 1
    elif fault == "purpose":
        steps[6]["body"]["items"][0]["scopes"].append("member_execution_reporting")
    elif fault == "source":
        world["source_id"] = world["contract"]["id"]
    elif fault == "version":
        steps[8]["body"]["version"] = 2
    elif fault == "fields":
        del steps[4]["fields"]["授權用途"]
    elif fault == "reporting":
        steps[9]["reporting"] = True
    elif fault == "other_list":
        steps[11]["body"] = steps[1]["body"]
    elif fault == "other_code":
        steps[12]["code"] = "NOT_FOUND"
    elif fault == "stale_data":
        steps[12]["cleared"] = False
    elif fault == "detail_request":
        steps[12]["detail_requests"] = 1
    elif fault == "post":
        check["write_requests"] = 1
    elif fault == "external":
        check["external_requests"] = 1
    elif fault == "outbox":
        check["after"]["outbox"] += 1
    elif fault == "after":
        world["after"]["version"] += 1
    elif fault in ("aggregate", "missing_event", "missing_audit", "receipt"):
        for snapshot in (world["before"], world["after"]):
            if fault == "aggregate":
                snapshot["version"] = 3
            elif fault == "missing_event":
                snapshot["events"].pop()
            elif fault == "missing_audit":
                snapshot["audits"].pop()
            else:
                snapshot["commands"][1]["response"]["version"] = 2
    artifacts(tmp_path, trace, world)
    if fault in ("trace", "original", "image"):
        (tmp_path / {"trace": "member.json", "original": "member-world.json",
                     "image": "member-reload-1440.png"}[fault]).unlink()
    if fault == "reuse":
        (tmp_path / "member-reload-1440.png").write_bytes(png(1440, 1))
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], commands)


@pytest.mark.parametrize("outcome", ["partial", "failure", "missing"])
def test_member_dispatch_and_cli(tmp_path, monkeypatch, member_observations, outcome):
    """Keep real CLI selection, runner and verifier. Stand in only for build, listener and browser."""
    context, rows, original, world = member_observations
    head = context["tool_sha"]
    folder = tmp_path / "output"
    args = [str(folder), "--product-sha", head, "--tool-sha", head, "--run-id", "offline", "--case", SCREEN]
    invoke = subprocess.run

    @contextmanager
    def fixture(repo, env, commands):
        assert receipt.decode((repo / "member-binding.json").read_bytes()) == context
        assert list(repo.glob('*-binding.json')) == [repo / 'member-binding.json']
        yield "offline"
        if outcome != "missing":
            write_json(repo / "member-world.json", world)
        commands["fixture"] = 0

    def dispatch(command, **kwargs):
        if command[0] != "node":
            return invoke(command, **kwargs)
        assert command == ["node", receipt.HERE / "member.mjs", "offline", folder]
        assert receipt.decode(kwargs["input"]) == dict(binding=context, entry=ENTRY, widths=receipt.WIDTHS)
        trace = deepcopy(original)
        if outcome == "failure":
            trace["result"] = "FAIL"
            trace["checks"][1].update(result="FAIL", stage="reload-detail", failure="interaction",
                                      screenshots={"failure": receipt.digest(png(1440))})
        artifacts(folder, trace)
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
    assert row["test_id"] == "member.mjs::member" and row["entry"] == ENTRY
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert invoke(verify).returncode == code
    if code == 1:
        assert row["reason"] == "1440 reload-detail interaction" and "member-failure-1440.png" in row["evidence"]
    if code == 0:
        assert len(row["evidence"]) == 2 + len(IMAGES) * len(receipt.WIDTHS)
        assert invoke([*verify, "--require-full"]).returncode == 2
        for change in (dict(executed=0), dict(skipped=1), dict(evidence={})):
            with pytest.raises(ValueError, match="receipt differs"):
                validate(folder, context, rows, [SCREEN], dict(report, cases=[
                    dict(case, **change) if case is row else case for case in report["cases"]
                ]))
        (folder / "receipt.json").write_bytes(raw)
        (folder / "member-world.json").unlink()
        assert invoke(verify).returncode == 2
