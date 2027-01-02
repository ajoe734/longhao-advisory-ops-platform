"""No listener. Real synthetic HTTP and events, fabricated browser envelope only for verifier tests."""
import json
import os
import socket
import sys
from copy import deepcopy
from unittest.mock import patch

import pytest

import receipt
import run
from test_receipt import png, validate, write_json


@pytest.fixture(scope="module")
def originals(tmp_path_factory):
    from fastapi.testclient import TestClient

    folder = tmp_path_factory.mktemp("originals")
    sha = receipt.git("rev-parse", "HEAD").decode().strip()
    argv = ["run.py", str(folder), "--product-sha", sha, "--tool-sha", sha, "--run-id", "offline"]
    for key in receipt.JOURNEYS:
        argv.extend(("--case", key))
    with patch.object(sys, "argv", argv):
        _, ctx, rows, selected = receipt.arguments()

    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        write_json(folder / "journeys-binding.json", ctx)
        app, _ = run.build_worlds(folder)
        trace = dict(binding=ctx, platform="linux", os_version="offline", headed=False, journeys={})
        with TestClient(app) as client:
            actors = {a["key"]: a for a in client.get("/internal/platform/dev-identities").json()["items"]}
            views = json.loads((folder / "journey-subjects.json").read_bytes())
            assert list(views) == selected, [(k, v.get("failure")) for k, v in app.nodes.items()]
            for i, (key, view) in enumerate(views.items()):
                steps = []
                trace["journeys"][key] = dict(view=view, errors=0, steps=steps)
                actor = actors[view["actor"]]
                for j, (width, phase) in enumerate((w, p) for w in receipt.WIDTHS for p in ("navigate", "reload")):
                    r = client.get(view["path"], headers={"Authorization": actor["authorization"]})
                    r.raise_for_status()
                    http = dict(actor=actor["key"], actor_id=actor["actor_id"], method="GET", path=view["path"],
                                status=r.status_code, correlation=r.headers["x-correlation-id"],
                                etag=r.headers.get("etag"), body=r.json())
                    data = png(width, i * 6 + j)
                    (folder / f"{key}-{width}-{phase}.png").write_bytes(data)
                    steps.append(dict(phase=phase, navigation=phase, entry=view["entry"], http=http,
                                      focus="BUTTON", width=width, height=900, locale="zh-TW", timezone="Asia/Taipei",
                                      brand="Google Chrome", version="123.0.0.0", sha256=receipt.digest(data)))
        world = app.evidence(ctx)
        assert not world["violations"], world["violations"]
        write_json(folder / "journeys-world.json", world)
        write_json(folder / "journeys.json", trace)
        commands = dict.fromkeys((*receipt.SETUP, "journeys"), 0)
        result = receipt.report(folder, ctx, rows, selected, commands)
        return folder, ctx, rows, selected, result


@pytest.fixture
def sample(tmp_path, originals):
    folder, ctx, rows, selected, result = originals
    for path in folder.iterdir():
        (tmp_path / path.name).write_bytes(path.read_bytes())
    return tmp_path, ctx, rows, selected, deepcopy(result)


def test_shared_journeys(sample):
    folder, ctx, rows, selected, data = sample
    report = validate(*sample)
    assert report["coverage"] == "PARTIAL" and report["acceptance"] == "NOT_RUN"
    assert report["journeys"] == {key: "BLOCKED" if key in ("E2E-05", "E2E-07") else "PASS" for key in selected}
    assert receipt.journey_nodes(selected) == list(receipt.NODE_ORDER)
    for case in report["cases"]:
        if case["case_id"] in selected:
            assert [r["name"] for r in case["nodes"]] == list(receipt.JOURNEYS[case["case_id"]])
            assert all(r["exchanges"] and r["result"] == "PASS" for r in case["nodes"])
            assert receipt.CHALLENGES.keys() & set(receipt.JOURNEYS[case["case_id"]])
    assert not receipt.refund_chain(["E2E-05"])
    assert not receipt.journey_nodes(receipt.REFUND_CHAIN)
    assert not receipt.journey_nodes(["S16.2", "S21.2"])
    (folder / "journeys-world.json").unlink()
    with pytest.raises(ValueError, match="missing evidence"):
        validate(*sample)


