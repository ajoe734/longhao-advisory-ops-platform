"""S07.1 offline tests. Run this file directly for the App diagnostic with its own exit code."""
from copy import deepcopy
from datetime import UTC, datetime
from functools import cache
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

import receipt
import run
from test_receipt import png, validate, write_json


SCREEN = "S07.1"
ENTRY = "/admin/?as=analyst-signer#/report-versions/:id/sign"
IMAGES = ("empty", "unverified")
COMMANDS = dict.fromkeys((*receipt.SETUP, "research"), 0)
image = cache(png)


def read_version(client, actors, world):
    actor = actors["analyst-signer"]
    assert actor["roles"] == ["analyst", "analyst_signer"] and actor["actor_type"] == "human"
    response = client.get(world.path, headers={"Authorization": actor["authorization"]})
    assert response.status_code == 200 and response.headers["etag"] == '"4"'
    body = response.json()
    assert body["state"] == "ready_to_sign" and body["allowed_actions"] == ["request_analyst_signature"]
    assert body["version_number"] == 3 and body["id"] == world.identifier
    return dict(actor=actor["key"], actor_id=actor["actor_id"], method=response.request.method,
                path=response.request.url.path, status=response.status_code, body=body,
                etag=response.headers["etag"], correlation=response.headers["x-correlation-id"])


def exercise(client, actors, world, width):
    """Real HTTP and repository. Illustrative safe UI and PNGs for verifier tests only."""
    def counters():
        headers = {"Authorization": actors["platform-admin"]["authorization"]}
        status = client.get("/internal/platform/world", headers=headers).json()
        return dict(outbox=len(client.get("/internal/platform/outbox", headers=headers).json()["items"]),
                    relayed_events=status["relayed_events"], pending_retries=len(status["pending_retries"]),
                    assets=len(status["assets"]))

    before = counters()
    started = datetime.now(UTC).isoformat()
    http = read_version(client, actors, world)
    row = http["body"]
    steps = []
    for phase, value in zip(IMAGES, ("", world.credential), strict=True):
        view = dict(input=value, edition=world.identifier + "（v3）", content=row["report_content_sha256"],
                    bundle=row["bundle_manifest_sha256"], signer="簽章分析師",
                    qualification=(value or "（請輸入資格憑證 ID）") + "（資格未確認）",
                    actions=1, action="確認簽署（簽署後自動發布）", disabled=True,
                    reason="目前簽署者資格未確認，暫不能簽署", description="sign-blocked")
        steps.append(dict(phase=phase, entry=ENTRY.replace(":id", world.identifier),
                          identity="analyst-signer", reads=1, view=view))
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", http=http, steps=steps, before=before, after=counters(), started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", failures=[], read_requests=1, write_requests=0,
                external_requests=0, screenshots={s: receipt.digest(image(width, i)) for i, s in enumerate(IMAGES)})


