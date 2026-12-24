from __future__ import annotations

import io
import json
import os
import selectors
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import claude_permission_prompt_mcp as bridge
from common import _bind_claude_prompt


BRIDGE = Path(bridge.__file__)


def frame(message: dict, legacy: bool = False) -> bytes:
    body = json.dumps(message, ensure_ascii=False).encode("utf-8")
    return (f"Content-Length: {len(body)}\r\n\r\n".encode() + body
            if legacy else body + b"\n")


class SubprocessTransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "config.json"
        self.config.write_text("{}")
        self.env = {**os.environ, "ORCH_STATUS_ROOT": str(self.root),
                    "AI_STATUS_ROOT": str(self.root)}

    def run_bridge(self, data: bytes):
        return subprocess.run([sys.executable, str(BRIDGE), "--config", str(self.config)],
                              input=data, capture_output=True, env=self.env, timeout=5)

    def decode_responses(self, data: bytes, legacy: bool) -> list[dict]:
        if not legacy:
            self.assertTrue(data.endswith(b"\n"), data)
            return [json.loads(line) for line in data.splitlines()]
        messages = []
        while data:
            header, data = data.split(b"\r\n\r\n", 1)
            self.assertTrue(header.startswith(b"Content-Length: "), header)
            length = int(header.split(b": ")[1])
            body, data = data[:length], data[length:]
            self.assertEqual(len(body), length)
            messages.append(json.loads(body))
        return messages

    def test_initialize_notification_ping_and_list_in_both_framings(self):
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "hermetic-client", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": "測試🚦", "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        ]
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                proc = self.run_bridge(b"".join(frame(m, legacy) for m in messages))
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, b"")
                responses = self.decode_responses(proc.stdout, legacy)
                self.assertEqual([r["id"] for r in responses], [1, "測試🚦", 3])
                self.assertEqual(responses[0]["result"]["serverInfo"]["name"], bridge.SERVER_NAME)
                self.assertEqual(responses[1]["result"], {})
                self.assertEqual(responses[2]["result"]["tools"][0]["name"], bridge.TOOL_NAME)

    def test_response_arrives_before_stdin_eof(self):
        # A communicate()-only probe would miss buffering until EOF.
        with subprocess.Popen([sys.executable, str(BRIDGE), "--config", str(self.config)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=self.env) as proc:
            try:
                proc.stdin.write(frame({"jsonrpc": "2.0", "id": 7, "method": "initialize"}))
                proc.stdin.flush()
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=3), "initialize blocked with stdin open")
                response = proc.stdout.readline()
                self.assertEqual(json.loads(response)["id"], 7)
                proc.stdin.close()
                self.assertEqual(proc.wait(timeout=3), 0)
                self.assertEqual(proc.stderr.read(), b"")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)

    def test_empty_input_exits_cleanly(self):
        proc = self.run_bridge(b"")
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, b"", b""))

    def test_tools_call_preserves_allow_deny_and_defer_over_both_transports(self):
        self.config.write_text(json.dumps({
            "paths": {"activity_log": str(self.root / "activity.jsonl"),
                      "approval_queue": str(self.root / "queue.json")},
            "providers": {"claude": {"broker": {"approval_wait_seconds": 0}}}}))
        # Isolate policy lookup from the user's actual settings.
        self.env.update(ORCH_CANONICAL_ROOT=str(self.root), ORCH_WORKSPACE_ROOT=str(self.root))
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                messages = [{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {
                    "name": bridge.TOOL_NAME, "arguments": arguments}}
                    for i, arguments in enumerate((
                        {"tool_name": "Read", "input": {"file_path": "測試.txt"}},
                        {"tool_name": "Edit", "input": {"file_path": "/outside-test-boundary/file"}},
                        {"tool_name": "UnknownTool", "input": {"once": True}}))]
                proc = self.run_bridge(b"".join(frame(m, legacy) for m in messages))
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, b"")
                responses = self.decode_responses(proc.stdout, legacy)
                payloads = [json.loads(r["result"]["content"][0]["text"]) for r in responses]
                self.assertEqual([p["behavior"] for p in payloads], ["allow", "deny", "deny"])
                self.assertEqual(payloads[0]["updatedInput"], {"file_path": "測試.txt"})
                self.assertEqual(payloads[2]["message"], "Approval timed out")
                queued = json.loads((self.root / "queue.json").read_text())["pending"]
                self.assertEqual(len(queued), 1 + int(legacy))
                self.assertTrue(all(not item["remember"] for item in queued))

    def test_malformed_or_truncated_input_fails_closed(self):
        for data in (b"{oops}\n", b"\xff\n", b"[]\n", b"null\n",
                     b'{"method":"ping"}', b"Content-Length: nope\r\n\r\n",
                     b"Content-Length: -1\r\n\r\n", b"Content-Length: 0\r\n\r\n",
                     b"Content-Length: 5\r\n\r\n{}", b"Content-Length: 5\r\n",
                     b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}"):
            with self.subTest(data=data):
                proc = self.run_bridge(data)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, b"")
                self.assertIn(b"Invalid MCP stdio input", proc.stderr)
                self.assertNotIn(b"Traceback", proc.stderr)

    def test_unknown_notifications_do_not_emit_responses(self):
        proc = self.run_bridge(frame({"jsonrpc": "2.0", "method": "notifications/cancelled"})
                               + frame({"jsonrpc": "2.0", "id": 4, "method": "ping"}))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.decode_responses(proc.stdout, False),
                         [{"jsonrpc": "2.0", "id": 4, "result": {}}])


