"""M03 callback store. Each transaction owns its connection and one tenant."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import datetime
import json
from typing import Callable, Protocol

from longhao_platform.types import PlatformError
from modules.matching.domain import Listing, Offer, Profile
from modules.matching.overdue_notice import OverdueNotice
from modules.matching.rules import Candidate, Decision
from modules.matching.service import Handoff, Judgement, Run, Workspace

from . import domain
from .automation import FieldExtractionSuggestion, OcrExtractionReview, OcrExtractionRun
from .repository import StoreState, T


class ProtectionPort(Protocol):
    """Authenticated protection supplied by the host. Bind tenant AND purpose."""

    is_fake: bool

    def seal(self, tenant: str, purpose: str, plaintext: bytes) -> tuple[str, bytes]: ...
    def unseal(self, tenant: str, purpose: str, key_ref: str, ciphertext: bytes) -> bytes: ...


# A closed v1 vocabulary. No Python object deserialization or class lookup from input.
_COLLECTIONS = {
    "submissions": domain.KycSubmission,
    "documents": domain.SubmissionDocument,
    "assessments": domain.SuitabilityAssessment,
    "refresh_cases": domain.RefreshCase,
    "signed_applications": domain.SignedApplicationProjection,
    "audit_events": domain.AuditEvent,
    "outbox": domain.OutboxEvent,
    "inbox": domain.InboxReceipt,
    "idempotency": domain.IdempotencyReceipt,
    "matching_workspaces": Workspace,
    "automation_runs": OcrExtractionRun,
    "automation_reviews": OcrExtractionReview,
    "suitability_overrides": dict,
}
_RECORDS = {cls.__name__: cls for cls in (
    *_COLLECTIONS.values(), FieldExtractionSuggestion, Run, Decision, Candidate, Listing, Offer, Profile, Handoff, Judgement, OverdueNotice,
) if cls is not dict}
_ERRORS = {cls.__name__: cls for cls in (
    domain.DomainError, domain.ValidationError, domain.UnauthorizedError, domain.ForbiddenError,
    domain.NotFoundError, domain.ConflictError, domain.StaleVersionError, domain.PreconditionRequiredError,
    domain.DependencyUnavailableError,
)}


# Fields added after v1 was released, with the value older revisions stand for. The value itself is
# never written, so an older revision still re-encodes to its exact original bytes.
_ADDED = {
    "SuitabilityAssessment": {
        "investment_horizon_months": None, "liquidity_need": None, "preferred_risk": None, "risk_tolerance": None,
        "service_decisions": None, "reassessment_due_services": frozenset(),
    },
    "Decision": {"profile": None},
    "Listing": {"min_horizon_months": None, "liquidity_needs": None},
    "Workspace": {"judgements": [], "overdue_notices": []},
}


def _require(condition):
    if not condition:
        raise PlatformError(503, "M03_PERSISTENCE_INCONSISTENT")


def _pack(value):
    if value is None or type(value) in (str, int, bool, float):
        return value
    if isinstance(value, datetime):
        _require(value.utcoffset() is not None)
        return {"time": value.isoformat(timespec="microseconds")}
    if isinstance(value, tuple):
        return {"tuple": [_pack(item) for item in value]}
    if isinstance(value, frozenset):
        return {"frozenset": [_pack(item) for item in sorted(value)]}
    if isinstance(value, list):
        return [_pack(item) for item in value]
    if isinstance(value, dict):
        # Even a literal answer named "time" or "tuple" stays ordinary business data.
        return {"pairs": [[_pack(key), _pack(item)] for key, item in value.items()]}
    tag = type(value).__name__
    if _ERRORS.get(tag) is type(value):
        return {tag: {key: getattr(value, key) for key in ("detail", "code", "current_version", "field_name")}}
    _require(_RECORDS.get(tag) is type(value))
    added = _ADDED.get(tag, {})
    return {tag: {f.name: _pack(getattr(value, f.name)) for f in fields(value)
                  if f.name not in added or getattr(value, f.name) != added[f.name]}}


def _unpack(value):
    if isinstance(value, list):
        return [_unpack(item) for item in value]
    if not isinstance(value, dict):
        return value
    _require(len(value) == 1)
    tag, data = next(iter(value.items()))
    if tag == "time":
        stamp = datetime.fromisoformat(data)
        _require(stamp.utcoffset() is not None)
        return stamp
    if tag == "tuple":
        return tuple(_unpack(item) for item in data)
    if tag == "frozenset":
        return frozenset(_unpack(item) for item in data)
    if tag == "pairs":
        result = {_unpack(key): _unpack(item) for key, item in data}
        _require(len(result) == len(data))
        return result
    if tag in _ERRORS:
        return _ERRORS[tag](**data)
    cls = _RECORDS.get(tag)
    _require(cls is not None)
    names = {f.name for f in fields(cls)}
    _require(set(data) <= names and names - set(data) <= _ADDED.get(tag, {}).keys())
    return cls(**{key: _unpack(item) for key, item in data.items()})


def _validate(tenant, name, key, row):
    _require(type(row) is _COLLECTIONS[name])
    _require(isinstance(key, tuple) and all(isinstance(part, str) for part in key)
             and len(key) == (4 if name in {"idempotency", "inbox"} else 2) and key[0] == tenant)
    if name == "matching_workspaces":
        _require(all(run.version == i for i, run in enumerate(row.runs, 1)))
        _require(row.pending_handoff is None or row.pending_handoff in row.handoffs)
        _require(row.closed_handoffs.keys() <= row.handoffs.keys())
        _require(all(1 <= item.evaluation_version <= len(row.runs) for item in row.judgements))
        _require(all(1 <= item.evaluation_version <= len(row.runs) for item in row.overdue_notices))
        for ref, handoff in row.handoffs.items():
            _require(ref == handoff.id and 1 <= handoff.run.version <= len(row.runs)
                     and row.runs[handoff.run.version - 1] == handoff.run
                     and set(handoff.portfolio_refs) <= handoff.run.decision.eligible.keys())
    elif name != "suitability_overrides":
        keys = {
            "idempotency": ("actor_id", "operation", "key"),
            "inbox": ("consumer", "producer", "event_id"),
            "outbox": ("event_id",),
            "signed_applications": ("application_id",),
        }.get(name, ("id",))
        _require(key == (row.tenant_id, *(getattr(row, f) for f in keys)))


def _encode(key, row):
    return json.dumps(_pack((key, row)), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _purpose(name, digest, revision):
    return f"m03:v1:{name}:{digest}:{revision}"


class PostgresRepository:
    is_fake = False

    def __init__(self, dsn: str, protection: ProtectionPort):
        if not isinstance(dsn, str) or not dsn.strip() or getattr(protection, "is_fake", None) is not False or not all(
            callable(getattr(protection, method, None)) for method in ("seal", "unseal")
        ):
            raise RuntimeError("M03 requires PostgreSQL and a trusted protection adapter")
        self._dsn = dsn
        self.protection = protection
        try:
            with self._connection() as db:
                db.execute("""SELECT tenant_id, collection, key_digest, revision, ordinal,
                                     format_version, key_ref, ciphertext FROM kyc.m03_state_revision LIMIT 0""")
        except PlatformError:
            raise RuntimeError("M03 PostgreSQL connection, role or schema unavailable") from None

    @contextmanager
    def _connection(self):
        import psycopg

        try:
            with psycopg.connect(self._dsn, connect_timeout=5) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                db.execute("SET LOCAL search_path = pg_catalog")
                db.execute("SET LOCAL lock_timeout = '10s'")
                db.execute("SET LOCAL ROLE longhao_m03")
                ok, = db.execute("""
                    SELECT relrowsecurity AND relforcerowsecurity AND row_security_active(oid)
                       AND has_table_privilege(oid, 'INSERT') AND has_table_privilege(oid, 'SELECT')
                       AND NOT has_table_privilege(oid, 'UPDATE,DELETE,TRUNCATE')
                       AND NOT pg_has_role(session_user, relowner, 'MEMBER')
                       AND NOT EXISTS (SELECT FROM pg_roles WHERE rolname IN (session_user, current_user)
                                       AND (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb))
                    FROM pg_class WHERE oid = 'kyc.m03_state_revision'::regclass
                """).fetchone()
                _require(ok)
                yield db
        except (psycopg.Error, OSError):
            # Never expose connection details, constraint values or database diagnostics.
            raise PlatformError(503, "M03_PERSISTENCE_UNAVAILABLE", retryable=True) from None

    def for_tenant(self, tenant_id: str | None) -> TenantRepository:
        tenant = domain.require_uuid(tenant_id, "tenant_id")
        return TenantRepository(self, tenant)


@dataclass(frozen=True)
class TenantRepository:
    """Pass this bound view to existing M03 consumers, OCR and queue workers."""

    repository: PostgresRepository
    tenant: str

    def read(self, callback: Callable[[StoreState], T]) -> T:
        return self._run(callback, write=False)

    def atomic(self, callback: Callable[[StoreState], T]) -> T:
        return self._run(callback, write=True)

    def _run(self, callback, *, write):
        with self.repository._connection() as db:
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            if write:
                # One writer per tenant, even on first use. The next statement sees
                # the winner's receipts and versions after a lock wait.
                db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("m03:" + self.tenant,))
            state, previous = self._load(db)
            result = callback(state)
            if write:
                self._append_changes(db, state, previous)
        return result

    def _load(self, db):
        state = StoreState()
        _require({f.name for f in fields(state)} == _COLLECTIONS.keys())
        previous = {}
        rows = db.execute("""
            SELECT collection, key_digest, revision, format_version, key_ref, ciphertext FROM (
                SELECT DISTINCT ON (collection, key_digest) *
                FROM kyc.m03_state_revision WHERE tenant_id = %s
                ORDER BY collection, key_digest, revision DESC
            ) latest ORDER BY ordinal
        """, (self.tenant,))
        for name, digest, revision, version, key_ref, ciphertext in rows:
            _require(version == 1 and name in _COLLECTIONS)
            try:
                raw = self.repository.protection.unseal(
                    self.tenant, _purpose(name, digest, revision), key_ref, ciphertext,
                )
                key, row = _unpack(json.loads(raw))
                _validate(self.tenant, name, key, row)
                _require(domain.canonical_hash(key) == digest and _encode(key, row) == raw)
            except Exception:
                raise PlatformError(503, "M03_PERSISTENCE_INCONSISTENT") from None
            if name == "audit_events":
                state.audit_events.append(row)
            else:
                getattr(state, name)[key] = row
            previous[name, digest] = (revision, raw)
        return state, previous

    def _append_changes(self, db, state, previous):
        seen = set()
        for name in _COLLECTIONS:
            items = (((event.tenant_id, event.id), event) for event in state.audit_events) if (
                name == "audit_events"
            ) else getattr(state, name).items()
            for key, row in items:
                _validate(self.tenant, name, key, row)
                digest = domain.canonical_hash(key)
                _require((name, digest) not in seen)
                seen.add((name, digest))
                revision, original = previous.pop((name, digest), (0, None))
                raw = _encode(key, row)
                if raw == original:
                    continue
                revision += 1
                try:
                    key_ref, ciphertext = self.repository.protection.seal(
                        self.tenant, _purpose(name, digest, revision), raw,
                    )
                    _require(isinstance(key_ref, str) and isinstance(ciphertext, bytes))
                except Exception:
                    raise PlatformError(503, "M03_PROTECTION_UNAVAILABLE", retryable=True) from None
                db.execute("""
                    INSERT INTO kyc.m03_state_revision
                        (tenant_id, collection, key_digest, revision, format_version, key_ref, ciphertext)
                    VALUES (%s, %s, %s, %s, 1, %s, %s)
                """, (self.tenant, name, digest, revision, key_ref, ciphertext))
        _require(not previous)  # no implicit deletes
