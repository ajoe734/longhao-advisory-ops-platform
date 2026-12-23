"""S18.2 usage reviews through the mounted application: bootstrap, create_app, middleware and router.

`memory` is the default composition. `postgres` runs every numbered migration on a disposable
PostgreSQL 16+ and adds the event proposed in persistence-contract.md through the host's own
`event_registry_path`, because events/registry.json has none for a deviation yet. The channel
source, attachments and people are synthetic. A missing PostgreSQL fails, it never skips.
"""
import hashlib
from contextlib import contextmanager
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID as TENANT
from modules.compliance.service import USE
from modules.compliance.usage_review import CLOSE, RECHECK, STATE_FIELDS, TAKEDOWN, UsageReadback
from qa.test_ux_v4_compliance import (
    AUDITOR, MARKETING, PREFIX, REVIEWER, SUPERVISOR, asset, checked, decision, draft, problem, read, schemas, target,
    use, write,
)
from tests.modules.compliance.test_ux5_postgres_recovery import OTHER, Issuer as RecoveryIssuer, config, counts, lookup
from tests.modules.compliance.test_ux5_receipt_native_http import UNKNOWN
from tests.modules.compliance.test_ux5_usage_review import APPROVED, REWRITTEN, ChannelSource, page, stopped
from tests.modules.compliance.test_ux5_usage_review_postgres import cluster, denials, fresh, proposed

BOTH, OUTSIDER = "dual-role", "outsider"
PLACEMENT = "synthetic-event-01"
ROUTES = {
    USE: "/uses", TAKEDOWN: "/usage-review/takedowns", RECHECK: "/usage-review/takedown-checks",
    CLOSE: "/usage-review/closures",
}


class Issuer(RecoveryIssuer):
    """The outsider holds every UC-18 staff role, in the other tenant."""

    def authenticate(self, request):
        if request.headers.get("authorization") == f"Bearer synthetic-{OUTSIDER}":
            headers = {"authorization": f"Bearer synthetic-{BOTH}"}
            return replace(super().authenticate(replace(request, headers=headers)), tenant_id=OTHER)
        return super().authenticate(request)


class Site:
    """Every state change and every read goes through the mounted routes."""

    def __init__(self, client, source, db=None):
        self.client, self.source, self.db = client, source, db
        self.store = client.app.state.runtime.store

    def written(self):
        return counts(self.db) if self.db else (
            [row for row in self.store.audits() if row.outcome == "success"], self.store.outbox(),
            dict(self.store._receipts))

    def denied(self):
        return denials(self.db) if self.db else sum(row.outcome == "denied" for row in self.store.audits())

    def approved(self):
        body = {**draft(self.client, APPROVED), "purpose": "advertisement", "channel": "website"}
        view = write(self.client, "/materials", body).json()
        path, row = "/materials/" + view["id"], view["versions"][0]
        assert write(self.client, path + "/submissions", target(row), version=1).status_code == 200
        response = decision(self.client, path + "/decisions", row, 2, "approve")
        assert response.status_code == 200, response.text
        return response.json()

    def publish(self, view, *pages):
        self.source.pages[PLACEMENT] = UsageReadback(TENANT, UUID(view["id"]), "synthetic-readback-1", pages)

    def send(self, name, uid, body, actor, version, *, key=None):
        return write(self.client, f"/materials/{uid}{ROUTES[name]}", body, actor, version=version, key=key)

    def review(self, uid, actor=AUDITOR):
        response = read(self.client, f"/materials/{uid}/usage-review", actor)
        return checked(response, 200, None)

    def deviate(self, actor=MARKETING):
        """A matching use first, then a rewritten page found under the same approval."""
        view = self.approved()
        row = view["versions"][0]
        for content in (APPROVED, REWRITTEN):
            self.publish(view, page(placement=PLACEMENT, content=content))
            response = self.send(USE, view["id"], use(self.client, row), actor, view["version"])
            assert response.status_code == 201, response.text
            view = response.json()
        return view, self.review(view["id"])

    def body(self, name, review):
        [case] = review["deviations"]
        ids = {"case_id": case["id"], "target_id": case["targets"][0]["id"]}
        return {
            TAKEDOWN: {**ids, "reason": "合成止用原因"}, RECHECK: ids,
            CLOSE: {"case_id": case["id"], "reason": "合成複驗結論",
                    "evidence_asset_id": asset(self.client, f"合成複驗依據 {uuid4()}", REVIEWER)["asset_id"]},
        }[name]

    def step(self, name, review, actor, *, key=None):
        response = self.send(name, review["material_id"], self.body(name, review), actor, review["version"], key=key)
        return checked(response, 200, None)

    def take_down(self, review, actor=SUPERVISOR):
        review = self.step(TAKEDOWN, review, actor)
        self.source.results[PLACEMENT] = stopped()
        return self.step(RECHECK, review, actor)


