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


class MergedReopenReviewerChangeTests(AcceptanceCollectionBoard):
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
