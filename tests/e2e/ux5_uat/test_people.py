"""S19.1 real in-process reads. Display samples and PNG fixtures grant no browser credit."""
from contextlib import contextmanager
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

SCREEN = "S19.1"
ENTRY = "/admin/?as=hr-supervisor#/admin/access"
BASE = "/api/v1/people/staff"
READER = "hr-supervisor"
DENIED = "member-a"
IMAGES = ("initial", "switch", "reload", "reselect", "denied")
COMMANDS = dict.fromkeys((*receipt.SETUP, "people"), 0)
image = cache(png)


@contextmanager
def offline():
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        yield


def exercise(client, actors, world, width):
    """Replay the App GET sequence through the same ASGI fixture. Only the display inputs are illustrative."""
    def get(key, path):
        return client.get(path, headers={"Authorization": actors[key]["authorization"]})

    def counters():
        status = get("platform-admin", "/internal/platform/world").json()
        assert status["tenant_id"] == receipt.TENANT
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    assets=len(status["assets"]), pending_retries=len(status["pending_retries"]),
                    relayed_events=status["relayed_events"])

    def read(key, path):
        response = get(key, path)
        assert response.status_code == (403 if key == DENIED else 200)
        if key == DENIED:
            assert response.json()["code"] == "PEOPLE_STAFF_REQUIRED"
            assert signer not in response.text and "簽章分析師" not in response.text
        return dict(actor=key, actor_id=actors[key]["actor_id"], path=response.request.url.raw_path.decode(),
                    method=response.request.method, status=response.status_code, body=response.json(),
                    correlation=response.headers["x-correlation-id"], etag=response.headers.get("etag"))

    before = counters()
    started = datetime.now(UTC).isoformat()
    signer = actors["analyst-signer"]["actor_id"]
    steps = []
    for phase in IMAGES:
        step = dict(phase=phase, entry=ENTRY, http={})
        steps.append(step)
        http = step["http"]
        if phase == "denied":
            http.update(list=read(DENIED, BASE), detail=read(DENIED, BASE + "/" + signer))
            step.update(cleared=True, message="請洽授權人員接手。參考代碼：" + http["list"]["correlation"])
            continue
        if phase in ("initial", "reload"):
            step.update(navigation="navigate" if phase == "initial" else "reload")
            http["list"] = read(READER, BASE)
            directory = http["list"]["body"]
            target = directory["items"][0]["staff_id"]
            assert target != signer
        else:
            target = signer
        detail = http["detail"] = read(READER, BASE + "/" + target)
        assert detail["body"]["staff"] in directory["items"]
        assert detail["etag"] == ('"7"' if target == signer else '"1"')
        assert detail["body"]["history"] == (world.history if target == signer else [])
        step["view"] = receipt.people_view(directory, detail["body"], phase)
    after = counters()
    assert before == after
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", steps=steps, before=before, after=after, started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", write_requests=0, external_requests=0,
                screenshots={s: receipt.digest(image(width, i)) for i, s in enumerate(IMAGES)})


