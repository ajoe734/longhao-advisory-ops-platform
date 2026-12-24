"""UC-03-B/C: committed evaluations against synthetic contract links. Nothing is written back."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
from psycopg.conninfo import make_conninfo
import pytest

from database.tools.verify_database import numbered_migrations
from longhao_platform.contracts import ROOT, EventCatalog
from longhao_platform.types import PlatformError
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION, ServiceCapabilityGate
from modules.kyc_suitability.domain import ActorContext, DependencyUnavailableError, ForbiddenError
from modules.kyc_suitability.postgres_repository import PostgresRepository
from modules.kyc_suitability.repository import InMemoryRepository, StoreState
from modules.matching.domain import Inputs, Profile
from modules.matching.service import MatchingService
from modules.matching.service_impact import ContractLink, ContractLinkSnapshot, UpgradeLink
from qa.test_ux_v4_matching import CompanyAuthorityFixture, catalog
from tests.modules.matching.test_ux5_postgres_recovery import FixturePorts, _revisions
from tests.modules.people.test_ux5_postgres_recovery import _cluster


NOW = datetime(2026, 12, 23, 1, 0, 0, 123456, tzinfo=timezone.utc)
TENANT, OTHER, CUSTOMER, PACKAGE = (str(UUID(int=i)) for i in (601, 602, 603, 604))
STAFF = ActorContext(TENANT, str(UUID(int=605)), frozenset({"suitability_reviewer"}), purpose="suitability_review")
CONTRACT_A, CONTRACT_B, UPGRADE = UUID(int=701), UUID(int=702), UUID(int=703)
LISTS = ("affected_contracts", "unaffected_contracts", "other_contracts", "ended_contracts", "upgrade_requests")


class Sources:
    """Owner projections: one corrected Profile and one catalog, both replaceable between runs."""

    def __init__(self):
        self.listings, self.offers = catalog({"configuration": {"package_id": PACKAGE}}, NOW)
        self.profile = Profile("assessment", "1", "suitable", NOW + timedelta(days=2), frozenset({"low", "moderate"}),
                               frozenset(), frozenset(), frozenset({"RESEARCH_ACCESS"}))

    def read(self, tenant_id, customer_id):
        if customer_id != CUSTOMER:
            return Inputs(False, None, None, None)
        return Inputs(True, self.profile, self.listings, self.offers)

    def subscribed_portfolios(self, tenant_id, handoff_id):
        return frozenset()

    def correct(self, **changes):
        self.profile = replace(self.profile, version=str(int(self.profile.version) + 1), **changes)

    def relist(self, ref, **changes):
        self.listings = tuple(replace(row, **changes) if row.portfolio_ref == ref else row for row in self.listings)


class Links:
    is_fake = True

    def __init__(self):
        self.calls = []
        self.contracts = (contract(CONTRACT_A, "model-a"), contract(CONTRACT_B, "model-b"))
        self.upgrades = ()
        self.result = self.snapshot

    def snapshot(self, request):
        return ContractLinkSnapshot(
            request=request, source_version=4, observed_at=NOW - timedelta(minutes=1),
            valid_until=NOW + timedelta(minutes=1), complete=True, contracts=self.contracts, upgrades=self.upgrades,
        )

    def read(self, request):
        self.calls.append(request)
        return self.result(request)


def contract(reference, *refs, status="effective"):
    return ContractLink(TENANT, CUSTOMER, reference, 3, status, refs)


def upgrade(*refs, preceding=CONTRACT_A):
    return UpgradeLink(TENANT, CUSTOMER, UPGRADE, 1, preceding, refs)


def build(repository, sources, links, authority=None):
    if authority is None:
        authority = CompanyAuthorityFixture()
        authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
        authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = replace(
            authority.rows[MODEL_SIGNAL_SUBSCRIPTION], tenant_id=UUID(TENANT))
    return MatchingService(repository, sources, service_capabilities=ServiceCapabilityGate(authority),
                           catalog=EventCatalog.load(ROOT / "events/registry.json"), clock=lambda: NOW, contract_links=links), authority


@pytest.fixture
def matching():
    sources, links = Sources(), Links()
    service, authority = build(InMemoryRepository(), sources, links)
    evaluate(service)
    return SimpleNamespace(service=service, sources=sources, links=links, authority=authority)


def evaluate(service):
    service.refresh_tracked([(TENANT, CUSTOMER)], tenant_id=TENANT)


def impact(service, previous=1, current=2, actor=STAFF, customer=CUSTOMER):
    return service.contract_impact(actor, customer, previous_version=previous, current_version=current)


def ids(data, name):
    assert data[name]["count"] == len(data[name]["items"])
    return [row["id"] for row in data[name]["items"]]


def only_portfolio(data, name):
    row, = data[name]["items"]
    portfolio, = row["portfolios"]
    return portfolio


def assert_unknown(data, reason):
    assert (data["status"], data["reason"]) == ("unknown", reason)
    assert data["association_snapshot"] is None and all(data[name] is None for name in LISTS)
    assert not any(str(ref) in str(data) for ref in (CONTRACT_A, CONTRACT_B, UPGRADE))


def test_correction_lists_only_the_contract_whose_portfolio_lost_support(matching):
    matching.sources.correct(allowed_risks=frozenset({"low"}))
    evaluate(matching.service)
    data = impact(matching.service)
    assert (data["status"], data["reason"]) == ("known", None)
    assert ids(data, "affected_contracts") == [str(CONTRACT_B)]
    assert ids(data, "unaffected_contracts") == [str(CONTRACT_A)]
    assert only_portfolio(data, "affected_contracts") == {
        "portfolio_ref": "model-b", "affected": True, "follow_up": "contract_adjustment_review",
        "previous": {"conclusion": "supported", "reason": "meets_versioned_rules"},
        "current": {"conclusion": "not_supported", "reason": "risk_outside_profile"},
    }
    assert only_portfolio(data, "unaffected_contracts")["follow_up"] is None
    assert [(data[side]["evaluation_version"], data[side]["profile_version"]) for side in ("previous", "current")] == [
        (1, "1"), (2, "2"),
    ]
    changed = {row["portfolio_ref"]: row["changed"] for row in data["portfolios"]}
    assert changed["model-b"] and not changed["model-a"]
    request, = matching.links.calls
    assert (request.context, request.customer_id) == (STAFF, CUSTOMER)
    assert (request.previous_version, request.current_version) == (1, 2)


def test_model_risk_revision_affects_its_contract(matching):
    matching.sources.relist("model-a", listing_version=2, risk_level="high")
    evaluate(matching.service)
    data = impact(matching.service)
    assert ids(data, "affected_contracts") == [str(CONTRACT_A)]
    row = next(row for row in data["portfolios"] if row["portfolio_ref"] == "model-a")
    assert (row["previous"]["listing_version"], row["previous"]["risk_level"]) == (1, "low")
    assert (row["current"]["listing_version"], row["current"]["risk_level"]) == (2, "high")


def test_only_the_affected_part_of_a_contract_is_marked(matching):
    matching.links.contracts = (contract(CONTRACT_A, "model-a", "model-b"),)
    matching.sources.correct(allowed_risks=frozenset({"low"}))
    evaluate(matching.service)
    affected, = impact(matching.service)["affected_contracts"]["items"]
    assert [(row["portfolio_ref"], row["affected"]) for row in affected["portfolios"]] == [
        ("model-a", False), ("model-b", True),
    ]


@pytest.mark.parametrize("change, reason, affected", [
    (lambda s: s.correct(valid_until=None), "profile_expired_or_incomplete", [CONTRACT_A, CONTRACT_B]),
    (lambda s: s.correct(state="needs_review"), "profile_incomplete", [CONTRACT_A, CONTRACT_B]),
    (lambda s: setattr(s, "listings", None), "source_unavailable", [CONTRACT_A, CONTRACT_B]),
    (lambda s: s.relist("model-b", risk_as_of=NOW - timedelta(days=31)), "risk_snapshot_unavailable", [CONTRACT_B]),
    (lambda s: setattr(s, "listings", s.listings[1:]), "portfolio_not_evaluated", [CONTRACT_B]),
    (lambda s: setattr(s, "listings", ()), "portfolio_not_evaluated", [CONTRACT_A, CONTRACT_B]),
])
def test_missing_evidence_waits_for_data_and_is_not_called_unsuitable(matching, change, reason, affected):
    change(matching.sources)
    evaluate(matching.service)
    data = impact(matching.service)
    assert ids(data, "affected_contracts") == [str(ref) for ref in affected]
    for row in data["affected_contracts"]["items"]:
        portfolio, = row["portfolios"]
        assert portfolio["current"] == {"conclusion": "undetermined", "reason": reason}
        assert portfolio["follow_up"] == "awaiting_data"
    assert "not_supported" not in str(data["affected_contracts"])


@pytest.mark.parametrize("state", ["not_suitable", "kyc_denied"])
def test_denial_applies_to_every_contract_in_force(matching, state):
    matching.sources.correct(state=state)
    evaluate(matching.service)
    data = impact(matching.service)
    assert ids(data, "affected_contracts") == [str(CONTRACT_A), str(CONTRACT_B)]
    for row in data["affected_contracts"]["items"]:
        assert row["portfolios"][0]["current"] == {"conclusion": "not_supported", "reason": "suitability_denied"}


@pytest.mark.parametrize("services, denied, expected", [
    (("RESEARCH_ACCESS",), {"leveraged_fx"}, ("undetermined", "service_not_denied", "own_terms_review")),
    (("RESEARCH_ACCESS", " Leveraged_FX "), {"leveraged_fx"}, ("not_supported", "suitability_denied", "contract_adjustment_review")),
    # Nothing ties the denial to a service, or nothing says what the contract covers. Neither may clear a contract.
    (("RESEARCH_ACCESS",), None, ("not_supported", "suitability_denied", "contract_adjustment_review")),
    ((), {"leveraged_fx"}, ("not_supported", "suitability_denied", "contract_adjustment_review")),
])
def test_a_denied_upgrade_service_leaves_the_original_contract_on_its_own_terms(matching, services, denied, expected):
    matching.links.contracts = (replace(contract(CONTRACT_A, "model-a"), service_codes=services),)
    matching.links.upgrades = (upgrade("model-b"),)
    matching.sources.correct(state="not_suitable", denied_services=None if denied is None else frozenset(denied))
    evaluate(matching.service)
    data = impact(matching.service)
    original = only_portfolio(data, "affected_contracts")
    assert (original["current"]["conclusion"], original["current"]["reason"], original["follow_up"]) == expected
    # The same denial still refuses the upgrade.
    assert only_portfolio(data, "upgrade_requests")["follow_up"] == "upgrade_not_supported"


def test_failed_upgrade_leaves_the_original_contract_on_its_own_conclusion(matching):
    matching.links.contracts = (contract(CONTRACT_A, "model-a"),)
    matching.links.upgrades = (upgrade("model-b"),)
    matching.sources.correct(allowed_risks=frozenset({"low"}))
    evaluate(matching.service)
    data = impact(matching.service)
    requested, = data["upgrade_requests"]["items"]
    assert (requested["id"], requested["preceding_contract_id"]) == (str(UPGRADE), str(CONTRACT_A))
    assert only_portfolio(data, "upgrade_requests")["current"]["conclusion"] == "not_supported"
    assert only_portfolio(data, "upgrade_requests")["follow_up"] == "upgrade_not_supported"
    assert ids(data, "affected_contracts") == [] and ids(data, "unaffected_contracts") == [str(CONTRACT_A)]


@pytest.mark.parametrize("change, reason", [
    (lambda s: setattr(s, "offers", tuple(replace(row, qualifications=frozenset({"professional"})) for row in s.offers)),
     "qualification_required"),
    (lambda s: s.relist("model-a", state="paused"), "listing_unavailable"),
])
def test_terms_on_sale_now_do_not_decide_a_contract_already_in_force(matching, change, reason):
    """The upgrade seeks today's offer of the same model. The signed contract is judged on its own terms."""
    matching.links.contracts = (contract(CONTRACT_A, "model-a"),)
    matching.links.upgrades = (upgrade("model-a"),)
    change(matching.sources)
    evaluate(matching.service)
    data = impact(matching.service)
    assert only_portfolio(data, "upgrade_requests")["current"] == {"conclusion": "not_supported", "reason": reason}
    original = only_portfolio(data, "affected_contracts")
    assert original["current"] == {"conclusion": "undetermined", "reason": reason}
    assert original["follow_up"] == "own_terms_review"


