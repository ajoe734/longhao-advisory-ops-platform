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


class PostgresTerminationEvidence:
    """Tenant-bound M02 source. The immutable outbox owns the termination time."""

    is_fake = False

    def __init__(self, connect, tenant_id: str):
        self._connect = connect
        self.tenant_id = tenant_id

    def verify_termination(self, envelope: dict[str, Any]) -> bool:
        from uuid import UUID
        from .domain import OutboxEvent

        if (not isinstance(envelope, dict) or envelope.get("tenant_id") != self.tenant_id
                or envelope.get("event_type") != "contract.terminated"):
            return False
        try:
            event_id = UUID(str(envelope.get("event_id")))
        except ValueError:
            return False
        with self._connect() as db, db.transaction():
            db.execute("SET TRANSACTION READ ONLY")
            db.execute("SET LOCAL search_path = pg_catalog")
            db.execute("SET LOCAL ROLE longhao_m02")
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant_id,))
            row = db.execute("""
                SELECT e.aggregate_id::text, e.aggregate_version, e.sequence_no, e.correlation_id::text,
                       e.causation_id::text, e.idempotency_key, e.classification, e.payload,
                       e.occurred_at, e.emitted_at, e.payload_sha256
                  FROM core.outbox e
                  JOIN contract.contract c ON (c.tenant_id, c.id) = (e.tenant_id, e.aggregate_id)
                 WHERE e.tenant_id = %s AND e.event_id = %s AND e.producer = 'M02'
                   AND e.event_type = 'contract.terminated' AND e.schema_version = '1.0.0'
                   AND e.aggregate_type = 'contract' AND c.status = 'terminated' AND c.effective_at IS NULL
                   AND c.version = e.aggregate_version AND c.customer_id::text = e.payload->>'customer_id'
                   AND c.id::text = e.payload->>'contract_id'
                   AND NOT EXISTS (
                       SELECT 1 FROM core.outbox a WHERE a.tenant_id = c.tenant_id AND a.producer = 'M02'
                         AND a.aggregate_type = 'contract' AND a.aggregate_id = c.id AND a.event_type = 'contract.effective'
                   )
            """, (self.tenant_id, event_id)).fetchone()
        if row is None:
            return False
        event = OutboxEvent(str(event_id), "contract.terminated", self.tenant_id, "contract", *row[:-1])
        expected = event.envelope()
        return (event.payload_sha256 == row[-1] and expected == envelope
                and canonical_hash(expected) == canonical_hash(envelope))
