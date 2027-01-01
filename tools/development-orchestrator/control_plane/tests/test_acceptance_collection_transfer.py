"""Owner transfer of an acceptance collection, through the installed board command."""
from __future__ import annotations

import gzip
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from pathlib import Path
from unittest import mock

import approval_queue
import common
import test_ai_status
import watch_events
from control_plane.domain.dispatch_policy import (
    ReadyDispatchPolicy, current_approval_id, resolve_dispatch_target, review_allows_current_merge,
)
from control_plane.domain.worker_lifecycle import ACTIVE_WORKER_STATUSES, TERMINAL_WORKER_STATUSES
from control_plane.infra import runtime_repo
from control_plane.runtime import supervisor_runtime
from control_plane.usecases import acceptance_collection_transfer
from control_plane.usecases.task_board_commands import (
    TASK_BOARD_SCRIPT,
    TaskBoardCommandExecutor,
    _load_task_board_module,
    _temporary_environ,
    run_task_board_command,
)
from orchestrator_test_support import DispatchEnvironmentIsolation

TASK = "CI-COLLECT-1"
OLD, NEW, REVIEWER = "Antigravity2", "Claude2", "Codex"
BRANCH = "antigravity2/ci-collect-1"
MESSAGE = "Continue collecting the remaining evidence"

# What native management (release fa82c17f8e0a, native.py PROTECTED and protected)
# compares before and after a command. Any difference rejects the whole transaction.
MANAGED = re.compile(
    r"(?:^|_)(?:acceptance|evidence|approval|approved|gate|auth|authorization|proof|human|"
    r"candidate|merge|binding|sha|external|protected|production|completion|resolved_parent)(?:_|$)")
MANAGED_FIELDS = {
    "id", "status", "task_class", "title", "brief", "phase", "target_repo", "non_dispatchable",
    "dispatch_hold_reason", "development_for", "helper_parent", "eligible_agents", "mutates_canonical",
    "github_review_bridge", "ci_status", "execution_branch", "operator_hold", "manual_hold", "paused", "operator_pause",
    "write_scopes", "owned_paths", "artifacts", "review_file", "execution_resources", "dependency_tracks"}


class AcceptanceCollectionBoard(DispatchEnvironmentIsolation, unittest.TestCase):
    """Real Git history, worktrees, transaction, persistence and activity log.

    Only the board root is isolated. No guard, handler or policy is mocked.
    """

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "board"
        self.root.mkdir()
        for key in [name for name in os.environ if name.startswith(("TASK_", "AI_STATUS_", "ORCH_"))]:
            del os.environ[key]
        self.git("init", "-q", "-b", "dev")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.root / ".gitignore").write_text("/.artifacts/\n/ai-*\n/.ai-*\n/current-work.md\n/docs-site/\n")
        self.commit("base")
        remote = self.root.parent / "origin.git"
        self.git("init", "-q", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.auto = self.root / ".artifacts" / "worktrees" / "auto"
        self.worktree = self.auto / "antigravity2-ci-collect-1"
        self.git("worktree", "add", "-q", "-b", BRANCH, str(self.worktree))
        self.candidate = self.commit("candidate", self.worktree)
        self.git("push", "-q", "origin", BRANCH)
        # A squash merge: the candidate is not an ancestor of the trunk.
        self.git("merge", "-q", "--squash", BRANCH)
        self.git("commit", "-q", "-m", "merged")
        self.merge = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", "dev")

        self.path = self.root / "ai-status.json"
        self.log = self.root / "ai-activity-log.jsonl"
        # Not under .orchestrator: that directory makes a sync write task briefs. In this
        # process `common` may have resolved the canonical root already, so the briefs
        # need an absolute place, or they would end up in the real repository.
        self.runtime = self.root.parent / "state.json"
        self.approvals = self.root.parent / "approval-queue.json"
        self.briefs = self.root.parent / "briefs"
        self.config = {"paths": {"status_file": str(self.path), "state_file": str(self.runtime),
                                 "approval_queue": str(self.approvals), "task_briefs_dir": str(self.briefs)},
                       "branch_strategy": {"worker_worktrees": {"root": str(self.auto)}}}
        self.set_runtime()
        self.approvals.write_text(json.dumps({"pending": []}))
        handoff = {"owner": OLD, "reviewer": REVIEWER, "candidate_sha": self.candidate,
                   "candidate_branch": BRANCH, "candidate_generation": "generation-1"}
        self.write({
            **handoff, "id": TASK, "title": "Collect", "phase": "test", "status": "acceptance",
            "task_class": "implementation", "mutates_canonical": True, "candidate_lifecycle_version": 1,
            "candidate_review_handoff": handoff, "reviewed_sha": self.candidate, "ci_sha": self.candidate,
            "ci_status": "success", "merge_sha": self.merge, "depends_on": [], "artifacts": [],
            "acceptance": ["Three real cards"], "required_acceptance": ["operational_acceptance_sha", "cards"],
            "acceptance_evidence": {"cards": "docs/cards.md"}, "last_update": "2026-12-28T13:10:08Z",
            "next": "Collect the three cards, then record the acceptance",
            "worker_outcomes": {"codex-1": {
                "outcome": "advanced", "command": "approve", "agent": REVIEWER, "role": "reviewer",
                "candidate_sha": self.candidate, "candidate_generation": "generation-1"}},
        })

    def set_runtime(self, **sections):
        self.runtime.write_text(json.dumps({
            "workers": {}, "dispatch_pauses": [], "queue": {"events": {}}, "pending_handoff_keys": [],
            "maintenance": {"pruned_worker_evidence": {}, "ended_runs": []}, **sections}))

    @contextmanager
    def lease(self, agent, run_id="run"):
        """The dispatcher's record of a run, which exists only while the run does."""
        before = self.runtime.read_bytes()
        self.set_runtime(workers={run_id: {
            "run_id": run_id, "task_id": TASK, "agent_id": agent.lower(), "status": "running"}})
        try:
            yield {"ORCH_RUN_ID": run_id}
        finally:
            self.runtime.write_bytes(before)

    def as_worker(self, agent, command, args, **env):
        self.runs = getattr(self, "runs", 0) + 1
        with self.lease(agent, f"run-{agent}-{self.runs}") as run:
            return self.command(command, args, agent, **{
                **run, "ORCH_DISPATCH_ROLE": "owner", "ORCH_DISPATCH_TASK_ID": TASK, "ORCH_DISPATCH_AGENT": agent,
                "ORCH_DISPATCH_CANDIDATE_GENERATION": self.task()["candidate_generation"], **env})

    def shell(self):
        """The installed script in its own process, with the configuration it finds on disk."""
        settings = self.root / ".orchestrator" / "config.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps(self.config))
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "AI_NAME": "Supervisor",
               "ORCH_STATUS_ROOT": str(self.root), "PYTHONDONTWRITEBYTECODE": "1"}
        script = str(TASK_BOARD_SCRIPT.with_name("ai-status.sh"))

        def run(*args, **extra):
            return subprocess.run(["bash", script, *args], env={**env, **extra}, capture_output=True, text=True)

        return run

    def request_of(self, task_id, **metadata):
        """The dispatcher's own record of a request."""
        return supervisor_runtime.request_snapshot(supervisor_runtime.DeliveryRequest(
            agent_id="codex", provider="codex", delivery_mode="test", message="wake", task_id=task_id,
            reason="test", metadata=metadata))

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.root, check=True, capture_output=True, text=True,
                              env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}).stdout.strip()

    def commit(self, name, cwd=None):
        ((cwd or self.root) / f"{name}.txt").write_text(name)
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-q", "-m", name, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def write(self, task, *others, **state):
        self.path.write_text(json.dumps({"sprint": "test", "objective": "transfer", "tasks": [task, *others],
                                         "blockers": [], "handoffs": [], **state}))
        # Normalize through the same command before comparing bytes.
        result = self.command("sync", [])
        self.assertTrue(result.ok, result.error)

    def edit(self, **changes):
        task = {**self.task(), **changes}
        self.write({key: value for key, value in task.items() if value is not None})

    def state(self):
        return json.loads(self.path.read_text())

    def task(self):
        return self.state()["tasks"][0]

    @property
    def api(self):
        return _load_task_board_module(self.root, TASK_BOARD_SCRIPT)

    def command(self, command, args, actor="Supervisor", **env):
        return run_task_board_command(self.config, command, args, environ={"AI_NAME": actor, **env})

    def binding(self):
        task = self.task()
        return {"TASK_EXPECTED_OWNER": task["owner"], "TASK_EXPECTED_REVIEWER": task["reviewer"],
                "TASK_CLAIM_SNAPSHOT": self.api.claim_snapshot(task)}

    def transfer(self, owner=NEW, reviewer=REVIEWER, message=MESSAGE, actor="Supervisor", **env):
        return self.command("reassign", [TASK, owner, reviewer, message], actor, **{**self.binding(), **env})

    def log_bytes(self):
        return self.log.read_bytes() if self.log.exists() else b""

    def assert_refused(self, action, error):
        board, log = self.path.read_bytes(), self.log_bytes()
        result = action()
        self.assertFalse(result.ok)
        self.assertIn(error, result.error)
        self.assertEqual(self.path.read_bytes(), board)
        self.assertEqual(self.log_bytes(), log)

    def assert_transferred(self, before):
        after = self.task()
        self.assertEqual(after["owner"], NEW)
        self.assertEqual(after["previous_owners"], [*before.get("previous_owners", []), OLD])
        self.assertRegex(after.pop("owner_transfer_id"), "^[0-9a-f]{32}$")
        for task in (before, after):
            for key in ("owner", "previous_owners", "last_update"):
                task.pop(key, None)
        self.assertEqual(after, before)

    def dispatch(self, owner, *, watched=False):
        """Where the dispatcher puts this owner, from its own look at the board to the delivered run.

        Only the inbox file stands in for the external worker. Each call starts an
        idle dispatcher with its own state file; adopt_dispatcher() goes on with it.
        """
        place = self.root.parent
        dispatched = place / f"dispatched-{len(list(place.glob('dispatched-*.json')))}.json"
        dispatched.write_bytes(self.runtime.read_bytes())
        config = {
            **self.config, "providers": {}, "watcher": {"max_seen_events": 2000, "replay_on_start": False},
            "paths": {**self.config["paths"], "state_file": str(dispatched), "event_queue": str(place / "events.jsonl"),
                      "activity_log": str(place / "dispatch-log.jsonl"), "task_briefs_dir": str(self.briefs)},
            "agents": {name.lower(): {
                "id": name.lower(), "display_name": name, "provider": "file", "adapter": "file_inbox",
                "file_inbox_path": str(place / "inbox" / f"{name.lower()}.md")} for name in (OLD, NEW, REVIEWER)},
            "schema": {"tasks_path": "tasks", "task_id_field": "id", "status_field": "status",
                       "assignee_field": "owner", "reviewer_field": "reviewer", "handoffs_path": "handoffs"},
            "events": {"enqueue_runtime_events": True, "watch_assignee_changes": True, "review_statuses": ["review"],
                       "pending_handoff_statuses": ["pending"]},
            "branch_strategy": {"worker_worktrees": {"enabled": True, "root": str(self.auto)}},
        }
        self.dispatcher = dispatched, config
        (place / "events.jsonl").write_text("")
        providers = {"providers": {}}
        with mock.patch.dict(os.environ, {"ORCH_STATUS_ROOT": str(self.root), "ORCH_CANONICAL_ROOT": str(self.root)}):
            if watched:
                # The watcher last saw the board while the other owner still held the task.
                board = self.path.read_bytes()
                self.path.write_text(json.dumps({**self.state(), "tasks": [{
                    **self.task(), "owner": next(name for name in (OLD, NEW) if name != owner)}]}))
                watch_events.run_scan(config, runtime_repo.load_runtime_state(config), replay=False)
                self.path.write_bytes(board)
                watch_events.run_scan(config, runtime_repo.load_runtime_state(config), replay=False)
            state = runtime_repo.load_runtime_state(config)
            if not watched:
                supervisor_runtime.dispatch_ready_tasks(config, state, providers)
            supervisor_runtime.process_queue(config, state, providers)
            runtime_repo.save_runtime_state(config, state)
        runs = list(state["workers"].values())
        self.assertEqual([(run["agent_id"], run["task_id"]) for run in runs], [(owner.lower(), TASK)])
        given = runs[0]["request_snapshot"]["metadata"]
        workspace = Path(given["workspace_root"])
        return workspace, self.git("branch", "--show-current", cwd=workspace), given["workspace_source"]

    def assert_dispatches_nobody(self):
        """What a refusal is for: the same board with its new owner gets no worker, because its workspace is in use."""
        board, used = self.path.read_bytes(), self.places_of_branch()
        state = json.loads(board)
        state["tasks"][0].update(owner=NEW, previous_owners=[OLD], owner_transfer_id="0" * 32)
        self.path.write_text(json.dumps(state))
        with self.assertRaises(AssertionError):
            self.dispatch(NEW)
        state = json.loads(self.dispatcher[0].read_text())
        self.assertNotIn(TASK, [run["task_id"] for run in state["workers"].values()])
        self.assertIn("resource_admission:workspace_in_use", json.dumps(state["queue"]))
        self.path.write_bytes(board)
        for made in self.places_of_branch() - used:
            self.git("worktree", "remove", "--force", made)

    def places_of_branch(self):
        blocks = self.git("worktree", "list", "--porcelain").split("\n\n")
        return {block.splitlines()[0].removeprefix("worktree ") for block in blocks if f"branch refs/heads/{BRANCH}" in block}

    @contextmanager
    def before_save(self, action):
        """Something that happens after the checks of the command and before it saves the board."""
        prepare = self.api.sync_canonical_document_metadata
        done = []

        def once(state):
            # load_state calls it too, before the command has checked anything.
            if any(row.get("owner") == NEW for row in state.get("tasks", [])) and not done:
                done.append(True)
                action()
            return prepare(state)

        with mock.patch.object(self.api, "sync_canonical_document_metadata", once):
            yield
        self.assertEqual(done, [True])

    def request_approval(self, **item):
        # The queue's own writer, under its own lock. Its log goes elsewhere.
        config = {"paths": {**self.config["paths"], "activity_log": str(self.root.parent / "approvals.jsonl")}}
        return approval_queue.create_approval(config, {"task_id": TASK, "worker_run_id": "w", "tool_name": "test", **item})

    def runs_with_two_names(self):
        """Records of the run whose receipt has the name codex-1. Each says OTHER, and has the name lease as well."""
        run = {"agent_id": REVIEWER.lower(), "task_id": "OTHER", "status": "completed"}
        for records in (
                [{"run_id": "codex-1", "reservation_id": "lease"}], [{"run_id": "codex-1", "launched_run_id": "lease"}],
                [{"run_id": "lease", "reservation_id": "codex-1"}],
                # Two records of one run.
                [{"run_id": "codex-1", "reservation_id": "middle"}, {"run_id": "middle", "launched_run_id": "lease"}]):
            workers = {record["run_id"]: {**run, **record} for record in records}
            yield {"workers": workers}
            yield {"maintenance": {"pruned_worker_evidence": workers, "ended_runs": []}}

    def records_of_one_run(self, **of_this_task):
        """Two records with one reservation. Only the one of the run old says that the run had this task."""
        run = {"agent_id": REVIEWER.lower(), "status": "completed", "reservation_id": "middle"}
        return ({**run, "run_id": "old", **(of_this_task or {"task_id": TASK})}, {**run, "run_id": "lease", "task_id": "OTHER"})

    def failing_close(self, after=lambda: None):
        """Every close of the activity log takes effect and then reports an I/O error."""
        close, log = os.close, self.log

        def late_error(fd):
            is_log = log.exists() and os.path.samestat(os.fstat(fd), log.stat())
            close(fd)
            if is_log:
                after()
                raise OSError(5, "close EIO")

        return mock.patch.object(os, "close", late_error)

    def log_steps(self, **steps):
        """``step(write, data)`` takes the place of one step of every append to the activity log.

        ``line`` appends blanks, ``entry`` puts the entry over them, and ``clear`` puts blanks over the entry.
        """
        write, pwrite = os.write, os.pwrite

        def run(name, real, fd, data):
            replaced = name in steps and self.log.exists() and os.path.samestat(os.fstat(fd), self.log.stat())
            return steps[name](real, data) if replaced else real(data)

        return mock.patch.multiple(
            os, write=lambda fd, data: run("line", lambda part: write(fd, part), fd, data),
            pwrite=lambda fd, data, start: run(
                "entry" if data.strip() else "clear", lambda part: pwrite(fd, part, start), fd, data))

    def append_unlocked(self):
        """One of the writers that do not take the lock of the activity log."""
        entry = {"ts": "2026-12-28T13:00:00Z", "agent": REVIEWER, "type": "other", "message": "Other work"}
        with self.log.open("ab") as log:
            log.write(json.dumps(entry).encode() + b"\n")

    def append_normally(self, message="a normal follow up"):
        common.write_activity_log({"paths": {"activity_log": str(self.log)}}, {"type": "other", "message": message})

    def rotate(self, keep):
        """The next append of the dispatcher moves the log into a segment and keeps its last lines."""
        with mock.patch.multiple(common, ACTIVITY_LOG_MAX_BYTES=1, ACTIVITY_LOG_KEEP_LINES=keep):
            self.append_normally("rotated")

    def archived(self):
        """The whole entries in the segments. A cut one stays there as it was."""
        lines = [line for path in sorted((self.root / "ai-activity-log-archive").glob("*.gz"))
                 for line in gzip.decompress(path.read_bytes()).split(b"\n")]
        return [json.loads(line) for line in lines if line.endswith(b"}") and line.startswith(b"{")]

    def logged(self):
        """Every line of the log has to be one entry, or blank."""
        return [json.loads(line) for line in self.log.read_text().split("\n") if line.strip()]

    def logged_types(self):
        """What the log says, which has to be the same for everybody who reads it."""
        types = [entry["type"] for entry in self.logged()]
        self.assertEqual([entry["type"] for entry in self.api.load_logs()], types)
        self.assertEqual([entry["type"] for entry in common.load_jsonl(self.log)], types)
        return types

    def interrupted_transfer(self, stop, binding, message=MESSAGE):
        """The installed command in its own process, which ``stop`` ends somewhere on the way."""
        settings = self.root / ".orchestrator" / "config.json"
        settings.parent.mkdir(exist_ok=True)
        settings.write_text(json.dumps(self.config))
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "AI_NAME": "Supervisor", "AI_STATUS_ROOT": str(self.root),
               "ORCH_STATUS_ROOT": str(self.root), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONPATH": os.pathsep.join((str(TASK_BOARD_SCRIPT.parent), str(TASK_BOARD_SCRIPT.parent.parent)))}
        script = f"import os, sys\nimport ai_status as api\n{stop}\napi.main(['ai_status', *sys.argv[1:]])"
        died = subprocess.run([sys.executable, "-c", script, "reassign", TASK, NEW, REVIEWER, message],
                              env={**env, **binding}, capture_output=True, text=True)
        self.assertEqual(died.returncode, 76, died.stderr)

    def leftovers(self):
        return sorted(path.name for path in self.root.glob(".ai-*") if not path.name.endswith(".lock"))

    def adopt_dispatcher(self):
        self.runtime, self.config = self.dispatcher


