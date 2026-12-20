"""S17.3 requests through standard discovery, middleware and M04 adapters."""
from dataclasses import replace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.http import create_app
from test_ux5_filing_composition import CONTENT, _actors, _bootstrap_m04, _open_case
from test_ux5_filing_http import PATH, review, schemas as schemas, submission


@pytest.fixture
def entry():
    composed = _bootstrap_m04()
    case, evidence, _ = _open_case(composed, _actors(composed.tenant_id))
    composed.url = "/api/v1" + PATH.format(aml_case_id=case)
    composed.draft = {"action": "draft", "content": CONTENT, "restricted_evidence_ids": [evidence]}
    with TestClient(create_app(composed.runtime)) as client:
        composed.client = client
        yield composed


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_native_filing_entry(entry, method):
    headers = {"Authorization": "Bearer synthetic-aml-officer"}
    if method == "GET":
        response = entry.client.get(entry.url, headers=headers)
    else:
        headers.update({"If-Match": '"1"', "Idempotency-Key": "native-draft"})
        response = entry.client.post(entry.url, headers=headers, json=entry.draft)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    action = "m04.get_aml_filing" if method == "GET" else "m04.draft_aml_filing"
    record, = [row for row in entry.repository.snapshot().audit_events if row.action == action]
    assert record.correlation_id == response.headers["x-correlation-id"]


def test_native_recovery_and_correction(entry, schemas):
    provider = entry.filing_provider
    issuer = entry.runtime.base_authenticator
    maker = issuer._principals["Bearer synthetic-aml-officer"]
    # Instance-local synthetic credentials, resolved by the normal authorization stack.
    issuer._principals = {
        **issuer._principals,
        "Bearer synthetic-foreign": replace(maker, tenant_id=uuid4()),
    }

    def request(role, body=None, version=None, key=None, *, status=200, replay=False, audits=1):
        before = len(entry.repository.snapshot().audit_events)
        client_id = str(uuid4())
        headers = {"Authorization": f"Bearer synthetic-{role}", "X-Correlation-Id": client_id}
        if body is None:
            response = entry.client.get(entry.url, headers=headers)
        else:
            schemas["AmlFilingCommand"].validate(body)
            headers.update({"If-Match": f'"{version}"', "Idempotency-Key": key})
            response = entry.client.post(entry.url, headers=headers, json=body)
        assert response.status_code == status
        assert response.headers["cache-control"] == "no-store"
        correlation = response.headers["x-correlation-id"]
        assert UUID(correlation) != UUID(client_id)
        records = entry.repository.snapshot().audit_events[before:]
        # POST also ticks the synthetic world and audits unrelated screening work.
        records = [record for record in records if "filing" in record.action]
        assert [record.correlation_id for record in records] == [correlation] * audits
        data = response.json()
        if status >= 400:
            schemas["Problem"].validate(data)
            assert data["correlation_id"] == correlation
            assert "合成" not in response.text and "receipt" not in response.text
        else:
            schemas["AmlFilingHistory" if body is None else "AmlFilingSummary"].validate(data)
            assert response.headers["etag"] == f'"{data["version"]}"'
            if body is not None:
                assert response.headers["idempotency-replayed"] == str(replay).lower()
        return data

    officer, supervisor = "aml-officer", "aml-supervisor"
    draft = request(officer, entry.draft, 1, "draft-01")
    assert draft["state"] == "draft"
    decision = review(draft)
    assert request(supervisor, decision, 1, "stale-01", status=412)["current_version"] == 2
    request(officer, decision, 2, "self-001", status=403)
    approved = request(supervisor, decision, 2, "review-1")
    assert approved["state"] == "approved"
    original = (submission(approved), 3, "submit-1")
    provider.outcome = "correction_required"
    provider.failure_mode = "lost_response"
    pending = request(officer, *original, status=202)
    assert pending["state"] == "pending" and pending["receipt"] is None

    def assert_isolated(*private_values):
        for role, status in (("sales", 403), ("foreign", 404)):
            for args in ((), original):
                denied = request(role, *args, status=status)
                assert denied["current_version"] is None
                for value in (pending["submission_id"], approved["approval_sha256"], *private_values):
                    assert value not in str(denied)

    assert_isolated()
    assert provider.lookups == ()
    provider.failure_mode = "lookup_unknown"
    assert request(officer, *original, status=202, replay=True, audits=0) == pending
    provider.failure_mode = None
    saved = request(officer, *original, replay=True)
    assert saved["state"] == "correction_required"
    assert saved["submission_id"] == pending["submission_id"]
    correction = {**entry.draft, "action": "correct", "correction_of": 1, "content": "合成補正"}
    revised = request(officer, correction, 5, "correct-2")
    assert revised["revision"] == 2 and revised["approval_sha256"] is None
    assert_isolated(saved["receipt"]["receipt_id"], correction["content"])
    assert request(officer, *original, replay=True, audits=0) == saved
    first, second = request(supervisor)["revisions"]
    assert first["document"]["maker_id"] != first["decision"]["reviewer_id"]
    assert second["document"]["original_receipt_id"] == saved["receipt"]["receipt_id"]
    assert provider.lookups == ((entry.tenant_id, pending["submission_id"]),) * 2
    assert len(provider.submissions) == 1