@contextmanager
def mounted(settings=None, db=None):
    source = ChannelSource()
    host = type("Host", (PlatformRuntime,), {"compliance_usage_source": source})
    runtime = host.bootstrap(settings or PlatformConfig(environment="test"), authenticator=Issuer())
    with TestClient(create_app(runtime)) as client:
        yield Site(client, source, db)


def durable(root, registry):
    return replace(config(root), event_registry_path=registry)


@pytest.fixture(scope="module", params=["memory", "postgres"])
def application(request):
    settings = db = None
    if request.param == "postgres":
        root, db = request.getfixturevalue("cluster")
        settings = durable(root, request.getfixturevalue("proposed"))
    with mounted(settings, db) as value:
        yield value


@pytest.fixture
def site(application):
    """Every case creates its own materials, so one application per storage serves them all."""
    for record in vars(application.source).values():
        record.clear()
    return application


def test_a_deviation_is_recorded_and_read_back_with_both_contents(site, schemas):
    view = site.approved()
    row = view["versions"][0]
    site.publish(view, page(placement=PLACEMENT, content=REWRITTEN))
    body = use(site.client, row)
    recorded = checked(site.send(USE, view["id"], body, MARKETING, 3), 201, schemas, "ComplianceMaterial")
    # The published material has no field for a deviation, and it does not count as a use.
    assert recorded["version"] == 4 and recorded["uses"] == recorded["metrics_by_source"] == []
    assert USE not in recorded["allowed_actions"]

    response = read(site.client, f"/materials/{view['id']}/usage-review", REVIEWER)
    review = checked(response, 200, schemas)
    assert response.headers["Cache-Control"] == "no-store" and response.headers["X-Tenant-Id"] == str(TENANT)
    assert review["material_id"] == view["id"] and review["version"] == 4 and review["new_use_blocked"]
    [case] = review["deviations"]
    assert case["state"] == "open" and case["use"]["evidence"]["asset_id"] == body["evidence_asset_id"]
    assert {key: case["approval"][key] for key in target(row)} == target(row)
    assert case["approval"]["decision"] == row["decisions"][0]
    assert case["approval"]["content_sha256"] == hashlib.sha256(APPROVED.encode()).hexdigest()
    [found] = case["observations"]
    assert found["content"] == REWRITTEN and found["differences"] == ["content"]
    assert found["content_sha256"] == hashlib.sha256(REWRITTEN.encode()).hexdigest()
    # The approved text itself stays with its revision.
    shown = checked(read(site.client, "/materials/" + view["id"], REVIEWER), 200, schemas, "ComplianceMaterial")
    assert shown["versions"][0] == row and row["content"] == APPROVED
    for reader in (MARKETING, SUPERVISOR, AUDITOR):
        assert site.review(view["id"], reader) == review
    assert set(review["policy_status"].values()) == {"TBD"}


