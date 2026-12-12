# UX4-DECISION durable inbox proposal

`M05/002_decision_inbox.sql` is the M05-owned PostgreSQL target for UC-05.
The local synthetic adapter in `modules/decision/repository.py` uses SQLite
with equivalent decision-case, receipt, quarantine, audit and outbox tables so
restart tests execute a real transaction boundary. It only uses synthetic
identities and sources. Production adoption requires the data steward to assign
a migration sequence, add RLS/grants, and verify the same uniqueness and
rollback behavior against PostgreSQL.