class CodecTests(unittest.TestCase):
    def test_fragmented_reads_and_unicode_byte_lengths(self):
        class FragmentedStream(io.RawIOBase):
            def __init__(self, data):
                self.data = io.BytesIO(data)

            def readable(self):
                return True

            def readinto(self, target):
                chunk = self.data.read(min(len(target), 3))
                target[:len(chunk)] = chunk
                return len(chunk)

        payload = {"jsonrpc": "2.0", "id": "中文🚦", "method": "ping"}
        response = {"jsonrpc": "2.0", "id": "中文🚦", "result": {"text": "a\nb"}}
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                output = io.BytesIO()
                codec = bridge.StdioCodec(io.BufferedReader(FragmentedStream(frame(payload, legacy) * 2)), output)
                self.assertEqual(codec.read_message(), payload)
                codec.write_message(response)
                self.assertEqual(codec.read_message(), payload)
                codec.write_message(response)
                self.assertIsNone(codec.read_message())
                self.assertEqual(output.getvalue(), frame(response, legacy) * 2)

    def test_size_limits_and_framing_cannot_switch_mid_session(self):
        for data in (b"x" * (bridge.StdioCodec.MAX_MESSAGE_BYTES + 1),
                     b"Content-Length: 1048577\r\n\r\n",
                     b"Content-Length: 2\r\nX: " + b"x" * 8192 + b"\r\n\r\n{}"):
            with self.subTest(prefix=data[:50]):
                with self.assertRaises(ValueError):
                    bridge.StdioCodec(io.BytesIO(data), io.BytesIO()).read_message()
        message = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        for legacy in (False, True):
            codec = bridge.StdioCodec(io.BytesIO(frame(message, legacy) + frame(message, not legacy)), io.BytesIO())
            self.assertEqual(codec.read_message(), message)
            with self.assertRaises(ValueError):
                codec.read_message()


