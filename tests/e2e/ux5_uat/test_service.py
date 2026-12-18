"""S14.2 socket-free M13 reads. Offline images and display examples confer no UAT credit."""
from collections import Counter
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

SCREEN = "S14.2"
ENTRY = "/admin/?as=service-agent#/support"
BASE = "/api/v1/service-cases"
QUEUE = BASE + "?limit=25&queue=support"
IMAGES = ("queue", "initial", "switch", "reload", "denied")
COMMANDS = dict.fromkeys((*receipt.SETUP, "service"), 0)
image = cache(png)


@contextmanager
def offline():
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        yield


def test_seed_and_authenticated_reads():
    from fastapi.testclient import TestClient

    with offline():
        from qa import test_ux_v4_service as qa

        world = run.ServiceWorld(*run.seeded_workbench())
        with TestClient(world) as client:
            listing = client.get(QUEUE, headers=qa.auth(qa.AGENT))
            assert listing.status_code == 200
            assert [row["version"] for row in world.cases] == [2, 3]
            for row in world.cases:
                assert row in listing.json()["items"]
                path = BASE + "/" + row["id"]
                current = client.get(path, headers=qa.auth(qa.AGENT))
                assert current.status_code == 200 and current.json() == row
                assert current.headers["etag"] == f'"{row["version"]}"'
                refused = client.get(path, headers=qa.auth("sales"))
                assert refused.status_code == 403 and refused.json()["code"] == "forbidden"
        result = world.evidence({})
        assert result["unchanged"] and result["before"] == result["after"]
        assert len(result["http"]) == 5 and len(result["audits"]) == 3


def exercise(client, actors, world, width):
    """Real GETs through the workbench ASGI app. The display fields below are format inputs only."""
    def get(actor, path):
        return client.get(path, headers={"Authorization": actors[actor]["authorization"]})

    def counters():
        status = get("platform-admin", "/internal/platform/world").json()
        assert status["tenant_id"] == receipt.TENANT
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    relayed_events=status["relayed_events"], pending_retries=len(status["pending_retries"]),
                    assets=len(status["assets"]))

    def read(path, actor):
        response = get(actor, path)
        body = response.json()
        assert response.status_code == (403 if actor == "sales" else 200)
        if actor == "sales":
            assert body["code"] == "forbidden"
            for row in world.cases:
                assert row["id"] not in response.text and row["subject"] not in response.text
        return dict(actor=actor, actor_id=actors[actor]["actor_id"], method=response.request.method,
                    path=response.request.url.raw_path.decode(), status=response.status_code, body=body,
                    etag=response.headers.get("etag"), block=response.headers.get("x-service-closure-block"),
                    correlation=response.headers["x-correlation-id"])

    steps = []

    def visit(phase, row, tab, message=None):
        actor = "sales" if message else "service-agent"
        entry = ENTRY
        if tab == "queue":
            http = dict(queue=read(QUEUE, actor))
            if not message:
                assert row in http["queue"]["body"]["items"]
        else:
            entry += "/" + row["id"]
            route = BASE + "/" + row["id"]
            limit = 25 if tab == "work" else 50
            http = dict(detail=read(route, actor),
                        interactions=read(f"{route}/interactions?limit={limit}", actor),
                        responses=read(f"{route}/responses?limit={limit}", actor))
            if tab == "work":
                http["fulfillments"] = read(route + "/fulfillments?limit=25", actor)
            if not message:
                assert http["detail"]["body"] == row
                assert http["detail"]["etag"] == f'"{row["version"]}"'
                assert http["detail"]["block"] == "notice_required"
                assert "resolve_service_case" not in row["allowed_actions"]
        fields = dict(cleared=True, message=message) if message else receipt.service_fields(row, tab, http)
        steps.append(dict(phase=phase, entry=entry, http=http, **fields))

    before = counters()
    started = datetime.now(UTC).isoformat()
    initial, other = world.cases
    for phase, row in (("initial", initial), ("switch", other), ("reload", other)):
        if phase != "reload":
            visit("queue-" + phase, row, "queue")
        visit("work-" + phase, row, "work")
        visit(phase, row, "history")
    visit("denied-work", other, "work", "actor cannot read this service workspace")
    visit("denied", other, "history", "此案件不存在或尚未完成身份驗證，無法顯示契約／付款細節。")
    visit("denied-queue", None, "queue", "此佇列不在你的授權範圍。")
    after = counters()
    assert before == after
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", steps=steps, before=before, after=after, started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", write_requests=0, external_requests=0,
                screenshots={s: receipt.digest(image(width, i)) for i, s in enumerate(IMAGES)})


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    from fastapi.testclient import TestClient

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("service")
    write_json(directory / "service-binding.json", context)
    with offline():
        app, worlds = run.build_worlds(directory)
        assert worlds.keys() == {"service"}
        world = worlds["service"]
        with TestClient(app) as client:
            actors = {a["key"]: a for a in client.get("/internal/platform/dev-identities").json()["items"]}
            assert actors["service-agent"]["roles"] == ["service_agent"]
            assert actors["sales"]["roles"] == ["sales"] and actors["sales"]["actor_type"] == "human"
            checks = [exercise(client, actors, world, w) for w in receipt.WIDTHS]
        originals = world.evidence(context)
        trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                     headed=False, checks=checks, result="PASS")
        serialized = json.dumps([originals, trace])
        assert all(a["authorization"] not in serialized for a in actors.values())
    return context, rows, trace, originals


def artifacts(folder, trace, world=None):
    write_json(folder / "service.json", trace)
    if world is not None:
        write_json(folder / "service-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(check["screenshots"]):
            (folder / f"service-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


def test_service_originals_and_browser_assertions(tmp_path, observations):
    context, rows, trace, world = observations
    assert world["unchanged"] and world["fixture"] == world["before"] == world["after"]
    assert len(world["http"]) == 31 * len(receipt.WIDTHS)
    counts = Counter(a["action"] for a in world["audits"])
    assert counts == {"m13.list_service_cases": 6, "m13.get_service_case": 18, "m13.list_case_interactions": 18,
                      "m13.list_case_responses": 18, "m13.list_service_fulfillments": 9}
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    assert validate(tmp_path, context, rows, [SCREEN], report)["result"] == "PARTIAL"
    assert report["totals"] == dict(PASS=1, FAIL=0, BLOCKED=0, NOT_RUN=354)
    module = (receipt.HERE / "service.mjs").as_uri()
    script = f'''import {{ assertService }} from "{module}";
        import {{ readFileSync }} from "node:fs";
        import assert from "node:assert/strict";
        const steps = JSON.parse(readFileSync(0, "utf8"));
        for (const [list, work, history] of [[0, 1, 2], [3, 4, 5], [3, 6, 7]]) {{
          const a = steps[work], b = steps[history];
          const row = steps[list].http.queue.body.items.find(r => r.id === a.http.detail.body.id);
          assertService(row, a, b);
          assert.throws(() => assertService(row, a, {{ ...b, version: "案件版本 v0" }}));
          assert.throws(() => assertService(row, a, {{ ...b, notes: [] }}));
          assert.throws(() => assertService(row, a, {{ ...b, responses: [] }}));
          assert.throws(() => assertService(row, a, {{ ...b, refs: [] }}));
          b.http.detail.etag = '"0"';
          assert.throws(() => assertService(row, a, b));
        }}'''
    subprocess.run(["node", "--input-type=module", "-e", script], check=True,
                   input=json.dumps(trace["checks"][0]["steps"]).encode())
