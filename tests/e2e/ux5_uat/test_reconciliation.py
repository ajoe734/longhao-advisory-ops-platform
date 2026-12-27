"""S15.1 socket-free workbench GETs, mounted UI-28 replay and receipt integrity."""
from copy import deepcopy
from datetime import UTC, datetime
from functools import cache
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

SCREEN = "S15.1"
ENTRY = "/admin/?as=finance-operator#/finance/reconciliation"
IMAGES = ("list", "source", "linked", "reload", "denied")
COMMANDS = dict.fromkeys((*receipt.SETUP, "reconciliation"), 0)
image = cache(png)


def exercise(client, actors, world, width):
    """Read through the real ASGI handlers. Navigation, key and PNG samples are format inputs only."""
    def get(key, path):
        return client.get(path, headers={"Authorization": actors[key]["authorization"]})

    def counters():
        status = get("platform-admin", "/internal/platform/world").json()
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    assets=len(status["assets"]), pending_retries=len(status["pending_retries"]),
                    relayed_events=status["relayed_events"])

    before = counters()
    started = datetime.now(UTC).isoformat()
    steps = []
    queue = "/api/v1/finance/reconciliation-items?limit=30&state=open"
    source = world.originals["source"]
    detail = f"/api/v1/finance/reconciliation-items/{world.identifier}/source"
    linked = ENTRY + "?item=" + world.identifier
    for phase in IMAGES:
        denied = phase == "denied"
        actor = actors["sales" if denied else "finance-operator"]
        paths = {"list": [queue], "source": [detail]}.get(phase, [queue, detail])
        exchanges = []
        for path in paths:
            response = get(actor["key"], path)
            body = response.json()
            etag = response.headers.get("etag")
            if denied:
                assert response.status_code == 403 and body["code"] == "forbidden" and etag is None
                assert world.identifier not in response.text and "ptx-unknown01" not in response.text
            elif path == queue:
                assert response.status_code == 200 and etag is None
                assert body["items"] == [source["item"]] and body["next_cursor"] is None
            else:
                assert response.status_code == 200 and body == source
                assert etag == f'"{body["item"]["version"]}"' == '"1"'
                assert body["item"]["allowed_actions"] == [] and body["original_payment"] is None
                assert body["statement_line"]["import_id"] == world.import_id
            exchanges.append(dict(actor=actor["key"], actor_id=actor["actor_id"], method=response.request.method,
                                  path=response.request.url.raw_path.decode(), status=response.status_code, etag=etag,
                                  correlation=response.headers["x-correlation-id"], body=body))
        problems = [r["body"] for r in exchanges] if denied else []
        step = dict(phase=phase, entry=linked if len(paths) == 2 else ENTRY, http=exchanges,
                    actor_type=actor["actor_type"], roles=actor["roles"],
                    view=receipt.reconciliation_view(phase, source, problems))
        if phase == "list":
            step["navigation"] = "navigate"
        if phase == "source":
            step["keys"] = ["Tab", "Enter"]
        if phase == "reload":
            step["navigation"] = "reload"
        steps.append(step)
    after = counters()
    assert before == after
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", steps=steps, before=before, after=after, started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", failures=[], read_requests=8,
                write_requests=0, external_requests=0,
                screenshots={s: receipt.digest(image(width, i)) for i, s in enumerate(IMAGES)})


def artifacts(folder, trace, world):
    write_json(folder / "reconciliation.json", trace)
    write_json(folder / "reconciliation-world.json", world)
    for check in trace["checks"]:
        for i, phase in enumerate(IMAGES):
            (folder / f"reconciliation-{phase}-{check['width']}.png").write_bytes(image(check["width"], i))


def wrong_amount(check):
    check["steps"][0]["view"]["rows"][0][2] = "1176 TWD"
    check.update(result="FAIL", failures=["list"])


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    from fastapi.testclient import TestClient

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("reconciliation")
    write_json(directory / "reconciliation-binding.json", context)
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app, worlds = run.build_worlds(directory)
        assert worlds.keys() == {"reconciliation"}
        world = worlds["reconciliation"]
        with TestClient(app) as client:
            bootstrap = {path: client.get(path).json() for path in ("/health/ready", "/internal/platform/dev-identities")}
            roster = bootstrap["/internal/platform/dev-identities"]
            actors = {row["key"]: row for row in roster["items"]}
            roster["items"] = [dict(actors[k], authorization=k) for k in ("finance-operator", "sales")]
            checks = [exercise(client, actors, world, width) for width in receipt.WIDTHS]
        source = world.evidence(context)
        trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                     headed=False, checks=checks, result="PASS")
        assert not world.provider.submit_calls and world.provider.query.call_count == 0
        assert "Bearer " not in json.dumps([trace, source, bootstrap])
    return context, rows, trace, source, bootstrap


