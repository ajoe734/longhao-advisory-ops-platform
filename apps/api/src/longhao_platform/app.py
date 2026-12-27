"""Module discovery and shared platform composition root."""
from __future__ import annotations

import importlib
import json
import sys
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Protocol
from uuid import UUID

from longhao_platform.bus import CommandBus, EventDispatcher
from longhao_platform.contracts import EventCatalog, PlatformConfig, ROOT
from longhao_platform.store import InMemoryAtomicStore
from longhao_platform.types import PlatformError, Principal, Request
from longhao_platform.work_items import DEFAULT_SOURCES, WorkItemSource, register_work_item_source
from modules.compliance.gate import CompanyApprovalPort, ServiceCapabilityGate
from modules.compliance.handoffs import HandoffPort
from modules.compliance.usage_review import UsageSourcePort
from modules.people.integration import PeopleAuthenticator, build_people, register_shell_source


from longhao_platform.synthetic_identities import (  # constants re-exported for existing callers
    PERSONAS,
    SYNTHETIC_ADMIN_ID,
    SYNTHETIC_TENANT_ID,
    SYNTHETIC_WORKER_ID,
)


class Authenticator(Protocol):
    def authenticate(self, request: Request) -> Principal: ...


class SyntheticAuthenticator:
    """Exact local markers; claims are never decoded from arbitrary bearer text."""

    _principals = {persona.authorization: persona.principal() for persona in PERSONAS}

    def __init__(self):
        # The complete appointment, including tenant and current roles, must match.
        # Keep Principal unchanged for consumers with strict identity contracts.
        self._catalog_grants = {
            persona.principal(): frozenset({"catalog:service_impact:read"})
            for persona in PERSONAS if persona.catalog_impact
        }

    def catalog_scopes(self, principal: Principal) -> frozenset[str]:
        return self._catalog_grants.get(principal, frozenset())

    @staticmethod
    def tenant_id() -> UUID:
        return SYNTHETIC_TENANT_ID

    @staticmethod
    def personas() -> list[dict[str, object]]:
        return [persona.public_view() for persona in PERSONAS]

    def authenticate(self, request: Request) -> Principal:
        if request.headers.get("x-tenant-id"):
            raise PlatformError(400, "UNTRUSTED_TENANT_HEADER", "Tenant context comes from verified identity only.")
        principal = self._principals.get(request.headers.get("authorization", ""))
        if principal is None:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return principal


@dataclass(frozen=True, slots=True)
class ModuleStatus:
    module_id: str
    slug: str
    title: str
    status: str
    error_code: str | None = None


