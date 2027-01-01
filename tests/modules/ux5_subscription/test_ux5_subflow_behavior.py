"""UC-04-A to UC-04-D subflow behavior verification through composed HTTP APIs.

Maps to project/ux-v5-workpackets/UX5-SUBSCRIPTION.md section 4 (4 normal cases
and 9 exception cases). Completely self-contained: does not import from qa/ or
any other directory's conftest.py. All identities, assets, payments, signatures,
and external provider callbacks are synthetic. State written directly into fakes
(rather than through HTTP) is listed per case in ux5-subflow-behavior.md section 5.1.

Known product gaps are isolated in dedicated ``@pytest.mark.xfail(strict=True)``
tests so they are reported separately and never counted as passed. Only
``SpecGap`` is an expected failure there: a broken precondition or an unexpected
HTTP status fails the run instead of hiding behind the xfail.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys
import time
from typing import Any
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[3]
for _path in (str(ROOT / "apps" / "api" / "src"), str(ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_world import SyntheticWorld, existing_world, latest_event
from modules.compliance.gate import (
    CAPABILITIES,
    CUSTOMER_DISPLAY,
    MODEL_SIGNAL_SUBSCRIPTION,
    SERVICE_ACTIVATION,
    VerifiedCompanyApproval,
)
from modules.contracts_entitlements.domain import canonical_hash, wire_time
from modules.matching.domain import Listing, Offer
import modules.subscriptions.service as subscriptions_module
from tests.modules.contracts_entitlements.termination import termination_request


STD_SERVICE_CODE = "RESEARCH_ACCESS"
MODEL_SERVICE_CODE = MODEL_SIGNAL_SUBSCRIPTION
TAX_CODE = "TW-VAT-5"
TAX_MAPPING_VERSION = "tax-2026"
RECOGNITION_POLICY_VERSION = "service_period_straight_line_v1"

SUB_PLANS = "/subscriptions/plans"
SUB_APPS = "/subscriptions/applications"


ANY_STATUS = tuple(range(200, 600))


class SpecGap(AssertionError):
    """The specified behavior is missing; the only failure an xfail here accepts."""


def _require_spec(satisfied: bool, observed: Any) -> None:
    if not satisfied:
        raise SpecGap(f"observed: {observed}")


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _tax_split(total: str) -> tuple[str, str]:
    total_dec = Decimal(total)
    untaxed = (total_dec / Decimal("1.05")).quantize(Decimal("0.01"))
    tax = total_dec - untaxed
    return format(untaxed, "f"), format(tax, "f")


class SyntheticApprovalAuthority:
    """In-memory CompanyApprovalPort granting synthetic approvals for test runs."""

    def __init__(self, tenant_id: UUID = SYNTHETIC_TENANT_ID) -> None:
        self.tenant_id = tenant_id
        self.approvals: dict[tuple[UUID, str], VerifiedCompanyApproval] = {}
        self._version = 0

    def approve(self, capability: str, *permissions: str) -> None:
        self._version += 1
        now = datetime.now(timezone.utc)
        digest = hashlib.sha256(f"synthetic-approval:{capability}:{self._version}".encode()).hexdigest()
        self.approvals[(self.tenant_id, capability)] = VerifiedCompanyApproval(
            id=uuid4(),
            tenant_id=self.tenant_id,
            capability=capability,  # type: ignore[arg-type]
            version=self._version,
            permissions=frozenset(permissions),  # type: ignore[arg-type]
            evidence_sha256=digest,
            effective_from=now - timedelta(days=1),
            valid_until=now + timedelta(days=365),
        )

    def current(self, tenant_id: UUID, capability: str) -> VerifiedCompanyApproval | None:
        return self.approvals.get((tenant_id, capability))


@dataclass
class HttpResult:
    status: int
    body: Any
    etag: str
    headers: Any


class SubscriptionHarness:
    """Self-contained HTTP + SyntheticWorld driver for UC-04 subflow tests."""

    def __init__(self, client: TestClient, world: SyntheticWorld, authority: SyntheticApprovalAuthority) -> None:
        self.client = client
        self.world = world
        self.authority = authority
        self.now = datetime.now(timezone.utc)
        self.std_package_id = ""
        self.std_package_sha256 = ""
        self.model_package_id = ""
        self.model_package_sha256 = ""

    def call(
        self,
        persona: str,
        method: str,
        path: str,
        body: Any = None,
        *,
        etag: str | None = None,
        key: str | None = None,
        headers: dict[str, str] | None = None,
        expect: tuple[int, ...] = (200, 201, 202),
    ) -> HttpResult:
        req_headers: dict[str, str] = {"Authorization": PERSONAS_BY_KEY[persona].authorization}
        if method != "GET":
            req_headers["Idempotency-Key"] = key or f"ux5-sub-{uuid4()}"
        if etag is not None:
            req_headers["If-Match"] = etag
        if headers:
            req_headers.update(headers)
        resp = self.client.request(
            method,
            f"/api/v1{path}",
            json=body if method != "GET" else None,
            headers=req_headers,
        )
        try:
            payload = resp.json()
        except ValueError:
            payload = resp.text
        assert resp.status_code in expect, (
            f"{persona} {method} {path} expected {expect}, got {resp.status_code}: "
            f"{json.dumps(payload, ensure_ascii=False)[:1200]}"
        )
        return HttpResult(resp.status_code, payload, resp.headers.get("ETag", ""), resp.headers)

    def asset(self, label: str, **kwargs: Any):
        return self.world.register_asset(label, **kwargs)

    def actor_id(self, persona: str) -> str:
        return str(PERSONAS_BY_KEY[persona].id)

    def service(self, module_id: str, name: str):
        found = self.world.service(module_id, name)
        assert found is not None, f"{module_id}.{name} not exposed on SyntheticWorld"
        return found

    def m01_state(self):
        return self.world.modules["M01"].repository.snapshot()

    def m02_state(self):
        return self.world.modules["M02"].repository.snapshot()

    def m14_state(self):
        return self.world.modules["M14"].repository.snapshot()

    def submissions_for(self, application_id: str) -> list[subscriptions_module.ActivationKey]:
        provider = self.service("M02", "legendflow_subscriptions")
        return [entry for entry in provider.submissions if entry[1] == application_id]

    def webhook_headers(self, key_id: str, *, epoch: bool = False, signature: str | None = None) -> dict[str, str]:
        out = {
            "X-Webhook-Timestamp": str(int(time.time())) if epoch else _iso(datetime.now(timezone.utc)),
            "X-Webhook-Nonce": uuid4().hex,
            "X-Integration-Key-Id": key_id,
        }
        if signature is not None:
            out["X-Webhook-Signature"] = signature
        return out

    def seed_configuration(self) -> None:
        self.service("M14", "tax_mappings").approve(self.world.tenant_id, TAX_CODE, TAX_MAPPING_VERSION)
        self.service("M02", "webhook").register_key("m02-signature-provider", self.world.tenant_id)
        for capability in CAPABILITIES:
            self.authority.approve(capability, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)

        self.std_package_id, self.std_package_sha256 = self._create_approved_package(
            "ADVISORY-STD", "2026.11", [STD_SERVICE_CODE]
        )
        self.model_package_id, self.model_package_sha256 = self._create_approved_package(
            "MODEL-SIGNAL", "2026.11", [MODEL_SERVICE_CODE]
        )

    def _create_approved_package(self, code: str, label: str, service_codes: list[str]) -> tuple[str, str]:
        doc = self.asset(f"contract package {code} {label}", content=f"synthetic terms {code} {label}")
        documents = [{
            "asset_id": doc.asset_id,
            "sha256": doc.sha256,
            "media_type": "application/pdf",
            "classification": "internal",
            "scan_status": "clean",
        }]
        pkg = self.call("contract-operator", "POST", "/contract-packages", {
            "package_code": code,
            "version_label": label,
            "service_codes": service_codes,
            "effective_from": _iso(self.now - timedelta(days=1)),
            "acceptance_terms_version": f"terms-{label}",
            "documents": documents,
        })
        self.call(
            "compliance-reviewer",
            "POST",
            f"/contract-packages/{pkg.body['id']}/approval",
            {"decision": "approve", "reason_code": "terms_reviewed"},
            etag=pkg.etag,
        )
        return pkg.body["id"], canonical_hash(documents)

    def consent(self, customer_id: str, purpose: str, label: str) -> str:
        current = self.call("cms-operator", "GET", f"/customers/{customer_id}")
        doc = self.asset(f"{label} {customer_id} {uuid4()}", content=f"synthetic {label}", customer_id=customer_id)
        recorded = self.call("cms-operator", "POST", f"/customers/{customer_id}/consents", {
            "purpose": purpose,
            "document_version": f"{purpose}-2026.11",
            "document_sha256": doc.sha256,
            "granted": True,
            "evidence_asset_id": doc.asset_id,
        }, etag=current.etag)
        return recorded.body["id"]

    def create_customer(self, member: str, display_name: str, phone: str) -> str:
        from modules.customer_identity_application.ports import VerifiedIdentity

        proof = self.asset(f"{member} identity proof {uuid4()}")
        self.service("M01", "identity_provider").register(proof.asset_id, VerifiedIdentity(
            "legendflow",
            f"synthetic:{member}",
            "https://legendflow.example.invalid",
            "longhao-ops",
            self.now,
            self.now + timedelta(days=30),
            "aal2",
            display_name,
            f"{member}@example.invalid",
            phone,
        ))
        customer_id = self.call("cms-operator", "POST", "/customers", {
            "external_system": "legendflow",
            "verified_identity_proof_ref": proof.asset_id,
            "display_name": display_name,
            "marketing_source_ref": "campaign:synthetic-ux5-sub",
        }).body["id"]
        self.world.link_customer(self.actor_id(member), customer_id)
        return customer_id

    def prepare_matching_handoff(
        self,
        member: str,
        customer_id: str,
        suitability_assessment_id: str,
        refs: tuple[str, ...] = ("model-a",),
        *,
        amount: str = "1200.00",
    ) -> tuple[str, tuple[Listing, ...], tuple[Offer, ...]]:
        assessment = self.call("suitability-reviewer", "GET", f"/suitability-assessments/{suitability_assessment_id}").body
        listings = tuple(
            Listing(ref, 1, f"合成模型 {ref}", "TW", "low", self.now, "desc-1", "核准通用說明")
            for ref in refs
        )
        offers = tuple(
            Offer(
                portfolio_ref=ref,
                listing_version=1,
                offer_version="offer-v1",
                package_version_id=self.model_package_id,
                service_code=MODEL_SERVICE_CODE,
                billing_interval="month",
                amount=amount,
                currency="TWD",
                tax_mapping_version=TAX_MAPPING_VERSION,
                valid_from=self.now - timedelta(days=1),
                valid_until=self.now + timedelta(days=60),
                service_name="模型訊號訂閱",
                term_months=1,
                qualifications=frozenset(),
            )
            for ref in refs
        )
        matching_inputs = self.service("M03", "matching_inputs")
        matching_inputs.set_catalog(listings, offers)
        matching_inputs.set_profile_facts(
            customer_id, assessment["id"], assessment["version"], allowed_risks={"low", "moderate"}, restricted_markets=()
        )
        self.world.tick()
        view = self.call(member, "GET", "/member/portfolio-matching")
        assert view.body["state"] == "eligible", view.body
        chosen = self.call(
            member,
            "POST",
            "/member/portfolio-matching/selection",
            {"action": "select", "portfolio_refs": list(refs)},
            etag=view.etag,
        )
        return chosen.body["handoff_id"], listings, offers

    def start_signature(
        self,
        persona: str,
        customer_id: str,
        application_id: str,
        package_id: str,
        package_sha256: str,
        *,
        expect: tuple[int, ...] = (202,),
    ) -> HttpResult:
        esign = self.consent(customer_id, "electronic_signing", "electronic signing consent")
        current = self.call("cms-operator", "GET", f"/applications/{application_id}")
        return self.call(persona, "POST", f"/applications/{application_id}/customer-signature", {
            "package_version_id": package_id,
            "package_sha256": package_sha256,
            "electronic_signing_consent_id": esign,
            "return_route": "application_progress",
        }, etag=current.etag, expect=expect)

    def sign_application(
        self,
        member: str,
        customer_id: str,
        application_id: str,
        package_id: str,
        package_sha256: str,
    ) -> str:
        session = self.start_signature(member, customer_id, application_id, package_id, package_sha256).body
        signed = self.asset(f"signed {application_id} {uuid4()}", content=f"synthetic signed {application_id}", customer_id=customer_id)
        verification = self.asset(f"sig-verify {application_id} {uuid4()}")
        self.call("signature-adapter", "POST", "/webhooks/customer-signatures", {
            "event_id": str(uuid4()),
            "provider_session_ref": session["provider_session_ref"],
            "application_id": application_id,
            "package_version_id": package_id,
            "document_sha256": package_sha256,
            "result": "signed",
            "signed_asset_id": signed.asset_id,
            "signed_file_sha256": signed.sha256,
            "provider_signed_at": _iso(self.now),
            "verification_evidence_asset_id": verification.asset_id,
        }, headers=self.webhook_headers("m02-signature-provider", signature="valid"))
        return latest_event(self.world, "application.customer_signed", application_id=application_id)["payload"]["customer_signature_id"]

    def complete_reviews(
        self,
        member: str,
        customer_id: str,
        application_id: str,
        signature_id: str,
        *,
        service_codes: list[str],
        aml_result: str = "clear",
        sync_matching_profile: bool = True,
    ) -> dict[str, str]:
        current = self.call("cms-operator", "GET", f"/applications/{application_id}")
        submission = self.call(member, "POST", f"/applications/{application_id}/kyc-submissions", {
            "form_version": "m03-kyc-form-v1",
            "customer_signature_id": signature_id,
        }, etag=current.etag)
        kyc_id = submission.body["id"]
        identity = self.asset(f"{member} id doc {uuid4()}", content=f"synthetic id {member}", customer_id=customer_id, classification="customer_confidential")
        upload = self.call(member, "POST", f"/kyc-submissions/{kyc_id}/document-uploads", {
            "document_type": "identity_front",
            "filename_extension": "png",
            "media_type": "image/png",
            "size_bytes": 20480,
            "sha256": identity.sha256,
        }, etag=submission.etag)
        doc_id = upload.body["asset_id"]
        self.world.tick()
        decl = self.consent(customer_id, "suitability_declaration", "kyc declaration")
        submitted = self.call(member, "POST", f"/kyc-submissions/{kyc_id}/submit", {
            "form_version": "m03-kyc-form-v1",
            "document_ids": [doc_id],
            "declaration_consent_id": decl,
            "answers": [
                {"question_id": "occupation", "answer_type": "text", "text_value": "工程師"},
                {"question_id": "identity_basis", "answer_type": "choice", "choice_codes": ["national_id"]},
            ],
        }, etag=upload.etag)
        self.call("kyc-reviewer", "POST", f"/kyc-submissions/{kyc_id}/decision", {
            "decision": "approve",
            "identity_verification_method": "manual_document_review",
            "verification_evidence_ids": [doc_id],
            "reason_code": "evidence_confirmed",
            "next_review_due_at": _iso(self.now + timedelta(days=365)),
        }, etag=submitted.etag)
        current = self.call("cms-operator", "GET", f"/applications/{application_id}")
        assessment_resp = self.call("suitability-reviewer", "POST", f"/applications/{application_id}/suitability-assessments", {
            "kyc_submission_id": kyc_id,
            "questionnaire_version": "m03-suitability-questionnaire-v1",
            "rule_version": "m03-suitability-rule-v1",
            "service_codes": service_codes,
            "decision": "suitable",
            "answers": [
                {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]},
                {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"},
            ],
            "conditions": [],
            "reason_code": "rule_pass",
            "next_review_due_at": _iso(self.now + timedelta(days=180)),
        }, etag=current.etag)
        assessment_id = assessment_resp.body["id"]
        if sync_matching_profile:
            assessment_version = assessment_resp.body["version"]
            self.service("M03", "matching_inputs").set_profile_facts(
                customer_id, assessment_id, assessment_version, allowed_risks={"low", "moderate"}, restricted_markets=()
            )

        aml_consent = self.consent(customer_id, "aml_declaration", "aml declaration")
        answers = self.asset(f"{member} aml answers {uuid4()}", content=f"synthetic aml {member}", customer_id=customer_id, classification="aml_restricted")
        self.call(member, "POST", f"/applications/{application_id}/aml-declarations", {
            "form_version": "aml-decl-v1",
            "declaration_consent_id": aml_consent,
            "restricted_answer_asset_id": answers.asset_id,
            "restricted_document_ids": [identity.asset_id],
            "customer_signature_id": signature_id,
        })
        screening_id = self.screen_aml(customer_id, application_id, kyc_id, identity.asset_id, aml_result)
        clearance_id = latest_event(self.world, "business_clearance.changed", application_id=application_id)["payload"]["clearance_id"]
        self.world.tick()
        return {
            "kyc_submission_id": kyc_id,
            "suitability_assessment_id": assessment_id,
            "business_clearance_id": clearance_id,
            "screening_id": screening_id,
            "identity_asset_id": identity.asset_id,
        }

    def screen_aml(
        self,
        customer_id: str,
        application_id: str,
        kyc_submission_id: str,
        identity_asset_id: str,
        result: str,
        *,
        reason_code: str = "application_intake",
    ) -> str:
        screening_id = self.call("aml-officer", "POST", "/aml/screenings", {
            "application_id": application_id,
            "customer_id": customer_id,
            "kyc_submission_id": kyc_submission_id,
            "screening_policy_version": "policy-v1",
            "scope": ["sanctions", "pep"],
            "restricted_identity_asset_id": identity_asset_id,
            "reason_code": reason_code,
        }).body["id"]
        self.world.tick()
        scr_asset = self.asset(f"screening result {screening_id}", content=f"synthetic {result}", classification="aml_restricted")
        self.call("aml-adapter", "POST", "/webhooks/aml-screenings", {
            "event_id": str(uuid4()),
            "screening_id": screening_id,
            "provider_ref": "synthetic-watchlist:sanctions",
            "list_version": "list-2026.11",
            "screened_at": _iso(self.now),
            "result": result,
            "restricted_result_asset_id": scr_asset.asset_id,
            "result_sha256": scr_asset.sha256,
        }, headers=self.webhook_headers("integration-adapter-001", epoch=True))
        return screening_id

    def resolve_aml_case(self, application_id: str, decision: str) -> str:
        """Officer investigates, supervisor decides; returns the resulting clearance id."""
        cases = self.call("aml-officer", "GET", f"/aml/cases?reference={application_id}").body["items"]
        assert len(cases) == 1, cases
        path = f"/aml/cases/{cases[0]['id']}"
        note = self.asset(f"aml note {application_id} {uuid4()}", content="synthetic investigation", classification="aml_restricted")
        opened = self.call("aml-officer", "GET", path)
        investigated = self.call("aml-officer", "POST", f"{path}/actions", {
            "action": "record_investigation",
            "reason_code": "synthetic_investigation",
            "restricted_note_asset_id": note.asset_id,
        }, etag=opened.etag)
        self.call("aml-supervisor", "POST", f"{path}/decision", {
            "decision": decision,
            "risk_level": "standard",
            "reason_code": f"synthetic_{decision}",
            "restricted_evidence_ids": [note.asset_id],
        }, etag=investigated.etag)
        self.world.tick()
        return latest_event(self.world, "business_clearance.changed", application_id=application_id)["payload"]["clearance_id"]

    def pay_contract(
        self,
        customer_id: str,
        application_id: str,
        contract_id: str,
        *,
        total: str,
        tick: bool = True,
        service_ids: tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        invoice = self.prepare_payment(customer_id, application_id, contract_id, total=total, service_ids=service_ids)
        self.confirm_payment(invoice["payment_intent_id"], total, tick=tick)
        event = latest_event(self.world, "finance.payment_confirmed", application_id=application_id)
        return {**invoice, "payment_id": event["payload"]["payment_id"] if event else None}

    def prepare_payment(self, customer_id, application_id, contract_id, *, total, service_ids=None, line_changes=None):
        contract = self.call("contract-operator", "GET", f"/contracts/{contract_id}").body
        services = [row for row in contract["services"] if service_ids is None or row["contract_service_id"] in service_ids]
        per_line_total = format((Decimal(total) / Decimal(len(services))).quantize(Decimal("0.01")), "f")
        untaxed, tax = _tax_split(per_line_total)
        invoice = self.call("finance-operator", "POST", "/finance/invoices", {
            "customer_id": customer_id,
            "contract_id": contract_id,
            "invoice_date": self.now.date().isoformat(),
            "due_date": (self.now + timedelta(days=14)).date().isoformat(),
            "invoice_type": "service",
            "lines": [{
                "contract_service_id": row["contract_service_id"],
                "service_code": row["service_code"],
                "service_period_start": row["service_period_start"][:10],
                "service_period_end": row["service_period_end"][:10],
                "quantity": 1,
                "untaxed_service_amount": {"amount": untaxed, "currency": "TWD"},
                "tax_amount": {"amount": tax, "currency": "TWD"},
                "tax_code": TAX_CODE,
                "tax_mapping_version": TAX_MAPPING_VERSION,
                **(line_changes or {}),
            } for row in services],
        }).body
        intent = self.call("finance-operator", "POST", "/finance/payment-intents", {
            "application_id": application_id,
            "invoice_id": invoice["id"],
            "amount": {"amount": total, "currency": "TWD"},
            "method": "card",
            "return_route": "application_progress",
        }).body["id"]
        return {
            "invoice_id": invoice["id"],
            "invoice_line_id": invoice["lines"][0]["invoice_line_id"],
            "payment_intent_id": intent,
            "untaxed": untaxed,
            "tax": tax,
            "service_period_start": services[0]["service_period_start"][:10],
            "service_period_end": services[0]["service_period_end"][:10],
        }

    def confirm_payment(self, intent, total, *, tick=True):
        receipt = self.asset(f"payment receipt {intent}", content=f"synthetic receipt {intent}")
        self.call("payment-adapter", "POST", "/webhooks/payments", {
            "event_id": str(uuid4()),
            "provider_transaction_ref": f"ptx-{intent[:8]}",
            "payment_intent_id": intent,
            "status": "paid",
            "amount": {"amount": total, "currency": "TWD"},
            "provider_occurred_at": _iso(self.now),
            "evidence_asset_id": receipt.asset_id,
        }, headers=self.webhook_headers("payment-provider-01"))
        if tick:
            self.world.tick()

    def onboard_active_standard(self, member: str, display_name: str, phone: str) -> dict[str, Any]:
        customer_id = self.create_customer(member, display_name, phone)
        app = self.call(member, "POST", SUB_APPS, {"plan_id": "standard_member"}).body
        app_id = app["application_id"]
        sig_id = self.sign_application(member, customer_id, app_id, self.std_package_id, self.std_package_sha256)
        gates = self.complete_reviews(
            member, customer_id, app_id, sig_id,
            service_codes=[STD_SERVICE_CODE, MODEL_SERVICE_CODE],
            sync_matching_profile=False,
        )
        current = self.call("cms-operator", "GET", f"/applications/{app_id}")
        accepted = self.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
            "decision": "accept",
            "package_version_id": self.std_package_id,
            "customer_signature_id": sig_id,
            "reason_code": "all_gates_passed",
            "kyc_submission_id": gates["kyc_submission_id"],
            "suitability_assessment_id": gates["suitability_assessment_id"],
            "business_clearance_id": gates["business_clearance_id"],
            "intended_effective_at": _iso(self.now),
            "payment_condition_version": "payment-terms-2026.11",
        }, etag=current.etag).body
        contract_id = accepted["contract_id"]
        paid = self.pay_contract(customer_id, app_id, contract_id, total="36000.00")
        return {
            "customer_id": customer_id,
            "application_id": app_id,
            "signature_id": sig_id,
            "contract_id": contract_id,
            **gates,
            **paid,
        }

    def website(self, member: str, customer_id: str, registration_id: str, version: int, **answers: str) -> None:
        """The website sends one version of the member's questionnaire through its own webhook."""
        from modules.customer_identity_application.ports import VerifiedIdentity

        proof = self.asset(f"{member} website proof {uuid4()}")
        self.service("M01", "identity_provider").register(proof.asset_id, VerifiedIdentity(
            "legendflow", f"synthetic:{member}", "https://legendflow.example.invalid", "longhao-ops",
            self.now, self.now + timedelta(days=30), "aal2", "合成註冊者", f"{member}@example.invalid", None,
        ))
        original = self.asset(f"{member} questionnaire {uuid4()}", customer_id=customer_id, classification="customer_confidential",
                              content=json.dumps({"answers": [{"question_id": code, "answer_type": "text", "text_value": value}
                                                              for code, value in answers.items()]}, ensure_ascii=False))
        self.call("legendflow-adapter", "POST", "/webhooks/legendflow/registrations", {
            "event_id": str(uuid4()), "registration_id": registration_id, "verified_identity_proof_ref": proof.asset_id,
            "event_version": version, "submission_state": "submitted", "occurred_at": _iso(datetime.now(timezone.utc)),
            "customer_id": customer_id, "answers_version": f"questionnaire-v{version}", "answer_snapshot_asset_id": original.asset_id,
            "answer_sha256": original.sha256, "attachments": [], "consents": [],
        })

    def check_website(self, registration_id: str, version: int) -> None:
        self.call("cms-operator", "POST", f"/legendflow/registrations/{registration_id}/reviews", {"conclusion": "accepted"},
                  etag=f'"{version}"', expect=(201,))

    def reassess(
        self,
        customer_id: str,
        application_id: str,
        kyc_submission_id: str,
        *,
        service_codes: tuple[str, ...] = (MODEL_SERVICE_CODE,),
        decision: str = "suitable",
        risk: str = "medium",
        **options: Any,
    ) -> HttpResult:
        """The reviewer assesses the version the application shows now, and matching reads that assessment."""
        current = self.call("cms-operator", "GET", f"/applications/{application_id}")
        assessed = self.call("suitability-reviewer", "POST", f"/applications/{application_id}/suitability-assessments", {
            "kyc_submission_id": kyc_submission_id, "questionnaire_version": "m03-suitability-questionnaire-v1",
            "rule_version": "m03-suitability-rule-v1", "service_codes": list(service_codes), "decision": decision,
            "answers": [
                {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": [risk]},
                {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"},
            ],
            "conditions": [], "reason_code": "reassessed", "next_review_due_at": _iso(self.now + timedelta(days=180)),
        }, etag=current.etag, **options)
        if assessed.status < 300:
            self.service("M03", "matching_inputs").set_profile_facts(
                customer_id, assessed.body["id"], assessed.body["version"], allowed_risks={"low", "moderate"}, restricted_markets=())
            self.world.tick()
        return assessed

    def start_model_subscription(
        self,
        member: str,
        active: dict[str, Any],
        refs: tuple[str, ...] = ("model-a",),
        *,
        with_preceding: bool = True,
        idempotency_key: str | None = None,
    ) -> tuple[dict[str, Any], tuple[Listing, ...], tuple[Offer, ...]]:
        handoff_id, listings, offers = self.prepare_matching_handoff(
            member, active["customer_id"], active["suitability_assessment_id"], refs
        )
        body: dict[str, Any] = {"plan_id": "model_signal", "handoff_id": handoff_id}
        if with_preceding:
            body["preceding_contract_id"] = active["contract_id"]
        created = self.call(member, "POST", SUB_APPS, body, key=idempotency_key).body
        return created, listings, offers

    def accept_app(
        self,
        app_id: str,
        package_id: str,
        sig_id: str,
        gates: dict[str, str],
        *,
        intended_effective_at: datetime | None = None,
        payment_condition_version: str = "payment-terms-2026.11",
        key: str | None = None,
        expect: tuple[int, ...] = (200,),
        **extra: str,
    ) -> HttpResult:
        current = self.call("cms-operator", "GET", f"/applications/{app_id}")
        return self.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
            "decision": "accept",
            "package_version_id": package_id,
            "customer_signature_id": sig_id,
            "reason_code": "all_gates_passed",
            "kyc_submission_id": gates["kyc_submission_id"],
            "suitability_assessment_id": gates["suitability_assessment_id"],
            "business_clearance_id": gates["business_clearance_id"],
            "intended_effective_at": _iso(intended_effective_at or self.now),
            "payment_condition_version": payment_condition_version,
            **extra,
        }, etag=current.etag, key=key, expect=expect)


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    authority = SyntheticApprovalAuthority()
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test"),
        company_approvals=authority,
    )
    with TestClient(create_app(runtime)) as client:
        h = SubscriptionHarness(client, existing_world(runtime), authority)
        h.seed_configuration()
        yield h


