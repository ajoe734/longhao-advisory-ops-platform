"""Opt-in M14 composition. Do not install a plugin or modify the event catalog."""
from longhao_platform.app import PlatformRuntime

from .http import create_router
from .ports import PayableSource
from .service import Payables


def compose_payables(runtime: PlatformRuntime, *, source: PayableSource | None) -> Payables:
    service = Payables(runtime, source)
    runtime.include_router(create_router(service, runtime.authenticator))
    return service
