"""UC-17 gaps repaired by UX5-AML-DEV-13. Unless marked as a guard, every case failed on 756f85fe.

Uses the same HTTP scenario and helpers as test_ux5_subflow_behavior.py. The gaps that
need shared files or an approved policy are listed in ux5-subflow-gap-fixes.md instead.
"""
from datetime import timedelta
import json
from pathlib import Path
import subprocess
from uuid import uuid4

import pytest

from longhao_platform.synthetic_seed import onboard_customer
from modules.aml_cft.domain import ActorContext
from qa.test_ux_v4_aml import case_action, check_status, decision, scenario  # noqa: F401
from tests.modules.aml_cft.test_ux5_subflow_behavior import (
    cases_for, clearance_events, clearances, denied_payment_case, read_case, recorded, refer, report, restricted, review_case, screen,
    state_of,
)

ADMIN = Path(__file__).resolve().parents[3] / "apps/admin"


def release(s, entry, original_id, *, list_version):
    review_id, _asset = review_case(s, entry, original_id, "edd_required", list_version=list_version)
    proof = restricted(s, "合成解除證據")
    noted = case_action(s, review_id, read_case(s, review_id).etag, "record_investigation", proof)
    decision(s, review_id, noted.etag, "approve", proof)
    assert check_status(s, "sales", entry["application_id"]) == "approved"


# ---- G3: UC-17-D-E01 ----------------------------------------------------------


@pytest.mark.parametrize(("result", "age"), [("clear", 0), ("clear", 200), ("error", 0)])
def test_g3_denied_relationship_stays_denied_until_a_new_decision(scenario, result, age):
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    application = entry["application_id"]
    original, history = read_case(s, original_id), clearances(s, application)
    published = clearance_events(s, application)

    checked = screen(s, entry, policy="policy-review")["id"]
    status, asset = report(s, checked, result, list_version="list-v18", screened_at=s.now - timedelta(days=age))
    assert status == "accepted"
    assert check_status(s, "sales", application) == "denied"
    # The check itself is kept, but it neither renews nor rewrites the supervisor's decision.
    stored = state_of(s).screenings[(s.world.tenant_id, checked)]
    assert (stored.state, stored.result_asset_id, stored.expires_at) == (result, asset.asset_id, None)
    assert stored.manual_required is (result == "error")
    assert clearances(s, application) == history and clearance_events(s, application) == published
    assert s.service("M02", "gates").clearance_port().current(s.world.tenant_id, application).decision == "denied"
    after = read_case(s, original_id)
    assert after.body == original.body and after.etag == original.etag

    release(s, entry, original_id, list_version="list-v19")
    assert clearances(s, application)[:len(history)] == history
    assert not s.world.failures


def test_g3_provider_timeout_keeps_the_denial_until_a_new_decision(scenario):
    """UX5-AML: the worker's timeout path, which DEV-13 left open. Both stores: test_ux5_persistence_recovery.py."""
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    application = entry["application_id"]
    original, history = read_case(s, original_id), clearances(s, application)
    published = clearance_events(s, application)

    provider = s.service("M04", "screening")
    provider.failure_mode = "timeout"
    checked = screen(s, entry, policy="policy-review")["id"]
    provider.failure_mode = None
    assert check_status(s, "sales", application) == "denied"
    stored = state_of(s).screenings[(s.world.tenant_id, checked)]
    assert (stored.state, stored.manual_required) == ("error", True)
    assert clearances(s, application) == history and clearance_events(s, application) == published
    assert s.service("M02", "gates").clearance_port().current(s.world.tenant_id, application).decision == "denied"
    after = read_case(s, original_id)
    assert after.body == original.body and after.etag == original.etag

    release(s, entry, original_id, list_version="list-v19")
    assert clearances(s, application)[:len(history)] == history


# ---- G4: UC-17-D-N01 ----------------------------------------------------------


def test_g4_released_restriction_no_longer_blocks_a_clean_recheck(scenario):
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    application = entry["application_id"]
    release(s, entry, original_id, list_version="list-v18")
    original = recorded(read_case(s, original_id))

    report(s, screen(s, entry, policy="policy-v3")["id"], "clear", list_version="list-v19")
    assert {row["state"] for row in cases_for(s, application)} == {"rejected", "cleared"}
    assert check_status(s, "sales", application) == "approved"
    assert s.service("M02", "gates").clearance_port().current(s.world.tenant_id, application).decision == "approved"
    assert recorded(read_case(s, original_id)) == original

    # A failed check after the release is still not a pass.
    report(s, screen(s, entry, policy="policy-v3")["id"], "error", list_version="list-v20")
    assert check_status(s, "sales", application) == "pending"

    # A release covers the denials before it, never an open review or a later denial.
    report(s, screen(s, entry, policy="policy-v3")["id"], "possible_match", list_version="list-v21")
    report(s, screen(s, entry, policy="policy-v3")["id"], "clear", list_version="list-v21")
    assert check_status(s, "sales", application) == "pending"
    active, = [row for row in cases_for(s, application) if row["state"] == "open"]
    decision(s, active["id"], read_case(s, active["id"]).etag, "deny", restricted(s, "合成再次限制依據"))
    report(s, screen(s, entry, policy="policy-v3")["id"], "clear", list_version="list-v22")
    assert check_status(s, "sales", application) == "denied"
    assert not s.world.failures


