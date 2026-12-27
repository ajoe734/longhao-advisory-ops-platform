"""Read-only UC-20 adapter over the published M14 audit event reader."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from itertools import islice
from typing import Iterator
from uuid import UUID

import yaml
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.contracts import ROOT
from longhao_platform.types import PlatformError, Principal, utc_now
from modules.finance_control.domain import ActorContext, DomainError

from .population import approved_scope, digest, verify_population

AUDITOR = frozenset({"internal_auditor"})
OWNER = frozenset({"control_remediation_owner"})
_UNITS = {"audit-finance-owner": "finance", "audit-service-owner": "customer_service"}
_SAFE_FIELDS = ("id", "aggregate_type", "aggregate_id", "occurred_at", "action", "outcome", "classification")
_SNAPSHOT_FIELDS = (*_SAFE_FIELDS, "actor_id", "correlation_id", "evidence_asset_ids", "before_sha256", "after_sha256")


def directory(actor: Principal, *, owners: bool) -> list[dict]:
    from longhao_platform.synthetic_identities import PERSONAS, SYNTHETIC_TENANT_ID

    if actor.tenant_id != SYNTHETIC_TENANT_ID:
        return []
    candidates = OWNER if owners else AUDITOR
    return [
        {"id": str(persona.id), "label": persona.label, "responsible_unit": _UNITS.get(persona.key)}
        for persona in PERSONAS if candidates <= persona.roles and str(persona.id) != str(actor.actor_id)
        and ("platform_admin" not in persona.roles)
    ]


def wire_time(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat().replace("+00:00", "Z")


def _in_scope(row: dict, record: dict, actor: Principal, occurred_utc: datetime) -> bool:
    return (
        row["tenant_id"] == str(actor.tenant_id)
        and any(row["aggregate_type"] == scoped["aggregate_type"] and row["aggregate_id"] == scoped["aggregate_id"]
                for scoped in record["scopes"])
        and record["period_start"] <= occurred_utc.date().isoformat() < record["period_end"]
    )


def _is_read(action: str) -> bool:
    verb = action.rsplit(".", 1)[-1].split("_", 1)[0]
    return verb in {"get", "list", "read", "view", "query", "search", "download"}


@dataclass(frozen=True)
class _Recheck:
    reviewer_id: str
    submitted: datetime
    as_of: datetime
    sources: tuple[dict, ...]
    gap_subjects: frozenset[tuple[str, str]]
    originals: frozenset[str]

    def matches(self, row: dict, occurred: datetime) -> bool:
        if occurred <= self.submitted or row["id"] in self.originals:
            return False
        reading = _is_read(row["action"])
        actor = row["actor_id"]
        if (actor and actor.lower() == self.reviewer_id) or (reading and not actor):
            return False
        if self.gap_subjects:
            # Without a sampled operation there is no basis for matching a new case.
            return not reading and (row["aggregate_type"], row["aggregate_id"]) in self.gap_subjects
        for source in self.sources:
            if source["aggregate_type"] != row["aggregate_type"]:
                continue
            if reading != _is_read(source["action"]) or (reading and source["action"] != row["action"]):
                continue
            if source["aggregate_id"] == row["aggregate_id"]:
                return True
            # A new case must repeat the sampled operation. Never extend an
            # in-plan restricted grant to another subject.
            if (source["classification"] == row["classification"] == "internal"
                    and source["action"] == row["action"]):
                return True
        return False


@lru_cache(maxsize=1)
def _components() -> dict:
    return yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))["components"]


@lru_cache(maxsize=8)
def audit_schema(name: str) -> Draft202012Validator:
    components = _components()
    if name == "AuditEventPage":
        # Only the provider's event time may carry an offset. Detach the
        # shared YAML timestamp alias so audit metadata stays UTC-only.
        components = deepcopy(components)
        fields = components["schemas"]["AuditEvent"]["properties"]
        stamp = fields["occurred_at"]
        fields["occurred_at"] = {
            **stamp,
            "pattern": stamp["pattern"].replace("Z$", r"(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$"),
        }
    return Draft202012Validator(
        {"$ref": f"#/components/schemas/{name}", "components": components},
        format_checker=FormatChecker(),
    )


def _invalid_page() -> PlatformError:
    return PlatformError(409, "AUDIT_POPULATION_INVALID_PAGE")


def _context(actor: Principal, *, allow_restricted: bool = False) -> ActorContext:
    roles = actor.roles | {"compliance_supervisor"} if allow_restricted else actor.roles
    purpose = "internal_audit_restricted" if allow_restricted else "internal_audit"
    return ActorContext(str(actor.tenant_id), str(actor.actor_id), roles, purpose=purpose)


def _restricted_granted(plan: dict, actor: Principal) -> bool:
    from .access_request import restricted_granted

    return restricted_granted(plan, actor)


class M14AuditEvidence:
    def __init__(self, world=None, *, source=None):
        self.service = world.service("M14", "service") if world else source

    def _page(self, actor: Principal, cursor: str | None, limit: int, as_of: datetime, correlation_id: str,
              *, allow_restricted: bool = False) -> dict:
        if self.service is None:
            raise PlatformError(503, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=True)
        try:
            result = self.service.list_audit_events(
                _context(actor, allow_restricted=allow_restricted),
                cursor=cursor, limit=limit, as_of=as_of, correlation_id=correlation_id,
            )
            # Only a successful list_audit_events receipt authorizes use of its body.
            status = getattr(result, "status", None)
            if not isinstance(status, int) or (status != 200 and not 400 <= status < 600):
                raise _invalid_page()
            if status != 200:
                raise PlatformError(
                    status if status < 500 else 503, "AUDIT_EVIDENCE_UNAVAILABLE",
                    retryable=status == 429 or status >= 500,
                )
            batch = getattr(result, "data", None)
            if not audit_schema("AuditEventPage").is_valid(batch):
                raise _invalid_page()
            return batch
        except DomainError as error:
            raise PlatformError(error.status, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=error.retryable) from error
        except OSError as error:
            raise PlatformError(503, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=True) from error

    def _rows(self, actor: Principal, plan: dict, cursor: str | None, correlation_id: str,
              *, limitations: set[str] | None = None,
              recheck: _Recheck | None = None) -> Iterator[dict]:
        approved_scope(plan)
        as_of = recheck.as_of if recheck else datetime.fromisoformat(plan["approval"]["at"])
        allow_restricted = _restricted_granted(plan, actor)
        while True:
            batch = self._page(actor, cursor, 200, as_of, correlation_id, allow_restricted=allow_restricted)
            rows = batch["items"]
            next_cursor = batch["next_cursor"]
            if datetime.fromisoformat(batch["as_of"]) != as_of:
                raise _invalid_page()
            previous = cursor
            visible = []
            for row in rows:
                # M14's UUID cursor is exclusive. Check progress before filtering
                # so even a loop through entirely hidden rows terminates.
                identifier = row["id"]
                if str(UUID(identifier)) != identifier or (previous is not None and identifier <= previous):
                    raise _invalid_page()
                try:
                    occurred_utc = datetime.fromisoformat(row["occurred_at"]).astimezone(UTC)
                except (ValueError, OverflowError) as error:
                    raise _invalid_page() from error
                if occurred_utc > as_of or type(row["version"]) is not int:
                    raise _invalid_page()
                previous = identifier
                if row["tenant_id"] != str(actor.tenant_id):
                    continue
                if recheck:
                    if not recheck.matches(row, occurred_utc):
                        continue
                elif not _in_scope(row, plan, actor, occurred_utc):
                    continue
                restricted = row["classification"] == "aml_restricted"
                if row["action"] != "restricted" and (row["classification"] == "internal"
                                                     or (restricted and allow_restricted)):
                    visible.append(row)
                elif limitations is not None and restricted:
                    limitations.add("restricted_aml")
            if next_cursor is not None and (not rows or next_cursor != previous):
                raise _invalid_page()
            for row in visible:
                if not row["action"]:
                    raise _invalid_page()
                yield row
            if next_cursor is None:
                return
            cursor = next_cursor

    @staticmethod
    def _recheck_scope(actor: Principal, plan: dict, finding: dict) -> _Recheck:
        latest = finding["submissions"][-1]
        submitted = datetime.fromisoformat(latest["at"])
        now = utc_now()
        start, end = latest.get("control_period_start"), latest.get("control_period_end")
        if not (start and end and finding["created_at"][:10] <= start <= end <= latest["at"][:10]):
            raise PlatformError(409, "AUDIT_OPERATING_PROOF_REQUIRED", "請退回補正缺失建立後的實際控制運作期間。")
        paper = next(item for item in plan["workpapers"] if item["id"] == finding["workpaper_id"])
        sources = tuple(item["source"] for item in plan["samples"] if item["id"] in paper["sample_ids"])
        gap = not paper["sample_ids"] and paper.get("missing_evidence")
        subjects = frozenset((s["aggregate_type"], s["aggregate_id"]) for s in plan["scopes"] if gap)
        originals = frozenset(key for item in plan["samples"] for key in (item["id"], item["source"]["id"]))
        return _Recheck(str(actor.actor_id), submitted, now, sources, subjects, originals)

    def recheck(self, actor: Principal, plan: dict, finding: dict, ids: list[str], correlation_id: str) -> list[dict]:
        """Capture fresh M14 originals under the independent reviewer's own access."""
        scope = self._recheck_scope(actor, plan, finding)
        snapshots = {}
        for row in self._rows(actor, plan, None, correlation_id, recheck=scope):
            if row["id"] not in ids:
                continue
            snapshot = {field: row[field] for field in _SNAPSHOT_FIELDS}
            snapshots[row["id"]] = {"snapshot": snapshot, "source_sha256": digest(snapshot),
                                    "captured_at": wire_time(scope.as_of), "captured_by": str(actor.actor_id)}
        if set(ids) != snapshots.keys():
            raise PlatformError(422, "AUDIT_INVALID_REQUEST", "請選取最新改善提交後至複查時點的事件，排除複查員本人產生的事件。無樣本缺件底稿只接受核定主體的非讀取事件。有樣本時限原主體或同類型、同動作的內部新案件。讀取樣本只接受可識別的他人同動作讀取，寫入樣本只接受非讀取事件。")
        return [snapshots[key] for key in ids]

    def page(self, actor: Principal, plan: dict, cursor: str | None, limit: int, correlation_id: str,
             *, restricted_review: dict | None = None) -> dict:
        if restricted_review is None:
            rows = self._rows(actor, plan, cursor, correlation_id)
        else:
            if not _restricted_granted(plan, actor):
                raise PlatformError(409, "AUDIT_RESTRICTED_ACCESS_REQUIRED")
            scope = self._recheck_scope(actor, plan, restricted_review)
            candidates = self._rows(actor, plan, cursor, correlation_id, recheck=scope)
            rows = (row for row in candidates if row["classification"] == "aml_restricted")
        visible = list(islice(rows, limit + 1))
        # A continuation token references only a row the caller is allowed to see.
        return {
            "items": [{field: row[field] for field in _SAFE_FIELDS} for row in visible[:limit]],
            "next_cursor": visible[limit - 1]["id"] if len(visible) > limit else None,
        }

    def require_source_access(self, actor: Principal, plan: dict, snapshot: dict, correlation_id: str) -> None:
        """Recheck visibility of the original event and subject without recapturing its contents."""
        for row in self._rows(actor, plan, None, correlation_id):
            if row["id"] < snapshot["id"]:
                continue
            if all(row[key] == snapshot[key] for key in ("id", "aggregate_type", "aggregate_id")):
                return
            # M14 orders by event UUID. A later event cannot authorize a missing original.
            break
        raise PlatformError(404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")

    def capture(self, actor: Principal, plan: dict, source_id: UUID | None, correlation_id: str) -> tuple[dict | None, dict | None]:
        """Scan to the terminal page even if the requested original is on page one."""
        manifest = []
        covered = set()
        original = None
        limitations = set()
        for row in self._rows(actor, plan, None, correlation_id, limitations=limitations):
            snapshot = {field: row[field] for field in _SNAPSHOT_FIELDS}
            manifest.append({
                "id": row["id"], "version": row["version"], "outcome": row["outcome"],
                "source_sha256": digest(snapshot),
            })
            covered.add((row["aggregate_type"], row["aggregate_id"]))
            if row["id"] == str(source_id):
                original = deepcopy(snapshot)
        if source_id is not None and original is None:
            raise PlatformError(404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")

        if limitations:
            raise PlatformError(409, "AUDIT_RESTRICTED_ACCESS_REQUIRED")

        # The v4 reader has no authoritative all-outcome declaration. Its originals
        # remain readable, but a page, total_estimate or local digest cannot attest them.
        declare = getattr(self.service, "audit_population_manifest", None)
        if declare is None:
            return original, None
        allow_restricted = _restricted_granted(plan, actor)
        try:
            proof = declare(
                _context(actor, allow_restricted=allow_restricted), scope=deepcopy(approved_scope(plan)),
                as_of=datetime.fromisoformat(plan["approval"]["at"]), correlation_id=correlation_id,
            )
        except DomainError as error:
            raise PlatformError(error.status, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=error.retryable) from error
        except OSError as error:
            raise PlatformError(503, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=True) from error
        return original, verify_population(plan, manifest, covered, proof)
