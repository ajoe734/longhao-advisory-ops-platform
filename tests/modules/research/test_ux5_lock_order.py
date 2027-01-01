"""Lock order between M05 decisions, M06 reviews and M07 reports, and the race between ending and signing.

M07 asks M05 and M06 again while it signs, M08 checks a package in M07, M13 asks M08 what was published, and
the event relay delivers into all of them. Every path takes them in ``ORDER``. Requests go through the mounted
routes. The locks are the repositories' own: a probe records which one is wanted while another is held, and its
time limit only keeps a deadlock from hanging the test run.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, BrokenBarrierError, Event, local

import pytest
from fastapi.testclient import TestClient

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_decision import action, sample_case
from qa.test_ux_v4_research import API, auth, decision_handoff, make_case, platform, workspace  # noqa: F401
from qa.test_ux_v5_research import Desk, another_decision
from tests.modules.research.test_ux5_adopt_source import adoption, headers as adopt_headers
from tests.modules.research.test_ux5_review_subflow_behavior import _m05_decline_audits, _m06_not_adopt_audits

WAIT = 5.0
ORDER = ("relay", "M13", "M08", "M07", "M06", "M05")


class Probe:
    """Stands in for one repository's RLock and keeps its behavior."""

    held = local()

    def __init__(self, inner, name, watch):
        self.inner, self.name, self.watch = inner, name, watch

    def __enter__(self):
        names = self.held.__dict__.setdefault("names", [])
        if self.name not in names:
            self.watch.edges |= {(name, self.name) for name in names}
            self.watch.wanted(self.name, tuple(names))
        if not self.inner.acquire(blocking=False):
            self.watch.waiting[self.name].set()
            if not self.inner.acquire(timeout=WAIT):
                raise TimeoutError(f"{'+'.join(names) or 'nothing'} held while waiting for {self.name}")
        names.append(self.name)
        return self

    def __exit__(self, *_):
        self.held.names.pop()
        self.inner.release()


class Watch:
    def __init__(self, world):
        self.edges: set[tuple[str, str]] = set()
        self.waiting = {name: Event() for name in ORDER}
        self.wanted = lambda name, held: None
        owners = {"relay": world, "M05": world.service("M05", "delivery_decisions").repository,
                  **{name: world.modules[name].repository for name in ("M13", "M08", "M07", "M06")}}
        for name, owner in owners.items():
            owner._lock = Probe(owner._lock, name, self)

    def inverted(self):
        return sorted(edge for edge in self.edges if ORDER.index(edge[0]) > ORDER.index(edge[1]))


@pytest.fixture
def desk(platform):  # noqa: F811
    client, world = platform
    return Desk(client, world)


def member_decision(client):
    received = action(client, action(client, sample_case(client, "member"), "take"), "supplement")
    return action(client, received, "assign_research", actor="research-supervisor",
                  analyst_id=str(PERSONAS_BY_KEY["analyst"].id)).json()


# ---- reading at the same time --------------------------------------------------

@pytest.mark.parametrize("single", [True, False], ids=["case", "list"])
# Reading a model report asks M05 only after M07 is released, so there is nothing to cross.
@pytest.mark.parametrize("signing,member", [(False, True), (True, True), (True, False)],
                         ids=["package-member", "sign-member", "sign-model"])
