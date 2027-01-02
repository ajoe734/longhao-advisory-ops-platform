"""Offline regression tests and the product-side pytest entry, in separate Python processes."""
from dataclasses import replace
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import struct
import subprocess
from time import sleep
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL
import zlib
from zoneinfo import ZoneInfo

import pytest

import run_member as runner
from run_member import ADVISOR, MEMBER, OTHER, SUP, PLAN, check_case, read, save, verify
from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import utc_now
from modules.agora_review import plugin as m06_plugin
from modules.agora_review.domain import ActorContext
from modules.agora_review.ports import FakeArtifactDiff, FakeServant, StaticWebhookSecretStore, servant_webhook_signature
from modules.legendflow_delivery.plugin import SyntheticReportEligibility
from modules.legendflow_delivery.ports import (
    EntitlementStatus, FakeReportAccessPort, FakeReportEligibilityPort, ReportEligibility,
)
from modules.decision.research import SyntheticResearch, _case_direction, _support_gaps, _support_view
from modules.decision.source_authority import EventKey, SourceCondition
from modules.decision.synthetic import SYNTHETIC_AGENT_VERSIONS
from modules.member_portfolio.ports import BenchmarkReference, DeliveryStageSnapshot, ExecutionTarget
from modules.member_portfolio.service import ANALYSIS, COMMERCIAL, REPORTING
from modules.member_portfolio.synthetic import (
    SYNTHETIC_MEMBER_SERVICE_CODE, SyntheticExternalReferenceAdapter, SyntheticMemberInputs,
)
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_member_portfolio import scenario  # noqa: F401
from qa.test_ux_v4_decision import action, post_event
from tests.modules.decision.test_ux5_shared_research_support import _support_payload
from test_ux5_execution_outcome_http import Provider
from test_ux5_member_subflow_behavior import (  # noqa: F401
    decisions_in_memory, entry_of, let_the_source_expire, ok, portfolio, refused, wire_time,
)
from workers.tasks.agora_review.tasks import LocalEventBus, ServantDispatchPublisher


def sample_for(p):
    health = p.client.get("/health/ready").json()
    assert health["environment"] == "test" and health["provider_mode"] == "synthetic"
    assert p.provider.is_fake and not p.world.failures
    view = p.view()
    assert view["contract_id"] == p.entry["contract_id"]
    return dict(contract=view["contract_id"], customer=view["customer_id"], advisor=p.seeder.actor(ADVISOR),
                policy_version=view["policy_version"], policy_sha256=view["policy_sha256"])


def reference_provider(p):
    # Pause the scheduled lookup while the user explicitly queries the original pending request.
    p.patch.setattr(p.world, "workers", [w for w in p.world.workers if w[0] != "M02.member_reference_reconcile"])
    provider = p.world.service("M02", "member_portfolio_binding")._lookup.__self__.reference_provider
    assert isinstance(provider, SyntheticExternalReferenceAdapter)
    return provider


def source(p, s, **options):
    fresh = p.source(observed_at=utc_now(), **options)
    s["source"] = str(fresh.id)
    return fresh


def activation(p, case, s, show):
    if case == "09-A-E01":
        refused(p.bind(p.source()), 409, "MEMBER_AUTHORIZATION_REQUIRED")
        refused(p.consent(ANALYSIS, actor=SUP), 403, "MEMBER_ACTION_FORBIDDEN")
        show()
        assert p.view()["status"] == "source_required"
        return
    provider = reference_provider(p)
    provider.lose_next_receipt = lost = case == "09-A-E02"
    ok(p.consent(ANALYSIS, REPORTING))
    show("lost" if lost else "create")
    first = p.view()["reference_requests"][-1]
    s["request"] = first["id"]
    if lost:
        assert first["status"] == "pending_unknown"
        refused(p.post(SUP, p.route + "/reference-requests", {"advisor_id": s["advisor"]},
                       version=p.version()), 409, "MEMBER_REFERENCE_REQUEST_PENDING")
        show("reconcile")
    last = p.view()["reference_requests"][-1]
    assert last["id"] == first["id"] and last["status"] == "confirmed"
    s.update(creates=provider.create_calls, lookups=provider.query_calls)
    assert (s["creates"], s["lookups"]) == (1, int(lost))
    s["agent_ref"] = last["agent_ref"]
    source(p, s, agent_ref=last["agent_ref"])
    show()
    binding = p.binding()
    assert str(binding.customer_id) == s["customer"] and str(binding.contract_id) == s["contract"]
    assert binding.agent_ref == last["agent_ref"] and str(binding.source_snapshot_id) == s["source"]
    p.get(qa.OTHER_ADVISOR, p.route, status=404)
    # M02's synthetic provider allocates a per-customer reference. Pin the
    # catalogue revision independently of the incoming event, for this case only.
    assert binding.agent_ref.startswith("synthetic-member-agent-")
    assert SYNTHETIC_AGENT_VERSIONS.get(binding.agent_ref, "1") == "1"
    with p.patch.context() as patch:
        patch.setitem(SYNTHETIC_AGENT_VERSIONS, binding.agent_ref, "1")
        assert p.receive(p.event(binding)).json()["state"] == "received"
        wrong = p.event(binding)
        wrong["portfolio"]["agent_ref_version"] = "2"
        refused(post_event(p.client, wrong), 409, "DECISION_MEMBER_BINDING_MISMATCH")


def recovery(p, case, s, show):
    if case == "09-B-N01":
        old, record = let_the_source_expire(p)
        s.update(snapshot=str(old.id), blocked_case=record.json()["id"])
        assert p.view(ADVISOR)["status"] == "source_stale"
    else:
        old = p.activate()
        s["snapshot"] = str(old.source_snapshot_id)
        if case == "09-B-E01":
            other = p.source(source_kind="member_self_report", observed_at=old.source_as_of,
                             source_ref="synthetic-statement", evidence_sha256="f" * 64)
            ok(p.bind(other))
            s.update(conflict=[s["snapshot"], str(other.id)], snapshot=str(other.id))
            assert p.view()["status"] == "source_conflict"
        else:
            p.change_profile()
            fresh = source(p, s)
            refused(p.bind(fresh), 409, "MEMBER_AUTHORIZATION_REQUIRED")
        assert post_event(p.client, p.event(old)).status_code == 409
    assert p.binding() is None
    if case != "09-B-E02":
        source(p, s)
    show()
    assert p.view()["status"] == "active" and str(p.binding().source_snapshot_id) == s["source"]
    if case == "09-B-N01":
        assert "supplement" not in p.decision(s["blocked_case"]).json()["allowed_actions"]
    assert not p.view(MEMBER)["decisions"]
    p.receive(p.event(p.binding()))


def withdrawal(p, case, s, show):
    old = p.activate()
    s["snapshot"] = str(old.source_snapshot_id)
    if case == "09-C-E02":
        s["authorization_version"] = old.authorization_version
        p.terminate()
        refused(p.consent(ANALYSIS), 404, "MEMBER_WORKSPACE_NOT_FOUND")
        refused(p.bind(p.source()), 409, "MEMBER_SERVICE_INACTIVE")
        show()
        assert p.binding() is None
        return
    if case == "09-C-E01":
        before = p.saved()
        show()
        p.world.tick()
        for key in ("source_history", "authorizations"):
            assert p.saved()[key] == before[key]
        ident = p.saved()["privacy_requests"][-1]["id"]
        target = uuid5(NAMESPACE_URL, f"longhao:privacy-handoff:{p.world.tenant_id}:{s['contract']}:delete:"
                       f"{old.authorization_version}:explicit_deletion_request:{s['contract']}:privacy:{ident}")
        s["privacy_case"] = str(target)
        path = f"/operations/privacy-requests/{target}"
        ok(p.post("cms-operator", path + "/actions", {"action": "receive"}, version=0))
        assert p.get("cms-operator", path)["kind"] == "delete"
        return
    show("withdraw")
    assert p.binding() is None and p.saved()["source_history"]
    assert post_event(p.client, p.event(old)).status_code == 409
    p.get(ADVISOR, p.route, status=404)
    during = p.source(observed_at=utc_now())
    p.world.tick()
    show("grant")
    refused(p.bind(during), 409, "MEMBER_SOURCE_PRECEDES_REAUTHORIZATION")
    source(p, s)
    show()
    assert p.binding().authorization_id != old.authorization_id
    assert not p.view(MEMBER)["decisions"]


def decision_sample(p, case, s):
    scopes = [ANALYSIS, REPORTING]
    if case == "10-C-N01":
        scopes.append(COMMERCIAL)
    ok(p.consent(*scopes))
    ok(p.bind(p.source()))
    binding = p.binding()
    changes = entry_of("2330") if case in ("10-A-N01", "10-A-E01") else {}
    record = p.receive(p.event(binding, **changes))
    p.act(record, "take")
    event = record.json()["event"]
    s.update(snapshot=str(binding.source_snapshot_id), profile=binding.profile_version,
             decision=event["event_id"], case=record.json()["id"])
    assert p.get(OTHER, qa.BASE)["items"] == []
    p.get(OTHER, p.route, status=404)
    p.get("analyst", p.route, status=403)
    return binding, event


