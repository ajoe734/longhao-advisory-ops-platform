"""One manual Workbench world. Synthetic ports only, with real HTTP commands."""
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import hmac
import json
from secrets import token_bytes
from unittest.mock import patch
from uuid import uuid4

from pytest import MonkeyPatch

from longhao_platform import synthetic_seed as seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.types import utc_now
from modules.finance_control.ports import FakeRefundProvider
from modules.legendflow_delivery.domain import CHANNEL_PROVIDER_NAME
from modules.legendflow_delivery.ports import FakeChannelSendPort, IntegrationKey, SendOutcome
from qa import test_ux_v4_compliance as compliance
from qa import test_ux_v4_catalog as catalog_qa
from qa import test_ux_v4_profile as profile
from qa import test_ux_v4_crm as crm
from qa import test_ux_v4_finance as finance_qa
from qa import test_ux_v4_uat as uat
from qa.test_ux_v4_decision import CASES, action, event_from, identity, post_event
from tests.e2e.ux4_uat.test_bound_receipts import bound_event, publish_and_check
from inspect_receipt import require


@contextmanager
def manual_workbench(records):
    """Inject the QA company port before bootstrap and reserve member-b for M02."""
    authority = uat.CompanyAuthorityFixture()
    bootstrap = PlatformRuntime.bootstrap

    def start():
        return bootstrap(company_approvals=authority)

    def populate(client, world):
        config = client.app.state.runtime.config
        require(config.environment == "test" and config.synthetic_providers, "test only")
        s = uat.subscription.SubscriptionSeeder(client, world)
        channel = s.service("M09", "channel_send")
        require(isinstance(channel, FakeChannelSendPort), "fake channel required")
        provider = s.service("M14", "refund_provider")
        require(isinstance(provider, FakeRefundProvider), "fake refunds only")
        # serve-workbench sets a blanket timeout. Scope it to the scroll cohort.
        channel.send = FakeChannelSendPort.send.__get__(channel)
        standard = seed.seed_configuration(s)
        business = seed.seed_business_configuration(s)
        customer = seed.onboard_customer(s, standard, "member-a", "合成客戶甲", "+886900000101", salesperson="sales")
        customer["assignment_id"] = seed.assign_owner(s, customer["customer_id"], "sales")
        delivery = uat.fulfill_standard(s, customer)
        receipt, = s.call("delivery-operator", "GET", "/deliveries").body["items"]
        with finance_qa.earned_refund_window():
            month = seed.close_month(s, business)
        case = seed.service_case(s, customer, business, answer=True)
        finance = seed.finance_operations(s, customer, month, case)
        pub = s.call("service-agent", "GET", "/publications/" + receipt["publication_id"]).body
        records.update(tenant=world.tenant_id, standard={**customer, "delivery_id": delivery,
                       "publication_id": pub["id"], "report_version_id": pub["report_version_id"],
                       "content_sha256": receipt["content_sha256"]}, finance={**finance, **case},
                       support=seed.service_case(s, customer, business, answer=False))
        uat.recover_refund(s, finance["refund_id"], customer["payment_id"])
        payment = customer["payment_id"]
        path = "/finance/refunds/" + finance["refund_id"]
        impact = s.call("finance-operator", "GET", path + "/impact").body
        require(impact["journal"]["source_id"] == finance["refund_id"] and impact["provider_receipt_asset_id"],
                "missing original refund receipt")
        records["finance"].update(refund_state=impact["refund"]["state"], journal=impact["journal"]["id"],
                                  receipt=impact["provider_receipt_asset_id"], period=list(month["period"]))
        fulfillment = seed.latest_event(world, "support.service_fulfilled",
                                        contract_service_id=customer["contract_service_id"])["payload"]
        records["standard"].update(fulfillment)
        trace = s.call("finance-operator", "GET", f"/finance/payments/{payment}/trace").body
        recognition = trace["recognitions"][0]["recognition_id"]
        body = finance_qa.refund_body(s, customer, 500, recognition=recognition, earned=500)
        preview = s.call("finance-operator", "POST", "/finance/refunds/preview", body).body
        draft = s.call("finance-operator", "POST", "/finance/refunds",
                       {**body, "preview_sha256": preview["preview_sha256"]})
        records["finance"].update(pending=draft.body["id"], preview=preview["preview_sha256"],
                                  request_evidence=body["customer_request_evidence_id"])
        provider.register("refund:" + draft.body["id"], "timeout")
        records["finance"].update(review_evidence=s.asset("合成獨立覆核").asset_id, recognition=recognition)
        records["audit"] = uat.seal_audit_sample(client)
        upgrade((s, authority, standard, customer), records)
        records["sales"] = {}
        for i in range(1, 8):
            source = f"S{i:02}"
            rows = crm.generate(s, source).body["decisions"]
            records["sales"][source] = [r["opportunity_id"] for r in rows if r["reason"] == "assigned"]
        material = compliance.write(client, "/materials", compliance.draft(client))
        require(material.status_code == 201, "compliance draft")
        records["material"] = material.json()["id"]
        submitted = compliance.write(client, f"/materials/{records['material']}/submissions",
                                      compliance.target(material.json()["versions"][0]), version=1)
        require(submitted.status_code == 200, "compliance submission")
        complaint = uat.service.open_case(s, customer["customer_id"], "complaint")
        evidence = s.asset("合成移交").asset_id
        uat.service.handoff(s, complaint.body["id"], complaint.etag, "compliance", evidence)
        records["support"].update(complaint=complaint.body["id"], evidence=evidence)
        case_id = records["support"]["case_id"]
        path = "/service-cases/" + case_id
        current = s.call("service-supervisor", "GET", path)
        assigned = s.call("service-supervisor", "POST", path + "/assignment", {
            "assignee_id": s.actor("service-agent"), "reason_code": "billing_queue",
        }, etag=current.etag)
        draft = s.call("service-agent", "POST", path + "/response-drafts", {
            "knowledge_version": seed.KNOWLEDGE_VERSION, "approved_source_refs": [business["knowledge_source_ref"]],
            "intent": "billing_explanation", "requested_tone": "professional", "model_policy_version": "policy-v1",
        }, etag=assigned.etag)
        records["support"].update(draft=draft.body["id"], source=business["knowledge_source_ref"])
        records["registration"] = registrations(s)
        records["catalog"] = []
        for version in (1, 2):
            payload = catalog_qa.catalog_snapshot(str(uuid4()), source_version=version, verified=version == 2)
            row = catalog_qa.ingest(client, payload, f"catalog-v{version}").json()
            records["catalog"].append({"id": row["id"], "state": row["listing_state"]})
        return {"failures": list(world.failures)}

    with patch.object(PlatformRuntime, "bootstrap", start), patch.object(seed, "run", populate):
        yield


