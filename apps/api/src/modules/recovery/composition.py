"""Server-side composition for the synthetic UC-21 recovery workbenches."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Lock
from typing import Never
from uuid import UUID

from longhao_platform.app import PlatformRuntime
from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import PlatformError, Principal

from .privacy import PrivacyRequests
from .privacy_ports import PrivacyAccess, PrivacyOriginals, PrivacyReceipts
from .security_incident import SecurityIncidents
from .security_incident_ports import IncidentAccess, IncidentEvidence, IncidentReceipts
from .service import RecoveryWorkbench
from .sources import RecoverySources
from .vendor import VendorGovernance
from .vendor_ports import VendorAccess, VendorAssessments, VendorReceipts, VendorScopes


class _Unavailable:
    """Deny before reading anything. Never represent a missing adapter as an observation."""

    def allowed(self, actor: Principal, uid: UUID, action: str) -> bool:
        return False

    def _missing(self, *args: object) -> Never:
        raise PlatformError(503, "GOVERNANCE_SOURCE_UNAVAILABLE")

    impact = evidence = read = scope = assessment = lookup = _missing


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


@dataclass(frozen=True, slots=True)
class RecoveryServices:
    workbench: RecoveryWorkbench
    incidents: SecurityIncidents
    privacy: PrivacyRequests
    vendors: VendorGovernance


@dataclass(frozen=True, slots=True)
class _Access:
    authority: IncidentAccess | PrivacyAccess | VendorAccess

    def allowed(self, actor: Principal, uid: UUID, action: str) -> bool:
        try:
            return self.authority.allowed(actor, uid, action) is True
        except Exception:
            # Let the core record its normal denial, without exposing provider details.
            return False


def configure_governance(runtime: PlatformRuntime, ports: GovernancePorts) -> None:
    """Bind local projections after bootstrap, before the first create_app(runtime)."""
    with _COMPOSITION_LOCK:
        if not runtime.config.synthetic_providers or runtime.config.environment == "production":
            raise PlatformError(500, "GOVERNANCE_SYNTHETIC_ONLY")
        if not isinstance(ports, GovernancePorts):
            raise PlatformError(500, "GOVERNANCE_PORTS_INVALID")
        if hasattr(runtime, "_recovery_services") or hasattr(runtime, "_governance_ports"):
            raise PlatformError(500, "GOVERNANCE_ALREADY_CONFIGURED")
        runtime._governance_ports = ports


def _access(authority: IncidentAccess | PrivacyAccess | VendorAccess, **readers: object) -> _Access | _Unavailable:
    # A missing receipt reader must block even commands that don't read it yet.
    if any(port is _CLOSED or not callable(getattr(port, method, None)) for method, port in readers.items()):
        return _CLOSED
    return _Access(authority)


def compose_recovery(runtime: PlatformRuntime, world: SyntheticWorld) -> RecoveryServices:
    """Each constructor registers a handler on this runtime's command bus exactly once."""
    with _COMPOSITION_LOCK:
        services = getattr(runtime, "_recovery_services", None)
        if services is None:
            ports = getattr(runtime, "_governance_ports", GovernancePorts())
            bus = runtime.commands
            services = RecoveryServices(
                workbench=RecoveryWorkbench(runtime, RecoverySources(world)),
                incidents=SecurityIncidents(
                    bus, ports.incident_evidence, ports.incident_receipts,
                    access=_access(ports.incident_access, impact=ports.incident_evidence,
                                   evidence=ports.incident_evidence, lookup=ports.incident_receipts),
                ),
                privacy=PrivacyRequests(
                    bus, _access(ports.privacy_access, read=ports.privacy_originals, lookup=ports.privacy_receipts),
                    ports.privacy_originals, ports.privacy_receipts,
                ),
                vendors=VendorGovernance(
                    bus, ports.vendor_scopes, ports.vendor_assessments, ports.vendor_receipts,
                    access=_access(ports.vendor_access, scope=ports.vendor_scopes,
                                   assessment=ports.vendor_assessments, lookup=ports.vendor_receipts),
                ),
            )
            # S21.2 RecoveryWorld checks the identity of the seeded provider workbench.
            runtime._recovery_workbench = services.workbench
            runtime._recovery_services = services
        return services