def test_g4_rejected_case_without_a_recorded_denial_keeps_blocking(scenario):
    """Guard, not a repaired gap: this also held before the repair."""
    s, config = scenario
    entry, _original_id = denied_payment_case(s, config)
    repository, state = s.world.modules["M04"].repository, state_of(s)
    state.clearances.clear()
    state.clearance_by_application.clear()
    repository.replace_for_test(state)
    report(s, screen(s, entry, policy="policy-v3")["id"], "clear", list_version="list-v18")
    assert check_status(s, "sales", entry["application_id"]) == "pending"


# ---- G9: UC-17-B step 4 to UC-17-C, UC-17-C-E02 -------------------------------


# Renders the real App on the server's own responses. Returns the command it sends, or null without a form.
APP = r"""
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { setTimeout as delay } from "node:timers/promises";
import { webcrypto } from "node:crypto";

const require = createRequire(process.cwd() + "/package.json");
const { JSDOM } = require("jsdom");
const [bundle] = await require("vite").build({
  logLevel: "silent", define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const { window } = new JSDOM('<div id="root"></div>', {
  url: "https://example.invalid/admin/?as=reader#/aml/cases/" + input.item.id,
  runScripts: "outside-only", pretendToBeVisual: true,
});
const reader = { key: "reader", actor_id: input.actor, actor_type: "human", roles: input.roles,
  label: "合成人員", group: "合成", authorization: "reader" };
const path = "/api/v1/aml/cases/" + input.item.id;
const etag = { headers: { ETag: '"' + input.item.version + '"' } };
let sent;
window.fetch = async (url, init = {}) => {
  if (url === "/health/ready") return Response.json({
    status: "degraded", environment: "test", provider_mode: "synthetic", module_count: 14,
    loaded_modules: 1, missing_module_count: 13, broken_module_count: 0, release_gate_passed: false,
    modules: [{ module_id: "M04", slug: "aml_cft", title: "AML/CFT", status: "loaded", error_code: null }],
  });
  if (url === "/internal/platform/dev-identities") return Response.json({ items: [reader] });
  if (init.method === "POST") {
    sent = { path: url, body: JSON.parse(init.body), etag: new Headers(init.headers).get("If-Match") };
    return new Response(null, { status: 503 });
  }
  return url === path ? Response.json(input.item, etag)
    : url === path + "/filing" ? Response.json(input.filing, etag) : new Response(null, { status: 404 });
};
window.confirm = () => true;
Object.defineProperty(window, "crypto", { value: webcrypto });
window.TextEncoder = TextEncoder;
window.eval(bundle.output.find(item => item.type === "chunk").code);
const find = selector => window.document.querySelector(selector);
const button = label => [...window.document.querySelectorAll("#main button")].find(b => b.textContent === label);
async function until(check) {
  for (let i = 0; i < 400; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check) + " " + find("#main")?.textContent);
}
await until(() => button("受限申報"));
// Only what the server offers after the decision. Nobody investigates or decides again.
const actions = [...(find("#main select")?.options ?? [])].map(option => option.value);
assert.deepEqual(actions, input.item.available_case_actions);
assert.equal(button("核定解除"), undefined);
button("受限申報").click();
await until(() => find(".m04-filing-layout"));
const field = find(".m04-filing textarea");
if (!field) {
  console.log("null");
  process.exit(0);
}
Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set.call(field, "合成補正全文");
field.dispatchEvent(new window.Event("input", { bubbles: true }));
find(".m04-filing input[type=checkbox]")?.click();
const send = button("送申報核決") ?? button("核准此版本");
await until(() => !send.disabled);
send.click();
await until(() => sent);
console.log(JSON.stringify(sent));
process.exit(0);
"""


