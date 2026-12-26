from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
import os
from pathlib import Path
import sqlite3
from datetime import datetime
from typing import Callable, Protocol

from modules.compliance.gate import capability_for_service_code
from modules.subscriptions.service import PLANS

from .domain import ActorContext, DependencyUnavailableError, UnauthorizedError, canonical_hash, wire_time


@dataclass(frozen=True, kw_only=True)
class CommonReportGrant:
    """M07 attestation for the reviewed body only, separate from signal distribution."""

    tenant_id: str
    report_version_id: str
    signature_id: str
    bundle_manifest_sha256: str
    content_sha256: str
    policy_sha256: str
    source_candidate_id: str
    source_ref_sha256: str
    evidence_sha256: tuple[str, ...]  # In signed manifest order.
    classification: str
    audience: str
    source_distribution_allowed: bool
    valid_from: datetime
    valid_until: datetime

    def covers(self, tenant: str, version: str, signature: str, policy: str, content: str, now: datetime) -> bool:
        return (
            (self.tenant_id, self.report_version_id, self.signature_id) == (tenant, version, signature)
            and (self.policy_sha256, self.content_sha256) == (policy, content)
            and self.classification == "common_research_body" and self.audience == "active_members"
            and self.source_distribution_allowed is True and self.valid_from <= now < self.valid_until
        )

    @staticmethod
    def eligible_feature(code: str) -> bool:
        # M02's standard membership and the company-gated model/dedicated
        # services (including the legacy member_portfolio alias).
        return code == PLANS["standard_member"].service_code or capability_for_service_code(code) is not None


@dataclass(frozen=True, kw_only=True)
class HistoryGrant:
    """One scoped staff read. A missing adoption report is not a negative answer."""

    tenant_id: str
    actor_id: str
    role: str
    customer_id: str | None
    valid_until: datetime
    # Exact publication and report version covered by the CRM assignment.
    publications: tuple[tuple[str, str, str], ...] = ()


class HistoryAuthority(Protocol):
    is_fake: bool

    def resolve(self, context: ActorContext, customer_id: str | None) -> HistoryGrant | None: ...


class CommonReportAuthority(Protocol):
    """Trusted M07 projection. No attestation means no cross-service access."""

    def current(self, tenant_id: str, report_version_id: str) -> CommonReportGrant | None: ...


@dataclass(frozen=True, kw_only=True)
class ReportEligibility:
    """Evidence for one signed version and one current member, never a delivery."""

    tenant_id: str
    actor_id: str
    report_version_id: str
    publication_id: str
    signature_id: str
    content_sha256: str
    policy_sha256: str
    scope: str
    owner_customer_id: str | None
    service_codes: tuple[str, ...]
    feature_code: str
    contract_id: str
    entitlement: EntitlementStatus
    entitlement_version: int
    valid_until: datetime
    common_grant: CommonReportGrant | None = None


class ReportEligibilityPort(Protocol):
    """Read through to the signed publication and current rights on every request."""

    is_fake: bool

    def resolve(self, context: ActorContext, report_version_id: str, now: datetime) -> ReportEligibility | None: ...


class FakeReportEligibilityPort:
    is_fake = True

    def __init__(self) -> None:
        self._readers: dict[tuple[str, str, str], Callable[[], ReportEligibility | None]] = {}

    def track(self, tenant_id: str, report_version_id: str, customer_id: str,
              read: Callable[[], ReportEligibility | None]) -> None:
        self._readers[tenant_id, report_version_id, customer_id] = read

    def resolve(self, context: ActorContext, report_version_id: str, now: datetime) -> ReportEligibility | None:
        if not context.customer_id:
            return None
        read = self._readers.get((context.tenant_id, report_version_id, context.customer_id))
        return read() if read else None


# ---- M08 publication content (read-only; M08 is the system of record) -----

@dataclass(frozen=True)
class PublicationSnapshot:
    publication_id: str
    report_version_id: str
    signature_id: str
    recommendation_series_id: str
    recommendation_version_id: str
    action: str
    approved_text: str
    body_sha256: str
    report_version_ids: tuple[str, ...]
    published_at: datetime
    valid_until: datetime


