"""M02's only way to M01 about the customer's own data: what a return can name, and the return itself."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from modules.customer_identity_application.domain import (
    ActorContext as M01Context,
    DomainError as M01Error,
    NotFoundError as M01NotFound,
)
from modules.customer_identity_application.service import CustomerIdentityApplicationService

from .domain import ConflictError, DependencyUnavailableError
from .ports import RegistrationItems


class M01CustomerData:
    """In-process adapter for ``RegistrationItemsPort`` and ``CompanyReturnPort``.

    It only holds the scope for company returns, so it can read item names but no answer.
    """

    def __init__(self, service: Callable[[], CustomerIdentityApplicationService | None], actor_id: str, *, is_fake: bool) -> None:
        self._service = service
        self._actor_id = actor_id
        self.is_fake = is_fake

    def _context(self, tenant_id: str) -> M01Context:
        return M01Context(tenant_id, self._actor_id, frozenset(), frozenset({"m01:company_return"}), principal_type="service")

    def _m01(self) -> CustomerIdentityApplicationService:
        service = self._service()
        if service is None:
            raise DependencyUnavailableError("M01 is not available")
        return service

    def at(self, tenant_id: str, application_id: str, as_of: datetime) -> RegistrationItems | None:
        try:
            data = self._m01().get_company_return_items(self._context(tenant_id), application_id, as_of=as_of).data
        except Exception:  # Whatever went wrong, the list is unknown. It must never look empty.
            return None
        return RegistrationItems({row["code"]: row["name"] for row in data["items"]}, frozenset(data["customer_ids"]))

    def find(self, tenant_id: str, decision_id: str) -> dict[str, Any] | None:
        try:
            return self._m01().get_company_return(self._context(tenant_id), decision_id).data
        except M01NotFound:
            return None
        except M01Error as exc:
            raise self._translated(exc) from exc

    def record(self, tenant_id: str, application_id: str, command: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._m01().request_correction_for_company_return(self._context(tenant_id), application_id, command).data
        except M01Error as exc:
            raise self._translated(exc) from exc

    @staticmethod
    def _translated(exc: M01Error) -> ConflictError | DependencyUnavailableError:
        return (DependencyUnavailableError if exc.retryable else ConflictError)(exc.detail, code=exc.code)
