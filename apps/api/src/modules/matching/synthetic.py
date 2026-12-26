"""Fake owner projections wired only into the platform's synthetic world."""
from datetime import timedelta
from threading import RLock
from uuid import UUID

from modules.compliance.gate import MODEL_SIGNAL_SUBSCRIPTION, capability_for_service_code
from modules.kyc_suitability.domain import ForbiddenError, utc_now

from .domain import Inputs, Listing, Offer, Profile, WebsiteCorrection
from .service_impact import ContractLink, ContractLinkSnapshot, UpgradeLink


class SyntheticMatchingInputs:
    def __init__(self, world, kyc_repository):
        self.world = world
        self.kyc_repository = kyc_repository
        self._lock = RLock()
        self._profiles: dict[str, tuple[str, int, frozenset, frozenset, frozenset]] = {}
        self._listings: tuple[Listing, ...] | None = None
        self._offers: tuple[Offer, ...] | None = None
        self._subscriptions: dict[str, frozenset[str]] = {}

    def set_profile_facts(self, customer_id, assessment_id, version, *, allowed_risks, qualifications=(), restricted_markets=()):
        """Attaches synthetic authorized Profile attributes to an exact M03 assessment revision."""
        with self._lock:
            self._profiles[customer_id] = (
                assessment_id, version, frozenset(allowed_risks), frozenset(qualifications), frozenset(restricted_markets),
            )

    def set_catalog(self, listings, offers):
        with self._lock:
            self._listings = None if listings is None else tuple(listings)
            self._offers = None if offers is None else tuple(offers)

    def set_confirmed_subscription(self, handoff_id, portfolio_refs):
        """Synthetic UC04 receipt. Selection or application creation never calls this."""
        with self._lock:
            self._subscriptions[handoff_id] = frozenset(portfolio_refs)

    def subscribed_portfolios(self, tenant_id, handoff_id):
        with self._lock:
            return self._subscriptions.get(handoff_id, frozenset()) if tenant_id == self.world.tenant_id else frozenset()

    def continuing_services(self, tenant_id, customer_id):
        """Active M02 entitlements still in force for this customer. Uses ``Entitlement.feature_code``."""
        m02 = self.world.modules.get("M02")
        if tenant_id != self.world.tenant_id or m02 is None:
            return None

        def query(state):
            active = [
                row for (owner, _), row in state.entitlements.items()
                if owner == tenant_id and row.customer_id == customer_id and row.status == "active"
            ]
            return (
                tuple(sorted({row.feature_code for row in active})),
                tuple(sorted({row.contract_id for row in active})),
            )

        return m02.repository.read(query)

    def read(self, tenant_id, customer_id):
        m01 = self.world.modules.get("M01")
        if tenant_id != self.world.tenant_id or m01 is None:
            return Inputs(False, None, None, None)
        with self._lock:
            facts = self._profiles.get(customer_id)
            listings, offers = self._listings, self._offers
        customer = m01.repository.read(lambda state: state.customers.get((tenant_id, customer_id)))
        if customer is None or customer.status == "merged":
            return Inputs(False, None, None, None)
        profile = self.kyc_repository.read(lambda state: self._read_profile(state, tenant_id, customer_id, facts))
        return Inputs(True, profile, listings, offers)

    def website_corrections(self, tenant_id, customer_id):
        """Read M01's correction requests. A later version of the same registration is the customer's reply."""
        m01 = self.world.modules.get("M01")
        if tenant_id != self.world.tenant_id or m01 is None:
            return None

        def query(state):
            rows = []
            for (tenant, _), row in state.correction_requests.items():
                if tenant != tenant_id or row.customer_id != customer_id:
                    continue
                version = state.registration_latest_versions.get((tenant, row.registration_id), 0)
                replied = row.original_registration_version is not None and version > row.original_registration_version
                reply = state.registrations[tenant, row.registration_id, version].created_at if replied else None
                rows.append(WebsiteCorrection(row.id, row.status, tuple(row.requested_fields), row.created_at, reply))
            return tuple(sorted(rows, key=lambda row: (row.requested_at, row.reference), reverse=True))

        return m01.repository.read(query)

    @staticmethod
    def _read_profile(state, tenant_id, customer_id, facts):
        candidates = [
            row for (tenant, _), row in state.assessments.items()
            if tenant == tenant_id and row.customer_id == customer_id
        ]
        row = max(candidates, key=lambda item: (item.created_at, item.id), default=None)
        if row is None:
            return None
        kyc = state.submissions.get((tenant_id, row.kyc_submission_id))
        kyc_state = kyc.status if kyc and kyc.customer_id == customer_id and kyc.application_id == row.application_id else "missing"
        due = [value for value in (getattr(kyc, "next_review_due_at", None), row.next_review_due_at) if value is not None]
        expires = min(due) if len(due) == 2 else None
        restrictions_available = facts is not None and facts[:2] == (row.id, row.version)
        risks, qualifications, restricted_markets = facts[2:] if restrictions_available else (frozenset(),) * 3
        if kyc_state == "rejected":
            status = "kyc_denied"
        elif row.status == "not_suitable" and kyc_state == "approved":
            status = "not_suitable"
        elif kyc_state != "approved" or row.status != "suitable" or row.conditions or not restrictions_available:
            status = "needs_review"
        else:
            status = "suitable"
        return Profile(
            reference=row.id,
            version=f"{row.version}:{getattr(kyc, 'version', 0)}:{row.rule_version}",
            state=status, valid_until=expires, allowed_risks=risks,
            qualifications=qualifications, restricted_markets=restricted_markets,
            assessed_services=frozenset(row.service_codes),
            horizon_months=row.investment_horizon_months, liquidity_need=row.liquidity_need,
            preferred_risk=row.preferred_risk, risk_tolerance=row.risk_tolerance, assessed_at=row.assessed_at,
            denied_services=row.denied_services if status == "not_suitable" else None,
            updated_at=max((at for at in (row.assessed_at, getattr(kyc, "reviewed_at", None)) if at), default=None),
        )


