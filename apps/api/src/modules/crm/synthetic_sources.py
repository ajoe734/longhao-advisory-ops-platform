"""Local UC-11 source feed and fixed offers. These values are synthetic only."""
from __future__ import annotations

from copy import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

from .domain import ConflictError, DependencyUnavailableError, wire_time
from .source_policy import (
    GUIDED_SERVICE, AnnualObligation, Capacity, DataItem, DataUse, DemandEvidence, FixedOffer, RenewalFacts, RuleSettings,
    SOURCE_CONDITIONS, SOURCE_FIELDS, TARGET_ASSESSMENT, SourceRule, SourceSignal,
)


# Test values only. The company has not decided any of them.
WINDOWS = {"observation_window_days": 90, "contact_cooldown_days": 7}
SETTINGS = {
    "S01": RuleSettings(7, 3, 1, **WINDOWS),
    "S02": RuleSettings(10, 3, 1, **WINDOWS),
    "S03": RuleSettings(14, 3, 2, **WINDOWS),
    "S04": RuleSettings(21, 3, 2, **WINDOWS),
    "S05": RuleSettings(14, 3, 1, renewal_window_days=45, **WINDOWS),
    "S06": RuleSettings(21, 3, 1, **WINDOWS),
    "S07": RuleSettings(7, 3, 1, **WINDOWS),
}

