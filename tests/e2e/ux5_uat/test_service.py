"""S14.2 socket-free M13 reads. Offline images and display examples confer no UAT credit."""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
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
# Judged case by case. M14 holds one refund, opened for the second case and still waiting for its checker.
BLOCKS = {"合成客服受理": "notice_required", "帳單與服務期間": "refund_outcome_pending"}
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


@cache
def walked():
    """S14.1 to S14.3 through the mounted App and the real composed API, without a listener or a browser.

    Words, buttons, commands and stored results are real. Images are blank and there is no layout, so this is no UAT credit."""
    from fastapi.testclient import TestClient

    with offline():
        flow = run.ServiceFlow()
        client = TestClient(flow)
        with subprocess.Popen(["node", "apps/admin/tests/service-flow-dom.mjs"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              cwd=receipt.ROOT, text=True, encoding="utf-8") as page:
            trace = None
            for line in page.stdout:
                request = json.loads(line)
                if "trace" in request:
                    trace = request["trace"]
                    break
                answer = client.request(request["method"], request["path"], content=request["body"],
                                        headers={**request["headers"], "host": request["host"]})
                headers = {k: v for k, v in answer.headers.items() if k != "content-length"}
                page.stdin.write(json.dumps(dict(id=request["id"], status=answer.status_code, body=answer.text, headers=headers)) + "\n")
                page.stdin.flush()
        assert page.returncode == 0 and trace
    for i, shot in enumerate(trace["shots"]):
        shot["image"] = receipt.digest(image(1440, 10 + i))
    return trace, json.loads(json.dumps(flow.evidence()))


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
                body = current.json()
                assert current.status_code == 200 and body.pop("context") and body == row
                assert current.headers["etag"] == f'"{row["version"]}"'
                assert current.headers["x-service-closure-block"] == BLOCKS[row["subject"]]
                refused = client.get(path, headers=qa.auth("sales"))
                assert refused.status_code == 403 and refused.json()["code"] == "forbidden"
        # The refund names the second case. The first shares its customer and contract, and is not held.
        asked, answered = world.cases
        source = world.source
        refund, = source["originals"]["refunds"]
        assert (refund["case_id"], refund["customer_id"], refund["contract_id"], refund["original_payment_id"], refund["status"]) == (
            answered["id"], source["customer"], source["contract"], source["payment"], "approval_pending")
        assert asked["customer_id"] == answered["customer_id"] == source["customer"]
        assert (asked["linked_contract_id"], answered["linked_contract_id"]) == (source["contract"], None)
        result = world.evidence({})
        assert result["unchanged"] and result["before"] == result["after"]
        assert len(result["http"]) == 5 and len(result["audits"]) == 3


@pytest.mark.parametrize("case,status,unchanged", [
    (None, "reconciliation_required", True), (0, "approval_pending", False), (1, "approval_pending", False), ("held", "closed", False),
])
def test_refund_changes_that_concern_the_cases(case, status, unchanged):
    """In --all, S16.2 opens a refund for the same customer and payment without a case. Only a case's own refund counts."""
    from fastapi.testclient import TestClient

    with offline():
        from qa import test_ux_v4_service as qa

        world = run.ServiceWorld(*run.seeded_workbench())
        with TestClient(world) as client:
            assert client.get(QUEUE, headers=qa.auth(qa.AGENT)).status_code == 200
        assert world.evidence({})["unchanged"] is True

        def change(owner):
            held, = owner.refunds.values()
            if case == "held":
                held.status = status
            else:
                owner.refunds["other"] = replace(held, id="other", status=status,
                                                 case_id=None if case is None else world.cases[case]["id"])

        world.owners["M14"].atomic(change)
        assert world.evidence({})["unchanged"] is unchanged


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
                listed = {key: value for key, value in http["detail"]["body"].items() if key != "context"}
                assert listed == row and "context" in http["detail"]["body"]
                assert http["detail"]["etag"] == f'"{row["version"]}"'
                assert http["detail"]["block"] == BLOCKS[row["subject"]]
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
    visit("denied-work", other, "work", "目前身分無權查看此案件，或案件不存在。")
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
            bootstrap = {path: client.get(path).json() for path in ("/health/ready", "/internal/platform/dev-identities")}
            # Replay only the two synthetic roles, using persona keys as in-process markers.
            bootstrap["/internal/platform/dev-identities"]["items"] = [
                dict(actors[k], authorization=k) for k in ("service-agent", "sales")]
            assert actors["service-agent"]["roles"] == ["service_agent"]
            assert actors["sales"]["roles"] == ["sales"] and actors["sales"]["actor_type"] == "human"
            checks = [exercise(client, actors, world, w) for w in receipt.WIDTHS]
        walk, stored = walked()
        originals = dict(world.evidence(context), flow=stored)
        trace = dict(binding=context, entry=ENTRY, platform="linux", os_version="offline",
                     headed=False, checks=checks, result="PASS", flow=walk)
        serialized = json.dumps([originals, trace])
        assert all(a["authorization"] not in serialized for a in actors.values())
    return context, rows, trace, originals, bootstrap


def artifacts(folder, trace, world=None):
    # test_runner replays only the reads. It borrows the same offline walk.
    if "flow" not in trace:
        trace["flow"], stored = deepcopy(walked())
        if world is not None:
            world["flow"] = stored
    if trace["flow"]:
        for i, shot in enumerate(trace["flow"]["shots"]):
            (folder / f"service-{shot['name']}-1440.png").write_bytes(image(1440, 10 + i))
    write_json(folder / "service.json", trace)
    if world is not None:
        write_json(folder / "service-world.json", world)
    for check in trace["checks"]:
        for i, state in enumerate(check["screenshots"]):
            (folder / f"service-{state}-{check['width']}.png").write_bytes(image(check["width"], i))


def test_service_originals_and_browser_assertions(tmp_path, observations):
    context, rows, trace, world, _ = observations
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


@pytest.mark.parametrize("index", range(11))
def test_missing_service_step(tmp_path, observations, index):
    context, rows, original, world, _ = observations
    trace = deepcopy(original)
    trace["checks"][1]["steps"].pop(index)
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError, match="missing service assertion"):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("fault", [
    "product_sha", "tool_sha", "run_id", "world_binding", "entry", "selection", "wrong_width", "missing_width",
    "missing_world", "missing_trace", "missing_png", "reuse_png", "stale_png", "missing_original", "server_time",
    "wrong_digest", "missing_detail", "replay", "actor", "method", "etag", "wrong_case", "version", "fixture",
    "queue", "queue_code", "header_code", "note_code", "draft_code", "approval_code", "dispatch_code",
    "route", "work_version", "history_version", "header", "contract", "notes", "dispatch",
    "mixed_note", "mixed_response", "wrong_approval", "delivered", "allowed", "leak", "controls",
    "write", "external", "outbox", "resolution", "interaction", "notification", "state", "audit", "skip",
])
def test_reject_service_evidence(tmp_path, observations, fault):
    context, rows, original, source, _ = observations
    trace, world = deepcopy((original, source))
    check = trace["checks"][1]
    steps = check["steps"]
    detail = steps[2]["http"]["detail"]
    dispatch = steps[5]["http"]["responses"]
    denied = steps[9]["http"]["detail"]
    # For semantic faults also recompute the server digest, so these cases
    # exercise independent reconstruction even with matching file hashes.
    if fault in {"product_sha", "tool_sha", "run_id"}:
        trace["binding"][fault] = "b" * 40
    elif fault == "world_binding":
        world["binding"] = dict(context, run_id="other")
    elif fault == "entry":
        trace["entry"] = ENTRY + "/other"
    elif fault == "selection":
        trace["binding"]["selected"] = ["S00.1"]
    elif fault == "wrong_width":
        check["width"] = 1280
    elif fault == "missing_width":
        trace["checks"].pop()
    elif fault == "missing_original":
        world["http"].pop()
    elif fault == "server_time":
        world["http"][0]["at"] = check["finished"]
    elif fault == "wrong_digest":
        world["http"][0]["sha256"] = "0" * 64
    elif fault == "missing_detail":
        del steps[7]["http"]["detail"]
    elif fault == "replay":
        steps[7]["http"]["detail"] = steps[5]["http"]["detail"]
    elif fault == "actor":
        detail["actor_id"] = denied["actor_id"]
    elif fault == "method":
        detail["method"] = "POST"
    elif fault == "etag":
        detail["etag"] = '"1"'
    elif fault == "wrong_case":
        detail["body"] = steps[5]["http"]["detail"]["body"]
    elif fault == "version":
        detail["body"]["version"] += 1
    elif fault == "fixture":
        world["cases"][0]["version"] = 1
    elif fault == "queue":
        steps[0]["cells"][0] = steps[3]["cells"][0]
    # A screen that shows the stored code instead of its wording, as staff saw before.
    elif fault == "queue_code":
        steps[0]["cells"][1] = "web"
    elif fault == "header_code":
        steps[2]["header"][1] = f'{world["cases"][0]["id"]} · new · normal'
    elif fault == "note_code":
        steps[2]["notes"][0] = steps[2]["notes"][0].replace("網站 · 內部筆記", "web · internal")
    elif fault == "draft_code":
        steps[5]["responses"][1] = "狀態：drafted"
    elif fault == "approval_code":
        steps[5]["responses"][3] = "approve · human_reviewed"
    elif fault == "dispatch_code":
        steps[5]["responses"][-1] = "送達狀態：accepted"
    elif fault == "route":
        steps[5]["entry"] = steps[2]["entry"]
    elif fault == "work_version":
        steps[1]["version"] = "案件版本 v1"
    elif fault == "history_version":
        steps[7]["version"] = "案件版本 v1"
    elif fault == "header":
        steps[7]["header"] = steps[2]["header"]
    elif fault == "contract":
        steps[5]["refs"] = steps[2]["refs"]
    elif fault == "notes":
        steps[7]["notes"] = steps[2]["notes"]
    elif fault == "dispatch":
        steps[5]["responses"][-1] = "送達狀態：已送達"
    elif fault == "mixed_note":
        steps[2]["http"]["interactions"]["body"]["items"][0]["case_id"] = world["cases"][1]["id"]
    elif fault == "mixed_response":
        dispatch["body"]["items"][-1]["response"]["case_id"] = world["cases"][0]["id"]
    elif fault == "wrong_approval":
        dispatch["body"]["items"][1]["approval"]["draft_id"] = world["cases"][0]["id"]
    elif fault == "delivered":
        dispatch["body"]["items"][-1]["response"]["state"] = "delivered"
    elif fault == "allowed":
        denied["status"] = 200
    elif fault == "leak":
        denied["body"]["case"] = world["cases"][1]
    elif fault == "controls":
        steps[2]["close_disabled"] = False
    elif fault == "write":
        check["write_requests"] = 1
    elif fault == "external":
        check["external_requests"] = 1
    elif fault == "outbox":
        check["after"]["outbox"] += 1
    elif fault in ("resolution", "interaction", "notification"):
        world["after"][{"resolution": "resolutions", "interaction": "interactions", "notification": "attempts"}[fault]] += 1
    elif fault == "state":
        world["unchanged"] = False
    elif fault == "audit":
        world["audits"].pop()
    elif fault == "skip":
        check["result"] = "SKIPPED"
    else:
        assert fault in ("missing_world", "missing_trace", "missing_png", "reuse_png", "stale_png")
    by_id = {o["correlation"]: o for o in world["http"]}
    for step in steps:
        for item in step["http"].values():
            by_id[item["correlation"]]["sha256"] = receipt.service_digest(item)
    artifacts(tmp_path, trace, world)
    if fault in ("missing_world", "missing_trace", "missing_png"):
        name = {"missing_world": "service-world.json", "missing_trace": "service.json",
                "missing_png": "service-reload-1440.png"}[fault]
        (tmp_path / name).unlink()
    if fault in ("reuse_png", "stale_png"):
        (tmp_path / "service-reload-1440.png").write_bytes(image(1440, 1))
        if fault == "reuse_png":
            check["screenshots"]["reload"] = check["screenshots"]["initial"]
            write_json(tmp_path / "service.json", trace)
    with pytest.raises(ValueError):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


