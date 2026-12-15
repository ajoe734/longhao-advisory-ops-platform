"""Quota checks never require an online account in the test suite."""
from concurrent.futures import Future
from copy import deepcopy
import json
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

from adapters.base import DeliveryRequest
from adapters.codex import CodexAdapter
from control_plane.domain.lane_health import quota_pool_key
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

    def start_codex(self, **metadata):
        self.config["agents"]["lane"]["adapter"] = "codex"
        request = runtime.build_request(self.config, {
            "target_agent": "lane", "message": "task", "metadata": metadata})
        with (patch("adapters.codex.command_exists", return_value=sys.executable),
              patch("adapters.codex.worker_result_path", return_value="/work/result.json"),
              patch("adapters.codex.spawn_background_process", return_value=(Mock(pid=42), None)),
              patch.object(runtime, "write_activity_log")):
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
        provider = self.config["providers"]["engine"]
        provider["model_preference"] = {"lane": "model-a"}
        for source in ("provider", "agent", "provider-default"):
            with self.subTest(source=source):
                self.state = {}
                quota._checks.clear()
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
                if source == "agent":
                    self.config["agents"]["lane"]["model_preference"] = "model-b"
                    self.job.set_result(True)
                    self.assertEqual([], self.tick())
                    self.assertFalse(self.blocked())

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
        runtime.maybe_pause_provider_for_terminal_failure(
            self.config, self.state, worker, "You've hit your usage limit. Resets in 96h.")
        self.pause = self.state["provider_pauses"][self.key]
        self.assertEqual("reason_hint", self.pause["resume_at_source"])

    def test_shared_pool_recovers_for_the_failed_model(self):
        self.pause_worker("shared")
        self.assertEqual("model-a", self.pause["model"])
        self.assertEqual([], self.tick())
        self.job.set_result(True)
        self.assertEqual([self.key], self.tick())
        quota._executor.submit.assert_called_once()

    def test_live_failure_uses_launch_override_and_rechecks_model_after_probe(self):
        key = self.select_model("model-b", "shared")
        request = DeliveryRequest("lane", "engine", "codex", "task", metadata={"model_preference": "model-a"})
        with (patch("adapters.codex.command_exists", return_value=sys.executable),
              patch("adapters.codex.worker_result_path", return_value="/work/result.json"),
              patch("adapters.codex.spawn_background_process", return_value=(Mock(pid=42), None))):
            result = CodexAdapter(config=self.config, provider_capabilities=self.report).deliver(request)
        self.assertTrue(result.ok)
        worker = {"agent_id": "lane", "mode": result.mode, "identity": deepcopy(self.info["identity"]),
                  "command": result.command, "pid": result.pid}
        self.state = {}
        signal = runtime.WorkerFailureSignal("You've hit your usage limit. Resets in 96h.", "worker", True)
        with (patch.object(runtime, "terminate_worker_pid"),
              patch.object(runtime, "maybe_reassign_task_after_worker_failure", return_value=None),
              patch.object(runtime, "finalize_terminal_worker_outcome")):
            runtime.handle_worker_failure_signal(
                self.config, self.state, self.report, worker, signal, current_mode="execution", live=True)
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