def test_new_use_stays_refused_after_a_takedown_and_history_is_unchanged(site):
    view, opened = site.deviate()
    path = "/materials/" + view["id"]
    assert [item["content_status"] for item in opened["uses"]] == ["matched", "deviated"]

    def refused(review):
        rows, reads = site.written(), len(site.source.reads)
        response = site.send(USE, view["id"], use(site.client, view["versions"][0]), MARKETING, review["version"])
        problem(response, 409, "COMPLIANCE_USAGE_DEVIATION_OPEN")
        assert site.written() == rows and len(site.source.reads) == reads

    site.publish(view, page(placement=PLACEMENT))
    refused(opened)
    requested = site.step(TAKEDOWN, opened, MARKETING)
    assert requested["deviations"][0]["targets"][0]["status"] == "unknown"
    refused(requested)
    site.source.results[PLACEMENT] = stopped()
    confirmed = site.step(RECHECK, requested, SUPERVISOR)
    assert confirmed["deviations"][0]["targets"][0]["status"] == "stopped"
    refused(confirmed)
    assert confirmed == site.review(view["id"])

    material = read(site.client, path).json()
    assert confirmed["uses"] == opened["uses"]
    for key in ("uses", "metrics_by_source", "versions"):
        assert material[key] == view[key]
    for key in ("id", "use", "approval", "observations", "opened_at"):
        assert confirmed["deviations"][0][key] == opened["deviations"][0][key]

    # Only the independent review lifts the block. The same history remains.
    closed = site.step(CLOSE, confirmed, REVIEWER)
    assert closed["deviations"][0]["state"] == "closed" and not closed["new_use_blocked"]
    assert closed["uses"] == opened["uses"]
    response = site.send(USE, view["id"], use(site.client, view["versions"][0]), MARKETING, closed["version"])
    assert response.status_code == 201 and response.json()["uses"][:-1] == view["uses"]