def _advance_clock(monkeypatch, harness: SubscriptionHarness, target: datetime) -> None:
    m02_service = harness.service("M02", "service")
    monkeypatch.setattr(m02_service, "_clock", lambda: target)
    monkeypatch.setattr(subscriptions_module, "utc_now", lambda: target)
    harness.now = target


# =============================================================================
# UC-04-A: 新申辦成立並於約定日期啟用
# =============================================================================


def test_uc04_a_n01_new_subscription_separates_signing_acceptance_payment_activation_and_sync(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    handoff_id, _, _ = harness.prepare_matching_handoff(
        "member-a", active["customer_id"], active["suitability_assessment_id"], ("model-a",)
    )
    contracts_before = len(harness.m02_state().contracts)
    entitlements_before = len(harness.m02_state().entitlements)

    # Authorization boundaries before creation
    harness.call("sales", "POST", SUB_APPS, {"plan_id": "model_signal", "handoff_id": handoff_id}, expect=(403,))

    create_key = f"uc04-a-n01-{uuid4()}"
    create_body = {"plan_id": "model_signal", "handoff_id": handoff_id, "preceding_contract_id": active["contract_id"]}
    first = harness.call("member-a", "POST", SUB_APPS, create_body, key=create_key)
    replay = harness.call("member-a", "POST", SUB_APPS, create_body, key=create_key)
    assert replay.headers.get("Idempotency-Replayed") == "true"
    app_id = first.body["application_id"]
    assert replay.body["application_id"] == app_id
    created_events = [
        e for e in harness.m01_state().outbox.values()
        if e.event_type == "application.created" and e.payload.get("application_id") == app_id
    ]
    assert len(created_events) == 1

    # Progress read isolation
    harness.call("sales", "GET", f"{SUB_APPS}/{app_id}", expect=(403,))
    other_customer = harness.create_customer("member-b", "合成無權會員乙", "+886900000402")
    assert other_customer != active["customer_id"]
    harness.call("member-b", "GET", f"{SUB_APPS}/{app_id}", expect=(404,))

    # Step 1: Customer signature != company acceptance != active service
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    harness.world.tick()
    signed_progress = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert signed_progress["state"] == "customer_signed"
    assert signed_progress["application_version"] == 2
    assert signed_progress["customer_signature"]["state"] == "verified"
    assert signed_progress["customer_signature"]["id"] == sig_id
    assert signed_progress["company_acceptance"] == "pending"
    assert signed_progress["contract_id"] is None
    assert signed_progress["entitlement"]["active_ids"] == []
    assert len(harness.m02_state().contracts) == contracts_before
    assert len(harness.m02_state().entitlements) == entitlements_before
    assert harness.submissions_for(app_id) == []

    # Step 2: Unauthorized roles cannot accept
    gates = harness.complete_reviews(
        "member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE]
    )
    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    accept_body = {
        "decision": "accept",
        "package_version_id": harness.model_package_id,
        "customer_signature_id": sig_id,
        "reason_code": "all_gates_passed",
        "kyc_submission_id": gates["kyc_submission_id"],
        "suitability_assessment_id": gates["suitability_assessment_id"],
        "business_clearance_id": gates["business_clearance_id"],
        "intended_effective_at": _iso(harness.now),
        "payment_condition_version": "payment-terms-2026.11",
    }
    for unauthorized in ("sales", "member-a", "contract-operator"):
        harness.call(unauthorized, "POST", f"/applications/{app_id}/company-acceptance", accept_body, etag=current.etag, expect=(403,))
    assert len(harness.m02_state().contracts) == contracts_before

    # Authorized acceptance + idempotent replay (M02 checks If-Match CAS before idempotency at service.py:369)
    accept_key = f"uc04-a-n01-accept-{uuid4()}"
    accepted = harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", accept_body, etag=current.etag, key=accept_key)
    stale_replay = harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", accept_body, etag=current.etag, key=accept_key, expect=(412,))
    assert stale_replay.body["code"] == "stale_version"
    after_accept = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    accepted_replay = harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", accept_body, etag=after_accept.etag, key=accept_key)
    assert accepted_replay.headers.get("Idempotency-Replayed") == "true"
    contract_id = accepted.body["contract_id"]
    assert accepted_replay.body["contract_id"] == contract_id
    dup_key = harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", accept_body, etag=after_accept.etag, key=f"uc04-a-n01-dup-{uuid4()}", expect=(409,))
    assert dup_key.body["code"] == "contract_already_exists"
    assert len(harness.m02_state().contracts) == contracts_before + 1
    assert len(harness.m02_state().entitlements) == entitlements_before + 1
    decided_events = [
        e for e in harness.m02_state().outbox.values()
        if e.event_type == "application.company_decided" and e.payload.get("application_id") == app_id
    ]
    assert len(decided_events) == 1

    # Step 3: Company acceptance != effective contract != active entitlement (before payment)
    harness.world.tick()
    pre_pay = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert pre_pay["company_acceptance"] == "accepted"
    assert pre_pay["contract_state"] == "accepted"
    assert pre_pay["payment"]["state"] == "pending"
    assert pre_pay["entitlement"]["state"] == "locked"
    assert pre_pay["entitlement"]["active_ids"] == []
    assert pre_pay["legendflow"]["state"] == "pending"
    assert harness.submissions_for(app_id) == []
    ent_before = next(e for e in harness.m02_state().entitlements.values() if e.contract_id == contract_id)
    ent_ver_before_pay = ent_before.version

    # Steps 4-5: Payment confirmed -> effective contract (v2), active entitlement (version +1), LegendFlow receipt (1 submit)
    paid = harness.pay_contract(active["customer_id"], app_id, contract_id, total="1200.00")
    final = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert final["contract_state"] == "effective"
    assert final["payment"] == {"state": "confirmed", "id": paid["payment_id"]}
    assert final["entitlement"]["state"] == "active"
    assert len(final["entitlement"]["active_ids"]) == 1
    assert final["legendflow"]["state"] == "acknowledged"
    receipt = final["legendflow"]["receipt"]
    assert receipt["application_id"] == app_id
    assert receipt["entitlement_ids"] == final["entitlement"]["active_ids"]
    assert receipt["portfolio_refs"] == ["model-a"]
    assert len(harness.submissions_for(app_id)) == 1
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_id)].version == 2
    ent = harness.m02_state().entitlements[(harness.world.tenant_id, final["entitlement"]["active_ids"][0])]
    assert ent.version == ent_ver_before_pay + 1 and ent.payment_condition_ref == paid["payment_id"]


@pytest.mark.parametrize("version, active", [("payment-not-required-v1", True), ("payment-not-required-v2", False)])
def test_uc04_a_n01_payment_is_a_condition_only_when_the_contract_says_so(harness, version, active):
    member = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", member, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", member["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", member["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    payments_before = len(harness.m14_state().payments)
    harness.accept_app(app_id, harness.model_package_id, sig_id, gates, payment_condition_version=version)
    harness.world.tick()  # No payment event and no manual evaluation

    after = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_id}").body
    assert len(harness.m14_state().payments) == payments_before
    if active:
        assert after["payment"] == {"state": "not_required", "id": None}
        assert (after["contract_state"], after["entitlement"]["state"], after["legendflow"]["state"]) == (
            "effective", "active", "acknowledged")
    else:  # A version nobody registered never waives the payment
        assert after["payment"] == {"state": "pending", "id": None}
        assert (after["contract_state"], after["entitlement"]["state"], after["legendflow"]["state"]) == (
            "accepted", "locked", "pending")
    decisions = len(harness.m02_state().entitlement_decisions)
    harness.world.tick()
    assert len(harness.m02_state().entitlement_decisions) == decisions


def test_uc04_a_e01_missing_or_mismatched_signature_blocks_and_recovers_with_history(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    contracts_before = len(harness.m02_state().contracts)

    # Acceptance with non-existent signature is rejected
    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
        "decision": "accept",
        "package_version_id": harness.model_package_id,
        "customer_signature_id": str(uuid4()),
        "reason_code": "missing_sig",
        "kyc_submission_id": str(uuid4()),
        "suitability_assessment_id": str(uuid4()),
        "business_clearance_id": str(uuid4()),
        "intended_effective_at": _iso(harness.now),
        "payment_condition_version": "payment-terms-2026.11",
    }, etag=current.etag, expect=(404,))
    assert len(harness.m02_state().contracts) == contracts_before

    # Wrong package hash on session creation is rejected with 0 sessions
    bad_hash_resp = harness.start_signature(
        "member-a", active["customer_id"], app_id, harness.model_package_id, "0" * 64, expect=(422,)
    )
    assert bad_hash_resp.body["code"] == "package_hash_mismatch"
    assert [s for s in harness.m02_state().sessions.values() if s.application_id == app_id] == []

    # Valid session, callback missing signed_asset_id -> 422, still pending
    first_session = harness.start_signature(
        "member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256
    ).body
    harness.call("signature-adapter", "POST", "/webhooks/customer-signatures", {
        "event_id": str(uuid4()),
        "provider_session_ref": first_session["provider_session_ref"],
        "application_id": app_id,
        "package_version_id": harness.model_package_id,
        "document_sha256": harness.model_package_sha256,
        "result": "signed",
    }, headers=harness.webhook_headers("m02-signature-provider", signature="valid"), expect=(422,))
    assert harness.m02_state().sessions[(harness.world.tenant_id, first_session["id"])].status == "pending"

    # Callback with mismatched document_sha256 -> 422, session marked failed (v2) and retained
    mismatch = harness.call("signature-adapter", "POST", "/webhooks/customer-signatures", {
        "event_id": str(uuid4()),
        "provider_session_ref": first_session["provider_session_ref"],
        "application_id": app_id,
        "package_version_id": harness.model_package_id,
        "document_sha256": "f" * 64,
        "signed_asset_id": str(uuid4()),
        "signed_file_sha256": "c" * 64,
        "provider_signed_at": _iso(harness.now),
        "verification_evidence_asset_id": str(uuid4()),
        "result": "signed",
    }, headers=harness.webhook_headers("m02-signature-provider", signature="valid"), expect=(422,))
    assert mismatch.body["code"] == "package_hash_mismatch"
    failed_session = harness.m02_state().sessions[(harness.world.tenant_id, first_session["id"])]
    assert failed_session.status == "failed" and failed_session.version == 2
    progress_after_fail = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert progress_after_fail["state"] == "draft"
    assert progress_after_fail["customer_signature"]["state"] == "failed"
    assert len(harness.m02_state().contracts) == contracts_before

    # Recovery: second signing session succeeds, retaining the original failed session record
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    harness.world.tick()
    app_sessions = [s for s in harness.m02_state().sessions.values() if s.application_id == app_id]
    assert sorted(s.status for s in app_sessions) == ["failed", "verified"]
    recovered = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert recovered["state"] == "customer_signed"
    assert recovered["application_version"] == 2
    assert recovered["customer_signature"]["state"] == "verified"
    assert recovered["customer_signature"]["id"] == sig_id


def test_uc04_a_e01_signature_lookup_uses_one_session_snapshot(harness, monkeypatch):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    path = f"/applications/{app_id}/customer-signature"
    service = harness.service("M02", "service")
    latest = service._latest_session
    # Replay the first read from just before a concurrent POST committed.
    snapshot = latest(harness.world.tenant_id, app_id)
    started = harness.start_signature(
        "member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256,
    ).body

    def first_read(tenant_id, application_id):
        assert (tenant_id, application_id) == (harness.world.tenant_id, app_id)
        monkeypatch.setattr(service, "_latest_session", latest)
        return snapshot

    monkeypatch.setattr(service, "_latest_session", first_read)
    before = harness.call("contract-operator", "GET", path).body
    assert (before["state"], before["session"], before["provider_state"]) == ("not_started", None, None)
    after = harness.call("contract-operator", "GET", path).body
    assert (after["state"], after["session"]["id"], after["provider_state"]) == ("pending", started["id"], "pending")


def test_uc04_a_e01_unknown_signature_is_looked_up_before_signing_again(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    path = f"/applications/{app_id}/customer-signature"
    sign = ("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    assert harness.call("contract-operator", "GET", path).body["state"] == "not_started"

    first = harness.start_signature(*sign).body
    provider = harness.service("M02", "service").signature_provider
    status = harness.call("member-a", "GET", path).body
    assert (status["state"], status["provider_state"], status["session"]["id"]) == ("pending", "pending", first["id"])
    assert harness.start_signature(*sign, expect=(409,)).body["code"] == "signature_in_progress"

    # The provider gives no answer, or finished without our verified callback: nobody may sign again.
    for answer in (None, "signed"):
        provider.results[first["provider_session_ref"]] = answer
        status = harness.call("contract-operator", "GET", path).body
        assert (status["state"], status["provider_state"]) == ("unknown", answer)
        assert harness.start_signature(*sign, expect=(409,)).body["code"] == "signature_result_unknown"
    assert len([row for row in harness.m02_state().sessions.values() if row.application_id == app_id]) == 1

    # Only the owner and the operating roles can look the original event up.
    harness.call("sales", "GET", path, expect=(403,))
    harness.create_customer("member-b", "合成無權會員乙", "+886900000402")
    harness.call("member-b", "GET", path, expect=(404,))

    # The provider confirms the first request ended unsigned, so a new one is allowed and the old one stays.
    provider.results[first["provider_session_ref"]] = "expired"
    second = harness.start_signature(*sign).body
    sessions = {row.id: row.status for row in harness.m02_state().sessions.values() if row.application_id == app_id}
    assert sessions == {first["id"]: "expired", second["id"]: "pending"}


def test_uc04_a_e01_open_session_past_its_expiry_is_shown_as_unknown(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    session = harness.start_signature(
        "member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256).body
    assert harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body["customer_signature"]["state"] == "pending"
    harness.world.modules["M02"].repository.atomic(lambda state: setattr(
        state.sessions[(harness.world.tenant_id, session["id"])], "expires_at", harness.now - timedelta(seconds=1)))
    progress = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert progress["customer_signature"] == {"state": "unknown", "id": None, "at": None}


def test_uc04_a_e02_future_start_date_holds_eligible_without_early_activation_and_rechecks_gates(harness, monkeypatch):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    start_at = harness.now + timedelta(days=7)

    # First future-start contract: stays eligible before start, activates after start
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    contract_id = harness.accept_app(
        app_id, harness.model_package_id, sig_id, gates, intended_effective_at=start_at
    ).body["contract_id"]
    harness.pay_contract(active["customer_id"], app_id, contract_id, total="1200.00")

    before_start_ents = [
        row for row in harness.m02_state().entitlements.values() if row.contract_id == contract_id
    ]
    assert [row.status for row in before_start_ents] == ["eligible"]
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_id)].status == "accepted"
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_id)].effective_at is None
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_id)].version == 1
    assert harness.submissions_for(app_id) == []

    # Second future-start contract: AML denied before start (M04 rescreening + case decision) -> never activates
    active_after_first = {**active, "suitability_assessment_id": gates["suitability_assessment_id"]}
    created_rev, _, _ = harness.start_model_subscription("member-a", active_after_first, ("model-b",))
    app_rev = created_rev["application_id"]
    sig_rev = harness.sign_application("member-a", active["customer_id"], app_rev, harness.model_package_id, harness.model_package_sha256)
    gates_rev = harness.complete_reviews("member-a", active["customer_id"], app_rev, sig_rev, service_codes=[MODEL_SERVICE_CODE])
    contract_rev = harness.accept_app(
        app_rev, harness.model_package_id, sig_rev, gates_rev, intended_effective_at=start_at
    ).body["contract_id"]
    harness.pay_contract(active["customer_id"], app_rev, contract_rev, total="1200.00")

    harness.screen_aml(
        active["customer_id"], app_rev, gates_rev["kyc_submission_id"], gates_rev["identity_asset_id"],
        "possible_match", reason_code="periodic_rescreening",
    )
    denied_id = harness.resolve_aml_case(app_rev, "deny")
    denied = harness.service("M02", "service").clearance.current(harness.world.tenant_id, app_rev)
    assert denied.clearance_id == denied_id != gates_rev["business_clearance_id"]
    assert denied.decision == "denied"

    # Advance clock past intended_effective_at and evaluate both contracts
    _advance_clock(monkeypatch, harness, start_at + timedelta(seconds=1))
    harness.call("entitlement-service", "POST", f"/contracts/{contract_id}/entitlement-evaluations", {
        "cause_event_id": str(uuid4()),
        "policy_version": "due-start-v1",
    }, etag='"1"')
    harness.call("entitlement-service", "POST", f"/contracts/{contract_rev}/entitlement-evaluations", {
        "cause_event_id": str(uuid4()),
        "policy_version": "due-start-v1",
    }, etag='"1"')
    harness.world.tick()

    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_id)].status == "effective"
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_id)].version == 2
    prog_ok = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert prog_ok["entitlement"]["state"] == "active"
    assert prog_ok["legendflow"]["state"] == "acknowledged"

    rev_ents = [row for row in harness.m02_state().entitlements.values() if row.contract_id == contract_rev]
    assert [row.status for row in rev_ents] == ["suspended"]
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_rev)].status == "accepted"
    assert harness.submissions_for(app_id) == [(harness.world.tenant_id, app_id, tuple(prog_ok["entitlement"]["active_ids"]))]
    assert harness.submissions_for(app_rev) == []


