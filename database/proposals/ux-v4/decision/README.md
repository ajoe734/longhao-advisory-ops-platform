# UX4-DECISION durable inbox proposal

`M05/002_decision_inbox.sql` is the M05-owned PostgreSQL target for UC-05.
The local synthetic adapter in `modules/decision/repository.py` uses SQLite
with equivalent decision-case, receipt, quarantine, audit and outbox tables so
restart tests execute a real transaction boundary. It only uses synthetic
identities and sources. Production adoption requires the data steward to assign
a migration sequence, add RLS/grants, and verify the same uniqueness and
rollback behavior against PostgreSQL.

## Repair evidence

| Finding / acceptance | Source and repair boundary | Old reproduction → repaired result | Command and evidence | Remaining production setting |
| --- | --- | --- | --- | --- |
| P1: ordinary local restart lost accepted cases and idempotency receipts when `LONGHAO_DECISION_SQLITE_PATH` was unset. | `modules/decision/synthetic.py`: retain the existing SQLite schema and transaction code; select a durable ignored repo-local default path, with `:memory:` retained only where the pytest `platform` fixture explicitly asks for isolation. | `1d6ce0e`: second normal `PlatformRuntime.bootstrap()` returned `404 DECISION_CASE_NOT_FOUND` for a case accepted through the public router. Repair: the same public-HTTP case recovered the case and replayed its receipt after a second normal boot. | Old: `PYTHONPATH=apps/api/src python3 -m pytest -q qa/test_ux_v4_decision.py::test_default_development_sqlite_path_survives_restart_without_environment_override` → `1 failed` (2026-12-12). Repair: the same command plus the complete `qa/test_ux_v4_decision.py` suite → `21 passed` (2026-12-12). | Synthetic SQLite is local-only. Production still requires the assigned M05 PostgreSQL migration, RLS/grants and provider contract verification. |