def reseal(world):
    for key, node in world["nodes"].items():
        node.pop("digest")
        node["digest"] = receipt.canonical([world["binding"], key, node])


@pytest.mark.parametrize("change", [
    "missing", "run", "revision", "tenant", "relation", "event", "duplicate", "lost", "original-key", "stale",
    "denial", "retry", "provider", "authority", "approval", "skipped", "screenshot", "http", "mixed-browser",
])
def test_tamper_rejected_even_with_updated_digests(sample, change):
    folder, ctx, rows, selection, data = sample
    path = folder / "journeys-world.json"
    world = json.loads(path.read_bytes())
    nodes = world["nodes"]
    challenge = nodes["research"]["recovery"]
    exchanges = nodes["research"]["http"]
    start = challenge["start"]
    if change == "missing":
        del nodes["signature"]
    elif change in ("run", "revision", "tenant"):
        field = dict(run="run_id", revision="product_sha", tenant="tenant_id")[change]
        world["binding"][field] = "1" * 40
    elif change == "relation":
        world["ids"]["customer"], world["ids"]["contract"] = world["ids"]["contract"], world["ids"]["customer"]
    elif change == "event":
        world["events"].pop()
    elif change == "duplicate":
        challenge["samples"][-1]["M07.outbox"] += 1
    elif change == "lost":
        del nodes["control"]["recovery"]
    elif change == "original-key":
        exchanges[start+6]["key"] = "another-attempt"
    elif change == "stale":
        exchanges[start+2]["version"] = exchanges[start+4]["version"]
    elif change == "denial":
        exchanges[start+1]["status"] = 200
    elif change == "retry":
        exchanges.pop(start+6)
    elif change == "provider":
        nodes["matching"]["activations"] *= 2
    elif change == "authority":
        exchanges[start+7]["body"] = {}
    elif change == "approval":
        nodes["signature"]["http"] = []
    else:
        path = folder / "journeys.json"
        trace = json.loads(path.read_bytes())
        case = trace["journeys"]["E2E-03"]
        if change == "skipped":
            case["skipped"] = True
        elif change == "screenshot":
            (folder / "E2E-03-1440-reload.png").unlink()
        elif change == "http":
            case["steps"][1]["http"]["body"]["id"] = world["ids"]["customer"]
        else:
            trace["binding"]["run_id"] = "foreign"
        write_json(path, trace)
    reseal(world)
    write_json(folder / "journeys-world.json", world)
    with pytest.raises(ValueError):
        receipt.report(folder, ctx, rows, selection, data["commands"])
    with pytest.raises(ValueError):
        validate(*sample)


def test_product_failure_keeps_http_and_does_not_promote(sample):
    folder, ctx, rows, selected, data = sample
    path = folder / "journeys-world.json"
    world = json.loads(path.read_bytes())
    node = world["nodes"]["service"]
    node["http"][node["recovery"]["start"]+1]["status"] = 200
    reseal(world)
    world["violations"] = receipt.journey_checks(ctx, world)
    write_json(path, world)
    report = receipt.report(folder, ctx, rows, selected, data["commands"])
    assert validate(folder, ctx, rows, selected, report)["journeys"]["E2E-04"] == "FAIL"
    assert report["exit_code"] == 1
    report["journeys"]["E2E-04"] = "PASS"
    with pytest.raises(ValueError):
        validate(folder, ctx, rows, selected, report)


@pytest.mark.parametrize("error,expected", [("interaction", "FAIL"), ("timeout", "BLOCKED")])
def test_browser_interrupted(sample, error, expected):
    folder, ctx, rows, selected, data = sample
    path = folder / "journeys.json"
    trace = json.loads(path.read_bytes())
    trace["journeys"]["E2E-02"].update(failure=error, steps=[])
    write_json(path, trace)
    report = receipt.report(folder, ctx, rows, selected, dict(data["commands"], journeys=1))
    assert validate(folder, ctx, rows, selected, report)["journeys"]["E2E-02"] == expected