@pytest.mark.parametrize("ended", ["terminated", "expired"])
def test_recovered_conclusion_never_revives_an_ended_contract(matching, ended):
    matching.links.contracts = (contract(CONTRACT_A, "model-a", status=ended),
                                contract(CONTRACT_B, "model-b", status="suspended"))
    matching.sources.correct(state="not_suitable")
    evaluate(matching.service)
    matching.sources.correct(state="suitable")
    evaluate(matching.service)
    lost, recovered = impact(matching.service), impact(matching.service, 2, 3)
    assert ids(lost, "affected_contracts") == [str(CONTRACT_B)]
    assert ids(recovered, "affected_contracts") == []
    for data in (lost, recovered):
        assert data["ended_contracts"]["items"] == [
            {"id": str(CONTRACT_A), "version": 3, "status": ended, "portfolio_refs": ["model-a"]},
        ]
    # The source status is reported as is. A supported conclusion resumes nothing by itself.
    row, = recovered["unaffected_contracts"]["items"]
    assert (row["id"], row["status"]) == (str(CONTRACT_B), "suspended")
    assert row["portfolios"][0]["previous"]["conclusion"] == "not_supported"


def test_contract_without_a_model_is_neither_affected_nor_cleared(matching):
    research = replace(contract(CONTRACT_A), service_codes=("RESEARCH_ACCESS",))
    matching.links.contracts = (research, contract(CONTRACT_B, "model-b"))
    matching.sources.correct(state="not_suitable")
    evaluate(matching.service)
    data = impact(matching.service)
    assert data["other_contracts"]["items"] == [{
        "id": str(CONTRACT_A), "version": 3, "status": "effective", "service_codes": ["RESEARCH_ACCESS"],
        "follow_up": "own_terms_review"}]
    assert ids(data, "affected_contracts") == [str(CONTRACT_B)] and ids(data, "unaffected_contracts") == []
    matching.links.contracts = (replace(research, status="terminated"),)
    ended, = impact(matching.service)["ended_contracts"]["items"]
    assert (ended["id"], ended["portfolio_refs"]) == (str(CONTRACT_A), [])
    for bad in (("",), ["RESEARCH_ACCESS"], ("A", "A"), ()):
        matching.links.contracts = (replace(research, service_codes=bad),)
        assert_unknown(impact(matching.service), "unverified")


