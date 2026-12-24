"""Use the submitted Git range for ordinary reviews. Never write board evidence."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from common import ROOT, load_config
from control_plane.domain.task_records import task_is_dispatch_eligible_for_agent as eligible

# A history-recovery commit re-saves another lane's lost work under a new
# committer's LLM-Agent trailer. The trailer alone would then misattribute
# that lane's own original draft to the recovering committer. The source
# token is deliberately unconstrained (not hex-only, and not required to be
# followed by a comma): an unparseable or differently-punctuated token
# (e.g. a literal "unknown.") must still be recognized as a restoration
# claim, so it is treated as unverifiable rather than silently falling
# through as an ordinary commit with no claim at all.
_ORIGINAL_DRAFT_RE = re.compile(r"Original work by\s+(\S+)\s+on\s+\S+\s+at\s+([^\s,.]+)", re.I)

# A commit message's structured trailer paragraphs, matched the same way
# ``git interpret-trailers`` would treat a lone "Key: value" line.
_TRAILER_LINE_RE = re.compile(r"^[A-Za-z][\w-]*:\s*\S")


def _message_body(message: str) -> str:
    """The commit message with its structured trailer paragraphs (LLM-Agent:,
    Task-ID:, Reviewer:, ...) removed. A restoration claim's own wording and
    its "verbatim" corroboration may be split across a blank line by the
    author's own formatting choice; dropping only the trailer paragraphs
    (rather than keeping the claim scoped to a single ``\n\n``-delimited
    paragraph) keeps such a split claim readable as one continuous claim."""
    kept = []
    for paragraph in message.split("\n\n"):
        lines = [line for line in paragraph.splitlines() if line.strip()]
        if lines and all(_TRAILER_LINE_RE.match(line) for line in lines):
            continue
        kept.append(paragraph)
    return "\n\n".join(kept)


# A completed-tense write verb is positive implementation evidence. Either
# an explicit "已" ("already") prefix, or a trailing "了" (perfective aspect
# marker) right after the verb, counts: "已寫完" and "寫完了" both describe
# finished work, while a negated verb such as "未實作或修改" (no "已" before
# either verb, no "了" after either) or "沒有寫入" (no "了" after "寫入")
# matches neither form and is correctly read as no evidence.
_IMPLEMENTATION_VERB_RE = re.compile(
    r"已(?:寫完|撰寫|實作|修改|變更|新增|建立|寫入)|(?:寫完|撰寫|實作|修改|變更|新增|建立|寫入)了|"
    r"實測|測試通過|驗證通過|\b(?:written|implement(?:ed)?|wrote|finished|completed)\b",
    re.I,
)
# Bare "已完成" ("already completed") is ambiguous on its own: "已完成...的
# 查閱" means the *review* was completed, not the file itself written, so it
# only counts as evidence when nothing in the same text describes a
# read/inspection-only action.
_COMPLETED_GENERIC_RE = re.compile(r"已完成")
_REVIEW_ONLY_RE = re.compile(r"查閱|閱讀|閱覽|檢查|查看|審閱|校對")
# A bare "next step" marker, wherever it sits, describes work not yet done.
_NEXT_STEP_RE = re.compile(r"下一步")
# A "name.ext"-shaped token, used only to recognize a sub-clause that is
# explicitly about a *different* file.
_FILENAME_TOKEN_RE = re.compile(r"[\w一-鿿][\w.一-鿿-]*\.[A-Za-z0-9]{1,6}\b")


def _has_implementation_evidence(text: str) -> bool:
    if _IMPLEMENTATION_VERB_RE.search(text):
        return True
    return bool(_COMPLETED_GENERIC_RE.search(text) and not _REVIEW_ONLY_RE.search(text))


def _relevant_text(sentence: str, basenames: set[str]) -> str:
    """A sentence that already mentions this file may still ramble on, in a
    comma-joined sub-clause, about something clearly unrelated: an explicit
    future next step, or an explicit mention of a *different* file. Those
    sub-clauses are dropped before the evidence search; a sub-clause that
    stays silent about which file it continues describing is read as still
    talking about the same file the sentence opened with, not discarded."""
    kept = []
    for clause in re.split(r"[，,]", sentence):
        if _NEXT_STEP_RE.search(clause):
            continue
        other_files = {m.group(0) for m in _FILENAME_TOKEN_RE.finditer(clause)} - basenames
        if other_files and not any(name in clause for name in basenames):
            continue
        kept.append(clause)
    return "，".join(kept)


def _lacks_implementation_evidence(summary: str, basenames: set[str], contents: set[str]) -> bool:
    """True unless the receipt actually carries positive implementation
    evidence for this file. An exact, byte-for-byte reproduction of the
    saved content inside the receipt is read against the whole receipt
    text at once: that reproduction may itself contain an embedded newline
    (or the receipt may insert one between a verb phrase and the content it
    describes), and naively splitting the receipt into clauses first would
    tear that literal match apart. Otherwise, only a sentence that actually
    names the file can supply evidence for it: a generic "other files"
    disclaimer, or a specific different filename, in its own sentence never
    mentions the file/content in question, so it is simply not "relevant"
    and cannot veto evidence found in another sentence of the same
    multi-sentence receipt. Within a sentence that is relevant, a
    comma-joined sub-clause explicitly about a different file or a future
    next step is trimmed out before checking for evidence, so it cannot
    lend its own wording to this file either."""
    if any(content and content in summary for content in contents):
        return not _has_implementation_evidence(summary)
    relevant = [
        sentence for sentence in re.split(r"[。\n]", summary)
        if any(name in sentence for name in basenames)
    ]
    if not relevant:
        return True
    return not any(_has_implementation_evidence(_relevant_text(sentence, basenames)) for sentence in relevant)


def _changed_paths(sha: str, root: Path) -> list[str]:
    # -z both NUL-separates entries (so a filename containing a space is not
    # torn into two bogus paths) and disables git's default C-style quoting
    # of non-ASCII filenames, which would otherwise return an escaped string
    # that doesn't match the real path at all. Read raw bytes (no text=True):
    # a Git path is an arbitrary byte sequence, not guaranteed-UTF-8 text,
    # and decoding it here would raise UnicodeDecodeError on a real repo
    # path. os.fsdecode (surrogateescape) round-trips losslessly back to
    # the original bytes for every later git invocation on that path.
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", sha],
            cwd=root, capture_output=True, timeout=5, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [os.fsdecode(path) for path in result.stdout.split(b"\0") if path]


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


def _verbatim_status(current_sha: str, source_sha: str, changed_paths: list[str], root: Path) -> tuple[list[str], list[str], list[str]]:
    """Per-path byte comparison between this commit and the claimed original
    draft, so that one changed path's mismatch cannot erase another,
    independently-verified path's exact match. Returns (matched, mismatched,
    unresolved) path lists; a file in ``matched`` really does hold the
    source's exact bytes, which is real evidence regardless of what any
    other changed path in the same commit shows."""
    matched, mismatched, unresolved = [], [], []
    for path in changed_paths:
        current = _blob_at(current_sha, path, root)
        source = _blob_at(source_sha, path, root)
        if current is None or source is None:
            unresolved.append(path)
        elif current == source:
            matched.append(path)
        else:
            mismatched.append(path)
    return matched, mismatched, unresolved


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
        if summary and not _lacks_implementation_evidence(summary, basenames, contents):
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
        body = _message_body(message)
        draft_matches = list(_ORIGINAL_DRAFT_RE.finditer(body))
        for claim_index, draft_match in enumerate(draft_matches):
            # A claim's own "verbatim" corroboration may sit in the next
            # ``\n\n``-delimited paragraph (the author's formatting choice,
            # not a second, unrelated claim), so the search window runs to
            # the next claim (or end of body), not just the current
            # paragraph.
            claim_end = (draft_matches[claim_index + 1].start()
                         if claim_index + 1 < len(draft_matches) else len(body))
            claim_text = body[draft_match.end():claim_end]
            if not re.search(r"\bverbatim\b", claim_text, re.I) or re.search(r"\bnot\s+verbatim\b", claim_text, re.I):
                complete = False
                continue
            # An unresolved claimed-author name proves nothing by itself,
            # but it must not short-circuit the cross-check below: the
            # claimed source commit's own trailer is independent evidence
            # regardless of whether the restoring message's wording for the
            # name even resolves.
            original_author = identity(draft_match.group(1))
            claimed_sha = draft_match.group(2)
            if not _commit_exists(claimed_sha, root):
                if original_author is not None:
                    writers.add(original_author)
                complete = False
                continue
            matched, mismatched, unresolved = _verbatim_status(commits[0], claimed_sha, changed_paths, root)
            if not matched:
                # Nothing at all corroborates the claim against real bytes:
                # either a confirmed mismatch (contradictory), or wholly
                # unresolved (unknown). A confirmed mismatch disproves the
                # claimed name outright, so it is not added for exclusion;
                # an unresolved claim is still safe to exclude on.
                complete = False
                if not mismatched and original_author is not None:
                    writers.add(original_author)
                continue
            # At least one changed path really does hold the claimed
            # source's exact bytes: real, per-file evidence of that
            # content's authorship, regardless of whether some other
            # changed path in the same commit mismatches or cannot be
            # resolved (which must still keep this commit from being a
            # clean, fully-verified restoration that expands admission).
            if mismatched or unresolved:
                complete = False
            # Independent evidence about who really produced this
            # verbatim-matching content: the claimed source commit's own
            # trailer, read directly rather than trusted via the restoring
            # commit's prose. A task receipt only corroborates the claim if
            # its self-reported agent actually agrees with that trailer; a
            # receipt's "agent" field is otherwise just as self-reported as
            # the prose and must not be trusted in place of this check.
            source_tags = _source_commit_agents(claimed_sha, root)
            source_authors = {identity(tag) for tag in source_tags} if source_tags else set()
            if original_author is not None:
                writers.add(original_author)
            writers |= receipted
            if not source_authors:
                # The source commit carries no committer identity of its
                # own at all, so there is nothing to corroborate the claim
                # against; stay unverified rather than trusting the prose
                # or a self-reported receipt.
                complete = False
                continue
            # Every name the source's own trailer actually carries is
            # independent evidence, not just whichever one happens to match
            # the restoring message's wording or a receipt's self-reported
            # agent.
            writers |= source_authors
            if receipted and not (receipted <= source_authors):
                # At least one receipted agent is not corroborated by the
                # source's own trailer at all: contradictory evidence, even
                # if some *other* receipted agent does happen to overlap
                # with it (a partial intersection is not full agreement).
                # Exclude every named candidate, but do not expand on
                # conflicting claims.
                complete = False
                continue
            if original_author is None or original_author not in source_authors:
                # The prose's claimed name (or its absence) disagrees with
                # the source's own trailer. Trust that commit's own
                # evidence over the restoring message's wording.
                complete = False
                continue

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
