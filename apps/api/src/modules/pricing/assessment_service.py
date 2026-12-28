"""UC-13-B. Read one authorized, versioned pair of scenarios for the original opportunity."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal, Protocol
from uuid import UUID

from longhao_platform.types import PlatformError, Principal, utc_now
from longhao_platform.store import IDEMPOTENCY_PATTERN

from .assessment import Assessment, Evidence, Scenario, assess


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceRef:
    tenant_id: UUID
    case_id: UUID
    customer_id: UUID
    source_version: str
    as_of: datetime

    def __post_init__(self) -> None:
        # Equal local wall times can be different instants during a DST rollback.
        if type(self.as_of) is not datetime or self.as_of.utcoffset() is None:
            raise ValueError("source time requires a time zone")
        object.__setattr__(self, "as_of", self.as_of.astimezone(UTC))


@dataclass(frozen=True, slots=True, kw_only=True)
class DisclosurePolicy:
    version: int
    approved: bool
    effective_from: datetime
    valid_until: datetime

    def active(self, now: datetime) -> bool:
        return (type(self.version) is int and self.version > 0 and self.approved is True
                and all(type(t) is datetime and t.utcoffset() is not None
                        for t in (self.effective_from, self.valid_until, now))
                and self.effective_from.astimezone(UTC) <= now.astimezone(UTC) < self.valid_until.astimezone(UTC))


@dataclass(frozen=True, slots=True, kw_only=True)
class AssessmentGrant:
    principal: Principal
    owner_actor_id: UUID | None
    identity_scope: str
    revision: str
    ref: SourceRef
    save_allowed: bool = False
    disclosure_policy: DisclosurePolicy | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AssessmentSnapshot:
    ref: SourceRef
    original: Scenario
    proposal: Scenario
    evidence: Evidence
    policy_version: str


Reliance = Literal["none", "current", "changed", "need_only"]


class AssessmentAuthority(Protocol):
    def current(self, actor: Principal, case_id: UUID) -> AssessmentGrant | None:
        """Recheck session, assignment, case, customer and commercial purpose. None hides the case.

        Before a quote is approved or sent the case is also read as its owner, with actor_type "service".
        """
        ...


class AssessmentSource(Protocol):
    def load(self, ref: SourceRef) -> AssessmentSnapshot | None:
        """Read both sides and evidence atomically. None means absent data. Raise on failure."""
        ...


@dataclass(frozen=True, slots=True)
class AssessmentRead:
    grant: AssessmentGrant
    result: Assessment | None
    snapshot: AssessmentSnapshot | None = None


def _hidden() -> PlatformError:
    return PlatformError(404, "ASSESSMENT_NOT_FOUND")


def _stale() -> PlatformError:
    return PlatformError(412, "STALE_ASSESSMENT")


def _provider_error(exc: Exception) -> PlatformError:
    # Provider details and arbitrary problem codes must never reach the caller.
    if isinstance(exc, PermissionError) or (isinstance(exc, PlatformError) and exc.status in (401, 403, 404)):
        return _hidden()
    return PlatformError(503, "ASSESSMENT_UNAVAILABLE", retryable=True)


def _label(value: str) -> bool:
    return type(value) is str and bool(value) and value == value.strip()


class AssessmentService:
    def __init__(self, authority: AssessmentAuthority | None, source: AssessmentSource | None, *, repository=None, clock=utc_now):
        self._repository = repository
        self._clock = clock
        self._authority = authority
        self._source = source

    @property
    def writable(self):
        return self._repository is not None

    def _current(self, actor: Principal, case_id: UUID) -> AssessmentGrant:
        if self._authority is None:
            raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")
        try:
            grant = self._authority.current(actor, case_id)
        except Exception as exc:
            raise _provider_error(exc) from None
        if (type(grant) is not AssessmentGrant or grant.principal != actor
                or type(grant.ref) is not SourceRef or grant.ref.tenant_id != actor.tenant_id
                or grant.ref.case_id != case_id or not isinstance(grant.ref.customer_id, UUID)
                or ("sales_supervisor" not in actor.roles and grant.owner_actor_id != actor.actor_id)):
            raise _hidden()
        if not _label(grant.identity_scope) or not _label(grant.revision) or not _label(grant.ref.source_version):
            raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")
        return grant

    def _disclose(self, grant):
        policy = grant.disclosure_policy
        return (grant.owner_actor_id == grant.principal.actor_id and type(policy) is DisclosurePolicy
                and policy.active(self._clock()))

    def read(self, actor: Principal, case_id: UUID, *, expected_revision: str) -> AssessmentRead:
        if (not isinstance(actor, Principal) or actor.enabled is not True or actor.actor_type != "human"
                or not isinstance(actor.tenant_id, UUID) or not isinstance(actor.actor_id, UUID)
                or not _label(actor.subject) or not isinstance(actor.roles, frozenset)
                or actor.roles.isdisjoint({"sales", "sales_supervisor"})):
            raise PlatformError(403, "ASSESSMENT_ACCESS_DENIED")
        if not isinstance(case_id, UUID):
            raise PlatformError(422, "INVALID_ASSESSMENT_REFERENCE")
        if self._source is None:
            raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")
        grant = self._current(actor, case_id)
        if expected_revision != grant.revision and grant.owner_actor_id == actor.actor_id:
            raise _stale()
        try:
            snapshot = self._source.load(grant.ref)
        except Exception as exc:
            raise _provider_error(exc) from None
        if (type(snapshot) is AssessmentSnapshot and type(snapshot.evidence) is Evidence
                and snapshot.evidence.purpose != "commercial_assessment"
                and (not self._disclose(grant) or snapshot.evidence.purpose != "other")):
            raise _hidden()

        # The source may have blocked. Never release even an empty read under a superseded grant.
        current = self._current(actor, case_id)
        if current.identity_scope != grant.identity_scope or current.ref.customer_id != grant.ref.customer_id:
            raise _hidden()
        if current != grant or expected_revision != grant.revision:
            raise _stale()
        result = None if snapshot is None else self._evaluate(grant, snapshot)
        return AssessmentRead(grant, result, snapshot)

    def saved(self, read):
        grant = read.grant
        if self._repository is None or grant.save_allowed is not True or not read.snapshot:
            return {}
        with self._repository.read(grant.principal, grant.ref.case_id) as tx:
            records = tx.journal.entries("assessment")
        if self._current(grant.principal, grant.ref.case_id) != grant:
            raise _hidden()
        current = records and self._same_source(records[-1], grant)
        return {"saved_version": len(records), "saved_choice": records[-1]["choice"] if current else None}

    @staticmethod
    def _same_source(record: dict, grant: AssessmentGrant) -> bool:
        return record["ref"] == json.loads(json.dumps(asdict(grant.ref), default=str))

    @staticmethod
    def _basis(grant: AssessmentGrant) -> str:
        return sha256(json.dumps(asdict(grant.ref), sort_keys=True, default=str).encode()).hexdigest()

    def reliance(self, actor: Principal, case_id: UUID) -> tuple[Reliance, str | None]:
        """What a new quote for this case may rest on, with the identity of the assessed need and source.

        "changed" means the saved assessment has to be made again first. "need_only" means that is
        impossible with today's source or purpose, so only the recorded need and the approved plan count.
        """
        if self._repository is None:
            return "none", None
        with self._repository.read(actor, case_id) as tx:
            records = tx.journal.entries("assessment")
        if not records:
            return "none", None
        try:
            grant = self._current(actor, case_id)
            if self._same_source(records[-1], grant):
                return "current", self._basis(grant)
            usable = self.read(actor, case_id, expected_revision=grant.revision).result is not None
        except PlatformError as exc:
            if exc.status not in (403, 404):
                raise
            usable = False
        return ("changed" if usable else "need_only"), None

    def holds(self, actor: Principal, case_id: UUID, basis: str) -> bool:
        """The need and source an earlier version rested on are still the current ones."""
        try:
            return self._basis(self._current(actor, case_id)) == basis
        except PlatformError as exc:
            if exc.status not in (403, 404):
                raise
            return False

    def save(self, actor, case_id, revision, key, version, choice, authenticate, correlation):
        if not isinstance(key, str) or not IDEMPOTENCY_PATTERN.fullmatch(key):
            raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
        if choice not in ("original", "proposal", "trial") or type(version) is not int or not 0 <= version < 2**31:
            raise PlatformError(422, "INVALID_ASSESSMENT_CHOICE")
        if self._repository is None:
            raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")

        def apply(tx):
            read = self.read(actor, case_id, expected_revision=revision)
            if read.grant.save_allowed is not True or authenticate() != actor:
                raise PlatformError(403, "ASSESSMENT_ACCESS_DENIED")
            if read.snapshot is None:
                raise PlatformError(409, "ASSESSMENT_SOURCE_REQUIRED")
            document = json.loads(json.dumps(asdict(read.snapshot), default=str))
            document.update(choice=choice, revision=revision)
            return tx.journal.append("assessment", key, version, document, self._clock(), correlation)

        return self._repository.write(actor, case_id, apply)

    def _evaluate(self, grant: AssessmentGrant, snapshot: AssessmentSnapshot) -> Assessment:
        ref = grant.ref
        if (type(snapshot) is not AssessmentSnapshot or type(snapshot.ref) is not SourceRef
                or type(snapshot.evidence) is not Evidence):
            raise PlatformError(503, "INVALID_ASSESSMENT_SOURCE")
        actual = snapshot.ref
        if (actual.tenant_id != ref.tenant_id or actual.case_id != ref.case_id
                or actual.customer_id != ref.customer_id):
            raise _hidden()
        try:
            if actual != ref or snapshot.evidence.as_of.astimezone(UTC) != ref.as_of:
                raise _stale()
            if snapshot.evidence.purpose != "commercial_assessment":
                if (snapshot.evidence.purpose == "other" and self._disclose(grant)
                        and grant.owner_actor_id == grant.principal.actor_id):
                    raise PlatformError(403, "ASSESSMENT_PURPOSE_RESTRICTED")
                raise _hidden()
            return assess(original=snapshot.original, proposal=snapshot.proposal,
                          evidence=snapshot.evidence, policy_version=snapshot.policy_version)
        except (ArithmeticError, TypeError, ValueError):
            raise PlatformError(503, "INVALID_ASSESSMENT_SOURCE") from None