def test_decision_reads_do_not_block_the_signing_page(desk, single, member, signing):
    """M07 is held and about to ask M05. The decision read is stopped exactly where it asks M06 or M07."""
    client = desk.client
    decision = member_decision(client) if member else decision_handoff(client)
    _, frozen = desk.ready(decision)
    watch, holding, meet = Watch(desk.world), Event(), Barrier(2)
    met = local()

    def wanted(name, held):
        signer = "M07" in held and name == "M05"
        reader = not {"M07", "relay"} & set(held) and name in {"M06", "M07"} and holding.is_set()
        if (signer or reader) and not getattr(met, "once", False):
            met.once = True
            if signer:
                if holding.is_set():
                    return
                holding.set()
            try:
                meet.wait(WAIT)
            except BrokenBarrierError:
                pass

    watch.wanted = wanted
    # Each client has its own event loop, so the two requests can run at the same time.
    other = TestClient(client.app)
    path = f"/decision-cases/{decision['id']}" if single else "/decision-cases"

    def read():
        assert holding.wait(WAIT)
        return other.get(f"{API}{path}", headers=auth("analyst"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(desk.sign, frozen) if signing else pool.submit(
            client.get, f"{API}/report-versions/{frozen['id']}/signing-package", headers=auth("analyst-signer"))
        second = pool.submit(read)
        failures = [error for call in (first, second) if (error := call.exception())]
    assert not failures, failures
    assert first.result().status_code == (202 if signing else 200), first.result().text
    assert second.result().status_code == 200, second.result().text
    assert not meet.broken, "the two requests never met"
    assert watch.inverted() == []
    value = second.result().json()
    row = value if single else next(row for row in value["items"] if row["id"] == decision["id"])
    assert (row["state"], row["next_step"]) == ("handed_off", "continue_research")


# ---- ending and signing at the same time ---------------------------------------

def end(desk, entry, decision, path):
    """The analyst does not adopt, from the decision page or from the research page."""
    other = TestClient(desk.client.app)
    if entry == "decision":
        url = f"{API}/decision-cases/{decision['id']}"
        etag, call, body = desk.client.get(url, headers=auth("analyst")).headers["etag"], f"{url}/actions", {"action": "decline"}
    else:
        etag, call, body = workspace(desk.client, path).headers["etag"], f"{path}/not-adopt", {}
    return lambda: other.post(call, json={**body, "reason": "簽署前決定不採用"}, headers={
        **auth("analyst"), "If-Match": etag, "Idempotency-Key": "end-while-signing"})


def race(monkeypatch, watch, stop_at, name, first, second, *, when=lambda args: True):
    """``first`` runs to ``stop_at.name`` and stays there until ``second`` is finished or waits for M08 or M07."""
    reached, original, state = Event(), getattr(stop_at, name), {"done": None}

    def paused(*args, **kwargs):
        if not reached.is_set() and when(args):
            watch.waiting["M08"].clear()
            watch.waiting["M07"].clear()
            reached.set()
            for _ in range(int(WAIT / 0.01)):
                if watch.waiting["M08"].is_set() or watch.waiting["M07"].wait(0.01) or state["done"] is not None and state["done"].done():
                    break
        return original(*args, **kwargs)

    monkeypatch.setattr(stop_at, name, paused)
    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(first)
        assert reached.wait(WAIT)
        two = state["done"] = pool.submit(second)
        results = one.result(), two.result()
    monkeypatch.setattr(stop_at, name, original)
    return results


@pytest.mark.parametrize("entry", ["decision", "research"])
@pytest.mark.parametrize("member", [False, True], ids=["model", "member"])
def test_not_adopting_first_refuses_the_signature(desk, monkeypatch, entry, member):
    client, world = desk.client, desk.world
    decision = member_decision(client) if member else decision_handoff(client)
    path, frozen = desk.ready(decision)
    finish, watch = end(desk, entry, decision, path), Watch(world)
    inbox = world.service("M05", "delivery_decisions")
    # Everything decline checks in M07 has been read. Only the decision write is left.
    ended, signed = race(monkeypatch, watch, inbox.repository, "atomic", finish, lambda: desk.sign(frozen))
    assert ended.status_code == (200 if entry == "decision" else 201), ended.text
    assert signed.status_code in {404, 409} and signed.json()["code"], signed.text
    assert desk.count() == (0, 0, 0)
    assert client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("research-supervisor")).json()["state"] == "declined"
    assert len(_m05_decline_audits(world, decision["id"])) == 1
    assert len(_m06_not_adopt_audits(world, decision["review_case_id"])) == (entry == "research")
    assert watch.inverted() == []


@pytest.mark.parametrize("entry", ["decision", "research"])
@pytest.mark.parametrize("member", [False, True], ids=["model", "member"])
def test_signing_first_refuses_not_adopting(desk, monkeypatch, entry, member):
    client, world = desk.client, desk.world
    decision = member_decision(client) if member else decision_handoff(client)
    path, frozen = desk.ready(decision)
    finish, watch = end(desk, entry, decision, path), Watch(world)
    # The decision and the research were asked and agreed. Only the reserved request is not committed.
    signed, ended = race(
        monkeypatch, watch, world.service("M07", "service"), "_record_audit", lambda: desk.sign(frozen), finish,
        when=lambda args: args[2] == "request_analyst_signature")
    assert signed.status_code == 202, signed.text
    assert (ended.status_code, ended.json()["code"]) in {
        (409, "DECISION_ACTION_UNAVAILABLE"), (409, "RESEARCH_SIGNATURE_PENDING"), (412, "RESEARCH_VERSION_STALE"),
    }, ended.text
    assert desk.count() == (1, 0, 0)
    assert client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("research-supervisor")).json()["state"] == "handed_off"
    assert not _m05_decline_audits(world, decision["id"]) and not _m06_not_adopt_audits(world, decision["review_case_id"])
    assert watch.inverted() == []
    # The signature that won still reaches its own readable report.
    owner = world.assets[frozen["report_asset_id"]].customer_id
    assert desk.answer(frozen, signed.json(), customer=owner) == "accepted"
    assert desk.count()[:2] == (1, 1)


