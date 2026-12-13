"""Read-only evidence from the owning modules in the synthetic world."""
from threading import RLock

from .fulfillment import ContractServiceReference, QualifiedHandler


class FakeServiceQualifications:
    is_fake = True

    def __init__(self):
        self._handlers = {}
        self._lock = RLock()

    def register(self, tenant_id: str, row: QualifiedHandler) -> None:
        with self._lock:
            self._handlers[(tenant_id, row.capability, row.actor_id)] = row

    def handlers(self, tenant_id, capability, at):
        with self._lock:
            return tuple(
                row for (owner, scope, _), row in self._handlers.items()
                if owner == tenant_id and scope == capability and at < row.valid_until
            )


class SyntheticServiceEvidence:
    is_fake = True

    def __init__(self, world):
        self.world = world

    def contracted_service(self, tenant_id, customer_id, contract_id, at, contract_service_id=None):
        binding = self.world.modules.get("M02")
        if binding is None:
            return None

        def read(state):
            contract = state.contracts.get((tenant_id, contract_id))
            if contract is None or contract.customer_id != customer_id or contract.status != "effective":
                return None
            if contract.effective_at is None or at < contract.effective_at:
                return None
            matches = [
                row for (tenant, _), row in state.entitlements.items()
                if tenant == tenant_id and row.customer_id == customer_id and row.contract_id == contract_id
                and row.status == "active" and row.valid_from <= at < row.valid_until
                and (contract_service_id is None or row.contract_service_id == contract_service_id)
            ]
            # Bind the work to a unique service line. A future contract with
            # several active service lines requires explicitly choosing one.
            if len(matches) != 1:
                return None
            entitlement = matches[0]
            return ContractServiceReference(entitlement.contract_service_id, entitlement.id)

        return binding.repository.read(read)

    def contact_consent(self, tenant_id, customer_id, consent_id):
        binding = self.world.modules.get("M01")
        if binding is None:
            return False

        def read(state):
            latest = max(
                (row for (tenant, _), row in state.consents.items()
                 if tenant == tenant_id and row.customer_id == customer_id and row.purpose == "marketing"),
                default=None, key=lambda row: (row.recorded_at, row.created_at),
            )
            return latest is not None and latest.id == consent_id and latest.granted

        return binding.repository.read(read)

    def published_report(self, tenant_id, customer_id, publication_id, at):
        binding = self.world.modules.get("M08")
        if binding is None:
            return None

        def read(state):
            publication = state.publications.get((tenant_id, publication_id))
            if (publication is None or publication.state != "published" or publication.published_at is None
                    or not publication.published_at <= at < publication.valid_until):
                return None
            if not any(
                tenant == tenant_id and row.customer_id == customer_id and row.publication_id == publication_id
                for (tenant, _), row in state.recipients.items()
            ):
                return None
            return publication.report_version_id

        return binding.repository.read(read)
