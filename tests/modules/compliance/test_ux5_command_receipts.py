"""Read-only verification of committed M14 compliance command receipts."""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import UUID, uuid4, uuid5

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import EventCatalog, PlatformConfig, ROOT
from longhao_platform.http import create_app
from longhao_platform.store import InMemoryAtomicStore, command_fingerprint
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from longhao_platform.types import Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal
from modules.compliance.http import SyntheticEvidencePort, _MATERIAL_NAMESPACE
from modules.compliance.service import (
    CREATE,
    DECIDE,
    MATERIAL,
    POLICY,
    POLICY_DECIDE,
    PROPOSE,
    REVISE,
    SUBMIT,
    USE,
    ComplianceService,
)
from qa.test_ux_v4_compliance import (
    AUDITOR,
    MARKETING,
    REVIEWER,
    SUPERVISOR,
    TestAuthenticator,
    asset,
    draft,
    platform,
    policy_assessment,
    problem,
    read,
    target,
    use,
    write,
)


def _auth(runtime: PlatformRuntime, marker: str) -> Principal:
    return runtime.authenticator.authenticate(
        type(
            "Req",
            (),
            {
                "method": "GET",
                "path": "/api/v1/compliance/materials",
                "headers": {"authorization": f"Bearer synthetic-{marker}"},
            },
        )()
    )


def _snapshot(store: InMemoryAtomicStore) -> dict[str, object]:
    with store._lock:
        return {
            "aggregates": copy.deepcopy(store._aggregates),
            "receipts": copy.deepcopy(store._receipts),
            "audits": copy.deepcopy(store._audits),
            "outbox": copy.deepcopy(store._outbox),
            "inbox": copy.deepcopy(store._inbox),
        }


def _assert_zero_delta(store: InMemoryAtomicStore, before: dict[str, object]) -> None:
    after = _snapshot(store)
    assert after == before


def _lookup_service(runtime: PlatformRuntime) -> ComplianceService:
    return ComplianceService(runtime, SyntheticEvidencePort(None), register_handlers=False)


class _MultiActorAuth(TestAuthenticator):
    """Adds second same-role actors in the synthetic tenant and an actor in another tenant."""

    def authenticate(self, request) -> Principal:
        marker = request.headers.get("authorization")
        if marker == "Bearer synthetic-marketing-2":
            return Principal(UUID(int=61), SYNTHETIC_TENANT_ID, "marketing-2", frozenset({"marketing"}))
        if marker == "Bearer synthetic-reviewer-2":
            return Principal(UUID(int=62), SYNTHETIC_TENANT_ID, "reviewer-2", frozenset({"compliance_reviewer"}))
        if marker == "Bearer synthetic-supervisor-2":
            return Principal(UUID(int=63), SYNTHETIC_TENANT_ID, "supervisor-2", frozenset({"compliance_supervisor"}))
        if marker == "Bearer synthetic-marketing-other-tenant":
            return Principal(UUID(int=64), UUID(int=65), "marketing-other", frozenset({"marketing"}))
        return super().authenticate(request)


@pytest.fixture
def multi_platform():
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test"),
        authenticator=_MultiActorAuth(),
    )
    with TestClient(create_app(runtime)) as client:
        yield client, runtime


def _commit_http(client, runtime, path, body, marker, *, version=None, key=None):
    key = key or f"ux5-rcpt:{uuid4()}"
    before = _snapshot(runtime.store)
    resp = write(client, path, body, marker, version=version, key=key)
    assert resp.status_code in (200, 201), resp.text
    after = _snapshot(runtime.store)
    assert len(after["audits"]) == len(before["audits"]) + 1
    assert len(after["outbox"]) == len(before["outbox"]) + 1
    assert len(after["receipts"]) == len(before["receipts"]) + 1
    return key, resp.json()


def test_compliance_receipt_lookup_reproduces_read_only_gap(platform):
    client, runtime = platform
    actor = _auth(runtime, MARKETING)
    payload = draft(client, "合成失聯重現初稿")
    committed_key = f"ux5-red:{uuid4()}"
    created = write(client, "/materials", payload, MARKETING, key=committed_key)
    assert created.status_code == 201
    material_id = uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{committed_key}")
    assert created.json()["id"] == str(material_id)

    service = _lookup_service(runtime)
    before = _snapshot(runtime.store)
    found = service.lookup_command_receipt(
        actor,
        operation=CREATE,
        aggregate_id=material_id,
        expected_version=0,
        idempotency_key=committed_key,
        payload=payload,
    )
    assert found["kind"] == "accepted"
    assert found["result"]["id"] == str(material_id)
    assert found["result"]["allowed_actions"] == []
    _assert_zero_delta(runtime.store, before)

    proof = dict(operation=CREATE, aggregate_id=material_id, expected_version=0,
                 idempotency_key=committed_key, payload=payload)
    for omitted in proof:
        partial = {name: value for name, value in proof.items() if name != omitted}
        assert service.lookup_command_receipt(actor, **partial) == {"kind": "unknown"}
        _assert_zero_delta(runtime.store, before)

    missed_key = f"ux5-red-miss:{uuid4()}"
    missed = service.lookup_command_receipt(
        actor,
        operation=CREATE,
        aggregate_id=uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{missed_key}"),
        expected_version=0,
        idempotency_key=missed_key,
        payload=payload,
    )
    assert missed == {"kind": "unknown"}
    _assert_zero_delta(runtime.store, before)


