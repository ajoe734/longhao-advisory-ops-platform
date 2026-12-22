"""Use the submitted Git range for ordinary reviews. Never write board evidence."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from common import ROOT, load_config
from control_plane.domain.task_records import task_is_dispatch_eligible_for_agent as eligible

# A history-recovery commit re-saves another lane's lost work under a new
# committer's LLM-Agent trailer. The trailer alone would then misattribute
# that lane's own original draft to the recovering committer.
_ORIGINAL_DRAFT_RE = re.compile(r"Original work by\s+(\S+)\s+on\s+\S+\s+at\s+([0-9a-f]{7,40})\b", re.I)

# A receipt that explicitly disclaims implementation (merely reviewed the
# requirement or a file, with no writing/modification, or only describes a
# future/not-yet-done next step) must not be read as authorship evidence
# just because it happens to name a touched file.
_NO_IMPLEMENTATION_RE = re.compile(
    r"僅查閱|未(?:曾)?(?:實作|修改|變更|撰寫)|(?:沒|没)有(?:實作|修改|變更|撰寫|寫入)|下一步|"
    r"not\s+implement|only\s+review",
    re.I,
)

# A disclaimer scoped to "other" files ("did not modify other files") says
# nothing about the file actually in question, so it must not be read as
# negating the positive implementation evidence that precedes it.
_OTHER_FILE_DISCLAIMER_RE = re.compile(
    r"(?:僅|只)?(?:未(?:曾)?|(?:沒|没)有)(?:實作|修改|變更|撰寫|寫入)[^。]{0,6}其他", re.I,
)


def _lacks_implementation_evidence(summary: str) -> bool:
    narrowed = _OTHER_FILE_DISCLAIMER_RE.sub("", summary)
    return bool(_NO_IMPLEMENTATION_RE.search(narrowed))


def _changed_paths(sha: str, root: Path) -> list[str]:
    # -z both NUL-separates entries (so a filename containing a space is not
    # torn into two bogus paths) and disables git's default C-style quoting
    # of non-ASCII filenames, which would otherwise return an escaped string
    # that doesn't match the real path at all.
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", sha],
            cwd=root, capture_output=True, text=True, timeout=5, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [path for path in result.stdout.split("\0") if path]


def _blob_at(sha: str, path: str, root: Path) -> bytes | None:
    # Raw bytes, not decoded text: a binary blob (e.g. a PNG) is not valid
    # UTF-8, and decoding here would also silently normalize line endings
    # (via Python's universal-newlines translation), hiding a real
    # byte-for-byte difference between a restoration and its claimed source.
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "show", f"{sha}:{path}"],
            cwd=root, capture_output=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _source_commit_agents(sha: str, root: Path) -> set[str]:
    """Raw LLM-Agent trailer tag strings on the claimed original-draft commit
    itself, read independently of how the restoring commit's own message
    happens to phrase or word its claim about who the original author was."""
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "show", "-s", "--format=%B", sha],
            cwd=root, capture_output=True, text=True, timeout=5, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    return {tag.strip() for tag in re.findall(r"^LLM-Agent:[ \t]*(.+?)\s*$", result.stdout, re.I | re.M)}


def _commit_exists(sha: str, root: Path) -> bool:
    try:
        return subprocess.run(
            ["git", "--no-replace-objects", "cat-file", "-e", f"{sha}^{{commit}}"],
            cwd=root, capture_output=True, timeout=5,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _verbatim_matches(current_sha: str, source_sha: str, changed_paths: list[str], root: Path) -> bool | None:
    """True only if every path this commit changed held the exact same bytes
    at the claimed original-draft commit, corroborating the restoration
    claim against the actual saved content rather than trusting the claim's
    own wording. None when that comparison cannot be verified."""
    if not changed_paths:
        return None
    for path in changed_paths:
        current = _blob_at(current_sha, path, root)
        source = _blob_at(source_sha, path, root)
        if current is None or source is None:
            return None
        if current != source:
            return False
    return True


def _receipted_authors(task: dict[str, Any], sha: str, root: Path) -> set[str]:
    """Agents whose own task receipt independently corroborates authorship of
    this commit's actual changes, by filename or by the saved content itself.
    This is corroborated by what was actually written, not by any claim in
    the restoring commit's own message, so it catches misattribution
    regardless of how that message happens to phrase or word the claim. A
    receipt that explicitly disclaims implementation is never read as
    authorship evidence just because it names a touched file."""
    outcomes = task.get("worker_outcomes")
    if not isinstance(outcomes, dict) or not outcomes:
        return set()
    changed = _changed_paths(sha, root)
    if not changed:
        return set()
    basenames = {Path(path).name for path in changed}
    contents = set()
    for path in changed:
        blob = _blob_at(sha, path, root)
        if blob is None:
            continue
        try:
            text = blob.decode("utf-8").strip()
        except UnicodeDecodeError:
            # A binary blob has no textual receipt summary to match against;
            # it still participates via the basename check above.
            continue
        if text:
            contents.add(text)
    authors = set()
    for receipt in outcomes.values():
        if (not isinstance(receipt, dict) or receipt.get("role") != "owner"
                or receipt.get("candidate_sha") is not None
                or receipt.get("outcome") not in ("progress", "advanced")):
            continue
        summary = str(receipt.get("summary") or "")
        if not summary or _lacks_implementation_evidence(summary):
            continue
        if any(name in summary for name in basenames) or any(content in summary for content in contents):
            authors.add(str(receipt.get("agent") or ""))
    return authors


def _source_independent(task: dict[str, Any], reviewer: str, root: Path) -> bool | None:
    """None means source attribution is incomplete, so no expanded eligibility."""
    try:
        config = load_config()
        agents = config["agents"]
    except (OSError, KeyError, RuntimeError, ValueError):
        return None

    def identity(name: str) -> str | None:
        key = str(name or "").strip().casefold()
        matches = [(k, a) for k, a in agents.items()
                   if key and key in (k.casefold(), str(a.get("display_name") or "").strip().casefold())]
        if len(matches) != 1:
            return None
        lane, agent = matches[0]
        if agent.get("dispatch_slot_for") or agent.get("slot_id"):
            return None
        provider = agent.get("provider") or lane
        account = config.get("providers", {}).get(provider, {}).get("account")
        return str(agent.get("account_pool") or agent.get("account_id") or agent.get("account")
                   or account or provider).strip().casefold()

    # The outgoing reviewer may have left the roster. Their handoff must
    # still match the candidate, but their account is not the proposed signer.
    target = identity(reviewer)
    owner = identity(task.get("owner"))
    if target and target == owner:
        return False
    if not target or not owner:
        return False if task.get("candidate_review_handoff") else None

    handoff = task.get("candidate_review_handoff")
    fields = ("owner", "reviewer", "candidate_sha", "candidate_branch", "candidate_generation")
    if "candidate_review_handoff" not in task:
        return None
    if not isinstance(handoff, dict) or any(
        not isinstance(task.get(k), str) or not task[k].strip() or task[k] != handoff.get(k) for k in fields
    ):
        return False
    sha = task["candidate_sha"]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        return False
    try:
        # Read all commits, not just the last agent to touch the branch.
        result = subprocess.run(
            ["git", "--no-replace-objects", "log", "--format=%H %P%x1f%B%x00", f"refs/remotes/origin/dev..{sha}"],
            cwd=root, capture_output=True, text=True, timeout=5, check=True,
        )
    except (OSError, KeyError, RuntimeError, ValueError, subprocess.SubprocessError):
        return None

    complete = True
    attributed = False
    for entry in result.stdout.strip().rstrip("\0").split("\0"):
        parents, sep, message = entry.strip().partition("\x1f")
        commits = parents.split()
        tags = re.findall(r"^LLM-Agent:[ \t]*(.+?)\s*$", message, re.I | re.M)
        writers = {identity(tag.strip()) for tag in tags}

        # Receipts are corroborated by what this task's own owner actually
        # wrote, independent of any claim in the restoring commit's message,
        # so they are trusted regardless of how that message is worded.
        changed_paths = _changed_paths(commits[0], root) if commits else []
        receipted: set[str] = set()
        if commits:
            for name in _receipted_authors(task, commits[0], root):
                resolved = identity(name)
                if resolved is None:
                    complete = False
                else:
                    receipted.add(resolved)
        writers |= receipted

        # Only a confirmed verbatim restoration is real implementation
        # evidence of the named lane's authorship. An unresolved name, a
        # restoration that was explicitly not verbatim, a claimed original
        # commit that cannot be verified to exist, saved content that does
        # not actually match that commit's bytes, or a claimed author who
        # conflicts with a corroborated receipt is contradictory/unknown and
        # must not expand eligibility beyond the writers already established
        # above, even though it is still safe to add the claimed name for
        # exclusion purposes.
        for paragraph in message.split("\n\n"):
            draft_match = _ORIGINAL_DRAFT_RE.search(paragraph)
            if not draft_match:
                continue
            if not re.search(r"\bverbatim\b", paragraph, re.I) or re.search(r"\bnot\s+verbatim\b", paragraph, re.I):
                complete = False
                continue
            original_author = identity(draft_match.group(1))
            if original_author is None:
                complete = False
                continue
            claimed_sha = draft_match.group(2)
            if not _commit_exists(claimed_sha, root):
                writers.add(original_author)
                complete = False
                continue
            verified = _verbatim_matches(commits[0], claimed_sha, changed_paths, root) if commits else None
            if verified is False:
                complete = False
                continue
            if verified is None:
                writers.add(original_author)
                complete = False
                continue
            if receipted and original_author not in receipted:
                writers.add(original_author)
                complete = False
                continue
            if receipted:
                writers.add(original_author)
                continue
            # No task receipt corroborates this claim either way. Cross-check
            # the claimed original commit's own committer trailer directly:
            # the restoring commit's prose is not itself trustworthy
            # provenance for who actually authored that source commit.
            source_tags = _source_commit_agents(claimed_sha, root)
            if not source_tags:
                # The source commit carries no committer identity of its own
                # at all, so there is nothing to corroborate the claim
                # against; stay unverified rather than trusting the prose.
                writers.add(original_author)
                complete = False
                continue
            source_authors = {identity(tag) for tag in source_tags}
            if original_author not in source_authors:
                # The prose names one author, but the source commit's own
                # trailer names someone else. Trust that commit's own
                # evidence over the restoring message's wording and exclude
                # both candidates rather than expanding on either claim.
                writers.add(original_author)
                writers |= source_authors
                complete = False
                continue
            writers.add(original_author)

        if target in writers:
            return False
        if not sep or len(commits) not in (2, 3):
            complete = False
            continue
        if not tags and len(commits) == 3:
            # An automatic merge contributes no independent edits. A manual
            # resolution still needs its own attribution.
            try:
                delta = subprocess.run(
                    ["git", "--no-replace-objects", "show", "--remerge-diff", "--format=",
                     "--no-ext-diff", "--no-textconv", commits[0]],
                    cwd=root, capture_output=True, timeout=5, check=True,
                )
            except (OSError, subprocess.SubprocessError):
                complete = False
            else:
                if delta.stdout.strip() or delta.stderr.strip():
                    complete = False
            continue
        if not tags:
            # No actual committer identity on this commit at all: a
            # restoration claim in the body does not establish who
            # committed it, so this entry's attribution stays incomplete
            # even if a draft match or receipt added someone to writers.
            complete = False
        elif not writers or None in writers:
            complete = False
        else:
            attributed = True
    return True if complete and attributed else None


def task_is_dispatch_eligible_for_agent(
    task: dict[str, Any], agent_name: str, role: str | None = None, *, root: Path = ROOT,
    reopening: bool = False,
) -> bool:
    if task.get("status") != "review" or role not in (None, "reviewer"):
        return eligible(task, agent_name, role)
    if not agent_name or agent_name.casefold() == str(task.get("owner")).casefold():
        return False
    if any(task.get(k) for k in (
        "human_hold", "waiting_for", "non_dispatchable", "approval_binding", "review_binding",
        "operator_hold", "operator_pause", "manual_hold", "dispatch_hold_reason",
        "pending_review_decision", "review_decision_intent",
    )):
        return False
    # Returning a submission for rework consumes prior review evidence.
    # It grants no authority to approve, dispatch, or replace the reviewer.
    if (task.get("reviewed_sha") or task.get("merge_sha")) and not (
        reopening and agent_name == task.get("reviewer")
    ):
        return False
    proof = _source_independent(task, agent_name, root)
    if proof is None and agent_name.strip().casefold() in {
        str(previous).strip().casefold() for previous in task.get("previous_owners") or ()
    }:
        return False
    return proof is not False and eligible(task, agent_name, "reviewer", independent=proof is True)
