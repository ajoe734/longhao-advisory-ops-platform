"""Reopen on a merged candidate, then change the reviewer before a new delivery."""
from __future__ import annotations

import gzip
import json
import os
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import common
from control_plane.domain.chair_policy import open_blocker_fingerprint
from control_plane.domain.dispatch_policy import acceptance_review_snapshot
from control_plane.domain.unblock_resolution import MERGED_RUNTIME_ACCEPTANCE_READY
from control_plane.runtime.supervisor_runtime import merged_acceptance_resume_context
from control_plane.tests.test_acceptance_collection_transfer import (
    OLD, REVIEWER, TASK, AcceptanceCollectionBoard,
)

REPLACEMENT = "Claude"


class ReassignedRepairBoard(AcceptanceCollectionBoard):
    """Real board commands and two squash merges. Only the clock and board root are isolated."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(common, "ROOT", self.root))
        self.start = datetime.fromtimestamp(int(self.git("show", "-s", "--format=%ct", self.merge)), timezone.utc)
        clock = self.enterContext(patch.object(self.api, "iso_now"))

        def step(seconds, command, *args, **env):
            clock.return_value = self.time(seconds)
            result = self.command(command, *args, **env)
            self.assertTrue(result.ok, result.error)

        snapshot = json.dumps(acceptance_review_snapshot(self.task()))
        step(1, "request-acceptance-review", [TASK, "Missing assertion", "report.md"], OLD,
             ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot)
        step(2, "reopen", [TASK, "Check the result before clicking"], REVIEWER,
             ACCEPTANCE_REVIEW_SNAPSHOT_JSON=snapshot,
             ACCEPTANCE_REVIEW_REQUEST_ID=self.task()["acceptance_review_request"]["request_id"])
        step(3, "reassign", [TASK, OLD, REPLACEMENT, "Reviewer unavailable"], **self.binding())

        branch = "repair"
        self.git("switch", "-q", "-c", branch)
        with patch.dict(os.environ, GIT_COMMITTER_DATE=self.time(4)):
            self.repair = self.commit("assertion")
        with self.lease(OLD, "submit"):
            step(5, "handoff", [TASK, REPLACEMENT, "Check the new assertion"], OLD,
                 CANDIDATE_SHA=self.repair, CANDIDATE_BRANCH=branch,
                 PR_URL="https://github.com/org/repo/pull/2", ORCH_RUN_ID="submit",
                 ORCH_DISPATCH_ROLE="owner", ORCH_DISPATCH_TASK_ID=TASK, ORCH_DISPATCH_AGENT=OLD,
                 ORCH_DISPATCH_CANDIDATE_GENERATION=self.task()["candidate_generation"])
        with self.lease(REPLACEMENT, "approval"):
            step(6, "approve", [TASK, "Verified the assertion on the repair"], REPLACEMENT,
                 REVIEWED_SHA=self.repair, ORCH_RUN_ID="approval", ORCH_DISPATCH_ROLE="reviewer",
                 ORCH_DISPATCH_TASK_ID=TASK, ORCH_DISPATCH_AGENT=REPLACEMENT,
                 ORCH_DISPATCH_CANDIDATE_SHA=self.repair,
                 ORCH_DISPATCH_CANDIDATE_GENERATION=self.task()["candidate_generation"])
        self.git("switch", "-q", "dev")
        self.git("merge", "-q", "--squash", branch)
        with patch.dict(os.environ, GIT_COMMITTER_DATE=self.time(7)):
            self.git("commit", "-q", "-m", "merged repair")
        self.git("push", "-q", "origin", "dev")
        step(8, "reconcile-candidate", [TASK], CANDIDATE_HEAD_SHA=self.repair,
             CANDIDATE_CI_STATUS="success", CANDIDATE_FULL_CHECK_STATUS="success",
             MERGE_SHA=self.git("rev-parse", "HEAD"), CI_RUN_URL="https://github.com/org/repo/actions/runs/2")
        step(9, "blocker", [TASK, "Waiting for hosted results", REVIEWER], OLD)
        self.before = self.task()
        self.assertEqual(self.before["status"], "blocked")
        self.assertNotIn("seat_fallbacks", self.before)
        self.events = [json.loads(line) for line in self.log_bytes().split(b"\n") if line.strip()]

    def time(self, seconds):
        return (self.start + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")

    def resume(self):
        task = self.task()
        identity = {
            "task_id": TASK, **{key: task.get(key) for key in (
                "owner", "reviewer", "candidate_sha", "candidate_generation", "candidate_branch",
                "reviewed_sha", "ci_sha", "ci_status", "merge_sha", "required_acceptance")},
            "recorded_acceptance": sorted(task.get("acceptance_evidence", {})),
        }
        fingerprint, count = open_blocker_fingerprint(self.state()["blockers"], TASK)
        return self.command("resume-blocked", [TASK, "acceptance", "Hosted results available"],
                            TASK_RESUME_BASIS=MERGED_RUNTIME_ACCEPTANCE_READY,
                            TASK_RESUME_ACCEPTANCE_IDENTITY_JSON=json.dumps(identity),
                            TASK_RESUME_DEPENDS_ON_JSON="[]", TASK_RESUME_DEPENDENCY_DONE_STATUSES='["done"]',
                            TASK_RESUME_BLOCKER_FINGERPRINT=fingerprint, TASK_RESUME_OPEN_BLOCKER_COUNT=str(count))


class MergedReopenReviewerChangeTests(ReassignedRepairBoard):
    def test_reassigned_repair_resumes_without_changing_delivery_or_granting_evidence(self):
        result = self.resume()
        self.assertTrue(result.ok, result.error)
        after = self.task()
        self.assertEqual(after["status"], "acceptance")
        self.assertNotIn("waiting_for", after)
        self.assertEqual(self.state()["blockers"][-1]["status"], "resolved")
        mutable = {"status", "next", "last_update", "waiting_for"}
        self.assertEqual({k: v for k, v in after.items() if k not in mutable},
                         {k: v for k, v in self.before.items() if k not in mutable})
        self.assertFalse(self.api.acceptance_complete(after))
        self.assert_refused(lambda: self.command(
            "record-acceptance", [TASK, "Collect"], ACCEPTANCE_EVIDENCE_JSON='{"cards":"report"}'),
            "Supervisor")
        result = self.command("record-acceptance", [TASK, "Collect"], OLD,
                              ACCEPTANCE_EVIDENCE_JSON='{"cards":"report"}')
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.task()["status"], "acceptance")

    def test_supervisor_projection_and_locked_command_use_rotated_history(self):
        archive = common.activity_log_archive_dir(self.log)
        archive.mkdir()
        with gzip.open(archive / "ai-activity-log-20270101T013000000000Z.jsonl.gz", "wb") as segment:
            segment.write(self.log_bytes())
        self.log.write_bytes(b"".join(self.log_bytes().splitlines(keepends=True)[-3:]))
        self.assertIsNotNone(merged_acceptance_resume_context(self.state(), self.before))
        result = self.resume()
        self.assertTrue(result.ok, result.error)

    def assert_held(self, task, events, error="independently reviewed"):
        board = self.state()
        board["tasks"][0] = task
        self.path.write_text(json.dumps(board))
        self.log.write_text("".join(json.dumps(event) + "\n" for event in events))
        self.assert_refused(self.resume, error)

    def test_incomplete_or_same_delivery_is_never_released(self):
        request = self.before["acceptance_review_request"]
        for label, changes in {
            "same candidate": {"candidate_sha": self.repair, "reviewed_sha": self.repair},
            "same generation": {"candidate_generation": self.before["candidate_generation"]},
            "same merge": {"merge_sha": self.before["merge_sha"]},
            "other task": {"task_id": "OTHER"},
            "wrong old review": {"reviewed_sha": self.repair},
            "no ruling": {"state": "pending"},
            "no resolution": {"resolution": " "},
            "changed finding": {"reason": "Something else"},
            "resolution changed": {"resolution": "Already fixed"},
            "no evidence": {"evidence_ref": ""},
            "invalid time": {"resolved_at": "yesterday"},
            "late request": {"requested_at": self.time(5)},
            "not the deciding reviewer": {"resolved_by": "Claude2"},
            "Supervisor verdict": {"reviewer": "Supervisor", "resolved_by": "Supervisor"},
            "failed collection": {"kind": "failed_evidence"},
        }.items():
            with self.subTest(label=label):
                changed = {**request, **changes}
                events = deepcopy(self.events)
                if label not in {"changed finding", "resolution changed"}:
                    for event in events:
                        if event["type"] == "acceptance_review_resolved":
                            event.update(request=changed, agent=changed["resolved_by"])
                error = "pending acceptance review" if label == "no ruling" else "independently reviewed"
                self.assert_held({**self.before, "acceptance_review_request": changed}, events, error)

    def test_requires_qualified_new_reviewer_and_exact_receipts(self):
        outcomes = self.before["worker_outcomes"]
        handoff = self.before["candidate_review_handoff"]
        for label, changes in {
            "old owner alias": {"previous_owners": ["claude (legacy alias)"]},
            "old owner seat": {"seat_fallbacks": [{"seat": "owner", "previous": "Claude", "current": OLD,
                                                    "candidate_sha": self.candidate}]},
            "former implementation": {"worker_outcomes": {**outcomes, "earlier": {
                "role": "owner", "command": "progress", "candidate_sha": self.candidate, "agent": "claude"}}},
            "no handoff": {"candidate_review_handoff": None},
            "wrong branch": {"candidate_review_handoff": {**handoff, "candidate_branch": "other"}},
            "wrong handoff generation": {"candidate_review_handoff": {**handoff, "candidate_generation": "old"}},
            "CI mismatch": {"ci_sha": self.candidate},
            "failed CI": {"ci_status": "failure"},
            "failed full run": {"full_check_status": "failure"},
            "stale approval": {"reviewed_sha": self.candidate},
            "no approval": {"worker_outcomes": {"submit": outcomes["submit"]}},
        }.items():
            with self.subTest(label=label):
                self.assert_held({**self.before, **changes}, self.events)
        for key, value in (("role", "owner"), ("agent", "Supervisor"), ("outcome", "progress"),
                           ("command", "note"), ("candidate_sha", self.candidate), ("candidate_generation", "old"),
                           ("at", self.time(1)), ("at", self.time(2)), ("at", "invalid"), ("summary", "")):
            with self.subTest(approval=(key, value)):
                task = deepcopy(self.before)
                task["worker_outcomes"]["approval"][key] = value
                self.assert_held(task, self.events)
        self.assert_held({**self.before, "eligible_agents": {"owner": [OLD], "reviewer": [REVIEWER]}},
                         self.events, "independent reviewer")

    def test_missing_or_unbound_audit_records_refuse_without_writes(self):
        self.assertIsNotNone(merged_acceptance_resume_context(self.state(), self.before))
        for kind in ("reassign", "acceptance_review_resolved", "candidate_handoff",
                     "candidate_approved", "candidate_reconciled"):
            with self.subTest(missing=kind):
                self.assert_held(self.before, [event for event in self.events if event["type"] != kind])
        for kind, changes in (
            ("reassign", {"agent": OLD}), ("reassign", {"task_id": "OTHER"}),
            ("reassign", {"type": "note"}), ("reassign", {"reviewer": REVIEWER}),
            ("reassign", {"owner": "Claude2"}), ("reassign", {"ts": self.time(2)}),
            ("reassign", {"ts": self.time(7)}), ("candidate_handoff", {"ts": self.time(1)}),
            ("candidate_approved", {"agent": "Supervisor"}), ("candidate_reconciled", {"ts": self.time(1)}),
            ("candidate_reconciled", {"ci_status": "failure"}), ("candidate_reconciled", {"merge_sha": self.merge}),
        ):
            with self.subTest(event=kind, changes=changes):
                self.assert_held(self.before, [{**event, **changes} if event["type"] == kind else event
                                               for event in self.events])

    def test_cannot_substitute_another_reachable_merge(self):
        self.commit("unrelated")
        self.git("push", "-q", "origin", "dev")
        wrong = self.git("rev-parse", "HEAD")
        events = [{**event, "merge_sha": wrong} if event["type"] == "candidate_reconciled" else event
                  for event in self.events]
        self.assert_held({**self.before, "merge_sha": wrong}, events, "replacement merges")

    def test_unreadable_archive_cannot_replace_the_ruling(self):
        archive = common.activity_log_archive_dir(self.log)
        archive.mkdir()
        (archive / "ai-activity-log-20270101T013000000000Z.jsonl.gz").write_bytes(b"truncated")
        self.assert_held(self.before, [e for e in self.events if e["type"] != "acceptance_review_resolved"])

    def test_earlier_owner_cannot_disappear_at_rotation(self):
        move = next(event for event in self.events if event["type"] == "reassign")
        self.assert_earlier_history_refused([
            {**move, "ts": self.time(-2), "owner": REPLACEMENT, "reviewer": REVIEWER},
            {**move, "ts": self.time(-1), "owner": OLD, "reviewer": REVIEWER},
        ])

    def test_earlier_start_alone_disqualifies_reviewer(self):
        self.assert_earlier_history_refused([{"ts": self.time(-1), "type": "start", "task_id": TASK,
                                              "agent": "claude (legacy alias)"}])

    def test_earlier_progress_alone_disqualifies_reviewer(self):
        self.assert_earlier_history_refused([{"ts": self.time(-1), "type": "progress", "task_id": TASK,
                                              "agent": REPLACEMENT}])

    def test_earlier_handoff_alone_disqualifies_reviewer(self):
        self.assert_earlier_history_refused([{"ts": self.time(-1), "type": "candidate_handoff", "task_id": TASK,
                                              "agent": REPLACEMENT, "candidate_sha": self.candidate}])

    def test_assignment_alone_can_disqualify_but_never_authorize_a_reviewer(self):
        self.assert_earlier_history_refused([{
            "ts": self.time(-1), "type": "assign", "agent": "Supervisor", "task_id": TASK,
            "message": f"Assigned {TASK} to {REPLACEMENT} with reviewer {REVIEWER}",
        }])

    def test_bad_earlier_archive_blocks_even_with_complete_live_ruling(self):
        self.assert_earlier_history_refused(None)

    def test_locked_resume_reads_changed_archive_after_successful_projection(self):
        archive = common.activity_log_archive_dir(self.log)
        archive.mkdir()
        path = archive / "ai-activity-log-20261228T013000000000Z.jsonl.gz"
        event = {"ts": self.time(-1), "type": "start", "task_id": TASK}
        path.write_bytes(gzip.compress(json.dumps({**event, "agent": OLD}).encode() + b"\n"))
        self.assertIsNotNone(merged_acceptance_resume_context(self.state(), self.before))
        changed = gzip.compress(json.dumps({**event, "agent": REPLACEMENT}).encode() + b"\n")
        path.write_bytes(changed)
        self.assert_refused(self.resume, "independently reviewed")
        self.assertEqual(path.read_bytes(), changed)

    def assert_earlier_history_refused(self, events):
        archive = common.activity_log_archive_dir(self.log)
        archive.mkdir()
        path = archive / "ai-activity-log-20261228T013000000000Z.jsonl.gz"
        if events is None:
            path.write_bytes(b"truncated")
        else:
            with gzip.open(path, "wt") as stream:
                for event in events:
                    stream.write(json.dumps(event) + "\n")
        before = path.read_bytes()
        context = merged_acceptance_resume_context(self.state(), self.before)
        self.assert_refused(self.resume, "independently reviewed")
        self.assertIsNone(context)
        self.assertEqual(path.read_bytes(), before)

    def test_repeated_reviewer_key_cannot_prove_reassignment(self):
        lines = []
        for event in self.events:
            line = json.dumps(event)
            if event["type"] == "reassign":
                line = '{"reviewer": "other", ' + line[1:]
            lines.append(line)
        self.log.write_text("\n".join(lines) + "\n")
        self.assert_refused(self.resume, "independently reviewed")


class OriginalAuthorTests(ReassignedRepairBoard):
    original_task = TASK

    def commit(self, name, cwd=None):
        if name != "candidate":
            return super().commit(name, cwd)
        (cwd / "candidate.txt").write_text(name)
        self.git("add", "candidate.txt", cwd=cwd)
        self.git("commit", "-q", "-m", "Original", "-m",
                 f"Task-ID: {self.original_task}\nLLM-Agent: claude (legacy alias)", cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def test_reviewer_attributed_only_by_original_commit_is_not_independent(self):
        self.assert_refused(self.resume, "worked on the original delivery")


class UnmergedHelperTests(OriginalAuthorTests):
    original_task = "COLLECT-DEV-1"


class EarlierHelperTests(ReassignedRepairBoard):
    helper_id = "COLLECT-DEV-1"

    def commit(self, name, cwd=None):
        if name == "candidate":
            # The original branch inherited a helper commit that landed by squash first.
            (cwd / "helper.txt").write_text("helper")
            self.git("add", "helper.txt", cwd=cwd)
            self.git("commit", "-q", "-m", "Helper", "-m", f"Task-ID: {self.helper_id}\nLLM-Agent: Claude", cwd=cwd)
            sha = self.git("rev-parse", "HEAD", cwd=cwd)
            self.git("merge", "-q", "--squash", sha)
            self.git("commit", "-q", "-m", "merged helper")
            self.helper = {"id": self.helper_id, "status": "done", "owner": REPLACEMENT,
                           "reviewer": REVIEWER, "candidate_sha": sha,
                           "merge_sha": self.git("rev-parse", "HEAD")}
        return super().commit(name, cwd)

    def test_separate_delivery_must_cover_this_commit_before_the_original_merge(self):
        state = self.state()
        sha = self.helper["candidate_sha"]
        # The same tree can come from a sibling without the attributed commit.
        sibling = self.git("commit-tree", f"{sha}^{{tree}}", "-p", f"{sha}^", "-m", "parallel delivery")
        for label, changes in (
            ("unrelated candidate", {"candidate_sha": sibling}),
            ("same merge", {"candidate_sha": self.candidate, "merge_sha": self.merge}),
            ("wrong tree", {"candidate_sha": self.candidate}),
            ("abbreviated", {"merge_sha": self.helper["merge_sha"][:10]}),
        ):
            with self.subTest(label=label):
                self.path.write_text(json.dumps({**state, "tasks": [self.before, {**self.helper, **changes}]}))
                self.assert_refused(self.resume, "worked on the original delivery")

    def test_valid_earlier_squash_allows_reviewer_of_the_repair(self):
        self.path.write_text(json.dumps({**self.state(), "tasks": [self.before, self.helper]}))
        result = self.resume()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.task()["status"], "acceptance")