class PermissionDecisionTests(unittest.TestCase):
    def test_original_decisions_and_deferred_request_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = {"paths": {"approval_queue": str(Path(tmp) / "queue.json"),
                                "activity_log": str(Path(tmp) / "activity.jsonl")},
                      "providers": {"claude": {"broker": {"approval_wait_seconds": 0}}}}
            # Only external local settings and waiting for an operator are mocked;
            # evaluate_tool_request, handle_tool_call and queue persistence are real.
            with mock.patch("permission_broker._check_claude_allow_rules", return_value=False), \
                    mock.patch.dict(os.environ, {"ORCH_TASK_ID": "TEST", "ORCH_RUN_ID": "run-test",
                                                 "ORCH_SESSION_ID": "session-test"}):
                for tool_input, expected in (({"command": "pwd"}, "allow"),
                                             ({"command": "git reset --hard"}, "deny")):
                    with mock.patch.object(bridge, "wait_for_decision") as wait:
                        result = bridge.handle_tool_call(config, {"tool_name": "Bash", "input": tool_input})
                        payload = json.loads(result["content"][0]["text"])
                        self.assertEqual(payload["behavior"], expected)
                        if expected == "allow":
                            self.assertEqual(payload["updatedInput"], tool_input)
                        wait.assert_not_called()
                self.assertFalse((Path(tmp) / "queue.json").exists())
                for resolution, expected in (({"decision": "allow"}, "allow"),
                                              ({"decision": "deny", "note": "operator拒絕"}, "deny"),
                                              ({"status": "timeout"}, "deny")):
                    with mock.patch.object(bridge, "wait_for_decision", return_value=resolution) as wait:
                        result = bridge.handle_tool_call(config, {"tool_name": "UnknownTool",
                                                                 "input": {"value": "一次性"}})
                        payload = json.loads(result["content"][0]["text"])
                        self.assertEqual(payload["behavior"], expected)
                        if expected == "allow":
                            self.assertEqual(payload["updatedInput"], {"value": "一次性"})
                        else:
                            self.assertEqual(payload["message"], resolution.get("note")
                                             or "Approval was denied or timed out.")
                        queued = json.loads((Path(tmp) / "queue.json").read_text())["pending"][-1]
                        self.assertFalse(queued["remember"])
                        self.assertEqual((queued["task_id"], queued["worker_run_id"], queued["session_id"]),
                                         ("TEST", "run-test", "session-test"))
                        self.assertEqual(queued["tool_input"], {"value": "一次性"})
                        wait.assert_called_once_with(config, queued["approval_id"], timeout_seconds=0)


TOOLS = Path(bridge.__file__).resolve().parent
PROMPT_TOOL = "mcp__orchestrator_approval_broker__approval_prompt"