class SyntheticContractLinks:
    """Read M02 contracts and open upgrades from the synthetic world. Never changes either."""

    is_fake = True

    def __init__(self, world):
        self.world = world

    def read(self, request):
        context = request.context
        if (context.tenant_id != self.world.tenant_id or context.principal_type != "staff"
                or "suitability_reviewer" not in context.roles or context.purpose != "suitability_review"):
            raise ForbiddenError("contract links need the suitability review purpose")
        m01, m02 = self.world.modules.get("M01"), self.world.modules.get("M02")
        subscriptions = self.world.service("M02", "subscriptions")
        if m01 is None or m02 is None or subscriptions is None:
            return None
        tenant, customer = context.tenant_id, request.customer_id
        observed = utc_now()
        contracts = m02.repository.read(lambda state: [
            row for (owner, _), row in state.contracts.items() if owner == tenant and row.customer_id == customer])
        applications = m01.repository.read(lambda state: {
            key: (row.state, row.version) for (owner, key), row in state.applications.items()
            if owner == tenant and row.customer_id == customer})
        records = {key: row for (owner, key), row in tuple(subscriptions.records.items())
                   if owner == tenant and row.customer_id == customer}

        complete, links = True, []
        for row in contracts:
            services = tuple(sorted({item["service_code"] for item in row.service_selections}))
            refs = self._models(records.get(row.application_id))
            # A model service without its selection record cannot be told apart from an unaffected contract.
            if not services or (not refs and any(
                    capability_for_service_code(code) == MODEL_SIGNAL_SUBSCRIPTION for code in services)):
                complete = False
            links.append(ContractLink(tenant, customer, UUID(row.id), row.version, row.status, refs, services))
        signed = {row.application_id for row in contracts}
        upgrades = tuple(
            UpgradeLink(tenant, customer, UUID(key), applications[key][1], UUID(row.preceding_contract_id), self._models(row))
            for key, row in records.items()
            if key not in signed and row.preceding_contract_id and self._models(row)
            and key in applications and applications[key][0] not in {"accepted", "rejected", "withdrawn"}
        )
        return ContractLinkSnapshot(
            request=request, source_version=1 + sum(row.version for row in contracts) + sum(row.version for row in upgrades),
            observed_at=observed, valid_until=observed + timedelta(minutes=1), complete=complete,
            contracts=tuple(links), upgrades=upgrades,
        )

    @staticmethod
    def _models(record):
        from modules.subscriptions.service import PLANS

        if record is None:
            return ()
        shared = PLANS[record.plan_id].shared_model_ref
        return tuple(sorted(row["portfolio_ref"] for row in record.portfolios)) or ((shared,) if shared else ())
