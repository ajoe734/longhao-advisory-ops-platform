"""Run explicitly with pytest. Observe both acquisition orders without blocking two threads."""
from threading import local

from qa.test_ux_v4_recovery import act, get
from qa.test_ux_v5_decision import handed_off
from qa.test_ux_v5_research import Desk
from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import (
    bound_event, delivery_host,  # noqa: F401
)


class ObservedLock:
    """Keep the original RLock and ignore re-entry by the same thread."""

    def __init__(self, lock, name, held, edges):
        self.lock, self.name, self.held, self.edges = lock, name, held, edges

    def __enter__(self):
        stack = self.held.__dict__.setdefault("stack", [])
        if self.name not in stack:
            self.edges.update((other, self.name) for other in stack)
        self.lock.acquire()
        stack.append(self.name)
        return self

    def __exit__(self, *_):
        self.held.stack.pop()
        self.lock.release()


def test_bound_member_signature_recovery_lock_order(delivery_host, monkeypatch):  # noqa: F811
    seed, runtime, _, _ = delivery_host
    client, world = seed.client, seed.world
    _, _, event = bound_event(seed, monkeypatch)
    desk = Desk(client, world)
    held, edges = local(), set()
    for name, owner in (
        ("store", runtime.store),
        ("M07", world.modules["M07"].repository),
        ("M06", world.modules["M06"].repository),
        ("inbox", runtime.decision_inbox.repository),
    ):
        monkeypatch.setattr(owner, "_lock", ObservedLock(owner._lock, name, held, edges))

    _, assigned = handed_off(client, world, event)
    _, version = desk.ready(assigned.json())
    request = desk.sign(version)
    assert request.status_code == 202, request.text
    # A static demo portfolio would skip the M02 binding read.
    assert all((name, "store") in edges for name in ("M07", "M06", "inbox"))
    edges.clear()

    actor = "analyst-signer"
    pending = get(client, "signature", request.json()["id"], actor)
    assert pending.status_code == 200, pending.text
    result = act(client, "signature", pending, actor, key="bound-original")
    assert result.status_code == 200, result.text
    assert result.json()["last_lookup"]["state"] == "waiting"
    replay = act(client, "signature", pending, actor, key="bound-original")
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == result.json()
    handoff = act(client, "signature", result, actor, "handoff", reason="callback_evidence_required")
    assert handoff.status_code == 200, handoff.text
    assert [step["action"] for step in handoff.json()["timeline"]] == ["query_original", "handoff"]
    assert desk.count() == (1, 0, 0)
    assert not {after for before, after in edges if before == "store"}
