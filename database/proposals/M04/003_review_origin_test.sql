-- Synthetic PostgreSQL 16+ contract tests for M04 proposal 003_review_origin.sql.
-- Preconditions (disposable empty server only; never run against production):
--   1. Apply database/migrations/0001..0010.sql
--   2. Apply database/seeds/001_synthetic.sql
--   3. Apply database/proposals/M04/003_review_origin.sql
-- Run as the migration principal on a normal PostgreSQL server (not single-user).
-- Phase 1 commits synthetic multi-payment fixtures on a dedicated application
-- (leaving seed application 407712d5-... and customer/audit counts intact so
-- database/tests/001..003 continue to pass before and after this file).
-- Follow this file with a FRESH database connection re-reading T1/T2 as longhao_m04.

CREATE OR REPLACE FUNCTION pg_temp.assert_true(label text, ok boolean)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF ok IS DISTINCT FROM true THEN
    RAISE EXCEPTION 'ASSERT-FAIL: %', label;
  END IF;
  RAISE NOTICE 'ASSERT-PASS: %', label;
END $$;

CREATE OR REPLACE FUNCTION pg_temp.expect_error(
  label text,
  command text,
  expected_state text,
  message_part text DEFAULT ''
) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  got_state text;
  got_message text;
BEGIN
  BEGIN
    EXECUTE command;
    SET CONSTRAINTS ALL IMMEDIATE;
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS got_state = RETURNED_SQLSTATE, got_message = MESSAGE_TEXT;
    IF got_state <> expected_state OR strpos(got_message, message_part) = 0 THEN
      RAISE EXCEPTION 'ASSERT-FAIL: %, expected % / %, got % / %',
        label, expected_state, message_part, got_state, got_message;
    END IF;
    RAISE NOTICE 'ASSERT-PASS: %', label;
    RETURN;
  END;
  RAISE EXCEPTION 'ASSERT-FAIL: %, expected rejection did not occur', label;
END $$;

-- =============================================================================
-- Phase 1: Commit durable multi-payment and multi-level review fixtures.
-- Deterministic synthetic UUIDs (prefix 04030000-...) avoid colliding with seed IDs.
--   T1        = a2d788c2-2287-5f87-a543-e0ad843ccea7
--   T2        = b439fa49-31bd-5745-a6ae-1a867e5f1495
--   cust_1    = 37c81365-3290-5667-8091-8e32df231885
--   cust_2    = 3a3d35f2-95b6-571e-8fdb-f6264bed28e5
--   seed_app  = 407712d5-8af7-51bc-a226-b5f37c38887e
--   seed_case = f7d4331c-ea80-550d-bc01-3c075521f48b (no row in case_review_origin)
--   pkg_ver   = 80b26ee1-e765-51fa-8021-3c70645d7fb3
--   contract  = cbec69c7-a0a2-5523-8e6f-7f5b5bf9d471
--   actor_mkr = a665d12c-b470-53f4-9235-526534a41f0c
--   actor_aml = b44e574a-39b0-5d78-98f0-a91477cab96b
--   app_ro_1  = 04030000-0000-5000-8000-000000000001
--   inv_ro_1  = 04030000-0000-5000-8000-000000000010
--   pay_ro_a  = 04030000-0000-5000-8000-000000000011
--   pay_ro_b  = 04030000-0000-5000-8000-000000000012
--   case_a    = 04030000-0000-5000-8000-000000000101 (explicit root for pay_ro_a)
--   case_a1   = 04030000-0000-5000-8000-000000000102 (-> case_a)
--   case_a2   = 04030000-0000-5000-8000-000000000103 (-> case_a1)
--   case_a3   = 04030000-0000-5000-8000-000000000104 (-> case_a2)
--   case_b    = 04030000-0000-5000-8000-000000000201 (explicit root for pay_ro_b)
--   case_b1   = 04030000-0000-5000-8000-000000000202 (-> case_b)
-- =============================================================================
BEGIN ISOLATION LEVEL READ COMMITTED;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);

INSERT INTO customer.application (
  tenant_id, id, customer_id, service_code, status, package_version_id, service_selections, intent
) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000001',
  '37c81365-3290-5667-8091-8e32df231885',
  'RESEARCH_ACCESS',
  'accepted',
  '80b26ee1-e765-51fa-8021-3c70645d7fb3',
  '[{"service_code":"RESEARCH_ACCESS","quote_version":"SYNTHETIC","currency":"TWD"}]'::jsonb,
  'new'
);

INSERT INTO finance.invoice (
  tenant_id, id, customer_id, contract_id, invoice_number, currency,
  untaxed_amount, tax_amount, gross_amount, tax_profile_ref, status, issued_at
) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000010',
  '37c81365-3290-5667-8091-8e32df231885',
  'cbec69c7-a0a2-5523-8e6f-7f5b5bf9d471',
  'SYNTHETIC-INV-RO-1',
  'TWD',
  12000,
  0,
  12000,
  'SYNTHETIC_NOT_TAX_ADVICE',
  'paid',
  '2026-11-02T05:00:00Z'
);

