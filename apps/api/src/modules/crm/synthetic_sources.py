"""Local UC-11 source feed and fixed offers. These values are synthetic only."""
from __future__ import annotations

from copy import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

from .domain import ConflictError, DependencyUnavailableError, wire_time
from .source_policy import AnnualObligation, FixedOffer, RuleSettings, SOURCE_CONDITIONS, SourceRule, SourceSignal


SETTINGS = {
    "S01": RuleSettings(7, 3, 1),
    "S02": RuleSettings(10, 3, 1),
    "S03": RuleSettings(14, 3, 2),
    "S04": RuleSettings(21, 3, 2),
    "S05": RuleSettings(14, 3, 1, renewal_window_days=45),
    "S06": RuleSettings(21, 3, 1),
    "S07": RuleSettings(7, 3, 1),
}

# Explicit synthetic contract terms, independent of the sales catalogue.
SYNTHETIC_ANNUAL_TERMS = {"STANDARD_ADVISORY": 30, "GUIDED_ADVISORY": 30}

OFFERS = {
    "online": FixedOffer("online", "offer-2026.11", "線上研究訂閱", "12000.00", "TWD", "year",
                         "一年期，提供研究與模型訊號", "RESEARCH_ACCESS"),
    "standard": FixedOffer("standard", "ux4-crm-synthetic-v1", "標準顧問方案", "24000.00", "TWD", "year",
                           "一年期，提供顧問服務與年度回顧", "STANDARD_ADVISORY"),
    "guided": FixedOffer("guided", "ux4-crm-synthetic-v1", "親帶顧問方案", "48000.00", "TWD", "year",
                         "一年期，提供專屬投組決策研究與顧問服務", "GUIDED_ADVISORY"),
}


def synthetic_id(label: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"https://synthetic.invalid/ux4-crm/{label}"))