def test_the_recorder_cannot_close_and_another_reviewer_can(site):
    # The recorder also holds both reviewing roles, so only independence can refuse them.
    view, review = site.deviate(BOTH)
    problem(site.send(CLOSE, view["id"], site.body(CLOSE, review), REVIEWER, review["version"]),
            409, "COMPLIANCE_TAKEDOWN_INCOMPLETE")
    review = site.take_down(review)
    rows, denied = site.written(), site.denied()
    for actor in (BOTH, SUPERVISOR):  # The supervisor requested the takedown.
        problem(site.send(CLOSE, view["id"], site.body(CLOSE, review), actor, review["version"]),
                403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")
    assert site.written() == rows and site.denied() == denied + 2
    assert site.review(view["id"]) == review
    closed = site.step(CLOSE, review, REVIEWER)
    closure = closed["deviations"][0]["closure"]
    assert closure["actor_id"] not in {review["deviations"][0]["use"]["actor_id"], None}
    assert closure["actor_id"] == read(site.client, "/materials", REVIEWER).headers["X-Actor-Id"]
    problem(site.send(CLOSE, view["id"], site.body(CLOSE, closed), REVIEWER, closed["version"]),
            409, "COMPLIANCE_DEVIATION_CLOSED")


@pytest.mark.parametrize("name,actor", [(USE, MARKETING), (TAKEDOWN, SUPERVISOR), (RECHECK, SUPERVISOR), (CLOSE, REVIEWER)])
def test_if_match_is_required_well_formed_and_current(site, name, actor):
    if name == USE:
        view = site.approved()
        site.publish(view, page(placement=PLACEMENT, content=REWRITTEN))
        body, review = use(site.client, view["versions"][0]), site.review(view["id"])
    else:
        view, review = site.deviate()
        if name == RECHECK:
            review = site.step(TAKEDOWN, review, SUPERVISOR)
        elif name == CLOSE:
            review = site.take_down(review)
        site.source.results[PLACEMENT] = stopped()
        body = site.body(name, review)
    version = review["version"]
    rows = site.written(), site.denied(), len(site.source.reads), len(site.source.lookups)

    def attempt(etag):
        headers = {"Authorization": f"Bearer synthetic-{actor}", "Idempotency-Key": str(uuid4())}
        if etag is not None:
            headers["If-Match"] = etag
        return site.client.post(f"{PREFIX}/materials/{view['id']}{ROUTES[name]}", json=body, headers=headers)

    problem(attempt(None), 428, "COMPLIANCE_IF_MATCH_REQUIRED")
    for malformed in ("", "*", str(version), f'W/"{version}"', f'"{version}', '"0"', f'"0{version}"', '"-1"',
                      f'"{version}", "{version}"', '"abc"', '"' + "9" * 19 + '"'):
        problem(attempt(malformed), 422, "COMPLIANCE_ETAG_INVALID")
    for stale in (version - 1, version + 1):
        problem(attempt(f'"{stale}"'), 412, "STALE_AGGREGATE_VERSION")
    assert (site.written(), site.denied(), len(site.source.reads), len(site.source.lookups)) == rows
    assert site.review(view["id"]) == review
    accepted = attempt(f'"{version}"')
    assert accepted.is_success and accepted.headers["ETag"] == f'"{version + 1}"'


def commands(site):
    """The whole review with its original requests, as a caller would keep them."""
    sent = []

    def commit(name, uid, body, actor, version):
        key = str(uuid4())
        response = site.send(name, uid, body, actor, version, key=key)
        assert response.is_success and response.headers["Idempotency-Replayed"] == "false", response.text
        sent.append(((name, uid, body, actor, version), key, response.status_code, response.json()))
        return response.json()

    view = site.approved()
    site.publish(view, page(placement=PLACEMENT, content=REWRITTEN))
    commit(USE, view["id"], use(site.client, view["versions"][0]), MARKETING, 3)
    site.source.results[PLACEMENT] = stopped()
    review = site.review(view["id"])
    for name, actor in ((TAKEDOWN, SUPERVISOR), (RECHECK, SUPERVISOR), (CLOSE, REVIEWER)):
        review = commit(name, view["id"], site.body(name, review), actor, review["version"])
        assert review == site.review(view["id"])
    return sent


def replayed(site, sent):
    reads = len(site.source.reads), len(site.source.lookups)
    for request, key, status, original in sent:
        name, uid, body, actor, version = request
        again = site.send(*request, key=key)
        assert (again.status_code, again.json()) == (status, original)
        assert again.headers["Idempotency-Replayed"] == "true"
        assert again.headers["ETag"] == f'"{original["version"]}"'
        changed = {**body, "placement_ref": "changed"} if name == USE else {**body, "case_id": str(uuid4())}
        problem(site.send(name, uid, changed, actor, version, key=key), 409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert (len(site.source.reads), len(site.source.lookups)) == reads


def test_the_original_key_returns_the_original_result_only(site):
    sent = commands(site)
    rows = site.written()
    replayed(site, sent)
    for (name, uid, body, actor, version), *_ in sent:
        for key in ("", "short", "bad key with spaces"):
            response = site.client.post(f"{PREFIX}/materials/{uid}{ROUTES[name]}", json=body, headers={
                "Authorization": f"Bearer synthetic-{actor}", "If-Match": f'"{version}"', "Idempotency-Key": key})
            problem(response, 428, "IDEMPOTENCY_KEY_REQUIRED")
        # No receipt rule exists for these results yet. The original key above is the recovery path.
        assert lookup(site.client, dict(operation=name, aggregate_id=uid, expected_version=version,
                                        idempotency_key=sent[0][1], payload=body), actor) == UNKNOWN
    assert site.written() == rows


def test_roles_and_tenants_learn_nothing_about_a_review(site):
    view, review = site.deviate()
    review = site.take_down(review)
    known, absent = view["id"], str(uuid4())
    bodies = {name: site.body(name, review) for name in (TAKEDOWN, RECHECK, CLOSE)}
    bodies[USE] = use(site.client, view["versions"][0])
    rows, calls = site.written(), (len(site.source.reads), len(site.source.lookups))

    def same(status, code, attempt):
        answers = []
        for uid in (known, absent):
            response = attempt(uid)
            problem(response, status, code)
            assert "etag" not in response.headers
            answers.append({key: value for key, value in response.json().items() if key != "correlation_id"})
        assert answers[0] == answers[1]
        assert known not in str(answers) and review["deviations"][0]["id"] not in str(answers)

    def viewed(actor):
        return lambda uid: read(site.client, f"/materials/{uid}/usage-review", actor)

    def sent(name, actor):
        return lambda uid: site.send(name, uid, bodies[name], actor, review["version"])

    same(404, "COMPLIANCE_MATERIAL_NOT_FOUND", viewed(OUTSIDER))
    for name in ROUTES:
        same(404, "COMPLIANCE_MATERIAL_NOT_FOUND", sent(name, OUTSIDER))
    for actor in ("sales", "customer-care", "nonhuman-reviewer"):
        code = "COMPLIANCE_PRINCIPAL_TYPE_DENIED" if actor == "nonhuman-reviewer" else "AUTHORIZATION_DENIED"
        same(403, code, viewed(actor))
        for name in (TAKEDOWN, RECHECK, CLOSE):
            same(403, code, sent(name, actor))
    for name in ROUTES:
        same(403, "AUTHORIZATION_DENIED", sent(name, AUDITOR))
    same(403, "AUTHORIZATION_DENIED", sent(CLOSE, MARKETING))
    same(403, "AUTHORIZATION_DENIED", sent(USE, REVIEWER))
    same(401, "AUTHENTICATION_REQUIRED", viewed("nobody"))
    same(401, "AUTHENTICATION_REQUIRED", sent(CLOSE, "nobody"))
    assert site.written() == rows and (len(site.source.reads), len(site.source.lookups)) == calls
    assert site.review(known) == review
    assert read(site.client, "/materials", OUTSIDER).json() == {"items": [], "next_cursor": None}


def test_refusals_keep_the_state_and_the_original_key(site):
    view, review = site.deviate()
    uid, version = view["id"], review["version"]
    takedown, recheck = site.body(TAKEDOWN, review), site.body(RECHECK, review)
    rows = site.written()
    for name, body, status, code in (
        (TAKEDOWN, recheck, 422, "COMPLIANCE_INVALID_REQUEST"),
        (TAKEDOWN, {**takedown, "reason": "  "}, 422, "COMPLIANCE_REQUIRED_TEXT"),
        (TAKEDOWN, {**takedown, "stopped_at": "2026-01-01T00:00:00Z"}, 422, "COMPLIANCE_INVALID_REQUEST"),
        (TAKEDOWN, [], 422, "COMPLIANCE_INVALID_REQUEST"),
        (TAKEDOWN, {**takedown, "case_id": str(uuid4())}, 404, "COMPLIANCE_DEVIATION_NOT_FOUND"),
        (TAKEDOWN, {**takedown, "target_id": str(uuid4())}, 404, "COMPLIANCE_TAKEDOWN_TARGET_NOT_FOUND"),
        (RECHECK, recheck, 409, "COMPLIANCE_TAKEDOWN_NOT_REQUESTED"),
    ):
        problem(site.send(name, uid, body, SUPERVISOR, version), status, code)
    invalid = site.client.post(f"{PREFIX}/materials/{uid}{ROUTES[TAKEDOWN]}", content=b"{", headers={
        "Authorization": f"Bearer synthetic-{SUPERVISOR}", "If-Match": f'"{version}"', "Idempotency-Key": str(uuid4())})
    problem(invalid, 400, "COMPLIANCE_INVALID_JSON")
    assert site.written() == rows

    review = site.step(TAKEDOWN, review, SUPERVISOR)
    problem(site.send(TAKEDOWN, uid, takedown, MARKETING, review["version"]),
            409, "COMPLIANCE_TAKEDOWN_ALREADY_REQUESTED")
    rows, key = site.written(), str(uuid4())
    for result, code in ((RuntimeError("synthetic outage"), "COMPLIANCE_USAGE_SOURCE_UNAVAILABLE"),
                         (stopped(channel="email"), "COMPLIANCE_USAGE_SOURCE_INVALID")):
        site.source.results[PLACEMENT] = result
        response = site.send(RECHECK, uid, recheck, SUPERVISOR, review["version"], key=key)
        problem(response, 503, code)
        assert response.json()["retryable"] and "synthetic outage" not in response.text
    assert site.written() == rows and site.review(uid) == review
    site.source.results[PLACEMENT] = stopped()
    review = site.step(RECHECK, review, SUPERVISOR, key=key)
    problem(site.send(RECHECK, uid, recheck, SUPERVISOR, review["version"]),
            409, "COMPLIANCE_TAKEDOWN_ALREADY_CONFIRMED")


def test_a_matched_use_keeps_the_published_shape_in_every_response(site, schemas):
    view = site.approved()
    site.publish(view, page(placement=PLACEMENT))
    body, key = use(site.client, view["versions"][0]), str(uuid4())
    used = checked(site.send(USE, view["id"], body, MARKETING, 3, key=key), 201, schemas, "ComplianceMaterial")
    again = site.send(USE, view["id"], body, MARKETING, 3, key=key)
    assert again.json() == used and again.headers["Idempotency-Replayed"] == "true"
    found = lookup(site.client, dict(operation=USE, aggregate_id=view["id"], expected_version=3,
                                     idempotency_key=key, payload=body))
    assert found["kind"] == "accepted" and found["result"] == {**used, "allowed_actions": []}
    assert not {"usage_review", *STATE_FIELDS} & used.keys()
    [use_row] = site.review(view["id"])["uses"]
    assert use_row["content_status"] == "matched"
    assert use_row["match"]["observations"][0]["content"] == APPROVED


def test_without_a_host_source_the_default_mount_reports_unverified(schemas):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=Issuer())
    with TestClient(create_app(runtime)) as client:
        site = Site(client, None)
        view = site.approved()
        body = use(client, view["versions"][0])
        for name in ("usage_source", "content_sha256", "publications"):
            problem(site.send(USE, view["id"], {**body, name: APPROVED}, MARKETING, 3),
                    422, "COMPLIANCE_INVALID_REQUEST")
        checked(site.send(USE, view["id"], body, MARKETING, 3), 201, schemas, "ComplianceMaterial")
        review = site.review(view["id"])
        assert [item["content_status"] for item in review["uses"]] == ["content_unverified"]
        assert review["deviations"] == [] and not review["new_use_blocked"]


def _rebuilt(root, registry, sent):
    """A new process has a new application, connection and source. Only PostgreSQL carries over."""
    with mounted(durable(root, registry)) as site:
        uid = sent[0][0][1]
        before = site.review(uid), read(site.client, "/materials/" + uid).json()
        replayed(site, sent)
        assert (site.review(uid), read(site.client, "/materials/" + uid).json()) == before
        assert not site.store.audits() and not site.store.outbox()
        return before


def test_a_rebuilt_service_reads_the_same_review_from_postgres(cluster, proposed):
    root, db = cluster
    with mounted(durable(root, proposed), db) as site:
        view, review = site.deviate()
        review = site.step(TAKEDOWN, review, SUPERVISOR)
        sent = commands(site)
        uid = sent[0][0][1]
        expected = site.review(uid), read(site.client, "/materials/" + uid).json()
    stored = counts(db)
    assert fresh(_rebuilt, root, proposed, sent) == expected
    assert expected[0]["deviations"][0]["state"] == "closed" and counts(db) == stored
    # An unfinished review continues in the next service under its original request.
    with mounted(durable(root, proposed), db) as site:
        assert site.review(view["id"]) == review
        problem(site.send(USE, view["id"], use(site.client, view["versions"][0]), MARKETING, review["version"]),
                409, "COMPLIANCE_USAGE_DEVIATION_OPEN")
        site.source.results[PLACEMENT] = stopped()
        finished = site.step(CLOSE, site.step(RECHECK, review, SUPERVISOR), REVIEWER)
        requested = review["deviations"][0]["targets"][0]["takedown"]["request_id"]
        assert [item["request_id"] for item in site.source.lookups] == [requested]
        assert finished["deviations"][0]["state"] == "closed"


def test_postgres_refuses_deviations_until_their_event_is_published(cluster):
    root, db = cluster
    with mounted(config(root), db) as site:
        view = site.approved()
        rows = site.written()
        site.publish(view, page(placement=PLACEMENT, content=REWRITTEN))
        code = "COMPLIANCE_USAGE_REVIEW_PERSISTENCE_UNAVAILABLE"
        problem(site.send(USE, view["id"], use(site.client, view["versions"][0]), MARKETING, 3), 503, code)
        ids = {"case_id": str(uuid4()), "target_id": str(uuid4())}
        for name, body in ((TAKEDOWN, {**ids, "reason": "合成原因"}), (RECHECK, ids),
                           (CLOSE, {"case_id": ids["case_id"], "reason": "合成原因", "evidence_asset_id": str(uuid4())})):
            problem(site.send(name, view["id"], body, REVIEWER, 3), 503, code)
        assert site.written() == rows
        review = site.review(view["id"])
        assert review["version"] == 3 and review["uses"] == review["deviations"] == []