@pytest.fixture
def committed_commands(platform):
    client, runtime = platform
    service = _lookup_service(runtime)
    marketing = _auth(runtime, MARKETING)
    reviewer = _auth(runtime, REVIEWER)
    supervisor = _auth(runtime, SUPERVISOR)

    records: list[tuple[Principal, str, UUID, int, str, dict, dict]] = []

    # 1. CREATE
    create_payload = draft(client, "合成收據首版")
    create_key = f"ux5-create:{uuid4()}"
    create_id = uuid5(_MATERIAL_NAMESPACE, f"{marketing.tenant_id}:{marketing.actor_id}:{create_key}")
    before = _snapshot(runtime.store)
    assert service.lookup_command_receipt(
        marketing, operation=CREATE, aggregate_id=create_id,
        expected_version=0, idempotency_key=create_key, payload=create_payload,
    ) == {"kind": "unknown"}
    _assert_zero_delta(runtime.store, before)

    _, created = _commit_http(client, runtime, "/materials", create_payload, MARKETING, key=create_key)
    assert created["id"] == str(create_id)
    records.append((marketing, CREATE, create_id, 0, create_key, create_payload, created))
    path = f"/materials/{create_id}"

    # 2. REVISE
    revise_payload = {**draft(client, "合成收據補正版"), "channel": "website"}
    revise_key, revised = _commit_http(client, runtime, f"{path}/versions", revise_payload, MARKETING, version=1)
    records.append((marketing, REVISE, create_id, 1, revise_key, revise_payload, revised))
    row2 = revised["versions"][1]

    # 3. SUBMIT
    submit_payload = target(row2)
    submit_key, submitted = _commit_http(client, runtime, f"{path}/submissions", submit_payload, MARKETING, version=2)
    records.append((marketing, SUBMIT, create_id, 2, submit_key, submit_payload, submitted))

    # 4a. DECIDE (return)
    return_payload = {
        **target(row2), "decision": "return", "reason": "合成退修意見",
        "evidence_asset_id": asset(client, "合成退修證據", REVIEWER)["asset_id"],
    }
    return_key, returned = _commit_http(client, runtime, f"{path}/decisions", return_payload, REVIEWER, version=3)
    records.append((reviewer, DECIDE, create_id, 3, return_key, return_payload, returned))

    # Revise + Submit v3 to approve and use, then withdraw
    rev3_payload = {**draft(client, "合成核准版"), "channel": "website"}
    rev3_key, rev3 = _commit_http(client, runtime, f"{path}/versions", rev3_payload, MARKETING, version=4)
    row3 = rev3["versions"][2]
    records.append((marketing, REVISE, create_id, 4, rev3_key, rev3_payload, rev3))

    sub3_payload = target(row3)
    sub3_key, _ = _commit_http(client, runtime, f"{path}/submissions", sub3_payload, MARKETING, version=5)
    records.append((marketing, SUBMIT, create_id, 5, sub3_key, sub3_payload, read(client, path, MARKETING).json()))

    # 4b. DECIDE (approve)
    approve_payload = {
        **target(row3), "decision": "approve", "reason": "合成核准意見",
        "evidence_asset_id": asset(client, "合成核准證據", REVIEWER)["asset_id"],
    }
    approve_key, approved = _commit_http(client, runtime, f"{path}/decisions", approve_payload, REVIEWER, version=6)
    records.append((reviewer, DECIDE, create_id, 6, approve_key, approve_payload, approved))

    # 5. USE
    use_payload = use(client, row3)
    use_key, used = _commit_http(client, runtime, f"{path}/uses", use_payload, MARKETING, version=7)
    records.append((marketing, USE, create_id, 7, use_key, use_payload, used))

    # 4c. DECIDE (withdraw)
    withdraw_payload = {
        **target(row3), "decision": "withdraw", "reason": "合成撤回意見",
        "evidence_asset_id": asset(client, "合成撤回證據", SUPERVISOR)["asset_id"],
    }
    withdraw_key, withdrawn = _commit_http(client, runtime, f"{path}/decisions", withdraw_payload, SUPERVISOR, version=8)
    records.append((supervisor, DECIDE, create_id, 8, withdraw_key, withdraw_payload, withdrawn))

    # 6. PROPOSE (note public board version=1 -> command expected_version=0)
    selector = {"service_scope": "model_signal_subscription", "document": "contract"}
    propose_payload = {
        **policy_assessment(), **selector,
        "change_summary": "合成制度提案",
        "applicability": "合成適用範圍",
        "system_impact": "合成系統影響",
        "filing_note": "合成送件紀錄",
        "document_asset_id": asset(client, "合成制度文件", REVIEWER)["asset_id"],
        "training_asset_id": asset(client, "合成訓練教材", REVIEWER)["asset_id"],
        "filing_receipt_asset_id": asset(client, "合成送件回執", REVIEWER)["asset_id"],
    }
    propose_key, proposed = _commit_http(client, runtime, "/policies/versions", propose_payload, REVIEWER, version=1)
    policy_row = next(line["versions"][-1] for line in proposed["lines"] if line["service_scope"] == selector["service_scope"] and line["document"] == selector["document"])
    records.append((reviewer, PROPOSE, reviewer.tenant_id, 0, propose_key, propose_payload, proposed))

    # 7. POLICY_DECIDE (public board version=2 -> command expected_version=1)
    policy_decide_payload = {
        **selector,
        **target(policy_row),
        "decision": "approve",
        "reason": "合成制度核准",
        "evidence_asset_id": asset(client, "合成制度核准依據", SUPERVISOR)["asset_id"],
    }
    policy_decide_key, policy_approved = _commit_http(
        client, runtime, "/policies/decisions", policy_decide_payload, SUPERVISOR, version=2,
    )
    records.append((supervisor, POLICY_DECIDE, supervisor.tenant_id, 1, policy_decide_key, policy_decide_payload, policy_approved))
    return records


def test_all_seven_compliance_commands_verified_read_only_with_zero_writes(platform, committed_commands):
    client, runtime = platform
    service = _lookup_service(runtime)

    # Verify every historical receipt survives later transitions and keeps zero writes.
    before_lookups = _snapshot(runtime.store)
    for actor, op, agg_id, expected_ver, key, payload, expected_response in committed_commands:
        # Both bare operation name & m14-prefixed name, UUID & str aggregate_id, and reordered dict keys work.
        reordered_payload = dict(reversed(list(payload.items())))
        for op_name, agg_ref in ((op, agg_id), (f"m14.{op}", str(agg_id))):
            res = service.lookup_command_receipt(
                actor,
                operation=op_name,
                aggregate_id=agg_ref,
                expected_version=expected_ver,
                idempotency_key=key,
                payload=reordered_payload,
            )
            assert res["kind"] == "accepted"
            assert res["command"]["operation"] == op
            assert res["command"]["name"] == f"m14.{op}"
            assert res["command"]["expected_version"] == expected_ver
            assert res["command"]["idempotency_key"] == key
            assert res["command"]["fingerprint_basis"] == "canonical_command_json"
            expected_cmd = Command(
                name=f"m14.{op}",
                aggregate_type=POLICY if op in {PROPOSE, POLICY_DECIDE} else MATERIAL,
                aggregate_id=agg_id,
                expected_version=expected_ver,
                idempotency_key=key,
                payload=payload,
            )
            assert res["command"]["command_fingerprint"] == command_fingerprint(expected_cmd)
            assert res["receipt"]["aggregate_version"] == expected_ver + 1
            assert res["receipt"]["replayed"] is True
            assert len(res["receipt"]["event_ids"]) == 1
            assert res["result"] == {**expected_response, "allowed_actions": []}
    _assert_zero_delta(runtime.store, before_lookups)

    # Canonical replay via HTTP POST still works unchanged after read-only lookups.
    _, _, _, _, create_key, create_payload, created = committed_commands[0]
    replay = write(client, "/materials", create_payload, MARKETING, key=create_key)
    assert replay.status_code == 201 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == created


def _receipt_snapshots(store, record):
    actor, op, aggregate_id, _, key, payload, _ = record
    kind = POLICY if op == POLICY_DECIDE else MATERIAL
    current = store._aggregates[actor.tenant_id, kind, aggregate_id].state
    historical = store._receipts[actor.tenant_id, actor.actor_id, f"m14.{op}", key].result.response
    for source, state in (("aggregate", current), ("receipt", historical)):
        document = state
        if kind == POLICY:
            document = next(line for line in state["lines"]
                            if all(line[k] == payload[k] for k in ("service_scope", "document")))
        yield source, state, document["versions"][payload["revision"] - 1]


def _lookup_record(service, record):
    actor, op, aggregate_id, version, key, payload, _ = record
    before = _snapshot(service.store)
    found = service.lookup_command_receipt(
        actor, operation=op, aggregate_id=aggregate_id, expected_version=version,
        idempotency_key=key, payload=payload,
    )
    _assert_zero_delta(service.store, before)
    return found


def test_target_revision_content_matches_command_digest(platform, committed_commands, monkeypatch):
    _, runtime = platform
    service = _lookup_service(runtime)
    unexpected = []
    targets = {(r[1], r[3]): r for r in committed_commands if r[1] in (SUBMIT, DECIDE, USE, POLICY_DECIDE)}
    assert set(targets) == {
        (SUBMIT, 2), (SUBMIT, 5), (DECIDE, 3), (DECIDE, 6), (DECIDE, 8), (USE, 7), (POLICY_DECIDE, 1),
    }
    for (operation, version), record in targets.items():
        accepted = _lookup_record(service, record)
        assert accepted["kind"] == "accepted"
        for source, _, row in _receipt_snapshots(runtime.store, record):
            field, replacement = "content", "不同的合成內容"
            if operation == POLICY_DECIDE:
                field = "document_evidence"
                replacement = {**row[field], "sha256": "0" * 64}
            for defect in ("missing", "replaced"):
                with monkeypatch.context() as patch:
                    if defect == "missing":
                        patch.delitem(row, field)
                    else:
                        patch.setitem(row, field, replacement)
                    result = _lookup_record(service, record)
                    if result != {"kind": "unknown"}:
                        unexpected.append((operation, version, source, field, defect, result["kind"]))
                assert _lookup_record(service, record) == accepted
    assert not unexpected, str(unexpected)