def _paid_before_start(harness: SubscriptionHarness, start_at: datetime) -> tuple[str, str, dict[str, Any], dict[str, str]]:
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    contract_id = harness.accept_app(
        app_id, harness.model_package_id, sig_id, gates, intended_effective_at=start_at
    ).body["contract_id"]
    unpaid = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert unpaid["entitlement"]["state"] == "locked"  # Unpaid is not "waiting for the start date"
    harness.pay_contract(active["customer_id"], app_id, contract_id, total="1200.00")
    before = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert (before["entitlement"], before["legendflow"]["state"]) == ({"state": "eligible", "active_ids": []}, "pending")
    return app_id, contract_id, active, gates


def test_uc04_a_e02_due_start_activates_automatically_once_and_syncs_the_website(harness, monkeypatch):
    start_at = harness.now + timedelta(days=7)
    app_id, contract_id, _, _ = _paid_before_start(harness, start_at)

    _advance_clock(monkeypatch, harness, start_at - timedelta(seconds=1))
    harness.world.tick()
    assert harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body["entitlement"]["state"] == "eligible"
    assert harness.submissions_for(app_id) == []

    _advance_clock(monkeypatch, harness, start_at + timedelta(seconds=1))
    harness.world.tick()  # Automatic workers only; no manual evaluate_entitlements call
    after = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert (after["contract_state"], after["entitlement"]["state"], after["legendflow"]["state"]) == (
        "effective", "active", "acknowledged")
    decisions = len(harness.m02_state().entitlement_decisions)
    harness.world.tick()
    assert len(harness.m02_state().entitlement_decisions) == decisions
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_id)].version == 2
    assert len(harness.submissions_for(app_id)) == 1


def test_uc04_a_e02_due_start_does_not_activate_when_aml_was_denied_while_waiting(harness, monkeypatch):
    start_at = harness.now + timedelta(days=7)
    app_id, contract_id, active, gates = _paid_before_start(harness, start_at)
    harness.screen_aml(
        active["customer_id"], app_id, gates["kyc_submission_id"], gates["identity_asset_id"],
        "possible_match", reason_code="periodic_rescreening",
    )
    harness.resolve_aml_case(app_id, "deny")
    _advance_clock(monkeypatch, harness, start_at + timedelta(seconds=1))
    harness.world.tick()
    after = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_id}").body
    assert (after["contract_state"], after["entitlement"]) == ("accepted", {"state": "suspended", "active_ids": []})
    assert harness.submissions_for(app_id) == []


# =============================================================================
# UC-04-B: 不承接、補正與已付款處理
# =============================================================================


def test_uc04_b_n01_neutral_aml_block_request_changes_remediation_and_reject_preserves_existing_contract(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    orig_contract_id = active["contract_id"]
    orig_ent_before = harness.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]

    # Application B hits AML match (non-clear -> pending/neutral restriction)
    created_b, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_b = created_b["application_id"]
    sig_b = harness.sign_application("member-a", active["customer_id"], app_b, harness.model_package_id, harness.model_package_sha256)
    gates_b = harness.complete_reviews(
        "member-a", active["customer_id"], app_b, sig_b, service_codes=[MODEL_SERVICE_CODE], aml_result="possible_match"
    )
    for role in ("contract-operator", "company-acceptor"):
        prog = harness.call(role, "GET", f"{SUB_APPS}/{app_b}").body
        assert prog["checks"]["business_clearance"] in {"pending", "failed"}
        assert "possible_match" not in json.dumps(prog)
        harness.call(role, "GET", "/aml/cases", expect=(403,))

    # Unauthorized roles cannot decide company acceptance
    decisions_before = len(harness.m02_state().acceptance_decisions)
    current_b = harness.call("cms-operator", "GET", f"/applications/{app_b}")
    for unauthorized in ("sales", "contract-operator"):
        harness.call(unauthorized, "POST", f"/applications/{app_b}/company-acceptance", {
            "decision": "request_changes",
            "package_version_id": harness.model_package_id,
            "customer_signature_id": sig_b,
            "reason_code": "unauthorized_attempt",
            "correction_items": ["suitability"],
        }, etag=current_b.etag, expect=(403,))
    assert len(harness.m02_state().acceptance_decisions) == decisions_before

    # Authorized request_changes returns the application for remediation
    req_changes = harness.call("company-acceptor", "POST", f"/applications/{app_b}/company-acceptance", {
        "decision": "request_changes",
        "package_version_id": harness.model_package_id,
        "customer_signature_id": sig_b,
        "reason_code": "review_clearance_pending",
        "correction_items": ["suitability"],
    }, etag=current_b.etag)
    assert req_changes.body["decision"] == "request_changes"
    harness.world.tick()
    prog_chg = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_b}").body
    assert prog_chg["state"] == "review_in_progress"
    assert prog_chg["company_acceptance"] == "changes_requested"
    assert prog_chg["contract_id"] is None

    # Remediate clearance through the M04 case decision -> re-evaluate and accept the same application
    still_blocked = harness.accept_app(app_b, harness.model_package_id, sig_b, gates_b, expect=(422,))
    assert still_blocked.body["code"] == "gate_not_satisfied"
    cleared_id = harness.resolve_aml_case(app_b, "approve")
    assert cleared_id != gates_b["business_clearance_id"]
    superseded = harness.accept_app(app_b, harness.model_package_id, sig_b, gates_b, expect=(412,))
    assert superseded.body["code"] == "stale_assessment"
    accepted_b = harness.accept_app(
        app_b, harness.model_package_id, sig_b, {**gates_b, "business_clearance_id": cleared_id}
    )
    assert accepted_b.body["contract_id"] is not None
    app_b_decisions = [d.decision for d in harness.m02_state().acceptance_decisions.values() if d.application_id == app_b]
    assert sorted(app_b_decisions) == ["accept", "request_changes"]

    # Application C is rejected -> closed with 0 new contracts, Contract A untouched
    active_after_b = {**active, "suitability_assessment_id": gates_b["suitability_assessment_id"]}
    created_c, _, _ = harness.start_model_subscription("member-a", active_after_b, ("model-b",))
    app_c = created_c["application_id"]
    sig_c = harness.sign_application("member-a", active["customer_id"], app_c, harness.model_package_id, harness.model_package_sha256)
    contracts_before_reject = len(harness.m02_state().contracts)
    current_c = harness.call("cms-operator", "GET", f"/applications/{app_c}")
    harness.call("company-acceptor", "POST", f"/applications/{app_c}/company-acceptance", {
        "decision": "reject",
        "package_version_id": harness.model_package_id,
        "customer_signature_id": sig_c,
        "reason_code": "policy_decline",
    }, etag=current_c.etag)
    harness.world.tick()
    prog_c = harness.call("member-a", "GET", f"{SUB_APPS}/{app_c}").body
    assert prog_c["state"] == "rejected"
    assert prog_c["company_acceptance"] == "rejected"
    assert prog_c["entitlement"]["state"] == "closed"
    assert prog_c["contract_id"] is None
    assert len(harness.m02_state().contracts) == contracts_before_reject
    assert harness.m02_state().contracts[(harness.world.tenant_id, orig_contract_id)].status == "effective"
    ents_after = harness.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]
    assert [e for e in ents_after if e["contract_id"] == orig_contract_id] == orig_ent_before


def _consent_asset(h, owner, purpose, **terms):
    document = json.dumps({"purpose": purpose, "granted": True, **terms}, sort_keys=True, separators=(",", ":"))
    return h.asset(f"synthetic consent {uuid4()}", customer_id=owner, content=document).asset_id


def test_uc04_b_n01_without_capacity_a_later_start_needs_consent_and_opens_on_that_date(harness, monkeypatch):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id, customer_id = created["application_id"], active["customer_id"]
    sig_id = harness.sign_application("member-a", customer_id, app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", customer_id, app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    start = harness.now + timedelta(days=20)
    document = {"application_id": app_id, "package_version_id": harness.model_package_id, "customer_signature_id": sig_id,
                "payment_condition_version": "payment-terms-2026.11", "intended_effective_at": wire_time(start)}
    consent = _consent_asset(harness, customer_id, "later_start", **document)
    before_change = _business_state(harness)
    for owner, purpose, delta in ((str(uuid4()), "later_start", {}), (None, "later_start", {}),
                                  (customer_id, "privacy", {}), (customer_id, "later_start", {"granted": False}),
                                  (customer_id, "later_start", {"intended_effective_at": wire_time(start + timedelta(days=1))}),
                                  (customer_id, "later_start", {"customer_signature_id": str(uuid4())})):
        wrong = _consent_asset(harness, owner, purpose, **{**document, **delta})
        rejected = harness.accept_app(app_id, harness.model_package_id, sig_id, gates, intended_effective_at=start,
                                      service_capacity="later_start", start_consent_evidence_id=wrong, expect=(422,))
        assert rejected.body["code"] == "customer_consent_mismatch"
        assert _business_state(harness) == before_change
    terms = {"service_capacity": "later_start", "start_consent_evidence_id": consent}

    harness.accept_app(app_id, harness.model_package_id, sig_id, gates, intended_effective_at=start, service_capacity="later_start", expect=(422,))
    harness.accept_app(app_id, harness.model_package_id, sig_id, gates, intended_effective_at=harness.now, expect=(422,), **terms)
    assert harness.m02_state().contract_by_application.get((harness.world.tenant_id, app_id)) is None
    accepted = harness.accept_app(app_id, harness.model_package_id, sig_id, gates, intended_effective_at=start, **terms).body
    assert accepted["service_capacity"] == "later_start"
    assert accepted["decision_evidence_ids"] == [sig_id, consent]
    harness.world.tick()
    harness.pay_contract(customer_id, app_id, accepted["contract_id"], total="1200.00")

    waiting = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_id}").body
    assert (waiting["waiting_on"], waiting["entitlement"]["state"]) == ("service_start", "eligible")
    assert datetime.fromisoformat(waiting["service_period"]["starts_at"].replace("Z", "+00:00")) == start
    assert [row["application_id"] for row in harness.call("contract-operator", "GET", SUB_APPS + "?view=upcoming").body["items"]] == [app_id]
    assert harness.submissions_for(app_id) == []

    _advance_clock(monkeypatch, harness, start + timedelta(minutes=1))
    harness.world.tick()
    opened = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_id}").body
    assert (opened["waiting_on"], opened["entitlement"]["state"], opened["legendflow"]["state"]) == (None, "active", "acknowledged")
    assert len(harness.submissions_for(app_id)) == 1


def test_uc04_b_e01_terms_change_during_remediation_blocks_approving_old_version(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, listings, offers = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    contracts_before = len(harness.m02_state().contracts)

    # Supersede suitability assessment before remediation decision (M03 cached app version aligns with M01);
    # stale reference to the superseded assessment is rejected (412 stale_assessment).
    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    new_assessment = harness.call("suitability-reviewer", "POST", f"/applications/{app_id}/suitability-assessments", {
        "kyc_submission_id": gates["kyc_submission_id"],
        "questionnaire_version": "m03-suitability-questionnaire-v1",
        "rule_version": "m03-suitability-rule-v1",
        "service_codes": [MODEL_SERVICE_CODE],
        "decision": "suitable",
        "answers": [
            {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]},
            {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"},
        ],
        "conditions": [],
        "reason_code": "reassessed",
        "next_review_due_at": _iso(harness.now + timedelta(days=180)),
    }, etag=current.etag).body["id"]
    assert new_assessment != gates["suitability_assessment_id"]
    harness.world.tick()
    stale = harness.accept_app(app_id, harness.model_package_id, sig_id, gates, expect=(412,))
    assert stale.body["code"] == "stale_assessment"
    assert len(harness.m02_state().contracts) == contracts_before

    # Put application into remediation via request_changes
    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
        "decision": "request_changes",
        "package_version_id": harness.model_package_id,
        "customer_signature_id": sig_id,
        "reason_code": "customer_revision",
        "correction_items": ["contract_terms"],
    }, etag=current.etag)
    harness.world.tick()

    # Offer/price changes while in remediation -> old version cannot be accepted (409)
    changed_offers = tuple(replace(o, offer_version="offer-v2", amount="1800.00") for o in offers)
    harness.service("M03", "matching_inputs").set_catalog(listings, changed_offers)
    latest_gates = {**gates, "suitability_assessment_id": new_assessment}
    resp = harness.accept_app(app_id, harness.model_package_id, sig_id, latest_gates, expect=(409,))
    assert resp.body["code"] == "subscription_terms_unavailable"
    assert len(harness.m02_state().contracts) == contracts_before


@pytest.mark.parametrize("item", ["contract_terms", "customer_signature"])
def test_uc04_b_e01_a_signature_returned_for_signing_again_cannot_be_accepted(harness, item):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])

    def decide(**values):
        current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
        harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
            "package_version_id": harness.model_package_id, "customer_signature_id": sig_id, "reason_code": "returned", **values,
        }, etag=current.etag)
        harness.world.tick()

    # A later return for something else does not make the returned signature usable again.
    for items in ([item], ["service_capacity"]):
        decide(decision="request_changes", correction_items=items)
        refused = harness.accept_app(app_id, harness.model_package_id, sig_id, gates, expect=(409,))
        assert refused.body["code"] == "customer_signature_superseded"
    assert harness.m02_state().contract_by_application.get((harness.world.tenant_id, app_id)) is None
    assert harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body["company_acceptance"] == "changes_requested"

    decide(decision="reject")
    assert harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body["company_acceptance"] == "rejected"


def test_uc04_b_n01_a_return_that_needs_no_new_signature_is_accepted_on_the_original_one(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
        "decision": "request_changes", "package_version_id": harness.model_package_id, "customer_signature_id": sig_id,
        "reason_code": "capacity", "correction_items": ["service_capacity"],
    }, etag=current.etag)
    harness.world.tick()
    assert harness.accept_app(app_id, harness.model_package_id, sig_id, gates).body["contract_id"]


def test_uc04_b_n01_a_suitability_return_is_reassessed_and_accepted_on_the_same_application(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
        "decision": "request_changes", "package_version_id": harness.model_package_id, "customer_signature_id": sig_id,
        "reason_code": "reassess", "correction_items": ["suitability"],
    }, etag=current.etag)
    harness.world.tick()

    # The reviewer works from the version the application shows after the return.
    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    reassessed = harness.call("suitability-reviewer", "POST", f"/applications/{app_id}/suitability-assessments", {
        "kyc_submission_id": gates["kyc_submission_id"],
        "questionnaire_version": "m03-suitability-questionnaire-v1",
        "rule_version": "m03-suitability-rule-v1",
        "service_codes": [MODEL_SERVICE_CODE],
        "decision": "suitable",
        "answers": [
            {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]},
            {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"},
        ],
        "conditions": [],
        "reason_code": "reassessed",
        "next_review_due_at": _iso(harness.now + timedelta(days=180)),
    }, etag=current.etag).body
    harness.service("M03", "matching_inputs").set_profile_facts(
        active["customer_id"], reassessed["id"], reassessed["version"], allowed_risks={"low", "moderate"}, restricted_markets=()
    )
    harness.world.tick()

    assert harness.accept_app(app_id, harness.model_package_id, sig_id, gates, expect=(412,)).body["code"] == "stale_assessment"
    accepted = harness.accept_app(app_id, harness.model_package_id, sig_id, {**gates, "suitability_assessment_id": reassessed["id"]})
    assert accepted.body["contract_id"]


# leveraged_fx is one of the services the M03 rule denies to a low risk tolerance.
TWO_SERVICES = (STD_SERVICE_CODE, "leveraged_fx")


def _review_two_service_application(h, assessed):
    package_id, package_sha256 = h._create_approved_package("ADVISORY-DUAL", "2026.11", list(TWO_SERVICES))
    customer = h.create_customer("member-a", "合成會員甲", "+886900000401")
    app_id = h.call("cms-operator", "POST", "/applications", {
        "customer_id": customer, "package_version_id": package_id, "intent": "new",
        "service_selections": [{"service_code": code, "offer_version": "offer-2026.11", "quantity": 1, "billing_interval": "year",
                                "quoted_price": {"amount": "36000.00", "currency": "TWD"}, "tax_mapping_version": TAX_MAPPING_VERSION}
                               for code in TWO_SERVICES],
    }).body["id"]
    signature = h.sign_application("member-a", customer, app_id, package_id, package_sha256)
    kyc_id = h.complete_reviews("member-a", customer, app_id, signature, service_codes=list(assessed))["kyc_submission_id"]
    return customer, app_id, package_id, signature, kyc_id


@pytest.mark.parametrize("assessed, later, acceptable", [
    pytest.param(TWO_SERVICES, [], True, id="both_suitable"),
    pytest.param(TWO_SERVICES, [(TWO_SERVICES, "not_suitable")], False, id="one_denied"),
    pytest.param(TWO_SERVICES, [(TWO_SERVICES, "not_suitable"), (TWO_SERVICES[:1], "suitable")], False,
                 id="one_denied_then_the_other_reassessed"),
    pytest.param(TWO_SERVICES[:1], [], False, id="second_never_assessed"),
    pytest.param(TWO_SERVICES[1:], [], False, id="first_never_assessed"),
    pytest.param(TWO_SERVICES[:1], [(TWO_SERVICES[1:], "suitable")], True, id="assessed_one_after_the_other"),
])
def test_uc04_b_the_decision_sheet_agrees_with_acceptance_for_two_services(harness, assessed, later, acceptable):
    """S04.2 enables acceptance from the sheet, so the sheet must never show a pass that the command refuses."""
    h = harness
    customer, app_id, package_id, signature, kyc_id = _review_two_service_application(h, assessed)
    for services, decision in later:
        h.reassess(customer, app_id, kyc_id, service_codes=services, decision=decision,
                   risk="low" if decision == "not_suitable" else "medium")

    sheet = h.call("company-acceptor", "GET", f"/applications/{app_id}/company-acceptance").body
    shown = sheet["suitability_status"] in {"suitable", "conditional"}
    reply = h.accept_app(app_id, package_id, signature, sheet, expect=(200, 422))
    assert shown == (reply.status == 200), (sheet["suitability_status"], reply.body)
    contracts = [row for row in h.m02_state().contracts.values() if row.application_id == app_id]
    assert len(contracts) == (reply.status == 200)
    _require_spec(shown == acceptable, sheet["suitability_status"])
    if not acceptable:
        assert reply.body["code"] == "gate_not_satisfied"


def _assert_termination_history(harness, contract_id, *, was_effective):
    """Check the authoritative read against the actual events, including the landing version."""
    view = harness.call("contract-operator", "GET", f"/contracts/{contract_id}").body
    assert view["state"] == "terminated"
    stream = [e for e in harness.m02_state().outbox.values()
              if e.aggregate_type == "contract" and e.aggregate_id == contract_id]
    ended, = [e for e in stream if e.event_type == "contract.terminated"]
    assert (view["tenant_id"], view["id"], view["customer_id"], view["version"], view["terminated_at"]) == (
        ended.tenant_id, ended.payload["contract_id"], ended.payload["customer_id"],
        ended.aggregate_version, ended.payload["terminated_at"])
    verify = harness.world.service("M02", "verify_termination")
    assert callable(verify)
    envelope = ended.envelope()
    assert verify(envelope) is (not was_effective)
    for field, bad in (("event_id", str(uuid4())), ("tenant_id", str(uuid4())),
                       ("aggregate_version", ended.aggregate_version + 1),
                       ("aggregate_id", str(uuid4())), ("sequence_no", ended.sequence_no + 1)):
        assert not verify(dict(envelope, **{field: bad}))
    assert not verify(dict(envelope, payload=dict(envelope["payload"], customer_id=str(uuid4()))))
    for invalid in ({}, dict(envelope, event_id=[]), dict(envelope, sequence_no=True),
                    dict(envelope, producer="M11"), dict(envelope, payload=None)):
        assert not verify(invalid)
    starts = [e.payload["effective_at"] for e in stream if e.event_type == "contract.effective"]
    if was_effective:
        assert view["effective_at"] and starts == [view["effective_at"]]
    else:
        assert view["effective_at"] is None and not starts


