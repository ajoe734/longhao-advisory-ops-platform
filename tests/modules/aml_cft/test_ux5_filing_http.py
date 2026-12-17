"""S17.3 via an isolated M04 router. No registration in the shared App."""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.types import PlatformError, Principal
from modules.aml_cft import http
from modules.aml_cft.plugin import _context_resolver

from conftest import AUDITOR, EVIDENCE_2, OFFICER, OFFICER_B, OTHER_TENANT, SALES_ACTOR, SUPERVISOR, TENANT
from test_ux5_filing_lifecycle import DRAFT, case_id as case_id, flow as flow


PATH = "/aml/cases/{aml_case_id}/filing"
PROPOSED = (("POST", PATH, "command_aml_filing"), ("GET", PATH, "get_aml_filing"))
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def schemas():
    proposal = (ROOT / "database/proposals/ux-v5/aml/filing-http-contract.md").read_text()
    proposed = yaml.safe_load(proposal.split("```yaml\n", 1)[1].split("```", 1)[0])
    published = yaml.safe_load((ROOT / "api/openapi.yaml").read_text())
    for method, path, _ in PROPOSED:
        assert method.lower() not in published["paths"].get(path, {})
    return {
        name: Draft202012Validator(schema, format_checker=FormatChecker())
        for name, schema in {
            **proposed["components"]["schemas"],
            "Problem": {"$ref": "#/components/schemas/Problem", "components": published["components"]},
        }.items()
    }


@pytest.fixture
def filing(flow, monkeypatch, schemas):
    auth = SyntheticAuthenticator()
    officer = Principal(UUID(OFFICER), UUID(TENANT), "maker", frozenset({"aml_officer"}))
    auth._principals = {
        "maker": officer,
        "alternate": replace(officer, actor_id=UUID(OFFICER_B), subject="alternate"),
        "reviewer": replace(officer, actor_id=UUID(SUPERVISOR), subject="reviewer", roles=frozenset({"aml_supervisor"})),
        "sales": replace(officer, actor_id=UUID(SALES_ACTOR), subject="sales", roles=frozenset({"sales"})),
        "audit": replace(officer, actor_id=UUID(AUDITOR), subject="audit", roles=frozenset({"internal_auditor"})),
        "other": replace(officer, tenant_id=UUID(OTHER_TENANT)),
    }
    resolve = _context_resolver(SimpleNamespace(authenticator=auth))
    app = FastAPI()
    # Only this router sees the proposed operation IDs, only during construction.
    with monkeypatch.context() as patch:
        patch.setattr(http, "ROUTES", PROPOSED)
        router = http.create_fastapi_router(flow.service, resolve)
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client, url="/api/v1" + PATH.format(aml_case_id=flow.case),
            identities=auth._principals, flow=flow, schemas=schemas, resolve=resolve,
        )


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_filing_dispatch(filing, method):
    headers = {"Authorization": "maker"}
    if method == "POST":
        headers.update({"If-Match": '"1"', "Idempotency-Key": "draft-01"})
        response = filing.client.post(filing.url, headers=headers, json=DRAFT)
    else:
        response = filing.client.get(filing.url, headers=headers)
    assert response.status_code == 200, response.json()["code"]
    if method == "POST":
        assert response.json()["state"] == "draft"
        assert response.headers["etag"] == '"2"'
        assert response.headers["idempotency-replayed"] == "false"
        filing.flow.check(["draft"], 1, 0)
    else:
        assert response.json() == {"version": 1, "revisions": []}
        assert response.headers["etag"] == '"1"'
        assert "idempotency-replayed" not in response.headers
        filing.flow.check([], 0, 0, reads=1)


