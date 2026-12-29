"""UC-14-D step 6 -> UC-20-B/C service-case major-deficiency referral tests.

Uses the real M13 ``ServiceCaseService`` and the real M14 ``AuditService`` (with
``ServiceReferralService`` on the same command bus/store), replacing only the
clock and external providers. M13-dependent tests run in the isolated patched host. Synthetic identities and fake providers only.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.types import Command, PlatformError, Principal, utc_now
from modules.audit import service_referral as service_referral_module
from modules.audit.finding_extension import (
    DECIDE_EXTENSION as DECIDE,
    REQUEST_EXTENSION as REQUEST,
)
from modules.audit.population import digest
from modules.audit.service import (
    FINDING,
    PLAN,
    REMEDIATE,
    REVIEW,
    WORKPAPER,
    AuditService,
)
from modules.audit.service_referral import (
    ACCEPT,
    LINKED_FINDING,
    PENDING_TRIAGE,
    POLICY_METADATA,
    POLICY_STATUS,
    RECEIVE,
    REJECT,
    REJECTED,
    M13ServiceCaseQueryAdapter,
    ServiceReferralService,
    ServiceReferralSourceEvent,
    referral_id_for,
)
from modules.service_cases.automation import LocalDraftingAssistant
from modules.service_cases.domain import (
    ActorContext,
    DependencyUnavailableError,
    ForbiddenError,
    NotFoundError,
    wire_time as m13_wire_time,
)
from modules.service_cases.fulfillment import COMPLAINT, QualifiedHandler
from modules.service_cases.ports import (
    FakeChannelBindings,
    FakeContactEvidence,
    FakeIntegrationKeys,
    FakeKnowledgeBase,
    FakeObjectAssetStore,
    FakeRefundOutcomes,
    FakeSuppressionRequests,
    FakeTechnicalResults,
    FakeWorkTimes,
)
from modules.service_cases.repository import InMemoryRepository
from modules.service_cases.service import ServiceCaseService
from modules.service_cases.synthetic_fulfillment import FakeServiceQualifications
from qa.test_ux_v4_audit import operating_proof
from tests.modules.audit.test_ux5_population_lock import (
    LEAD,
    PLAN_ID,
    REVIEWER,
    Plan as SampledPlan,
    selected,
)
from workers.tasks.service_cases.tasks import LocalMessagingProvider, ResponseDispatchSender

OWNER = PERSONAS_BY_KEY["audit-service-owner"].principal()
OTHER_AUDITOR = Principal(
    UUID("71d4e3f2-0b55-4b7b-9a0b-7f05e1e0f123"),
    SYNTHETIC_TENANT_ID,
    "unassigned-auditor@synthetic.invalid",
    frozenset({"internal_auditor"}),
)
CROSS_TENANT_AUDITOR = Principal(
    LEAD.actor_id,
    UUID("00000000-0000-0000-0000-0000000000aa"),
    "other-tenant-auditor@synthetic.invalid",
    frozenset({"internal_auditor"}),
)
AGENT = PERSONAS_BY_KEY["service-agent"].principal()
SUPERVISOR = PERSONAS_BY_KEY["service-supervisor"].principal()
SALES = PERSONAS_BY_KEY["sales"].principal()
MEMBER = PERSONAS_BY_KEY["member-a"].principal()

# Real dual-role synthetic principals (no runtime role elevation in production code).
DUAL_ROLE_LEAD = replace(LEAD, roles=frozenset({"internal_auditor", "service_supervisor"}))
DUAL_ROLE_REVIEWER = replace(REVIEWER, roles=frozenset({"internal_auditor", "service_supervisor"}))
DUAL_ROLE_SPECIALIST = replace(SUPERVISOR, roles=frozenset({"internal_auditor", "service_supervisor"}))
CROSS_TENANT_DUAL_AUDITOR = replace(
    CROSS_TENANT_AUDITOR,
    roles=frozenset({"internal_auditor", "service_supervisor"}),
)

PROVIDER_KEY_ID = "fake-msg-key"
PROVIDER_SECRET = b"synthetic-webhook-secret-0123456789"


def _day(offset: int) -> str:
    return (utc_now().date() + timedelta(days=offset)).isoformat()


def _ctx(principal: Principal, *, principal_type: str = "staff", customer_id: str | None = None) -> ActorContext:
    return ActorContext(
        tenant_id=str(principal.tenant_id),
        actor_id=str(principal.actor_id),
        roles=principal.roles,
        principal_type=principal_type,
        customer_id=customer_id,
    )


def _webhook_signature(secret: bytes, ts: str, nonce: str, raw_body: bytes) -> str:
    body_hash = hashlib.sha256(raw_body).hexdigest()
    message = f"{ts}\n{nonce}\nPOST\n/webhooks/service-response-receipts\n{body_hash}".encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


class RealM13Fixture:
    """Real M13 ``ServiceCaseService`` with fake clock and external ports only."""

    def __init__(self) -> None:
        self.tenant = str(SYNTHETIC_TENANT_ID)
        self.now = datetime(2026, 12, 27, 8, 0, 0, tzinfo=timezone.utc)
        self.repo = InMemoryRepository()
        self.assets = FakeObjectAssetStore()
        self.kb = FakeKnowledgeBase()
        self.kb_source = self.assets.store(self.tenant, "synthetic approved kb")
        self.kb.approve(self.tenant, "kb-v1", self.kb_source)
        self.bindings = FakeChannelBindings()
        self.channel_binding_id = str(uuid4())
        self.bindings.add(self.tenant, self.channel_binding_id, str(MEMBER.actor_id), "email")
        self.keys = FakeIntegrationKeys()
        self.keys.add(self.tenant, PROVIDER_KEY_ID, PROVIDER_SECRET)
        self.quals = FakeServiceQualifications()
        self.quals.register(
            self.tenant,
            QualifiedHandler(
                str(SUPERVISOR.actor_id),
                "客服主管",
                COMPLAINT,
                "synthetic-cred-supervisor-v1",
                self.now + timedelta(days=30),
            ),
        )
        self.service = ServiceCaseService(
            self.repo,
            self.assets,
            self.kb,
            self.bindings,
            FakeSuppressionRequests(),
            LocalDraftingAssistant(),
            self.keys,
            environment="test",
            clock=lambda: self.now,
            refund_outcomes=FakeRefundOutcomes(),
            technical_results=FakeTechnicalResults(),
            contact_evidence=FakeContactEvidence(),
            qualifications=self.quals,
            work_times=FakeWorkTimes(),
        )
        self.agent_ctx = _ctx(AGENT)
        self.supervisor_ctx = _ctx(SUPERVISOR)
        self.adapter_ctx = ActorContext(
            tenant_id=self.tenant,
            actor_id=str(uuid4()),
            roles=frozenset({"service_messaging_adapter"}),
            principal_type="service",
        )

    def asset(self, label: str) -> str:
        return self.assets.store(self.tenant, label)

    def create_case(self, category: str = "complaint", *, priority: str = "urgent") -> dict:
        resp = self.service.create_service_case(
            self.agent_ctx,
            {
                "customer_id": str(MEMBER.actor_id),
                "intake_channel": "email",
                "category": category,
                "subject": f"合成{category}案件",
                "description": "客戶對處置提出合成申訴內容",
                "original_content_asset_id": self.asset("original complaint"),
                "priority": priority,
            },
            idempotency_key=f"m13-create-{uuid4()}",
        )
        assert resp.status == 201, resp.data
        return resp.data

    def escalate_complaint(
        self,
        case_id: str,
        version: int,
        reason_code: str = "major_deficiency_check",
        *,
        target_queue: str = "service_supervisor",
        target_actor_id: str | None = None,
    ) -> tuple[dict, str]:
        self.now += timedelta(minutes=5)
        asset_id = self.asset("escalation evidence")
        resp = self.service.escalate_service_case(
            self.agent_ctx,
            case_id,
            {
                "target_queue": target_queue,
                "reason_code": reason_code,
                "due_at": m13_wire_time(self.now + timedelta(days=1)),
                "minimum_necessary_context_asset_id": asset_id,
                "target_actor_id": target_actor_id or str(SUPERVISOR.actor_id),
            },
            expected_version=version,
            idempotency_key=f"m13-esc-{uuid4()}",
        )
        assert resp.status == 200, resp.data
        return resp.data, asset_id

    def escalate_restricted(self, case_id: str, version: int, sensitive_reason: str) -> tuple[dict, str]:
        self.now += timedelta(minutes=5)
        asset_id = self.asset("restricted sensitive context")
        resp = self.service.escalate_service_case(
            self.agent_ctx,
            case_id,
            {
                "target_queue": "compliance",
                "reason_code": sensitive_reason,
                "due_at": m13_wire_time(self.now + timedelta(days=1)),
                "minimum_necessary_context_asset_id": asset_id,
            },
            expected_version=version,
            idempotency_key=f"m13-restr-{uuid4()}",
        )
        assert resp.status == 200, resp.data
        return resp.data, asset_id

    def resolve_and_reopen(
        self,
        case_id: str,
        *,
        reopen_reason: str = "same_problem_recurred",
        reopen_note: str = "客戶不認同處置結果",
    ) -> tuple[dict, list[str]]:
        """Resolve through formal M13 draft->approve->send->worker->receipt->resolve, then reopen."""
        self.now += timedelta(minutes=5)
        ver = self.service.get_service_case(self.supervisor_ctx, case_id).data["version"]
        draft = self.service.draft_service_response(
            self.supervisor_ctx,
            case_id,
            {
                "knowledge_version": "kb-v1",
                "approved_source_refs": [self.kb_source],
                "intent": "status",
                "requested_tone": "professional",
                "model_policy_version": "policy-v1",
                "text": "已完成申訴案件初步處置，特此通知客戶。",
            },
            expected_version=ver,
            idempotency_key=f"m13-draft-{uuid4()}",
        ).data
        sha = hashlib.sha256(draft["text"].encode("utf-8")).hexdigest()
        approval = self.service.approve_service_response_draft(
            self.agent_ctx,
            draft["id"],
            {
                "draft_content_sha256": sha,
                "decision": "approve",
                "approval_mode": "human_reviewed",
                "template_version": "manual",
                "policy_version": "policy-v1",
                "reason_code": "complaint_reply_approved",
                "publication_reference_ids": [],
                "valid_until": m13_wire_time(self.now + timedelta(days=2)),
            },
            expected_version=draft["version"],
            idempotency_key=f"m13-approve-{uuid4()}",
        ).data
        ver = self.service.get_service_case(self.supervisor_ctx, case_id).data["version"]
        sent = self.service.send_service_response(
            self.supervisor_ctx,
            case_id,
            {
                "draft_id": draft["id"],
                "draft_content_sha256": sha,
                "channel_binding_id": self.channel_binding_id,
                "channel": "email",
                "approval_mode": "human_reviewed",
                "approval_id": approval["id"],
                "template_version": "manual",
                "publication_reference_ids": [],
                "valid_until": m13_wire_time(self.now + timedelta(days=2)),
            },
            expected_version=ver,
            idempotency_key=f"m13-send-{uuid4()}",
        ).data
        sender = ResponseDispatchSender(self.repo, LocalMessagingProvider(), max_attempts=1)
        assert sender.run_once("m13-worker").processed == 1
        attempt = next(
            a for (tenant, _), a in self.repo.snapshot().response_attempts.items()
            if tenant == self.tenant and a.response_id == sent["id"]
        )
        receipt_asset = self.asset("delivery receipt")
        receipt_body = {
            "event_id": str(uuid4()),
            "response_id": sent["id"],
            "provider_message_ref": attempt.provider_request_id,
            "provider_status": "delivered",
            "provider_occurred_at": m13_wire_time(self.now),
            "provider_receipt_asset_id": receipt_asset,
        }
        raw = json.dumps(receipt_body, separators=(",", ":")).encode("utf-8")
        ts = str(int(self.now.timestamp()))
        nonce = f"nonce-{uuid4().hex}"
        sig = _webhook_signature(PROVIDER_SECRET, ts, nonce, raw)
        receipt = self.service.receive_service_response_receipt(
            self.adapter_ctx,
            receipt_body,
            provider=PROVIDER_KEY_ID,
            idempotency_key=f"m13-rcpt-{uuid4()}",
            webhook_timestamp=ts,
            webhook_nonce=nonce,
            signature=sig,
            raw_body=raw,
        )
        assert receipt.status == 202, receipt.data
        ver = self.service.get_service_case(self.supervisor_ctx, case_id).data["version"]
        resolved = self.service.resolve_service_case(
            self.supervisor_ctx,
            case_id,
            {
                "resolution_code": "resolved_for_customer",
                "resolution_summary": "已回覆客戶處置結果",
                "customer_notice_evidence_id": receipt_asset,
            },
            expected_version=ver,
            idempotency_key=f"m13-res-{uuid4()}",
        )
        assert resolved.status == 200, resolved.data
        self.now += timedelta(minutes=10)
        reopen_asset = self.asset("reopen supporting evidence")
        reopened = self.service.reopen_service_case(
            self.agent_ctx,
            case_id,
            {
                "reason_code": reopen_reason,
                "note": reopen_note,
                "evidence_asset_ids": [reopen_asset],
            },
            expected_version=resolved.data["version"],
            idempotency_key=f"m13-reopen-{uuid4()}",
        )
        assert reopened.status == 200, reopened.data
        return reopened.data, [reopen_asset]

    def m13_snapshot(self):
        return self.repo.snapshot()


class ReferralPlan(SampledPlan):
    """Real M14 ``AuditService`` sealed plan with one UC-20-C finding + ``ServiceReferralService``."""

    def __init__(self, source) -> None:
        super().__init__()
        for version, source_id in enumerate(selected(), 2):
            self.sample(source_id, version)
        self.seal()
        self.run(WORKPAPER, {
            "title": "合成申訴查核底稿",
            "procedure": "核對服務案重大缺失改善控制",
            "conclusion": "待改善驗證",
            "sample_ids": [row["id"] for row in self.state()["samples"]],
        })
        self.run(FINDING, {
            "title": "申訴重大缺失改善",
            "description": "來自服務案件檢視之內控缺失",
            "severity": "high",
            "due_on": _day(10),
            "workpaper_id": self.state()["workpapers"][0]["id"],
            "responsible_unit": "customer_service",
            "owner_id": str(OWNER.actor_id),
        })
        self.finding_id = self.state()["findings"][0]["id"]
        self.referrals = ServiceReferralService(self.service, source)

    def run(self, name: str, payload: dict, actor: Principal = LEAD, version: int | None = None, key: str | None = None):
        return self.execute(name, version or self.state()["version"], payload, actor, key)

    def finding(self) -> dict:
        return self.state()["findings"][0]

    def request_extension(self, offset: int = 20):
        return self.run(REQUEST, {
            "finding_id": self.finding_id,
            "reason": "需延長收集獨立樣本期間",
            "interim_controls": "每日主管人工覆核",
            "residual_risk": "人工覆核仍有漏件風險",
            "requested_due_on": _day(offset),
        }, actor=OWNER)

    def decide_extension(self, decision: str = "approve"):
        ext_id = self.finding()["extensions"][-1]["id"]
        return self.run(DECIDE, {
            "finding_id": self.finding_id,
            "extension_id": ext_id,
            "decision": decision,
            "note": "已覆核暫時控制",
        }, actor=REVIEWER)

    def remediate(self, summary: str = "改善措施已實施"):
        from longhao_platform.synthetic_world import world_for

        asset = world_for(self.runtime).register_asset("remediation operating proof")
        return self.run(REMEDIATE, {
            "finding_id": self.finding_id,
            "summary": summary,
            "evidence_text": "已檢附新控制運作佐證",
            **operating_proof(),
            "evidence_asset_ids": [asset.asset_id],
        }, actor=OWNER)

    def review(self, decision: str):
        fields = (
            {"unmet_conditions": ["缺少新運作期間之抽樣佐證"]}
            if decision == "return"
            else {"recheck_sample_ids": [self.source.fresh_event()]}
        )
        return self.run(REVIEW, {
            **fields,
            "finding_id": self.finding_id,
            "decision": decision,
            "note": "獨立複查紀錄",
            "submission_sha256": self.finding()["submissions"][-1]["sha256"],
        }, actor=REVIEWER)

    def store_snapshot(self):
        return (
            {k: v.state for k, v in self.runtime.store._aggregates.items()},
            list(self.runtime.store.outbox()),
            list(self.runtime.store.audits()),
            dict(self.runtime.store._receipts),
        )


class ControlledSourcePort:
    """In-memory test double for the external/proposed M13 read-only source port."""

    def __init__(self, events: list[ServiceReferralSourceEvent] | None = None) -> None:
        self.events = list(events or [])
        self.error: BaseException | None = None
        self.calls: list[tuple[UUID, UUID | None]] = []

    def list_case_events(self, actor: Principal, case_id: UUID, *, correlation_id: UUID):
        self.calls.append((case_id, None))
        if self.error is not None:
            raise self.error
        return tuple(e for e in self.events if e.case_id == str(case_id))

    def get_source_event(self, actor: Principal, case_id: UUID, source_event_id: UUID, *, correlation_id: UUID):
        self.calls.append((case_id, source_event_id))
        if self.error is not None:
            raise self.error
        for e in self.events:
            if e.case_id == str(case_id) and e.source_event_id == str(source_event_id):
                return e
        return None


def _source_event(
    case_id: str,
    *,
    case_version: int | None = 2,
    observed_case_version: int | None = None,
    source_event_id: str | None = None,
    action: str = "escalated",
    reason_code: str | None = "major_deficiency_review",
    occurred_at: str = "2026-12-27T08:05:00Z",
    evidence_asset_ids: tuple[str, ...] = (),
    restricted: bool = False,
    target_queue: str | None = None,
    source_event_id_origin: str = "m13_event_id",
) -> ServiceReferralSourceEvent:
    return ServiceReferralSourceEvent(
        case_id=case_id,
        case_version=case_version,
        source_event_id=source_event_id or str(uuid4()),
        action=action,
        reason_code=reason_code,
        occurred_at=occurred_at,
        evidence_asset_ids=evidence_asset_ids,
        restricted=restricted,
        target_queue=target_queue,
        source_event_id_origin=source_event_id_origin,
        observed_case_version=observed_case_version,
    )


# ---- 1. Gap reproduction ---------------------------------------------------


with_m13 = pytest.mark.skipif(
    not hasattr(ServiceCaseService, "get_audit_referral_events"),
    reason="exercised in the isolated integration patch run",
)


@with_m13
def test_m13_event_ids_are_from_sla_not_outbox_and_auditor_cannot_open_case():
    m13 = RealM13Fixture()
    case = m13.create_case("complaint")
    esc, esc_asset = m13.escalate_complaint(case["id"], case["version"])
    reopened, reopen_assets = m13.resolve_and_reopen(case["id"])
    assert not hasattr(service_referral_module, "m13_staff_read_context")
    with pytest.raises(ForbiddenError):
        m13.service.get_service_case(_ctx(LEAD), case["id"])
    with pytest.raises(ForbiddenError):
        m13.service.get_audit_referral_events(_ctx(LEAD), case["id"], correlation_id=str(uuid4()))
    rows = M13ServiceCaseQueryAdapter(m13.service).list_case_events(LEAD, UUID(case["id"]), correlation_id=uuid4())
    events = m13.m13_snapshot().outbox.values()
    for row, version, assets in zip(rows, (esc["version"], reopened["version"]), ([esc_asset], reopen_assets), strict=True):
        event = next(e for e in events if e.payload.get("sla_event_id") == row.source_event_id)
        assert event.event_id != row.source_event_id
        assert row.case_version == version == event.payload["case_version"]
        assert list(row.evidence_asset_ids) == assets
        assert event.event_type == "support.case_" + row.action
        assert not {"reason_code", "evidence_asset_ids"} & event.payload.keys()


# ---- 2. Normal intake from real M13 escalation & reopen --------------------


@with_m13
def test_receive_referral_from_real_m13_escalation_and_reopen():
    m13 = RealM13Fixture()
    case = m13.create_case("complaint")
    _, esc_asset = m13.escalate_complaint(case["id"], case["version"], reason_code="complaint_major_review")
    reopened, reopen_assets = m13.resolve_and_reopen(case["id"], reopen_reason="customer_disputes_resolution")

    adapter = M13ServiceCaseQueryAdapter(m13.service)
    plan = ReferralPlan(adapter)
    inspection = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case["id"])
    assert inspection["source_status"] == "available"
    assert inspection["no_finding_confirmed"] is False
    assert inspection["policy_status"] == POLICY_STATUS
    by_action = {row["action"]: row for row in inspection["candidates"]}
    assert set(by_action) == {"escalated", "reopened"}

    outbox_before = list(plan.runtime.store.outbox())
    audits_before = list(plan.runtime.store.audits())

    esc_cand = by_action["escalated"]
    assert esc_cand["source_event_id_origin"] == "m13_event_id"
    assert esc_cand["case_version"] == 2
    assert esc_cand["observed_case_version"] == reopened["version"]
    reopen_cand = by_action["reopened"]

    esc_res = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=case["id"],
        source_event_id=esc_cand["source_event_id"],
        idempotency_key="ref-recv-esc-0001",
    )
    reopen_res = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=case["id"],
        source_event_id=reopen_cand["source_event_id"],
        idempotency_key="ref-recv-reopen-0001",
    )
    assert esc_res.replayed is False and reopen_res.replayed is False
    assert len(esc_res.event_ids) == len(reopen_res.event_ids) == 1

    esc_ref = esc_res.response["referral"]
    assert esc_ref["state"] == PENDING_TRIAGE
    assert esc_ref["source"]["case_id"] == case["id"]
    assert esc_ref["source"]["case_version"] == 2
    assert esc_ref["source"]["observed_case_version"] == reopened["version"]
    assert esc_ref["source"]["source_event_id"] == esc_cand["source_event_id"]
    assert esc_ref["source"]["source_event_id_origin"] == "m13_event_id"
    assert esc_ref["source"]["action"] == "escalated"
    assert esc_ref["source"]["reason_code"] == "complaint_major_review"
    assert esc_ref["source"]["occurred_at"].endswith("Z")
    # Never misattribute case-level handoff_context_asset_id onto SlaEvent rows.
    assert esc_ref["source"]["evidence_asset_ids"] == [esc_asset]
    assert esc_ref["policy_status"] == "TBD"
    assert esc_ref["policy"] == POLICY_METADATA

    reopen_ref = reopen_res.response["referral"]
    assert reopen_ref["state"] == PENDING_TRIAGE
    assert reopen_ref["source"]["action"] == "reopened"
    assert reopen_ref["source"]["reason_code"] == "customer_disputes_resolution"
    assert reopen_ref["source"]["evidence_asset_ids"] == reopen_assets
    assert reopen_ref["source"]["source_event_id_origin"] == "m13_event_id"

    # When the source port supplies the proposed full 7-field projection (including event-level
    # case_version and evidence_asset_ids), those values are preserved verbatim.
    full_ev = _source_event(
        case["id"],
        case_version=2,
        observed_case_version=reopened["version"],
        source_event_id=str(uuid4()),
        action="escalated",
        reason_code="complaint_major_review",
        evidence_asset_ids=(esc_asset,),
        source_event_id_origin="m13_event_id",
    )
    full_plan = ReferralPlan(ControlledSourcePort([full_ev]))
    full_ref = full_plan.referrals.receive_referral(
        LEAD,
        case_id=case["id"],
        source_event_id=full_ev.source_event_id,
        idempotency_key="ref-recv-full-0001",
    ).response["referral"]
    assert full_ref["source"]["case_version"] == 2
    assert full_ref["source"]["observed_case_version"] == reopened["version"]
    assert full_ref["source"]["source_event_id_origin"] == "m13_event_id"
    assert full_ref["source"]["evidence_asset_ids"] == [esc_asset]

    added = list(plan.runtime.store.outbox())[len(outbox_before):]
    assert len(added) == 2
    assert all(e.event_type == "audit.service_referral_changed" and e.payload["action"] == "receive" for e in added)
    added_audits = list(plan.runtime.store.audits())[len(audits_before):]
    assert [a.action for a in added_audits] == [f"m14.{RECEIVE}", f"m14.{RECEIVE}"]
    assert [a.redacted_changes for a in added_audits] == [
        {"service_referral_received": "changed"},
        {"service_referral_received": "changed"},
    ]
    assert "complaint_major_review" not in str(added_audits)
    assert "customer_disputes_resolution" not in str(added_audits)


# ---- 3. Source snapshot stability across case version & handoffs (F2) -----


@with_m13
def test_source_snapshot_stable_across_case_progression_repeated_escalations_and_readers():
    m13 = RealM13Fixture()
    case = m13.create_case("complaint")
    esc1, asset1 = m13.escalate_complaint(case["id"], case["version"], reason_code="first_escalation")
    adapter = M13ServiceCaseQueryAdapter(m13.service)
    plan = ReferralPlan(adapter)

    # First intake at case version 2 (using DUAL_ROLE_SPECIALIST who sees handoff_context_asset_id on M13).
    sup_view = m13.service.get_service_case(m13.supervisor_ctx, case["id"]).data
    assert sup_view["handoff_context_asset_id"] == asset1
    spec_cand = plan.referrals.inspect_case_referrals(DUAL_ROLE_SPECIALIST, case["id"])["candidates"][0]
    lead_cand = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case["id"])["candidates"][0]
    assert spec_cand["source_event_id"] == lead_cand["source_event_id"]
    assert spec_cand["evidence_asset_ids"] == [asset1]
    assert lead_cand["evidence_asset_ids"] == [asset1]
    assert spec_cand["case_version"] == 2
    assert spec_cand["observed_case_version"] == esc1["version"]
    assert spec_cand["source_event_id_origin"] == "m13_event_id"

    first = plan.referrals.receive_referral(
        DUAL_ROLE_SPECIALIST,
        case_id=case["id"],
        source_event_id=spec_cand["source_event_id"],
        idempotency_key="snap-recv-k1-0001",
    )
    assert first.replayed is False
    assert first.response["referral"]["source"]["observed_case_version"] == esc1["version"]

    # Repeated escalation overwrites case.escalation_evidence_asset_id on M13 (service.py:1164).
    second_handler = replace(
        OTHER_AUDITOR,
        roles=frozenset({"internal_auditor", "service_supervisor"}),
    )
    m13.quals.register(
        m13.tenant,
        QualifiedHandler(
            str(second_handler.actor_id),
            "第二獨立申訴處理主管",
            COMPLAINT,
            "synthetic-cred-supervisor-v2",
            m13.now + timedelta(days=30),
        ),
    )
    esc2, asset2 = m13.escalate_complaint(
        case["id"],
        esc1["version"],
        reason_code="second_escalation",
        target_actor_id=str(second_handler.actor_id),
    )
    assert asset2 != asset1
    second_view = m13.service.get_service_case(_ctx(second_handler), case["id"]).data
    assert second_view["handoff_context_asset_id"] == asset2
    all_cands = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case["id"])["candidates"]
    assert len(all_cands) == 2
    assert len({c["source_event_id"] for c in all_cands}) == 2
    assert {c["case_version"]: c["evidence_asset_ids"] for c in all_cands} == {2: [asset1], 3: [asset2]}

    # Resolve (using the new assigned independent specialist) and reopen advances case version further.
    m13.supervisor_ctx = _ctx(second_handler)
    reopened, _ = m13.resolve_and_reopen(case["id"], reopen_reason="reopened_after_escalations")
    assert reopened["version"] > esc2["version"] > esc1["version"]

    # Re-sending original escalation with K1 (same actor) and K2 (different reader) replays cleanly
    # with NO 409 conflict and preserves the first-observed case version.
    rep_k1 = plan.referrals.receive_referral(
        DUAL_ROLE_SPECIALIST,
        case_id=case["id"],
        source_event_id=spec_cand["source_event_id"],
        idempotency_key="snap-recv-k1-0001",
    )
    rep_k2 = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=case["id"],
        source_event_id=spec_cand["source_event_id"],
        idempotency_key="snap-recv-k2-0001",
    )
    assert rep_k1.replayed is True and rep_k2.replayed is True
    assert rep_k1.aggregate_id == first.aggregate_id == rep_k2.aggregate_id
    assert rep_k1.response["referral"]["source"]["observed_case_version"] == esc1["version"]
    assert rep_k2.response["referral"]["source"]["observed_case_version"] == esc1["version"]
    assert rep_k1.response["referral"]["source"]["source_event_id_origin"] == "m13_event_id"

    # Event-level case_version supplied by source: query-time version advance replays cleanly,
    # whereas a mutated event-level case_version MUST raise 409 AUDIT_REFERRAL_PAYLOAD_CONFLICT.
    eid = str(uuid4())
    ev_v2 = _source_event(case["id"], case_version=2, observed_case_version=2, source_event_id=eid)
    ctrl = ControlledSourcePort([ev_v2])
    c_plan = ReferralPlan(ctrl)
    r1 = c_plan.referrals.receive_referral(
        LEAD, case_id=case["id"], source_event_id=eid, idempotency_key="evver-k1-0001",
    )
    ctrl.events = [replace(ev_v2, observed_case_version=9)]
    r_replay = c_plan.referrals.receive_referral(
        LEAD, case_id=case["id"], source_event_id=eid, idempotency_key="evver-k1-0001",
    )
    assert r_replay.replayed is True
    assert r_replay.response["referral"]["source"]["case_version"] == 2
    assert r_replay.response["referral"]["source"]["observed_case_version"] == 2
    assert r_replay.aggregate_id == r1.aggregate_id

    ctrl.events = [replace(ev_v2, case_version=3, observed_case_version=9)]
    with pytest.raises(PlatformError) as conflict:
        c_plan.referrals.receive_referral(
            LEAD, case_id=case["id"], source_event_id=eid, idempotency_key="evver-k2-0001",
        )
    assert (conflict.value.status, conflict.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")

    # Stubbed M13 row carrying explicit event-level case_version validates 1 <= case_version <= observed.
    class _VersionedM13Stub:
        def __init__(self, event_ver):
            self._event_ver = event_ver

        def get_audit_referral_events(self, _ctx, cid, *, correlation_id=None):
            return type("Resp", (), {
                "data": {
                    "id": cid,
                    "version": 5,
                    "context": {
                        "events": [{
                            "id": eid,
                            "action": "escalated",
                            "case_version": self._event_ver,
                            "reason_code": "stubbed_reason",
                            "occurred_at": "2026-12-27T08:05:00Z",
                            "restricted": False,
                        }],
                    },
                },
            })()

    ok_stub = M13ServiceCaseQueryAdapter(_VersionedM13Stub(2)).list_case_events(
        DUAL_ROLE_LEAD, UUID(case["id"]), correlation_id=uuid4(),
    )[0]
    assert ok_stub.case_version == 2
    assert ok_stub.observed_case_version == 5
    assert ok_stub.source_event_id_origin == "m13_event_id"

    with pytest.raises(PlatformError) as bad_ver:
        M13ServiceCaseQueryAdapter(_VersionedM13Stub(6)).list_case_events(
            DUAL_ROLE_LEAD, UUID(case["id"]), correlation_id=uuid4(),
        )
    assert (bad_ver.value.status, bad_ver.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID")


# ---- 4. Dedup, replay, payload conflict, key binding & concurrency (F3) ----


def test_dedup_replay_payload_conflict_and_concurrent_intake():
    case_id = str(uuid4())
    event_id = str(uuid4())
    asset_a = str(uuid4())
    ev = _source_event(case_id, case_version=2, source_event_id=event_id, evidence_asset_ids=(asset_a,))
    src = ControlledSourcePort([ev])
    plan = ReferralPlan(src)

    first = plan.referrals.receive_referral(
        LEAD, case_id=case_id, source_event_id=event_id, idempotency_key="dedup-key-0001",
    )
    snap_after_first = plan.store_snapshot()

    # Exact replay with same key.
    replay_same_key = plan.referrals.receive_referral(
        LEAD, case_id=case_id, source_event_id=event_id, idempotency_key="dedup-key-0001",
    )
    assert replay_same_key.replayed is True
    assert replay_same_key.aggregate_id == first.aggregate_id
    assert replay_same_key.response["referral"]["id"] == first.response["referral"]["id"]
    assert plan.store_snapshot() == snap_after_first

    # Same (tenant_id, source_event_id) with a DIFFERENT key or DIFFERENT auditor returns original.
    replay_new_key = plan.referrals.receive_referral(
        REVIEWER, case_id=case_id, source_event_id=event_id, idempotency_key="dedup-key-0002",
    )
    assert replay_new_key.replayed is True
    assert replay_new_key.aggregate_id == first.aggregate_id
    assert plan.store_snapshot() == snap_after_first

    # Same idempotency_key used for a DIFFERENT source_event_id -> 409 IDEMPOTENCY_PAYLOAD_CONFLICT.
    other_ev = _source_event(case_id, source_event_id=str(uuid4()), reason_code="other_reason")
    src.events.append(other_ev)
    with pytest.raises(PlatformError) as key_err:
        plan.referrals.receive_referral(
            LEAD, case_id=case_id, source_event_id=other_ev.source_event_id, idempotency_key="dedup-key-0001",
        )
    assert (key_err.value.status, key_err.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_first

    # Same (tenant_id, source_event_id) with mutated payload fields -> 409 AUDIT_REFERRAL_PAYLOAD_CONFLICT.
    for changed in (
        replace(ev, case_version=3),
        replace(ev, reason_code="tampered_reason"),
        replace(ev, action="reopened"),
        replace(ev, evidence_asset_ids=(str(uuid4()),)),
        replace(ev, restricted=True),

    ):
        src.events = [changed]
        with pytest.raises(PlatformError) as conflict:
            plan.referrals.receive_referral(
                LEAD, case_id=case_id, source_event_id=event_id, idempotency_key="dedup-conflict-01",
            )
        assert (conflict.value.status, conflict.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")
        assert plan.store_snapshot() == snap_after_first

    # 6-thread concurrent intake for a fresh event -> exactly 1 aggregate & 1 audit entry.
    race_ev = _source_event(case_id, source_event_id=str(uuid4()), evidence_asset_ids=(asset_a,))
    src.events = [ev, race_ev, other_ev]
    audits_before = len(plan.runtime.store.audits())
    barrier = threading.Barrier(6)
    results = []
    errors = []
    lock = threading.Lock()

    def worker(idx: int) -> None:
        barrier.wait()
        try:
            res = plan.referrals.receive_referral(
                LEAD if idx % 2 == 0 else REVIEWER,
                case_id=case_id,
                source_event_id=race_ev.source_event_id,
                idempotency_key=f"race-intake-000{idx}",
            )
            with lock:
                results.append((idx, res))
        except BaseException as exc:  # pragma: no cover
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert len(results) == 6
    expected_id = referral_id_for(LEAD.tenant_id, UUID(race_ev.source_event_id))
    assert all(r.aggregate_id == expected_id for _, r in results)
    assert sum(1 for _, r in results if not r.replayed) == 1
    assert sum(1 for _, r in results if r.replayed) == 5
    new_audits = list(plan.runtime.store.audits())[audits_before:]
    assert len(new_audits) == 1
    assert new_audits[0].action == f"m14.{RECEIVE}"

    # Every losing thread's (actor, key) is permanently bound to race_ev and MUST reject other_ev.
    snap_after_race = plan.store_snapshot()
    for idx, _ in results:
        actor = LEAD if idx % 2 == 0 else REVIEWER
        with pytest.raises(PlatformError) as bound_err:
            plan.referrals.receive_referral(
                actor,
                case_id=case_id,
                source_event_id=other_ev.source_event_id,
                idempotency_key=f"race-intake-000{idx}",
            )
        assert (bound_err.value.status, bound_err.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_race

    # Concurrent accept vs reject at version 1 -> exactly 1 succeeds, 1 gets 412 STALE_AGGREGATE_VERSION.
    triage_barrier = threading.Barrier(2)
    triage_outcomes: list[tuple[str, object]] = []

    def do_accept() -> None:
        triage_barrier.wait()
        try:
            res = plan.referrals.accept_referral(
                LEAD,
                expected_id,
                plan_id=PLAN_ID,
                finding_id=plan.finding_id,
                materiality_rationale="核定連到既有缺失",
                expected_version=1,
                idempotency_key="race-accept-0001",
            )
            with lock:
                triage_outcomes.append(("accept", res))
        except PlatformError as exc:
            with lock:
                triage_outcomes.append(("accept_err", exc))

    def do_reject() -> None:
        triage_barrier.wait()
        try:
            res = plan.referrals.reject_referral(
                REVIEWER,
                expected_id,
                rejection_reason="重複反映非屬重大缺失",
                expected_version=1,
                idempotency_key="race-reject-0001",
            )
            with lock:
                triage_outcomes.append(("reject", res))
        except PlatformError as exc:
            with lock:
                triage_outcomes.append(("reject_err", exc))

    ta = threading.Thread(target=do_accept)
    tr = threading.Thread(target=do_reject)
    ta.start()
    tr.start()
    ta.join()
    tr.join()

    ok = [item for item in triage_outcomes if not item[0].endswith("_err")]
    err = [item for item in triage_outcomes if item[0].endswith("_err")]
    assert len(ok) == 1 and len(err) == 1
    assert (err[0][1].status, err[0][1].code) == (412, "STALE_AGGREGATE_VERSION")
    final_ref = plan.referrals.read_referral(LEAD, expected_id)
    assert final_ref["version"] == 2
    assert final_ref["state"] in {LINKED_FINDING, REJECTED}


def test_idempotency_key_binding_after_triage_and_live_uc20c_accept_replay():
    cid = str(uuid4())
    ev_a = _source_event(cid, source_event_id=str(uuid4()), reason_code="reason_a")
    ev_b = _source_event(cid, source_event_id=str(uuid4()), reason_code="reason_b")
    ev_c = _source_event(cid, source_event_id=str(uuid4()), reason_code="reason_c")
    plan = ReferralPlan(ControlledSourcePort([ev_a, ev_b, ev_c]))

    # K1 receives A -> reject A (v2) -> K1 and K2 both return original v1 pending_triage.
    r_a = plan.referrals.receive_referral(LEAD, case_id=cid, source_event_id=ev_a.source_event_id, idempotency_key="bind-key-k1")
    plan.referrals.reject_referral(
        LEAD, r_a.aggregate_id, rejection_reason="非重大缺失", expected_version=1, idempotency_key="bind-rej-a1",
    )
    snap_post_reject = plan.store_snapshot()
    k1_rep = plan.referrals.receive_referral(LEAD, case_id=cid, source_event_id=ev_a.source_event_id, idempotency_key="bind-key-k1")
    k2_rep = plan.referrals.receive_referral(LEAD, case_id=cid, source_event_id=ev_a.source_event_id, idempotency_key="bind-key-k2")
    assert k1_rep.replayed is True and k2_rep.replayed is True
    assert (k1_rep.version, k1_rep.response["referral"]["state"]) == (1, PENDING_TRIAGE)
    assert (k2_rep.version, k2_rep.response["referral"]["state"]) == (1, PENDING_TRIAGE)
    assert k1_rep.response == k2_rep.response

    # K2 MUST reject receiving event B (both via service and via direct CommandBus).
    with pytest.raises(PlatformError) as k2_err:
        plan.referrals.receive_referral(LEAD, case_id=cid, source_event_id=ev_b.source_event_id, idempotency_key="bind-key-k2")
    assert (k2_err.value.status, k2_err.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    with pytest.raises(PlatformError) as k2_bus_err:
        plan.referrals.bus.execute(
            Command(
                f"m14.{RECEIVE}",
                "audit_service_referral",
                referral_id_for(LEAD.tenant_id, UUID(ev_b.source_event_id)),
                0,
                "bind-key-k2",
                {"case_id": cid, "source_event_id": ev_b.source_event_id},
            ),
            LEAD,
        )
    assert (k2_bus_err.value.status, k2_bus_err.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_post_reject

    # Receive C -> accept C -> extend, remediate, close -> accept replay MUST read live UC-20-C state.
    r_c = plan.referrals.receive_referral(LEAD, case_id=cid, source_event_id=ev_c.source_event_id, idempotency_key="bind-key-k3")
    plan.referrals.accept_referral(
        LEAD,
        r_c.aggregate_id,
        plan_id=PLAN_ID,
        finding_id=plan.finding_id,
        materiality_rationale="連結原計畫缺失",
        expected_version=1,
        idempotency_key="bind-acc-c1",
    )
    k4_rep = plan.referrals.receive_referral(LEAD, case_id=cid, source_event_id=ev_c.source_event_id, idempotency_key="bind-key-k4")
    assert (k4_rep.version, k4_rep.response["referral"]["state"], k4_rep.replayed) == (1, PENDING_TRIAGE, True)
    with pytest.raises(PlatformError) as k4_err:
        plan.referrals.receive_referral(LEAD, case_id=cid, source_event_id=ev_b.source_event_id, idempotency_key="bind-key-k4")
    assert (k4_err.value.status, k4_err.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")

    plan.request_extension(offset=20)
    plan.decide_extension("approve")
    plan.remediate("完成改善並提交運作證據")
    plan.review("close")

    acc_replay = plan.referrals.accept_referral(
        LEAD,
        r_c.aggregate_id,
        plan_id=PLAN_ID,
        finding_id=plan.finding_id,
        materiality_rationale="連結原計畫缺失",
        expected_version=1,
        idempotency_key="bind-acc-c1",
    )
    assert acc_replay.replayed is True
    assert acc_replay.version == 2
    status = acc_replay.response["referral"]["finding_status"]
    assert status["finding_state"] == "closed"
    assert status["extension_count"] == 1
    assert status["effective_due_on"] == _day(20)
    assert status["closed_at"] is not None


# ---- 5. Source timeout & 5xx outage (F5) -----------------------------------


@pytest.mark.parametrize(
    ("exc", "expected_status"),
    [
        (TimeoutError("upstream timed out"), 504),
        (OSError("connection refused"), 503),
        (DependencyUnavailableError("m13 unavailable"), 503),
        (PlatformError(502, "AUDIT_SERVICE_SOURCE_UNAVAILABLE", retryable=True), 502),
        (PlatformError(500, "AUDIT_SERVICE_SOURCE_UNAVAILABLE", retryable=True), 500),
        (PlatformError(500, "UPSTREAM_INTERNAL_ERROR", retryable=False), 500),
        (PlatformError(502, "BAD_GATEWAY", retryable=False), 502),
        (PlatformError(429, "RATE_LIMITED", retryable=True), 429),
    ],
)
def test_source_timeout_and_failure_keep_pending_without_creating_referral_or_claiming_no_findings(
    exc, expected_status,
):
    case_id = str(uuid4())
    existing_ev = _source_event(case_id, source_event_id=str(uuid4()), reason_code="existing_event")
    new_event_id = str(uuid4())
    src = ControlledSourcePort([existing_ev])
    plan = ReferralPlan(src)

    existing_ref = plan.referrals.receive_referral(
        LEAD,
        case_id=case_id,
        source_event_id=existing_ev.source_event_id,
        idempotency_key="timeout-exist-001",
    ).response["referral"]
    before = plan.store_snapshot()

    src.error = exc
    with pytest.raises(PlatformError) as error:
        plan.referrals.receive_referral(
            LEAD,
            case_id=case_id,
            source_event_id=new_event_id,
            idempotency_key="timeout-recv-0001",
        )
    assert error.value.status == expected_status
    assert plan.store_snapshot() == before

    inspect = plan.referrals.inspect_case_referrals(LEAD, case_id)
    assert inspect["source_status"] == "pending_verification"
    assert inspect["no_finding_confirmed"] is False
    assert inspect["candidates"] is None
    assert inspect["error_code"] == "AUDIT_SERVICE_SOURCE_UNAVAILABLE"
    assert [row["id"] for row in inspect["referrals"]] == [existing_ref["id"]]
    assert inspect["policy_status"] == "TBD"
    assert plan.store_snapshot() == before


def test_inspect_does_not_swallow_403_or_404_source_errors():
    case_id = str(uuid4())
    for err in (
        PlatformError(403, "AUDIT_SERVICE_SOURCE_FORBIDDEN"),
        PlatformError(404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND"),
        PlatformError(403, "AUDIT_TENANT_MISMATCH"),
    ):
        src = ControlledSourcePort([])
        src.error = err
        plan = ReferralPlan(src)
        with pytest.raises(PlatformError) as raised:
            plan.referrals.inspect_case_referrals(LEAD, case_id)
        assert (raised.value.status, raised.value.code) == (err.status, err.code)


# ---- 6. Policy TBD & human materiality judgment ----------------------------


@with_m13
def test_policy_tbd_and_human_materiality_judgment_required():
    m13 = RealM13Fixture()
    case = m13.create_case("complaint", priority="urgent")
    m13.escalate_complaint(case["id"], case["version"])
    m13.resolve_and_reopen(case["id"])
    adapter = M13ServiceCaseQueryAdapter(m13.service)
    plan = ReferralPlan(adapter)

    # No second closure/remediation/extension/review commands exist on ServiceReferralService.
    assert set(plan.referrals.commands) == {RECEIVE, ACCEPT, REJECT}

    cands = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case["id"])["candidates"]
    assert len(cands) == 2
    # Urgent complaint + reopen stays pending_triage; never auto-accepted or auto-closed.
    res = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=case["id"],
        source_event_id=cands[0]["source_event_id"],
        idempotency_key="tbd-recv-0001",
    )
    ref = res.response["referral"]
    assert ref["state"] == PENDING_TRIAGE
    assert ref["policy_status"] == "TBD"
    assert ref["policy"] == POLICY_METADATA

    before = plan.store_snapshot()
    for bad_rationale in ("", "   \n"):
        with pytest.raises(PlatformError) as err:
            plan.referrals.accept_referral(
                DUAL_ROLE_LEAD,
                ref["id"],
                plan_id=PLAN_ID,
                finding_id=plan.finding_id,
                materiality_rationale=bad_rationale,
                expected_version=1,
                idempotency_key="tbd-bad-accept-01",
            )
        assert (err.value.status, err.value.code) == (422, "AUDIT_INVALID_REQUEST")
    assert plan.store_snapshot() == before


# ---- 7. Accept -> live UC-20-C lifecycle readback --------------------------


@with_m13
def test_accept_links_existing_finding_and_reads_live_uc20c_extension_return_remediate_and_close():
    m13 = RealM13Fixture()
    case = m13.create_case("complaint")
    m13.escalate_complaint(case["id"], case["version"])
    adapter = M13ServiceCaseQueryAdapter(m13.service)
    plan = ReferralPlan(adapter)

    cand = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case["id"])["candidates"][0]
    received = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=case["id"],
        source_event_id=cand["source_event_id"],
        idempotency_key="life-recv-0001",
    )
    ref_id = received.response["referral"]["id"]

    # Unassigned auditor cannot link to a plan they cannot view.
    before = plan.store_snapshot()
    with pytest.raises(PlatformError) as unassigned_err:
        plan.referrals.accept_referral(
            OTHER_AUDITOR,
            ref_id,
            plan_id=PLAN_ID,
            finding_id=plan.finding_id,
            materiality_rationale="無計畫權限嘗試連結",
            expected_version=1,
            idempotency_key="life-unassigned-01",
        )
    assert (unassigned_err.value.status, unassigned_err.value.code) == (404, "AUDIT_PLAN_NOT_FOUND")
    assert plan.store_snapshot() == before

    # Missing finding -> 404 AUDIT_FINDING_NOT_FOUND.
    with pytest.raises(PlatformError) as missing_finding:
        plan.referrals.accept_referral(
            DUAL_ROLE_LEAD,
            ref_id,
            plan_id=PLAN_ID,
            finding_id=uuid4(),
            materiality_rationale="連結不存在之缺失",
            expected_version=1,
            idempotency_key="life-missing-find1",
        )
    assert (missing_finding.value.status, missing_finding.value.code) == (404, "AUDIT_FINDING_NOT_FOUND")
    assert plan.store_snapshot() == before

    # Accept links to existing UC-20-C finding (open).
    accepted = plan.referrals.accept_referral(
        DUAL_ROLE_LEAD,
        ref_id,
        plan_id=PLAN_ID,
        finding_id=plan.finding_id,
        materiality_rationale="申訴反映核心控管失效，由內稽納管於原計畫缺失",
        expected_version=1,
        idempotency_key="life-accept-0001",
    ).response["referral"]
    assert accepted["state"] == LINKED_FINDING
    assert accepted["version"] == 2
    assert accepted["decision"]["materiality_rationale"] == "申訴反映核心控管失效，由內稽納管於原計畫缺失"
    assert accepted["finding_status"]["finding_state"] == "open"
    assert accepted["finding_status"]["due_on"] == _day(10)

    # Re-accepting or rejecting an already-linked referral fails with 409 AUDIT_REFERRAL_STATE_CONFLICT.
    with pytest.raises(PlatformError) as dup_state:
        plan.referrals.reject_referral(
            DUAL_ROLE_LEAD, ref_id, rejection_reason="改判不接受", expected_version=2, idempotency_key="life-re-reject-01",
        )
    assert (dup_state.value.status, dup_state.value.code) == (409, "AUDIT_REFERRAL_STATE_CONFLICT")

    # Unassigned auditor reading the referral cannot see linked plan/finding IDs or rationale.
    hidden_view = plan.referrals.read_referral(OTHER_AUDITOR, ref_id)
    assert hidden_view["finding_status"] == {
        "visibility": "not_assigned_to_plan",
        "finding_state": None,
        "policy_status": "TBD",
    }
    assert hidden_view["linked_plan_id"] is None
    assert hidden_view["linked_finding_id"] is None
    assert str(PLAN_ID) not in str(hidden_view)
    assert plan.finding_id not in str(hidden_view)
    assert "申訴反映核心控管失效" not in str(hidden_view)
    hidden_list = plan.referrals.list_referrals(OTHER_AUDITOR)
    assert str(PLAN_ID) not in str(hidden_list)
    assert plan.finding_id not in str(hidden_list)

    # Drive REAL UC-20-C lifecycle on AuditService: extension -> remediate -> return -> remediate -> close.
    plan.request_extension(offset=20)
    plan.decide_extension("approve")
    after_ext = plan.referrals.read_referral(DUAL_ROLE_LEAD, ref_id)
    assert after_ext["version"] == 2
    assert after_ext["finding_status"]["due_on"] == _day(10)
    assert after_ext["finding_status"]["effective_due_on"] == _day(20)
    assert after_ext["finding_status"]["extension_count"] == 1

    plan.remediate("第一輪改善")
    assert plan.referrals.read_referral(DUAL_ROLE_LEAD, ref_id)["finding_status"]["finding_state"] == "submitted"

    plan.review("return")
    after_return = plan.referrals.read_referral(DUAL_ROLE_LEAD, ref_id)
    assert after_return["version"] == 2
    assert after_return["finding_status"]["finding_state"] == "returned"
    assert after_return["finding_status"]["latest_review_decision"] == "return"
    assert after_return["finding_status"]["submission_count"] == 1
    assert after_return["finding_status"]["review_count"] == 1

    plan.remediate("第二輪改善補齊運作樣本")
    plan.review("close")
    after_close = plan.referrals.read_referral(DUAL_ROLE_REVIEWER, ref_id)
    assert after_close["version"] == 2
    assert after_close["finding_status"]["finding_state"] == "closed"
    assert after_close["finding_status"]["latest_review_decision"] == "close"
    assert after_close["finding_status"]["submission_count"] == 2
    assert after_close["finding_status"]["review_count"] == 2
    assert after_close["finding_status"]["closed_at"] is not None

    # Cannot link a NEW referral to an already-closed finding.
    ev2 = _source_event(case["id"], source_event_id=str(uuid4()), reason_code="late_referral")
    plan.referrals.source = ControlledSourcePort([ev2])
    r2 = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=case["id"], source_event_id=ev2.source_event_id, idempotency_key="life-recv-0002",
    ).response["referral"]
    with pytest.raises(PlatformError) as closed_err:
        plan.referrals.accept_referral(
            DUAL_ROLE_LEAD,
            r2["id"],
            plan_id=PLAN_ID,
            finding_id=plan.finding_id,
            materiality_rationale="嘗試連到已結案缺失",
            expected_version=1,
            idempotency_key="life-closed-link-1",
        )
    assert (closed_err.value.status, closed_err.value.code) == (409, "AUDIT_FINDING_STATE_CONFLICT")


# ---- 8. Multiple source cases linked to the same finding -------------------


@with_m13
def test_multiple_source_cases_linked_to_same_finding():
    m13 = RealM13Fixture()
    case1 = m13.create_case("complaint")
    m13.escalate_complaint(case1["id"], case1["version"], reason_code="pattern_case_1")
    case2 = m13.create_case("complaint")
    m13.escalate_complaint(case2["id"], case2["version"], reason_code="pattern_case_2")
    m13.resolve_and_reopen(case2["id"], reopen_reason="pattern_case_2_reopen")

    adapter = M13ServiceCaseQueryAdapter(m13.service)
    plan = ReferralPlan(adapter)

    linked_ids = []
    for idx, cid in enumerate((case1["id"], case2["id"]), start=1):
        for j, cand in enumerate(plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)["candidates"], start=1):
            rec = plan.referrals.receive_referral(
                DUAL_ROLE_LEAD,
                case_id=cid,
                source_event_id=cand["source_event_id"],
                idempotency_key=f"multi-recv-{idx}-{j}-001",
            ).response["referral"]
            plan.referrals.accept_referral(
                DUAL_ROLE_LEAD,
                rec["id"],
                plan_id=PLAN_ID,
                finding_id=plan.finding_id,
                materiality_rationale=f"同類系統性缺失案件 {idx}",
                expected_version=1,
                idempotency_key=f"multi-acc-{idx}-{j}-001",
            )
            linked_ids.append(rec["id"])

    assert len(linked_ids) == 3
    by_finding = plan.referrals.list_referrals_for_finding(DUAL_ROLE_LEAD, PLAN_ID, plan.finding_id)
    assert [row["id"] for row in by_finding["referrals"]] == linked_ids
    assert by_finding["finding_status"]["finding_state"] == "open"

    plan.remediate()
    plan.review("return")
    assert all(
        row["finding_status"]["finding_state"] == "returned"
        for row in plan.referrals.list_referrals_for_finding(DUAL_ROLE_REVIEWER, PLAN_ID, plan.finding_id)["referrals"]
    )

    plan.remediate("補齊第二輪佐證")
    plan.review("close")
    after_close = plan.referrals.list_referrals_for_finding(DUAL_ROLE_LEAD, PLAN_ID, plan.finding_id)
    assert after_close["finding_status"]["finding_state"] == "closed"
    assert all(row["finding_status"]["finding_state"] == "closed" for row in after_close["referrals"])


# ---- 9. Reject requires reason & preserves history -------------------------


def test_reject_requires_reason_and_preserves_original_referral_and_history():
    case_id = str(uuid4())
    ev = _source_event(case_id, reason_code="minor_service_delay", evidence_asset_ids=(str(uuid4()),))
    plan = ReferralPlan(ControlledSourcePort([ev]))
    received = plan.referrals.receive_referral(
        LEAD, case_id=case_id, source_event_id=ev.source_event_id, idempotency_key="rej-recv-0001",
    ).response["referral"]
    before = plan.store_snapshot()

    for bad_reason in ("", "  \t  "):
        with pytest.raises(PlatformError) as err:
            plan.referrals.reject_referral(
                LEAD,
                received["id"],
                rejection_reason=bad_reason,
                expected_version=1,
                idempotency_key="rej-bad-0001",
            )
        assert (err.value.status, err.value.code) == (422, "AUDIT_INVALID_REQUEST")
    assert plan.store_snapshot() == before

    rejected = plan.referrals.reject_referral(
        LEAD,
        received["id"],
        rejection_reason="經人工判斷屬單一行政作業延誤，無內控重大缺失",
        expected_version=1,
        idempotency_key="rej-ok-0001",
    ).response["referral"]
    assert rejected["state"] == REJECTED
    assert rejected["version"] == 2
    assert rejected["linked_plan_id"] is None
    assert rejected["linked_finding_id"] is None
    assert rejected["finding_status"] is None
    assert rejected["source"] == received["source"]
    assert rejected["decision"]["rejection_reason"] == "經人工判斷屬單一行政作業延誤，無內控重大缺失"
    assert rejected["decision"]["policy_status"] == "TBD"
    assert [h["event"] for h in rejected["history"]] == ["received", "rejected"]
    assert plan.referrals.read_referral(REVIEWER, received["id"]) == rejected
    assert [r["id"] for r in plan.referrals.list_referrals(LEAD, state=REJECTED)["items"]] == [received["id"]]


# ---- 10. Restricted SlaEvent neutral allowlist projection (F1) -------------


@with_m13
def test_restricted_sla_event_exposes_only_neutral_status_and_redacts_decisions_and_history():
    sensitive_reason = "SECRET_AML_INVESTIGATION_TOKEN"
    reject_marker = "SYNTHETIC_RESTRICTED_REJECT_MARKER"
    accept_marker = "SYNTHETIC_RESTRICTED_ACCEPT_MARKER"

    m13 = RealM13Fixture()
    adapter = M13ServiceCaseQueryAdapter(m13.service)
    plan = ReferralPlan(adapter)

    # Case A: restricted matter -> reject.
    case_rej = m13.create_case("billing")
    _, restricted_asset_a = m13.escalate_restricted(case_rej["id"], case_rej["version"], sensitive_reason)
    cand_a = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case_rej["id"])["candidates"][0]
    assert cand_a["restricted"] is True
    assert cand_a["visibility"] == "restricted_neutral"
    assert cand_a["reason_code"] is None
    assert cand_a["evidence_asset_ids"] == []
    assert cand_a["target_queue"] is None

    rec_a = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=case_rej["id"],
        source_event_id=cand_a["source_event_id"],
        idempotency_key="restr-rej-recv-01",
    ).response["referral"]
    assert rec_a["visibility"] == "restricted_neutral"
    assert rec_a["neutral_status"] == "restricted_pending_triage"

    rej_cmd = plan.referrals.reject_referral(
        DUAL_ROLE_LEAD,
        rec_a["id"],
        rejection_reason=reject_marker,
        expected_version=1,
        idempotency_key="restr-rej-cmd-01",
    )
    rej_replay = plan.referrals.reject_referral(
        DUAL_ROLE_LEAD,
        rec_a["id"],
        rejection_reason=reject_marker,
        expected_version=1,
        idempotency_key="restr-rej-cmd-01",
    )
    assert rej_replay.replayed is True
    # Internal history preserves rejection_reason in aggregate state.
    agg_a = plan.runtime.store.aggregate(LEAD.tenant_id, "audit_service_referral", UUID(rec_a["id"]))
    assert agg_a.state["decision"]["rejection_reason"] == reject_marker
    assert agg_a.state["history"][-1]["rejection_reason"] == reject_marker

    # Every outward projection uses strict allowlist keys and omits all free-text markers.
    rej_out_views = [
        rej_cmd.response["referral"],
        rej_replay.response["referral"],
        plan.referrals.read_referral(DUAL_ROLE_LEAD, rec_a["id"]),
        plan.referrals.read_referral(OTHER_AUDITOR, rec_a["id"]),
        plan.referrals.list_referrals(DUAL_ROLE_LEAD),
        plan.referrals.list_referrals(OTHER_AUDITOR),
        plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case_rej["id"]),
        plan.referrals.receive_referral(
            DUAL_ROLE_LEAD, case_id=case_rej["id"], source_event_id=cand_a["source_event_id"], idempotency_key="restr-rej-recv-01",
        ).response["referral"],
        plan.referrals.receive_referral(
            DUAL_ROLE_LEAD, case_id=case_rej["id"], source_event_id=cand_a["source_event_id"], idempotency_key="restr-rej-recv-02",
        ).response["referral"],
        list(plan.runtime.store.audits()),
    ]
    for view in rej_out_views:
        text = str(view)
        assert sensitive_reason not in text
        assert restricted_asset_a not in text
        assert reject_marker not in text
    assert rej_cmd.response["referral"]["neutral_status"] == "restricted_rejected"
    assert set(rej_cmd.response["referral"]["decision"].keys()) == {"outcome", "decided_by", "decided_at", "policy_status"}
    assert set(rej_cmd.response["referral"]["history"][-1].keys()) == {"event", "at", "actor_id", "state", "policy_status"}

    # Case B: restricted matter -> accept linked to UC-20-C finding.
    case_acc = m13.create_case("billing")
    _, restricted_asset_b = m13.escalate_restricted(case_acc["id"], case_acc["version"], f"{sensitive_reason}_B")
    cand_b = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case_acc["id"])["candidates"][0]
    rec_b = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=case_acc["id"],
        source_event_id=cand_b["source_event_id"],
        idempotency_key="restr-acc-recv-01",
    ).response["referral"]
    acc_cmd = plan.referrals.accept_referral(
        DUAL_ROLE_LEAD,
        rec_b["id"],
        plan_id=PLAN_ID,
        finding_id=plan.finding_id,
        materiality_rationale=accept_marker,
        expected_version=1,
        idempotency_key="restr-acc-cmd-01",
    )
    agg_b = plan.runtime.store.aggregate(LEAD.tenant_id, "audit_service_referral", UUID(rec_b["id"]))
    assert agg_b.state["decision"]["materiality_rationale"] == accept_marker

    acc_replay = plan.referrals.accept_referral(
        DUAL_ROLE_LEAD,
        rec_b["id"],
        plan_id=PLAN_ID,
        finding_id=plan.finding_id,
        materiality_rationale=accept_marker,
        expected_version=1,
        idempotency_key="restr-acc-cmd-01",
    )
    acc_out_views = [
        acc_cmd.response["referral"],
        acc_replay.response["referral"],
        plan.referrals.read_referral(DUAL_ROLE_LEAD, rec_b["id"]),
        plan.referrals.read_referral(OTHER_AUDITOR, rec_b["id"]),
        plan.referrals.list_referrals(DUAL_ROLE_LEAD),
        plan.referrals.list_referrals(OTHER_AUDITOR),
        plan.referrals.list_referrals_for_finding(DUAL_ROLE_LEAD, PLAN_ID, plan.finding_id),
        plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case_acc["id"]),
        list(plan.runtime.store.audits()),
    ]
    for view in acc_out_views:
        text = str(view)
        assert sensitive_reason not in text
        assert restricted_asset_b not in text
        assert accept_marker not in text
    assert acc_cmd.response["referral"]["neutral_status"] == "restricted_linked_finding"
    assert set(acc_cmd.response["referral"]["decision"].keys()) == {
        "outcome", "decided_by", "decided_at", "policy_status", "plan_id", "finding_id",
    }
    other_b_view = plan.referrals.read_referral(OTHER_AUDITOR, rec_b["id"])
    assert set(other_b_view["decision"].keys()) == {"outcome", "decided_by", "decided_at", "policy_status"}
    assert other_b_view["linked_plan_id"] is None
    assert other_b_view["linked_finding_id"] is None

    # Close UC-20-C finding and verify accept_referral replay still hides accept_marker and shows closed state.
    plan.remediate("完成改善")
    plan.review("close")
    acc_replay_closed = plan.referrals.accept_referral(
        DUAL_ROLE_LEAD,
        rec_b["id"],
        plan_id=PLAN_ID,
        finding_id=plan.finding_id,
        materiality_rationale=accept_marker,
        expected_version=1,
        idempotency_key="restr-acc-cmd-01",
    )
    assert accept_marker not in str(acc_replay_closed.response)
    assert acc_replay_closed.response["referral"]["finding_status"]["finding_state"] == "closed"

    # Defense-in-depth: even if a source port mistakenly sends reason_code & evidence_asset_ids
    # alongside restricted=True, intake/store/view/audit strip everything.
    leaked_asset = str(uuid4())
    leaked_reason = "LEAKED_INTERNAL_INVESTIGATION"
    dirty_ev = _source_event(
        str(uuid4()),
        source_event_id=str(uuid4()),
        reason_code=leaked_reason,
        evidence_asset_ids=(leaked_asset,),
        restricted=True,
    )
    dirty_plan = ReferralPlan(ControlledSourcePort([dirty_ev]))
    dirty_res = dirty_plan.referrals.receive_referral(
        LEAD,
        case_id=dirty_ev.case_id,
        source_event_id=dirty_ev.source_event_id,
        idempotency_key="restr-dirty-0001",
    ).response["referral"]
    stored_agg = dirty_plan.runtime.store.aggregate(LEAD.tenant_id, "audit_service_referral", UUID(dirty_res["id"]))
    all_text = (
        str(dirty_res)
        + str(dirty_plan.referrals.read_referral(LEAD, dirty_res["id"]))
        + str(dirty_plan.referrals.list_referrals(LEAD))
        + str(stored_agg.state)
        + str(list(dirty_plan.runtime.store.audits()))
    )
    assert leaked_reason not in all_text
    assert leaked_asset not in all_text
    assert dirty_res["source"]["reason_code"] is None
    assert dirty_res["source"]["evidence_asset_ids"] == []


# ---- 11. Stale version & invalid idempotency key ---------------------------


def test_stale_version_and_invalid_idempotency_key_rejected_with_zero_mutation():
    case_id = str(uuid4())
    ev = _source_event(case_id)
    plan = ReferralPlan(ControlledSourcePort([ev]))
    received = plan.referrals.receive_referral(
        LEAD, case_id=case_id, source_event_id=ev.source_event_id, idempotency_key="ver-recv-0001",
    ).response["referral"]
    before = plan.store_snapshot()

    for bad_ver in (0, 2, 99):
        with pytest.raises(PlatformError) as err:
            plan.referrals.accept_referral(
                LEAD,
                received["id"],
                plan_id=PLAN_ID,
                finding_id=plan.finding_id,
                materiality_rationale="版本測試",
                expected_version=bad_ver,
                idempotency_key="ver-stale-0001",
            )
        assert (err.value.status, err.value.code) == (412, "STALE_AGGREGATE_VERSION")

    for bad_type_ver in (-1, True):
        with pytest.raises(PlatformError) as err:
            plan.referrals.reject_referral(
                LEAD,
                received["id"],
                rejection_reason="非法版本",
                expected_version=bad_type_ver,
                idempotency_key="ver-invalid-0001",
            )
        assert (err.value.status, err.value.code) == (422, "INVALID_EXPECTED_VERSION")

    for bad_key in ("", "short", "bad key spaces"):
        with pytest.raises(PlatformError) as err:
            plan.referrals.receive_referral(
                LEAD,
                case_id=case_id,
                source_event_id=ev.source_event_id,
                idempotency_key=bad_key,
            )
        assert (err.value.status, err.value.code) == (428, "IDEMPOTENCY_KEY_REQUIRED")

    assert plan.store_snapshot() == before


# ---- 12. Cross-tenant, unauthorized roles, service principal & disabled ----


@pytest.mark.parametrize(
    ("actor", "expected_code"),
    [
        (AGENT, "AUTHORIZATION_DENIED"),
        (SUPERVISOR, "AUTHORIZATION_DENIED"),
        (OWNER, "AUTHORIZATION_DENIED"),
        (SALES, "AUTHORIZATION_DENIED"),
        (MEMBER, "AUDIT_STAFF_REQUIRED"),
        (replace(LEAD, actor_type="service"), "AUDIT_STAFF_REQUIRED"),
        (replace(LEAD, enabled=False), "ACTOR_DISABLED"),
    ],
)
@with_m13
def test_unauthorized_roles_service_principal_and_disabled_actor_rejected_with_zero_mutation(actor, expected_code):
    m13 = RealM13Fixture()
    case = m13.create_case("complaint")
    m13.escalate_complaint(case["id"], case["version"])

    adapter = M13ServiceCaseQueryAdapter(m13.service)
    plan = ReferralPlan(adapter)
    cand = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, case["id"])["candidates"][0]
    rec = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=case["id"],
        source_event_id=cand["source_event_id"],
        idempotency_key="authz-recv-0001",
    ).response["referral"]
    before = plan.store_snapshot()
    m13_before = m13.m13_snapshot()

    calls = [
        lambda: plan.referrals.receive_referral(
            actor, case_id=case["id"], source_event_id=cand["source_event_id"], idempotency_key="authz-try-recv-01",
        ),
        lambda: plan.referrals.accept_referral(
            actor, rec["id"], plan_id=PLAN_ID, finding_id=plan.finding_id,
            materiality_rationale="無權嘗試", expected_version=1, idempotency_key="authz-try-acc-01",
        ),
        lambda: plan.referrals.reject_referral(
            actor, rec["id"], rejection_reason="無權嘗試", expected_version=1, idempotency_key="authz-try-rej-01",
        ),
        lambda: plan.referrals.read_referral(actor, rec["id"]),
        lambda: plan.referrals.list_referrals(actor),
        lambda: plan.referrals.list_referrals_for_finding(actor, PLAN_ID, plan.finding_id),
        lambda: plan.referrals.inspect_case_referrals(actor, case["id"]),
    ]
    for call in calls:
        with pytest.raises(PlatformError) as err:
            call()
        assert err.value.status == 403
        assert err.value.code == expected_code

    assert plan.store_snapshot() == before
    assert m13.m13_snapshot() == m13_before


def test_cross_tenant_auditor_isolated_with_zero_mutation():
    case_id = str(uuid4())
    ev = _source_event(case_id)
    plan = ReferralPlan(ControlledSourcePort([ev]))
    rec = plan.referrals.receive_referral(
        LEAD, case_id=case_id, source_event_id=ev.source_event_id, idempotency_key="xtenant-recv-0001",
    ).response["referral"]
    before = plan.store_snapshot()

    with pytest.raises(PlatformError) as read_err:
        plan.referrals.read_referral(CROSS_TENANT_AUDITOR, rec["id"])
    assert (read_err.value.status, read_err.value.code) == (404, "AUDIT_SERVICE_REFERRAL_NOT_FOUND")

    assert plan.referrals.list_referrals(CROSS_TENANT_AUDITOR)["items"] == []

    with pytest.raises(PlatformError) as find_err:
        plan.referrals.list_referrals_for_finding(CROSS_TENANT_AUDITOR, PLAN_ID, plan.finding_id)
    assert (find_err.value.status, find_err.value.code) == (404, "AUDIT_PLAN_NOT_FOUND")

    with pytest.raises(PlatformError) as acc_err:
        plan.referrals.accept_referral(
            CROSS_TENANT_AUDITOR,
            rec["id"],
            plan_id=PLAN_ID,
            finding_id=plan.finding_id,
            materiality_rationale="跨租戶嘗試",
            expected_version=1,
            idempotency_key="xtenant-acc-0001",
        )
    assert (acc_err.value.status, acc_err.value.code) == (404, "AUDIT_SERVICE_REFERRAL_NOT_FOUND")

    with pytest.raises(PlatformError) as rej_err:
        plan.referrals.reject_referral(
            CROSS_TENANT_AUDITOR,
            rec["id"],
            rejection_reason="跨租戶嘗試",
            expected_version=1,
            idempotency_key="xtenant-rej-0001",
        )
    assert (rej_err.value.status, rej_err.value.code) == (404, "AUDIT_SERVICE_REFERRAL_NOT_FOUND")

    # Tenant-mismatch guard inside M13ServiceCaseQueryAdapter if upstream returns another tenant's row.
    class _WrongTenantStub:
        def get_audit_referral_events(self, _ctx, cid, *, correlation_id=None):
            return type("Resp", (), {
                "data": {"id": cid, "tenant_id": str(SYNTHETIC_TENANT_ID), "version": 2, "context": {"events": []}},
            })()

    with pytest.raises(PlatformError) as mismatch:
        M13ServiceCaseQueryAdapter(_WrongTenantStub()).list_case_events(
            CROSS_TENANT_DUAL_AUDITOR, UUID(case_id), correlation_id=uuid4(),
        )
    assert (mismatch.value.status, mismatch.value.code) == (403, "AUDIT_TENANT_MISMATCH")

    # Direct bus call with forged aggregate_id cannot bypass handler checks.
    bad_cmd = Command(
        f"m14.{RECEIVE}",
        "audit_service_referral",
        uuid4(),
        0,
        "xtenant-bus-0001",
        {"case_id": case_id, "source_event_id": ev.source_event_id},
    )
    with pytest.raises(PlatformError):
        plan.referrals.bus.execute(bad_cmd, LEAD)

    assert plan.store_snapshot() == before


# ---- 13. Direct CommandBus authoritative source checks (F4) ----------------


def test_direct_bus_verifies_authoritative_source_and_handles_malformed_m13_and_cross_tenant():
    case_id = str(uuid4())
    auth_ev = _source_event(case_id, source_event_id=str(uuid4()), reason_code="auth_reason")
    restr_ev = _source_event(
        case_id,
        source_event_id=str(uuid4()),
        reason_code="DIRTY_RESTRICTED_REASON",
        evidence_asset_ids=(str(uuid4()),),
        restricted=True,
    )
    plan = ReferralPlan(ControlledSourcePort([auth_ev, restr_ev]))
    before = plan.store_snapshot()

    # 1. Missing event in source port with matching aggregate_id -> 404, zero writes.
    missing_eid = uuid4()
    with pytest.raises(PlatformError) as missing_err:
        plan.referrals.bus.execute(
            Command(
                f"m14.{RECEIVE}",
                "audit_service_referral",
                referral_id_for(LEAD.tenant_id, missing_eid),
                0,
                "bus-missing-0001",
                {"case_id": case_id, "source_event_id": str(missing_eid)},
            ),
            LEAD,
        )
    assert (missing_err.value.status, missing_err.value.code) == (404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND")

    # 2. Fabricated/tampered source dict vs authoritative source -> 409 AUDIT_REFERRAL_PAYLOAD_CONFLICT.
    tampered = {
        "case_id": case_id,
        "case_version": 2,
        "source_event_id": auth_ev.source_event_id,
        "source_event_id_origin": "m13_event_id",
        "action": "escalated",
        "reason_code": "forged_reason",
        "occurred_at": auth_ev.occurred_at,
        "evidence_asset_ids": [],
        "restricted": False,
    }
    with pytest.raises(PlatformError) as tamper_err:
        plan.referrals.bus.execute(
            Command(
                f"m14.{RECEIVE}",
                "audit_service_referral",
                referral_id_for(LEAD.tenant_id, UUID(auth_ev.source_event_id)),
                0,
                "bus-tamper-0001",
                {
                    "case_id": case_id,
                    "source_event_id": auth_ev.source_event_id,
                    "source": tampered,
                    "source_fingerprint": digest(tampered),
                },
            ),
            LEAD,
        )
    assert (tamper_err.value.status, tamper_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")

    # 3. Tampered source_fingerprint alone -> 409 AUDIT_REFERRAL_PAYLOAD_CONFLICT.
    with pytest.raises(PlatformError) as fp_err:
        plan.referrals.bus.execute(
            Command(
                f"m14.{RECEIVE}",
                "audit_service_referral",
                referral_id_for(LEAD.tenant_id, UUID(auth_ev.source_event_id)),
                0,
                "bus-badfp-00001",
                {
                    "case_id": case_id,
                    "source_event_id": auth_ev.source_event_id,
                    "source_fingerprint": "0" * 64,
                },
            ),
            LEAD,
        )
    assert (fp_err.value.status, fp_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")

    # 4. Submitting restricted=False with free text for authoritative restricted=True -> 409.
    unmasked = {
        "case_id": case_id,
        "case_version": 2,
        "source_event_id": restr_ev.source_event_id,
        "source_event_id_origin": "m13_event_id",
        "action": "escalated",
        "reason_code": "TRY_UNMASK_RESTRICTED",
        "occurred_at": restr_ev.occurred_at,
        "evidence_asset_ids": [],
        "restricted": False,
    }
    with pytest.raises(PlatformError) as unmask_err:
        plan.referrals.bus.execute(
            Command(
                f"m14.{RECEIVE}",
                "audit_service_referral",
                referral_id_for(LEAD.tenant_id, UUID(restr_ev.source_event_id)),
                0,
                "bus-unmask-0001",
                {
                    "case_id": case_id,
                    "source_event_id": restr_ev.source_event_id,
                    "source": unmasked,
                    "source_fingerprint": digest(unmasked),
                },
            ),
            LEAD,
        )
    assert (unmask_err.value.status, unmask_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")

    # 5. Invalid claimed source fields with MATCHING aggregate_id -> 422 AUDIT_INVALID_REQUEST.
    for bad_source in (
        {
            "case_id": case_id,
            "case_version": 2,
            "source_event_id": auth_ev.source_event_id,
            "source_event_id_origin": "m13_event_id",
            "action": "escalated",
            "reason_code": None,
            "occurred_at": auth_ev.occurred_at,
            "evidence_asset_ids": [],
            "restricted": False,
        },
        {
            "case_id": case_id,
            "case_version": 2,
            "source_event_id": auth_ev.source_event_id,
            "source_event_id_origin": "m13_event_id",
            "action": "escalated",
            "reason_code": "   ",
            "occurred_at": auth_ev.occurred_at,
            "evidence_asset_ids": [],
            "restricted": False,
        },
        {
            "case_id": case_id,
            "case_version": 2,
            "source_event_id": "not-a-uuid",
            "source_event_id_origin": "m13_event_id",
            "action": "escalated",
            "reason_code": "valid_reason",
            "occurred_at": auth_ev.occurred_at,
            "evidence_asset_ids": [],
            "restricted": False,
        },
    ):
        eid_for_cmd = UUID(auth_ev.source_event_id)
        with pytest.raises(PlatformError) as err:
            plan.referrals.bus.execute(
                Command(
                    f"m14.{RECEIVE}",
                    "audit_service_referral",
                    referral_id_for(LEAD.tenant_id, eid_for_cmd),
                    0,
                    f"bus-bad-{uuid4().hex[:8]}",
                    {
                        "case_id": case_id,
                        "source_event_id": str(eid_for_cmd),
                        "source": bad_source,
                    },
                ),
                LEAD,
            )
        assert (err.value.status, err.value.code) == (422, "AUDIT_INVALID_REQUEST")

    assert plan.store_snapshot() == before

    # 6. Valid minimal direct CommandBus call for authoritative restricted event succeeds with neutral redaction.
    ok_restr = plan.referrals.bus.execute(
        Command(
            f"m14.{RECEIVE}",
            "audit_service_referral",
            referral_id_for(LEAD.tenant_id, UUID(restr_ev.source_event_id)),
            0,
            "bus-restr-ok-001",
            {"case_id": case_id, "source_event_id": restr_ev.source_event_id},
        ),
        LEAD,
    )
    assert ok_restr.version == 1
    assert ok_restr.response["referral"]["visibility"] == "restricted_neutral"
    assert "DIRTY_RESTRICTED_REASON" not in str(ok_restr.response)

    # 7. Cross-tenant dual-role auditor reading a REAL M13 case fails with 404 and zero M13/M14 mutations.
    m13 = RealM13Fixture()
    case = m13.create_case("complaint")
    m13.escalate_complaint(case["id"], case["version"])
    m13_before = m13.m13_snapshot()
    real_plan = ReferralPlan(M13ServiceCaseQueryAdapter(m13.service))
    real_before = real_plan.store_snapshot()

    with pytest.raises(PlatformError) as xt_real:
        real_plan.referrals.receive_referral(
            CROSS_TENANT_DUAL_AUDITOR,
            case_id=case["id"],
            source_event_id=str(uuid4()),
            idempotency_key="xtenant-real-m13-1",
        )
    assert (xt_real.value.status, xt_real.value.code) == (
        (404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND") if hasattr(m13.service, "get_audit_referral_events")
        else (503, "AUDIT_SERVICE_SOURCE_UNAVAILABLE")
    )
    assert m13.m13_snapshot() == m13_before
    assert real_plan.store_snapshot() == real_before

    # Tenant B referral attempting accept_referral against Tenant A's PLAN_ID -> 404 AUDIT_PLAN_NOT_FOUND.
    b_ev = _source_event(case_id, source_event_id=str(uuid4()))
    b_plan = ReferralPlan(ControlledSourcePort([b_ev]))
    b_rec = b_plan.referrals.receive_referral(
        CROSS_TENANT_AUDITOR,
        case_id=case_id,
        source_event_id=b_ev.source_event_id,
        idempotency_key="xtenant-b-recv-01",
    ).response["referral"]
    b_before = b_plan.store_snapshot()
    with pytest.raises(PlatformError) as b_accept:
        b_plan.referrals.accept_referral(
            CROSS_TENANT_AUDITOR,
            b_rec["id"],
            plan_id=PLAN_ID,
            finding_id=b_plan.finding_id,
            materiality_rationale="跨租戶連結嘗試",
            expected_version=1,
            idempotency_key="xtenant-b-acc-01",
        )
    assert (b_accept.value.status, b_accept.value.code) == (404, "AUDIT_PLAN_NOT_FOUND")
    assert b_plan.store_snapshot() == b_before

    # 8. Malformed row id / occurred_at / evidence_asset_ids / non-dict row -> 502 AUDIT_SERVICE_SOURCE_INVALID.
    class _BadM13Stub:
        def __init__(self, events):
            self._events = events

        def get_audit_referral_events(self, _ctx, cid, *, correlation_id=None):
            return type("Resp", (), {
                "data": {"id": cid, "version": 2, "context": {"events": self._events}},
            })()

    for bad_events in (
        [{"id": "not-a-uuid", "action": "escalated", "occurred_at": "2026-12-27T08:05:00Z"}],
        [{"action": "reopened", "occurred_at": None}],
        [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "evidence_asset_ids": ["not-a-uuid"]}],
        ["not-a-dict"],
    ):
        bad_adapter = M13ServiceCaseQueryAdapter(_BadM13Stub(bad_events))
        with pytest.raises(PlatformError) as bad_err:
            bad_adapter.list_case_events(DUAL_ROLE_LEAD, UUID(case_id), correlation_id=uuid4())
        assert (bad_err.value.status, bad_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID")


# ---- 14. Round 3 regressions for Codex2 Round 2 review findings ------------


def test_direct_bus_replay_key_binding_source_conflict_and_live_uc20c_readback():
    cid = str(uuid4())
    ev_a = _source_event(cid, source_event_id=str(uuid4()), reason_code="reason_a")
    ev_b = _source_event(cid, source_event_id=str(uuid4()), reason_code="reason_b")
    ev_c = _source_event(cid, source_event_id=str(uuid4()), reason_code="reason_c")
    src = ControlledSourcePort([ev_a, ev_b, ev_c])
    plan = ReferralPlan(src)

    def _recv_cmd(ev: ServiceReferralSourceEvent, key: str, *, version: int = 0, extra: dict | None = None) -> Command:
        payload = {"case_id": cid, "source_event_id": ev.source_event_id, **(extra or {})}
        return Command(
            f"m14.{RECEIVE}",
            "audit_service_referral",
            referral_id_for(LEAD.tenant_id, UUID(ev.source_event_id)),
            version,
            key,
            payload,
        )

    # Exact Codex2 probe: K1 receives A directly on bus -> K2 receives A directly -> K2 receives B directly.
    r1 = plan.referrals.bus.execute(_recv_cmd(ev_a, "direct-key-k1"), LEAD)
    assert r1.version == 1
    assert r1.replayed is False
    assert r1.response["referral"]["state"] == PENDING_TRIAGE
    snap_after_a = plan.store_snapshot()

    r2 = plan.referrals.bus.execute(_recv_cmd(ev_a, "direct-key-k2"), LEAD)
    assert r2.replayed is True
    assert r2.version == 1
    assert r2.aggregate_id == r1.aggregate_id
    assert r2.response["referral"]["state"] == PENDING_TRIAGE
    assert plan.store_snapshot() == snap_after_a

    with pytest.raises(PlatformError) as k2_b_bus:
        plan.referrals.bus.execute(_recv_cmd(ev_b, "direct-key-k2"), LEAD)
    assert (k2_b_bus.value.status, k2_b_bus.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_a

    with pytest.raises(PlatformError) as k2_b_wrap:
        plan.referrals.receive_referral(
            LEAD, case_id=cid, source_event_id=ev_b.source_event_id, idempotency_key="direct-key-k2",
        )
    assert (k2_b_wrap.value.status, k2_b_wrap.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_a

    # Tampered source A with original K1 via direct bus MUST fail 409 with zero mutation.
    src.events = [replace(ev_a, reason_code="changed"), ev_b, ev_c]
    with pytest.raises(PlatformError) as mut_err:
        plan.referrals.bus.execute(_recv_cmd(ev_a, "direct-key-k1"), LEAD)
    assert (mut_err.value.status, mut_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_a

    # Restore source A; K1 replay succeeds cleanly.
    src.events = [ev_a, ev_b, ev_c]
    k1_replay = plan.referrals.bus.execute(_recv_cmd(ev_a, "direct-key-k1"), LEAD)
    assert k1_replay.replayed is True
    assert k1_replay.version == 1
    assert plan.store_snapshot() == snap_after_a

    # Tampered source/source_fingerprint on already-received event (new key) -> 409, key NOT bound.
    tampered_src = {
        "case_id": cid,
        "case_version": ev_a.case_version,
        "source_event_id": ev_a.source_event_id,
        "source_event_id_origin": ev_a.source_event_id_origin,
        "action": ev_a.action,
        "reason_code": "tampered_after_receive",
        "occurred_at": ev_a.occurred_at,
        "evidence_asset_ids": list(ev_a.evidence_asset_ids),
        "restricted": ev_a.restricted,
    }
    with pytest.raises(PlatformError) as tamper_exist_err:
        plan.referrals.bus.execute(
            _recv_cmd(ev_a, "direct-tamper-k9", extra={"source": tampered_src, "source_fingerprint": digest(tampered_src)}),
            LEAD,
        )
    assert (tamper_exist_err.value.status, tamper_exist_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")
    with pytest.raises(PlatformError) as fp_exist_err:
        plan.referrals.bus.execute(
            _recv_cmd(ev_a, "direct-badfp-k9", extra={"source_fingerprint": "0" * 64}),
            LEAD,
        )
    assert (fp_exist_err.value.status, fp_exist_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_a

    # Same key K1 with different payload (extra source_fingerprint) -> 409 IDEMPOTENCY_PAYLOAD_CONFLICT.
    with pytest.raises(PlatformError) as same_key_diff_payload:
        plan.referrals.bus.execute(
            _recv_cmd(ev_a, "direct-key-k1", extra={"source_fingerprint": "0" * 64}),
            LEAD,
        )
    assert (same_key_diff_payload.value.status, same_key_diff_payload.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_a

    # Direct RECEIVE with expected_version != 0 on missing and existing aggregates.
    with pytest.raises(PlatformError) as ver_missing:
        plan.referrals.bus.execute(_recv_cmd(ev_b, "direct-ver-miss", version=1), LEAD)
    assert (ver_missing.value.status, ver_missing.value.code) == (412, "STALE_AGGREGATE_VERSION")
    with pytest.raises(PlatformError) as ver_exist_mismatch:
        plan.referrals.bus.execute(_recv_cmd(ev_a, "direct-ver-exist", version=2), LEAD)
    assert (ver_exist_mismatch.value.status, ver_exist_mismatch.value.code) == (412, "STALE_AGGREGATE_VERSION")
    with pytest.raises(PlatformError) as ver_exist_match:
        plan.referrals.bus.execute(_recv_cmd(ev_a, "direct-ver-match", version=1), LEAD)
    assert (ver_exist_match.value.status, ver_exist_match.value.code) == (409, "AUDIT_REFERRAL_EXISTS")
    assert plan.store_snapshot() == snap_after_a

    # Direct ACCEPT command -> K3 replay returns v1 pending_triage and binds K3 -> close finding -> ACCEPT replay is live.
    acc_cmd = Command(
        f"m14.{ACCEPT}",
        "audit_service_referral",
        r1.aggregate_id,
        1,
        "direct-acc-k1",
        {
            "plan_id": str(PLAN_ID),
            "finding_id": plan.finding_id,
            "materiality_rationale": "直接匯流排核定",
        },
    )
    acc1 = plan.referrals.bus.execute(acc_cmd, LEAD)
    assert acc1.version == 2
    assert acc1.replayed is False
    assert acc1.response["referral"]["finding_status"]["finding_state"] == "open"

    snap_after_acc = plan.store_snapshot()
    k3_rep = plan.referrals.bus.execute(_recv_cmd(ev_a, "direct-key-k3"), LEAD)
    assert k3_rep.replayed is True
    assert k3_rep.version == 1
    assert k3_rep.response["referral"]["state"] == PENDING_TRIAGE
    with pytest.raises(PlatformError) as k3_b_err:
        plan.referrals.bus.execute(_recv_cmd(ev_b, "direct-key-k3"), LEAD)
    assert (k3_b_err.value.status, k3_b_err.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_acc

    plan.remediate("完成改善")
    plan.review("close")
    assert plan.referrals.read_referral(LEAD, r1.aggregate_id)["finding_status"]["finding_state"] == "closed"

    acc_bus_replay = plan.referrals.bus.execute(acc_cmd, LEAD)
    assert acc_bus_replay.replayed is True
    assert acc_bus_replay.version == 2
    assert acc_bus_replay.response["referral"]["finding_status"]["finding_state"] == "closed"
    assert acc_bus_replay.response["referral"]["finding_status"]["closed_at"] is not None

    acc_wrap_replay = plan.referrals.accept_referral(
        LEAD,
        r1.aggregate_id,
        plan_id=PLAN_ID,
        finding_id=plan.finding_id,
        materiality_rationale="直接匯流排核定",
        expected_version=1,
        idempotency_key="direct-acc-k1",
    )
    assert acc_wrap_replay.replayed is True
    assert acc_wrap_replay.response["referral"]["finding_status"]["finding_state"] == "closed"

    # Mixed entry points: receive_referral creates B with K4 -> bus.execute replays B with K5 -> wrapper rejects K5 on C.
    r_b = plan.referrals.receive_referral(
        LEAD, case_id=cid, source_event_id=ev_b.source_event_id, idempotency_key="mixed-key-k4",
    )
    assert r_b.replayed is False
    snap_after_b = plan.store_snapshot()
    r_b_k5 = plan.referrals.bus.execute(_recv_cmd(ev_b, "mixed-key-k5"), LEAD)
    assert r_b_k5.replayed is True
    assert r_b_k5.aggregate_id == r_b.aggregate_id
    with pytest.raises(PlatformError) as k5_c_err:
        plan.referrals.receive_referral(
            LEAD, case_id=cid, source_event_id=ev_c.source_event_id, idempotency_key="mixed-key-k5",
        )
    assert (k5_c_err.value.status, k5_c_err.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_b

    # Direct bus REJECT on restricted event keeps strict allowlist redaction on replay.
    restr_ev = _source_event(cid, source_event_id=str(uuid4()), reason_code="RESTRICTED_SRC_SECRET", restricted=True)
    src.events.append(restr_ev)
    restr_marker = "DIRECT_BUS_RESTRICTED_REJECT_MARKER"
    r_restr = plan.referrals.bus.execute(_recv_cmd(restr_ev, "direct-restr-k1"), LEAD)
    rej_cmd = Command(
        f"m14.{REJECT}",
        "audit_service_referral",
        r_restr.aggregate_id,
        1,
        "direct-rej-restr-1",
        {"rejection_reason": restr_marker},
    )
    rej1 = plan.referrals.bus.execute(rej_cmd, LEAD)
    rej2 = plan.referrals.bus.execute(rej_cmd, LEAD)
    assert rej1.replayed is False and rej2.replayed is True
    assert restr_marker not in str(rej1.response)
    assert restr_marker not in str(rej2.response)
    assert "RESTRICTED_SRC_SECRET" not in str(rej2.response)
    assert rej2.response["referral"]["neutral_status"] == "restricted_rejected"

    # Direct bus negative guards: disabled actor, service principal, unauthorized role, wrong aggregate_type, bad ver/key.
    snap_before_neg = plan.store_snapshot()
    for bad_actor, exp_code in (
        (replace(LEAD, enabled=False), "ACTOR_DISABLED"),
        (replace(LEAD, actor_type="service"), "AUDIT_STAFF_REQUIRED"),
        (AGENT, "AUTHORIZATION_DENIED"),
    ):
        with pytest.raises(PlatformError) as err:
            plan.referrals.bus.execute(_recv_cmd(ev_c, "direct-neg-auth"), bad_actor)
        assert (err.value.status, err.value.code) == (403, exp_code)

    with pytest.raises(PlatformError) as bad_agg:
        plan.referrals.bus.execute(
            Command(
                f"m14.{RECEIVE}",
                "wrong_aggregate",
                referral_id_for(LEAD.tenant_id, UUID(ev_c.source_event_id)),
                0,
                "direct-neg-agg1",
                {"case_id": cid, "source_event_id": ev_c.source_event_id},
            ),
            LEAD,
        )
    assert (bad_agg.value.status, bad_agg.value.code) == (422, "COMMAND_AGGREGATE_MISMATCH")

    for bad_ver in (True, -1):
        with pytest.raises(PlatformError) as bad_v_err:
            plan.referrals.bus.execute(_recv_cmd(ev_c, "direct-neg-ver1", version=bad_ver), LEAD)
        assert (bad_v_err.value.status, bad_v_err.value.code) == (422, "INVALID_EXPECTED_VERSION")

    with pytest.raises(PlatformError) as bad_k_err:
        plan.referrals.bus.execute(_recv_cmd(ev_c, "short"), LEAD)
    assert (bad_k_err.value.status, bad_k_err.value.code) == (428, "IDEMPOTENCY_KEY_REQUIRED")
    assert plan.store_snapshot() == snap_before_neg

    # Concurrent mixed intake (3 direct bus.execute + 3 wrapper receive_referral) -> 1 created, 5 replayed, all keys bound.
    race_ev = _source_event(cid, source_event_id=str(uuid4()), reason_code="mixed_race")
    src.events.append(race_ev)
    audits_before = len(plan.runtime.store.audits())
    barrier = threading.Barrier(6)
    race_results: list[tuple[int, object]] = []
    race_errors: list[BaseException] = []
    race_lock = threading.Lock()

    def _race_worker(idx: int) -> None:
        key = f"mixed-race-key-0{idx}"
        actor = LEAD if idx % 2 == 0 else REVIEWER
        barrier.wait()
        try:
            if idx < 3:
                res = plan.referrals.bus.execute(_recv_cmd(race_ev, key), actor)
            else:
                res = plan.referrals.receive_referral(
                    actor, case_id=cid, source_event_id=race_ev.source_event_id, idempotency_key=key,
                )
            with race_lock:
                race_results.append((idx, res))
        except BaseException as exc:  # pragma: no cover
            with race_lock:
                race_errors.append(exc)

    threads = [threading.Thread(target=_race_worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert race_errors == []
    assert len(race_results) == 6
    race_id = referral_id_for(LEAD.tenant_id, UUID(race_ev.source_event_id))
    assert all(res.aggregate_id == race_id for _, res in race_results)
    assert sum(1 for _, res in race_results if not res.replayed) == 1
    assert sum(1 for _, res in race_results if res.replayed) == 5
    assert len(list(plan.runtime.store.audits())[audits_before:]) == 1

    snap_after_race = plan.store_snapshot()
    for idx in range(6):
        key = f"mixed-race-key-0{idx}"
        actor = LEAD if idx % 2 == 0 else REVIEWER
        with pytest.raises(PlatformError) as bound_bus:
            plan.referrals.bus.execute(_recv_cmd(ev_c, key), actor)
        assert (bound_bus.value.status, bound_bus.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
        with pytest.raises(PlatformError) as bound_wrap:
            plan.referrals.receive_referral(
                actor, case_id=cid, source_event_id=ev_c.source_event_id, idempotency_key=key,
            )
        assert (bound_wrap.value.status, bound_wrap.value.code) == (409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_after_race


def test_inspect_treats_invalid_source_data_and_projection_502_as_pending_without_swallowing_403_404():
    cid = str(uuid4())
    valid_ev = _source_event(cid, source_event_id=str(uuid4()), reason_code="existing_valid_event")
    plan = ReferralPlan(ControlledSourcePort([valid_ev]))
    existing_ref = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=valid_ev.source_event_id,
        idempotency_key="invalid-src-exist-1",
    ).response["referral"]
    before = plan.store_snapshot()

    # Case A: M13ServiceCaseQueryAdapter + _BadM13Stub (exact Codex2 repro + related invalid fields).
    class _BadM13Stub:
        def __init__(self, data: dict):
            self._data = data

        def get_audit_referral_events(self, _ctx, _cid, *, correlation_id=None):
            return type("Resp", (), {"data": self._data})()

    dup_asset = str(uuid4())
    bad_payloads = [
        # Exact Codex2 repro: invalid occurred_at string.
        {"id": cid, "version": 2, "context": {"events": [{"action": "reopened", "occurred_at": "invalid", "restricted": False, "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "reopened", "occurred_at": "2026-12-27T08:05:00", "restricted": False, "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "reopened", "occurred_at": None, "restricted": False, "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "reopened", "occurred_at": "  ", "restricted": False, "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"id": "not-a-uuid", "action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "case_version": 0, "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "case_version": True, "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "case_version": 99, "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": "test", "evidence_asset_ids": ["not-a-uuid"]}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": "test", "evidence_asset_ids": [dup_asset, dup_asset]}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": "test", "evidence_asset_ids": "not-a-list"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": None}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": ""}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": "   "}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": 123}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": False, "reason_code": "x" * 201}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": "false", "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": [{"action": "escalated", "occurred_at": "2026-12-27T08:05:00Z", "restricted": 1, "reason_code": "test"}]}},
        {"id": cid, "version": 2, "context": {"events": ["not-a-dict"]}},
        {"id": cid, "version": 0, "context": {"events": []}},
        {"id": str(uuid4()), "version": 2, "context": {"events": []}},
        {"id": cid, "version": 2, "context": {"events": "not-a-list"}},
    ]
    for data in bad_payloads:
        plan.referrals.source = M13ServiceCaseQueryAdapter(_BadM13Stub(data))
        res = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert res["source_status"] == "pending_verification"
        assert res["no_finding_confirmed"] is False
        assert res["candidates"] is None
        assert res["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID"
        assert res["retryable"] is False
        assert [row["id"] for row in res["referrals"]] == [existing_ref["id"]]
        assert res["policy_status"] == "TBD"
        with pytest.raises(PlatformError) as recv_err:
            plan.referrals.receive_referral(
                DUAL_ROLE_LEAD,
                case_id=cid,
                source_event_id=str(uuid4()),
                idempotency_key=f"bad-src-{uuid4().hex[:8]}",
            )
        assert (recv_err.value.status, recv_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID")
    assert plan.store_snapshot() == before

    # Case B: ControlledSourcePort returning invalid ServiceReferralSourceEvent (bypasses adapter).
    bad_records = [
        _source_event(cid, occurred_at="invalid"),
        _source_event(cid, occurred_at="2026-12-27T08:05:00"),
        _source_event(cid, source_event_id="not-a-uuid"),
        _source_event(cid, action="created"),
        _source_event(cid, source_event_id_origin="unknown_origin"),
        _source_event(cid, source_event_id_origin="derived_query_shim"),
        _source_event(cid, case_version=0),
        _source_event(cid, case_version=True),  # type: ignore[arg-type]
        _source_event(cid, case_version=5, observed_case_version=2),
        _source_event(cid, restricted=False, reason_code=None),
        _source_event(cid, restricted=False, reason_code="   "),
        _source_event(cid, restricted=False, evidence_asset_ids=("not-a-uuid",)),
        _source_event(cid, restricted=False, evidence_asset_ids=(dup_asset, dup_asset)),
        _source_event(cid, restricted=False, evidence_asset_ids="not-a-seq"),  # type: ignore[arg-type]
    ]
    for bad_rec in bad_records:
        plan.referrals.source = ControlledSourcePort([bad_rec])  # type: ignore[list-item]
        res = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert res["source_status"] == "pending_verification"
        assert res["no_finding_confirmed"] is False
        assert res["candidates"] is None
        assert res["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID"
        assert res["retryable"] is False
        assert [row["id"] for row in res["referrals"]] == [existing_ref["id"]]
        assert res["policy_status"] == "TBD"

    # Also cover wrong case_id and non-ServiceReferralSourceEvent returned directly by a port.
    class _RawPort:
        def __init__(self, rows):
            self._rows = rows

        def list_case_events(self, _actor, _cid, *, correlation_id):
            return self._rows

        def get_source_event(self, _actor, _cid, _eid, *, correlation_id):
            return None

    for raw_rows in (
        (_source_event("not-a-uuid"),),
        (_source_event(str(uuid4())),),
        ("not-a-source-event",),
        "not-a-sequence",
    ):
        plan.referrals.source = _RawPort(raw_rows)  # type: ignore[assignment]
        res = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert res["source_status"] == "pending_verification"
        assert res["no_finding_confirmed"] is False
        assert res["candidates"] is None
        assert res["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID"
        assert res["retryable"] is False
        assert [row["id"] for row in res["referrals"]] == [existing_ref["id"]]
        assert res["policy_status"] == "TBD"
    assert plan.store_snapshot() == before

    # Case C: 403 / 404 still propagate through both M13ServiceCaseQueryAdapter and ControlledSourcePort.
    class _ErrM13Stub:
        def __init__(self, exc: BaseException):
            self._exc = exc

        def get_audit_referral_events(self, _ctx, _cid, *, correlation_id=None):
            raise self._exc

    for exc, expected in (
        (ForbiddenError("forbidden"), (403, "AUDIT_SERVICE_SOURCE_FORBIDDEN")),
        (NotFoundError("not found"), (404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND")),
    ):
        plan.referrals.source = M13ServiceCaseQueryAdapter(_ErrM13Stub(exc))
        with pytest.raises(PlatformError) as raised:
            plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert (raised.value.status, raised.value.code) == expected

    wrong_tenant_data = {"id": cid, "tenant_id": str(uuid4()), "version": 2, "context": {"events": []}}
    plan.referrals.source = M13ServiceCaseQueryAdapter(_BadM13Stub(wrong_tenant_data))
    with pytest.raises(PlatformError) as tenant_raised:
        plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert (tenant_raised.value.status, tenant_raised.value.code) == (403, "AUDIT_TENANT_MISMATCH")

    for err in (
        PlatformError(403, "AUDIT_SERVICE_SOURCE_FORBIDDEN"),
        PlatformError(404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND"),
    ):
        ctrl = ControlledSourcePort([])
        ctrl.error = err
        plan.referrals.source = ctrl
        with pytest.raises(PlatformError) as raised:
            plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert (raised.value.status, raised.value.code) == (err.status, err.code)

    assert plan.store_snapshot() == before


# ---- 15. Round 4 regressions for Codex2 Round 3 review findings ------------


def test_duplicate_source_event_id_in_batch_rejects_conflicts_and_deduplicates_exact_matches():
    cid = str(uuid4())
    valid_ev = _source_event(cid, source_event_id=str(uuid4()), reason_code="existing_valid_event")
    plan = ReferralPlan(ControlledSourcePort([valid_ev]))
    existing_ref = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=valid_ev.source_event_id,
        idempotency_key="dup-batch-exist-1",
    ).response["referral"]
    before = plan.store_snapshot()

    class _Stub:
        def __init__(self, events):
            self._events = events

        def get_audit_referral_events(self, _ctx, case_id, *, correlation_id=None):
            return type("Resp", (), {
                "data": {
                    "id": case_id,
                    "tenant_id": str(DUAL_ROLE_LEAD.tenant_id),
                    "version": 3,
                    "context": {"events": self._events},
                },
            })()

    def _base_row(event_id: str | None = None) -> dict:
        return {
            "id": event_id or str(uuid4()),
            "action": "escalated",
            "occurred_at": "2026-12-27T08:05:00Z",
            "actor_id": str(DUAL_ROLE_LEAD.actor_id),
            "restricted": False,
            "reason_code": "synthetic",
            "target_queue": "compliance",
        }

    # Conflicting duplicate explicit event IDs through M13ServiceCaseQueryAdapter.
    conflict_builders = [
        ("reason_diff", lambda r: [r, dict(r, reason_code="different")]),
        ("reason_diff_reverse", lambda r: [dict(r, reason_code="different"), r]),
        ("restricted_diff", lambda r: [r, dict(r, restricted=True)]),
        ("restricted_diff_reverse", lambda r: [dict(r, restricted=True), r]),
        ("action_diff", lambda r: [r, dict(r, action="reopened")]),
        ("occurred_at_diff", lambda r: [r, dict(r, occurred_at="2026-12-27T08:06:00Z")]),
        ("case_version_none_vs_2", lambda r: [r, dict(r, case_version=2)]),
        ("case_version_2_vs_3", lambda r: [dict(r, case_version=2), dict(r, case_version=3)]),
        ("evidence_diff", lambda r: [r, dict(r, evidence_asset_ids=[str(uuid4())])]),
        ("target_queue_diff", lambda r: [r, dict(r, target_queue="fraud")]),
        ("uuid_case_collision", lambda r: [r, dict(r, id=r["id"].upper(), reason_code="different")]),
        (
            "non_eligible_id_collision",
            lambda r: [
                {
                    "id": r["id"],
                    "action": "started",
                    "occurred_at": "2026-12-27T08:00:00Z",
                    "actor_id": str(DUAL_ROLE_LEAD.actor_id),
                    "restricted": False,
                    "reason_code": "case_opened",
                },
                r,
            ],
        ),
    ]
    for label, builder in conflict_builders:
        row = _base_row()
        eid = row["id"]
        plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub(builder(row)))
        res = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert res["source_status"] == "pending_verification", label
        assert res["no_finding_confirmed"] is False, label
        assert res["candidates"] is None, label
        assert res["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID", label
        assert res["retryable"] is False, label
        assert [item["id"] for item in res["referrals"]] == [existing_ref["id"]], label
        if "restricted_diff" in label:
            assert "synthetic" not in str(res), label
        with pytest.raises(PlatformError) as recv_err:
            plan.referrals.receive_referral(
                DUAL_ROLE_LEAD,
                case_id=cid,
                source_event_id=eid,
                idempotency_key=f"dup-conf-{uuid4().hex[:8]}",
            )
        assert (recv_err.value.status, recv_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), label
    assert plan.store_snapshot() == before

    # Direct ServiceReferralSourcePort duplicate conflict & exact dedup.
    ev1 = _source_event(cid, source_event_id=str(uuid4()), reason_code="synthetic")
    for dup_events in (
        [ev1, replace(ev1, reason_code="different")],
        [ev1, replace(ev1, restricted=True)],
    ):
        plan.referrals.source = ControlledSourcePort(dup_events)
        res = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert res["source_status"] == "pending_verification"
        assert res["no_finding_confirmed"] is False
        assert res["candidates"] is None
        assert res["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID"
        assert res["retryable"] is False
        assert [item["id"] for item in res["referrals"]] == [existing_ref["id"]]

    plan.referrals.source = ControlledSourcePort([ev1, ev1])
    ok_direct = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert ok_direct["source_status"] == "available"
    assert len(ok_direct["candidates"]) == 1
    assert ok_direct["candidates"][0]["source_event_id"] == ev1.source_event_id
    assert plan.store_snapshot() == before

    # Exact identical duplicate rows through adapter deduplicate cleanly and can be received.
    row_exact = _base_row()
    plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub([row_exact, dict(row_exact)]))
    insp_exact = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert insp_exact["source_status"] == "available"
    assert len(insp_exact["candidates"]) == 1
    assert insp_exact["candidates"][0]["source_event_id"] == row_exact["id"]
    assert insp_exact["candidates"][0]["reason_code"] == "synthetic"
    recv_exact = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=row_exact["id"],
        idempotency_key="dup-exact-recv-1",
    )
    assert recv_exact.replayed is False
    assert recv_exact.version == 1
    assert recv_exact.response["referral"]["source"]["reason_code"] == "synthetic"
    recv_exact_rep = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=row_exact["id"],
        idempotency_key="dup-exact-recv-1",
    )
    assert recv_exact_rep.replayed is True

    # Equivalent UTC timestamp representation deduplicates to a single UTC Z candidate.
    eid_utc = str(uuid4())
    row_utc = _base_row(eid_utc)
    plan.referrals.source = M13ServiceCaseQueryAdapter(
        _Stub([row_utc, dict(row_utc, occurred_at="2026-12-27T16:05:00+08:00")])
    )
    insp_utc = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert insp_utc["source_status"] == "available"
    assert len(insp_utc["candidates"]) == 1
    assert insp_utc["candidates"][0]["occurred_at"] == "2026-12-27T08:05:00Z"

    # Duplicate identical restricted rows deduplicate and stay neutral.
    eid_restr = str(uuid4())
    row_restr = dict(_base_row(eid_restr), restricted=True, reason_code="restricted_dup_secret")
    plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub([row_restr, dict(row_restr)]))
    insp_restr = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert insp_restr["source_status"] == "available"
    assert len(insp_restr["candidates"]) == 1
    assert insp_restr["candidates"][0]["restricted"] is True
    assert insp_restr["candidates"][0]["reason_code"] is None
    assert "restricted_dup_secret" not in str(insp_restr)
    assert "synthetic" not in str(insp_restr["candidates"])
    recv_restr = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=eid_restr,
        idempotency_key="dup-restr-recv-1",
    )
    assert recv_restr.version == 1
    assert recv_restr.response["referral"]["visibility"] == "restricted_neutral"
    assert "restricted_dup_secret" not in str(recv_restr.response)

    # Missing IDs cannot be reconstructed from timestamps or list order.
    missing = {k: v for k, v in _base_row().items() if k != "id"}
    plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub([missing, dict(missing)]))
    pending = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert pending["source_status"] == "pending_verification" and pending["candidates"] is None


def test_missing_restricted_flag_is_pending_and_rejected_while_explicit_bools_succeed():
    cid = str(uuid4())
    valid_ev = _source_event(cid, source_event_id=str(uuid4()), reason_code="existing_valid_event")
    plan = ReferralPlan(ControlledSourcePort([valid_ev]))
    existing_ref = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=valid_ev.source_event_id,
        idempotency_key="restr-flag-exist-1",
    ).response["referral"]
    before = plan.store_snapshot()

    class _Stub:
        def __init__(self, events):
            self._events = events

        def get_audit_referral_events(self, _ctx, case_id, *, correlation_id=None):
            return type("Resp", (), {
                "data": {
                    "id": case_id,
                    "tenant_id": str(DUAL_ROLE_LEAD.tenant_id),
                    "version": 3,
                    "context": {"events": self._events},
                },
            })()

    def _row(event_id: str) -> dict:
        return {
            "id": event_id,
            "action": "escalated",
            "occurred_at": "2026-12-27T08:05:00Z",
            "actor_id": str(DUAL_ROLE_LEAD.actor_id),
            "restricted": False,
            "reason_code": "synthetic",
            "target_queue": "compliance",
        }

    # Exact Codex2 probe: missing "restricted" key, plus explicit None.
    for label, row in (
        ("missing", {k: v for k, v in _row(str(uuid4())).items() if k != "restricted"}),
        ("none", dict(_row(str(uuid4())), restricted=None)),
    ):
        plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub([row]))
        res = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert res["source_status"] == "pending_verification", label
        assert res["no_finding_confirmed"] is False, label
        assert res["candidates"] is None, label
        assert res["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID", label
        assert res["retryable"] is False, label
        assert [item["id"] for item in res["referrals"]] == [existing_ref["id"]], label
        assert "synthetic" not in str(res), label
        with pytest.raises(PlatformError) as recv_err:
            plan.referrals.receive_referral(
                DUAL_ROLE_LEAD,
                case_id=cid,
                source_event_id=row["id"],
                idempotency_key=f"restr-miss-{uuid4().hex[:8]}",
            )
        assert (recv_err.value.status, recv_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), label
    assert plan.store_snapshot() == before

    # Explicit restricted=False positive case.
    eid_false = str(uuid4())
    plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub([dict(_row(eid_false), restricted=False)]))
    insp_false = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert insp_false["source_status"] == "available"
    assert insp_false["candidates"][0]["restricted"] is False
    assert insp_false["candidates"][0]["reason_code"] == "synthetic"
    recv_false = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=eid_false,
        idempotency_key="restr-explicit-f1",
    )
    assert recv_false.version == 1
    assert recv_false.response["referral"]["source"]["reason_code"] == "synthetic"

    # Explicit restricted=True positive case.
    eid_true = str(uuid4())
    plan.referrals.source = M13ServiceCaseQueryAdapter(
        _Stub([dict(_row(eid_true), restricted=True, reason_code="restricted_explicit_secret")])
    )
    insp_true = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert insp_true["source_status"] == "available"
    assert insp_true["candidates"][0]["restricted"] is True
    assert insp_true["candidates"][0]["reason_code"] is None
    assert "restricted_explicit_secret" not in str(insp_true)
    assert "synthetic" not in str(insp_true["candidates"])
    recv_true = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=eid_true,
        idempotency_key="restr-explicit-t1",
    )
    assert recv_true.version == 1
    assert recv_true.response["referral"]["visibility"] == "restricted_neutral"
    assert "restricted_explicit_secret" not in str(recv_true.response)


def test_invalid_action_origin_types_and_utc_overflow_handled_at_source_boundaries():
    cid = str(uuid4())
    valid_ev = _source_event(cid, source_event_id=str(uuid4()), reason_code="existing_valid_event")
    plan = ReferralPlan(ControlledSourcePort([valid_ev]))
    existing_ref = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=valid_ev.source_event_id,
        idempotency_key="boundary-exist-01",
    ).response["referral"]
    before = plan.store_snapshot()

    class _Stub:
        def __init__(self, data: dict):
            self._data = data

        def get_audit_referral_events(self, _ctx, _cid, *, correlation_id=None):
            return type("Resp", (), {"data": self._data})()

    def _row(event_id: str | None = None, **overrides) -> dict:
        base = {
            "id": event_id or str(uuid4()),
            "action": "escalated",
            "occurred_at": "2026-12-27T08:05:00Z",
            "actor_id": str(DUAL_ROLE_LEAD.actor_id),
            "restricted": False,
            "reason_code": "synthetic",
            "target_queue": "compliance",
        }
        base.update(overrides)
        return base

    def _data(events: list[dict], *, tenant_id=None) -> dict:
        return {
            "id": cid,
            "tenant_id": str(DUAL_ROLE_LEAD.tenant_id) if tenant_id is None else tenant_id,
            "version": 3,
            "context": {"events": events},
        }

    # Adapter boundary invalid action / actor_id / target_queue / tenant_id / UTC overflow cases.
    missing_action_row = _row()
    missing_action_row.pop("action")
    adapter_cases = [
        ("action_list", _data([_row(action=[])])),
        ("action_dict", _data([_row(action={})])),
        ("action_null", _data([_row(action=None)])),
        ("action_missing", _data([missing_action_row])),
        ("action_empty", _data([_row(action="")])),
        ("action_blank", _data([_row(action="   ")])),
        ("action_int", _data([_row(action=123)])),
        ("action_bool", _data([_row(action=True)])),
        ("occurred_at_min_overflow", _data([_row(occurred_at="0001-01-01T00:00:00+08:00")])),
        ("occurred_at_max_overflow", _data([_row(occurred_at="9999-12-31T23:59:59-08:00")])),
        ("actor_id_list", _data([_row(actor_id=[])])),
        ("actor_id_int", _data([_row(actor_id=123)])),
        ("target_queue_list", _data([_row(target_queue=[])])),
        ("tenant_id_list", _data([], tenant_id=[])),
    ]
    for label, payload in adapter_cases:
        plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub(payload))
        res = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert res["source_status"] == "pending_verification", label
        assert res["no_finding_confirmed"] is False, label
        assert res["candidates"] is None, label
        assert res["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID", label
        assert res["retryable"] is False, label
        assert [item["id"] for item in res["referrals"]] == [existing_ref["id"]], label
        with pytest.raises(PlatformError) as recv_err:
            plan.referrals.receive_referral(
                DUAL_ROLE_LEAD,
                case_id=cid,
                source_event_id=str(uuid4()),
                idempotency_key=f"bad-adp-{uuid4().hex[:8]}",
            )
        assert (recv_err.value.status, recv_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), label
    assert plan.store_snapshot() == before

    # Direct source port boundary invalid action / source_event_id_origin / UTC overflow / restricted / target_queue.
    direct_cases = [
        ("action_list", _source_event(cid, action=[])),  # type: ignore[arg-type]
        ("action_dict", _source_event(cid, action={})),  # type: ignore[arg-type]
        ("action_null", _source_event(cid, action=None)),  # type: ignore[arg-type]
        ("action_int", _source_event(cid, action=123)),  # type: ignore[arg-type]
        ("origin_list", _source_event(cid, source_event_id_origin=[])),  # type: ignore[arg-type]
        ("origin_dict", _source_event(cid, source_event_id_origin={})),  # type: ignore[arg-type]
        ("origin_null", _source_event(cid, source_event_id_origin=None)),  # type: ignore[arg-type]
        ("occurred_at_min_overflow", _source_event(cid, occurred_at="0001-01-01T00:00:00+08:00")),
        ("occurred_at_max_overflow", _source_event(cid, occurred_at="9999-12-31T23:59:59-08:00")),
        ("restricted_none", _source_event(cid, restricted=None)),  # type: ignore[arg-type]
        ("target_queue_list", replace(_source_event(cid), target_queue=[])),  # type: ignore[arg-type]
    ]
    for label, bad_rec in direct_cases:
        plan.referrals.source = ControlledSourcePort([bad_rec])
        res = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert res["source_status"] == "pending_verification", label
        assert res["no_finding_confirmed"] is False, label
        assert res["candidates"] is None, label
        assert res["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID", label
        assert res["retryable"] is False, label
        assert [item["id"] for item in res["referrals"]] == [existing_ref["id"]], label
        with pytest.raises(PlatformError) as recv_err:
            plan.referrals.receive_referral(
                DUAL_ROLE_LEAD,
                case_id=cid,
                source_event_id=bad_rec.source_event_id,
                idempotency_key=f"bad-dir-{uuid4().hex[:8]}",
            )
        assert (recv_err.value.status, recv_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), label
    assert plan.store_snapshot() == before

    # Direct bus claimed source UTC overflow -> 422 AUDIT_INVALID_REQUEST, zero writes.
    claim_eid = uuid4()
    with pytest.raises(PlatformError) as claim_err:
        plan.referrals.bus.execute(
            Command(
                f"m14.{RECEIVE}",
                "audit_service_referral",
                referral_id_for(DUAL_ROLE_LEAD.tenant_id, claim_eid),
                0,
                "bad-claim-utc-01",
                {
                    "case_id": cid,
                    "source_event_id": str(claim_eid),
                    "source": {
                        "case_id": cid,
                        "case_version": 2,
                        "source_event_id": str(claim_eid),
                        "source_event_id_origin": "m13_event_id",
                        "action": "escalated",
                        "reason_code": "synthetic",
                        "occurred_at": "0001-01-01T00:00:00+08:00",
                        "evidence_asset_ids": [],
                        "restricted": False,
                    },
                },
            ),
            DUAL_ROLE_LEAD,
        )
    assert (claim_err.value.status, claim_err.value.code) == (422, "AUDIT_INVALID_REQUEST")
    assert plan.store_snapshot() == before

    # Valid non-target actions are still skipped cleanly.
    non_target_rows = [
        _row(action="started", reason_code="case_opened"),
        _row(action="met", reason_code="resolved_for_customer"),
        _row(action="breached", reason_code="sla_breached"),
    ]
    plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub(_data(non_target_rows)))
    insp_skip = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert insp_skip["source_status"] == "available"
    assert insp_skip["candidates"] == []
    assert insp_skip["no_finding_confirmed"] is False
    with pytest.raises(PlatformError) as not_found_err:
        plan.referrals.receive_referral(
            DUAL_ROLE_LEAD,
            case_id=cid,
            source_event_id=non_target_rows[0]["id"],
            idempotency_key="skip-non-target-1",
        )
    assert (not_found_err.value.status, not_found_err.value.code) == (404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND")

    target_row = _row()
    plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub(_data([non_target_rows[0], target_row])))
    insp_mix = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert insp_mix["source_status"] == "available"
    assert len(insp_mix["candidates"]) == 1
    assert insp_mix["candidates"][0]["source_event_id"] == target_row["id"]
    recv_mix = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=target_row["id"],
        idempotency_key="skip-mix-target-1",
    )
    assert recv_mix.version == 1

    # 403 / 404 still propagate through both adapter and direct source port.
    class _ErrStub:
        def __init__(self, exc: BaseException):
            self._exc = exc

        def get_audit_referral_events(self, _ctx, _cid, *, correlation_id=None):
            raise self._exc

    for exc, expected in (
        (ForbiddenError("forbidden"), (403, "AUDIT_SERVICE_SOURCE_FORBIDDEN")),
        (NotFoundError("not found"), (404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND")),
    ):
        plan.referrals.source = M13ServiceCaseQueryAdapter(_ErrStub(exc))
        with pytest.raises(PlatformError) as raised:
            plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert (raised.value.status, raised.value.code) == expected

    plan.referrals.source = M13ServiceCaseQueryAdapter(_Stub(_data([], tenant_id=str(uuid4()))))
    with pytest.raises(PlatformError) as mismatch:
        plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert (mismatch.value.status, mismatch.value.code) == (403, "AUDIT_TENANT_MISMATCH")

    for err in (
        PlatformError(403, "AUDIT_SERVICE_SOURCE_FORBIDDEN"),
        PlatformError(404, "AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND"),
    ):
        ctrl = ControlledSourcePort([])
        ctrl.error = err
        plan.referrals.source = ctrl
        with pytest.raises(PlatformError) as raised:
            plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert (raised.value.status, raised.value.code) == (err.status, err.code)


# ---- 16. Round 5 regressions for Codex2 Round 4 review findings ------------


def test_direct_source_port_receive_and_replay_reject_batch_conflicts_and_allow_exact_duplicates():
    cid = str(uuid4())
    marker = "SYNTHETIC_MARKER"

    def _recv_cmd(event_id: str, key: str) -> Command:
        eid = UUID(event_id)
        return Command(
            f"m14.{RECEIVE}",
            "audit_service_referral",
            referral_id_for(DUAL_ROLE_LEAD.tenant_id, eid),
            0,
            key,
            {"case_id": cid, "source_event_id": event_id},
        )

    ev = _source_event(
        cid,
        case_version=2,
        source_event_id=str(uuid4()),
        action="escalated",
        reason_code=marker,
        occurred_at="2026-12-27T08:05:00Z",
        restricted=False,
        target_queue="compliance",
    )

    # Exact Codex2 probe: inspect returns pending_verification, then receive/bus MUST also reject 502.
    probe_plan = ReferralPlan(ControlledSourcePort([ev, replace(ev, restricted=True)]))
    baseline_ev = _source_event(cid, source_event_id=str(uuid4()), reason_code="existing_valid_event")
    probe_plan.referrals.source = ControlledSourcePort([baseline_ev])
    probe_existing = probe_plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=baseline_ev.source_event_id,
        idempotency_key="r5-probe-exist-1",
    ).response["referral"]
    probe_before = probe_plan.store_snapshot()

    probe_plan.referrals.source = ControlledSourcePort([ev, replace(ev, restricted=True)])
    insp = probe_plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert insp["source_status"] == "pending_verification"
    assert insp["no_finding_confirmed"] is False
    assert insp["candidates"] is None
    assert insp["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID"
    assert insp["retryable"] is False
    assert [item["id"] for item in insp["referrals"]] == [probe_existing["id"]]
    assert marker not in str(insp)

    with pytest.raises(PlatformError) as wrap_err:
        probe_plan.referrals.receive_referral(
            DUAL_ROLE_LEAD,
            case_id=cid,
            source_event_id=ev.source_event_id,
            idempotency_key="r5-probe-wrap-01",
        )
    assert (wrap_err.value.status, wrap_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID")
    assert marker not in str(wrap_err.value)

    with pytest.raises(PlatformError) as bus_err:
        probe_plan.referrals.bus.execute(_recv_cmd(ev.source_event_id, "r5-probe-bus-01"), DUAL_ROLE_LEAD)
    assert (bus_err.value.status, bus_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID")
    assert marker not in str(bus_err.value)
    assert probe_plan.store_snapshot() == probe_before

    # Direct receive WITHOUT prior inspect_case_referrals (no inspect/cache dependency).
    fresh_plan = ReferralPlan(ControlledSourcePort([ev, replace(ev, restricted=True)]))
    fresh_before = fresh_plan.store_snapshot()
    with pytest.raises(PlatformError) as fresh_wrap_err:
        fresh_plan.referrals.receive_referral(
            DUAL_ROLE_LEAD,
            case_id=cid,
            source_event_id=ev.source_event_id,
            idempotency_key="r5-fresh-wrap-01",
        )
    assert (fresh_wrap_err.value.status, fresh_wrap_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID")
    assert marker not in str(fresh_wrap_err.value)
    with pytest.raises(PlatformError) as fresh_bus_err:
        fresh_plan.referrals.bus.execute(_recv_cmd(ev.source_event_id, "r5-fresh-bus-01"), DUAL_ROLE_LEAD)
    assert (fresh_bus_err.value.status, fresh_bus_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID")
    assert marker not in str(fresh_bus_err.value)
    assert fresh_plan.store_snapshot() == fresh_before

    # Conflict variants (forward and reverse) via both receive_referral and direct bus.execute.
    conflict_batches = [
        ("restricted_reverse", [replace(ev, restricted=True), ev]),
        ("reason_diff", [ev, replace(ev, reason_code="different")]),
        ("reason_diff_reverse", [replace(ev, reason_code="different"), ev]),
        ("target_queue_diff", [ev, replace(ev, target_queue="fraud")]),
        ("target_queue_diff_reverse", [replace(ev, target_queue="fraud"), ev]),
        ("action_diff", [ev, replace(ev, action="reopened")]),
        ("occurred_at_diff", [ev, replace(ev, occurred_at="2026-12-27T08:06:00Z")]),
        ("case_version_diff", [ev, replace(ev, case_version=3)]),
        ("evidence_diff", [ev, replace(ev, evidence_asset_ids=(str(uuid4()),))]),
        ("uuid_case_collision", [ev, replace(ev, source_event_id=ev.source_event_id.upper(), reason_code="different")]),
    ]
    for label, batch in conflict_batches:
        probe_plan.referrals.source = ControlledSourcePort(batch)
        with pytest.raises(PlatformError) as w_err:
            probe_plan.referrals.receive_referral(
                DUAL_ROLE_LEAD,
                case_id=cid,
                source_event_id=ev.source_event_id,
                idempotency_key=f"r5-cw-{uuid4().hex[:8]}",
            )
        assert (w_err.value.status, w_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), label
        assert marker not in str(w_err.value), label
        with pytest.raises(PlatformError) as b_err:
            probe_plan.referrals.bus.execute(_recv_cmd(ev.source_event_id, f"r5-cb-{uuid4().hex[:8]}"), DUAL_ROLE_LEAD)
        assert (b_err.value.status, b_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), label
        assert marker not in str(b_err.value), label
    assert probe_plan.store_snapshot() == probe_before

    # Replay conflict on direct source port (same key K1 and new key K2, wrapper and direct bus).
    ev_ok = _source_event(
        cid,
        case_version=2,
        source_event_id=str(uuid4()),
        reason_code=marker,
        target_queue="compliance",
    )
    replay_port = ControlledSourcePort([ev_ok])
    probe_plan.referrals.source = replay_port
    created = probe_plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=ev_ok.source_event_id,
        idempotency_key="r5-replay-k1",
    )
    assert created.version == 1
    assert created.replayed is False
    snap_after_ok = probe_plan.store_snapshot()

    for label, bad_batch in (
        ("restricted_fwd", [ev_ok, replace(ev_ok, restricted=True)]),
        ("restricted_rev", [replace(ev_ok, restricted=True), ev_ok]),
        ("reason_diff", [ev_ok, replace(ev_ok, reason_code="different")]),
    ):
        replay_port.events = bad_batch
        for key_label, key in (("k1", "r5-replay-k1"), ("k2", "r5-replay-k2")):
            with pytest.raises(PlatformError) as rw_err:
                probe_plan.referrals.receive_referral(
                    DUAL_ROLE_LEAD,
                    case_id=cid,
                    source_event_id=ev_ok.source_event_id,
                    idempotency_key=key,
                )
            assert (rw_err.value.status, rw_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), f"{label}-{key_label}-w"
            assert marker not in str(rw_err.value), f"{label}-{key_label}-w"
            with pytest.raises(PlatformError) as rb_err:
                probe_plan.referrals.bus.execute(_recv_cmd(ev_ok.source_event_id, key), DUAL_ROLE_LEAD)
            assert (rb_err.value.status, rb_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), f"{label}-{key_label}-b"
            assert marker not in str(rb_err.value), f"{label}-{key_label}-b"
    assert probe_plan.store_snapshot() == snap_after_ok

    # K2 was NOT bound during failed replay conflict checks; restoring [ev_ok] allows clean replay with K2.
    replay_port.events = [ev_ok]
    rep_k2 = probe_plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=ev_ok.source_event_id,
        idempotency_key="r5-replay-k2",
    )
    assert rep_k2.replayed is True
    assert rep_k2.version == 1

    # Exact duplicate positive cases on direct source port.
    ev_dup = _source_event(cid, source_event_id=str(uuid4()), reason_code="dup_ok_reason", target_queue="compliance")
    probe_plan.referrals.source = ControlledSourcePort([ev_dup, ev_dup])
    dup_insp = probe_plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert dup_insp["source_status"] == "available"
    assert len(dup_insp["candidates"]) == 1
    dup_r1 = probe_plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=cid, source_event_id=ev_dup.source_event_id, idempotency_key="r5-dup-ok-k1",
    )
    assert dup_r1.version == 1 and dup_r1.replayed is False
    assert probe_plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=cid, source_event_id=ev_dup.source_event_id, idempotency_key="r5-dup-ok-k1",
    ).replayed is True
    assert probe_plan.referrals.bus.execute(_recv_cmd(ev_dup.source_event_id, "r5-dup-ok-k2"), DUAL_ROLE_LEAD).replayed is True

    # UTC-equivalent duplicates deduplicate and preserve UTC Z.
    ev_tz = _source_event(
        cid,
        source_event_id=str(uuid4()),
        reason_code="tz_ok_reason",
        occurred_at="2026-12-27T08:05:00Z",
    )
    probe_plan.referrals.source = ControlledSourcePort([ev_tz, replace(ev_tz, occurred_at="2026-12-27T16:05:00+08:00")])
    tz_r1 = probe_plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=cid, source_event_id=ev_tz.source_event_id, idempotency_key="r5-tz-ok-k1",
    )
    assert tz_r1.version == 1
    assert tz_r1.response["referral"]["source"]["occurred_at"] == "2026-12-27T08:05:00Z"
    assert probe_plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=cid, source_event_id=ev_tz.source_event_id, idempotency_key="r5-tz-ok-k1",
    ).replayed is True

    # Restricted duplicates sanitize to neutral and deduplicate cleanly without leaking secrets.
    ev_restr = _source_event(
        cid,
        source_event_id=str(uuid4()),
        reason_code="FIRST_SECRET",
        restricted=True,
        target_queue="compliance",
    )
    probe_plan.referrals.source = ControlledSourcePort([ev_restr, replace(ev_restr, reason_code="OTHER_SECRET")])
    restr_r1 = probe_plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=cid, source_event_id=ev_restr.source_event_id, idempotency_key="r5-restr-ok-k1",
    )
    assert restr_r1.version == 1
    assert restr_r1.response["referral"]["visibility"] == "restricted_neutral"
    assert restr_r1.response["referral"]["source"]["reason_code"] is None
    assert "FIRST_SECRET" not in str(restr_r1.response)
    assert "OTHER_SECRET" not in str(restr_r1.response)
    assert probe_plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=cid, source_event_id=ev_restr.source_event_id, idempotency_key="r5-restr-ok-k1",
    ).replayed is True


def test_dto_omitted_restricted_flag_is_pending_and_rejected_while_explicit_bools_succeed():
    cid = str(uuid4())
    marker = "SYNTHETIC_MARKER"
    valid_ev = _source_event(cid, source_event_id=str(uuid4()), reason_code="existing_valid_event")
    plan = ReferralPlan(ControlledSourcePort([valid_ev]))
    existing_ref = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD,
        case_id=cid,
        source_event_id=valid_ev.source_event_id,
        idempotency_key="r5-dto-exist-1",
    ).response["referral"]
    before = plan.store_snapshot()

    def _recv_cmd(event_id: str, key: str) -> Command:
        eid = UUID(event_id)
        return Command(
            f"m14.{RECEIVE}",
            "audit_service_referral",
            referral_id_for(DUAL_ROLE_LEAD.tenant_id, eid),
            0,
            key,
            {"case_id": cid, "source_event_id": event_id},
        )

    # Exact Codex2 probe: omit restricted on ServiceReferralSourceEvent DTO.
    eid_omitted = str(uuid4())
    ev_omitted = ServiceReferralSourceEvent(cid, 2, eid_omitted, "escalated", marker, "2026-12-27T08:05:00Z")
    assert ev_omitted.restricted is None

    plan.referrals.source = ControlledSourcePort([ev_omitted])
    insp = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    assert insp["source_status"] == "pending_verification"
    assert insp["no_finding_confirmed"] is False
    assert insp["candidates"] is None
    assert insp["error_code"] == "AUDIT_SERVICE_SOURCE_INVALID"
    assert insp["retryable"] is False
    assert [item["id"] for item in insp["referrals"]] == [existing_ref["id"]]
    assert marker not in str(insp)

    with pytest.raises(PlatformError) as w_err:
        plan.referrals.receive_referral(
            DUAL_ROLE_LEAD, case_id=cid, source_event_id=eid_omitted, idempotency_key="r5-dto-omit-w1",
        )
    assert (w_err.value.status, w_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID")
    assert marker not in str(w_err.value)
    with pytest.raises(PlatformError) as b_err:
        plan.referrals.bus.execute(_recv_cmd(eid_omitted, "r5-dto-omit-b1"), DUAL_ROLE_LEAD)
    assert (b_err.value.status, b_err.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID")
    assert marker not in str(b_err.value)
    assert plan.store_snapshot() == before

    # Explicit restricted=False positive cases (keyword and positional).
    for label, eid_f, ev_f in (
        (
            "kw_false",
            eid_fk := str(uuid4()),
            ServiceReferralSourceEvent(cid, 2, eid_fk, "escalated", marker, "2026-12-27T08:05:00Z", restricted=False),
        ),
        (
            "pos_false",
            eid_fp := str(uuid4()),
            ServiceReferralSourceEvent(cid, 2, eid_fp, "escalated", marker, "2026-12-27T08:05:00Z", (), False),
        ),
    ):
        plan.referrals.source = ControlledSourcePort([ev_f])
        insp_f = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert insp_f["source_status"] == "available", label
        assert insp_f["candidates"][0]["restricted"] is False, label
        assert insp_f["candidates"][0]["reason_code"] == marker, label
        recv_f = plan.referrals.receive_referral(
            DUAL_ROLE_LEAD, case_id=cid, source_event_id=eid_f, idempotency_key=f"r5-dto-{label}",
        )
        assert recv_f.version == 1, label
        assert recv_f.response["referral"]["source"]["restricted"] is False, label
        assert recv_f.response["referral"]["source"]["reason_code"] == marker, label

        # Replaying against an omitted-restricted DTO MUST reject 502 with zero mutation.
        snap_f = plan.store_snapshot()
        plan.referrals.source = ControlledSourcePort(
            [ServiceReferralSourceEvent(cid, 2, eid_f, "escalated", marker, "2026-12-27T08:05:00Z")]
        )
        for key in (f"r5-dto-{label}", f"r5-dto-new-{label}"):
            with pytest.raises(PlatformError) as rep_w:
                plan.referrals.receive_referral(
                    DUAL_ROLE_LEAD, case_id=cid, source_event_id=eid_f, idempotency_key=key,
                )
            assert (rep_w.value.status, rep_w.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), label
            assert marker not in str(rep_w.value), label
            with pytest.raises(PlatformError) as rep_b:
                plan.referrals.bus.execute(_recv_cmd(eid_f, key), DUAL_ROLE_LEAD)
            assert (rep_b.value.status, rep_b.value.code) == (502, "AUDIT_SERVICE_SOURCE_INVALID"), label
            assert marker not in str(rep_b.value), label
        assert plan.store_snapshot() == snap_f

    # Explicit restricted=True positive cases (keyword and positional).
    for label, eid_t, ev_t in (
        (
            "kw_true",
            eid_tk := str(uuid4()),
            ServiceReferralSourceEvent(cid, 2, eid_tk, "escalated", marker, "2026-12-27T08:05:00Z", restricted=True),
        ),
        (
            "pos_true",
            eid_tp := str(uuid4()),
            ServiceReferralSourceEvent(cid, 2, eid_tp, "escalated", marker, "2026-12-27T08:05:00Z", (), True),
        ),
    ):
        plan.referrals.source = ControlledSourcePort([ev_t])
        insp_t = plan.referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
        assert insp_t["source_status"] == "available", label
        assert insp_t["candidates"][0]["restricted"] is True, label
        assert insp_t["candidates"][0]["reason_code"] is None, label
        assert insp_t["candidates"][0]["visibility"] == "restricted_neutral", label
        assert marker not in str(insp_t["candidates"]), label
        recv_t = plan.referrals.receive_referral(
            DUAL_ROLE_LEAD, case_id=cid, source_event_id=eid_t, idempotency_key=f"r5-dto-{label}",
        )
        assert recv_t.version == 1, label
        assert recv_t.response["referral"]["visibility"] == "restricted_neutral", label
        assert recv_t.response["referral"]["source"]["reason_code"] is None, label
        agg = plan.runtime.store.aggregate(DUAL_ROLE_LEAD.tenant_id, "audit_service_referral", recv_t.aggregate_id)
        assert marker not in str(recv_t.response), label
        assert marker not in str(agg.state), label
        assert marker not in str(list(plan.runtime.store.audits())), label


def test_cross_batch_target_queue_mutation_conflicts_consistently_with_batch_and_claimed_source():
    cid = str(uuid4())

    class _Stub:
        def __init__(self, events):
            self._events = events

        def get_audit_referral_events(self, _ctx, case_id, *, correlation_id=None):
            return type("Resp", (), {
                "data": {
                    "id": case_id,
                    "tenant_id": str(DUAL_ROLE_LEAD.tenant_id),
                    "version": 3,
                    "context": {"events": self._events},
                },
            })()

    def _base_row(event_id: str | None = None, **overrides) -> dict:
        row = {
            "id": event_id or str(uuid4()),
            "action": "escalated",
            "occurred_at": "2026-12-27T08:05:00Z",
            "actor_id": str(DUAL_ROLE_LEAD.actor_id),
            "restricted": False,
            "reason_code": "synthetic",
            "target_queue": "compliance",
        }
        row.update(overrides)
        return row

    def _recv_cmd(event_id: str, key: str, *, extra: dict | None = None) -> Command:
        eid = UUID(event_id)
        return Command(
            f"m14.{RECEIVE}",
            "audit_service_referral",
            referral_id_for(DUAL_ROLE_LEAD.tenant_id, eid),
            0,
            key,
            {"case_id": cid, "source_event_id": event_id, **(extra or {})},
        )

    # Single explicit-id non-restricted row: compliance -> fraud / None MUST conflict 409 on same & new key.
    row = _base_row()
    stub = _Stub([row])
    plan = ReferralPlan(M13ServiceCaseQueryAdapter(stub))
    first = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=cid, source_event_id=row["id"], idempotency_key="r5-tq-k1",
    )
    assert first.version == 1 and first.replayed is False
    snap = plan.store_snapshot()

    for label, mutated_queue in (("fraud", "fraud"), ("none", None)):
        stub._events = [dict(row, target_queue=mutated_queue)]
        for key_label, key in (("k1", "r5-tq-k1"), ("k2", "r5-tq-k2")):
            with pytest.raises(PlatformError) as w_err:
                plan.referrals.receive_referral(
                    DUAL_ROLE_LEAD, case_id=cid, source_event_id=row["id"], idempotency_key=key,
                )
            assert (w_err.value.status, w_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT"), f"{label}-{key_label}-w"
            with pytest.raises(PlatformError) as b_err:
                plan.referrals.bus.execute(_recv_cmd(row["id"], key), DUAL_ROLE_LEAD)
            assert (b_err.value.status, b_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT"), f"{label}-{key_label}-b"
        assert plan.store_snapshot() == snap

    # Restoring exact target_queue="compliance" allows clean replay with both K1 and K2 (wrapper and direct bus).
    stub._events = [row]
    for key in ("r5-tq-k1", "r5-tq-k2"):
        rep_w = plan.referrals.receive_referral(
            DUAL_ROLE_LEAD, case_id=cid, source_event_id=row["id"], idempotency_key=key,
        )
        assert rep_w.replayed is True and rep_w.version == 1
        rep_b = plan.referrals.bus.execute(_recv_cmd(row["id"], key), DUAL_ROLE_LEAD)
        assert rep_b.replayed is True and rep_b.version == 1
    assert plan.store_snapshot() == snap

    # None -> "fraud" on ControlledSourcePort also conflicts 409.
    ev_none_q = _source_event(cid, source_event_id=str(uuid4()), reason_code="none_queue", target_queue=None)
    ctrl = ControlledSourcePort([ev_none_q])
    plan.referrals.source = ctrl
    r_none = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=cid, source_event_id=ev_none_q.source_event_id, idempotency_key="r5-nq-k1",
    )
    assert r_none.version == 1
    snap_nq = plan.store_snapshot()
    ctrl.events = [replace(ev_none_q, target_queue="fraud")]
    with pytest.raises(PlatformError) as nq_err:
        plan.referrals.receive_referral(
            DUAL_ROLE_LEAD, case_id=cid, source_event_id=ev_none_q.source_event_id, idempotency_key="r5-nq-k1",
        )
    assert (nq_err.value.status, nq_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_nq

    # Restricted event stays neutral and ignores target_queue changes (never stores or leaks queue).
    r_row = _base_row(restricted=True, reason_code="SECRET_QUEUE_REASON", target_queue="compliance")
    r_stub = _Stub([r_row])
    plan.referrals.source = M13ServiceCaseQueryAdapter(r_stub)
    r_first = plan.referrals.receive_referral(
        DUAL_ROLE_LEAD, case_id=cid, source_event_id=r_row["id"], idempotency_key="r5-rtq-k1",
    )
    assert r_first.version == 1
    assert r_first.response["referral"]["visibility"] == "restricted_neutral"
    r_agg = plan.runtime.store.aggregate(DUAL_ROLE_LEAD.tenant_id, "audit_service_referral", r_first.aggregate_id)
    for text in (str(r_first.response), str(r_agg.state), str(list(plan.runtime.store.audits()))):
        assert "SECRET_QUEUE_REASON" not in text
        assert "compliance" not in text
    r_snap = plan.store_snapshot()
    for mutated_queue in ("fraud", None):
        r_stub._events = [dict(r_row, target_queue=mutated_queue)]
        for key in ("r5-rtq-k1", "r5-rtq-k2"):
            rep_w = plan.referrals.receive_referral(
                DUAL_ROLE_LEAD, case_id=cid, source_event_id=r_row["id"], idempotency_key=key,
            )
            assert rep_w.replayed is True
            assert rep_w.response["referral"]["visibility"] == "restricted_neutral"
            assert "fraud" not in str(rep_w.response)
            assert "compliance" not in str(rep_w.response)
            assert "SECRET_QUEUE_REASON" not in str(rep_w.response)
            rep_b = plan.referrals.bus.execute(_recv_cmd(r_row["id"], key), DUAL_ROLE_LEAD)
            assert rep_b.replayed is True
            assert "fraud" not in str(rep_b.response)
    assert plan.store_snapshot() == r_snap

    # Existing claimed source contract on direct CommandBus.
    def _base_claimed(event_id: str, **extra) -> dict:
        d = {
            "case_id": cid,
            "case_version": 2,
            "source_event_id": event_id,
            "source_event_id_origin": "m13_event_id",
            "action": "escalated",
            "reason_code": "claimed_reason",
            "occurred_at": "2026-12-27T08:05:00Z",
            "evidence_asset_ids": [],
            "restricted": False,
        }
        d.update(extra)
        return d

    # Case 1: 9-field claimed source without target_queue vs authoritative target_queue=None -> succeeds.
    ev_c1 = _source_event(cid, source_event_id=str(uuid4()), reason_code="claimed_reason", target_queue=None)
    plan.referrals.source = ControlledSourcePort([ev_c1])
    src_c1 = _base_claimed(ev_c1.source_event_id)
    res_c1 = plan.referrals.bus.execute(
        _recv_cmd(ev_c1.source_event_id, "r5-clm-c1", extra={"source": src_c1, "source_fingerprint": digest(src_c1)}),
        DUAL_ROLE_LEAD,
    )
    assert res_c1.version == 1 and res_c1.replayed is False
    rep_c1 = plan.referrals.bus.execute(
        _recv_cmd(ev_c1.source_event_id, "r5-clm-c1", extra={"source": src_c1, "source_fingerprint": digest(src_c1)}),
        DUAL_ROLE_LEAD,
    )
    assert rep_c1.replayed is True

    # Case 2: 9-field claimed source omitting target_queue vs authoritative target_queue="compliance" -> 409.
    ev_c2 = _source_event(cid, source_event_id=str(uuid4()), reason_code="claimed_reason", target_queue="compliance")
    plan.referrals.source = ControlledSourcePort([ev_c2])
    snap_before_c2 = plan.store_snapshot()
    src_c2 = _base_claimed(ev_c2.source_event_id)
    with pytest.raises(PlatformError) as c2_err:
        plan.referrals.bus.execute(
            _recv_cmd(ev_c2.source_event_id, "r5-clm-c2", extra={"source": src_c2, "source_fingerprint": digest(src_c2)}),
            DUAL_ROLE_LEAD,
        )
    assert (c2_err.value.status, c2_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_before_c2

    # Case 3: 10-field claimed source with matching target_queue="compliance" -> succeeds.
    src_c3 = _base_claimed(ev_c2.source_event_id, target_queue="compliance")
    res_c3 = plan.referrals.bus.execute(
        _recv_cmd(ev_c2.source_event_id, "r5-clm-c3", extra={"source": src_c3, "source_fingerprint": digest(src_c3)}),
        DUAL_ROLE_LEAD,
    )
    assert res_c3.version == 1 and res_c3.replayed is False

    # Case 4: 10-field claimed source with mismatched target_queue="fraud" -> 409.
    ev_c4 = _source_event(cid, source_event_id=str(uuid4()), reason_code="claimed_reason", target_queue="compliance")
    plan.referrals.source = ControlledSourcePort([ev_c4])
    snap_before_c4 = plan.store_snapshot()
    src_c4 = _base_claimed(ev_c4.source_event_id, target_queue="fraud")
    with pytest.raises(PlatformError) as c4_err:
        plan.referrals.bus.execute(
            _recv_cmd(ev_c4.source_event_id, "r5-clm-c4", extra={"source": src_c4, "source_fingerprint": digest(src_c4)}),
            DUAL_ROLE_LEAD,
        )
    assert (c4_err.value.status, c4_err.value.code) == (409, "AUDIT_REFERRAL_PAYLOAD_CONFLICT")
    assert plan.store_snapshot() == snap_before_c4


@with_m13
@pytest.mark.parametrize("action", ["escalated", "reopened"])
def test_referral_reads_preserve_service_metrics(action):
    from modules.analytics.domain import Period
    from modules.analytics.module_facts import ModuleFacts, _reconstruct_m13_case_at_cutoff

    m13 = RealM13Fixture()
    case = m13.create_case()
    cid = case["id"]
    current, _ = m13.escalate_complaint(cid, case["version"])
    if action == "reopened":
        current, _ = m13.resolve_and_reopen(cid)
    referrals = ReferralPlan(M13ServiceCaseQueryAdapter(m13.service)).referrals
    period = Period(m13.now.date() - timedelta(days=1), m13.now.date() + timedelta(days=2), m13.now)

    def metrics():
        state = m13.m13_snapshot()
        item = state.cases[m13.tenant, cid]
        history = _reconstruct_m13_case_at_cutoff(state, m13.tenant, item, period.as_of)
        return (history, ModuleFacts._complaints(state, m13.tenant, period),
                ModuleFacts._first_contact_resolution(state, m13.tenant, period))

    baseline = metrics()
    version = current["version"]
    status = "assigned" if action == "escalated" else "reopened"
    assert baseline[0] == (version, version, status, "complaint")
    complaint, = baseline[1].samples
    assert (complaint.state, complaint.outcome) == ("observed", "complaint")
    if action == "reopened":
        resolution, = baseline[2].samples
        assert resolution.context["case_state"] == status
        assert resolution.context["category"] == "complaint"

    def verify_read(offset):
        reads = m13.m13_snapshot().audit_events[offset:]
        assert any(row.action == "m13.get_audit_referral_events" and row.result == "succeeded"
                   and row.aggregate_id == cid and row.aggregate_version == version
                   and row.actor_id == str(DUAL_ROLE_LEAD.actor_id) for row in reads)
        assert metrics() == baseline

    offset = len(m13.m13_snapshot().audit_events)
    inspection = referrals.inspect_case_referrals(DUAL_ROLE_LEAD, cid)
    verify_read(offset)
    candidate, = [row for row in inspection["candidates"] if row["action"] == action]
    for replayed in (False, True):
        offset = len(m13.m13_snapshot().audit_events)
        result = referrals.receive_referral(
            DUAL_ROLE_LEAD, case_id=cid, source_event_id=candidate["source_event_id"],
            idempotency_key="metrics-receive-001",
        )
        assert result.replayed is replayed
        verify_read(offset)