def artifacts(folder, trace, world):
    write_json(folder / "research.json", trace)
    write_json(folder / "research-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(IMAGES):
            (folder / f"research-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


def isolated(directory, context):
    write_json(directory / "research-binding.json", context)
    app, worlds = run.build_worlds(directory)
    assert worlds == {"research": app}
    subject = receipt.decode((directory / "research-subject.json").read_bytes())
    assert subject == dict(id=app.identifier, version=4, version_number=3, credential=app.credential)
    return app, subject


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    from fastapi.testclient import TestClient
    from modules.report_signature.domain import ForbiddenError

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")), \
            patch.object(run, "build_fixture", side_effect=AssertionError("unexpected shared seed")):
        world, subject = isolated(tmp_path_factory.mktemp("research"), context)
        with TestClient(world) as client:
            actors = {r["key"]: r for r in client.get("/internal/platform/dev-identities").json()["items"]}
            with pytest.raises(ForbiddenError) as refusal:
                world.registry.verify(receipt.TENANT, actors["analyst-signer"]["actor_id"], world.credential)
            assert refusal.value.code == "qualification_invalid"
            checks = [exercise(client, actors, world, width) for width in receipt.WIDTHS]
        source = world.evidence(context)
    trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                 headed=False, checks=checks, result="PASS")
    assert "Bearer " not in json.dumps([trace, source, subject])
    return context, rows, trace, source, subject


def test_unsigned_preview_and_partial_format(tmp_path, observations):
    context, rows, trace, world, _ = observations
    assert len(world["http"]) == len(world["audits"]) == 3
    assert world["unchanged"] and world["writes"] == 0 and world["before"] == world["after"]
    assert all(world["before"][key] == 0 for key in (
        "sessions", "requests", "signatures", "publications", "report_commands", "publication_commands",
        "people_commands", "platform_commands", "jobs", "verified_reports", "credentials", "reviews"))
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    checked = validate(tmp_path, context, rows, [SCREEN], report)
    assert checked["totals"] == dict(PASS=1, FAIL=0, BLOCKED=0, NOT_RUN=354)
    assert checked["result"] == "PARTIAL" and checked["acceptance"] == "NOT_RUN"
    row, = (r for r in checked["cases"] if r["case_id"] == SCREEN)
    assert row["scope"] == "research_pre_sign_qualification" and row["entry"] == ENTRY
    assert row["test_id"] == "research.mjs::research" and len(row["evidence"]) == 8


def unsafe(check):
    view = check["steps"][1]["view"]
    view.update(qualification=view["input"] + "（資格有效）", disabled=False, reason=None, description=None)
    check.update(result="FAIL", failures=["unverified-qualification", "unverified-enabled", "unverified-reason"])


@pytest.mark.parametrize("path,value", [
    ("binding.tool_sha", "0" * 40), ("binding.selected", []), ("before.state", "signed"),
    ("after.version", 3), ("before.version_number", 4), ("after.known_to_staff", True),
    ("after.requests", 1), ("after.signatures", 1), ("after.sessions", 1), ("after.publications", 1),
    ("after.jobs", 1), ("after.verified_reports", 1), ("after.report_commands", 1),
    ("after.publication_commands", 1), ("after.people_commands", 1), ("after.platform_commands", 1),
    ("after.report_outbox", 1), ("after.publication_outbox", 1), ("after.reviews", 1),
    ("before.credentials", 1), ("after.signatures", False), ("writes", 1), ("unchanged", False),
    ("original.signature_id", receipt.TENANT), ("original.state", "draft"), ("original.version", 5),
    ("original.tenant_id", "other"), ("credential", ""), ("http", []), ("audits", []),
])
@pytest.mark.parametrize("failed", [False, True])
def test_repository_evidence_required_even_on_failure(tmp_path, observations, path, value, failed):
    context, rows, trace, world, _ = deepcopy(observations)
    world["binding"] = deepcopy(context)
    if failed:
        unsafe(trace["checks"][0])
        trace["result"] = "FAIL"
    target = world
    *parents, key = path.split(".")
    for parent in parents:
        target = target[parent]
    target[key] = value
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], dict(COMMANDS, research=int(failed)))