def test_unconnected_source_is_unknown_but_the_comparison_remains(matching):
    matching.sources.correct(allowed_risks=frozenset({"low"}))
    evaluate(matching.service)
    service, _ = build(matching.service.repository, matching.sources, None)
    data = impact(service)
    assert_unknown(data, "unavailable")
    assert [row["portfolio_ref"] for row in data["portfolios"] if row["changed"]] == ["model-b"]


@pytest.mark.parametrize("failure", [TimeoutError, ConnectionError, DependencyUnavailableError])
def test_outage_is_unknown_and_never_reuses_rows(matching, failure):
    matching.sources.correct()
    evaluate(matching.service)
    assert impact(matching.service)["status"] == "known"

    def fail(request):
        raise failure("synthetic")

    matching.links.result = fail
    assert_unknown(impact(matching.service), "unavailable")


@pytest.mark.parametrize("changes, reason", [
    ({"complete": False}, "incomplete"),
    ({"complete": 1}, "incomplete"),
    ({"valid_until": NOW}, "expired"),
    ({"valid_until": None}, "unverified"),
    ({"observed_at": NOW + timedelta(seconds=1)}, "unverified"),
    ({"observed_at": NOW.replace(tzinfo=None)}, "unverified"),
    ({"source_version": True}, "unverified"),
    ({"source_version": 0}, "unverified"),
    ({"contracts": None}, "unverified"),
    ({"upgrades": None}, "unverified"),
    ({"request": None}, "unverified"),
])
def test_invalid_snapshot_is_unknown(matching, changes, reason):
    matching.sources.correct()
    evaluate(matching.service)
    matching.links.result = lambda request: replace(matching.links.snapshot(request), **changes)
    assert_unknown(impact(matching.service), reason)
    # An empty set must be proven too.
    matching.links.contracts = ()
    assert_unknown(impact(matching.service), reason)


