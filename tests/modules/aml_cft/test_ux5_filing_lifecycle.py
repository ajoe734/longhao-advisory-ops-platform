"""UX5-AML-DEV-3. Synthetic staff, evidence and provider. Real M04 commands."""
from uuid import uuid4

import pytest

from conftest import EVIDENCE_1, EVIDENCE_2, TENANT, screening_callback, screening_request, webhook_headers


CONTENT = " 合成申報依據\r\n事實 A\n"
DRAFT = {"action": "draft", "content": CONTENT, "restricted_evidence_ids": [EVIDENCE_2]}


@pytest.fixture
def case_id(m04, officer, adapter):
    m04["evidence"].add(TENANT, EVIDENCE_2, restricted_preview="合成附件")
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="screen-ux5")
    service.receive_aml_screening(
        adapter, screening_callback(screening.data["id"], "possible_match", event_id=str(uuid4())),
        idempotency_key="callback-ux5", **webhook_headers(),
    )
    return service.list_aml_cases(officer).data["items"][0]["id"]


def test_historical_reference_is_only_a_case_action(m04, case_id, officer):
    service = m04["service"]
    before = m04["repository"].snapshot()
    service.add_aml_case_action(
        officer, case_id,
        {"action": "record_filing_reference", "reason_code": "synthetic", "restricted_note_asset_id": EVIDENCE_1},
        expected_version=1, idempotency_key="history-1",
    )
    history = m04["repository"].snapshot()
    assert [row.action_code for row in history.case_actions.values()] == ["record_filing_reference"]
    assert history.clearances == before.clearances
    assert len(history.audit_events) == len(before.audit_events) + 1
    assert len(history.outbox) == len(before.outbox) + 1
    draft = service.command_aml_filing(officer, case_id, DRAFT, expected_version=2, idempotency_key="filing-1")
    assert draft.data["revision"] == 1 and draft.data["state"] == "draft"
    assert draft.data["receipt"] is None