class PublicationPort(Protocol):
    is_fake: bool
    report_eligibility: ReportEligibilityPort

    def get(self, tenant_id: str, publication_id: str) -> PublicationSnapshot: ...

    def permits(self, tenant_id: str, publication_id: str, customer_id: str, entitlement_id: str) -> bool: ...

    def report_readable(self, tenant_id: str, publication_id: str, customer_id: str,
                        entitlement_id: str, now: datetime) -> bool: ...


class FakePublicationPort:
    is_fake = True

    def __init__(self, *, report_eligibility: ReportEligibilityPort | None = None) -> None:
        self.report_eligibility = report_eligibility if report_eligibility is not None else FakeReportEligibilityPort()
        self._snapshots: dict[tuple[str, str], PublicationSnapshot] = {}
        self._guards: dict[tuple[str, str], Callable[[str, str], bool]] = {}
        self._report_checks: dict[tuple[str, str], Callable[[str, str, datetime], bool]] = {}

    def guard_report(self, tenant_id: str, publication_id: str, check: Callable[[str, str, datetime], bool]) -> None:
        self._report_checks[tenant_id, publication_id] = check

    def report_readable(self, tenant_id: str, publication_id: str, customer_id: str,
                        entitlement_id: str, now: datetime) -> bool:
        # Standalone fake snapshots represent readable links. The synthetic
        # platform binds a live check to each M08 publication.created event.
        check = self._report_checks.get((tenant_id, publication_id))
        return check(customer_id, entitlement_id, now) if check else (tenant_id, publication_id) in self._snapshots

    def guard(self, tenant_id: str, publication_id: str, check: Callable[[str, str], bool]) -> None:
        self._guards[tenant_id, publication_id] = check

    def permits(self, tenant_id: str, publication_id: str, customer_id: str, entitlement_id: str) -> bool:
        check = self._guards.get((tenant_id, publication_id))
        return check(customer_id, entitlement_id) if check else (tenant_id, publication_id) in self._snapshots

    def register(self, tenant_id: str, snapshot: PublicationSnapshot) -> None:
        self._snapshots[(tenant_id, snapshot.publication_id)] = snapshot

    def get(self, tenant_id: str, publication_id: str) -> PublicationSnapshot:
        snapshot = self._snapshots.get((tenant_id, publication_id))
        if snapshot is None:
            raise DependencyUnavailableError("publication snapshot is not available", code="publication_lookup_failed")
        return snapshot


# ---- M08 publication.recipient (read-only evidence of eligibility) --------

@dataclass(frozen=True)
class RecipientSnapshot:
    recipient_id: str
    customer_id: str
    entitlement_id: str
    entitlement_version: int
    eligibility_reason: str
    eligible: bool = True


class PublicationRecipientPort(Protocol):
    is_fake: bool

    def recipients(self, tenant_id: str, publication_id: str) -> list[RecipientSnapshot]: ...


class FakePublicationRecipientPort:
    is_fake = True

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], list[RecipientSnapshot]] = {}

    def set(self, tenant_id: str, publication_id: str, rows: list[RecipientSnapshot]) -> None:
        self._rows[(tenant_id, publication_id)] = rows

    def recipients(self, tenant_id: str, publication_id: str) -> list[RecipientSnapshot]:
        return list(self._rows.get((tenant_id, publication_id), []))


# ---- M02 contract.entitlement (live authority; never cached for gating) ---

@dataclass(frozen=True)
class EntitlementStatus:
    entitlement_id: str
    customer_id: str
    state: str
    decision_id: str
    valid_until: datetime


class EntitlementPort(Protocol):
    is_fake: bool

    def current(self, tenant_id: str, entitlement_id: str) -> EntitlementStatus: ...


class FakeEntitlementPort:
    is_fake = True

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], EntitlementStatus] = {}
        self._live: dict[tuple[str, str], Callable[[], EntitlementStatus | None]] = {}

    def track(self, tenant_id: str, entitlement_id: str, read: Callable[[], EntitlementStatus | None]) -> None:
        self._live[tenant_id, entitlement_id] = read

    def set(self, tenant_id: str, status: EntitlementStatus) -> None:
        self._rows[(tenant_id, status.entitlement_id)] = status

    def current(self, tenant_id: str, entitlement_id: str) -> EntitlementStatus:
        read = self._live.get((tenant_id, entitlement_id))
        status = read() if read else self._rows.get((tenant_id, entitlement_id))
        if status is None:
            raise DependencyUnavailableError("entitlement authority is not available", code="entitlement_lookup_failed")
        return status


