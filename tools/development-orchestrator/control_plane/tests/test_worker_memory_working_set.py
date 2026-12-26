from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from control_plane.domain import resource_admission
from control_plane.infra.host_probes import read_cgroup_memory_working_set_bytes
from control_plane.runtime import supervisor_runtime


EXPECTED_RESOURCE_GUARD_KEYS = frozenset(
    {
        "last_check_at",
        "cgroup_path",
        "memory_current_bytes",
        "worker_memory_working_set_bytes",
        "control_memory_current_bytes",
        "worker_unit_count",
        "control_unit_count",
        "host_available_bytes",
        "memory_max_bytes",
        "memory_pressure_some_avg10",
    }
)

DEFAULT_MEMORY_HIGH_BYTES = 2684354560


def _write_root_cgroup(
    root: Path,
    *,
    memory_current: str = "4000000000\n",
    memory_max: str = "max\n",
    memory_pressure: str = "some avg10=0.00 avg60=0.00 avg300=0.00 total=0\n",
) -> None:
    (root / "memory.current").write_text(memory_current, encoding="utf-8")
    (root / "memory.max").write_text(memory_max, encoding="utf-8")
    (root / "memory.pressure").write_text(memory_pressure, encoding="utf-8")


def _write_worker_unit(
    root: Path,
    name: str,
    *,
    memory_current: int | str,
    memory_peak: int | str | None = None,
    memory_stat: str | bytes | None = None,
    memory_high: str = "4294967296\n",
    memory_max: str = "5368709120\n",
) -> Path:
    unit = root / name
    unit.mkdir(exist_ok=True)
    (unit / "memory.current").write_text(f"{memory_current}\n", encoding="utf-8")
    if memory_peak is not None:
        (unit / "memory.peak").write_text(f"{memory_peak}\n", encoding="utf-8")
    (unit / "memory.high").write_text(memory_high, encoding="utf-8")
    (unit / "memory.max").write_text(memory_max, encoding="utf-8")
    stat_path = unit / "memory.stat"
    if memory_stat is None:
        if stat_path.exists():
            stat_path.unlink()
    elif isinstance(memory_stat, bytes):
        stat_path.write_bytes(memory_stat)
    else:
        stat_path.write_text(memory_stat, encoding="utf-8")
    return unit


def _refresh_and_decide(
    root: Path,
    state: dict,
    *,
    config: dict | None = None,
    host_available_bytes: int = 12_000_000_000,
) -> resource_admission.AdmissionDecision:
    cfg = config if config is not None else {}
    # Force a fresh sample regardless of the wall-clock check interval.
    if isinstance(state.get("resource_guard"), dict):
        state["resource_guard"]["last_check_at"] = "2000-01-01T00:00:00Z"
    with (
        mock.patch.object(supervisor_runtime, "_current_cgroup_path", return_value=root),
        mock.patch.object(
            supervisor_runtime,
            "_host_available_memory_bytes",
            return_value=host_available_bytes,
        ),
    ):
        supervisor_runtime.maintain_resource_guard(cfg, state)
    return resource_admission.decide(cfg, state)


