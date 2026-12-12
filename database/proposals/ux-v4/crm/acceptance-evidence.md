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

## Candidate synchronization and verification

The status record for PR #76 reported a merge conflict after `dev` advanced to
`709fd0248cc4c36192ba7e34fcb3dc5531684b74` (UX4-DECISION, including the
prior Catalog and customer/profile contracts). Published CRM history is
preserved: `b0c2f14c284ca0cccca7202ce6157bf7c2648910` is the prior
non-rebased candidate, and this repair is a normal merge of that branch head
with `709fd02`. The only textual conflict was the generated
`api/schema-index.json`. The final source of truth is the combined
`api/build_contracts.py`; it retains `crm.source_rule_changed` /
`crm.source_generation_recorded` alongside the independently owned M01 and
M05 inputs. The generator rebuilt the OpenAPI, operation catalog, schema
index, registry, fixtures, schemas and examples. The exact post-merge
candidate SHA is locked through the same `UX4-CRM` status handoff; it must be
reviewed as a new SHA.

| Finding / acceptance item | Source basis and merge boundary | Current candidate result | Command / evidence | Open limitation |
| --- | --- | --- | --- | --- |
| PR #76 mergeability and generated contract parity | Merge `origin/dev` at `709fd02`; retain CRM, M01 and M05 inputs in `api/build_contracts.py`, then regenerate all derived contracts rather than hand-resolving JSON output. | PASS: 314 schemas, 182 paths, 197 operations and 59 events; no generated-input drift. | `python3 api/build_contracts.py`; `python3 scripts/check_contract_generator_parity.py`; `python3 scripts/validate_contracts.py`; `python3 scripts/validate_docs.py`; `python3 scripts/validate_sql.py`; `python3 scripts/check_public_repository.py`; `git diff --check` — all exit 0. | Provider contracts remain local/synthetic. |
| R1 recovery: historic rule / decision / cohort / assignment must survive restart and replay must not create another opportunity | `crm` durable SQLite repository plus M10 proposal and the public FastAPI recovery scenario remain unmodified by the merge. | PASS: old `3738334` probe was a failure as recorded above; repaired public-API regression passes. | `python3 -m pytest -q qa/test_ux_v4_crm.py::test_public_api_restart_preserves_source_history_and_rejects_duplicate_replay` — 1 passed. | PostgreSQL execution and RLS verification are NOT_RUN; no approved DB service exists in this VM. |
| S01–S07 conditions / consent / exclusion / version / maturity, fair same-source assignment, fixed offer and failed-upgrade retention | Existing CRM public behavior must remain after the shared-contract merge. `apps/api/src/modules/crm/README.md` now distinguishes default isolated memory tests from the opt-in recovery adapter, so it does not contradict R1. | PASS: normal and negative source-policy API regressions continue to pass. | `python3 -m pytest -q qa/test_ux_v4_crm.py tests/modules/crm` — 77 passed (one upstream TestClient deprecation warning). | External source mappings are still synthetic/TBD. |
| Cross-module composition on the merged application | New M01/M05 contracts must compose with the durable M10 recovery behavior. | PASS: all modules load with 59 event contracts; M01/M05 regression coverage and the entire QA suite pass. | `PYTHONPATH=apps/api/src python3 -m longhao_platform.main --check` — 14/14 loaded; `python3 -m pytest -q qa/test_ux_v4_decision.py qa/test_ux_v4_profile.py` — 34 passed; `python3 -m pytest -q qa` — 146 passed. | Browser/Windows acceptance was not run under VM restrictions. |
| Admin production compilation | The merged CRM and Catalog UI must compile with the repository's TypeScript toolchain. | BLOCKED, not passed: the workspace lacks `tsc`, before TypeScript compilation starts. | `npm run build --prefix apps/admin` — exit 127, `sh: 1: tsc: not found`. | Restore the approved frontend toolchain / hosted CI before declaring a production UI build. |

No preview, browser, product server, PostgreSQL service or external provider was
started in this VM. The source-rule recovery proof uses synthetic identities
and the local SQLite development/test repository only; it is not an external
integration or production-migration pass.

## Current `dev` synchronization repair

`origin/dev` advanced from the preceding CRM candidate base
`709fd0248cc4c36192ba7e34fcb3dc5531684b74` to
`603989e65c821688c131be695d36d8d7dcb6b1fc`. The published CRM candidate
`7abeb6502b5f6eef164c35397571ab61daf4dac2` was retained; this repair is a
normal merge, never a rebase or rewrite. The merge exposed generated-contract
conflicts because both paths independently extended `api/build_contracts.py`:
CRM supplies the source policy/recovery definitions and UX4-COMPLIANCE supplies
material/policy governance definitions. The repair boundary is the generator
input only: retain both additive blocks, then regenerate derived contracts.

