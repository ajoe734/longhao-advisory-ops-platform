"""Quota checks never require an online account in the test suite."""
from concurrent.futures import Future
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import json
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from adapters.base import DeliveryRequest
from control_plane.domain.lane_health import quota_pool_key
from control_plane.infra.runtime_repo import load_runtime_state, save_runtime_state
from control_plane.runtime import supervisor_runtime as runtime
from control_plane.runtime import codex_quota as quota


def limits():
    return {"rateLimits": {"primary": {"usedPercent": 18, "resetsAt": time.time() + 3000}}}


class QuotaTest(unittest.TestCase):
    def setUp(self):
        self.model = "available-model"
        self.pool = quota_pool_key("codex", "account", self.model)
        self.key = "pool:" + self.pool
        self.config = {
            "paths": {"status_file": "/work/board.json"},
            "agents": {"lane": {"provider": "engine"}, "peer": {"provider": "engine"}},
            "providers": {"engine": {"delivery_mode": "codex", "codex": {
                "cli": sys.executable, "config_home": "/worker", "model": self.model}}},
            "supervisor": {"provider_capabilities_refresh_interval_seconds": 600},
        }
        self.info = {
            "verified": "verified", "installed": True, "auth_ready": True,
            "selected_model": self.model, "delivery_mode": "codex",
            "paths": {"binary": sys.executable, "resolved_codex_home": "/worker"},
            "identity": {"fingerprint": "account", "state": "auth_ready",
                         "provider_family": "codex", "quota_pool": self.pool},
        }
        self.report = {"providers": {"engine": self.info}}
        self.pause = {
            "kind": "quota", "scope": "quota_pool", "lane_id": "lane",
            "identity_fingerprint": "account", "quota_pool": self.pool,
            "paused_at": "2026-01-01T00:00:00Z", "resume_at": time.time() + 86400,
            "resume_at_source": "reason_hint",
        }
        self.failure = {"provider": "lane", "failure_kind": "quota/terminal",
                        "paused_at": self.pause["paused_at"]}
        self.state = {"provider_pauses": {self.key: self.pause},
                      "dispatch_pauses": [self.failure]}
        self.job = Future()
        for mock in (patch.object(quota, "_checks", {}),
                     patch.object(quota._executor, "submit", return_value=self.job)):
            mock.start()
            self.addCleanup(mock.stop)

    def tick(self):
        return runtime.expire_provider_pauses(self.config, self.state, self.report)

    def blocked(self, lane="lane"):
        return runtime.is_agent_dispatch_paused(self.config, self.state, lane, provider_report=self.report)

    @contextmanager
    def fake_launcher(self):
        self.config["agents"]["lane"]["adapter"] = "codex"
        with (patch("adapters.codex.command_exists", return_value=sys.executable),
              patch("adapters.codex.worker_result_path", return_value="/work/result.json"),
              patch("adapters.codex.spawn_background_process", return_value=(Mock(pid=42), None)) as spawn,
              patch.object(runtime, "write_activity_log")):
            yield spawn

    def start_codex(self, **metadata):
        with self.fake_launcher():
            request = runtime.build_request(self.config, {
                "target_agent": "lane", "message": "task", "metadata": metadata})
            ok, run_id, _ = runtime.start_worker_for_request(
                self.config, self.state, self.report, request, queue_event_id="event",
                attempt_count=1, event_id_for_log="event")
        self.assertTrue(ok, run_id)
        return self.state["workers"][run_id]

    def fail_worker(self, worker, *, live=False):
        reason = " ".join(("You've hit", "your usage", "limit.", "Resets in", "96h."))
        if not live:
            runtime.maybe_pause_provider_for_terminal_failure(self.config, self.state, worker, reason)
            return
        signal = runtime.WorkerFailureSignal(reason, "worker", True)
        with (patch.object(runtime, "terminate_worker_pid"),
              patch.object(runtime, "maybe_reassign_task_after_worker_failure", return_value=None),
              patch.object(runtime, "finalize_terminal_worker_outcome")):
            runtime.handle_worker_failure_signal(
                self.config, self.state, self.report, worker, signal, current_mode="execution", live=True)

    def test_override_survives_default_change_until_matching_probe(self):
        self.state = {}
        self.config["agents"]["lane"]["model_preference"] = "model-a"
        self.select_model("model-b")
        worker = self.start_codex()
        self.assertEqual("model-a", quota.worker_model(worker))
        self.fail_worker(worker)
        self.assertTrue(self.blocked())
        key = self.select_model("model-a")
        self.assertTrue(self.blocked())
        with patch.object(runtime, "write_activity_log"):
            self.assertFalse(runtime.prune_unmatched_provider_pauses({}, self.config, self.state, self.report))
        self.assertEqual([key], list(self.state["provider_pauses"]))
        self.assertEqual([], self.tick())
        self.assertTrue(self.blocked())
        self.job.set_result(True)
        self.assertEqual([key], self.tick())
        self.assertFalse(self.blocked())

    def test_launch_identity_and_probe_follow_agent_or_provider_preference(self):
        for source in ("provider", "agent", "provider-default"):
            with self.subTest(source=source):
                self.state = {}
                quota._checks.clear()
                self.config["agents"]["lane"] = {"provider": "engine"}
                provider = self.config["providers"]["engine"]
                provider["model_preference"] = {"lane": "model-a"}
                if source == "agent":
                    self.config["agents"]["lane"]["model_preference"] = "model-a"
                    provider["model_preference"]["lane"] = "ignored"
                if source == "provider-default":
                    self.config["agents"]["lane"] = {"provider": "lane"}
                    self.config["providers"]["lane"] = provider
                    self.report["providers"]["lane"] = self.info
                    provider["model_preference"] = {"default": "model-a"}
                worker = self.start_codex()
                self.assertEqual("model-a", quota.worker_model(worker))
                pool = quota_pool_key("codex", "account", "model-a")
                self.assertEqual(pool, worker["identity"]["quota_pool"])
                self.assertEqual(self.pool, self.info["identity"]["quota_pool"])
                self.fail_worker(worker, live=True)
                self.assertEqual(["pool:" + pool], list(self.state["provider_pauses"]))
                self.assertTrue(self.blocked())
                self.assertFalse(self.blocked("peer"))
                self.assertEqual([], self.tick())
                self.assertEqual("model-a", quota._checks[pool][0].model)

    def test_preference_change_during_probe_retains_the_old_pool(self):
        self.state = {}
        lane = self.config["agents"]["lane"]
        lane["model_preference"] = "model-a"
        self.fail_worker(self.start_codex())
        self.assertEqual([], self.tick())
        lane["model_preference"] = "model-b"
        self.job.set_result(True)
        self.assertEqual([], self.tick())
        with patch.object(runtime, "write_activity_log"):
            self.assertFalse(runtime.prune_unmatched_provider_pauses({}, self.config, self.state, self.report))
        self.assertFalse(self.blocked())
        lane["model_preference"] = "model-a"
        self.assertTrue(self.blocked())
        self.assertEqual(1, len(self.tick()))
        quota._executor.submit.assert_called_once()

    def test_fixed_scope_is_pinned_at_launch_and_requires_matching_override(self):
        self.state = {}
        key = self.select_model("model-b", "shared")
        self.config["agents"]["lane"]["model_preference"] = "model-a"
        worker = self.start_codex()
        self.select_model("model-b")
        self.fail_worker(worker)
        self.assertEqual([key], list(self.state["provider_pauses"]))
        self.assertEqual([], self.tick())
        quota._executor.submit.assert_not_called()
        self.select_model("model-b", "shared")
        self.assertTrue(self.blocked("peer"))
        self.assertEqual([], self.tick())
        self.assertEqual("model-a", quota._checks[key.removeprefix("pool:")][0].model)
        self.job.set_result(True)
        self.assertEqual([key], self.tick())
        self.assertFalse(self.blocked("peer"))

    def test_old_worker_command_corrects_provider_pool_at_both_failure_entries(self):
        for live in (False, True):
            with self.subTest(live=live):
                self.state = {}
                self.select_model("model-b")
                self.config["agents"]["lane"]["model_preference"] = "model-a"
                worker = {"agent_id": "lane", "mode": "codex", "identity": deepcopy(self.info["identity"]),
                          "command": ["codex", "exec", "--model", "model-a", "task"], "pid": 42}
                self.fail_worker(worker, live=live)
                self.assertTrue(self.blocked())
                self.assertFalse(self.blocked("peer"))
                key = self.select_model("model-a")
                self.assertTrue(self.blocked())
                self.assertEqual([key], list(self.state["provider_pauses"]))

    def test_legacy_miskeyed_pause_does_not_move_to_the_default_model(self):
        self.pause["model"] = "model-a"
        self.config["agents"]["lane"]["model_preference"] = "model-a"
        self.assertTrue(self.blocked())
        self.assertFalse(self.blocked("peer"))
        self.select_model("model-a")
        self.assertTrue(self.blocked("peer"))
        with patch.object(runtime, "write_activity_log"):
            self.assertFalse(runtime.prune_unmatched_provider_pauses({}, self.config, self.state, self.report))
        self.assertEqual([], self.tick())
        self.job.set_result(True)
        self.assertEqual([self.key], self.tick())
        self.assertFalse(self.blocked())

    def test_default_failure_cannot_overwrite_a_miskeyed_legacy_hold(self):
        self.pause["model"] = "model-a"
        self.config["agents"]["peer"]["model_preference"] = "model-a"
        self.assertTrue(self.blocked("peer"))
        self.fail_worker(self.start_codex())
        self.assertTrue(self.blocked())
        self.assertTrue(self.blocked("peer"))
        self.assertEqual(2, len(self.state["provider_pauses"]))
        self.assertEqual([], self.tick())
        self.job.set_result(True)
        self.assertEqual([self.key], self.tick())
        self.assertFalse(self.blocked())
        self.assertTrue(self.blocked("peer"))

    def test_new_failure_in_same_second_never_reuses_an_earlier_probe(self):
        self.state = {}
        with patch.object(runtime, "utc_now", return_value=self.failure["paused_at"]):
            worker = self.start_codex()
            self.fail_worker(worker)
            self.assertEqual([], self.tick())
            self.job.set_result(True)
            self.fail_worker(dict(worker, run_id="new"))
            self.assertEqual([], self.tick())
        self.assertTrue(self.blocked())
        quota._executor.submit.assert_called_once()

    def test_recovery_clears_only_matching_worker_record_for_a_shared_provider(self):
        self.state = {}
        worker = self.start_codex()
        self.fail_worker(worker)
        self.assertEqual([], self.tick())
        record = dict(self.failure, provider=worker["provider"], worker_run_id=worker["run_id"],
                      paused_at=self.state["provider_pauses"][self.key]["paused_at"])
        other = [dict(record, worker_run_id="other"), dict(record, provider="other"),
                 dict(record, failure_kind="auth"),
                 dict(record, blocked_until="operator")]
        self.state["dispatch_pauses"] = [record, *other]
        self.job.set_result(True)
        self.assertEqual([self.key], self.tick())
        self.assertEqual(other, self.state["dispatch_pauses"])

    def test_chair_clear_must_check_every_target_before_clearing(self):
        self.state["provider_pauses"] = {
            "login": dict(self.pause, scope="identity", kind="auth", resume_at=None),
            self.key: self.pause,
        }
        action = {"action": "clear_pause", "agent": "lane", "reason": "login restored"}
        with patch.object(runtime, "write_activity_log"):
            self.assertFalse(runtime.apply_chair_provider_action(self.config, self.state, action))
        self.assertTrue(self.blocked())
        self.assertIn(self.key, self.state["provider_pauses"])

    def test_queue_checks_explicit_override_then_resumes_on_its_own_evidence(self):
        self.state = {}
        self.config["agents"]["lane"]["model_preference"] = "model-b"
        worker = self.start_codex(model_preference="model-a")
        self.fail_worker(worker, live=True)
        worker["status"] = "failed"
        pool = quota_pool_key("codex", "account", "model-a")
        self.assertEqual(pool, worker["identity"]["quota_pool"])
        self.assertFalse(self.blocked())
        self.assertEqual([], self.tick())
        quota._executor.submit.assert_not_called()
        event = {"event_id": "queued", "target_agent": "lane", "message": "task",
                 "metadata": {"model_preference": "model-a"}}
        with (self.fake_launcher() as spawn,
              patch.object(runtime, "load_status", return_value={"tasks": []}),
              patch.object(runtime, "load_event_queue", return_value=[event])):
            self.assertTrue(runtime.process_queue(self.config, self.state, self.report))
            record = runtime.queue_status(self.state, "queued")
            self.assertEqual("waiting_capacity", record["status"])
            self.assertEqual(0, record["attempt_count"])
            spawn.assert_not_called()
            self.assertEqual("model-a", quota._checks[pool][0].model)
            self.job.set_result(True)
            record["next_retry_at"] = "2020-01-01T00:00:00Z"
            self.assertTrue(runtime.process_queue(self.config, self.state, self.report))
            self.assertEqual("started", record["status"])
            self.assertNotIn("pool:" + pool, self.state["provider_pauses"])
            self.assertEqual("model-a", quota.worker_model(self.state["workers"][record["run_id"]]))
            spawn.assert_called_once()
            quota._executor.submit.assert_called_once()

    def test_explicit_independent_pool_does_not_bypass_other_restrictions(self):
        self.config["agents"]["lane"]["model_preference"] = self.model
        self.assertTrue(self.blocked())
        worker = self.start_codex(model_preference="model-b")
        self.assertEqual("model-b", quota.worker_model(worker))
        self.assertIn(self.key, self.state["provider_pauses"])
        worker["status"] = "failed"
        for kind in ("auth", "manual", "capacity"):
            with self.subTest(kind=kind), self.fake_launcher() as spawn:
                self.state["provider_pauses"]["lane"] = {"kind": kind, "scope": "lane", "lane_id": "lane"}
                request = runtime.request_for_worker(self.config, worker)
                ok, _, _ = runtime.start_worker_for_request(
                    self.config, self.state, self.report, request, queue_event_id="queued",
                    attempt_count=1, event_id_for_log="queued")
                self.assertFalse(ok)
                spawn.assert_not_called()

    def test_retry_uses_snapshot_model_instead_of_new_preference(self):
        # The retry parent occupies one slot under the existing capacity policy.
        self.config["ready_dispatcher"] = {"max_tasks_per_agent": 2}
        self.config["agents"]["lane"].update(adapter="codex", model_preference="another")
        request = DeliveryRequest("lane", "engine", "codex", "retry", metadata={"model_preference": self.model})
        worker = {"status": "retry_backoff", "next_retry_at": "2020-01-01T00:00:00Z", "run_id": "old",
                  "queue_event_id": "retry", "agent_id": "lane", "request_snapshot": runtime.request_snapshot(request)}
        self.state["workers"] = {"old": worker}
        with self.fake_launcher() as spawn:
            self.assertTrue(runtime.retry_due_workers(
                self.config, self.state, self.report, datetime.now(timezone.utc)))
            self.assertEqual("retry_backoff", worker["status"])
            spawn.assert_not_called()
            self.pause["resume_at"] = time.time() - 1
            self.assertEqual([self.key], self.tick())
            worker["next_retry_at"] = "2020-01-01T00:00:00Z"
            self.assertTrue(runtime.retry_due_workers(
                self.config, self.state, self.report, datetime.now(timezone.utc)))
            self.assertEqual("retried", worker["status"])
            spawn.assert_called_once()

    def test_login_recovery_cannot_clear_quota_or_manual_holds_on_the_same_lane(self):
        self.state["chair_review"] = {"blocked": {"reason": "no lane"}}
        self.state["provider_pauses"].update({
            "login": dict(self.pause, kind="auth", scope="identity"),
            "manual": {"kind": "manual", "scope": "lane", "lane_id": "lane"},
        })
        with (patch.object(runtime, "_force_recovery_probe", return_value=self.report),
              patch.object(runtime, "write_activity_log")):
            self.assertTrue(runtime.break_full_deadlock(
                self.config, self.state, {"tasks": [{"id": "task", "status": "todo"}]}))
        self.assertEqual({self.key, "manual"}, set(self.state["provider_pauses"]))
        self.assertEqual([self.failure], self.state["dispatch_pauses"])

    def select_model(self, model, scope=None):
        settings = self.config["providers"]["engine"]["codex"]
        settings.update(model=model, quota_scope=scope)
        self.info["selected_model"] = model
        pool = quota_pool_key("codex", "account", scope or model)
        self.info["identity"]["quota_pool"] = pool
        return "pool:" + pool

    def pause_worker(self, scope):
        self.key = self.select_model("model-a", scope)
        worker = {"agent_id": "lane", "mode": "codex", "identity": deepcopy(self.info["identity"]),
                  "command": ["codex", "exec", "--model", "model-a", "task"]}
        self.state = {}
        self.fail_worker(worker)
        self.pause = self.state["provider_pauses"][self.key]
        self.assertEqual("reason_hint", self.pause["resume_at_source"])

    def test_shared_pool_recovers_for_the_failed_model(self):
        self.pause_worker("shared")
        self.assertEqual("model-a", self.pause["model"])
        self.assertEqual([], self.tick())
        self.job.set_result(True)
        self.assertEqual([self.key], self.tick())
        quota._executor.submit.assert_called_once()

    def fail_concurrent_models(self, first, second, *, live, scope="shared"):
        self.state = {}
        self.config["ready_dispatcher"] = {"max_tasks_per_agent": 2}
        self.select_model(second, scope)
        # Both launches predate the first failure. Exercise finalization and
        # its dispatch records even on the live signal path.
        workers = [self.start_codex(model_preference=model) for model in (first, second)]
        with (patch.object(runtime, "terminate_worker_pid"),
              patch.object(runtime, "record_worker_evidence", return_value="test"),
              patch.object(runtime, "write_activity_log"),
              patch.object(runtime, "maybe_reassign_task_after_worker_failure", return_value=None)):
            for worker, hours in zip(workers, (96, 48)):
                reason = f"You've hit your usage limit. Resets in {hours}h."
                if live:
                    signal = runtime.WorkerFailureSignal(reason, "worker", True)
                    runtime.handle_worker_failure_signal(
                        self.config, self.state, self.report, worker, signal, current_mode="execution", live=True)
                else:
                    runtime.finalize_terminal_worker_outcome(
                        self.config, self.state, worker, reason, allow_provider_pause=True)
                self.assertEqual("failed", worker["status"])
        return workers

    def test_shared_pool_second_probe_cannot_readmit_first_model(self):
        for live in (False, True):
            for first, second in (("model-a", "model-b"), ("model-b", "model-a")):
                with self.subTest(live=live, first=first):
                    quota._checks.clear()
                    quota._executor.submit.reset_mock()
                    job = Future()
                    quota._executor.submit.return_value = job
                    earlier, later = self.fail_concurrent_models(first, second, live=live)
                    holds = deepcopy(self.state["provider_pauses"])
                    self.assertEqual([], self.tick())
                    probe = quota._checks[self.info["identity"]["quota_pool"]][0]
                    self.assertEqual((second, later["run_id"]), (probe.model, probe.worker_run_id))
                    with self.fake_cli(second) as cli:
                        job.set_result(quota._read_limits(cli, probe.model))
                    retired, = self.tick()
                    self.assertEqual(second, holds.pop(retired)["model"])
                    with self.fake_launcher() as spawn:
                        request = runtime.request_for_worker(self.config, earlier)
                        ok, reason, _ = runtime.start_worker_for_request(
                            self.config, self.state, self.report, request, queue_event_id="retry",
                            attempt_count=1, event_id_for_log="retry")
                        self.assertFalse(ok, f"{first} admitted on {second} evidence")
                        self.assertEqual("resource_admission:provider_paused", reason)
                        spawn.assert_not_called()
                    self.assertTrue(self.blocked("peer"))
                    self.assertEqual([first], [p["model"] for p in holds.values()])
                    self.assertEqual(holds, self.state["provider_pauses"])
                    self.assertEqual([earlier["run_id"]], [p["worker_run_id"] for p in self.state["dispatch_pauses"]])
                    quota._executor.submit.assert_called_once()

    def test_shared_pool_first_probe_leaves_second_throttled_across_reload(self):
        first, second = self.fail_concurrent_models("model-a", "model-b", live=True)
        self.select_model("model-a", "shared")
        pool = self.info["identity"]["quota_pool"]
        with tempfile.TemporaryDirectory() as tmp:
            self.config["paths"].update(state_file=f"{tmp}/state.json", event_queue=f"{tmp}/queue.jsonl")
            save_runtime_state(self.config, self.state)
            self.assertEqual([], self.tick())
            self.assertIn(pool, quota._checks)
            self.assertEqual(first["run_id"], quota._checks[pool][0].worker_run_id)
            self.job.set_result(True)
            self.state = load_runtime_state(self.config)
        self.assertEqual(1, len(self.tick()))
        remaining, = self.state["provider_pauses"].values()
        self.assertEqual(second["run_id"], remaining["worker_run_id"])
        self.assertTrue(self.blocked())
        self.select_model("model-b", "shared")
        started = quota._checks[pool][1]
        job = Future()
        quota._executor.submit.return_value = job
        with patch.object(quota.time, "monotonic", return_value=started + 599) as clock:
            self.assertEqual([], self.tick())
            quota._executor.submit.assert_called_once()
            clock.return_value += 1
            self.assertEqual([], self.tick())
            self.assertEqual(second["run_id"], quota._checks[pool][0].worker_run_id)
            self.assertTrue(self.blocked())
            job.set_result(True)
            self.assertEqual(1, len(self.tick()))
        self.assertEqual(2, quota._executor.submit.call_count)
        self.assertFalse(self.blocked())
        self.assertFalse(self.state["dispatch_pauses"])
        self.assertEqual("model-b", quota.worker_model(self.start_codex()))

    def test_legacy_recovery_keeps_other_models_same_second_dispatch_record(self):
        # Legacy dispatch matching falls back to provider == lane and paused_at.
        self.config["agents"]["lane"]["provider"] = "lane"
        self.config["providers"]["lane"] = self.config["providers"]["engine"]
        self.report["providers"]["lane"] = self.info
        with patch.object(runtime, "utc_now", return_value=self.pause["paused_at"]):
            _, second = self.fail_concurrent_models("model-a", "model-b", live=True)
        key = self.select_model("model-a", "shared")
        legacy = self.state["provider_pauses"][key]
        legacy.pop("worker_run_id")
        legacy.pop("quota_scope")
        self.assertEqual([], self.tick())
        self.job.set_result(True)
        self.assertEqual([key], self.tick())
        self.assertTrue(self.blocked())
        self.assertEqual([second["run_id"]], [p["worker_run_id"] for p in self.state["dispatch_pauses"]])

    def test_shared_pool_repeat_after_independent_expiry_replaces_only_its_own_hold(self):
        _, second = self.fail_concurrent_models("model-a", "model-b", live=False)
        holds = self.state["provider_pauses"]
        keys = {p["model"]: key for key, p in holds.items()}
        self.assertEqual({"model-a", "model-b"}, set(keys))
        first_key, second_key = keys["model-a"], keys["model-b"]
        self.assertGreater(holds[first_key]["resume_at"], holds[second_key]["resume_at"])
        holds[first_key]["resume_at"] = time.time() - 1
        self.assertEqual([first_key], self.tick())
        self.assertTrue(self.blocked())
        self.job.set_result(True)
        self.fail_worker(dict(second, run_id="repeat"))
        self.assertEqual([], self.tick())
        self.assertEqual([second_key], list(holds))
        self.assertEqual("repeat", holds[second_key]["worker_run_id"])
        self.assertTrue(self.blocked())
        holds[second_key]["resume_at"] = time.time() - 1
        self.assertEqual([second_key], self.tick())
        self.assertFalse(self.blocked())
        quota._executor.submit.assert_called_once()

    def test_concurrent_default_pools_recover_independently(self):
        self.fail_concurrent_models("model-a", "model-b", live=False, scope=None)
        self.assertEqual([], self.tick())
        self.job.set_result(True)
        self.assertEqual(["pool:codex:account:model-b"], self.tick())
        self.assertFalse(self.blocked())
        self.select_model("model-a")
        self.assertTrue(self.blocked())
        self.assertEqual(["pool:codex:account:model-a"], list(self.state["provider_pauses"]))

    def test_legacy_pool_without_model_identifies_only_a_default_model(self):
        # The two configurations produce the same pool key. Only the default
        # pool itself identifies the model of a legacy failure.
        for scope in (None, self.model):
            with self.subTest(scope=scope):
                self.state = {}
                self.select_model(self.model, scope)
                worker = self.start_codex()
                self.state["provider_pauses"] = {self.key: deepcopy(self.pause)}
                self.fail_worker(worker)
                holds = self.state["provider_pauses"]
                if scope is None:
                    self.assertEqual([self.key], list(holds))
                    self.assertEqual(worker["run_id"], holds[self.key]["worker_run_id"])
                else:
                    self.assertEqual([], self.tick())
                    self.job.set_result(True)
                    self.assertEqual(1, len(self.tick()))
                    self.assertEqual({self.key: self.pause}, holds)
                    self.assertTrue(self.blocked())

    def test_live_failure_uses_launch_override_and_rechecks_model_after_probe(self):
        key = self.select_model("model-b", "shared")
        self.state = {}
        self.fail_worker(self.start_codex(model_preference="model-a"), live=True)
        self.assertEqual("model-a", self.state["provider_pauses"][key]["model"])
        self.assertEqual([], self.tick())
        quota._executor.submit.assert_not_called()
        self.select_model("model-a", "shared")
        self.assertEqual([], self.tick())
        self.select_model("model-b", "shared")
        self.job.set_result(True)
        self.assertEqual([], self.tick())
        self.assertIn(key, self.state["provider_pauses"])
        quota._executor.submit.assert_called_once()

    def test_missing_launch_model_cannot_be_inferred_from_current_settings(self):
        for command in (None, ["codex", "exec", "task"], ["codex", "exec", "--model", "task"]):
            with self.subTest(command=command):
                worker = {"agent_id": "lane", "mode": "codex", "identity": self.info["identity"],
                          "command": command}
                runtime.maybe_pause_provider_for_terminal_failure(
                    self.config, self.state, worker, "You've hit your usage limit. Resets in 96h.")
                self.assertIsNone(self.state["provider_pauses"][self.key]["model"])
                self.assertEqual([], self.tick())
                quota._executor.submit.assert_not_called()

    def test_shared_pool_rejects_switch_before_probe_even_if_only_new_model_listed(self):
        self.pause_worker("shared")
        original = deepcopy(self.pause)
        self.assertEqual(self.key, self.select_model("model-b", "shared"))
        self.assertEqual([], self.tick())
        with self.fake_cli("model-b") as proc:
            self.assertFalse(quota._read_limits(proc, "model-a"))
            self.job.set_result(quota._read_limits(proc, "model-b"))
        self.assertTrue(self.job.result())
        self.assertEqual([], self.tick())
        self.assertEqual(original, self.state["provider_pauses"][self.key])
        quota._executor.submit.assert_not_called()

    def test_model_scoped_pool_survives_switch(self):
        self.pause_worker(None)
        self.assertNotEqual(self.key, self.select_model("model-b"))
        self.assertEqual([], self.tick())
        self.job.set_result(True)
        self.assertEqual([], self.tick())
        # Reconciliation and finalization prune unmatched pools after expiry.
        with patch.object(runtime, "write_activity_log"):
            self.assertFalse(runtime.prune_unmatched_provider_pauses({}, self.config, self.state, self.report))
        self.assertIn(self.key, self.state["provider_pauses"])
        quota._executor.submit.assert_not_called()
        self.assertFalse(runtime.is_agent_dispatch_paused(
            self.config, self.state, "lane", provider_report=self.report))
        self.select_model("model-a")
        self.assertTrue(runtime.is_agent_dispatch_paused(
            self.config, self.state, "lane", provider_report=self.report))

    def test_model_switch_does_not_keep_an_abandoned_account(self):
        self.pause_worker(None)
        self.select_model("model-b")
        self.info["identity"].update(fingerprint="other", quota_pool=quota_pool_key("codex", "other", "model-b"))
        with patch.object(runtime, "write_activity_log"):
            self.assertTrue(runtime.prune_unmatched_provider_pauses({}, self.config, self.state, self.report))
        self.assertNotIn(self.key, self.state["provider_pauses"])

    def test_legacy_shared_pool_waits_for_deadline_even_if_scope_equals_model(self):
        for scope in ("shared", "model-a"):
            with self.subTest(scope=scope):
                self.pause_worker(scope)
                self.pause.pop("model", None)
                self.assertEqual([], self.tick())
                quota._executor.submit.assert_not_called()
                self.pause["resume_at"] = time.time() - 1
                self.assertEqual([self.key], self.tick())

    def test_same_generation_clears_only_its_own_terminal_record(self):
        self.assertNotIn("model", self.pause)  # Legacy model-scoped pool.
        untouched = [dict(self.failure, **change) for change in [
            {"provider": "peer"}, {"paused_at": "later"}, {"blocked_until": "tomorrow"},
            {"failure_kind": "auth"}, {"failure_kind": "manual"}]]
        self.state["dispatch_pauses"].extend(untouched)
        self.state["provider_pauses"]["other"] = dict(self.pause, kind="auth", scope="lane", lane_id="other")
        original = deepcopy(self.state)
        self.assertEqual([], self.tick())
        self.assertEqual([], self.tick())
        self.job.set_result(True)
        for state in (self.state, original):  # watch mode reloads the state once
            self.state = state
            self.assertEqual([self.key], self.tick())
            self.assertEqual(untouched, state["dispatch_pauses"])
            self.assertEqual(["other"], list(state["provider_pauses"]))
            self.assertFalse(runtime.is_agent_dispatch_paused(
                self.config, state, "peer", provider_report=self.report))
        quota._executor.submit.assert_called_once()

    def test_same_account_auth_still_blocks_all_shared_lanes(self):
        self.state["provider_pauses"]["login"] = dict(self.pause, kind="auth", scope="identity")
        self.tick()
        self.job.set_result(True)
        self.assertEqual([self.key], self.tick())
        for lane in self.config["agents"]:
            self.assertTrue(runtime.is_agent_dispatch_paused(
                self.config, self.state, lane, provider_report=self.report))

    def test_changes_during_probe_never_reuse_evidence(self):
        self.tick()
        self.job.set_result(True)
        for obj, change in [
            (self.pause, {"paused_at": "new"}), (self.pause, {"kind": "auth"}),
            (self.pause, {"model": "other"}), (self.pause, {"model": None}),
            (self.pause, {"identity_fingerprint": "other"}), (self.info, {"auth_ready": False}),
            (self.info["paths"], {"binary": "/other"}), (self.info, {"selected_model": "other"}),
            (self.info["identity"], {"fingerprint": "different"}),
            (self.info["identity"], {"quota_pool": "different"}),
            (self.info["paths"], {"resolved_codex_home": "/new"}),
        ]:
            with self.subTest(change=change), patch.dict(obj, change):
                self.assertEqual([], self.tick())
                self.assertIn(self.key, self.state["provider_pauses"])
        quota._executor.submit.assert_called_once()

    def test_untargeted_pauses_and_unknown_reports_do_not_launch(self):
        for obj, change in [
            (self.pause, {"kind": "auth"}), (self.pause, {"scope": "lane"}),
            (self.pause, {"kind": "capacity"}), (self.pause, {"resume_at_source": "reset_seconds"}),
            (self.pause, {"resume_at_source": "operator"}), (self.pause, {"paused_at": None}),
            (self.info, {"verified": "unknown"}), (self.info, {"delivery_mode": "other"}),
            (self.config["supervisor"], {"provider_capabilities_refresh_interval_seconds": 0}),
        ]:
            with self.subTest(change=change), patch.dict(obj, change):
                self.assertEqual([], self.tick())
        quota._executor.submit.assert_not_called()
        self.pause["resume_at"] = time.time() - 1
        self.assertEqual([self.key], self.tick())

    def test_timeout_backoff_and_next_check(self):
        with patch.object(quota.time, "monotonic", return_value=1000) as clock:
            self.tick()
            self.job.set_exception(TimeoutError())
            clock.return_value += 599
            self.assertEqual([], self.tick())
            quota._executor.submit.assert_called_once()
            clock.return_value += 2
            self.assertEqual([], self.tick())
            self.assertEqual(2, quota._executor.submit.call_count)

    def test_ordinary_usage_denial_overrides_available_windows(self):
        result = dict(limits(), ordinaryUsageAllowed=False)
        self.assertFalse(quota.has_headroom(result, time.time()))

    def test_allowed_or_unknown_usage_still_requires_available_windows(self):
        now = time.time()
        for allowed in (True, None):
            with self.subTest(allowed=allowed):
                result = dict(limits(), ordinaryUsageAllowed=allowed)
                self.assertTrue(quota.has_headroom(result, now))
                result["rateLimits"]["primary"]["usedPercent"] = 100
                self.assertFalse(quota.has_headroom(result, now))

    def test_checks_all_windows_and_rejects_unknowns(self):
        window = limits()["rateLimits"]["primary"]
        now = time.time()
        self.assertTrue(quota.has_headroom(limits(), now))
        for group in [
            {}, {"secondary": window}, {"primary": dict(window, usedPercent=True)},
            {"primary": dict(window, usedPercent=100)}, {"primary": dict(window, resetsAt=now)},
            {"primary": window, "secondary": dict(window, usedPercent=100)},
            {"primary": window, "rateLimitReachedType": "usage"},
            {"primary": window, "spendControlReached": True}, {"primary": window, "individualLimit": {}},
        ]:
            with self.subTest(group=group):
                self.assertFalse(quota.has_headroom(dict(limits(), rateLimitsByLimitId={"other": group}), now))

    def fake_cli(self, model, *, rpc_error=False):
        code = """
import json, sys
responses = json.loads(sys.argv[1])
for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    method = request["method"]
    if method == "account/read":
        assert request["params"]["refreshToken"] is False
    print(json.dumps({"method": "notice"}), flush=True)
    print(json.dumps(dict(responses[method], id=request["id"])), flush=True)
"""
        responses = {
            "initialize": {"result": {}},
            "account/read": {"result": {"account": {"type": "chatgpt"}}},
            "account/rateLimits/read": {"result": limits()},
            "model/list": {"result": {"data": [{"model": model}]}},
        }
        if rpc_error:
            responses["account/rateLimits/read"] = {"error": {"code": 401}}
        return subprocess.Popen([sys.executable, "-c", code, json.dumps(responses)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def test_protocol_reads_matching_model_and_rejects_rpc_errors(self):
        with self.fake_cli(self.model) as proc:
            self.assertTrue(quota._read_limits(proc, self.model))
            self.assertFalse(quota._read_limits(proc, "not-available"))
        with self.fake_cli(self.model, rpc_error=True) as proc:
            with self.assertRaises(ValueError):
                quota._read_limits(proc, self.model)

    def test_changed_login_rejected_before_launch(self):
        probe = quota.Probe(sys.executable, "/worker", self.model, "account", "lane", "stamp")
        with patch.object(quota, "_codex_identity", return_value={"fingerprint": "new"}), \
                patch.object(quota.subprocess, "Popen") as child:
            self.assertFalse(probe.run())
            child.assert_not_called()
