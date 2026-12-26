"""Read-only ports into dependencies M11 does not own.

Per docs/modules/M11-ownership_pool.md §13 these are integration dependencies, not
開工前置: M11 develops against fakes now and only swaps the adapter when the real
provider merges. Paid-service windows ("M02 all contract_service states") are not a
port here — M11 is a registered consumer of ``contract.effective`` /
``contract.terminated`` / ``contract.service_ended`` (events/registry.json) and
keeps its own local projection fed by those events; see repository.py.
"""
from __future__ import annotations

from typing import Any, Literal, Protocol


RestrictionStatus = Literal["clear", "restricted", "unknown"]


class EvidencePort(Protocol):
    """Read-only check against ``core.object_asset`` (owned outside M11).

    M11 never stores raw HR correspondence or handoff recordings; it only ever
    stores the asset id, and always verifies the asset exists before citing it as
    evidence for a departure or release.
    """

    is_fake: bool

    def exists(self, tenant_id: str, asset_id: str) -> bool: ...


class FakeEvidencePort:
    is_fake = True

    def __init__(self) -> None:
        self._known: set[tuple[str, str]] = set()

    def register(self, tenant_id: str, asset_id: str) -> None:
        self._known.add((tenant_id, asset_id))

    def exists(self, tenant_id: str, asset_id: str) -> bool:
        return (tenant_id, asset_id) in self._known


class RestrictionPort(Protocol):
    """Neutral safe restriction summary covering compliance/AML, unresolved
    complaint, and unresolved refund holds ("M13/04 safe restriction flags").

    Returns only a boolean hold flag — never a case id, hit detail, complaint
    text, refund detail, or AML reason — so a sales-facing pool worklist can
    never leak why a customer is restricted
    (docs/modules/M11-ownership_pool.md REQ-M11-009, UC-12-F-E03).
    """

    is_fake: bool

    def is_restricted(self, tenant_id: str, customer_id: str) -> bool: ...


def evaluate_restriction(port: RestrictionPort, tenant_id: str, customer_id: str) -> RestrictionStatus:
    """Fail-closed wrapper around ``RestrictionPort.is_restricted``.

    Returns ``"restricted"`` only for literal ``True``, ``"clear"`` only for
    literal ``False``, and ``"unknown"`` when the provider raises or returns any
    non-boolean value. Never leaks exception messages or case details.
    """
    try:
        result = port.is_restricted(tenant_id, customer_id)
    except AssertionError:
        raise
    except Exception:
        return "unknown"
    if result is True:
        return "restricted"
    if result is False:
        return "clear"
    return "unknown"


class FakeRestrictionPort:
    is_fake = True

    def __init__(self) -> None:
        self._holds: dict[tuple[str, str], set[str]] = {}
        self._failed: dict[tuple[str, str], Exception] = {}
        self._unavailable_error: Exception | None = None
        self._invalid_returns: dict[tuple[str, str], Any] = {}

    def restrict(self, tenant_id: str, customer_id: str, *, source: str = "default") -> None:
        self._holds.setdefault((tenant_id, customer_id), set()).add(source)

    def clear(self, tenant_id: str, customer_id: str, *, source: str | None = None) -> None:
        key = (tenant_id, customer_id)
        if source is None:
            self._holds.pop(key, None)
            return
        holds = self._holds.get(key)
        if not holds:
            return
        holds.discard(source)
        if not holds:
            self._holds.pop(key, None)

    def fail_for(self, tenant_id: str, customer_id: str, error: Exception | None = None) -> None:
        self._failed[(tenant_id, customer_id)] = error or RuntimeError("restriction provider unavailable")

    def set_unavailable(self, unavailable: bool, error: Exception | None = None) -> None:
        self._unavailable_error = (error or RuntimeError("restriction provider unavailable")) if unavailable else None

    def return_invalid(self, tenant_id: str, customer_id: str, value: Any) -> None:
        self._invalid_returns[(tenant_id, customer_id)] = value

    def clear_failure(self, tenant_id: str | None = None, customer_id: str | None = None) -> None:
        if tenant_id is None and customer_id is None:
            self._unavailable_error = None
            self._failed.clear()
            self._invalid_returns.clear()
            return
        key = (tenant_id, customer_id)
        self._failed.pop(key, None)
        self._invalid_returns.pop(key, None)

    def is_restricted(self, tenant_id: str, customer_id: str) -> bool:
        if self._unavailable_error is not None:
            raise self._unavailable_error
        key = (tenant_id, customer_id)
        if key in self._failed:
            raise self._failed[key]
        if key in self._invalid_returns:
            return self._invalid_returns[key]
        return bool(self._holds.get(key))