def upgrade(platform, records):
    s, _, _, customer = platform
    sub = uat.subscription
    catalog = sub.catalog

    def matched(summary, now):
        return tuple(tuple(replace(row, portfolio_ref="MODEL-SYN-01") if row.portfolio_ref == "model-a"
                           else row for row in rows) for rows in catalog(summary, now))

    with patch.object(sub, "catalog", matched):
        initial = sub.model_checkout(platform, ["MODEL-SYN-01", "model-b"])
    application = initial["application_id"]
    contract = sub.check_and_accept(s, customer["customer_id"], initial)
    s.world.tick()
    sub.pay(s, customer["customer_id"], contract, application, "2400.00")
    progress = s.call("member-a", "GET", f"{sub.APPLICATIONS}/{application}").body
    require(progress["contract_state"] == "effective", "upgrade failed")
    records["upgrade"] = {"application_id": application, "contract_id": contract,
                          "preceding_contract_id": progress["preceding_contract_id"],
                          "handoff": progress["handoff_id"], "evaluation": progress["evaluation_version"],
                          "signature": progress["customer_signature"]["id"], "payment": progress["payment"]["id"],
                          "entitlements": progress["entitlement"]["active_ids"],
                          "models": progress["legendflow"]["receipt"]["portfolio_refs"]}
    # A second selection must not change the effective contract on rejection.
    path = "/member/portfolio-matching"
    view = s.call("member-a", "GET", path)
    handoff = s.call("member-a", "POST", path + "/selection", {
        "action": "select", "portfolio_refs": ["model-b"],
    }, etag=view.etag).body["handoff_id"]
    rejected = s.call("member-a", "POST", sub.APPLICATIONS, {
        "plan_id": "model_signal", "preceding_contract_id": customer["contract_id"], "handoff_id": handoff,
    }).body
    signature = sub.sign(s, customer["customer_id"], rejected)
    application = rejected["application_id"]
    current = s.call("cms-operator", "GET", f"/applications/{application}")
    s.call("company-acceptor", "POST", f"/applications/{application}/company-acceptance", {
        "decision": "reject", "package_version_id": rejected["package_version_id"],
        "customer_signature_id": signature, "reason_code": "upgrade_rejected",
    }, etag=current.etag)
    s.world.tick()
    staff = s.call("suitability-reviewer", "GET", f"/customers/{customer['customer_id']}/portfolio-matching")
    assessment = staff.body["assessment_ref"]
    records["upgrade"].update(rejected=application, rejected_handoff=handoff, assessment=assessment)
    # The signed upgrade generated a new M03 revision. Attach the same market policy to that revision.
    sub.ready_profile(s.client, s.world, {"customer_id": customer["customer_id"],
                                         "suitability_assessment_id": assessment}, markets={"US"})
    s.world.tick()
    for choice in ("decline", "resume"):
        selection = s.call("member-a", "GET", path)
        if selection.body["handoff_id"] or selection.body["declined"]:
            s.call("member-a", "POST", path + "/selection", {
                "action": choice, "portfolio_refs": [],
            }, etag=selection.etag)


