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
