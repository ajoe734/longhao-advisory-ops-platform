"""M10 observes M02's ordered contract stream. A notification is never authority."""
from dataclasses import replace
from datetime import timedelta

import pytest

from crm.consumer import M10EventConsumer
from modules.crm.domain import ConflictError, ValidationError, canonical_hash, new_id, wire_time
from tests.modules.crm.envelope import make_envelope
from tests.modules.crm.test_ux5_opportunity_flows import NOW, desk


INSTRUCTION = "contract.renewal_instruction_recorded"


def event(tenant, contract, customer, seq, kind=INSTRUCTION, **changes):
    end = wire_time(NOW + timedelta(days=14))
    fields = {
        INSTRUCTION: dict(decision="declined", recorded_at=wire_time(NOW), contract_service_ids=[new_id()],
                          service_ends_at=end),
        "contract.effective": dict(effective_at=wire_time(NOW), service_starts_at=wire_time(NOW), service_ends_at=end),
        "contract.terminated": dict(terminated_at=wire_time(NOW), refund_evaluation_required=False),
    }[kind]
    return make_envelope(
        event_type=kind, tenant_id=tenant, producer="M02", aggregate_type="contract", aggregate_id=contract,
        sequence_no=seq, aggregate_version=seq + 1, occurred_at=wire_time(NOW), emitted_at=wire_time(NOW),
        payload=dict(contract_id=contract, customer_id=customer, **{**fields, **changes}),
    )


def test_instruction_before_effective_and_after_effective_share_the_ordered_contract(consumer, repository, tenant_id):
    cid, customer = new_id(), new_id()
    authorization = event(tenant_id, cid, customer, 1, decision="authorized")
    activated = event(tenant_id, cid, customer, 2, "contract.effective")
    refused = event(tenant_id, cid, customer, 3)
    ended = event(tenant_id, cid, customer, 4, "contract.terminated")
    assert consumer.consume(activated).status == "retry"
    assert consumer.consume(authorization).result_code == "renewal_recheck_requested"
    assert not repository.snapshot().contracts
    assert consumer.consume(activated).result_code == "contract_projection_updated"
    before = repository.snapshot()
    assert consumer.consume(ended).status == "retry"
    assert consumer.consume(refused).result_code == "renewal_recheck_requested"
    assert consumer.consume(refused).status == "duplicate"
    after = repository.snapshot()
    assert before.contracts == after.contracts and before.entitlements == after.entitlements
    assert before.outbox == after.outbox and before.work_items == after.work_items
    assert consumer.consume(ended).result_code == "contract_termination_recorded"
    assert consumer.consume(authorization).status == "duplicate"
    final = repository.snapshot()
    assert final.contracts[tenant_id, cid].terminated_at == NOW
    assert len(final.audit_events) == len(final.inbox) == 4
    assert all(item.status == "applied" for item in final.inbox.values())
    assert consumer.consume(event(tenant_id, cid, customer, 3)).result_code == "stale_sequence_ignored"
    assert repository.snapshot().contracts == final.contracts


def test_stream_is_scoped_by_tenant_type_and_contract(consumer, tenant_id):
    cid, customer = new_id(), new_id()
    other = make_envelope(
        event_type="application.company_decided", tenant_id=tenant_id, producer="M02",
        aggregate_type="application", aggregate_id=cid, payload={
            "application_id": cid, "acceptance_id": new_id(), "decision": "accept", "contract_id": cid})
    assert consumer.consume(other).result_code == "application_decision_recorded"
    for tenant, key in [(tenant_id, cid), (new_id(), cid), (tenant_id, new_id())]:
        assert consumer.consume(event(tenant, key, customer, 1)).result_code == "renewal_recheck_requested"


