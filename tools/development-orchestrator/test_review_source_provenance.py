"""Reproduce and guard the review-source-provenance misjudgment for history-recovery commits.

A history-recovery commit re-saves a lane's lost work under a *different*
LLM-Agent trailer (the recovering lane), while declaring in its body that the
content is another lane's original draft, restored verbatim. The trailer
alone must not let that original author later pass as an independent
reviewer of their own saved work.
"""
import os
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

    def commit_file(self, path, content, message):
        (self.root / path).write_text(content)
        self.git("add", path)
        self.git("commit", "-q", "-m", message)

    def task(self, reviewer, previous_owners=(), worker_outcomes=None):
        sha = self.git("rev-parse", "HEAD")
        task = dict(id="T", owner="Codex", reviewer=reviewer, status="review",
                    eligible_agents=dict(owner=["Codex"], reviewer=["Placeholder"]),
                    previous_owners=list(previous_owners), candidate_branch="feature",
                    candidate_sha=sha, candidate_generation="v1",
                    worker_outcomes=worker_outcomes or {})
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
        # passes, since the recovering lane's writer identity is valid and
        # the restoration is independently verifiable: the claimed draft
        # commit really exists and holds the exact bytes being restored.
        draft_sha = self.commit_dangling("persistence.sql", "SELECT 1;\n", "Claude")
        self.commit_staged(
            "wip(T): anchor\n\n"
            f"Original work by Claude on x at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertTrue(review_source._source_independent(task, "Claude2", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))
        excluded = self.task("Claude")
        self.assertFalse(review_source._source_independent(excluded, "Claude", self.root))

    def test_unverifiable_original_draft_sha_is_not_expanded(self):
        # The claimed original-draft commit does not exist in this repo at
        # all (confirmed below), so the "verbatim" claim cannot be
        # corroborated against real bytes. An unrelated, unlisted reviewer
        # must not be admitted on the strength of an unverifiable claim alone.
        exists = subprocess.run(
            ["git", "cat-file", "-e", f"{REAL_DRAFT_SHA}^{{commit}}"], cwd=self.root, capture_output=True,
        ).returncode == 0
        self.assertFalse(exists)
        self.commit_file(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {REAL_DRAFT_SHA}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_explicitly_non_verbatim_restoration_is_not_expanded_even_with_a_real_sha(self):
        parent = self.git("rev-parse", "HEAD")
        self.commit_file(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {parent}, archive X. Restored one file, not verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def commit_dangling(self, path, content, agent):
        # A real, independently existing commit object (not on any branch)
        # standing in for a lane's lost original work recovered from an
        # archive outside this repo's reachable history.
        (self.root / path).write_text(content)
        self.git("add", path)
        tree = self.git("write-tree")
        base = self.git("rev-parse", "HEAD")
        return self.git("commit-tree", tree, "-p", base, "-m", f"wip(T): anchor\n\nLLM-Agent: {agent}\n\nTask-ID: T")

    def commit_dangling_multi(self, path, content, *agents):
        # Like commit_dangling, but the source commit's own body carries
        # more than one LLM-Agent trailer (e.g. a co-authored or
        # handed-off save), not just the one the restoring message happens
        # to name.
        (self.root / path).write_text(content)
        self.git("add", path)
        tree = self.git("write-tree")
        base = self.git("rev-parse", "HEAD")
        trailers = "".join(f"LLM-Agent: {agent}\n\n" for agent in agents)
        return self.git("commit-tree", tree, "-p", base, "-m", f"wip(T): anchor\n\n{trailers}Task-ID: T")

    def commit_dangling_unknown(self, path, content):
        # Same as commit_dangling, but the source commit itself carries no
        # LLM-Agent trailer at all: its own authorship is unknown.
        (self.root / path).write_text(content)
        self.git("add", path)
        tree = self.git("write-tree")
        base = self.git("rev-parse", "HEAD")
        return self.git("commit-tree", tree, "-p", base, "-m", "wip(T): anchor\n\nTask-ID: T")

    def commit_binary_file(self, path, content: bytes, message):
        (self.root / path).write_bytes(content)
        self.git("add", path)
        self.git("commit", "-q", "-m", message)

    def commit_staged(self, message):
        self.git("commit", "-q", "-m", message)

    def test_misattributed_restoration_is_cross_checked_against_the_true_authors_receipt(self):
        # The message falsely names Codex2 as the original author of content
        # that is independently verified (via a content-matching receipt) to
        # be Claude's own work. The false claim must not clear Claude for
        # self-review, and the conflicting evidence must not expand access
        # to an unrelated, unlisted reviewer either.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Codex2 on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已撰寫並實測 CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

        unrelated = self.task("Claude2", worker_outcomes=receipts)
        self.assertIsNone(review_source._source_independent(unrelated, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(unrelated, "Claude2", root=self.root))

    def test_restoration_claim_with_mismatched_content_is_not_expanded(self):
        # The message correctly names Claude and references a real draft
        # commit, but the file actually committed does not hold that draft's
        # bytes. The "verbatim" claim is false, so it must not expand access.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        (self.root / "persistence.sql").write_text("SELECT 1;\n")
        self.git("add", "persistence.sql")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude2", worker_outcomes=self._claude_persistence_receipt())
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_verbatim_restoration_with_matching_source_and_receipt_still_excludes_true_author(self):
        # Control case: correctly-named author, a genuinely existing source
        # commit, matching saved bytes, and a corroborating receipt. Claude
        # is still rejected for their own restored work, while an unrelated
        # reviewer is independently admitted.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude", worker_outcomes=self._claude_persistence_receipt())
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        other = self.task("Claude2", worker_outcomes=self._claude_persistence_receipt())
        self.assertTrue(review_source._source_independent(other, "Claude2", self.root))

    def test_review_only_receipt_does_not_count_as_implementation_evidence(self):
        # Claude only looked at persistence.sql (and says so explicitly); an
        # ordinary Codex commit later touches the same file with no
        # restoration claim at all. Merely having been assigned or having
        # reviewed a file is not evidence of authorship.
        self.commit_file("persistence.sql", "SELECT 1;\n", "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="僅查閱 persistence.sql，未實作或修改任何檔案。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_review_only_mention_without_the_filename_is_also_not_excluded(self):
        self.commit_file("persistence.sql", "SELECT 1;\n", "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="僅查閱需求，未實作或修改任何檔案。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))

    def _claude_persistence_receipt(self):
        return {"claude-20261222T001947Z-0001": dict(
            agent="Claude", role="owner", command="progress", outcome="progress",
            candidate_sha=None,
            summary="persistence.sql 已寫完並實測，含 synthetic_example 資料表",
        )}

    def test_verbatim_restoration_worded_differently_is_still_excluded_via_receipt(self):
        # No "Original work by ... verbatim" phrasing at all (a different
        # language, no English keyword): the message text alone gives no
        # signal. The saved file matching Claude's own task receipt is the
        # independent evidence that this is Claude's restored draft.
        parent = self.git("rev-parse", "HEAD")
        self.commit_file(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            f"wip(T): restore\n\n原樣保存 Claude 於 claude/t 在 {parent} 的原稿 persistence.sql。\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude", worker_outcomes=self._claude_persistence_receipt())
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_misattributed_restoration_text_does_not_clear_the_true_author(self):
        # The message falsely names Codex2 as the original author, but the
        # saved content still corroborates Claude's own receipt. The false
        # claim in prose must not clear Claude, who is outside the reviewer
        # list, for independent review of their own restored work.
        parent = self.git("rev-parse", "HEAD")
        self.commit_file(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            "wip(T): restore\n\n"
            f"Original work by Codex2 on claude/t at {parent}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude", worker_outcomes=self._claude_persistence_receipt())
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    PNG_1X1 = bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000a49444154789c6360000002000100ffff03000006000557"
        "bfabd40000000049454e44ae426082"
    )

    def test_misattributed_restoration_without_a_receipt_is_cross_checked_against_the_sources_own_trailer(self):
        # No task receipt at all corroborates either name. The restoring
        # commit's prose falsely names Codex2 as the original author, but
        # the claimed source commit's own LLM-Agent trailer says it was
        # really Claude's. That source commit's own trailer is itself real,
        # independent evidence and must not be ignored just because the
        # restoring message's wording names someone else.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Codex2 on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude", previous_owners=["Claude"])
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

        unrelated = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(unrelated, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(unrelated, "Claude2", root=self.root))

        # A same-account alias of the true (trailer-corroborated) author is
        # excluded outright, just like the true author, not merely treated
        # as "incomplete".
        self.cfg["agents"]["claude2"]["account"] = "claude-shared"
        self.cfg["agents"]["claude"]["account"] = "claude-shared"
        alias = self.task("Claude2")
        self.assertFalse(review_source._source_independent(alias, "Claude2", self.root))

    def test_correctly_attributed_restoration_without_a_receipt_still_cross_checks_clean(self):
        # Control: when the prose names the true author (matching the
        # source commit's own trailer), the existing verbatim-restoration
        # behavior still holds with no task receipt involved at all.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertTrue(review_source._source_independent(task, "Claude2", self.root))
        excluded = self.task("Claude")
        self.assertFalse(review_source._source_independent(excluded, "Claude", self.root))

    def test_restoration_claim_whose_source_has_no_committer_trailer_is_not_expanded(self):
        # The claimed source commit exists and holds the exact bytes being
        # restored, but it carries no LLM-Agent trailer of its own: there is
        # nothing to corroborate the prose's naming of the original author.
        draft_sha = self.commit_dangling_unknown(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_receipt_with_other_files_disclaimer_still_counts_as_implementation(self):
        # "Did not modify OTHER files" qualifies away from the file in
        # question; it must not nullify the positive implementation
        # evidence for persistence.sql that precedes it in the same receipt.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="persistence.sql 已寫完並實測，含 synthetic_example 資料表。未修改其他檔案。",
        )}
        task = self.task("Claude", worker_outcomes=receipts)
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        other = self.task("Claude2", worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(other, "Claude2", self.root))

    def test_misattribution_with_other_files_disclaimer_receipt_still_excludes_true_author(self):
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Codex2 on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="persistence.sql 已寫完並實測，含 synthetic_example 資料表。未修改其他檔案。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        unrelated = self.task("Claude2", worker_outcomes=receipts)
        self.assertIsNone(review_source._source_independent(unrelated, "Claude2", self.root))

    def test_read_only_receipt_without_writing_wording_does_not_count_as_implementation(self):
        self.commit_file("persistence.sql", "SELECT 1;\n", "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已閱讀 persistence.sql，沒有寫入任何檔案。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_handoff_receipt_about_a_future_next_step_does_not_count_as_implementation(self):
        self.commit_file("persistence.sql", "SELECT 1;\n", "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已接手，下一步檢查 persistence.sql。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_binary_file_commit_with_no_receipt_is_unaffected(self):
        self.commit_binary_file("logo.png", self.PNG_1X1, "wip(T): add asset\n\nLLM-Agent: Codex\n\nTask-ID: T")
        task = self.task("Claude2")
        self.assertTrue(review_source._source_independent(task, "Claude2", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_binary_file_commit_with_an_unrelated_owner_handoff_receipt_does_not_crash(self):
        # A normal owner handoff receipt (as _record_worker_outcome writes)
        # must not make the provenance check read the binary blob as text
        # and raise UnicodeDecodeError on its non-UTF-8 bytes.
        self.commit_binary_file("logo.png", self.PNG_1X1, "wip(T): add asset\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已接手，下一步處理 logo.png 以外的工作",
        )}
        task = self.task("Claude2", worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude2", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_restoration_with_line_ending_changed_is_not_verbatim_even_with_correct_attribution(self):
        # Correct attribution and a genuinely existing source commit, but
        # the actually-saved bytes have LF changed to CRLF: a different Git
        # blob, not a byte-for-byte verbatim restoration. Comparing decoded
        # text (which silently normalizes line endings) would hide this.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.git("config", "core.autocrlf", "false")
        (self.root / "persistence.sql").write_bytes(b"CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\r\n")
        self.git("add", "persistence.sql")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_receipted_authors_handles_filenames_with_spaces(self):
        self.commit_file(
            "saved draft.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            "wip(T): restore\n\nLLM-Agent: Codex\n\nTask-ID: T",
        )
        sha = self.git("rev-parse", "HEAD")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已撰寫並實測 CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);",
        )}
        task = self.task("Codex", worker_outcomes=receipts)
        self.assertEqual(review_source._receipted_authors(task, sha, self.root), {"Claude"})

    def test_receipted_authors_handles_non_ascii_filenames(self):
        self.commit_file(
            "原稿.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            "wip(T): restore\n\nLLM-Agent: Codex\n\nTask-ID: T",
        )
        sha = self.git("rev-parse", "HEAD")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已撰寫並實測 CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);",
        )}
        task = self.task("Codex", worker_outcomes=receipts)
        self.assertEqual(review_source._receipted_authors(task, sha, self.root), {"Claude"})

    def test_restoration_claim_without_a_committer_trailer_does_not_expand_unknown_reviewer(self):
        # No LLM-Agent trailer at all: the actual committer of this entry is
        # unknown. A verbatim-restoration claim naming Claude must not turn
        # that into "complete, attributed" cover for admitting a completely
        # unrelated, unlisted reviewer such as Claude2.
        self.commit(
            "wip(T): anchor\n\n"
            f"Original work by Claude on claude/t at {REAL_DRAFT_SHA}, archive X. Restored one file verbatim.\n\n"
            "Task-ID: T"
        )
        task = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))


    def test_receipt_under_a_different_agent_name_is_cross_checked_against_the_sources_own_trailer(self):
        # The receipt's self-reported "agent" field is not independent
        # evidence by itself: here it falsely claims "Codex2" even though
        # the restoring message's claimed source commit's own trailer (and
        # its content) really belongs to Claude. A receipt that merely
        # repeats the same misattribution as the message must not bypass
        # the source commit's own corroborating trailer.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Codex2 on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        receipts = {"codex2-1": dict(
            agent="Codex2", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="persistence.sql 已寫完並實測，含 synthetic_example 資料表",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertIs(review_source._source_independent(task, "Claude", self.root), False)
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

        unrelated = self.task("Claude2", worker_outcomes=receipts)
        self.assertIsNone(review_source._source_independent(unrelated, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(unrelated, "Claude2", root=self.root))

    def test_source_with_multiple_trailers_excludes_every_named_author_not_just_the_claimed_one(self):
        # The source commit's own body names two agents. The restoring
        # message's claim matches one of them, but that must not narrow
        # exclusion down to only the matched name: the source's own record
        # is independent evidence for every name it carries.
        draft_sha = self.commit_dangling_multi(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Codex2", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Codex2 on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude")
        self.assertIs(review_source._source_independent(task, "Claude", self.root), False)
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_unresolved_original_author_name_with_a_known_source_trailer_still_excludes_it(self):
        # The restoring message's claimed-author name does not resolve to
        # any configured agent at all ("GhostAgent"), but the claimed
        # source commit itself genuinely exists and its own trailer names
        # Claude. That independent trailer must still exclude Claude, even
        # though the unresolvable prose name on its own proves nothing.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by GhostAgent on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude")
        self.assertIs(review_source._source_independent(task, "Claude", self.root), False)
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_unparseable_source_reference_is_treated_as_unverifiable_not_an_ordinary_commit(self):
        # "at unknown," is not a parseable commit id at all. This must
        # still be recognized as a (now unverifiable) restoration claim,
        # not silently fall through as if it were an ordinary commit with
        # no claim at all, which would grant full normal independent-review
        # admission to an unrelated, unlisted reviewer.
        self.commit(
            "wip(T): restore\n\n"
            "Original work by Claude on claude/t at unknown, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_ordinary_commit_with_no_restoration_claim_at_all_is_unaffected(self):
        # Control for the above: a genuinely ordinary commit (no "Original
        # work by ... at ..." language whatsoever) must still pass normal
        # independent review.
        self.commit("wip(T): ordinary change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        task = self.task("Claude2")
        self.assertTrue(review_source._source_independent(task, "Claude2", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_receipt_with_a_trailing_next_step_sentence_still_counts_as_implementation(self):
        # Appending a sentence about a *future* next step after the
        # already-done work description must not erase the positive
        # implementation evidence for the actual file in question.
        parent = self.git("rev-parse", "HEAD")
        self.commit_file(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            f"wip(T): restore\n\n原樣保存 Claude 於 claude/t 在 {parent} 的原稿 persistence.sql。\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="persistence.sql 已寫完並實測，含 synthetic_example 資料表。下一步執行完整測試。",
        )}
        task = self.task("Claude", worker_outcomes=receipts)
        self.assertIs(review_source._source_independent(task, "Claude", self.root), False)
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_receipt_with_an_other_named_file_disclaimer_still_counts_as_implementation(self):
        # A disclaimer naming a *different specific file* ("did not modify
        # README.md") is just as unrelated to persistence.sql as a generic
        # "other files" disclaimer; it must not erase the positive evidence
        # for persistence.sql either.
        parent = self.git("rev-parse", "HEAD")
        self.commit_file(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            f"wip(T): restore\n\n原樣保存 Claude 於 claude/t 在 {parent} 的原稿 persistence.sql。\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="persistence.sql 已寫完並實測，含 synthetic_example 資料表。未修改 README.md。",
        )}
        task = self.task("Claude", worker_outcomes=receipts)
        self.assertIs(review_source._source_independent(task, "Claude", self.root), False)
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_receipt_describing_only_having_read_the_file_does_not_count_as_implementation(self):
        # "I already read persistence.sql" is read-only evidence, not a
        # positive implementation statement, even though it names the file
        # and uses a completed-tense "已".
        self.commit_file("persistence.sql", "SELECT 1;\n", "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已閱讀 persistence.sql。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_receipt_describing_taking_over_inspection_does_not_count_as_implementation(self):
        # "I took over the inspection work" names the file but describes
        # taking on review/checking duties, not writing or changing it.
        self.commit_file("persistence.sql", "SELECT 1;\n", "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已接手 persistence.sql 的檢查工作。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_non_utf8_path_does_not_crash_the_provenance_check(self):
        # A filename containing a byte that is not valid UTF-8 must not
        # make the provenance check itself raise UnicodeDecodeError; Git
        # paths are raw bytes, not guaranteed-UTF-8 text.
        self.commit_file(
            os.fsdecode(b"saved-\xff.sql"), "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertTrue(review_source._source_independent(task, "Claude2", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))


    # --- Regression: restoration claim recognized without a trailing comma ---

    def test_restoration_claim_without_an_archive_clause_still_excludes_the_author(self):
        # "at <S>." (no ", archive X" clause at all) must still be read as a
        # restoration claim: the comma is not a required part of the claim
        # syntax, just one way of writing it.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude", previous_owners=["Claude"])
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        self.cfg["agents"]["claude2"]["account"] = "claude-shared"
        self.cfg["agents"]["claude"]["account"] = "claude-shared"
        alias = self.task("Claude2")
        self.assertFalse(review_source._source_independent(alias, "Claude2", self.root))

    def test_unparseable_source_reference_without_a_comma_is_not_expanded(self):
        # "at unknown." (no comma either) must still be recognized as a
        # restoration claim and treated as unverifiable, not silently read
        # as an ordinary commit with no claim at all.
        self.commit(
            "wip(T): restore\n\n"
            "Original work by Claude on claude/t at unknown. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude2")
        self.assertIsNone(review_source._source_independent(task, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude2", root=self.root))

    def test_restoration_claim_split_before_the_verbatim_word_still_excludes_the_author(self):
        # The comma-and-archive clause is kept, but the author split the
        # claim across a blank line, putting "Restored ... verbatim." in
        # its own paragraph. That paragraph break is the author's own
        # formatting choice, not a second, independent claim; the
        # corroborating "verbatim" word must still be read as belonging to
        # the same claim.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}, archive X.\n\n"
            "Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        task = self.task("Claude")
        self.assertIs(review_source._source_independent(task, "Claude", self.root), False)
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    # --- Regression: a batched multi-file comparison erasing a verified file ---

    def test_an_unrelated_files_mismatch_does_not_erase_another_files_verified_attribution(self):
        # persistence.sql is a byte-for-byte verbatim restoration of
        # Claude's own dangling draft; README.md, changed in the very same
        # commit, is not. The README.md edit is a real, unrelated change
        # and must not erase the independently-verified attribution of
        # persistence.sql to Claude.
        (self.root / "README.md").write_text("Draft notes\n")
        self.git("add", "README.md")
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        (self.root / "README.md").write_text("Restored notes\n")
        self.git("add", "README.md")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        self.assertEqual(self.git("rev-parse", f"{draft_sha}:persistence.sql"), self.git("rev-parse", "HEAD:persistence.sql"))
        self.assertNotEqual(self.git("rev-parse", f"{draft_sha}:README.md"), self.git("rev-parse", "HEAD:README.md"))
        task = self.task("Claude")
        self.assertIs(review_source._source_independent(task, "Claude", self.root), False)
        self.cfg["agents"]["claude2"]["account"] = "claude-shared"
        self.cfg["agents"]["claude"]["account"] = "claude-shared"
        alias = self.task("Claude2")
        self.assertIs(review_source._source_independent(alias, "Claude2", self.root), False)

    # --- Regression: receipt content/evidence matching, both directions ---

    def test_receipt_reproducing_content_with_an_embedded_newline_still_counts_as_implementation(self):
        # The saved file (and the matching receipt) legitimately contain an
        # embedded newline. Splitting the receipt into single-line clauses
        # before checking for a literal content match must not tear that
        # match apart.
        content = "CREATE TABLE synthetic_example (\nid INTEGER PRIMARY KEY);\n"
        self.commit_file("persistence.sql", content, "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已撰寫並實測 " + content,
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        other = self.task("Claude2", worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(other, "Claude2", self.root))

    def test_receipt_with_a_newline_between_the_verb_and_single_line_content_still_counts(self):
        # The saved file is unchanged (single line); only the *receipt*
        # inserts a newline between the completed-tense verb phrase and the
        # content it describes. The literal content match must not depend
        # on the verb sitting on the very same line as the content.
        content = "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n"
        self.commit_file("persistence.sql", content, "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已撰寫並實測\n" + content,
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        other = self.task("Claude2", worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(other, "Claude2", self.root))

    def test_receipt_using_a_bare_finished_marker_without_the_already_prefix_still_counts(self):
        # "我寫完了" ("I finished writing it") is completed-tense evidence
        # via the trailing "了" marker, even with no "已" ("already") prefix
        # at all.
        self.commit_file(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n",
            "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T",
        )
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="我寫完了 persistence.sql，含 synthetic_example 資料表。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))

    def test_receipt_describing_a_completed_review_does_not_count_as_implementation(self):
        # "已完成 persistence.sql 的查閱" ("already finished reviewing
        # persistence.sql") literally contains "已完成" but describes
        # finishing a *review*, not writing the file.
        self.commit_file("persistence.sql", "SELECT 1;\n", "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已完成 persistence.sql 的查閱，未修改任何檔案。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_receipt_with_a_comma_joined_next_step_clause_does_not_count(self):
        # "已閱讀 persistence.sql，下一步實測。": the file-naming clause is
        # read-only, and a *different*, comma-joined clause about a future
        # next step must not lend its "實測" wording across the comma to
        # the file-naming clause.
        self.commit_file("persistence.sql", "SELECT 1;\n", "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已閱讀 persistence.sql，下一步實測。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    def test_receipt_about_a_different_named_files_implementation_does_not_count_for_this_file(self):
        # "已修改 README.md，僅查閱 persistence.sql。": the positive verb is
        # in a comma-joined clause about a *different* file; it must not
        # count as evidence for persistence.sql, whose own clause is
        # explicitly review-only.
        self.commit_file("persistence.sql", "SELECT 1;\n", "wip(T): routine change\n\nLLM-Agent: Codex\n\nTask-ID: T")
        receipts = {"claude-1": dict(
            agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
            summary="已修改 README.md，僅查閱 persistence.sql。",
        )}
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertTrue(review_source._source_independent(task, "Claude", self.root))
        self.assertTrue(review_source.task_is_dispatch_eligible_for_agent(task, "Claude", root=self.root))

    # --- Regression: contradictory receipts must not expand admission ---

    def test_contradictory_sole_authorship_receipts_do_not_expand_admission(self):
        # Claude and Codex2 each submit a receipt claiming *sole*
        # authorship of persistence.sql. The source commit's own trailer
        # corroborates Claude, so Claude's receipt agrees with it, but
        # Codex2's receipt does not: a partial intersection between the
        # receipted set and the source's own trailer is not full agreement
        # and must not be read as a clean, fully-verified restoration.
        draft_sha = self.commit_dangling(
            "persistence.sql", "CREATE TABLE synthetic_example (id INTEGER PRIMARY KEY);\n", "Claude")
        self.commit_staged(
            "wip(T): restore\n\n"
            f"Original work by Claude on claude/t at {draft_sha}, archive X. Restored one file verbatim.\n\n"
            "LLM-Agent: Codex\n\nTask-ID: T"
        )
        receipts = {
            "claude-1": dict(
                agent="Claude", role="owner", command="progress", outcome="progress", candidate_sha=None,
                summary="persistence.sql 由我一人獨立撰寫，已寫完並實測，無其他作者。",
            ),
            "codex2-1": dict(
                agent="Codex2", role="owner", command="progress", outcome="progress", candidate_sha=None,
                summary="persistence.sql 由我一人獨立撰寫，已寫完並實測，無其他作者。",
            ),
        }
        task = self.task("Claude", previous_owners=["Claude"], worker_outcomes=receipts)
        self.assertFalse(review_source._source_independent(task, "Claude", self.root))
        unrelated = self.task("Claude2", worker_outcomes=receipts)
        self.assertIsNone(review_source._source_independent(unrelated, "Claude2", self.root))
        self.assertFalse(review_source.task_is_dispatch_eligible_for_agent(unrelated, "Claude2", root=self.root))


if __name__ == "__main__":
    unittest.main()
