"""Explicit catalogue grants on a verified platform identity."""
from dataclasses import dataclass

from longhao_platform.types import Principal

IMPACT_SCOPE = "catalog:service_impact:read"
STAFF_ROLES = frozenset({"product_operator", "research_supervisor", "compliance_reviewer", "compliance_supervisor"})


@dataclass(frozen=True, slots=True)
class CatalogPrincipal(Principal):
    """A verified issuer may supply these claims. Base Principal has no catalogue grant."""

    scopes: frozenset[str] = frozenset()

    def __post_init__(self):
        # PeopleService.access_principal uses dataclasses.replace on every request.
        # Removal of the appointment must also narrow the issuer's original claim.
        if (not self.enabled or self.actor_type != "human" or self.roles.isdisjoint(STAFF_ROLES)
                or not isinstance(self.scopes, frozenset)):
            object.__setattr__(self, "scopes", frozenset())