def send(filing, who, body=None, etag=None, key=None, *, status=200, code=None,
         writes=(), replay=False, submit=False, lookup=None):
    """Compare actual HTTP, provider and repository effects for this one request."""
    flow = filing.flow
    provider = flow.provider
    before = flow.repo.snapshot()
    sent, queried = len(provider.submissions), len(provider.lookups)
    identity = filing.identities[who]
    correlation = str(uuid4())
    headers = {"Authorization": who, "X-Correlation-Id": correlation}
    if etag is not None:
        headers["If-Match"] = etag
    if key is not None:
        headers["Idempotency-Key"] = key
    if body is None:
        response = filing.client.get(filing.url, headers=headers)
    else:
        if status != 422:
            filing.schemas["AmlFilingCommand"].validate(body)
        response = filing.client.post(filing.url, headers=headers, json=body)

    data = response.json()
    assert response.status_code == status, data.get("code")
    assert response.headers["x-correlation-id"] == correlation
    if code:
        filing.schemas["Problem"].validate(data)
        assert response.headers["content-type"] == "application/problem+json"
        assert "etag" not in response.headers and "idempotency-replayed" not in response.headers
        assert (data["status"], data["code"], data["correlation_id"]) == (status, code, correlation)
        assert "合成" not in response.text and "synthetic-proof" not in response.text
        assert flow.case not in response.text and EVIDENCE_2 not in response.text
    else:
        filing.schemas["AmlFilingHistory" if body is None else "AmlFilingSummary"].validate(data)
        assert response.headers["etag"] == f'"{data["version"]}"'
        if body is None:
            assert "idempotency-replayed" not in response.headers
        else:
            assert response.headers["idempotency-replayed"] == str(replay).lower()

    assert len(provider.submissions) == len(provider.accepted) == sent + int(submit)
    assert provider.lookups[queried:] == ([(TENANT, lookup)] if lookup else [])
    after = flow.repo.snapshot()
    audits = after.audit_events[len(before.audit_events):]
    events = list(after.outbox.values())[len(before.outbox):]
    assert len(events) == len(after.idempotency) - len(before.idempotency) == len(writes)
    for audit in audits:
        assert (audit.actor_id, audit.tenant_id) == (str(identity.actor_id), str(identity.tenant_id))
        assert audit.correlation_id == correlation
    if writes:
        assert [a.action for a in audits] == [f"m04.{action}" for action in writes]
        version = before.cases[flow.scope].version
        for audit, event in zip(audits, events, strict=True):
            version += 1
            assert audit.result == "succeeded" and audit.aggregate_id == event.aggregate_id == flow.case
            assert audit.aggregate_version == event.aggregate_version == version
            assert (event.event_type, event.classification) == ("aml.case_changed", "aml_restricted")
            assert event.correlation_id == correlation
        assert after.cases[flow.scope].version == version == data["version"]
    else:
        if code and status != 422:
            audit, = audits
            assert audit.result == "rejected" and audit.reason_code == code and audit.aggregate_id is None
            assert audit.action == ("m04.get_aml_filing" if body is None else "m04.command_aml_filing")
        elif body is None and not code:
            audit, = audits
            assert (audit.action, audit.result, audit.aggregate_id) == ("m04.get_aml_filing", "succeeded", flow.case)
        else:
            assert audits == []
        del after.audit_events[len(before.audit_events):]
        assert after == before
    return data


def review(draft, action="approve"):
    return {
        "action": action, "revision": draft["revision"],
        "document_sha256": draft["document_sha256"], "reason": "合成核決理由",
    }


def submission(approval):
    return {"action": "submit", "revision": approval["revision"], "approval_sha256": approval["approval_sha256"]}


def approved_submission(filing):
    draft = send(filing, "maker", DRAFT, '"1"', "draft-01", writes=("draft_aml_filing",))
    approved = send(filing, "reviewer", review(draft), '"2"', "review-1", writes=("approve_aml_filing",))
    return submission(approved)