@pytest.mark.parametrize("bad", [
    {"tenant_id": OTHER}, {"customer_id": str(UUID(int=999))}, {"status": "revived"}, {"status": []},
    {"reference": str(CONTRACT_B)}, {"reference": UUID(int=0)}, {"reference": CONTRACT_A}, {"version": True},
    {"portfolio_refs": ()}, {"portfolio_refs": ["model-b"]}, {"portfolio_refs": ("model-b", "model-b")},
    {"portfolio_refs": ("",)}, {"portfolio_refs": (None,)},
])
def test_one_unproven_contract_invalidates_the_whole_list(matching, bad):
    matching.sources.correct()
    evaluate(matching.service)
    matching.links.contracts = (matching.links.contracts[0], replace(contract(CONTRACT_B, "model-b"), **bad))
    assert_unknown(impact(matching.service), "unverified")


@pytest.mark.parametrize("bad", [
    {"tenant_id": OTHER}, {"customer_id": str(UUID(int=999))}, {"preceding_contract_id": UUID(int=998)},
    {"portfolio_refs": ()}, {"version": 0},
])
def test_unproven_upgrade_invalidates_the_whole_list(matching, bad):
    matching.sources.correct()
    evaluate(matching.service)
    matching.links.upgrades = (replace(upgrade("model-b"), **bad),)
    assert_unknown(impact(matching.service), "unverified")


