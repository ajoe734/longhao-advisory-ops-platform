"""Read-only proof for the tenant's internal contract event subscriber."""
from typing import Any

from .domain import canonical_hash, wire_time
from .repository import InMemoryRepository, StoreState


def termination_before_effect(repository: InMemoryRepository, tenant_id: str, envelope: dict[str, Any]) -> bool:
    """Confirm a known termination without exposing a contract to the subscriber."""
    if not isinstance(envelope, dict) or not isinstance(envelope.get("event_id"), str):
        return False
    if envelope.get("tenant_id") != tenant_id or envelope.get("event_type") != "contract.terminated":
        return False

    def verify(state: StoreState) -> bool:
        event = state.outbox.get((tenant_id, envelope["event_id"]))
        if not event or event.aggregate_type != "contract" or event.envelope() != envelope:
            return False
        # Python equality alone treats JSON true and 1 as identical.
        if canonical_hash(event.envelope()) != canonical_hash(envelope):
            return False
        contract = state.contracts.get((tenant_id, event.aggregate_id))
        return bool(
            contract and contract.tenant_id == tenant_id
            and contract.id == event.payload["contract_id"]
            and contract.customer_id == event.payload["customer_id"]
            and contract.version == event.aggregate_version
            and contract.status == "terminated" and contract.effective_at is None
            and contract.terminated_at is not None
            and wire_time(contract.terminated_at) == event.payload["terminated_at"]
        )

    return repository.read(verify)