def test_return_reapprove_correct_and_read_original(filing):
    channel = filing.flow.provider
    first = send(filing, "maker", DRAFT, '"1"', "draft-01", writes=("draft_aml_filing",))
    returned = send(filing, "reviewer", review(first, "return"), '"2"', "return-1", writes=("return_aml_filing",))
    assert returned["state"] == "returned" and returned["approval_sha256"] is None
    revised = {**DRAFT, "content": " 合成補件\r\n"}
    second = send(filing, "maker", revised, '"3"', "draft-02", writes=("draft_aml_filing",))
    assert second["revision"] == 2 and second["document_sha256"] != first["document_sha256"]
    approved = send(filing, "reviewer", review(second), '"4"', "review-2", writes=("approve_aml_filing",))
    channel.outcome = "correction_required"
    original = submission(approved)
    saved = send(filing, "maker", original, '"5"', "submit-2", submit=True,
                 writes=("submit_aml_filing", "record_aml_filing_receipt"))
    assert saved["state"] == saved["receipt"]["outcome"] == "correction_required"
    correction = {**DRAFT, "action": "correct", "correction_of": 2, "content": "合成補正"}
    third = send(filing, "maker", correction, '"7"', "correct-3", writes=("correct_aml_filing",))
    assert third["revision"] == 3 and third["state"] == "draft" and third["approval_sha256"] is None
    send(filing, "maker", {**original, "revision": 3}, '"8"', "early-03", status=409, code="filing_not_approved")
    renewed = send(filing, "reviewer", review(third), '"8"', "review-3", writes=("approve_aml_filing",))
    channel.outcome = "accepted"
    final = send(filing, "maker", submission(renewed), '"9"', "submit-3", submit=True,
                 writes=("submit_aml_filing", "record_aml_filing_receipt"))
    assert final["state"] == final["receipt"]["outcome"] == "accepted"
    assert final["submission_id"] != saved["submission_id"]
    assert send(filing, "maker", original, '"5"', "submit-2", replay=True) == saved
    history = send(filing, "reviewer")
    assert history["version"] == 11 and saved["version"] == 7
    old, sent, corrected = history["revisions"]
    assert old["decision"]["decision"] == "return" and old["decision"]["reason"] == "合成核決理由"
    assert [entry["document"]["content"] for entry in history["revisions"]] == [
        DRAFT["content"], revised["content"], correction["content"],
    ]
    assert corrected["document"]["correction_of"] == 2
    assert corrected["document"]["original_receipt_id"] == saved["receipt"]["receipt_id"]
    for entry, summary, (intent, document) in zip((sent, corrected), (saved, final), channel.submissions, strict=True):
        assert entry["document"]["maker_id"] == entry["intent"]["submitted_by"] == OFFICER
        assert entry["decision"]["reviewer_id"] == SUPERVISOR
        assert entry["decision"]["document_sha256"] == document.digest == summary["document_sha256"]
        assert entry["intent"]["approval_sha256"] == intent.approval_sha256 == summary["approval_sha256"]
        assert entry["receipt"] == summary["receipt"] and entry["received_at"]
    filing.flow.check(["returned", "correction_required", "accepted"], 10, 2, receipts=2, rejected=1, reads=1)