def test_target_revision_requires_frozen_fields_even_when_snapshots_agree(platform, committed_commands, monkeypatch):
    _, runtime = platform
    service = _lookup_service(runtime)
    unexpected = []
    missing = object()
    for record in committed_commands:
        _, op, _, version, _, _, _ = record
        if op not in (SUBMIT, DECIDE, USE, POLICY_DECIDE):
            continue
        accepted = _lookup_record(service, record)
        assert accepted["kind"] == "accepted"
        rows = [row for _, _, row in _receipt_snapshots(runtime.store, record)]

        def check(*, sides=rows, **changes):
            with monkeypatch.context() as patch:
                for row in sides:
                    for field, value in changes.items():
                        if value is missing:
                            patch.delitem(row, field)
                        else:
                            patch.setitem(row, field, copy.deepcopy(value))
                if _lookup_record(service, record) != {"kind": "unknown"}:
                    unexpected.append((op, version, list(changes), len(sides)))
            assert _lookup_record(service, record) == accepted

        check(created_at=missing)
        check(created_at="2000-01-01T00:00:00Z", sides=rows[:1])
        if op == POLICY_DECIDE:
            for field in ("change_summary", "applicability", "system_impact", "filing_note"):
                check(**{field: "不同的制度提案"})
            # Omitting optional fields from both copies cannot turn a complete
            # revision into a verifiable text-only proposal with the same digest.
            check(change_source=missing, applies=missing, impacts=missing)
            check(impacts=rows[0]["impacts"][:-1])
            for field in ("document_evidence", "training_evidence", "filing_receipt"):
                check(**{field: missing})
                check(**{field: {**rows[0][field], "sha256": "0" * 64}})
            check(filing_receipt=None)
        else:
            check(title="另一份素材")
            check(channel="print")
            check(content="兩份快照同時替換")
            check(content_evidence=missing)
            # An internally consistent attachment from another revision still
            # cannot prove this command's original revision digest.
            first = record[-1]["versions"][0]
            check(content=first["content"], content_evidence=first["content_evidence"])
            evidence = rows[0]["content_evidence"]
            for field, value in (("sha256", "0" * 64), ("asset_id", "invalid"), ("label", "")):
                check(content_evidence={**evidence, field: value})
            check(content_evidence={**evidence, "unexpected": "field"})
            # The material digest binds the bytes but excludes asset identity and label.
            check(content_evidence={**evidence, "asset_id": str(uuid4())}, sides=rows[:1])
            check(content_evidence={**evidence, "label": "另一個標籤"}, sides=rows[1:])
    assert not unexpected, str(unexpected)


@pytest.mark.parametrize("operation", [SUBMIT, DECIDE, USE, POLICY_DECIDE])
def test_missing_or_contradictory_execution_evidence(platform, committed_commands, monkeypatch, operation):
    _, runtime = platform
    service = _lookup_service(runtime)
    unexpected = []
    records = [record for record in committed_commands if record[1] == operation]
    assert records
    for record in records:
        _, _, _, version, _, payload, _ = record
        accepted = _lookup_record(service, record)
        assert accepted["kind"] == "accepted"
        for source, state, row in _receipt_snapshots(runtime.store, record):
            if operation == SUBMIT:
                container, field, wrong = row, "submitted_at", None
            elif operation == USE:
                container, field, wrong = state, "uses", []
            else:
                opposite = "approve" if payload["decision"] == "return" else "return"
                if operation == POLICY_DECIDE:
                    container, field = row, "decision"
                    wrong = {**row[field], "decision": opposite}
                else:
                    container, field = row, "decisions"
                    wrong = copy.deepcopy(row[field])
                    index = 1 if payload["decision"] == "withdraw" else 0
                    assert wrong[index]["decision"] == payload["decision"]
                    wrong[index]["decision"] = opposite
            for defect in ("missing", "contradictory"):
                with monkeypatch.context() as patch:
                    if defect == "missing":
                        patch.delitem(container, field)
                    else:
                        patch.setitem(container, field, wrong)
                    result = _lookup_record(service, record)
                    if result != {"kind": "unknown"}:
                        unexpected.append((version, source, defect, result["kind"]))
                assert _lookup_record(service, record) == accepted
    assert not unexpected, f"{len(unexpected)} unexpected receipts: {unexpected}"


def test_execution_evidence_bound_to_original_command(platform, committed_commands, monkeypatch):
    _, runtime = platform
    service = _lookup_service(runtime)
    unexpected = []
    for record in committed_commands:
        _, op, _, version, _, payload, _ = record
        if op not in (SUBMIT, DECIDE, POLICY_DECIDE, USE):
            continue
        accepted = _lookup_record(service, record)
        assert accepted["kind"] == "accepted"
        (_, current, present), (_, response, original) = _receipt_snapshots(runtime.store, record)

        def check(rows, field, value):
            with monkeypatch.context() as patch:
                for item in rows:
                    patch.setitem(item, field, value)
                if _lookup_record(service, record) != {"kind": "unknown"}:
                    unexpected.append((op, version, field, len(rows)))
            assert _lookup_record(service, record) == accepted

        check([original], "state", "draft")
        if op != POLICY_DECIDE:
            check([response], "updated_at", "2000-01-01T00:00:00Z")
        if op == SUBMIT:
            check([present, original], "submitted_at", "2000-01-01T00:00:00Z")
            continue
        if op == USE:
            entries = [current["uses"][0], response["uses"][0]]
            for field, wrong in (("id", str(uuid4())), ("placement_ref", "other"), ("cost_twd_cents", 0),
                                 ("source_ref", "other"), ("mode", "other"), ("policy_versions", None),
                                 ("used_at", None), ("approval_evidence", entries[0]["evidence"])):
                check(entries, field, wrong)
            check([entries[0]], "conversions", 0)
        else:
            if op == DECIDE:
                index = 1 if payload["decision"] == "withdraw" else 0
                entries = [row["decisions"][index] for row in (present, original)]
            else:
                entries = [row["decision"] for row in (present, original)]
                check([present], "document", "disclosure")
            check(entries, "reason", "另一筆決定")
            check(entries, "at", "invalid")
            check(entries, "decision", "approve" if payload["decision"] == "return" else "return")
            if payload["decision"] == "approve":
                check([present], "effective_at", None)
        check(entries, "actor_id", str(uuid4()))
        check(entries, "evidence", None)
        attachments = [entry["evidence"] for entry in entries]
        check(attachments, "asset_id", str(uuid4()))
        check(attachments, "sha256", None)
        check([attachments[0]], "sha256", "0" * 64)
        check([attachments[1]], "label", "變更附件標籤")
    assert not unexpected, str(unexpected)


