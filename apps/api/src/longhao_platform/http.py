"""FastAPI HTTP boundary for health, shared operations and module routers."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, Request as FastAPIRequest
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal, Request
from modules.analytics.http import analytics_router
from modules.analytics.mock_facts import MockFacts
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.service import AnalyticsService
from longhao_platform.work_items import list_work_items
from modules.compliance.channel import SyntheticChannel
from modules.compliance.entrypoints import dependency as service_capability_dependency
from modules.people.http import people_router


def create_app(runtime: PlatformRuntime | None = None) -> FastAPI:
    # The recovery sources import the normal domain modules; defer this route
    # wiring until the application boundary is being built to avoid a module
    # initialization cycle with the shared work-item projection.
    from modules.recovery.http import RECOVERY_PATH, create_router as create_recovery_router

    runtime = runtime or PlatformRuntime.bootstrap()
    app = FastAPI(
        title="Longhao Advisory Operations Platform",
        version="0.1.0",
        docs_url=None if runtime.config.environment == "production" else "/docs",
        redoc_url=None,
    )
    app.state.runtime = runtime

    @app.middleware("http")
    async def correlation_middleware(request: FastAPIRequest, call_next):
        correlation_id = str(uuid4())
        request.state.correlation_id = correlation_id
        response = await call_next(request)
        world = existing_world(runtime)
        # Provider investigations must not advance any unrelated send/expiry worker.
        recovery_path = f"/api/v1{RECOVERY_PATH}"
        recovery_request = request.url.path == recovery_path or request.url.path.startswith(f"{recovery_path}/")
        if world is not None and request.method not in {"GET", "HEAD", "OPTIONS"} and not recovery_request:
            # Development only: deliver the events this request produced to subscribed modules.
            world.tick()
        response.headers["X-Correlation-Id"] = correlation_id
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(PlatformError)
    async def platform_error(request: FastAPIRequest, exc: PlatformError):
        correlation_id = getattr(request.state, "correlation_id", str(uuid4()))
        return JSONResponse(
            status_code=exc.status,
            content={
                "type": f"https://example.invalid/problems/{exc.code.lower()}",
                "title": exc.code,
                "status": exc.status,
                "code": exc.code,
                "detail": exc.detail,
                "correlation_id": correlation_id,
                "retryable": exc.retryable,
            },
            media_type="application/problem+json",
        )

    def current_principal(request: FastAPIRequest) -> Principal:
        headers = {key.lower(): value for key, value in request.headers.items()}
        return runtime.authenticator.authenticate(Request(request.method, request.url.path, headers))

    def operations_reader(principal: Principal = Depends(current_principal)) -> Principal:
        runtime.require_roles(principal, frozenset({"platform_admin", "internal_auditor", "platform_worker"}))
        return principal

    @app.get("/health/live", include_in_schema=False)
    async def live():
        return {"status": "alive"}

    @app.get("/health/ready", include_in_schema=False)
    async def ready():
        status, body = runtime.readiness(disclose_modules=runtime.config.environment != "production")
        return JSONResponse(status_code=status, content=body)

    if runtime.config.environment != "production" and isinstance(runtime.base_authenticator, SyntheticAuthenticator):
        # Local/development only: the fixed synthetic markers the admin shell can act as.
        @app.get("/internal/platform/dev-identities", include_in_schema=False)
        async def dev_identities():
            authenticator = runtime.base_authenticator
            identities = authenticator.personas()
            if runtime.people is not None:
                for identity in identities:
                    principal = authenticator.authenticate(Request("GET", "/internal/platform/dev-identities", {
                        "authorization": identity["authorization"],
                    }))
                    current = runtime.people.access_principal(principal)
                    identity["roles"] = sorted(current.roles)
            return {"tenant_id": str(authenticator.tenant_id()), "items": identities}

    if existing_world(runtime) is not None:
        @app.get("/internal/platform/world", include_in_schema=False)
        async def world_status(_principal: Principal = Depends(operations_reader)):
            status = existing_world(runtime).status()
            # Operations diagnostics do not convey AML case or attachment metadata.
            status["assets"] = [asset for asset in status["assets"] if asset["classification"] != "aml_restricted"]
            for field in ("recent_deliveries", "failures"):
                status[field] = [
                    row for row in status[field]
                    if not str(row.get("event_type") or "").startswith("aml.")
                    and not str(row.get("target") or "").startswith("worker:M04.")
                ]
            status["pending_retries"] = [row for row in status["pending_retries"] if row["target"] != "M04"]
            return status

        @app.post("/internal/platform/world/assets", include_in_schema=False)
        async def register_synthetic_asset(request: FastAPIRequest, principal: Principal = Depends(current_principal)):
            """Development only: stand-in for an upload to the object store, so a signed-in
            operator can attach synthetic evidence to an action from the admin shell."""
            body = await request.json()
            label = str(body.get("label") or "admin shell evidence")[:160]
            classification = str(body.get("classification") or "internal")
            if classification not in {"internal", "customer_confidential", "aml_restricted", "research_confidential"}:
                raise PlatformError(422, "ASSET_CLASSIFICATION_INVALID")
            world = existing_world(runtime)
            if classification == "aml_restricted":
                allowed = (
                    principal.actor_type == "human" and bool(principal.roles & {"aml_officer", "aml_supervisor"})
                ) or (principal.actor_type == "service" and "aml_adapter" in principal.roles)
                if not allowed or str(principal.tenant_id) != world.tenant_id:
                    raise PlatformError(403, "FORBIDDEN", "Restricted evidence access is denied.")
            record = world.register_asset(
                f"{label} by {principal.subject} {uuid4()}", classification=classification,
                customer_id=body.get("customer_id"), content=body.get("content"),
            )
            return JSONResponse(status_code=201, content=record.public_view())

        @app.post("/internal/platform/world/compliance-channel", include_in_schema=False)
        async def declare_synthetic_channel(request: FastAPIRequest, principal: Principal = Depends(current_principal)):
            """Development only: stand-in for what a publishing channel shows or reports as stopped."""
            runtime.require_roles(principal, frozenset({"platform_admin"}))
            channel = runtime.compliance_usage_source
            if not isinstance(channel, SyntheticChannel):
                raise PlatformError(503, "SYNTHETIC_CHANNEL_UNAVAILABLE")
            return JSONResponse(status_code=201, content=channel.declare(principal.tenant_id, await request.json()))

    @app.get("/internal/platform/modules", include_in_schema=False)
    async def modules(_principal: Principal = Depends(operations_reader)):
        status, body = runtime.readiness(disclose_modules=True)
        return JSONResponse(status_code=status, content=body)

    @app.get("/internal/platform/outbox", include_in_schema=False)
    async def outbox(principal: Principal = Depends(operations_reader)):
        return {
            "items": [
                {
                    "event_id": str(row.event_id),
                    "event_type": row.event_type,
                    "producer": row.producer,
                    "status": row.status,
                    "attempt_count": row.attempt_count,
                    "last_error_code": row.last_error_code,
                }
                for row in runtime.store.outbox(principal.tenant_id)
                if row.classification != "aml_restricted"
            ]
        }

    world = existing_world(runtime)
    analytics = AnalyticsService(ModuleFacts(lambda: existing_world(runtime), runtime.store), MockFacts(world.tenant_id if world else None))
    app.include_router(analytics_router(analytics, current_principal), prefix="/api/v1")

    @app.get("/api/v1/work-items", tags=["shared-workspace"])
    async def work_items(request: FastAPIRequest, principal: Principal = Depends(current_principal)):
        """Role-filtered shell read model; module commands remain module-owned."""
        return await list_work_items(runtime, request.app, principal, request.headers.get("authorization"))

    app.include_router(people_router(runtime.people, current_principal), prefix="/api/v1")

    capability_gate = Depends(service_capability_dependency(runtime))
    for router in runtime.routers:
        app.include_router(router, prefix="/api/v1", dependencies=[capability_gate])

    world = existing_world(runtime)
    if world is not None:
        app.include_router(create_recovery_router(runtime, world), prefix="/api/v1")
        from modules.research.http import create_router as create_research_router

        if getattr(runtime, "decision_inbox", None) is not None:
            world.modules["M05"].services["delivery_decisions"] = runtime.decision_inbox
            m06 = world.modules.get("M06")
            if m06 is not None:
                def _current_review_assignee(case, *, _m06=m06):
                    if not case.review_case_id:
                        return case.assigned_analyst_id
                    return _m06.repository.read(lambda state: (
                        row.assignee_id
                        if (row := state.cases.get((case.source.tenant_id, case.review_case_id))) is not None
                        else case.assigned_analyst_id
                    ))

                runtime.decision_inbox.bind_current_assignee(_current_review_assignee)
            m07 = world.modules.get("M07")
            if m07 is not None:
                def _research_decline_block(case, *, _m07=m07):
                    if case.state != "handed_off" or not case.review_case_id:
                        return None
                    tenant = case.source.tenant_id

                    def read(state):
                        report_ids = {
                            row.id for row in state.reports.values()
                            if row.tenant_id == tenant and row.review_case_id == case.review_case_id
                        }
                        versions = [
                            row for row in state.versions.values()
                            if row.tenant_id == tenant and (
                                (case.candidate_id is not None and row.source_candidate_id == case.candidate_id)
                                or row.report_id in report_ids
                            )
                        ]
                        if any(row.status == "signature_pending" for row in versions):
                            return "signature_pending"
                        if any(row.status == "signed" or row.signature_id is not None for row in versions):
                            return "signed"
                        return None

                    return _m07.repository.read(read)

                runtime.decision_inbox.bind_decline_blocker(_research_decline_block)
            signing = world.service("M07", "service")
            if signing is not None:
                from modules.decision.research_port import DecisionResearchPort

                signing.report_access = DecisionResearchPort(runtime.decision_inbox).guard(signing.report_access)
        app.include_router(create_research_router(runtime, world), prefix="/api/v1")

    world = existing_world(runtime)
    if world is not None and {"M01", "M02"} <= world.modules.keys():
        from longhao_platform.synthetic_projections import bind_catalog_subscriptions
        from modules.subscriptions.http import install as install_subscriptions

        app.include_router(install_subscriptions(runtime, world), prefix="/api/v1")
        bind_catalog_subscriptions(world)

    admin_dist = runtime.config.admin_root
    if admin_dist.is_dir() and (admin_dist / "index.html").is_file():
        assets = admin_dist / "assets"
        if assets.is_dir():
            app.mount("/admin/assets", StaticFiles(directory=assets), name="admin-assets")

        @app.get("/admin/{path:path}", include_in_schema=False)
        async def admin_shell(path: str):
            candidate = admin_dist / path
            if path and candidate.is_file() and candidate.resolve().is_relative_to(admin_dist.resolve()):
                return FileResponse(candidate)
            return FileResponse(admin_dist / "index.html")

    return app
