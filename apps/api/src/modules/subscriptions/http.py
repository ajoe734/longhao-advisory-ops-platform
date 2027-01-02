"""Member checkout and staff/member UC04 progress through the composed API."""
from __future__ import annotations

import os
import re
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from longhao_platform.types import PlatformError, Request as PrincipalRequest, utc_now
from modules.contracts_entitlements.domain import ActorContext, DomainError as M02Error, wire_time
from modules.customer_identity_application.domain import DomainError as M01Error

from .service import Subscriptions, SyntheticLegendFlow


class AcceptedQuoteRef(BaseModel):
    """The document the customer accepted. No price or period is taken from the request."""
    model_config = ConfigDict(extra="forbid")
    id: UUID
    version: int = Field(strict=True, ge=1, lt=2**31)


class SubscriptionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: Literal["model_signal", "standard_member", "dedicated_member"]
    handoff_id: UUID | None = None
    preceding_contract_id: UUID | None = None
    accepted_quote: AcceptedQuoteRef | None = None


class SubscriptionRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: Literal["model_signal", "standard_member", "dedicated_member"]
    handoff_id: UUID | None = None


class ActivationRetry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason_code: str = Field(min_length=1, max_length=80)
    event_ref: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("event_ref")
    @classmethod
    def supplied_event(cls, value: str | None) -> str:
        # Older callers omit the field. Never treat an explicit null as an unbound retry.
        if value is None:
            raise ValueError("event_ref must identify the original activation")
        return value


def idempotency_key(request: Request) -> str:
    key = request.headers.get("Idempotency-Key")
    if not key:
        raise PlatformError(428, "idempotency_key_required", "此操作需要重送識別碼。")
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
        raise PlatformError(422, "invalid_idempotency_key", "重送識別碼格式不正確。")
    return key


def expected_version(request: Request) -> int:
    value = request.headers.get("If-Match")
    if not value:
        raise PlatformError(428, "precondition_required", "此操作需要目前的申辦版本。")
    if not re.fullmatch(r'"[1-9][0-9]*"', value):
        raise PlatformError(422, "validation_failed", "申辦版本格式不正確。")
    return int(value[1:-1])


def install(runtime, world) -> APIRouter:
    m02 = world.modules["M02"]
    service = m02.services.get("subscriptions")
    if service is None:
        provider = SyntheticLegendFlow()
        service = Subscriptions(world, runtime, provider, checkpoint_path=os.environ.get("LONGHAO_SYNTHETIC_SUBSCRIPTIONS_PATH"))
        m02.services.update(subscriptions=service, legendflow_subscriptions=provider)
        m02.services["service"].subscription_terms_guard = service.guard_terms
        m02.services["service"].subscription_renewal_guard = service.guard_renewal
        m02.services["service"].renewal_review_clear = service.renewal_review_clear
        m02.services["service"].subscription_agreed_period = service.agreed_period
        world.add_worker("M02.legendflow_subscription", service.sync_active)

    pricing = getattr(runtime, "_pricing_host", None)
    service.quotes = pricing.services.quotes if pricing else None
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

    def described(tenant: str, application_id: str, customer: str) -> dict:
        world.relay()  # M02 can only describe terms it has already received from M01.
        return service.progress(tenant, application_id, customer=customer)

    @router.get("/subscriptions/plans", operation_id="list_subscription_plans")
    def list_plans(request: Request):
        _, tenant, customer = authorize(request)
        return service.catalog(tenant, staff=customer is None)

    @router.post("/subscriptions/applications", operation_id="create_subscription_application", status_code=201)
    def create_application(request: Request, body: SubscriptionCreate):
        actor, tenant, customer = authorize(request, member_only=True)
        key = idempotency_key(request)
        try:
            application_id, replayed = service.create(
                tenant, customer, str(actor.actor_id), plan_id=body.plan_id,
                handoff=str(body.handoff_id) if body.handoff_id else None,
                preceding=str(body.preceding_contract_id) if body.preceding_contract_id else None,
                key=key, correlation=request.state.correlation_id,
                accepted_quote=(str(body.accepted_quote.id), body.accepted_quote.version) if body.accepted_quote else None,
            )
        except (M01Error, M02Error) as error:
            raise PlatformError(error.status, error.code, error.detail, retryable=error.retryable) from error
        return JSONResponse(described(tenant, application_id, customer), status_code=201, headers={"Idempotency-Replayed": str(replayed).lower()})

    @router.post("/subscriptions/applications/{application_id}/revision", operation_id="revise_subscription_application")
    def revise_application(request: Request, application_id: UUID, body: SubscriptionRevision):
        actor, tenant, customer = authorize(request, member_only=True)
        key, version = idempotency_key(request), expected_version(request)
        try:
            replayed = service.revise(
                tenant, customer, str(actor.actor_id), str(application_id), plan_id=body.plan_id,
                handoff=str(body.handoff_id) if body.handoff_id else None, expected_version=version,
                key=key, correlation=request.state.correlation_id,
            )
        except (M01Error, M02Error) as error:
            raise PlatformError(error.status, error.code, error.detail, retryable=error.retryable) from error
        return JSONResponse(described(tenant, str(application_id), customer), headers={"Idempotency-Replayed": str(replayed).lower()})

    @router.get("/subscriptions/applications", operation_id="list_subscription_applications")
    def list_applications(
        request: Request,
        view: Literal["company", "external", "customer", "review", "technical", "upcoming", "settled"] | None = None,
        limit: int = Query(default=50, ge=1, le=200), cursor: UUID | None = None,
    ):
        actor, tenant, customer = authorize(request)
        if customer is not None or not actor.roles & {"contract_operator", "company_acceptor", "cms_operator"}:
            raise PlatformError(403, "subscription_access_denied", "此身分無權查看申辦清單。")
        return service.applications(tenant, view=view, limit=limit, cursor=str(cursor) if cursor else None)

    @router.get("/subscriptions/applications/{application_id}", operation_id="get_subscription_progress")
    def get_progress(request: Request, application_id: UUID):
        actor, tenant, customer = authorize(request)
        if customer is None and not actor.roles & {"contract_operator", "company_acceptor", "cms_operator"}:
            raise PlatformError(403, "subscription_access_denied", "此身分無權查看申辦進度。")
        # Only a read is dated: a replayed command has to return the same body.
        return {**service.progress(tenant, str(application_id), customer=customer), "as_of": wire_time(utc_now())}

    @router.post("/subscriptions/applications/{application_id}/activation-sync/retry",
                 operation_id="retry_subscription_activation", status_code=202)
    def retry_activation(request: Request, application_id: UUID, body: ActivationRetry):
        actor, tenant, customer = authorize(request)
        if customer is not None or "contract_operator" not in actor.roles:
            raise PlatformError(403, "subscription_access_denied", "此身分無權恢復網站開通。")
        context = ActorContext(tenant, str(actor.actor_id), frozenset(actor.roles))
        replayed = service.retry_activation(
            context, str(application_id), reason=body.reason_code, event_ref=body.event_ref,
            key=idempotency_key(request), correlation=request.state.correlation_id)
        return JSONResponse(service.progress(tenant, str(application_id)), status_code=202,
                            headers={"Idempotency-Replayed": str(replayed).lower()})

    return router