class ReadCgroupMemoryWorkingSetTests(unittest.TestCase):
    def test_subtracts_inactive_file_from_memory_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            unit = _write_worker_unit(
                Path(tmp),
                "unit.service",
                memory_current=1_600_000_000,
                memory_stat=(
                    "anon 550000000\n"
                    "file 1050000000\n"
                    "inactive_file 1000000000\n"
                    "active_file 50000000\n"
                ),
            )
            self.assertEqual(read_cgroup_memory_working_set_bytes(unit), 600_000_000)

    def test_floors_at_zero_when_inactive_file_exceeds_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            unit = _write_worker_unit(
                Path(tmp),
                "unit.service",
                memory_current=500,
                memory_stat="inactive_file 900\n",
            )
            self.assertEqual(read_cgroup_memory_working_set_bytes(unit), 0)

    def test_falls_back_to_current_when_memory_stat_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            unit = _write_worker_unit(
                Path(tmp),
                "unit.service",
                memory_current=1_234_567,
                memory_stat=None,
            )
            self.assertEqual(read_cgroup_memory_working_set_bytes(unit), 1_234_567)

    def test_falls_back_to_current_when_stat_empty_or_omits_inactive_file(self) -> None:
        for label, stat_text in [
            ("empty", ""),
            ("whitespace_only", "\n   \n"),
            ("missing_key", "anon 1000\nactive_file 2000\n"),
        ]:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                unit = _write_worker_unit(
                    Path(tmp),
                    "unit.service",
                    memory_current=900_000,
                    memory_stat=stat_text,
                )
                self.assertEqual(read_cgroup_memory_working_set_bytes(unit), 900_000)

    def test_falls_back_to_current_on_malformed_memory_stat(self) -> None:
        cases = [
            ("non_int_alpha", "inactive_file abc\n"),
            ("non_int_float", "inactive_file 12.5\n"),
            ("non_int_max", "inactive_file max\n"),
            ("negative_value", "inactive_file -1024\n"),
            ("missing_value", "inactive_file\n"),
            ("extra_token", "inactive_file 100 200\n"),
            ("corrupt_other_line", "anon 100\ninactive_file 500\nbadline\n"),
            ("duplicate_inactive_file", "inactive_file 100\ninactive_file 200\n"),
            ("invalid_utf8", b"inactive_file \xff\xfe\n"),
        ]
        for label, stat_payload in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                unit = _write_worker_unit(
                    Path(tmp),
                    "unit.service",
                    memory_current=2_700_000_000,
                    memory_stat=stat_payload,
                )
                self.assertEqual(read_cgroup_memory_working_set_bytes(unit), 2_700_000_000)

    def test_returns_none_when_memory_current_missing_or_max(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(read_cgroup_memory_working_set_bytes(root / "missing"))
            unit = _write_worker_unit(
                root,
                "unit.service",
                memory_current="max",
                memory_stat="inactive_file 100\n",
            )
            self.assertIsNone(read_cgroup_memory_working_set_bytes(unit))
        self.assertIsNone(read_cgroup_memory_working_set_bytes(None))

    def test_explicit_current_bytes_matches_file_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            unit = _write_worker_unit(
                Path(tmp),
                "unit.service",
                memory_current=800_000,
                memory_stat="anon 300000\ninactive_file 250000\n",
            )
            self.assertEqual(
                read_cgroup_memory_working_set_bytes(unit, current_bytes=800_000),
                read_cgroup_memory_working_set_bytes(unit),
            )
            self.assertEqual(read_cgroup_memory_working_set_bytes(unit, current_bytes=-5), 0)


class MaintainResourceGuardWorkingSetIntegrationTests(unittest.TestCase):
    def test_high_cache_low_working_set_admits_and_keeps_raw_usage_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_root_cgroup(root)
            _write_worker_unit(
                root,
                "longhao-worker-a.service",
                memory_current=1_600_000_000,
                memory_peak=1_900_000_000,
                memory_stat="anon 600000000\ninactive_file 1000000000\n",
            )
            _write_worker_unit(
                root,
                "longhao-worker-b.service",
                memory_current=1_400_000_000,
                memory_peak=1_500_000_000,
                memory_stat="anon 600000000\ninactive_file 800000000\n",
            )
            worker_a = {"worker_unit": "longhao-worker-a.service", "status": "running"}
            state = {"workers": {"run-a": worker_a}, "resource_guard": {}}

            decision = _refresh_and_decide(root, state)

            self.assertTrue(decision.allowed)
            self.assertEqual(decision.reason, "admitted")
            self.assertEqual(state["resource_guard"]["worker_memory_working_set_bytes"], 1_200_000_000)
            self.assertEqual(state["resource_guard"]["worker_unit_count"], 2)
            self.assertEqual(worker_a["resource_usage"]["memory_current_bytes"], 1_600_000_000)
            self.assertEqual(worker_a["resource_usage"]["memory_peak_bytes"], 1_900_000_000)

    def test_working_set_at_or_above_threshold_rejects_with_unchanged_reason(self) -> None:
        for label, current, inactive in [
            ("exact_threshold", DEFAULT_MEMORY_HIGH_BYTES + 100_000_000, 100_000_000),
            ("above_threshold", DEFAULT_MEMORY_HIGH_BYTES + 200_000_000, 50_000_000),
        ]:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _write_root_cgroup(root)
                _write_worker_unit(
                    root,
                    "longhao-worker-a.service",
                    memory_current=current,
                    memory_peak=current,
                    memory_stat=f"inactive_file {inactive}\n",
                )
                state = {"workers": {}, "resource_guard": {}}

                decision = _refresh_and_decide(root, state)

                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, "worker memory admission threshold reached")
                self.assertEqual(
                    state["resource_guard"]["worker_memory_working_set_bytes"],
                    current - inactive,
                )

    def test_missing_or_malformed_stat_uses_full_current_and_rejects(self) -> None:
        for label, stat_payload in [
            ("missing_stat", None),
            ("malformed_stat", "inactive_file not-a-number\n"),
            ("corrupt_line", "inactive_file 2000000000\nbadline\n"),
        ]:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _write_root_cgroup(root)
                _write_worker_unit(
                    root,
                    "longhao-worker-a.service",
                    memory_current=2_700_000_000,
                    memory_peak=2_700_000_000,
                    memory_stat=stat_payload,
                )
                state = {"workers": {}, "resource_guard": {}}

                decision = _refresh_and_decide(root, state)

                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, "worker memory admission threshold reached")
                self.assertEqual(
                    state["resource_guard"]["worker_memory_working_set_bytes"],
                    2_700_000_000,
                )

    def test_chair_unit_is_excluded_from_worker_working_set(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_root_cgroup(root)
            _write_worker_unit(
                root,
                "longhao-worker-chair.service",
                memory_current=3_000_000_000,
                memory_peak=3_000_000_000,
                memory_stat="inactive_file 100000000\n",
            )
            _write_worker_unit(
                root,
                "longhao-worker-exec.service",
                memory_current=500_000_000,
                memory_peak=500_000_000,
                memory_stat="inactive_file 200000000\n",
            )
            state = {
                "workers": {
                    "chair-run": {"worker_unit": "longhao-worker-chair.service", "role": "chair", "status": "running"},
                    "exec-run": {"worker_unit": "longhao-worker-exec.service", "role": "worker", "status": "running"},
                },
                "resource_guard": {},
            }

            decision = _refresh_and_decide(root, state)

            self.assertTrue(decision.allowed)
            self.assertEqual(state["resource_guard"]["control_memory_current_bytes"], 3_000_000_000)
            self.assertEqual(state["resource_guard"]["control_unit_count"], 1)
            self.assertEqual(state["resource_guard"]["worker_memory_working_set_bytes"], 300_000_000)
            self.assertEqual(state["resource_guard"]["worker_unit_count"], 1)

    def test_resource_guard_replaces_snapshot_and_drops_stale_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_root_cgroup(root)
            _write_worker_unit(
                root,
                "longhao-worker-a.service",
                memory_current=1_000_000_000,
                memory_peak=1_000_000_000,
                memory_stat="inactive_file 250000000\n",
            )
            state = {
                "workers": {},
                "resource_guard": {
                    "last_check_at": "2000-01-01T00:00:00Z",
                    "stale_pre_upgrade_metric": 9_999_999_999,
                },
            }

            _refresh_and_decide(root, state)

            self.assertEqual(set(state["resource_guard"].keys()), EXPECTED_RESOURCE_GUARD_KEYS)
            self.assertEqual(state["resource_guard"]["worker_memory_working_set_bytes"], 750_000_000)

    def test_multi_round_maintain_resource_guard_to_dispatch_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_root_cgroup(root)
            worker_a = {"worker_unit": "longhao-worker-a.service", "status": "running"}
            state = {"workers": {"run-a": worker_a}, "resource_guard": {}}

            # Round 1: high reclaimable cache, low working set -> admitted.
            _write_worker_unit(
                root,
                "longhao-worker-a.service",
                memory_current=3_000_000_000,
                memory_peak=3_000_000_000,
                memory_stat="inactive_file 1800000000\n",
            )
            d1 = _refresh_and_decide(root, state)
            self.assertTrue(d1.allowed)
            self.assertEqual(d1.reason, "admitted")
            self.assertEqual(state["resource_guard"]["worker_memory_working_set_bytes"], 1_200_000_000)
            self.assertEqual(worker_a["resource_usage"]["memory_current_bytes"], 3_000_000_000)
            self.assertEqual(worker_a["resource_usage"]["memory_peak_bytes"], 3_000_000_000)

            # Round 2: working set reaches threshold -> rejected.
            _write_worker_unit(
                root,
                "longhao-worker-a.service",
                memory_current=3_400_000_000,
                memory_peak=3_500_000_000,
                memory_stat=f"inactive_file {3_400_000_000 - DEFAULT_MEMORY_HIGH_BYTES}\n",
            )
            d2 = _refresh_and_decide(root, state)
            self.assertFalse(d2.allowed)
            self.assertEqual(d2.reason, "worker memory admission threshold reached")
            self.assertEqual(
                state["resource_guard"]["worker_memory_working_set_bytes"],
                DEFAULT_MEMORY_HIGH_BYTES,
            )
            self.assertEqual(worker_a["resource_usage"]["memory_current_bytes"], 3_400_000_000)
            self.assertEqual(worker_a["resource_usage"]["memory_peak_bytes"], 3_500_000_000)

            # Round 3: working set drops below threshold while memory.current stays high -> admitted.
            _write_worker_unit(
                root,
                "longhao-worker-a.service",
                memory_current=2_900_000_000,
                memory_peak=2_900_000_000,
                memory_stat="inactive_file 1500000000\n",
            )
            d3 = _refresh_and_decide(root, state)
            self.assertTrue(d3.allowed)
            self.assertEqual(d3.reason, "admitted")
            self.assertEqual(state["resource_guard"]["worker_memory_working_set_bytes"], 1_400_000_000)
            self.assertEqual(worker_a["resource_usage"]["memory_current_bytes"], 2_900_000_000)
            self.assertEqual(worker_a["resource_usage"]["memory_peak_bytes"], 3_500_000_000)

            # Round 4: memory.stat becomes malformed while memory.current >= threshold -> rejected.
            _write_worker_unit(
                root,
                "longhao-worker-a.service",
                memory_current=2_800_000_000,
                memory_peak=2_800_000_000,
                memory_stat="inactive_file corrupt\n",
            )
            d4 = _refresh_and_decide(root, state)
            self.assertFalse(d4.allowed)
            self.assertEqual(d4.reason, "worker memory admission threshold reached")
            self.assertEqual(state["resource_guard"]["worker_memory_working_set_bytes"], 2_800_000_000)
            self.assertEqual(worker_a["resource_usage"]["memory_current_bytes"], 2_800_000_000)
            self.assertEqual(worker_a["resource_usage"]["memory_peak_bytes"], 3_500_000_000)
            self.assertEqual(set(state["resource_guard"].keys()), EXPECTED_RESOURCE_GUARD_KEYS)

    def test_observed_three_unit_snapshot_still_rejects_above_threshold(self) -> None:
        # Observed 2026-12-25T04:58:52Z values: total current=4289716224,
        # inactive_file=1557864448, working_set=2731851776 (> 2684354560).
        observed_units = [
            ("longhao-worker-obs1.service", 2667728896, 1440804864),
            ("longhao-worker-obs2.service", 868044800, 72511488),
            ("longhao-worker-obs3.service", 753942528, 44548096),
        ]
        expected_current_total = 4289716224
        expected_inactive_total = 1557864448
        expected_working_set = 2731851776
        self.assertEqual(expected_current_total - expected_inactive_total, expected_working_set)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_root_cgroup(root, memory_current=f"{expected_current_total}\n")
            workers = {}
            for idx, (unit_name, current, inactive) in enumerate(observed_units, 1):
                _write_worker_unit(
                    root,
                    unit_name,
                    memory_current=current,
                    memory_peak=current,
                    memory_stat=f"inactive_file {inactive}\n",
                )
                workers[f"run-obs-{idx}"] = {"worker_unit": unit_name, "status": "running"}
            state = {"workers": workers, "resource_guard": {}}

            decision = _refresh_and_decide(root, state)

            self.assertFalse(decision.allowed)
            self.assertEqual(decision.reason, "worker memory admission threshold reached")
            self.assertEqual(
                state["resource_guard"]["worker_memory_working_set_bytes"],
                expected_working_set,
            )
            self.assertEqual(state["resource_guard"]["worker_unit_count"], 3)
            self.assertEqual(
                sum(w["resource_usage"]["memory_current_bytes"] for w in state["workers"].values()),
                expected_current_total,
            )

    def test_upgrade_first_round_without_working_set_bypasses_throttle_and_rejects(self) -> None:
        observed_units = [
            ("longhao-worker-obs1.service", 2667728896, 1440804864),
            ("longhao-worker-obs2.service", 868044800, 72511488),
            ("longhao-worker-obs3.service", 753942528, 44548096),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_root_cgroup(root, memory_current="4289716224\n")
            for unit_name, current, inactive in observed_units:
                _write_worker_unit(
                    root,
                    unit_name,
                    memory_current=current,
                    memory_peak=current,
                    memory_stat=f"inactive_file {inactive}\n",
                )
            state = {
                "workers": {},
                "resource_guard": {
                    "last_check_at": supervisor_runtime.utc_now(),
                    "stale_pre_upgrade_metric": 4289716224,
                },
            }
            with (
                mock.patch.object(supervisor_runtime, "_current_cgroup_path", return_value=root),
                mock.patch.object(
                    supervisor_runtime,
                    "_host_available_memory_bytes",
                    return_value=12_000_000_000,
                ),
            ):
                sampled = supervisor_runtime.maintain_resource_guard({}, state)
                decision = resource_admission.decide({}, state)
                second_sampled = supervisor_runtime.maintain_resource_guard({}, state)

            self.assertTrue(sampled)
            self.assertEqual(set(state["resource_guard"].keys()), EXPECTED_RESOURCE_GUARD_KEYS)
            self.assertEqual(state["resource_guard"]["worker_memory_working_set_bytes"], 2731851776)
            self.assertFalse(decision.allowed)
            self.assertEqual(decision.reason, "worker memory admission threshold reached")
            self.assertFalse(second_sampled)

    def test_throttle_still_applies_when_working_set_is_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_root_cgroup(root, memory_current="0\n")
            state = {"workers": {}, "resource_guard": {}}
            with (
                mock.patch.object(supervisor_runtime, "_current_cgroup_path", return_value=root),
                mock.patch.object(
                    supervisor_runtime,
                    "_host_available_memory_bytes",
                    return_value=12_000_000_000,
                ),
            ):
                first_sampled = supervisor_runtime.maintain_resource_guard({}, state)
                second_sampled = supervisor_runtime.maintain_resource_guard({}, state)

            self.assertTrue(first_sampled)
            self.assertEqual(state["resource_guard"]["worker_memory_working_set_bytes"], 0)
            self.assertFalse(second_sampled)
