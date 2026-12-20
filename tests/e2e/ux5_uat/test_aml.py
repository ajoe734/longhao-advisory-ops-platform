"""Offline S17.3. Only the authorized capture CLI can produce browser evidence."""
from copy import deepcopy
from datetime import UTC, datetime
from functools import cache
import json
import os
import socket
import subprocess
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

import receipt
import run
from test_receipt import png, validate, write_json


SCREEN = "S17.3"
PROBE = receipt.PROBES[SCREEN]
COMMANDS = dict.fromkeys((*receipt.SETUP, "aml"), 0)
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
    for kind in receipt.AML_READS:
        denied = kind.startswith("denied")
        actor = actors["sales" if denied else "aml-officer"]
        path = "/api/v1/aml/cases/" + world.identifier + ("/filing" if kind.endswith("filing") else "")
        response = client.get(path, headers={"Authorization": actor["authorization"]})
        assert response.status_code == (403 if denied else 200)
        if kind.endswith("filing"):
            assert response.headers["cache-control"] == "no-store"
        http.append(dict(actor=actor["key"], actor_id=actor["actor_id"], method=response.request.method,
                         path=response.request.url.path, status=response.status_code, body=response.json(),
                         etag=response.headers.get("etag"), correlation=response.headers["x-correlation-id"]))
    steps = list(receipt.aml_steps(world.identifier, http[1]["body"]["revisions"]))
    return dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei", brand="Google Chrome",
                version="150.0.0.1", http=http, steps=steps, before=before, after=counters(), started=started,
                finished=datetime.now(UTC).isoformat(), result="PASS", read_requests=len(http), write_requests=0,
                external_requests=0, screenshots={s: receipt.digest(image(width, i))
                                                  for i, s in enumerate(receipt.AML_IMAGES)})


def artifacts(folder, trace, world):
    write_json(folder / "aml.json", trace)
    write_json(folder / "aml-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(receipt.AML_IMAGES):
            (folder / f"aml-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


@pytest.fixture(scope="module")
def observations(tmp_path_factory):
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "offline", "chrome", False)
    context["selected"] = [SCREEN]
    directory = tmp_path_factory.mktemp("aml")
    write_json(directory / "aml-binding.json", context)
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        app, worlds = run.build_worlds(directory)
        assert worlds == {"aml": app}
        with TestClient(app) as client:
            actors = {r["key"]: r for r in client.get("/internal/platform/dev-identities").json()["items"]}
            checks = [exercise(client, actors, app, width) for width in receipt.WIDTHS]
        source = app.evidence(context)
    trace = dict(binding=context, entry=PROBE.entry, platform="linux", os_version="offline",
                 headed=False, checks=checks, result="PASS")
    assert "Bearer " not in json.dumps([trace, source])
    return context, rows, trace, source


def test_native_reads_and_partial_receipt(tmp_path, observations):
    context, rows, trace, source = observations
    artifacts(tmp_path, trace, source)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    checked = validate(tmp_path, context, rows, [SCREEN], report)
    assert checked["coverage"] == "PARTIAL" and checked["acceptance"] == "NOT_RUN"
    assert checked["totals"]["PASS"] == 1 and checked["exit_code"] == 0


@pytest.mark.parametrize("path,value", [
    ("world.binding.run_id", "other"), ("trace.binding.tool_sha", "a" * 40),
    ("world.history.revisions", []), ("world.writes", 1), ("world.unchanged", False),
    ("world.after.submissions", 1), ("world.after.lookups", 1), ("world.after.outbox", 5),
    ("world.audits.1.action", "m04.approve_aml_filing"), ("world.audits", []),
    ("world.http.9.at", "2020-01-01T00:00:00Z"), ("world.http.2.sha256", "0" * 64),
    ("check.http.1.etag", '"2"'), ("check.http.1.body.revisions", []), ("check.http.6.method", "POST"),
    ("check.http.8.status", 200), ("check.http.7.body.current_version", 3), ("check.http", []),
    ("check.steps.2.view.content", "錯稿"), ("check.steps.3.view.buttons", []),
    ("check.steps.4.key", None), ("check.steps.5.phase", "skip"), ("check.steps.7.view.cleared", False),
    ("check.steps.7.identity", "aml-officer"), ("check.steps", []), ("check.write_requests", 1),
    ("check.screenshots", {}), ("trace.checks", []), ("png", None),
])
def test_reject_incomplete_or_mixed(tmp_path, observations, path, value):
    context, rows, original, source = observations
    trace, world = deepcopy(original), deepcopy(source)
    if path != "png":
        target = dict(trace=trace, world=world, check=trace["checks"][1])
        *parts, field = path.split(".")
        for part in parts:
            target = target[int(part) if part.isdigit() else part]
        target[field] = value
    artifacts(tmp_path, trace, world)
    if path == "png":
        (tmp_path / "aml-denied-1600.png").unlink()
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