def research_input(p, s, event, direction):
    """Supply the existing M05 synthetic read callbacks, never the Inbox or HTTP response."""
    inbox = p.world.service("M05", "delivery_decisions")
    find = getattr(inbox, "_find_research", None)
    explain = getattr(inbox, "_explain_exclusions", None)
    adapter = getattr(find, "__self__", None)
    if (not isinstance(adapter, SyntheticResearch) or adapter.world is not p.world
            or find != adapter.find_shared or explain != adapter.explain_exclusions):
        s["gap"] = "缺少 M05 合成研究讀取或不適用理由來源"
        return
    now = utc_now()
    scope = _support_payload(now, direction=direction)
    assert scope["instrument"] == event["instrument"]
    report = dict(report_id=str(uuid4()), report_version_id=str(uuid4()), version_number=1,
                  title="合成共通研究・" + direction)
    s.update(shared_report=report["report_version_id"], research_origin="synthetic_research_input")
    shared = dict(**report, support=_support_view(scope), publication_id=str(uuid4()),
                  report_content_sha256=runner.digest(json.dumps(scope, sort_keys=True).encode()),
                  signed_at=wire_time(now), published_at=wire_time(now))

    def scoped(case):
        return (case.id == s["case"] and case.source.tenant_id == p.world.tenant_id
                and case.source.kind == "member" and case.source.owner_ref == s["customer"]
                and case.event["payload_sha256"] == event["payload_sha256"]
                and case.event["event_id"] == s["decision"]
                and case.source.member_binding.source_snapshot_id == s["snapshot"])

    def gaps(case, at):
        return _support_gaps(scope, _case_direction(case), case.event["decision_type"], at)

    def applicable(case, at):
        rows = find(case, at)
        return [*rows, shared] if scoped(case) and not gaps(case, at) else rows

    def excluded(case, at):
        rows = explain(case, at)
        if scoped(case) and (reasons := gaps(case, at)):
            return [*rows, dict(**report, reasons=reasons)]
        return rows

    p.patch.setattr(inbox, "_find_research", applicable)
    p.patch.setattr(inbox, "_explain_exclusions", excluded)


def private_input(p, s, binding, event):
    # Read-only synthetic M02 input. Never create a signer, signature, publication or send.
    row = qa.decision_for(p.seeder, binding, id=UUID(s["decision"]),
                          decision_at=datetime.fromisoformat(event["decided_at"]), research_kind="supplemental")
    s.update(report=str(row.report_version_id), publication=str(row.publication_id),
             origin="synthetic_member_input")
    assert p.view(MEMBER)["decisions"][0]["decision_id"] == s["decision"]
    return row


def register_statement(service, binding, decision, case, s):
    provider = Provider(ExecutionTarget(binding, decision), PERSONAS_BY_KEY[ADVISOR].principal())
    original = provider.original
    if case == "10-C-E01":
        provider.rows = (replace(original, period=replace(original.period, costs_minor=None,
                                 historical_costs_complete=False, net_external_flow_minor=None)),)
    s["evidence"] = original.evidence_sha256
    service.executions.register(provider.grant, provider.rows)
    if case == "10-C-N01":
        service.executions.register(replace(provider.grant, purpose=COMMERCIAL), provider.rows)
        assert service.benchmarks.is_fake
        service.benchmarks.register(binding.tenant_id, binding.member_portfolio_ref,
            model_reference=BenchmarkReference("model", "synthetic-model", "合成模型", None, None, 111),
            pool_reference=BenchmarkReference("pool", "synthetic-pool", "合成投資公司", None, None, 222))
    return provider


def revise_statement(service, provider, case):
    original = provider.original
    period = original.period if case == "10-C-E01" else replace(original.period, closing_before_costs_minor=9700)
    revised = replace(original, period=period, version=2, previous_sha256=original.evidence_sha256,
                      evidence_sha256="b" * 64, observed_at=utc_now(), correction_reason="合成來源更正")
    service.executions.register(replace(provider.grant, head_version=2, head_sha256=revised.evidence_sha256),
                                (*provider.rows, revised))


def private_research_input(p, s, binding, event):
    """Give M02 and M09 the same private version. No M07/M08 command or authority."""
    inputs = p.world.service("M02", "member_portfolio_inputs")
    publications = p.world.service("M09", "publications")
    access = p.world.service("M09", "report_access")
    if (not isinstance(inputs, SyntheticMemberInputs)
            or not isinstance(getattr(publications, "report_eligibility", None), SyntheticReportEligibility)
            or not isinstance(access, FakeReportAccessPort)):
        s["gap"] = "缺少 M02 本人交付或 M09 合成閱讀來源"
        return
    row = private_input(p, s, binding, event)
    assert s["report"] != s["shared_report"]
    tenant, owner = str(binding.tenant_id), str(binding.customer_id)
    digest = runner.digest(f'synthetic-private:{s["decision"]}:{s["shared_report"]}:{row.report_version_id}'.encode())
    right = EntitlementStatus(str(binding.entitlement_id), owner, "active", s["decision"],
                              binding.entitlement_valid_until)
    evidence = ReportEligibility(
        tenant_id=tenant, actor_id=p.seeder.actor(MEMBER), report_version_id=s["report"],
        publication_id=s["publication"], signature_id=str(uuid4()), content_sha256=digest,
        policy_sha256=s["policy_sha256"], scope="member", owner_customer_id=owner,
        service_codes=(SYNTHETIC_MEMBER_SERVICE_CODE,), feature_code=SYNTHETIC_MEMBER_SERVICE_CODE,
        contract_id=s["contract"], entitlement=right, entitlement_version=binding.entitlement_version,
        valid_until=min(binding.entitlement_valid_until, binding.source_valid_until),
    )
    # Limit the synthetic authority answer to one tenant, version, customer and live binding.
    reader = p.world.service("M02", "member_portfolio_binding")

    def current():
        live = reader.lookup_binding(binding.tenant_id, binding.member_portfolio_ref)
        return evidence if live == binding else None

    eligibility = FakeReportEligibilityPort()
    eligibility.track(tenant, s["report"], owner, current)
    original = publications.report_eligibility.resolve

    def resolve(context, version, now):
        if version == str(row.report_version_id):
            return eligibility.resolve(context, version, now)
        return original(context, version, now)

    p.patch.setattr(publications.report_eligibility, "resolve", resolve)
    access.register(tenant, s["report"], digest)
    s.update(access_origin="synthetic_report_eligibility", private_sha256=digest,
             consumer=p.world.service("M02", "member_portfolio_consumer") is not None)


REVISION_CHANGES = ("合成配置上限由 8% 改為 4%", "合成結論由新增改為暫緩")


def prepare_revision(p, s):
    """Dispatch the assigned case and build the synthetic reply for that job."""
    servant = p.world.service("M06", "servant")
    diff = p.world.service("M06", "diff")
    service = p.world.service("M06", "service")
    module = p.world.modules.get("M06")
    if (module is None or module.consumer is None
            or not isinstance(servant, FakeServant) or not isinstance(diff, FakeArtifactDiff)
            or getattr(service, "servant", None) is not servant or service.diff_port is not diff
            or service.repository is not module.repository
            or not isinstance(getattr(service, "webhook_secrets", None), StaticWebhookSecretStore)):
        s["gap"] = "缺少已接線的 M06 合成編修或差異來源"
        return
    record = p.act(p.decision(s["case"]), "supplement")
    detail = p.act(record, "assign_research", "research-supervisor",
                   analyst_id=p.seeder.actor("analyst")).json()
    assert detail["event"]["event_id"] == s["decision"]
    path = "/review-cases/" + detail["review_case_id"]
    review = p.get("analyst", path)
    assert review["candidate_id"] == detail["candidate_id"]
    base = review["current_artifact_ref"]
    conversation = ok(p.post("analyst", path + "/conversations", {
        "candidate_id": review["candidate_id"], "artifact_ref": base, "existing_conversation_ref": None,
        "allowed_evidence_refs": [base], "purpose": "revision",
    }, version=review["version"])).json()
    # HTTP middleware relays the outbox before POST returns. Route just this
    # self-dispatch to the publisher and preserve all other deliveries.
    publisher = ServantDispatchPublisher(module.repository, servant, LocalEventBus())
    consume = module.consumer.consume

    def dispatch(envelope):
        if (envelope["event_type"] == "review.revision_requested"
                and envelope["tenant_id"] == p.world.tenant_id and envelope["aggregate_id"] == review["id"]
                and envelope["payload"]["conversation_id"] == conversation["id"]):
            return {"status": publisher.publish(envelope)}
        return consume(envelope)

    with p.patch.context() as patch:
        patch.setattr(module.consumer, "consume", dispatch)
        request = ok(p.post("analyst", path + "/revision-requests", {
            "conversation_id": conversation["id"], "base_artifact_ref": base,
            "base_content_sha256": base["checksum_sha256"], "instructions": "合成案例，重新核對配置與方向",
            "required_evidence_refs": [base], "requested_output": "revised_report",
        }, version=p.get("analyst", path)["version"])).json()
    assert request["review_case_id"] == review["id"] and request["base_artifact_ref"] == base
    assert p.get("analyst", "/revision-requests/" + request["id"])["state"] == "running"
    assert servant.submitted_job_count(request["id"]) == 1
    job = servant.received_revision_payloads[request["id"]]
    assert job["revision_id"] == request["id"] and job["conversation_id"] == conversation["id"]
    assert job["external_conversation_id"] == conversation["external_conversation_ref"]["external_id"]
    assert job["base_artifact_ref"] == base and job["base_content_sha256"] == base["checksum_sha256"]
    s.update(review=review["id"], revision=request["id"])
    digest = runner.digest(json.dumps([s["decision"], base, REVISION_CHANGES]).encode())
    result = dict(system="agora", kind="revised_report", external_id="synthetic-" + request["id"],
                  version="2", checksum_sha256=digest)
    diff.register(base["checksum_sha256"], digest, REVISION_CHANGES)
    transcript = p.seeder.asset("合成編修對話 " + request["id"], classification="research_confidential")
    return dict(event_id=str(uuid4()), revision_id=job["revision_id"],
                conversation_ref=conversation["external_conversation_ref"], base_artifact_ref=job["base_artifact_ref"],
                result_artifact_ref=result, result_content_sha256=digest, status="completed",
                completed_at=wire_time(utc_now()), transcript_snapshot_asset_id=transcript.asset_id)


