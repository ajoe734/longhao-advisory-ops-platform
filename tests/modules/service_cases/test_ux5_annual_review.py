"""BUS-20-01 / UC-14-A. Synthetic M02 facts, real M13 commands and receipts."""
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from modules.service_cases.domain import ActorContext, wire_time
from modules.service_cases.fulfillment import ContractServiceReference
from modules.service_cases.http import M13Controller
from tests.modules.service_cases.conftest import CUSTOMER_ID, NOW, TENANT, case_body
from tests.modules.service_cases.test_ux5_service_costs import Contracts


class Obligations:
    is_fake = True

    def __init__(self):
        self.rows = {}

    def lookup(self, tenant_id, contract_id, obligation_id, cycle_id):
        return self.rows.get((tenant_id, contract_id, obligation_id, cycle_id))


def manual(contract_id, line_id):
    return case_body(category="contract", service_origin="annual_review", contract_id=contract_id,
                     contract_service_id=line_id, subject="合成年度回顧")


def test_active_service_is_not_an_annual_obligation(m13, agent):
    service = m13["service"]
    service.annual_review_source = Obligations()
    service.service_evidence = Contracts()
    contract, line = str(uuid4()), str(uuid4())
    service.service_evidence.services[TENANT, CUSTOMER_ID, contract, line] = ContractServiceReference(line, str(uuid4()))
    controller = M13Controller(service)
    attempts = [
        controller.handle("create_service_case", agent, body=manual(contract, line),
                          headers={"Idempotency-Key": key})
        for key in ("manual-one", "manual-two")
    ]
    state = service.repository.snapshot()
    assert ([r.status for r in attempts], len(state.cases), len(state.outbox)) == ([409, 409], 0, 0)
    assert not state.idempotency and not state.jobs


def test_legacy_manual_control_with_new_key_does_not_duplicate(m13, agent):
    service = m13["service"]
    service.service_evidence = Contracts()
    contract, line = str(uuid4()), str(uuid4())
    service.service_evidence.services[TENANT, CUSTOMER_ID, contract, line] = ContractServiceReference(line, str(uuid4()))
    first, second = [
        service.create_service_case(agent, manual(contract, line), idempotency_key=key)
        for key in ("control-one", "control-two")
    ]
    state = service.repository.snapshot()
    assert (len(state.cases), len(state.sla_events), len(state.outbox)) == (1, 1, 1)
    assert first.data["id"] == second.data["id"]