def test_two_service_termination_before_payment_revokes_both_entitlements(harness):
    """UC-03-C / UC-04. A customer's original notice also applies before either service starts."""
    h = harness
    customer, app_id, package_id, signature, _ = _review_two_service_application(h, TWO_SERVICES)
    sheet = h.call("company-acceptor", "GET", f"/applications/{app_id}/company-acceptance").body
    contract = h.accept_app(app_id, package_id, signature, sheet).body["contract_id"]
    path = f"/contracts/{contract}"
    current = h.call("contract-operator", "GET", path)
    terms = {"requested_at": wire_time(h.now), "effective_at": wire_time(h.now),
             "reason_code": "synthetic_termination", "refund_evaluation_required": False}
    notice = {"purpose": "contract_termination", "contract_id": contract, **terms}
    original = h.asset(f"synthetic termination {uuid4()}", customer_id=customer, classification="customer_confidential",
                       content=json.dumps(notice, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    ended = h.call("contract-operator", "POST", path + "/termination",
                   {**terms, "customer_request_evidence_id": original.asset_id}, etag=current.etag, expect=(200,))
    assert ended.body["state"] == "terminated"
    h.world.tick()
    _assert_termination_history(h, contract, was_effective=False)
    binding = h.world.modules["M11"]
    snapshot = binding.repository.snapshot()
    event, = [e for e in h.world.events if e["event_type"] == "contract.terminated"
              and e["aggregate_id"] == contract]
    key = (event["tenant_id"], "M11", "M02", event["event_id"])
    assert snapshot.inbox[key].result_code == "termination_before_effect"
    assert (event["tenant_id"], contract) not in snapshot.contracts
    assert (event["tenant_id"], customer) not in snapshot.current_assignment
    assert binding.consumer.consume(event).status == "duplicate"
    assert binding.repository.snapshot() == snapshot
    rows = h.call("member-a", "GET", f"/customers/{customer}/entitlements").body["items"]
    assert {row["service_code"]: row["state"] for row in rows if row["contract_id"] == contract} == {
        code: "revoked" for code in TWO_SERVICES
    }


# One website questionnaire. M01 publishes its questions as the items a return can name.
ANSWERS = {"risk_tolerance": "中", "investment_horizon": "三年"}


class ReturnCase:
    def __init__(self, harness, *, reviewed=False):
        self.h = harness
        self.active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
        self.customer = self.active["customer_id"]
        created, _, _ = harness.start_model_subscription("member-a", self.active, ("model-a",))
        self.id = created["application_id"]
        self.site = str(uuid4())
        self.signature = harness.sign_application(
            "member-a", self.customer, self.id, harness.model_package_id, harness.model_package_sha256)
        self.path = f"/applications/{self.id}/company-acceptance"
        self.gates = harness.complete_reviews("member-a", self.customer, self.id, self.signature,
                                              service_codes=[MODEL_SERVICE_CODE]) if reviewed else {}

    def publish(self, version=1, *, checked=False, **answers):
        self.h.website("member-a", self.customer, self.site, version, **{**ANSWERS, **answers})
        if checked:
            self.h.check_website(self.site, version)

    def sheet(self, persona="company-acceptor"):
        return self.h.call(persona, "GET", self.path)

    def progress(self, persona="member-a"):
        return self.h.call(persona, "GET", f"{SUB_APPS}/{self.id}").body

    def send(self, expect=200, *, persona="company-acceptor", etag=None, key=None, **values):
        body = {"decision": "request_changes", "package_version_id": self.h.model_package_id,
                "customer_signature_id": self.signature, "reason_code": "returned", **values}
        return self.h.call(persona, "POST", self.path, body, etag=etag or self.sheet().etag, key=key, expect=(expect,))

    def accept(self, expect=200):
        return self.h.accept_app(self.id, self.h.model_package_id, self.signature, self.gates, expect=(expect,))

    def recorded(self):
        state = self.h.m02_state()
        return ([row for row in state.acceptance_decisions.values() if row.application_id == self.id],
                [job for job in state.jobs.values() if job.kind == "company_return_correction"])

    def asked(self):
        """What M01 kept: the returns, and the requests the customer has been sent."""
        state = self.h.m01_state()
        return list(state.company_returns.values()), list(state.correction_requests.values())


@pytest.fixture
def case(harness):
    return ReturnCase(harness)


@pytest.fixture
def m01(harness):
    return harness.service("M01", "service")


def _unavailable(*_, **__):
    raise RuntimeError("synthetic M01 outage")


@pytest.mark.parametrize("decision", ["request_changes", "reject"])
def test_uc04_b_company_decision_requires_nonblank_reason(case, decision):
    details = {"correction_items": ["service_capacity"]} if decision == "request_changes" else {}
    sheet = case.sheet()
    case.send(422, decision=decision, reason_code=" \t　", etag=sheet.etag, **details)
    assert case.recorded() == ([], [])
    case.send(decision=decision, reason_code="capacity_unavailable", etag=sheet.etag, **details)
    decisions, _ = case.recorded()
    assert [(row.decision, row.safe_reason_code) for row in decisions] == [(decision, "capacity_unavailable")]


def test_uc04_b_n01_a_customer_data_return_names_the_items_to_correct(case):
    case.publish()
    sheet = case.sheet().body
    assert sheet["registration_items"] == {"state": "available", "items": [
        {"code": "answers_version", "name": "問卷版本"}, {"code": "risk_tolerance", "name": "題目 risk_tolerance"},
        {"code": "investment_horizon", "name": "題目 investment_horizon"}]}
    assert not set(ANSWERS.values()) & set(json.dumps(sheet, ensure_ascii=False).split('"'))  # Never an answer.
    decided = case.send(correction_items=["customer_data", "suitability"], requested_fields=["risk_tolerance"]).body
    assert decided["requested_fields"] == ["risk_tolerance"] and "no_items_reason" not in decided
    assert case.sheet().body["decisions"][0]["requested_fields"] == ["risk_tolerance"]
    (decision,), (job,) = case.recorded()
    # Everything M01 needs is kept with the decision, so sending it later asks about the same decision.
    assert job.payload == {"application_id": case.id, "decision_id": decision.id, "decided_at": decided["decided_at"],
                           "correction_items": ["customer_data", "suitability"], "requested_fields": ["risk_tolerance"]}
    (known,), (request,) = case.asked()
    assert (known.decision_id, known.registration_id, known.registration_version) == (decision.id, case.site, 1)
    assert (request.id, request.requested_fields, request.status) == (known.correction_request_id, ["risk_tolerance"], "sent")
    assert case.sheet().body["customer_data_return"] == {
        "decision_id": decision.id, "state": "correction_requested", "held_reason": None}


def test_uc04_b_n01_a_corrected_and_checked_version_lets_the_same_application_be_accepted(harness):
    case = ReturnCase(harness, reviewed=True)
    case.publish(checked=True)
    assert case.progress()["waiting_on"] == "company_acceptance"
    case.send(correction_items=["customer_data"], requested_fields=["risk_tolerance"])
    assert case.progress()["waiting_on"] == "correction" and case.sheet().body["kyc_status"] == "refresh_required"
    assert case.accept(422).body["code"] == "gate_not_satisfied"

    case.publish(2, risk_tolerance="低")
    assert case.accept(422).body["code"] == "gate_not_satisfied"  # Received is not checked.
    case.h.check_website(case.site, 2)
    assert case.progress()["waiting_on"] == "company_acceptance"
    assert case.accept().body["contract_id"]
    assert (len(case.asked()[0]), len(case.asked()[1])) == (1, 1)


def test_uc04_b_n01_sending_the_same_return_again_records_one_request(case, m01, monkeypatch):
    case.publish()
    values = dict(correction_items=["customer_data"], requested_fields=["risk_tolerance"], etag=case.sheet().etag, key="ux5-return-once")
    first = case.send(**values)
    case.h.world.tick()
    assert case.send(412, **values).body["code"] == "stale_version"
    # M01 stopped answering since. The recorded result is still the answer for the version read again.
    monkeypatch.setattr(m01, "get_company_return_items", _unavailable)
    values["etag"] = case.sheet().etag
    again = case.send(**values)
    assert again.body == first.body and again.headers["Idempotency-Replayed"] == "true"
    assert case.send(409, **{**values, "requested_fields": ["investment_horizon"]}).body["code"] == "idempotency_conflict"
    assert [len(rows) for rows in (*case.recorded(), *case.asked())] == [1, 1, 1, 1]


def test_uc04_b_n01_a_return_without_checked_items_is_refused_without_a_trace(case, m01, monkeypatch):
    data = dict(correction_items=["customer_data"])
    with monkeypatch.context() as outage:
        outage.setattr(m01, "get_company_return_items", _unavailable)
        for fields in (["risk_tolerance"], []):
            assert case.send(422, **data, requested_fields=fields).body["code"] == "registration_items_unknown"
        assert case.sheet().body["registration_items"] == {"state": "unknown", "items": []}

    case.publish()
    for fields in (None, [], "risk_tolerance", ["risk_tolerance", "risk_tolerance"], [1], [""], ["x"] * 21):
        refused = case.send(422, **data, **({} if fields is None else {"requested_fields": fields})).body
        assert refused["field_errors"][0]["field"] == "requested_fields", fields
    assert case.send(422, **data, requested_fields=["risk_tolerance", "home_address"]).body["code"] == "item_not_in_original"
    # Items only belong to a customer_data return.
    case.send(422, correction_items=["suitability"], requested_fields=["risk_tolerance"])
    case.send(422, decision="reject", requested_fields=["risk_tolerance"])
    assert (case.recorded(), case.asked()) == (([], []), ([], []))


def test_uc04_b_n01_without_a_website_receipt_the_return_says_why_it_names_nothing(case):
    assert case.sheet().body["registration_items"] == {"state": "no_registration", "items": []}
    data = dict(correction_items=["customer_data"])
    assert case.send(422, **data).body["field_errors"][0]["field"] == "requested_fields"
    assert case.send(422, **data, requested_fields=["risk_tolerance"]).body["code"] == "item_not_in_original"
    assert case.recorded() == ([], [])
    decided = case.send(**data, requested_fields=[]).body
    assert (decided["requested_fields"], decided["no_items_reason"]) == ([], "no_registration")
    (known,), requests = case.asked()
    assert (known.item_codes, known.held_reason, requests) == ([], "no_registration", [])
    assert case.sheet().body["customer_data_return"] == {
        "decision_id": decided["id"], "state": "held", "held_reason": "no_registration"}


@pytest.mark.parametrize("recorded", [True, False])
def test_uc04_b_n01_an_unknown_result_is_looked_up_before_the_return_is_sent_again(harness, m01, monkeypatch, recorded):
    case = ReturnCase(harness, reviewed=True)
    case.publish(checked=True)
    sent, real = [], m01.request_correction_for_company_return

    def lost(*args, **kwargs):
        sent.append(args)
        if recorded:
            real(*args, **kwargs)
        raise TimeoutError("synthetic lost answer")

    # Every HTTP request can tick the worker, including the intervening acceptance attempt.
    _advance_clock(monkeypatch, harness, datetime.now(timezone.utc))
    with monkeypatch.context() as outage:
        outage.setattr(m01, "request_correction_for_company_return", lost)
        case.send(correction_items=["customer_data"], requested_fields=["risk_tolerance"])
    (job,) = case.recorded()[1]
    assert (job.status, job.last_error_code, len(sent)) == ("retry", "company_return_unknown", 1)
    assert case.sheet().body["customer_data_return"]["state"] == "pending"
    # Until M01 confirms, neither this application nor another one of this person can be accepted.
    assert case.sheet().body["kyc_status"] == "refresh_required" and case.progress()["waiting_on"] == "correction"
    assert case.accept(422).body["code"] == "gate_not_satisfied"

    monkeypatch.setattr(m01, "request_correction_for_company_return", lambda *args, **kwargs: sent.append(args) or real(*args, **kwargs))
    retry_at = job.next_attempt_at
    assert retry_at is not None and retry_at > harness.now
    _advance_clock(monkeypatch, harness, retry_at - timedelta(microseconds=1))
    harness.world.tick()
    (pending,) = case.recorded()[1]
    assert (pending.id, pending.status, pending.attempt_count, len(sent)) == (job.id, "retry", 1, 1)
    assert [len(rows) for rows in case.asked()] == ([1, 1] if recorded else [0, 0])

    _advance_clock(monkeypatch, harness, retry_at)
    harness.world.tick()
    (job,) = case.recorded()[1]
    assert (job.status, job.result["state"], len(sent)) == ("done", "correction_requested", 1 if recorded else 2)
    assert (len(case.asked()[0]), len(case.asked()[1])) == (1, 1)
    harness.world.tick()
    assert len(sent) == (1 if recorded else 2)
    assert [len(rows) for rows in (*case.recorded(), *case.asked())] == [1, 1, 1, 1]


def test_uc04_b_n01_a_return_m01_refuses_waits_for_a_person_and_keeps_holding(harness, m01, monkeypatch):
    from modules.customer_identity_application.domain import ForbiddenError
    from workers.tasks.contracts_entitlements.tasks import TaskRunner

    def refused(*_, **__):
        raise ForbiddenError("synthetic refusal")

    case = ReturnCase(harness, reviewed=True)
    case.publish(checked=True)
    with monkeypatch.context() as broken:
        broken.setattr(m01, "request_correction_for_company_return", refused)
        case.send(correction_items=["customer_data"], requested_fields=["risk_tolerance"])
    (job,) = case.recorded()[1]
    assert (job.status, job.attempt_count, job.last_error_code) == ("dead_letter", 1, "forbidden")
    harness.world.tick()
    assert case.sheet().body["customer_data_return"]["state"] == "failed"
    assert case.accept(422).body["code"] == "gate_not_satisfied"
    TaskRunner(harness.world.modules["M02"].repository).redrive(job.tenant_id, job.id, "synthetic repair")
    harness.world.tick()
    assert case.sheet().body["customer_data_return"]["state"] == "correction_requested"


def test_uc04_b_n01_a_return_is_refused_for_an_old_version_or_another_role(case):
    case.publish()
    values = dict(correction_items=["customer_data"], requested_fields=["risk_tolerance"])
    old = case.sheet().etag
    case.send(correction_items=["service_capacity"])
    case.h.world.tick()
    before = case.recorded(), case.asked()
    assert case.send(412, etag=old, **values).body["code"] == "stale_version"
    for persona in ("contract-operator", "cms-operator", "finance-operator", "member-a"):
        case.send(403, persona=persona, **values)
    assert (case.recorded(), case.asked()) == before
    # Only the person who decides needs the items.
    assert "registration_items" not in case.sheet("contract-operator").body


def test_uc04_b_n01_other_returns_do_not_need_the_items(case):
    for item in ("suitability", "contract_terms", "service_capacity", "start_date", "customer_signature"):
        assert "requested_fields" not in case.send(correction_items=[item]).body
        case.h.world.tick()
    assert case.recorded()[1] == []


@pytest.mark.parametrize("item, held", [("service_capacity", False), ("customer_data", True)])
def test_uc04_b_n01_customer_data_question_outlives_the_withdrawn_application(harness, item, held):
    # No website registration here: UX5-PROFILE holds unchecked website data back on its own,
    # which would hide whether the return itself is what blocks the next application.
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    customer_id, orig_contract_id = active["customer_id"], active["contract_id"]
    orig_contract = harness.call("contract-operator", "GET", f"/contracts/{orig_contract_id}").body
    orig_ents = harness.call("contract-operator", "GET", f"/customers/{customer_id}/entitlements").body["items"]

    def apply(known, model):
        created, _, _ = harness.start_model_subscription("member-a", known, (model,))
        app_id = created["application_id"]
        sig_id = harness.sign_application("member-a", customer_id, app_id, harness.model_package_id, harness.model_package_sha256)
        return app_id, sig_id, harness.complete_reviews("member-a", customer_id, app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])

    returned_id, sig_id, gates = apply(active, "model-a")
    fields = {"requested_fields": []} if item == "customer_data" else {}  # The website has sent nothing to name.
    current = harness.call("cms-operator", "GET", f"/applications/{returned_id}")
    harness.call("company-acceptor", "POST", f"/applications/{returned_id}/company-acceptance", {
        "decision": "request_changes", "package_version_id": harness.model_package_id, "customer_signature_id": sig_id,
        "reason_code": "returned", "correction_items": [item], **fields,
    }, etag=current.etag)
    harness.world.tick()
    current = harness.call("cms-operator", "GET", f"/applications/{returned_id}")
    withdrawn = harness.call("member-a", "POST", f"/applications/{returned_id}/withdrawal", {"reason_code": "start_over"}, etag=current.etag)
    assert withdrawn.body["state"] == "withdrawn"
    harness.world.tick()

    next_id, sig_id, gates = apply({**active, **gates}, "model-b")
    assert next_id != returned_id
    decided = harness.accept_app(next_id, harness.model_package_id, sig_id, gates, expect=(200, 422))
    harness.world.tick()

    # Whatever happens to the new application, the contract already in force stays as it was.
    assert harness.call("contract-operator", "GET", f"/contracts/{orig_contract_id}").body == orig_contract
    ents = harness.call("contract-operator", "GET", f"/customers/{customer_id}/entitlements").body["items"]
    assert [row for row in ents if row["contract_id"] == orig_contract_id] == orig_ents
    contract_id = harness.m02_state().contract_by_application.get((harness.world.tenant_id, next_id))
    if not held:
        assert decided.status == 200 and contract_id == decided.body["contract_id"]
        return
    _require_spec(decided.status == 422 and contract_id is None, (decided.status, decided.body))
    assert decided.body["code"] == "gate_not_satisfied"

    # What the customer sends to the website answers the question once a person has checked it.
    site = str(uuid4())
    harness.website("member-a", customer_id, site, 1, **ANSWERS)
    assert harness.accept_app(next_id, harness.model_package_id, sig_id, gates, expect=(422,)).body["code"] == "gate_not_satisfied"
    harness.check_website(site, 1)
    assert harness.accept_app(next_id, harness.model_package_id, sig_id, gates).body["contract_id"]
    assert harness.call("contract-operator", "GET", f"/contracts/{orig_contract_id}").body == orig_contract


def test_uc04_b_e01_a_returned_signature_can_be_signed_again_on_the_same_application(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
        "decision": "request_changes",
        "package_version_id": harness.model_package_id,
        "customer_signature_id": sig_id,
        "reason_code": "revise_terms",
        "correction_items": ["contract_terms"],
    }, etag=current.etag)
    harness.world.tick()
    resign = harness.start_signature(
        "member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256,
        expect=ANY_STATUS,
    )
    _require_spec(resign.status == 202, (resign.status, resign.body))


class RevisionCase(ReturnCase):
    """A returned application whose member chooses again, only through published commands."""

    def __init__(self, harness, *, reviewed=True, item="contract_terms"):
        super().__init__(harness, reviewed=reviewed)
        if item:
            self.send(correction_items=[item])

    def others(self):
        """The contract that was already in force, with its entitlements."""
        return (self.h.call("contract-operator", "GET", f"/contracts/{self.active['contract_id']}").body,
                [row for row in self.h.call("contract-operator", "GET", f"/customers/{self.customer}/entitlements").body["items"]
                 if row["contract_id"] == self.active["contract_id"]])

    def choose(self, *refs):
        assessment = self.gates.get("suitability_assessment_id", self.active["suitability_assessment_id"])
        return self.h.prepare_matching_handoff("member-a", self.customer, assessment, refs)[0]

    def revise(self, handoff, expect=200, *, plan="model_signal", persona="member-a", version=None, key=None):
        body = {"plan_id": plan, **({"handoff_id": handoff} if handoff else {})}
        return self.h.call(persona, "POST", f"{SUB_APPS}/{self.id}/revision", body, key=key,
                           etag=f'"{version or self.progress()["application_version"]}"', expect=(expect,))

    def sign(self):
        self.signature = self.h.sign_application("member-a", self.customer, self.id, self.h.model_package_id, self.h.model_package_sha256)

    def m01(self):
        return self.h.m01_state().applications[(self.h.world.tenant_id, self.id)]

    def contracts(self):
        return [row for row in self.h.m02_state().contracts.values() if row.application_id == self.id]


def test_uc04_b_e01_revised_terms_are_assessed_signed_and_accepted_as_one_contract(harness):
    case = RevisionCase(harness)
    kept, first_signature, first_gates = case.others(), case.signature, dict(case.gates)
    before = case.progress()
    assert (before["waiting_on"], before["can_revise"], before["company_acceptance"]) == ("correction", True, "changes_requested")
    assert case.progress("contract-operator")["can_revise"] is False

    handoff = case.choose("model-b", "model-c")
    revised = case.revise(handoff, key="ux5-revise-once").body
    assert (revised["application_id"], revised["application_version"]) == (case.id, before["application_version"] + 1)
    assert (revised["state"], revised["waiting_on"], revised["can_revise"]) == ("draft", "customer_signature", False)
    assert revised["customer_signature"] == {"state": "pending", "id": None, "at": None}
    assert revised["checks"] == {"kyc": "passed", "suitability": "pending", "business_clearance": "passed"}
    assert (revised["fixed_total"]["amount"], revised["company_acceptance"]) == ("2400.00", "pending")
    # The same request again changes nothing. The same key for other content is refused.
    replay = case.revise(handoff, key="ux5-revise-once", version=before["application_version"])
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.body == revised
    assert case.revise(None, 409, plan="standard_member", key="ux5-revise-once").body["code"] == "idempotency_conflict"
    [replaced] = harness.service("M02", "subscriptions").replaced[(harness.world.tenant_id, case.id)]
    assert [row["portfolio_ref"] for row in replaced.portfolios] == ["model-a"]

    # Nothing of the earlier version counts for this one.
    assert case.sheet().body["customer_signature_id"] is None
    assert case.accept(409).body["code"] == "customer_signature_superseded"
    case.sign()
    assert case.signature != first_signature and case.m01().customer_signature_id == case.signature
    assert case.sheet().body["customer_signature_id"] == case.signature
    assert case.progress()["waiting_on"] == "suitability"
    assert case.accept(422).body["code"] == "gate_not_satisfied"
    case.gates["suitability_assessment_id"] = harness.reassess(case.customer, case.id, case.gates["kyc_submission_id"]).body["id"]
    assert case.progress()["waiting_on"] == "company_acceptance"
    assert harness.accept_app(case.id, harness.model_package_id, case.signature, first_gates, expect=(412,)).body["code"] == "stale_assessment"
    assert harness.accept_app(case.id, harness.model_package_id, first_signature, case.gates, expect=(409,)).body["code"] == "customer_signature_superseded"

    contract_id = case.accept().body["contract_id"]
    [contract] = case.contracts()
    assert (contract.id, contract.customer_signature_id, len(contract.service_selections)) == (contract_id, case.signature, 2)
    assert case.others() == kept
    harness.pay_contract(case.customer, case.id, contract_id, total="2400.00")
    done = case.progress()
    assert (done["entitlement"]["state"], done["legendflow"]["state"], done["waiting_on"]) == ("active", "acknowledged", None)
    assert done["legendflow"]["receipt"]["portfolio_refs"] == ["model-b", "model-c"]
    assert case.others() == kept and not harness.world.failures


