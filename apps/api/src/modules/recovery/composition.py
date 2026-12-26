"""Server-side composition for the UC-21 recovery workbenches."""
from __future__ import annotations

from dataclasses import dataclass
from functools import wraps
from threading import Lock
from typing import TYPE_CHECKING, Callable, Never
from uuid import UUID

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.bus import CommandBus
from longhao_platform.synthetic_world import SyntheticWorld, existing_world
from longhao_platform.types import PlatformError, Principal
from modules.people.integration import PeopleAuthenticator

from . import drill_ports, privacy, privacy_ports, security_incident, security_incident_ports, vendor, vendor_ports
from .drill import RecoveryDrills
from .privacy import PrivacyRequests
from .privacy_ports import PrivacyAccess, PrivacyOriginals, PrivacyReceipts
from .security_incident import SecurityIncidents
from .security_incident_ports import IncidentAccess, IncidentEvidence, IncidentReceipts
from .service import RecoveryWorkbench
from .sources import (
    CaseAuthority, CaseGrant, GovernanceProjections, OriginalReceipts, RecoverySources, TrustedGovernanceSources,
)
from .vendor import VendorGovernance
from .vendor_ports import VendorAccess, VendorAssessments, VendorReceipts, VendorScopes

if TYPE_CHECKING:
    from .drill_postgres_repository import DrillPersistenceConfig
    from .postgres_repository import PostgresConfig


class _Unavailable:
    """Deny before reading anything. Never represent a missing adapter as an observation."""

    def allowed(self, actor: Principal, uid: UUID, action: str) -> bool:
        return False

    def _missing(self, *args: object) -> Never:
        raise PlatformError(503, "GOVERNANCE_SOURCE_UNAVAILABLE")

    impact = evidence = read = scope = assessment = lookup = _missing
    incidents = requests = engagements = points = targets = run = report = _missing


_CLOSED = _Unavailable()
_COMPOSITION_LOCK = Lock()


@dataclass(frozen=True, slots=True, kw_only=True)
class GovernancePorts:
    incident_access: IncidentAccess = _CLOSED
    incident_evidence: IncidentEvidence = _CLOSED
    incident_receipts: IncidentReceipts = _CLOSED
    privacy_access: PrivacyAccess = _CLOSED
    privacy_originals: PrivacyOriginals = _CLOSED
    privacy_receipts: PrivacyReceipts = _CLOSED
    vendor_access: VendorAccess = _CLOSED
    vendor_scopes: VendorScopes = _CLOSED
    vendor_assessments: VendorAssessments = _CLOSED
    vendor_receipts: VendorReceipts = _CLOSED
    drill_access: drill_ports.DrillAccess = _CLOSED
    drill_source: drill_ports.DrillSource = _CLOSED


@dataclass(frozen=True, slots=True)
class RecoveryServices:
    workbench: RecoveryWorkbench | None
    incidents: SecurityIncidents
    privacy: PrivacyRequests
    vendors: VendorGovernance
    drills: RecoveryDrills


@dataclass(frozen=True, slots=True)
class _Binding:
    ports: GovernancePorts
    persistent_bus: CommandBus | None = None
    drill_bus: CommandBus | None = None


def _command(method):
    @wraps(method)
    def call(self, command, actor):
        with self.bus.store.scope(actor, command):
            return method(self, command, actor)
    return call


def _query(method):
    @wraps(method)
    def call(self, actor, *args, **kwargs):
        with self.bus.store.scope(actor):
            return method(self, actor, *args, **kwargs)
    return call


# Keep preflight, handler and post-replay authorization on the same connection.
class _StoredDrills(RecoveryDrills):
    execute = _command(RecoveryDrills.execute)
    view = _query(RecoveryDrills.view)
    list = _query(RecoveryDrills.list)


class _StoredIncidents(SecurityIncidents):
    execute = _command(SecurityIncidents.execute)
    view = _query(SecurityIncidents.view)
    investigation = _query(SecurityIncidents.investigation)
    approved_notice = _query(SecurityIncidents.approved_notice)
    list = _query(SecurityIncidents.list)


class _StoredPrivacy(PrivacyRequests):
    execute = _command(PrivacyRequests.execute)
    view = _query(PrivacyRequests.view)
    case_view = _query(PrivacyRequests.case_view)
    list = _query(PrivacyRequests.list)


class _StoredVendors(VendorGovernance):
    execute = _command(VendorGovernance.execute)
    view = _query(VendorGovernance.view)
    eligible = _query(VendorGovernance.eligible)
    list = _query(VendorGovernance.list)

    def _engaged(self, scope):
        return self.bus.store.open_vendor_case(scope)


@dataclass(frozen=True, slots=True)
class _Access:
    authority: IncidentAccess | PrivacyAccess | VendorAccess | drill_ports.DrillAccess

    def allowed(self, actor: Principal, uid: UUID, action: str) -> bool:
        try:
            return self.authority.allowed(actor, uid, action) is True
        except Exception:
            # Let the core record its normal denial, without exposing provider details.
            return False


