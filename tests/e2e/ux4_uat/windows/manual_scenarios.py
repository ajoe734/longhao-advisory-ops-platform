"""One manual Workbench world. Synthetic ports only, with real HTTP commands."""
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from pytest import MonkeyPatch

from longhao_platform import synthetic_seed as seed
from longhao_platform.app import PlatformRuntime
from modules.legendflow_delivery.ports import FakeChannelSendPort, SendOutcome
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
        # serve-workbench sets a blanket timeout. Scope it to the scroll cohort.
        channel.send = FakeChannelSendPort.send.__get__(channel)
        standard = seed.seed_configuration(s)
        business = seed.seed_business_configuration(s)
        customer = seed.onboard_customer(s, standard, "member-a", "合成客戶甲", "+886900000101", salesperson="sales")
        customer["assignment_id"] = seed.assign_owner(s, customer["customer_id"], "sales")
        delivery = uat.fulfill_standard(s, customer)
        receipt, = s.call("delivery-operator", "GET", "/deliveries").body["items"]
        month = seed.close_month(s, business)
        case = seed.service_case(s, customer, business, answer=True)
        finance = seed.finance_operations(s, customer, month, case)
        records.update(tenant=world.tenant_id, standard={**customer, "delivery_id": delivery,
                       "publication_id": receipt["publication_id"]}, finance={**finance, **case},
                       support=seed.service_case(s, customer, business, answer=False))
        uat.recover_refund(s, finance["refund_id"], customer["payment_id"])
        records["audit"] = uat.seal_audit_sample(client)
        upgrade((s, authority, standard, customer), records)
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
                          "preceding_contract_id": customer["contract_id"],
                          "models": progress["legendflow"]["receipt"]["portfolio_refs"]}
    # A second selection must not change the effective contract on rejection.
    with patch.object(sub, "prepare_catalog", lambda _: None):
        sub.test_reject_upgrade(platform)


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
    return dict(event=event["event_id"], decision=assigned["id"], review=assigned["review_case_id"],
                version=formal["id"], reviews=[r["id"] for r in formal["reviews"]],
                bundle=formal["bundle_manifest_sha256"], publication=pub["id"], delivery=receipt["id"],
                customer=receipt["customer_id"], content=receipt["content_sha256"])


def extend(s, records):
    """Run after X6, whose helper needs the single initial member event."""
    client = s.client
    model = event_from(client, "model")
    with MonkeyPatch.context() as mp:
        route, binding, event = bound_event(s, mp)
    records["model"] = publication(s, model, uat.subscription.MODEL_SIGNAL_SUBSCRIPTION,
                                   records["standard"], "member-b")
    records["private"] = dict(contract=route.split("/")[-1], portfolio=event["portfolio"]["portfolio_ref"],
                              authorization=str(binding.authorization_id),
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
    scroll(s, records)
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
    require(len(set(keys)) == 12, "scroll cohort")
    channel.seed_accepted(keys[0], "synthetic-original-message")
    records["recovery"] = {"recoverable": ids[keys[0].split(":")[0]],
                           "unknown": [ids[key.split(":")[0]] for key in keys[1:]]}