class TransferTests(AcceptanceCollectionBoard):
    def test_changes_only_the_owner_and_hands_over_once(self):
        before = self.task()
        result = self.transfer()
        self.assertTrue(result.ok, result.error)
        self.assert_transferred(before)

        handoffs = [(row["from"], row["to"], row["message"]) for row in self.state()["handoffs"]]
        self.assertEqual(handoffs, [(OLD, NEW, MESSAGE)])
        entries = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([entry["type"] for entry in entries], ["reassign"])
        self.assertEqual((entries[0]["previous_owner"], entries[0]["owner"], entries[0]["message"]), (OLD, NEW, MESSAGE))
        self.assertEqual((entries[0]["candidate_sha"], entries[0]["candidate_generation"],
                          entries[0]["candidate_branch"], entries[0]["merge_sha"]),
                         (self.candidate, "generation-1", BRANCH, self.merge))

    def test_only_the_new_owner_can_continue_and_the_obligation_stays(self):
        self.assertTrue(self.transfer().ok)
        task = self.task()
        decision = resolve_dispatch_target(task, {TASK: task}, ReadyDispatchPolicy())
        self.assertEqual((decision.target_agent, decision.reason.value), (NEW, "acceptance_ready_dispatch"))
        self.assertEqual(task["required_acceptance"], ["operational_acceptance_sha", "cards"])

        evidence = {"ACCEPTANCE_EVIDENCE_JSON": json.dumps({"operational_acceptance_sha": self.merge})}
        self.assert_refused(lambda: self.as_worker(OLD, "progress", [TASK, "stale"]), "Worker assignment changed")
        self.assert_refused(lambda: self.as_worker(OLD, "record-acceptance", [TASK, "stale"], **evidence),
                            "Worker assignment changed")
        self.assertTrue(self.as_worker(NEW, "record-acceptance", [TASK, "collected"], **evidence).ok)
        self.assertEqual(self.task()["status"], "done")

    def test_reviewer_keeps_the_right_to_request_and_reopen(self):
        self.assertTrue(self.transfer().ok)
        snapshot = json.dumps(self.api.review_request_snapshot(self.task(), None))
        self.assertTrue(self.command("request-acceptance-review", [TASK, "check", "docs/x.md"], NEW,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        request = self.task()["acceptance_review_request"]["request_id"]
        result = self.command("reopen", [TASK, "repair"], REVIEWER, ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot,
                              ACCEPTANCE_REVIEW_REQUEST_ID=request)
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.task()["status"], self.task()["owner"]), ("in_progress", NEW))

    def test_shell_entry_point_binds_the_shown_snapshot(self):
        before, run = self.task(), self.shell()
        shown = run("show", TASK, "--claim-snapshot").stdout.strip()
        self.assertEqual(shown, self.api.claim_snapshot(before))
        self.assertEqual(json.loads(run("show", TASK).stdout), before)
        binding = {"TASK_EXPECTED_OWNER": OLD, "TASK_EXPECTED_REVIEWER": REVIEWER, "TASK_CLAIM_SNAPSHOT": shown}
        result = run("reassign", TASK, NEW, REVIEWER, MESSAGE, **binding)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_transferred(before)
        board, log = self.path.read_bytes(), self.log_bytes()
        self.assertEqual(run("reassign", TASK, NEW, REVIEWER, MESSAGE, **binding).returncode, 1)
        self.assertEqual((self.path.read_bytes(), self.log_bytes()), (board, log))

    def test_shell_entry_point_refuses_and_leaves_nothing(self):
        run, original = self.shell(), self.task()
        idle = self.root.parent / "idle.json"
        idle.write_bytes(self.runtime.read_bytes())

        def refuse(error, *, reviewer=REVIEWER, **extra):
            board, log = self.path.read_bytes(), self.log_bytes()
            binding = {"TASK_EXPECTED_OWNER": OLD, "TASK_EXPECTED_REVIEWER": reviewer,
                       "TASK_CLAIM_SNAPSHOT": run("show", TASK, "--claim-snapshot").stdout.strip(), **extra}
            result = run("reassign", TASK, NEW, reviewer, MESSAGE, **binding)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn(error, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual((self.path.read_bytes(), self.log_bytes()), (board, log))

        refuse("changed after", TASK_CLAIM_SNAPSHOT="claim-v1:stale")
        # An idle copy under another path says nothing about the workers of this board.
        for name in ("ORCH_STATE_FILE", "ORCH_APPROVAL_QUEUE_FILE"):
            refuse("conflicts with authoritative", **{name: str(idle)})
            refuse("explicitly empty", **{name: ""})
        for section in ({"workers": {"w": {"task_id": TASK, "status": "running"}}}, {"maintenance": {
                "ended_runs": [], "pruned_worker_evidence": {"w": {"task_id": TASK, "status": "superseded", "given_up": True}}}}):
            self.set_runtime(**section)
            refuse("Cannot transfer acceptance")
        self.set_runtime()
        self.approvals.write_text(json.dumps({"pending": [{"task_id": TASK}]}))
        refuse("pending approval")
        self.approvals.unlink()
        refuse("is missing")
        self.approvals.write_text(json.dumps({"pending": []}))
        self.write({**original, "manual_hold": True})
        refuse("manual_hold")
        self.write({**original, "acceptance_evidence": {"operational_acceptance_sha": self.candidate}})
        refuse("does not match its merge")
        self.write({**original, "execution_branch": 1234})
        refuse("cannot be continued")
        self.write({**original, "reviewer": "Claude", "seat_fallbacks": [{
            "at": "2026-12-28T13:00:00Z", "by": "Supervisor", "seat": "reviewer", "previous": NEW, "current": "Claude",
            "cause": "quota", "candidate_sha": self.candidate}],
            "candidate_review_handoff": {**original["candidate_review_handoff"], "reviewer": NEW},
            "worker_outcomes": {"approval": {**original["worker_outcomes"]["codex-1"], "agent": NEW}}})
        refuse("reviewed this candidate", reviewer="Claude")
        self.write(original)
        self.set_runtime(workers={"w": {"task_id": "OTHER", "status": "running", "workspace_root": str(self.worktree)}})
        refuse("of other work may still use")
        self.set_runtime()
        self.worktree.rename(self.root.parent / "away")
        self.worktree.mkdir()
        refuse("something else is in its place")
        self.worktree.rmdir()
        (self.root.parent / "away").rename(self.worktree)
        snapshot = json.dumps(self.api.review_request_snapshot(original, None))
        self.assertTrue(self.command("request-acceptance-review", [TASK, "check", "docs/x.md"], OLD,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        refuse("review request is outstanding")
        self.assertTrue((self.briefs / f"{TASK}.md").is_file())  # Written in this process, and not into the repository.

    def test_replay_cannot_hand_over_twice(self):
        binding = self.binding()
        self.assertTrue(self.transfer().ok)
        self.assert_refused(lambda: self.transfer(**binding), "owner changed")
        self.assert_refused(lambda: self.transfer(TASK_CLAIM_SNAPSHOT=binding["TASK_CLAIM_SNAPSHOT"]), "changed after")
        self.assert_refused(self.transfer, "already owns it")
        # Back and forth is a new decision each time, never a reuse of an old one.
        self.assertTrue(self.transfer(OLD).ok)
        self.assert_refused(lambda: self.transfer(**binding), "changed after")
        self.assertEqual(self.task()["previous_owners"], [OLD, NEW])

    def test_snapshot_stays_used_after_a_round_trip_within_one_second(self):
        with mock.patch.object(self.api, "iso_now", return_value="2026-12-28T16:00:00Z"):
            self.assertTrue(self.transfer(NEW).ok)
            self.assertTrue(self.transfer(OLD).ok)
            # Both names are now in previous_owners, so another round trip adds nothing to it.
            observed, binding = self.task(), self.binding()
            self.assertTrue(self.transfer(NEW, **binding).ok)
            self.assertTrue(self.transfer(OLD).ok)
            current = self.task()
            self.assertEqual((current["owner"], current["previous_owners"], current["candidate_generation"]),
                             (observed["owner"], observed["previous_owners"], "generation-1"))
            self.assert_refused(lambda: self.transfer(NEW, **binding), "changed after")
            self.assertGreater(current["last_update"], observed["last_update"])
            self.assertNotEqual(current["owner_transfer_id"], observed["owner_transfer_id"])
        self.assertEqual(len(self.state()["handoffs"]), 4)

    def test_failed_transaction_leaves_nothing_and_the_retry_counts_once(self):
        before, binding = self.state(), self.binding()
        for step in ("write_current_work", "sync_dashboard", "append_log"):
            with self.subTest(step=step):
                with mock.patch.object(self.api, step, side_effect=OSError("disk full")):
                    self.assertFalse(self.transfer(**binding).ok)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.log_bytes(), b"")
        # A later command must not write the entry of the transfer that failed.
        self.assertTrue(self.command("sync", []).ok)
        self.assertEqual(self.log_bytes(), b"")
        self.assertTrue(self.transfer(TASK_CLAIM_SNAPSHOT=self.binding()["TASK_CLAIM_SNAPSHOT"]).ok)
        entries = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([entry["type"] for entry in entries], ["reassign"])
        self.assertEqual(entries[0]["owner_transfer_id"], self.task()["owner_transfer_id"])
        self.assertEqual(len(self.state()["handoffs"]), 1)

    def failing_log(self, failing, end, other):
        """The log takes ``data[:end]`` of one step and then ``failing`` reports an error.

        Another writer, which does not take the lock, appends once: "behind" what was
        written, or "late", when what was written of the entry is about to be cleared.
        """
        appended, full = [], []

        def append_other():
            if not appended:
                appended.append("other")
                self.append_unlocked()

        def step(write, data):
            if full or end == 0:
                raise OSError(28, "No space left on device")
            written = write(data[:end])
            if other == "behind":
                append_other()
            if failing in ("line", "entry"):
                full.append(True)
                if end is None:
                    raise OSError(5, "write EIO")
            return written

        def clear(write, data):
            if other == "late":
                append_other()
            return write(data)

        def fails(fd, *args, _real=getattr(os, failing, None)):
            wanted = self.log.exists() and os.path.samestat(os.fstat(fd), self.log.stat())
            result = _real(fd, *args)
            if wanted:
                raise OSError(5, f"{failing} EIO")
            return result

        failure = ExitStack()
        failure.enter_context(self.log_steps(**{failing if failing in ("line", "entry") else "entry": step, "clear": clear}))
        if hasattr(os, failing):
            failure.enter_context(mock.patch.object(os, failing, fails))
        return failure, appended

    def test_the_log_decides_whether_a_transfer_whose_write_failed_has_happened(self):
        self.assertTrue(self.command("note", [TASK, "Earlier entry"], OLD).ok)
        original, log = self.path.read_bytes(), self.log_bytes()
        for name, failing, end, happened in (
                ("there is no line", "line", 0, False), ("the line is cut", "line", 16, False),
                ("the line has no newline", "line", -1, False), ("the line fails late", "line", None, False),
                ("the position is not known", "lseek", None, False),
                ("nothing is written", "entry", 0, False), ("the start is written", "entry", 5, False),
                ("all but the last byte is written", "entry", -1, False), ("the write fails late", "entry", None, True),
                ("closing fails", "close", None, True)):
            for other in (None, "behind", "late"):
                with self.subTest(name=name, other=other):
                    self.path.write_bytes(original)
                    self.log.write_bytes(log)
                    binding = self.binding()
                    failure, others = self.failing_log(failing, end, other)
                    with failure:
                        result = self.transfer(**binding)
                    self.assertIs(result.ok, happened, result.error)
                    expected = ["note", *(["reassign"] if happened else []), *others]
                    for _ in range(2):
                        self.assertEqual((self.task()["owner"], self.logged_types()), (NEW if happened else OLD, expected))
                        self.assertEqual((len(self.state()["handoffs"]), self.leftovers()), (int(happened), []))
                        self.assertTrue(self.command("sync", []).ok)
                    if happened:
                        self.assert_refused(lambda: self.transfer(**binding), "owner changed")
                    else:
                        self.assertEqual(self.task(), json.loads(original)["tasks"][0])
                        result = self.transfer(TASK_CLAIM_SNAPSHOT=binding["TASK_CLAIM_SNAPSHOT"])
                        self.assertTrue(result.ok, result.error)
                        self.assertEqual(self.logged_types(), [*expected, "reassign"])
                    (entry,) = [entry for entry in self.logged() if entry["type"] == "reassign"]
                    self.assertEqual((entry["owner_transfer_id"], entry["claim_snapshot"]),
                                     (self.task()["owner_transfer_id"], binding["TASK_CLAIM_SNAPSHOT"]))
                    self.assertEqual(len(self.state()["handoffs"]), 1)

    def test_an_interrupted_command_takes_its_whole_entry_back(self):
        self.assertTrue(self.command("note", [TASK, "Earlier entry"], OLD).ok)
        original, binding, others = self.path.read_bytes(), self.binding(), []
        for step, end in (("line", None), ("entry", None), ("entry", 40)):
            for other in (False, True):
                with self.subTest(step=step, end=end, other=other):
                    def interrupted(write, data):
                        write(data[:end])
                        if other:
                            others.append("other")
                            self.append_unlocked()
                        raise KeyboardInterrupt

                    with self.log_steps(**{step: interrupted}), self.assertRaises(KeyboardInterrupt):
                        self.transfer(**binding)
                    self.assertEqual((self.path.read_bytes(), self.leftovers()), (original, []))
                    self.assertEqual(self.logged_types(), ["note", *others])
        self.assertTrue(self.transfer(**binding).ok)
        self.assertEqual(self.logged_types(), ["note", *others, "reassign"])

    def test_an_equal_entry_of_an_earlier_command_is_not_the_one_of_this_command(self):
        """Commands repeat within a second. Which entry is whose only shows in where it was written."""
        def cut(write, data):
            write(data[:16])
            raise OSError(28, "No space left on device")

        def full(_write, _data):
            raise OSError(28, "No space left on device")

        def interrupted(write, data):
            write(data)
            raise KeyboardInterrupt

        def notes():
            self.assertEqual(set(self.logged_types()), {"note"})
            return [entry["message"] for entry in self.logged()]

        with mock.patch.object(self.api, "iso_now", return_value="2026-12-30T10:00:00Z"):
            for text in "AB":
                self.assertTrue(self.command("note", [TASK, text], OLD).ok)
            board, log = self.path.read_bytes(), self.log_bytes()
            for step in ("line", "entry"):
                for fault in (full, cut, interrupted):
                    with self.subTest(step=step, fault=fault.__name__):
                        self.path.write_bytes(board)
                        self.log.write_bytes(log)
                        with self.log_steps(**{step: fault}):
                            if fault is interrupted:
                                self.assertRaises(KeyboardInterrupt, self.command, "note", [TASK, "A"], OLD)
                            else:
                                self.assertFalse(self.command("note", [TASK, "A"], OLD).ok)
                        self.assertEqual((self.path.read_bytes(), notes(), self.leftovers()), (board, ["A", "B"], []))
                        self.assertTrue(self.log_bytes().startswith(log))
                        with self.failing_close():
                            self.assertTrue(self.command("note", [TASK, "A"], OLD).ok)
                        self.assertEqual((self.task()["next"], notes()), ("A", ["A", "B", "A"]))

    def test_what_cannot_be_cleared_now_is_cleared_by_the_next_command(self):
        self.assertTrue(self.command("note", [TASK, "Earlier entry"], OLD).ok)
        original, log = self.path.read_bytes(), self.log_bytes()
        commands = {"reassign": lambda **env: self.transfer(message="驗收資料", **env),
                    "note": lambda **_env: self.command("note", [TASK, "驗收資料"], OLD)}
        for kind, run in commands.items():
            for end in (16, "驗", -1):
                for cleared in (0, 8):
                    for other in (None, "behind", "before the next command"):
                        with self.subTest(kind=kind, end=end, cleared=cleared, other=other):
                            self.path.write_bytes(original)
                            self.log.write_bytes(log)
                            binding, stopped = self.binding(), []

                            def entry(write, data):
                                if stopped:
                                    raise OSError(28, "No space left on device")
                                stopped.append("entry")
                                written = write(data[:data.index(end.encode()) + 1 if isinstance(end, str) else end])
                                if other == "behind":
                                    self.append_unlocked()
                                return written

                            def clear(write, data):
                                if "clear" in stopped or not cleared:
                                    raise OSError(28, "No space left on device")
                                stopped.append("clear")
                                return write(data[:cleared])

                            with self.log_steps(entry=entry, clear=clear):
                                self.assertFalse(run(**binding).ok)
                                self.assertEqual(self.path.read_bytes(), original)
                                self.assertEqual(self.leftovers(), [".ai-activity-log.jsonl.unfinished"])
                                # Nothing else goes into the log, and what is kept stays.
                                self.assert_refused(lambda: self.command("sync", []), "Cannot finish the log entry")
                                self.assertEqual(self.leftovers(), [".ai-activity-log.jsonl.unfinished"])
                            if other == "before the next command":
                                self.append_normally()
                            self.assertTrue(self.command("sync", []).ok)
                            others = ["other"] if other else []
                            self.assertEqual((self.logged_types(), self.leftovers()), (["note", *others], []))
                            self.assertTrue(self.log_bytes().startswith(log))
                            result = run(**binding)
                            self.assertTrue(result.ok, result.error)
                            self.assertEqual(self.logged_types(), ["note", *others, kind])

    def test_a_log_that_cannot_be_checked_leaves_the_transfer_to_the_next_command(self):
        """Neither taking the transfer back nor calling it logged would be known to be right."""
        self.assertTrue(self.command("note", [TASK, "Earlier entry"], OLD).ok)
        original, log, pread = self.path.read_bytes(), self.log_bytes(), os.pread
        for name, end in (("whole", None), ("cut", 40)):
            with self.subTest(name=name):
                self.path.write_bytes(original)
                self.log.write_bytes(log)
                binding, written = self.binding(), []

                def fails(write, data):
                    written.append(write(data[:end]))
                    raise OSError(5, "write EIO")

                def unreadable(fd, *args):
                    if written and os.path.samestat(os.fstat(fd), self.log.stat()):
                        raise OSError(5, "read EIO")
                    return pread(fd, *args)

                with self.log_steps(entry=fails), mock.patch.object(os, "pread", unreadable):
                    result = self.transfer(**binding)
                    self.assertFalse(result.ok)
                    self.assertIn("The next command", result.error)
                    self.assert_refused(lambda: self.command("note", [TASK, "Later"], NEW), "Cannot finish the owner transfer")
                self.assertEqual(self.task()["owner"], NEW)
                self.assertTrue(self.command("sync", []).ok)
                self.assertEqual((self.logged_types(), self.leftovers()), (["note", "reassign"], []))
                self.assertEqual(self.logged()[-1]["owner_transfer_id"], self.task()["owner_transfer_id"])
                self.assert_refused(lambda: self.transfer(**binding), "owner changed")

    def test_only_a_newline_separates_entries(self):
        message = "驗收\u2028資料\u2029第二段\x85結束"
        self.assertTrue(self.transfer(message=message).ok)
        self.assertEqual(self.logged_types(), ["reassign"])
        self.assertEqual(self.api.load_logs()[0]["message"], message)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        # Other writers do not escape them.
        self.append_normally(message)
        self.assertEqual([entry["message"] for entry in self.api.load_logs()], [message, message])

    def test_an_entry_does_not_join_a_line_that_somebody_left_open(self):
        self.append_unlocked()
        self.log.write_bytes(self.log_bytes().rstrip(b"\n"))
        opened = self.log_bytes()

        def full_disk(write, data):
            if len(data) > 1:
                return write(data[:-1])
            raise OSError(28, "No space left on device")

        for step in ("line", "entry"):
            with self.subTest(step=step):
                with self.log_steps(**{step: full_disk}):
                    self.assertFalse(self.transfer().ok)
                self.assertTrue(self.log_bytes().startswith(opened))
                self.assertEqual(self.logged_types(), ["other"])
        self.assertTrue(self.transfer().ok)
        self.assertEqual(self.logged_types(), ["other", "reassign"])

    def test_an_entry_does_not_join_a_line_that_is_left_open_meanwhile(self):
        left_open = []

        def line(write, data):
            if not left_open and len(data) > 1:
                left_open.append(True)
                with self.log.open("ab") as unlocked:
                    unlocked.write(b'{"ts":"2026-12-28T13:00:00Z","type":"other"}')
            return write(data)

        self.assertTrue(self.command("note", [TASK, "Earlier entry"], OLD).ok)
        with self.log_steps(line=line):
            result = self.transfer()
        self.assertTrue(result.ok, result.error)
        self.assertEqual((left_open, self.logged_types()), ([True], ["note", "other", "reassign"]))

    def test_a_disk_that_stays_full_leaves_nothing_and_the_retry_counts_once(self):
        self.assertTrue(self.command("note", [TASK, "Earlier entry"], OLD).ok)
        before, log, binding = self.path.read_bytes(), self.log_bytes(), self.binding()
        write_text, full = Path.write_text, []

        def no_space(_write, _data):
            full.append(True)
            raise OSError(28, "No space left on device")

        def written(path, *args, **kwargs):
            if full and path.is_relative_to(self.root):
                raise OSError(28, "No space left on device")
            return write_text(path, *args, **kwargs)

        with self.log_steps(line=no_space), mock.patch.object(Path, "write_text", written):
            result = self.transfer(**binding)
        self.assertIn("No space left", result.error)
        self.assertEqual((self.path.read_bytes(), self.log_bytes(), self.leftovers()), (before, log, []))
        self.assertTrue(self.command("sync", []).ok)
        self.assertEqual((self.task()["owner"], self.log_bytes()), (OLD, log))
        result = self.transfer(**binding)
        self.assertTrue(result.ok, result.error)
        self.assertEqual([entry["type"] for entry in self.logged()], ["note", "reassign"])
        self.assertEqual((len(self.state()["handoffs"]), self.leftovers()), (1, []))

    def test_a_disk_that_is_full_before_the_save_changes_nothing(self):
        before, binding, write_text = self.path.read_bytes(), self.binding(), Path.write_text

        def cut(path, text, *args, **kwargs):
            if not path.name.startswith(".ai-status.json."):
                return write_text(path, text, *args, **kwargs)
            write_text(path, text[:100], *args, **kwargs)
            raise OSError(28, "No space left on device")

        for name, failure in (("board", mock.patch.object(Path, "write_text", cut)),
                              ("second name", mock.patch.object(os, "link", side_effect=OSError(28, "No space left on device")))):
            with self.subTest(name=name):
                with failure:
                    self.assertFalse(self.transfer(**binding).ok)
                self.assertEqual((self.path.read_bytes(), self.log_bytes(), self.leftovers()), (before, b"", []))
        self.assertTrue(self.transfer(**binding).ok)

    def test_the_next_command_completes_the_log_of_an_interrupted_transfer(self):
        self.assertTrue(self.command("note", [TASK, "Earlier entry"], OLD).ok)
        original, log, binding = self.path.read_bytes(), self.log_bytes(), self.binding()
        segments = self.root / "ai-activity-log-archive"

        def dies(step, end):
            """The process ends in this step. It only clears after its entry was cut."""
            return ("real = os.pwrite\n"
                    "def pwrite(fd, data, start):\n"
                    f"    if {step!r} == 'entry' or not data.strip(): real(fd, data[:{end}], start); os._exit(76)\n"
                    "    real(fd, data[:-1], start); raise OSError(5, 'write EIO')\n"
                    "os.pwrite = pwrite")

        for name, stop, saved, whole in (
                ("before the save", "api.save_state = lambda *_: os._exit(76)", False, False),
                ("before the entry", "api.append_log = lambda *_: os._exit(76)", True, False),
                ("before anything of the entry", dies("entry", 0), True, False),
                ("inside the entry", dies("entry", 40), True, False),
                ("inside a character", dies("entry", "data.index('驗'.encode()) + 1"), True, False),
                ("before the last byte", dies("entry", -1), True, False),
                ("clearing the first byte", dies("clear", 1), True, False),
                ("clearing half of it", dies("clear", "len(data) // 2"), True, False),
                ("clearing all but the last byte", dies("clear", "-2"), True, False),
                ("after the entry", "append = api.append_log\n"
                                    "def late(entry): append(entry); os._exit(76)\n"
                                    "api.append_log = late", True, True)):
            for other in (None, "before the next command", "after it", "a rotation", "a rotation that moves it away"):
                with self.subTest(name=name, other=other):
                    self.path.write_bytes(original)
                    self.log.write_bytes(log)
                    shutil.rmtree(segments, ignore_errors=True)
                    self.interrupted_transfer(stop, binding, "驗收資料")
                    self.assertEqual(self.task()["owner"], NEW if saved else OLD)
                    self.assertIn(".ai-status.json.owner-transfer", self.leftovers())
                    others, earlier = [], ["note"]
                    if other and other != "after it":
                        self.append_normally()
                        others.append("other")
                    if other and other.startswith("a rotation"):
                        self.rotate(keep=1 if other.endswith("away") else 5)
                        others.append("other")
                        if other.endswith("away"):
                            earlier = []
                    self.assertTrue(self.command("sync", []).ok)
                    self.assertEqual(self.leftovers(), [])
                    if other == "after it":
                        self.append_normally()
                        others.append("other")
                    # A rotation that keeps the line has it in both places. Recovery adds none.
                    moved = whole and not earlier
                    expected = [*earlier, *others, *(["reassign"] if saved and not moved else [])]
                    for _ in range(2):
                        result = self.command("sync", [])
                        self.assertTrue(result.ok, result.error)
                        self.assertEqual(sorted(self.logged_types()), sorted(expected))
                    old = [entry for entry in self.archived() if entry["type"] == "reassign"]
                    self.assertEqual(len(old), int(whole and bool(other) and other.startswith("a rotation")))
                    if saved:
                        entry = next(entry for entry in [*self.logged(), *old] if entry["type"] == "reassign")
                        self.assertEqual((entry["owner_transfer_id"], entry["message"]), (self.task()["owner_transfer_id"], "驗收資料"))
                        self.assertEqual(len(self.state()["handoffs"]), 1)
                        self.assert_refused(lambda: self.transfer(**binding), "owner changed")
                    else:
                        self.assertTrue(self.transfer(**binding).ok)

    def test_an_archive_that_cannot_be_read_settles_nothing(self):
        self.append_normally()
        self.rotate(keep=1)
        (older,) = (self.root / "ai-activity-log-archive").glob("*.gz")
        older.write_bytes(b"damaged before the transfer, so it cannot have its entry")
        binding = self.binding()
        self.interrupted_transfer("append = api.append_log\ndef late(entry): append(entry); os._exit(76)\napi.append_log = late",
                                  binding)
        kept, board = self.leftovers(), self.path.read_bytes()
        self.append_normally()
        self.rotate(keep=1)
        (segment,) = set((self.root / "ai-activity-log-archive").glob("*.gz")) - {older}
        whole = segment.read_bytes()
        for damaged in (whole[:len(whole) // 2], b"not compressed"):
            segment.write_bytes(damaged)
            for command in (lambda: self.command("sync", []), lambda: self.transfer(**binding)):
                self.assert_refused(command, "Cannot finish the owner transfer")
                self.assertEqual((self.path.read_bytes(), self.leftovers()), (board, kept))
        segment.write_bytes(whole)
        self.assertTrue(self.command("sync", []).ok)
        older.unlink()
        self.assertEqual((self.logged_types(), self.leftovers()), (["other", "other"], []))
        self.assertEqual([entry.get("owner_transfer_id") for entry in self.archived() if entry["type"] == "reassign"],
                         [self.task()["owner_transfer_id"]])
        self.assert_refused(lambda: self.transfer(**binding), "owner changed")

    def test_an_entry_without_its_newline_gets_one_and_no_second_entry(self):
        self.interrupted_transfer("append = api.append_log\ndef late(entry): append(entry); os._exit(76)\napi.append_log = late",
                                  self.binding())
        self.log.write_bytes(self.log_bytes().rstrip(b"\n"))
        self.assertTrue(self.command("sync", []).ok)
        self.append_normally()
        self.assertTrue(self.command("sync", []).ok)
        self.assertEqual((self.logged_types(), self.leftovers()), (["reassign", "other"], []))

    def test_a_board_that_cannot_be_put_back_keeps_the_transfer_and_gets_its_entry(self):
        replace = os.replace

        def stuck(source, target, **options):
            if str(source).endswith(".before-owner-transfer"):
                raise OSError(5, "rename EIO")
            replace(source, target, **options)

        with (mock.patch.object(self.api, "append_log", side_effect=OSError(28, "No space left on device")),
              mock.patch.object(os, "replace", stuck)):
            self.assertFalse(self.transfer().ok)
            # Nothing else changes the board while the entry is missing.
            self.assert_refused(lambda: self.command("note", [TASK, "Later"], NEW), "Cannot finish the owner transfer")
        self.assertEqual((self.task()["owner"], self.log_bytes()), (NEW, b""))
        self.assertTrue(self.command("note", [TASK, "Later"], NEW).ok)
        self.assertEqual([entry["type"] for entry in self.logged()], ["reassign", "note"])
        self.assertEqual((self.logged()[0]["owner_transfer_id"], self.leftovers()), (self.task()["owner_transfer_id"], []))

    def test_what_comes_before_the_save_refuses_the_transfer(self):
        def set_runtime(**sections):
            def write():
                with runtime_repo.runtime_state_lock(self.runtime):
                    self.set_runtime(**sections)
            return write

        def summary():
            # It also says when it was written.
            return re.sub(r"\d{4}-\d\d-\d\dT[\d:]+Z", "", (self.root / "current-work.md").read_text())

        idle, queue, before = self.runtime.read_bytes(), self.approvals.read_bytes(), summary()
        for name, action, error in (
                ("approval", self.request_approval, "pending approval"),
                ("pause", set_runtime(dispatch_pauses=[{"task_id": TASK}]), "dispatch pause"),
                ("worker", set_runtime(workers={"w": {"task_id": TASK, "status": "running"}}), "active worker lease"),
                ("shared worktree", set_runtime(workers={"w": {
                    "task_id": "OTHER", "status": "running", "workspace_root": str(self.worktree)}}), "may still use"),
                ("draft", lambda: (self.worktree / "draft.md").write_text("draft"), "uncommitted changes")):
            with self.subTest(name=name):
                with self.before_save(action):
                    self.assert_refused(self.transfer, error)
                self.assertEqual(summary(), before)
                self.runtime.write_bytes(idle)
                self.approvals.write_bytes(queue)
        (self.worktree / "draft.md").unlink()
        # Something about other work changes nothing.
        with self.before_save(lambda: self.request_approval(task_id="OTHER", worker_run_id=None)):
            result = self.transfer()
        self.assertTrue(result.ok, result.error)
        self.assertEqual((len(self.state()["handoffs"]), self.log_bytes().count(b"\n")), (1, 1))

    def test_what_comes_before_the_save_under_another_name_refuses_the_transfer(self):
        item = {"worker_run_id": "lease", "task_id": None}
        for sections in self.runs_with_two_names():
            for error, add in (("pending approval", lambda: self.request_approval(**item)),
                               ("dispatch pause", lambda: self.set_runtime(**sections, dispatch_pauses=[item]))):
                with self.subTest(sections=sections, error=error):
                    self.set_runtime(**sections)
                    with self.before_save(add):
                        self.assert_refused(self.transfer, error)
                    self.approvals.write_text(json.dumps({"pending": []}))

    def test_a_clone_that_appears_before_the_save_refuses_the_transfer(self):
        self.git("worktree", "remove", str(self.worktree))
        place = self.auto / "claude2-ci-collect-1"
        with self.before_save(lambda: self.git(
                "clone", "-q", "-b", BRANCH, str(self.root.parent / "origin.git"), str(place))):
            self.assert_refused(self.transfer, "no worktree of this repository")
        shutil.rmtree(place)
        result = self.transfer()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.dispatch(NEW), (place, BRANCH, "created_worktree"))

    def test_what_comes_during_the_save_waits_for_it(self):
        save, started, seen = self.api.save_state, [], []

        def approve():
            self.request_approval()
            seen.append(("approval", self.task()["owner"], self.log_bytes().count(b"\n")))

        def pause():
            with runtime_repo.runtime_state_lock(self.runtime):
                seen.append(("pause", self.task()["owner"], self.log_bytes().count(b"\n")))

        def save_while_others_try(state):
            for action in (approve, pause):
                started.append(threading.Thread(target=action, daemon=True))
                started[-1].start()
            for thread in started:
                thread.join(0.3)
            self.assertEqual(seen, [])
            save(state)

        with mock.patch.object(self.api, "save_state", save_while_others_try):
            result = self.transfer()
        for thread in started:
            thread.join(10)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(sorted(seen), [("approval", NEW, 1), ("pause", NEW, 1)])

    def test_an_entry_that_cannot_be_taken_back_is_a_transfer_that_happened(self):
        """Another writer without the lock is behind it already, and its record must stay."""
        other = b'{"ts":"2026-12-28T13:00:00Z","type":"other"}\n'
        written = []

        def interleave():
            if not written:
                written.append(True)
                with self.log.open("ab") as unlocked:
                    unlocked.write(other)

        binding = self.binding()
        with self.failing_close(interleave):
            result = self.transfer(**binding)
        self.assertTrue(result.ok, result.error)
        entries = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([entry["type"] for entry in entries], ["reassign", "other"])
        self.assertEqual((self.task()["owner"], self.task()["owner_transfer_id"]), (NEW, entries[0]["owner_transfer_id"]))
        self.assertEqual(len(self.state()["handoffs"]), 1)
        self.assert_refused(lambda: self.transfer(**binding), "owner changed")

    def test_the_log_decides_about_an_ordinary_command_too(self):
        before = self.path.read_bytes()

        def cut(write, data):
            write(data[:-1])
            raise OSError(28, "No space left on device")

        for step in ("line", "entry"):
            with self.subTest(step=step):
                with self.log_steps(**{step: cut}):
                    self.assertFalse(self.command("note", [TASK, "Entry"], OLD).ok)
                self.assertEqual((self.path.read_bytes(), self.logged_types()), (before, []))
        with self.failing_close():
            self.assertTrue(self.command("note", [TASK, "Entry"], OLD).ok)
        self.assertEqual((self.task()["next"], self.logged_types()), ("Entry", ["note"]))

    def test_a_board_that_cannot_be_saved_writes_no_entry(self):
        before, save, calls = self.state(), self.api.save_state, []

        def fails_late(state):
            save(state)
            calls.append(state)
            if len(calls) == 1:
                raise OSError(5, "late error")

        with mock.patch.object(self.api, "save_state", fails_late):
            self.assertFalse(self.transfer().ok)
        self.assertEqual((self.state(), self.log_bytes()), (before, b""))
        self.assertTrue(self.transfer().ok)

    def test_dispatch_continues_the_same_branch_in_the_same_worktree(self):
        self.assertNotIn("execution_branch", self.task())
        self.assertEqual(self.dispatch(OLD), (self.worktree, BRANCH, "existing_worktree"))
        self.assertTrue(self.transfer().ok)
        for watched in (False, True):
            with self.subTest(watched=watched):
                self.assertEqual(self.dispatch(NEW, watched=watched), (self.worktree, BRANCH, "existing_worktree"))
        self.assertEqual(self.git("branch", "--format=%(refname:short)").split(), [BRANCH, "dev"])
        self.assertEqual(self.git("worktree", "list", "--porcelain").count(f"branch refs/heads/{BRANCH}"), 1)

        self.git("worktree", "remove", str(self.worktree))
        workspace, branch, source = self.dispatch(NEW)
        self.assertEqual((branch, source), (BRANCH, "created_worktree"))
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=workspace), self.candidate)
        self.assertEqual(self.git("branch", "--format=%(refname:short)").split(), [BRANCH, "dev"])

    def test_a_wake_up_queued_for_the_previous_owner_starts_nobody(self):
        self.dispatch(OLD)
        _state_file, config = self.dispatcher
        event = json.loads((self.root.parent / "events.jsonl").read_text().splitlines()[0])
        self.assertEqual((event["task_id"], event["target_agent"]), (TASK, OLD.lower()))
        self.assertTrue(self.transfer().ok)
        config["paths"]["state_file"] = str(self.runtime)
        with mock.patch.dict(os.environ, {"ORCH_STATUS_ROOT": str(self.root), "ORCH_CANONICAL_ROOT": str(self.root)}):
            state = runtime_repo.load_runtime_state(config)
            supervisor_runtime.process_queue(config, state, {"providers": {}})
        self.assertEqual(state["workers"], {})

    def test_a_recorded_execution_branch_is_kept(self):
        self.git("branch", "antigravity2/follow-up", BRANCH)
        self.edit(execution_branch="antigravity2/follow-up")
        self.assertTrue(self.transfer().ok)
        self.assertEqual(self.dispatch(NEW)[1], "antigravity2/follow-up")

    def test_true_merge_commit_is_accepted(self):
        self.git("reset", "-q", "--hard", f"{self.merge}^")
        self.commit("other")
        self.git("merge", "-q", "--no-ff", "-m", "merged", BRANCH)
        self.git("push", "-q", "--force", "origin", "dev")
        self.edit(merge_sha=self.git("rev-parse", "HEAD"))
        self.assertTrue(self.transfer().ok)

    def test_approval_stays_valid_after_a_recorded_reviewer_change(self):
        self.edit(reviewer="Claude", seat_fallbacks=[{
            "at": "2026-12-28T13:00:00Z", "by": "Supervisor", "seat": "reviewer", "previous": REVIEWER,
            "current": "Claude", "cause": "quota", "candidate_sha": self.candidate}])
        result = self.transfer(reviewer="Claude")
        self.assertTrue(result.ok, result.error)


class ManagementTests(AcceptanceCollectionBoard):
    """The whole transaction of native management, including its check after the command.

    Management is not part of this repository. DEVELOPMENT_SUPERVISOR_DIR runs the
    same cases through the installed release instead of the contract copied above.
    """

    def setUp(self):
        super().setUp()
        self.native = os.environ.get("DEVELOPMENT_SUPERVISOR_DIR")
        if self.native:
            self.addCleanup(os.chdir, os.getcwd())
            self.enterContext(mock.patch.object(sys, "path", [self.native, *sys.path]))
            # It imports the board command by name, bound to the root of this test.
            sys.modules.pop("ai_status", None)
            self.addCleanup(sys.modules.pop, "ai_status", None)
        self.enterContext(mock.patch.dict(os.environ, {
            "AI_NAME": "Supervisor", "AI_STATUS_ROOT": str(self.root), "ORCH_STATUS_ROOT": str(self.root),
            "ORCH_STATE_FILE": str(self.runtime), "ORCH_APPROVAL_QUEUE_FILE": str(self.approvals)}))

    def manage(self, owner=NEW, reviewer=REVIEWER, *, observed=None):
        observed = observed or self.state()
        values = [owner, reviewer, MESSAGE]
        if self.native:
            cfg = {"store": "board", "actor": "Supervisor", "root": str(self.root), "script": str(TASK_BOARD_SCRIPT),
                   "runtime": str(self.runtime), "state": str(self.root.parent)}
            plan = {"id": TASK, "native": ["reassign", *values], "reason": "review"}
            return importlib.import_module("native").execute(cfg, observed, plan)
        api = self.api

        def facts(row):
            return {key: value for key, value in row.items() if MANAGED.search(key) or key in MANAGED_FIELDS}

        def invoke(state, _args):
            row = state["tasks"][0]
            if row != observed["tasks"][0]:
                raise ValueError("busy or stale task")
            if reviewer != row["reviewer"] or not api.transferable_acceptance(row):
                raise ValueError("acceptance is not transferable")
            before = facts(deepcopy(row))
            with _temporary_environ({"TASK_EXPECTED_OWNER": row["owner"], "TASK_EXPECTED_REVIEWER": row["reviewer"],
                                     "TASK_CLAIM_SNAPSHOT": api.claim_snapshot(row)}):
                api.command_reassign(state, [TASK, *values])
            if facts(state["tasks"][0]) != before:
                raise ValueError("native command changed protected delivery facts")

        runtime = api._command_runtime()
        runtime.mutation_commands["supervisor-plan"] = invoke
        TaskBoardCommandExecutor(runtime).execute("supervisor-plan", [])

    def assert_rejected(self, action):
        before = self.path.read_bytes(), self.log_bytes()
        with self.assertRaises((ValueError, SystemExit)):
            action()
        self.assertEqual((self.path.read_bytes(), self.log_bytes()), before)

    def assert_refused_at_both_checks(self, conflict, error=""):
        """The conflict is there from the start, or comes right before the save."""
        idle, queue = self.runtime.read_bytes(), self.approvals.read_bytes()
        conflict()
        self.assert_rejected(self.manage)
        self.runtime.write_bytes(idle)
        self.approvals.write_bytes(queue)
        with self.before_save(conflict):
            self.assert_refused(self.transfer, error)
        self.runtime.write_bytes(idle)
        self.approvals.write_bytes(queue)

    def test_transfers_once_and_a_replay_is_stale(self):
        original = self.task()
        for branch in (None, BRANCH):
            with self.subTest(execution_branch=branch):
                self.log.unlink(missing_ok=True)
                self.write({**original, **({"execution_branch": branch} if branch else {})})
                before, observed = self.task(), self.state()
                self.manage()
                self.assert_transferred(before)
                self.assertEqual(len(self.state()["handoffs"]), 1)
                self.assertEqual([json.loads(line)["type"] for line in self.log.read_text().splitlines()], ["reassign"])
                self.assert_rejected(lambda: self.manage(observed=observed))
                self.assert_rejected(self.manage)

    def test_rejects_another_reviewer_and_a_busy_task(self):
        self.assert_rejected(lambda: self.manage(reviewer="Claude"))
        self.assert_rejected(lambda: self.manage(OLD, "Claude"))
        for status in ("running", "starting"):
            with self.subTest(status=status):
                self.set_runtime(workers={"w": {"task_id": TASK, "status": status}})
                self.assert_rejected(self.manage)

    def test_rejects_unattributed_work_approvals_and_human_waits(self):
        original = self.task()
        for sections, pending in (({"workers": {"w": {"task_id": None, "status": "running"}}}, []),
                                  ({"dispatch_pauses": [{"task_id": None}]}, []),
                                  ({}, [{"task_id": TASK, "status": "pending"}]),
                                  ({}, [{"worker_run_id": "gone", "status": "pending"}])):
            with self.subTest(sections=sections, pending=pending):
                self.set_runtime(**sections)
                self.approvals.write_text(json.dumps({"pending": pending}))
                self.assert_rejected(self.manage)
        self.set_runtime()
        self.approvals.write_text(json.dumps({"pending": []}))
        for wait in ({"manual_hold": True}, {"human_gate": True}, {"requires_human_approval": True},
                     {"gate_status": "pending_human"}, {"completion_tracks": {"hosted": {"status": "external_wait"}}}):
            with self.subTest(wait=wait):
                self.write({**original, **wait})
                self.assert_rejected(self.manage)
        self.write(original)
        self.manage()
        self.assert_transferred(original)

    def test_rejects_what_only_git_or_the_evidence_can_show(self):
        original = self.task()
        self.set_runtime(workers={"other": {"run_id": "other", "task_id": "OTHER", "status": "running",
                                            "agent_id": "claude", "workspace_root": str(self.worktree)}})
        self.assert_rejected(self.manage)
        self.set_runtime()
        self.worktree.rename(self.root.parent / "away")
        self.worktree.mkdir()
        self.assert_rejected(self.manage)
        self.worktree.rmdir()
        (self.root.parent / "away").rename(self.worktree)
        self.write({**original, "acceptance_evidence": {"operational_acceptance_sha": self.candidate}})
        self.assert_rejected(self.manage)
        self.write(original)
        self.manage()
        self.assert_transferred(original)

    def test_rejects_other_work_that_only_its_adapter_placed_here(self):
        original = self.task()
        other = {"run_id": "other", "task_id": "OTHER", "agent_id": "claude", "status": "running"}
        reported = {"workspace_root": str(self.worktree), "task_branch": BRANCH,
                    "workspace_git_dir": self.git("rev-parse", "--absolute-git-dir", cwd=self.worktree)}
        for metadata in (reported, *({key: value} for key, value in reported.items())):
            with self.subTest(metadata=metadata):
                self.set_runtime(workers={"other": {**other, "metadata": metadata}})
                self.assert_rejected(self.manage)
        self.set_runtime(workers={"other": {**other, "metadata": {
            "workspace_root": str(self.auto / "other"), "task_branch": "claude/other",
            "workspace_git_dir": str(self.root / ".git" / "worktrees" / "other")}}})
        self.manage()
        self.assert_transferred(original)

    def test_rejects_a_run_whose_receipt_says_it_had_this_task(self):
        original = self.task()
        for env in ({}, {"ORCH_DISPATCH_LEASE_ID": "lease-one"}):
            with self.subTest(env=env):
                self.write(original)
                self.set_runtime()
                self.assertTrue(self.as_worker(OLD, "progress", [TASK, "collect"], **env).ok)
                run_id = env.get("ORCH_DISPATCH_LEASE_ID") or list(self.task()["worker_outcomes"])[-1]
                other = {"run_id": run_id, "task_id": "OTHER", "agent_id": OLD.lower(), "status": "running"}
                for workers in ({run_id: other}, {"renamed": {**other, "run_id": "renamed", "reservation_id": run_id}}):
                    self.set_runtime(workers=workers)
                    self.assert_rejected(self.manage)
                before = self.task()
                self.set_runtime(workers={"another": {**other, "run_id": "another"}})
                self.manage()
                self.assert_transferred(before)

    def test_rejects_what_waits_under_another_name_of_a_run(self):
        original = self.task()
        for sections in self.runs_with_two_names():
            for item in ({"worker_run_id": "lease", "task_id": None}, {"worker_run_id": "lease", "task_id": "OTHER"}):
                with self.subTest(sections=sections, item=item):
                    self.set_runtime(**sections, dispatch_pauses=[item])
                    self.assert_rejected(self.manage)
                    self.set_runtime(**sections)
                    self.request_approval(**item)
                    self.assert_rejected(self.manage)
                    self.approvals.write_text(json.dumps({"pending": []}))
        # Another run of the other task has nothing to do with this one.
        run = {"agent_id": REVIEWER.lower(), "task_id": "OTHER", "status": "completed"}
        self.set_runtime(workers={"codex-1": {**run, "run_id": "codex-1", "reservation_id": "lease"},
                                  "another": {**run, "run_id": "another", "reservation_id": "another-lease"}},
                         dispatch_pauses=[{"worker_run_id": "another-lease", "task_id": None}])
        self.request_approval(worker_run_id="another-lease", task_id=None)
        self.manage()
        self.assert_transferred(original)

    def test_rejects_a_run_that_only_another_of_its_records_ties_to_this_task(self):
        original, waiting = self.task(), {"worker_run_id": "lease", "task_id": None}
        for of_this_task in ({"task_id": TASK}, {"task_id": None, "request_snapshot": self.request_of(TASK)}):
            old, lease = self.records_of_one_run(**of_this_task)
            evidence = {"maintenance": {"pruned_worker_evidence": {"old": old}, "ended_runs": []}}
            for places in ({"workers": {"lease": lease}, **evidence}, {"workers": {"old": old, "lease": lease}},
                           {"maintenance": {"pruned_worker_evidence": {"old": old, "lease": lease}, "ended_runs": []}}):
                conflicts = [
                    ("dispatch pause", lambda: self.set_runtime(**places, dispatch_pauses=[waiting])),
                    ("pending approval", lambda: self.request_approval(**waiting))]
                if "lease" in places.get("workers", {}):
                    conflicts.append(("active worker lease", lambda: self.set_runtime(
                        **{**places, "workers": {**places["workers"], "lease": {**lease, "status": "running"}}})))
                for error, conflict in conflicts:
                    with self.subTest(of_this_task=of_this_task, places=places, error=error):
                        self.set_runtime(**places)
                        self.assert_refused_at_both_checks(conflict, error)
        # The receipt of another task can be all that shows that the two names are of one run.
        self.write(original, {**original, "id": "OTHER", "status": "backlog", "worker_outcomes": {
            "lease": {"outcome": "progress", "command": "progress", "agent": REVIEWER, "role": "owner", "lease_id": "middle"}}})
        self.set_runtime(workers={"old": old})
        self.assert_refused_at_both_checks(lambda: self.request_approval(worker_run_id="lease", task_id="OTHER"), "pending approval")
        self.write(original)
        self.set_runtime(workers={"old": old, "lease": lease})
        self.manage()
        self.assert_transferred(original)

    def test_rejects_a_run_whose_records_the_dispatcher_moved(self):
        self.config["paths"]["event_queue"] = str(self.root.parent / "events.jsonl")
        old, lease = self.records_of_one_run()
        old.update(workspace_root=str(self.worktree), request_snapshot=self.request_of(TASK))
        lease.update(workspace_root=str(self.auto / "elsewhere"))
        self.set_runtime(workers={"old": old, "lease": {**lease, "status": "running"}})
        runtime_repo.save_runtime_state(self.config, runtime_repo.load_runtime_state(self.config))
        state = runtime_repo.load_runtime_state(self.config)
        self.assertEqual((list(state["workers"]), list(state["maintenance"]["pruned_worker_evidence"])), (["lease"], ["old"]))
        self.assert_rejected(self.manage)
        state["workers"]["lease"]["status"] = "completed"
        runtime_repo.save_runtime_state(self.config, state)
        runtime_repo.save_runtime_state(self.config, runtime_repo.load_runtime_state(self.config))
        state = json.loads(self.runtime.read_text())
        self.assertEqual((state["workers"], set(state["maintenance"]["pruned_worker_evidence"])), ({}, {"old", "lease"}))
        self.assert_refused_at_both_checks(
            lambda: self.request_approval(worker_run_id="lease", task_id=None), "pending approval")

    def test_a_run_of_other_work_stays_one_beside_a_run_of_this_task(self):
        original = self.task()
        old, lease = self.records_of_one_run()
        running, waiting = {**lease, "status": "running"}, [{"worker_run_id": "lease", "task_id": None}]
        chair = {"run_id": "lease", "task_id": None, "status": "running", "role": "chair", "reservation_id": "chair",
                 "request_snapshot": self.request_of(None, control_role="chair")}
        delivered = {**lease, "mode": "file_inbox"}
        ending = {"lease": {"outcome": "advanced", "command": "handoff", "agent": REVIEWER, "role": "owner", "lease_id": "middle"}}
        for name, workers, pruned, pauses, outcomes in (
                ("no record of this task", {"lease": running}, {"old": {**old, "task_id": "OTHER"}}, waiting, {}),
                ("another reservation", {"lease": {**running, "reservation_id": "another"}}, {"old": old}, waiting, {}),
                # An earlier run had the name. Only what waits for a name could be for either.
                ("a name used before", {"old": {**running, "run_id": "old", "reservation_id": "another"}}, {"old": old}, [], {}),
                ("chair", {"lease": chair}, {"old": old}, waiting, {}),
                ("over by its own receipt", {"lease": delivered}, {"old": old}, [], ending)):
            with self.subTest(name=name):
                self.write(original, {**original, "id": "OTHER", "status": "backlog", "worker_outcomes": outcomes})
                self.set_runtime(workers=workers, dispatch_pauses=pauses,
                                 maintenance={"pruned_worker_evidence": pruned, "ended_runs": []})
                self.manage()
                self.assert_transferred(dict(original))
        # Without that receipt somebody may still read it, and what waits for a name used twice may be for this task.
        self.write(original)
        for sections in ({"workers": {"lease": delivered}}, {
                "workers": {"old": {**running, "run_id": "old", "reservation_id": "another"}},
                "dispatch_pauses": [{"worker_run_id": "old", "task_id": None}]}):
            with self.subTest(sections=sections):
                self.set_runtime(**sections, maintenance={"pruned_worker_evidence": {"old": old}, "ended_runs": []})
                self.assert_rejected(self.manage)

    def test_rejects_a_reviewer_who_owned_it_under_another_name(self):
        original = self.task()
        handoff, move = original["candidate_review_handoff"], {
            "at": "2026-12-28T10:01:00Z", "by": "Supervisor", "seat": "owner", "current": OLD, "cause": "quota",
            "candidate_sha": self.candidate}
        for name in ("Codex (legacy alias)", "codex (LEGACY ALIAS)", " codex ", REVIEWER):
            for changes in ({"previous_owners": [name]}, {"seat_fallbacks": [{**move, "previous": name}]}):
                with self.subTest(changes=changes):
                    self.write({**original, **changes})
                    self.assert_rejected(self.manage)
                    self.assertIs(self.api.transferable_acceptance(self.task()), False)
        self.write({**original, "reviewer": "Claude2", "candidate_review_handoff": {**handoff, "reviewer": "Claude2"},
                    "previous_owners": ["claude 2"], "worker_outcomes": {
                        "run": {**original["worker_outcomes"]["codex-1"], "agent": "Claude2"}}})
        self.assert_rejected(lambda: self.manage("Claude", "Claude2"))
        # Somebody else stays independent, and the record keeps the names it has.
        for name in ("Codex2 (legacy alias)", "codex 2", "agy"):
            with self.subTest(name=name):
                self.write({**original, "previous_owners": [name]})
                before = self.task()
                self.manage()
                self.assert_transferred(before)

    def test_rejects_a_place_where_the_dispatcher_would_not_continue(self):
        stage = self.root.parent / "stage"
        self.git("worktree", "move", str(self.worktree), str(stage))
        self.auto.rmdir()
        for place in (self.auto, self.auto / "trailing ", self.auto / "two\nlines"):
            with self.subTest(place=place.name):
                place.parent.mkdir(exist_ok=True)
                self.git("worktree", "move", str(stage), str(place))
                self.assert_rejected(self.manage)
                self.git("worktree", "move", str(place), str(stage))
        before = self.task()
        self.git("worktree", "move", str(stage), str(self.auto / "other"))
        self.manage()
        self.assert_transferred(before)
        self.assertEqual(self.dispatch(NEW), (self.auto / "other", BRANCH, "existing_worktree"))
        self.assertEqual(self.git("worktree", "list", "--porcelain").count(f"branch refs/heads/{BRANCH}"), 1)

    def test_rejects_a_directory_where_the_dispatcher_would_start_nobody(self):
        original = self.task()
        self.git("worktree", "remove", str(self.worktree))
        first, second = (self.auto / f"claude2-ci-collect-1{end}" for end in ("", "-2"))
        away = self.root.parent / "clone"

        def clone(place, branch=BRANCH):
            self.git("clone", "-q", "-b", branch, str(self.root.parent / "origin.git"), str(place))

        def rejected():
            chosen = supervisor_runtime._candidate_worktree_path(self.auto, NEW, TASK, BRANCH)
            self.assert_rejected(self.manage)
            return chosen

        clone(first)
        self.assertEqual(rejected(), first)
        self.set_runtime(workers={"w": {"run_id": "w", "task_id": TASK, "agent_id": OLD.lower(), "status": "completed",
                                        "workspace_root": str(first), "task_branch": BRANCH}})
        self.assertEqual(rejected(), first)
        self.set_runtime()
        first.rename(second)
        first.mkdir()
        self.assertEqual(rejected(), second)
        second.rename(away)
        second.symlink_to(away)
        self.assertEqual(rejected(), second)
        second.unlink()
        # Git makes no worktree in place of a broken link, or of a missing worktree, here one of another task.
        second.symlink_to(self.root.parent / "nowhere")
        self.assertEqual(rejected(), second)
        second.unlink()
        self.write(original, {**original, "id": f"{TASK}-2", "status": "backlog"})
        self.git("worktree", "add", "-q", "-b", "claude2/ci-collect-1-2", str(second), "dev")
        shutil.rmtree(second)
        self.assertEqual(rejected(), second)
        self.git("worktree", "prune")
        self.write(original)
        # A clone that nobody would be sent to is no obstacle, nor is one beside the worktree that has the branch.
        first.rmdir()
        clone(first, "dev")
        self.manage()
        self.assert_transferred(dict(original))
        self.assertEqual(self.dispatch(NEW), (second, BRANCH, "created_worktree"))
        self.git("worktree", "move", str(second), str(self.worktree))
        self.git("checkout", "-q", BRANCH, cwd=first)
        self.write(original)
        self.manage()
        self.assert_transferred(dict(original))
        self.assertEqual(self.dispatch(NEW), (self.worktree, BRANCH, "existing_worktree"))

    def test_rejects_a_new_worktree_whose_place_other_work_has(self):
        original = self.task()
        self.git("worktree", "remove", str(self.worktree))
        first, second = (self.auto / f"claude2-ci-collect-1{end}" for end in ("", "-2"))
        self.git("worktree", "add", "-q", "--detach", str(first), "dev")
        registration = self.git("rev-parse", "--absolute-git-dir", cwd=first)
        self.git("worktree", "remove", str(first))
        other = {"run_id": "other", "task_id": "OTHER", "agent_id": "codex", "status": "running", "task_branch": "codex/other"}
        former = {"workspace_root": str(self.auto / "former"), "workspace_git_dir": registration}

        for name, places in (
                ("place", {"workspace_root": str(first)}), ("numbered place", {"workspace_root": str(second)}),
                ("registration", former), ("reported", {"metadata": {"workspace_root": str(first)}}),
                ("requested", {"request_snapshot": self.request_of("OTHER", **former)})):
            with self.subTest(name=name):
                if name == "numbered place":
                    first.mkdir()
                worker = {"other": {**other, **places}}
                self.assert_refused_at_both_checks(lambda: self.set_runtime(workers=worker), "of other work may still use")
                self.set_runtime(workers=worker)
                self.assert_dispatches_nobody()
                self.set_runtime()
                if name == "numbered place":
                    first.rmdir()
        # Work that is over, or somewhere else, is no obstacle. Git gives a registration that is there a number.
        elsewhere = {"workspace_root": str(self.auto / "former"), "workspace_git_dir": f"{registration}-2"}
        for name, places in (("completed", {"workspace_root": str(first), "status": "completed"}), ("elsewhere", elsewhere),
                             ("first place", {"workspace_root": str(first)}), ("moved", former)):
            with self.subTest(name=name):
                self.write(original)
                if name == "first place":
                    first.mkdir()
                if name == "moved":
                    self.git("worktree", "add", "-q", "--detach", str(first), "dev")
                    self.git("worktree", "move", str(first), str(self.auto / "former"))
                self.set_runtime(workers={"other": {**other, **places}})
                self.manage()
                self.assert_transferred(dict(original))
                self.set_runtime()
                place = second if name == "first place" else first
                self.assertEqual(self.dispatch(NEW), (place, BRANCH, "created_worktree"))
                made = self.git("rev-parse", "--absolute-git-dir", cwd=place)
                self.assertEqual(made, f"{registration}1" if name == "moved" else str(Path(registration).with_name(place.name)))
                self.git("worktree", "remove", "--force", str(place))
                if name == "first place":
                    first.rmdir()

    def on_file(self, worker):
        """What the dispatcher's own load and save leave of this record. In a place of its own, whose state only grows."""
        with tempfile.TemporaryDirectory() as place:
            config = {"paths": {name: str(Path(place) / name) for name in ("status_file", "state_file", "event_queue")}}
            Path(place, "state_file").write_text(json.dumps({**json.loads(self.runtime.read_text()), "workers": {worker["run_id"]: worker}}))
            runtime_repo.save_runtime_state(config, runtime_repo.load_runtime_state(config))
            found = json.loads(Path(place, "state_file").read_text())
        self.assertEqual((found["workers"], list(found["maintenance"]["pruned_worker_evidence"])), ({}, [worker["run_id"]]))
        return found["maintenance"]["pruned_worker_evidence"][worker["run_id"]]

    def check_workspaces(self, others, cases, *beside):
        """Each case is a name, a record on file, and whether the dispatcher keeps its workspace from the new owner.

        The branch is in its worktree, or in none, or loses its worktree between the two checks.
        """
        original, new = self.task(), self.auto / "claude2-ci-collect-1"
        registrations = {self.worktree: self.git("rev-parse", "--absolute-git-dir", cwd=self.worktree),
                         new: str(self.root / ".git" / "worktrees" / new.name)}

        def leave():
            self.git("worktree", "remove", str(self.worktree))

        def come_back():
            for made in self.places_of_branch() - {str(self.worktree)}:
                self.git("worktree", "remove", "--force", made)
            if not self.worktree.exists():
                self.git("worktree", "add", "-q", str(self.worktree), BRANCH)

        for name, record, kept in cases:
            for place, late in ((self.worktree, False), (new, False), (new, True)):
                if late and record["task_branch"] == BRANCH:
                    continue  # In the way from the start.
                with self.subTest(name=name, place=place.name, late=late):
                    come_back()
                    self.write(original, *others)
                    here = {"PLACE": str(place), "REGISTRATION": registrations[place]}
                    rows = (*beside, {key: here.get(value, value) if isinstance(value, str) else value for key, value in record.items()})
                    evidence = {"pruned_worker_evidence": {row["run_id"]: row for row in rows}, "ended_runs": []}
                    if place == new and not late:
                        leave()
                    self.set_runtime()
                    if kept and not late:
                        self.assert_refused_at_both_checks(lambda: self.set_runtime(maintenance=evidence), "of other work may still use")
                    self.set_runtime(maintenance=evidence)
                    if late:
                        with self.before_save(leave):
                            if kept:
                                self.assert_refused(self.transfer, "of other work may still use")
                            else:
                                self.assertTrue(self.transfer().ok)
                    elif not kept:
                        self.manage()
                    if kept:
                        self.assert_dispatches_nobody()
                    else:
                        self.assert_transferred(dict(original))
                        self.assertEqual(self.dispatch(NEW)[:2], (place, BRANCH))
        come_back()
        self.write(original)

    def test_a_receipt_does_not_free_the_workspace_of_a_wait_that_was_dropped(self):
        waiting = {"run_id": "other", "task_id": "OTHER", "agent_id": "codex", "status": "manual_pending", "mode": "file_inbox",
                   "task_branch": "codex/other", "workspace_root": "PLACE"}
        away = {**waiting, "workspace_root": str(self.auto / "elsewhere")}
        cases = [(name, self.on_file(record), kept) for name, record, kept in (
            ("its place", waiting, True), ("its branch", {**away, "task_branch": BRANCH}, True),
            ("its registration", {**away, "workspace_git_dir": "REGISTRATION"}, True),
            ("elsewhere", away, False), ("completed", {**waiting, "status": "completed"}, False),
            ("a reviewer", {**waiting, "request_snapshot": self.request_of("OTHER", dispatch_role="reviewer")}, False))]
        self.assertEqual(cases[0][1]["status"], "manual_pending")
        self.set_runtime(maintenance={"pruned_worker_evidence": {"other": cases[0][1]}, "ended_runs": []})
        other = {"id": "OTHER", "title": "Other", "phase": "test", "status": "done", "owner": REVIEWER, "reviewer": NEW}
        self.write(self.task(), other)
        result = self.command("progress", ["OTHER", "end"], REVIEWER, ORCH_RUN_ID="other", WORKER_DELIVERY_FINAL="1")
        self.assertTrue(result.ok, result.error)
        other = {**self.state()["tasks"][1], "status": "done"}
        self.assertIsNotNone(runtime_repo.delivery_receipt("other", cases[0][1], other))
        self.check_workspaces([other], cases)

    def test_only_the_receipt_on_its_first_card_frees_the_workspace_of_a_delivery(self):
        delivered = self.on_file({
            "run_id": "lease", "reservation_id": "middle", "task_id": "OTHER", "agent_id": "codex", "status": "completed",
            "mode": "file_inbox", "task_branch": "codex/other", "workspace_root": "PLACE", "request_snapshot": self.request_of("EXTRA")})
        self.assertEqual(supervisor_runtime.cards_of_lease(delivered), ["OTHER", "EXTRA"])
        receipt = {"lease": {"outcome": "progress", "command": "progress", "agent": REVIEWER, "role": "owner", "final": True,
                             "lease_id": "middle"}}
        away = {**delivered, "workspace_root": str(self.auto / "elsewhere")}
        cards = [{"id": name, "title": name, "phase": "test", "status": "done", "owner": REVIEWER, "reviewer": NEW}
                 for name in ("OTHER", "EXTRA")]
        # Also where only another record of that run, which worked elsewhere, names this task.
        for beside in ((), self.records_of_one_run()[:1]):
            for ending, cases in (("EXTRA", [("there", delivered, True), ("elsewhere", away, False)]),
                                  ("OTHER", [("there", delivered, False)])):
                with self.subTest(beside=len(beside), ending=ending):
                    self.check_workspaces([{**card, "worker_outcomes": receipt} if card["id"] == ending else card for card in cards],
                                          cases, *beside)

    def test_the_registration_of_a_new_worktree_is_the_one_git_makes(self):
        self.auto.mkdir(parents=True, exist_ok=True)
        for name in ("plain", "a..b", "a...lock", "a.lock.lock", "end."):
            for number in ("", "1", "2"):
                with self.subTest(name=name, number=number):
                    place = self.auto / f"at{number}" / name
                    expected = acceptance_collection_transfer._next_registration(place, self.root)
                    self.git("worktree", "add", "-q", "--detach", str(place), "dev")
                    self.assertEqual(self.git("rev-parse", "--absolute-git-dir", cwd=place), str(expected))

    def test_rejects_a_branch_that_the_dispatcher_cannot_check_out(self):
        original = self.task()
        for branch in (f"{BRANCH}/next", "antigravity2"):
            with self.subTest(branch=branch):
                self.write({**original, "execution_branch": branch})
                self.assert_rejected(self.manage)
        self.write(original)
        # Git keeps a branch for the rebase or bisect that stopped on it, although no worktree has it checked out.
        for start, stop in ((("-c", "sequence.editor=sed -i 1s/^pick/edit/", "rebase", "-q", "-i", "HEAD~1"), ("rebase", "--abort")),
                            (("bisect", "start"), ("bisect", "reset"))):
            with self.subTest(start=start):
                self.git(*start, cwd=self.worktree)
                self.git("checkout", "-q", "--detach", cwd=self.worktree)
                self.assert_rejected(self.manage)
                self.git(*stop, cwd=self.worktree)
                self.git("checkout", "-q", BRANCH, cwd=self.worktree)
        # What is only on the remote, or nowhere, the dispatcher can make.
        self.git("worktree", "remove", str(self.worktree))
        self.git("branch", "-q", "-D", BRANCH)
        for branch in (BRANCH, "antigravity2/next"):
            with self.subTest(branch=branch):
                self.write({**original, "execution_branch": branch})
                before = self.task()
                self.manage()
                self.assert_transferred(before)
                place, checked_out, source = self.dispatch(NEW)
                self.assertEqual((place.parent, checked_out, source), (self.auto, branch, "created_worktree"))
                self.git("worktree", "remove", str(place))

    def test_rejects_a_task_whose_owner_gets_no_worktree(self):
        original = self.task()
        for task_class in ("planning", " Planning "):
            self.write({**original, "task_class": task_class})
            self.assert_rejected(self.manage)
            self.assertFalse(self.api.transferable_acceptance(self.task()))
        self.write(original)
        settings = self.root / ".orchestrator" / "config.json"
        settings.parent.mkdir()
        for enabled in (False, True):
            settings.write_text(json.dumps({**self.config, "branch_strategy": {"worker_worktrees": {
                "root": str(self.auto), "enabled": enabled}}}))
            if not enabled:
                self.assert_rejected(self.manage)
        self.manage()
        self.assert_transferred(original)

    def test_rejects_commits_that_an_earlier_run_left_on_its_branch(self):
        original = self.task()
        place, branch = self.auto / "evidence", "antigravity2/evidence"
        self.git("worktree", "add", "-q", "-b", branch, str(place), BRANCH)
        self.commit("unpublished", place)
        self.git("checkout", "-q", "--detach", self.candidate, cwd=place)
        run = {"run_id": "w", "task_id": TASK, "agent_id": OLD.lower(), "status": "completed"}
        given = {"workspace_root": str(place), "task_branch": branch,
                 "workspace_git_dir": self.git("rev-parse", "--absolute-git-dir", cwd=place)}
        runs = {"record": {**run, **given}, "request": {**run, "request_snapshot": self.request_of(TASK, **given)},
                "adapter": {**run, "metadata": given}}
        for name, worker in runs.items():
            for sections in ({"workers": {"w": worker}}, {"maintenance": {"ended_runs": [], "pruned_worker_evidence": {"w": worker}}}):
                with self.subTest(name=name, sections=list(sections)):
                    self.set_runtime(**sections)
                    self.assert_rejected(self.manage)
        # Commits of another task do not count, and those that were pushed are not lost.
        other = {**runs["record"], "task_id": "OTHER"}
        for worker, pushed in ((other, False), (runs["record"], True)):
            with self.subTest(pushed=pushed):
                self.write(original)
                if pushed:
                    self.git("push", "-q", "origin", branch)
                self.set_runtime(workers={"w": worker})
                before = self.task()
                self.manage()
                self.assert_transferred(before)

    def test_rejects_what_a_run_left_in_a_place_of_its_own(self):
        original = self.task()
        clone, plain = self.root.parent / "clone", self.root.parent / "plain"
        self.git("clone", "-q", "-b", BRANCH, str(self.root.parent / "origin.git"), str(clone))
        self.git("config", "user.name", "Test", cwd=clone)
        self.git("config", "user.email", "test@example.invalid", cwd=clone)
        plain.mkdir()
        run = {"run_id": "w", "task_id": TASK, "agent_id": OLD.lower(), "status": "completed", "task_branch": BRANCH}

        def left_in(place):
            self.set_runtime(workers={"w": {**run, "workspace_root": str(place)}})

        for place in (clone, plain):
            with self.subTest(place=place.name):
                left_in(place)
                (place / "draft.md").write_text("draft")
                self.assert_rejected(self.manage)
                (place / "draft.md").unlink()
        left_in(clone)
        self.commit("unpublished", clone)
        self.assert_rejected(self.manage)
        # Another branch may be checked out there by now.
        self.git("checkout", "-q", "--detach", self.candidate, cwd=clone)
        self.assert_rejected(self.manage)
        self.git("push", "-q", "origin", BRANCH, cwd=clone)
        # The rest of a removed worktree, and files of this task in the checkout that everyone uses.
        rest = self.auto / "rest"
        rest.mkdir()
        (rest / "draft.md").write_text("draft")
        left_in(rest)
        self.assert_rejected(self.manage)
        self.write({**original, "write_scopes": ["docs/"]})
        (self.root / "docs").mkdir()
        (self.root / "docs" / "draft.md").write_text("draft")
        left_in(self.root)
        self.assert_rejected(self.manage)
        (self.root / "docs" / "draft.md").rename(self.root / "notes.md")
        for place in (clone, plain, self.root, self.root.parent / "gone"):
            with self.subTest(place=place.name):
                self.write(original)
                left_in(place)
                before = self.task()
                self.manage()
                self.assert_transferred(before)

    def test_rejects_a_branch_the_dispatcher_would_replace(self):
        original = self.task()

        def candidate_on(branch):
            return {"candidate_branch": branch, "candidate_review_handoff": {
                **original["candidate_review_handoff"], "candidate_branch": branch}}

        for change in ({"execution_branch": 1234}, {"execution_branch": [BRANCH]}, {"execution_branch": False},
                       candidate_on("not_applicable"), {**candidate_on("not_applicable"), "execution_branch": " "}):
            with self.subTest(change=change):
                self.write({**original, **change})
                self.assert_rejected(self.manage)
                self.assertFalse(self.api.transferable_acceptance(self.task()))
        for change in ({}, {"execution_branch": BRANCH}, {"execution_branch": f" {BRANCH} "}):
            with self.subTest(change=change):
                self.write({**original, **change})
                before = self.task()
                self.manage()
                self.assert_transferred(before)
                self.assertEqual(self.dispatch(NEW), (self.worktree, BRANCH, "existing_worktree"))

    def test_every_transfer_leaves_an_independent_review_for_the_next_one(self):
        self.edit(reviewer="Claude", seat_fallbacks=[{
            "at": "2026-12-28T13:00:00Z", "by": "Supervisor", "seat": "reviewer", "previous": REVIEWER,
            "current": "Claude", "cause": "quota", "candidate_sha": self.candidate}])
        for owner in (NEW, "Gemini", OLD, NEW):
            with self.subTest(owner=owner):
                # Its approval is the only one of this candidate, also after the seat has moved.
                self.assert_rejected(lambda: self.manage(REVIEWER, "Claude"))
                self.manage(owner, "Claude")
                task = self.task()
                self.assertEqual((task["owner"], task["reviewer"]), (owner, "Claude"))
                self.assertTrue(self.api.transferable_acceptance(task))
                self.assertIn("codex-1", task["worker_outcomes"])
        self.assertEqual(self.task()["previous_owners"], [OLD, NEW, "Gemini"])
        self.assertEqual(self.dispatch(NEW), (self.worktree, BRANCH, "existing_worktree"))

    def test_a_decision_of_a_reviewer_between_two_seat_changes_does_not_hold_the_task(self):
        def moved(previous, current, at):
            return {"at": at, "by": "Supervisor", "seat": "reviewer", "previous": previous, "current": current,
                    "cause": "quota", "candidate_sha": self.candidate}

        decided = {
            "request_id": "request-1", "task_id": TASK, "candidate_sha": self.candidate, "reviewed_sha": self.candidate,
            "candidate_generation": "generation-1", "merge_sha": self.merge, "reviewer": "Claude", "requested_by": OLD,
            "reason": "check", "evidence_ref": "docs/x.md", "state": "declined", "resolved_by": "Claude",
            "resolution": "No repair", "requested_at": "2026-12-28T13:02:00Z", "resolved_at": "2026-12-28T13:03:00Z"}
        self.edit(reviewer="Gemini", acceptance_review_request=decided, seat_fallbacks=[
            moved(REVIEWER, "Claude", "2026-12-28T13:01:00Z"), moved("Claude", "Gemini", "2026-12-28T13:04:00Z")])
        for reviewer in (REVIEWER, "Claude"):
            self.assert_rejected(lambda: self.manage(reviewer, "Gemini"))
        for owner in (NEW, OLD):
            self.manage(owner, "Gemini")
            self.assertEqual((self.task()["owner"], self.task()["reviewer"]), (owner, "Gemini"))
            self.assertEqual(self.task()["acceptance_review_request"], decided)
        self.edit(acceptance_review_request={**decided, "state": "pending"})
        self.assert_rejected(lambda: self.manage(NEW, "Gemini"))

    def test_a_reviewer_who_came_back_needs_the_whole_chain(self):
        def moved(previous, current, minute, **changes):
            return {"at": f"2026-12-28T10:{minute:02}:00Z", "by": "Supervisor", "seat": "reviewer", "previous": previous,
                    "current": current, "cause": "quota", "candidate_sha": self.candidate, **changes}

        def decided(reviewer):
            return {
                "request_id": "request-1", "task_id": TASK, "candidate_sha": self.candidate, "reviewed_sha": self.candidate,
                "candidate_generation": "generation-1", "merge_sha": self.merge, "reviewer": reviewer, "requested_by": OLD,
                "reason": "check", "evidence_ref": "docs/x.md", "state": "declined", "resolved_by": reviewer,
                "resolution": "No repair", "requested_at": "2026-12-28T10:02:00Z", "resolved_at": "2026-12-28T10:02:00Z"}

        original = self.task()
        left, back = moved(REVIEWER, "Claude", 1), moved("Claude", REVIEWER, 3)
        later = moved(REVIEWER, "Claude", 4), moved("Claude", REVIEWER, 5)
        earlier = moved("Gemini", "Claude", 0, candidate_sha=self.merge)
        unproven = {
            "it was away": [left, back], "the return is missing": [left], "the leave is missing": [back],
            "not by Supervisor": [left, {**back, "by": "Claude"}], "no time": [left, {**back, "at": None}],
            "another candidate": [left, {**back, "candidate_sha": self.merge}],
            "both of another candidate": [{**row, "candidate_sha": self.merge} for row in (left, back)],
            "reverse order": [back, left], "reverse time": [left, {**back, "at": "2026-12-28T10:00:00Z"}],
            "unknown seat": [{**left, "seat": None}], "no record": [None], "no list": {"seat": "reviewer"}}
        for name, moves in unproven.items():
            with self.subTest(name=name):
                self.write({**original, "acceptance_review_request": decided(REVIEWER), "seat_fallbacks": moves})
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assert_rejected(self.manage)
        for name, reviewer, moves in (
                ("no change", REVIEWER, []), ("only the owner changed", REVIEWER, [moved("Claude", OLD, 1, seat="owner")]),
                ("changed for an earlier candidate", REVIEWER, [earlier]), ("changed after the decision", REVIEWER, [*later]),
                ("decided while the other was away", "Claude", [left, back]),
                ("the same after an earlier candidate", "Claude", [earlier, left, back])):
            with self.subTest(name=name):
                self.write({**original, "acceptance_review_request": decided(reviewer), "seat_fallbacks": moves})
                before = self.task()
                self.manage()
                self.assert_transferred(before)

    def test_seat_changes_of_an_earlier_candidate_do_not_break_the_chain(self):
        def moved(previous, current, minute, **changes):
            return {"at": f"2026-12-28T10:{minute:02}:00Z", "by": "Supervisor", "seat": "reviewer", "previous": previous,
                    "current": current, "cause": "quota", "candidate_sha": self.candidate, **changes}

        decided = {
            "request_id": "request-1", "task_id": TASK, "candidate_sha": self.candidate, "reviewed_sha": self.candidate,
            "candidate_generation": "generation-1", "merge_sha": self.merge, "reviewer": "Claude", "requested_by": OLD,
            "reason": "check", "evidence_ref": "docs/x.md", "state": "declined", "resolved_by": "Claude",
            "resolution": "No repair", "requested_at": "2026-12-28T10:05:00Z", "resolved_at": "2026-12-28T10:05:00Z"}
        former = self.git("rev-parse", "dev^")
        original = {**self.task(), "reviewer": "Gemini"}
        own = moved(REVIEWER, "Claude", 4), moved("Claude", "Gemini", 6)
        old = moved("Gemini", "Claude", 1, candidate_sha=former)
        older = moved("Claude", "Gemini", 0, candidate_sha=None)
        for request in (decided, None):
            task = {**original, **({"acceptance_review_request": request} if request else {})}
            for name, moves in {
                    "a link is missing": [old, own[1]], "the last link is missing": [old, own[0]],
                    "only earlier ones": [old, moved(REVIEWER, "Gemini", 2, candidate_sha=former)],
                    "reverse order": [old, own[1], own[0]], "the earlier ones are out of order": [old, older, *own],
                    "an earlier one is later": [{**old, "at": "2026-12-28T10:04:30Z"}, *own],
                    "an earlier one has no time": [{**old, "at": None}, *own],
                    "an earlier one is not by Supervisor": [{**old, "by": "Claude"}, *own],
                    "one in between": [own[0], old, own[1]], "one at the end": [*own, old],
                    "a link of the earlier candidate": [old, {**own[0], "candidate_sha": former}, own[1]],
                    "a link that is not by Supervisor": [old, own[0], {**own[1], "by": "Claude"}],
                    "a link without a time": [old, {**own[0], "at": None}, own[1]],
                    "an unknown seat": [old, *own, {**old, "seat": None}]}.items():
                with self.subTest(name=name, request=bool(request)):
                    self.write({**task, "seat_fallbacks": moves})
                    self.assertIs(self.api.transferable_acceptance(self.task()), False)
                    self.assert_rejected(lambda: self.manage(NEW, "Gemini"))
            for moves in ([*own], [old, *own], [older, old, *own], [older, moved(OLD, NEW, 0, seat="owner", candidate_sha=former), old, *own]):
                with self.subTest(moves=len(moves), request=bool(request)):
                    self.write({**task, "seat_fallbacks": moves})
                    before = self.task()
                    self.manage(NEW, "Gemini")
                    self.assert_transferred(before)
        # Everybody else still reads the whole record.
        self.write({**original, "seat_fallbacks": [old, *own]})
        self.assertFalse(review_allows_current_merge(self.task(), allow_reviewer_seat_chain=True))

    def test_an_observation_stays_used_after_a_round_trip_within_one_second(self):
        now = "2026-12-28T16:00:00Z"
        self.manage(NEW)
        self.manage(OLD)
        # Management has imported its own copy of the board command by now.
        api = sys.modules["ai_status"] if self.native else self.api
        with mock.patch.object(api, "iso_now", return_value=now):
            self.manage(NEW)
            self.manage(OLD)
            observed = self.state()
            self.manage(NEW, observed=observed)
            self.manage(OLD)
            self.assertEqual(self.task()["previous_owners"], observed["tasks"][0]["previous_owners"])
            self.assert_rejected(lambda: self.manage(NEW, observed=observed))
        self.assertEqual(len(self.state()["handoffs"]), 6)

    def test_a_rejected_check_after_the_command_leaves_nothing(self):
        api, before = self.api, self.state()

        def invoke(state, _args):
            row = state["tasks"][0]
            with _temporary_environ({"TASK_EXPECTED_OWNER": row["owner"], "TASK_EXPECTED_REVIEWER": row["reviewer"],
                                     "TASK_CLAIM_SNAPSHOT": api.claim_snapshot(row)}):
                api.command_reassign(state, [TASK, NEW, REVIEWER, MESSAGE])
            raise ValueError("rejected after the command")

        runtime = api._command_runtime()
        runtime.mutation_commands["supervisor-plan"] = invoke
        for _ in range(2):
            with self.assertRaises(ValueError):
                TaskBoardCommandExecutor(runtime).execute("supervisor-plan", [])
        self.assertEqual((self.state(), self.log_bytes()), (before, b""))
        # The module outlives the transaction and must not keep its entries.
        kept = [name for name, value in vars(api).items() if isinstance(value, (list, dict)) and MESSAGE in repr(value)]
        self.assertEqual(kept, [])
        self.assertTrue(self.transfer().ok)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)