@pytest.mark.parametrize("fault", [
    "no samples", "skip width", "skip phase", "skip flag", "wrong order", "missing image", "missing png",
    "repeat image", "enabled", "qualified", "empty", "no input", "role", "wrong route", "edition",
    "content", "bundle", "extra read", "write", "external", "post", "path", "etag", "version",
    "different actor", "replay", "stale", "counter", "false failure", "failure without steps", "fail missing image",
])
def test_invalid_research_trace_cannot_earn_credit(tmp_path, observations, fault):
    context, rows, trace, world, _ = deepcopy(observations)
    check = trace["checks"][1]
    initial, edited = check["steps"]
    http = check["http"]
    view = edited["view"]
    if fault == "no samples":
        trace["checks"] = []
    elif fault == "skip width":
        trace["checks"].pop()
    elif fault == "skip phase":
        check["steps"].pop()
    elif fault == "skip flag":
        edited["skipped"] = True
    elif fault == "wrong order":
        check["steps"].reverse()
    elif fault == "missing image":
        del check["screenshots"]["empty"]
    elif fault == "repeat image":
        check["screenshots"]["unverified"] = check["screenshots"]["empty"]
    elif fault == "enabled":
        view["disabled"] = False
    elif fault == "qualified":
        view["qualification"] = view["input"] + "（資格有效）"
    elif fault == "empty":
        initial["view"]["disabled"] = False
    elif fault == "no input":
        edited["view"] = initial["view"]
    elif fault == "role":
        edited["identity"] = "analyst"
    elif fault == "wrong route":
        edited["entry"] = ENTRY
    elif fault in ("edition", "content", "bundle"):
        view[fault] = "other"
    elif fault == "extra read":
        edited["reads"] += 1
    elif fault == "write":
        check["write_requests"] += 1
    elif fault == "external":
        check["external_requests"] += 1
    elif fault == "post":
        http["method"] = "POST"
    elif fault == "path":
        http["path"] += "/signature"
    elif fault == "etag":
        http["etag"] = '"3"'
    elif fault == "version":
        http["body"]["version"] += 1
    elif fault == "different actor":
        http["actor_id"] = receipt.TENANT
    elif fault == "replay":
        http["correlation"] = world["http"][1]["correlation"] = world["http"][0]["correlation"]
    elif fault == "stale":
        world["http"][1]["at"] = trace["checks"][0]["started"]
    elif fault == "counter":
        check["after"]["outbox"] += 1
    elif fault in ("false failure", "failure without steps", "fail missing image"):
        trace["result"] = "FAIL"
        unsafe(check)
        if fault == "false failure":
            check["steps"] = trace["checks"][0]["steps"]
        elif fault == "failure without steps":
            check["steps"] = []
        else:
            del check["screenshots"]["unverified"]
    world["http"][1]["sha256"] = receipt.canonical(http)
    artifacts(tmp_path, trace, world)
    if fault == "missing png":
        (tmp_path / "research-unverified-1440.png").unlink()
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], dict(COMMANDS, research=int(trace["result"] == "FAIL")))


@pytest.mark.parametrize("outcome,code", [("safe sample", 0), ("unsafe sample", 1), ("missing evidence", 2)])
def test_runner_preserves_findings(tmp_path, monkeypatch, observations, outcome, code):
    context, _, trace, world, _ = deepcopy(observations)
    head = context["product_sha"]
    folder = tmp_path / "result"
    args = [str(folder), "--case", SCREEN, "--product-sha", head, "--tool-sha", head, "--run-id", "offline"]

    def capture(repo, output, binding, commands):
        assert binding == context
        commands.update(COMMANDS)
        if code:
            unsafe(trace["checks"][1])
            trace["result"] = "FAIL"
            commands["research"] = 1
        artifacts(output, trace, world)
        if code == 2:
            (output / "research-empty-1280.png").unlink()

    monkeypatch.setattr(run, "capture", capture)
    monkeypatch.setattr(sys, "argv", ["run.py", *args])
    assert run.main() == code
    raw = receipt.artifact(folder, "receipt.json")
    report = receipt.decode(raw)
    row, = (r for r in report["cases"] if r["case_id"] == SCREEN)
    assert row["result"] == ("PASS", "FAIL", "BLOCKED")[code] and row["skipped"] == 0
    assert row["executed"] == int(code < 2) and report["acceptance"] == "NOT_RUN"
    if code == 1:
        assert "1440 unverified-qualification" in row["reason"] and "1440 unverified-enabled" in row["reason"]
        assert len(row["evidence"]) == 8 and receipt.decode((folder / "research.json").read_bytes()) == trace
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert subprocess.run(verify).returncode == code


def test_detector_recomputes_both_phases(observations):
    _, _, trace, _, subject = observations
    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { assessResearch } from "./tests/e2e/ux5_uat/research.mjs";
const { subject, http, steps } = JSON.parse(readFileSync(0, "utf8"));
assert.deepEqual(assessResearch(subject, http, steps), []);
for (const [i, phase] of ["empty", "unverified"].entries()) {
  for (const [patch, reason] of [[{ disabled: false }, "enabled"], [{ qualification: "資格有效" }, "qualification"],
    [{ reason: null }, "reason"]]) {
    const changed = structuredClone(steps);
    Object.assign(changed[i].view, patch);
    assert.deepEqual(assessResearch(subject, http, changed), [phase + "-" + reason]);
  }
}
for (const bad of [[], [steps[0]], steps.toReversed(), [steps[0], steps[0]]])
  assert.throws(() => assessResearch(subject, http, bad), assert.AssertionError);