def test_read_boundary(tmp_path, observations):
    context, rows, trace, world, _ = observations
    assert len(world["http"]) == 24 and len(world["audits"]) == 18 and len(world["denied_reads"]) == 6
    assert world["before"] == world["after"] and world["before"]["items"] == 1
    assert world["unchanged"] and world["writes"] == 0
    other, = world["denials"]
    assert other["tenant"] != receipt.TENANT and other["status"] == 404
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    assert validate(tmp_path, context, rows, [SCREEN], report)["result"] == "PARTIAL"
    assert report["acceptance"] == "NOT_RUN" and report["totals"] == dict(PASS=1, FAIL=0, BLOCKED=0, NOT_RUN=354)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["scope"] == "reconciliation_source_read" and row["entry"] == ENTRY
    assert len(row["evidence"]) == 2 + len(IMAGES) * len(receipt.WIDTHS)
    assert all(r["result"] == "NOT_RUN" for r in report["cases"] if r["source"].get("flow_id") == "UC-15-A")


def test_mounted_reconciliation_app(observations):
    """Only replace fetch. Remount for reload and use the App's real hash and identity changes."""
    _, _, trace, _, bootstrap = observations
    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { readReconciliation, matchesReconciliation } from "./tests/e2e/ux5_uat/reconciliation.mjs";