class OtherCommandTests(AcceptanceCollectionBoard):
    """A collection may change hands or return to development in one checked way only."""

    def as_owner(self, command, args, **env):
        return self.as_worker(self.task()["owner"], command, args, **env)

    def request_review(self, actor):
        snapshot = json.dumps(self.api.review_request_snapshot(self.task(), None))
        self.assertTrue(self.command("request-acceptance-review", [TASK, "check", "docs/x.md"], actor,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        return {"ACCEPTANCE_REVIEW_SNAPSHOT_JSON": snapshot,
                "ACCEPTANCE_REVIEW_REQUEST_ID": self.task()["acceptance_review_request"]["request_id"]}

    def test_assign_cannot_change_a_seat(self):
        def refuse():
            for owner, reviewer in ((NEW, "Claude"), (NEW, REVIEWER), (OLD, "Claude")):
                with self.subTest(owner=owner, reviewer=reviewer):
                    self.assert_refused(lambda: self.command("assign", [TASK, owner, reviewer]), "Use reassign")

        self.request_review(OLD)
        refuse()
        self.edit(acceptance_review_request=None, manual_hold=True)
        refuse()
        # Metadata of the same assignment can still be maintained.
        self.assertTrue(self.command("assign", [TASK, OLD, REVIEWER, "New title"]).ok)
        self.assertEqual(self.task()["title"], "New title")

    def test_collector_cannot_submit_the_merged_candidate_again(self):
        self.assertTrue(self.transfer().ok)
        self.request_review(NEW)
        candidate = {"CANDIDATE_SHA": self.candidate, "CANDIDATE_BRANCH": BRANCH}
        self.assert_refused(lambda: self.as_owner("handoff", [TASK, REVIEWER, "again"], **candidate), "already merged")
        # A blocker does not turn the collection back into development.
        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
        self.assert_refused(lambda: self.as_owner("handoff", [TASK, REVIEWER, "again"], **candidate), "already merged")
        self.assert_refused(lambda: self.as_owner("start", [TASK, "again"]), "Cannot start")
        self.assert_refused(lambda: self.as_owner("reopen", [TASK, "again"]), "Only a reviewer")

    def blocked_with_request(self):
        self.assertTrue(self.transfer().ok)
        decision = self.request_review(NEW)
        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
        return decision

    def resume_acceptance(self):
        """The checked restore of a merged delivery, with the bindings management sends."""
        state, task = self.state(), self.task()
        fingerprint, _count = self.api.open_blocker_fingerprint(state["blockers"], TASK)
        identity = self.api.merged_acceptance_resume_identity(task)
        return self.command("resume-blocked", [TASK, "acceptance", "continue"],
                            TASK_RESUME_BASIS=self.api.MERGED_RUNTIME_ACCEPTANCE_READY,
                            TASK_RESUME_ACCEPTANCE_IDENTITY_JSON=json.dumps(identity or {}),
                            TASK_RESUME_DEPENDS_ON_JSON="[]", TASK_RESUME_DEPENDENCY_DONE_STATUSES='["done"]',
                            TASK_RESUME_BLOCKER_FINGERPRINT=fingerprint)

    def test_a_blocker_keeps_the_pending_request_and_its_reviewer(self):
        decision = self.blocked_with_request()
        request = self.task()["acceptance_review_request"]
        refuse = "must settle the pending acceptance review"
        for seats in (("Claude", "Gemini"), (NEW, "Gemini"), ("Claude", REVIEWER)):
            with self.subTest(seats=seats):
                self.assert_refused(lambda: self.command("assign", [TASK, *seats]), refuse)
        for status in ("backlog", "todo", "in_progress"):
            with self.subTest(status=status):
                self.assert_refused(lambda: self.command("resume-blocked", [TASK, status, "continue"]), refuse)
        self.assert_refused(self.resume_acceptance, refuse)
        self.assert_refused(lambda: self.as_owner("handoff", [TASK, REVIEWER, "again"], CANDIDATE_SHA=self.candidate,
                                                  CANDIDATE_BRANCH=BRANCH), "already merged")
        self.assert_refused(lambda: self.as_owner("reopen", [TASK, "again"], **decision), "Only a reviewer")
        # A dispatched owner cannot borrow the reviewer's name either.
        self.assert_refused(lambda: self.as_owner("reopen", [TASK, "again"], **{**decision, "AI_NAME": REVIEWER}),
                            "must match the dispatched agent")
        self.assert_refused(lambda: self.command("reopen", [TASK, "again"], REVIEWER), "ACCEPTANCE_REVIEW_SNAPSHOT_JSON")
        self.assert_refused(lambda: self.command("reopen", [TASK, "again"], REVIEWER, **{
            **decision, "ACCEPTANCE_REVIEW_REQUEST_ID": "other"}), "request changed")
        self.assertEqual(self.task()["acceptance_review_request"], request)

    def test_later_pull_request_observations_keep_the_pending_request(self):
        self.blocked_with_request()
        for status in ("blocked", "acceptance"):
            self.edit(status=status)
            before = self.task()
            for observed in ({"CANDIDATE_HEAD_SHA": self.merge}, {"CANDIDATE_CI_STATUS": "closed"},
                             {"CANDIDATE_CI_STATUS": "failure", "CANDIDATE_HEAD_SHA": self.candidate}):
                with self.subTest(status=status, observed=observed):
                    self.assertTrue(self.command("reconcile-candidate", [TASK], **observed).ok)
                    self.assertEqual(self.task(), before)

    def test_a_finished_helper_does_not_release_a_pending_request(self):
        self.blocked_with_request()
        parent = self.task()
        helper = {"id": "HELPER", "title": "Helper", "phase": "test", "owner": "Claude", "reviewer": REVIEWER,
                  "status": "acceptance", "task_class": "unblock", "helper_parent": TASK, "depends_on": [],
                  "artifacts": [], "required_acceptance": ["proof"], "last_update": "2026-12-28T13:00:00Z"}
        self.write(parent, helper, blockers=self.state()["blockers"])
        result = self.command("record-acceptance", ["HELPER", "finished"], "Claude",
                              ACCEPTANCE_EVIDENCE_JSON='{"proof": "docs/x.md"}')
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.state()["tasks"][1]["status"], "done")
        self.assertEqual(self.task(), parent)

    def test_the_reviewer_settles_a_request_while_the_task_is_blocked(self):
        decision = self.blocked_with_request()
        blocked, blockers = self.task(), self.state()["blockers"]
        request_id = decision["ACCEPTANCE_REVIEW_REQUEST_ID"]
        result = self.command("decline-acceptance-review", [TASK, request_id, "No repair"], REVIEWER, **decision)
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.task()["status"], self.task()["acceptance_review_request"]["state"]),
                         ("blocked", "declined"))
        result = self.resume_acceptance()
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.task()["status"], self.task()["merge_sha"]), ("acceptance", self.merge))

        self.write(blocked, blockers=blockers)
        result = self.command("reopen", [TASK, "repair"], REVIEWER, **decision)
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.task()["status"], self.task()["acceptance_review_request"]["state"]),
                         ("in_progress", "reopened"))
        self.assertNotIn("merge_sha", self.task())

    def test_a_blocked_collection_without_a_request_keeps_its_routes(self):
        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
        blocked, blockers = self.task(), self.state()["blockers"]
        self.assertTrue(self.command("assign", [TASK, "Claude", "Gemini"]).ok)
        self.write(blocked, blockers=blockers)
        result = self.resume_acceptance()
        self.assertTrue(result.ok, result.error)
        self.write(blocked, blockers=blockers)
        result = self.command("reopen", [TASK, "repair"], REVIEWER)
        self.assertTrue(result.ok, result.error)

    def test_the_author_cannot_become_the_reviewer_through_seat_changes(self):
        def seat(name, previous, current):
            return {"at": "2026-12-28T13:30:00Z", "by": "Supervisor", "seat": name, "previous": previous,
                    "current": current, "cause": "quota", "candidate_sha": self.candidate}

        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
        blocked, blockers = self.task(), self.state()["blockers"]
        # The same owner change, once with the author as reviewer and once with another agent.
        for reviewer, refused in ((OLD, True), ("Gemini", False)):
            with self.subTest(reviewer=reviewer):
                self.write(blocked, blockers=blockers)
                if refused:
                    self.assert_refused(lambda: self.command("assign", [TASK, "Claude", reviewer]), "cannot review it")
                else:
                    self.assertTrue(self.command("assign", [TASK, "Claude", reviewer]).ok)
                # An earlier release allowed it and did not record the owner either.
                self.write({**{key: value for key, value in self.task().items() if key != "previous_owners"},
                            "owner": "Claude", "reviewer": reviewer, "seat_fallbacks": [
                                seat("owner", OLD, "Claude"), seat("reviewer", REVIEWER, reviewer)]}, blockers=blockers)
                result = self.resume_acceptance()
                self.assertTrue(result.ok, result.error)
                self.assertIs(self.api.transferable_acceptance(self.task()), not refused)
                if refused:
                    self.assert_refused(lambda: self.transfer(reviewer=reviewer), "previous implementation owner")
                else:
                    self.assertTrue(self.transfer(reviewer=reviewer).ok)

    def test_a_blocked_owner_change_keeps_every_former_owner(self):
        def seat(name, previous, current):
            return {"at": self.api.iso_now(), "by": "Supervisor", "seat": name, "previous": previous, "current": current,
                    "cause": "quota", "candidate_sha": self.candidate}

        def assign(owner, reviewer, *moves):
            return self.command("assign", [TASK, owner, reviewer], TASK_METADATA_JSON=json.dumps({"seat_fallbacks": moves}))

        original = self.task()
        for transferred in (True, False):
            with self.subTest(transferred=transferred):
                self.write(original)
                if transferred:
                    self.assertTrue(self.transfer().ok)
                holder = self.task()["owner"]
                self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
                moves = seat("owner", holder, "Claude"), seat("reviewer", REVIEWER, holder)
                # Both seats at once, or one after the other.
                self.assert_refused(lambda: assign("Claude", holder, *moves), "cannot review it")
                self.assertTrue(assign("Claude", REVIEWER, moves[0]).ok)
                former = [OLD, NEW] if transferred else [OLD]
                self.assertEqual(self.task()["previous_owners"], former)
                for name in former:
                    self.assert_refused(lambda: assign("Claude", name, *moves), "cannot review it")
                self.assertTrue(self.resume_acceptance().ok)
                self.assertTrue(self.api.transferable_acceptance(self.task()))
                # An owner who comes back is recorded once, and an independent reviewer can take the seat meanwhile.
                self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
                self.assertTrue(assign(holder, "Gemini", moves[0], seat("owner", "Claude", holder),
                                       seat("reviewer", REVIEWER, "Gemini")).ok)
                self.assertEqual(self.task()["previous_owners"], [*former, "Claude"])
                self.assertTrue(self.resume_acceptance().ok)
                self.assert_refused(lambda: self.transfer(REVIEWER, "Gemini"), "reviewed this candidate")
                result = self.transfer("Codex2", "Gemini")
                self.assertTrue(result.ok, result.error)

    def test_a_former_owner_takes_no_reviewer_seat_under_another_name(self):
        def assign(reviewer):
            moves = [{"at": "2026-12-28T10:01:00Z", "by": "Supervisor", "seat": "reviewer", "previous": REVIEWER,
                      "current": self.api.canonical_agent_name(reviewer), "cause": "quota", "candidate_sha": self.candidate}]
            return self.command("assign", [TASK, "Gemini", reviewer], TASK_METADATA_JSON=json.dumps({"seat_fallbacks": moves}))

        original = self.task()
        for name in ("Claude 2", "claude2 (legacy alias)", "Claude2"):
            with self.subTest(name=name):
                self.write({**original, "previous_owners": [name]})
                self.assertTrue(self.transfer("Gemini").ok)
                self.assertTrue(self.as_owner("blocker", [TASK, "waiting", REVIEWER]).ok)
                for reviewer in ("Claude2", "claude 2"):
                    self.assert_refused(lambda: assign(reviewer), "cannot review it")
                self.assertTrue(assign("Claude").ok)
                self.assertEqual(self.task()["previous_owners"], [name, OLD])
                self.assertTrue(self.resume_acceptance().ok)
                self.assertTrue(self.api.transferable_acceptance(self.task()))

    def test_a_former_owner_takes_no_seat_after_failed_evidence_under_another_name(self):
        for name, former_owner in (("Codex2 (legacy alias)", True), ("codex 2", True), ("Claude 2", False)):
            with self.subTest(name=name):
                state, task, snapshot = test_ai_status.CandidateLifecycleTest()._declined_failed_evidence_task("in_progress")
                task["previous_owners"] = [name]
                env = {"AI_NAME": "Supervisor",
                       "TASK_EXPECTED_OWNER": "Codex", "TASK_EXPECTED_REVIEWER": "Claude", "TASK_HANDOFF_FROM": "Claude",
                       "TASK_HANDOFF_TO": "Gemini", "ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps(snapshot)}
                before = deepcopy(state)
                # A former author is disqualified even before checking the ban on changing seats.
                reason = "previous implementation owner" if former_owner else "original owner and reviewer"
                with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(self.api, "append_log") as log:
                    with self.assertRaisesRegex(SystemExit, reason):
                        self.api.command_reassign(state, [task["id"], "Gemini", "Codex2", "Hand off"])
                    self.assertEqual(state, before)
                    log.assert_not_called()

    def test_an_owner_change_that_only_the_seat_changes_show_counts(self):
        move = {"at": "2026-12-28T13:30:00Z", "by": "Supervisor", "cause": "quota", "candidate_sha": self.candidate}
        self.edit(owner="Claude", reviewer="Gemini", seat_fallbacks=[
            {**move, "seat": "owner", "previous": OLD, "current": "Gemini"},
            {**move, "seat": "owner", "previous": "Gemini", "current": "Claude"},
            {**move, "seat": "reviewer", "previous": REVIEWER, "current": "Gemini"}])
        self.assert_refused(lambda: self.transfer(reviewer="Gemini"), "previous implementation owner")

    def decided_between_two_seat_changes(self, middle="Claude"):
        """Codex approved, ``middle`` settled an acceptance review, and Gemini has the seat now. A second apart each."""
        clock, moves = iter(f"2026-12-30T10:00:{second:02}Z" for second in range(60)), []

        def move(previous, current):
            self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", previous]).ok)
            moves.append({"at": self.api.iso_now(), "by": "Supervisor", "seat": "reviewer", "previous": previous,
                          "current": current, "cause": "quota", "candidate_sha": self.candidate})
            result = self.command("assign", [TASK, self.task()["owner"], current],
                                  TASK_METADATA_JSON=json.dumps({"seat_fallbacks": moves}))
            self.assertTrue(result.ok, result.error)
            result = self.resume_acceptance()
            self.assertTrue(result.ok, result.error)

        with mock.patch.object(self.api, "iso_now", lambda: next(clock)):
            move(REVIEWER, middle)
            decision = self.request_review(self.task()["owner"])
            self.assert_refused(lambda: self.transfer("Gemini", middle), "review request is outstanding")
            result = self.command("decline-acceptance-review", [
                TASK, decision["ACCEPTANCE_REVIEW_REQUEST_ID"], "No repair"], middle, **decision)
            self.assertTrue(result.ok, result.error)
            move(middle, "Gemini")
        return self.task()

    def test_a_decision_stays_valid_after_its_reviewer_left_the_seat(self):
        self.assertTrue(self.transfer().ok)
        task = self.decided_between_two_seat_changes()
        self.assertEqual((task["reviewer"], task["acceptance_review_request"]["resolved_by"]), ("Gemini", "Claude"))
        self.assertTrue(self.api.transferable_acceptance(task))
        # As a previous owner, whoever approved or decided could not have been its independent reviewer.
        for reviewer in (REVIEWER, "Claude"):
            self.assert_refused(lambda: self.transfer(reviewer, "Gemini"), "reviewed this candidate")
        result = self.transfer(OLD, "Gemini")
        self.assertTrue(result.ok, result.error)
        after = self.task()
        for key in ("reviewer", "acceptance_review_request", "seat_fallbacks", "candidate_review_handoff", "worker_outcomes"):
            self.assertEqual(after[key], task[key])
        self.assertTrue(self.api.transferable_acceptance(after))
        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", "Gemini"]).ok)
        self.assert_refused(lambda: self.command("assign", [TASK, "Claude", "Gemini"]), "reviewed this candidate")

    def test_a_decision_needs_the_seat_at_the_time_it_was_made(self):
        self.assertTrue(self.transfer().ok)
        task = self.decided_between_two_seat_changes()
        first, second = task["seat_fallbacks"]
        request = task["acceptance_review_request"]
        early, late = "2026-12-30T09:00:00Z", "2026-12-30T11:00:00Z"
        for name, moves, changes in (
                ("the seat came after the request", [{**first, "at": request["resolved_at"]}, second], {}),
                ("the seat was gone before the decision", [first, {**second, "at": request["requested_at"]}], {}),
                ("the request is older", [first, second], {"requested_at": early}),
                ("both are older", [first, second], {"requested_at": early, "resolved_at": early}),
                ("the decision is later", [first, second], {"resolved_at": late}),
                ("the current reviewer had no seat yet", [first, second], {"reviewer": "Gemini", "resolved_by": "Gemini"}),
                ("the approver had left the seat", [first, second], {"reviewer": REVIEWER, "resolved_by": REVIEWER}),
                ("it never had the seat", [first, second], {"reviewer": "Codex2", "resolved_by": "Codex2"}),
                ("a move is missing", [second], {}), ("the last move is missing", [first], {}),
                ("no move is on record", None, {}), ("the order is wrong", [second, first], {}),
                ("a move is of another candidate", [{**first, "candidate_sha": "d" * 40}, second], {}),
                ("a move is not by Supervisor", [first, {**second, "by": "Claude"}], {}),
                ("a move has no time", [{**first, "at": None}, second], {}),
                ("another person decided", [first, second], {"resolved_by": "Gemini"}),
                ("the decision is of another merge", [first, second], {"merge_sha": "c" * 40}),
                ("it is pending", [first, second], {"state": "pending"})):
            with self.subTest(name=name):
                self.edit(seat_fallbacks=moves, acceptance_review_request={**request, **changes})
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assert_refused(lambda: self.transfer(OLD, "Gemini"), "Cannot transfer acceptance")
        self.edit(seat_fallbacks=[first, second], acceptance_review_request=request)
        self.assertTrue(self.transfer(OLD, "Gemini").ok)

    def test_a_decision_of_an_implementer_does_not_count(self):
        task = self.decided_between_two_seat_changes()
        self.assertTrue(self.api.transferable_acceptance(task))
        for changes in ({"previous_owners": ["Claude"]},
                        {"candidate_review_handoff": {**task["candidate_review_handoff"], "owner": "Claude"}}):
            with self.subTest(changes=changes):
                self.edit(**changes)
                self.assert_refused(lambda: self.transfer(reviewer="Gemini"), "previous implementation owner")
                self.write(task)

    def test_only_a_reviewer_dispatch_can_reopen_a_merged_delivery(self):
        self.assertTrue(self.transfer().ok)
        declined = self.request_review(NEW)
        self.assertTrue(self.command("decline-acceptance-review", [TASK, declined["ACCEPTANCE_REVIEW_REQUEST_ID"], "No repair"],
                                     REVIEWER, **declined).ok)
        settled = self.task()
        plain = {key: value for key, value in settled.items() if key != "acceptance_review_request"}
        reviewed = {"REVIEWED_SHA": self.candidate}
        for name, task in (("acceptance", plain), ("declined", settled), ("blocked", {**plain, "status": "blocked"}),
                           ("done", {**plain, "status": "done"}),
                           ("own delivery", {**{k: v for k, v in plain.items() if k != "owner_transfer_id"}, "owner": OLD})):
            with self.subTest(name=name):
                self.write(task)
                self.assert_refused(lambda: self.as_owner("reopen", [TASK, "again"], AI_NAME=REVIEWER, **reviewed),
                                    "must match the dispatched agent")
                self.assert_refused(lambda: self.as_owner("reopen", [TASK, "again"], **reviewed), "Only a reviewer dispatch")
                as_reviewer = {"ORCH_DISPATCH_ROLE": "reviewer", "ORCH_DISPATCH_CANDIDATE_SHA": self.candidate}
                self.assert_refused(lambda: self.as_worker(REVIEWER, "reopen", [TASK, "again"], AI_NAME=NEW, **as_reviewer),
                                    "must match the dispatched agent")
                result = self.as_worker(REVIEWER, "reopen", [TASK, "repair"], **as_reviewer, **reviewed)
                self.assertTrue(result.ok, result.error)
                self.assertEqual(self.task()["status"], "in_progress")
        # Development keeps its own way back.
        self.write({**{k: v for k, v in plain.items() if k not in ("merge_sha", "owner_transfer_id")}, "status": "review"})
        result = self.as_owner("reopen", [TASK, "repair"])
        self.assertTrue(result.ok, result.error)

    def test_the_lease_of_the_new_owner_cannot_reopen_in_the_reviewers_name(self):
        self.assertTrue(self.transfer().ok)
        self.dispatch(NEW)
        self.adopt_dispatcher()
        (run_id, worker), = json.loads(self.runtime.read_text())["workers"].items()
        self.assertEqual((worker["agent_id"], worker["mode"]), (NEW.lower(), "file_inbox"))
        run, board, log = self.shell(), self.path.read_bytes(), self.log_bytes()
        lease = {"ORCH_RUN_ID": run_id, "ORCH_DISPATCH_LEASE_ID": worker.get("reservation_id") or run_id,
                 "ORCH_DISPATCH_ROLE": "owner", "ORCH_DISPATCH_AGENT": NEW, "ORCH_DISPATCH_TASK_ID": TASK,
                 "ORCH_DISPATCH_CANDIDATE_GENERATION": "generation-1", "REVIEWED_SHA": self.candidate}
        for actor, error in ((NEW, "Only a reviewer dispatch"), (REVIEWER, "must match the dispatched agent")):
            with self.subTest(actor=actor):
                result = run("reopen", TASK, "again", AI_NAME=actor, **lease)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(error, result.stderr)
                self.assertEqual((self.path.read_bytes(), self.log_bytes()), (board, log))
        result = run("progress", TASK, "Collecting", AI_NAME=NEW, **lease)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_long_collection_keeps_its_independent_approval(self):
        self.assertTrue(self.transfer().ok)
        for number in range(31):
            self.assertTrue(self.as_owner("progress", [TASK, f"testing {number}"]).ok)
        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
        for number in range(3):
            self.assertTrue(self.as_owner("progress", [TASK, f"waiting {number}"]).ok)
        self.assertEqual(self.task()["status"], "blocked")
        self.assertEqual((len(self.task()["worker_outcomes"]), current_approval_id(self.task())), (32, "codex-1"))
        result = self.resume_acceptance()
        self.assertTrue(result.ok, result.error)
        result = self.transfer("Claude")
        self.assertTrue(result.ok, result.error)

    def test_a_long_collection_keeps_the_approval_of_an_earlier_reviewer(self):
        self.edit(reviewer="Claude", seat_fallbacks=[{
            "at": "2026-12-28T13:00:00Z", "by": "Supervisor", "seat": "reviewer", "previous": REVIEWER,
            "current": "Claude", "cause": "quota", "candidate_sha": self.candidate}])
        self.assertTrue(self.transfer(reviewer="Claude").ok)
        # An approval of an earlier candidate proves nothing here and does not have to stay.
        outcomes = self.task()["worker_outcomes"]
        self.edit(worker_outcomes={"earlier": {**outcomes["codex-1"], "candidate_generation": "generation-0"}, **outcomes})
        for number in range(32):
            self.assertTrue(self.as_owner("progress", [TASK, f"testing {number}"]).ok)
        outcomes = self.task()["worker_outcomes"]
        self.assertEqual((len(outcomes), "codex-1" in outcomes, "earlier" in outcomes), (32, True, False))
        result = self.transfer("Gemini", "Claude")
        self.assertTrue(result.ok, result.error)

    def fixed_facts(self):
        return {key: value for key, value in self.task().items() if key.startswith(("candidate_", "ci_", "full_check_")) or key in (
            "reviewer", "reviewed_sha", "merge_sha", "owner_transfer_id", "acceptance", "required_acceptance",
            "acceptance_evidence", "write_scopes")}

    def test_no_route_reopens_a_transferred_collection_from_the_shell(self):
        run = self.shell()
        binding = {"TASK_EXPECTED_OWNER": OLD, "TASK_EXPECTED_REVIEWER": REVIEWER,
                   "TASK_CLAIM_SNAPSHOT": run("show", TASK, "--claim-snapshot").stdout.strip()}
        candidate = {"CANDIDATE_SHA": self.candidate, "CANDIDATE_BRANCH": BRANCH}

        def accept(*args, **env):
            result = run(*args, **env)
            self.assertEqual(result.returncode, 0, result.stderr)

        def refuse(error, *args, **env):
            board, log = self.path.read_bytes(), self.log_bytes()
            result = run(*args, **env)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn(error, result.stderr)
            self.assertEqual((self.path.read_bytes(), self.log_bytes()), (board, log))

        accept("reassign", TASK, NEW, REVIEWER, MESSAGE, **binding)
        facts = self.fixed_facts()
        accept("blocker", TASK, "Waiting", REVIEWER, AI_NAME=NEW)
        for status in ("backlog", "todo", "in_progress"):
            refuse("transferred acceptance collection", "resume-blocked", TASK, status, "continue")
        refuse("already merged", "handoff", TASK, REVIEWER, "again", AI_NAME=NEW, **candidate)
        refuse("Cannot start", "start", TASK, "again", AI_NAME=NEW)
        refuse("Only the reviewer", "reopen", TASK, "again", AI_NAME=NEW)
        accept("progress", TASK, "Still waiting", AI_NAME=NEW)
        self.assertEqual((self.fixed_facts(), self.task()["status"]), (facts, "blocked"))

        state, task = self.state(), self.task()
        accept("resume-blocked", TASK, "acceptance", "continue",
               TASK_RESUME_BASIS=self.api.MERGED_RUNTIME_ACCEPTANCE_READY,
               TASK_RESUME_ACCEPTANCE_IDENTITY_JSON=json.dumps(self.api.merged_acceptance_resume_identity(task)),
               TASK_RESUME_DEPENDS_ON_JSON="[]", TASK_RESUME_DEPENDENCY_DONE_STATUSES='["done"]',
               TASK_RESUME_BLOCKER_FINGERPRINT=self.api.open_blocker_fingerprint(state["blockers"], TASK)[0])
        accept("progress", TASK, "Collecting", AI_NAME=NEW)
        self.assertEqual((self.fixed_facts(), self.task()["status"]), (facts, "acceptance"))
        refuse("already merged", "handoff", TASK, REVIEWER, "again", AI_NAME=NEW, **candidate)

    def test_a_transferred_collection_only_ends_with_its_evidence_or_its_reviewer(self):
        self.assertTrue(self.transfer().ok)
        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
        facts, blocked, blockers = self.fixed_facts(), self.task(), self.state()["blockers"]
        for status in ("backlog", "todo", "in_progress"):
            self.assert_refused(lambda: self.command("resume-blocked", [TASK, status, "continue"]), "transferred")
        # Even if something else changed the status, the owner cannot start over.
        for status in ("todo", "in_progress", "integrating"):
            with self.subTest(status=status):
                self.write({**blocked, "status": status})
                self.assert_refused(lambda: self.as_owner("handoff", [TASK, REVIEWER, "again"], CANDIDATE_SHA=self.candidate,
                                                          CANDIDATE_BRANCH=BRANCH), "already merged")
                self.assert_refused(lambda: self.as_owner("start", [TASK, "again"]), "Cannot start")
                self.assert_refused(lambda: self.as_owner("reopen", [TASK, "again"]), "Only a reviewer")
                self.assertTrue(self.as_owner("progress", [TASK, "again"]).ok)
                self.assertEqual(self.fixed_facts(), facts)
        self.write(blocked, blockers=blockers)
        result = self.resume_acceptance()
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.fixed_facts(), self.task()["status"]), (facts, "acceptance"))
        self.write(blocked, blockers=blockers)
        result = self.command("reopen", [TASK, "repair"], REVIEWER)
        self.assertTrue(result.ok, result.error)
        task = self.task()
        self.assertEqual((task["status"], task["owner"], task["execution_branch"]), ("in_progress", NEW, BRANCH))
        self.assertFalse({"merge_sha", "owner_transfer_id"} & task.keys())

    def test_a_finished_helper_leaves_a_transferred_collection_blocked(self):
        self.assertTrue(self.transfer().ok)
        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
        parent, blockers = self.task(), self.state()["blockers"]
        helper = {"id": "HELPER", "title": "Helper", "phase": "test", "owner": "Claude", "reviewer": REVIEWER,
                  "status": "acceptance", "task_class": "unblock", "helper_parent": TASK, "depends_on": [],
                  "artifacts": [], "required_acceptance": ["proof"], "last_update": "2026-12-28T13:00:00Z"}

        def finish(**env):
            self.write(parent, helper, blockers=blockers)
            result = self.command("record-acceptance", ["HELPER", "finished"], "Claude",
                                  ACCEPTANCE_EVIDENCE_JSON='{"proof": "docs/x.md"}', **env)
            self.assertTrue(result.ok, result.error)
            self.assertEqual(self.state()["tasks"][1]["status"], "done")

        for status in ("backlog", "todo", "in_progress"):
            with self.subTest(status=status):
                finish(PARENT_STATUS=status)
                self.assertEqual(self.task(), parent)
        self.assertTrue(self.as_owner("progress", [TASK, "again"]).ok)
        self.assertEqual((self.task()["status"], self.task()["merge_sha"]), ("blocked", self.merge))
        self.assertTrue(self.resume_acceptance().ok)
        # What it still waits for can be recorded. An ordinary parent goes on as before.
        finish(PARENT_STATUS="blocked", PARENT_NEXT="Wait for the host", PARENT_WAITING_FOR=REVIEWER)
        self.assertEqual((self.task()["status"], self.task()["next"], self.task()["merge_sha"]),
                         ("blocked", "Wait for the host", self.merge))
        parent = {key: value for key, value in parent.items() if key != "owner_transfer_id"}
        finish()
        self.assertEqual(self.task()["status"], "todo")

    def test_later_pull_request_observations_keep_a_transferred_collection(self):
        self.assertTrue(self.transfer().ok)
        for status in ("acceptance", "blocked"):
            self.edit(status=status)
            before = self.path.read_bytes(), self.log_bytes()
            for observed in ({"CANDIDATE_HEAD_SHA": self.merge}, {"CANDIDATE_CI_STATUS": "closed"},
                             {"CANDIDATE_CI_STATUS": "failure", "CANDIDATE_HEAD_SHA": self.candidate},
                             {"MERGE_SHA": self.git("rev-parse", "dev^")}):
                with self.subTest(status=status, observed=observed):
                    task = self.task()
                    self.assertTrue(self.command("reconcile-candidate", [TASK], **observed).ok)
                    self.assertEqual((self.task(), self.log_bytes()), (task, before[1]))

    def test_assign_cannot_rewrite_a_transferred_collection(self):
        self.assertTrue(self.transfer().ok)
        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", REVIEWER]).ok)
        for metadata in ({"status": "in_progress"}, {"merge_sha": None}, {"acceptance_evidence": {}},
                         {"required_acceptance": ["cards"]}, {"owner_transfer_id": None}, {"candidate_branch": "other"},
                         {"acceptance": []}):
            with self.subTest(metadata=metadata):
                self.assert_refused(lambda: self.command(
                    "assign", [TASK, NEW, REVIEWER], TASK_METADATA_JSON=json.dumps(metadata)), "assign cannot change")
        # What the task has to show is written in the text as well.
        for given in ({"TASK_ACCEPTANCE": ""}, {"TASK_ACCEPTANCE": "Two cards"}, {"TASK_REQUIRED_ACCEPTANCE": "cards"}):
            with self.subTest(given=given):
                self.assert_refused(lambda: self.command("assign", [TASK, "Claude", "Gemini"], **given), "assign cannot change")
        self.assert_refused(lambda: self.command("assign", [TASK, "Claude", OLD]), "cannot review it")
        # An independent seat and other metadata can still be changed.
        facts = {**self.fixed_facts(), "reviewer": "Gemini"}
        result = self.command("assign", [TASK, "Claude", "Gemini"], TASK_METADATA_JSON='{"priority": "P1"}',
                              TASK_ACCEPTANCE="Three real cards")
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.fixed_facts(), self.task()["priority"]), (facts, "P1"))

    def test_assign_cannot_make_the_approver_a_collector(self):
        self.edit(reviewer="Claude", seat_fallbacks=[{
            "at": "2026-12-28T13:00:00Z", "by": "Supervisor", "seat": "reviewer", "previous": REVIEWER,
            "current": "Claude", "cause": "quota", "candidate_sha": self.candidate}])
        self.assertTrue(self.transfer(reviewer="Claude").ok)
        self.assertTrue(self.as_owner("blocker", [TASK, "Waiting", "Claude"]).ok)
        self.assert_refused(lambda: self.command("assign", [TASK, REVIEWER, "Claude"]), "reviewed this candidate")
        result = self.command("assign", [TASK, "Gemini", "Claude"])
        self.assertTrue(result.ok, result.error)

    def test_the_last_evidence_waits_for_a_pending_review(self):
        self.assertTrue(self.transfer().ok)
        decision = self.request_review(NEW)
        request = self.task()["acceptance_review_request"]
        evidence = {"ACCEPTANCE_EVIDENCE_JSON": json.dumps({"operational_acceptance_sha": self.merge})}
        for record in (lambda: self.as_owner("record-acceptance", [TASK, "collected"], **evidence),
                       lambda: self.command("record-acceptance", [TASK, "collected"], **evidence),
                       lambda: self.command("record-acceptance", [TASK, "collected"], REVIEWER, **evidence)):
            self.assert_refused(record, "must settle the pending acceptance review")
        # Evidence that does not end the task can still be collected.
        self.assertTrue(self.as_owner("record-acceptance", [TASK, "cards"],
                                      ACCEPTANCE_EVIDENCE_JSON='{"cards": "docs/new-cards.md"}').ok)
        self.assertEqual((self.task()["status"], self.task()["acceptance_review_request"]), ("acceptance", request))
        result = self.command("decline-acceptance-review", [TASK, request["request_id"], "No repair"], REVIEWER, **decision)
        self.assertTrue(result.ok, result.error)
        self.assertTrue(self.as_owner("record-acceptance", [TASK, "collected"], **evidence).ok)
        self.assertEqual((self.task()["status"], self.task()["acceptance_review_request"]["state"]), ("done", "declined"))
        # The reviewer keeps the right to reopen a finished task.
        self.assertTrue(self.command("reopen", [TASK, "repair"], REVIEWER).ok)

    def test_the_last_evidence_waits_for_a_review_in_the_shell(self):
        run = self.shell()
        binding = {"TASK_EXPECTED_OWNER": OLD, "TASK_EXPECTED_REVIEWER": REVIEWER,
                   "TASK_CLAIM_SNAPSHOT": run("show", TASK, "--claim-snapshot").stdout.strip()}
        self.assertEqual(run("reassign", TASK, NEW, REVIEWER, MESSAGE, **binding).returncode, 0)
        decision = {"ACCEPTANCE_REVIEW_SNAPSHOT_JSON": json.dumps(self.api.review_request_snapshot(self.task(), None))}
        self.assertEqual(run("request-acceptance-review", TASK, "check", "docs/x.md", AI_NAME=NEW, **decision).returncode, 0)
        request_id = self.task()["acceptance_review_request"]["request_id"]
        evidence = {"ACCEPTANCE_EVIDENCE_JSON": json.dumps({"operational_acceptance_sha": self.merge})}
        board, log = self.path.read_bytes(), self.log_bytes()
        result = run("record-acceptance", TASK, "collected", AI_NAME=NEW, **evidence)
        self.assertEqual(result.returncode, 1)
        self.assertIn("must settle the pending acceptance review", result.stderr)
        self.assertEqual((self.path.read_bytes(), self.log_bytes()), (board, log))
        self.assertEqual(run("decline-acceptance-review", TASK, request_id, "No repair", AI_NAME=REVIEWER, **decision).returncode, 0)
        self.assertEqual(run("record-acceptance", TASK, "collected", AI_NAME=NEW, **evidence).returncode, 0)
        self.assertEqual(self.task()["status"], "done")

    def test_reviewer_reopen_restores_development(self):
        self.assertTrue(self.transfer().ok)
        decision = self.request_review(NEW)
        self.assertTrue(self.command("reopen", [TASK, "repair"], REVIEWER, **decision).ok)
        self.assertTrue(self.as_owner("start", [TASK, "repairing"]).ok)
        repaired = self.commit("repair", self.worktree)
        result = self.as_owner("handoff", [TASK, REVIEWER, "repaired"], CANDIDATE_SHA=repaired, CANDIDATE_BRANCH=BRANCH)
        self.assertTrue(result.ok, result.error)
        task = self.task()
        self.assertEqual((task["status"], task["owner"], task["candidate_sha"], task["execution_branch"]),
                         ("review", NEW, repaired, BRANCH))