@pytest.mark.parametrize("changes", [
    {"context": replace(STAFF, tenant_id=OTHER)}, {"customer_id": str(UUID(int=999))},
    {"previous_version": True}, {"current_version": 3},
])
def test_snapshot_for_another_question_is_unknown(matching, changes):
    matching.sources.correct()
    evaluate(matching.service)
    matching.links.result = lambda request: matching.links.snapshot(replace(request, **changes))
    assert_unknown(impact(matching.service), "unverified")


def test_verified_empty_set_means_zero(matching):
    matching.links.contracts = ()
    matching.sources.correct()
    evaluate(matching.service)
    data = impact(matching.service)
    assert data["status"] == "known" and all(data[name] == {"items": [], "count": 0} for name in LISTS)


def test_versions_tenant_role_and_display_are_checked_before_the_source(matching):
    matching.sources.correct()
    evaluate(matching.service)
    refused = [
        ({"previous": 2, "current": 1}, 422, "matching_invalid_version"),
        ({"previous": 1, "current": 1}, 422, "matching_invalid_version"),
        ({"previous": True}, 422, "matching_invalid_version"),
        ({"previous": 0}, 422, "matching_invalid_version"),
        ({"current": 3}, 404, "matching_evaluation_not_found"),
        ({"customer": str(uuid4())}, 404, "matching_subject_not_found"),
        ({"actor": replace(STAFF, roles=frozenset({"sales"}))}, 403, "matching_staff_required"),
        ({"actor": replace(STAFF, principal_type="service")}, 403, "matching_staff_required"),
        ({"actor": replace(STAFF, principal_type="customer", customer_id=CUSTOMER)}, 403, "matching_staff_required"),
        ({"actor": replace(STAFF, tenant_id=OTHER)}, 403, "COMPANY_CAPABILITY_NOT_APPROVED"),
    ]
    for arguments, status, code in refused:
        with pytest.raises(PlatformError) as caught:
            impact(matching.service, **arguments)
        assert (caught.value.status, caught.value.code) == (status, code)
    approval = matching.authority.rows[MODEL_SIGNAL_SUBSCRIPTION]
    matching.authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = replace(approval, tenant_id=UUID(OTHER))
    with pytest.raises(PlatformError) as caught:
        impact(matching.service, actor=replace(STAFF, tenant_id=OTHER))
    assert (caught.value.status, caught.value.code) == (404, "matching_evaluation_not_found")
    with pytest.raises(PlatformError, match="COMPANY_CAPABILITY_NOT_APPROVED"):
        impact(matching.service)
    assert not matching.links.calls


