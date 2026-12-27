"""UC-03-C. Exercise both production projections on every short history with a KYC refresh."""
from datetime import datetime, timedelta, timezone
from itertools import combinations, product
from types import SimpleNamespace

from longhao_platform.synthetic_projections import project_kyc_refresh_to_suitability_gate, project_suitability_gate
from modules.contracts_entitlements.ports import FakeGateDirectory
from modules.kyc_suitability.domain import SuitabilityAssessment, mark_standing_assessments_reassessment_due


SOLD = ("research_access", "leveraged_fx")
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def histories():
    # A rule may deny any subset (including none). An unattributed denial applies to all assessed codes.
    actions = ["refresh"]
    for codes in ((SOLD[0],), (SOLD[1],), SOLD, ("unsold",)):
        for size in range(len(codes) + 1):
            actions.extend((codes, denied) for denied in combinations(codes, size))
        actions.append((codes, None))
    for length in range(1, 5):
        for steps in product(actions, repeat=length):
            if "refresh" in steps:
                yield steps


def binding(**state):
    store = SimpleNamespace(**state)
    return SimpleNamespace(repository=SimpleNamespace(read=lambda reader: reader(store)))


def project(steps):
    app = SimpleNamespace(id="a", state="accepted_pending", suitability_assessment_id=None,
                          service_selections=[{"service_code": code} for code in SOLD])
    rows = {}
    gates = FakeGateDirectory()
    world = SimpleNamespace(tenant_id="t", service=lambda module, port: gates, modules={
        "M01": binding(applications={("t", "a"): app}, inbox={}),
        "M03": binding(assessments=rows, submissions={("t", "s"): SimpleNamespace(application_id="a")}),
    })
    # Independent oracle: only coverage since the last refresh matters, regardless of the decision.
    covered = set()
    for index, step in enumerate(steps):
        now = START + timedelta(days=index)
        if step == "refresh":
            covered.clear()
            mark_standing_assessments_reassessment_due(list(rows.values()), now)
            versions = [row.version for row in rows.values()]
            assert versions == sorted(set(versions)), steps
            project_kyc_refresh_to_suitability_gate(world, {"payload": {"submission_id": "s"}})
            continue

        codes, denied = step
        covered.update(codes)
        row = SuitabilityAssessment(
            id=str(index), tenant_id="t", application_id="a", customer_id="c", kyc_submission_id="s",
            questionnaire_version="q", rule_version="v", assessed_at=now, service_codes=list(codes),
            version=max((old.version for old in rows.values()), default=0) + 1,
            status="suitable" if denied == () else "not_suitable",
            service_decisions=None if denied is None else {
                code: "not_suitable" if code in denied else "suitable" for code in codes
            },
        )
        rows["t", row.id] = row
        app.suitability_assessment_id = row.id
        project_suitability_gate(world, {"payload": {
            "application_id": "a", "assessment_id": row.id, "state": row.status,
        }})
    return gates.suitability_port().current("t", "a"), set(SOLD) - covered


def test_every_sold_service_requires_reassessment_after_refresh():
    leaks, unclassified = [], []
    total = 0
    for steps in histories():
        total += 1
        gate, missing = project(steps)
        if gate is None:  # No assessment of a sold service yet. M02 refuses a missing gate.
            continue
        denied = gate.denied_services or frozenset()
        due, unseen = gate.reassessment_due_services, gate.unassessed_services
        assert denied.isdisjoint(due) and unseen.isdisjoint(denied | due), steps
        if missing - denied - due - unseen:
            unclassified.append(steps)
        if missing and gate.ready_for_acceptance():
            leaks.append(steps)

    assert total == 12_870
    assert not leaks, (len(leaks), leaks[:2])
    assert not unclassified, (len(unclassified), unclassified[:2])


def test_joint_denial_preserves_original_decisions_across_refresh_and_revision_round_trip():
    import json
    from modules.kyc_suitability.postgres_repository import _encode, _unpack

    codes = ["RESEARCH_ACCESS", "leveraged_fx", "third"]
    decisions = dict(zip(codes, ("suitable", "not_suitable", "conditional"), strict=True))
    row = SuitabilityAssessment(
        id="joint", tenant_id="t", application_id="a", customer_id="c", kyc_submission_id="s",
        questionnaire_version="q", rule_version="v", assessed_at=START, status="not_suitable",
        service_codes=codes, service_decisions=decisions.copy(),
    )
    key = ("t", row.id)
    original = _encode(key, row)
    assert b'"reassessment_due_services"' not in original
    restored = _unpack(json.loads(original))
    assert _encode(*restored) == original

    mark_standing_assessments_reassessment_due([restored[1]], START + timedelta(days=1))
    saved = _encode(*restored)
    _, refreshed = _unpack(json.loads(saved))
    assert refreshed.reassessment_due_services == frozenset({"research_access", "third"})
    assert refreshed.status == "not_suitable" and refreshed.denied_services == {"leveraged_fx"}
    assert refreshed.service_decisions == decisions and refreshed.version == row.version + 1
    assert not mark_standing_assessments_reassessment_due([refreshed], START + timedelta(days=2))
    assert _encode(key, refreshed) == saved
