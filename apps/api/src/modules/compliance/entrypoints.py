"""Shared composition boundary for independently registered UC-02 and UC-09 routers."""
from __future__ import annotations

from fastapi import Request

from longhao_platform.types import PlatformError, Request as PlatformRequest
from .gate import CUSTOMER_DISPLAY, DEDICATED_MEMBER_PORTFOLIO, MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION

_DISPLAY = {
    "list_member_portfolio_catalog": MODEL_SIGNAL_SUBSCRIPTION,
    "list_member_portfolio_workspaces": DEDICATED_MEMBER_PORTFOLIO,
    "get_member_portfolio_workspace": DEDICATED_MEMBER_PORTFOLIO,
    "report_member_portfolio_adoption": DEDICATED_MEMBER_PORTFOLIO,
    "get_member_portfolio_execution_outcome": DEDICATED_MEMBER_PORTFOLIO,
}
_MEMBER_AUTHORIZATION = "set_member_portfolio_authorization"
_MEMBER_BINDING = "bind_member_portfolio_source"


def dependency(runtime):
    async def enforce(request: Request) -> None:
        operation_id = getattr(request.scope.get("route"), "operation_id", None)
        if operation_id not in _DISPLAY and operation_id not in {_MEMBER_AUTHORIZATION, _MEMBER_BINDING}:
            return
        actor = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if operation_id in _DISPLAY and actor.actor_type == "customer" and "member" in actor.roles:
            capability, action = _DISPLAY[operation_id], CUSTOMER_DISPLAY
        elif operation_id == _MEMBER_BINDING and actor.actor_type == "human" and "member_portfolio_supervisor" in actor.roles:
            capability, action = DEDICATED_MEMBER_PORTFOLIO, SERVICE_ACTIVATION
        elif operation_id == _MEMBER_AUTHORIZATION and actor.actor_type == "customer" and "member" in actor.roles:
            try:
                data = await request.json()
            except ValueError:
                return  # The owning route supplies the validation response.
            if not isinstance(data, dict) or data.get("scopes") == []:
                return  # Keep the existing revocation entry available.
            capability, action = DEDICATED_MEMBER_PORTFOLIO, SERVICE_ACTIVATION
        else:
            return  # Owning route continues to enforce its resource and role rules.
        if not actor.enabled or not runtime.service_capabilities.permits(actor.tenant_id, capability, action):
            raise PlatformError(403, "COMPANY_CAPABILITY_NOT_APPROVED")

    return enforce