CONTEXT = ("description", "original_content_asset_id", "events", "resolutions", "progress", "contract", "payment", "refund",
           "delivery", "research", "related_cases", "work_sessions", "activity")
ORIGINALS, HEADERS = "service detail differs from the originals", "wrong service HTTP identity"
# Steps that read each case's detail: the first case, then the second one before and after a reload.
DETAILS = ((1, 2), (4, 5, 6, 7))


@pytest.mark.parametrize("fault,reason", [
    *((f"{case}:{key}", ORIGINALS) for case in (0, 1) for key in ("missing", "extra", "detail", *CONTEXT)),
    ("swapped_contexts", ORIGINALS), ("0:block", HEADERS), ("1:block", HEADERS), ("0:no_block", HEADERS),
    ("1:no_block", HEADERS), ("swapped_blocks", HEADERS), ("queue_context", "service detail differs"),
    ("refund_moved", "wrong original refund"), ("refund_settled", "wrong original refund"),
    ("words", "wrong original service case"), ("next_step", "wrong original service events"),
])
def test_reject_service_context(tmp_path, observations, fault, reason):
    """Hashes are recomputed, so only the comparison with the owners' records can refuse these."""
    context, rows, original, source, _ = observations
    trace, world = deepcopy((original, source))
    steps, originals = trace["checks"][1]["steps"], world["source"]["originals"]
    details = [[steps[i]["http"]["detail"] for i in group] for group in DETAILS]
    case, _, key = fault.partition(":")
    if key:
        for item in details[int(case)]:
            body = item["body"]
            if key in ("block", "no_block"):
                item["block"] = None if key == "no_block" else BLOCKS[world["cases"][1 - int(case)]["subject"]]
            elif key == "missing":
                del body["context"]
            elif key == "extra":
                body["context"]["reviewed"] = True
            elif key == "detail":
                body["priority"] = "urgent"
            else:
                body["context"][key] = [] if body["context"][key] is None else None
    elif fault in ("swapped_contexts", "swapped_blocks"):
        first, second = (deepcopy(group[0]) for group in details)
        for group, other in zip(details, (second, first)):
            for item in group:
                if fault == "swapped_blocks":
                    item["block"] = other["block"]
                else:
                    item["body"]["context"] = other["body"]["context"]
    elif fault == "queue_context":
        world["cases"][0]["context"] = details[0][0]["body"]["context"]
        for check in trace["checks"]:
            for index in (0, 3):
                for row in check["steps"][index]["http"]["queue"]["body"]["items"]:
                    if row["id"] == world["cases"][0]["id"]:
                        row["context"] = world["cases"][0]["context"]
    elif fault == "refund_moved":
        originals["refunds"][0]["case_id"] = world["cases"][0]["id"]
    elif fault == "refund_settled":
        originals["refunds"][0]["status"] = "closed"
    elif fault == "words":
        next(r for r in originals["cases"] if r["id"] == world["cases"][1]["id"])["description"] = "其他問題"
    else:
        assert fault == "next_step"
        originals["events"][0]["next_step"] = "已約定"
    by_id = {o["correlation"]: o for o in world["http"]}
    for check in trace["checks"]:
        for step in check["steps"]:
            for item in step["http"].values():
                by_id[item["correlation"]]["sha256"] = receipt.service_digest(item)
    artifacts(tmp_path, trace, world)
    with pytest.raises(ValueError, match=reason):
        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