| Finding / acceptance item | Source basis and repair boundary | Previous state → repaired result | Command / evidence | Open limitation |
| --- | --- | --- | --- | --- |
| PR #76 merge conflict and generated contract composition | Parents `7abeb650` and `603989e`; `api/build_contracts.py` now retains both CRM and compliance additive definitions. Generated `openapi.yaml` and `schema-index.json` are rebuilt, not hand-merged. | Previous candidate was marked `merge_conflict`; the merged tree has no conflict markers and includes both contract inputs. | `python3 api/build_contracts.py` → 335 schemas, 192 paths, 208 operations, 61 events, 208 fixtures; `python3 scripts/check_contract_generator_parity.py`; `python3 scripts/validate_contracts.py`; `python3 scripts/validate_docs.py`; `python3 scripts/validate_sql.py`; `python3 scripts/check_public_repository.py`; `git diff --check` — all exit 0. | Provider contracts are still local/synthetic. |
| CRM R1 recovery and UC-11–13 behavior after current-dev merge | Retained CRM public-API source-rule, source-generation and durable-recovery paths, plus combined application registry. | The branch predecessor could not be tested as a mergeable current-dev candidate; the repaired merged tree passes CRM coverage as part of the full QA suite. | `python3 -m pytest -q qa` — **159 passed**, 1 upstream TestClient deprecation warning, exit 0; `PYTHONPATH=apps/api/src python3 -m longhao_platform.main --check` — 14/14 modules loaded and 61 event contracts, exit 0. | PostgreSQL/RLS execution, browser acceptance, external providers and merge-SHA acceptance remain NOT_RUN. |
| Admin compilation | The merged admin registry and CRM UI must compile under the approved frontend toolchain. | Not evaluated by TypeScript: the workspace lacks the compiler before application compilation starts. | `npm run build --prefix apps/admin` — exit 127, `sh: 1: tsc: not found`. | Restore the approved frontend toolchain or use hosted CI; this is explicitly BLOCKED, not a pass. |

## Current `dev` synchronization — UX4-RESEARCH

`origin/dev` advanced again to
`40580f6fa31edaab01dfc6230ae7f4e3fb49aa00` (UX4-RESEARCH) while PR #76 was
open. GitHub reported the otherwise passing candidate
`184a856d9ad56c3dbce19d124472348552a9a32b` as `merge_conflict`; no reviewer
decision existed for that SHA. The repair is a normal merge of `origin/dev`,
not a rebase or rewrite of published CRM history. The only merge conflicts
were derived `api/openapi.yaml` and `api/schema-index.json`. The auto-merged
`api/build_contracts.py` retains both the M10 source-policy/recovery input and
the UX4-RESEARCH input; the generator then replaced both derived files.

| Finding / acceptance item | Source basis and repair boundary | Current result | Command / evidence | Open limitation |
| --- | --- | --- | --- | --- |
| PR #76 mergeability and both independently-owned generator inputs | Merge parents are `184a856` (CRM candidate) and `40580f6` (current `dev`). `api/build_contracts.py` contains all six CRM source operations, both CRM lifecycle events, and UX4-RESEARCH operations. | PASS: regenerated output contains 348 schemas, 197 paths, 213 operations, 61 events and 213 fixtures; no conflict markers or generator drift. | `python3 api/build_contracts.py`; direct catalog/registry invariant probe; `python3 scripts/check_contract_generator_parity.py`; `git diff --check` — all exit 0. | Provider interfaces remain local/synthetic. |
| R1 historic recovery and replay refusal after composed-runtime merge | `qa/test_ux_v4_crm.py::test_public_api_restart_preserves_source_history_and_rejects_duplicate_replay` crosses two fresh FastAPI compositions using the same opt-in durable M10 state. It verifies immutable rule/decision/cohort facts, source-event receipts, lifecycle/generation events, an empty replay result and unchanged opportunity count. | PASS: the exact public-API recovery regression passed on the merged tree. | `python3 -m pytest -q qa/test_ux_v4_crm.py::test_public_api_restart_preserves_source_history_and_rejects_duplicate_replay` — 1 passed, 1 upstream TestClient deprecation warning, 8.11s. | SQLite is a development/test adapter. PostgreSQL migration/RLS execution is NOT_RUN because no approved PostgreSQL service exists in this VM. |
| UC-11–13: S01–S07 rule/consent/exclusion/version/maturity, same-source fair allocation, duplicate-open suppression, fixed offer, failed-upgrade retention, and separated attribution roles | M10 source-policy/domain/service/API tests remain part of `qa`; the candidate still uses immutable source-decision/assignment snapshots and M10 conversion path rather than mutating contracts or entitlements. | PASS: full suite contains 164 passing tests; the focused CRM + research collection contains 82 tests. | `python3 -m pytest -q qa` — 164 passed, 1 upstream TestClient deprecation warning, 355.45s; `python3 -m pytest --collect-only -q qa/test_ux_v4_crm.py tests/modules/crm qa/test_ux_v4_research.py` — 82 tests collected. | The source system mapping, numerical thresholds and production policy approval remain TBD/synthetic. |
| Cross-module runtime, contracts, traceability and SQL proposal syntax | M10 joins the current 14-module composition with M07 research; generated API/event inputs, documentation and M10/M07 SQL proposals are checked without starting a product service. | PASS: 14/14 modules loaded, release gate ready; 213 operations, 348 schemas, 61 event contracts; docs, SQL and targeted public-repository checks all pass. | `PYTHONPATH=apps/api/src python3 -m longhao_platform.main --check`; `python3 scripts/validate_contracts.py`; `python3 scripts/validate_docs.py`; `python3 scripts/validate_sql.py`; `python3 scripts/check_public_repository.py` — all exit 0. | SQL syntax validation does not execute PostgreSQL/RLS. It is not external provider validation. |
| Admin production compilation | CRM and merged research UI must compile under the approved TypeScript toolchain. | BLOCKED, not passed: compilation cannot start because this worktree has no `tsc`. | `npm run build --prefix apps/admin` — exit 127, `sh: 1: tsc: not found`. | Restore the approved frontend toolchain or obtain hosted CI evidence; browser/Windows acceptance remains NOT_RUN under VM restrictions. |