def test_source_denial_and_display_withdrawn_during_the_read_disclose_nothing(matching):
    matching.sources.correct()
    evaluate(matching.service)

    def deny(request):
        raise ForbiddenError("synthetic detail")

    matching.links.result = deny
    with pytest.raises(PlatformError) as caught:
        impact(matching.service)
    assert (caught.value.status, caught.value.code) == (403, "matching_contract_access_denied")
    assert "synthetic" not in caught.value.detail

    def withdraw(request):
        matching.authority.rows.clear()
        return matching.links.snapshot(request)

    matching.links.result = withdraw
    with pytest.raises(PlatformError, match="COMPANY_CAPABILITY_NOT_APPROVED"):
        impact(matching.service)


def test_older_or_stale_evaluation_is_marked_without_changing_its_conclusion(matching):
    matching.sources.correct(allowed_risks=frozenset({"low"}))
    evaluate(matching.service)
    original = impact(matching.service)
    assert (original["is_latest"], original["stale"]) == (True, False)
    matching.sources.correct(allowed_risks=frozenset({"low", "moderate"}))
    pending = impact(matching.service)
    assert (pending["is_latest"], pending["stale"]) == (True, True)
    evaluate(matching.service)
    superseded = impact(matching.service)
    assert (superseded["is_latest"], superseded["stale"]) == (False, False)
    for data in (pending, superseded):
        assert {**data, "is_latest": True, "stale": False} == original


def test_projection_writes_nothing(matching):
    matching.sources.correct(allowed_risks=frozenset({"low"}))
    evaluate(matching.service)
    before, links = matching.service.repository.snapshot(), matching.links.contracts
    matching.service.repository.atomic = None
    impact(matching.service)
    assert matching.service.repository.snapshot() == before
    assert matching.links.contracts is links


@pytest.fixture(scope="module")
def database():
    """Disposable PostgreSQL 16+ on a Unix socket, numbered migrations and a non-privileged login."""
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for migration in numbered_migrations():
                db.execute(migration.read_text(encoding="utf-8"))
            db.execute("CREATE ROLE fixture_m03_impact LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m03")
            for tenant in (TENANT, OTHER):
                db.execute("INSERT INTO core.tenant(id, code) VALUES (%s, %s)", (tenant, tenant))
            yield SimpleNamespace(admin=db, dsn=make_conninfo(uri, user="fixture_m03_impact"))


def test_rebuilt_postgres_repository_and_service_reach_the_same_conclusion(database):
    sources, links = Sources(), Links()
    links.contracts += (contract(UUID(int=704), "model-a", status="terminated"),)
    links.upgrades = (upgrade("model-b"),)
    service, _ = build(PostgresRepository(database.dsn, FixturePorts()), sources, links)
    evaluate(service)
    sources.correct(allowed_risks=frozenset({"low"}))
    evaluate(service)
    rows = _revisions(database.admin)
    committed = service.repository.for_tenant(TENANT).read(lambda state: state)
    original = impact(service)
    assert ids(original, "affected_contracts") == [str(CONTRACT_B)]

    # Only the database survives. Every other object, including the owner projections, is new.
    del service
    restarted = Sources()
    restarted.correct(allowed_risks=frozenset({"low"}))
    replacement = Links()
    replacement.contracts, replacement.upgrades = links.contracts, links.upgrades
    rebuilt, authority = build(PostgresRepository(database.dsn, FixturePorts()), restarted, replacement)
    assert impact(rebuilt) == original
    unconnected, _ = build(PostgresRepository(database.dsn, FixturePorts()), restarted, None)
    assert_unknown(impact(unconnected), "unavailable")
    assert _revisions(database.admin) == rows
    assert rebuilt.repository.for_tenant(TENANT).read(lambda state: state) == committed

    authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = replace(
        authority.rows[MODEL_SIGNAL_SUBSCRIPTION], tenant_id=UUID(OTHER))
    with pytest.raises(PlatformError, match="matching_evaluation_not_found"):
        impact(rebuilt, actor=replace(STAFF, tenant_id=OTHER))
    assert rebuilt.repository.for_tenant(OTHER).read(lambda state: state) == StoreState()