def filing_page(s, case_id, persona, *roles):
    path = f"/aml/cases/{case_id}"
    item, filing = s.call(persona, "GET", path).body, s.call(persona, "GET", f"{path}/filing").body
    data = json.dumps({"item": item, "filing": filing, "actor": s.actor(persona), "roles": roles})
    page = subprocess.run(["node", "--input-type=module"], cwd=ADMIN, text=True, capture_output=True, timeout=120,
                          input=f"const input = {data};\n{APP}")
    assert page.returncode == 0, page.stderr[-3000:]
    return json.loads(page.stdout.splitlines()[-1])


@pytest.mark.parametrize("outcome", ["approve", "deny"])
def test_g9_filing_stays_operable_after_the_relationship_decision(scenario, outcome):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成申報甲", "+886900000101")
    refer(s, entry["payment_id"])
    case_id = cases_for(s, entry["payment_id"])[0]["id"]
    path, proof = f"/aml/cases/{case_id}", restricted(s, "合成申報附件")
    noted = case_action(s, case_id, read_case(s, case_id).etag, "record_investigation", proof)
    draft = s.call("aml-officer", "POST", f"{path}/filing", {
        "action": "draft", "content": "合成申報全文", "restricted_evidence_ids": [proof],
    }, etag=noted.etag)
    ready = s.call("aml-supervisor", "POST", f"{path}/filing", {
        "action": "approve", "revision": 1, "document_sha256": draft.body["document_sha256"], "reason": "合成申報核決",
    }, etag=draft.etag)
    s.service("M04", "filing_provider").outcome = "correction_required"
    returned = s.call("aml-officer", "POST", f"{path}/filing", {
        "action": "submit", "revision": 1, "approval_sha256": ready.body["approval_sha256"],
    }, etag=ready.etag)
    assert returned.body["state"] == "correction_required"
    decision(s, case_id, returned.etag, outcome, proof)

    # The case accepts no further investigation or decision, but the outstanding filing still has an owner.
    current = s.call("aml-officer", "GET", path)
    assert current.body["allowed_actions"] == ["command_aml_filing"]
    assert read_case(s, case_id).body["allowed_actions"] == ["command_aml_filing"]
    assert current.body["available_case_actions"] == ["open_related_review", "close_case"]
    sent = filing_page(s, case_id, "aml-officer", "aml_officer")
    assert sent, "no correction form"
    assert sent["path"] == f"/api/v1{path}/filing" and sent["etag"] == current.etag
    corrected = s.call("aml-officer", "POST", f"{path}/filing", sent["body"], etag=sent["etag"])
    assert (corrected.body["state"], corrected.body["revision"]) == ("draft", 2)
    status = check_status(s, "sales", entry["application_id"])
    assert status == {"approve": "approved", "deny": "denied"}[outcome]  # Filing never moves the relationship.
    assert not s.world.failures


def test_g9_filing_action_is_listed_only_for_those_who_may_use_it(scenario):
    s, config = scenario
    _entry, case_id = denied_payment_case(s, config)
    service, tenant = s.service("M04", "service"), s.world.tenant_id
    case = state_of(s).cases[(tenant, case_id)]

    def actions(actor_id, *roles):
        return service._case_actions(case, ActorContext(tenant, actor_id, frozenset(roles)))

    maker, supervisor = s.actor("aml-officer"), s.actor("aml-supervisor")
    assert maker in case.maker_actor_ids
    assert actions(maker, "aml_officer") == actions(supervisor, "aml_supervisor") == ["command_aml_filing"]
    assert actions(maker, "aml_supervisor") == []  # The case maker cannot review the filing either.
    assert actions(supervisor, "internal_auditor") == []


def test_g9_only_an_independent_supervisor_reviews_after_the_decision(scenario):
    s, config = scenario
    entry, case_id = denied_payment_case(s, config)
    path, tenant = f"/aml/cases/{case_id}", s.world.tenant_id
    current = read_case(s, case_id)
    # Another officer drafts, so only the investigation disqualifies the investigator.
    s.service("M04", "service").command_aml_filing(
        ActorContext(tenant, str(uuid4()), frozenset({"aml_officer"})), case_id,
        {"action": "draft", "content": "合成申報全文", "restricted_evidence_ids": current.body["restricted_evidence_ids"][:1]},
        expected_version=current.body["version"], idempotency_key="g9-other-draft",
    )
    assert filing_page(s, case_id, "aml-officer", "aml_supervisor") is None
    sent = filing_page(s, case_id, "aml-supervisor", "aml_supervisor")
    assert sent and sent["body"]["action"] == "approve"
    approved = s.call("aml-supervisor", "POST", f"{path}/filing", sent["body"], etag=sent["etag"])
    assert approved.body["state"] == "approved"
    assert check_status(s, "sales", entry["application_id"]) == "denied"
    assert not s.world.failures
