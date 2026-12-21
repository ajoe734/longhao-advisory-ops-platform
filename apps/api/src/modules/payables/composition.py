"""Opt-in M14 composition. Do not install a plugin or modify the event catalog."""
from __future__ import annotations

from typing import TYPE_CHECKING

from longhao_platform.app import PlatformRuntime

from .http import create_router
from .ports import PayableSource
from .service import Payables

if TYPE_CHECKING:
    from .postgres_repository import PostgresConfig


def compose_payables(runtime: PlatformRuntime, *, source: PayableSource | None,
                      persistence: PostgresConfig | None = None) -> Payables:
    store = None
    if persistence is not None:
        from .postgres_repository import PostgresRepository

        store = PostgresRepository(runtime.catalog, persistence)
    service = Payables(runtime, source, store=store)
    runtime.include_router(create_router(service, runtime.authenticator))
    return service
