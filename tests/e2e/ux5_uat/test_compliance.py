"""Offline S18.3. Only the authorized capture CLI can produce browser evidence."""
from copy import deepcopy
from datetime import UTC, datetime
from functools import cache
import json
import os
import socket
import subprocess
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

import receipt
import run
from test_receipt import png, validate, write_json


SCREEN = "S18.3"
PROBE = receipt.PROBES[SCREEN]
COMMANDS = dict.fromkeys((*receipt.SETUP, "compliance"), 0)
image = cache(png)


def exercise(client, actors, world, width):
    """Real in-process API exchanges with illustrative screen samples for format tests."""
    def counters():
        headers = {"Authorization": actors["platform-admin"]["authorization"]}
        status = client.get("/internal/platform/world", headers=headers).json()
        return dict(outbox=len(client.get("/internal/platform/outbox", headers=headers).json()["items"]),
                    relayed_events=status["relayed_events"], pending_retries=len(status["pending_retries"]),
                    assets=len(status["assets"]))

    before = counters()
    started = datetime.now(UTC).isoformat()
    http = []
    for i, resource in enumerate(receipt.POLICY_READS):
        actor = actors["sales" if i >= 2 else "compliance-reviewer"]
        headers = {"Authorization": actor["authorization"]}
        response = client.get("/api/v1/compliance/" + resource, headers=headers)
        assert response.status_code == (403 if i >= 2 else 200)
        http.append(dict(actor=actor["key"], actor_id=actor["actor_id"], method=response.request.method,
                         path=response.request.url.path, status=response.status_code, body=response.json(),
                         etag=response.headers.get("etag"), correlation=response.headers["x-correlation-id"]))
    steps = receipt.policy_steps(world.board, world.binding)
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", http=http, steps=steps, before=before, after=counters(), started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", read_requests=len(http), write_requests=0,
                external_requests=0, screenshots={s: receipt.digest(image(width, i))
                                                  for i, s in enumerate(sorted(receipt.POLICY_IMAGES))})


def artifacts(folder, trace, world):
    write_json(folder / "compliance.json", trace)
    write_json(folder / "compliance-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(sorted(receipt.POLICY_IMAGES)):
            (folder / f"compliance-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("compliance")
    write_json(directory / "compliance-binding.json", context)
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        before = sys.path.copy()
        app, worlds = run.build_worlds(directory)
        assert sys.path == before
        assert worlds == {"compliance": app}
        with TestClient(app) as client:
            actors = {r["key"]: r for r in client.get("/internal/platform/dev-identities").json()["items"]}
            checks = [exercise(client, actors, app, width) for width in receipt.WIDTHS]
        source = app.evidence(context)
    trace = dict(binding=context, entry=PROBE.entry, platform="linux", os_version="offline",
                 headed=False, checks=checks, result="PASS")
    assert "Bearer " not in json.dumps([trace, source])
    return context, rows, trace, source


def test_offline_never_grants_credit(tmp_path, observations):
    context, rows, trace, world = observations
    receipt.compliance_observations(world, context, trace["checks"])
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError, match="offline samples"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    changed = dict(trace, os_version="6.10")
    artifacts(tmp_path, changed, world)
    with pytest.raises(ValueError, match="expected browser screenshot"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    report = receipt.report(tmp_path, context, rows, [SCREEN], {}, "no browser")
    checked = validate(tmp_path, context, rows, [SCREEN], report)
    assert checked["totals"] == dict(PASS=0, FAIL=0, BLOCKED=1, NOT_RUN=len(rows) - 1)
    assert checked["exit_code"] == 2 and checked["acceptance"] == "NOT_RUN"
    row = next(r for r in report["cases"] if r["case_id"] == SCREEN)
    row.update(executed=1, result="PASS")
    with pytest.raises(ValueError):
        validate(tmp_path, context, rows, [SCREEN], report)