def test_uc04_b_e01_assessing_another_service_does_not_bring_back_the_earlier_assessment(harness):
    """After a revision the service on sale has no assessment, whatever else is assessed on the same application."""
    case = RevisionCase(harness)
    case.revise(case.choose("model-b"))
    case.sign()
    harness.reassess(case.customer, case.id, case.gates["kyc_submission_id"], service_codes=(STD_SERVICE_CODE,))
    sheet = case.sheet().body
    assert (sheet["suitability_status"], sheet["suitability_assessment_id"]) == ("pending", None)
    assert case.progress()["waiting_on"] == "suitability"
    assert case.accept(422).body["code"] == "gate_not_satisfied" and case.contracts() == []


@pytest.mark.parametrize("reviewed", [False, True])
@pytest.mark.parametrize("item", ["contract_terms", "customer_signature"])
def test_uc04_b_e01_unchanged_terms_can_be_signed_again_and_accepted(harness, reviewed, item):
    case = RevisionCase(harness, reviewed=reviewed, item=item)
    returned = case.signature
    case.sign()
    app = case.m01()
    assert case.signature != returned and (app.state, app.customer_signature_id) == ("customer_signed", case.signature)
    assert case.sheet().body["customer_signature_id"] == case.signature
    progress = case.progress()
    assert (progress["company_acceptance"], progress["can_revise"]) == ("pending", False)
    if reviewed:  # The reviews were about the same terms, so they still count.
        assert progress["waiting_on"] == "company_acceptance"
    else:
        case.gates = harness.complete_reviews("member-a", case.customer, case.id, case.signature, service_codes=[MODEL_SERVICE_CODE])
    assert case.accept().body["contract_id"] and len(case.contracts()) == 1


def test_uc04_b_e01_late_results_of_the_earlier_version_do_not_reach_the_new_one(harness):
    from workers.tasks.customer_identity_application.consumer import M01EventConsumer

    case = RevisionCase(harness)
    earlier = case.gates["suitability_assessment_id"]
    # The member opened a signing page for the old terms, then changed them.
    session = harness.start_signature("member-a", case.customer, case.id, harness.model_package_id, harness.model_package_sha256).body
    assert case.progress()["waiting_on"] == "customer_signature"
    case.revise(case.choose("model-b"))
    refused = harness.start_signature("member-a", case.customer, case.id, harness.model_package_id, harness.model_package_sha256, expect=(409,))
    assert refused.body["code"] == "signature_in_progress"
    signed, proof = (harness.asset(f"late {label} {uuid4()}", customer_id=case.customer) for label in ("file", "proof"))
    callback = {
        "event_id": str(uuid4()), "provider_session_ref": session["provider_session_ref"], "application_id": case.id,
        "package_version_id": harness.model_package_id, "document_sha256": harness.model_package_sha256, "result": "signed",
        "signed_asset_id": signed.asset_id, "signed_file_sha256": signed.sha256, "provider_signed_at": _iso(harness.now),
        "verification_evidence_asset_id": proof.asset_id,
    }
    signatures = len(harness.m02_state().signatures)
    harness.call("signature-adapter", "POST", "/webhooks/customer-signatures", callback,
                 headers=harness.webhook_headers("m02-signature-provider", signature="valid"))
    assert len(harness.m02_state().signatures) == signatures + 1  # Kept as evidence.
    app = case.m01()
    assert (app.state, app.customer_signature_id) == ("draft", None)
    assert case.progress()["customer_signature"] == {"state": "pending", "id": None, "at": None}
    assert case.sheet().body["customer_signature_id"] is None

    # An assessment of the old terms delivered now is not about the new ones, before or after they are signed.
    old = latest_event(harness.world, "suitability.assessed", assessment_id=earlier)
    consumer = M01EventConsumer(harness.world.modules["M01"].repository)
    for version, sign in ((8, True), (9, False)):
        result = consumer.consume({**old, "event_id": str(uuid4()), "aggregate_version": version})
        assert result.result_code == "earlier_terms_ignored"
        assert case.m01().suitability_assessment_id is None
        if sign:
            case.sign()
    assert case.accept(422).body["code"] == "gate_not_satisfied"
    case.gates["suitability_assessment_id"] = harness.reassess(case.customer, case.id, case.gates["kyc_submission_id"]).body["id"]
    assert case.accept().body["contract_id"]


def test_uc04_b_e01_a_revision_is_refused_without_a_trace(harness):
    case = RevisionCase(harness, item="service_capacity")
    harness.create_customer("member-b", "合成會員乙", "+886900000402")

    def stored():
        return case.m01(), harness.service("M02", "subscriptions").records[(harness.world.tenant_id, case.id)], len(harness.m01_state().applications)

    before = stored()
    handoff = case.choose("model-b")
    # The company did not ask for a new signature.
    assert case.progress()["can_revise"] is False
    assert case.revise(handoff, 409).body["code"] == "application_not_revisable"
    assert harness.start_signature("member-a", case.customer, case.id, harness.model_package_id, harness.model_package_sha256,
                                   expect=(409,)).body["code"] == "application_not_signable"
    assert stored() == before

    case.send(correction_items=["contract_terms"])
    before = stored()
    assert case.revise(handoff, 412, version=1).body["code"] == "stale_version"
    assert case.revise(handoff, 404, persona="member-b", version=before[0].version).body["code"] == "subscription_not_found"
    for persona in ("contract-operator", "company-acceptor", "cms-operator"):
        case.revise(handoff, 403, persona=persona)
    assert case.revise(None, 422).body["code"] == "match_handoff_required"
    assert case.revise(str(uuid4()), 409).body["code"] == "match_handoff_unavailable"
    for body in ({"plan_id": "model_signal", "handoff_id": handoff, "fixed_price": "1.00"},
                 {"plan_id": "model_signal", "handoff_id": handoff, "preceding_contract_id": None}):  # Neither is the member's to change.
        harness.call("member-a", "POST", f"{SUB_APPS}/{case.id}/revision", body, etag=f'"{before[0].version}"', expect=(422,))
    harness.call("member-a", "POST", f"{SUB_APPS}/{case.id}/revision", {"plan_id": "model_signal", "handoff_id": handoff}, expect=(428,))
    assert stored() == before

    # A revised draft stays its own case: the same package cannot be applied for beside it, and it can be cancelled.
    case.revise(handoff)
    beside = harness.call("member-a", "POST", SUB_APPS, {"plan_id": "model_signal", "handoff_id": case.choose("model-c"),
                                                         "preceding_contract_id": case.active["contract_id"]}, expect=(409,))
    assert beside.body["code"] == "subscription_draft_in_progress"
    assert [row["portfolio_ref"] for row in case.progress()["portfolios"]] == ["model-b"]
    withdrawn = harness.call("member-a", "POST", f"/applications/{case.id}/withdrawal", {"reason_code": "start_over"},
                             etag=f'"{case.m01().version}"')
    assert withdrawn.body["state"] == "withdrawn"
    assert case.revise(handoff, 409).body["code"] == "application_not_revisable"


@pytest.mark.parametrize("closed", ["accepted", "rejected", "withdrawn"])
@pytest.mark.parametrize("attempt", ["accept", "reject", "request_changes"])
def test_uc04_b_closed_application_cannot_be_decided_again(harness, closed, attempt):
    case = ReturnCase(harness, reviewed=True)
    if closed == "accepted":
        case.accept()
    elif closed == "rejected":
        key = f"reject-{uuid4()}"
        first = case.send(decision="reject", key=key)
        replay = case.send(decision="reject", key=key)
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.body == first.body
    else:
        harness.call("member-a", "POST", f"/applications/{case.id}/withdrawal",
                     {"reason_code": "start_over"}, etag=case.sheet().etag)
    assert case.sheet().body["state"] == closed
    before = harness.m02_state()
    if attempt == "accept":
        response = case.accept(409)
    elif attempt == "reject":
        response = case.send(409, decision="reject")
    else:
        response = case.send(409, correction_items=["contract_terms"])
    assert response.body["code"] == ("contract_already_exists" if closed == "accepted" else "application_terminal")
    after = harness.m02_state()
    assert after.acceptance_decisions == before.acceptance_decisions
    assert after.contracts == before.contracts
    assert after.entitlements == before.entitlements
    assert after.jobs == before.jobs
    assert after.outbox == before.outbox


@pytest.mark.parametrize("decision", ["accept", "reject"])
def test_uc04_b_e01_a_decided_application_cannot_be_revised(harness, decision):
    case = RevisionCase(harness, item=None)
    if decision == "accept":
        case.accept()
    else:
        case.send(decision="reject")
    assert case.progress()["can_revise"] is False
    assert case.revise(case.choose("model-b"), 409).body["code"] == "application_not_revisable"


def test_uc04_b_e01_a_customer_question_stays_open_while_the_terms_are_revised(harness):
    """N2: new terms do not answer the question about the customer's own data."""
    case = RevisionCase(harness, item=None)
    case.publish(checked=True)
    case.send(correction_items=["customer_data", "contract_terms"], requested_fields=["risk_tolerance"])
    case.revise(case.choose("model-b"))
    case.sign()
    case.gates["suitability_assessment_id"] = harness.reassess(case.customer, case.id, case.gates["kyc_submission_id"]).body["id"]
    assert case.accept(422).body["code"] == "gate_not_satisfied"
    case.publish(2, risk_tolerance="低")
    case.h.check_website(case.site, 2)
    assert case.accept().body["contract_id"]


def test_uc04_b_e02_reject_with_injected_payment_condition_queues_one_refund_review_and_keeps_existing_service(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    orig_contract_id = active["contract_id"]
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    contracts_before = len(harness.m02_state().contracts)

    # Injected straight into the fake M02 payment port; no such M14 payment exists. The link to an
    # original M14 payment is covered by test_uc04_b_e02_payment_received_before_acceptance_*.
    payment_ref = "injected-condition-without-m14-payment"
    harness.service("M02", "payments").set_condition(harness.world.tenant_id, app_id, payment_ref)

    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    rejected = harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
        "decision": "reject",
        "package_version_id": harness.model_package_id,
        "customer_signature_id": sig_id,
        "reason_code": "capacity_or_policy_decline",
    }, etag=current.etag)
    assert rejected.body["contract_id"] is None
    assert len(harness.m02_state().contracts) == contracts_before
    harness.world.tick()

    refund_jobs = [
        job for job in harness.m02_state().jobs.values()
        if job.kind == "refund_review" and job.payload.get("application_id") == app_id
    ]
    assert len(refund_jobs) == 1

    prog = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert prog["company_acceptance"] == "rejected"
    assert prog["entitlement"]["state"] == "closed"
    assert harness.m02_state().contracts[(harness.world.tenant_id, orig_contract_id)].status == "effective"


def _pay_without_contract(harness: SubscriptionHarness, app_id: str) -> str:
    intent = harness.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": app_id,
        "amount": {"amount": "1200.00", "currency": "TWD"},
        "method": "card",
        "return_route": "application_progress",
    }).body["id"]
    receipt = harness.asset(f"pre-accept receipt {intent}", content=f"synthetic {intent}")
    harness.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()),
        "provider_transaction_ref": f"ptx-{intent[:8]}",
        "payment_intent_id": intent,
        "status": "paid",
        "amount": {"amount": "1200.00", "currency": "TWD"},
        "provider_occurred_at": _iso(harness.now),
        "evidence_asset_id": receipt.asset_id,
    }, headers=harness.webhook_headers("payment-provider-01"))
    harness.world.tick()
    return latest_event(harness.world, "finance.payment_confirmed", application_id=app_id)["payload"]["payment_id"]


def _refund_reviews(harness: SubscriptionHarness, app_id: str) -> list[list[str]]:
    return [job.payload["payment_ids"] for job in harness.m02_state().jobs.values()
            if job.kind == "refund_review" and job.payload.get("application_id") == app_id]


@pytest.mark.parametrize("paid_first", [True, False])
def test_uc04_b_e02_payment_received_before_acceptance_or_after_rejection_keeps_the_original_payment(harness, paid_first):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)

    if paid_first:
        payment_id = _pay_without_contract(harness, app_id)
        received = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_id}").body
        # Money received is not a met contract condition and never forces an acceptance.
        assert received["payment"] == {"state": "received", "id": payment_id}
        assert (received["company_acceptance"], received["entitlement"]["state"]) == ("pending", "locked")
    current = harness.call("cms-operator", "GET", f"/applications/{app_id}")
    harness.call("company-acceptor", "POST", f"/applications/{app_id}/company-acceptance", {
        "decision": "reject",
        "package_version_id": harness.model_package_id,
        "customer_signature_id": sig_id,
        "reason_code": "policy_decline",
    }, etag=current.etag)
    harness.world.tick()
    invoices = len(harness.m14_state().invoices)
    if not paid_first:
        assert _refund_reviews(harness, app_id) == []
        payment_id = _pay_without_contract(harness, app_id)

    harness.world.tick()
    assert _refund_reviews(harness, app_id) == [[payment_id]]
    assert len(harness.m14_state().invoices) == invoices  # No second receivable
    progress = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_id}").body
    assert progress["payment"] == {"state": "refund_review", "id": payment_id}
    assert (progress["company_acceptance"], progress["contract_id"], progress["entitlement"]["state"]) == ("rejected", None, "closed")
    assert harness.m02_state().contracts[(harness.world.tenant_id, active["contract_id"])].status == "effective"


# =============================================================================
# UC-04-C: 已具權益但網站開通未知或失敗
# =============================================================================


def test_uc04_c_n01_unknown_activation_recovers_original_receipt_without_duplicate_subscription(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    contract_id = harness.accept_app(app_id, harness.model_package_id, sig_id, gates).body["contract_id"]

    provider = harness.service("M02", "legendflow_subscriptions")
    provider.mode = "unknown"
    harness.pay_contract(active["customer_id"], app_id, contract_id, total="1200.00")

    unknown = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert unknown["contract_state"] == "effective"
    assert unknown["entitlement"]["state"] == "active"
    assert len(unknown["entitlement"]["active_ids"]) == 1
    assert (unknown["legendflow"]["state"], unknown["legendflow"]["receipt"]) == ("unknown", None)
    assert provider.lookup(harness.world.tenant_id, app_id) is None
    assert len(harness.submissions_for(app_id)) == 1
    ent_id = unknown["entitlement"]["active_ids"][0]
    valid_until_before = harness.m02_state().entitlements[(harness.world.tenant_id, ent_id)].valid_until
    payments_before = len(harness.m14_state().payments)
    contracts_before = len(harness.m02_state().contracts)

    # Second tick while still unknown must NOT resubmit or create duplicates
    harness.world.tick()
    assert len(harness.submissions_for(app_id)) == 1
    assert len(harness.m14_state().payments) == payments_before
    assert len(harness.m02_state().contracts) == contracts_before

    # External provider finishes original activation -> next tick recovers via lookup()
    provider.acknowledge(harness.world.tenant_id, app_id, (ent_id,), ("model-a",))
    harness.world.tick()
    recovered = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert recovered["legendflow"]["state"] == "acknowledged"
    assert recovered["legendflow"]["receipt"]["application_id"] == app_id
    assert recovered["legendflow"]["receipt"]["entitlement_ids"] == [ent_id]
    assert recovered["legendflow"]["receipt"]["portfolio_refs"] == ["model-a"]
    assert len(harness.submissions_for(app_id)) == 1
    assert len(harness.m14_state().payments) == payments_before
    assert len(harness.m02_state().contracts) == contracts_before
    assert harness.m02_state().entitlements[(harness.world.tenant_id, ent_id)].valid_until == valid_until_before


def _unknown_activation(harness: SubscriptionHarness) -> tuple[str, str, str]:
    """Paid, effective subscription whose only LegendFlow submission returned no result."""
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    contract_id = harness.accept_app(app_id, harness.model_package_id, sig_id, gates).body["contract_id"]
    harness.service("M02", "legendflow_subscriptions").mode = "unknown"
    harness.pay_contract(active["customer_id"], app_id, contract_id, total="1200.00")
    prog = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_id}").body
    assert (prog["legendflow"]["state"], prog["legendflow"]["receipt"]) == ("unknown", None)
    assert prog["contract_state"] == "effective" and prog["entitlement"]["state"] == "active"
    return app_id, contract_id, prog["entitlement"]["active_ids"][0]


def test_uc04_c_n01_recovered_receipt_keeps_provider_and_local_backfill_times(harness, monkeypatch):
    app_id, _, ent_id = _unknown_activation(harness)
    path = f"{SUB_APPS}/{app_id}"
    submitted = harness.call("contract-operator", "GET", path).body["legendflow"]
    harness.service("M02", "legendflow_subscriptions").acknowledge(
        harness.world.tenant_id, app_id, (ent_id,), ("model-a",)
    )
    recovered_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    monkeypatch.setattr(subscriptions_module, "utc_now", lambda: recovered_at)
    harness.world.tick()
    legendflow = harness.call("contract-operator", "GET", path).body["legendflow"]
    assert legendflow["state"] == "acknowledged"
    assert legendflow["backfilled_at"] == _iso(recovered_at)
    assert legendflow["submitted_at"] == submitted["submitted_at"] < legendflow["receipt"]["received_at"] < legendflow["backfilled_at"]
    assert (legendflow["event_ref"], legendflow["next_check_at"]) == (submitted["event_ref"], None)

    # A later run must not move either time.
    monkeypatch.setattr(subscriptions_module, "utc_now", lambda: recovered_at + timedelta(minutes=5))
    harness.world.tick()
    assert harness.call("contract-operator", "GET", path).body["legendflow"] == legendflow


