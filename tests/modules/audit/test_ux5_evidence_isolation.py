"""UC-20 source pages and immutable sample reads through the composed HTTP app."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import utc_now
from qa.test_ux_v4_audit import (
    LEAD, OWNER, REVIEWER, approve_plan, checked, denied, get, identity, internal_asset,
    plan_body, platform, post, schemas, source_event,
)
from tests.modules.audit.test_ux5_population_lock import synthetic_control_population


def synthetic_event_population(client, draft, target, scoped_rows):
    """Extend the fully authorized scope of any aggregate type with a synthetic failure on the last page."""
    from modules.audit.evidence import _SNAPSHOT_FIELDS
    from modules.audit.population import digest, select
    from modules.audit.service import APPROVE

    runtime = client.app.state.runtime
    assert runtime.config.synthetic_providers and runtime.config.environment in {"test", "development"}
    scope = {key: deepcopy(draft[key]) for key in ("period_start", "period_end", "scopes")}
    scope_hash = digest(scope)
    failure = dict(target, id=str(UUID(int=2**128 - 1)), outcome="failed", action="m14.synthetic_failure")
    ledger = sorted([*scoped_rows, failure], key=lambda row: row["id"])
    manifest = [{
        "id": row["id"], "version": row["version"], "outcome": row["outcome"],
        "source_sha256": digest({key: row[key] for key in _SNAPSHOT_FIELDS}),
    } for row in ledger]
    policy = {"method": "sha256-rank-v1", "seed": "synthetic-event-0", "size": 1}
    snapshot = {"manifest": manifest, "manifest_sha256": digest(manifest)}
    for index in range(256):
        policy["seed"] = f"synthetic-event-{index}"
        if select(snapshot, policy) == [target["id"]]:
            break
    else:
        pytest.fail(f"No sampling seed for target {target['id']}")

    audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    read = audit.evidence.service.list_audit_events

    def declare(context, *, scope, as_of, correlation_id):
        assert context.purpose == "internal_audit_restricted"
        assert digest(scope) == scope_hash
        return {
            "source_version": "synthetic-event-v1", "tenant_id": context.tenant_id, "scope_sha256": scope_hash,
            "as_of": as_of.isoformat().replace("+00:00", "Z"), "complete": True,
            "outcomes": ["denied", "failed", "success"], "count": len(manifest),
            "manifest_sha256": snapshot["manifest_sha256"],
        }

    def page(context, *, cursor, limit, as_of, correlation_id):
        result = read(context, cursor=cursor, limit=limit, as_of=as_of, correlation_id=correlation_id)
        data = result.data
        if result.status == 200 and data["next_cursor"] is None and cursor != failure["id"]:
            if data["items"]:
                return replace(result, data={**data, "next_cursor": data["items"][-1]["id"]})
            return replace(result, data={**data, "items": [deepcopy(failure)], "total_estimate": None})
        return result

    provider = SimpleNamespace(list_audit_events=page, audit_population_manifest=declare)

    @contextmanager
    def manager():
        with patch.object(audit.evidence, "service", provider), patch.object(audit, "sampling_policy", policy):
            yield target

    return manager()


def multi_subject_population(client, scope, rows):
    """Add one synthetic failed event per approved subject so G12 accepts sampling."""
    from contextlib import contextmanager
    from copy import deepcopy
    from datetime import datetime
    from unittest.mock import patch
    from uuid import UUID
    from modules.audit.evidence import _SNAPSHOT_FIELDS, wire_time
    from modules.audit.population import digest
    from modules.audit.service import APPROVE

    runtime = client.app.state.runtime
    audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    real = audit.evidence.service
    extras = [
        {**row, "id": str(UUID(int=2**128 - 10 + idx)), "outcome": "failed", "action": "m14.synthetic_failed"}
        for idx, row in enumerate(rows)
    ]

    class Provider:
        def list_audit_events(self, context, *, cursor=None, limit=50, as_of=None, correlation_id=None):
            page = real.list_audit_events(context, cursor=cursor, limit=limit, as_of=as_of, correlation_id=correlation_id)
            if page.data["next_cursor"] is not None:
                return page
            pending = [r for r in extras if (not cursor or r["id"] > cursor) and datetime.fromisoformat(r["occurred_at"]) <= as_of]
            room = max(0, limit - len(page.data["items"]))
            items = page.data["items"] + deepcopy(pending[:room])
            next_cursor = items[-1]["id"] if len(pending) > room else None
            return replace(page, data={**page.data, "items": items, "next_cursor": next_cursor})

        def audit_population_manifest(self, context, *, scope, as_of, correlation_id):
            combined = sorted(rows + extras, key=lambda r: r["id"])
            manifest = [
                {"id": r["id"], "version": r["version"], "outcome": r["outcome"],
                 "source_sha256": digest({k: r[k] for k in _SNAPSHOT_FIELDS})}
                for r in combined
            ]
            return {
                "source_version": "synthetic-multi-v1", "tenant_id": context.tenant_id,
                "scope_sha256": digest(scope), "as_of": wire_time(as_of),
                "complete": True, "outcomes": ["denied", "failed", "success"],
                "count": len(manifest), "manifest_sha256": digest(manifest),
            }

    @contextmanager
    def manager():
        with patch.object(audit.evidence, "service", Provider()), patch.object(
            audit, "sampling_policy", {"method": "sha256-rank-v1", "seed": "multi-seed", "size": len(rows)},
        ):
            # Select all provided rows so capturing only the first leaves sampling pending.
            from modules.audit import service as audit_service
            with patch.object(audit_service, "select", lambda snapshot, policy: [r["id"] for r in rows]):
                yield

    return manager()


def business_outboxes(runtime):
    # M14 records audit access separately from business events.
    finance = existing_world(runtime).service("M14", "service")
    return runtime.store.outbox(), finance.repository.read(lambda state: state.outbox)


def capture(client, path, approved, source, schemas, actor=LEAD):
    body = {"source_event_id": source["id"], "selection_reason": "合成核對原件", "collection_minutes": 8}
    result = checked(post(client, path + "/samples", body, actor, version=approved["version"]),
                     201, schemas, "AuditPlanDetail")
    sample, = result["samples"]
    assert sample["source"]["id"] == source["id"]
    assert "snapshot" not in sample
    return result, sample


def check_original(snapshot, sample, original):
    fields = (
        "id", "aggregate_type", "aggregate_id", "occurred_at", "action", "outcome", "classification",
        "actor_id", "correlation_id", "evidence_asset_ids", "before_sha256", "after_sha256",
    )
    expected = {key: original[key] for key in fields}
    canonical = json.dumps(expected, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    assert snapshot["source_sha256"] == sample["source_sha256"] == hashlib.sha256(canonical).hexdigest()
    assert snapshot == {**expected, "source_sha256": sample["source_sha256"], "captured_at": sample["captured_at"]}


def test_assigned_readers_can_repeat_only_the_approved_page_and_original(platform, schemas):
    client, runtime = platform
    first, second = source_event(client), source_event(client)
    scope = plan_body(client, first)
    scope["scopes"].extend(plan_body(client, second)["scopes"])
    with multi_subject_population(client, scope, [first, second]):
        path, approved = approve_plan(client, scope, LEAD, schemas)
        _, sample = capture(client, path, approved, first, schemas)
    other, _ = approve_plan(client, plan_body(client, second), LEAD, schemas)
    suffix = f"/samples/{sample['id']}/evidence"
    before = business_outboxes(runtime)
    assert any(event.event_type == "audit.plan_changed" for event in before[0])

    def page(actor, **params):
        return checked(get(client, path + "/source-events", actor, limit=1, **params),
                       200, schemas, "AuditScopedSourceList")

    initial = page(LEAD)
    cursor = initial["next_cursor"]
    assert cursor and cursor == initial["items"][0]["id"]
    continuation = page(LEAD, cursor=cursor)
    assert continuation["next_cursor"] is None
    rows = initial["items"] + continuation["items"]
    assert {row["id"] for row in rows} == {first["id"], second["id"]}
    assert all("evidence_asset_ids" not in row and "correlation_id" not in row for row in rows)
    for actor in (REVIEWER, LEAD):
        assert page(actor, cursor=cursor) == continuation
        assert page(actor) == initial
        detail = checked(get(client, path, actor), 200, schemas, "AuditPlanDetail")
        assert ("sample_audit_evidence" in detail["allowed_actions"]) == (actor == LEAD)
        denied(get(client, other + suffix, actor), 404, "AUDIT_SAMPLE_NOT_FOUND")
        original = checked(get(client, path + suffix, actor), 200, schemas, "AuditSourceSnapshot")
        check_original(original, sample, first)
    assert business_outboxes(runtime) == before


def test_remediation_assignment_does_not_authorize_sources_or_snapshots(platform, schemas):
    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source)
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        path, approved = approve_plan(client, draft, LEAD, schemas)
        sampled, sample = capture(client, path, approved, chosen, schemas)
    paper = {"title": "合成抽樣底稿", "procedure": "核對原件", "conclusion": "待改善", "sample_ids": [sample["id"]]}
    documented = checked(post(client, path + "/workpapers", paper, version=sampled["version"]),
                         201, schemas, "AuditPlanDetail")
    finding = {
        "title": "合成改善項目", "description": "請提交改善說明", "severity": "medium",
        "due_on": (utc_now().date() + timedelta(days=7)).isoformat(),
        "workpaper_id": documented["workpapers"][0]["id"],
        "responsible_unit": "finance", "owner_id": identity(client, OWNER),
    }
    assigned = checked(post(client, path + "/findings", finding, version=documented["version"]),
                       201, schemas, "AuditPlanDetail")
    evidence = f"{path}/samples/{sample['id']}/evidence"
    before = business_outboxes(runtime)
    original = checked(get(client, evidence, LEAD), 200, schemas, "AuditSourceSnapshot")
    check_original(original, sample, source)
    workspace = checked(get(client, "/workspace", OWNER), 200, schemas, "AuditWorkspace")
    assignment, = workspace["assignments"]
    assert assignment["id"] == assigned["findings"][0]["id"]
    assert not workspace["plans"] and "workpaper_id" not in assignment
    private = (source["id"], sample["id"], sample["source_sha256"], *source["evidence_asset_ids"])
    assert all(value not in json.dumps(workspace) for value in private)
    for actor, status, code in (
        (OWNER, 403, "AUTHORIZATION_DENIED"),
        ("outside-tenant", 404, "AUDIT_PLAN_NOT_FOUND"),
        ("platform-admin", 404, "AUDIT_PLAN_NOT_FOUND"),
    ):
        for resource in (path + "/source-events", evidence):
            response = get(client, resource, actor)
            denied(response, status, code)
            assert all(value not in response.text for value in private)
    assert checked(get(client, evidence, REVIEWER), 200, schemas, "AuditSourceSnapshot") == original
    assert business_outboxes(runtime) == before


def grant_sample_access(client, path, actor, version):
    requested = checked(post(client, path + "/access-requests", {
        "purpose": "internal_audit", "scope": "restricted_aml", "reason": "核對受限母體",
    }, actor, version=version), 201, None)
    route = path + "/access-requests/" + requested["access_requests"][0]["id"] + "/decision"
    return checked(post(client, route, {"decision": "approve", "note": "獨立核准"},
                        "compliance-supervisor", version=version + 1), 200, None)


def test_restricted_sibling_is_neither_listed_nor_a_sample_even_for_dual_role(platform, schemas):
    client, runtime = platform
    actor = "dual-auditor"
    export = checked(post(client, "/evidence-exports", {
        "scope": "customer", "subject_id": str(uuid4()), "purpose": "internal_audit",
        "include_restricted_aml": True, "approval_record_id": internal_asset(client, actor),
        "expires_at": (utc_now() + timedelta(days=1)).isoformat(),
    }, actor), 202, schemas)
    assert get(client, f"/evidence-exports/{export['id']}", actor).status_code == 200
    events = checked(get(client, "/events", actor, limit=200), 200, schemas)["items"]
    siblings = [row for row in events if row["aggregate_id"] == export["id"]]
    internal = next(row for row in siblings if row["classification"] == "internal")
    restricted = next(row for row in siblings if row["classification"] == "aml_restricted")
    scoped_rows = siblings
    draft = plan_body(client, internal)
    with synthetic_event_population(client, draft, internal, scoped_rows) as chosen:
        path, approved = approve_plan(client, draft, actor, schemas)
        denied(post(client, path + "/samples", {
            "source_event_id": restricted["id"], "selection_reason": "分級邊界", "collection_minutes": 8,
        }, actor, version=approved["version"]), 404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")
        for reader in (actor, REVIEWER):
            visible = get(client, path + "/source-events", reader).json()["items"]
            assert {row["id"] for row in visible} == {internal["id"], str(UUID(int=2**128 - 1))}
            assert restricted["id"] not in json.dumps(visible)
        denied(post(client, path + "/samples", {
            "source_event_id": chosen["id"], "selection_reason": "母體不全", "collection_minutes": 8,
        }, actor, version=approved["version"]), 409, "AUDIT_RESTRICTED_ACCESS_REQUIRED")
        authorized = grant_sample_access(client, path, actor, approved["version"])
        _, sample = capture(client, path, authorized, chosen, schemas, actor)
    before = business_outboxes(runtime)
    for reader in (actor, REVIEWER):
        rows = checked(get(client, path + "/source-events", reader, limit=200), 200, schemas, "AuditScopedSourceList")
        assert sample["source"] in rows["items"]
        assert restricted["id"] in {row["id"] for row in rows["items"]}
        denied(get(client, f"{path}/samples/{restricted['id']}/evidence", reader), 404, "AUDIT_SAMPLE_NOT_FOUND")
        original = checked(get(client, f"{path}/samples/{sample['id']}/evidence", reader),
                           200, schemas, "AuditSourceSnapshot")
        check_original(original, sample, internal)
        assert restricted["id"] not in json.dumps(original)
    assert business_outboxes(runtime) == before
