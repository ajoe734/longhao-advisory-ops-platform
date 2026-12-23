"""UC-17 gaps repaired by UX5-AML-DEV-13. Every case failed on 756f85fe before the repair.

Uses the same HTTP scenario and helpers as test_ux5_subflow_behavior.py. The gaps that
need shared files or an approved policy are listed in ux5-subflow-gap-fixes.md instead.
"""
from datetime import timedelta
import json
from pathlib import Path
import subprocess

import pytest

from longhao_platform.synthetic_seed import onboard_customer
from modules.aml_cft.domain import ActorContext
from qa.test_ux_v4_aml import case_action, check_status, decision, scenario  # noqa: F401
from tests.modules.aml_cft.test_ux5_subflow_behavior import (
    cases_for, clearance_events, clearances, denied_payment_case, read_case, refer, report, restricted, review_case, screen,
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


# ---- G4: UC-17-D-N01 ----------------------------------------------------------


def test_g4_released_restriction_no_longer_blocks_a_clean_recheck(scenario):
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    application = entry["application_id"]
    release(s, entry, original_id, list_version="list-v18")
    original = read_case(s, original_id).body

    report(s, screen(s, entry, policy="policy-v3")["id"], "clear", list_version="list-v19")
    assert {row["state"] for row in cases_for(s, application)} == {"rejected", "cleared"}
    assert check_status(s, "sales", application) == "approved"
    assert s.service("M02", "gates").clearance_port().current(s.world.tenant_id, application).decision == "approved"
    assert read_case(s, original_id).body == original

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


# ---- G9: UC-17-B step 4 to UC-17-C, UC-17-C-E02 -------------------------------


# Renders the real App on the server's own responses and returns the command it sends.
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
  url: "https://example.invalid/admin/?as=officer#/aml/cases/" + input.item.id,
  runScripts: "outside-only", pretendToBeVisual: true,
});
const officer = { key: "officer", actor_id: input.actor, actor_type: "human", roles: ["aml_officer"],
  label: "合成專責", group: "合成", authorization: "officer" };
const path = "/api/v1/aml/cases/" + input.item.id;
const etag = { headers: { ETag: '"' + input.item.version + '"' } };
let sent;
window.fetch = async (url, init = {}) => {
  if (url === "/health/ready") return Response.json({ status: "ready", modules: [] });
  if (url === "/internal/platform/dev-identities") return Response.json({ items: [officer] });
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
assert.equal(button("送出調查作業"), undefined);
assert.equal(button("核定解除"), undefined);
button("受限申報").click();
await until(() => find(".m04-filing-layout"));
assert.ok(find(".m04-filing textarea"), "no correction form: " + find(".m04-filing").textContent);
const field = find(".m04-filing textarea");
Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set.call(field, "合成補正全文");
field.dispatchEvent(new window.Event("input", { bubbles: true }));
find(".m04-filing input[type=checkbox]").click();
await until(() => !button("送申報核決").disabled);
button("送申報核決").click();
await until(() => sent);
console.log(JSON.stringify(sent));
process.exit(0);
"""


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
    filing = s.call("aml-officer", "GET", f"{path}/filing")
    page = subprocess.run(
        ["node", "--input-type=module"], cwd=ADMIN, text=True, capture_output=True, timeout=120,
        input=f"const input = {json.dumps({'item': current.body, 'filing': filing.body, 'actor': s.actor('aml-officer')})};\n{APP}",
    )
    assert page.returncode == 0, page.stderr[-3000:]
    sent = json.loads(page.stdout.splitlines()[-1])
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