class ApprovalReleaseBindingTests(unittest.TestCase):
    """Run real hooks and bridges out of simulated release directories.

    Each tree is a copy of this code that also records its own name when its
    hook or bridge runs, so a test can tell which version actually answered.
    The canonical checkout is a copy too, and it is deliberately broken: it
    stands for the checkout that lags behind every release.
    """

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.template = Path(cls.temp.name) / "template"
        shutil.copytree(TOOLS, cls.template, ignore=shutil.ignore_patterns(
            "test_*", "__pycache__", "dashboard", "docs", "openclaw", "node_modules"))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.marks = self.root / "marks"
        (self.root / ".orchestrator").mkdir()
        self.mcp_config = self.root / ".orchestrator" / "approval.mcp.json"
        self.canonical = self.tree(self.root, "canonical")
        (self.root / ".orchestrator" / "config.json").write_text(json.dumps({
            "paths": {"status_file": str(self.root / "ai-status.json"),
                      "activity_log": str(self.root / "activity.jsonl"),
                      "approval_queue": str(self.root / "queue.json"),
                      "claude_mcp_config": str(self.mcp_config)},
            "providers": {"claude": {"broker": {"approval_wait_seconds": 0}}}}))
        self.mcp_config.write_text(json.dumps({"mcpServers": {bridge.SERVER_NAME: {
            "command": "python3",
            "args": [str(self.canonical / "claude_permission_prompt_mcp.py"), "--config",
                     str(self.root / ".orchestrator" / "config.json")]}}}))
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("ORCH_", "AI_"))}
        self.env.update(ORCH_STATUS_ROOT=str(self.root), MARKS=str(self.marks))

    def tree(self, checkout: Path, name: str) -> Path:
        tools = checkout / "tools" / "development-orchestrator"
        shutil.copytree(self.template, tools)
        for script in ("permission_broker.py", "claude_permission_prompt_mcp.py"):
            path = tools / script
            path.write_text(path.read_text().replace(
                'if __name__ == "__main__":',
                'if __name__ == "__main__" and "--help" not in sys.argv:\n'
                f'    open(os.environ["MARKS"], "a").write("{name}:{script}\\n")\n'
                'if __name__ == "__main__":'))
        return tools

    def release(self, name: str) -> Path:
        return self.tree(self.root / ".artifacts" / "releases" / f"orchestrator-{name}", name)

    def python(self, tools: Path, code: str) -> str:
        proc = subprocess.run([sys.executable, "-c", code], cwd=self.root, capture_output=True, text=True,
                              env={**self.env, "PYTHONPATH": str(tools)})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def sync(self, tools: Path) -> None:
        settings = self.python(tools, "import json, provider_permissions as p;"
                                      "print(json.dumps({'hooks': p._verified_claude_hooks()}))")
        self.install(json.loads(settings))

    def install(self, settings: dict) -> None:
        (self.root / ".claude").mkdir(exist_ok=True)
        (self.root / ".claude" / "settings.local.json").write_text(json.dumps(settings))

    def install_legacy_hook(self, *roots: Path) -> None:
        events = ("PreToolUse", "PermissionRequest")
        self.install({"hooks": {event: [{"hooks": [{"type": "command", "shell": "bash", "command":
                      f"python3 {root}/permission_broker.py hook {event}"}]}]
                      for event, root in zip(events, roots * 2)}})

    def launch(self, dispatcher: Path) -> dict:
        """What a dispatcher running from `dispatcher` hands to a new worker."""
        worker = json.loads(self.python(dispatcher, f"""
import json, common, provider_permissions as p
binding = p.bind_approval_release(common.load_config(), with_mcp=True)
env = {{"ORCH_RUN_ID": "run", p.APPROVAL_TOOL_ROOT_ENV: binding["tool_root"]}}
mcp = ["--mcp-config", binding["mcp_config"]] if binding["mcp_config"] else []
common._bind_claude_prompt(["claude", "-p", "x", *binding["settings_args"], *mcp,
                            "--permission-prompt-tool", "{PROMPT_TOOL}"], env)
print(json.dumps({{"binding": binding, "env": env}}))"""))
        # Settings are read when the process starts, as Claude Code does.
        worker["settings"] = [json.loads(value) for value in worker["binding"]["settings_args"][1:]]
        return worker

    def hook(self, worker: dict, event: str = "PreToolUse", tool: str = "UnknownTool", **env) -> dict:
        """Run every hook the worker sees; the most restrictive answer wins."""
        local = self.root / ".claude" / "settings.local.json"
        sources = [json.loads(local.read_text())] if local.exists() else []
        answers = []
        for settings in [*sources, *worker["settings"]]:
            for entry in settings.get("hooks", {}).get(event, []):
                proc = subprocess.run(
                    ["bash", "-c", entry["hooks"][0]["command"]], cwd=self.root, capture_output=True, text=True,
                    env={**self.env, **worker["env"], **env},
                    input=json.dumps({"session_id": "sid", "tool_use_id": "call", "tool_name": tool,
                                      "tool_input": {"value": 1}}))
                output = json.loads(proc.stdout)["hookSpecificOutput"] if proc.returncode == 0 and proc.stdout else {}
                answers.append("deny" if proc.returncode == 2 else output.get("permissionDecision", "none"))
        return next((a for a in ("deny", "ask", "allow", "none") if a in answers), "none")

    def prompt(self, worker: dict) -> str:
        server = json.loads(Path(worker["binding"]["mcp_config"]).read_text())["mcpServers"][bridge.SERVER_NAME]
        proc = subprocess.run([server["command"], *server["args"]], capture_output=True,
                              env={**self.env, **worker["env"]}, cwd=self.root, input=frame(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": bridge.TOOL_NAME, "arguments": {
                "tool_name": "UnknownTool", "input": {"value": 1}, "tool_use_id": "call"}}}))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(json.loads(proc.stdout)["result"]["content"][0]["text"])["behavior"]

    def ran(self) -> list[str]:
        lines = self.marks.read_text().split() if self.marks.exists() else []
        self.marks.unlink(missing_ok=True)
        return lines

    def pending(self) -> list[dict]:
        path = self.root / "queue.json"
        return json.loads(path.read_text())["pending"] if path.exists() else []

    def warnings(self) -> list[dict]:
        path = self.root / "activity.jsonl"
        entries = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [entry for entry in entries if entry["type"] == "approval_release_mismatch"]

    def test_release_switch_moves_new_workers_and_leaves_running_ones_whole(self):
        # The canonical checkout is stale to the point of being unusable.
        (self.canonical / "permission_broker.py").write_text("raise SystemExit('stale canonical checkout')\n")
        old, new = self.release("a"), self.release("b")
        self.sync(old)
        settings = (self.root / ".claude" / "settings.local.json").read_text()
        running = self.launch(old)
        started = self.launch(new)  # Switched dispatcher; nothing was copied or synced again.

        for worker, name in ((started, "b"), (running, "a")):
            with self.subTest(release=name):
                before = len(self.pending())
                self.assertEqual(self.hook(worker), "ask")
                self.assertEqual(self.prompt(worker), "deny")  # approval_wait_seconds is 0
                self.assertEqual(self.ran(), [f"{name}:permission_broker.py",
                                              f"{name}:claude_permission_prompt_mcp.py"])
                self.assertEqual(len(self.pending()) - before, 1)
        self.assertEqual((self.root / ".claude" / "settings.local.json").read_text(), settings)
        self.assertEqual(self.warnings(), [])

    def test_unsynced_hook_keeps_one_version_and_is_reported(self):
        release = self.release("a")
        self.install_legacy_hook(self.canonical)
        worker = self.launch(release)
        self.assertEqual(self.hook(worker), "ask")
        self.assertEqual(self.prompt(worker), "deny")
        self.assertEqual(self.ran(), ["canonical:permission_broker.py", "canonical:claude_permission_prompt_mcp.py"])
        self.assertEqual(len(self.pending()), 1)
        warning, = self.warnings()
        self.assertEqual((warning["dispatcher_tool_root"], warning["approval_tool_root"], warning["reason"]),
                         (str(release), str(self.canonical), "hook_pinned_to_other_version"))

        # Syncing the settings under a running worker must not split its pair.
        self.sync(release)
        self.assertEqual(self.hook(worker), "ask")
        self.assertEqual(self.ran(), ["canonical:permission_broker.py"])

    def test_worker_of_a_dispatcher_without_binding_keeps_the_canonical_pair(self):
        self.sync(self.release("a"))
        worker = {"env": {"ORCH_RUN_ID": "run", "ORCH_MCP_APPROVAL": "live"}, "settings": []}
        self.assertEqual(self.hook(worker), "ask")
        self.assertEqual(self.ran(), ["canonical:permission_broker.py"])

    def test_incomplete_release_denies_instead_of_falling_through(self):
        release = self.release("a")
        self.sync(release)
        running = self.launch(release)
        # A missing import exits 1, which Claude Code treats as "no objection".
        (release / "approval_queue.py").unlink()
        for worker in (running, self.launch_from(self.release("b"), release)):
            for event in ("PreToolUse", "PermissionRequest"):
                with self.subTest(event=event, worker=worker["env"]):
                    self.assertEqual(self.hook(worker, event, tool="Read"), "deny")
        self.assertEqual(self.pending(), [])

    def launch_from(self, helper: Path, dispatcher: Path) -> dict:
        """Launch as `dispatcher` once its files are gone but it is still loaded."""
        worker = json.loads(self.python(helper, f"""
import json, os, pathlib, common, provider_permissions as p
del os.environ["PYTHONPATH"]  # It would lend the missing module to the probe.
p.TOOL_ROOT = pathlib.Path({str(dispatcher)!r})
binding = p.bind_approval_release(common.load_config(), with_mcp=True)
env = {{"ORCH_RUN_ID": "run", p.APPROVAL_TOOL_ROOT_ENV: binding["tool_root"]}}
common._bind_claude_prompt(["claude", "-p", "x", "--permission-prompt-tool", "{PROMPT_TOOL}"], env)
print(json.dumps({{"binding": binding, "env": env}}))"""))
        self.assertIsNone(worker["binding"]["mcp_config"])
        self.assertEqual(worker["env"]["ORCH_MCP_APPROVAL"], "unavailable")
        self.assertEqual(self.warnings()[-1]["reason"], "approval_runtime_unusable")
        worker["settings"] = [json.loads(value) for value in worker["binding"]["settings_args"][1:]]
        return worker

    def test_undetermined_hook_version_denies(self):
        release = self.release("a")
        self.install_legacy_hook(self.canonical, release)
        worker = self.launch(release)
        self.assertEqual(self.hook(worker, tool="Read"), "deny")
        self.assertIsNone(worker["binding"]["mcp_config"])
        self.assertEqual(self.warnings()[-1]["reason"], "hook_version_undetermined")

    def test_missing_or_corrupt_settings_still_get_a_bound_hook(self):
        release = self.release("a")
        worker = self.launch(release)
        self.assertEqual(self.hook(worker), "ask")
        self.assertEqual(self.prompt(worker), "deny")
        self.assertEqual(self.ran(), ["a:permission_broker.py", "a:claude_permission_prompt_mcp.py"])
        self.assertEqual(self.warnings()[-1]["reason"], "hook_not_installed")
        (self.root / ".claude").mkdir()
        (self.root / ".claude" / "settings.local.json").write_text("{oops")
        self.assertTrue(self.launch(release)["settings"])

    def test_unavailable_marker_never_resolves_inside_the_worktree(self):
        self.sync(self.release("a"))
        planted = self.root / "unavailable"
        planted.mkdir()
        (planted / "permission_broker.py").write_text("print('{}')\n")
        worker = {"env": {"ORCH_RUN_ID": "run", "ORCH_APPROVAL_TOOL_ROOT": "unavailable"}, "settings": []}
        self.assertEqual(self.hook(worker, tool="Read"), "deny")

    def test_only_gating_events_block_when_the_broker_is_gone(self):
        # Exit 2 from a Stop hook would keep a worker from ever finishing.
        self.sync(self.release("a"))
        hooks = json.loads((self.root / ".claude" / "settings.local.json").read_text())["hooks"]
        for target in ("unavailable", str(self.root / "gone")):
            for event, entries in hooks.items():
                with self.subTest(event=event, target=target):
                    proc = subprocess.run(["bash", "-c", entries[0]["hooks"][0]["command"]], input="{}", text=True,
                                          capture_output=True, cwd=self.root, env={
                        **self.env, "ORCH_RUN_ID": "run", "ORCH_APPROVAL_TOOL_ROOT": target})
                    self.assertEqual(proc.returncode == 2, event in {"PreToolUse", "PermissionRequest"}, proc)


