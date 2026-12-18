"""S02.1 socket-free product HTTP checks. UI and PNG examples are format inputs only."""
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


SCREEN = "S02.1"
ENTRY = "/admin/?as=product-operator#/catalog"
BASE = "/api/v1/catalog/portfolios"
IMAGES = ("list", "initial", "switch", "refresh", "reload", "denied")
COMMANDS = dict.fromkeys((*receipt.SETUP, "catalog"), 0)
image = cache(png)


def exercise(client, actors, world, width):
    def get(key, path):
        return client.get(path, headers={"Authorization": actors[key]["authorization"]})

    def counters():
        status = get("platform-admin", "/internal/platform/world").json()
        assert status["tenant_id"] == receipt.TENANT
        return dict(outbox=len(get("platform-admin", "/internal/platform/outbox").json()["items"]),
                    relayed_events=status["relayed_events"], pending_retries=len(status["pending_retries"]),
                    assets=len(status["assets"]))

    steps = []

    def read(actor, path):
        response = get(actor, path)
        assert response.status_code == (403 if actor == "sales" else 200)
        body = response.json()
        steps.append(dict(actor=actor, actor_id=actors[actor]["actor_id"], method=response.request.method,
                          path=response.request.url.path, status=response.status_code, body=body,
                          etag=response.headers.get("etag"), correlation=response.headers["x-correlation-id"]))
        return body

    before = counters()
    prior = world.repository.snapshot()
    started = datetime.now(UTC).isoformat()
    for phase, index in (("initial", 0), ("switch", 1), ("refresh", 1), ("reload", 0)):
        if phase != "switch":
            items = read("product-operator", BASE)["items"]
            assert [(r["snapshot_version"], r["version"], r["description_version"]) for r in items] == [
                (7, 1, "description-v17"), (4, 1, "description-v14")]
            models = [dict(model=f'{r["portfolio_name"]}{r["strategy_category"]} · {r["market"]} · {r["portfolio_ref"]}',
                           versions=f'v{r["snapshot_version"]}／目前未上架') for r in items]
            steps.append(dict(phase=phase, entry=ENTRY, models=models, pressed=["false", "false"], cleared=True))
        detail = read("product-operator", BASE + "/" + items[index]["id"])
        assert detail == items[index] and steps[-1]["etag"] == '"1"' and detail["reviews"] == []
        record = prior.records[receipt.TENANT, detail["id"]]
        assert detail["source_snapshot_sha256"] == record.source_snapshot_sha256
        assert detail["source_refs"] == {k: record.snapshot[k]["source_ref"] for k in receipt.CATALOG_REFS}
        steps.append(dict(phase=phase, fields=receipt.catalog_fields(detail), description=detail["client_description"],
                          pressed=["false", "true"] if index else ["true", "false"]))
    assert world.repository.snapshot() == prior
    forbidden = read("sales", BASE)
    refused = read("sales", BASE + "/" + items[0]["id"])
    for body in forbidden, refused:
        assert body["code"] == "forbidden" and all(row["portfolio_ref"] not in str(body) for row in items)
    steps.append(dict(cleared=True, message="沒有此型錄工作區權限。 追蹤碼：" + forbidden["correlation_id"]))
    after = counters()
    snapshot = world.repository.snapshot()
    assert before == after and snapshot.records == prior.records and snapshot.idempotency == prior.idempotency
    assert snapshot.outbox == prior.outbox and len(snapshot.audit_events) == len(prior.audit_events) + 2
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
    directory = tmp_path_factory.mktemp("catalog")
    write_json(directory / "catalog-binding.json", context)
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        app, worlds = run.build_worlds(directory)
        assert worlds.keys() == {"catalog"}
        world = worlds["catalog"]
        with TestClient(app) as client:
            roster = client.get("/internal/platform/dev-identities").json()
            actors = {row["key"]: row for row in roster["items"]}
            assert roster["tenant_id"] == receipt.TENANT
            assert actors["product-operator"]["roles"] == ["product_operator"]
            assert actors["sales"]["roles"] == ["sales"] and actors["sales"]["actor_type"] == "human"
            store = app.state.runtime.store
            prior = deepcopy(store._receipts), store.audits(), store.outbox()
            checks = [exercise(client, actors, world, w) for w in receipt.WIDTHS]
            assert prior == (store._receipts, store.audits(), store.outbox())
        originals = world.evidence(context)
        trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                     headed=False, checks=checks, result="PASS")
        assert all(a["authorization"] not in json.dumps([originals, trace]) for a in actors.values())
    return context, rows, trace, originals