def test_uc04_c_n01_receipt_returned_by_the_submission_is_not_a_backfill(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    path = f"{SUB_APPS}/{active['application_id']}"
    legendflow = harness.call("contract-operator", "GET", path).body["legendflow"]
    assert legendflow["state"] == "acknowledged" and legendflow["submitted_at"]
    assert legendflow["backfilled_at"] is None and legendflow["escalation_required_at"] is None
    # Members see the result, not the internal investigation fields.
    assert set(harness.call("member-a", "GET", path).body["legendflow"]) == {"state", "receipt"}


def test_uc04_c_n01_retry_resends_the_original_event_only_after_the_provider_confirms_it_never_ran(harness, monkeypatch):
    app_id, contract_id, ent_id = _unknown_activation(harness)
    tenant = harness.world.tenant_id
    provider = harness.service("M02", "legendflow_subscriptions")
    path, reason = f"{SUB_APPS}/{app_id}/activation-sync/retry", {"reason_code": "provider_confirmed_not_executed"}
    contracts_before = len(harness.m02_state().contracts)
    payments_before = len(harness.m14_state().payments)
    sent: list[tuple[Any, ...]] = []
    original_submit = provider.submit
    monkeypatch.setattr(provider, "submit", lambda *args: (sent.append(args), original_submit(*args))[1])

    harness.world.tick()
    assert sent == []  # Workers must not resend by themselves while the result is unknown
    # A missing receipt is not evidence that the request never ran.
    assert provider.lookup(tenant, app_id) is None
    refused = harness.call("contract-operator", "POST", path, reason, expect=(409,))
    assert refused.body["code"] == "activation_result_unknown" and sent == []

    provider.not_executed[tenant, app_id, (ent_id,)] = "synthetic-legendflow:not-executed-01"
    for persona in ("member-a", "sales", "company-acceptor"):
        harness.call(persona, "POST", path, reason, expect=(403,))
    assert sent == []

    provider.mode = "acknowledged"
    key = f"uc04-c-n01-retry-{uuid4()}"
    done = harness.call("contract-operator", "POST", path, reason, key=key)
    assert sent == [(tenant, app_id, (ent_id,), ("model-a",))]
    assert done.body["legendflow"]["state"] == "acknowledged" and done.body["legendflow"]["retried_at"]
    assert done.body["legendflow"]["backfilled_at"] is None
    replay = harness.call("contract-operator", "POST", path, reason, key=key)
    assert replay.headers["Idempotency-Replayed"] == "true" and len(sent) == 1
    again = harness.call("contract-operator", "POST", path, reason, expect=(409,))
    assert again.body["code"] == "activation_already_confirmed" and len(sent) == 1

    assert harness.submissions_for(app_id) == [(tenant, app_id, (ent_id,))]
    assert len(harness.m02_state().contracts) == contracts_before
    assert len(harness.m14_state().payments) == payments_before
    assert done.body["contract_id"] == contract_id and done.body["entitlement"]["active_ids"] == [ent_id]
    audits = [row for row in harness.m02_state().audit_events if row.action == "m02.retry_subscription_activation"]
    assert [(row.result, row.reason_code) for row in audits] == [("resent", reason["reason_code"])]


def test_uc04_c_n01_retry_whose_own_result_is_unknown_needs_new_evidence(harness):
    app_id, _, ent_id = _unknown_activation(harness)
    provider = harness.service("M02", "legendflow_subscriptions")
    provider.not_executed[harness.world.tenant_id, app_id, (ent_id,)] = "synthetic-legendflow:not-executed-01"
    path, reason = f"{SUB_APPS}/{app_id}/activation-sync/retry", {"reason_code": "provider_confirmed_not_executed"}
    assert harness.call("contract-operator", "POST", path, reason).body["legendflow"]["state"] == "unknown"
    refused = harness.call("contract-operator", "POST", path, reason, expect=(409,))
    assert refused.body["code"] == "activation_result_unknown"
    provider.not_executed[harness.world.tenant_id, app_id, (ent_id,)] = "synthetic-legendflow:not-executed-01"
    assert harness.call("contract-operator", "POST", path, reason, expect=(409,)).body["code"] == "activation_result_unknown"


def test_uc04_c_e02_retry_is_refused_once_the_contract_has_ended(harness):
    app_id, contract_id, ent_id = _unknown_activation(harness)
    provider = harness.service("M02", "legendflow_subscriptions")
    provider.not_executed[harness.world.tenant_id, app_id, (ent_id,)] = "synthetic-legendflow:not-executed-01"
    provider.mode = "acknowledged"
    harness.call("contract-operator", "POST", f"/contracts/{contract_id}/termination", termination_request(
        harness, harness.m02_state().contracts[harness.world.tenant_id, contract_id].customer_id, contract_id,
        requested_at=_iso(harness.now), effective_at=_iso(harness.now),
        reason_code="customer_request", refund_evaluation_required=True,
    ), etag='"2"')
    refused = harness.call("contract-operator", "POST", f"{SUB_APPS}/{app_id}/activation-sync/retry",
                           {"reason_code": "provider_confirmed_not_executed"}, expect=(409,))
    assert refused.body["code"] == "activation_not_recoverable"
    assert provider.lookup(harness.world.tenant_id, app_id) is None


def test_uc04_c_e01_persistent_unknown_blocks_second_activation_and_preserves_original_event(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    handoff_id, _, _ = harness.prepare_matching_handoff(
        "member-a", active["customer_id"], active["suitability_assessment_id"], ("model-a",)
    )
    create_key = f"uc04-c-e01-{uuid4()}"
    create_body = {"plan_id": "model_signal", "handoff_id": handoff_id, "preceding_contract_id": active["contract_id"]}
    app_id = harness.call("member-a", "POST", SUB_APPS, create_body, key=create_key).body["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    contract_id = harness.accept_app(app_id, harness.model_package_id, sig_id, gates).body["contract_id"]

    provider = harness.service("M02", "legendflow_subscriptions")
    provider.mode = "unknown"
    harness.pay_contract(active["customer_id"], app_id, contract_id, total="1200.00")

    apps_before = len(harness.m01_state().applications)
    contracts_before = len(harness.m02_state().contracts)
    payments_before = len(harness.m14_state().payments)
    entitlements_before = len(harness.m02_state().entitlements)

    for _ in range(3):
        harness.world.tick()
    prog = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert prog["entitlement"]["state"] == "active"
    assert (prog["legendflow"]["state"], prog["legendflow"]["receipt"]) == ("unknown", None)
    assert len(harness.submissions_for(app_id)) == 1

    # Re-sending same idempotency key or same handoff_id replays original app without new subscription
    replay_same_key = harness.call("member-a", "POST", SUB_APPS, create_body, key=create_key)
    replay_new_key = harness.call("member-a", "POST", SUB_APPS, create_body, key=f"uc04-c-e01-retry-{uuid4()}")
    assert replay_same_key.headers.get("Idempotency-Replayed") == "true"
    assert replay_new_key.headers.get("Idempotency-Replayed") == "true"
    assert replay_same_key.body["application_id"] == app_id
    assert replay_new_key.body["application_id"] == app_id
    assert len(harness.m01_state().applications) == apps_before
    assert len(harness.m02_state().contracts) == contracts_before
    assert len(harness.m14_state().payments) == payments_before
    assert len(harness.m02_state().entitlements) == entitlements_before


def test_uc04_c_e01_unknown_sync_shows_original_event_next_check_and_escalation(harness, monkeypatch):
    app_id, _, _ = _unknown_activation(harness)
    path = f"{SUB_APPS}/{app_id}"
    first = harness.call("contract-operator", "GET", path).body["legendflow"]
    assert first["event_ref"].startswith(f"legendflow-activation:{app_id}:") and len(first["event_ref"]) <= 128
    planned = datetime.fromisoformat(first["next_check_at"])
    assert planned - datetime.fromisoformat(first["submitted_at"]) == subscriptions_module.RECHECK_INTERVAL
    assert first["escalation_required_at"] is None

    # Extra polls before the scheduled time record the query but neither move the plan nor escalate.
    early = planned - timedelta(minutes=1)
    monkeypatch.setattr(subscriptions_module, "utc_now", lambda: early)
    harness.world.tick()
    polled = harness.call("contract-operator", "GET", path).body["legendflow"]
    assert polled == {**first, "last_checked_at": _iso(early)}

    # Still unknown at the scheduled check: escalation is required and the next check is planned.
    monkeypatch.setattr(subscriptions_module, "utc_now", lambda: planned)
    harness.world.tick()
    due = harness.call("contract-operator", "GET", path).body["legendflow"]
    assert due == {
        **first, "last_checked_at": _iso(planned), "escalation_required_at": _iso(planned),
        "next_check_at": _iso(planned + subscriptions_module.RECHECK_INTERVAL),
    }

    # The source cannot be queried: the last answered query and the first escalation time stay as they were.
    def unavailable(*_):
        raise ConnectionError("synthetic source outage")

    monkeypatch.setattr(harness.service("M02", "legendflow_subscriptions"), "lookup", unavailable)
    later = planned + subscriptions_module.RECHECK_INTERVAL
    monkeypatch.setattr(subscriptions_module, "utc_now", lambda: later)
    harness.world.tick()
    outage = harness.call("contract-operator", "GET", path).body["legendflow"]
    assert outage == {**due, "next_check_at": _iso(later + subscriptions_module.RECHECK_INTERVAL)}
    assert len(harness.submissions_for(app_id)) == 1
    assert harness.call("member-a", "GET", path).body["legendflow"] == {"state": "unknown", "receipt": None}


def test_uc04_c_e01_unanswered_lookup_blocks_the_first_submission(harness, monkeypatch):
    provider = harness.service("M02", "legendflow_subscriptions")
    original = provider.lookup

    def unavailable(*_):
        raise ConnectionError("synthetic source outage")

    monkeypatch.setattr(provider, "lookup", unavailable)
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    path = f"{SUB_APPS}/{active['application_id']}"
    blocked = harness.call("contract-operator", "GET", path).body
    assert (blocked["entitlement"]["state"], blocked["legendflow"]["state"]) == ("active", "pending")
    assert harness.submissions_for(active["application_id"]) == []

    monkeypatch.setattr(provider, "lookup", original)
    harness.world.tick()
    assert harness.call("contract-operator", "GET", path).body["legendflow"]["state"] == "acknowledged"
    assert len(harness.submissions_for(active["application_id"])) == 1


def test_uc04_c_e02_period_ends_during_the_first_activation_lookup(harness, monkeypatch):
    provider = harness.service("M02", "legendflow_subscriptions")
    lookup = provider.lookup
    checked = []

    def slow_lookup(tenant, app_id, entitlement_ids):
        receipt = lookup(tenant, app_id, entitlement_ids)
        if not checked:
            checked.append(app_id)
            row = harness.m02_state().entitlements[tenant, entitlement_ids[0]]
            _advance_clock(monkeypatch, harness, row.valid_until)
        return receipt

    monkeypatch.setattr(provider, "lookup", slow_lookup)
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    app_id = active["application_id"]
    assert checked == [app_id]
    assert not any(f["target"] == "worker:M02.legendflow_subscription" for f in harness.world.failures)
    assert harness.submissions_for(app_id) == []
    assert (harness.world.tenant_id, app_id) not in harness.service("M02", "subscriptions").sync
    progress = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_id}").body
    assert progress["entitlement"] == {"state": "expired", "active_ids": []}
    assert progress["legendflow"]["state"] == "stopped"
    assert progress["legendflow"]["receipt"] is None


def test_uc04_c_e02_terminated_contract_before_recovery_blocks_reactivation_and_requires_new_application(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    sig_id = harness.sign_application("member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256)
    gates = harness.complete_reviews("member-a", active["customer_id"], app_id, sig_id, service_codes=[MODEL_SERVICE_CODE])
    contract_id = harness.accept_app(app_id, harness.model_package_id, sig_id, gates).body["contract_id"]

    provider = harness.service("M02", "legendflow_subscriptions")
    provider.mode = "unknown"
    harness.pay_contract(active["customer_id"], app_id, contract_id, total="1200.00")
    ent_id = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body["entitlement"]["active_ids"][0]
    assert len(harness.submissions_for(app_id)) == 1

    # Terminate the contract before recovery succeeds
    term = harness.call("contract-operator", "POST", f"/contracts/{contract_id}/termination", termination_request(
        harness, harness.m02_state().contracts[harness.world.tenant_id, contract_id].customer_id, contract_id,
        requested_at=_iso(harness.now), effective_at=_iso(harness.now),
        reason_code="customer_withdrawal", refund_evaluation_required=True,
    ), etag='"2"')
    assert term.body["state"] == "terminated" and term.body["version"] == 3
    harness.world.tick()
    assert harness.m02_state().entitlements[(harness.world.tenant_id, ent_id)].status == "revoked"

    # Late provider ack arrives -> sync_active re-verifies validity and refuses to acknowledge/revive
    provider.acknowledge(harness.world.tenant_id, app_id, (ent_id,), ("model-a",))
    harness.world.tick()
    assert harness.service("M02", "subscriptions").sync[(harness.world.tenant_id, app_id)]["state"] == "unknown"
    assert len(harness.submissions_for(app_id)) == 1
    assert harness.m02_state().entitlements[(harness.world.tenant_id, ent_id)].status == "revoked"

    # Re-evaluating entitlements cannot revive revoked entitlement
    harness.call("entitlement-service", "POST", f"/contracts/{contract_id}/entitlement-evaluations", {
        "cause_event_id": str(uuid4()),
        "policy_version": "recheck-after-term-v1",
    }, etag='"3"')
    assert harness.m02_state().entitlements[(harness.world.tenant_id, ent_id)].status == "revoked"

    # Terminated contract cannot be used as preceding_contract_id for a new subscription
    handoff_new, _, _ = harness.prepare_matching_handoff(
        "member-a", active["customer_id"], gates["suitability_assessment_id"], ("model-b",)
    )
    bad_prev = harness.call(
        "member-a",
        "POST",
        SUB_APPS,
        {"plan_id": "model_signal", "handoff_id": handoff_new, "preceding_contract_id": contract_id},
        expect=(404,),
    )
    assert bad_prev.body["code"] == "preceding_contract_unavailable"

    # The same selection without a preceding contract opens a separate application; the old contract stays terminated
    contracts_before = len(harness.m02_state().contracts)
    fresh = harness.call("member-a", "POST", SUB_APPS, {"plan_id": "model_signal", "handoff_id": handoff_new}, expect=(201,)).body
    assert fresh["application_id"] != app_id
    assert fresh["state"] == "draft" and fresh["preceding_contract_id"] is None
    assert fresh["contract_id"] is None and fresh["customer_signature"]["state"] == "pending"
    harness.world.tick()
    assert len(harness.m02_state().contracts) == contracts_before
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_id)].status == "terminated"
    assert harness.submissions_for(fresh["application_id"]) == []
    assert len(harness.submissions_for(app_id)) == 1


def test_uc04_c_e02_progress_stops_activation_after_contract_terminated(harness, monkeypatch):
    app_id, contract_id, ent_id = _unknown_activation(harness)
    path = f"{SUB_APPS}/{app_id}"
    unknown = harness.call("contract-operator", "GET", path).body["legendflow"]
    harness.call("contract-operator", "POST", f"/contracts/{contract_id}/termination", termination_request(
        harness, harness.m02_state().contracts[harness.world.tenant_id, contract_id].customer_id, contract_id,
        requested_at=_iso(harness.now), effective_at=_iso(harness.now),
        reason_code="customer_withdrawal", refund_evaluation_required=True,
    ), etag='"2"')
    # A late receipt and a passed check time must neither revive nor escalate the stopped event.
    harness.service("M02", "legendflow_subscriptions").acknowledge(
        harness.world.tenant_id, app_id, (ent_id,), ("model-a",)
    )
    monkeypatch.setattr(subscriptions_module, "utc_now", lambda: harness.now + timedelta(hours=1))
    harness.world.tick()
    prog = harness.call("contract-operator", "GET", path).body
    assert [row.status for row in harness.m02_state().entitlements.values() if row.contract_id == contract_id] == ["revoked"]
    assert (prog["contract_state"], prog["entitlement"]) == ("terminated", {"state": "revoked", "active_ids": []})
    assert prog["legendflow"]["state"] == "stopped" and prog["legendflow"]["receipt"] is None
    assert prog["legendflow"]["event_ref"] == unknown["event_ref"]
    assert prog["legendflow"]["next_check_at"] is None and prog["legendflow"]["escalation_required_at"] is None
    assert len(harness.submissions_for(app_id)) == 1
    member = harness.call("member-a", "GET", path).body
    assert (member["entitlement"]["state"], member["legendflow"]) == ("revoked", {"state": "stopped", "receipt": None})


# =============================================================================
# UC-04-D: 增購、續約與指定契約終止
# =============================================================================


def test_uc04_d_n01_parallel_addon_renewal_and_targeted_termination_isolate_contracts_and_stop_revenue(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    contract_a = active["contract_id"]

    # Parallel monthly model_signal add-on (independent price, invoice, payment, entitlement)
    created_b, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_b = created_b["application_id"]
    sig_b = harness.sign_application("member-a", active["customer_id"], app_b, harness.model_package_id, harness.model_package_sha256)
    gates_b = harness.complete_reviews("member-a", active["customer_id"], app_b, sig_b, service_codes=[MODEL_SERVICE_CODE])
    contract_b = harness.accept_app(app_b, harness.model_package_id, sig_b, gates_b).body["contract_id"]
    paid_b = harness.pay_contract(active["customer_id"], app_b, contract_b, total="1200.00")

    ents_parallel = harness.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]
    by_contract = {row["contract_id"]: row["state"] for row in ents_parallel}
    assert by_contract[contract_a] == "active"
    assert by_contract[contract_b] == "active"

    # Renewal amendment on Contract B adds a locked period that starts when the current one ends
    current_period = next(row for row in harness.m02_state().contract_services.values() if row.contract_id == contract_b)
    amend = harness.call("contract-operator", "POST", f"/contracts/{contract_b}/amendments", {
        "amendment_type": "renewal",
        "new_package_version_id": harness.model_package_id,
        "service_selections": [{
            "service_code": MODEL_SERVICE_CODE,
            "offer_version": "offer-v1",
            "quantity": 1,
            "billing_interval": "month",
            "quoted_price": {"amount": "1200.00", "currency": "TWD"},
            "tax_mapping_version": TAX_MAPPING_VERSION,
        }],
        "effective_at": _iso(current_period.ends_at),
    }, etag='"2"')
    assert amend.status == 201 and amend.body["state"] == "draft"
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_b)].version == 3
    renewed = next(
        row for row in harness.m02_state().contract_services.values() if row.predecessor_service_id == current_period.id
    )
    assert renewed.starts_at == current_period.ends_at
    period_states = {
        row.contract_service_id: (row.status, row.valid_from)
        for row in harness.m02_state().entitlements.values() if row.contract_id == contract_b
    }
    assert period_states == {
        current_period.id: ("active", current_period.starts_at),
        renewed.id: ("locked", current_period.ends_at),
    }

    # Unauthorized roles cannot terminate Contract B
    term_body = termination_request(
        harness, harness.m02_state().contracts[harness.world.tenant_id, contract_b].customer_id, contract_b,
        requested_at=_iso(harness.now), effective_at=_iso(harness.now),
        reason_code="customer_request", refund_evaluation_required=True,
    )
    for unauthorized in ("sales", "member-a"):
        harness.call(unauthorized, "POST", f"/contracts/{contract_b}/termination", term_body, etag='"3"', expect=(403,))

    # Authorized termination of Contract B ONLY + idempotent replay
    term_key = f"uc04-d-n01-term-{uuid4()}"
    term = harness.call("contract-operator", "POST", f"/contracts/{contract_b}/termination", term_body, etag='"3"', key=term_key)
    term_replay = harness.call("contract-operator", "POST", f"/contracts/{contract_b}/termination", term_body, etag='"3"', key=term_key)
    assert term_replay.headers.get("Idempotency-Replayed") == "true"
    assert term.body["state"] == "terminated" and term.body["version"] == 4
    harness.world.tick()

    _assert_termination_history(harness, contract_b, was_effective=True)
    refund_jobs = [
        j for j in harness.m02_state().jobs.values()
        if j.kind == "refund_review" and j.payload.get("contract_id") == contract_b
    ]
    assert len(refund_jobs) == 1

    # Contract A remains effective & active; Contract B entitlements are revoked
    ents_after = harness.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]
    assert all(row["state"] == "active" for row in ents_after if row["contract_id"] == contract_a)
    assert all(row["state"] == "revoked" for row in ents_after if row["contract_id"] == contract_b)
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_a)].status == "effective"

    # M14 stops further billing and excludes Contract B's unfulfilled period even with 0 refunds executed
    assert harness.m14_state().refunds == {}
    harness.call("finance-operator", "POST", "/finance/invoices", {
        "customer_id": active["customer_id"],
        "contract_id": contract_b,
        "invoice_date": harness.now.date().isoformat(),
        "due_date": (harness.now + timedelta(days=7)).date().isoformat(),
        "invoice_type": "service",
        "lines": [{
            "contract_service_id": str(uuid4()),
            "service_code": MODEL_SERVICE_CODE,
            "service_period_start": paid_b["service_period_start"],
            "service_period_end": paid_b["service_period_end"],
            "quantity": 1,
            "untaxed_service_amount": {"amount": paid_b["untaxed"], "currency": "TWD"},
            "tax_amount": {"amount": paid_b["tax"], "currency": "TWD"},
            "tax_code": TAX_CODE,
            "tax_mapping_version": TAX_MAPPING_VERSION,
        }],
    }, expect=(409,))
    rev_run = harness.call("finance-operator", "POST", "/finance/revenue-runs", {
        "period_start": harness.now.date().isoformat(),
        "period_end": (harness.now + timedelta(days=40)).date().isoformat(),
        "recognition_policy_version": RECOGNITION_POLICY_VERSION,
        "cutoff_at": _iso(harness.now + timedelta(days=40)),
        "dry_run": True,
    }).body
    assert rev_run["entry_count"] == 1
    assert rev_run["exception_count"] == 1
    # The run covers the first 40 service days, booked in whole dollars.
    start, end = (date.fromisoformat(active[f"service_period_{side}"][:10]) for side in ("start", "end"))
    assert Decimal(rev_run["recognized_untaxed_total"]["amount"]) == Decimal(active["untaxed"]) * 40 // (end - start).days


def test_uc04_d_n01_future_termination_keeps_the_service_until_its_effective_date(harness, monkeypatch):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    contract_id, app_id = active["contract_id"], active["application_id"]
    effective_at = harness.now + timedelta(days=30)
    body = termination_request(
        harness, harness.m02_state().contracts[harness.world.tenant_id, contract_id].customer_id, contract_id,
        requested_at=_iso(harness.now), effective_at=_iso(effective_at),
        reason_code="customer_request", refund_evaluation_required=True,
    )
    registered = harness.call("contract-operator", "POST", f"/contracts/{contract_id}/termination", body, etag='"2"').body
    assert (registered["state"], registered["terminated_at"]) == ("effective", None)
    assert datetime.fromisoformat(registered["termination_effective_at"]) == effective_at
    assert registered["allowed_actions"] == []

    def ended_events():
        return [row.event_type for row in harness.m02_state().outbox.values()
                if row.event_type in {"contract.terminated", "contract.service_ended"} and row.payload["contract_id"] == contract_id]

    _advance_clock(monkeypatch, harness, effective_at - timedelta(seconds=1))
    harness.world.tick()
    before = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert (before["contract_state"], before["entitlement"]["state"]) == ("effective", "active")
    assert before["refund"] == {"state": "review_pending", "id": None, "confirmed_at": None}
    assert ended_events() == []
    # A registered termination cannot be registered twice or extended by a renewal.
    twice = harness.call("contract-operator", "POST", f"/contracts/{contract_id}/termination", body, etag='"3"', expect=(409,))
    assert twice.body["code"] == "termination_already_registered"
    period = next(row for row in harness.m02_state().contract_services.values() if row.contract_id == contract_id)
    renewal = harness.call("contract-operator", "POST", f"/contracts/{contract_id}/amendments", {
        "amendment_type": "renewal", "new_package_version_id": harness.std_package_id,
        "service_selections": [period.features_snapshot], "effective_at": _iso(period.ends_at),
    }, etag='"3"', expect=(409,))
    assert renewal.body["code"] == "contract_termination_registered"

    _advance_clock(monkeypatch, harness, effective_at + timedelta(seconds=1))
    due = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert due["entitlement"] == {"state": "revoked", "active_ids": []}  # Not usable even before the worker runs
    harness.world.tick()
    contract = harness.call("contract-operator", "GET", f"/contracts/{contract_id}").body
    assert contract["state"] == "terminated" and datetime.fromisoformat(contract["terminated_at"]) == effective_at
    assert [row["status"] for row in contract["services"]] == ["revoked"]
    assert sorted(ended_events()) == ["contract.service_ended", "contract.terminated"]
    harness.world.tick()
    assert len(ended_events()) == 2
    assert harness.m14_state().refunds == {}  # The end date did not wait for any refund


def test_uc04_d_scheduled_cutoff_before_first_start_never_promises_activation(harness, monkeypatch):
    h = harness
    start = h.now + timedelta(days=7)
    app, contract, member, _ = _paid_before_start(h, start)
    cutoff = start - timedelta(microseconds=1)
    path = f"/contracts/{contract}"
    notice = termination_request(
        h, member["customer_id"], contract, requested_at=wire_time(h.now), effective_at=wire_time(cutoff),
        reason_code="customer_request", refund_evaluation_required=True,
    )
    current = h.call("contract-operator", "GET", path)
    h.call("contract-operator", "POST", path + "/termination", notice, etag=current.etag)
    before = h.call("member-a", "GET", f"{SUB_APPS}/{app}").body
    assert before["contract_state"] == "accepted" and before["service_period"] is None
    assert (before["entitlement"]["state"], before["legendflow"]["state"], before["waiting_on"]) == (
        "locked", "stopped", "refund")
    assert before["refund"]["state"] == "review_pending"
    upcoming = h.call("contract-operator", "GET", SUB_APPS + "?view=upcoming").body
    assert app not in {item["application_id"] for item in upcoming["items"]}
    _advance_clock(monkeypatch, h, start)
    h.world.tick()
    after = h.call("member-a", "GET", f"{SUB_APPS}/{app}").body
    assert after["contract_state"] == "terminated" and after["termination_effective_at"] == wire_time(cutoff)
    assert after["entitlement"] == {"state": "revoked", "active_ids": []}
    assert after["refund"] == before["refund"] and h.submissions_for(app) == []
    assert h.call("member-a", "GET", f"{SUB_APPS}/{member['application_id']}").body["entitlement"]["state"] == "active"


