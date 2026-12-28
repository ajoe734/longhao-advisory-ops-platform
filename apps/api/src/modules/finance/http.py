"""S15.3 lists and commands. Request parsing and identity checks are the payables ones."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from longhao_platform.app import Authenticator
from longhao_platform.types import PlatformError, Principal, utc_now
from modules.payables.http import authenticate, body, correlation, preconditions
from modules.payables.service import authorize, check_identity

from .domain import ALLOCATION, ASSET, BATCH, BUDGET, DEPOSIT
from .service import COMMANDS, READERS, Spending

PATHS = {BATCH: "payment-batches", ALLOCATION: "cost-allocations", BUDGET: "budgets", ASSET: "assets", DEPOSIT: "deposits"}
_STEPS = {"decide": "approval", "query": "inquiry", "resend": "resubmission", "revise": "revision", "change": "changes"}
LISTS = {BATCH: "list_payment_batches", ALLOCATION: "list_cost_allocations", BUDGET: "list_finance_budgets",
         ASSET: "list_finance_assets", DEPOSIT: "list_finance_deposits"}


def _page(request: Request, found: list[dict], key: str = "id") -> JSONResponse:
    query = request.query_params
    if len(query) != len(query.multi_items()) or set(query) - {"limit", "cursor", "state", "as_of"}:
        raise PlatformError(422, "SPENDING_INPUT_INVALID")
    limit = query.get("limit", "50")
    if not limit.isascii() or not limit.isdigit() or not 1 <= int(limit) <= 200:
        raise PlatformError(422, "SPENDING_INPUT_INVALID")
    if query.get("state"):
        found = [row for row in found if row["status"] == query["state"]]
    if query.get("cursor"):
        ids = [row[key] for row in found]
        if query["cursor"] not in ids:
            raise PlatformError(422, "SPENDING_CURSOR_INVALID")
        found = found[ids.index(query["cursor"]) + 1:]
    items = found[:int(limit)]
    return JSONResponse({"items": items, "next_cursor": items[-1][key] if len(found) > len(items) else None,
                         "as_of": utc_now().isoformat(timespec="seconds").replace("+00:00", "Z"),
                         "total_estimate": None}, headers={"Cache-Control": "no-store"})


def create_router(service: Spending, authenticator: Authenticator) -> APIRouter:
    router = APIRouter(prefix="/finance", tags=["M14"])

    def reader(request: Request) -> Principal:
        actor = authenticate(authenticator, request)
        check_identity(actor)
        authorize(actor, READERS)
        return actor

    @router.get("/payables", operation_id="list_payables")
    def payables(request: Request):
        return _page(request, service.payables.list(reader(request)), "payable_id")

    @router.get("/payable-vouchers", operation_id="list_payable_vouchers")
    def vouchers(request: Request):
        """Originals waiting for a claim, with the acceptance to cite and any payable that already uses them."""
        actor = reader(request)
        received = getattr(service.payables.source, "received", None)
        if received is None:
            raise PlatformError(503, "PAYABLE_SOURCE_UNAVAILABLE", retryable=True)
        return _page(request, [
            {"voucher_id": str(voucher.voucher_id), "status": "claimed" if claimed else "received",
             "payable_id": claimed, "voucher": voucher.model_dump(mode="json"),
             "acceptance": acceptance and acceptance.model_dump(mode="json")}
            for voucher, acceptance, claimed in service.vouchers(actor, received(actor.tenant_id))], "voucher_id")

    def add_list(kind: str) -> None:
        def listing(request: Request):
            return _page(request, service.list(reader(request), kind))

        router.add_api_route("/" + PATHS[kind], listing, methods=["GET"], operation_id=LISTS[kind])

    def add_command(name: str) -> None:
        kind, _, _, creates = COMMANDS[name]

        async def run(request: Request, uid: UUID | None = None) -> JSONResponse:
            actor = authenticate(authenticator, request)
            if request.query_params:
                raise PlatformError(422, "SPENDING_INPUT_INVALID")
            version, key = preconditions(request)
            result = service.execute(actor, name, await body(request, 16384), uid=uid, expected_version=version, key=key,
                                     correlation_id=correlation(request))
            return JSONResponse(result.response, status_code=201 if creates else 200, headers={
                "ETag": f'"{result.version}"', "Idempotency-Replayed": str(result.replayed).lower(),
                "Cache-Control": "no-store"})

        if creates:
            async def create(request: Request):
                return await run(request)

            router.add_api_route("/" + PATHS[kind], create, methods=["POST"], operation_id=name, status_code=201)
            return

        async def change(request: Request, record_id: UUID):
            return await run(request, record_id)

        router.add_api_route(f"/{PATHS[kind]}/{{record_id}}/{_STEPS[name.partition('_')[0]]}", change, methods=["POST"],
                             operation_id=name)

    for kind in PATHS:
        add_list(kind)

    @router.get("/payment-batches/{record_id}", operation_id="get_payment_batch")
    def batch(request: Request, record_id: UUID):
        data = service.read(reader(request), BATCH, record_id)
        return JSONResponse(data, headers={"ETag": f'"{data["version"]}"', "Cache-Control": "no-store"})

    for name in COMMANDS:
        add_command(name)
    return router