# ---- Short-lived access to the verified object (no report signing authority)

@dataclass(frozen=True)
class ReportAccessGrant:
    download_url: str
    content_sha256: str


class ReportAccessPort(Protocol):
    is_fake: bool

    def content_sha256(self, tenant_id: str, report_version_id: str) -> str | None: ...

    def sign(self, tenant_id: str, report_version_id: str, customer_id: str, *,
             expected_sha256: str, expires_at: datetime) -> ReportAccessGrant: ...


class FakeReportAccessPort:
    is_fake = True

    def __init__(self) -> None:
        self._content: dict[tuple[str, str], str] = {}

    def register(self, tenant_id: str, report_version_id: str, content_sha256: str) -> None:
        self._content[(tenant_id, report_version_id)] = content_sha256

    def content_sha256(self, tenant_id: str, report_version_id: str) -> str | None:
        return self._content.get((tenant_id, report_version_id))

    def sign(self, tenant_id: str, report_version_id: str, customer_id: str, *,
             expected_sha256: str, expires_at: datetime) -> ReportAccessGrant:
        content_sha256 = self.content_sha256(tenant_id, report_version_id)
        if content_sha256 is None or content_sha256 != expected_sha256:
            raise DependencyUnavailableError("report store is not available", code="report_store_unavailable")
        token = canonical_hash([tenant_id, report_version_id, customer_id, content_sha256, wire_time(expires_at)])
        return ReportAccessGrant(f"https://reports.example.invalid/proxy/synthetic-{token}", content_sha256)


# ---- member/LINE/SMS/email channel proof and send providers --------------

@dataclass(frozen=True)
class VerifiedChannelProof:
    masked_destination: str
    destination_fingerprint: str
    proof_asset_id: str
    verified_at: datetime
    external_identity_id: str | None = None


class ChannelProofPort(Protocol):
    is_fake: bool

    def verify(self, channel: str, proof_ref: str) -> VerifiedChannelProof: ...


class FakeChannelProofPort:
    is_fake = True

    def __init__(self) -> None:
        self._proofs: dict[str, VerifiedChannelProof | str] = {}

    def register(self, proof_ref: str, proof: VerifiedChannelProof) -> None:
        self._proofs[proof_ref] = proof

    def fail(self, proof_ref: str, mode: str) -> None:
        if mode not in {"timeout", "forged"}:
            raise ValueError("unsupported synthetic failure mode")
        self._proofs[proof_ref] = mode

    def verify(self, channel: str, proof_ref: str) -> VerifiedChannelProof:
        value = self._proofs.get(proof_ref)
        if value == "timeout":
            raise DependencyUnavailableError("channel provider timed out", code="channel_provider_timeout")
        if value == "forged" or value is None:
            raise UnauthorizedError("channel proof is invalid", code="channel_proof_invalid")
        assert isinstance(value, VerifiedChannelProof)
        return value


@dataclass(frozen=True)
class SendOutcome:
    outcome: str  # accepted / rejected / timeout / unknown
    provider_message_id: str | None = None
    error_code: str | None = None
    idempotency_key: str | None = None


class ChannelSendPort(Protocol):
    is_fake: bool

    def send(self, channel: str, destination_fingerprint: str, idempotency_key: str, content_sha256: str) -> SendOutcome: ...

    def lookup(self, channel: str, idempotency_key: str) -> SendOutcome: ...


class FakeChannelSendPort:
    """Synthetic provider; injectable per idempotency_key for success/timeout/unknown/duplicate drills."""

    is_fake = True

    def __init__(self) -> None:
        self._results: dict[str, SendOutcome] = {}
        self._queued_outcomes: dict[str, list[SendOutcome]] = {}

    def queue(self, idempotency_key: str, *outcomes: SendOutcome) -> None:
        self._queued_outcomes[idempotency_key] = list(outcomes)

    def seed_accepted(self, idempotency_key: str, provider_message_id: str) -> None:
        """Simulate a provider that actually received a request our client saw as a timeout."""
        self._results[idempotency_key] = SendOutcome("accepted", provider_message_id=provider_message_id)

    def send(self, channel: str, destination_fingerprint: str, idempotency_key: str, content_sha256: str) -> SendOutcome:
        queued = self._queued_outcomes.get(idempotency_key)
        outcome = queued.pop(0) if queued else SendOutcome("accepted", provider_message_id=f"synthetic-{idempotency_key}")
        if outcome.outcome == "accepted":
            self._results[idempotency_key] = outcome
        return outcome

    def lookup(self, channel: str, idempotency_key: str) -> SendOutcome:
        result = self._results.get(idempotency_key, SendOutcome("unknown"))
        return replace(result, idempotency_key=idempotency_key) if result.idempotency_key is None else result


