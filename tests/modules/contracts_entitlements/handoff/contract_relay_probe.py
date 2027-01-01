"""UC-04-D diagnostic. Run from the repository root with PYTHONPATH=apps/api/src:."""
from datetime import datetime

import pytest


def check_finance(before, after, events):
    end = events[4]
    tenant, contract = end["tenant_id"], end["aggregate_id"]
    assert after.invoices == before.invoices
    assert after.payments == before.payments
    assert after.refunds == before.refunds
    notices = {key: notice for key, notice in after.renewal_notices.items()
               if key[0] == tenant and notice.contract_id == contract}
    assert set(notices) == {(tenant, events[i]["event_id"]) for i in (1, 3)}
    for sequence, decision in ((1, "authorized"), (3, "declined")):
        event = events[sequence]
        payload = event["payload"]
        notice = notices[tenant, event["event_id"]]
        assert notice.decision == payload["decision"] == decision
        assert notice.customer_id == payload["customer_id"]
        assert notice.contract_service_ids == tuple(payload["contract_service_ids"])
        assert notice.aggregate_version == event["aggregate_version"]
        assert notice.recorded_at == datetime.fromisoformat(payload["recorded_at"])
        assert notice.service_ends_at == datetime.fromisoformat(payload["service_ends_at"])
    snapshot = after.contracts[tenant, contract]
    assert snapshot.terminated_at == datetime.fromisoformat(end["payload"]["terminated_at"])
    assert snapshot.refund_evaluation_required is True


class ReverseDelivery:
    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item):
        yield
        from longhao_platform.app import PlatformRuntime
        from longhao_platform.contracts import PlatformConfig
        from longhao_platform.synthetic_world import existing_world

        world = existing_world(PlatformRuntime.bootstrap(PlatformConfig(environment="test")))
        rows = item.funcargs["m02"]["repository"].snapshot().outbox.values()
        events = {r.sequence_no: r.envelope() for r in rows if r.aggregate_type == "contract"}
        assert sorted(events) == [1, 2, 3, 4]
        ids = {event["event_id"]: sequence for sequence, event in events.items()}
        finance = world.modules["M14"].repository
        self.before = finance.snapshot()
        self.events = events
        self.histories = {}
        for target in ("M10", "M14", "M11"):
            for sequence in (4, 3, 2, 1):
                event = events[sequence]
                if target in world._registry[event["event_type"]]["consumers"]:
                    world._deliver(event, "M02", target)
            for _ in range(3):
                world.relay()
            history = [(ids[d.event_id], d.status, d.code) for d in world.deliveries
                       if d.event_id in ids and d.target == target]
            print(target, history)
            self.histories[target] = history
            if target == "M14":
                self.applied = finance.snapshot()
            for sequence, status, _ in history:
                if status == "applied":
                    event = events[sequence]
                    world._deliver(event, "M02", target)
                    receipt = world.deliveries[-1]
                    assert (receipt.event_id, receipt.target, receipt.status) == (
                        event["event_id"], target, "duplicate"
                    ), receipt

        self.failures = [f for f in world.failures if f["event_id"] in ids]
        self.replayed = finance.snapshot()

        end = events[4]
        state = world.modules["M11"].repository.snapshot()
        window = state.contracts.get((end["tenant_id"], end["aggregate_id"]))
        self.terminated = window and window.terminated_at == datetime.fromisoformat(end["payload"]["terminated_at"])
        self.audits = [a.action for a in state.audit_events if a.aggregate_id == end["aggregate_id"]]


if __name__ == "__main__":
    probe = ReverseDelivery()
    result = pytest.main(["-qs", "tests/modules/contracts_entitlements/test_renewal_instructions.py",
                          "-k", "contract_source_replay"], plugins=[probe])
    if result:
        raise SystemExit(result)
    assert not probe.failures, probe.failures
    for target in ("M10", "M11", "M14"):
        history = probe.histories[target]
        assert history[:3] == [(i, "retry", "sequence_gap") for i in (4, 3, 2)], (target, history)
        assert [i for i, status, _ in history if status == "applied"] == [1, 2, 3, 4], (target, history)
    assert probe.terminated
    check_finance(probe.before, probe.applied, probe.events)
    check_finance(probe.before, probe.replayed, probe.events)
    assert probe.audits == [f"m11.consume.contract.{name}" for name in (
        "renewal_instruction_recorded", "effective", "renewal_instruction_recorded", "terminated"
    )], probe.audits
