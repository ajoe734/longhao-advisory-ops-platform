"""No listener. Real synthetic HTTP and events, fabricated browser envelope only for verifier tests."""
import json
import os
import socket
import subprocess
import sys
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

import pytest

import receipt
import run
from test_receipt import png, validate, write_json


# Like service-flow-dom.mjs, build the real App in memory and answer its GETs
# via TestClient. No browser, listener, static HTML or hand-written API replies.
MOUNT = r"""
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { journeyTarget } from "./tests/e2e/ux5_uat/journeys.mjs";

const load = createRequire(resolve("apps/admin/package.json"));
const { JSDOM } = load("jsdom");
const [bundle] = await load("vite").build({
  root: resolve("apps/admin"), configFile: false, logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "App" } },
});
const code = bundle.output.find(item => item.type === "chunk").code;
const lines = createInterface({ input: process.stdin });
let next = 0;
const pending = new Map();
lines.on("line", line => {
  const { id, ...reply } = JSON.parse(line);
  pending.get(id)(reply);
  pending.delete(id);
});
const send = data => process.stdout.write(JSON.stringify(data) + "\n");
const rendered = {};
for (const [key, view] of Object.entries(JSON.parse(process.argv[1]))) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "http://localhost" + view.entry, runScripts: "outside-only", pretendToBeVisual: true,
  });
  try {
    Object.assign(window, { Headers, Request, Response, TextEncoder });
    Object.defineProperty(window, "crypto", { value: crypto });
    let body, identities;
    window.fetch = async (input, init = {}) => {
      const url = new URL(input, window.location.href);
      const path = url.pathname + url.search;
      const authorization = new Headers(init.headers).get("authorization");
      const actor = identities?.find(row => row.authorization === authorization)?.key;
      const reply = await new Promise(done => {
        pending.set(++next, done);
        send({ id: next, method: init.method ?? "GET", origin: url.origin, path, actor });
      });
      if (path === "/internal/platform/dev-identities") identities = JSON.parse(reply.body).items;
      if (path === view.path && actor === view.actor && reply.status === 200) body = JSON.parse(reply.body);
      return new Response(reply.body, { status: reply.status, headers: reply.headers });
    };
    window.eval(code);
    for (let attempt = 0; attempt < 250; attempt++) {
      await delay(10);
      if (!body) continue;
      const find = expand => journeyTarget({ key, ref: view.ref, body, expand }, window.document);
      if (key === "E2E-02" && !find(false)) find(true)?.click();
      const target = find(false);
      if (!target) continue;
      assert.equal(window.document.querySelector(".identity select").value, view.actor);
      rendered[key] = target.textContent.trim();
      break;
    }
    assert.ok(rendered[key], key + " " + view.entry + (body ? " missing DOM target" : " missing authorized GET"));
  } finally {
    window.close();
  }
}
send({ rendered });
lines.close();
"""


def mounted_views(client, views, actors):
    with subprocess.Popen(["node", "--input-type=module", "-e", MOUNT, json.dumps(views)], cwd=receipt.ROOT,
                          text=True, encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE) as page:
        rendered = None
        for line in page.stdout:
            request = json.loads(line)
            if "rendered" in request:
                rendered = request["rendered"]
                break
            assert request["method"] == "GET" and request["origin"] == "http://localhost"
            actor = actors.get(request.get("actor"))
            answer = client.get(request["path"], headers={"Authorization": actor["authorization"]} if actor else {})
            reply = dict(id=request["id"], body=answer.text, status=answer.status_code,
                         headers=dict(answer.headers))
            page.stdin.write(json.dumps(reply) + "\n")
            page.stdin.flush()
    assert page.returncode == 0 and rendered and rendered.keys() == views.keys()
    return rendered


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
            rendered = mounted_views(client, views, actors)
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
                                      rendered=rendered[key],
                                      focus="BUTTON", width=width, height=900, locale="zh-TW", timezone="Asia/Taipei",
                                      brand="Google Chrome", version="123.0.0.0", sha256=receipt.digest(data)))
        world = app.evidence(ctx)
        assert "Bearer " not in json.dumps(world) and "download_url" not in json.dumps(world)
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
    assert report["journeys"] == {key: "BLOCKED" if key in ("E2E-03", "E2E-05", "E2E-07") else "PASS" for key in selected}
    assert receipt.journey_nodes(selected) == list(receipt.NODE_ORDER)
    for case in report["cases"]:
        if case["case_id"] in selected:
            assert [r["name"] for r in case["nodes"]] == list(receipt.JOURNEYS[case["case_id"]])
            assert all(r["exchanges"] and r["result"] == ("BLOCKED" if r["name"] == "duplicate_charge" else "PASS")
                       for r in case["nodes"])
            assert receipt.CHALLENGES.keys() & set(receipt.JOURNEYS[case["case_id"]])
    assert not receipt.refund_chain(["E2E-05"])
    assert not receipt.journey_nodes(receipt.REFUND_CHAIN)
    assert not receipt.journey_nodes(["S16.2", "S21.2"])
    (folder / "journeys-world.json").unlink()
    with pytest.raises(ValueError, match="missing evidence"):
        validate(*sample)