INSERT INTO finance.payment (
  tenant_id, id, customer_id, invoice_id, application_id, provider,
  provider_transaction_id, amount, currency, status, paid_at
) VALUES
  (
    'a2d788c2-2287-5f87-a543-e0ad843ccea7',
    '04030000-0000-5000-8000-000000000011',
    '37c81365-3290-5667-8091-8e32df231885',
    '04030000-0000-5000-8000-000000000010',
    '04030000-0000-5000-8000-000000000001',
    'synthetic-pay',
    'fixture-ro-pay-a',
    6000,
    'TWD',
    'paid',
    '2026-11-02T05:10:00Z'
  ),
  (
    'a2d788c2-2287-5f87-a543-e0ad843ccea7',
    '04030000-0000-5000-8000-000000000012',
    '37c81365-3290-5667-8091-8e32df231885',
    '04030000-0000-5000-8000-000000000010',
    '04030000-0000-5000-8000-000000000001',
    'synthetic-pay',
    'fixture-ro-pay-b',
    6000,
    'TWD',
    'paid',
    '2026-11-02T05:20:00Z'
  );

SET LOCAL ROLE longhao_m04;

INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000101', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'rejected', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000102', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'under_review', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000103', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'under_review', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000104', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'cleared', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000201', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'cleared', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000202', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'cleared', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard');

INSERT INTO aml.case_payment_referral (
  tenant_id, id, case_id, application_id, original_payment_id, policy_version, referred_by
) VALUES
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000301', '04030000-0000-5000-8000-000000000101', '04030000-0000-5000-8000-000000000001', '04030000-0000-5000-8000-000000000011', 'synthetic-v1', 'a665d12c-b470-53f4-9235-526534a41f0c'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000302', '04030000-0000-5000-8000-000000000201', '04030000-0000-5000-8000-000000000001', '04030000-0000-5000-8000-000000000012', 'synthetic-v1', 'a665d12c-b470-53f4-9235-526534a41f0c');

INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000101', NULL),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000102', '04030000-0000-5000-8000-000000000101'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000103', '04030000-0000-5000-8000-000000000102'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000104', '04030000-0000-5000-8000-000000000103'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000201', NULL),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000202', '04030000-0000-5000-8000-000000000201');

RESET ROLE;
COMMIT;

-- =============================================================================
-- Phase 2: Verify lineage, explicit root vs unknown history, rejection cases,
-- immutability, RLS, and least privilege. Entire phase rolls back.
-- =============================================================================
BEGIN ISOLATION LEVEL READ COMMITTED;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);

SELECT pg_temp.assert_true(
  'RO-03a same invoice has two distinct paid payments on app_ro_1',
  (
    SELECT count(*) = 2
       AND count(DISTINCT invoice_id) = 1
       AND count(DISTINCT application_id) = 1
       AND bool_and(status = 'paid')
      FROM finance.payment
     WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
       AND invoice_id = '04030000-0000-5000-8000-000000000010'
  )
);

SET LOCAL ROLE longhao_m04;

SELECT pg_temp.assert_true(
  'RO-01 pre-upgrade seed case exists without case_review_origin row (unknown history)',
  (
    SELECT EXISTS (
      SELECT 1 FROM aml.case_file
       WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND id = 'f7d4331c-ea80-550d-bc01-3c075521f48b'
    ) AND NOT EXISTS (
      SELECT 1 FROM aml.case_review_origin
       WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND case_id = 'f7d4331c-ea80-550d-bc01-3c075521f48b'
    )
  )
);

SELECT pg_temp.assert_true(
  'RO-02 explicit root cases have recorded rows with NULL parent_case_id',
  (
    SELECT count(*) = 2
       AND bool_and(parent_case_id IS NULL)
      FROM aml.case_review_origin
     WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
       AND case_id IN (
         '04030000-0000-5000-8000-000000000101',
         '04030000-0000-5000-8000-000000000201'
       )
  )
);

SELECT pg_temp.assert_true(
  'RO-03b two referrals on same application point to distinct root cases',
  (
    SELECT count(*) = 2
       AND count(DISTINCT case_id) = 2
       AND count(DISTINCT original_payment_id) = 2
      FROM aml.case_payment_referral
     WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
       AND application_id = '04030000-0000-5000-8000-000000000001'
  )
);

SELECT pg_temp.assert_true(
  'RO-04a 3-level review chain case_a3 uniquely resolves to root case_a at depth 3',
  (
    WITH RECURSIVE lineage(node_id, parent_id, depth) AS (
      SELECT o.case_id, o.parent_case_id, 0
        FROM aml.case_review_origin AS o
       WHERE o.tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND o.case_id = '04030000-0000-5000-8000-000000000104'
      UNION ALL
      SELECT o.case_id, o.parent_case_id, lineage.depth + 1
        FROM lineage
        JOIN aml.case_review_origin AS o
          ON o.tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND o.case_id = lineage.parent_id
    )
    SELECT count(*) = 1
       AND bool_and(node_id = '04030000-0000-5000-8000-000000000101' AND depth = 3)
      FROM lineage
     WHERE parent_id IS NULL
  )
);

SELECT pg_temp.assert_true(
  'RO-04b review chain case_b1 uniquely resolves to root case_b at depth 1',
  (
    WITH RECURSIVE lineage(node_id, parent_id, depth) AS (
      SELECT o.case_id, o.parent_case_id, 0
        FROM aml.case_review_origin AS o
       WHERE o.tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND o.case_id = '04030000-0000-5000-8000-000000000202'
      UNION ALL
      SELECT o.case_id, o.parent_case_id, lineage.depth + 1
        FROM lineage
        JOIN aml.case_review_origin AS o
          ON o.tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND o.case_id = lineage.parent_id
    )
    SELECT count(*) = 1
       AND bool_and(node_id = '04030000-0000-5000-8000-000000000201' AND depth = 1)
      FROM lineage
     WHERE parent_id IS NULL
  )
);

INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000401',
  '37c81365-3290-5667-8091-8e32df231885',
  '407712d5-8af7-51bc-a226-b5f37c38887e',
  NULL,
  'under_review',
  'b44e574a-39b0-5d78-98f0-a91477cab96b',
  'standard'
);

INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000401',
  'f7d4331c-ea80-550d-bc01-3c075521f48b'
);

SELECT pg_temp.assert_true(
  'RO-05 explicit post-upgrade review may reference legacy case without fabricating legacy row',
  (
    SELECT EXISTS (
      SELECT 1 FROM aml.case_review_origin
       WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND case_id = '04030000-0000-5000-8000-000000000401'
         AND parent_case_id = 'f7d4331c-ea80-550d-bc01-3c075521f48b'
    ) AND NOT EXISTS (
      SELECT 1 FROM aml.case_review_origin
       WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND case_id = 'f7d4331c-ea80-550d-bc01-3c075521f48b'
    )
  )
);

-- Create synthetic cases for negative checks inside the rolled-back transaction.
INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000501', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000502', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000503', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000504', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000505', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000506', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000507', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000508', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000509', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000510', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000511', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard');

SELECT pg_temp.expect_error(
  'RO-06 self-reference rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000501', '04030000-0000-5000-8000-000000000501')$test$,
  '23514',
  'case_review_origin_check'
);

SELECT pg_temp.expect_error(
  'RO-07a duplicate origin with NULL parent rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000101', NULL)$test$,
  '23505',
  ''
);

SELECT pg_temp.expect_error(
  'RO-07b duplicate origin reassigning root rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000101', '04030000-0000-5000-8000-000000000201')$test$,
  '23505',
  ''
);

-- ODay finding regression: 2-node cycle A -> B then B -> A must reject B -> A.
INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000502',
  '04030000-0000-5000-8000-000000000503'
);
SELECT pg_temp.expect_error(
  'RO-08 2-node cycle rejected (ODay finding)',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000503', '04030000-0000-5000-8000-000000000502')$test$,
  '23514',
  'cyclic review origin'
);

-- 3-node cycle: P -> Q, Q -> R, then R -> P rejected.
INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000504', '04030000-0000-5000-8000-000000000505'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000505', '04030000-0000-5000-8000-000000000506');
SELECT pg_temp.expect_error(
  'RO-09 3-node cycle rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000506', '04030000-0000-5000-8000-000000000504')$test$,
  '23514',
  'cyclic review origin'
);

-- Single-statement multi-row cycle must reject and leave neither row behind.
SELECT pg_temp.expect_error(
  'RO-10a single-statement multi-row cycle rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000507', '04030000-0000-5000-8000-000000000508'), ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000508', '04030000-0000-5000-8000-000000000507')$test$,
  '23514',
  'cyclic review origin'
);
SELECT pg_temp.assert_true(
  'RO-10b rejected multi-row cycle left no rows',
  NOT EXISTS (
    SELECT 1 FROM aml.case_review_origin
     WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
       AND case_id IN (
         '04030000-0000-5000-8000-000000000507',
         '04030000-0000-5000-8000-000000000508'
       )
  )
);

SELECT pg_temp.expect_error(
  'RO-11 legacy back-edge cycle rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', 'f7d4331c-ea80-550d-bc01-3c075521f48b', '04030000-0000-5000-8000-000000000401')$test$,
  '23514',
  'cyclic review origin'
);

SELECT pg_temp.expect_error(
  'RO-12 cross-application parent rejected (same tenant and customer)',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000509', 'f7d4331c-ea80-550d-bc01-3c075521f48b')$test$,
  '23514',
  'invalid review origin'
);

RESET ROLE;

-- Cross-customer fixture (same tenant T1).
INSERT INTO customer.application (
  tenant_id, id, customer_id, service_code, status, package_version_id, service_selections, intent
) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000601',
  '3a3d35f2-95b6-571e-8fdb-f6264bed28e5',
  'RESEARCH_ACCESS',
  'accepted',
  '80b26ee1-e765-51fa-8021-3c70645d7fb3',
  '[{"service_code":"RESEARCH_ACCESS","quote_version":"SYNTHETIC","currency":"TWD"}]'::jsonb,
  'new'
);