def test_multiple_uses_keep_their_own_policy_references_after_replacement(platform, committed_commands, monkeypatch):
    client, runtime = platform
    service = _lookup_service(runtime)
    marketer, supervisor = _auth(runtime, MARKETING), _auth(runtime, SUPERVISOR)
    template = next(record[5] for record in committed_commands if record[1] == PROPOSE)
    decisions = [record for record in committed_commands if record[1] == POLICY_DECIDE]

    def revise_policy(document, decision):
        version = decisions[-1][-1]["version"]
        proposal = {**template, "document": document, "change_summary": f"合成修訂 {version}",
                    "transition": {"existing_contracts": "合成過渡：舊約沿用原版。",
                                   "in_flight_cases": "合成過渡：依送件時版本。"},
                    "filing_receipt_asset_id": (
                        asset(client, f"合成送件回執 {version}", REVIEWER)["asset_id"]
                        if decision == "approve"
                        else None
                    )}
        _, board = _commit_http(client, runtime, "/policies/versions", proposal, REVIEWER, version=version)
        selector = {"service_scope": template["service_scope"], "document": document}
        line = next(line for line in board["lines"] if all(line[k] == v for k, v in selector.items()))
        if decision == "approve":
            assert line["versions"][-1]["filing_receipt"] is not None
        else:
            assert line["versions"][-1]["filing_receipt"] is None
        body = {
            **selector, **target(line["versions"][-1]), "decision": decision, "reason": "合成制度覆核",
            "evidence_asset_id": asset(client, f"合成制度核決 {version}", SUPERVISOR)["asset_id"],
        }
        key, saved = _commit_http(client, runtime, "/policies/decisions", body, SUPERVISOR, version=version + 1)
        decisions.append((supervisor, POLICY_DECIDE, supervisor.tenant_id, version, key, body, saved))

    for document in ("business_plan_v25", "internal_control", "disclosure"):
        revise_policy(document, "approve")
    _, material = _commit_http(client, runtime, "/materials", draft(client, scope=template["service_scope"]), MARKETING)
    material_id = UUID(material["id"])
    path = f"/materials/{material_id}"
    row = material["versions"][0]
    _commit_http(client, runtime, path + "/submissions", target(row), MARKETING, version=1)
    approval = {**target(row), "decision": "approve", "reason": "合成使用",
                "evidence_asset_id": asset(client, "合成使用核准", REVIEWER)["asset_id"]}
    _commit_http(client, runtime, path + "/decisions", approval, REVIEWER, version=2)
    uses = []
    for version in (3, 4, 5):
        if version == 4:
            revise_policy("contract", "return")
        if version == 5:
            revise_policy("contract", "approve")
        body = use(client, row, opportunities=1, conversions=0)
        key, saved = _commit_http(client, runtime, path + "/uses", body, MARKETING, version=version)
        uses.append((marketer, USE, material_id, version, key, body, saved))
    _commit_http(client, runtime, path + "/versions", draft(client, "後續素材"), MARKETING, version=6)
    current = runtime.store._aggregates[marketer.tenant_id, MATERIAL, material_id].state
    references = [entry["policy_versions"] for entry in current["uses"]]
    assert [next(ref["revision"] for ref in refs if ref["document"] == "contract") for refs in references] == [1, 1, 3]
    for record in decisions + uses:
        assert _lookup_record(service, record)["result"] == {**record[-1], "allowed_actions": []}
    returned_decision = decisions[-2]
    assert returned_decision[5]["decision"] == "return"
    with monkeypatch.context() as patch:
        for _, _, policy_row in _receipt_snapshots(runtime.store, returned_decision):
            assert policy_row["filing_receipt"] is None
            patch.delitem(policy_row, "filing_receipt")
        assert _lookup_record(service, returned_decision) == {"kind": "unknown"}
    assert _lookup_record(service, returned_decision)["kind"] == "accepted"

    _, _, _, version, key, body, saved = uses[0]
    before = _snapshot(runtime.store)
    replay = write(client, path + "/uses", body, MARKETING, version=version, key=key)
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == saved
    _assert_zero_delta(runtime.store, before)

    _, (_, response, _) = _receipt_snapshots(runtime.store, uses[0])
    with monkeypatch.context() as patch:
        patch.setitem(current["uses"][0], "opportunities", True)
        assert _lookup_record(service, uses[0]) == {"kind": "unknown"}
    with monkeypatch.context() as patch:
        patch.setitem(current, "uses", [current["uses"][1], *current["uses"][1:]])
        assert _lookup_record(service, uses[0]) == {"kind": "unknown"}
        assert _lookup_record(service, uses[1]) == {"kind": "unknown"}
    with monkeypatch.context() as patch:
        patch.setitem(references[0][0], "revision", True)
        invalid_revision = _lookup_record(service, uses[0])
    with monkeypatch.context() as patch:
        for state in (current, response):
            patch.setitem(state["uses"][0], "policy_versions", [])
        missing_refs = _lookup_record(service, uses[0])
    assert _lookup_record(service, uses[0])["kind"] == "accepted"
    assert [invalid_revision["kind"], missing_refs["kind"]] == ["unknown", "unknown"]
    assert invalid_revision == missing_refs == {"kind": "unknown"}


def test_wrong_object_operation_version_or_payload_returns_unknown_without_writes(platform):
    client, runtime = platform
    service = _lookup_service(runtime)
    marketing = _auth(runtime, MARKETING)
    reviewer = _auth(runtime, REVIEWER)
    supervisor = _auth(runtime, SUPERVISOR)

    p1 = draft(client, "合成第一件")
    k1, m1 = _commit_http(client, runtime, "/materials", p1, MARKETING)
    m1_id = UUID(m1["id"])

    p2 = draft(client, "合成第二件")
    _, m2 = _commit_http(client, runtime, "/materials", p2, MARKETING)
    m2_id = UUID(m2["id"])

    # Revise m1 with same draft keys as CREATE, submit, approve, propose
    rev_payload = draft(client, "合成補正")
    rev_key, rev_view = _commit_http(client, runtime, f"/materials/{m1_id}/versions", rev_payload, MARKETING, version=1)
    row2 = rev_view["versions"][1]
    sub_payload = target(row2)
    sub_key, _ = _commit_http(client, runtime, f"/materials/{m1_id}/submissions", sub_payload, MARKETING, version=2)

    selector = {"service_scope": "model_signal_subscription", "document": "contract"}
    propose_payload = {
        **policy_assessment(), **selector, "change_summary": "初版", "applicability": "全體", "system_impact": "無", "filing_note": "送件",
        "document_asset_id": asset(client, "doc", REVIEWER)["asset_id"],
        "training_asset_id": asset(client, "trn", REVIEWER)["asset_id"],
        "filing_receipt_asset_id": asset(client, "rcp", REVIEWER)["asset_id"],
    }
    propose_key, proposed = _commit_http(client, runtime, "/policies/versions", propose_payload, REVIEWER, version=1)
    policy_row = next(line["versions"][-1] for line in proposed["lines"] if line["service_scope"] == selector["service_scope"] and line["document"] == selector["document"])
    policy_dec_payload = {
        **selector, **target(policy_row), "decision": "approve", "reason": "同意",
        "evidence_asset_id": asset(client, "ok", SUPERVISOR)["asset_id"],
    }
    policy_dec_key, _ = _commit_http(client, runtime, "/policies/decisions", policy_dec_payload, SUPERVISOR, version=2)

    before = _snapshot(runtime.store)

    # Wrong aggregate_id
    for wrong_id in (m2_id, uuid4(), "not-a-uuid", None):
        assert service.lookup_command_receipt(
            marketing, operation=CREATE, aggregate_id=wrong_id,
            expected_version=0, idempotency_key=k1, payload=p1,
        ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        reviewer, operation=PROPOSE, aggregate_id=m1_id,
        expected_version=0, idempotency_key=propose_key, payload=propose_payload,
    ) == {"kind": "unknown"}

    # Wrong operation (including same payload shape CREATE vs REVISE, unknown op)
    assert service.lookup_command_receipt(
        marketing, operation=CREATE, aggregate_id=m1_id,
        expected_version=1, idempotency_key=rev_key, payload=rev_payload,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        marketing, operation=REVISE, aggregate_id=m1_id,
        expected_version=0, idempotency_key=k1, payload=p1,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        marketing, operation="unknown_op", aggregate_id=m1_id,
        expected_version=0, idempotency_key=k1, payload=p1,
    ) == {"kind": "unknown"}

    # Wrong expected_version (including public policy ETag instead of command expected_version, bool, str, negative)
    for bad_ver in (1, -1, True, False, "0", None):
        assert service.lookup_command_receipt(
            marketing, operation=CREATE, aggregate_id=m1_id,
            expected_version=bad_ver, idempotency_key=k1, payload=p1,
        ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        marketing, operation=SUBMIT, aggregate_id=m1_id,
        expected_version=3, idempotency_key=sub_key, payload=sub_payload,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        reviewer, operation=PROPOSE, aggregate_id=reviewer.tenant_id,
        expected_version=1, idempotency_key=propose_key, payload=propose_payload,  # public ETag 1 != expected_version 0
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        supervisor, operation=POLICY_DECIDE, aggregate_id=supervisor.tenant_id,
        expected_version=2, idempotency_key=policy_dec_key, payload=policy_dec_payload,  # public ETag 2 != expected_version 1
    ) == {"kind": "unknown"}

    # Different payload (field change, extra key, missing key, whitespace inside string, float, non-JSON)
    for bad_payload in (
        {**p1, "title": "被改過的標題"},
        {**p1, "title": p1["title"] + " "},
        {**p1, "extra": "unexpected"},
        {k: v for k, v in p1.items() if k != "source_ref"},
        {**p1, "float_field": 1.5},
        {**p1, "bad_obj": object()},
        {},
        None,
    ):
        assert service.lookup_command_receipt(
            marketing, operation=CREATE, aggregate_id=m1_id,
            expected_version=0, idempotency_key=k1, payload=bad_payload,
        ) == {"kind": "unknown"}

    # Missing / invalid idempotency key
    for bad_key in ("", "bad", "has space!!", None):
        assert service.lookup_command_receipt(
            marketing, operation=CREATE, aggregate_id=m1_id,
            expected_version=0, idempotency_key=bad_key, payload=p1,
        ) == {"kind": "unknown"}

    _assert_zero_delta(runtime.store, before)