def artifacts(folder, trace, world=None):
    write_json(folder / "people.json", trace)
    if world is not None:
        write_json(folder / "people-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(check["screenshots"]):
            (folder / f"people-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    from fastapi.testclient import TestClient

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("people")
    write_json(directory / "people-binding.json", context)
    with offline():
        app, worlds = run.build_worlds(directory)
        assert worlds.keys() == {"people"}
        world = worlds["people"]
        with TestClient(app) as client:
            bootstrap = {path: client.get(path).json() for path in ("/health/ready", "/internal/platform/dev-identities")}
            roster = bootstrap["/internal/platform/dev-identities"]
            assert roster["tenant_id"] == receipt.TENANT
            actors = {row["key"]: row for row in roster["items"]}
            assert actors[READER]["roles"] == ["hr_supervisor"] and actors[READER]["actor_type"] == "human"
            assert actors[DENIED]["roles"] == ["member"] and actors[DENIED]["actor_type"] == "customer"
            roster["items"] = [dict(actors[k], authorization=k) for k in (READER, DENIED)]
            checks = [exercise(client, actors, world, width) for width in receipt.WIDTHS]
        source = world.evidence(context)
        trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                     headed=False, checks=checks, result="PASS")
        serialized = json.dumps([source, trace, bootstrap])
        assert all(a["authorization"] not in serialized for a in actors.values())
    return context, rows, trace, source, bootstrap


def test_people_read_boundary(tmp_path, observations):
    context, rows, trace, world, _ = observations
    assert len(world["http"]) == 8 * len(receipt.WIDTHS) and world["audits"] == []
    assert [r["operation"] for r in world["denied_reads"]] == ["list_people_staff", "get_people_staff"] * len(receipt.WIDTHS)
    assert world["before"] == world["after"] and world["writes"] == 0
    assert world["before"]["people_commands"] == 6
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    assert validate(tmp_path, context, rows, [SCREEN], report)["result"] == "PARTIAL"
    assert report["totals"] == dict(PASS=1, FAIL=0, BLOCKED=0, NOT_RUN=354)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["test_id"] == "people.mjs::people" and row["entry"] == ENTRY
    assert row["executed"] == 1 and row["skipped"] == 0
    assert len(row["evidence"]) == 2 + len(IMAGES) * len(receipt.WIDTHS)
    assert report["acceptance"] == "NOT_RUN"


def test_mounted_people_app(observations):
    """Run the actual entry bundle in two documents. Only fetch uses the captured TestClient responses."""
    _, _, trace, _, bootstrap = observations
    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { readStaff, assertStaff } from "./tests/e2e/ux5_uat/people.mjs";

const { entry, steps, bootstrap } = JSON.parse(readFileSync(0, "utf8"));
const root = resolve("apps/admin");
const require = createRequire(resolve(root, "package.json"));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { output } = await build({ root, configFile: false, logLevel: "error", build: { write: false } });
const script = output.find(file => file.isEntry).code;
const requests = steps.flatMap(step => step.phase === "denied" ? [step.http.list] : Object.values(step.http));
const errors = [];
let window;
function open() {
  window?.close();
  window = new JSDOM('<div id="root"></div>', { url: "https://example.invalid" + entry,
    runScripts: "outside-only", pretendToBeVisual: true }).window;
  window.fetch = async (path, init = {}) => {
    if (Object.hasOwn(bootstrap, path)) return Response.json(bootstrap[path]);
    const item = requests.shift();
    if (!item || item.path !== path || init.method !== item.method || init.cache !== "no-store" ||
        new Headers(init.headers).get("authorization") !== item.actor) {
      errors.push(path);
      throw Error("unexpected request");
    }
    const headers = { "X-Correlation-Id": item.correlation };
    if (item.etag) headers.ETag = item.etag;
    return Response.json(item.body, { status: item.status, headers });
  };
  window.eval(script);
}
const panel = () => window.document.querySelector('.screen [aria-label="人員資格與權限"]');
async function until(predicate) {
  for (let i = 0; i < 200; i++) {
    assert.deepEqual(errors, []);
    if (predicate()) return;
    await delay(10);
  }
  assert.fail(String(predicate));
}
function choose(select, value) {
  select.value = value;
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
}
try {
  let list;
  for (const step of steps) {
    const { phase, view, http } = step;
    if (phase === "denied") {
      choose(window.document.querySelector(".identity select"), http.list.actor);
      await until(() => panel()?.querySelector('[data-state="denied"] p')?.textContent === step.message);
      assert.equal(panel().querySelector("form, button, details, select, .people-stack"), null);
      for (const row of list.items) assert.ok(!panel().textContent.includes(row.name));
      break;
    }
    if (http.list) {
      list = http.list.body;
      open();
    } else {
      choose(panel().querySelector("select"), view.selected);
    }
    await until(() => panel()?.querySelector("section.panel > p")?.textContent.includes(view.selected));
    if (phase === "reload") panel().querySelector(":scope > details summary").click();
    if (view.expanded.length) {
      const label = phase === "switch" ? "資格登錄" : "職權定期複核";
      [...panel().querySelectorAll("summary")].find(el => el.textContent.startsWith(label)).click();
    }
    const observed = readStaff(panel());
    assertStaff(list, http.detail, observed);
    assert.deepEqual(observed, view);
    assert.throws(() => assertStaff(list, { ...http.detail, etag: '"0"' }, observed));
    assert.throws(() => assertStaff(list, http.detail, { ...observed, selected: "wrong" }));
  }
  assert.deepEqual(errors, []);
  assert.equal(requests.length, 0);
} finally {
  window?.close();
}
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=receipt.ROOT,
                            input=json.dumps(dict(entry=ENTRY, steps=trace["checks"][0]["steps"], bootstrap=bootstrap)),
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stderr[:1800]


@pytest.mark.parametrize("phase", IMAGES)
@pytest.mark.parametrize("missing", ["step", "png"])
def test_each_people_observation_required(tmp_path, observations, phase, missing):
    context, rows, original, world, _ = observations
    trace = deepcopy(original)
    if missing == "step":
        trace["checks"][1]["steps"].pop(IMAGES.index(phase))
    artifacts(tmp_path, trace, world)
    if missing == "png":
        (tmp_path / f"people-{phase}-1440.png").unlink()
    with pytest.raises(ValueError, match="missing"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("fault", [
    "product_sha", "tool_sha", "run_id", "world_product_sha", "world_tool_sha", "world_run_id", "selection",
    "entry", "width", "missing_world", "missing_trace", "missing_width", "missing_original", "server_time",
    "replay", "etag", "method", "actor", "path", "status", "list_version", "reload_version", "detail_version",
    "unbound_original", "absent_refusal", "duplicate_refusal", "wrong_refusal_actor",
    "wrong_detail", "roster", "history", "policy", "credential", "review", "name", "roles", "selected",
    "navigation", "stale", "message", "leak", "wrong_denial", "command", "platform_command", "projection",
    "write", "server_write", "audit", "outbox", "external", "reused_image", "corrupt_image", "skip", "exit",
])
def test_people_reject_mixed_or_incomplete_evidence(tmp_path, observations, fault):
    context, rows, original, source, _ = observations
    trace, world = deepcopy(original), deepcopy(source)
    codes = dict(COMMANDS)
    check = trace["checks"][1]
    initial, switch, reload, reselect, denied = check["steps"]
    detail = reselect["http"]["detail"]
    if fault in ("product_sha", "tool_sha", "run_id"):
        trace["binding"][fault] = "a" * 40
    elif fault.startswith("world_"):
        world["binding"][fault.removeprefix("world_")] = "b" * 40
    elif fault == "selection":
        trace["binding"]["selected"] = ["S00.1"]
    elif fault == "entry":
        reload["entry"] = "/admin/?as=platform-admin#/admin/access"
    elif fault == "width":
        check["width"] = 1600
    elif fault == "missing_width":
        trace["checks"].pop()
    elif fault == "missing_original":
        world["http"].pop()
    elif fault == "server_time":
        world["http"][0]["at"] = check["finished"]
    elif fault == "unbound_original":
        world["http"][0]["sha256"] = "0" * 64
    elif fault == "absent_refusal":
        world["denied_reads"].pop()
    elif fault == "duplicate_refusal":
        world["denied_reads"].append(world["denied_reads"][0])
    elif fault == "wrong_refusal_actor":
        world["denied_reads"][0]["actor"] = receipt.PEOPLE_HR
    elif fault == "replay":
        reselect["http"] = switch["http"]
    elif fault == "etag":
        detail["etag"] = '"1"'
    elif fault == "method":
        detail["method"] = "POST"
    elif fault == "actor":
        detail["actor_id"] = denied["http"]["list"]["actor_id"]
    elif fault == "path":
        detail["path"] = initial["http"]["detail"]["path"]
    elif fault == "status":
        denied["http"]["detail"]["status"] = 200
    elif fault in ("list_version", "reload_version"):
        step = reload if fault == "reload_version" else initial
        step["http"]["list"]["body"]["items"][0]["revision"] += 1
    elif fault == "detail_version":
        detail["body"]["staff"]["revision"] += 1
    elif fault == "wrong_detail":
        detail["body"] = reload["http"]["detail"]["body"]
    elif fault == "roster":
        initial["view"]["options"].pop()
    elif fault == "history":
        world["history"][0]["checker_id"] = world["history"][0]["maker_id"]
    elif fault == "policy":
        reload["view"]["pending"] = []
    elif fault == "credential":
        switch["view"]["expanded"][-3] = "another credential"
    elif fault == "review":
        reselect["view"]["expanded"][-1] = "expired"
    elif fault == "name":
        initial["view"]["header"][0] = "其他人"
    elif fault == "roles":
        reselect["view"]["header"][2] = "有效職務—"
    elif fault == "selected":
        switch["view"]["selected"] = initial["view"]["selected"]
    elif fault == "navigation":
        reload["navigation"] = "navigate"
    elif fault == "stale":
        denied["cleared"] = False
    elif fault == "message":
        denied["message"] = "unrelated"
    elif fault == "leak":
        denied["http"]["list"]["body"]["items"] = [detail["body"]["staff"]]
    elif fault == "wrong_denial":
        denied["http"]["detail"]["body"]["code"] = "OTHER"
    elif fault == "command":
        world["after"]["people_commands"] += 1
    elif fault == "platform_command":
        world["after"]["platform_commands"] += 1
    elif fault == "projection":
        world["after"]["projection"] = "0" * 64
    elif fault == "write":
        check["write_requests"] = 1
    elif fault == "server_write":
        world["writes"] = 1
    elif fault == "audit":
        world["audits"].append(dict(outcome="denied", action="request_people_change"))
    elif fault == "outbox":
        check["after"]["outbox"] += 1
    elif fault == "external":
        check["external_requests"] += 1
    elif fault == "skip":
        check["skipped"] = 1
    elif fault == "exit":
        codes["people"] = 1
    # Even replacing a server digest must not conceal a semantically wrong response.
    changed = {r["correlation"]: receipt.canonical(r) for step in check["steps"] for r in step["http"].values()}
    for record in world["http"]:
        if record["correlation"] in changed:
            record["sha256"] = changed[record["correlation"]]
    artifacts(tmp_path, trace, world)
    if fault in ("missing_world", "missing_trace"):
        (tmp_path / ("people-world.json" if fault == "missing_world" else "people.json")).unlink()
    if fault == "reused_image":
        (tmp_path / "people-reload-1440.png").write_bytes(image(1440, 0))
        check["screenshots"]["reload"] = check["screenshots"]["initial"]
        write_json(tmp_path / "people.json", trace)
    if fault == "corrupt_image":
        (tmp_path / "people-switch-1440.png").write_bytes(image(1440, 1)[:-5])
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], codes)