def test_uc04_d_scheduled_cutoff_excludes_a_prepared_renewal_from_both_cases(harness, monkeypatch):
    h = harness
    member = h.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    contract, customer = member["contract_id"], member["customer_id"]
    other, _, _ = h.start_model_subscription("member-a", member, with_preceding=False)
    path = f"/contracts/{contract}"
    rights = f"/customers/{customer}/entitlements"
    own_case = f"{SUB_APPS}/{member['application_id']}"
    other_case = f"{SUB_APPS}/{other['application_id']}"
    original = h.call("contract-operator", "GET", path).body
    h.call("contract-operator", "POST", path + "/amendments", {
        "amendment_type": "renewal", "new_package_version_id": original["package_version_id"],
        "service_selections": original["service_selections"], "effective_at": original["service_ends_at"],
    }, etag='"2"')
    h.call("entitlement-service", "POST", path + "/entitlement-evaluations", {
        "cause_event_id": str(uuid4()), "policy_version": "due-renewal-v1",
    }, etag='"3"')
    periods = h.call("contract-operator", "GET", path).body["services"]
    assert [row["status"] for row in periods] == ["active", "eligible"]
    parallel, = h.call("member-a", "GET", other_case).body["other_contracts"]
    assert parallel["contract_id"] == contract and parallel["ends_at"] == periods[1]["service_period_end"]

    # The next period starts exactly at the cutoff. Its original terms remain auditable.
    cutoff = original["service_ends_at"]
    notice = termination_request(
        h, customer, contract, requested_at=wire_time(h.now), effective_at=cutoff,
        reason_code="customer_no_renewal", refund_evaluation_required=False,
    )
    h.call("contract-operator", "POST", path + "/termination", notice, etag='"3"')
    snapshot = h.m02_state()
    own = h.call("member-a", "GET", own_case).body
    parallel, = h.call("member-a", "GET", other_case).body["other_contracts"]
    services = h.call("contract-operator", "GET", path).body["services"]
    listed = sorted(h.call("contract-operator", "GET", rights).body["items"], key=lambda row: row["valid_from"])
    assert own["entitlement"]["state"] == "active"
    assert (own["service_period"]["ends_at"], parallel["ends_at"],
            [row["status"] for row in services], [row["state"] for row in listed]) == (
        cutoff, cutoff, ["active", "locked"], ["active", "locked"])
    assert not h.call("member-a", "GET", rights + "?state=eligible").body["items"]
    assert services[1] == {**periods[1], "status": "locked"}
    assert h.m02_state().outbox == snapshot.outbox
    _advance_clock(monkeypatch, h, datetime.fromisoformat(cutoff))
    assert not h.call("member-a", "GET", other_case).body["other_contracts"]
    h.world.tick()
    ended = h.call("member-a", "GET", own_case).body
    assert ended["service_period"]["ends_at"] == ended["termination_effective_at"] == cutoff
    assert ended["entitlement"] == {"state": "revoked", "active_ids": []}
    assert ended["refund"] is None


def test_uc04_d_scheduled_cutoff_applies_before_the_worker_runs(harness, monkeypatch):
    from modules.publication.audience import availability

    h = harness
    member = h.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    tenant, customer, contract = h.world.tenant_id, member["customer_id"], member["contract_id"]
    path = f"/contracts/{contract}"
    rights = f"/customers/{customer}/entitlements"
    end = h.now + timedelta(days=2)
    request = termination_request(
        h, customer, contract, requested_at=wire_time(h.now), effective_at=wire_time(end),
        reason_code="customer_request", refund_evaluation_required=False,
    )
    key = f"schedule-{uuid4()}"
    original = h.m02_state()
    for replayed in ("false", "true"):
        receipt = h.call("contract-operator", "POST", path + "/termination", request, key=key, etag='"2"')
        assert receipt.headers["Idempotency-Replayed"] == replayed
        assert receipt.body["state"] == "effective"

    _advance_clock(monkeypatch, h, end - timedelta(microseconds=1))
    before = h.call("member-a", "GET", rights).body
    right, = before["items"]
    assert right["state"] == "active"
    scheduled = h.m02_state()
    row = scheduled.entitlements[tenant, right["id"]]
    owner = scheduled.contracts[tenant, contract]
    assert availability(row, owner, h.now) is None
    assert scheduled.contract_services == original.contract_services

    _advance_clock(monkeypatch, h, end)
    progress = h.call("member-a", "GET", f"{SUB_APPS}/{member['application_id']}").body
    detail = h.call("contract-operator", "GET", path).body
    listed, = h.call("member-a", "GET", rights).body["items"]
    assert progress["contract_state"] == detail["state"] == "terminated"
    assert progress["entitlement"]["state"] == detail["services"][0]["status"] == listed["state"] == "revoked"
    assert availability(row, owner, h.now) == "entitlement_not_active"
    assert detail["terminated_at"] == wire_time(end)
    assert progress["refund"] is None and progress["legendflow"]["state"] == "stopped"
    assert not h.call("contract-operator", "GET", rights + "?state=active&as_of=" + before["as_of"]).body["items"]
    # Reading the deadline doesn't land the worker's durable termination or issue a grant.
    assert h.m02_state().contracts[tenant, contract].status == "effective"
    assert h.m02_state().outbox == scheduled.outbox
    change, = [e for k, e in scheduled.outbox.items() if k not in original.outbox and e.event_type == "entitlement.changed"]
    assert (change.payload["state"], change.payload["valid_until"]) == ("active", wire_time(end))
    assert scheduled.entitlement_decisions[tenant, change.payload["decision_id"]].decision == "keep"

    # The synthetic HTTP middleware runs workers after every POST, including a 409.
    refused = h.call("contract-supervisor", "POST", f"/entitlements/{row.id}/suspension", {
        "reason_code": "legal_hold", "evidence_ref": h.asset("synthetic suspension").asset_id,
    }, etag=f'"{row.version}"', expect=(409,))
    assert refused.body["code"] == "entitlement_terminal"
    landed = h.m02_state()
    assert landed.contracts[tenant, contract].terminated_at == end
    assert landed.entitlements[tenant, row.id].status == "revoked"
    assert not any(job.kind == "refund_review" for job in landed.jobs.values())
    h.world.tick()
    assert h.m02_state().outbox == landed.outbox


def test_uc04_d_e01_customer_declines_upgrade_leaves_original_contract_intact(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    contract_a = active["contract_id"]
    orig_ver = harness.m02_state().contracts[(harness.world.tenant_id, contract_a)].version
    ents_before = harness.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]
    contracts_before = len(harness.m02_state().contracts)

    created, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_id = created["application_id"]
    withdrawn = harness.call("member-a", "POST", f"/applications/{app_id}/withdrawal", {
        "reason_code": "decline_subscription_upgrade",
    }, etag=f'"{created["application_version"]}"')
    assert withdrawn.body["state"] == "withdrawn"
    assert withdrawn.body["version"] == created["application_version"] + 1

    prog = harness.call("member-a", "GET", f"{SUB_APPS}/{app_id}").body
    assert prog["state"] == "withdrawn"
    assert prog["entitlement"]["state"] == "closed"
    assert prog["can_withdraw"] is False

    # Re-withdrawal and signing on withdrawn app are refused (M02 sees either stale version 412 or live withdrawn state 409)
    harness.call("member-a", "POST", f"/applications/{app_id}/withdrawal", {
        "reason_code": "repeat",
    }, etag=f'"{prog["application_version"]}"', expect=(409,))
    harness.start_signature(
        "member-a", active["customer_id"], app_id, harness.model_package_id, harness.model_package_sha256,
        expect=(409, 412),
    )
    assert [s for s in harness.m02_state().sessions.values() if s.application_id == app_id] == []
    assert len(harness.m02_state().contracts) == contracts_before
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_a)].status == "effective"
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_a)].version == orig_ver
    ents_after = harness.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]
    assert ents_after == ents_before


def _request_model_refund(harness, active, contract_b, paid_b, reason, *, partial=None):
    # Preview and request a refund linked to the original payment.
    req_ev = harness.asset(f"refund req evidence {contract_b}")
    refund_body = {
        "customer_id": active["customer_id"],
        "contract_id": contract_b,
        "original_payment_id": paid_b["payment_id"],
        "reason_code": reason,
        "requested_amount": {"amount": partial or "1200.00", "currency": "TWD"},
        "allocations": [{
            "invoice_line_ref": paid_b["invoice_line_id"],
            "recognition_id": None,
            "unearned_amount": {"amount": partial or paid_b["untaxed"], "currency": "TWD"},
            "earned_reversal_amount": {"amount": "0.00", "currency": "TWD"},
            "tax_adjustment_amount": {"amount": "0.00" if partial else paid_b["tax"], "currency": "TWD"},
        }],
        "calculation_policy_version": "refund-policy-v1",
        "customer_request_evidence_id": req_ev.asset_id,
    }
    preview = harness.call("finance-operator", "POST", "/finance/refunds/preview", refund_body).body
    refund_body["preview_sha256"] = preview["preview_sha256"]
    return harness.call("finance-operator", "POST", "/finance/refunds", refund_body)


def _paid_model_subscription(harness):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created_b, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_b = created_b["application_id"]
    sig_b = harness.sign_application("member-a", active["customer_id"], app_b, harness.model_package_id, harness.model_package_sha256)
    gates_b = harness.complete_reviews("member-a", active["customer_id"], app_b, sig_b, service_codes=[MODEL_SERVICE_CODE])
    contract_b = harness.accept_app(app_b, harness.model_package_id, sig_b, gates_b).body["contract_id"]
    paid_b = harness.pay_contract(active["customer_id"], app_b, contract_b, total="1200.00")

    return active, app_b, contract_b, paid_b


def test_uc04_d_e02_new_rejection_keeps_open_partial_refund_visible(harness):
    active, app_b, contract_b, paid_b = _paid_model_subscription(harness)
    harness.call("contract-operator", "POST", f"/contracts/{contract_b}/termination", termination_request(
        harness, active["customer_id"], contract_b, requested_at=_iso(harness.now), effective_at=_iso(harness.now),
        reason_code="customer_withdrawal", refund_evaluation_required=True,
    ), etag='"2"')
    first = _request_model_refund(harness, active, contract_b, paid_b, "contract_terminated", partial="100.00")
    harness.world.tick()
    second = _request_model_refund(harness, active, contract_b, paid_b, "billing_dispute", partial="50.00")

    def reject(case):
        result = harness.call("finance-checker", "POST", f"/finance/refunds/{case.body['id']}/approval", {
            "decision": "reject", "reason_code": "billing_correct",
            "evidence_asset_ids": [harness.asset(f"decision {case.body['id']}").asset_id],
        }, etag=case.etag)
        assert result.body["state"] == "rejected"

    reject(second)
    progress = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_b}").body
    assert progress["refund"] == {"state": "approval_pending", "id": first.body["id"], "confirmed_at": None}
    assert progress["waiting_on"] == "refund"
    reject(first)
    settled = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_b}").body
    assert settled["waiting_on"] is None
    assert settled["refund"]["state"] == "rejected"
    assert settled["contract_state"] == progress["contract_state"] == "terminated"


def test_uc04_d_e02_prior_rejected_refund_does_not_resolve_new_termination(harness, monkeypatch):
    active, app_b, contract_b, paid_b = _paid_model_subscription(harness)

    prior = _request_model_refund(harness, active, contract_b, paid_b, "billing_dispute")
    refund_id = prior.body["id"]
    rejected = harness.call("finance-checker", "POST", f"/finance/refunds/{refund_id}/approval", {
        "decision": "reject", "reason_code": "billing_correct",
        "evidence_asset_ids": [harness.asset("prior billing decision").asset_id],
    }, etag=prior.etag)
    assert rejected.body["state"] == "rejected"

    original = harness.call("finance-operator", "GET", f"/finance/refunds/{refund_id}").body
    _advance_clock(monkeypatch, harness, datetime.now(timezone.utc) + timedelta(seconds=1))
    harness.call("contract-operator", "POST", f"/contracts/{contract_b}/termination", termination_request(
        harness, active["customer_id"], contract_b, requested_at=_iso(harness.now), effective_at=_iso(harness.now),
        reason_code="customer_withdrawal", refund_evaluation_required=True,
    ), etag='"2"')
    progress = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_b}").body
    assert progress["contract_state"] == "terminated"
    assert progress["refund"] == {"state": "review_pending", "id": None, "confirmed_at": None}
    assert progress["waiting_on"] == "refund"
    assert harness.call("finance-operator", "GET", f"/finance/refunds/{refund_id}").body == original


def test_uc04_d_e02_unknown_refund_preserves_termination_date_and_confirmation_updates_finance_only(harness):
    active, app_b, contract_b, paid_b = _paid_model_subscription(harness)

    # Terminate Contract B at an explicit timestamp
    term_time = harness.now
    term = harness.call("contract-operator", "POST", f"/contracts/{contract_b}/termination", termination_request(
        harness, harness.m02_state().contracts[harness.world.tenant_id, contract_b].customer_id, contract_b,
        requested_at=_iso(term_time), effective_at=_iso(term_time),
        reason_code="customer_withdrawal", refund_evaluation_required=True,
    ), etag='"2"').body
    recorded_terminated_at = term["terminated_at"]
    harness.world.tick()

    refund = _request_model_refund(harness, active, contract_b, paid_b, "contract_terminated")
    refund_id = refund.body["id"]
    checker_ev = harness.asset(f"refund approve evidence {refund_id}")
    approved = harness.call("finance-checker", "POST", f"/finance/refunds/{refund_id}/approval", {
        "decision": "approve",
        "reason_code": "termination_verified",
        "evidence_asset_ids": [checker_ev.asset_id],
    }, etag=refund.etag)

    # Refund provider times out -> reconciliation_required (1 submit call)
    provider_key = f"ux5-sub-refund-{uuid4().hex[:12]}"
    refund_provider = harness.service("M14", "refund_provider")
    refund_provider.register(provider_key, "timeout")
    executed = harness.call("refund-service", "POST", f"/finance/refunds/{refund_id}/execution", {
        "approval_record_id": refund_id,
        "original_payment_id": paid_b["payment_id"],
        "provider_idempotency_key": provider_key,
        "last_provider_status": "not_submitted",
    }, etag=approved.etag).body
    assert executed["state"] == "reconciliation_required"
    assert refund_provider.submit_calls == [provider_key]

    # Dual timeline while refund is unknown
    progress_mid = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_b}").body
    assert progress_mid["contract_state"] == "terminated" and progress_mid["entitlement"]["state"] == "revoked"
    assert progress_mid["refund"] == {"state": "reconciliation_required", "id": refund_id, "confirmed_at": None}
    contract_mid = harness.call("contract-operator", "GET", f"/contracts/{contract_b}").body
    assert contract_mid["state"] == "terminated"
    assert contract_mid["terminated_at"] == recorded_terminated_at
    rev_mid = harness.call("finance-operator", "POST", "/finance/revenue-runs", {
        "period_start": harness.now.date().isoformat(),
        "period_end": (harness.now + timedelta(days=40)).date().isoformat(),
        "recognition_policy_version": RECOGNITION_POLICY_VERSION,
        "cutoff_at": _iso(harness.now + timedelta(days=40)),
        "dry_run": True,
    }).body
    assert rev_mid["exception_count"] == 1

    # Confirm original refund 3 days later -> finance updates only, terminated_at unchanged
    confirm_at = term_time + timedelta(days=3)
    refund_receipt = harness.asset(f"refund confirmed receipt {refund_id}")
    harness.call("payment-adapter", "POST", "/webhooks/refunds", {
        "event_id": str(uuid4()),
        "refund_id": refund_id,
        "provider_refund_ref": f"rtx-{refund_id[:8]}",
        "status": "confirmed",
        "amount": {"amount": "1200.00", "currency": "TWD"},
        "provider_occurred_at": _iso(confirm_at),
        "evidence_asset_id": refund_receipt.asset_id,
    })
    harness.world.tick()

    refund_final = harness.call("finance-operator", "GET", f"/finance/refunds/{refund_id}").body
    assert refund_final["state"] == "accounting_adjusted"
    assert refund_final["confirmed_at"] == _iso(confirm_at)
    assert len(harness.m14_state().refunds) == 1
    assert refund_provider.submit_calls == [provider_key]

    progress_final = harness.call("contract-operator", "GET", f"{SUB_APPS}/{app_b}").body
    assert progress_final["refund"]["state"] == "accounting_adjusted"
    assert progress_final["termination_effective_at"] == progress_mid["termination_effective_at"]
    contract_final = harness.call("contract-operator", "GET", f"/contracts/{contract_b}").body
    assert contract_final["state"] == "terminated"
    assert contract_final["terminated_at"] == recorded_terminated_at
    assert all(
        row.status == "revoked"
        for row in harness.m02_state().entitlements.values()
        if row.contract_id == contract_b
    )


def test_uc04_d_e03_overlap_gap_or_new_price_is_blocked_and_the_corrected_renewal_starts_on_its_own_date(harness, monkeypatch):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created_b, _, _ = harness.start_model_subscription("member-a", active, ("model-a",))
    app_b = created_b["application_id"]
    sig_b = harness.sign_application("member-a", active["customer_id"], app_b, harness.model_package_id, harness.model_package_sha256)
    gates_b = harness.complete_reviews("member-a", active["customer_id"], app_b, sig_b, service_codes=[MODEL_SERVICE_CODE])
    contract_b = harness.accept_app(app_b, harness.model_package_id, sig_b, gates_b).body["contract_id"]
    harness.pay_contract(active["customer_id"], app_b, contract_b, total="1200.00")

    def periods():
        return sorted((row for row in harness.m02_state().contract_services.values() if row.contract_id == contract_b),
                      key=lambda row: row.starts_at)

    original = periods()[0]

    def renew(effective_at, etag, expect=(201,), consent=None, **terms):
        body = {
            "amendment_type": "renewal", "new_package_version_id": harness.model_package_id,
            "service_selections": [{**original.features_snapshot, **terms}], "effective_at": _iso(effective_at),
        }
        if consent:
            body["customer_consent_evidence_id"] = consent
        return harness.call("contract-operator", "POST", f"/contracts/{contract_b}/amendments", body, etag=etag, expect=expect)

    overlap = renew(original.ends_at - timedelta(days=10), '"2"', (409,)).body
    assert overlap["code"] == "service_period_overlap" and "10 days overlap and would be charged twice" in overlap["detail"]
    gap = renew(original.ends_at + timedelta(days=10), '"2"', (409,)).body
    assert gap["code"] == "service_period_gap" and "10 days without service" in gap["detail"]
    new_price = {"quoted_price": {"amount": "1500.00", "currency": "TWD"}}
    assert renew(original.ends_at, '"2"', (409,), **new_price).body["code"] == "customer_consent_required"
    assert renew(original.ends_at, '"2"', (422,), consent=str(uuid4()), **new_price).body["code"] == "evidence_not_found"
    assert periods() == [original]  # Nothing was moved or saved
    assert harness.m02_state().contracts[(harness.world.tenant_id, contract_b)].version == 2

    document = {"contract_id": contract_b, "amendment_type": "renewal", "new_package_version_id": harness.model_package_id,
                "effective_at": wire_time(original.ends_at), "service_selections": [{**original.features_snapshot, **new_price}]}
    customer = active["customer_id"]
    consent = _consent_asset(harness, customer, "contract_amendment", **document)
    # Even genuine consent is insufficient before the synthetic company offer is updated.
    before_change = _business_state(harness)
    assert renew(original.ends_at, '"2"', (409,), consent=consent, **new_price).body["code"] == "subscription_terms_unavailable"
    assert _business_state(harness) == before_change
    source = harness.service("M03", "matching_inputs")
    inputs = source.read(harness.world.tenant_id, active["customer_id"])
    source.set_catalog(inputs.listings, [replace(offer, amount="1500.00") for offer in inputs.offers])
    monkeypatch.setitem(subscriptions_module.PLANS, "model_signal", replace(subscriptions_module.PLANS["model_signal"], amount="1500.00"))
    for owner, purpose, delta in ((str(uuid4()), "contract_amendment", {}), (None, "contract_amendment", {}),
                                  (customer, "privacy", {}), (customer, "contract_amendment", {"granted": False}),
                                  (customer, "contract_amendment", {"contract_id": str(uuid4())}),
                                  (customer, "contract_amendment", {"service_selections": [original.features_snapshot]}),
                                  (customer, "contract_amendment", {"effective_at": wire_time(original.ends_at + timedelta(days=1))})):
        wrong = _consent_asset(harness, owner, purpose, **{**document, **delta})
        assert renew(original.ends_at, '"2"', (422,), consent=wrong, **new_price).body["code"] == "customer_consent_mismatch"
        assert _business_state(harness) == before_change
    amendment = renew(original.ends_at, '"2"', consent=consent, **new_price)
    saved = harness.m02_state().amendments[harness.world.tenant_id, amendment.body["id"]]
    assert saved.customer_consent_evidence_id == consent
    assert saved.consent_document_sha256 == harness.world.assets[consent].sha256
    renewed = periods()[1]
    assert (renewed.starts_at, renewed.predecessor_service_id) == (original.ends_at, original.id)
    # The same period cannot be sold twice.
    assert renew(original.ends_at, '"3"', (409,), consent=consent, **new_price).body["code"] == "service_period_overlap"

    before = harness.call("member-a", "GET", f"{SUB_APPS}/{app_b}").body
    assert before["entitlement"]["state"] == "active" and len(before["entitlement"]["active_ids"]) == 1
    paid = harness.pay_contract(active["customer_id"], app_b, contract_b, total="1500.00", service_ids=(renewed.id,))
    after = harness.call("member-a", "GET", f"{SUB_APPS}/{app_b}").body
    assert after["entitlement"] == before["entitlement"] and after["payment"] == before["payment"]
    assert after["fixed_total"] == before["fixed_total"] == {"amount": "1200.00", "currency": "TWD"}

    _advance_clock(monkeypatch, harness, renewed.starts_at)
    harness.world.tick()
    rows = {row.contract_service_id: row for row in harness.m02_state().entitlements.values() if row.contract_id == contract_b}
    assert rows[original.id].status == "expired" and rows[renewed.id].status == "active"
    assert rows[renewed.id].payment_condition_ref == paid["payment_id"]
    for persona in ("member-a", "contract-operator"):
        current = harness.call(persona, "GET", f"{SUB_APPS}/{app_b}").body
        assert current["entitlement"]["active_ids"] == [rows[renewed.id].id]
        assert current["payment"] == {"state": "confirmed", "id": paid["payment_id"]}
        assert current["fixed_total"] == {"amount": "1500.00", "currency": "TWD"}
        assert current["waiting_on"] is None