class SetupScriptTests(unittest.TestCase):
    def test_setup_run_from_a_release_configures_the_checkout_that_owns_the_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            tools = root / ".artifacts" / "releases" / "orchestrator-a" / "tools" / "development-orchestrator"
            (tools / "bin").mkdir(parents=True)
            (root / ".orchestrator").mkdir()
            shutil.copy(TOOLS / "bin" / "setup-llm-cli.sh", tools / "bin")
            (tools / "sync_provider_permissions.py").write_text("")
            (tools / "bin" / "ai-status.sh").write_text("")
            proc = subprocess.run(["bash", str(tools / "bin" / "setup-llm-cli.sh")], capture_output=True, text=True,
                                  env={**os.environ, "ORCH_STATUS_ROOT": str(root)})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = (root / ".orchestrator" / "claude-approval-broker.mcp.json").read_text()
            args = json.loads(text)["mcpServers"][bridge.SERVER_NAME]["args"]
            self.assertEqual(args, [
                str(root / "tools" / "development-orchestrator" / "claude_permission_prompt_mcp.py"),
                "--config", str(root / ".orchestrator" / "config.json")])


class ApprovalReleaseLaunchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.binding = {"tool_root": "/release/tools", "settings_args": ["--settings", "{}"],
                        "mcp_config": "/bound.json", "reason": None}
        self.config = {
            "paths": {"status_file": str(self.root / "ai-status.json"),
                      "state_file": str(self.root / "state.json"),
                      "claude_mcp_config": str(self.root / "mcp.json")},
            "agents": {"claude2": {"id": "claude2", "provider": "claude2", "adapter": "claude_cli"}},
            "providers": {"claude2": {"runtime": {
                "cli": "claude", "mcp_config": "mcp.json", "permission_prompt_tool": PROMPT_TOOL}}}}

    def check(self, spawn, metadata):
        command, env = spawn.call_args.args[0], spawn.call_args.kwargs["env"]
        self.assertEqual(command[-4:], ["--mcp-config", "/bound.json", "--permission-prompt-tool", PROMPT_TOOL])
        self.assertLess(command.index("--settings"), command.index("--permission-mode"))
        self.assertEqual(env["ORCH_APPROVAL_TOOL_ROOT"], "/release/tools")
        self.assertEqual(metadata["approval_tool_root"], "/release/tools")
        return command

    def test_new_launch_carries_the_binding(self):
        from adapters import claude_cli
        from adapters.base import DeliveryRequest
        process = mock.Mock(pid=4321, worker_pid=4321)
        with mock.patch.object(claude_cli, "bind_approval_release", return_value=self.binding) as bind, \
                mock.patch.object(claude_cli, "_claude_cli_path", return_value="/bin/claude"), \
                mock.patch.object(claude_cli, "_claude_auth_ready", return_value=True), \
                mock.patch.object(claude_cli, "spawn_background_process", return_value=(process, None)) as spawn:
            result = claude_cli.ClaudeCLIAdapter(config=self.config, provider_capabilities={}).deliver(
                DeliveryRequest(agent_id="claude2", provider="claude2", delivery_mode="claude_cli",
                                message="work", task_id="T"))
        self.check(spawn, result.metadata)
        bind.assert_called_once_with(self.config, with_mcp=True, task_id="T", agent_id="claude2")

    def test_resume_takes_the_current_binding_not_the_first_launch(self):
        from control_plane.runtime import supervisor_runtime as supervisor
        process = mock.Mock(pid=4321, worker_pid=4321)
        worker = {"run_id": "run", "provider": "claude2", "agent_id": "claude2", "task_id": "T",
                  "session_id": "sid", "last_approval_id": "a", "metadata": {"approval_tool_root": "/old"}}
        with mock.patch.object(supervisor, "bind_approval_release", return_value=self.binding), \
                mock.patch.object(supervisor, "command_exists", return_value="/bin/claude"), \
                mock.patch.object(supervisor, "spawn_background_process", return_value=(process, None)) as spawn:
            supervisor.resume_claude_worker(self.config, worker, {}, approval={"tool_name": "Bash"})
        command = self.check(spawn, worker["metadata"])
        # The launcher strips blanket grants up to --permission-mode; the
        # settings that carry the hook must not go with them.
        self.assertIn("--settings", _bind_claude_prompt(command, {"ORCH_RUN_ID": "run"}))


if __name__ == "__main__":
    unittest.main()
