"""Synthetic source notice for the M02 termination request, independent of the command handler."""
from datetime import datetime
import json
from uuid import uuid4

from modules.contracts_entitlements.domain import wire_time


def notice_content(contract_id, request):
    notice = {"purpose": "contract_termination", "contract_id": contract_id, **request}
    for field in ("requested_at", "effective_at"):
        notice[field] = wire_time(datetime.fromisoformat(notice[field].replace("Z", "+00:00")))
    return json.dumps(notice, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def termination_request(seed, customer_id, contract_id, *, requested_at, effective_at, reason_code, refund_evaluation_required):
    request = dict(requested_at=requested_at, effective_at=effective_at, reason_code=reason_code,
                   refund_evaluation_required=refund_evaluation_required)
    evidence = seed.asset(f"synthetic termination {uuid4()}", customer_id=customer_id,
                          content=notice_content(contract_id, request), classification="customer_confidential")
    return {**request, "customer_request_evidence_id": evidence.asset_id}
