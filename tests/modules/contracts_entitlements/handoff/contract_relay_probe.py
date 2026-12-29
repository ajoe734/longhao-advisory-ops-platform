"""UC-04-D diagnostic. Run from the repository root with PYTHONPATH=apps/api/src:."""
from datetime import datetime

import pytest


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
            for sequence, status, _ in history:
                if status == "applied":
                    event = events[sequence]
                    world._deliver(event, "M02", target)
                    receipt = world.deliveries[-1]
                    assert (receipt.event_id, receipt.target, receipt.status) == (
                        event["event_id"], target, "duplicate"
                    ), receipt

        self.failures = [f for f in world.failures if f["event_id"] in ids]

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
    assert probe.audits == [f"m11.consume.contract.{name}" for name in (
        "renewal_instruction_recorded", "effective", "renewal_instruction_recorded", "terminated"
    )], probe.audits