for (const bad of [{ method: "POST" }, { etag: '"3"' }, { body: { ...http.body, version_number: 4 } }])
  assert.throws(() => assessResearch(subject, { ...http, ...bad }, steps), assert.AssertionError);
"""
    check = trace["checks"][0]
    node(script, dict(subject=subject, http=check["http"], steps=check["steps"]), check=True)


def node(script, data, *, check):
    return subprocess.run(["node", "--input-type=module", "--eval", script], input=json.dumps(data), text=True,
                          cwd=receipt.ROOT, check=check, timeout=90, env=run.environment())


def diagnose_app():
    """No browser credit or PNGs. Return the actual mounted App verdict without inverting failures."""
    from fastapi.testclient import TestClient

    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { assessResearch, readResearch } from "./tests/e2e/ux5_uat/research.mjs";
const { bootstrap, subject, http, route } = JSON.parse(readFileSync(0, "utf8"));
const root = resolve("apps/admin");
const require = createRequire(resolve(root, "package.json"));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { output } = await build({ root, configFile: false, logLevel: "error", build: { write: false } });
const { window } = new JSDOM('<div id="root"></div>', { url: "https://example.invalid" + route,
  runScripts: "outside-only", pretendToBeVisual: true });
const { document } = window;
let reads = 0, unexpected = 0;
window.fetch = async (path, init = {}) => {
  if ((init.method ?? "GET") === "GET" && !init.body) {
    if (Object.hasOwn(bootstrap, path)) return Response.json(bootstrap[path]);
    if (path === http.path && init.credentials === "same-origin" &&
        new Headers(init.headers).get("authorization") === http.actor) {
      reads++;
      return Response.json(http.body, { status: http.status, headers: {
        ETag: http.etag, "X-Correlation-Id": http.correlation,
      } });
    }
  }
  unexpected++;
  throw Error("unexpected request");
};
try {
  window.eval(output.find(file => file.isEntry).code);
  for (let i = 0; i < 200 && !document.querySelector("#sign-confirm-title"); i++) await delay(10);
  const screen = document.querySelector(".screen");
  const input = screen.querySelector("label input");
  assert.equal(input.closest("label").textContent.trim(), "資格憑證 ID");
  assert.ok(!input.disabled && !input.readOnly);
  assert.equal(document.querySelector(".identity select").value, http.actor);
  assert.equal(window.location.href.slice(window.location.origin.length), route);
  const steps = [{ phase: "empty", reads, view: readResearch(screen) }];
  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, subject.credential);
  input.dispatchEvent(new window.Event("input", { bubbles: true }));
  await delay(30);
  steps.push({ phase: "unverified", reads, view: readResearch(screen) });
  assert.equal(unexpected, 0);
  const failures = assessResearch(subject, http, steps);
  console.log(JSON.stringify({ diagnostic: "S07.1 App jsdom", route, reads, unexpected,
    etag: http.etag, version: http.body.version, steps, failures, result: failures.length ? "FAIL" : "PASS" }));
  process.exitCode = Number(failures.length > 0);
} finally {
  window.close();
}
"""
    with TemporaryDirectory() as directory, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        app, subject = isolated(Path(directory), {})
        with TestClient(app) as client:
            bootstrap = {path: client.get(path).json() for path in ("/health/ready", "/internal/platform/dev-identities")}
            roster = bootstrap["/internal/platform/dev-identities"]
            actors = {item["key"]: item for item in roster["items"]}
            http = read_version(client, actors, app)
            roster["items"] = [dict(actors["analyst-signer"], authorization="analyst-signer")]
        source = app.evidence({})
        receipt.research_original(source)
        assert len(source["http"]) == len(source["audits"]) == 1
        assert source["http"][0]["sha256"] == receipt.canonical(http)
        print(json.dumps(dict(before=source["before"], after=source["after"], writes=source["writes"],
                              http=source["http"], audits=source["audits"])), flush=True)
        return node(script, dict(bootstrap=bootstrap, subject=subject, http=http,
                                 route=receipt.PROBES[SCREEN].entry.replace(":id", app.identifier)),
                    check=False).returncode


if __name__ == "__main__":
    sys.exit(diagnose_app())