class SyntheticSourceInputs:
    is_fake = True

    def __init__(self, world, start: datetime):
        self.world = world
        self.start = start
        self.signal_records: dict[str, SourceSignal] = {}
        self._make_sample_feed()

    def _make_sample_feed(self):
        for source, count in (("S01", 6), ("S02", 3), ("S07", 3)):
            condition, _, purpose = SOURCE_CONDITIONS[source]
            for index in range(count):
                label = f"{source}-{index}"
                # Customer 0 reappears in S02 with a separate event lineage.
                customer_label = "S01-0" if source == "S02" and index == 0 else label
                identifier = synthetic_id(f"signals/{label}")
                self.signal_records[identifier] = SourceSignal(
                    identifier, source, synthetic_id(f"customers/{customer_label}"),
                    self.start - timedelta(minutes=count - index), condition if (source, index) != ("S07", 2) else "support_question",
                    "初次接觸", "合成來源批次", "online" if source in {"S01", "S02"} else "standard", purpose,
                    None if (source, index) == ("S02", 2) else synthetic_id(f"consents/{label}"),
                    (source, index) != ("S02", 2), 1,
                )

    def _read(self, module_id, reader):
        module = self.world.modules.get(module_id)
        return module.repository.read(reader) if module else None

    def initial_rule(self, tenant_id, source):
        if tenant_id != self.world.tenant_id:
            return None
        start = datetime(2000, 1, 1, tzinfo=timezone.utc)
        return SourceRule(source, 1, SETTINGS[source], start)

    def signals(self, tenant_id, source):
        if tenant_id != self.world.tenant_id:
            return ()
        feed = tuple(row for row in self.signal_records.values() if row.source == source)
        if source == "S06":
            return feed + tuple(SourceSignal(
                synthetic_id(f"annual/{fact.cycle_id}/v{fact.version}"), source, fact.customer_id,
                fact.due_at, "annual_review_due", "契約年度回顧", "合成履約訊號", "", "service_review",
                None, False, 0, current_contract_id=fact.contract_id, current_entitlement_id=fact.entitlement_id,
                service_ends_at=fact.valid_until, obligation=fact,
            ) for fact in self._annual_terms(tenant_id))
        if source not in {"S03", "S04", "S05"}:
            return feed

        def read(state):
            result = []
            levels = {offer.service_code: level for level, offer in OFFERS.items()}
            for (tenant, entitlement_id), entitlement in state.entitlements.items():
                level = levels.get(entitlement.feature_code)
                if tenant != tenant_id or entitlement.status != "active" or not level:
                    continue
                if (source == "S03" and level != "online") or (source == "S04" and level != "standard"):
                    continue
                target = {"S03": "standard", "S04": "guided"}.get(source, level)
                condition, _, purpose = SOURCE_CONDITIONS[source]
                received_at = max(self.start, entitlement.valid_from)
                if source == "S05":
                    received_at = max(received_at, entitlement.valid_until - timedelta(days=SETTINGS[source].renewal_window_days))
                result.append(SourceSignal(
                    synthetic_id(f"{entitlement_id}/{source}"), source, entitlement.customer_id,
                    received_at, condition, f"現有{OFFERS[level].title}", "合成履約訊號",
                    target, purpose, synthetic_id(f"{entitlement_id}/{purpose}"), True, 2,
                    level, entitlement.contract_id, entitlement_id, entitlement.valid_until,
                ))
            return tuple(result)

        return feed + (self._read("M02", read) or ())

    def _annual_terms(self, tenant_id):
        """Fixture only. Production must supply explicit M02 obligations and periods."""
        def read(state):
            facts = []
            for (tenant, _), row in state.entitlements.items():
                days = SYNTHETIC_ANNUAL_TERMS.get(row.feature_code)
                if tenant != tenant_id or days is None or row.status != "active":
                    continue
                obligation = synthetic_id(f"review/{row.contract_service_id}")
                cycle = synthetic_id(f"{obligation}/{wire_time(row.valid_from)}/{wire_time(row.valid_until)}")
                facts.append(AnnualObligation(
                    tenant, row.contract_id, obligation, cycle, 1, row.customer_id, row.contract_service_id,
                    row.id, row.valid_from, row.valid_until, row.valid_until - timedelta(days=days),
                ))
            return facts

        facts = self._read("M02", read)
        if facts is None:
            raise DependencyUnavailableError("annual source unavailable")
        return facts

    def lookup(self, tenant_id, contract_id, obligation_id, cycle_id):
        from modules.service_cases.annual_review import AnnualReviewObligation

        if tenant_id == self.world.tenant_id:
            for fact in self._annual_terms(tenant_id):
                if (fact.contract_id, fact.obligation_id, fact.cycle_id) == (contract_id, obligation_id, cycle_id):
                    return AnnualReviewObligation(**vars(fact))
        return None

    def receive_annual_review_due(self, tenant_id, signal, at, correlation_id):
        from modules.service_cases.domain import ActorContext, DomainError

        service = self.world.service("M13", "service")
        if tenant_id != self.world.tenant_id or not hasattr(service, "receive_annual_review_due"):
            raise DependencyUnavailableError("M13 annual intake unavailable")
        # Isolate the fixture clock and authority from concurrent M13 requests.
        receiver = copy(service)
        receiver._clock = lambda: at
        if receiver.annual_review_source is None:
            receiver.annual_review_source = self
        fact = signal.obligation
        context = ActorContext(tenant_id, synthetic_id("annual-relay"), frozenset(),
                               frozenset({"annual_review:ingest"}), principal_type="service")
        body = {"event_id": signal.id, "contract_id": fact.contract_id, "obligation_id": fact.obligation_id,
                "cycle_id": fact.cycle_id, "due_at": wire_time(fact.due_at)}
        try:
            result = receiver.receive_annual_review_due(
                context, body, expected_version=fact.version, idempotency_key=f"annual-{signal.id}",
                correlation_id=correlation_id,
            )
        except DomainError as exc:
            if exc.status in (409, 412, 422):
                raise ConflictError("annual intake rejected", code=exc.code) from exc
            raise DependencyUnavailableError("M13 intake unavailable") from exc
        if result.status not in (200, 201):
            raise DependencyUnavailableError("M13 intake unconfirmed")
        return result.data

    def offer(self, tenant_id, code, at):
        return OFFERS.get(code) if tenant_id == self.world.tenant_id else None

    def assignees(self, tenant_id, at):
        if tenant_id != self.world.tenant_id:
            return ()
        return tuple(str(PERSONAS_BY_KEY[key].id) for key in ("sales", "sales-2"))

    def current_service_active(self, tenant_id, signal, at):
        if tenant_id != self.world.tenant_id:
            return False

        def read(state):
            entitlement = state.entitlements.get((tenant_id, signal.current_entitlement_id))
            contract = state.contracts.get((tenant_id, signal.current_contract_id))
            offer = OFFERS.get(signal.current_service)
            return bool(offer and entitlement and entitlement.feature_code == offer.service_code
                        and contract and contract.status == "effective"
                        and entitlement.customer_id == signal.customer_id
                        and entitlement.contract_id == signal.current_contract_id
                        and entitlement.status == "active" and entitlement.valid_from <= at < entitlement.valid_until)

        return bool(self._read("M02", read))

    def conversion_progress(self, tenant_id, assignment, conversion, at):
        progress = dict(accepted=False, paid=False, active=False)
        if tenant_id != self.world.tenant_id or not assignment.recommended_at or conversion is None:
            return progress
        offer = assignment.offer
        payment = self._read("M14", lambda state: state.payments.get((tenant_id, conversion.finance_transaction_ref)))
        progress["paid"] = bool(
            payment and payment.status == "paid" and payment.application_id == conversion.application_id
            and payment.customer_id == assignment.signal.customer_id and payment.currency == offer.currency
            and payment.amount >= Decimal(offer.amount) and payment.paid_at
            and assignment.recommended_at <= payment.paid_at <= at
        )

        def read(state):
            service = state.contract_services.get((tenant_id, conversion.contract_service_id))
            contract = state.contracts.get((tenant_id, service.contract_id)) if service else None
            entitlement_id = state.entitlement_by_service_feature.get((tenant_id, conversion.contract_service_id, offer.service_code))
            entitlement = state.entitlements.get((tenant_id, entitlement_id))
            selection = service.features_snapshot if service else {}
            prior = assignment.signal.current_contract_id
            accepted = bool(
                contract and contract.status in {"accepted", "effective"} and contract.customer_id == assignment.signal.customer_id
                and contract.application_id == conversion.application_id
                and contract.company_acceptance_id and contract.created_at >= assignment.recommended_at
                and (prior is None or contract.preceding_contract_id == prior)
                and service.service_code == offer.service_code
                and selection.get("offer_version") == offer.version and selection.get("quantity") == 1
                and selection.get("billing_interval") == offer.billing_interval
                and selection.get("quoted_price", {}).get("currency") == offer.currency
                and Decimal(selection.get("quoted_price", {}).get("amount", "0")) == Decimal(offer.amount)
            )
            active = bool(
                accepted and contract.status == "effective" and contract.effective_at
                and assignment.recommended_at <= contract.effective_at <= at
                and entitlement and entitlement.customer_id == contract.customer_id and entitlement.status == "active"
                and progress["paid"] and entitlement.payment_condition_ref == payment.id
                and entitlement.valid_from <= at < entitlement.valid_until
            )
            return accepted, active

        progress["accepted"], progress["active"] = self._read("M02", read) or (False, False)
        return progress

    def conversion_matches(self, tenant_id, assignment, conversion, at):
        return all(self.conversion_progress(tenant_id, assignment, conversion, at).values())

    def commission_recipient(self, tenant_id, conversion_id):
        if tenant_id != self.world.tenant_id:
            return None

        def read(state):
            recipients = {row.beneficiary_actor_id for (tenant, _), row in state.entries.items()
                          if tenant == tenant_id and row.conversion_id == conversion_id and row.beneficiary_type == "sales"}
            return next(iter(recipients)) if len(recipients) == 1 else None

        return self._read("M12", read)
