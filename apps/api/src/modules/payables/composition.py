"""Opt-in M14 composition. Do not install a plugin or modify the event catalog."""
from __future__ import annotations

from typing import TYPE_CHECKING

from longhao_platform.app import PlatformRuntime
from longhao_platform.bus import CommandBus

from .http import create_router
from .ports import PayableSource
from .repository import PayablesRepository
from .service import Payables

if TYPE_CHECKING:
    from .postgres_repository import PostgresConfig, PostgresRepository


def compose_payables(runtime: PlatformRuntime, *, source: PayableSource | None,
                      persistence: PostgresConfig | None = None,
                      repository: type[PostgresRepository] | None = None) -> Payables:
    bus = None
    if persistence is not None:
        if repository is None:
            from .postgres_repository import PostgresRepository as repository

        # One durable bus per runtime: a second compose_payables(persistence=...)
        # call must fail the same DUPLICATE_COMMAND_HANDLER way a second in-memory
        # composition does, not silently build a second bus and mount a second router.
        bus = getattr(runtime, "_payables_persistent_bus", None)
        if bus is None:
            store: PayablesRepository = repository(runtime.catalog, persistence)
            bus = CommandBus(store)
            runtime._payables_persistent_bus = bus
    service = Payables(runtime, source, bus=bus)
    runtime.include_router(create_router(service, runtime.authenticator))
    return service
