"""UC-03-C step 5: a suitability conclusion only reaches the services it decides.

The contract here sells two services. It is signed, assessed, accepted and paid through HTTP. Manual
suspension, termination and re-evaluation use the published commands too. Only a lapsed AML clearance is
stated at its synthetic source, because no command withdraws one.
"""
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import TAX_CODE, TAX_MAPPING_VERSION, iso
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_compliance import CompanyAuthorityFixture
from qa.test_ux_v4_matching import TwoTenantAuthenticator
from tests.modules.matching.test_ux5_matching_subflow_behavior import HIGH_RISK, RESEARCH, Desk, product_gap, required


BOTH = [RESEARCH, HIGH_RISK]


class TwoServiceSeeder(synthetic_seed.Seeder):
    """The standard onboarding, with a package, an application and an assessment that cover both services."""

    def call(self, persona, method, path, body=None, **kwargs):
        if method == "POST" and path in {"/contract-packages", "/applications"} or path.endswith("/suitability-assessments"):
            body = dict(body)
            if "service_selections" in body:
                row, = body["service_selections"]
                body["service_selections"] = [{**row, "service_code": code} for code in BOTH]
            else:
                body["service_codes"] = BOTH
        return super().call(persona, method, path, body, **kwargs)


class ServiceDesk(Desk):
    def states(self):
        return {code: state for (_, code), state in self.services().items()}

    def entitlement(self, code=RESEARCH):
        rows = self.read(f"/api/v1/customers/{self.customer}/entitlements", "contract-operator")["items"]
        return next(row for row in rows if row["service_code"] == code)

    def suspend(self, code=RESEARCH, reason="synthetic_manual_hold"):
        """The contract supervisor stops one service by hand."""
        evidence = self.seeder.asset(f"suspension evidence {uuid4()}", content="synthetic suspension evidence")
        row = self.entitlement(code)
        return self.send(f"/api/v1/entitlements/{row['id']}/suspension", {
            "reason_code": reason, "evidence_ref": evidence.asset_id}, version=row["version"], actor="contract-supervisor")

    def evaluate(self):
        """Like ``recheck``, for a contract that may have ended."""
        url = f"/api/v1/contracts/{self.active['contract_id']}"
        response = self.send(url + "/entitlement-evaluations", {
            "cause_event_id": str(uuid4()), "policy_version": "synthetic-recheck-v1",
        }, version=self.read(url, "contract-operator")["version"], actor="entitlement-service")
        assert response.status_code == 202, response.text

    def deny_high_risk(self):
        """The rule denies only the high-risk service of a joint assessment."""
        self.assess(BOTH, "not_suitable", "low")
        self.world.tick()

    def reassess(self, services, risk="medium"):
        self.assess(services, risk=risk)
        self.world.tick()
        self.recheck()


@pytest.fixture
def onboarding():
    authority = CompanyAuthorityFixture()
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), company_approvals=authority,
                                        authenticator=TwoTenantAuthenticator())
    with TestClient(create_app(runtime)) as client:
        seeder = TwoServiceSeeder(client, existing_world(runtime))
        yield seeder, authority, synthetic_seed.seed_configuration(seeder)


def onboard(onboarding):
    seeder, authority, configuration = onboarding
    active = synthetic_seed.onboard_customer(
        seeder, configuration, "member-a", "合成雙服務會員", "+886900008701", stop_after="accepted")
    return ServiceDesk((seeder, authority, configuration, active))


def pay(desk):
    s, contract_id = desk.seeder, desk.active["contract_id"]
    services = s.call("contract-operator", "GET", f"/contracts/{contract_id}").body["services"]
    assert {row["service_code"] for row in services} == set(BOTH)
    invoice = s.call("finance-operator", "POST", "/finance/invoices", {
        "customer_id": desk.customer, "contract_id": contract_id, "invoice_date": s.now.date().isoformat(),
        "due_date": (s.now + timedelta(days=14)).date().isoformat(), "invoice_type": "service",
        "lines": [{"contract_service_id": row["contract_service_id"], "service_code": row["service_code"],
                   "service_period_start": row["service_period_start"][:10], "service_period_end": row["service_period_end"][:10],
                   "quantity": 1, "untaxed_service_amount": {"amount": "34285.71", "currency": "TWD"},
                   "tax_amount": {"amount": "1714.29", "currency": "TWD"}, "tax_code": TAX_CODE,
                   "tax_mapping_version": TAX_MAPPING_VERSION} for row in services],
    }).body["id"]
    total = {"amount": "72000.00", "currency": "TWD"}
    intent = s.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": desk.active["application_id"], "invoice_id": invoice, "amount": total,
        "method": "card", "return_route": "application_progress"}).body["id"]
    receipt = s.asset(f"payment receipt {intent}", content="synthetic card payment receipt")
    s.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": f"ptx-{intent[:8]}", "payment_intent_id": intent,
        "status": "paid", "amount": total, "provider_occurred_at": iso(s.now), "evidence_asset_id": receipt.asset_id,
    }, headers=s.webhook_headers("payment-provider-01"))
    s.world.tick()


@pytest.fixture
def desk(onboarding):
    desk = onboard(onboarding)
    pay(desk)
    assert desk.states() == {RESEARCH: "active", HIGH_RISK: "active"}
    return desk


# ---- the conclusion of each service -----------------------------------------