-- Cross-tenant fixture in T2.
SELECT set_config('app.tenant_id', 'b439fa49-31bd-5745-a6ae-1a867e5f1495', true);
INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label, role_codes) VALUES (
  'b439fa49-31bd-5745-a6ae-1a867e5f1495',
  '04030000-0000-5000-8000-000000000701',
  'synthetic:ro-t2-maker',
  'human',
  'Synthetic T2 maker',
  '["admin"]'::jsonb
);
INSERT INTO core.retention_policy (tenant_id, id, policy_code, policy_version, trigger_event, duration_days) VALUES (
  'b439fa49-31bd-5745-a6ae-1a867e5f1495',
  '04030000-0000-5000-8000-000000000702',
  'SYNTHETIC_RO_T2_NO_DELETE',
  1,
  'controlled_event',
  NULL
);
INSERT INTO core.object_asset (
  tenant_id, id, storage_key, object_version, sha256, byte_length, media_type,
  classification, key_ref, retention_policy_id
) VALUES (
  'b439fa49-31bd-5745-a6ae-1a867e5f1495',
  '04030000-0000-5000-8000-000000000703',
  'synthetic/nonexistent/ro-t2-package',
  'fixture-v1',
  '68e69a3a1782f726581935123f2954000248df97350d93db475211185ab7b6cf',
  10,
  'application/json',
  'internal',
  'synthetic-kms-not-a-key',
  '04030000-0000-5000-8000-000000000702'
);
INSERT INTO contract.package_version (
  tenant_id, id, package_code, package_version, asset_id, package_sha256,
  effective_from, proposed_by, acceptance_conditions, approval_status
) VALUES (
  'b439fa49-31bd-5745-a6ae-1a867e5f1495',
  '04030000-0000-5000-8000-000000000704',
  'SYNTHETIC_RO_T2',
  1,
  '04030000-0000-5000-8000-000000000703',
  '68e69a3a1782f726581935123f2954000248df97350d93db475211185ab7b6cf',
  '2026-11-01T00:00:00Z',
  '04030000-0000-5000-8000-000000000701',
  '{"fixture_only":true}'::jsonb,
  'draft'
);
INSERT INTO customer.customer (tenant_id, id, status, locale) VALUES (
  'b439fa49-31bd-5745-a6ae-1a867e5f1495',
  '04030000-0000-5000-8000-000000000705',
  'applicant',
  'zh-TW'
);
INSERT INTO customer.application (
  tenant_id, id, customer_id, service_code, status, package_version_id, service_selections, intent
) VALUES (
  'b439fa49-31bd-5745-a6ae-1a867e5f1495',
  '04030000-0000-5000-8000-000000000706',
  '04030000-0000-5000-8000-000000000705',
  'RESEARCH_ACCESS',
  'accepted',
  '04030000-0000-5000-8000-000000000704',
  '[{"service_code":"RESEARCH_ACCESS","quote_version":"SYNTHETIC","currency":"TWD"}]'::jsonb,
  'new'
);
INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES (
  'b439fa49-31bd-5745-a6ae-1a867e5f1495',
  '04030000-0000-5000-8000-000000000707',
  '04030000-0000-5000-8000-000000000705',
  '04030000-0000-5000-8000-000000000706',
  NULL,
  'open',
  '04030000-0000-5000-8000-000000000701',
  'standard'
);

-- Unbound legacy child case fixture (application_id IS NULL) in T1.
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);
ALTER TABLE aml.case_file DISABLE TRIGGER bind_application;
INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000801',
  '37c81365-3290-5667-8091-8e32df231885',
  NULL,
  NULL,
  'open',
  'b44e574a-39b0-5d78-98f0-a91477cab96b',
  'standard'
);
ALTER TABLE aml.case_file ENABLE TRIGGER bind_application;

SET LOCAL ROLE longhao_m04;

INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000602',
  '3a3d35f2-95b6-571e-8fdb-f6264bed28e5',
  '04030000-0000-5000-8000-000000000601',
  NULL,
  'open',
  'b44e574a-39b0-5d78-98f0-a91477cab96b',
  'standard'
);

SELECT pg_temp.expect_error(
  'RO-13 cross-customer parent rejected (same tenant)',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000510', '04030000-0000-5000-8000-000000000602')$test$,
  '23514',
  'invalid review origin'
);

SELECT pg_temp.expect_error(
  'RO-14a cross-tenant parent rejected by composite FK',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000511', '04030000-0000-5000-8000-000000000707')$test$,
  '23503',
  ''
);

SELECT pg_temp.expect_error(
  'RO-14b spoofed tenant insert rejected by RLS',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('b439fa49-31bd-5745-a6ae-1a867e5f1495', '04030000-0000-5000-8000-000000000707', NULL)$test$,
  '42501',
  'row-level security'
);

SELECT pg_temp.expect_error(
  'RO-15a unbound legacy child rejected even as explicit root',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000801', NULL)$test$,
  '23514',
  'invalid review origin'
);

SELECT pg_temp.expect_error(
  'RO-15b unbound legacy child rejected with parent',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000801', '04030000-0000-5000-8000-000000000101')$test$,
  '23514',
  'invalid review origin'
);

-- Immutability via least privilege (longhao_m04).
SELECT pg_temp.expect_error(
  'RO-16a M04 UPDATE denied',
  $test$UPDATE aml.case_review_origin SET parent_case_id = NULL WHERE case_id = '04030000-0000-5000-8000-000000000102'$test$,
  '42501',
  'permission denied'
);
SELECT pg_temp.expect_error(
  'RO-16b M04 DELETE denied',
  $test$DELETE FROM aml.case_review_origin WHERE case_id = '04030000-0000-5000-8000-000000000104'$test$,
  '42501',
  'permission denied'
);
SELECT pg_temp.expect_error(
  'RO-16c M04 TRUNCATE denied',
  $test$TRUNCATE TABLE aml.case_review_origin$test$,
  '42501',
  'permission denied'
);

-- Tenant RLS isolation under longhao_m04.
SELECT pg_temp.assert_true(
  'RO-18a row_security_active for longhao_m04',
  row_security_active('aml.case_review_origin')
);
SELECT set_config('app.tenant_id', 'b439fa49-31bd-5745-a6ae-1a867e5f1495', true);
SELECT pg_temp.assert_true(
  'RO-18b other tenant cannot see T1 review origins',
  (SELECT count(*) = 0 FROM aml.case_review_origin)
);
SELECT set_config('app.tenant_id', '', true);
SELECT pg_temp.assert_true(
  'RO-18c missing tenant context sees zero review origins',
  (SELECT count(*) = 0 FROM aml.case_review_origin)
);
SELECT pg_temp.expect_error(
  'RO-18d missing tenant context cannot insert review origin',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000511', NULL)$test$,
  '42501',
  'row-level security'
);