def test_failed_commands_remain_unknown_and_never_execute(platform):
    client, runtime = platform
    service = _lookup_service(runtime)
    marketing = _auth(runtime, MARKETING)

    k_ok, m1 = _commit_http(client, runtime, "/materials", draft(client, "成功草稿"), MARKETING)
    m1_id = UUID(m1["id"])

    # Trigger 412 and 409 failures with explicit keys
    fail_key_412 = f"ux5-fail-412:{uuid4()}"
    fail_payload_412 = target(m1["versions"][0])
    problem(write(client, f"/materials/{m1_id}/submissions", fail_payload_412, MARKETING, version=99, key=fail_key_412),
            412, "STALE_AGGREGATE_VERSION")

    fail_key_409 = k_ok
    fail_payload_409 = {**draft(client, "衝突草稿"), "title": "衝突"}
    problem(write(client, "/materials", fail_payload_409, MARKETING, key=fail_key_409),
            409, "IDEMPOTENCY_PAYLOAD_CONFLICT")

    before = _snapshot(runtime.store)
    assert service.lookup_command_receipt(
        marketing, operation=SUBMIT, aggregate_id=m1_id,
        expected_version=99, idempotency_key=fail_key_412, payload=fail_payload_412,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        marketing, operation=CREATE, aggregate_id=m1_id,
        expected_version=0, idempotency_key=fail_key_409, payload=fail_payload_409,
    ) == {"kind": "unknown"}

    # Ensure CommandBus.execute was NOT invoked by lookup (spy on execute)
    calls = []
    original_execute = runtime.store.execute
    runtime.store.execute = lambda *args, **kwargs: (calls.append((args, kwargs)), original_execute(*args, **kwargs))[1]
    try:
        assert service.lookup_command_receipt(
            marketing, operation=SUBMIT, aggregate_id=m1_id,
            expected_version=1, idempotency_key=f"ux5-never:{uuid4()}", payload=fail_payload_412,
        ) == {"kind": "unknown"}
    finally:
        runtime.store.execute = original_execute
    assert calls == []
    _assert_zero_delta(runtime.store, before)


