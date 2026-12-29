"""Who may work on a research case now, read from the current People records.

Signing has its own live check in People. Writing and reviewing need no credential, so this only
asks for current employment, the analyst duty and an uncleared declared interest in the instrument.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

CONFLICT = "RESEARCH_INSTRUMENT_CONFLICT"
NOT_ACTIVE = "RESEARCH_DUTY_INACTIVE"
_DISCLOSURES = frozenset({"conflict_disclosure", "trade_declaration"})


def instrument_keys(refs: list[dict[str, Any]]) -> frozenset[str]:
    return frozenset(f"{row['market'].upper()}:{row['instrument_code'].upper()}" for row in refs)


class ResearchEligibility:
    def __init__(self, people: Any) -> None:
        self._people = people

    def denial(self, tenant: str, actor: str, instruments: frozenset[str], now: datetime, *, writer: bool = True,
               required_role: str | None = None) -> str | None:
        if self._people is None:
            return None
        identity = self._people.identities.get((tenant, actor))
        if identity is None:
            return NOT_ACTIVE
        principal = self._people.access_principal(identity.principal)
        role = "analyst" if writer else required_role
        if not principal.enabled or (role and role not in principal.roles):
            return NOT_ACTIVE
        changes = [row for row in self._people.repository.read(tenant).changes.values()
                   if row.tenant == tenant and row.staff_id == actor]
        # A clearance must be approved and in force. Anything less leaves the interest standing.
        cleared = {
            row.details["disclosure_id"] for row in changes
            if row.kind == "clear_conflict" and row.state == "approved"
            and max(row.effective_at, row.decided_at or row.proposed_at) <= now
        }
        return CONFLICT if any(
            row.kind in _DISCLOSURES and row.id not in cleared and row.effective_at <= now
            and instruments & set(row.details["instruments"]) for row in changes
        ) else None

    def analysts(self, tenant: str, instruments: frozenset[str], now: datetime) -> list[dict[str, str]]:
        if self._people is None:
            return []
        return [
            {"actor_id": actor, "label": identity.name}
            for (owner, actor), identity in sorted(self._people.identities.items())
            if owner == tenant and "analyst" in identity.principal.roles
            and self.denial(tenant, actor, instruments, now) is None
        ]