def artifacts(folder, trace, world=None):
    write_json(folder / "catalog.json", trace)
    if world is not None:
        write_json(folder / "catalog-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(check["screenshots"]):
            (folder / f"catalog-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


def test_catalog_real_http_and_browser_comparison(tmp_path, observations):
    context, rows, trace, world = observations
    artifacts(tmp_path, trace, world)
    report = receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
    assert validate(tmp_path, context, rows, [SCREEN], report)["result"] == "PARTIAL"
    assert report["totals"] == dict(PASS=1, FAIL=0, BLOCKED=0, NOT_RUN=354)
    module = (receipt.HERE / "catalog.mjs").as_uri()
    script = f'''import {{ assertCatalog }} from "{module}";
        import {{ readFileSync }} from "node:fs";
        import assert from "node:assert/strict";
        const s = JSON.parse(readFileSync(0, "utf8"));
        for (const [row, i] of [[0, 2], [1, 4], [1, 8], [0, 12]]) {{
          const compare = () => assertCatalog(s[0].body.items[row], s[i], s[i+1]);
          compare();
          s[i+1].fields["來源快照版本"] = "v1";
          assert.throws(compare, /different source display/);
          s[i].body.description_version = "stale";
          assert.throws(compare, /different staff detail/);
        }}'''
    subprocess.run(["node", "--input-type=module", "-e", script], check=True,
                   input=json.dumps(trace["checks"][0]["steps"]).encode())


@pytest.mark.parametrize("index", range(17))
def test_missing_catalog_step(tmp_path, observations, index):
    context, rows, trace, world = observations
    trace = deepcopy(trace)
    trace["checks"][1]["steps"].pop(index)
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError, match="missing catalog assertions"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("field", ["模型", "法人", "Pool", "Agent", "策略類別", "市場", "目前版本", "來源快照版本",
                                   "來源快照 SHA-256", "說明版本", "風險揭露版本", "風險等級",
                                   "法人來源引用", "模型來源引用", "Agent來源引用", "Pool來源引用",
                                   "風險快照來源引用", "績效快照來源引用"])
def test_reject_stale_selection(tmp_path, observations, field):
    context, rows, trace, world = observations
    trace = deepcopy(trace)
    steps = trace["checks"][0]["steps"]
    steps[5]["fields"][field] = steps[3]["fields"][field] + " (stale)"
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError, match="wrong catalog display"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("fault", [
    "run", "tool", "product", "selection", "world", "entry", "width", "trace_missing", "world_missing",
    "png_missing", "png_reuse", "omitted_image", "duplicate", "replay", "old_list", "wrong_actor", "list",
    "detail", "etag", "digest", "source", "description", "pressed", "reload", "denied", "leak", "clear",
    "review", "request", "external", "asset", "event", "state", "audit", "missing_denial", "no_ingest",
])
def test_reject_catalog_evidence(tmp_path, observations, fault):
    context, rows, original, originals = observations
    trace, world = deepcopy(original), deepcopy(originals)
    check = trace["checks"][-1]
    steps = check["steps"]
    if fault == "run":
        trace["binding"]["run_id"] = "foreign"
    elif fault == "tool":
        world["binding"]["tool_sha"] = "0" * 40
    elif fault == "product":
        trace["binding"]["product_sha"] = "0" * 40
    elif fault == "selection":
        world["binding"]["selected"].append("S02.2")
    elif fault == "world":
        world["binding"]["run_id"] = "foreign"
    elif fault == "entry":
        trace["entry"] = "/admin/#/catalog"
    elif fault == "width":
        trace["checks"].pop()
    elif fault == "omitted_image":
        del check["screenshots"]["denied"]
    elif fault == "duplicate":
        steps[5] = steps[3]
    elif fault == "replay":
        steps[12] = steps[2]
    elif fault == "old_list":
        steps[10]["body"]["as_of"] = steps[0]["body"]["as_of"]
    elif fault == "wrong_actor":
        steps[0]["actor_id"] = receipt.CATALOG_SALES
    elif fault == "list":
        steps[6]["body"]["items"][1]["snapshot_version"] = 1
    elif fault == "detail":
        steps[4]["body"]["description_version"] = "description-v17"
    elif fault == "etag":
        steps[12]["etag"] = '"7"'
    elif fault == "digest":
        world["originals"][0]["body"]["source_snapshot_sha256"] = "f" * 64
    elif fault == "source":
        world["originals"][0]["source"]["performance_snapshot"]["return_bps"] += 1
    elif fault == "description":
        steps[5]["description"] = steps[3]["description"]
    elif fault == "pressed":
        steps[5]["pressed"] = ["true", "true"]
    elif fault == "reload":
        steps[11]["cleared"] = False
    elif fault == "denied":
        steps[14]["status"] = 200
    elif fault == "leak":
        steps[15]["body"]["model"] = steps[2]["body"]["portfolio_ref"]
    elif fault == "clear":
        steps[16]["cleared"] = False
    elif fault == "review":
        world["after"]["commands"].append("review_portfolio_catalog")
    elif fault == "request":
        check["write_requests"] = 1
    elif fault == "external":
        check["external_requests"] = 1
    elif fault == "asset":
        check["after"]["assets"] += 1
    elif fault == "event":
        world["after"]["events"].append("portfolio.catalog_reviewed")
    elif fault == "state":
        world["unchanged"] = False
    elif fault == "audit":
        world["audits"][1]["actor"] = receipt.CATALOG_OPERATOR
    elif fault == "missing_denial":
        world["audits"].pop()
    elif fault == "no_ingest":
        world["originals"].pop()
    artifacts(tmp_path, trace, world)
    if fault.endswith("_missing"):
        name = {"trace_missing": "catalog.json", "world_missing": "catalog-world.json",
                "png_missing": "catalog-switch-1600.png"}[fault]
        (tmp_path / name).unlink()
    if fault == "png_reuse":
        (tmp_path / "catalog-switch-1600.png").write_bytes(image(1600, 1))
        check["screenshots"]["switch"] = check["screenshots"]["initial"]
        write_json(tmp_path / "catalog.json", trace)
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("outcome", ["partial", "failure", "missing"])
def test_catalog_dispatch_and_cli(tmp_path, monkeypatch, observations, outcome):
    """Keep real CLI selection, runner and verifier. Stand in only for build, listener and browser."""
    context, rows, original, world = observations
    head = context["tool_sha"]
    folder = tmp_path / "output"
    args = [str(folder), "--product-sha", head, "--tool-sha", head, "--run-id", "offline", "--case", SCREEN]
    invoke = subprocess.run

    @contextmanager
    def fixture(repo, env, commands):
        assert receipt.decode((repo / "catalog-binding.json").read_bytes()) == context
        assert list(repo.glob('*-binding.json')) == [repo / 'catalog-binding.json']
        yield "offline"
        if outcome != "missing":
            write_json(repo / "catalog-world.json", world)
        commands["fixture"] = 0

    def dispatch(command, **kwargs):
        if command[0] != "node":
            return invoke(command, **kwargs)
        assert command == ["node", receipt.HERE / "catalog.mjs", "offline", folder]
        assert receipt.decode(kwargs["input"]) == dict(binding=context, entry=ENTRY, widths=receipt.WIDTHS)
        trace = deepcopy(original)
        if outcome == "failure":
            trace["result"] = "FAIL"
            trace["checks"][1].update(result="FAIL", stage="reload", failure="interaction",
                                      screenshots={"failure": receipt.digest(image(1440, 0))})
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
    assert row["test_id"] == "catalog.mjs::catalog" and row["entry"] == ENTRY
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert invoke(verify).returncode == code
    if code == 1:
        assert row["reason"] == "1440 reload interaction" and "catalog-failure-1440.png" in row["evidence"]
    if code == 0:
        assert len(row["evidence"]) == 2 + len(IMAGES) * len(receipt.WIDTHS)
        assert invoke([*verify, "--require-full"]).returncode == 2
        for change in (dict(executed=0), dict(skipped=1), dict(evidence={})):
            with pytest.raises(ValueError, match="receipt differs"):
                validate(folder, context, rows, [SCREEN], dict(report, cases=[
                    dict(case, **change) if case is row else case for case in report["cases"]
                ]))
        (folder / "receipt.json").write_bytes(raw)
        (folder / "catalog-world.json").unlink()
        assert invoke(verify).returncode == 2