def test_lost_response_only_replays_original_lookup(filing):
    channel = filing.flow.provider
    channel.lose_response = True
    body = approved_submission(filing)
    pending = send(filing, "maker", body, '"3"', "submit-1", status=202, submit=True, writes=("submit_aml_filing",))
    original = pending["submission_id"]
    assert pending["state"] == "pending" and pending["receipt"] is None
    assert (TENANT, original) in channel.accepted
    stored, = send(filing, "maker")["revisions"]
    assert stored["intent"]["submission_id"] == original and stored["received_at"] is None
    send(filing, "maker", body, '"03"', "submit-1", status=422, code="validation_failed")
    send(filing, "maker", {**body, "approval_sha256": "b" * 64}, '"3"', "submit-1",
         status=409, code="idempotency_conflict")
    send(filing, "maker", body, '"4"', "submit-1", status=409, code="idempotency_conflict")
    send(filing, "maker", body, '"4"', "new-key1", status=409, code="filing_locked")
    channel.unknown = True
    assert send(filing, "maker", body, '"3"', "submit-1", status=202, replay=True, lookup=original) == pending
    filing.flow.check(["pending"], 3, 1, reads=1, rejected=3, lookups=1)
    channel.unknown = False
    recovered = send(filing, "maker", body, '"3"', "submit-1", replay=True, lookup=original,
                     writes=("record_aml_filing_receipt",))
    assert recovered["receipt"]["submission_id"] == recovered["submission_id"] == original
    assert recovered["state"] == "accepted" and recovered["version"] == 5
    assert send(filing, "maker", body, '"3"', "submit-1", replay=True) == recovered
    assert channel.lookups == [(TENANT, original)] * 2
    filing.flow.check(["accepted"], 4, 1, reads=1, receipts=1, rejected=3, lookups=2)


def test_command_preconditions_and_exact_replay(filing):
    send(filing, "maker", DRAFT, None, "draft-01", status=428, code="precondition_required")
    draft = send(filing, "maker", DRAFT, '"1"', "draft-01", writes=("draft_aml_filing",))
    assert send(filing, "maker", DRAFT, '"1"', "draft-01", replay=True) == draft
    send(filing, "maker", {**DRAFT, "content": DRAFT["content"].strip()}, '"1"', "draft-01",
         status=409, code="idempotency_conflict")
    stale = send(filing, "reviewer", review(draft), '"1"', "review-1", status=412, code="stale_version")
    assert stale["current_version"] == 2
    send(filing, "maker", review(draft), '"2"', "review-1", status=403, code="forbidden")
    maker = filing.identities["maker"]
    filing.identities["maker"] = replace(maker, roles=maker.roles | {"aml_supervisor"})
    send(filing, "maker", review(draft), '"2"', "review-1", status=403, code="maker_checker_violation")
    approved = send(filing, "reviewer", review(draft), '"2"', "review-1", writes=("approve_aml_filing",))
    body = submission(approved)
    send(filing, "maker", body, None, "submit-1", status=428, code="precondition_required")
    send(filing, "maker", body, '"2"', "submit-1", status=412, code="stale_version")
    filing.flow.check(["approved"], 2, 0, rejected=7)


def test_reject_invalid_headers_and_client_authority(filing):
    for extra in ({"actor_id": SUPERVISOR}, {"tenant_id": OTHER_TENANT}, {"roles": ["aml_supervisor"]},
                  {"receipt": {"outcome": "accepted"}}, {"action": "resubmit"}):
        body = {**DRAFT, **extra}
        assert not filing.schemas["AmlFilingCommand"].is_valid(body)
        send(filing, "maker", body, '"1"', "draft-01", status=422, code="validation_failed")
    for key in (None, "short", "bad key value"):
        send(filing, "maker", DRAFT, '"1"', key, status=422, code="validation_failed")
    for tag in ('W/"1"', '1', '*', '"0"', '"01"'):
        send(filing, "maker", DRAFT, tag, "draft-01", status=422, code="validation_failed")
    filing.flow.check([], 0, 0)