def refuse_flow(folder, observations, reason, change):
    context, rows, original, source, _ = observations
    trace, world = deepcopy((original, source))
    after = change(trace, world)
    artifacts(folder, trace, world)
    if after:
        after(folder)
    with pytest.raises(ValueError, match=reason):
        receipt.report(folder, context, rows, [SCREEN], COMMANDS)


@pytest.mark.parametrize("index", range(len(receipt.SERVICE_FLOW)), ids=[row[0] for row in receipt.SERVICE_FLOW])
def test_reject_flow_screen(tmp_path, observations, index):
    """Every screen is refused without each of its words, with a forbidden one, or with a control it must keep off."""
    name, *_, shown, hidden, off = receipt.SERVICE_FLOW[index]

    def lose(words):
        def change(trace, world):
            shot = trace["flow"]["shots"][index]
            shot["text"] = shot["text"].replace(words, "")
        return change

    def add(words):
        return lambda trace, world: trace["flow"]["shots"][index].update(text=trace["flow"]["shots"][index]["text"] + words)

    def press(label):
        def change(trace, world):
            shot = trace["flow"]["shots"][index]
            shot.update(enabled=[*shot["enabled"], label], disabled=[x for x in shot["disabled"] if x != label])
        return change

    faults = [*((lose(w), "words") for w in shown), *((add(w), "words") for w in hidden), *((press(b), "controls") for b in off)]
    assert faults
    for i, (change, reason) in enumerate(faults):
        folder = tmp_path / str(i)
        folder.mkdir()
        refuse_flow(folder, observations, f"wrong {name} {reason}", change)