def intake(client, event):
    accepted = post_event(client, event)
    require(accepted.status_code == 202 and accepted.json()["status"] == "accepted", "intake")
    duplicate = post_event(client, event)
    require(duplicate.json() == {**accepted.json(), "status": "duplicate"}, "duplicate")
    return f"{CASES}/{accepted.json()['decision_case_id']}"


def publication(s, event, code, recipient, other):
    path = intake(s.client, event)
    record = s.client.get(path, headers=identity())
    formal = publish_and_check(s, record, code, recipient, other)
    assigned = s.client.get(path, headers=identity()).json()
    pub, = [p for p in s.call("service-agent", "GET", "/publications").body["items"]
            if p["report_version_id"] == formal["id"]]
    receipt, = [r for r in s.call("delivery-operator", "GET", "/deliveries").body["items"]
                if r["publication_id"] == pub["id"]]
    signed = s.call("analyst", "GET", "/report-versions/" + formal["id"]).body
    require(signed["signature_id"] == pub["signature_id"] and signed["signed_file_sha256"]
            and signed["bundle_manifest_sha256"] == pub["bundle_manifest_sha256"]
            and signed["channel_texts"][0]["body_sha256"] == receipt["content_sha256"]
            and signed["decision_scope"]["event_id"] == event["event_id"], "broken publication lineage")
    row = dict(signature=pub["signature_id"], audience=pub["audience_snapshot_id"],
               policy_sha256=signed["audience_policy"]["audience_policy_sha256"],
               snapshot_sha256=pub["audience"]["snapshot_sha256"], signed_sha256=signed["signed_file_sha256"],
               report_sha256=signed["report_content_sha256"], recommendation=formal["recommendation_version_ids"][0],
               event=event["event_id"], decision=assigned["id"], review=assigned["review_case_id"],
               version=formal["id"], reviews=[r["id"] for r in formal["reviews"]],
               bundle=formal["bundle_manifest_sha256"], publication=pub["id"], delivery=receipt["id"],
               entitlement=receipt["entitlement_id"], customer=receipt["customer_id"], content=receipt["content_sha256"])
    if pub["audience"]["kind"] == "model":
        row.update(delivered_receipt(s, receipt))
    return row


def delivered_receipt(s, message):
    """M09 synthetic boundary from qa/test_ux_v4_analytics. Replay one event with a fresh nonce."""
    key = IntegrationKey("synthetic-uat-channel", s.world.tenant_id, token_bytes(32),
                         CHANNEL_PROVIDER_NAME[message["channel"]])
    s.service("M09", "integration_keys").register(key)
    path = "/webhooks/message-receipts"
    event = str(uuid4())
    raw = json.dumps({
        "event_id": event, "delivery_id": message["id"], "provider_message_ref": message["provider_message_ref"],
        "provider_status": "delivered", "provider_occurred_at": seed.iso(utc_now()),
        "provider_receipt_asset_id": s.asset("synthetic model delivery").asset_id,
    }).encode()

    def notify():
        headers = s.webhook_headers(key.key_id, epoch=True)
        material = "\n".join((headers["X-Webhook-Timestamp"], headers["X-Webhook-Nonce"],
                              "POST", "/api/v1" + path, sha256(raw).hexdigest()))
        headers["X-Webhook-Signature"] = hmac.new(key.secret, material.encode(), sha256).hexdigest()
        return s.call(None, "POST", path, raw=raw, headers=headers, expect=(202,)).body

    first, repeated = notify(), notify()
    require(first["status"] == "accepted" and repeated["status"] == "duplicate"
            and repeated["receipt_id"] == first["receipt_id"], "delivery receipt was not deduplicated")
    return dict(receipt=first["receipt_id"], receipt_event=event)