@pytest.mark.parametrize("outcome", ["partial", "failure", "missing"])
def test_people_dispatch_and_cli(tmp_path, monkeypatch, observations, outcome):
    context, _, original, world, _ = observations
    head = context["tool_sha"]
    output = tmp_path / "output"
    args = [str(output), "--product-sha", head, "--tool-sha", head, "--run-id", "offline", "--case", SCREEN]
    invoke = subprocess.run

    @contextmanager
    def fixture(repo, env, commands):
        assert receipt.decode((repo / "people-binding.json").read_bytes()) == context
        assert list(repo.glob("*-binding.json")) == [repo / "people-binding.json"]
        yield "offline"
        if outcome != "missing":
            write_json(repo / "people-world.json", world)
        commands["fixture"] = 0

    def dispatch(command, **kwargs):
        if command[0] != "node":
            return invoke(command, **kwargs)
        assert command == ["node", receipt.HERE / "people.mjs", "offline", output]
        assert receipt.decode(kwargs["input"]) == dict(binding=context, entry=ENTRY, widths=receipt.WIDTHS)
        trace = deepcopy(original)
        if outcome == "failure":
            trace["result"] = "FAIL"
            trace["checks"][1].update(result="FAIL", stage="reload", failure="interaction",
                                      screenshots={"failure": receipt.digest(image(1440, 0))})
        artifacts(output, trace)
        return subprocess.CompletedProcess(command, int(outcome == "failure"))

    monkeypatch.setattr(run, "prepare", lambda repo, ctx, log, env: log.update(dict.fromkeys(receipt.SETUP[:-1], 0)))
    monkeypatch.setattr(run, "fixture", fixture)
    monkeypatch.setattr(subprocess, "run", dispatch)
    monkeypatch.setattr(sys, "argv", ["run.py", *args])
    code = {"partial": 0, "failure": 1, "missing": 2}[outcome]
    assert run.main() == code
    raw = receipt.artifact(output, "receipt.json")
    report = receipt.decode(raw)
    row, = [r for r in report["cases"] if r["case_id"] == SCREEN]
    assert row["result"] == ("PASS", "FAIL", "BLOCKED")[code]
    assert row["executed"] == int(code < 2) and row["skipped"] == 0
    assert report["acceptance"] == "NOT_RUN" and report["coverage"] == "PARTIAL"
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert invoke(verify).returncode == code
    if code == 1:
        assert row["reason"] == "1440 reload interaction" and "people-failure-1440.png" in row["evidence"]
    if code == 0:
        assert invoke([*verify, "--require-full"]).returncode == 2
        for pin in ("--product-sha", "--tool-sha", "--run-id"):
            altered = list(verify)
            altered[altered.index(pin) + 1] = "3331a4536be6f721cbaf0cbb8c0fe409636a2dd4"
            assert invoke(altered).returncode == 2
        (output / "people-denied-1600.png").unlink()
        assert invoke(verify).returncode == 2
