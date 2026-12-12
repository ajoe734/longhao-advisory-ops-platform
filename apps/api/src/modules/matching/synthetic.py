"""Fake owner projections wired only into the platform's synthetic world."""
from threading import RLock

from .domain import Inputs, Listing, Offer, Profile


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
        )
