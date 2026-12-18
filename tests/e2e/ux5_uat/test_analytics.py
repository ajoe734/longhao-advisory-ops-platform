"""S21.4 socket-free route and receipt checks. Illustrative UI fields give no browser credit."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
import json
import os
import socket
import subprocess
import sys
from unittest.mock import patch
from uuid import UUID

import pytest

import receipt
import run
from test_audit import artifacts as audit_artifacts, observations as audit_observations
from test_matching import artifacts as matching_artifacts, matching_observations
from test_receipt import png, sample as workbench, validate, write_json


SCREEN = "S21.4"
ENTRY = "/admin/?as=finance-operator#/crm/funnel"
FINANCE = "finance-operator"
SERVICE = "service-agent"
METRIC = "service_cost_per_customer"
MOCK = dict(period_start="2026-12-01", period_end="2027-01-01", mode="mock_reconciliation")
GAP = dict(period_start="2026-11-02", period_end="2026-12-01", mode="module_data")
RECORDS = f"metrics/{METRIC}/records"
IMAGES = ("gap", "summary", "drill", "restricted", "denied")


def exercise(client, actors, width):
    def get(actor, path, params=None):
        return client.get(path, headers={"Authorization": actors[actor]["authorization"]}, params=params)

    def counts():
        world = get("platform-admin", "/internal/platform/world").json()
        assert world["tenant_id"] == receipt.TENANT
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    assets=len(world["assets"]), pending_retries=len(world["pending_retries"]),
                    relayed_events=world["relayed_events"])

    steps = []

    def query(actor, route, params, status=200):
        path = "/api/v1/analytics/" + route
        response = get(actor, path, params)
        assert response.status_code == status
        body = response.json()
        step = dict(actor=actor, path=path, query=params, status=response.status_code)
        steps.append(step)
        if status == 403:
            assert body["code"] == "ANALYTICS_ACCESS_DENIED"
            assert not {"metrics", "records", "entries", "allocations"}.intersection(body)
            step.update(code=body["code"])
        elif route == "metrics":
            cost, = [m for m in body["metrics"] if m["id"] == METRIC]
            step.update({k: body[k] for k in ("period", "mode", "metric_version", "can_view_economics")})
            step.update({k: cost[k] for k in ("id", "source_version", "state", "value", "numerator",
                                             "denominator", "gaps", "can_drill")})
            step.update(snapshot_visible=True, mock_label=int(params == MOCK))
            if params == GAP:
                assert cost["state"] == "unavailable" and cost["value"] is None and cost["gaps"]
                step.update(display="不可計算", gaps_visible=True)
            else:
                segment, = [row for row in cost["groups"] if row["key"] == "online_model"]
                step.update(segment=segment, display="124.175 元", buttons=4 if actor == FINANCE else 0)
                if actor == SERVICE:
                    assert not body["can_view_economics"] and not cost["can_drill"]
                    step.update(details=0, detail_requests=0)
        elif route == "service-economics":
            step.update({k: body[k] for k in ("period", "mode", "metric_version", "state", "close_state",
                                             "gaps", "total_cost", "contribution")})
            step.update(gaps_visible=True, contributions=["不可計算"] * 4 if params["mode"] == GAP["mode"]
                        else ["4,999.99", "351.65", "1,561.67", "3,086.67"])
        else:
            step.update(body, visible_ids=[s["id"] for s in body["records"][0]["sources"]], editable=0)
        return step

    before = counts()
    started = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    for filters in (GAP, MOCK):
        summary = query(FINANCE, "metrics", filters)
        pinned = dict(filters, as_of=summary["period"]["as_of"])
        economics = query(FINANCE, "service-economics", pinned)
        assert summary["period"] == economics["period"]
    detail = query(FINANCE, RECORDS, dict(pinned, group="online_model", offset="0"))
    assert detail["source_version"] == summary["source_version"]
    assert detail["total"] == 1 and len(detail["visible_ids"]) == 6
    restricted = query(SERVICE, "metrics", MOCK)
    pinned = dict(MOCK, as_of=restricted["period"]["as_of"])
    query(SERVICE, RECORDS, dict(pinned, group="online_model", offset="0"), 403)
    query(SERVICE, "service-economics", pinned, 403)
    page_denial = query("sales", "metrics", MOCK, 403)
    del page_denial["code"]  # The page consumes only status. Check the problem in a separate GET.
    page_denial.update(message="目前身分無權查看此資料。", tables=0, detail_requests=0)
    query("sales", "metrics", MOCK, 403)
    after = counts()
    assert before == after
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="133.0.1.2", result="PASS", steps=steps, before=before, after=after,
                started=started, finished=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                write_requests=0, external_requests=0,
                screenshots={name: receipt.digest(png(width, i)) for i, name in enumerate(IMAGES)})


@pytest.fixture(scope="module")
def analytics_observations():
    from fastapi.testclient import TestClient

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app = run.build_fixture()
        tenant = UUID(context["tenant_id"])
        store = app.state.runtime.store
        with TestClient(app) as client:
            people = client.get("/internal/platform/dev-identities").json()
            assert people["tenant_id"] == context["tenant_id"]
            actors = {row["key"]: row for row in people["items"]}
            audits = list(store.audits(tenant))
            checks = [exercise(client, actors, width) for width in receipt.WIDTHS]
            assert list(store.audits(tenant)) == audits
    return context, rows, dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                               headed=False, checks=checks, result="PASS")


def artifacts(folder, trace):
    write_json(folder / "analytics.json", trace)
    for check in trace["checks"]:
        for i, state in enumerate(check["screenshots"]):
            (folder / f"analytics-{state}-{check['width']}.png").write_bytes(png(check["width"], i))


def commands():
    return dict.fromkeys((*receipt.SETUP, "analytics"), 0)


def test_synthetic_cost_and_denial_routes(tmp_path, analytics_observations):
    context, rows, trace = analytics_observations
    artifacts(tmp_path, trace)
    report = receipt.report(tmp_path, context, rows, [SCREEN], commands())
    assert validate(tmp_path, context, rows, [SCREEN], report)["exit_code"] == 0
    assert report["totals"] == dict(PASS=1, FAIL=0, BLOCKED=0, NOT_RUN=354)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["test_id"] == "analytics.mjs::analytics" and row["entry"] == ENTRY
    assert len(row["evidence"]) == 1 + len(receipt.WIDTHS) * len(IMAGES)
    assert all(r["result"] == "NOT_RUN" for r in report["cases"] if r["source"].get("flow_id") == "UC-21-H")
    for change in (dict(skipped=1), dict(executed=0), dict(evidence={}), dict(scope="full")):
        with pytest.raises(ValueError, match="receipt differs"):
            validate(tmp_path, context, rows, [SCREEN], dict(report, cases=[
                dict(r, **change) if r is row else r for r in report["cases"]
            ]))


@pytest.mark.parametrize("fault", [
    "sha", "run", "selection", "entry", "fixture", "tenant", "skip", "missing_step", "missing_command",
    "no_widths", "width", "missing_file", "empty_file", "missing_png", "wrong_hash", "empty_png",
    "period", "mode", "timezone", "as_of", "time_query", "metric_version", "source_version",
    "all_versions", "empty_records", "empty_sources", "source_revision", "future", "wrong_id", "group",
    "gap_zero", "gap_text", "gap_display", "mock_note", "economics", "numerator", "missing_ui", "editable",
    "reused_png", "detail_request", "role", "restricted", "denied", "stale", "denial_message", "error_code", "writes", "external", "outbox", "exit",
])
def test_reject_analytics_evidence(tmp_path, analytics_observations, fault):
    context, rows, original = analytics_observations
    trace = deepcopy(original)
    codes = commands()
    check = trace["checks"][1]
    steps = check["steps"]
    gap, money, summary, economics, drill, restricted, denied, _, sales, problem = steps
    row = drill["records"][0]
    if fault == "sha":
        context = dict(context, product_sha="0" * 40)
        trace["binding"] = context
    elif fault == "run":
        trace["binding"]["run_id"] = "other"
    elif fault == "selection":
        trace["binding"]["selected"] = ["S00.1"]
    elif fault == "entry":
        trace["entry"] = "/admin/?as=finance-operator#/finance/revenue"
    elif fault == "fixture":
        trace["binding"]["fixture_sha256"] = "0" * 64
    elif fault == "tenant":
        trace["binding"]["tenant_id"] = "other"
    elif fault == "skip":
        check["skipped"] = 1
    elif fault == "missing_step":
        steps.pop(7)
    elif fault == "missing_command":
        del codes["analytics"]
    elif fault == "no_widths":
        trace["checks"] = []
    elif fault == "width":
        trace["checks"].pop()
    elif fault == "wrong_hash":
        check["screenshots"]["drill"] = "0" * 64
    elif fault == "period":
        summary["period"]["end"] = "2027-01-02"
    elif fault == "mode":
        drill["mode"] = "module_data"
    elif fault == "timezone":
        gap["period"]["timezone"] = "UTC"
    elif fault == "as_of":
        drill["period"]["as_of"] = gap["period"]["as_of"]
    elif fault == "time_query":
        economics["query"]["as_of"] = restricted["period"]["as_of"]
    elif fault == "metric_version":
        economics["metric_version"] = "old"
    elif fault == "source_version":
        summary["source_version"] = "old"
    elif fault == "all_versions":
        for step in steps[:6]:
            step["metric_version"] = "other"
    elif fault == "empty_records":
        drill.update(records=[], total=0)
    elif fault == "empty_sources":
        row["sources"] = []
        drill["visible_ids"] = []
    elif fault == "source_revision":
        row["sources"][0]["version"] = "stale"
    elif fault == "future":
        row["sources"][1]["at"] = "2099-01-01T00:00:00Z"
    elif fault == "wrong_id":
        row["sources"][0]["id"] = drill["visible_ids"][0] = "other"
    elif fault == "group":
        drill["query"]["group"] = "guided_member"
    elif fault == "gap_zero":
        gap["value"] = "0"
    elif fault == "gap_text":
        money["gaps"] = []
    elif fault == "gap_display":
        gap["display"] = "0 元"
    elif fault == "mock_note":
        summary["mock_label"] = 0
    elif fault == "economics":
        money["contributions"][0] = "0"
    elif fault == "numerator":
        row["numerator"] = "0"
    elif fault == "missing_ui":
        del summary["snapshot_visible"]
    elif fault == "editable":
        drill["editable"] = 1
    elif fault == "detail_request":
        restricted["detail_requests"] = 1
    elif fault == "reused_png":
        check["screenshots"]["drill"] = check["screenshots"]["gap"]
    elif fault == "role":
        restricted["actor"] = FINANCE
    elif fault == "restricted":
        restricted["can_drill"] = True
    elif fault == "denied":
        denied["status"] = 200
    elif fault == "stale":
        sales["tables"] = 1
    elif fault == "denial_message":
        sales["message"] = ""
    elif fault == "error_code":
        problem["code"] = "UNAUTHORIZED"
    elif fault == "writes":
        check["write_requests"] = 1
    elif fault == "external":
        check["external_requests"] = 1
    elif fault == "outbox":
        check["after"]["outbox"] += 1
    elif fault == "exit":
        codes["analytics"] = 1
    artifacts(tmp_path, trace)
    if fault == "reused_png":
        (tmp_path / "analytics-drill-1440.png").write_bytes((tmp_path / "analytics-gap-1440.png").read_bytes())
    if fault in ("missing_file", "empty_file", "missing_png", "empty_png"):
        path = tmp_path / ("analytics.json" if fault.endswith("file") else "analytics-drill-1440.png")
        if fault.startswith("missing"):
            path.unlink()
        else:
            path.write_bytes(b"")
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], codes)


@pytest.mark.parametrize("outcome", ["partial", "failure", "missing"])
def test_analytics_dispatch_and_recheck(tmp_path, monkeypatch, analytics_observations, outcome):
    """Replace only the build, listener and Node process. Recheck with the actual offline CLI."""
    context, _, original = analytics_observations
    folder = tmp_path / "output"
    head = context["tool_sha"]
    args = [str(folder), "--product-sha", head, "--tool-sha", head, "--run-id", "offline", "--case", SCREEN]
    invoke = subprocess.run

    @contextmanager
    def fixture(repo, env, codes):
        assert not (repo / "audit-binding.json").exists()
        yield "offline"
        codes["fixture"] = 0

    def dispatch(command, **kwargs):
        if command[0] != "node":
            return invoke(command, **kwargs)
        assert command[1:] == [receipt.HERE / "analytics.mjs", "offline", folder]
        assert json.loads(kwargs["input"]) == dict(binding=context, entry=ENTRY, widths=receipt.WIDTHS)
        trace = deepcopy(original)
        check = trace["checks"][1]
        if outcome == "failure":
            trace["result"] = "FAIL"
            check.update(result="FAIL", stage="drill", failure="timeout", steps=check["steps"][:4],
                         screenshots=dict(failure=receipt.digest(png(1440))))
        elif outcome == "missing":
            check["steps"].pop()
        artifacts(folder, trace)
        return subprocess.CompletedProcess(command, int(outcome == "failure"))

    monkeypatch.setattr(run, "fixture", fixture)
    monkeypatch.setattr(run, "prepare", lambda repo, ctx, log, env: log.update(dict.fromkeys(receipt.SETUP[:-1], 0)))
    monkeypatch.setattr(subprocess, "run", dispatch)
    monkeypatch.setattr(sys, "argv", ["run.py", *args])
    code = {"partial": 0, "failure": 1, "missing": 2}[outcome]
    assert run.main() == code
    raw = receipt.artifact(folder, "receipt.json")
    report = receipt.decode(raw)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["result"] == ("PASS", "FAIL", "BLOCKED")[code]
    assert row["executed"] == int(code < 2) and row["skipped"] == 0
    assert report["acceptance"] == "NOT_RUN" and report["coverage"] == "PARTIAL"
    if code == 1:
        assert "1440 drill timeout" in row["reason"] and "analytics-failure-1440.png" in row["evidence"]
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert invoke(verify).returncode == code
    if code == 0:
        assert invoke([*verify, "--require-full"]).returncode == 2
        (folder / "analytics-denied-1600.png").unlink()
        assert invoke(verify).returncode == 2


def test_all_probes_still_block_full_acceptance(
    tmp_path, analytics_observations, audit_observations, matching_observations
):
    context, rows, analytics = analytics_observations
    _, _, audit, world = audit_observations
    _, _, matching, matching_world = matching_observations
    selected = list(rows)
    binding = dict(context, selected=selected)
    _, _, codes = workbench(tmp_path)
    for path in tmp_path.glob("*.json"):
        write_json(path, dict(receipt.decode(path.read_bytes()), binding=binding))
    audit_artifacts(tmp_path, dict(audit, binding=binding), dict(world, binding=binding))
    artifacts(tmp_path, dict(analytics, binding=binding))
    matching_artifacts(tmp_path, dict(matching, binding=binding), dict(matching_world, binding=binding))
    codes.update(audit=0, analytics=0, matching=0)
    report = receipt.report(tmp_path, binding, rows, selected, codes)
    assert report["totals"] == dict(PASS=4, FAIL=0, BLOCKED=351, NOT_RUN=0)
    assert {row["case_id"] for row in report["cases"] if row["result"] == "PASS"} == {
        "S00.1", "S03.1", "S20.1", "S21.4"
    }
    assert report["coverage"] == "PARTIAL" and report["acceptance"] == "NOT_RUN"
    assert validate(tmp_path, binding, rows, selected, report)["exit_code"] == 2
    for command in codes:
        incomplete = dict(codes)
        del incomplete[command]
        with pytest.raises(ValueError, match="missing or failed command"):
            validate(tmp_path, binding, rows, selected, dict(report, commands=incomplete))
    for change in (dict(run_id="other"), dict(product_sha="0" * 40), dict(tool_sha="0" * 40)):
        write_json(tmp_path / "matching-world.json", dict(matching_world, binding=dict(binding, **change)))
        with pytest.raises(ValueError, match="mixed matching world"):
            validate(tmp_path, binding, rows, selected, report)
    write_json(tmp_path / "matching-world.json", dict(matching_world, binding=binding))
    write_json(tmp_path / "analytics.json", analytics)
    with pytest.raises(ValueError, match="mixed browser run"):
        receipt.report(tmp_path, binding, rows, selected, codes)