def test_uc04_d_e03_unpaid_renewal_is_not_activated_by_the_original_payment(harness, monkeypatch):
    active = harness.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    contract_id = active["contract_id"]
    original = next(row for row in harness.m02_state().contract_services.values() if row.contract_id == contract_id)
    harness.call("contract-operator", "POST", f"/contracts/{contract_id}/amendments", {
        "amendment_type": "renewal", "new_package_version_id": harness.std_package_id,
        "service_selections": [original.features_snapshot], "effective_at": _iso(original.ends_at),
    }, etag='"2"')
    _advance_clock(monkeypatch, harness, original.ends_at + timedelta(seconds=1))
    harness.call("entitlement-service", "POST", f"/contracts/{contract_id}/entitlement-evaluations", {
        "cause_event_id": str(uuid4()), "policy_version": "due-renewal-v1",
    }, etag='"3"')
    harness.world.tick()
    rows = {row.contract_service_id: row.status for row in harness.m02_state().entitlements.values() if row.contract_id == contract_id}
    assert rows.pop(original.id) == "expired"
    assert set(rows.values()).isdisjoint({"active"})
    progress = harness.call("contract-operator", "GET", f"{SUB_APPS}/{active['application_id']}").body
    assert progress["payment"] == {"state": "pending", "id": None}
    # The annual term also outlives the 180-day clearance. Its suspension takes priority.
    assert progress["checks"]["business_clearance"] == "failed"
    assert progress["waiting_on"] == "entitlement"
    assert progress["legendflow"]["receipt"] is None


def test_uc04_d_e03_unpaid_monthly_renewal_goes_to_finance_and_recovers_once(harness, monkeypatch):
    h = harness
    customer, app, contract, body = _monthly_renewal(h)
    path = f"{SUB_APPS}/{app}"
    first = h.call("member-a", "GET", path).body
    h.call("member-a", "POST", f"/contracts/{contract}/amendments", body, etag='"2"')
    renewal = next(row for row in h.m02_state().contract_services.values()
                   if row.contract_id == contract and row.predecessor_service_id)
    _advance_clock(monkeypatch, h, renewal.starts_at - timedelta(microseconds=1))
    before = h.call("member-a", "GET", path).body
    for fact in ("entitlement", "payment", "legendflow"):
        assert before[fact] == first[fact]

    _advance_clock(monkeypatch, h, renewal.starts_at)
    h.world.tick()
    waiting = h.call("contract-operator", "GET", path).body
    assert waiting["payment"] == {"state": "pending", "id": None}
    assert waiting["waiting_on"] == "payment" and waiting["entitlement"]["active_ids"] == []
    assert waiting["legendflow"]["receipt"] is None
    tenant = h.world.tenant_id
    first_id = renewal.predecessor_service_id
    assert h.m14_state().contracts[tenant, contract].ended_services == {first_id: renewal.starts_at}
    assert h.world.modules["M10"].repository.snapshot().contract_service_to_contract[tenant, first_id] == contract
    assert h.world.modules["M11"].repository.snapshot().service_ends[tenant, first_id] == (contract, renewal.starts_at)
    queue = h.call("contract-operator", "GET", SUB_APPS + "?view=external").body
    assert [(item["application_id"], item["waiting_on"]) for item in queue["items"]] == [(app, "payment")]

    intent = h.prepare_payment(customer, app, contract, total="1200.00", service_ids=(renewal.id,))["payment_intent_id"]
    for _ in range(2):
        h.world.tick()
        unknown = h.call("contract-operator", "GET", path).body
        assert unknown["payment"] == {"state": "pending", "id": intent}
        assert unknown["waiting_on"] == "payment" and not unknown["entitlement"]["active_ids"]
    trace = f"/finance/payments/{intent}/trace"
    h.call("contract-operator", "GET", trace, expect=(403,))
    assert h.call("finance-operator", "GET", trace).body["payment_state"] == "pending"
    h.confirm_payment(intent, "1200.00")
    h.world.tick()
    after = h.call("member-a", "GET", path).body
    assert after["payment"] == {"state": "confirmed", "id": intent}
    assert h.call("finance-operator", "GET", trace).body["payment_state"] == "paid"
    assert {p.id for p in h.m14_state().payments.values() if p.application_id == app} == {first["payment"]["id"], intent}
    assert after["waiting_on"] is None and after["entitlement"]["state"] == "active"
    assert after["legendflow"]["receipt"]["entitlement_ids"] == after["entitlement"]["active_ids"]
    assert h.m14_state().contracts[tenant, contract].ended_services == {first_id: renewal.starts_at}
    ended = [event for event in h.m02_state().outbox.values()
             if event.event_type == "contract.service_ended" and event.payload["contract_id"] == contract]
    assert [e.aggregate_id for e in ended] == [first_id]
    assert len(h.submissions_for(app)) == 2
    assert not h.call("contract-operator", "GET", SUB_APPS + "?view=external").body["items"]


def test_uc04_d_e03_renewal_requires_the_invoiced_period_and_service_to_match(harness, monkeypatch):
    h = harness
    customer, app, contract, body = _monthly_renewal(h)
    h.call("member-a", "POST", f"/contracts/{contract}/amendments", body, etag='"2"')
    renewal = next(row for row in h.m02_state().contract_services.values()
                   if row.contract_id == contract and row.predecessor_service_id)
    _advance_clock(monkeypatch, h, renewal.starts_at)
    for mismatch in ({"service_period_end": (renewal.ends_at + timedelta(days=1)).date().isoformat()},
                     {"service_code": STD_SERVICE_CODE}):
        intent = h.prepare_payment(customer, app, contract, total="1200.00", service_ids=(renewal.id,),
                                   line_changes=mismatch)["payment_intent_id"]
        h.confirm_payment(intent, "1200.00")
        progress = h.call("contract-operator", "GET", f"{SUB_APPS}/{app}").body
        assert not progress["entitlement"]["active_ids"]
        assert progress["waiting_on"] == "payment" and progress["payment"] == {"state": "pending", "id": None}
        assert len(h.submissions_for(app)) == 1

# PR 592 review of f8351572. All commands below go through the mounted HTTP handlers.
def _monthly_review(h):
    active = h.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    customer = active["customer_id"]
    created, _, _ = h.start_model_subscription("member-a", active, ("model-a",))
    app = created["application_id"]
    signature = h.sign_application("member-a", customer, app, h.model_package_id, h.model_package_sha256)
    gates = h.complete_reviews("member-a", customer, app, signature, service_codes=[MODEL_SERVICE_CODE])
    return customer, app, signature, gates


def _monthly_renewal(h, *, mode="acknowledged"):
    customer, app, signature, gates = _monthly_review(h)
    contract = h.accept_app(app, h.model_package_id, signature, gates).body["contract_id"]
    h.service("M02", "legendflow_subscriptions").mode = mode
    h.pay_contract(customer, app, contract, total="1200.00")
    current = next(row for row in h.m02_state().contract_services.values() if row.contract_id == contract)
    return customer, app, contract, {
        "amendment_type": "renewal", "new_package_version_id": h.model_package_id,
        "service_selections": [current.features_snapshot], "effective_at": _iso(current.ends_at),
    }


def _business_state(h):
    # Rejections have a security audit. They must never commit any business mutation or replay receipt.
    state = h.m02_state()
    state.audit_events = [row for row in state.audit_events if row.result != "rejected"]
    return state, h.m14_state().payments, list(h.service("M02", "legendflow_subscriptions").submissions)


@pytest.mark.parametrize("mode", ["unknown", "acknowledged"])
def test_review_r1_renewal_requires_a_receipt_for_the_new_entitlements(harness, monkeypatch, mode):
    h = harness
    customer, app, contract, body = _monthly_renewal(h)
    path = f"{SUB_APPS}/{app}"
    before = h.call("contract-operator", "GET", path).body
    old = before["legendflow"]["receipt"]
    assert old["entitlement_ids"] == before["entitlement"]["active_ids"]
    h.call("member-a", "POST", f"/contracts/{contract}/amendments", body, etag='"2"', expect=(201,))
    next_period = next(row for row in h.m02_state().contract_services.values()
                       if row.contract_id == contract and row.predecessor_service_id)
    h.pay_contract(customer, app, contract, total="1200.00", service_ids=(next_period.id,))
    assert h.call("member-a", "GET", path).body["legendflow"]["receipt"] == old
    provider = h.service("M02", "legendflow_subscriptions")
    provider.mode = mode
    _advance_clock(monkeypatch, h, next_period.starts_at + timedelta(seconds=1))
    for _ in range(3):
        h.world.tick()
    current = h.call("contract-operator", "GET", path).body
    active = current["entitlement"]["active_ids"]
    assert active and active != old["entitlement_ids"]
    assert current["legendflow"]["state"] == mode
    if mode == "unknown":
        assert current["legendflow"]["receipt"] is None and current["waiting_on"] == "website"
        assert h.call("member-a", "GET", path).body["legendflow"] == {"state": "unknown", "receipt": None}
        assert app in {row["application_id"] for row in h.call("contract-operator", "GET", SUB_APPS + "?view=technical").body["items"]}
        provider.acknowledge(h.world.tenant_id, app, tuple(active), ("model-a",))
        h.world.tick()
        current = h.call("contract-operator", "GET", path).body
        assert current["legendflow"]["backfilled_at"]
    assert current["legendflow"]["receipt"]["entitlement_ids"] == active
    assert current["legendflow"]["receipt"]["receipt_ref"] != old["receipt_ref"]
    assert current["legendflow"]["event_ref"] != before["legendflow"]["event_ref"]
    assert current["waiting_on"] is None and len(h.submissions_for(app)) == 2
    history = h.service("M02", "subscriptions").activations
    assert history[h.world.tenant_id, app, tuple(old["entitlement_ids"])]["receipt"] == old
    h.authority.approvals.clear()
    hidden = h.call("member-a", "GET", path).body
    assert hidden["entitlement"]["active_ids"] == [] and hidden["portfolios"] == []
    assert hidden["legendflow"] == {
        "state": "pending", "receipt": {**current["legendflow"]["receipt"], "portfolio_refs": []},
    }
    assert history[h.world.tenant_id, app, tuple(active)]["receipt"]["portfolio_refs"] == ["model-a"]


def test_review_r2_member_cannot_choose_company_terms(harness):
    h = harness
    _, _, contract, body = _monthly_renewal(h)
    before = _business_state(h)
    for change in ({"quoted_price": {"amount": "1.00", "currency": "TWD"}},
                   {"quoted_price": {"amount": "1200.00", "currency": "USD"}},
                   {"offer_version": "unapproved"}, {"quantity": 2}, {"billing_interval": "year"},
                   {"tax_mapping_version": "unapproved"}):
        invalid = {**body, "service_selections": [{**body["service_selections"][0], **change}]}
        result = h.call("member-a", "POST", f"/contracts/{contract}/amendments", invalid, etag='"2"', expect=(409,))
        assert result.body["code"] == "subscription_terms_unavailable"
        assert _business_state(h) == before

    for alternate in ("upgrade", "scope_change"):
        h.call("member-a", "POST", f"/contracts/{contract}/amendments", {**invalid, "amendment_type": alternate},
               etag='"2"', expect=(409,))
    h.call("member-a", "POST", f"/contracts/{contract}/amendments", {**body, "new_package_version_id": h.std_package_id},
           etag='"2"', expect=(409,))
    # The accepted snapshot alone cannot authorize a stale model offer.
    h.service("M03", "matching_inputs").set_catalog(None, None)
    h.call("member-a", "POST", f"/contracts/{contract}/amendments", body, etag='"2"', expect=(409,))
    assert _business_state(h) == before


@pytest.mark.parametrize("foreign", [True, False])
@pytest.mark.parametrize("later", [True, False])
def test_review_r3_other_customer_or_privacy_is_not_consent(harness, foreign, later):
    h = harness
    if later:
        customer, app, signature, gates = _monthly_review(h)
    else:
        customer, app, contract, body = _monthly_renewal(h)
    owner = h.create_customer("member-b", "合成會員乙", "+886900000402") if foreign else customer
    consent = h.consent(owner, "privacy", "synthetic privacy consent")
    h.world.relay()
    before = _business_state(h)
    if later:
        result = h.accept_app(app, h.model_package_id, signature, gates, intended_effective_at=h.now + timedelta(days=10),
                              service_capacity="later_start", start_consent_evidence_id=consent, expect=(422,))
    else:
        result = h.call("contract-operator", "POST", f"/contracts/{contract}/amendments",
                        {**body, "customer_consent_evidence_id": consent}, etag='"2"', expect=(422,))
    assert result.body["code"] == "customer_consent_mismatch"
    assert _business_state(h) == before


def test_review_r1_old_unknown_cannot_resend_or_acknowledge_the_next_period(harness, monkeypatch):
    h = harness
    customer, app, contract, body = _monthly_renewal(h, mode="unknown")
    path = f"{SUB_APPS}/{app}"
    before = h.call("contract-operator", "GET", path).body
    old = tuple(before["entitlement"]["active_ids"])
    tenant = h.world.tenant_id
    provider = h.service("M02", "legendflow_subscriptions")
    provider.not_executed[tenant, app, old] = "not-executed-old"
    h.call("contract-operator", "POST", f"/contracts/{contract}/amendments", body, etag='"2"')
    period = next(row for row in h.m02_state().contract_services.values() if row.contract_id == contract and row.predecessor_service_id)
    h.pay_contract(customer, app, contract, total="1200.00", service_ids=(period.id,))
    _advance_clock(monkeypatch, h, period.starts_at + timedelta(seconds=1))
    h.world.tick()
    current = h.call("contract-operator", "GET", path).body
    active = tuple(current["entitlement"]["active_ids"])
    assert active and active != old and current["legendflow"]["state"] == "unknown"
    assert current["legendflow"]["event_ref"] != before["legendflow"]["event_ref"]
    assert len(h.submissions_for(app)) == 2
    counts = len(h.m02_state().contracts), len(h.m02_state().entitlements), len(h.m14_state().payments)
    retry = path + "/activation-sync/retry"
    reason = {"reason_code": "provider_confirmed_not_executed"}
    key = f"new-period-{uuid4()}"
    assert h.call("contract-operator", "POST", retry, reason, key=key, expect=(409,)).body["code"] == "activation_result_unknown"
    provider.acknowledge(tenant, app, old, ("model-a",))
    # Even a provider returning a genuine old receipt for the new lookup cannot clear the blocker.
    provider.receipts[tenant, app, active] = provider.receipts[tenant, app, old]
    h.world.tick()
    assert h.call("member-a", "GET", path).body["legendflow"] == {"state": "unknown", "receipt": None}
    assert h.call("contract-operator", "POST", retry, reason, key=key, expect=(409,)).body["code"] == "activation_result_unknown"
    del provider.receipts[tenant, app, active]
    provider.not_executed[tenant, app, active] = "not-executed-new"
    provider.mode = "acknowledged"
    recovered = h.call("contract-operator", "POST", retry, reason, key=key)
    assert recovered.body["legendflow"]["receipt"]["entitlement_ids"] == list(active)
    assert recovered.body["legendflow"]["retried_at"]
    assert h.call("contract-operator", "POST", retry, reason, key=key).headers["Idempotency-Replayed"] == "true"
    assert len(h.submissions_for(app)) == 2
    assert counts == (len(h.m02_state().contracts), len(h.m02_state().entitlements), len(h.m14_state().payments))


@pytest.mark.parametrize("field", ["requested_at", "effective_at"])
def test_uc04_d_termination_notice_cannot_truncate_a_different_instant(harness, field):
    h = harness
    member = h.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    contract = member["contract_id"]
    path = f"/contracts/{contract}/termination"
    request = termination_request(
        h, member["customer_id"], contract, requested_at=wire_time(h.now), effective_at=wire_time(h.now),
        reason_code="customer_request", refund_evaluation_required=True,
    )
    h.world.relay()
    before = _business_state(h)
    key = f"precision-{uuid4()}"
    # The notice has six fractional digits. A different instant must not be
    # rounded back to the authorized one by datetime.fromisoformat.
    changed = {**request, field: request[field].replace("Z", "1Z")}
    response = h.call("contract-operator", "POST", path, changed, key=key, etag='"2"', expect=ANY_STATUS)
    assert response.status == 422
    assert response.body["field_errors"][0]["field"] == field
    assert _business_state(h) == before
    corrected = h.call("contract-operator", "POST", path, request, key=key, etag='"2"')
    assert corrected.body["state"] == "terminated"
    assert corrected.body["terminated_at"] == request["effective_at"]


@pytest.mark.parametrize("invalid", ["privacy", "owner", "unowned", "contract", "requested_at", "effective_at",
                                     "reason_code", "refund_evaluation_required"])
def test_uc04_d_termination_notice_rejects_unrelated_evidence_without_side_effects(harness, invalid):
    h = harness
    member = h.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    contract, owner = member["contract_id"], member["customer_id"]
    path = f"/contracts/{contract}"
    progress = f"{SUB_APPS}/{member['application_id']}"
    request = dict(requested_at=wire_time(h.now), effective_at=wire_time(h.now),
                   reason_code="customer_request", refund_evaluation_required=True)
    notice = {"purpose": "contract_termination", "contract_id": contract, **request}
    if invalid == "privacy":
        evidence = _consent_asset(h, owner, "privacy")
    else:
        if invalid == "owner":
            owner = h.create_customer("member-b", "合成會員乙", "+886900000402")
        elif invalid == "unowned":
            owner = None
        elif invalid == "contract":
            notice["contract_id"] = str(uuid4())
        elif invalid in ("requested_at", "effective_at"):
            notice[invalid] = wire_time(h.now + timedelta(days=1))
        elif invalid == "reason_code":
            notice[invalid] = "other_reason"
        else:
            notice[invalid] = False
        evidence = h.asset("synthetic termination", customer_id=owner,
                           content=json.dumps(notice, sort_keys=True, separators=(",", ":"))).asset_id
    h.world.relay()
    current = h.call("contract-operator", "GET", path)
    assert h.call("contract-operator", "GET", progress).body["refund"] is None
    before = _business_state(h)
    response = h.call("contract-operator", "POST", path + "/termination",
                      {**request, "customer_request_evidence_id": evidence}, etag=current.etag, expect=ANY_STATUS)
    assert (response.status, response.body.get("code")) == (422, "termination_notice_mismatch")
    assert _business_state(h) == before
    assert h.call("contract-operator", "GET", path).body == current.body
    assert h.call("contract-operator", "GET", progress).body["refund"] is None


def test_acceptance_transfer_replay_and_isolation(case):
    version = case.sheet("contract-operator").etag
    body = {"transfer_id": str(uuid4())}
    key = str(uuid4())

    def transfer(status, persona="contract-operator", etag=version, payload=body, token=key):
        return case.h.call(persona, "POST", case.path + "/transfers", payload,
                           etag=etag, key=token, expect=(status,)).body

    for role in ("finance-operator", "cms-operator", "company-acceptor"):
        transfer(403, role)
    transfer(412, etag='"999"')
    transfer(428, etag=None)
    transfer(422, payload={**body, "assignee_id": str(uuid4())})
    before = case.h.m02_state()
    result = transfer(200)
    assert result == transfer(200) == case.sheet().body["transfer"]
    assert result["assignee_id"] == str(PERSONAS_BY_KEY["company-acceptor"].id)
    assert result["transfer_id"] == body["transfer_id"]
    transfer(409, payload={"transfer_id": str(uuid4())})
    transfer(409, token=str(uuid4()))
    after = case.h.m02_state()
    assert after.acceptance_decisions == before.acceptance_decisions
    assert after.contracts == before.contracts
    event, = [e for k, e in after.outbox.items() if k not in before.outbox]
    assert event.payload == result
    assert (event.aggregate_type, event.aggregate_id, event.sequence_no) == ("acceptance_transfer", body["transfer_id"], 1)
    assert len(after.idempotency) == len(before.idempotency) + 1
    assert sum(a.action == "m02.transfer_company_acceptance" and a.result == "succeeded"
               for a in after.audit_events) == 1
    case.send(decision="reject")
    transfer(409, token=str(uuid4()), etag=case.sheet().etag)
    for reference, expected in ((body["transfer_id"], result), (str(uuid4()), None)):
        lookup = case.h.call("contract-operator", "GET", case.path + "?transfer_id=" + reference)
        assert lookup.body["transfer"] == expected


def test_acceptance_transfer_rechecks_directory_and_rolls_back(case, monkeypatch):
    from modules.contracts_entitlements.domain import ActorContext, NotFoundError

    service = case.h.service("M02", "service")
    tenant = str(SYNTHETIC_TENANT_ID)
    operator = ActorContext(tenant, str(PERSONAS_BY_KEY["contract-operator"].id), frozenset({"contract_operator"}))
    target = ActorContext(tenant, str(uuid4()), frozenset({"company_acceptor"}))
    package = case.h.m02_state().packages[tenant, case.h.model_package_id]
    sheet = case.sheet("contract-operator")
    body = {"transfer_id": str(uuid4())}
    key = str(uuid4())

    def send(actor=operator):
        return service.transfer_company_acceptance(actor, case.id, body, expected_version=sheet.body["version"],
                                                   idempotency_key=key)

    with pytest.raises(NotFoundError):
        send(replace(operator, tenant_id=str(uuid4())))
    for candidate in (replace(target, tenant_id=str(uuid4())), replace(target, actor_id=package.proposed_by),
                      replace(target, actor_id=package.approved_by), replace(target, roles=operator.roles),
                      replace(target, roles=target.roles | {"finance_checker"})):
        monkeypatch.setattr(service, "acceptance_directory", lambda tenant: [candidate])
        result = case.h.call("contract-operator", "POST", case.path + "/transfers", body, etag=sheet.etag,
                             key=key, expect=(403,))
        assert result.body["code"] == "no_eligible_acceptor"

    monkeypatch.setattr(service, "acceptance_directory", lambda tenant: [target])
    before = case.h.m02_state()
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise RuntimeError("audit unavailable")
        patch.setattr(service, "_audit", fail)
        with pytest.raises(RuntimeError, match="audit unavailable"):
            send()
    after = case.h.m02_state()
    assert after.acceptance_transfers == before.acceptance_transfers
    assert after.outbox == before.outbox
    assert after.idempotency == before.idempotency
    assert send().data["assignee_id"] == target.actor_id