def extend(s, records):
    """Run after X6, whose helper needs the single initial member event."""
    client = s.client
    model = event_from(client, "model")
    with MonkeyPatch.context() as mp:
        route, binding, event = bound_event(s, mp)
    adoption, = s.call("member-b", "GET", route).body["decisions"]
    records["model"] = publication(s, model, uat.subscription.MODEL_SIGNAL_SUBSCRIPTION,
                                   records["standard"], "member-b")
    require(records["model"]["entitlement"] in records["upgrade"]["entitlements"], "wrong model entitlement")
    records["private"] = dict(contract=route.split("/")[-1], portfolio=event["portfolio"]["portfolio_ref"],
                              authorization=str(binding.authorization_id), adoption_decision=adoption["decision_id"],
                              **publication(s, event, uat.private.SYNTHETIC_MEMBER_SERVICE_CODE,
                                            {"member": "member-b", "customer_id": str(binding.customer_id)}, "member-a"))
    conflict = dict(model, event_id=str(uuid4()))
    path = intake(client, conflict)
    changed = post_event(client, dict(conflict, event_version=2, rationale="異版內容"))
    require(changed.status_code == 409 and changed.json()["code"] == "DECISION_HASH_CONFLICT", "quarantine")
    records["conflict"] = dict(event=conflict["event_id"], decision=path.split("/")[-1])
    path = intake(client, dict(model, event_id=str(uuid4())))
    taken = action(client, client.get(path, headers=identity()), "take")
    missing = action(client, taken, "request_evidence")
    require(missing.json()["state"] == "needs_evidence", "return to source")
    records["return"] = missing.json()["id"]
    draft_path = intake(client, dict(model, event_id=str(uuid4())))
    taken = action(client, client.get(draft_path, headers=identity()), "take")
    received = action(client, taken, "supplement")
    assigned = action(client, received, "assign_research", actor="research-supervisor",
                      analyst_id=s.actor("analyst"))
    require(assigned.status_code == 200, "draft assignment failed")
    records["draft"] = assigned.json()["review_case_id"]
    scroll(s, records)
    # Referring the original payment changes clearance. Use F16 after delivery checks.
    records["aml"] = {"refer_last": records["standard"]["payment_id"]}
    require(not s.world.failures, "manual event relay failed")


def scroll(s, records):
    channel = s.service("M09", "channel_send")
    keys = []

    def timeout(channel, destination_fingerprint, idempotency_key, content_sha256):
        keys.append(idempotency_key)
        return SendOutcome("timeout")

    with patch.object(channel, "send", timeout):
        for index in range(12):
            seed.publish_research(seed.Seeder(s.client, s.world), instrument=str(8000 + index),
                                  title=f"合成捲動研究 {index + 1}")
    rows = s.call("delivery-operator", "GET", "/deliveries").body["items"]
    ids = {r["publication_id"]: r["id"] for r in rows}
    require(len(set(keys)) == 12, f"scroll cohort {len(keys)}")
    # The API only enables handoff after a lookup. Keep this original unknown
    # until the next authenticated lookup, with the same fake provider key.
    uid = ids[keys[0].split(":")[0]]
    original = uat.recovery.get(s.client, "delivery", uid, "delivery-operator")
    checked = uat.recovery.act(s.client, "delivery", original, "delivery-operator")
    require(checked.status_code == 200 and checked.json()["state"] == "unknown", "initial lookup failed")
    handed = uat.recovery.act(s.client, "delivery", checked, "delivery-operator",
                              "handoff", reason="provider_confirmation_required")
    require(handed.status_code == 200, "delivery handoff failed")
    channel.seed_accepted(keys[0], "synthetic-original-message")
    records["recovery"] = {"recoverable": uid,
                           "unknown": [ids[key.split(":")[0]] for key in keys[1:]]}


def registrations(s):
    records = []
    for i in range(2):
        proof = profile._register_legendflow_proof(s.client.app.state.runtime, subject=f"uat-registration-{i}",
                                                  email="uat-duplicate@synthetic.invalid")
        identifier = str(uuid4())
        endpoint = "/webhooks/legendflow/registrations"
        event = profile._registration(identifier, 1, "unsubmitted", proof_ref=proof)
        first = s.call("legendflow-adapter", "POST", endpoint, event).body
        customer = first["customer_id"]
        require(s.call("legendflow-adapter", "POST", endpoint, event).body["customer_id"] == customer, "replay")
        records.append({"registration": identifier, "customer": customer})
        if i == 0:
            answer = profile._asset(s.client, customer, "合成答案", "synthetic answers")
            file = profile._asset(s.client, customer, "合成附件", "synthetic attachment")
            event = profile._registration(identifier, 2, "submitted", proof_ref=proof, customer_id=customer,
                                          answer=answer, attachment=file, readable=False)
            s.call("legendflow-adapter", "POST", endpoint, event)
    return records