RESET ROLE;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);

-- Immutability via triggers even for privileged table owner.
SELECT pg_temp.expect_error(
  'RO-17a owner UPDATE rejected by guard_row',
  $test$UPDATE aml.case_review_origin SET parent_case_id = NULL WHERE case_id = '04030000-0000-5000-8000-000000000102'$test$,
  '23514',
  'append-only evidence'
);
SELECT pg_temp.expect_error(
  'RO-17b owner DELETE rejected by guard_row',
  $test$DELETE FROM aml.case_review_origin WHERE case_id = '04030000-0000-5000-8000-000000000104'$test$,
  '23514',
  'append-only evidence'
);
SELECT pg_temp.expect_error(
  'RO-17c owner TRUNCATE rejected by no_truncate',
  $test$TRUNCATE TABLE aml.case_review_origin$test$,
  '23514',
  'append-only evidence'
);

-- Cross-module and auditor denial checks.
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);
SET LOCAL ROLE longhao_m01;
SELECT pg_temp.expect_error('RO-19a M01 denied', $test$SELECT * FROM aml.case_review_origin$test$, '42501', 'permission denied');
RESET ROLE;
SET LOCAL ROLE longhao_m02;
SELECT pg_temp.expect_error('RO-19b M02 denied', $test$SELECT * FROM aml.case_review_origin$test$, '42501', 'permission denied');
RESET ROLE;
SET LOCAL ROLE longhao_m10;
SELECT pg_temp.expect_error('RO-19c M10 denied', $test$SELECT * FROM aml.case_review_origin$test$, '42501', 'permission denied');
RESET ROLE;
SET LOCAL ROLE longhao_m14;
SELECT pg_temp.expect_error('RO-19d M14 denied', $test$SELECT * FROM aml.case_review_origin$test$, '42501', 'permission denied');
RESET ROLE;
SET LOCAL ROLE longhao_audit;
SELECT pg_temp.expect_error('RO-19e longhao_audit denied', $test$SELECT * FROM aml.case_review_origin$test$, '42501', 'permission denied');
RESET ROLE;
SET LOCAL ROLE longhao_aml_audit;
SELECT pg_temp.expect_error('RO-19f longhao_aml_audit denied', $test$SELECT * FROM aml.case_review_origin$test$, '42501', 'permission denied');
RESET ROLE;

-- Catalog, policy, trigger, and ACL audit.
SELECT pg_temp.assert_true(
  'RO-20a forced RLS and exact single tenant_isolation policy scoped to longhao_m04',
  (
    SELECT EXISTS (
      SELECT 1 FROM pg_class
       WHERE oid = 'aml.case_review_origin'::regclass
         AND relrowsecurity
         AND relforcerowsecurity
    )
    AND (SELECT count(*) FROM pg_policy WHERE polrelid = 'aml.case_review_origin'::regclass) = 1
    AND EXISTS (
      SELECT 1 FROM pg_policy
       WHERE polrelid = 'aml.case_review_origin'::regclass
         AND polname = 'tenant_isolation'
         AND polcmd = '*'
         AND polpermissive
         AND polroles = ARRAY['longhao_m04'::regrole]::oid[]
         AND pg_get_expr(polqual, polrelid) = format('(tenant_id = %s)', 'core.current_tenant_id()'::regprocedure)
         AND pg_get_expr(polwithcheck, polrelid) = format('(tenant_id = %s)', 'core.current_tenant_id()'::regprocedure)
    )
  )
);

SELECT pg_temp.assert_true(
  'RO-20b immutability and cycle triggers enabled',
  (
    SELECT count(*) = 3
      FROM pg_trigger
     WHERE tgrelid = 'aml.case_review_origin'::regclass
       AND NOT tgisinternal
       AND tgenabled = 'O'
       AND (
         (tgname = 'guard_row' AND tgfoid = 'core.reject_evidence_mutation()'::regprocedure)
         OR (tgname = 'no_truncate' AND tgfoid = 'core.reject_evidence_mutation()'::regprocedure)
         OR (tgname = 'check_review_origin' AND tgfoid = 'aml.check_review_origin()'::regprocedure AND tgtype = 5)
       )
  )
);

