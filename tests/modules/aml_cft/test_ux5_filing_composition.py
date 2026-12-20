"""UX5-AML-DEV-6. Native M04 plugin composition with SyntheticFilingProvider."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
import pytest

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.aml_cft import http, plugin
from modules.aml_cft.domain import (
    ActorContext,
    DependencyUnavailableError,
    DomainError,
    FilingDocument,
    FilingIntent,
    FilingReceipt,
)
from modules.aml_cft.http import M04Controller
from modules.aml_cft.ports import (
    FakeApplicationAccess,
    FakeEvidenceStore,
    FakeScreeningProvider,
)
from modules.aml_cft.repository import InMemoryRepository
from modules.aml_cft.service import AmlCftService
from modules.aml_cft.synthetic_filing import SyntheticFilingProvider, synthetic_filing_for

from conftest import APPLICATION_B, CUSTOMER_B, OTHER_TENANT


ROOT = Path(__file__).resolve().parents[3]
CONTENT = " 合成模組組裝申報\r\n事實清單\n"
_EVENT_VALIDATOR = Draft202012Validator(
    json.loads((ROOT / "events/schemas/aml.case_changed.v1.schema.json").read_text(encoding="utf-8")),
    format_checker=FormatChecker(),
)


def _actors(tenant_id: str) -> dict[str, ActorContext]:
    return {
        "officer": ActorContext(tenant_id, str(uuid4()), frozenset({"aml_officer"}), principal_type="staff"),
        "officer_b": ActorContext(tenant_id, str(uuid4()), frozenset({"aml_officer"}), principal_type="staff"),
        "supervisor": ActorContext(tenant_id, str(uuid4()), frozenset({"aml_supervisor"}), principal_type="staff"),
        "adapter": ActorContext(tenant_id, str(uuid4()), frozenset({"aml_adapter"}), principal_type="service"),
        "sales": ActorContext(tenant_id, str(uuid4()), frozenset({"sales"}), principal_type="staff"),
        "company_acceptor": ActorContext(
            tenant_id, str(uuid4()), frozenset({"company_acceptor"}), principal_type="staff"
        ),
    }


def _bootstrap_m04(environment: str = "test"):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment=environment, synthetic_providers=True))
    m04_status = next(row for row in runtime.module_statuses if row.module_id == "M04")
    assert m04_status.status == "loaded"
    world = existing_world(runtime)
    assert world is not None
    return SimpleNamespace(
        runtime=runtime,
        world=world,
        service=world.service("M04", "service"),
        repository=world.modules["M04"].repository,
        filing_provider=world.service("M04", "filing_provider"),
        evidence=world.service("M04", "service").evidence,
        applications=world.service("M04", "applications"),
        tenant_id=world.tenant_id,
    )


def _open_case(
    composed,
    actors: dict[str, ActorContext],
    *,
    tenant_id: str | None = None,
    application_id: str | None = None,
    customer_id: str | None = None,
) -> tuple[str, str, str]:
    tenant = tenant_id or composed.tenant_id
    app_id = application_id or str(uuid4())
    cust_id = customer_id or str(uuid4())
    composed.applications.register(tenant, app_id, cust_id)

    if tenant == composed.tenant_id:
        id_asset = composed.world.register_asset(
            f"identity-{app_id}", content="合成身分文件", classification="aml_restricted"
        )
        hit_asset = composed.world.register_asset(
            f"hit-{app_id}", content="合成名單比對摘要", classification="aml_restricted"
        )
        id_asset_id = id_asset.asset_id
        hit_asset_id = hit_asset.asset_id
        hit_sha = hit_asset.sha256
    else:
        id_asset_id = str(uuid4())
        hit_asset_id = str(uuid4())
        composed.evidence.add(tenant, id_asset_id, restricted_preview="他租戶合成身分")
        composed.evidence.add(tenant, hit_asset_id, restricted_preview="他租戶合成比對摘要")
        hit_sha = composed.evidence.restricted_sha256(tenant, hit_asset_id)

    now = datetime.now(timezone.utc)
    screening = composed.service.start_aml_screening(
        actors["officer"],
        {
            "application_id": app_id,
            "customer_id": cust_id,
            "kyc_submission_id": str(uuid4()),
            "screening_policy_version": "policy-v1",
            "scope": ["sanctions"],
            "restricted_identity_asset_id": id_asset_id,
            "reason_code": "application_intake",
        },
        idempotency_key=f"scr-{app_id}",
    ).data
    composed.service.receive_aml_screening(
        actors["adapter"],
        {
            "event_id": str(uuid4()),
            "screening_id": screening["id"],
            "provider_ref": "synthetic-watchlist:sanctions",
            "list_version": "list-v1",
            "screened_at": now.isoformat(),
            "result": "possible_match",
            "restricted_result_asset_id": hit_asset_id,
            "result_sha256": hit_sha,
        },
        idempotency_key=f"cb-{app_id}",
        webhook_timestamp=str(int(now.timestamp())),
        webhook_nonce="n" * 32,
        integration_key_id="integration-adapter-001",
    )
    cases = composed.service.list_aml_cases(actors["officer"], reference=app_id).data["items"]
    assert len(cases) == 1
    return cases[0]["id"], hit_asset_id, app_id


def _draft_and_approve(
    service: AmlCftService,
    actors: dict[str, ActorContext],
    case_id: str,
    evidence_id: str,
    *,
    content: str = CONTENT,
    version: int = 1,
    key_prefix: str = "flow",
) -> tuple[dict, dict]:
    draft = service.command_aml_filing(
        actors["officer"],
        case_id,
        {"action": "draft", "content": content, "restricted_evidence_ids": [evidence_id]},
        expected_version=version,
        idempotency_key=f"{key_prefix}-draft",
    ).data
    approved = service.command_aml_filing(
        actors["supervisor"],
        case_id,
        {
            "action": "approve",
            "revision": draft["revision"],
            "document_sha256": draft["document_sha256"],
            "reason": "合成覆核核准",
        },
        expected_version=version + 1,
        idempotency_key=f"{key_prefix}-approve",
    ).data
    return draft, approved


def _submit_payload(approved: dict) -> dict:
    return {
        "action": "submit",
        "revision": approved["revision"],
        "approval_sha256": approved["approval_sha256"],
    }


@pytest.mark.parametrize("environment", ["development", "test"])
def test_native_registration_injects_synthetic_filing_and_runs_command_lifecycle(environment):
    composed = _bootstrap_m04(environment)
    provider = composed.filing_provider
    assert isinstance(provider, SyntheticFilingProvider)
    assert callable(getattr(provider, "submit", None))
    assert callable(getattr(provider, "lookup", None))
    assert composed.service.filing_provider is provider
    assert provider.is_fake is True
    assert provider.environment == environment
    assert provider.name == "synthetic-aml-filing"

    actors = _actors(composed.tenant_id)
    case_id, evidence_id, app_id = _open_case(composed, actors)
    before = composed.repository.snapshot()

    draft = composed.service.command_aml_filing(
        actors["officer"],
        case_id,
        {"action": "draft", "content": CONTENT, "restricted_evidence_ids": [evidence_id]},
        expected_version=1,
        idempotency_key="native-draft-001",
    )
    assert draft.status == 200 and draft.data["state"] == "draft" and draft.etag == '"2"'

    self_reviewer = replace(actors["officer"], roles=actors["officer"].roles | actors["supervisor"].roles)
    with pytest.raises(DomainError) as self_denied:
        composed.service.command_aml_filing(
            self_reviewer,
            case_id,
            {
                "action": "approve",
                "revision": 1,
                "document_sha256": draft.data["document_sha256"],
                "reason": "自核",
            },
            expected_version=2,
            idempotency_key="native-self-001",
        )
    assert self_denied.value.status == 403 and self_denied.value.code == "maker_checker_violation"

    approved = composed.service.command_aml_filing(
        actors["supervisor"],
        case_id,
        {
            "action": "approve",
            "revision": 1,
            "document_sha256": draft.data["document_sha256"],
            "reason": "合成異人核決",
        },
        expected_version=2,
        idempotency_key="native-approve-001",
    )
    assert approved.status == 200 and approved.data["state"] == "approved" and approved.etag == '"3"'

    submit_body = _submit_payload(approved.data)
    submitted = composed.service.command_aml_filing(
        actors["officer"],
        case_id,
        submit_body,
        expected_version=3,
        idempotency_key="native-submit-001",
    )
    assert submitted.status == 200 and submitted.etag == '"5"'
    assert submitted.data["state"] == "accepted"
    assert submitted.data["receipt"]["provider"] == provider.name

    replay = composed.service.command_aml_filing(
        actors["officer"],
        case_id,
        submit_body,
        expected_version=3,
        idempotency_key="native-submit-001",
    )
    assert replay.idempotency_replayed is True and replay.data == submitted.data and replay.etag == submitted.etag

    assert composed.service.get_business_clearance(actors["company_acceptor"], app_id).data["decision"] == "pending"
    after = composed.repository.snapshot()
    row, = after.filings[(composed.tenant_id, case_id)]
    assert row.state == "accepted"
    assert row.receipt == provider.receipt_for(composed.tenant_id, row.intent.submission_id)
    assert len(provider.submissions) == 1
    assert provider.lookups == ()
    assert len(after.filing_receipts) == 1
    assert after.clearances == before.clearances

    audits = after.audit_events[len(before.audit_events):]
    assert [a.action for a in audits] == [
        "m04.draft_aml_filing",
        "m04.command_aml_filing",  # rejected maker_checker
        "m04.approve_aml_filing",
        "m04.submit_aml_filing",
        "m04.record_aml_filing_receipt",
        "m04.get_business_clearance",
    ]
    assert audits[1].result == "rejected" and audits[1].reason_code == "maker_checker_violation"
    assert all(a.result == "succeeded" for i, a in enumerate(audits) if i != 1)

    events = list(after.outbox.values())[len(before.outbox):]
    assert len(events) == 4
    assert [e.aggregate_version for e in events] == [2, 3, 4, 5]
    for event in events:
        assert event.event_type == "aml.case_changed" and event.classification == "aml_restricted"
        _EVENT_VALIDATOR.validate(event.envelope())
    assert len(after.idempotency) == len(before.idempotency) + 4

    generic_case = composed.service.get_aml_case(actors["officer"], case_id).data
    exported = json.dumps([e.envelope() for e in events], ensure_ascii=False) + str(audits) + json.dumps(generic_case)
    for restricted in (CONTENT, "合成異人核決", row.intent.submission_id, row.receipt.receipt_id):
        assert restricted not in exported


def test_lost_response_unknown_lookup_and_same_key_replay_recovery():
    composed = _bootstrap_m04("test")
    provider = composed.filing_provider
    actors = _actors(composed.tenant_id)
    case_id, evidence_id, _ = _open_case(composed, actors)
    _, approved = _draft_and_approve(composed.service, actors, case_id, evidence_id)
    submit_body = _submit_payload(approved)
    before_submit = composed.repository.snapshot()

    provider.failure_mode = "lost_response"
    pending = composed.service.command_aml_filing(
        actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="recover-submit-001",
    )
    assert pending.status == 202 and pending.etag == '"4"'
    assert pending.data["state"] == "pending" and pending.data["receipt"] is None
    sub_id = pending.data["submission_id"]
    assert len(provider.submissions) == 1
    assert provider.lookups == ()
    assert provider.receipt_for(composed.tenant_id, sub_id) is not None

    provider.failure_mode = "lookup_unknown"
    still_pending = composed.service.command_aml_filing(
        actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="recover-submit-001",
    )
    assert still_pending.status == 202 and still_pending.idempotency_replayed is True
    assert still_pending.data == pending.data and still_pending.etag == pending.etag
    assert len(provider.submissions) == 1
    assert provider.lookups == ((composed.tenant_id, sub_id),)

    provider.failure_mode = "unavailable"
    still_pending_outage = composed.service.command_aml_filing(
        actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="recover-submit-001",
    )
    assert still_pending_outage.status == 202 and still_pending_outage.data == pending.data
    assert len(provider.submissions) == 1
    assert provider.lookups == ((composed.tenant_id, sub_id),) * 2

    with pytest.raises(DomainError) as locked:
        composed.service.command_aml_filing(
            actors["officer"], case_id, submit_body, expected_version=4, idempotency_key="recover-submit-002",
        )
    assert locked.value.status == 409 and locked.value.code == "filing_locked"

    with pytest.raises(DomainError) as conflict:
        composed.service.command_aml_filing(
            actors["officer"],
            case_id,
            {**submit_body, "approval_sha256": "e" * 64},
            expected_version=3,
            idempotency_key="recover-submit-001",
        )
    assert conflict.value.status == 409 and conflict.value.code == "idempotency_conflict"
    assert len(provider.submissions) == 1 and len(provider.lookups) == 2

    provider.failure_mode = None
    recovered = composed.service.command_aml_filing(
        actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="recover-submit-001",
    )
    assert recovered.status == 200 and recovered.idempotency_replayed is True and recovered.etag == '"5"'
    assert recovered.data["state"] == "accepted"
    assert recovered.data["submission_id"] == sub_id
    assert recovered.data["receipt"]["receipt_id"] == provider.receipt_for(composed.tenant_id, sub_id).receipt_id
    assert len(provider.submissions) == 1
    assert provider.lookups == ((composed.tenant_id, sub_id),) * 3

    settled_replay = composed.service.command_aml_filing(
        actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="recover-submit-001",
    )
    assert settled_replay.idempotency_replayed is True and settled_replay.data == recovered.data
    assert len(provider.submissions) == 1
    assert len(provider.lookups) == 3

    after = composed.repository.snapshot()
    assert len(after.filing_receipts) == 1
    new_audits = after.audit_events[len(before_submit.audit_events):]
    assert [a.action for a in new_audits] == [
        "m04.submit_aml_filing",
        "m04.command_aml_filing",  # rejected filing_locked
        "m04.command_aml_filing",  # rejected idempotency_conflict
        "m04.record_aml_filing_receipt",
    ]
    new_events = list(after.outbox.values())[len(before_submit.outbox):]
    assert [e.aggregate_version for e in new_events] == [4, 5]


def test_outage_before_provider_acceptance_never_resubmits():
    composed = _bootstrap_m04("test")
    provider = composed.filing_provider
    actors = _actors(composed.tenant_id)
    case_id, evidence_id, _ = _open_case(composed, actors)
    _, approved = _draft_and_approve(composed.service, actors, case_id, evidence_id)
    submit_body = _submit_payload(approved)

    provider.failure_mode = "unavailable"
    pending = composed.service.command_aml_filing(
        actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="outage-submit-001",
    )
    assert pending.status == 202 and pending.data["state"] == "pending"
    assert provider.submissions == () and provider.lookups == ()

    provider.failure_mode = None
    replay = composed.service.command_aml_filing(
        actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="outage-submit-001",
    )
    assert replay.status == 202 and replay.idempotency_replayed is True
    assert replay.data == pending.data
    assert provider.submissions == ()
    assert provider.lookups == ((composed.tenant_id, pending.data["submission_id"]),)


def test_correction_chain_and_duplicate_receipt_guard_with_native_adapter(monkeypatch):
    composed = _bootstrap_m04("test")
    provider = composed.filing_provider
    actors = _actors(composed.tenant_id)
    case_id, evidence_id, _ = _open_case(composed, actors)
    _, approved1 = _draft_and_approve(composed.service, actors, case_id, evidence_id)
    submit1_body = _submit_payload(approved1)

    provider.outcome = "correction_required"
    first = composed.service.command_aml_filing(
        actors["officer"], case_id, submit1_body, expected_version=3, idempotency_key="corr-sub-001",
    )
    assert first.status == 200 and first.data["state"] == "correction_required"
    first_receipt_id = first.data["receipt"]["receipt_id"]

    corrected = composed.service.command_aml_filing(
        actors["officer"],
        case_id,
        {
            "action": "correct",
            "correction_of": 1,
            "content": " 合成補正版本二 ",
            "restricted_evidence_ids": [evidence_id],
        },
        expected_version=5,
        idempotency_key="corr-draft-002",
    ).data
    approved2 = composed.service.command_aml_filing(
        actors["supervisor"],
        case_id,
        {
            "action": "approve",
            "revision": corrected["revision"],
            "document_sha256": corrected["document_sha256"],
            "reason": "補正核准",
        },
        expected_version=6,
        idempotency_key="corr-app-002",
    ).data
    submit2_body = _submit_payload(approved2)

    provider.outcome = "accepted"
    provider.failure_mode = "lost_response"
    pending2 = composed.service.command_aml_filing(
        actors["officer"], case_id, submit2_body, expected_version=7, idempotency_key="corr-sub-002",
    )
    assert pending2.status == 202 and len(provider.submissions) == 2

    real_lookup = provider.lookup
    with monkeypatch.context() as patch:
        patch.setattr(
            provider,
            "lookup",
            lambda tenant_id, sub_id: replace(real_lookup(tenant_id, sub_id), receipt_id=first_receipt_id),
        )
        provider.failure_mode = None
        with pytest.raises(DomainError) as duplicate:
            composed.service.command_aml_filing(
                actors["officer"], case_id, submit2_body, expected_version=7, idempotency_key="corr-sub-002",
            )
        assert duplicate.value.status == 409 and duplicate.value.code == "duplicate_filing_receipt"

    assert len(composed.repository.snapshot().filing_receipts) == 1
    settled2 = composed.service.command_aml_filing(
        actors["officer"], case_id, submit2_body, expected_version=7, idempotency_key="corr-sub-002",
    )
    assert settled2.status == 200 and settled2.data["state"] == "accepted"
    assert settled2.data["receipt"]["receipt_id"] != first_receipt_id
    assert composed.service.command_aml_filing(
        actors["officer"], case_id, submit1_body, expected_version=3, idempotency_key="corr-sub-001",
    ).data == first.data
    assert len(composed.repository.snapshot().filing_receipts) == 2
    assert len(provider.submissions) == 2
    assert len(provider.lookups) == 2


def test_cross_tenant_isolation_and_direct_adapter_guards():
    composed = _bootstrap_m04("test")
    provider = composed.filing_provider
    actors_a = _actors(composed.tenant_id)
    actors_b = _actors(OTHER_TENANT)

    case_a, ev_a, _ = _open_case(composed, actors_a)
    case_b, ev_b, _ = _open_case(
        composed, actors_b, tenant_id=OTHER_TENANT, application_id=APPLICATION_B, customer_id=CUSTOMER_B
    )
    _, approved_a = _draft_and_approve(composed.service, actors_a, case_a, ev_a, key_prefix="ta")
    _, approved_b = _draft_and_approve(composed.service, actors_b, case_b, ev_b, key_prefix="tb")

    provider.failure_mode = "lost_response"
    pending_a = composed.service.command_aml_filing(
        actors_a["officer"], case_a, _submit_payload(approved_a), expected_version=3, idempotency_key="shared-sub-key"
    )
    pending_b = composed.service.command_aml_filing(
        actors_b["officer"], case_b, _submit_payload(approved_b), expected_version=3, idempotency_key="shared-sub-key"
    )
    sub_a = pending_a.data["submission_id"]
    sub_b = pending_b.data["submission_id"]
    assert sub_a != sub_b

    before_isolation = composed.repository.snapshot()
    submissions_before = len(provider.submissions)
    lookups_before = len(provider.lookups)

    for fn in (
        lambda: composed.service.get_aml_filing(actors_b["officer"], case_a),
        lambda: composed.service.command_aml_filing(
            actors_b["officer_b"], case_a, _submit_payload(approved_a), expected_version=3, idempotency_key="shared-sub-key"
        ),
        lambda: composed.service.command_aml_filing(
            actors_a["officer_b"], case_b, _submit_payload(approved_b), expected_version=3, idempotency_key="shared-sub-key"
        ),
    ):
        with pytest.raises(DomainError) as denied:
            fn()
        assert denied.value.status == 404 and denied.value.code == "resource_not_found"

    assert len(provider.submissions) == submissions_before
    assert len(provider.lookups) == lookups_before
    after_isolation = composed.repository.snapshot()
    assert after_isolation.filings == before_isolation.filings
    assert after_isolation.filing_receipts == before_isolation.filing_receipts
    assert len(after_isolation.audit_events) == len(before_isolation.audit_events) + 3
    assert all(a.result == "rejected" and a.reason_code == "resource_not_found" for a in after_isolation.audit_events[-3:])

    provider.failure_mode = None
    assert provider.lookup(OTHER_TENANT, sub_a) is None
    assert provider.lookup(composed.tenant_id, sub_b) is None
    recovered_a = composed.service.command_aml_filing(
        actors_a["officer"], case_a, _submit_payload(approved_a), expected_version=3, idempotency_key="shared-sub-key"
    )
    recovered_b = composed.service.command_aml_filing(
        actors_b["officer"], case_b, _submit_payload(approved_b), expected_version=3, idempotency_key="shared-sub-key"
    )
    assert recovered_a.status == 200 and recovered_a.data["submission_id"] == sub_a
    assert recovered_b.status == 200 and recovered_b.data["submission_id"] == sub_b
    assert recovered_a.data["receipt"]["tenant_id"] == composed.tenant_id
    assert recovered_b.data["receipt"]["tenant_id"] == OTHER_TENANT

    # Direct adapter contract guards
    row_a = composed.repository.snapshot().filings[(composed.tenant_id, case_a)][-1]
    assert provider.submit(row_a.intent, row_a.document) == row_a.receipt
    assert len(provider.submissions) == submissions_before

    for bad_intent, bad_doc in (
        (replace(row_a.intent, provider="other-provider"), row_a.document),
        (row_a.intent, replace(row_a.document, tenant_id=OTHER_TENANT)),
        (replace(row_a.intent, tenant_id=" "), replace(row_a.document, tenant_id=" ")),
        (replace(row_a.intent, approval_sha256="not-sha"), row_a.document),
        (replace(row_a.intent, submitted_by="other-actor"), row_a.document),
    ):
        with pytest.raises(ValueError):
            provider.submit(bad_intent, bad_doc)
    assert provider.lookup("", sub_a) is None
    assert provider.lookup(composed.tenant_id, " ") is None
    assert len(provider.submissions) == submissions_before


@pytest.mark.parametrize(
    "override",
    [
        {"tenant_id": OTHER_TENANT},
        {"provider": "other-provider"},
        {"submission_id": "other-submission"},
        {"approval_sha256": "f" * 64},
        {"receipt_id": "   "},
        {"outcome": "unknown"},
    ],
)
def test_contradictory_or_cross_tenant_receipt_never_settles_case(monkeypatch, override):
    composed = _bootstrap_m04("test")
    provider = composed.filing_provider
    actors = _actors(composed.tenant_id)
    case_id, evidence_id, _ = _open_case(composed, actors)
    _, approved = _draft_and_approve(composed.service, actors, case_id, evidence_id)
    submit_body = _submit_payload(approved)

    provider.failure_mode = "lost_response"
    pending = composed.service.command_aml_filing(
        actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="bad-proof-001"
    )
    sub_id = pending.data["submission_id"]
    real_proof = provider.receipt_for(composed.tenant_id, sub_id)
    assert real_proof is not None

    provider.failure_mode = None
    with monkeypatch.context() as patch:
        patch.setattr(provider, "lookup", lambda _tenant, _sub: replace(real_proof, **override))
        still_pending = composed.service.command_aml_filing(
            actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="bad-proof-001"
        )
    assert still_pending.status == 202 and still_pending.data == pending.data
    snap = composed.repository.snapshot()
    assert snap.filings[(composed.tenant_id, case_id)][-1].state == "pending"
    assert snap.filing_receipts == {}

    settled = composed.service.command_aml_filing(
        actors["officer"], case_id, submit_body, expected_version=3, idempotency_key="bad-proof-001"
    )
    assert settled.status == 200 and settled.data["receipt"]["receipt_id"] == real_proof.receipt_id


@pytest.mark.parametrize("bad_env", ["production", "staging", "local", "", "DEVELOPMENT", None])
def test_synthetic_filing_rejects_disallowed_environments(bad_env):
    with pytest.raises(RuntimeError):
        SyntheticFilingProvider(environment=bad_env)  # type: ignore[arg-type]


def test_environment_guards_disabled_mode_and_unpublished_routes(monkeypatch):
    with pytest.raises(PlatformError, match="SYNTHETIC_PROVIDER_FORBIDDEN"):
        PlatformConfig(environment="production", synthetic_providers=True, allow_missing_modules=False)

    prod_config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    prod_runtime = PlatformRuntime.bootstrap(prod_config, authenticator=SyntheticAuthenticator())
    m04_prod = next(row for row in prod_runtime.module_statuses if row.module_id == "M04")
    assert m04_prod.status == "broken" and m04_prod.error_code == "MODULE_REGISTRATION_FAILED"
    assert existing_world(prod_runtime) is None
    with pytest.raises(RuntimeError, match="fake M04 adapters are forbidden in production"):
        plugin.register(prod_runtime)

    staging_runtime = PlatformRuntime(
        SimpleNamespace(environment="staging", synthetic_providers=True),
        EventCatalog.load(ROOT / "events/registry.json"),
        SyntheticAuthenticator(),
    )
    with pytest.raises(RuntimeError, match="only allowed in development or test"):
        plugin.register(staging_runtime)
    assert existing_world(staging_runtime) is None

    string_flag_config = SimpleNamespace(environment="test", synthetic_providers="false")
    assert synthetic_filing_for(string_flag_config) is None

    for env in ("development", "test"):
        captured: list[AmlCftService] = []
        original_cls = plugin.AmlCftService

        def capture_service(*args, **kwargs):
            instance = original_cls(*args, **kwargs)
            captured.append(instance)
            return instance

        rt = PlatformRuntime(
            PlatformConfig(environment=env, synthetic_providers=False),
            EventCatalog.load(ROOT / "events/registry.json"),
            SyntheticAuthenticator(),
        )
        with monkeypatch.context() as patch:
            patch.setattr(plugin, "AmlCftService", capture_service)
            plugin.register(rt)
        assert existing_world(rt) is None
        assert len(captured) == 1
        service = captured[0]
        assert service.filing_provider is None

        actors = _actors(str(SyntheticAuthenticator.tenant_id()))
        app_id, cust_id = str(uuid4()), str(uuid4())
        id_asset, hit_asset = str(uuid4()), str(uuid4())
        service.application_access.register(actors["officer"].tenant_id, app_id, cust_id)
        service.evidence.add(actors["officer"].tenant_id, id_asset, restricted_preview="id")
        service.evidence.add(actors["officer"].tenant_id, hit_asset, restricted_preview="hit")
        hit_sha = service.evidence.restricted_sha256(actors["officer"].tenant_id, hit_asset)
        now = datetime.now(timezone.utc)
        scr = service.start_aml_screening(
            actors["officer"],
            {
                "application_id": app_id,
                "customer_id": cust_id,
                "kyc_submission_id": str(uuid4()),
                "screening_policy_version": "policy-v1",
                "scope": ["sanctions"],
                "restricted_identity_asset_id": id_asset,
                "reason_code": "intake",
            },
            idempotency_key=f"disabled-scr-{env}",
        ).data
        service.receive_aml_screening(
            actors["adapter"],
            {
                "event_id": str(uuid4()),
                "screening_id": scr["id"],
                "provider_ref": "synthetic-watchlist:sanctions",
                "list_version": "list-v1",
                "screened_at": now.isoformat(),
                "result": "possible_match",
                "restricted_result_asset_id": hit_asset,
                "result_sha256": hit_sha,
            },
            idempotency_key=f"disabled-cb-{env}",
            webhook_timestamp=str(int(now.timestamp())),
            webhook_nonce="n" * 32,
            integration_key_id="integration-adapter-001",
        )
        case_id = service.list_aml_cases(actors["officer"], reference=app_id).data["items"][0]["id"]
        _, approved = _draft_and_approve(service, actors, case_id, hit_asset, key_prefix=f"disabled-{env}")
        controller = M04Controller(service)
        response = controller.handle(
            "command_aml_filing",
            actors["officer"],
            path={"aml_case_id": case_id},
            body=_submit_payload(approved),
            headers={"If-Match": '"3"', "Idempotency-Key": f"disabled-sub-{env}"},
        )
        assert response.status == 503 and response.body["code"] == "dependency_unavailable"
        assert controller.telemetry.snapshot().dependency_failures == {"filing_provider": 1}

    class NonFakeChannel:
        is_fake = False
        name = "real-channel"

        def submit(self, intent: FilingIntent, document: FilingDocument) -> FilingReceipt | None:
            return None

        def lookup(self, tenant_id: str, submission_id: str) -> FilingReceipt | None:
            return None

    with pytest.raises(RuntimeError, match="pending policy and provider approval"):
        AmlCftService(
            InMemoryRepository(),
            FakeScreeningProvider(),
            FakeEvidenceStore(),
            FakeApplicationAccess(),
            filing_provider=NonFakeChannel(),
            environment="test",
        )

    # Formal HTTP routes stay unpublished without monkeypatching ROUTES.
    assert all("/filing" not in path for _, path, _ in http.ROUTES)
    composed = _bootstrap_m04("test")
    with TestClient(create_app(composed.runtime)) as client:
        case_id, _, _ = _open_case(composed, _actors(composed.tenant_id))
        auth_header = {"Authorization": "Bearer synthetic-aml-officer"}
        assert client.get(f"/api/v1/aml/cases/{case_id}/filing", headers=auth_header).status_code == 404
        assert (
            client.post(
                f"/api/v1/aml/cases/{case_id}/filing",
                headers={**auth_header, "If-Match": '"1"', "Idempotency-Key": "unpub-001"},
                json={"action": "draft", "content": "x", "restricted_evidence_ids": [str(UUID(int=1))]},
            ).status_code
            == 404
        )
