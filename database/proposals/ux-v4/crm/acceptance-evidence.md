# UX4-CRM acceptance and R1 recovery evidence

Task: `UX4-CRM`
Original review candidate: `3738334f462458b971cddfb2bb223bc70856f592` (PR #61)
Repair branch/base: `codex/ux4-crm` / `origin/dev`

This record preserves the R1 finding rather than replacing it with a generic
"fixed" claim. Command results below are synthetic-local evidence only; no
production provider or PostgreSQL instance was used.

| Finding / acceptance item | Source basis and repair boundary | Old reproduction → repaired result | Command / evidence | Open limitation |
| --- | --- | --- | --- | --- |
| R1: restart lost rule lifecycle, source signal decisions, assignments and historical cohort facts; a replay could recreate opportunity records | `plugin.register` recreated `InMemoryRepository`; `StoreState.source_rules/source_decisions/source_assignments` were transient. Repair adds opt-in development/test `SqliteRepository`, source-event receipts, durable generation records, source lifecycle/generation outbox, and production M10 projection proposal `002_source_policy_recovery.sql`. | Old candidate created six S01 decisions but a new FastAPI runtime returned zero (`before=6 after_restart=0`, assertion failed). Repair regression starts a fresh runtime against the same durable M10 state and requires identical rule/decision/cohort views plus an empty replay result and unchanged opportunity count. | Old: one-off FastAPI probe against `3738334` (see worker log, `AssertionError: R1 expected durable CRM source decisions across restart`). New: `python3 -m pytest -q qa/test_ux_v4_crm.py::test_public_api_restart_preserves_source_history_and_rejects_duplicate_replay`. | Local SQLite proves recovery semantics only. PostgreSQL proposal has not run because this VM has no approved PostgreSQL service; provider inputs remain synthetic. |
| S01–S07 source conditions, consent/exclusions, version/maturity facts; same-source fair assignment and duplicate-open suppression | `apps/api/src/modules/crm/{source_policy.py,ux_sources.py}` snapshots initial rule before a command, persists source event identity and keeps assignment/maturity cohort facts with the original decision. | Existing UC-11 negative/positive API test remains required after repair. | `python3 -m pytest -q qa/test_ux_v4_crm.py` (record final result below before handoff). | Real source system mapping is pending; settings stay synthetic/TBD, not production policy. |
| Same source/offer/rule/version/mature cohort comparison and historical rules | `SourceDecision` retains rule/generation reference; `SourceAssignment` retains evaluated offer/maturity. `crm.source_rule_version`, generation, receipt, decision and assignment tables describe the production projection. | The restart test checks approved version 2 and rule-1 cohort records survive together. | Same restart regression; migration content check via `database/tools/verify_database.py` when applicable. | PostgreSQL migration execution is NOT_RUN. |
| Rule lifecycle and source-generation audit/outbox atomicity | `change_source_rule` emits `crm.source_rule_changed`; `generate_source` emits `crm.source_generation_recorded` in the same repository callback that records idempotency/audit and source facts. Generated event schemas/registry are authoritative. | Restart regression asserts both event types survive recovery. | `python3 api/build_contracts.py`; event registry/schema parity validation recorded with final check results. | External event broker publish is not exercised; local world is a synthetic consumer. |
| Fixed offers, failed upgrade preserves original service, and maintenance/facilitator/recipient separation | Existing source-case commands retain fixed offer snapshots and do not mutate upstream contract/entitlement on `close_failed`; ownership/conversion/commission refs remain distinct. | Covered by existing composed API regressions. | `python3 -m pytest -q qa/test_ux_v4_crm.py` (record final result below). | Windows/browser interaction verification remains for the approved admin UI. |

## Synchronization and final-candidate verification

PR #76 became unmergeable only because `dev` gained the independent UX4-MEMBER
merge. Published history was preserved: `9fab6b0231d1d331f4d2f8fc2adb9f4de57c9b68`
is the non-rebased merge of `origin/dev` into the CRM branch. It retains both
the CRM source-policy inputs and UX4-MEMBER inputs in `api/build_contracts.py`,
then regenerates the contract artifacts. The closeout commit that contains
this evidence is the final candidate recorded separately by the machine-status
handoff; it is a documentation-only descendant of that synchronized code SHA.

- Candidate branch: `codex/ux4-crm`; final immutable SHA: machine-status
  handoff after this closeout commit.
- Contract/generated artifacts: PASS on `9fab6b0` — `python3
  api/build_contracts.py` generated 274 schemas, 168 paths, 183 operations and
  51 events; `python3 scripts/check_contract_generator_parity.py`,
  `python3 scripts/validate_contracts.py`, `python3 scripts/validate_docs.py`,
  `python3 scripts/validate_sql.py`, `python3 scripts/check_public_repository.py`,
  `git diff --exit-code --` generated outputs, and `git diff --check` all
  passed.
- Repair reproduction and CRM behavior: PASS on `9fab6b0` — `python3 -m
  pytest -q qa/test_ux_v4_crm.py::test_public_api_restart_preserves_source_history_and_rejects_duplicate_replay`
  (1 passed) and `python3 -m pytest -q qa/test_ux_v4_crm.py` (7 passed, one
  upstream FastAPI/TestClient deprecation warning). `python3 -m pytest -q
  tests/modules/crm` passed 70 tests.
- Broader merge regression: PASS on `9fab6b0` — `python3 -m pytest -q
  qa/test_ux_v4_member_portfolio.py` passed 5 tests; `node
  apps/admin/tests/member-portfolio-client.test.mjs` passed 3 tests; and
  `python3 -m pytest -q qa` passed 106 tests (one upstream FastAPI/TestClient
  deprecation warning). `PYTHONPATH=apps/api/src python3 -m
  longhao_platform.main --check` reported 14/14 loaded modules and 51 event
  contracts.
- Admin production build: BLOCKED, not passed — `npm run build --prefix
  apps/admin` stopped before TypeScript compilation because this worktree has
  no `tsc` executable (`sh: 1: tsc: not found`). The runnable Node client
  regression above passed; no preview, browser, or production server was
  started under the VM restriction.
- PostgreSQL migration execution: NOT_RUN — no approved PostgreSQL service is
  available in this VM. `002_source_policy_recovery.sql` received syntax-only
  validation; this is not a runtime/RLS migration claim.