def test_research_without_a_decision_ends_or_signs_but_never_both(desk, monkeypatch):
    """Licensed research has no M05 case, so only M06 and M07 can keep the two apart."""
    client, world = desk.client, desk.world
    path, case_id, _, _ = make_case(client, world)
    before = workspace(client, path)
    adopted = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adoption(before))
    draft = adopted.json()["versions"][0]
    scoped = desk.scope(path, draft, desk.approve(path, draft), "【2330】依原稿形成的合成訊號")
    desk.approve(path, scoped.json()["versions"][0])
    frozen = desk.freeze(path)
    watch, reviews = Watch(world), world.service("M06", "service")
    ended, signed = race(monkeypatch, watch, reviews, "record_research_step", end(desk, "research", None, path), lambda: desk.sign(frozen))
    assert ended.status_code == 201, ended.text
    assert signed.status_code == 409, signed.text
    assert desk.count() == (0, 0, 0) and len(_m06_not_adopt_audits(world, case_id)) == 1
    assert watch.inverted() == []


# ---- the whole flow ------------------------------------------------------------

def test_every_research_step_takes_the_modules_in_one_order(desk):
    """From the hand-off to a readable report, a reassignment and an end. No path asks backwards."""
    client, watch = desk.client, Watch(desk.world)
    desk.ready(member_decision(client))
    decision = decision_handoff(client)
    path, frozen = desk.ready(decision)
    request = desk.sign(frozen)
    assert desk.answer(frozen, request.json()) == "accepted" and desk.count() == (1, 1, 1)
    assert desk.outcome(frozen)["reading"]["state"] == "readable"
    # A signed and published report is offered to the next decision, which reads M07 while M05 acts.
    second = another_decision(desk)
    path, _ = desk.ready(second)
    case_version = workspace(client, path, "research-supervisor").json()["case_version"]
    moved = desk.post(f"/review-cases/{second['review_case_id']}/assignment", {
        "assignee_id": str(PERSONAS_BY_KEY["analyst-2"].id), "reason_code": "qualification_reassignment",
    }, actor="research-supervisor", etag=f'"{case_version}"')
    assert moved.status_code == 200, moved.text
    current = client.get(f"{API}/decision-cases/{second['id']}", headers=auth("analyst-2"))
    desk.get(f"/decision-cases/{second['id']}/source-status", "analyst-2")
    done = desk.post(f"/decision-cases/{second['id']}/actions", {"action": "decline", "reason": "不採用"},
                     actor="analyst-2", etag=current.headers["etag"])
    assert done.status_code == 200, done.text
    assert watch.inverted() == []
    assert {("M07", "M05"), ("M07", "M06"), ("M08", "M07"), ("relay", "M05")} <= watch.edges
