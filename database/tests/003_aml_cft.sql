-- Synthetic database invariants. Entire test suite rolls back test-only changes.
BEGIN ISOLATION LEVEL SERIALIZABLE;
CREATE FUNCTION pg_temp.assert_true(label text, ok boolean) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
 IF ok IS DISTINCT FROM true THEN RAISE EXCEPTION 'ASSERT-FAIL: %',label; END IF;
 RAISE NOTICE 'ASSERT-PASS: %',label;
END $$;
CREATE FUNCTION pg_temp.expect_error(label text, command text, expected_state text, message_part text DEFAULT '')
RETURNS void LANGUAGE plpgsql AS $$
DECLARE got_state text; got_message text;
BEGIN
 BEGIN
  EXECUTE command;
  SET CONSTRAINTS ALL IMMEDIATE;
 EXCEPTION WHEN OTHERS THEN
  GET STACKED DIAGNOSTICS got_state=RETURNED_SQLSTATE,got_message=MESSAGE_TEXT;
  IF got_state<>expected_state OR strpos(got_message,message_part)=0 THEN
   RAISE EXCEPTION 'ASSERT-FAIL: %, expected % / %, got % / %',label,expected_state,message_part,got_state,got_message;
  END IF;
  RAISE NOTICE 'ASSERT-PASS: %',label;
  RETURN;
 END;
 RAISE EXCEPTION 'ASSERT-FAIL: %, expected rejection did not occur',label;
END $$;
SELECT set_config('app.tenant_id','a2d788c2-2287-5f87-a543-e0ad843ccea7',true);
SET LOCAL ROLE longhao_m04;
SELECT pg_temp.assert_true('M04 seed application bound', (SELECT count(*)=1 FROM aml.case_file
  WHERE application_id='407712d5-8af7-51bc-a226-b5f37c38887e'));
SELECT pg_temp.assert_true('M04 legacy context flagged', (SELECT count(*)=1 FROM aml.history_gap
  WHERE reason='missing_screening_context'));
SELECT pg_temp.expect_error('M04 has no audit SELECT',$test$SELECT * FROM core.audit_event$test$,'42501');
SELECT pg_temp.expect_error('M04 duplicate clearance version',$test$
  INSERT INTO aml.business_clearance SELECT (jsonb_populate_record(NULL::aml.business_clearance,
    to_jsonb(c)||jsonb_build_object('id',gen_random_uuid()))).* FROM aml.business_clearance c
$test$,'23505');
SELECT pg_temp.expect_error('M04 cannot backdate approval',$test$
  INSERT INTO aml.business_clearance SELECT (jsonb_populate_record(NULL::aml.business_clearance,
    to_jsonb(c)||jsonb_build_object('id',gen_random_uuid(),'version',2,'valid_until',decided_at))).*
    FROM aml.business_clearance c
$test$,'23514');
SELECT pg_temp.expect_error('M04 cannot update receipts',$test$UPDATE aml.filing_receipt SET receipt_id='new'$test$,'42501');
SELECT set_config('app.tenant_id','b439fa49-31bd-5745-a6ae-1a867e5f1495',true);
SELECT pg_temp.assert_true('M04 tenant isolation',NOT EXISTS (SELECT FROM aml.history_gap));
RESET ROLE;
SET LOCAL ROLE longhao_m02;
SELECT pg_temp.expect_error('M02 cannot see submissions',$test$SELECT * FROM aml.filing_intent$test$,'42501');
RESET ROLE;
SET LOCAL ROLE longhao_aml_audit;
SELECT pg_temp.expect_error('No blanket filing access',$test$SELECT * FROM aml.filing_receipt$test$,'42501');
SELECT pg_temp.expect_error('No blanket draft access',$test$SELECT * FROM aml.automation_run$test$,'42501');
RESET ROLE;
ROLLBACK;