def test_cross_actor_cross_tenant_and_role_revocation_deny_without_writes(multi_platform):
    client, runtime = multi_platform
    service = _lookup_service(runtime)

    marketing = _auth(runtime, MARKETING)
    marketing_2 = _auth(runtime, "marketing-2")
    marketing_other = _auth(runtime, "marketing-other-tenant")
    reviewer = _auth(runtime, REVIEWER)
    reviewer_2 = _auth(runtime, "reviewer-2")
    supervisor = _auth(runtime, SUPERVISOR)
    supervisor_2 = _auth(runtime, "supervisor-2")
    auditor = _auth(runtime, AUDITOR)
    other_tenant = _auth(runtime, "other-tenant")
    nonhuman = _auth(runtime, "nonhuman-reviewer")

    p_create = draft(client, "跨人跨租戶素材")
    k_create, m1 = _commit_http(client, runtime, "/materials", p_create, MARKETING)
    m1_id = UUID(m1["id"])
    row = m1["versions"][0]
    p_sub = target(row)
    k_sub, _ = _commit_http(client, runtime, f"/materials/{m1_id}/submissions", p_sub, MARKETING, version=1)
    p_app = {
        **target(row), "decision": "approve", "reason": "獨立覆核",
        "evidence_asset_id": asset(client, "核准證據", REVIEWER)["asset_id"],
    }
    k_app, _ = _commit_http(client, runtime, f"/materials/{m1_id}/decisions", p_app, REVIEWER, version=2)
    p_use = use(client, row)
    k_use, _ = _commit_http(client, runtime, f"/materials/{m1_id}/uses", p_use, MARKETING, version=3)
    p_wd = {
        **target(row), "decision": "withdraw", "reason": "撤回",
        "evidence_asset_id": asset(client, "撤回證據", SUPERVISOR)["asset_id"],
    }
    k_wd, _ = _commit_http(client, runtime, f"/materials/{m1_id}/decisions", p_wd, SUPERVISOR, version=4)

    selector = {"service_scope": "model_signal_subscription", "document": "contract"}
    p_prop = {
        **policy_assessment(), **selector, "change_summary": "制度改版", "applicability": "適用", "system_impact": "影響", "filing_note": "送件",
        "document_asset_id": asset(client, "doc", REVIEWER)["asset_id"],
        "training_asset_id": asset(client, "trn", REVIEWER)["asset_id"],
        "filing_receipt_asset_id": asset(client, "rcp", REVIEWER)["asset_id"],
    }
    k_prop, prop_board = _commit_http(client, runtime, "/policies/versions", p_prop, REVIEWER, version=1)
    policy_row = next(line["versions"][-1] for line in prop_board["lines"] if line["service_scope"] == selector["service_scope"] and line["document"] == selector["document"])
    p_pdec = {
        **selector, **target(policy_row), "decision": "approve", "reason": "核准",
        "evidence_asset_id": asset(client, "pdec", SUPERVISOR)["asset_id"],
    }
    k_pdec, _ = _commit_http(client, runtime, "/policies/decisions", p_pdec, SUPERVISOR, version=2)

    before = _snapshot(runtime.store)

    # 1. Cross-actor same tenant (with valid same role) -> unknown
    assert service.lookup_command_receipt(
        marketing_2, operation=CREATE, aggregate_id=m1_id, expected_version=0, idempotency_key=k_create, payload=p_create,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        marketing_2, operation=SUBMIT, aggregate_id=m1_id, expected_version=1, idempotency_key=k_sub, payload=p_sub,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        marketing_2, operation=USE, aggregate_id=m1_id, expected_version=3, idempotency_key=k_use, payload=p_use,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        reviewer_2, operation=DECIDE, aggregate_id=m1_id, expected_version=2, idempotency_key=k_app, payload=p_app,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        supervisor_2, operation=DECIDE, aggregate_id=m1_id, expected_version=4, idempotency_key=k_wd, payload=p_wd,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        reviewer_2, operation=PROPOSE, aggregate_id=reviewer_2.tenant_id, expected_version=0, idempotency_key=k_prop, payload=p_prop,
    ) == {"kind": "unknown"}
    assert service.lookup_command_receipt(
        supervisor_2, operation=POLICY_DECIDE, aggregate_id=supervisor_2.tenant_id, expected_version=1, idempotency_key=k_pdec, payload=p_pdec,
    ) == {"kind": "unknown"}

    # 2. Cross-tenant (other actor and same actor_id in another tenant) -> unknown
    same_actor_other_tenant = replace(marketing, tenant_id=UUID(int=65))
    for foreign in (other_tenant, marketing_other, same_actor_other_tenant):
        assert service.lookup_command_receipt(
            foreign, operation=CREATE, aggregate_id=m1_id, expected_version=0, idempotency_key=k_create, payload=p_create,
        ) == {"kind": "unknown"}
    same_sup_other_tenant = replace(supervisor, tenant_id=UUID(int=65))
    assert service.lookup_command_receipt(
        same_sup_other_tenant, operation=POLICY_DECIDE, aggregate_id=supervisor.tenant_id,
        expected_version=1, idempotency_key=k_pdec, payload=p_pdec,
    ) == {"kind": "unknown"}

    # 3. Unauthenticated / non-human / disabled / wrong-role / demoted principals -> 401/403 with zero audit delta
    with pytest.raises(PlatformError, match="AUTHENTICATION_REQUIRED") as exc:
        service.lookup_command_receipt(
            None, operation=CREATE, aggregate_id=m1_id, expected_version=0, idempotency_key=k_create, payload=p_create,
        )
    assert exc.value.status == 401

    with pytest.raises(PlatformError, match="COMPLIANCE_PRINCIPAL_TYPE_DENIED") as exc:
        service.lookup_command_receipt(
            nonhuman, operation=POLICY_DECIDE, aggregate_id=supervisor.tenant_id,
            expected_version=1, idempotency_key=k_pdec, payload=p_pdec,
        )
    assert exc.value.status == 403

    disabled_marketing = replace(marketing, enabled=False)
    demoted_marketing = replace(marketing, roles=frozenset({"internal_auditor"}))
    demoted_supervisor = replace(supervisor, roles=frozenset({"compliance_reviewer"}))
    for denied_actor, op, agg_id, ver, key, payload in (
        (disabled_marketing, CREATE, m1_id, 0, k_create, p_create),
        (auditor, CREATE, m1_id, 0, k_create, p_create),
        (demoted_marketing, CREATE, m1_id, 0, k_create, p_create),
        (marketing, DECIDE, m1_id, 2, k_app, p_app),
        (marketing, PROPOSE, marketing.tenant_id, 0, k_prop, p_prop),
        (reviewer, DECIDE, m1_id, 4, k_wd, p_wd),
        (demoted_supervisor, DECIDE, m1_id, 4, k_wd, p_wd),
        (reviewer, POLICY_DECIDE, reviewer.tenant_id, 1, k_pdec, p_pdec),
        (demoted_supervisor, POLICY_DECIDE, supervisor.tenant_id, 1, k_pdec, p_pdec),
    ):
        with pytest.raises(PlatformError, match="AUTHORIZATION_DENIED") as denied_exc:
            service.lookup_command_receipt(
                denied_actor, operation=op, aggregate_id=agg_id,
                expected_version=ver, idempotency_key=key, payload=payload,
            )
        assert denied_exc.value.status == 403

    # Reviewer trying to swap withdraw->approve to bypass supervisor gate stays unknown
    assert service.lookup_command_receipt(
        demoted_supervisor, operation=DECIDE, aggregate_id=m1_id,
        expected_version=4, idempotency_key=k_wd, payload={**p_wd, "decision": "approve"},
    ) == {"kind": "unknown"}

    _assert_zero_delta(runtime.store, before)

    # 4. Live HR departure via runtime.people revokes lookup even with stale pre-departure Principal
    hr_op = _auth(runtime, "hr-operator")
    hr_sup = _auth(runtime, "hr-supervisor")
    assert runtime.people is not None
    staff_rev = runtime.people.get_staff(hr_op, str(marketing.actor_id)).revision
    depart_evidence = asset(client, "合成離職證據", "hr-operator")["asset_id"]
    req = runtime.people.request_change(
        hr_op,
        str(marketing.actor_id),
        {
            "kind": "departure",
            "effective_at": "2020-01-01T00:00:00Z",
            "details": {},
            "reason": "合成離職撤權驗證",
            "evidence_id": depart_evidence,
        },
        expected=staff_rev,
        key=f"ux5-depart:{uuid4()}",
    )
    change_id = req.body["id"]
    dec = runtime.people.decide_change(
        hr_sup,
        change_id,
        {"decision": "approve", "reason": "核准離職"},
        expected=req.revision,
        key=f"ux5-depart-ok:{uuid4()}",
    )
    assert dec.body["state"] == "approved"

    before_revoked = _snapshot(runtime.store)
    with pytest.raises(PlatformError, match="AUTHORIZATION_DENIED") as revoked_exc:
        service.lookup_command_receipt(
            marketing, operation=CREATE, aggregate_id=m1_id,
            expected_version=0, idempotency_key=k_create, payload=p_create,
        )
    assert revoked_exc.value.status == 403
    _assert_zero_delta(runtime.store, before_revoked)