def post_revision_callback(p, body):
    """Authenticate the exact bytes sent to the in-process M06 webhook."""
    path = "/api/v1/webhooks/servant-revisions"
    raw = json.dumps(body).encode()
    headers = p.seeder.webhook_headers(m06_plugin._SYNTHETIC_WEBHOOK_KEY_ID, epoch=True)
    headers["X-Webhook-Signature"] = servant_webhook_signature(
        m06_plugin._SYNTHETIC_WEBHOOK_SECRET, timestamp=headers["X-Webhook-Timestamp"],
        nonce=headers["X-Webhook-Nonce"], method="POST", path=path, raw_body=raw)
    response = p.client.post(path, content=raw, headers={
        **qa.auth("servant-adapter"), **headers, "Idempotency-Key": body["event_id"], "Content-Type": "application/json",
    })
    assert response.status_code == 202, response.text
    receipt = response.json()
    assert receipt["event_id"] == body["event_id"]
    return receipt["status"]


def workspace_revision(p, s):
    analyst = PERSONAS_BY_KEY["analyst"].principal()
    context = ActorContext(str(analyst.tenant_id), str(analyst.actor_id), analyst.roles)
    workspace = p.world.service("M06", "service").get_review_case_workspace(context, s["review"])
    revision, = (row for row in workspace["revisions"] if row["id"] == s["revision"])
    assert revision["review_case_id"] == workspace["case"]["id"] == s["review"]
    assert revision["base_artifact_ref"] == workspace["case"]["current_artifact_ref"]
    return revision


def revision_input(p, s):
    callback = prepare_revision(p, s)
    if callback is None:
        return
    assert post_revision_callback(p, callback) == "accepted"
    revision = workspace_revision(p, s)
    assert revision["state"] == "completed" and revision["significant_diff"] is True
    assert revision["result_artifact_ref"] == callback["result_artifact_ref"]
    assert revision["result_content_sha256"] == callback["result_content_sha256"]
    assert revision["diff_summary"] == list(REVISION_CHANGES)
    s.update(revision_origin="synthetic_servant_input", revision_state=revision["state"],
             revision_base=revision["base_artifact_ref"], revision_result=revision["result_artifact_ref"],
             diff_summary=revision["diff_summary"])


def research_advice(p, case, s, binding, event, show):
    if case == "10-A-E02":
        p.change_profile()
        show()
        return
    excluded = case == "10-A-E01"
    research_input(p, s, event, "short" if excluded else "long")
    if s.get("gap"):
        show()
        return
    if excluded:
        refused(action(p.client, p.decision(s["case"]), "link_research",
                       report_version_id=s["shared_report"]), 409, "DECISION_RESEARCH_UNAVAILABLE")
        show("unsupported")
        revision_input(p, s)
        show()
        return
    show("supported")
    linked = p.act(p.decision(s["case"]), "link_research", report_version_id=s["shared_report"]).json()
    assert linked["linked_research"]["report_version_id"] == s["shared_report"]
    s["linked_report"] = linked["linked_research"]["report_version_id"]
    assert linked["event"]["event_id"] == s["decision"]
    private_research_input(p, s, binding, event)
    show()
    if not s.get("gap"):
        grant = p.get(MEMBER, f'/member/reports/{s["report"]}/access')
        assert grant["report_version_id"] == s["report"] and grant["content_sha256"] == s["private_sha256"]
        assert not p.can_read(s["report"], OTHER)
        if not s["consumer"] or linked["member_binding"].get("source_snapshot_id") != s["snapshot"]:
            s["gap"] = "產品缺 M02 發布消費者或決策會員快照"