FLOW_FAULTS = {
    "absent": ("missing service flow", lambda t, w: t.update(flow=None)),
    "no_server_copy": ("missing service flow", lambda t, w: w.pop("flow")),
    "failed_but_passed": ("browser exit mismatch", lambda t, w: t["flow"].update(result="FAIL", stage="closed", failure="timeout")),
    "width": ("invalid service flow", lambda t, w: t["flow"].update(width=1280)),
    "external": ("invalid service flow", lambda t, w: t["flow"].update(external_requests=1)),
    "screen_missing": ("missing service flow screen", lambda t, w: t["flow"]["shots"].pop(10)),
    "screen_swapped": ("missing service flow screen", lambda t, w: t["flow"]["shots"].insert(0, t["flow"]["shots"].pop(1))),
    "actor": ("wrong case-unknown entry", lambda t, w: t["flow"]["shots"][9].update(actor="service-agent")),
    "other_case": ("wrong closed entry", lambda t, w: t["flow"]["shots"][21].update(entry=t["flow"]["shots"][23]["entry"])),
    "too_wide": ("wider than the window", lambda t, w: t["flow"]["shots"][0].update(overflow=12)),
    "covered": ("close-time covers a neighbouring field", lambda t, w: t["flow"]["shots"][17].update(covered=["source"])),
    "reused_image": ("wrong schedule-outage screenshot",
                     lambda t, w: t["flow"]["shots"][1].update(image=t["flow"]["shots"][0]["image"])),
    "missing_image": ("missing evidence service-closed-1440.png",
                      lambda t, w: lambda folder: (folder / "service-closed-1440.png").unlink()),
    "never_interrupted": ("missing service interruption", lambda t, w: t["flow"]["faults"].pop()),
    "asked_again": ("missing service interruption", lambda t, w: t["flow"].update(confirms=3)),
    "write_missing": ("wrong service flow writes", lambda t, w: w["flow"]["http"].pop()),
    "booked_twice": ("wrong service flow write", lambda t, w: w["flow"]["http"][1].update(replayed=False)),
    "new_key": ("wrong service flow replay", lambda t, w: w["flow"]["http"][1].update(key="other")),
    "conflict_accepted": ("wrong service flow write", lambda t, w: w["flow"]["http"][6].update(status=200)),
    "conflict_not_stale": ("wrong service flow conflict", lambda t, w: w["flow"]["http"][6].update(etag='"3"')),
    "stale_write": ("wrong service flow write", lambda t, w: w["flow"]["http"][0].update(at=t["checks"][0]["started"])),
    "write_actor": ("wrong service flow write", lambda t, w: w["flow"]["http"][4].update(actor="service-agent")),
    "wrong_target": ("wrong service flow write", lambda t, w: w["flow"]["http"][9].update(path=w["flow"]["http"][11]["path"])),
    "wrong_endpoint": ("wrong service flow write", lambda t, w: w["flow"]["http"][9].update(path=w["flow"]["http"][10]["path"])),
    "wrong_correction": ("wrong service flow write", lambda t, w: w["flow"]["http"][8].update(
        path=w["flow"]["http"][7]["path"] + "/missing/corrections")),
    "missing_source": ("wrong service time records", lambda t, w: w["flow"].pop("time_records")),
    "wrong_source": ("wrong service time records", lambda t, w: w["flow"]["time_records"][1].__setitem__(1, None)),
    "reused_source": ("wrong service time records", lambda t, w: w["flow"]["time_records"][1].__setitem__(
        0, w["flow"]["time_records"][0][0])),
    "other_fulfillment": ("wrong service flow write", lambda t, w: w["flow"]["http"][8].update(
        path=w["flow"]["http"][7]["path"] + "/a1b2c3d4-2322-4123-a777-949449309067/corrections")),
    "wrong_version": ("wrong service flow write", lambda t, w: w["flow"]["http"][4].update(etag='"3"')),
    "reverse_write": ("wrong service flow write", lambda t, w: w["flow"]["http"][10].update(at=w["flow"]["http"][8]["at"])),
    "naive_write": ("wrong service flow write", lambda t, w: w["flow"]["http"][4].update(
        at=datetime.fromisoformat(w["flow"]["http"][4]["at"]).replace(tzinfo=None).isoformat())),
    "naive_start": ("invalid service flow", lambda t, w: t["flow"].update(started=t["flow"]["started"].removesuffix("Z"))),
    "due_moved": ("wrong service flow outcome", lambda t, w: w["flow"]["reviews"]["invited"].update(due_kept=False)),
    "second_duty": ("wrong service flow outcome", lambda t, w: w["flow"]["reviews"]["review"].update(cases=2)),
    "counted_as_done": ("wrong service flow outcome", lambda t, w: w["flow"]["reviews"]["invited"].update(fulfillments=1)),
    "wrong_consent": ("wrong service flow outcome", lambda t, w: w["flow"]["cases"]["follow"].update(consent_matches=False)),
    "sale": ("wrong service flow outcome", lambda t, w: w["flow"]["cases"]["activity"].update(sales_unchanged=False)),
    "stale_tab_saved": ("wrong service flow outcome", lambda t, w: w["flow"]["cases"]["handed"]["progress"].append("不應覆寫")),
    "refund_closed": ("wrong service flow outcome", lambda t, w: w["flow"]["cases"]["refund"].update(refund="closed")),
    "closed_twice": ("wrong service flow outcome", lambda t, w: w["flow"]["cases"]["done"]["resolutions"].append("resolved")),
    "time_overwritten": ("wrong service flow outcome", lambda t, w: w["flow"]["cases"]["done"]["minutes"][0].__setitem__(1, 15)),
    "correction_lost": ("wrong service flow outcome", lambda t, w: w["flow"]["cases"]["done"]["minutes"].pop()),
    "correction_refused": ("wrong service flow write", lambda t, w: w["flow"]["http"][8].update(status=403)),
}