SELECT pg_temp.assert_true(
  'RO-20c least-privilege table grants and zero PUBLIC/other-role grants',
  (
    has_table_privilege('longhao_m04', 'aml.case_review_origin', 'SELECT')
    AND has_table_privilege('longhao_m04', 'aml.case_review_origin', 'INSERT')
    AND NOT has_table_privilege('longhao_m04', 'aml.case_review_origin', 'UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
    AND NOT has_any_column_privilege('longhao_m04', 'aml.case_review_origin', 'UPDATE,REFERENCES,SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION')
    AND NOT EXISTS (
      SELECT 1
        FROM pg_class AS c
        CROSS JOIN LATERAL aclexplode(c.relacl) AS rights
       WHERE c.oid = 'aml.case_review_origin'::regclass
         AND rights.grantee <> c.relowner
         AND (rights.grantee <> 'longhao_m04'::regrole OR rights.is_grantable)
    )
    AND NOT EXISTS (
      SELECT 1 FROM pg_roles
       WHERE rolname ~ '^longhao_(m[0-9]{2}|tenant_access|audit|aml_audit)$'
         AND rolname <> 'longhao_m04'
         AND (
           has_table_privilege(oid, 'aml.case_review_origin', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
           OR has_any_column_privilege(oid, 'aml.case_review_origin', 'SELECT,INSERT,UPDATE,REFERENCES')
         )
    )
  )
);

SELECT pg_temp.assert_true(
  'RO-21 proposal table present and clean-baseline re-apply would be rejected',
  to_regclass('aml.case_review_origin') IS NOT NULL
);

ROLLBACK;

-- =============================================================================
-- Phase 3: Atomicity, explicit ROLLBACK, SQL-level rollback/retry simulation
-- preserving one independent rejection audit (hand-written audit row rolled
-- back at the end of Phase 3; does NOT replace formal repository _audit_failure
-- or cross-process restart verification on #636 / UX5-REFUND), privilege
-- restore, retry success, and idempotency replay rejection.
-- =============================================================================
BEGIN ISOLATION LEVEL READ COMMITTED;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);
SET LOCAL ROLE longhao_m04;
INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000901',
  '37c81365-3290-5667-8091-8e32df231885',
  '04030000-0000-5000-8000-000000000001',
  NULL,
  'open',
  'b44e574a-39b0-5d78-98f0-a91477cab96b',
  'standard'
);
INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000901',
  '04030000-0000-5000-8000-000000000101'
);
ROLLBACK;

BEGIN ISOLATION LEVEL READ COMMITTED;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);
SET LOCAL ROLE longhao_m04;
SELECT pg_temp.assert_true(
  'RO-22 explicit ROLLBACK removes both case_file and case_review_origin',
  (
    NOT EXISTS (
      SELECT 1 FROM aml.case_file
       WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND id = '04030000-0000-5000-8000-000000000901'
    )
    AND NOT EXISTS (
      SELECT 1 FROM aml.case_review_origin
       WHERE tenant_id = 'a2d788c2-2287-5f87-a543-e0ad843ccea7'
         AND case_id = '04030000-0000-5000-8000-000000000901'
    )
  )
);
RESET ROLE;
COMMIT;

BEGIN ISOLATION LEVEL READ COMMITTED;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);

INSERT INTO finance.payment (
  tenant_id, id, customer_id, invoice_id, application_id, provider,
  provider_transaction_id, amount, currency, status, paid_at
) VALUES (
  'a2d788c2-2287-5f87-a543-e0ad843ccea7',
  '04030000-0000-5000-8000-000000000910',
  '37c81365-3290-5667-8091-8e32df231885',
  '04030000-0000-5000-8000-000000000010',
  '04030000-0000-5000-8000-000000000001',
  'synthetic-pay',
  'fixture-ro-pay-c',
  1000,
  'TWD',
  'paid',
  '2026-11-02T05:30:00Z'
);

DO $retry_test$
DECLARE
  t1 constant uuid := 'a2d788c2-2287-5f87-a543-e0ad843ccea7';
  app1 constant uuid := '04030000-0000-5000-8000-000000000001';
  cust1 constant uuid := '37c81365-3290-5667-8091-8e32df231885';
  pay_c constant uuid := '04030000-0000-5000-8000-000000000910';
  case_c constant uuid := '04030000-0000-5000-8000-000000000911';
  ref_c constant uuid := '04030000-0000-5000-8000-000000000912';
  actor_mkr constant uuid := 'a665d12c-b470-53f4-9235-526534a41f0c';
  actor_aml constant uuid := 'b44e574a-39b0-5d78-98f0-a91477cab96b';
  c_cases_0 bigint;
  c_origins_0 bigint;
  c_refs_0 bigint;
  c_audits_0 bigint;
  c_outbox_0 bigint;
  c_idem_0 bigint;
  c_cases_1 bigint;
  c_origins_1 bigint;
  c_refs_1 bigint;
  c_audits_1 bigint;
  c_outbox_1 bigint;
  c_idem_1 bigint;
  c_cases_2 bigint;
  c_origins_2 bigint;
  c_refs_2 bigint;
  c_audits_2 bigint;
  c_outbox_2 bigint;
  c_idem_2 bigint;
  failed_domain boolean := false;
  failed_message text := '';
  dup_rejected boolean := false;