def advice(p, case, s, show):
    binding, event = decision_sample(p, case, s)
    path = f"{p.route}/decisions/{s['decision']}/execution-outcome"
    if case.startswith("10-A"):
        return research_advice(p, case, s, binding, event, show)
    if case == "10-B-E01":
        wrong = qa.decision_for(p.seeder, binding, recipient_customer_id=uuid4())
        s["wrong"] = str(wrong.id)
        p.get(MEMBER, f"{p.route}/decisions/{wrong.id}/execution-outcome", status=404)
        show("denied")
    decision = private_input(p, s, binding, event)
    service = p.world.service("M02", "member_portfolio_service")
    if case.startswith("10-C"):
        if not service or not getattr(service.executions, "is_fake", False):
            s["gap"] = "產品未註冊合成成交來源"
            show()
            pytest.fail("product lacks registered synthetic execution provider")
        provider = register_statement(service, binding, decision, case, s)
        if case in ("10-C-E01", "10-C-E03"):
            show("incomplete" if case == "10-C-E01" else "original")
            revise_statement(service, provider, case)
        show()
        return
    if case == "10-B-N01":
        s["consumer"] = p.world.service("M02", "member_portfolio_consumer") is not None
        before = p.get(MEMBER, path)
    if case in ("10-B-N01", "10-B-E02"):
        s["delivered"] = wire_time(utc_now())
        if not service or not getattr(service.delivery_stages, "is_fake", False):
            s["gap"] = "產品未註冊合成交付分階來源"
        # Supply the fake channel's read-only input only at an already wired delivery port.
        if service and getattr(service.delivery_stages, "is_fake", False):
            stage = DeliveryStageSnapshot(str(uuid4()), "delivered", wire_time(decision.published_at),
                                          s["delivered"], None, 2)

            def stage_for(tenant, publication, customer):
                if (tenant, publication, customer) == (binding.tenant_id, decision.publication_id, binding.customer_id):
                    return stage
                return None

            p.patch.setattr(service.delivery_stages, "stage_for", stage_for)
            if case == "10-B-N01":
                delivered = stage
                stage = replace(stage, state="unknown", accepted_at=None, delivered_at=None, version=1)
                show("deliveryUnknown")
                stage = delivered
            if case == "10-B-E02":
                show("unread")
                stage = replace(stage, read_at=wire_time(utc_now()), version=3)
    if case == "10-B-E03":
        # datetime-local uses whole seconds. Never backdate a self-report before the publication.
        at = utc_now().replace(microsecond=0) + timedelta(seconds=1)
        sleep(max(0, (at - utc_now()).total_seconds()) + 0.05)
        s.update(execution=at.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                 local_time=at.astimezone(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%dT%H:%M:%S"))
    view = p.view(MEMBER)
    show()
    if case == "10-B-N01":
        assert p.world.service("M02", "member_portfolio_consumer") is not None
        assert before["unavailable"] == "access_denied"
        assert before["verified_execution"] is before["member_return_bps"] is None
        assert view["decisions"][0]["delivery_state"]
        assert "report_member_portfolio_adoption" in view["allowed_actions"]
        outcome = p.get(MEMBER, path)
        assert outcome["unavailable"] == "access_denied"
        assert outcome["verified_execution"] is outcome["member_return_bps"] is None
        assert p.view(MEMBER)["version"] == view["version"] + 1
        assert p.view(MEMBER)["decisions"][0]["adoption_status"] == "adopted"
        assert p.decision(s["case"]).json()["member_binding"]["source_snapshot_id"] == s["snapshot"]


if os.getenv("MEMBER_BROWSER_DIR"):
    @pytest.mark.parametrize("case_id", PLAN)
    def test_product(portfolio, case_id):
        runner.hosted()
        folder, p = Path(os.environ["MEMBER_BROWSER_DIR"]), portfolio
        b = read(folder / "binding.json")
        file = folder / (case_id + ".json")
        sample, pending = {}, list(PLAN[case_id])
        record = dict(binding=b, case_id=case_id, status="failed", sample=sample, failures=[])
        save(file, record)

        def show(through=None):
            assert pending
            count = len(pending) if through is None else [step.name for step in pending].index(through) + 1
            batch = pending[:count]
            del pending[:count]
            sample["current"] = p.version()
            sample.setdefault("version", sample["current"])
            save(file, record)
            try:
                runner.capture(p.client.app, folder, b, case_id, sample, batch)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                record["failures"].append(dict(steps=[step.name for step in batch], error=type(exc).__name__))

        before = None
        try:
            assert ROOT.resolve() == Path.cwd().resolve() and p.runtime.config.admin_root == ROOT / "apps/admin/dist"
            assert runner.checkout(ROOT, b["product_sha"], True) == b["product_tree"]
            sample.update(sample_for(p))
            before = p.footprint()
            case = case_id.removeprefix("UX5-UC-")
            run = {"09-A": activation, "09-B": recovery, "09-C": withdrawal}.get(case[:4], advice)
            run(p, case, sample, show)
            after = p.footprint()
            record["effects"] = {k: after[k] - before[k] for k in ("signatures", "publications", "sent")}
            record["final_version"] = p.version()
            assert not pending and not p.world.failures and not record["failures"]
            record["status"] = "passed"
            save(file, record)
            check_case(folder, b, case_id)
        except Exception as exc:
            record["status"] = "failed"
            record["failures"].append(f"{type(exc).__name__}: {str(exc)[:400]}")
            raise
        finally:
            if before is not None and "effects" not in record:
                after = p.footprint()
                record["effects"] = {k: after[k] - before[k] for k in ("signatures", "publications", "sent")}
            if "final_version" not in record:
                try:
                    record["final_version"] = p.version()
                except Exception:
                    pass
            save(file, record)


@pytest.mark.parametrize("case", ["09-A-N01", "09-A-E02"])
def test_offline_original_reference_and_recovery(portfolio, case):
    p = portfolio
    s = sample_for(p)
    root = p.route + "/reference-requests"

    def operate(through=None):
        if through in ("create", "lost"):
            ok(p.post(SUP, root, {"advisor_id": s["advisor"]}, version=p.version()))
        elif through == "reconcile":
            ok(p.post(SUP, root + "/" + s["request"] + "/reconcile", {}, version=p.version()))
        else:
            ok(p.post(SUP, p.route + "/portfolio", {"source_snapshot_id": s["source"],
                      "advisor_id": s["advisor"]}, version=p.version()))

    activation(p, case, s, operate)
    binding = p.binding()
    assert binding.agent_ref == p.view()["reference_requests"][-1]["agent_ref"]
    assert binding.agent_ref != "synthetic-member-agent-01"
    assert binding.agent_ref not in SYNTHETIC_AGENT_VERSIONS
    assert not p.world.failures


def test_offline_private_sample_and_ownership(portfolio):
    p = portfolio
    s = sample_for(p)
    binding, event = decision_sample(p, "10-B-N01", s)
    before = p.footprint()
    private_input(p, s, binding, event)
    view = p.view(MEMBER)
    assert "report_member_portfolio_adoption" in view["allowed_actions"]
    path = p.route + "/decisions/" + s["decision"]
    ok(p.post(MEMBER, path + "/adoption-reports", {"adoption": "adopted", "executed_at": None},
              version=view["version"]))
    assert p.view(MEMBER)["version"] == view["version"] + 1
    value = p.get(MEMBER, path + "/execution-outcome")
    assert value["adoption_status"] == "adopted" and value["execution_status"] == "unknown"
    assert value["unavailable"] in ("no_provider", "access_denied")
    assert value["member_return_bps"] is value["verified_execution"] is value["net_profit_minor"] is None
    p.get(OTHER, path + "/execution-outcome", status=404)
    for field in ("signatures", "publications", "sent"):
        assert p.footprint()[field] == before[field] == 0
    assert not p.world.failures


def test_inventory_matches_member_ledgers():
    ledger = ROOT / "project/reviews/2026-12-15-ux5"
    flows = read(ledger / "flow-acceptance.json")["flows"]
    screens = read(ledger / "screen-acceptance.json")["screens"]
    assert set(PLAN) == {row["case_id"] for f in flows if f["owner_task_id"] == "UX5-MEMBER"
                         for row in [f["normal_case"], *f["exception_cases"]]}
    assert {s.screen for steps in PLAN.values() for s in steps} == {
        entry["screen_id"] for entry in screens if entry["owner_task_id"] == "UX5-MEMBER"}
    for screen in screens:
        if screen["owner_task_id"] == "UX5-MEMBER":
            key = screen["screen_id"]
            states = runner.STATES[key]
            assert set(states) == {state["state"] for state in screen["specific_states"]}
            assert set(states.values()) <= {s.name for steps in PLAN.values() for s in steps if s.screen == key}
    assert len(PLAN) == 20 and all(steps and len({s.name for s in steps}) == len(steps) for steps in PLAN.values())


def test_checkout_rejects_wrong_sha_branch_and_tree(tmp_path):
    def git(*args):
        return runner.git(tmp_path, *args)
    git("init", "-q")
    git("config", "user.name", "Synthetic")
    git("config", "user.email", "test@example.invalid")
    source_file = tmp_path / "product"
    source_file.write_text("dev")
    git("add", "product")
    git("commit", "-qm", "synthetic")
    sha, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
    git("update-ref", "refs/remotes/origin/dev", sha)
    assert runner.checkout(tmp_path, sha, True) == tree
    for wrong in (sha[:7], "dev", "0" * 40):
        with pytest.raises(ValueError):
            runner.checkout(tmp_path, wrong, True)
    source_file.write_text("modified")
    with pytest.raises(ValueError):
        runner.checkout(tmp_path, sha)
    git("add", "product")
    with pytest.raises(ValueError):
        runner.checkout(tmp_path, sha)
    git("commit", "-qm", "not on dev")
    with pytest.raises(subprocess.CalledProcessError):
        runner.checkout(tmp_path, git("rev-parse", "HEAD"), True)


def png(width=1440):
    # Binary format fixture for the parser only. Never sent to the hosted evidence directory.
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    header = struct.pack(">IIBBBBB", width, 900, 8, 2, 0, 0, 0)
    pixels = (b"\0" + bytes(range(144)) * 30) * 900
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def test_png_stream(tmp_path):
    image = tmp_path / "fixture.png"
    for damaged in (png()[:24], png()[:-1], png(1280), png() + b"extra", b""):
        image.write_bytes(damaged)
        with pytest.raises((ValueError, struct.error)):
            runner.check_png(image, runner.digest(damaged))


@pytest.fixture(scope="module")
def originals(tmp_path_factory):
    """Format-only positive control, independent of any CLI/hosted evidence path."""
    folder = tmp_path_factory.mktemp("format")
    b = dict(repository=runner.REPO, product_sha="a" * 40, tool_sha="b" * 40, product_tree="c" * 40,
             tool_tree="d" * 40, run="712", attempt="3", lane="linux-chrome", platform="linux", browser="chrome")
    save(folder / "binding.json", b)
    for log in ("build.log", "product.log"):
        (folder / log).write_text("format only")
    image = png()
    xml = []
    for case, steps in PLAN.items():
        xml.append(f'<testcase name="test_product[{case}]" />')
        version = 1
        sample = dict(contract=case, customer="synthetic", version=version, decision="test-decision",
                      snapshot="test-source", case="test-case", request="req", consumer=True, creates=1,
                      lookups=int(case.endswith("E02")), authorization_version=1, agent_ref="agent", profile=1,
                      report="private", shared_report="shared", linked_report="shared", publication="private-publication",
                      origin="synthetic_member_input", research_origin="synthetic_research_input",
                      access_origin="synthetic_report_eligibility", revision_origin="synthetic_servant_input",
                      review="review", revision="rev", revision_state="completed",
                      revision_base=dict(external_id="base", checksum_sha256="a" * 64),
                      revision_result=dict(external_id="synthetic-rev", checksum_sha256="b" * 64),
                      diff_summary=["配置調整", "結論調整"])
        base = runner.WORK.format(**sample)
        for step in steps:
            key = case + "." + step.name
            before = version
            post = step.method == "POST"
            version += (2 if step.name == "create" else 1) if post else 0

            def request(path, result, method="GET", status=200):
                return dict(method=method, path=path, status=status, result=result, correlation=key,
                            response_sha256=runner.digest(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()))

            def workspace(v):
                return request(base, dict(version=v, contract_id=case, customer_id="synthetic"), "GET")

            result = dict(version=version, contract_id=case, items=[], decision_id="test-decision",
                          member_binding=dict(source_snapshot_id="test-source", customer_id="synthetic", profile_version=1),
                          id="test-case", portfolio=dict(agent_ref="agent", source_snapshot_id="test-source"),
                          decisions=[dict(decision_id="test-decision", report_version_id="private",
                                          publication_id="private-publication")],
                          event={"event_id": "test-decision"}, unavailable="access_denied",
                          member_return_bps=None, verified_execution=None, net_profit_minor=None)
            extra, visible = {}, "格式測試"
            if step.name == "noService":
                extra["withdrawal"] = f"契約 {case} · 授權第 1 版"
            if step.name == "researchDenied":
                result = dict(code="DECISION_ACCESS_DENIED", correlation_id=key)
                visible = "請洽授權人員接手。" + key
            if step.name == "supported":
                result["formal_research"] = [dict(report_version_id="shared", support=dict(direction="long"))]
            if step.name in ("unsupported", "changed"):
                changed = step.name == "changed"
                visible = "來源綁定已變更" if changed else "方向與本次決策相反"
                result.update(allowed_actions=[] if changed else ["supplement", "link_research"], formal_research=[])
                extra["source"] = request(step.path.format(**sample) + "/source-status", dict(
                    decision_case_id=sample["case"], case_version=version, source=dict(state="changed" if changed else "current"),
                    excluded_research=[] if changed else [dict(report_version_id="shared", reasons=[visible])]))
            if step.name == "revision":
                result.update(review_case_id="review", candidate_id="base")
                visible = "修訂狀態：completed\nbase synthetic-rev\n重大差異，待人工接受\n配置調整 結論調整"
            req = request(step.path.format(**sample), result, step.method, 403 if step.name == "researchDenied" else 200)
            if post:
                req.update(if_match=f'"{before}"', key_sha256=runner.digest(key.encode()),
                           body={"adoption": "adopted", "executed_at": None} if step.name == "adopt" else {})
            route = "#/research/candidates/decision-inbox?case=test-case" if step.screen == "S10.1" else "#/entitlements"
            (folder / (key + ".png")).write_bytes(image)
            save(folder / (key + ".json"), dict(
                binding=b, case_id=case, step=step.name, screen=step.screen, role=step.role, expectedRole=step.role,
                contract=case, kind="browser", browser="chrome", browser_version="140.0.0.0",
                status="passed", viewport=[1440, 900], locale="zh-TW", language="zh-Hant",
                visible=visible, route=route, before=before, after=version, initial=workspace(before), **extra,
                request=req, writes=int(post), readback={**workspace(version), "version": version},
                image=key + ".png", sha256=runner.digest(image)))
        save(folder / (case + ".json"), dict(binding=b, case_id=case, sample=sample, status="passed", failures=[],
             effects={"signatures": 0, "publications": 0, "sent": 0}, final_version=version))
    (folder / "product.xml").write_text("<testsuite>" + "".join(xml) + "</testsuite>")
    save(folder / "receipt.json", runner.report(folder, b, "passed"))
    return folder, b


def test_complete_format_and_external_binding(originals):
    folder, b = originals
    result = verify(folder, b)
    assert len(result["flows"]) == 6 and len(result["screens"]) == 4 and len(result["cases"]) == 20
    assert result["summary"]["cases"] == {"total": 20, "passed": 20, "failed": 0, "not_run": 0}
    assert result["summary"]["steps"] == {"total": 66, "passed": 66, "failed": 0, "not_run": 0}
    assert result["summary"]["states"] == {"total": 20, "passed": 20, "failed": 0, "not_run": 0}
    assert result["summary"]["effects"] == {"signatures": 0, "publications": 0, "sent": 0}
    for scr, info in result["screens"].items():
        for state_name, entry in info["states"].items():
            assert entry["status"] == "passed" and entry["reason"].strip(), (scr, state_name)
    for key in ("product_sha", "product_tree", "tool_sha", "tool_tree", "run", "attempt",
                "lane", "platform", "browser"):
        bad = "9" if key in ("run", "attempt") else "msedge" if key == "browser" else \
            "windows" if key == "platform" else "windows-edge" if key == "lane" else "9" * 40
        with pytest.raises(ValueError):
            verify(folder, {**b, key: bad})


def test_browser_target_resolution_and_mismatch(originals, tmp_path):
    import shutil
    assert runner.resolve_target() == ("linux-chrome", "linux", "chrome")
    assert runner.resolve_target(lane="windows-edge") == ("windows-edge", "windows", "msedge")
    assert runner.resolve_target(browser="msedge") == ("windows-edge", "windows", "msedge")
    assert runner.resolve_target(platform="windows") == ("windows-edge", "windows", "msedge")
    for kwargs in (
        dict(lane="unknown"),
        dict(lane="linux-chrome", browser="msedge"),
        dict(lane="windows-edge", platform="linux"),
        dict(browser="firefox"),
    ):
        with pytest.raises(ValueError):
            runner.resolve_target(**kwargs)
    source, b = originals
    folder = tmp_path / "wrong-browser"
    shutil.copytree(source, folder)
    step_file = folder / "UX5-UC-10-B-N01.unknown.json"
    step_data = read(step_file)
    step_data["browser"] = "msedge"
    save(step_file, step_data)
    receipt = read(folder / "receipt.json")
    save(folder / "receipt.json", {**receipt, "originals": runner.index(folder)})
    with pytest.raises(ValueError, match="browser metadata"):
        runner.check_integrity(folder, b)
    with pytest.raises(ValueError):
        verify(folder, b)


def test_failed_product_bundle_integrity_vs_strict_verify(originals, tmp_path):
    import shutil
    source, b = originals
    folder = tmp_path / "product-failed"
    shutil.copytree(source, folder)
    case = "UX5-UC-10-B-N01"
    step_file = folder / (case + ".unknown.json")
    step_data = read(step_file)
    step_data["status"] = "failed"
    step_data["error"] = "AssertionError: missing consumer"
    save(step_file, step_data)
    case_file = folder / (case + ".json")
    case_data = read(case_file)
    case_data["status"] = "failed"
    case_data["failures"] = ["AssertionError: missing consumer"]
    save(case_file, case_data)
    xml = folder / "product.xml"
    xml.write_text(xml.read_text().replace(
        f'<testcase name="test_product[{case}]" />',
        f'<testcase name="test_product[{case}]"><failure>missing consumer</failure></testcase>',
    ))
    save(folder / "receipt.json", runner.report(folder, b, "failed"))
    receipt = runner.check_integrity(folder, b)
    assert receipt["product_status"] == "failed" and receipt["result"] == "not_passed"
    assert receipt["summary"]["cases"] == {"total": 20, "passed": 19, "failed": 1, "not_run": 0}
    assert receipt["summary"]["states"] == {"total": 20, "passed": 19, "failed": 1, "not_run": 0}
    assert receipt["summary"]["effects"] == {"signatures": 0, "publications": 0, "sent": 0}
    state_entry = receipt["screens"]["S10.2"]["states"]["會員未提供執行資料"]
    assert state_entry["status"] == "failed" and "missing consumer" in state_entry["reason"]
    with pytest.raises(ValueError, match="not a successful run"):
        verify(folder, b)
    # Corrupted PNG on a failed step must still fail integrity verification.
    (folder / (case + ".unknown.png")).write_bytes(b"corrupted")
    save(folder / "receipt.json", runner.report(folder, b, "failed"))
    with pytest.raises(ValueError):
        runner.check_integrity(folder, b)


@pytest.mark.parametrize("suffix,step,field,value", [
    ("09-A-E02", "active", "agent_ref", "other"),
    ("09-C-E02", "noService", "authorization_version", 2),
    ("10-A-N01", "supported", "shared_report", "private"),
    ("10-A-N01", "private", "report", "shared"),
    ("10-A-E01", "unsupported", "shared_report", "other"),
    ("10-A-E01", "revision", "revision", "other"),
    ("10-A-E01", "revision", "revision_state", "queued"),
    ("10-A-E01", "revision", "diff_summary", []),
    ("10-A-E02", "changed", "profile", 2),
    ("10-A-E02", "researchDenied", "customer", "請洽授權人員接手"),
])
def test_reject_mismatched_observation(originals, suffix, step, field, value):
    folder, b = originals
    case = "UX5-UC-" + suffix
    sample = read(folder / (case + ".json"))["sample"]
    action_step = next(item for item in PLAN[case] if item.name == step)
    with pytest.raises(ValueError):
        runner.check_step(folder, b, case, action_step, {**sample, field: value})


@pytest.mark.parametrize("text", ["修訂狀態：completed", "重大差異，待人工接受"])
def test_reject_incomplete_revision_display(originals, text):
    folder, _ = originals
    case = "UX5-UC-10-A-E01"
    sample = read(folder / (case + ".json"))["sample"]
    row = read(folder / (case + ".revision.json"))
    row["visible"] = row["visible"].replace(text, "")
    with pytest.raises(ValueError, match="revision comparison"):
        runner.check_research(row, "revision", sample)


@pytest.mark.parametrize("change", [
    "run", "attempt", "product_sha", "tool_tree", "case", "role", "api", "empty", "skip", "missing",
    "version", "request", "image", "hash", "product", "sample", "outcome", "response", "effect", "failed_log",
    "skip_log", "empty_log", "consumer", "foreign", "build",
])
def test_reject_preserves_originals(originals, tmp_path, change):
    import shutil
    source, b = originals
    folder = tmp_path / "e"
    shutil.copytree(source, folder)
    case = "UX5-UC-10-B-N01"
    file = folder / (case + ".unknown.json")
    item = read(file)
    api_file = folder / (case + ".json")
    api = read(api_file)
    if change in b:
        item["binding"][change] = "9" if change in ("run", "attempt") else "9" * 40
    elif change == "case":
        item["case_id"] = "UX5-UC-10-B-E01"
    elif change == "role":
        item["role"] = OTHER
    elif change == "api":
        item["kind"] = "api"
    elif change == "empty":
        item["visible"] = ""
    elif change == "skip":
        item["status"] = "skipped"
    elif change == "version":
        item["before"] += 1
    elif change == "request":
        item["request"]["path"] = "/wrong"
    elif change == "image":
        (folder / item["image"]).unlink()
    elif change == "hash":
        item["sha256"] = "0" * 64
    elif change == "product":
        api["status"] = "failed"
    elif change == "consumer":
        api["sample"]["consumer"] = False
    elif change == "foreign":
        save(folder / "other-case.json", api)
    elif change == "build":
        (folder / "build.log").unlink()
    elif change == "sample":
        api["sample"] = {}
    elif change in ("outcome", "response"):
        req = item["request"]
        req["result"]["net_profit_minor"] = 777
        if change == "outcome":
            req["response_sha256"] = runner.digest(json.dumps(req["result"], separators=(",", ":")).encode())
    elif change == "effect":
        api["effects"]["signatures"] += 1
    elif change.endswith("_log"):
        xml = folder / "product.xml"
        tag = "failure" if change == "failed_log" else "skipped"
        xml.write_text("<testsuite/>" if change == "empty_log" else xml.read_text().replace(
            " />", f"><{tag}/></testcase>", 1))
    save(file, item)
    save(api_file, api)
    if change == "missing":
        file.unlink()
    # Even a recomputed public index must not excuse an incorrect semantic record.
    receipt = read(folder / "receipt.json")
    before = runner.index(folder)
    save(folder / "receipt.json", {**receipt, "originals": before})
    with pytest.raises(ValueError):
        verify(folder, b)
    assert runner.index(folder) == before


def test_partial_report_never_promotes_an_unrun_case(tmp_path):
    report = runner.report(tmp_path, {}, "failed")
    assert report["result"] == "not_passed" and set(report["cases"]) == set(PLAN)
    assert {entry["status"] for entry in report["cases"].values()} == {"not_run"}


def test_no_listener_outside_hosted_dispatch(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(ValueError, match="hosted run"):
        runner.capture(None, None, {}, "", {}, [])
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setenv("GITHUB_REPOSITORY", runner.REPO)
    for event in ("workflow_dispatch", "pull_request"):
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
        runner.hosted()
    for key, bad in (
        ("GITHUB_EVENT_NAME", "push"),
        ("RUNNER_ENVIRONMENT", "self-hosted"),
        ("GITHUB_REPOSITORY", "other/repo"),
    ):
        monkeypatch.setenv(key, bad)
        with pytest.raises(ValueError, match="hosted run"):
            runner.hosted()
        monkeypatch.setenv(key, "pull_request" if key == "GITHUB_EVENT_NAME" else
                           "github-hosted" if key == "RUNNER_ENVIRONMENT" else runner.REPO)


def test_workflow_dispatch_and_artifact_policy():
    import re
    import yaml
    wf_dir = runner.TOOL / ".github/workflows"
    assert [p.name for p in wf_dir.glob("ux5-member*.yml")] == ["ux5-member-browser.yml"]
    raw_text = (wf_dir / "ux5-member-browser.yml").read_text(encoding="utf-8")
    assert "secrets." not in raw_text
    workflow = yaml.load(raw_text, Loader=yaml.BaseLoader)
    assert workflow["permissions"] == {"contents": "read"}
    pr = workflow["on"]["pull_request"]
    assert pr["branches"] == ["dev"]
    assert ".github/workflows/ux5-member-browser.yml" in pr["paths"]
    assert "tools/ux5-member-browser/**" in pr["paths"]
    assert workflow["on"]["workflow_dispatch"]["inputs"]["product_sha"]["default"] == runner.PINNED_PRODUCT_SHA
    job = workflow["jobs"]["member"]
    assert runner.REPO in job["if"] and "github.event.pull_request.head.repo.full_name == github.repository" in job["if"]
    assert "github.event_name == 'workflow_dispatch'" in job["if"]
    assert job["strategy"]["fail-fast"] == "false"
    matrix = {(row["os"], row["lane"], row["browser"]) for row in job["strategy"]["matrix"]["include"]}
    assert matrix == {("ubuntu-24.04", "linux-chrome", "chrome"), ("windows-latest", "windows-edge", "msedge")}
    assert runner.PINNED_PRODUCT_SHA in job["env"]["PRODUCT_SHA"]
    assert "github.event.pull_request.head.sha" in job["env"]["TOOL_SHA"]
    steps = job["steps"]
    # No step may be skipped based on event type (e.g. workflow_dispatch-only gates).
    for step in steps:
        cond = step.get("if", "")
        assert "workflow_dispatch" not in cond and "github.event_name" not in cond, f"event gate on step: {step}"
    actions = [step for step in steps if "uses" in step]
    assert all(re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", x["uses"]) for x in actions)
    checkouts = [x for x in steps if x.get("uses", "").startswith("actions/checkout@")]
    assert [x["with"]["path"] for x in checkouts] == ["tool", "product"]
    assert [x["with"]["ref"] for x in checkouts] == ["${{ env.TOOL_SHA }}", "${{ env.PRODUCT_SHA }}"]
    assert checkouts[0]["with"].get("fetch-depth") == "0"
    assert all(x["with"]["persist-credentials"] == "false" for x in checkouts)
    skip_cond = "steps.skip_check.outputs.skip != 'true'"
    always_skip_cond = "always() && steps.skip_check.outputs.skip != 'true'"
    assert checkouts[1].get("if") == skip_cond
    autocrlf_idx = next(i for i, s in enumerate(steps) if "core.autocrlf false" in s.get("run", ""))
    assert autocrlf_idx < steps.index(checkouts[0])
    skip_steps = [s for s in steps if "run_member.py check-skip" in s.get("run", "")]
    assert len(skip_steps) == 1 and skip_steps[0].get("id") == "skip_check" and "if" not in skip_steps[0]
    offline_steps = [s for s in steps if "test_member.mjs" in s.get("run", "") and "test_receipt.py" in s.get("run", "")]
    assert len(offline_steps) == 1 and "if" not in offline_steps[0]
    for needle in (
        "run_member.py init evidence",
        "run_member.py bind evidence --product product",
        "cd product/apps/admin",
        "run_member.py capture evidence --product product",
    ):
        found = [s for s in steps if needle in s.get("run", "")]
        assert len(found) == 1 and found[0].get("if") == skip_cond, f"step must be gated only by skip_check: {needle}"
    build_step = next(s for s in steps if "cd product/apps/admin" in s.get("run", ""))
    assert "npm run build" in build_step["run"]
    assert "npm install --prefix" not in "\n".join(x.get("run", "") for x in steps)
    verify_step = next(s for s in steps if "run_member.py verify evidence --product product" in s.get("run", ""))
    assert verify_step.get("if") == always_skip_cond
    record_step = next(s for s in steps if "run_member.py record evidence --product product" in s.get("run", ""))
    assert record_step.get("if") == always_skip_cond
    upload = next(x for x in actions if x["uses"].startswith("actions/upload-artifact@"))
    assert upload.get("if") == always_skip_cond
    assert steps.index(verify_step) < steps.index(upload) < steps.index(record_step)
    assert upload["with"]["if-no-files-found"] == "error"
    for token in ("${{ env.LANE }}", "${{ env.TOOL_SHA }}", "${{ github.run_id }}", "${{ github.run_attempt }}"):
        assert token in upload["with"]["name"]
    commands = "\n".join(x.get("run", "") for x in steps)
    assert "git apply" not in commands


def _make_receipt_for_record(originals, tmp_path, *, name, lane, tool_sha, product_sha, run, attempt, fail_case=None,
                             fail_post_only_case=None):
    import shutil
    source, _ = originals
    folder = tmp_path / name
    shutil.copytree(source, folder)
    platform, browser = runner.TARGETS[lane]
    b = dict(repository=runner.REPO, product_sha=product_sha, tool_sha=tool_sha,
             product_tree="c" * 40, tool_tree="d" * 40, run=run, attempt=attempt,
             lane=lane, platform=platform, browser=browser)
    save(folder / "binding.json", b)
    for cid, steps in PLAN.items():
        case_file = folder / (cid + ".json")
        cdata = read(case_file)
        cdata["binding"] = b
        if cid == fail_case:
            cdata["status"] = "failed"
            cdata["failures"] = ["AssertionError: missing consumer"]
        if cid == fail_post_only_case:
            cdata["status"] = "failed"
            cdata["failures"] = ["AssertionError: post-browser check failed"]
        save(case_file, cdata)
        for step in steps:
            sfile = folder / f"{cid}.{step.name}.json"
            sdata = read(sfile)
            sdata["binding"] = b
            sdata["browser"] = browser
            if cid == fail_case and step.name == "unknown":
                sdata["status"] = "failed"
                sdata["error"] = "AssertionError: missing consumer"
            save(sfile, sdata)
    xml = folder / "product.xml"
    text = xml.read_text()
    for target in (fail_case, fail_post_only_case):
        if target:
            text = text.replace(
                f'<testcase name="test_product[{target}]" />',
                f'<testcase name="test_product[{target}]"><failure>failed</failure></testcase>',
            )
    xml.write_text(text)
    product_status = "failed" if (fail_case or fail_post_only_case) else "passed"
    receipt = runner.report(folder, b, product_status)
    save(folder / "receipt.json", receipt)
    receipt_sha = runner.digest((folder / "receipt.json").read_bytes())
    return folder, b, receipt, receipt_sha


def test_record_round_trip_passed_and_failed(originals, tmp_path):
    tool_sha = "1" * 40
    folder_ok, b_ok, receipt_ok, sha_ok = _make_receipt_for_record(
        originals, tmp_path, name="rec-ok", lane="linux-chrome", tool_sha=tool_sha,
        product_sha=runner.PINNED_PRODUCT_SHA, run="42", attempt="1",
    )
    block_ok = runner.build_record(receipt_ok, sha_ok)
    parsed_ok = runner.parse_readme(block_ok + "\n\n" + runner.build_record(
        *_make_receipt_for_record(
            originals, tmp_path, name="rec-ok-win", lane="windows-edge", tool_sha=tool_sha,
            product_sha=runner.PINNED_PRODUCT_SHA, run="42", attempt="1",
        )[2:],
    ))
    assert parsed_ok["lanes"]["linux-chrome"]["verify_exit"] == "0"
    assert parsed_ok["lanes"]["windows-edge"]["verify_exit"] == "0"
    assert block_ok.startswith("<!-- evidence linux-chrome ")

    # Product failed including one case failing only in post-browser Python assertions (all steps passed).
    folder_fail, b_fail, receipt_fail, sha_fail = _make_receipt_for_record(
        originals, tmp_path, name="rec-fail", lane="linux-chrome", tool_sha=tool_sha,
        product_sha=runner.PINNED_PRODUCT_SHA, run="43", attempt="2",
        fail_case="UX5-UC-10-B-N01", fail_post_only_case="UX5-UC-09-C-E01",
    )
    assert runner.check_integrity(folder_fail, b_fail)["product_status"] == "failed"
    receipt_fail["cases"]["UX5-UC-10-B-N01"]["first_failure"] = "unknown: Call log: \x1b[2mwaiting\x1b[22m"
    block_fail = runner.build_record(receipt_fail, sha_fail)
    assert "\x1b" not in block_fail
    assert "| `UX5-UC-09-C-E01` | failed | 2/2 |" in block_fail
    assert "| `UX5-UC-10-B-N01` | failed | 5/6 | unknown: Call log: waiting |" in block_fail

    # Reject wrong product SHA and nonzero side effects.
    bad_prod = json.loads(json.dumps(receipt_ok))
    bad_prod["binding"]["product_sha"] = "f" * 40
    with pytest.raises(ValueError, match="record product SHA"):
        runner.build_record(bad_prod, sha_ok)
    bad_fx = json.loads(json.dumps(receipt_ok))
    bad_fx["summary"]["effects"]["sent"] = 1
    with pytest.raises(ValueError, match="unexpected side effects"):
        runner.build_record(bad_fx, sha_ok)
    # Corrupted PNG fails check_integrity before record emits anything.
    (folder_ok / "UX5-UC-09-A-E01.grant.png").write_bytes(b"bad")
    with pytest.raises(ValueError):
        runner.check_integrity(folder_ok, b_ok)


@pytest.mark.parametrize("mut_kind,value", [
    ("delete", None),
    ("set", None),
    ("set", {"signatures": 0, "publications": 0}),
    ("set", {"signatures": 0, "publications": 0, "sent": 0, "extra": 0}),
    ("set", {"signatures": False, "publications": 0, "sent": 0}),
    ("set", {"signatures": "0", "publications": 0, "sent": 0}),
    ("set", {"signatures": 1, "publications": 0, "sent": 0}),
])
def test_reject_unmeasured_or_invalid_side_effects(originals, tmp_path, mut_kind, value):
    tool_sha = "1" * 40
    folder, b, _, _ = _make_receipt_for_record(
        originals, tmp_path, name=f"bad-fx-{mut_kind}", lane="linux-chrome", tool_sha=tool_sha,
        product_sha=runner.PINNED_PRODUCT_SHA, run="55", attempt="1", fail_case="UX5-UC-10-B-N01",
    )
    case_file = folder / "UX5-UC-10-B-N01.json"
    cdata = read(case_file)
    if mut_kind == "delete":
        cdata.pop("effects", None)
    else:
        cdata["effects"] = value
    save(case_file, cdata)
    receipt = runner.report(folder, b, "failed")
    save(folder / "receipt.json", receipt)
    receipt_sha = runner.digest((folder / "receipt.json").read_bytes())
    if value != {"signatures": 1, "publications": 0, "sent": 0}:
        assert receipt["summary"]["effects"] is None
    with pytest.raises(ValueError, match="unexpected side effects"):
        runner.check_integrity(folder, b)
    with pytest.raises(ValueError):
        verify(folder, b)
    with pytest.raises(ValueError, match="unexpected side effects"):
        runner.build_record(receipt, receipt_sha)


def test_reject_product_xml_contradicting_case_json(originals, tmp_path):
    tool_sha = "1" * 40
    # 1. Passing 09-A-E01 JSON vs <error> in product.xml
    folder_err, b_err, _, _ = _make_receipt_for_record(
        originals, tmp_path, name="xml-error", lane="linux-chrome", tool_sha=tool_sha,
        product_sha=runner.PINNED_PRODUCT_SHA, run="60", attempt="1", fail_case="UX5-UC-10-B-N01",
    )
    xml_err = folder_err / "product.xml"
    xml_err.write_text(xml_err.read_text().replace(
        '<testcase name="test_product[UX5-UC-09-A-E01]" />',
        '<testcase name="test_product[UX5-UC-09-A-E01]"><error message="injected">boom</error></testcase>',
    ))
    rec_err = runner.report(folder_err, b_err, "failed")
    save(folder_err / "receipt.json", rec_err)
    assert rec_err["cases"]["UX5-UC-09-A-E01"]["status"] == "failed"
    with pytest.raises(ValueError, match="product.xml disagrees"):
        runner.check_integrity(folder_err, b_err)
    with pytest.raises(ValueError):
        verify(folder_err, b_err)

    # 2. Passing 09-A-E01 JSON vs <failure> in product.xml
    folder_fail, b_fail, _, _ = _make_receipt_for_record(
        originals, tmp_path, name="xml-failure", lane="linux-chrome", tool_sha=tool_sha,
        product_sha=runner.PINNED_PRODUCT_SHA, run="61", attempt="1", fail_case="UX5-UC-10-B-N01",
    )
    xml_fail = folder_fail / "product.xml"
    xml_fail.write_text(xml_fail.read_text().replace(
        '<testcase name="test_product[UX5-UC-09-A-E01]" />',
        '<testcase name="test_product[UX5-UC-09-A-E01]"><failure>bad</failure></testcase>',
    ))
    save(folder_fail / "receipt.json", runner.report(folder_fail, b_fail, "failed"))
    with pytest.raises(ValueError, match="product.xml disagrees"):
        runner.check_integrity(folder_fail, b_fail)

    # 3. Failed 10-B-N01 JSON vs passing in product.xml
    folder_pass, b_pass, _, _ = _make_receipt_for_record(
        originals, tmp_path, name="xml-pass-contradict", lane="linux-chrome", tool_sha=tool_sha,
        product_sha=runner.PINNED_PRODUCT_SHA, run="62", attempt="1", fail_case="UX5-UC-10-B-N01",
    )
    xml_pass = folder_pass / "product.xml"
    xml_pass.write_text(xml_pass.read_text().replace(
        '<testcase name="test_product[UX5-UC-10-B-N01]"><failure>failed</failure></testcase>',
        '<testcase name="test_product[UX5-UC-10-B-N01]" />',
    ))
    save(folder_pass / "receipt.json", runner.report(folder_pass, b_pass, "failed"))
    with pytest.raises(ValueError, match="product.xml disagrees"):
        runner.check_integrity(folder_pass, b_pass)

    # 4. All XML cases pass while receipt product_status is "failed"
    folder_st, b_st, _, _ = _make_receipt_for_record(
        originals, tmp_path, name="xml-status-mismatch", lane="linux-chrome", tool_sha=tool_sha,
        product_sha=runner.PINNED_PRODUCT_SHA, run="63", attempt="1",
    )
    save(folder_st / "receipt.json", runner.report(folder_st, b_st, "failed"))
    with pytest.raises(ValueError, match="product_status disagrees with product.xml"):
        runner.check_integrity(folder_st, b_st)

    # 5. Unexpected child tag in product.xml
    folder_tag, b_tag, _, _ = _make_receipt_for_record(
        originals, tmp_path, name="xml-unknown-tag", lane="linux-chrome", tool_sha=tool_sha,
        product_sha=runner.PINNED_PRODUCT_SHA, run="64", attempt="1",
    )
    xml_tag = folder_tag / "product.xml"
    xml_tag.write_text(xml_tag.read_text().replace(
        '<testcase name="test_product[UX5-UC-09-A-E01]" />',
        '<testcase name="test_product[UX5-UC-09-A-E01]"><mystery /></testcase>',
    ))
    save(folder_tag / "receipt.json", runner.report(folder_tag, b_tag, "passed"))
    with pytest.raises(ValueError, match="unexpected product.xml child"):
        runner.check_integrity(folder_tag, b_tag)


def _reseal_block(block, mutate):
    import re
    m = re.fullmatch(
        r"<!-- evidence ([a-z0-9-]+) ([0-9a-f]{64}) -->\n(.*)\n<!-- /evidence \1 -->",
        block.strip(),
        re.S,
    )
    assert m
    lane, _, body = m.groups()
    new_body = mutate(body)
    assert new_body != body, "mutation was a no-op"
    tables = runner.read_tables(lane, new_body)
    sig = runner.record_digest(lane, tables)
    return f"<!-- evidence {lane} {sig} -->\n{new_body}\n<!-- /evidence {lane} -->"


def test_check_skip_readme_only_and_negative_cases(originals, tmp_path, monkeypatch):
    import re
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(path, *args):
        return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()

    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Synthetic")
    git(repo, "config", "user.email", "test@example.invalid")
    for rel in (runner.README_REL, "tools/ux5-member-browser/run_member.py",
                ".github/workflows/ux5-member-browser.yml", "other.md"):
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("base\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "commit A")
    commit_a = git(repo, "rev-parse", "HEAD")

    _, _, rec_l, sha_l = _make_receipt_for_record(
        originals, tmp_path, name="skip-l", lane="linux-chrome", tool_sha=commit_a,
        product_sha=runner.PINNED_PRODUCT_SHA, run="900", attempt="1", fail_case="UX5-UC-10-B-N01",
    )
    _, _, rec_w, sha_w = _make_receipt_for_record(
        originals, tmp_path, name="skip-w", lane="windows-edge", tool_sha=commit_a,
        product_sha=runner.PINNED_PRODUCT_SHA, run="900", attempt="1", fail_case="UX5-UC-10-B-N01",
    )
    block_l = runner.build_record(rec_l, sha_l)
    block_w = runner.build_record(rec_w, sha_w)
    readme_text = f"base\n\n## 收證紀錄\n\n{block_l}\n\n{block_w}\n"

    def write_commit_b(text, extra=None):
        git(repo, "reset", "-q", "--hard", commit_a)
        (repo / runner.README_REL).write_text(text, encoding="utf-8")
        if extra:
            for rel, content in extra.items():
                (repo / rel).write_text(content, encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "commit B")
        return git(repo, "rev-parse", "HEAD")

    commit_b = write_commit_b(readme_text)
    decision = runner.skip_decision(repo, commit_b, "pull_request")
    assert decision["skip"] is True
    summary = runner.skip_summary(decision)
    assert "略過不算通過" in summary and commit_a in summary and "UX5-UC-10-B-N01" in summary

    # main() check-skip writes GITHUB_OUTPUT and GITHUB_STEP_SUMMARY cleanly.
    out_file = tmp_path / "gh_out"
    sum_file = tmp_path / "gh_sum"
    monkeypatch.setattr(runner, "TOOL", repo)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(sum_file))
    monkeypatch.setattr("sys.argv", ["run_member.py", "check-skip", "--tool-sha", commit_b])
    runner.main()
    assert out_file.read_text() == "skip=true\n"
    assert "略過不算通過" in sum_file.read_text(encoding="utf-8")

    # Events other than pull_request always collect.
    for event in ("workflow_dispatch", "push", ""):
        assert runner.skip_decision(repo, commit_b, event)["skip"] is False

    # Same commit A, invalid SHA, and mismatched HEAD always collect.
    assert runner.skip_decision(repo, commit_a, "pull_request")["skip"] is False
    assert runner.skip_decision(repo, "bad", "pull_request")["skip"] is False
    assert runner.skip_decision(repo, "0" * 40, "pull_request")["skip"] is False

    # Shallow clone always collects.
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", repo.as_uri(), str(shallow)], check=True)
    assert runner.skip_decision(shallow, commit_b, "pull_request")["skip"] is False

    # Any non-README change between A and B forces full collection.
    for rel in ("tools/ux5-member-browser/run_member.py",
                ".github/workflows/ux5-member-browser.yml", "other.md"):
        b_dirty = write_commit_b(readme_text, extra={rel: "changed\n"})
        assert runner.skip_decision(repo, b_dirty, "pull_request")["skip"] is False

    # Unreachable / non-existent ancestor A forces collection.
    bad_a = _reseal_block(block_l, lambda body: body.replace(commit_a, "a" * 40))
    bad_aw = _reseal_block(block_w, lambda body: body.replace(commit_a, "a" * 40))
    assert runner.skip_decision(repo, write_commit_b(f"{bad_a}\n\n{bad_aw}\n"), "pull_request")["skip"] is False

    # Missing lane, duplicate lane, extra marker, mismatched run/attempt/receipt, tampered digest.
    for bad_text in (
        block_l + "\n",
        f"{block_l}\n\n{block_l}\n",
        f"{block_l}\n\n{block_w}\n<!-- evidence extra -->\n",
        f"{block_l}\n\n{_reseal_block(block_w, lambda b: b.replace('`900`', '`901`', 1))}\n",
        f"{block_l}\n\n{_reseal_block(block_w, lambda b: b.replace('`1`', '`2`', 1))}\n",
        f"{block_l}\n\n{_reseal_block(block_w, lambda b: b.replace(sha_w, sha_l))}\n",
        f"{block_l}\n\n{block_w.replace('UX5-UC-10-B-N01', 'UX5-UC-10-B-E01', 1)}\n",
    ):
        assert runner.skip_decision(repo, write_commit_b(bad_text), "pull_request")["skip"] is False

    # Tampered fields WITH recomputed digest must still fail semantic consistency checks.
    bad_mutations = [
        lambda b: b.replace(runner.PINNED_PRODUCT_SHA, "f" * 40),
        lambda b: b.replace("| verify 退出碼 | `1` |", "| verify 退出碼 | `0` |"),
        lambda b: b.replace("| `UX5-UC-10-B-N01` | failed | 5/6 |", "| `UX5-UC-10-B-N01` | passed | 5/6 |"),
        lambda b: b.replace("| `0 / 0 / 0` |", "| `1 / 0 / 0` |"),
        lambda b: b.replace("| `S10.2` | 會員未提供執行資料 | failed |", "| `S10.2` | 會員未提供執行資料 | skipped |"),
        lambda b: re.sub(r"(\| `S10\.2` \| 會員未提供執行資料 \| failed \| [^|]+ \| )[^|]+ \|", r"\1- |", b),
    ]
    for mut in bad_mutations:
        tampered_l = _reseal_block(block_l, mut)
        tampered_w = _reseal_block(block_w, mut)
        assert runner.skip_decision(repo, write_commit_b(f"{tampered_l}\n\n{tampered_w}\n"), "pull_request")["skip"] is False
    # Check GITHUB_OUTPUT for skip=false path (no summary appended).
    out_false = tmp_path / "gh_out_false"
    sum_false = tmp_path / "gh_sum_false"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_false))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(sum_false))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setattr("sys.argv", ["run_member.py", "check-skip", "--tool-sha", commit_b])
    runner.main()
    assert out_false.read_text() == "skip=false\n"
    assert not sum_false.exists()


def admin_input(p, case, name, sample):
    step = next(step for step in PLAN["UX5-UC-" + case] if step.name == name)
    path = step.path.format(**sample)
    paths = ["/health/ready", "/internal/platform/dev-identities", path]
    if step.screen == runner.R:
        paths.append("/api/v1/decision-cases")
        if name != "researchDenied":
            paths.append(path + "/source-status")
    else:
        paths.append(path + "/withdrawable-authorizations")
    responses = {}
    for url in paths:
        res = p.client.get(url, headers=qa.auth(step.role) if url.startswith("/api/") else {})
        assert res.status_code == (403 if name == "researchDenied" and url.startswith("/api/") else 200), url
        headers = {k: res.headers[k] for k in ("etag", "x-correlation-id") if k in res.headers}
        responses[url] = dict(result=res.json(), status=res.status_code, headers=headers)
    return dict(name=name, role=step.role, sample=sample.copy(), responses=responses, path=path)


def compiled_admin(*inputs):
    subprocess.run(["node", runner.HERE / "test_member.mjs", "--dom"], check=True, timeout=180,
                   input=json.dumps(inputs), text=True, encoding="utf-8", cwd=ROOT)


def test_offline_terminated_list_and_other_member(portfolio):
    p = portfolio
    s = sample_for(p)
    withdrawal(p, "09-C-E02", s, lambda: compiled_admin(
        admin_input(p, "09-C-E02", "noService", s), admin_input(p, "10-B-E01", "denied", s)))
    assert not p.world.failures


def test_offline_updated_profile_and_research_denial(portfolio):
    p = portfolio
    s = sample_for(p)
    advice(p, "10-A-E02", s, lambda: compiled_admin(
        admin_input(p, "10-A-E02", "changed", s), admin_input(p, "10-A-E02", "researchDenied", s)))
    assert not p.world.failures


def test_offline_blocked_source_labels(portfolio):
    p = portfolio
    s = sample_for(p)
    binding, event = decision_sample(p, "10-A-E02", s)
    inbox = p.world.service("M05", "delivery_decisions")
    inputs = []
    for state in ("expired", "withdrawn"):
        if inputs:
            record = p.receive(p.event(binding))
            p.act(record, "take")
            event = record.json()["event"]
            s.update(case=record.json()["id"], decision=event["event_id"])
        key = EventKey(p.world.tenant_id, **event["portfolio"], event_id=s["decision"],
                       event_version=event["event_version"])
        inbox.intake.source_authority.conditions[key] = SourceCondition(key, state, 1, utc_now())
        assert inbox.apply_source_notices() == 1
        observed = admin_input(p, "10-A-E02", "changed", s)
        assert observed["responses"][observed["path"] + "/source-status"]["result"]["source"]["state"] == state
        inputs.append(observed)
    compiled_admin(*inputs)
    assert not p.world.failures


@pytest.mark.parametrize("field", ["revision_id", "conversation_ref", "base_artifact_ref"])
def test_offline_revision_callback_rejects_wrong_scope(portfolio, field):
    p = portfolio
    s = sample_for(p)
    before = p.footprint()
    decision_sample(p, "10-A-E01", s)
    callback = prepare_revision(p, s)
    assert callback and not s.get("gap")
    wrong = str(uuid4())
    callback[field] = wrong if field == "revision_id" else {**callback[field], "external_id": wrong}
    assert post_revision_callback(p, callback) == "quarantined"
    revision = workspace_revision(p, s)
    assert revision["state"] == "running" and revision["result_artifact_ref"] is None
    assert not revision["significant_diff"] and not revision["diff_summary"]
    assert not p.world.modules["M06"].repository.read(lambda state: state.revision_results)
    assert all(p.footprint()[k] == before[k] == 0 for k in ("signatures", "publications", "sent"))
    assert not p.world.failures


def test_offline_excluded_research(portfolio):
    p = portfolio
    s = sample_for(p)
    before = p.footprint()

    def observe(through=None):
        if through == "unsupported":
            compiled_admin(admin_input(p, "10-A-E01", "unsupported", s))
        else:
            assert s["revision_origin"] == "synthetic_servant_input"
            servant = p.world.service("M06", "servant")
            assert servant.submitted_job_count(s["revision"]) == 1
            assert servant.get_revision_status(str(uuid4())).status == "unknown"
            revision = workspace_revision(p, s)
            actual = p.get("analyst", "/revision-requests/" + s["revision"])
            assert actual["state"] == revision["state"] == s["revision_state"] == "completed"
            assert actual["result_artifact_ref"] == revision["result_artifact_ref"] == s["revision_result"]
            assert revision["significant_diff"] is True and revision["diff_summary"] == list(REVISION_CHANGES)
            assert p.world.modules["M06"].repository.read(lambda state: len(state.revision_results)) == 1
            diff = p.world.service("M06", "diff")
            assert diff.diff(s["revision_base"]["checksum_sha256"], actual["result_content_sha256"]) == REVISION_CHANGES
            assert not diff.diff("0" * 64, actual["result_content_sha256"])
            decision = p.decision(s["case"]).json()
            assert decision["review_case_id"] == s["review"] and decision["candidate_id"] == s["revision_base"]["external_id"]
            observed = admin_input(p, "10-A-E01", "revision", s)
            observed["revision"] = revision
            compiled_admin(observed)

    advice(p, "10-A-E01", s, observe)
    assert not s.get("gap")
    assert all(p.footprint()[k] == before[k] == 0 for k in ("signatures", "publications", "sent"))
    assert not p.world.failures


def test_offline_supported_and_private_research(portfolio):
    p = portfolio
    s = sample_for(p)
    before = p.footprint()

    def observe(through=None):
        assert s.get("shared_report") and not s.get("gap"), s.get("gap")
        if through == "supported":
            compiled_admin(admin_input(p, "10-A-N01", "supported", s))
        else:
            assert s["report"] != s["shared_report"]
            assert p.can_read(s["report"]) and not p.can_read(s["report"], OTHER)

    advice(p, "10-A-N01", s, observe)
    p.other_member()
    assert not p.can_read(s["report"], OTHER)
    p.get(OTHER, p.route, status=404)
    p.change_profile()
    assert not p.can_read(s["report"])
    assert all(p.footprint()[k] == before[k] == 0 for k in ("signatures", "publications", "sent"))
    assert not p.world.failures


def test_offline_unwired_reads_stay_unwired(portfolio):
    p = portfolio
    s = sample_for(p)
    binding, event = decision_sample(p, "10-A-N01", s)
    inbox = p.world.service("M05", "delivery_decisions")
    p.patch.setattr(inbox, "_explain_exclusions", None)
    research_input(p, s, event, "long")
    assert "M05" in s.pop("gap") and inbox._explain_exclusions is None
    assert p.decision(s["case"]).json()["formal_research"] == []
    publications = p.world.service("M09", "publications")
    p.patch.setattr(publications, "report_eligibility", None)
    private_research_input(p, s, binding, event)
    assert "M09" in s.pop("gap") and publications.report_eligibility is None
    assert not p.view(MEMBER)["decisions"]
    for target, name in [(p.world.modules["M06"], "consumer"), (p.world.service("M06", "service"), "webhook_secrets")]:
        with p.patch.context() as patch:
            patch.setattr(target, name, None)
            revision_input(p, s)
            assert "M06" in s.pop("gap") and getattr(target, name) is None
    p.patch.delitem(p.world.modules["M06"].services, "diff")
    revision_input(p, s)
    assert "M06" in s["gap"] and p.world.service("M06", "diff") is None
    assert not p.decision(s["case"]).json()["review_case_id"]
    assert not p.world.failures