SYNTHETIC_DEMAND = {
    "S03": "合成提問：希望每月有人說明研究方法與風險",
    "S04": "合成提問：希望有人一起討論個別配置",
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


# Legacy seed contracts can extend only their exact accepted terms (M02
# guard_renewal). Keep their fixed offer distinct from new sales versions.
SEED_RENEWALS = {
    f"{level}@offer-2026.11": replace(OFFERS[level], version="offer-2026.11")
    for level in ("standard", "guided")
}


class SyntheticSourceInputs:
    is_fake = True

    def __init__(self, world, start: datetime):
        self.world = world
        self.start = start
        self.signal_records: dict[str, SourceSignal] = {}
        # Approved plan and current reading by service code, as M02 pricing supplies them.
        # A service without one is a plain synthetic "available".
        self.plans: dict[str, tuple] = {}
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
                    period = state.contract_services.get((tenant, entitlement.contract_service_id))
                    version = period.features_snapshot.get("offer_version") if period else None
                    if f"{level}@{version}" in SEED_RENEWALS:
                        target = f"{level}@{version}"
                    received_at = max(received_at, entitlement.valid_until - timedelta(days=SETTINGS[source].renewal_window_days))
                result.append(SourceSignal(
                    synthetic_id(f"{entitlement_id}/{source}"), source, entitlement.customer_id,
                    received_at, condition, f"現有{OFFERS[level].title}", "合成履約訊號",
                    target, purpose, synthetic_id(f"{entitlement_id}/{purpose}"), True, 2,
                    level, entitlement.contract_id, entitlement_id, entitlement.valid_until,
                    demand=DemandEvidence(synthetic_id(f"{entitlement_id}/{source}/demand"), "question",
                                          SYNTHETIC_DEMAND[source], received_at) if source in SYNTHETIC_DEMAND else None,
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
        return (OFFERS.get(code) or SEED_RENEWALS.get(code)) if tenant_id == self.world.tenant_id else None

    def assignees(self, tenant_id, at):
        if tenant_id != self.world.tenant_id:
            return ()
        return tuple(str(PERSONAS_BY_KEY[key].id) for key in ("sales", "sales-2")
                     if not self.departed(tenant_id, str(PERSONAS_BY_KEY[key].id), at))

    def departed(self, tenant_id, actor_id, at):
        return bool(self._read("M11", lambda state: any(
            row.tenant_id == tenant_id and row.employee_id == actor_id and row.effective_at <= at
            for row in state.departures.values())))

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

    @staticmethod
    def _continues(period, previous):
        return (period.contract_id == previous.contract_id
                and period.predecessor_service_id == previous.contract_service_id
                and period.service_code == previous.feature_code and period.starts_at == previous.valid_until)

    @staticmethod
    def _renewal_setting(periods):
        """All services in one M02 term renew together. Preserve legacy automatic flags."""
        settings = {(period.auto_renew, getattr(period, "renewal_instruction", None)) for period in periods}
        if len(settings) != 1:
            return False, "inconsistent"
        automatic, instruction = settings.pop()
        if (not isinstance(automatic, bool) or instruction not in (None, "authorized", "declined")
                or (instruction is not None and automatic != (instruction == "authorized"))):
            return False, "inconsistent"
        return automatic, instruction

    def renewal(self, tenant_id, contract_id, entitlement_id, at):
        if tenant_id != self.world.tenant_id:
            return None

        def read(state):
            rows = [row for (tenant, key), row in state.entitlements.items()
                    if tenant == tenant_id and row.contract_id == contract_id and entitlement_id in (None, key)]
            if not rows:
                return None
            # The unscoped reminder comes from contract.effective (the initial term).
            # An unpaid amendment already has its own, later entitlement.
            if entitlement_id is None:
                rows = [item for item in rows
                        if (period := state.contract_services.get((tenant_id, item.contract_service_id)))
                        and period.predecessor_service_id is None]
                if not rows:
                    return None
            row = max(rows, key=lambda item: item.valid_until)
            # Scheduled termination clips access, not the agreed billing period.
            contract = state.contracts.get((tenant_id, contract_id))
            service = state.contract_services.get((tenant_id, row.contract_service_id))
            term_end = row.valid_until
            if (contract and contract.termination_effective_at == term_end and service
                    and service.contract_id == contract_id and service.service_code == row.feature_code
                    and service.starts_at == row.valid_from and service.starts_at < term_end < service.ends_at):
                term_end = service.ends_at
            periods = [period for (tenant, _), period in state.contract_services.items()
                       if tenant == tenant_id and period.contract_id == contract_id]
            current = [period for period in periods
                       if period.starts_at == row.valid_from and period.ends_at == term_end]
            automatic, instruction = self._renewal_setting(current)
            services = {row.contract_service_id: row.feature_code}
            if instruction is not None:
                # A peer's unresolved payment must not be recorded as a refusal.
                services = {period.id: period.service_code for period in current}
                initial = [(period.service_chain_id, period.service_code) for period in periods
                           if period.predecessor_service_id is None]
                if (services.get(row.contract_service_id) != row.feature_code
                        or sorted(initial) != sorted((period.service_chain_id, period.service_code) for period in current)):
                    instruction = "inconsistent"
            # An upgrade also names the contract before it. Only the same service continues this one.
            successor = next((key for (tenant, key), later in sorted(state.contracts.items())
                              if tenant == tenant_id and later.preceding_contract_id == contract_id
                              and later.customer_id == row.customer_id
                              and later.status in {"accepted", "effective", "terminated", "expired"}
                              and (later.termination_effective_at is None or later.termination_effective_at > term_end)
                              and any(item["service_code"] in services.values() for item in later.service_selections)), None)
            extensions = {period.id: period for period in periods
                          if services.get(period.predecessor_service_id) == period.service_code
                          and period.starts_at == term_end}
            stopping = bool(contract and contract.termination_effective_at and contract.termination_effective_at <= term_end)
            facts = RenewalFacts(term_end, "automatic" if automatic else "manual",
                                 successor_contract_id=successor, termination_registered=stopping,
                                 renewal_instruction=instruction)
            active = {item.contract_service_id for (tenant, _), item in state.entitlements.items()
                      if tenant == tenant_id and item.contract_id == contract_id and item.customer_id == row.customer_id
                      and item.contract_service_id in extensions
                      and (item.status == "active" or item.payment_condition_ref)}
            invoiceable = services | {key: period.service_code for key, period in extensions.items()}
            return row.customer_id, facts, invoiceable, set(extensions), active

        found = self._read("M02", read)
        if not found:
            return None
        customer_id, facts, invoiceable, extensions, active = found

        def payments(state):
            rows = []
            for (tenant, _), payment in state.payments.items():
                invoice = state.invoices.get((tenant_id, payment.invoice_id))
                # Before amendment, finance can bill the next term on the current
                # service ID. After amendment it uses the direct successor ID.
                if (tenant == tenant_id and invoice and invoice.contract_id == contract_id
                        and invoice.customer_id == customer_id
                        and any(invoiceable.get(line.contract_service_id) == line.service_code
                                and line.service_period_start == facts.ends_at.date()
                                for line in invoice.lines)):
                    # M14 may accept multiple payments on one invoice. Never
                    # pool amounts across invoices or equate an instalment with settlement.
                    status = payment.status
                    if status == "paid" and invoice.paid_amount < invoice.total_amount:
                        status = "partial"
                    rows.append((payment.created_at, payment.id, status, payment.invoice_id))
            return sorted(rows)

        rows = self._read("M14", payments) or []
        # One unanswered payment outranks any other result: nobody may assume it failed.
        open_rows = [row for row in rows if row[2] in {"pending", "authorized", "unknown"}]
        if open_rows:
            return replace(facts, payment="unknown", payment_id=open_rows[-1][1])
        # The term may span several invoices. A full payment or an activation
        # receipt on one service cannot clear the balance on a different bill.
        partial = [row for row in rows if row[2] == "partial"]
        if partial:
            outstanding = {row[3] for row in partial}
            failed = [row for row in rows if row[2] == "failed" and row[3] in outstanding]
            return replace(facts, payment="failed", payment_id=(failed or partial)[-1][1])
        # Only M02 can confirm an extension on this contract, including its period identity.
        # A paid but inactive service must not be masked by an active sibling on the same term.
        missing = extensions - active if facts.ends_at <= at else set()
        for period_id in sorted(extensions, key=lambda key: (key not in missing, key)):
            receipt = self.world.service("M02", "service").payments.period_ref(tenant_id, period_id)
            if receipt:
                return replace(facts, payment="settled", payment_id=receipt, successor_contract_id=contract_id,
                               activation_missing=period_id in missing)
        if not rows:
            return facts
        paid_rows = [row for row in rows if row[2] == "paid"]
        failed_rows = [row for row in rows if row[2] == "failed"]
        # For an outstanding balance, finance needs the failed attempt if one exists.
        latest = (paid_rows or failed_rows or rows)[-1]
        return replace(facts, payment="settled" if paid_rows else "failed", payment_id=latest[1])

    def held_entitlement(self, tenant_id, customer_id, service_code, at):
        if tenant_id != self.world.tenant_id:
            return None
        return self._read("M02", lambda state: next(
            (key for (tenant, key), row in sorted(state.entitlements.items())
             if tenant == tenant_id and row.customer_id == customer_id and row.feature_code == service_code
             and row.status == "active" and row.valid_from <= at < row.valid_until), None))

    def data_items(self, tenant_id, signal, offer, at):
        """M03 owns the assessment. CRM reads its state and never fills in an answer."""
        def read(state):
            return [row for (tenant, _), row in state.assessments.items()
                    if tenant == tenant_id and row.customer_id == signal.customer_id and row.assessed_at]

        rows = (self._read("M03", read) or []) if tenant_id == self.world.tenant_id else []
        latest = max(rows, key=lambda row: row.assessed_at, default=None)
        if latest is None:
            status = "missing"
        elif latest.status == "not_suitable":
            status = "unsuitable"
        elif latest.status not in {"suitable", "conditional"} or (latest.next_review_due_at and latest.next_review_due_at <= at):
            status = "expired"
        else:
            status = "valid"
        covered = status == "valid" and offer.service_code in latest.service_codes
        items = [
            DataItem("suitability_assessment", "確認會員投資屬性仍有效", status, version=latest.rule_version if latest else None),
            DataItem(TARGET_ASSESSMENT, "確認目標服務適合會員，報價前完成", "valid" if covered else "missing", required=False),
        ]
        if offer.service_code == GUIDED_SERVICE:
            items.append(DataItem("portfolio_holdings", "親帶服務討論個別配置，未提供時不得假定持倉", "missing", required=False))
        return tuple(items)

    def capacity(self, tenant_id, offer, at):
        if tenant_id != self.world.tenant_id:
            return Capacity("unknown")
        if offer.service_code not in self.plans:
            return Capacity("available")
        plan, reading = self.plans[offer.service_code]
        release = plan.current(at)
        state = plan.status(release.snapshot.number, now=at, availability=reading) if release else "source_unavailable"
        if state == "effective":
            return Capacity("available")
        if state == "capacity_insufficient":
            return Capacity("full", reading.next_available_on)
        return Capacity("unknown")

    def data_uses(self, tenant_id, source, at):
        if tenant_id != self.world.tenant_id:
            return ()
        purpose = SOURCE_CONDITIONS[source][2]
        return (*(DataUse(name, purpose, True, "synthetic-1") for name in SOURCE_FIELDS[source]),
                DataUse("portfolio_profit", purpose, False, "synthetic-1", "獲利資料未核准用於篩選業務機會"))

    def open_service_case(self, tenant_id, opportunity_id, signal, reason, at, correlation_id):
        from modules.service_cases.domain import ActorContext, DomainError

        service = self.world.service("M13", "service") if tenant_id == self.world.tenant_id else None
        if not hasattr(service, "create_service_case"):
            raise DependencyUnavailableError("M13 case intake unavailable")
        receiver = copy(service)
        receiver._clock = lambda: at
        context = ActorContext(tenant_id, synthetic_id("misfiled-relay"), frozenset({"service_agent"}), principal_type="service")
        body = {"customer_id": signal.customer_id, "intake_channel": "web", "category": "other", "priority": "normal",
                "subject": "業務機會改列服務案件", "description": f"來源事件 {signal.id}。更正原因：{reason}"}
        try:
            result = receiver.create_service_case(context, body, idempotency_key=f"crm-misfiled-{opportunity_id}",
                                                  correlation_id=correlation_id)
        except DomainError as exc:
            raise DependencyUnavailableError("M13 case intake unavailable") from exc
        return result.data["id"]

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
            if not contract:
                return False, False
            if assignment.source == "S05" and contract.id == prior:
                # The original acceptance survives a renewal amendment. The new
                # service records when it was agreed and when its term begins.
                previous = state.entitlements.get((tenant_id, assignment.signal.current_entitlement_id))
                if not previous or not self._continues(service, previous):
                    return False, False
                agreed_at, effective_at = service.created_at, service.starts_at
            else:
                if prior is not None and contract.preceding_contract_id != prior:
                    return False, False
                agreed_at, effective_at = contract.created_at, contract.effective_at
            accepted = bool(
                contract.status in {"accepted", "effective"} and contract.customer_id == assignment.signal.customer_id
                and contract.application_id == conversion.application_id
                and contract.company_acceptance_id and assignment.recommended_at <= agreed_at <= at
                and service.service_code == offer.service_code
                and selection.get("offer_version") == offer.version and selection.get("quantity") == 1
                and selection.get("billing_interval") == offer.billing_interval
                and selection.get("quoted_price", {}).get("currency") == offer.currency
                and Decimal(selection.get("quoted_price", {}).get("amount", "0")) == Decimal(offer.amount)
            )
            active = bool(
                accepted and contract.status == "effective" and effective_at
                and assignment.recommended_at <= effective_at <= at
                and entitlement and entitlement.customer_id == contract.customer_id and entitlement.status == "active"
                and progress["paid"] and entitlement.payment_condition_ref == payment.id
                and entitlement.valid_from <= at < entitlement.valid_until
            )
            return accepted, active

        progress["accepted"], progress["active"] = self._read("M02", read) or (False, False)
        return progress

    def current_claim(self, tenant_id, customer_id, at):
        def read(state):
            return next(((row.owner_actor_id, row.id, row.source_pool_entry_id)
                         for (tenant, _), row in state.assignments.items()
                         if tenant == tenant_id and row.customer_id == customer_id and row.source_pool_entry_id
                         and row.valid_from <= at and (row.valid_until is None or row.valid_until > at)), None)
        return self._read("M11", read)

    def transaction_at(self, tenant_id, conversion, service_code, at):
        application = self._read("M01", lambda state: state.applications.get((tenant_id, conversion.application_id)))
        if not application or application.customer_id != conversion.customer_id:
            return None
        payment = self._read("M14", lambda state: state.payments.get((tenant_id, conversion.finance_transaction_ref)))
        if not (payment and payment.status == "paid" and payment.customer_id == conversion.customer_id
                and payment.application_id == conversion.application_id and payment.paid_at and payment.paid_at <= at):
            return None

        def read(state):
            service = state.contract_services.get((tenant_id, conversion.contract_service_id))
            if not service or service.service_code != service_code:
                return None
            contract = state.contracts.get((tenant_id, service.contract_id))
            if not (contract and contract.customer_id == conversion.customer_id and contract.company_acceptance_id
                    and contract.application_id == conversion.application_id and contract.status == "effective"
                    and contract.effective_at and contract.effective_at <= at):
                return None
            if any(t == tenant_id and row.contract_service_id == service.id and row.customer_id == contract.customer_id
                   and row.status == "active" and row.payment_condition_ref == payment.id and row.valid_from <= at < row.valid_until
                   for (t, _), row in state.entitlements.items()):
                return min(contract.effective_at, payment.paid_at)
            return None

        return self._read("M02", read)

    def customer_transactions(self, tenant_id, customer_id, service_code, at):
        """This customer's formal transactions for one service, each with what still keeps it from counting."""
        if tenant_id != self.world.tenant_id:
            return ()

        def read(state):
            rows = []
            for (owner, _), service in state.contract_services.items():
                contract = state.contracts.get((tenant_id, service.contract_id)) if owner == tenant_id else None
                if not contract or contract.customer_id != customer_id or service.service_code != service_code:
                    continue
                refs = {row.payment_condition_ref for (t, _), row in state.entitlements.items()
                        if t == tenant_id and row.contract_service_id == service.id and row.status == "active"
                        and row.valid_from <= at < row.valid_until}
                rows.append((contract, service.id, refs))
            return rows

        contracts = self._read("M02", read) or []
        payments = self._read("M14", lambda state: [row for (t, _), row in state.payments.items()
                                                    if t == tenant_id and row.customer_id == customer_id]) or []
        result = []
        for contract, service_id, entitled in contracts:
            own = [row for row in payments if row.application_id == contract.application_id]
            paid = next((row for row in own if row.status == "paid" and row.paid_at and row.paid_at <= at and row.id in entitled),
                        None) or next((row for row in own if row.status == "paid"), None)
            payment = paid or max(own, key=lambda row: row.created_at, default=None)
            effective = contract.status == "effective" and contract.effective_at is not None and contract.effective_at <= at
            blockers = [code for code, failed in (
                ("company_acceptance_pending", not contract.company_acceptance_id),
                ("payment_result_unknown", not paid and bool(payment) and payment.status != "failed"),
                ("payment_not_received", not payment or payment.status == "failed"),
                ("contract_not_effective", not effective),
                ("entitlement_not_active", bool(paid) and paid.id not in entitled),
            ) if failed]
            result.append({
                "application_id": contract.application_id, "contract_id": service_id,
                "finance_transaction_ref": payment.id if payment else None, "service_code": service_code,
                "amount": {"amount": str(payment.amount), "currency": payment.currency} if payment else None,
                "paid_at": wire_time(paid.paid_at) if paid and paid.paid_at else None,
                "effective_at": wire_time(contract.effective_at) if contract.effective_at else None,
                "established": not blockers, "blockers": blockers,
            })
        return tuple(sorted(result, key=lambda row: (row["effective_at"] or "", row["contract_id"]), reverse=True))

    def refunds(self, tenant_id, payment_id):
        rows = self._read("M14", lambda state: [row for (t, _), row in state.refunds.items()
                                                if t == tenant_id and row.original_payment_id == payment_id]) or []
        return tuple({
            "refund_id": row.id, "state": row.status, "confirmed_at": wire_time(row.confirmed_at) if row.confirmed_at else None,
            "amount": {"amount": str(row.requested_amount if row.approved_amount is None else row.approved_amount), "currency": row.currency},
        } for row in sorted(rows, key=lambda row: (row.created_at, row.id)))

    def commission_state(self, tenant_id, conversion_id):
        """Where the commission of one ruling stands. Amounts stay with finance and the recipient."""
        def read(state):
            entries = {row.id: row for (t, _), row in state.entries.items()
                       if t == tenant_id and row.conversion_id == conversion_id and row.beneficiary_type == "sales"}
            paid = {row.entry_id for (t, _), row in state.payout_lines.items() if t == tenant_id and row.accepted is True}
            runs = [state.runs[tenant_id, row.run_id] for row in entries.values()]
            adjusted = any(row.original_entry_id in entries for (t, _), row in state.adjustments.items() if t == tenant_id)
            stage = ("none" if not entries else "adjusted" if adjusted else "paid" if entries.keys() <= paid
                     else "approved" if all(run.state in {"approved", "exported"} for run in runs) else "calculated")
            return {"state": stage, "recipient_ids": sorted({row.beneficiary_actor_id for row in entries.values() if row.beneficiary_actor_id})}

        found = self._read("M12", read) if tenant_id == self.world.tenant_id else None
        return found or {"state": "none", "recipient_ids": []}

    def realized(self, tenant_id, conversions):
        """Cash, recognized revenue and refunds of these deals, kept apart. Cost has no source here, so it stays unknown."""
        payments = {row.finance_transaction_ref for row in conversions}
        services = {row.contract_service_id for row in conversions}

        def read(state):
            own = [row for (t, _), row in state.payments.items() if t == tenant_id and row.id in payments and row.status == "paid"]
            recognized = [row for (t, _), row in state.revenue_recognitions.items()
                          if t == tenant_id and row.contract_service_id in services]
            refunded = [row for (t, _), row in state.refunds.items()
                        if t == tenant_id and row.original_payment_id in payments and row.confirmed_at]
            currencies = {row.currency for row in (*own, *recognized, *refunded)}
            if len(currencies) > 1:
                return None
            total = lambda values: str(sum(values, Decimal(0)))
            return {
                "currency": next(iter(currencies), "TWD"), "collected": total(row.amount for row in own),
                "recognized": total(row.untaxed_amount for row in recognized),
                "refunded": total(row.approved_amount or row.requested_amount for row in refunded),
                "cost": None, "contribution": None, "cost_state": "unsettled", "expected_state": "TBD",
            }

        return self._read("M14", read) if tenant_id == self.world.tenant_id else None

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