@pytest.mark.parametrize("fault", FLOW_FAULTS)
def test_reject_flow_evidence(tmp_path, observations, fault):
    reason, change = FLOW_FAULTS[fault]
    refuse_flow(tmp_path, observations, reason, lambda trace, world: after if callable(after := change(trace, world)) else None)


@pytest.mark.parametrize("index", range(len(receipt.SERVICE_WRITES)))
def test_reject_flow_write(tmp_path, observations, index):
    """Every write is bound to its whole path, its version and its place in time, not only the rows named above."""
    def alter(change):
        return lambda trace, world: change(world["flow"]["http"][index], trace["flow"], world["flow"])

    def early(row, flow, world):
        before = world["http"][index - 1]["at"] if index else flow["started"]
        row["at"] = (datetime.fromisoformat(before) - timedelta(microseconds=1)).isoformat()

    faults = dict(
        endpoint=lambda row, *_: row.update(path=row["path"].rpartition("/")[0] + "/other"),
        longer=lambda row, *_: row.update(path=row["path"] + "/other"),
        target=lambda row, _, world: row.update(path=row["path"].replace(row["path"].split("/")[4], world["ids"]["desk"]["served"])),
        version=lambda row, *_: row.update(etag=f'"{int(row["etag"].strip(chr(34))) + 1}"'),
        early=early,
        naive=lambda row, *_: row.update(at=datetime.fromisoformat(row["at"]).replace(tzinfo=None).isoformat()),
    )
    if receipt.SERVICE_WRITES[index][4] is None:
        faults["target"] = lambda row, *_: row.update(path=row["path"] + "/unexpected-id")
        faults["version"] = lambda row, *_: row.update(etag='"1"')
    for name, change in faults.items():
        folder = tmp_path / name
        folder.mkdir()
        # The refused write and the one it conflicts with are compared with each other first.
        conflict = name == "version" and index in (5, 6)
        refuse_flow(folder, observations, "wrong service flow " + ("conflict" if conflict else "write"), alter(change))