def test_offline_cli_recomputes_blocked_and_rejects_promoted_row(sample, capsys):
    folder, ctx, _, selected, data = sample
    argv = ["receipt.py", str(folder), "--product-sha", ctx["product_sha"], "--tool-sha", ctx["tool_sha"],
            "--run-id", ctx["run_id"], "--require-full"]
    for key in selected:
        argv.extend(("--case", key))

    def check():
        pin = write_json(folder / "receipt.json", data)
        with patch.object(sys, "argv", [*argv, "--receipt-sha256", pin]):
            assert receipt.main() == 2
        return capsys.readouterr()

    result = check()
    assert "BLOCKED" in result.out and "NOT_RUN" in result.out and not result.err
    data["journeys"]["E2E-05"] = "PASS"
    assert "receipt differs from ledger or evidence" in check().err


def reseal(world):
    for key, node in world["nodes"].items():
        node.pop("digest")
        node["digest"] = receipt.canonical([world["binding"], key, node])


def test_duplicate_requires_full_invoice_and_preserves_service(sample):
    folder = sample[0]
    world = receipt.decode((folder / "journeys-world.json").read_bytes())
    nodes = world["nodes"]
    payment = world["ids"]["payment"]
    trace, = [r["body"] for r in nodes["subscription"]["http"]
              if r["path"] == f"/finance/payments/{payment}/trace" and r["body"].get("payment_state") == "paid"]
    attempts = [r for node in nodes.values() for r in node["http"]
                if r["path"] == "/finance/refunds" and r["request"]["reason_code"] == "duplicate_charge"]
    assert [r["request"]["requested_amount"]["amount"] for r in attempts] == [trace["original_payment"]["amount"], "1"]
    assert all(r["status"] == 409 and r["body"]["code"] == "duplicate_payment_unverified" for r in attempts)
    node = nodes["duplicate_charge"]
    assert node["http"][2]["body"] == trace
    assert [r["state"] for r in node["http"][3]["body"]["items"]] == ["active"]
    assert all(node["before"][k] == node["after"][k] for k in node["before"] if not k.endswith(".audit_events"))
    report = validate(*sample)
    case, = [r for r in report["cases"] if r["case_id"] == "E2E-05"]
    assert case["result"] == "BLOCKED" and report["exit_code"] == 2
    assert [r["name"] for r in case["nodes"] if r["result"] == "BLOCKED"] == ["duplicate_charge"]
    assert "UX5-REFUND" in case["reason"]


@pytest.mark.parametrize("name", ["duplicate_charge", "dispute"])
@pytest.mark.parametrize("fault", ["payment", "contract", "customer", "preview", "line", "amount", "tax"])
def test_duplicate_rejects_wrong_source(sample, name, fault):
    folder, ctx, *_ = sample
    path = folder / "journeys-world.json"
    world = receipt.decode(path.read_bytes())
    preview, rejected = world["nodes"][name]["http"][:2]
    draft = preview["request"]
    if fault in ("payment", "contract", "customer"):
        field = {"payment": "original_payment_id", "contract": "contract_id", "customer": "customer_id"}[fault]
        draft[field] = world["ids"]["other_payment" if fault == "payment" else "second"]
    elif fault == "preview":
        rejected["request"]["preview_sha256"] = "0" * 64
    elif fault == "line":
        draft["allocations"][0]["invoice_line_ref"] = world["ids"]["second"]
    elif fault == "amount":
        draft["requested_amount"]["amount"] = "2"
    else:
        draft["allocations"][0]["tax_adjustment_amount"]["amount"] = "1"
    if fault != "preview":
        # Change the preview and the submission together, with a fresh digest.
        result = preview["body"]
        result.update({k: v for k, v in draft.items() if k in result})
        result.pop("preview_sha256")
        result["preview_sha256"] = receipt.canonical(result)
        rejected["request"].update(draft, preview_sha256=result["preview_sha256"])
    reseal(world)
    assert name in receipt.journey_checks(ctx, world)
    write_json(path, world)
    with pytest.raises(ValueError, match="journey validation differs"):
        validate(*sample)


