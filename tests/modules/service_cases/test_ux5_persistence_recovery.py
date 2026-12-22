"""M13 restart boundary. All identities, sources and channels are synthetic."""
from dataclasses import replace

import pytest

from modules.service_cases.domain import NotFoundError
from modules.service_cases.repository import InMemoryRepository
from tests.modules.service_cases.conftest import AGENT, TENANT, create_case
from tests.modules.service_cases.test_ux5_cost_transactions import new_service


def test_process_local_control_loses_the_case_and_receipt(m13, agent):
    key = "restart-control-001"
    first = create_case(m13["service"], agent, key)
    case_id = first.data["id"]
    receipt = TENANT, AGENT, "create_service_case", key
    before = m13["repository"].snapshot()
    assert before.idempotency[receipt].response_value == first.data
    assert (TENANT, case_id) in before.cases
    restarted = new_service({**m13, "repository": InMemoryRepository()})
    with pytest.raises(NotFoundError):
        restarted.get_service_case(agent, case_id)
    assert receipt not in restarted.repository.snapshot().idempotency
    duplicate = create_case(restarted, agent, key)
    assert not duplicate.idempotency_replayed and duplicate.data["id"] != case_id
