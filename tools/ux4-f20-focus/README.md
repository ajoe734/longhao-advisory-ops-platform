# UX4-UAT-F20-FOCUS-DEV: Windows focus forensics and receipt tooling

Development-only tooling for the **UX4-UAT-F20-FOCUS** card (PR #117,
"查原與交接刷新時保留佇列鍵盤焦點" - preserve queue keyboard focus across
refresh for query-original and handoff).

**This tool does not replace that card's acceptance.** The original card's
`operational_acceptance_sha` and `ux_v4_acceptance_report` stay empty until a
real Windows run happens on the existing authorized desktop and is
independently reviewed. A green exit code from this tool is a *smoke* result
scoped to one fixed PR; it is never self-declared acceptance evidence, and
the receipt it writes enforces that (`acceptance` is always `"pending"`).

This card (`UX4-UAT-F20-FOCUS-DEV`) only builds and offline-tests the tool.
It does not run it, does not touch the original card's artifacts
(`RecoveryWorkbench.tsx`, `recovery-return-focus.mjs`, `view.ts`,
`qa/test_ux_v4_recovery.py`), and does not perform the Windows run itself -
that is scheduled separately against this tool's reviewed candidate.

## What it verifies, and what it does not

PR #117 is fixed as two commits:

- `M` (merge): `023a7f0279880436335ec121d4e6e81297397553` - the squash commit
  already on `dev`.
- `C` (candidate): `40673a961a5fb30d9df5776b551086196196a374` - the last
  pre-squash commit on the PR branch.

Before doing anything else, `run_windows.py` runs `verify_binding()`, which:

1. requires both objects to exist locally, attempting a `git fetch origin
   <sha>` on a miss and refusing to continue (never silently skipping the
   check) if the object is still missing afterward;
2. requires `M` to be reachable on `origin/dev` (it was actually merged);
3. requires `C` to **not** be reachable on `origin/dev` (it is the pre-merge
   branch head, not a second independent merge);
4. requires `M`'s commit subject to literally name `fix(UX4-UAT-F20-FOCUS)`
   and PR `#117`;
5. requires `M` to be a single-parent squash commit;
6. requires `C` and `M` to share a common ancestor that is itself reachable
   on `origin/dev` (real shared lineage, not a coincidentally-matching
   unrelated commit);
7. requires `C` and `M` to agree exactly (`git diff --exit-code`) on the two
   files this PR touched - `RecoveryWorkbench.tsx` and
   `recovery-return-focus.mjs`. Squash-merge means their *full* trees
   generally differ (other `dev` commits landed in between), so tree
   equality is checked only on the paths this PR actually changed, not the
   whole tree.

Any failure raises `BindingError` and the run stops before touching the
product, a server, or a browser. This logic is exercised directly against
this repository's real git history in `test_runner.py`
(`VerifyBindingOnRealRepo`) and against forced failure tables for every
rejection path above.

## What a real (Windows) run does

1. **Export** `M` with `git archive` into a fresh directory under the
   evidence folder. The export is the *only* source of product code and
   fixtures used from here on - nothing is imported from whatever `dev`
   currently has checked out, and the tool's own version (`tool_sha` in the
   receipt) is recorded separately from the product version (`product.*`).
2. **Build** `apps/admin` inside that export (`npm install && npm run
   build`), logged to `build.log`.
3. **Serve**: boot the real backend from the export
   (`PlatformRuntime.bootstrap()` / `create_app()`), force the official M09
   synthetic channel-send provider to return `timeout`
   (`world.service("M09", "channel_send").send = ...`, the same mechanism
   `apps/admin/tests/serve-workbench.py` uses for its own fixtures), and
   seed N (`--rows`, default 12) research publications through the
   product's own synthetic seeding API (`longhao_platform.synthetic_seed`,
   `Seeder`/`publish_research`). Each one lands in
   `/api/v1/operations/recovery?kind=delivery&state=unknown` through the
   real domain flow - there is no seeding shortcut that writes recovery rows
   directly. The server then listens on a loopback port serving both the
   API and the built admin SPA (`LONGHAO_ADMIN_ROOT`), exactly like the
   product does in production.
4. **Browser** (`browser.mjs`, Playwright, Microsoft Edge via the `msedge`
   channel - resolved from the *export's* own `apps/admin/node_modules`,
   not an ambient copy): navigates to
   `/admin/?as=delivery-operator#/operations/jobs` and runs the forensics
   protocol below.
5. **Receipt**: every file written under the evidence directory (except
   the throwaway `export/` product checkout) is sha256-digested into
   `receipt.json`.

### Focus-forensics protocol

For each of `query_original` and `handoff`, once each:

- focus the action button, press **Enter**, and **immediately** (no wait in
  between) press **Shift+Tab** - this is a race against the app's own
  defensive focus handling, not a scripted handoff, and the tool records
  whatever actually happens rather than asserting a fixed expectation;
- record the real `document.activeElement` id and a timestamp right as the
  POST response is observed (`post_response` event) - an external observer
  cannot freeze the page's JS at the exact pre-200 microtask, so this is the
  earliest point the automation can read focus around that response, and
  the README says so rather than overclaiming precision;
- record the visible focus once the queue has refetched and settled
  (`after_refresh` event), without assuming the restored target is simply
  "whatever reload used to focus" - the previous station is read, never
  hardcoded.

