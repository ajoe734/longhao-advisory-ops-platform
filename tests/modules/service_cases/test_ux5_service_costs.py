"""UC-14 cost evidence uses the real M13 commands and read authorization."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from modules.service_cases.domain import ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError, wire_time
from modules.service_cases.fulfillment import ContractServiceReference
from tests.modules.service_cases.conftest import (
    AGENT, CUSTOMER_ID, CUSTOMER_ID_TWO, NOW, OTHER_TENANT, TENANT, create_case,
)


class Contracts:
    is_fake = True

    def __init__(self):
        self.services = {}

    def contracted_service(self, tenant_id, customer_id, contract_id, at, contract_service_id=None):
        return self.services.get((tenant_id, customer_id, contract_id, contract_service_id))


def record(service, actor, customer=CUSTOMER_ID, *, minutes=35, at=NOW):
    contract, line, entitlement = (str(uuid4()) for _ in range(3))
    service.service_evidence.services[actor.tenant_id, customer, contract, line] = ContractServiceReference(
        line, entitlement,
    )
    case = create_case(
        service, actor, f"case-{line}", customer_id=customer, category="contract",
        service_origin="annual_review", contract_id=contract, contract_service_id=line,
    ).data
    return service.record_service_fulfillment(
        actor, case["id"], {
            "occurred_at": wire_time(at), "minutes_spent": minutes, "outcome": "review_completed",
            "outcome_summary": "private notes",
        }, expected_version=case["version"], idempotency_key=f"work-{line}",
    ).data