def test_interrupted_flow_is_a_failure(tmp_path, observations):
    context, rows, original, source, _ = observations
    trace = deepcopy(original)
    trace["result"] = "FAIL"
    trace["flow"].update(result="FAIL", stage="schedule-booked", failure="timeout")
    artifacts(tmp_path, trace, source)
    report = receipt.report(tmp_path, context, rows, [SCREEN], {**COMMANDS, "service": 1})
    row, = (r for r in report["cases"] if r["case_id"] == SCREEN)
    assert (row["result"], row["reason"]) == ("FAIL", "1440 flow schedule-booked timeout")


@pytest.mark.parametrize("outcome", ["partial", "failure", "missing"])
def test_service_dispatch_and_cli(tmp_path, monkeypatch, observations, outcome):
    """Keep real CLI selection, runner and verifier. Stand in only for build, listener and browser."""
    context, rows, original, world, _ = observations
    head = context["tool_sha"]
    folder = tmp_path / "output"
    args = [str(folder), "--product-sha", head, "--tool-sha", head, "--run-id", "offline", "--case", SCREEN]
    invoke = subprocess.run

    @contextmanager
    def fixture(repo, env, commands):
        assert receipt.decode((repo / "service-binding.json").read_bytes()) == context
        assert list(repo.glob('*-binding.json')) == [repo / 'service-binding.json']
        yield "offline"
        if outcome != "missing":
            write_json(repo / "service-world.json", world)
        commands["fixture"] = 0

    def dispatch(command, **kwargs):
        if command[0] != "node":
            return invoke(command, **kwargs)
        assert command == ["node", receipt.HERE / "service.mjs", "offline", folder]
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
    assert row["test_id"] == "service.mjs::service" and row["entry"] == ENTRY
    verify = [sys.executable, receipt.HERE / "receipt.py", *args, "--receipt-sha256", receipt.digest(raw)]
    assert invoke(verify).returncode == code
    if code == 1:
        assert row["reason"] == "1440 reload interaction" and "service-failure-1440.png" in row["evidence"]
    if code == 0:
        assert len(row["evidence"]) == 2 + len(IMAGES) * len(receipt.WIDTHS) + len(receipt.SERVICE_FLOW)
        assert invoke([*verify, "--require-full"]).returncode == 2
        for change in (dict(executed=0), dict(skipped=1), dict(evidence={})):
            with pytest.raises(ValueError, match="receipt differs"):
                validate(folder, context, rows, [SCREEN], dict(report, cases=[
                    dict(case, **change) if case is row else case for case in report["cases"]
                ]))
        (folder / "receipt.json").write_bytes(raw)
        (folder / "service-world.json").unlink()
        assert invoke(verify).returncode == 2