Also covered in the same run: a user manually refocusing the search input
while a reload is in flight must not be overridden when the reload
completes; closing the detail panel returns focus to the row that opened it
when that row is still present; filtering the queue so the previously-open
row disappears must fall back visibly to the queue heading (not to nothing,
and not an exception); and both scroll containers (`.recovery-scroll` and
`window`) are forced to a nonzero position before each action so restoration
is actually exercised.

All of the above is recorded in `events.jsonl` (one JSON object per line) and
summarized with pass/fail booleans in `browser.json`'s `checks` map, which
`run_windows.py` folds into `receipt.json`.

## Evidence layout

```
evidence/f20-focus-<timestamp>/
  receipt.json       # schema UX4-F20-FOCUS-DEV/1 - see inspect_receipt.py
  build.log          # npm install / npm run build output
  browser.log        # browser.mjs stdout/stderr
  events.jsonl       # one JSON event per forensics step, with timestamps
  browser.json        # {base_url, rows, checks, images: {name: sha256}}
  01-queue-loaded.png, 02-detail-opened.png, ... # screenshots
  failure.txt         # only present if the run failed; records the stage and error
  export/             # the git-archive product checkout; NOT digested into the receipt
```

`receipt.json` always carries:

- `tool_version` / `tool_sha` - this tool's own version, never the product's;
- `product` - the verified `M`/`C` binding (merge/candidate sha, PR number,
  tree, common ancestor, subject);
- `environment` - OS, Python, Node, npm versions and hostname;
- `outcome` - `"passed"`, `"failed"`, or `"not_executed"`;
- `windows_executed` - whether this was a real run on a Windows desktop.
  A receipt with `windows_executed: false` can only ever have
  `outcome: "not_executed"` - it is structurally impossible for an
  offline/dev invocation to masquerade as a passed or failed forensics
  attempt;
- `acceptance` - always `"pending"`. This tool never writes anything else
  here, by design.

A failed run still writes `receipt.json` and keeps every file it managed to
produce before failing (`failure.txt` records the stage and error) - nothing
is deleted on failure, so a reviewer can see exactly how far the run got.

## Independent verification (`inspect_receipt.py`)

Reviewers check a receipt without re-running anything:

```
python3 tools/ux4-f20-focus/inspect_receipt.py <evidence_dir>
```

This is fully standalone (no git, network, browser, or server) and rejects:
a missing `receipt.json`; a product binding that is not the fixed PR #117
`M`/`C` pair (`--allow-other-pr` opts out, for debugging only); any
referenced evidence file (screenshot, log, event stream) that is missing on
disk; any evidence file whose current sha256 no longer matches the digest
the receipt recorded (tampering, including modification after the fact);
an `outcome`/`windows_executed` combination that contradicts itself; and any
receipt that does not read `acceptance: "pending"`.

## Running on Windows

Prerequisites, matching the existing authorized desktop environment used for
this kind of UAT forensics: Git, 64-bit Python 3.12, Node ≥ 22, npm,
Microsoft Edge Stable installed in a standard location, a visible (headed)
desktop, and no pre-set `LONGHAO_*` environment overrides.

```
python3 tools/ux4-f20-focus/run_windows.py
```

Defaults to the fixed PR #117 `M`/`C` pair and 12 synthetic rows, and creates
a new timestamped directory under `./evidence/`. Pass `--repo`, `--merge-sha`,
`--candidate-sha`, `--rows`, or `--out` to override; `--allow-non-windows`
only exists for developing this tool itself off-Windows and forces
`windows_executed: false` / `outcome: not_executed` regardless of what the
rest of the pipeline did, so that kind of run can never be read as real
forensics evidence.

## Offline tests (this VM; no server or browser)

```
python3 tools/ux4-f20-focus/test_runner.py
```

This restricted VM does not start product servers or a browser, so this is
the only check that runs here. It covers, per this card's acceptance
requirement for new code:

- **錯版** (wrong version/relationship): identical or malformed shas, a
  candidate already reachable on `dev`, a merge subject naming the wrong
  PR, and a candidate/merge pair that disagrees on the PR's own artifact
  paths - all rejected by `verify_binding`; a receipt bound to a different
  PR/SHA pair - rejected by `inspect_receipt.verify_receipt`.
- **缺物件** (missing git object): a missing commit that also fails to
  fetch - `ensure_object` fails closed rather than skipping the check.
- **缺圖** (missing evidence file, e.g. a screenshot): a receipt referencing
  a file that is not on disk - rejected.
- **摘要竄改** (tampered digest): an evidence file modified after its
  digest was recorded, and a digest hand-edited in the receipt - both
  rejected.
- **未執行** (never run): a receipt with `windows_executed: false` is only
  accepted with `outcome: "not_executed"`; any other combination, or a
  self-declared `acceptance`, is rejected.
- **失敗留件** (failure keeps its evidence): a `outcome: "failed"` receipt
  with real evidence beside it (including `run_windows.write_receipt`'s own
  behavior on a simulated failure) is still accepted as a valid, inspectable
  receipt - failing is not data loss.

`VerifyBindingOnRealRepo` also runs `verify_binding()` against this
repository's actual git history (not a mock) whenever `origin/dev` is
available, so the fixed PR #117 binding is proven against real history, not
only against hand-built failure tables.

`export_product()` is additionally exercised directly against this repo's
real git history (`git archive` + extraction, no build/server/browser) as
part of developing this tool; that check is a plain repository read and
does not start anything.