def test_r2_company_acceptance_still_refuses_after_only_the_other_service_is_reassessed(onboarding, monkeypatch):
    """The later assessment says nothing about the denied service, so the denial stands."""
    seeder, authority, configuration = onboarding
    call, refused = seeder.call, []

    def before_acceptance(persona, method, path, body=None, **kwargs):
        if not path.endswith("/company-acceptance"):
            return call(persona, method, path, body, **kwargs)
        monkeypatch.setattr(seeder, "call", call)
        application = path.split("/")[2]
        customer = call("cms-operator", "GET", f"/applications/{application}").body["customer_id"]
        desk = ServiceDesk((seeder, authority, configuration, {
            "customer_id": customer, "application_id": application, "kyc_submission_id": body["kyc_submission_id"],
            "suitability_assessment_id": body["suitability_assessment_id"]}))

        def accept():
            current = call("cms-operator", "GET", f"/applications/{application}")
            return call(persona, method, path, {**body, "suitability_assessment_id": desk.assessment},
                        etag=current.etag, expect=(200, 422))

        for services, decision in ((BOTH, "not_suitable"), ([RESEARCH], "suitable")):
            desk.assess(services, decision, "low")
            seeder.world.tick()
            response = accept()
            refused.append((response.status, response.body.get("code")))
            assert refused[-1] == (422, "gate_not_satisfied"), (services, response.body)
        # Only an assessment of the denied service itself lifts the denial.
        desk.assess([HIGH_RISK])
        seeder.world.tick()
        return accept()

    monkeypatch.setattr(seeder, "call", before_acceptance)
    accepted = onboard(onboarding)
    assert len(refused) == 2 and accepted.active["contract_id"]


@product_gap("Q1", "同一契約只否決一項服務，另一項也被停")
def test_q1_a_denial_of_one_service_leaves_the_other_one_active(desk):
    desk.deny_high_risk()
    desk.recheck()
    states = desk.states()
    assert states[HIGH_RISK] == "suspended"
    required(states[RESEARCH] == "active", states)


@product_gap("G16", "已重評的服務應恢復，未重評的服務應維持否決")
def test_r2_reassessing_one_service_never_lifts_the_denial_of_the_other(desk):
    desk.deny(*BOTH)
    assert set(desk.states().values()) == {"suspended"}
    desk.reassess([RESEARCH])
    states = desk.states()
    assert states[HIGH_RISK] == "suspended"
    required(states[RESEARCH] == "active", states)
    desk.reassess([HIGH_RISK])
    assert set(desk.states().values()) == {"active"}


# ---- what may resume ---------------------------------------------------------


@product_gap("G16", "適合度恢復後，原服務沒有恢復途徑")
def test_g16_a_service_resumes_only_once_every_other_condition_is_met(desk):
    desk.deny(*BOTH)
    gates, subject = desk.world.service("M02", "gates"), (desk.world.tenant_id, desk.active["application_id"])
    clearance = gates.clearance_port().current(*subject)
    gates.set_clearance(*subject, replace(clearance, expires_at=desk.now - timedelta(days=1)))
    desk.reassess(BOTH)
    assert set(desk.states().values()) == {"suspended"}
    gates.set_clearance(*subject, clearance)
    desk.recheck()
    states = desk.states()
    required(set(states.values()) == {"active"}, states)
    assert all(desk.entitlement(code)["restriction_codes"] == [] for code in BOTH)


def test_a_manual_suspension_before_the_denial_is_not_lifted_by_a_later_suitable_assessment(desk):
    assert desk.suspend().status_code == 200
    desk.deny(*BOTH)
    desk.reassess(BOTH)
    row = desk.entitlement()
    assert (row["state"], row["restriction_codes"]) == ("suspended", ["synthetic_manual_hold"])


@product_gap("R1", "服務已因適合度暫停時，人工暫停沒有留下原因")
def test_r1_a_manual_suspension_after_the_denial_keeps_its_reason_and_is_not_lifted(desk):
    desk.deny(*BOTH)
    before = desk.entitlement()
    assert desk.suspend().status_code == 200
    row = desk.entitlement()
    required("synthetic_manual_hold" in row["restriction_codes"], row["restriction_codes"])
    assert row["version"] == before["version"] + 1 and row["last_decision_id"] != before["last_decision_id"]
    desk.reassess(BOTH)
    assert desk.states() == {RESEARCH: "suspended", HIGH_RISK: "active"}
    assert "synthetic_manual_hold" in desk.entitlement()["restriction_codes"]


def test_a_terminated_contract_never_resumes(desk):
    desk.deny(*BOTH)
    url = f"/api/v1/contracts/{desk.active['contract_id']}"
    request = desk.seeder.asset("termination request", content="synthetic termination request", customer_id=desk.customer)
    ended = desk.send(url + "/termination", {
        "requested_at": iso(desk.now), "effective_at": iso(desk.now), "reason_code": "synthetic_termination",
        "customer_request_evidence_id": request.asset_id, "refund_evaluation_required": False,
    }, version=desk.read(url, "contract-operator")["version"], actor="contract-operator")
    assert ended.status_code == 200, ended.text
    desk.assess(BOTH)
    desk.world.tick()
    desk.evaluate()
    assert set(desk.states().values()) == {"revoked"}


def test_an_ended_service_period_never_resumes(desk, monkeypatch):
    desk.deny(*BOTH)
    ended = desk.now + timedelta(days=400)
    monkeypatch.setattr(desk.world.service("M02", "service"), "_clock", lambda: ended)
    desk.reassess(BOTH)
    assert not {"active", "eligible"} & set(desk.states().values())