## Current `dev` synchronization — UX4-SERVICE

`origin/dev` next advanced to
`73c335560a7461256b9e93f55dcd71f62df2d122` (UX4-SERVICE) while PR #76 was
still open. GitHub consequently marked the published CRM candidate
`a39453b86c45ed849199d6b03db165af45e5a71d` as `merge_conflict`. The repair
preserves that published history: merge commit
`9f78ff403e993cc2fbfa77ef9a4a4f18902c8043` has parents `a39453b` and
`73c3355`; it is not a rebase, reset, amend or force push. The merge conflicts
were limited to derived `api/openapi.yaml` and `api/schema-index.json`.
`api/build_contracts.py` auto-composed both the owned CRM source-policy inputs
and the independently owned M13 fulfillment inputs, so those derived files
were regenerated rather than manually spliced.

| Finding / acceptance item | Source basis and repair boundary | Old state → repaired result | Command / evidence | Open limitation |
| --- | --- | --- | --- | --- |
| PR #76 merge conflict; CRM lifecycle and M13 fulfillment contract composition | Parents `a39453b` / `73c3355`; retain M10 `crm.source_rule_changed` and `crm.source_generation_recorded`, add M13 `support.service_fulfilled`, then regenerate only generated API/event outputs. | GitHub reported the published candidate unmergeable. The merge has no conflict markers and produces 352 schemas, 198 paths, 215 operations, 62 events and 215 fixtures with all three event contracts present. | `python3 api/build_contracts.py`; `python3 scripts/check_contract_generator_parity.py`; `git diff --check` — exit 0. | Provider contracts remain local/synthetic. |
| R1 recovery plus UC-11–13 behavior after current-dev merge | The composed runtime retains durable M10 receipts, source generations, rule decisions and assignment/cohort snapshots; tests invoke the formal FastAPI/module paths rather than copying business logic. | PASS: restart/replay, S01–S07 conditions/consent/exclusions/version/maturity, fair same-source allocation, duplicate-open suppression, fixed offers, failed-upgrade retention and role separation remain covered. | `python3 -m pytest -q qa/test_ux_v4_crm.py tests/modules/crm` — **77 passed**, 1 upstream TestClient deprecation warning, 33.45s. | PostgreSQL/RLS execution is NOT_RUN: no approved database service is available in this VM. |
| Cross-module load and regression after M13 addition | The full composed application must load the 14 modules and retain the existing M10 public behavior while service fulfillment is present. | PASS: 14/14 modules load with 62 event contracts; all local QA scenarios pass. | `PYTHONPATH=apps/api/src python3 -m longhao_platform.main --check` — ready, 14/14; `python3 -m pytest -q qa` — **168 passed**, 1 upstream TestClient deprecation warning, 359.57s. | Browser/Windows interaction and external-provider checks are NOT_RUN under VM restrictions. |
| Contract, documentation, SQL and public-repository validation | Generated inputs and current repository proposals must remain compatible after regeneration. | PASS: 215 operations, 352 schemas, 62 event contracts, 412 positive and 455 negative schema cases. | `python3 scripts/validate_contracts.py`; `python3 scripts/validate_docs.py`; `python3 scripts/validate_sql.py`; `python3 scripts/check_public_repository.py` — all exit 0. | SQL validation is syntax-only; it does not execute PostgreSQL/RLS. |
| Admin production compilation | The synchronized CRM admin surface should compile under the approved frontend toolchain. | BLOCKED, not passed: compilation stops before application TypeScript runs. | `npm run build --prefix apps/admin` — exit 127, `sh: 1: tsc: not found`. | Restore the approved frontend toolchain or obtain hosted CI evidence; do not treat the absent compiler as an application pass. |

No product server, preview/browser service, Docker Compose stack, PostgreSQL
service or external provider was started for this repair. The final candidate
layers this evidence record over merge commit `9f78ff4`; required
merge-SHA acceptance remains a lifecycle gate and is not claimed here.
