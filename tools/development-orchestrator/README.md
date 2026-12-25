# Development Orchestrator

This directory contains the development control plane used to dispatch workers,
observe lane health, and expose the local operations dashboard. It is tooling
for repository development and is not part of the product runtime.

Run its complete test suite from the repository root:

```bash
python3 -m unittest discover -s tools/development-orchestrator -p 'test_*.py'
```

## Claude permission MCP stdio

`claude_permission_prompt_mcp.py` reads and flushes UTF-8 JSON-RPC messages
delimited by newlines, as required by the
[MCP stdio transport specification](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports#stdio).
The first message selects framing for that subprocess session. Existing
`Content-Length` callers retain header-framed responses with UTF-8 byte lengths;
framing cannot change mid-session. Notifications receive no response. Message
bodies are limited to 1 MiB and legacy headers to 8 KiB. Malformed, oversized or
truncated frames close the transport with a diagnostic on stderr and a nonzero
exit; clean EOF exits successfully. Protocol stdout contains only responses.

This codec does not change `evaluate_tool_request`, approval queue decisions,
request-specific `remember=false`, or task/reviewer/candidate/generation fences.
An initialize success grants no approval and does not resume a deferred worker.
Run the hermetic codec, subprocess and decision regressions with:

```bash
python3 -m unittest discover -s tools/development-orchestrator -p 'test_claude_permission_prompt_mcp.py' -v
```

## Approval code follows the dispatcher

A Claude worker is judged by two programs: the `permission_broker.py` hook named
in `.claude/settings.local.json` and the `claude_permission_prompt_mcp.py` bridge
named in the MCP config. Both come from the release that launched the worker,
whatever state the canonical checkout is in.

`bind_approval_release` (`provider_permissions.py`) runs for every new or resumed
Claude process. It takes the directory the running dispatcher was itself loaded
from, stamps it into the worker as `ORCH_APPROVAL_TOOL_ROOT`, and passes an MCP
config copy under `.orchestrator/approval-mcp/` that names the same directory.
The hook command in the settings file reads that variable and names no release.

| Situation | Approval code used | `reason` in the activity log |
| --- | --- | --- |
| Synced hook | dispatcher's release, hook and bridge | none |
| Settings missing, unreadable or without the hook | dispatcher's release; the hook is passed with `--settings` | `hook_not_installed` |
| Hook still names a fixed directory (not yet synced) | that directory, hook and bridge | `hook_pinned_to_other_version` |
| Hooks name different or unreadable directories | none, every tool call is denied | `hook_version_undetermined` |
| The chosen directory cannot load the approval code | none, every tool call is denied | `approval_runtime_unusable` |
| The MCP config copy cannot be written | none, every tool call is denied | `approval_mcp_config_unwritable` |

If files disappear after launch, the hook exits 2 and Claude Code blocks the call.
Interactive sessions carry no `ORCH_RUN_ID` and keep using the canonical checkout.

**Why this cannot drift like `current` did.** A sync run from a release copy once
wrote `.artifacts/releases/current/...` into the settings file. That gave a second
release pointer a consumer nobody maintained, and it drifted from `active`. Now no
stored file selects a version: the settings name none, the binding is computed from
the loaded code at each launch, and `active` remains the only selector. Do not write
a release path or a pointer into the settings file or the base MCP config.

**A running worker keeps its version.** Its environment and its MCP config copy do
not change when `active` moves or the dispatcher restarts. `release-lifecycle.py
prune` keeps such a release and reports it as `in_use_by_worker`.

Warnings are `approval_release_mismatch` entries carrying `approval_tool_root` and
`dispatcher_tool_root`. The worker record keeps `metadata.approval_tool_root`.

```bash
grep '"type": "approval_release_mismatch"' <canonical-root>/ai-activity-log.jsonl | tail
```

### Enabling it (maintainer, once per host)

The first release with this code needs one settings sync. Later releases need only
the usual activation. Steps 1 and 2 may run in either order: until both are done,
workers keep the canonical hook and bridge as a pair.

1. Activate the release and restart the dispatcher as described under
   "Reviewed tooling activation boundary".
2. Sync the hook from that release. `--check` prints the desired settings without
   writing. `--apply` also updates the workspace and Gemini settings and merges the
   allow, ask and deny rules, so read the `--check` output first. It backs up all
   three files to `.orchestrator/backups/<timestamp>` and prints that path.

   ```bash
   export ORCH_STATUS_ROOT=<canonical-root>
   SYNC=<canonical-root>/.artifacts/releases/<orchestrator-release>/tools/development-orchestrator/sync_provider_permissions.py
   python3 "$SYNC" --check
   python3 "$SYNC" --apply
   ```

3. Let a new worker start. Confirm that it adds no `approval_release_mismatch`
   entry, that its `metadata.approval_tool_root` is the new release, and that one
   request creates one approval.
4. Leave any hand-copied approval files in the canonical checkout until no worker
   launched before step 2 is running. After that no worker uses them, but a rollback
   to a release without this binding does.

### Rolling back

Activate the previous release and restart the dispatcher. Leave the settings file
alone: a dispatcher without the binding sets no variable, so its workers take the
hook and the bridge from the canonical checkout, as before. That checkout must then
hold approval code that queues each request once (`76c2e102` or later).

Restore the settings file only if the hook command itself is at fault, and only
when no bound worker is running. Claude Code can reload hooks in a live session,
which would pair an old hook with a newer bridge. `sync_provider_permissions.py
--rollback` restores the latest backup and discards rules remembered since then.

## Reviewed tooling activation boundary

A source fix follows the normal task branch, exact-SHA review, matching CI,
protected merge and task acceptance lifecycle. A running supervisor and its
workers remain pinned to their existing release until coordinated activation;
merging source alone does not repair their loaded tooling.

After review and CI, a maintainer prepares a new detached immutable release
worktree from the merged `origin/dev` commit and verifies its full source SHA
and bridge hash. `bin/release-lifecycle.py --repo-root <canonical-root> activate
<orchestrator-release>` runs that artifact's orchestrator tests, checks integration
branch reachability, and atomically updates the `active` selector with an audit
record. `systemd/longhao-supervisor-release-pointer.conf` selects that release on
service startup. Existing processes still require a separately coordinated safe
transition and fresh initialize/approval evidence. Never edit an active release
in place. A bounded codec repair does not authorize activation, supervisor
restart, worker termination, config changes or product deployment; record the
old release identity and outstanding maintainer continuation when it stays live.

## Scratch space

Worker leftovers in the shared temp directory belong to the supervisor. Do not
add host timers or scripts for them; change `supervisor.scratch_cleanup`.

- Each worker launch gets its own `TMPDIR` (`/tmp/orch-<id>`). It is removed
  `run_dir_idle_hours` after the last change once the run is over.
- Every `interval_seconds` the supervisor starts `bin/scratch-cleanup.py`,
  which removes other top-level entries idle for `idle_hours`. Entries that a
  process uses and linked git worktrees are always kept. Unsaved git work and
  paths named in the board or runtime state are kept until
  `protected_idle_hours`. `exclude` adds name patterns to the built-in list.
- The newest `pytest_keep_runs` pytest runs are kept.

The section is off when absent and is read at supervisor start. The last result
is `disk_guard.scratch_cleanup` in the runtime state, and removed entries are
listed in `.orchestrator/scratch-cleanup/<date>.jsonl`. To preview the policy
without deleting anything:

    python3 tools/development-orchestrator/bin/scratch-cleanup.py --config .orchestrator/config.json

## CI boundary

Pull requests to `dev` that change only development-orchestrator paths or
documentation use the tool-only CI path. That path runs the orchestrator test
suite and the stable aggregate checks while skipping product build, product
test, and product E2E jobs.

Mixed changes, unknown paths, workflow or classifier changes, pushes, and pull
requests to other base branches fail closed to the full product CI path. The
canonical branch policy and required checks are documented in
[`docs/ops/branch-strategy.md`](../../docs/ops/branch-strategy.md).