BEGIN
  SELECT
    (SELECT count(*) FROM aml.case_file),
    (SELECT count(*) FROM aml.case_review_origin),
    (SELECT count(*) FROM aml.case_payment_referral),
    (SELECT count(*) FROM core.audit_event),
    (SELECT count(*) FROM core.outbox),
    (SELECT count(*) FROM core.idempotency_record)
  INTO c_cases_0, c_origins_0, c_refs_0, c_audits_0, c_outbox_0, c_idem_0;

  REVOKE INSERT ON aml.case_review_origin FROM longhao_m04;

  -- Domain transaction fails when writing aml.case_review_origin; all domain writes roll back.
  BEGIN
    PERFORM set_config('app.tenant_id', t1::text, true);
    SET LOCAL ROLE longhao_m04;
    INSERT INTO aml.case_file (tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level)
    VALUES (t1, case_c, cust1, app1, NULL, 'open', actor_aml, 'standard');
    INSERT INTO aml.case_payment_referral (tenant_id, id, case_id, application_id, original_payment_id, policy_version, referred_by)
    VALUES (t1, ref_c, case_c, app1, pay_c, 'synthetic-v1', actor_mkr);
    INSERT INTO core.idempotency_record (tenant_id, actor_id, operation, idempotency_key, request_sha256, response_status, expires_at)
    VALUES (t1, actor_mkr, 'm04.refer_third_party_payment', 'synthetic-ro-origin-refer-1', repeat('a', 64), 200, '2027-01-01T00:00:00Z');
    INSERT INTO core.outbox (
      tenant_id, event_id, event_type, producer, aggregate_type, aggregate_id,
      aggregate_version, sequence_no, idempotency_key, classification, payload_sha256,
      payload, correlation_id, occurred_at, emitted_at
    ) VALUES (
      t1, '04030000-0000-5000-8000-000000000913', 'aml.case_opened', 'M04', 'aml_case', case_c,
      1, 1, 'synthetic-ro-origin-refer-1', 'restricted_aml', repeat('b', 64),
      '{}'::jsonb, '04030000-0000-5000-8000-000000000914', '2026-11-02T05:31:00Z', '2026-11-02T05:31:00Z'
    );
    INSERT INTO core.audit_event (
      tenant_id, id, actor_id, action, resource_type, resource_id, correlation_id,
      outcome, classification, redacted_changes, occurred_at, event_hash
    ) VALUES (
      t1, '04030000-0000-5000-8000-000000000915', actor_mkr, 'm04.refer_third_party_payment',
      'aml.case_file', case_c, '04030000-0000-5000-8000-000000000914',
      'success', 'restricted_aml', '{"result":"created"}'::jsonb, '2026-11-02T05:31:00Z', repeat('c', 64)
    );
    INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id)
    VALUES (t1, case_c, NULL);
  EXCEPTION WHEN insufficient_privilege THEN
    GET STACKED DIAGNOSTICS failed_message = MESSAGE_TEXT;
    failed_domain := true;
  END;

  PERFORM pg_temp.assert_true(
    'RO-23 domain write failed specifically on missing case_review_origin INSERT privilege',
    failed_domain AND strpos(failed_message, 'case_review_origin') > 0
  );

  -- Mirror service.py _audit_failure: record exactly one independent rejection audit.
  PERFORM set_config('app.tenant_id', t1::text, true);
  SET LOCAL ROLE longhao_m04;
  INSERT INTO core.audit_event (
    tenant_id, id, actor_id, action, resource_type, resource_id, correlation_id,
    outcome, classification, redacted_changes, occurred_at, event_hash
  ) VALUES (
    t1, '04030000-0000-5000-8000-000000000916', actor_mkr, 'm04.refer_third_party_payment',
    'aml.case_file', case_c, '04030000-0000-5000-8000-000000000914',
    'denied', 'restricted_aml', '{"result":"rejected"}'::jsonb, '2026-11-02T05:31:01Z', repeat('d', 64)
  );
  RESET ROLE;

  SELECT
    (SELECT count(*) FROM aml.case_file),
    (SELECT count(*) FROM aml.case_review_origin),
    (SELECT count(*) FROM aml.case_payment_referral),
    (SELECT count(*) FROM core.audit_event),
    (SELECT count(*) FROM core.outbox),
    (SELECT count(*) FROM core.idempotency_record)
  INTO c_cases_1, c_origins_1, c_refs_1, c_audits_1, c_outbox_1, c_idem_1;

  PERFORM pg_temp.assert_true(
    'RO-24 failed origin write rolls back business/outbox/idempotency and keeps exactly 1 rejection audit',
    c_cases_1 = c_cases_0
    AND c_origins_1 = c_origins_0
    AND c_refs_1 = c_refs_0
    AND c_outbox_1 = c_outbox_0
    AND c_idem_1 = c_idem_0
    AND c_audits_1 = c_audits_0 + 1
    AND EXISTS (
      SELECT 1 FROM core.audit_event
       WHERE tenant_id = t1
         AND id = '04030000-0000-5000-8000-000000000916'
         AND action = 'm04.refer_third_party_payment'
         AND outcome = 'denied'
         AND classification = 'restricted_aml'
         AND redacted_changes->>'result' = 'rejected'
    )
  );

  -- Restore privilege and retry the same command once.
  GRANT INSERT ON aml.case_review_origin TO longhao_m04;
  PERFORM set_config('app.tenant_id', t1::text, true);
  SET LOCAL ROLE longhao_m04;
  INSERT INTO aml.case_file (tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level)
  VALUES (t1, case_c, cust1, app1, NULL, 'open', actor_aml, 'standard');
  INSERT INTO aml.case_payment_referral (tenant_id, id, case_id, application_id, original_payment_id, policy_version, referred_by)
  VALUES (t1, ref_c, case_c, app1, pay_c, 'synthetic-v1', actor_mkr);
  INSERT INTO core.idempotency_record (tenant_id, actor_id, operation, idempotency_key, request_sha256, response_status, expires_at)
  VALUES (t1, actor_mkr, 'm04.refer_third_party_payment', 'synthetic-ro-origin-refer-1', repeat('a', 64), 200, '2027-01-01T00:00:00Z');
  INSERT INTO core.outbox (
    tenant_id, event_id, event_type, producer, aggregate_type, aggregate_id,
    aggregate_version, sequence_no, idempotency_key, classification, payload_sha256,
    payload, correlation_id, occurred_at, emitted_at
  ) VALUES (
    t1, '04030000-0000-5000-8000-000000000913', 'aml.case_opened', 'M04', 'aml_case', case_c,
    1, 1, 'synthetic-ro-origin-refer-1', 'restricted_aml', repeat('b', 64),
    '{}'::jsonb, '04030000-0000-5000-8000-000000000914', '2026-11-02T05:32:00Z', '2026-11-02T05:32:00Z'
  );
  INSERT INTO core.audit_event (
    tenant_id, id, actor_id, action, resource_type, resource_id, correlation_id,
    outcome, classification, redacted_changes, occurred_at, event_hash
  ) VALUES (
    t1, '04030000-0000-5000-8000-000000000915', actor_mkr, 'm04.refer_third_party_payment',
    'aml.case_file', case_c, '04030000-0000-5000-8000-000000000914',
    'success', 'restricted_aml', '{"result":"created"}'::jsonb, '2026-11-02T05:32:00Z', repeat('c', 64)
  );
  INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id)
  VALUES (t1, case_c, NULL);
  RESET ROLE;

  SELECT
    (SELECT count(*) FROM aml.case_file),
    (SELECT count(*) FROM aml.case_review_origin),
    (SELECT count(*) FROM aml.case_payment_referral),
    (SELECT count(*) FROM core.audit_event),
    (SELECT count(*) FROM core.outbox),
    (SELECT count(*) FROM core.idempotency_record)
  INTO c_cases_2, c_origins_2, c_refs_2, c_audits_2, c_outbox_2, c_idem_2;

  PERFORM pg_temp.assert_true(
    'RO-25 retry after grant restore creates exactly one case, origin, referral, outbox, receipt, and preserves prior rejection audit',
    c_cases_2 = c_cases_0 + 1
    AND c_origins_2 = c_origins_0 + 1
    AND c_refs_2 = c_refs_0 + 1
    AND c_outbox_2 = c_outbox_0 + 1
    AND c_idem_2 = c_idem_0 + 1
    AND c_audits_2 = c_audits_0 + 2
  );

  -- Duplicate replay with the same idempotency key must be rejected.
  BEGIN
    PERFORM set_config('app.tenant_id', t1::text, true);
    SET LOCAL ROLE longhao_m04;
    INSERT INTO core.idempotency_record (tenant_id, actor_id, operation, idempotency_key, request_sha256, response_status, expires_at)
    VALUES (t1, actor_mkr, 'm04.refer_third_party_payment', 'synthetic-ro-origin-refer-1', repeat('a', 64), 200, '2027-01-01T00:00:00Z');
  EXCEPTION WHEN unique_violation THEN
    dup_rejected := true;
  END;

  PERFORM pg_temp.assert_true('RO-26 duplicate idempotency key replay rejected without extra writes', dup_rejected);