@pytest.mark.parametrize("change", [
    "missing", "run", "revision", "tenant", "relation", "event", "duplicate", "lost", "original-key", "stale",
    "denial", "retry", "provider", "authority", "approval", "skipped", "screenshot", "http", "mixed-browser",
    "kyc", "source-repair", "cohort", "complaint", "screening", "common", "material", "withdrawal", "skip-node",
    "reversed", "mixed-signature", "missing-readback", "repeated-callback", "wrong-service",
    "annual", "post-departure", "unsigned-correction", "not-submitted", "extra-attempt", "wrong-original",
    "wrong-tenant", "leaked-case", "wrong-screen",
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
    elif change == "wrong-tenant":
        nodes["isolation"]["http"][1]["actor"] = "sales"
    elif change == "leaked-case":
        denied, = [r for r in nodes["control"]["http"] if r["actor"] == "foreign-aml-supervisor"]
        denied["body"]["detail"] = world["ids"]["customer"]
    elif change == "not-submitted":
        nodes["non_submission"]["queries"][-1]["result"] = None
    elif change == "extra-attempt":
        nodes["non_submission"]["samples"][1]["provider"].append("extra")
    elif change == "wrong-original":
        nodes["non_submission"]["http"][3]["key"] = "different"
    elif change == "authority":
        exchanges[start+7]["body"] = {}
    elif change == "approval":
        nodes["signature"]["http"] = []
    elif change == "annual":
        nodes["annual"]["http"][15]["body"]["cycle_id"] = world["ids"]["contract"]
    elif change == "post-departure":
        nodes["departure"]["http"][-3]["body"]["status"] = "accepted"
    elif change == "unsigned-correction":
        nodes["correction"]["http"][10]["request"]["report_content_sha256"] = "0" * 64
    elif change == "kyc":
        row, = [r for r in nodes["subscription"]["http"] if r["path"].endswith("/company-acceptance")]
        row["request"]["kyc_submission_id"] = world["ids"]["payment"]
    elif change == "source-repair":
        attempts = [r for r in nodes["registration"]["http"] if r["path"] == "/webhooks/legendflow/registrations"]
        attempts[2]["request"]["attachments"][0]["sha256"] = "0" * 64
    elif change == "cohort":
        nodes["contribution"]["http"][3]["body"]["records"].pop()
    elif change == "complaint":
        nodes["complaint"]["http"][-1]["body"]["state"] = "assigned"
    elif change == "screening":
        status = next(r for r in nodes["screening"]["http"] if r["path"].endswith("/business-clearance"))
        status["body"]["decision"] = "approved"
    elif change == "common":
        feeds = [r for r in nodes["common_access"]["http"] if r["path"] == "/member/feed"]
        feeds[-1]["body"] = feeds[0]["body"]
    elif change == "material":
        nodes["material"]["http"][-3]["body"]["uses"] *= 2
    elif change == "withdrawal":
        nodes["withdrawal"]["http"][-1]["body"]["items"] = [{}]
    elif change == "skip-node":
        nodes["delivery"]["skipped"] = True
    elif change == "reversed":
        world["nodes"] = dict(reversed(nodes.items()))
    elif change == "mixed-signature":
        nodes["signature"]["http"][0]["request"]["bundle_manifest_sha256"] = "a" * 64
    elif change == "missing-readback":
        nodes["advisory"]["http"].pop()
    elif change == "repeated-callback":
        hooks = [r for r in nodes["refund"]["http"] if r["path"] == "/webhooks/refunds"]
        hooks[-1]["body"]["status"] = "accepted"
    elif change == "wrong-service":
        world["ids"]["advice_case"], world["ids"]["case"] = world["ids"]["case"], world["ids"]["advice_case"]
    else:
        path = folder / "journeys.json"
        trace = json.loads(path.read_bytes())
        case = trace["journeys"]["E2E-03"]
        if change == "skipped":
            case["skipped"] = True
        elif change == "wrong-screen":
            trace["journeys"]["E2E-02"]["steps"][-1]["rendered"] = "報告版本 " + world["ids"]["corrected_report"]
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


@pytest.mark.parametrize("error", ["interaction", "timeout"])
def test_browser_interrupted(sample, error):
    folder, ctx, rows, selected, data = sample
    path = folder / "journeys.json"
    trace = json.loads(path.read_bytes())
    trace["journeys"]["E2E-02"].update(failure=error, steps=[])
    write_json(path, trace)
    report = receipt.report(folder, ctx, rows, selected, dict(data["commands"], journeys=1))
    assert validate(folder, ctx, rows, selected, report)["journeys"]["E2E-02"] == "FAIL"
    assert report["exit_code"] == 1


def extra_effect(world, name, field, event_type=None):
    """Carry the extra commit into subsequent nodes and recovery checkpoints."""
    nodes = world["nodes"]
    start = list(nodes).index(name)
    target = nodes[name]
    if event_type:
        end = target["after"]["events"]
        event = next(r for r in world["events"][target["before"]["events"]:end] if r["event_type"] == event_type)
        duplicate = dict(event, event_id=str(uuid4()))
        world["events"].insert(end, duplicate)
        world["outbox"][event["producer"]][duplicate["event_id"]] = receipt.canonical(duplicate)
        field = event["producer"] + ".outbox"

    def increment(counts):
        counts[field] += ["extra"] if field == "provider" else 1
        if event_type:
            counts["events"] += 1

    increment(target["after"])
    for node in list(nodes.values())[start + 1:]:
        for sample in (node["before"], node["after"], *node.get("samples", []),
                       *node.get("recovery", {}).get("samples", [])):
            increment(sample)
        if event_type:
            for row in node["http"]:
                row["events"] += 1
    reseal(world)


@pytest.mark.parametrize("name,field,event_type", [
    ("contribution", "M14.journals", None), ("contribution", "M14.refunds", None),
    ("delivery", "M07.signature_requests", None), ("delivery", "M07.signatures", None),
    ("delivery", "M08.publications", None), ("termination", "M14.payments", None),
    ("dispute", "provider", None), ("revenue", None, "finance.revenue_recognized"),
    ("revenue", None, "commission.run_approved"), ("refund", None, "commission.adjustment_recorded"),
    ("screening", None, "entitlement.changed"),
])
def test_resealed_extra_commit(sample, name, field, event_type):
    folder, ctx, rows, selected, data = sample
    path = folder / "journeys-world.json"
    world = json.loads(path.read_bytes())
    extra_effect(world, name, field, event_type)
    assert name in receipt.journey_checks(ctx, world)
    write_json(path, world)
    with pytest.raises(ValueError, match="journey validation differs"):
        validate(*sample)


@pytest.fixture(scope="module")
def source(originals):
    folder, ctx, *_ = originals
    return receipt.JourneyEvidence(ctx, json.loads((folder / "journeys-world.json").read_bytes()))


@pytest.mark.parametrize("name", receipt.NODE_ORDER)
@pytest.mark.parametrize("field", sorted(receipt.JOURNEY_COUNTERS))
def test_each_extra_effect(source, name, field):
    # Exercise the same node validator without relying on a digest or adjacent
    # snapshot mismatch. test_resealed_extra_commit also goes through verify().
    after = source.nodes[name]["after"]
    with patch.dict(after, {field: after[field] + (["extra"] if field == "provider" else 1)}):
        with pytest.raises(ValueError, match="wrong effect count"):
            source.check(name)


@pytest.mark.parametrize("name", ["revenue", "screening", "refund"])
def test_event_replacement_at_constant_total(source, name):
    node = source.nodes[name]
    events = source.world["events"]
    start = node["before"]["events"]
    first, second = events[start:start+2]
    with patch.dict(second, event_type=first["event_type"], producer=first["producer"]):
        with pytest.raises(ValueError, match="event multiplicity"):
            source.check(name)


def test_one_adjustment_cannot_replace_another(source):
    node = source.nodes["refund"]
    events = [e for e in source.world["events"][node["before"]["events"]:node["after"]["events"]]
              if e["event_type"] == "commission.adjustment_recorded"]
    first, second = events
    with patch.dict(second, dict(first, event_id=str(uuid4()))):
        with pytest.raises(ValueError, match="repeated business event"):
            source.check("refund")


@pytest.mark.parametrize("name,kind,field", [
    ("subscription", "finance.payment_confirmed", "aggregate_id"),
    ("matching", "portfolio_matching.action_recorded", "aggregate_id"),
    ("screening", "entitlement.changed", "sequence_no"),
    ("control", "aml.case_changed", "classification"),
    ("annual", "support.case_opened", "causation_id"),
    ("advisory", "support.service_fulfilled", "idempotency_key"),
    ("service", "support.response_status_changed", "payload_sha256"),
    ("service", "support.response_status_changed", "case_id"),
    ("service", "support.response_status_changed", "missing_receipt"),
    ("research", "report.version_frozen", "schema_version"),
    ("research", "research.candidate_received", "artifact_content_sha256"),
    ("research", "research.candidate_validated", "review_case_id"),
    ("signature", "report.signature_verified", "aggregate_id"),
    ("signature", "publication.created", "causation_id"),
    ("signature", "publication.created", "audience_snapshot_id"),
    ("signature", "delivery.status_changed", "causation_id"),
    ("delivery", "delivery.status_changed", "customer_id"),
    ("delivery", "delivery.status_changed", "receipt_id"),
    ("delivery", "delivery.status_changed", "missing_receipt"),
    ("common_access", "ownership.pool_entered", "causation_id"),
    ("correction", "publication.created", "signature_id"),
    ("correction", "publication.created", "causation_id"),
    ("correction", "delivery.status_changed", "publication_id"),
    ("revenue", "commission.run_approved", "idempotency_key"),
    ("opportunity", "crm.opportunity_changed", "customer_id"),
    ("revenue", "crm.conversion_decided", "contract_id"),
    ("revenue", "finance.revenue_recognized", "contract_service_id"),
    ("revenue", "finance.revenue_recognized", "posted_journal_id"),
    ("refund", "commission.adjustment_recorded", "idempotency_key"),
    ("refund", "finance.refund_confirmed", "allocation_snapshot_id"),
    ("termination", "finance.refund_confirmed", "aggregate_version"),
    ("non_submission", "finance.refund_confirmed", "idempotency_key"),
])
def test_event_source_at_constant_total(sample, name, kind, field):
    """Rebuild the payload and all receipt hashes. Only the source join can expose this swap."""
    folder, ctx, rows, selected, data = sample
    path = folder / "journeys-world.json"
    world = receipt.decode(path.read_bytes())
    node = world["nodes"][name]
    events = world["events"][node["before"]["events"]:node["after"]["events"]]
    event = next(e for e in events if e["event_type"] == kind
                 and (field not in ("receipt_id", "missing_receipt") or e["payload"]["receipt_id"]))
    if field in ("sequence_no", "aggregate_version"):
        event[field] += 1
    elif field == "causation_id":
        event[field] = world["events"][0]["event_id"]
    elif field in ("payload_sha256", "classification", "schema_version"):
        event[field] = {"payload_sha256": "0" * 64, "classification": "internal", "schema_version": "2.0.0"}[field]
    elif field in event:
        event[field] = str(uuid4())
    else:
        if field == "missing_receipt":
            event["payload"]["receipt_id"] = None
        else:
            event["payload"][field] = "0" * 64 if field.endswith("_sha256") else str(uuid4())
        event["payload_sha256"] = receipt.canonical(event["payload"])
    world["outbox"][event["producer"]][event["event_id"]] = receipt.canonical(event)
    pin = write_json(path, world)
    for case in data["cases"]:
        if "journeys-world.json" in case["evidence"]:
            case["evidence"]["journeys-world.json"] = pin
    with pytest.raises(ValueError, match="journey validation differs"):
        validate(folder, ctx, rows, selected, data)


@pytest.mark.parametrize("field", ["aggregate_id", "payload_sha256", "sequence_no"])
def test_each_event_source(source, field):
    for name, node in source.nodes.items():
        for event in source.world["events"][node["before"]["events"]:node["after"]["events"]]:
            value = {"aggregate_id": str(uuid4()), "payload_sha256": "0" * 64, "sequence_no": event["sequence_no"] + 1}
            with patch.dict(event, {field: value[field]}), patch.dict(source.outbox[event["producer"]],
                    {event["event_id"]: receipt.canonical(event)}):
                with pytest.raises(ValueError, match="invalid outbox event"):
                    source.check(name)


def test_relay_must_match_committed_envelope(sample):
    folder, ctx, *_ = sample
    path = folder / "journeys-world.json"
    world = receipt.decode(path.read_bytes())
    event = next(e for e in world["events"] if e["event_type"] == "finance.payment_confirmed")
    event["event_id"] = str(uuid4())
    assert "subscription" in receipt.journey_checks(ctx, world)
    write_json(path, world)
    with pytest.raises(ValueError, match="journey validation differs"):
        validate(*sample)


@pytest.mark.parametrize("name", receipt.NODE_ORDER)
@pytest.mark.parametrize("fault", ["status", "actor", "rejection"])
def test_each_http_original(source, name, fault):
    for index, row in enumerate(source.nodes[name]["http"]):
        if fault == "status":
            change = {"status": 418}
        elif fault == "actor":
            change = {"actor": "sales" if row["actor"] != "sales" else "sales-2"}
        elif row["status"] >= 400:
            change = {"body": dict(row["body"], code="unexpected_refusal")}
        else:
            continue
        with patch.dict(row, change):
            with pytest.raises(ValueError, match=rf"{name} HTTP\[{index}\]"):
                source.check(name)
