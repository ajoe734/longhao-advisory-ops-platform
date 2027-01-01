"""``longhao_platform.app.PlatformRuntime.discover_modules()`` registration hook.

Wires this module's InMemory repository and its own fake/synthetic adapters
(the same composition used by tests/modules/finance_control). The service's own
environment guard rejects fake ports outside local/development/test, so in
production module discovery reports M14 as broken instead of silently
serving through synthetic adapters.

``runtime.m14_host`` is the only durable composition: PostgreSQL plus adapters the
host vouches for. It is refused together with synthetic providers, because the
``SyntheticWorld`` delivers events that no producer has stored.

Payables, payment batches and cost records run only with synthetic providers until the company
approves their policies. ``runtime.m14_spending_storage`` keeps those records in PostgreSQL.

With synthetic providers the module also joins the development
``SyntheticWorld``: its consumer receives the events it subscribes to, its fake
evidence store learns every registered synthetic asset, and its fakes are
exposed to the world's cross-module projections.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Any

from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext
from .http import create_fastapi_router
from .ports import (
    EvidenceAssetPort, ExportFilePort, FakeEvidenceAssets, FakeRefundProvider, FakeSettlementStatements, FakeTaxMappings,
    LedgerSourcePort, PayerCheckPort, RecognitionPolicyPort, RefundEligibility, RefundEligibilityPort,
    RefundProviderPort, SettlementStatementPort, TaxMappingPort,
)
from .repository import InMemoryRepository
from .service import FinanceControlService

if TYPE_CHECKING:
    from .postgres_repository import PostgresRepository

MODULE_ID = "M14"


def _trusted(port: Any, *methods: str) -> None:
    if getattr(port, "is_fake", None) is not False or not all(callable(getattr(port, name, None)) for name in methods):
        raise RuntimeError("M14 host requires explicitly trusted adapters")


class _SyntheticRefundEligibility:
    """Resolve the source at call time, independent of module registration order."""

    is_fake = True

    def __init__(self, world: Any) -> None:
        self.world = world

    def refund_payment_eligibility(self, context: ActorContext, original_payment_id: str) -> RefundEligibility:
        from modules.aml_cft.domain import ActorContext as ReviewActor

        review = self.world.service("M04", "service")
        actor = ReviewActor(context.tenant_id, context.actor_id, context.roles, context.scopes,
                            principal_type=context.principal_type, purpose=context.purpose)
        result = review.refund_payment_eligibility(actor, original_payment_id)
        unlinked = (result.linkage == "unlinked" and result.status == "not_linked"
                    and result.decided_at is None and result.expires_at is None)
        approved = (result.linkage == "linked" and result.status == "approved"
                    and result.decided_at is not None and result.expires_at is not None)
        return RefundEligibility(result.tenant_id, result.original_payment_id,
                                 result.eligible is True and (unlinked or approved) and not result.version_changed,
                                 result.decided_at, result.expires_at)


@dataclass(frozen=True)
class M14Host:
    repository: PostgresRepository
    refund_provider: RefundProviderPort
    settlement_statements: SettlementStatementPort
    evidence: EvidenceAssetPort
    tax_mappings: TaxMappingPort
    export_files: ExportFilePort
    recognition_policies: RecognitionPolicyPort
    # Without these a third-party receipt stays held, and a close lists the missing sub-ledgers.
    payer_checks: PayerCheckPort | None = None
    ledger_sources: LedgerSourcePort | None = None
    refund_eligibility: RefundEligibilityPort | None = None

    def compose(self, runtime: Any) -> FinanceControlService:
        from longhao_platform.app import SyntheticAuthenticator

        from .postgres_repository import PostgresRepository

        if getattr(runtime.config, "synthetic_providers", None) is not False:
            raise RuntimeError("M14 host cannot be combined with synthetic providers")
        if type(self.repository) is not PostgresRepository:
            raise RuntimeError("M14 host requires PostgreSQL")
        if isinstance(getattr(runtime, "base_authenticator", None), SyntheticAuthenticator):
            raise RuntimeError("M14 host requires a verified authenticator")
        _trusted(runtime.authenticator, "authenticate")
        _trusted(self.refund_provider, "submit", "query")
        _trusted(self.settlement_statements, "parse")
        _trusted(self.evidence, "exists")
        _trusted(self.tax_mappings, "approved")
        _trusted(self.export_files, "store")
        _trusted(self.recognition_policies, "approved")
        if self.refund_eligibility is not None:
            _trusted(self.refund_eligibility, "refund_payment_eligibility")
        if self.payer_checks is not None:
            _trusted(self.payer_checks, "cleared")
        if self.ledger_sources is not None:
            _trusted(self.ledger_sources, "open_items")
        return FinanceControlService(
            self.repository, self.refund_provider, self.settlement_statements, self.evidence, self.tax_mappings,
            export_files=self.export_files, recognition_policies=self.recognition_policies, payer_checks=self.payer_checks,
            ledger_sources=self.ledger_sources, refund_eligibility=self.refund_eligibility,
            environment=runtime.config.environment,
        )


def _context_resolver(runtime: Any):
    names = {f.name for f in fields(ActorContext)}
    world = world_for(runtime)

    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if not principal.enabled:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity is disabled.")
        if principal.actor_type == "service":
            principal_type = "service"
        elif principal.actor_type == "customer":
            principal_type = "customer"
        else:
            principal_type = "staff"
        kwargs: dict[str, Any] = {
            "tenant_id": str(principal.tenant_id),
            "actor_id": str(principal.actor_id),
            "roles": principal.roles,
            "principal_type": principal_type,
        }
        if "customer_id" in names:
            # A signed-in member acts as the M01 customer its LegendFlow identity is linked to.
            customer = world.customer_for(str(principal.actor_id)) if world is not None else str(principal.actor_id)
            kwargs["customer_id"] = customer if principal_type == "customer" else None
        if "actor_type" in names:
            kwargs["actor_type"] = principal.actor_type
        try:
            return ActorContext(**kwargs)
        except Exception as exc:  # the module rejects this principal type (e.g. customers on staff-only modules)
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity type cannot use this module.") from exc

    return resolve


def register(runtime: Any) -> None:
    host = getattr(runtime, "m14_host", None)
    if host is not None:
        if type(host) is not M14Host:
            raise RuntimeError("runtime.m14_host must be an M14Host")
        service = host.compose(runtime)
        runtime.include_router(create_fastapi_router(service, _context_resolver(runtime)))
        # Event consumers and queue workers run beside the API and need the same service.
        runtime.m14_finance_control = service
        return

    env = runtime.config.environment
    repository = InMemoryRepository()
    refund_provider = FakeRefundProvider()
    statements = FakeSettlementStatements()
    evidence = FakeEvidenceAssets()
    tax_mappings = FakeTaxMappings()
    world = world_for(runtime)
    payer_checks = ledger_sources = None
    if world is not None:
        from longhao_platform.synthetic_projections import SyntheticLedgers, SyntheticPayerChecks

        payer_checks, ledger_sources = SyntheticPayerChecks(world), SyntheticLedgers(world)
    service = FinanceControlService(
        repository, refund_provider, statements, evidence, tax_mappings, payer_checks=payer_checks,
        ledger_sources=ledger_sources, environment=env,
        refund_eligibility=_SyntheticRefundEligibility(world) if world is not None else None,
    )
    router = create_fastapi_router(service, _context_resolver(runtime))

    if world is not None:
        from modules.finance.composition import compose_spending
        from modules.finance.ports import FakePaymentRail, FakeSupplierAccounts, FakeVouchers
        from workers.tasks.finance_control.consumer import M14EventConsumer

        vouchers, supplier_accounts, payment_rail = FakeVouchers(), FakeSupplierAccounts(), FakePaymentRail()

        world.bind(
            MODULE_ID,
            repository,
            consumer=M14EventConsumer(service),
            evidence_sink=lambda tenant, asset_id, record: evidence.add(tenant, asset_id),
            service=service,
            refund_provider=refund_provider,
            statements=statements,
            tax_mappings=tax_mappings,
            vouchers=vouchers,
            supplier_accounts=supplier_accounts,
            payment_rail=payment_rail,
            spending=compose_spending(runtime, source=vouchers, accounts=supplier_accounts, rail=payment_rail, evidence=evidence,
                                      persistence=getattr(runtime, "m14_spending_storage", None)),
        )
    runtime.include_router(router)