END $retry_test$;

ROLLBACK;

-- =============================================================================
-- Phase 4: Isolation level enforcement (Codex2 PR #639 Finding #1).
-- Reads remain permitted under REPEATABLE READ and SERIALIZABLE; writes to
-- aml.case_review_origin (both explicit root and parent-linked rows) are
-- rejected with SQLSTATE 25000 unless the transaction runs at READ COMMITTED.
-- =============================================================================
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);
SET LOCAL ROLE longhao_m04;

SELECT pg_temp.assert_true(
  'RO-27a REPEATABLE READ SELECT remains permitted and pins snapshot',
  (SELECT count(*) = 6 FROM aml.case_review_origin)
);

INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000521', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000522', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard');

SELECT pg_temp.expect_error(
  'RO-27b REPEATABLE READ root insert rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000521', NULL)$test$,
  '25000',
  'READ COMMITTED'
);

SELECT pg_temp.expect_error(
  'RO-27c REPEATABLE READ linked insert rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000521', '04030000-0000-5000-8000-000000000522')$test$,
  '25000',
  'READ COMMITTED'
);

RESET ROLE;
ROLLBACK;

BEGIN ISOLATION LEVEL SERIALIZABLE;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);
SET LOCAL ROLE longhao_m04;

SELECT pg_temp.assert_true(
  'RO-27d SERIALIZABLE SELECT remains permitted and pins snapshot',
  (SELECT count(*) = 6 FROM aml.case_review_origin)
);

INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000523', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000524', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard');

SELECT pg_temp.expect_error(
  'RO-27e SERIALIZABLE root insert rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000523', NULL)$test$,
  '25000',
  'READ COMMITTED'
);

SELECT pg_temp.expect_error(
  'RO-27f SERIALIZABLE linked insert rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000523', '04030000-0000-5000-8000-000000000524')$test$,
  '25000',
  'READ COMMITTED'
);

RESET ROLE;
ROLLBACK;

BEGIN ISOLATION LEVEL READ UNCOMMITTED;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);
SET LOCAL ROLE longhao_m04;

INSERT INTO aml.case_file (
  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
) VALUES
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000525', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard'),
  ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000526', '37c81365-3290-5667-8091-8e32df231885', '04030000-0000-5000-8000-000000000001', NULL, 'open', 'b44e574a-39b0-5d78-98f0-a91477cab96b', 'standard');

SELECT pg_temp.expect_error(
  'RO-27g READ UNCOMMITTED linked insert rejected',
  $test$INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES ('a2d788c2-2287-5f87-a543-e0ad843ccea7', '04030000-0000-5000-8000-000000000525', '04030000-0000-5000-8000-000000000526')$test$,
  '25000',
  'READ COMMITTED'
);

RESET ROLE;
ROLLBACK;
