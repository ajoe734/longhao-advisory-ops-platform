"""Reproduce and guard the review-source-provenance misjudgment for history-recovery commits.

A history-recovery commit re-saves a lane's lost work under a *different*
LLM-Agent trailer (the recovering lane), while declaring in its body that the
content is another lane's original draft, restored verbatim. The trailer
alone must not let that original author later pass as an independent
reviewer of their own saved work.
"""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from control_plane.infra import review_source

REAL_DRAFT_SHA = "74193271ac02e968a9fdd27d3146c83d98e98bd5"


class ReviewSourceProvenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q")
        self.commit("base")
        self.git("update-ref", "refs/remotes/origin/dev", "HEAD")
        self.cfg = dict(agents={n.lower(): dict(display_name=n)
                                for n in ("Claude", "Claude2", "Codex", "Codex2", "Antigravity")})
        ctx = patch.object(review_source, "load_config", return_value=self.cfg)
        ctx.start()
        self.addCleanup(ctx.stop)

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                        *args], cwd=self.root, text=True).strip()

    def commit(self, message):
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def task(self, reviewer, previous_owners=()):
        sha = self.git("rev-parse", "HEAD")
        task = dict(id="T", owner="Codex", reviewer=reviewer, status="review",
                    eligible_agents=dict(owner=["Codex"], reviewer=["Placeholder"]),
                    previous_owners=list(previous_owners), candidate_branch="feature",
                    candidate_sha=sha, candidate_generation="v1")
        task["candidate_review_handoff"] = {
            k: task[k] for k in ("owner", "reviewer", "candidate_sha", "candidate_branch", "candidate_generation")
        }
        return task

    def test_verbatim_restored_original_author_cannot_review_own_saved_draft(self):
        # Mirrors a real anchor-recovery commit: "codex" is the committer that
        # mechanically saved Claude's lost original work, verbatim.
        self.commit(
            "wip(T): anchor Claude 的原稿\n\n"
            f"Original work by Claude on claude/t at {REAL_DRAFT_SHA}, archive X. Restored nine files verbatim.\n\n"
            "LLM-Agent: codex\n\nTask-ID: T\n\nReviewer: Antigravity"
        )
        task = self.task("Claude")
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))

    def test_unrelated_mention_of_a_name_does_not_exclude_them(self):
        # "Reviewer: Claude" is a role trailer, not implementation evidence.
        # Criterion: merely-named-without-evidence must not be blanket excluded.
        self.commit("wip(T): ordinary change\n\nLLM-Agent: Codex\n\nTask-ID: T\n\nReviewer: Claude")
        task = self.task("Claude")
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))

    def test_unresolved_original_author_name_is_unknown_not_expanded(self):
        self.commit(
            "wip(T): anchor\n\n"
            f"Original work by GhostAgent on x at {REAL_DRAFT_SHA}, archive X. Restored files verbatim.\n\n"
            "LLM-Agent: codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_non_verbatim_restoration_is_contradictory_not_expanded(self):
        self.commit(
            "wip(T): anchor\n\n"
            f"Original work by Claude on x at {REAL_DRAFT_SHA}, archive X. Restored and adapted nine files.\n\n"
            "LLM-Agent: codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))

    def test_non_verbatim_restoration_does_not_exclude_the_named_author_either(self):
        # Contradictory evidence must not expand access, but it also must not
        # be treated as proof of authorship strong enough to hard-exclude.
        self.commit(
            "wip(T): anchor\n\n"
            f"Original work by Claude on x at {REAL_DRAFT_SHA}, archive X. Restored and adapted nine files.\n\n"
            "LLM-Agent: codex\n\nTask-ID: T"
        )
        task = self.task("Claude")
        self.assertIsNone(review_source._source_independent(task, "Claude", self.root))

    def test_previous_owner_without_draft_evidence_is_not_blanket_excluded(self):
        self.commit("change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        task = self.task("Codex2", previous_owners=["Codex2"])
        self.assertTrue(review_source._source_independent(task, "Codex2", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Codex2", root=self.root))

    def test_same_account_alias_and_handoff_mismatch_still_rejected(self):
        self.commit(
            "wip(T): anchor\n\n"
            f"Original work by Claude on x at {REAL_DRAFT_SHA}, archive X. Restored nine files verbatim.\n\n"
            "LLM-Agent: codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        # Alias: Claude2 is configured on the same account as the true author,
        # so the verbatim-restored draft's authorship resolves to Claude2 too.
        self.cfg["agents"]["claude2"]["account"] = "claude-shared"
        self.cfg["agents"]["claude"]["account"] = "claude-shared"
        self.assertFalse(review_source._source_independent(task, "Claude2", self.root))
        # Stale handoff (candidate advanced past what reviewer locked) stays rejected too.
        stale_task = self.task("Claude2")
        stale_task["candidate_generation"] = "v2"
        self.assertFalse(review_source._source_independent(stale_task, "Claude2", self.root))

    def test_verbatim_restoration_of_a_third_party_still_attributes_other_reviewer_independent(self):
        # The recovered content is attributed to the named author for
        # exclusion purposes, but a genuinely uninvolved reviewer still
        # passes, since the recovering lane's writer identity is valid.
        self.commit(
            "wip(T): anchor\n\n"
            f"Original work by Claude on x at {REAL_DRAFT_SHA}, archive X. Restored nine files verbatim.\n\n"
            "LLM-Agent: codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertTrue(review_source._source_independent(task, "Claude2", self.root))


if __name__ == "__main__":
    unittest.main()
