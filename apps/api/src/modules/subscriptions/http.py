"""Member checkout and staff/member UC04 progress through the composed API."""
from __future__ import annotations

import re
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from longhao_platform.types import PlatformError, Request as PrincipalRequest
from modules.contracts_entitlements.domain import DomainError as M02Error
from modules.customer_identity_application.domain import DomainError as M01Error

from .service import Subscriptions, SyntheticLegendFlow


class SubscriptionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: Literal["model_signal", "standard_member", "dedicated_member"]
    handoff_id: UUID | None = None
    preceding_contract_id: UUID | None = None


def install(runtime, world) -> APIRouter:
    m02 = world.modules["M02"]
    service = m02.services.get("subscriptions")
    if service is None:
        provider = SyntheticLegendFlow()
        service = Subscriptions(world, runtime, provider)
        m02.services.update(subscriptions=service, legendflow_subscriptions=provider)
        m02.services["service"].subscription_terms_guard = service.guard_terms
        world.add_worker("M02.legendflow_subscription", service.sync_active)

    router = APIRouter(tags=["M02"])

    def authorize(request: Request, *, member_only: bool = False):
        actor = runtime.authenticator.authenticate(PrincipalRequest(request.method, request.url.path, dict(request.headers)))
        runtime.require_roles(actor, frozenset({"member", "contract_operator", "company_acceptor", "cms_operator", "sales"}))
        tenant = str(actor.tenant_id)
        if tenant != world.tenant_id:
            raise PlatformError(404, "subscription_not_found", "找不到訂閱申辦。")
        if actor.actor_type == "customer":
            customer = world.customer_for(str(actor.actor_id))
            if not customer or "member" not in actor.roles:
                raise PlatformError(403, "member_identity_unlinked", "請先完成會員身分連結。")
            return actor, tenant, customer
        if member_only or actor.actor_type != "human" or not actor.roles & {"contract_operator", "company_acceptor", "cms_operator", "sales"}:
            raise PlatformError(403, "subscription_access_denied", "此身分無權操作訂閱。")
        return actor, tenant, None

    @router.get("/subscriptions/plans", operation_id="list_subscription_plans")
    def list_plans(request: Request):
        _, tenant, customer = authorize(request)
        return service.catalog(tenant, staff=customer is None)

    @router.post("/subscriptions/applications", operation_id="create_subscription_application", status_code=201)
    def create_application(request: Request, body: SubscriptionCreate):
        actor, tenant, customer = authorize(request, member_only=True)
        key = request.headers.get("Idempotency-Key")
        if not key:
            raise PlatformError(428, "idempotency_key_required", "申辦需要重送識別碼。")
        if not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
            raise PlatformError(422, "invalid_idempotency_key", "重送識別碼格式不正確。")
        try:
            application_id, replayed = service.create(
                tenant, customer, str(actor.actor_id), plan_id=body.plan_id,
                handoff=str(body.handoff_id) if body.handoff_id else None,
                preceding=str(body.preceding_contract_id) if body.preceding_contract_id else None,
                key=key, correlation=request.state.correlation_id,
            )
        except (M01Error, M02Error) as error:
            raise PlatformError(error.status, error.code, error.detail, retryable=error.retryable) from error
        result = service.progress(tenant, application_id, customer=customer)
        return JSONResponse(result, status_code=201, headers={"Idempotency-Replayed": str(replayed).lower()})

    @router.get("/subscriptions/applications/{application_id}", operation_id="get_subscription_progress")
    def get_progress(request: Request, application_id: UUID):
        actor, tenant, customer = authorize(request)
        if customer is None and not actor.roles & {"contract_operator", "company_acceptor", "cms_operator"}:
            raise PlatformError(403, "subscription_access_denied", "此身分無權查看申辦進度。")
        return service.progress(tenant, str(application_id), customer=customer)

    return router
