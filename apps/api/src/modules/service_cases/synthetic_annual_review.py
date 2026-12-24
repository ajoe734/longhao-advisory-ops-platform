"""Delegate synthetic annual checks to the same M10 port used for S06."""
from longhao_platform.synthetic_world import SyntheticWorld

from .annual_review import AnnualReviewObligation


class SyntheticAnnualReviewSource:
    is_fake = True

    def __init__(self, world: SyntheticWorld):
        self._world = world

    def lookup(
        self, tenant_id: str, contract_id: str, obligation_id: str, cycle_id: str,
    ) -> AnnualReviewObligation | None:
        if tenant_id != self._world.tenant_id:
            return None
        # Discovery order is independent. Never cache a binding or an earlier fact.
        crm = self._world.service("M10", "service")
        lookup = getattr(getattr(crm, "source_inputs", None), "lookup", None)
        if not callable(lookup):
            raise OSError("M10 annual source unavailable")
        try:
            return lookup(tenant_id, contract_id, obligation_id, cycle_id)
        except Exception as exc:
            # Translate provider failures to verified_obligation's transport error.
            raise OSError("M10 annual lookup failed") from exc