@pytest.mark.parametrize("pending", [False, True])
def test_server_identity_rechecked_before_read_replay_or_lookup(filing, pending):
    flow = filing.flow
    body = approved_submission(filing)
    flow.provider.lose_response = pending
    writes = ("submit_aml_filing",) if pending else ("submit_aml_filing", "record_aml_filing_receipt")
    initial = send(filing, "maker", body, '"3"', "submit-1", status=202 if pending else 200, submit=True, writes=writes)
    original = initial["submission_id"]
    assert original and initial["state"] == ("pending" if pending else "accepted")
    send(filing, "alternate", body, '"3"', "submit-1", status=412, code="stale_version")
    maker = filing.identities["maker"]
    filing.identities["maker"] = replace(maker, roles=frozenset())
    for who, status, code in (
        ("maker", 403, "forbidden"), ("sales", 403, "forbidden"),
        ("audit", 403, "forbidden"), ("other", 404, "resource_not_found"),
    ):
        for args in ((), (body, '"3"', "submit-1")):
            problem = send(filing, who, *args, status=status, code=code)
            assert problem["current_version"] is None and original not in str(problem)
            assert body["approval_sha256"] not in str(problem)

    # The same marker becomes usable again only when the server restores the role.
    filing.identities["maker"] = maker
    result = send(filing, "maker", body, '"3"', "submit-1", replay=True,
                  lookup=original if pending else None, writes=("record_aml_filing_receipt",) if pending else ())
    assert result["state"] == "accepted" and result["receipt"]["submission_id"] == original
    assert send(filing, "maker")["revisions"][0]["receipt"] == result["receipt"]
    flow.check(["accepted"], 4, 1, rejected=9, receipts=1, reads=1, lookups=int(pending))


def test_default_router_and_time_boxed_audit_grant_do_not_expose_filing(filing):
    flow = filing.flow
    body = approved_submission(filing)
    result = send(filing, "maker", body, '"3"', "submit-1", submit=True,
                  writes=("submit_aml_filing", "record_aml_filing_receipt"))
    flow.service.grant_case_read(
        flow.supervisor, flow.case, AUDITOR, reason_code="scheduled_internal_audit",
        expires_at=flow.m04["clock"]() + timedelta(hours=1),
    )
    default_app = FastAPI()
    default_app.include_router(http.create_fastapi_router(flow.service, filing.resolve), prefix="/api/v1")
    with TestClient(default_app) as client:
        before = flow.repo.snapshot()
        assert client.get(filing.url, headers={"Authorization": "maker"}).status_code == 404
        assert client.post(filing.url, headers={"Authorization": "maker"}, json=DRAFT).status_code == 404
        assert flow.repo.snapshot() == before
        case = client.get(filing.url.removesuffix("/filing"), headers={"Authorization": "audit"})
        assert case.status_code == 200 and case.json()["id"] == flow.case
        for private in ("合成申報", "合成核決理由", result["submission_id"], result["receipt"]["receipt_id"]):
            assert private not in case.text
    send(filing, "audit", status=403, code="forbidden")
    flow.check(["accepted"], 4, 1, reads=1, rejected=1, receipts=1)


def test_authenticator_rejects_untrusted_tenant_and_disabled_identity(filing):
    # No shared App exception middleware here. The real resolver fails before dispatch.
    before = filing.flow.repo.snapshot()
    filing.identities["disabled"] = replace(filing.identities["maker"], enabled=False)
    for headers, status in (
        ({}, 401), ({"Authorization": "unknown"}, 401), ({"Authorization": "disabled"}, 403),
        ({"Authorization": "other", "X-Tenant-Id": TENANT}, 400),
    ):
        with pytest.raises(PlatformError) as error:
            filing.client.get(filing.url, headers=headers)
        assert error.value.status == status
        assert filing.flow.repo.snapshot() == before
    filing.flow.check([], 0, 0)


def test_unconfigured_filing_channel_reports_its_own_dependency(filing):
    body = approved_submission(filing)
    flow = filing.flow
    controller = http.M04Controller(flow.m04["service"])  # original composition has no filing provider
    response = controller.handle(
        "command_aml_filing", flow.officer, path={"aml_case_id": flow.case}, body=body,
        headers={"If-Match": '"3"', "Idempotency-Key": "submit-1"},
    )
    assert response.status == 503 and response.body["code"] == "dependency_unavailable"
    filing.schemas["Problem"].validate(response.body)
    assert controller.telemetry.snapshot().dependency_failures == {"filing_provider": 1}
    flow.check(["approved"], 2, 0, rejected=1)