@dataclass(frozen=True, slots=True)
class _CaseAccess:
    version: Callable[[Principal, str, UUID], int | None]
    authority: CaseAuthority
    aggregate: str

    def allowed(self, actor: Principal, uid: UUID, action: str) -> bool:
        if (type(actor) is not Principal or actor.enabled is not True or actor.actor_type != "human"
                or not actor.subject or not actor.roles or not isinstance(actor.roles, frozenset)
                or not all(isinstance(value, UUID) for value in (actor.actor_id, actor.tenant_id, uid))):
            return False
        grant = self.authority.resolve(actor.tenant_id, actor.actor_id, self.aggregate, uid, action)
        if (type(grant) is not CaseGrant or type(grant.principal) is not Principal
                or grant.principal.enabled is not True or grant.principal != actor
                or (grant.aggregate, grant.case_id, grant.action) != (self.aggregate, uid, action)
                or type(grant.committed_version) is not int):
            return False
        # A fresh process with an empty store cannot accept an old creation
        # command as new. The independent journal must attest version zero.
        return grant.committed_version == self.version(actor, self.aggregate, uid)


def configure_trusted_governance(runtime: PlatformRuntime, sources: TrustedGovernanceSources, *,
                                 persistence: PostgresConfig | None = None) -> None:
    """Bind the native issuer and owner projections before creating the router."""
    with _COMPOSITION_LOCK:
        if (runtime.config.synthetic_providers is not False or runtime.config.environment == "production"
                or isinstance(runtime.base_authenticator, SyntheticAuthenticator)
                or isinstance(runtime.authenticator, SyntheticAuthenticator)):
            raise PlatformError(500, "GOVERNANCE_RUNTIME_INVALID")
        if hasattr(runtime, "_recovery_services") or hasattr(runtime, "_governance_binding"):
            raise PlatformError(500, "GOVERNANCE_ALREADY_CONFIGURED")
        if type(sources) is not TrustedGovernanceSources:
            raise PlatformError(500, "GOVERNANCE_PORTS_INVALID")

        projections = GovernanceProjections(sources, runtime.config.environment == "test")
        if persistence is None:
            persistent_bus = None

            def version(actor: Principal, aggregate: str, uid: UUID) -> int:
                row = runtime.commands.store.aggregate(actor.tenant_id, aggregate, uid)
                return row.version if row else 0
        else:
            from .postgres_repository import PostgresRepository

            repository = PostgresRepository(runtime.catalog, persistence)
            persistent_bus = CommandBus(repository)
            version = repository.committed_version

        def access(aggregate: str, **readers: object):
            return _access(_CaseAccess(version, sources.authority, aggregate),
                           resolve=sources.authority, **readers)

        def receipts(expected: type, port: object):
            lookup = getattr(port, "lookup", None)
            return OriginalReceipts(expected, lookup) if callable(lookup) else _CLOSED

        ports = GovernancePorts(
            incident_access=access(security_incident.AGGREGATE, impact=sources.incident_evidence,
                                   evidence=sources.incident_evidence, lookup=sources.incident_receipts),
            incident_evidence=projections,
            incident_receipts=receipts(security_incident_ports.Receipt, sources.incident_receipts),
            privacy_access=access(privacy.AGGREGATE, read=sources.privacy_originals, lookup=sources.privacy_receipts),
            privacy_originals=projections,
            privacy_receipts=receipts(privacy_ports.Receipt, sources.privacy_receipts),
            vendor_access=access(vendor.AGGREGATE, scope=sources.vendor_scopes,
                                 assessment=sources.vendor_assessments, lookup=sources.vendor_receipts),
            vendor_scopes=projections, vendor_assessments=projections,
            vendor_receipts=receipts(vendor_ports.ExitReceipt, sources.vendor_receipts),
        )
        runtime._governance_binding = _Binding(ports, persistent_bus)


def configure_governance(runtime: PlatformRuntime, ports: GovernancePorts) -> None:
    """Bind local projections after bootstrap, before the first create_app(runtime)."""
    with _COMPOSITION_LOCK:
        if not runtime.config.synthetic_providers or runtime.config.environment == "production":
            raise PlatformError(500, "GOVERNANCE_SYNTHETIC_ONLY")
        if not isinstance(ports, GovernancePorts):
            raise PlatformError(500, "GOVERNANCE_PORTS_INVALID")
        if hasattr(runtime, "_recovery_services") or hasattr(runtime, "_governance_binding"):
            raise PlatformError(500, "GOVERNANCE_ALREADY_CONFIGURED")
        runtime._governance_binding = _Binding(ports)


def _isolated_world(runtime: PlatformRuntime) -> SyntheticWorld:
    world = existing_world(runtime)
    issuer = runtime.authenticator
    if type(issuer) is PeopleAuthenticator:
        issuer = issuer.base
    if (runtime.config.environment != "test" or runtime.config.synthetic_providers is not True
            or type(runtime.base_authenticator) is not SyntheticAuthenticator or issuer is not runtime.base_authenticator
            or type(world) is not SyntheticWorld or world.tenant_id != str(SyntheticAuthenticator.tenant_id())):
        raise PlatformError(500, "GOVERNANCE_RUNTIME_INVALID")
    return world


