"""Exercise both sides of the Claude permission prompt using a private queue."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import approval_queue as queue
import claude_permission_prompt_mcp as mcp
import permission_broker as broker
from common import _bind_claude_prompt


class SinglePromptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.config = {"paths": {"approval_queue": str(root / "queue.json"),
                                 "activity_log": str(root / "activity.jsonl")},
                       "providers": {"claude": {"broker": {"approval_wait_seconds": 0}}}}
        path = root / "mcp.json"
        path.write_text(json.dumps({"mcpServers": {"orchestrator_approval_broker": {
            "command": "python3", "args": [mcp.__file__],
        }}}))
        self.flags = ["--mcp-config", str(path), "--permission-prompt-tool",
                      "mcp__orchestrator_approval_broker__approval_prompt"]
        env = {"ORCH_RUN_ID": "run", "ORCH_TASK_ID": "task", "ORCH_AGENT_ID": "claude2"}
        _bind_claude_prompt(["claude", "-p", "work", *self.flags], env)
        self.enterContext(mock.patch.dict(os.environ, env))
        self.enterContext(mock.patch.object(broker, "_check_claude_allow_rules", return_value=False))
        self.enterContext(mock.patch.object(broker, "_maybe_apply_chatbox_tree_guard", return_value=False))
        self.enterContext(mock.patch.object(broker, "log_event"))
        self.args = {"tool_name": "UnknownTool", "input": {"value": True}}

    def hook(self, event="PreToolUse", call="id-1"):
        with mock.patch.object(broker, "emit_hook_response") as emit:
            broker.hook_mode(self.config, event, {
                "session_id": "sid", "tool_use_id": call,
                "tool_name": self.args["tool_name"], "tool_input": self.args["input"],
            })
        return emit.call_args.args[0]["hookSpecificOutput"] if emit.called else None

    def prompt(self, **overrides):
        result = mcp.handle_tool_call(self.config, {**self.args, **overrides})
        return json.loads(result["content"][0]["text"])["behavior"]

    def pending(self):
        return queue.list_pending(self.config)["pending"]

    def test_only_prompt_queues_and_missing_id_never_implies_reuse(self):
        self.assertEqual(self.hook()["permissionDecision"], "ask")
        self.assertIsNone(self.hook("PermissionRequest"))
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.prompt(), "deny")  # timeout
        self.assertEqual(len(self.pending()), 1)
        self.assertEqual(self.pending()[0]["risk_class"], "unknown")
        self.assertEqual(self.hook(call="id-2")["permissionDecision"], "ask")
        self.assertEqual(self.prompt(), "deny")
        self.assertEqual(len(self.pending()), 2)

    def test_only_exact_pending_retransmission_joins(self):
        with mock.patch.object(mcp, "wait_for_decision", return_value={"status": "timeout"}) as wait:
            self.prompt(tool_use_id="first")
            self.prompt(toolUseId="first")
            self.assertEqual(wait.call_args_list[0], wait.call_args_list[1])
            self.assertEqual(self.prompt(tool_use_id="first", input={"value": 1}), "deny")
            self.assertEqual(wait.call_count, 2)
            self.prompt(tool_use_id="second")
            self.assertEqual(len(self.pending()), 2)
            queue.resolve_approval(self.config, self.pending()[0]["approval_id"], decision="deny")
            self.assertEqual(self.prompt(tool_use_id="first"), "deny")
            self.assertEqual(wait.call_count, 3)
            with mock.patch.dict(os.environ, {"ORCH_MCP_APPROVAL": "new-process"}):
                self.prompt(tool_use_id="first")
            self.assertEqual(len(self.pending()), 2)

    def test_live_allow_confers_no_ambient_permissions(self):
        def resolve(config, approval_id, **_):
            return queue.resolve_approval(config, approval_id, decision="allow")

        self.args = {"tool_name": "Bash", "input": {"command": "unclassified-operation"}}
        with (mock.patch.object(mcp, "wait_for_decision", side_effect=resolve),
              mock.patch.object(broker, "add_temporary_allow_rule") as add,
              mock.patch.object(broker, "suspend_matching_rules") as suspend):
            self.assertEqual(self.prompt(tool_use_id="first"), "allow")
            self.assertEqual(self.prompt(tool_use_id="first"), "deny")
            add.assert_not_called()
            suspend.assert_not_called()
        old = queue.list_pending(self.config, include_history=True)["history"][0]
        self.assertFalse(old["resume_override_active"])
        self.assertEqual(self.hook()["permissionDecision"], "ask")
        self.assertIsNone(self.hook("PermissionRequest"))
        self.assertEqual(self.prompt(tool_use_id="second"), "deny")

    def test_denials_and_missing_context_fail_closed(self):
        self.args = {"tool_name": "Bash", "input": {"command": "git reset --hard"}}
        self.assertEqual(self.hook()["permissionDecision"], "deny")
        self.assertEqual(self.prompt(), "deny")
        self.assertEqual(self.prompt(input=[]), "deny")
        with mock.patch.dict(os.environ, {"ORCH_RUN_ID": ""}):
            self.assertEqual(self.prompt(), "deny")
        self.assertEqual(self.pending(), [])

    def test_unavailable_bridge_fails_closed_without_stopping_worker_dispatch(self):
        Path(self.flags[1]).write_text("{}")
        for flags in (self.flags, self.flags[-2:]):
            _bind_claude_prompt(["claude", "-p", "work", *flags], os.environ)
            self.assertEqual(self.hook()["permissionDecision"], "deny")
            self.assertEqual(self.prompt(), "deny")
            self.assertEqual(self.pending(), [])

    def test_resume_drops_blanket_grants_and_uses_new_identity(self):
        env = {"ORCH_RUN_ID": "run"}
        cmd = ["claude", "--resume", "sid", "-p", "Continue", "--output-format", "stream-json",
               "--allowedTools", "Bash", "--permission-mode", "bypassPermissions", *self.flags]
        actual = _bind_claude_prompt(cmd, env)
        self.assertNotIn("--allowedTools", actual)
        self.assertNotIn("bypassPermissions", actual)
        self.assertNotEqual(env["ORCH_MCP_APPROVAL"], os.environ["ORCH_MCP_APPROVAL"])
        _bind_claude_prompt(["claude", "-p", "work"], env)
        self.assertNotIn("ORCH_MCP_APPROVAL", env)

    def test_hook_only_worker_still_queues(self):
        os.environ.pop("ORCH_MCP_APPROVAL")
        self.assertEqual(self.hook()["permissionDecision"], "ask")
        self.assertEqual(self.pending()[0]["tool_use_id"], "id-1")

    def test_live_deny_of_one_call_does_not_bind_a_new_call(self):
        # Call A and call B share a session, tool and input but are distinct
        # operations (distinct tool_use_id). A's live denial must not be
        # replayed onto B; B has to be resubmitted for its own review.
        os.environ["ORCH_SESSION_ID"] = "sid"

        def resolve_deny(config, approval_id, **_):
            return queue.resolve_approval(config, approval_id, decision="deny", note="Operator denied A.")

        with mock.patch.object(mcp, "wait_for_decision", side_effect=resolve_deny):
            self.assertEqual(self.prompt(tool_use_id="A"), "deny")
        self.assertIsNone(self.hook("PermissionRequest", call="B"))
        self.assertEqual(self.pending(), [])

    def test_pending_live_call_does_not_block_a_new_hook_only_entry(self):
        # Call A is still pending through the live MCP prompt. Once the
        # worker falls back to hook-only operation, call B must get its own
        # queue entry instead of being silently merged into A's.
        os.environ["ORCH_SESSION_ID"] = "sid"
        with mock.patch.object(mcp, "wait_for_decision", return_value={"status": "timeout"}):
            self.assertEqual(self.prompt(tool_use_id="A"), "deny")  # times out, stays pending
        first_id = self.pending()[0]["approval_id"]
        os.environ.pop("ORCH_MCP_APPROVAL")
        self.assertEqual(self.hook(call="B")["permissionDecision"], "ask")
        pending = self.pending()
        self.assertEqual(len(pending), 2)
        self.assertIn(first_id, {item["approval_id"] for item in pending})