def test_mounted_service_app(observations):
    """Replay the actual ASGI responses through the built App. No listener or browser."""
    _, _, trace, _, bootstrap = observations
    script = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { setTimeout as delay } from "node:timers/promises";
import { assertService } from "./tests/e2e/ux5_uat/service.mjs";
const { entry, steps, bootstrap } = JSON.parse(readFileSync(0, "utf8"));
const root = resolve("apps/admin");
const require = createRequire(join(root, "package.json"));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<div id='app'></div>", { url: "https://example.invalid" + entry });
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = require("vite");
const output = await mkdtemp(join(root, ".service-app-"));
const requests = steps.flatMap(s => Object.values(s.http));
const errors = [];
globalThis.fetch = async (path, init = {}) => {
  if (Object.hasOwn(bootstrap, path)) return Response.json(bootstrap[path]);
  const actor = new Headers(init.headers).get("authorization");
  const item = requests.shift();
  if (!item || path !== item.path || actor !== item.actor || (init.method ?? "GET") !== item.method) {
    errors.push(path);
    throw Error("unexpected request");
  }
  const headers = {};
  if (item.etag) headers.ETag = item.etag;
  if (item.block) headers["X-Service-Closure-Block"] = item.block;
  return Response.json(item.body, { status: item.status, headers });
};
let app;
try {
  await build({ root, configFile: false, logLevel: "error", build: {
    outDir: output, lib: { entry: "src/App.tsx", formats: ["es"], fileName: () => "app.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom", "react-dom/client"] },
  } });
  const { App } = await import(pathToFileURL(join(output, "app.js")));
  const mount = async () => {
    if (app) await act(async () => app.unmount());
    app = createRoot(document.querySelector("#app"));
    await act(async () => app.render(createElement(App)));
  };
  const find = s => document.querySelector(".screen " + s);
  const texts = (root, s) => [...root.querySelectorAll(s)].map(n => n.textContent);
  const click = async node => {
    assert.ok(node && !node.disabled);
    await act(async () => { node.click(); await delay(10); });
    assert.deepEqual(errors, []);
  };
  const button = name => [...document.querySelectorAll(".screen button")].find(n => n.textContent === name);
  await mount();
  for (const [list, work, history] of [[0, 1, 2], [3, 4, 5], [3, 6, 7]]) {
    const row = steps[list].http.queue.body.items.find(r => r.id === steps[work].http.detail.body.id);
    if (history === 7) await mount();
    else {
      if (list) await click(find('a[href="#/support"]'));
      const rows = find(".m13-table tbody").rows;
      const index = steps[list].http.queue.body.items.findIndex(r => r.id === row.id);
      assert.deepEqual(texts(rows[index], "td"), steps[list].cells);
      await click(rows[index].querySelector("button"));
    }
    assert.equal(window.location.hash, "#/support/" + row.id);
    const version = () => find('[aria-label="結案與重開"] > p').textContent;
    const view = { ...steps[work], header: texts(find("header"), ":scope > h2, :scope > p"), version: version() };
    await click(button("案件歷程"));
    const panel = find("#timeline").closest("main");
    const lines = id => texts(panel.querySelector('[aria-labelledby="' + id + '"]'), ":scope > p, li > span, li > p");
    const detail = { ...steps[history], header: texts(panel, "header > h1, header > h1 + p"), version: version(),
      refs: texts(panel, '[aria-labelledby="contract-refs"] p'), notes: lines("timeline"),
      responses: lines("response-timeline"), close_disabled: button("結案").matches(":disabled"),
      reopen_disabled: button("重開案件").matches(":disabled") };
    assertService(row, view, detail);
    assert.deepEqual(view, steps[work]);
    assert.deepEqual(detail, steps[history]);
  }
  const identity = document.querySelector(".identity select");
  await act(async () => {
    identity.value = "sales";
    identity.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
  assert.equal(find('[role="alert"]').firstChild.textContent.trim(), steps[8].message);
  await click(button("案件歷程"));
  assert.equal(find("main p").textContent, steps[9].message);
  assert.equal(find(".m13-panel"), null);
  await click(find('a[href="#/support"]'));
  assert.equal(find("main p").textContent, steps[10].message);
  assert.equal(find(".m13-table"), null);
  assert.deepEqual(errors, []);
  assert.equal(requests.length, 0);
} finally {
  if (app) await act(async () => app.unmount());
  window.close();
  await rm(output, { recursive: true, force: true });
}
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=receipt.ROOT,
                            input=json.dumps(dict(entry=ENTRY, steps=trace["checks"][0]["steps"], bootstrap=bootstrap)),
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stderr[-1800:]
