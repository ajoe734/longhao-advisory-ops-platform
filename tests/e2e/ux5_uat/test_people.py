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