const { steps, bootstrap } = JSON.parse(readFileSync(0, "utf8"));
const root = resolve("apps/admin");
const require = createRequire(resolve(root, "package.json"));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { output } = await build({ root, configFile: false, logLevel: "error", build: { write: false } });
const script = output.find(file => file.isEntry).code;
const [list, source, linked, reload, denied] = steps;
for (const phases of [[list, source, linked], [reload, denied]]) {
  const { window } = new JSDOM('<div id="root"></div>', { url: "https://example.invalid" + phases[0].entry,
    runScripts: "outside-only", pretendToBeVisual: true });
  const { document } = window;
  const screen = () => document.querySelector(".screen");
  const errors = [];
  let pending = [];
  window.fetch = async (path, init = {}) => {
    if (Object.hasOwn(bootstrap, path)) return Response.json(bootstrap[path]);
    const index = pending.findIndex(r => r.path === path);
    const item = pending[index];
    if (!item || init.method !== "GET" || init.credentials !== "same-origin" || init.body ||
        new Headers(init.headers).get("authorization") !== item.actor) {
      errors.push(path);
      throw Error("unexpected request");
    }
    pending.splice(index, 1);
    const headers = { "X-Correlation-Id": item.correlation };
    if (item.etag) headers.ETag = item.etag;
    return Response.json(item.body, { status: item.status, headers });
  };
  try {
    for (const step of phases) {
      const previous = screen();
      pending = [...step.http];
      if (step === phases[0]) window.eval(script);
      if (step === source) {
        // jsdom has no native keyboard traversal or activation. Exercise the real button,
        // reserving trusted Tab/Enter evidence for the browser.
        const buttons = [...screen().querySelectorAll("button")];
        const open = buttons.find(b => b.textContent === "查看來源");
        assert.equal(buttons[buttons.indexOf(open) - 1].textContent, "重新整理");
        open.focus();
        assert.equal(document.activeElement, open);
        open.click();
      }
      if (step === linked) window.location.hash = step.entry.split("#")[1];
      if (step === denied) {
        const identity = document.querySelector(".identity select");
        identity.value = "sales";
        identity.dispatchEvent(new window.Event("change", { bubbles: true }));
      }
      for (let i = 0; i < 200; i++) {
        assert.deepEqual(errors, []);
        const mounted = screen() && (step === source || previous !== screen());
        const loaded = step === denied ? screen()?.querySelectorAll('[role="alert"]').length === 2 :
          screen()?.querySelector("tbody tr") && (step === list || screen().querySelector('[aria-label="收款差異明細"] table'));
        if (mounted && loaded && !pending.length) break;
        await delay(10);
      }
      assert.deepEqual(errors, []);
      assert.equal(pending.length, 0);
      assert.equal(window.location.href.slice(window.location.origin.length), step.entry);
      const view = readReconciliation(screen(), step === denied);
      assert.deepEqual(view, step.view);
      const items = step === denied ? [] : list.http[0].body.items;
      const detail = step === list || step === denied ? null : step.http.at(-1).body;
      const problems = step === denied ? step.http.map(r => r.body) : [];
      assert.ok(matchesReconciliation(view, items, detail, problems));
      if (step === source) {
        screen().querySelector("code").textContent = "wrong digest";
        assert.ok(!matchesReconciliation(readReconciliation(screen(), false), items, detail, problems));
      }
    }
  } finally {
    window.close();
  }
}
"""
    data = dict(steps=trace["checks"][0]["steps"], bootstrap=bootstrap)
    subprocess.run(["node", "--input-type=module", "--eval", script], input=json.dumps(data), text=True,
                   cwd=receipt.ROOT, check=True, timeout=90, env=run.environment())


@pytest.mark.parametrize("phase", IMAGES)
@pytest.mark.parametrize("missing", ["step", "picture", "file"])
def test_required_observations(tmp_path, observations, phase, missing):
    context, rows, trace, world, _ = deepcopy(observations)
    check = trace["checks"][1]
    if missing == "step":
        check["steps"].pop(IMAGES.index(phase))
    if missing == "picture":
        del check["screenshots"][phase]
    artifacts(tmp_path, trace, world)
    if missing == "file":
        (tmp_path / f"reconciliation-{phase}-1440.png").unlink()
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


def change(target, field, value):
    *parents, key = field.split(".")
    for name in parents:
        target = target[int(name) if name.isdigit() else name]
    if value is None:
        del target[key]
    else:
        target[int(key) if key.isdigit() else key] = value


@pytest.mark.parametrize("field,value", [
    ("binding.run_id", "other"), ("binding.tool_sha", "0" * 40), ("binding.selected", []),
    ("before.items", 0), ("after.commands", 0), ("after.payments", 2), ("after.imports", 2),
    ("after.journals", 0), ("after.refunds", 2), ("after.outbox", 0), ("after.platform_outbox", -1),
    ("after.platform_audits", -1), ("after.query_calls", 1), ("after.submit_calls", 1),
    ("before.submit_calls", False), ("after.submit_calls", None), ("writes", 1), ("unchanged", False),
    ("source.item.version", 2), ("source.item.tenant_id", "other"), ("batch.sha256", "0" * 64),
    ("batch.id", receipt.TENANT), ("source.statement_line.gross.amount", "1176"),
    ("source.statement_line.statement_asset_id", receipt.TENANT), ("source.original_payment", {}),
    ("source.resolution_evidence_asset_id", receipt.TENANT), ("http", []), ("http.0.at", "2000-01-01T00:00:00Z"),
    ("http.1.sha256", "0" * 64), ("audits", []), ("audits.1.subject", receipt.TENANT),
    ("audits.1.action", "m14.resolve_reconciliation_item"), ("denied_reads", []),
    ("denied_reads.0.code", "success"), ("denials", []), ("denials.0.tenant", receipt.TENANT),
    ("denials.0.body.item", "leaked"),
])
def test_reject_mixed_or_changed_world(tmp_path, observations, field, value):
    context, rows, trace, original, _ = observations
    world = deepcopy(original)
    change(world, field, value)
    artifacts(tmp_path, trace, world)
    with pytest.raises((ValueError, KeyError)):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("field,value", [
    ("steps", []), ("source.skipped", 1), ("linked.http", []), ("source.roles", ["finance_checker"]),
    ("reload.http.1.actor_id", receipt.SALES_ACTOR), ("reload.entry", ENTRY), ("source.keys", []),
    ("reload.navigation", "navigate"), ("reload.http.1.method", "POST"), ("reload.http.1.etag", 'W/"1"'),
    ("reload.http.1.body.item.id", receipt.TENANT), ("list.http.0.body.items", []),
    ("list.http.0.body.as_of", "2000-01-01T00:00:00Z"), ("list.http.0.body.items.0.version", 2),
    ("reload.http.1.body.statement_line.provider_transaction_ref", "other"),
    ("reload.http.1.body.statement_line.fee.amount", "0"), ("source.view.fields.0.3", "other"),
    ("source.view.fields.1.3", "總額 1200 TWD費用 24 TWD ／ 淨額 1200 TWD"), ("source.view.sha256", []),
    ("source.view.fields", None), ("source.view.hidden", 1), ("list.view.rows.0.1", "1200 TWD"),
    ("list.view.rows.0.2", "1176 TWD"), ("list.view.rows.0.3", "0 TWD"), ("list.view.rows.0.6", "財務覆核員"), ("denied.http.1.status", 200),
    ("denied.view.alerts", []), ("denied.view.deniedText", "ptx-unknown01"),
    ("read_requests", 9), ("write_requests", 1), ("external_requests", 1), ("after.assets", 0),
    ("no checks", None), ("replay", None), ("resolution", None), ("version", None), ("extra row", None),
    ("action", None), ("provider", None), ("reused picture", None), ("world count", None),
    ("denial data", None), ("duplicate audit", None), ("extra audit", None),
])
def test_reject_even_rehashed_exchange(tmp_path, observations, field, value):
    context, rows, trace, world, _ = deepcopy(observations)
    check = trace["checks"][0]
    steps = {step["phase"]: step for step in check["steps"]}
    http = steps["reload"]["http"][1]
    if field == "no checks":
        trace["checks"] = []
    elif field == "replay":
        http["correlation"] = steps["source"]["http"][0]["correlation"]
    elif field == "resolution":
        http["path"] = http["path"].replace("/source", "/resolution")
    elif field == "version":
        http["body"]["item"]["version"] = 2
        http["etag"] = '"2"'
    elif field == "extra row":
        steps["list"]["http"][0]["body"]["items"].append(http["body"]["item"])
    elif field == "action":
        steps["source"]["view"]["buttons"].append(["提交處理決定", False])
    elif field == "provider":
        world["before"]["submit_calls"] = world["after"]["submit_calls"] = 1
    elif field == "reused picture":
        check["screenshots"]["linked"] = check["screenshots"]["list"]
    elif field == "world count":
        world["http"].append(world["http"][0])
    elif field == "denial data":
        steps["denied"]["http"][1]["body"]["item"] = http["body"]["item"]
    elif field == "duplicate audit":
        world["audits"][3] = world["audits"][1]
    elif field == "extra audit":
        world["audits"].append(world["audits"][1])
    else:
        change(steps if field.partition(".")[0] in steps else check, field, value)
    for original, exchange in zip(world["http"], (r for step in check["steps"] for r in step["http"])):
        original.update(sha256=receipt.canonical(exchange), correlation=exchange["correlation"])
    artifacts(tmp_path, trace, world)
    if field == "reused picture":
        (tmp_path / "reconciliation-linked-1280.png").write_bytes(image(1280, 0))
    with pytest.raises((ValueError, KeyError)):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


def test_concurrent_reads_can_finish_in_either_order(tmp_path, observations):
    context, rows, trace, world, _ = deepcopy(observations)
    # Leave timestamps chronological but swap the linked responses, both
    # requested on mount. The M14 read-audit order can differ independently.
    first, second = world["http"][2:4]
    first["at"], second["at"] = second["at"], first["at"]
    world["http"][2:4] = [second, first]
    world["audits"][4:6] = reversed(world["audits"][4:6])
    world["denied_reads"].reverse()
    artifacts(tmp_path, trace, world)
    assert receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)["exit_code"] == 0


@pytest.mark.parametrize("outcome,code", [
    ("partial", 0), ("wrong amount", 1), ("leak", 1), ("false failure", 2), ("no samples", 2),
    ("failed without provider", 2), ("failed without image", 2), ("failed wrong version", 2),
])
def test_reconciliation_cli(tmp_path, monkeypatch, observations, outcome, code):
    context, _, trace, world, _ = deepcopy(observations)
    head = context["product_sha"]
    output = tmp_path / "output"
    args = [str(output), "--case", SCREEN, "--product-sha", head, "--tool-sha", head, "--run-id", "offline"]

    def capture(repo, folder, binding, commands):
        assert binding == context
        commands.update(COMMANDS)
        if outcome != "partial":
            trace["result"] = "FAIL"
            commands["reconciliation"] = 1
            check = trace["checks"][1]
            wrong_amount(check)
            if outcome == "leak":
                check["steps"][0]["view"]["rows"][0][2] = "1200 TWD"
                check["steps"][-1]["view"]["rows"] = check["steps"][0]["view"]["rows"]
                check["failures"] = ["denied"]
            elif outcome == "no samples":
                check["steps"] = []
            elif outcome == "false failure":
                check["steps"][0]["view"]["rows"][0][2] = "1200 TWD"
            elif outcome == "failed without provider":
                del world["after"]["submit_calls"]
            elif outcome == "failed without image":
                del check["screenshots"]["reload"]
            elif outcome == "failed wrong version":
                world["source"]["item"]["version"] += 1
        artifacts(folder, trace, world)

    monkeypatch.setattr(run, "capture", capture)
    monkeypatch.setattr(sys, "argv", ["run.py", *args])
    assert run.main() == code
    raw = receipt.artifact(output, "receipt.json")
    report = receipt.decode(raw)
    row, = (r for r in report["cases"] if r["case_id"] == SCREEN)
    assert row["result"] == ("PASS", "FAIL", "BLOCKED")[code] and row["skipped"] == 0
    assert row["executed"] == int(code < 2) and bool(row["evidence"]) == (code < 2)
    assert report["coverage"] == "PARTIAL" and report["acceptance"] == "NOT_RUN"
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert subprocess.run(verify).returncode == code
    if code == 0:
        assert subprocess.run([*verify, "--require-full"]).returncode == 2
