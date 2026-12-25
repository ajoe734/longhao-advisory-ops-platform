"""Least-privilege Customer 360 read projection.

The projection deliberately joins authoritative module read models only at the
HTTP read boundary.  It never becomes a source of truth, never returns raw
KYC/AML evidence, and marks an unavailable module ``degraded`` rather than
pretending that a customer has no records.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from modules.customer_identity_application.domain import wire_time
from modules.customer_identity_application.ports import SourceSnapshot


class SyntheticCustomer360Sources:
    """Development adapter over the already-bound synthetic module repositories.

    Production must replace this adapter with purpose-scoped projection ports;
    this object is only installed when ``SyntheticWorld`` is active.  Keeping
    the output to section summaries prevents a convenient Customer 360 screen
    from bypassing the owning module's sensitive-detail APIs.
    """

    is_fake = True

    def __init__(self, world: Any) -> None:
        self.world = world

    def snapshots(self, tenant_id: str, customer_id: str) -> list[SourceSnapshot]:
        if tenant_id != self.world.tenant_id:
            return []
        return [
            self._contracts(customer_id),
            self._profile(customer_id),
            self._portfolios(customer_id),
            self._signals(customer_id),
            self._opportunities(customer_id),
            self._services(customer_id),
            self._finance(customer_id),
        ]

    def _source(self, module_id: str, source: str, reader: Callable[[Any], list[dict[str, Any]]]) -> SourceSnapshot:
        binding = self.world.modules.get(module_id)
        if binding is None:
            return SourceSnapshot(source, "degraded", None, None, "PROFILE_SOURCE_NOT_BOUND")
        try:
            items = binding.repository.read(reader)
        except Exception:
            return SourceSnapshot(source, "degraded", None, None, "PROFILE_SOURCE_UNAVAILABLE")
        latest = self._latest(items)
        return SourceSnapshot(source, "available", latest, items)

    @staticmethod
    def _latest(items: list[dict[str, Any]]) -> datetime | None:
        values = [row.pop("_as_of", None) for row in items]
        parsed = [value for value in values if isinstance(value, datetime)]
        return max(parsed) if parsed else None

    @staticmethod
    def _row(record: Any, fields: dict[str, Any]) -> dict[str, Any]:
        value = dict(fields)
        value["_as_of"] = getattr(record, "updated_at", None) or getattr(record, "created_at", None)
        return value

    @staticmethod
    def _time(value: Any) -> str | None:
        return wire_time(value) if isinstance(value, datetime) else None

    def _contracts(self, customer_id: str) -> SourceSnapshot:
        def read(state: Any) -> list[dict[str, Any]]:
            rows = [row for (tenant, _), row in state.contracts.items() if tenant == self.world.tenant_id and row.customer_id == customer_id]
            return [self._row(row, {
                "contract_id": row.id, "application_id": row.application_id, "state": row.status,
                "effective_at": self._time(row.effective_at), "terminated_at": self._time(row.terminated_at),
                "service_count": sum(1 for (tenant, _), service in state.contract_services.items() if tenant == self.world.tenant_id and service.contract_id == row.id),
            }) for row in sorted(rows, key=lambda item: item.created_at)]
        return self._source("M02", "contracts", read)

    def _profile(self, customer_id: str) -> SourceSnapshot:
        def read(state: Any) -> list[dict[str, Any]]:
            submissions = [self._row(row, {
                "kind": "kyc", "submission_id": row.id, "application_id": row.application_id,
                "state": row.status, "form_version": row.form_version, "next_review_due_at": self._time(row.next_review_due_at),
                "recorded_at": self._time(row.updated_at),
            }) for (tenant, _), row in state.submissions.items() if tenant == self.world.tenant_id and row.customer_id == customer_id]
            assessments = [self._row(row, {
                "kind": "suitability", "assessment_id": row.id, "application_id": row.application_id,
                "state": row.status, "questionnaire_version": row.questionnaire_version, "rule_version": row.rule_version,
                "next_review_due_at": self._time(row.next_review_due_at), "recorded_at": self._time(row.updated_at),
            }) for (tenant, _), row in state.assessments.items() if tenant == self.world.tenant_id and row.customer_id == customer_id]
            return sorted(submissions + assessments, key=lambda item: (item.get("application_id", ""), item["kind"]))
        return self._source("M03", "profile", read)

    def _portfolios(self, customer_id: str) -> SourceSnapshot:
        def read(state: Any) -> list[dict[str, Any]]:
            rows = [row for (tenant, _), row in state.entitlements.items() if tenant == self.world.tenant_id and row.customer_id == customer_id]
            return [self._row(row, {
                "entitlement_id": row.id, "contract_id": row.contract_id, "service_code": row.feature_code,
                "state": row.status, "valid_until": self._time(row.valid_until),
                # M02 entitlement feature codes are service identifiers, not
                # Pantheon portfolio IDs.  Do not infer an investment product
                # reference from naming; UI must show it as not established
                # until an owning module provides an authoritative reference.
                "portfolio_reference": None,
            }) for row in sorted(rows, key=lambda item: item.created_at)]
        return self._source("M02", "portfolios", read)

    def _signals(self, customer_id: str) -> SourceSnapshot:
        def read(state: Any) -> list[dict[str, Any]]:
            rows = [row for (tenant, _), row in state.deliveries.items() if tenant == self.world.tenant_id and row.customer_id == customer_id]
            return [self._row(row, {
                "delivery_id": row.id, "publication_id": row.publication_id, "state": row.status,
                "channel": row.channel, "accepted_at": self._time(row.accepted_at), "delivered_at": self._time(row.delivered_at),
            }) for row in sorted(rows, key=lambda item: item.created_at)]
        return self._source("M09", "signals", read)

    def _opportunities(self, customer_id: str) -> SourceSnapshot:
        def read(state: Any) -> list[dict[str, Any]]:
            rows = [row for (tenant, _), row in state.opportunities.items() if tenant == self.world.tenant_id and row.customer_id == customer_id]
            return [self._row(row, {
                "opportunity_id": row.id, "type": row.kind, "service_code": row.target_service_code,
                "state": row.status, "due_at": self._time(row.due_at), "owner_id": row.owner_actor_id,
            }) for row in sorted(rows, key=lambda item: item.created_at)]
        return self._source("M10", "opportunities", read)

    def _services(self, customer_id: str) -> SourceSnapshot:
        def read(state: Any) -> list[dict[str, Any]]:
            rows = [row for (tenant, _), row in state.cases.items() if tenant == self.world.tenant_id and row.customer_id == customer_id]
            return [self._row(row, {
                "case_id": row.id, "state": row.status, "category": row.category, "priority": row.priority,
                "assignee_id": row.assignee_id, "opened_at": self._time(row.created_at),
            }) for row in sorted(rows, key=lambda item: item.created_at)]
        return self._source("M13", "services", read)

    def _finance(self, customer_id: str) -> SourceSnapshot:
        def read(state: Any) -> list[dict[str, Any]]:
            payments = [self._row(row, {
                "kind": "payment", "payment_id": row.id, "state": row.status, "contract_id": None,
                "currency": row.currency,
            }) for (tenant, _), row in state.payments.items() if tenant == self.world.tenant_id and row.customer_id == customer_id]
            refunds = [self._row(row, {
                "kind": "refund", "refund_id": row.id, "state": row.status, "contract_id": row.contract_id,
                "currency": row.currency,
            }) for (tenant, _), row in state.refunds.items() if tenant == self.world.tenant_id and row.customer_id == customer_id]
            return sorted(payments + refunds, key=lambda item: (item["kind"], item.get("payment_id", item.get("refund_id", ""))))
        return self._source("M14", "finance", read)