@pytest.mark.parametrize("operation", [CREATE, REVISE, PROPOSE])
def test_appended_revision_requires_its_own_evidence_in_both_snapshots(platform, monkeypatch, operation):
    client, runtime = platform
    service = _lookup_service(runtime)
    if operation == PROPOSE:
        actor = _auth(runtime, REVIEWER)
        kind, aggregate_id = POLICY, actor.tenant_id
        selector = {"service_scope": "model_signal_subscription", "document": "contract"}
        payload = {
            **selector, "change_summary": "合成初版", "applicability": "全體",
            "system_impact": "無", "filing_note": "尚未送件",
            "document_asset_id": asset(client, "制度", REVIEWER)["asset_id"],
            "training_asset_id": asset(client, "訓練", REVIEWER)["asset_id"],
            "filing_receipt_asset_id": None,
        }
        key, original = _commit_http(client, runtime, "/policies/versions", payload, REVIEWER, version=1)
        expected, revision = 0, 1
    else:
        actor = _auth(runtime, MARKETING)
        payload = draft(client, "原始素材")
        key, original = _commit_http(client, runtime, "/materials", payload, MARKETING)
        kind, aggregate_id = MATERIAL, UUID(original["id"])
        path = f"/materials/{aggregate_id}/versions"
        revised_payload = draft(client, "修訂素材")
        revised_key, revised = _commit_http(client, runtime, path, revised_payload, MARKETING, version=1)
        expected, revision = 0, 1
        if operation == REVISE:
            payload, key, original = revised_payload, revised_key, revised
            expected, revision = 1, 2

    def document(state):
        if kind == MATERIAL:
            return state
        return next(line for line in state["lines"]
                    if line["service_scope"] == selector["service_scope"] and line["document"] == selector["document"])

    def lookup(*, version=expected, original_key=key, body=payload):
        before = _snapshot(runtime.store)
        result = service.lookup_command_receipt(
            actor, operation=operation, aggregate_id=aggregate_id, expected_version=version,
            idempotency_key=original_key, payload=body,
        )
        _assert_zero_delta(runtime.store, before)
        return result

    accepted = lookup()
    assert accepted["kind"] == "accepted"
    assert accepted["result"] == {**original, "allowed_actions": []}
    aggregate = runtime.store._aggregates[actor.tenant_id, kind, aggregate_id]
    receipt = runtime.store._receipts[actor.tenant_id, actor.actor_id, f"m14.{operation}", key]
    unexpected = []

    def expect_unknown(source, defect, **proof):
        result = lookup(**proof)
        if result != {"kind": "unknown"}:
            unexpected.append((source, defect, result["kind"]))

    for source, state in (("aggregate", aggregate.state), ("receipt", receipt.result.response)):
        rows = document(state)["versions"]
        row = rows[revision - 1]
        assert row["revision"] == revision
        for field, wrong in (("revision_sha256", "0" * 64), ("created_by", str(uuid4())), ("revision", True)):
            with monkeypatch.context() as patch:
                patch.delitem(row, field)
                expect_unknown(source, f"missing {field}")
                patch.setitem(row, field, wrong)
                expect_unknown(source, f"changed {field}")
            assert lookup() == accepted
        with monkeypatch.context() as patch:
            patch.setitem(row, "revision", revision + 1)
            expect_unknown(source, "wrong revision number")
        with monkeypatch.context() as patch:
            patch.setitem(document(state), "versions", rows[:revision - 1] + rows[revision:])
            expect_unknown(source, "missing row")
        if operation == PROPOSE:
            with monkeypatch.context() as patch:
                patch.setitem(state, "lines", [*state["lines"], copy.deepcopy(document(state))])
                expect_unknown(source, "ambiguous policy line")
        else:
            with monkeypatch.context() as patch:
                patch.delitem(row, "content")
                expect_unknown(source, "missing material content")
                patch.setitem(row, "content", "與凍結的附件摘要不符")
                expect_unknown(source, "changed material content")
        assert lookup() == accepted
    with monkeypatch.context() as patch:
        for state in (aggregate.state, receipt.result.response):
            patch.setitem(document(state)["versions"][revision - 1], "revision_sha256", "0" * 64)
        expect_unknown("both", "same incorrect digest")
    if kind == MATERIAL:
        with monkeypatch.context() as patch:
            for state in (aggregate.state, receipt.result.response):
                patch.setitem(state["versions"][revision - 1], "content", "兩份快照相同但與附件不符")
            expect_unknown("both", "same incorrect material content")
    assert lookup() == accepted

    # The original receipt must still select its own revision after another append.
    if operation == PROPOSE:
        decision = {
            **selector, **target(document(original)["versions"][0]), "decision": "return", "reason": "補正",
            "evidence_asset_id": asset(client, "退回", SUPERVISOR)["asset_id"],
        }
        _commit_http(client, runtime, "/policies/decisions", decision, SUPERVISOR, version=2)
        next_payload = {**payload, "change_summary": "補正"}
        next_key, next_board = _commit_http(client, runtime, "/policies/versions", next_payload, REVIEWER, version=3)
        # Board version 4, command expected_version 2, document revision 2.
        next_proof = dict(version=2, original_key=next_key, body=next_payload)
        assert lookup(**next_proof)["result"] == {**next_board, "allowed_actions": []}
        second = runtime.store._receipts[actor.tenant_id, actor.actor_id, f"m14.{PROPOSE}", next_key]
        with monkeypatch.context() as patch:
            patch.delitem(document(second.result.response)["versions"][1], "created_by")
            expect_unknown("receipt", "missing second proposal maker", **next_proof)
        assert lookup(**next_proof)["kind"] == "accepted"
    else:
        _commit_http(client, runtime, path, draft(client, "後續素材"), MARKETING, version=2)
    assert lookup() == accepted
    current = runtime.store._aggregates[actor.tenant_id, kind, aggregate_id]
    with monkeypatch.context() as patch:
        patch.delitem(document(current.state)["versions"][revision - 1], "created_by")
        expect_unknown("aggregate", "missing original maker after later revision")
    assert lookup() == accepted
    assert not unexpected, str(unexpected)


def test_missing_decision_evidence_stays_unknown_without_writes(platform, monkeypatch):
    client, runtime = platform
    service = _lookup_service(runtime)
    reviewer = _auth(runtime, REVIEWER)
    _, material = _commit_http(client, runtime, "/materials", draft(client), MARKETING)
    material_id = UUID(material["id"])
    path = f"/materials/{material_id}"
    revision = target(material["versions"][0])
    _commit_http(client, runtime, f"{path}/submissions", revision, MARKETING, version=1)
    payload = {
        **revision, "decision": "approve", "reason": "合成核准",
        "evidence_asset_id": asset(client, "合成核准依據", REVIEWER)["asset_id"],
    }
    key, _ = _commit_http(client, runtime, f"{path}/decisions", payload, REVIEWER, version=2)

    def lookup():
        before = _snapshot(runtime.store)
        result = service.lookup_command_receipt(
            reviewer, operation=DECIDE, aggregate_id=material_id, expected_version=2,
            idempotency_key=key, payload=payload,
        )
        _assert_zero_delta(runtime.store, before)
        return result

    assert lookup()["kind"] == "accepted"
    # Remove one piece of proof at a time from the real, committed records.
    aggregate = runtime.store._aggregates[reviewer.tenant_id, MATERIAL, material_id]
    receipt = runtime.store._receipts[reviewer.tenant_id, reviewer.actor_id, f"m14.{DECIDE}", key]
    incomplete = {}
    for field in ("created_by", "revision_sha256"):
        with monkeypatch.context() as patch:
            patch.delitem(aggregate.state["versions"][0], field)
            incomplete[field] = lookup()
    for source, state in (("aggregate", aggregate.state), ("receipt", receipt.result.response)):
        for field, wrong in (("revision", True), ("created_by", str(uuid4()))):
            with monkeypatch.context() as patch:
                patch.setitem(state["versions"][0], field, wrong)
                incomplete[f"{source}.{field}"] = lookup()
            assert lookup()["kind"] == "accepted"
    with monkeypatch.context() as patch:
        patch.setattr(receipt, "result", replace(receipt.result, event_ids=()))
        incomplete["event_ids"] = lookup()
    assert {field: result["kind"] for field, result in incomplete.items()} == {
        "created_by": "unknown", "revision_sha256": "unknown", "event_ids": "unknown",
        "aggregate.revision": "unknown", "receipt.revision": "unknown",
        "aggregate.created_by": "unknown", "receipt.created_by": "unknown",
    }
    assert all(result == {"kind": "unknown"} for result in incomplete.values())
    assert lookup()["kind"] == "accepted"