def configure_isolated_drills(runtime: PlatformRuntime, persistence: DrillPersistenceConfig) -> None:
    """Opt in to persistent synthetic drills before mounting the test application."""
    with _COMPOSITION_LOCK:
        world = _isolated_world(runtime)
        if hasattr(runtime, "_recovery_services") or hasattr(runtime, "_governance_binding"):
            raise PlatformError(500, "GOVERNANCE_ALREADY_CONFIGURED")

        from .drill_postgres_repository import DrillPersistenceConfig, PersistentDrillAccess, PostgresDrillRepository
        from .synthetic import drill_duties, synthetic_ports
        from .synthetic_drill import SyntheticDrills, require_isolated_providers

        if type(persistence) is not DrillPersistenceConfig or persistence.batch_dir is None:
            raise PlatformError(500, "GOVERNANCE_PERSISTENCE_INVALID")
        require_isolated_providers(world)

        # The same repository owns the drill command journal, attempts, reports,
        # batches and actor checks. OPS-01 has not authorized any recovery targets.
        repository = PostgresDrillRepository(runtime.catalog, persistence.postgres)
        source = SyntheticDrills(world, attempt_store=repository, batch_dir=persistence.batch_dir)
        access = PersistentDrillAccess(drill_duties(), repository)
        ports = synthetic_ports(runtime.commands.store, world, drills=(source, access))
        runtime._governance_binding = _Binding(ports, drill_bus=CommandBus(repository))


def _access(authority: IncidentAccess | PrivacyAccess | VendorAccess | drill_ports.DrillAccess,
            **readers: object) -> _Access | _Unavailable:
    # A missing receipt reader must block even commands that don't read it yet.
    if any(port is _CLOSED or not callable(getattr(port, method, None)) for method, port in readers.items()):
        return _CLOSED
    return _Access(authority)


def compose_recovery(runtime: PlatformRuntime, world: SyntheticWorld | None) -> RecoveryServices:
    """Register each handler once on the selected governance bus."""
    with _COMPOSITION_LOCK:
        if (world is not None) != runtime.config.synthetic_providers:
            raise PlatformError(500, "GOVERNANCE_RUNTIME_INVALID")
        binding = getattr(runtime, "_governance_binding", None)
        if binding is not None and binding.drill_bus is not None and world is not _isolated_world(runtime):
            raise PlatformError(500, "GOVERNANCE_RUNTIME_INVALID")
        services = getattr(runtime, "_recovery_services", None)
        if services is None:
            if binding is None and world is not None and runtime.config.environment != "production":
                # Like every other module, the development world supplies synthetic originals.
                from .synthetic import synthetic_ports

                binding = _Binding(synthetic_ports(runtime.commands.store, world))
            binding = binding or _Binding(GovernancePorts())
            ports = binding.ports
            if binding.persistent_bus is None:
                bus = runtime.commands
                incidents, privacy_requests, vendors = SecurityIncidents, PrivacyRequests, VendorGovernance
            else:
                bus = binding.persistent_bus
                incidents, privacy_requests, vendors = _StoredIncidents, _StoredPrivacy, _StoredVendors
            drills = _StoredDrills if binding.drill_bus is not None else RecoveryDrills
            services = RecoveryServices(
                workbench=RecoveryWorkbench(runtime, RecoverySources(world)) if world is not None else None,
                incidents=incidents(
                    bus, ports.incident_evidence, ports.incident_receipts,
                    access=_access(ports.incident_access, impact=ports.incident_evidence,
                                   evidence=ports.incident_evidence, lookup=ports.incident_receipts),
                ),
                privacy=privacy_requests(
                    bus, _access(ports.privacy_access, read=ports.privacy_originals, lookup=ports.privacy_receipts),
                    ports.privacy_originals, ports.privacy_receipts,
                ),
                vendors=vendors(
                    bus, ports.vendor_scopes, ports.vendor_assessments, ports.vendor_receipts,
                    access=_access(ports.vendor_access, scope=ports.vendor_scopes,
                                   assessment=ports.vendor_assessments, lookup=ports.vendor_receipts),
                ),
                # The isolated drill store never handles other governance cases.
                # Non-synthetic runtimes still have no authorized drill source.
                drills=drills(
                    binding.drill_bus if binding.drill_bus is not None else runtime.commands, ports.drill_source,
                    _access(ports.drill_access, points=ports.drill_source, targets=ports.drill_source,
                            run=ports.drill_source, report=ports.drill_source),
                ),
            )
            # S21.2 RecoveryWorld checks the identity of the seeded provider workbench.
            if services.workbench is not None:
                runtime._recovery_workbench = services.workbench
            runtime._recovery_services = services
        return services