def test_replay_cannot_move_a_waiting_instruction_to_a_different_sequence(consumer, repository, tenant_id):
    cid, customer = new_id(), new_id()
    waiting = event(tenant_id, cid, customer, 2)
    assert consumer.consume(waiting).status == "retry"
    changed = {**waiting["payload"], "decision": "authorized"}
    with pytest.raises(ConflictError) as mismatch:
        consumer.consume({**waiting, "payload": changed, "payload_sha256": canonical_hash(changed)})
    assert mismatch.value.code == "inbox_payload_mismatch"
    with pytest.raises(ConflictError):
        consumer.consume({**waiting, "sequence_no": 1})
    assert not repository.snapshot().audit_events
    assert consumer.consume(event(tenant_id, cid, customer, 1, "contract.effective")).status == "applied"
    assert consumer.consume(waiting).result_code == "renewal_recheck_requested"


def test_replay_from_another_producer_is_not_a_new_event(consumer, repository, tenant_id):
    customer = new_id()
    instruction = event(tenant_id, new_id(), customer, 1)
    assert consumer.consume(instruction).status == "applied"
    other = make_envelope(
        event_type="customer.created", tenant_id=tenant_id, producer="M01", aggregate_type="customer",
        aggregate_id=customer, payload={"customer_id": customer, "marketing_attribution_id": new_id()},
    )
    with pytest.raises(ConflictError) as conflict:
        consumer.consume({**other, "event_id": instruction["event_id"]})
    assert conflict.value.code == "inbox_envelope_mismatch"
    assert len(repository.snapshot().inbox) == 1
    assert consumer.consume(other).result_code == "marketing_attribution_recorded"


@pytest.mark.parametrize("problem", ["empty", "duplicate", "alias", "decision", "other_contract", "other_customer",
                                     "past_end", "payload_hash", "producer", "extra", "time"])
def test_invalid_instruction_never_advances_the_contract_stream(consumer, repository, tenant_id, problem):
    cid, customer, service = new_id(), new_id(), new_id()
    assert consumer.consume(event(tenant_id, cid, customer, 1, "contract.effective")).status == "applied"
    bad = event(tenant_id, cid, customer, 2)
    bad["payload"].update({
        "empty": {"contract_service_ids": []}, "duplicate": {"contract_service_ids": [service, service]},
        "alias": {"contract_service_ids": [service, service.upper()]},
        "decision": {"decision": "terminate"}, "other_contract": {"contract_id": new_id()},
        "other_customer": {"customer_id": new_id()}, "past_end": {"service_ends_at": wire_time(NOW)},
        "extra": {"notes": "unexpected"}, "time": {"recorded_at": "tomorrow"},
    }.get(problem, {}))
    bad["payload_sha256"] = canonical_hash(bad["payload"]) if problem != "payload_hash" else "0" * 64
    if problem == "producer":
        bad["producer"] = "M10"
    before = repository.snapshot()
    with pytest.raises((ValidationError, ConflictError)):
        consumer.consume(bad)
    assert before == repository.snapshot()
    assert consumer.consume(event(tenant_id, cid, customer, 2, "contract.terminated")).status == "applied"


def test_real_recheck_uses_latest_m02_instead_of_late_notifications(desk):
    tenant = desk.actors.tenant_id
    signal, opportunity = desk.opened("S05", service_ends_at=NOW + timedelta(days=14))
    cid, customer = signal.current_contract_id, signal.customer_id
    consumer = M10EventConsumer(desk.service.repository, desk.service)
    assert consumer.consume(event(tenant, cid, customer, 1, "contract.effective")).status == "applied"
    assert consumer.consume(event(tenant, cid, customer, 2)).result_code == "renewal_recheck_requested"
    desk.service.sweep_worklists(tenant)
    assert desk.state.opportunities[tenant, opportunity].status == "open"
    desk.feed.renewals[cid] = replace(desk.feed.renewals[cid], renewal_instruction="declined")
    assert consumer.consume(event(tenant, cid, customer, 3, decision="authorized")).status == "applied"
    assert desk.state.opportunities[tenant, opportunity].status == "open"
    desk.service.sweep_worklists(tenant)
    assert desk.state.opportunities[tenant, opportunity].loss_reason_code == "declined"
    assert not desk.state.contracts[tenant, cid].terminated_at