def test_deep_copy_immutability_and_allowed_actions_isolation(platform):
    client, runtime = platform
    service = _lookup_service(runtime)
    marketing = _auth(runtime, MARKETING)

    payload = draft(client, "合成複本隔離")
    key, created = _commit_http(client, runtime, "/materials", payload, MARKETING)
    assert "revise_compliance_material" in created["allowed_actions"]
    material_id = UUID(created["id"])

    before = _snapshot(runtime.store)
    found = service.lookup_command_receipt(
        marketing, operation=CREATE, aggregate_id=material_id,
        expected_version=0, idempotency_key=key, payload=payload,
    )
    assert found["kind"] == "accepted"
    assert found["result"]["allowed_actions"] == []

    # Mutate every nested container returned to caller
    found["command"]["idempotency_key"] = "tampered"
    found["receipt"]["event_ids"].append("tampered")
    found["result"]["allowed_actions"].append("withdraw_compliance_material")
    found["result"]["versions"][0]["title"] = "tampered"
    found["result"]["versions"][0]["decisions"].append({"tampered": True})

    # Direct store.receipt() return must also be isolated
    cmd = Command(f"m14.{CREATE}", MATERIAL, material_id, 0, key, payload)
    raw_receipt = runtime.store.receipt(cmd, marketing)
    assert raw_receipt is not None
    assert "revise_compliance_material" in raw_receipt.response["allowed_actions"]
    raw_receipt.response["allowed_actions"].append("tampered")
    raw_receipt.response["versions"][0]["title"] = "tampered"

    _assert_zero_delta(runtime.store, before)

    fresh = service.lookup_command_receipt(
        marketing, operation=CREATE, aggregate_id=material_id,
        expected_version=0, idempotency_key=key, payload=payload,
    )
    assert fresh["result"]["allowed_actions"] == []
    assert fresh["result"]["versions"][0]["title"] == payload["title"]


def test_store_receipt_uses_existing_ledger_and_fails_closed_on_corruption():
    catalog = EventCatalog.load(ROOT / "events/registry.json")
    store = InMemoryAtomicStore(catalog)
    tenant = uuid4()
    actor = Principal(uuid4(), tenant, "maker@synthetic.invalid", frozenset({"marketing"}))
    agg_id = uuid4()
    cmd = Command(
        name=f"m14.{CREATE}",
        aggregate_type=MATERIAL,
        aggregate_id=agg_id,
        expected_version=0,
        idempotency_key="ux5-store-0001",
        payload={"title": "t"},
    )

    def handler(state, command, principal):
        return HandlerResult(
            state={"id": str(agg_id), "tenant_id": str(tenant), "version": 1, "versions": [{"revision": 1}]},
            events=(PendingEvent("compliance.material_changed", {
                "compliance_material_id": str(agg_id),
                "revision": 1,
                "revision_sha256": "a" * 64,
                "action": "create",
                "use_id": None,
            }),),
            response={"id": str(agg_id), "version": 1},
        )

    assert not hasattr(store, "_secondary_receipts")
    committed = store.execute(cmd, actor, producer="M14", handler=handler)
    assert len(store._receipts) == 1

    # Aggregate predicate receives a deep copy so mutating it never mutates store state.
    def mutating_predicate(record):
        assert record is not None
        record.state["tampered"] = True
        return True

    got = store.receipt(cmd, actor, aggregate_predicate=mutating_predicate)
    assert got is not None and got.version == committed.version and got.replayed is True
    assert "tampered" not in store.aggregate(tenant, MATERIAL, agg_id).state

    def unexpected_read(record):
        pytest.fail("a disabled principal reached the object predicate")

    assert store.receipt(cmd, replace(actor, enabled=False), aggregate_predicate=unexpected_read) is None

    # Corrupt receipt consistency -> fails closed to None
    receipt_key = (tenant, actor.actor_id, cmd.name, cmd.idempotency_key)
    store._receipts[receipt_key].result = CommandResult(agg_id, 99, {"id": str(agg_id)}, committed.event_ids)
    assert store.receipt(cmd, actor) is None


def test_concurrent_receipt_reads_and_write_atomicity(platform):
    client, runtime = platform
    service = _lookup_service(runtime)
    marketing = _auth(runtime, MARKETING)
    reviewer = _auth(runtime, REVIEWER)

    p_create = draft(client, "並行測試素材")
    k_create, created = _commit_http(client, runtime, "/materials", p_create, MARKETING)
    m_id = UUID(created["id"])
    row = created["versions"][0]
    p_sub = target(row)
    k_sub, _ = _commit_http(client, runtime, f"/materials/{m_id}/submissions", p_sub, MARKETING, version=1)

    before = _snapshot(runtime.store)

    def read_worker(idx: int) -> tuple[int, str]:
        if idx % 3 == 0:
            res = service.lookup_command_receipt(
                marketing, operation=CREATE, aggregate_id=m_id,
                expected_version=0, idempotency_key=k_create, payload=p_create,
            )
            if res["kind"] == "accepted":
                res["result"]["allowed_actions"].append("mutate-in-thread")
            return idx, res["kind"]
        if idx % 3 == 1:
            res = service.lookup_command_receipt(
                marketing, operation=SUBMIT, aggregate_id=m_id,
                expected_version=1, idempotency_key=k_sub, payload=p_sub,
            )
            return idx, res["kind"]
        # Cross-actor / miss lookup
        res = service.lookup_command_receipt(
            reviewer, operation=DECIDE, aggregate_id=m_id,
            expected_version=2, idempotency_key=f"ux5-miss-{idx:04d}",
            payload={**target(row), "decision": "approve", "reason": "x", "evidence_asset_id": str(uuid4())},
        )
        return idx, res["kind"]

    with ThreadPoolExecutor(max_workers=12) as pool:
        outcomes = list(pool.map(read_worker, range(48)))

    for idx, kind in outcomes:
        assert kind == ("unknown" if idx % 3 == 2 else "accepted")
    _assert_zero_delta(runtime.store, before)

    # Concurrent readers alongside one valid commit and one stale-version failure observe no partial state
    approve_payload = {
        **target(row), "decision": "approve", "reason": "並行核准",
        "evidence_asset_id": asset(client, "並行核准證據", REVIEWER)["asset_id"],
    }
    approve_key = f"ux5-conc-approve:{uuid4()}"

    def commit_approve():
        return write(client, f"/materials/{m_id}/decisions", approve_payload, REVIEWER, version=2, key=approve_key).status_code

    def failing_stale_submit():
        return write(client, f"/materials/{m_id}/submissions", p_sub, MARKETING, version=99, key=f"ux5-conc-fail:{uuid4()}").status_code

    def poll_approve(_i: int) -> str:
        res = service.lookup_command_receipt(
            reviewer, operation=DECIDE, aggregate_id=m_id,
            expected_version=2, idempotency_key=approve_key, payload=approve_payload,
        )
        assert res["kind"] in {"unknown", "accepted"}
        if res["kind"] == "accepted":
            assert res["result"]["effective_revision"] == 1
            assert res["result"]["allowed_actions"] == []
        return res["kind"]

    with ThreadPoolExecutor(max_workers=10) as pool:
        f_commit = pool.submit(commit_approve)
        f_fail = pool.submit(failing_stale_submit)
        poll_results = list(pool.map(poll_approve, range(24)))
        assert f_commit.result() == 200
        assert f_fail.result() == 412

    assert all(kind in {"unknown", "accepted"} for kind in poll_results)
    final_check = service.lookup_command_receipt(
        reviewer, operation=DECIDE, aggregate_id=m_id,
        expected_version=2, idempotency_key=approve_key, payload=approve_payload,
    )
    assert final_check["kind"] == "accepted"
    assert final_check["result"]["effective_revision"] == 1
