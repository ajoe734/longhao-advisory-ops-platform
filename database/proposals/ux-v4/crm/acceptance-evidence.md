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
`e40ab478712f10dc909faa401ab33b5040863942` (UX4-CATALOG). Published CRM
history is preserved: `9fab6b0231d1d331f4d2f8fc2adb9f4de57c9b68` is the prior
non-rebased UX4-MEMBER synchronization, and this repair is a normal merge of
that branch head with `e40ab47`. The only textual conflict was the generated
`api/schema-index.json`. The final source of truth is the combined
`api/build_contracts.py`; it retains both `crm.source_rule_changed` /
`crm.source_generation_recorded` and the independent Catalog inputs. The
generator then rebuilt the OpenAPI, operation catalog, schema index, registry,
fixtures, schemas and examples. The exact post-merge candidate SHA is locked
through the same `UX4-CRM` status handoff; it must be reviewed as a new SHA.

| Finding / acceptance item | Source basis and merge boundary | Current candidate result | Command / evidence | Open limitation |
| --- | --- | --- | --- | --- |
| PR #76 mergeability and generated contract parity | Merge `origin/dev` at `e40ab47`; keep the CRM and Catalog `api/build_contracts.py` inputs, then regenerate all derived contracts rather than hand-resolving JSON output. | PASS: 288 schemas, 174 paths, 189 operations and 58 events; no generated-input drift. | `python3 api/build_contracts.py`; `python3 scripts/check_contract_generator_parity.py`; `python3 scripts/validate_contracts.py`; `python3 scripts/validate_docs.py`; `python3 scripts/validate_sql.py`; `python3 scripts/check_public_repository.py`; `git diff --check` — all exit 0. | Provider contracts remain local/synthetic. |
| R1 recovery: historic rule / decision / cohort / assignment must survive restart and replay must not create another opportunity | `crm` durable SQLite repository plus M10 proposal and the public FastAPI recovery scenario remain unmodified by the merge. | PASS: old `3738334` probe was a failure as recorded above; repaired public-API regression passes. | `python3 -m pytest -q qa/test_ux_v4_crm.py::test_public_api_restart_preserves_source_history_and_rejects_duplicate_replay` — 1 passed. | PostgreSQL execution and RLS verification are NOT_RUN; no approved DB service exists in this VM. |
| S01–S07 conditions / consent / exclusion / version / maturity, fair same-source assignment, fixed offer and failed-upgrade retention | Existing CRM public behavior must remain after the shared-contract merge. | PASS: normal and negative source-policy API regressions continue to pass. | `python3 -m pytest -q qa/test_ux_v4_crm.py` — 7 passed (one upstream TestClient deprecation warning); `python3 -m pytest -q tests/modules/crm` — 70 passed. | External source mappings are still synthetic/TBD. |
| Cross-module composition on the merged application | New Catalog contracts must not prevent the operational platform from loading. | PASS: all modules load with the combined 58 event contracts; independent Catalog API regressions also pass. | `PYTHONPATH=apps/api/src python3 -m longhao_platform.main --check` — 14/14 loaded; `python3 -m pytest -q qa/test_ux_v4_catalog.py` — 6 passed; `node apps/admin/tests/member-portfolio-client.test.mjs` — 3 passed; `python3 -m pytest -q qa` — exit 0. | Full QA command completed locally; browser/Windows acceptance was not run under VM restrictions. |
| Admin production compilation | The merged CRM and Catalog UI must compile with the repository's TypeScript toolchain. | BLOCKED, not passed: the workspace lacks `tsc`, before TypeScript compilation starts. | `npm run build --prefix apps/admin` — exit 127, `sh: 1: tsc: not found`. | Restore the approved frontend toolchain / hosted CI before declaring a production UI build. |

No preview, browser, product server, PostgreSQL service or external provider was
started in this VM. The source-rule recovery proof uses synthetic identities
and the local SQLite development/test repository only; it is not an external
integration or production-migration pass.