class RefusalTests(AcceptanceCollectionBoard):
    def test_every_binding_is_required_and_current(self):
        for name in self.binding():
            with self.subTest(missing=name):
                binding = self.binding()
                del binding[name]
                self.assert_refused(lambda: self.command(
                    "reassign", [TASK, NEW, REVIEWER, MESSAGE], **binding), name)
        self.assert_refused(lambda: self.transfer(TASK_CLAIM_SNAPSHOT=""), "changed after")
        stale = self.binding()
        self.assertTrue(self.command("note", [TASK, "New instructions"], OLD).ok)
        self.assert_refused(lambda: self.transfer(**stale), "changed after")
        self.assertTrue(self.transfer().ok)
        self.assertEqual(self.task()["next"], "New instructions")

    def test_only_the_supervisor_moves_only_the_owner(self):
        self.assert_refused(lambda: self.transfer(actor=OLD), "Only Supervisor")
        with self.lease(OLD) as run:
            self.assert_refused(lambda: self.transfer(**run), "Only Supervisor")
        self.assert_refused(lambda: self.transfer(reviewer="Claude"), "Owner reassignment is not allowed")
        self.assert_refused(lambda: self.transfer(OLD, "Claude"), "Reviewer reassignment is not allowed")
        self.assert_refused(lambda: self.transfer(REVIEWER), "Reviewer cannot equal owner")
        self.assert_refused(lambda: self.transfer(OLD), "already owns it")
        for name in ("TASK_REASSIGN_REOPEN", "TASK_EVIDENCE_REF", "TASK_HANDOFF_FROM", "TASK_HANDOFF_TO",
                     "ACCEPTANCE_REVIEW_SNAPSHOT_JSON"):
            with self.subTest(name=name):
                self.assert_refused(lambda: self.transfer(**{name: "1"}), name)

    def test_delivery_evidence_must_be_complete(self):
        other = "c" * 40
        cases = {
            "reviewed_sha": other, "ci_sha": other, "ci_status": "queued", "full_check_status": "running",
            "merge_sha": "b" * 40, "candidate_branch": "other", "candidate_generation": "generation-2",
            "mutates_canonical": False, "previous_owners": [REVIEWER.lower()],
            "acceptance_evidence": {"operational_acceptance_sha": self.merge, "cards": "docs/cards.md"},
            "required_acceptance": [],
        }
        original = self.task()
        for name, value in cases.items():
            with self.subTest(name=name):
                self.write({**original, name: value})
                # Only Git can disprove a well-formed merge SHA.
                self.assertIs(self.api.transferable_acceptance(self.task()), name == "merge_sha")
                self.assert_refused(self.transfer, "not verified" if name == "merge_sha" else "Cannot transfer")
        for checks in ({"quick_check_status": "not_run", "full_check_status": "success"}, {"full_check_status": "success"}):
            self.write({**original, **checks})
            self.assertIs(self.api.transferable_acceptance(self.task()), True)
        for value in (None, [], "row", {}):
            self.assertIs(self.api.transferable_acceptance(value), False)
            self.assertIsNone(self.api.claim_snapshot(value))

    def test_recorded_evidence_must_name_the_merge(self):
        original = self.task()
        for evidence in ({"operational_acceptance_sha": self.candidate}, {"operational_acceptance_sha": ""},
                         {"dev_deploy_sha": self.candidate}, {"dev_deploy_sha": "c" * 40, "operational_acceptance_sha": self.merge}):
            with self.subTest(evidence=evidence):
                self.write({**original, "acceptance_evidence": evidence})
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assert_refused(self.transfer, "does not match its merge")
        self.write({**original, "acceptance_evidence": {"operational_acceptance_sha": self.merge}})
        self.assertIs(self.api.transferable_acceptance(self.task()), True)
        self.assertTrue(self.transfer().ok)
        self.assertTrue(self.as_worker(NEW, "record-acceptance", [TASK, "cards"],
                                       ACCEPTANCE_EVIDENCE_JSON='{"cards": "docs/cards.md"}').ok)
        self.assertEqual(self.task()["status"], "done")

    def test_split_checks_need_a_recorded_full_check(self):
        original = self.task()
        for checks in ({"quick_check_status": "success", "quick_check_run_url": "https://example.invalid/1"},
                       {"quick_check_status": "success", "full_check_status": "cancelled"},
                       {"full_check_run_url": "https://example.invalid/1"}):
            with self.subTest(checks=checks):
                self.write({**original, **checks})
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assert_refused(self.transfer, "full check")

    def test_approval_must_be_of_this_generation_by_the_independent_reviewer(self):
        original = self.task()
        approval = original["worker_outcomes"]["codex-1"]
        for change in ({"candidate_generation": "generation-0"}, {"agent": OLD}, {"role": "owner"},
                       {"candidate_sha": "c" * 40}, {"command": "reopen"}, None):
            with self.subTest(change=change):
                outcomes = {} if change is None else {"codex-1": {**approval, **change}}
                self.write({**original, "worker_outcomes": outcomes})
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assert_refused(self.transfer, "no approval by its independent reviewer")

    def test_trunk_commit_must_be_the_merge_of_this_candidate(self):
        original = self.task()
        later = self.commit("later")
        self.git("commit", "-q", "--allow-empty", "-m", "empty")
        empty = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", "dev")
        for name, sha in {"base": f"{self.merge}^", "later": later, "empty": empty}.items():
            with self.subTest(name=name):
                self.write({**original, "merge_sha": self.git("rev-parse", sha)})
                self.assert_refused(self.transfer, "is not the merge of candidate")
        # The recorded merge stays valid while the trunk moves on.
        self.write(original)
        self.assertTrue(self.transfer().ok)

    def test_branch_the_dispatcher_cannot_continue(self):
        for branch in ("bad..name", "-option", "has space", "$(id)"):
            with self.subTest(branch=branch):
                self.edit(execution_branch=branch)
                self.assert_refused(self.transfer, "cannot be continued")

    def test_eligibility_still_limits_the_new_owner(self):
        for allowed in ([OLD, REVIEWER], {"owner": [OLD], "reviewer": [REVIEWER]}):
            with self.subTest(allowed=allowed):
                self.edit(eligible_agents=allowed)
                self.assert_refused(self.transfer, "outside task eligibility")
        self.edit(eligible_agents={"owner": [OLD, NEW], "reviewer": [REVIEWER]})
        self.assertTrue(self.transfer().ok)

    def test_outstanding_review_request_survives(self):
        snapshot = json.dumps(self.api.review_request_snapshot(self.task(), None))
        self.assertTrue(self.command("request-acceptance-review", [TASK, "check", "docs/x.md"], OLD,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        request = self.task()["acceptance_review_request"]
        self.assert_refused(self.transfer, "review request is outstanding")
        self.assert_refused(lambda: self.transfer(NEW, "Claude"), "is not allowed")
        self.assertEqual(self.task()["acceptance_review_request"], request)
        self.assertTrue(self.command("decline-acceptance-review", [TASK, request["request_id"], "No repair"], REVIEWER,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        settled = self.task()["acceptance_review_request"]
        # With no pending request left, changing the reviewer in acceptance is still refused.
        self.assert_refused(lambda: self.transfer(OLD, "Claude"), "Reviewer reassignment is not allowed")
        self.assertTrue(self.transfer().ok)
        self.assertEqual(self.task()["acceptance_review_request"], settled)

    def test_malformed_review_request_is_not_ignored(self):
        for request in ("pending", {}, {"state": "unknown"}, {"kind": "failed_evidence", "state": "declined"},
                        {"state": "declined"}, {"state": "reopened"}):
            with self.subTest(request=request):
                self.edit(acceptance_review_request=request)
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assertFalse(self.transfer().ok)
                self.assertEqual((self.task()["owner"], self.task()["acceptance_review_request"]), (OLD, request))

    def test_settled_request_needs_the_whole_decision(self):
        snapshot = json.dumps(self.api.review_request_snapshot(self.task(), None))
        self.assertTrue(self.command("request-acceptance-review", [TASK, "check", "docs/x.md"], OLD,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        request_id = self.task()["acceptance_review_request"]["request_id"]
        self.assertTrue(self.command("decline-acceptance-review", [TASK, request_id, "No repair"], REVIEWER,
                                     ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot).ok)
        decided = self.task()["acceptance_review_request"]
        cases = [{key: None} for key in decided if key != "state"]
        cases += [{"resolved_by": OLD}, {"reviewer": OLD, "resolved_by": OLD}, {"task_id": "OTHER"},
                  {"resolved_at": "yesterday"}, {"resolved_at": "2020-01-01T00:00:00Z"},
                  {"candidate_generation": "generation-0"}, {"merge_sha": "c" * 40}]
        for change in cases:
            with self.subTest(change=change):
                self.edit(acceptance_review_request={
                    key: value for key, value in {**decided, **change}.items() if value is not None})
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assert_refused(self.transfer, "no complete decision")
        # A decision about an earlier delivery of this task stays in the record.
        self.edit(acceptance_review_request={
            **decided, "candidate_sha": "d" * 40, "reviewed_sha": "d" * 40, "merge_sha": "e" * 40,
            "candidate_generation": "generation-0"})
        self.assertTrue(self.transfer().ok)

    def test_human_holds_and_open_blockers(self):
        original = self.task()
        for name in ("manual_hold", "human_hold", "operator_hold", "operator_pause", "paused", "external_gate",
                     "non_dispatchable", "dispatch_hold_reason", "pending_approval", "requires_human_approval", "waiting_for",
                     "human_gate", "human_required_roles", "credential_gate", "credentials_gate", "production_gate",
                     "deployment_gate", "external_data_gate"):
            with self.subTest(name=name):
                self.write({**original, name: REVIEWER})
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assert_refused(self.transfer, name)
        for tracks in ({"hosted": {"status": "external_wait"}}, {"hosted": "external_wait"}, ["hosted"]):
            with self.subTest(tracks=tracks):
                self.write({**original, "completion_tracks": tracks})
                self.assertIs(self.api.transferable_acceptance(self.task()), False)
                self.assert_refused(self.transfer, "completion_tracks")
        self.write({**original, "completion_tracks": {"hosted": {"status": "done"}, "local": {}}})
        self.assertIs(self.api.transferable_acceptance(self.task()), True)
        self.write({**original, "gate_status": "pending_human"})
        self.assertIs(self.api.transferable_acceptance(self.task()), False)
        self.assert_refused(self.transfer, "gate_status")
        self.write(original, blockers=[{"task_id": TASK, "owner": OLD, "waiting_for": REVIEWER, "status": "open",
                                        "message": "wait", "created_at": "2026-12-28T13:00:00Z"}])
        self.assert_refused(self.transfer, "open blocker")
        self.write(original, blockers=[{"task_id": TASK, "owner": OLD, "waiting_for": REVIEWER, "status": "resolved",
                                        "message": "wait", "created_at": "2026-12-28T13:00:00Z"}])
        self.assertTrue(self.transfer().ok)

    def test_live_worker_pause_and_approval(self):
        runtime = self.set_runtime
        for status in sorted(ACTIVE_WORKER_STATUSES):
            with self.subTest(status=status):
                runtime(workers={"w": {"task_id": TASK, "status": status}})
                self.assert_refused(self.transfer, "active worker lease")
        for worker in ({"task_id": TASK}, {"status": "running"}, *(
                {"task_id": TASK, "status": status} for status in ("starting", "queued", "", None, 1, "surprise"))):
            with self.subTest(worker=worker):
                runtime(workers={"w": worker})
                self.assert_refused(self.transfer, "Cannot")
        for pause in (1, {}, None):
            with self.subTest(pause=pause):
                runtime(dispatch_pauses=[pause])
                self.assert_refused(self.transfer, "Cannot verify")
        runtime(dispatch_pauses=[{"task_id": TASK}])
        self.assert_refused(self.transfer, "dispatch pause")
        runtime(workers={"w": {"task_id": TASK, "status": "completed"},
                         **{status: {"task_id": TASK, "status": status} for status in TERMINAL_WORKER_STATUSES}, "x": {"task_id": "OTHER", "status": "running"}},
                dispatch_pauses=[{"task_id": "OTHER"}])
        for item in ({"task_id": TASK}, {"worker_run_id": "w"}, {"worker_run_id": "gone"}):
            with self.subTest(item=item):
                self.approvals.write_text(json.dumps({"pending": [item]}))
                self.assert_refused(self.transfer, "pending approval")
        # Whatever is in this list can still be decided, no matter what the entry says about itself.
        for item in ({"task_id": TASK, "decision": "allow"}, {"task_id": TASK, "status": "approved"}):
            with self.subTest(item=item):
                self.approvals.write_text(json.dumps({"pending": [item]}))
                self.assert_refused(self.transfer, "pending approval")
        self.approvals.write_text(json.dumps({"pending": [{"task_id": "OTHER"}], "history": [{"task_id": TASK}]}))
        self.assertTrue(self.transfer().ok)

    def test_an_approval_of_a_run_that_left_the_state_file(self):
        def pending(**item):
            self.approvals.write_text(json.dumps({"pending": [item]}))

        # Its receipt still tells whose card the run had.
        outcomes = self.task()["worker_outcomes"]
        self.edit(worker_outcomes={**outcomes, "gone": {
            "outcome": "blocked", "command": "blocker", "agent": OLD, "role": "owner", "lease_id": "lease-gone"}})
        for run_id in ("gone", "lease-gone", " gone "):
            with self.subTest(run_id=run_id):
                pending(task_id="OTHER", worker_run_id=run_id)
                self.assert_refused(self.transfer, "pending approval")
        # Without one, the card named in the entry counts, unless a run is known to be lost.
        pending(task_id="OTHER", worker_run_id="unknown")
        for ended in ({"ended_runs": [runtime_repo._run_mark("unknown")]}, {}):
            with self.subTest(ended=ended):
                self.set_runtime(maintenance={"pruned_worker_evidence": {}, **ended})
                self.assert_refused(self.transfer, "pending approval")
        # A pause outlives its run and names its own task.
        self.approvals.write_text(json.dumps({"pending": []}))
        self.set_runtime(dispatch_pauses=[{"task_id": "OTHER", "worker_run_id": "unknown"}], maintenance={})
        result = self.transfer()
        self.assertTrue(result.ok, result.error)
        self.edit(owner=OLD, previous_owners=None)
        self.set_runtime()
        pending(task_id="OTHER", worker_run_id="unknown")
        result = self.transfer()
        self.assertTrue(result.ok, result.error)

    def test_the_receipt_of_a_run_counts_beside_its_record(self):
        other = {"run_id": "w", "task_id": "OTHER", "agent_id": OLD.lower(), "status": "running"}
        receipt = {"outcome": "progress", "command": "progress", "agent": OLD, "role": "owner", "lease_id": "lease-one"}
        self.edit(worker_outcomes={**self.task()["worker_outcomes"], "w": receipt})
        for worker in (other, {**other, "run_id": "lease-one"}, {**other, "run_id": "x", "reservation_id": "w"},
                       {**other, "status": "completed", "pid": os.getpid()}):
            with self.subTest(worker=worker):
                workers = {worker["run_id"]: worker}
                self.set_runtime(workers=workers)
                self.assert_refused(self.transfer, "Cannot transfer acceptance")
                self.set_runtime()
                with self.before_save(lambda: self.set_runtime(workers=workers)):
                    self.assert_refused(self.transfer, "Cannot transfer acceptance")
        # A run that looks after the board leaves receipts on tasks that it does not have.
        self.edit(worker_outcomes={**self.task()["worker_outcomes"], "w": {**receipt, "role": ""}})
        self.set_runtime(workers={"w": {"run_id": "w", "task_id": None, "status": "running", "role": "chair",
                                        "request_snapshot": self.request_of(None, control_role="chair")}})
        result = self.transfer()
        self.assertTrue(result.ok, result.error)

    def test_the_run_that_looks_after_the_board_does_not_hold_the_task(self):
        """The Supervisor's own chair run is usually the one that asks for the transfer."""
        chair = {"task_id": None, "status": "running", "role": "chair",
                 "request_snapshot": self.request_of(None, control_role="chair")}
        for change in ({"task_id": TASK}, {"request_snapshot": self.request_of(None, task={"id": TASK})},
                       {"request_snapshot": self.request_of(None, control_role="chair", dispatch_role="owner")},
                       {"request_snapshot": self.request_of(None, task={"write_scopes": ["docs/"], "mutates_canonical": True})}):
            with self.subTest(change=change):
                self.set_runtime(workers={"w": {**chair, **change}})
                self.assert_refused(self.transfer, "Cannot")
        self.set_runtime(workers={"w": chair})
        result = self.transfer()
        self.assertTrue(result.ok, result.error)

    def test_a_terminal_status_does_not_end_a_delivery_or_its_process(self):
        done = {"task_id": TASK, "status": "superseded"}
        result = self.root.parent / "result.json"
        result.write_text(json.dumps({"outcome": "blocked", "summary": "Edge host is offline"}))
        refused = {
            "no recorded end": ({"mode": "file_inbox"}, {"payload_path": "inbox/w.md"}, {"delivery_phase": "delivering"},
                                {"delivery_phase": "outstanding"}, {"given_up": True}),
            "may still run": ({"pid": os.getpid()}, {"stopped_pid": os.getpid()}, {"pid": "unknown"}),
            "result is not recorded": ({"result_path": str(result)}, {"result_path": str(result) + ".gone"}),
        }
        for place in ("workers", "pruned"):
            self.edit(owner=OLD, previous_owners=None)

            def on_file(worker):
                self.set_runtime(**({"workers": {"w": worker}} if place == "workers" else {
                    "maintenance": {"pruned_worker_evidence": {"w": worker}}}))

            for error, cases in refused.items():
                for fields in cases:
                    with self.subTest(place=place, fields=fields):
                        on_file({**done, **fields})
                        self.assert_refused(self.transfer, error)
                        on_file({**done, **fields, "task_id": None})
                        self.assert_refused(self.transfer, "Cannot verify")
                        self.approvals.write_text(json.dumps({"pending": [{"worker_run_id": "w"}]}))
                        on_file(done)
                        self.assert_refused(self.transfer, "pending approval")
                        self.approvals.write_text(json.dumps({"pending": []}))
            for fields in ({}, {"pid": 2 ** 22 + 1}, {"mode": "file_inbox", "settled_by_run_id": "w"},
                           {"mode": "file_inbox", "task_id": "OTHER"}):
                with self.subTest(place=place, fields=fields):
                    self.edit(owner=OLD, previous_owners=None)
                    on_file({**done, **fields})
                    transferred = self.transfer()
                    self.assertTrue(transferred.ok, transferred.error)

    def test_a_delivered_inbox_holds_the_task_until_its_own_receipt(self):
        self.dispatch(OLD)
        self.adopt_dispatcher()
        with mock.patch.dict(os.environ, {"ORCH_STATUS_ROOT": str(self.root), "ORCH_CANONICAL_ROOT": str(self.root)}):
            self.assert_refused(self.transfer, "active worker lease")
            state = runtime_repo.load_runtime_state(self.config)
            (run_id, worker), = state["workers"].items()
            runtime_repo.mark_delivery_unsettled(worker)
            worker["status"] = "superseded"
            runtime_repo.save_runtime_state(self.config, state)
            self.assert_refused(self.transfer, "no recorded end")
            # Loading drops the finished worker and keeps its evidence.
            runtime_repo.save_runtime_state(self.config, runtime_repo.load_runtime_state(self.config))
            saved = json.loads(self.runtime.read_text())
            self.assertEqual((list(saved["workers"]), list(saved["maintenance"]["pruned_worker_evidence"])), ([], [run_id]))
            self.assert_refused(self.transfer, "no recorded end")

            # Another run of the same owner says nothing about this delivery.
            receipt = {"outcome": "progress", "command": "progress", "agent": OLD, "role": "owner", "final": True}
            outcomes = self.task()["worker_outcomes"]
            self.edit(worker_outcomes={**outcomes, "another-run": receipt})
            self.assert_refused(self.transfer, "no recorded end")
            self.edit(worker_outcomes={**outcomes, run_id: {**receipt, "final": False}})
            self.assert_refused(self.transfer, "no recorded end")
            self.edit(worker_outcomes={**outcomes, run_id: receipt})
            result = self.transfer()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(len(self.state()["handoffs"]), 1)

    def test_a_state_file_that_lost_its_leases_is_not_idle(self):
        self.dispatch(OLD)
        self.adopt_dispatcher()
        saved = json.loads(self.runtime.read_text())
        idle = {"workers": {}, "dispatch_pauses": [], "queue": {"events": {}}, "pending_handoff_keys": [],
                "maintenance": {"pruned_worker_evidence": {}}}
        without_history = {**saved, "workers": {}, "maintenance": {}}
        for content in (json.dumps(idle), json.dumps(without_history), json.dumps(saved) + json.dumps(idle), ""):
            with self.subTest(content=content[:60]):
                self.runtime.write_text(content)
                self.assert_refused(self.transfer, "Cannot verify")

    def test_records_are_attributed_by_every_task_they_name(self):
        def runtime(worker, pauses=(), pending=()):
            self.set_runtime(workers={"w": worker}, dispatch_pauses=list(pauses))
            self.approvals.write_text(json.dumps({"pending": list(pending)}))

        approval = {"worker_run_id": "w", "status": "pending"}
        mine = (self.request_of(TASK), self.request_of(None, dispatch_task_id=TASK), self.request_of(None, task={"id": TASK}))
        unknown = (None, "text", self.request_of(None), self.request_of(None, mode="execution"), self.request_of(1))
        for snapshot in (*mine, *unknown):
            # The dispatcher itself cannot read a lease with such a request.
            damaged = snapshot == "text" or isinstance(snapshot, dict) and snapshot["task_id"] == 1
            approval_error, pause_error = ("is damaged",) * 2 if damaged else ("pending approval", "dispatch pause")
            with self.subTest(snapshot=snapshot):
                worker = {"task_id": None, "request_snapshot": snapshot}
                runtime({**worker, "status": "running"})
                self.assert_refused(self.transfer, "worker")
                runtime({**worker, "status": "completed"}, pending=[approval])
                self.assert_refused(self.transfer, approval_error)
                runtime({**worker, "status": "completed"}, pauses=[{"task_id": None, "worker_run_id": "w"}])
                self.assert_refused(self.transfer, pause_error)
        runtime({"task_id": "OTHER", "status": "running", "request_snapshot": self.request_of(TASK)})
        self.assert_refused(self.transfer, "active worker lease")
        for pause in ({"task_id": None}, {"task_id": ""}, {"task_id": 1}, {"task_id": "OTHER", "worker_run_id": 1}):
            with self.subTest(pause=pause):
                runtime({"task_id": "OTHER", "status": "running"}, pauses=[pause])
                self.assert_refused(self.transfer, "dispatch pause")
        # Other tasks and coordination work, which has no task, do not hold this one.
        for worker in ({"task_id": "OTHER", "request_snapshot": self.request_of("OTHER")},
                       {"task_id": None, "request_snapshot": self.request_of(None, mode="coordination")}):
            with self.subTest(worker=worker):
                runtime({**worker, "status": "running"}, pauses=[{"task_id": worker["task_id"], "worker_run_id": "w"}],
                        pending=[approval])
                self.edit(owner=OLD, previous_owners=None)
                result = self.transfer()
                self.assertTrue(result.ok, result.error)

    def test_unverifiable_runtime_is_not_an_idle_runtime(self):
        for path in (self.runtime, self.approvals):
            good = path.read_text()
            for content in ("{", "[]", "{}", '{"workers": [], "pending": {}}',
                            '{"workers": {}, "maintenance": [], "pending": [], "pending": []}',
                            '{"workers": {}, "maintenance": {"pruned_worker_evidence": {"w": 1}}, "pending": 1}',
                            '{"workers": {"w": 1}, "pending": [1]}'):
                with self.subTest(path=path.name, content=content):
                    path.write_text(content)
                    self.assert_refused(self.transfer, "Cannot verify")
            path.unlink()
            self.assert_refused(self.transfer, "Cannot verify")
            path.write_text(good)
        self.assertTrue(self.transfer().ok)

    def test_unsaved_work_of_the_outgoing_owner(self):
        (self.worktree / "notes.md").write_text("draft")
        self.assert_refused(self.transfer, "uncommitted changes")
        (self.worktree / "notes.md").unlink()
        (self.worktree / "candidate.txt").write_text("edited")
        self.assert_refused(self.transfer, "uncommitted changes")
        self.commit("later", self.worktree)
        self.assert_refused(self.transfer, "never pushed")
        # The registration may outlive the directory, and the branch outlives both.
        self.git("worktree", "remove", "--force", str(self.worktree))
        self.assert_refused(self.transfer, "never pushed")
        self.git("push", "-q", "origin", BRANCH)
        self.assertTrue(self.transfer().ok)

    def test_untracked_files_hidden_by_configuration(self):
        self.git("config", "status.showUntrackedFiles", "no")
        (self.worktree / "evidence-draft.md").write_text("draft")
        self.assert_refused(self.transfer, "uncommitted changes")
        (self.worktree / "evidence-draft.md").unlink()
        self.assertTrue(self.transfer().ok)

    def test_numbered_worktree_of_the_dispatcher_is_checked(self):
        second = supervisor_runtime._candidate_worktree_path(self.auto, OLD, TASK, "another/branch")
        self.assertEqual(second.name, "antigravity2-ci-collect-1-2")
        self.git("worktree", "add", "-q", "--detach", str(second), "dev")
        (second / "evidence-draft.md").write_text("draft")
        self.assert_refused(self.transfer, "uncommitted changes")
        # The same directory name belongs to a task whose id ends in -2.
        self.git("checkout", "-q", "-b", "antigravity2/ci-collect-1-2", cwd=second)
        self.assertTrue(self.transfer().ok)

    def test_first_worktree_is_still_checked_after_a_transfer(self):
        self.assertTrue(self.transfer().ok)
        self.git("checkout", "-q", "--detach", cwd=self.worktree)
        (self.worktree / "evidence-draft.md").write_text("draft")
        self.assert_refused(lambda: self.transfer("Claude"), "uncommitted changes")

    def test_detached_worktree_of_the_task_is_checked(self):
        self.git("checkout", "-q", "--detach", cwd=self.worktree)
        self.commit("detached", self.worktree)
        self.assert_refused(self.transfer, "never pushed")

    def test_dispatcher_link_and_deleted_remote_branch_are_not_unsaved_work(self):
        package = self.worktree / "apps" / "admin"
        package.mkdir(parents=True)
        (self.worktree / "docs").mkdir()
        for place, target in ((self.worktree / "node_modules", self.root), (package / "node_modules", self.root / "node_modules"),
                              (self.worktree / "docs" / "node_modules", self.root / "docs" / "node_modules")):
            with self.subTest(place=place, target=target):
                place.symlink_to(target)
                self.assert_refused(self.transfer, "uncommitted changes")
                place.unlink()
        (self.worktree / "node_modules").symlink_to(self.root / "node_modules")
        (package / "node_modules").symlink_to(self.root / "apps" / "admin" / "node_modules")
        self.git("push", "-q", "origin", "--delete", BRANCH)
        self.git("fetch", "-q", "--prune", "origin")
        self.assertTrue(self.transfer().ok)

    def test_no_second_writable_checkout_of_the_branch(self):
        def checkouts():
            return self.git("worktree", "list", "--porcelain").count(f"branch refs/heads/{BRANCH}")

        for place in (self.root.parent / "manual", self.auto / "review" / "manual"):
            with self.subTest(place=place.name):
                place.parent.mkdir(exist_ok=True)
                self.git("worktree", "move", str(self.worktree), str(place))
                self.assert_refused(self.transfer, "where the new owner would not continue")
                self.git("worktree", "move", str(place), str(self.worktree))
        second = self.auto / "second"
        self.git("worktree", "add", "-q", "--force", str(second), BRANCH)
        self.assert_refused(self.transfer, "checked out in 2 worktrees")
        self.git("worktree", "remove", str(second))
        self.git("worktree", "remove", str(self.worktree))
        self.git("checkout", "-q", BRANCH)
        self.assert_refused(self.transfer, "where the new owner would not continue")
        self.git("checkout", "-q", "dev")
        self.git("worktree", "add", "-q", str(self.worktree), BRANCH)
        self.worktree.rename(self.root.parent / "away")
        self.assert_refused(self.transfer, "missing but still registered")
        (self.root.parent / "away").rename(self.worktree)
        self.assertEqual(checkouts(), 1)
        self.assertTrue(self.transfer().ok)

    def test_a_worktree_whose_place_was_taken_is_not_a_clean_one(self):
        (self.worktree / "draft.md").write_text("draft")
        away = self.root.parent / "away"
        self.worktree.rename(away)
        # Git answers for the repository around an empty directory, and that one is clean.
        self.worktree.mkdir()
        self.assert_refused(self.transfer, "something else is in its place")
        self.worktree.rmdir()
        self.worktree.symlink_to(away)
        self.assert_refused(self.transfer, "something else is in its place")
        self.worktree.unlink()
        away.rename(self.worktree)
        self.assert_refused(self.transfer, "uncommitted changes")
        (self.worktree / "draft.md").unlink()
        self.assertTrue(self.transfer().ok)

    def test_a_moved_worktree_stays_with_the_run_that_had_it(self):
        self.git("checkout", "-q", "--detach", cwd=self.worktree)
        (self.worktree / "draft.md").write_text("draft")
        registration = self.git("rev-parse", "--absolute-git-dir", cwd=self.worktree)
        run = {"task_id": TASK, "status": "completed", "workspace_root": str(self.worktree), "task_branch": BRANCH,
               "workspace_git_dir": registration, "workspace_registered_at": runtime_repo.worktree_registered_at(registration)}
        archive = self.auto / "archive"
        self.git("worktree", "move", str(self.worktree), str(archive))
        for sections in ({"workers": {"w": run}}, {"maintenance": {"ended_runs": [], "pruned_worker_evidence": {"w": run}}},
                         {"workers": {"w": {**run, "task_id": None}}},
                         {"workers": {"w": {"task_id": TASK, "status": "completed", "metadata": {
                             key: run[key] for key in ("workspace_root", "task_branch", "workspace_git_dir",
                                                       "workspace_registered_at")}}}}):
            with self.subTest(sections=sections):
                self.set_runtime(**sections)
                self.assert_refused(self.transfer, "uncommitted changes")
        # The same worktree of another task's run is not this task's.
        self.set_runtime(workers={"w": {**run, "task_id": "OTHER", "task_branch": "claude/other"}})
        self.assertTrue(self.transfer().ok)
        self.edit(owner=OLD, previous_owners=None, owner_transfer_id=None)
        self.set_runtime(workers={"w": run})
        (archive / "draft.md").unlink()
        self.assertTrue(self.transfer().ok)

    def test_a_detached_review_worktree_of_the_task_is_checked(self):
        for agent in (REVIEWER, "Gemini"):
            with self.subTest(agent=agent):
                place = supervisor_runtime._candidate_reviewer_worktree_path(
                    self.auto / "review", agent, TASK, self.candidate)
                self.git("worktree", "add", "-q", "--detach", str(place), self.candidate)
                (place / "findings.md").write_text("draft")
                self.assert_refused(self.transfer, "uncommitted changes")
                (place / "findings.md").unlink()
        self.assertTrue(self.transfer().ok)

    def test_worktrees_of_other_tasks_do_not_hold_this_one(self):
        # Names that contain this one, or that this one could have with a number.
        others = {"PRE-CI-COLLECT-1": "claude-pre-ci-collect-1", "CI-COLLECT-1-2": "codex-ci-collect-1-2", "CI-COLLECT-10": "claude-ci-collect-10"}
        rows = [{"id": name, "title": name, "phase": "test", "owner": "Claude", "reviewer": REVIEWER, "status": "in_progress",
                 "depends_on": [], "artifacts": [], "last_update": "2026-12-28T13:00:00Z"} for name in others]
        self.write(self.task(), *rows)
        for name in (*others.values(), "scratch"):
            self.git("worktree", "add", "-q", "--detach", str(self.auto / name), "dev")
            (self.auto / name / "draft.md").write_text("draft")
        self.set_runtime(workers={name: {
            "run_id": name, "task_id": name, "status": "running", "workspace_root": str(self.auto / place),
            "task_branch": f"claude/{name.lower()}"} for name, place in others.items()})
        result = self.transfer()
        self.assertTrue(result.ok, result.error)

    def test_other_work_in_the_same_worktree(self):
        registration = self.git("rev-parse", "--absolute-git-dir", cwd=self.worktree)
        other = {"run_id": "other", "task_id": "OTHER", "status": "running", "agent_id": "claude"}
        (self.root.parent / "link").symlink_to(self.worktree)
        for places in ({"workspace_root": str(self.worktree), "task_branch": BRANCH}, {"cwd": str(self.worktree / "docs")},
                       {"workspace_root": str(self.root.parent / "link")}, {"command": ["codex", "-C", str(self.worktree)]},
                       {"workspace_root": str(self.auto / "former"), "workspace_git_dir": registration},
                       {"workspace_root": str(self.auto / "elsewhere"), "task_branch": BRANCH},
                       {"request_snapshot": self.request_of("OTHER", workspace_root=str(self.worktree))},
                       {"request_snapshot": self.request_of("OTHER", workspace_git_dir=registration)},
                       {"metadata": {"workspace_root": str(self.worktree)}}, {"metadata": {"task_branch": f" {BRANCH} "}},
                       {"metadata": {"workspace_git_dir": registration}},
                       # The registration was made again since. The dispatcher still takes it for the same one.
                       {"metadata": {"workspace_git_dir": registration, "workspace_registered_at": "earlier"}}):
            with self.subTest(places=places):
                self.set_runtime(workers={"other": {**other, **places}})
                self.assert_refused(self.transfer, "of other work may still use")
                # The same run can also get there after the first check.
                beside = self.runtime.read_bytes()
                self.set_runtime()
                with self.before_save(lambda: self.runtime.write_bytes(beside)):
                    self.assert_refused(self.transfer, "of other work may still use")
        used = {**other, "workspace_root": str(self.worktree)}
        for worker in ({**used, "status": "completed", "pid": os.getpid()}, {**used, "status": "superseded", "mode": "file_inbox"},
                       {**used, "status": "surprise"}):
            with self.subTest(worker=worker):
                self.set_runtime(workers={"other": worker})
                self.assert_refused(self.transfer, "of other work may still use")
                if worker["status"] != "surprise":
                    self.set_runtime(maintenance={"ended_runs": [], "pruned_worker_evidence": {"other": worker}})
                    self.assert_refused(self.transfer, "of other work may still use")
        # Finished there, or at work somewhere else.
        for worker in ({**used, "status": "completed"}, {**other, "workspace_root": str(self.auto / "other"), "task_branch": "claude/other"},
                       {**other, "workspace_root": str(self.root)},
                       {**other, "metadata": {"workspace_root": str(self.auto / "other"), "task_branch": "claude/other",
                                              "workspace_git_dir": str(self.root / ".git" / "worktrees" / "other")}}):
            with self.subTest(worker=worker):
                self.edit(owner=OLD, previous_owners=None, owner_transfer_id=None)
                self.set_runtime(workers={"other": worker})
                result = self.transfer()
                self.assertTrue(result.ok, result.error)

    def test_unreadable_worktree_is_not_a_clean_one(self):
        (self.worktree / ".git").write_text("gitdir: /nonexistent\n")
        self.assert_refused(self.transfer, "Cannot verify Git")

    def test_development_bound_to_this_delivery_keeps_its_receipt(self):
        dependent = {"id": "CHILD", "title": "Child", "phase": "test", "owner": "Claude", "reviewer": REVIEWER,
                     "status": "in_progress", "depends_on": [TASK], "artifacts": [], "last_update": "2026-12-28T13:00:00Z",
                     "dependency_tracks": {TASK: {"track": "development", "receipt": {}}}}
        original = self.task()
        self.write(original, dependent)
        self.assert_refused(self.transfer, "CHILD develops against")
        self.write(original, {**dependent, "status": "done"})
        self.assertTrue(self.transfer().ok)


class OrdinaryReassignmentTests(AcceptanceCollectionBoard):
    def setUp(self):
        super().setUp()
        task = {key: value for key, value in self.task().items()
                if key not in ("reviewed_sha", "merge_sha", "acceptance_evidence", "candidate_review_handoff")}
        self.write({**task, "status": "in_progress", "ci_status": "failure"})

    def test_without_a_snapshot_the_message_replaces_next(self):
        before = self.task()
        result = self.command("reassign", [TASK, NEW, REVIEWER, MESSAGE])
        self.assertTrue(result.ok, result.error)
        after = self.task()
        self.assertEqual(after, {**before, "owner": NEW, "next": MESSAGE, "last_update": after["last_update"]})
        self.assertEqual(self.state()["handoffs"], [])

    def test_quota_recovery_with_a_snapshot_keeps_the_instructions(self):
        """Management binds ordinary work as soon as claim_snapshot exists, and rejects a changed next."""
        before = self.task()
        self.assertIs(self.api.transferable_acceptance(before), False)
        self.assert_refused(lambda: self.transfer(TASK_CLAIM_SNAPSHOT="claim-v1:stale"), "changed after")
        result = self.transfer()
        self.assertTrue(result.ok, result.error)
        after = self.task()
        self.assertEqual(after, {**before, "owner": NEW, "last_update": after["last_update"]})
        self.assertEqual(json.loads(self.log.read_text().splitlines()[-1])["message"], MESSAGE)

    def test_other_phases_still_refuse_an_owner_change(self):
        original = self.task()
        for status in ("review", "integrating", "blocked", "done"):
            with self.subTest(status=status):
                self.write({**original, "status": status})
                self.assert_refused(self.transfer, "Owner reassignment is not allowed")


if __name__ == "__main__":
    unittest.main()