class PlatformRuntime:
    """Composition surface used by M01-M14 ``plugin.register(runtime)`` hooks."""

    # UC-18 read-back of what a channel actually shows. Trusted hosts supply it once.
    compliance_usage_source: UsageSourcePort | None = None

    def __init__(
        self, config: PlatformConfig, catalog: EventCatalog, authenticator: Authenticator,
        *, company_approvals: CompanyApprovalPort | None = None,
        compliance_usage_source: UsageSourcePort | None = None,
        compliance_handoffs: HandoffPort | None = None,
    ):
        self.config = config
        self.catalog = catalog
        self._catalog_external_sync = None
        # Keep the verified issuer adapter separate from the policy-resolved
        # principal. People changes take effect for every normal HTTP request,
        # while development identity discovery still reports the issuer's fixed
        # synthetic credentials.
        self.base_authenticator = authenticator
        self.people = build_people(self)
        self.authenticator = PeopleAuthenticator(authenticator, self.people) if self.people is not None else authenticator
        self.service_capabilities = ServiceCapabilityGate(company_approvals)
        self.compliance_handoffs = compliance_handoffs
        if compliance_usage_source is not None:
            self.compliance_usage_source = compliance_usage_source
        self.store = InMemoryAtomicStore(catalog)
        self.commands = CommandBus(self.store)
        self.events = EventDispatcher(self.store, catalog)
        self.module_statuses: list[ModuleStatus] = []
        self.routers: list[Any] = []
        # Feature modules may register their own authorized read adapter for
        # UI-01 without making the shared shell own their data or policy.
        self.work_item_sources: list[WorkItemSource] = []

    @classmethod
    def bootstrap(
        cls,
        config: PlatformConfig | None = None,
        *,
        authenticator: Authenticator | None = None,
        discover_modules: bool = True,
        company_approvals: CompanyApprovalPort | None = None,
        compliance_usage_source: UsageSourcePort | None = None,
        compliance_handoffs: HandoffPort | None = None,
    ) -> "PlatformRuntime":
        config = config or PlatformConfig.from_env()
        if authenticator is None:
            if config.environment == "production":
                raise PlatformError(500, "PRODUCTION_AUTHENTICATOR_REQUIRED")
            authenticator = SyntheticAuthenticator()
        runtime = cls(config, EventCatalog.load(config.event_registry_path), authenticator,
                      company_approvals=company_approvals, compliance_usage_source=compliance_usage_source,
                      compliance_handoffs=compliance_handoffs)
        if discover_modules:
            runtime.discover_modules()
            from modules.audit.http import register as register_audit
            from modules.compliance.http import register as register_compliance

            register_audit(runtime)
            register_shell_source(runtime)
            # UC-18 is a control surface within M14. The safe service gate is
            # available even when production adapters are not configured.
            register_compliance(runtime)
        return runtime

    def catalog_scopes(self, principal: Principal) -> frozenset[str]:
        """Ask the trusted issuer about the appointment resolved by People on this request."""
        lookup = getattr(self.base_authenticator, "catalog_scopes", None)
        if not callable(lookup) or not principal.enabled or principal.actor_type != "human":
            return frozenset()
        grants = lookup(principal)
        return grants if isinstance(grants, frozenset) else frozenset()

    @property
    def catalog_external_sync(self):
        return self._catalog_external_sync

    @catalog_external_sync.setter
    def catalog_external_sync(self, port):
        """Configured hosts inject a verified, read-only receipt adapter before discovery."""
        from modules.decision.composition import require_trusted

        if self.config.synthetic_providers:
            raise RuntimeError("synthetic M05 cannot use configured catalogue adapters")
        require_trusted(port, "read")
        self._catalog_external_sync = port

    def include_router(self, router: Any) -> None:
        if router in self.routers:
            raise PlatformError(500, "DUPLICATE_ROUTER")
        bind = getattr(router, "bind_runtime", None)
        if bind is not None:
            bind(self)
        self.routers.append(router)

    def register_work_item_source(self, source: WorkItemSource) -> None:
        register_work_item_source(self, source)

    def discover_modules(self) -> None:
        try:
            manifest = json.loads(self.config.manifest_path.read_text(encoding="utf-8"))
            modules = manifest["modules"]
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise PlatformError(500, "MODULE_MANIFEST_INVALID") from exc
        expected_ids = {f"M{number:02d}" for number in range(1, 15)}
        if {row.get("id") for row in modules} != expected_ids:
            raise PlatformError(500, "MODULE_MANIFEST_INCOMPLETE")

        source_root = ROOT / "apps/api/src"
        if str(source_root) not in sys.path:
            sys.path.insert(0, str(source_root))
        statuses: list[ModuleStatus] = []
        for row in modules:
            module_id, slug, title = row["id"], row["slug"], row["title"]
            import_name = f"modules.{slug}.plugin"
            try:
                plugin = importlib.import_module(import_name)
            except ModuleNotFoundError as exc:
                absent_names = {"modules", f"modules.{slug}", import_name}
                status = "missing" if exc.name in absent_names else "broken"
                code = "MODULE_NOT_INTEGRATED" if status == "missing" else "MODULE_DEPENDENCY_MISSING"
                statuses.append(ModuleStatus(module_id, slug, title, status, code))
                continue
            except Exception:
                statuses.append(ModuleStatus(module_id, slug, title, "broken", "MODULE_IMPORT_FAILED"))
                continue
            try:
                if getattr(plugin, "MODULE_ID", module_id) != module_id:
                    raise PlatformError(500, "MODULE_ID_MISMATCH")
                register = getattr(plugin, "register", None)
                if not callable(register):
                    raise PlatformError(500, "MODULE_REGISTER_MISSING")
                register(self)
                statuses.append(ModuleStatus(module_id, slug, title, "loaded"))
            except PlatformError as exc:
                statuses.append(ModuleStatus(module_id, slug, title, "broken", exc.code))
            except Exception:
                statuses.append(ModuleStatus(module_id, slug, title, "broken", "MODULE_REGISTRATION_FAILED"))
        self.module_statuses = statuses
        if self.config.synthetic_providers:
            from longhao_platform.synthetic_projections import bind_catalog_matching

            bind_catalog_matching(self)
        for status in statuses:
            source = DEFAULT_SOURCES.get(status.module_id)
            if (status.status == "loaded" and source is not None
                    and all(existing.name != source.name for existing in self.work_item_sources)):
                self.register_work_item_source(source)

    def readiness(self, *, disclose_modules: bool = True) -> tuple[int, Mapping[str, object]]:
        loaded = sum(row.status == "loaded" for row in self.module_statuses)
        missing = [row.module_id for row in self.module_statuses if row.status == "missing"]
        broken = [row.module_id for row in self.module_statuses if row.status == "broken"]
        complete = loaded == 14 and not broken
        ready = complete or (self.config.allow_missing_modules and not broken)
        body: dict[str, object] = {
            "status": "ready" if complete else "degraded" if ready else "not_ready",
            "environment": self.config.environment,
            "provider_mode": "synthetic" if self.config.synthetic_providers else "configured",
            "module_count": 14,
            "loaded_modules": loaded,
            "missing_module_count": len(missing),
            "broken_module_count": len(broken),
            "event_contracts": len(self.catalog),
            "release_gate_passed": complete,
        }
        if disclose_modules:
            body.update(
                missing_modules=missing,
                broken_modules=broken,
                modules=[asdict(row) for row in self.module_statuses],
            )
        return (200 if ready else 503), body

    @staticmethod
    def require_roles(principal: Principal, allowed: frozenset[str]) -> None:
        if not principal.enabled or principal.roles.isdisjoint(allowed):
            raise PlatformError(403, "AUTHORIZATION_DENIED")
