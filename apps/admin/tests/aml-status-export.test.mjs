import assert from "node:assert/strict";
import test from "node:test";
import { checkStatusCsv } from "../src/features/aml_cft/checkStatusExport.ts";

test("exports only the application reference and neutral status, even if given additional keys", () => {
  const first = "aa4ed063-712d-4f5b-81ae-a31b3e7390eb";
  const second = "8ad796b2-00a1-4147-8963-0cfeafe49573";
  assert.equal(checkStatusCsv([
    { application_id: first, status: "pending", case_id: "excluded", screenings: ["excluded"] },
    { application_id: second, status: "approved", restricted_evidence_ids: ["excluded"] },
  ]), `申請 ID,檢核狀態\r\n${first},待處理\r\n${second},已通過`);
});