# ---- webhook integration key resolution (tenant comes from the key, never
#      from a client-controlled header) ------------------------------------

@dataclass(frozen=True)
class IntegrationKey:
    key_id: str
    tenant_id: str
    secret: bytes
    provider: str


class IntegrationKeyPort(Protocol):
    is_fake: bool

    def resolve(self, key_id: str) -> IntegrationKey: ...


class FakeIntegrationKeyPort:
    is_fake = True

    def __init__(self) -> None:
        self._keys: dict[str, IntegrationKey] = {}

    def register(self, key: IntegrationKey) -> None:
        self._keys[key.key_id] = key

    def resolve(self, key_id: str) -> IntegrationKey:
        key = self._keys.get(key_id)
        if key is None:
            raise UnauthorizedError("integration key is not recognized", code="integration_key_unknown")
        return key


class SendJournal:
    """Independent of the restored queue. All dispatchers must share this volume.

    Store only opaque hashes and a monotonic generation. Never expire these
    entries while a backup containing the corresponding job can be restored.
    """

    def __init__(self):
        root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        self.path = root / "longhao" / "delivery.sqlite3"

    @contextmanager
    def _transaction(self):
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("PRAGMA synchronous=FULL")
                db.execute("CREATE TABLE IF NOT EXISTS dispatch (identity TEXT PRIMARY KEY, generation INTEGER NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS accepted (identity TEXT PRIMARY KEY, reference_hash TEXT)")
                yield db
        except (sqlite3.Error, OSError) as exc:
            raise DependencyUnavailableError("send journal unavailable", code="send_journal_unavailable") from exc

    def requires_lookup(self, tenant: str, message: str, key: str, generation: int) -> bool:
        """Check before local suppression. Only claim() can authorize the send."""
        identity = canonical_hash([tenant, message, key])
        try:
            with self._transaction() as db:
                return db.execute(
                    "SELECT 1 FROM accepted WHERE identity=? UNION ALL "
                    "SELECT 1 FROM dispatch WHERE identity=? AND generation>=?",
                    (identity, identity, generation),
                ).fetchone() is not None
        except DependencyUnavailableError:
            return True

    def claim(self, tenant: str, message: str, key: str, generation: int) -> bool:
        identity = canonical_hash([tenant, message, key])
        try:
            with self._transaction() as db:
                row = db.execute(
                    "INSERT INTO dispatch SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM accepted WHERE identity=?) "
                    "ON CONFLICT(identity) DO UPDATE SET generation=excluded.generation "
                    "WHERE dispatch.generation < excluded.generation",
                    (identity, generation, identity),
                )
                return row.rowcount == 1
        except DependencyUnavailableError:
            return False

    def confirm(self, tenant: str, message: str, key: str, reference: str | None) -> None:
        # A confirmation is a veto only. Recovery always queries the provider.
        with self._transaction() as db:
            db.execute("INSERT INTO accepted VALUES (?, ?) ON CONFLICT(identity) DO UPDATE "
                       "SET reference_hash=excluded.reference_hash WHERE accepted.reference_hash IS NULL",
                       (canonical_hash([tenant, message, key]), canonical_hash(reference) if reference else None))

    def agrees(self, tenant: str, message: str, key: str, result: SendOutcome) -> bool:
        with self._transaction() as db:
            row = db.execute("SELECT reference_hash FROM accepted WHERE identity=?",
                             (canonical_hash([tenant, message, key]),)).fetchone()
        if row is None:
            return True
        return (result.outcome == "accepted"
                and (row[0] is None or row[0] == canonical_hash(result.provider_message_id)))
