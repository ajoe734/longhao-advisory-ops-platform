// node --experimental-strip-types --test apps/admin/tests/research-prepare-freeze.mjs
import assert from "node:assert/strict";
import test from "node:test";
import { prepareFreeze } from "../src/features/report_signature/prepareFreeze.ts";

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const report = { id: id(1), current_version_id: id(2), tenant_id: id(3), review_case_id: id(4) };
const viewed = {
  id: report.current_version_id, report_id: report.id, tenant_id: report.tenant_id,
  version: 7, version_number: 2, state: "in_review", allowed_actions: ["freeze_report_version"],
  required_review_ids: [], report_content_sha256: "a".repeat(64), bundle_manifest_sha256: "b".repeat(64),
};

function prepare(r, v, etag = '"7"') {
  return prepareFreeze({
    async getReportVersion(key) {
      assert.equal(key, viewed.id);
      return { value: { ...v }, etag };
    },
    async getSigningPackage(key) {
      assert.equal(key, viewed.id);
      return {
        report_id: r.id, review_case_id: r.review_case_id, report_version_id: key,
        version: v.version, version_number: v.version_number, state: v.state,
        reviews: [{ id: id(5), review_type: "professional", decision: "approve" }],
        missing_reviews: [], blockers: [{ code: "not_frozen" }],
      };
    },
  }, r, v);
}

test("professional approval alone suffices when policy requires no second review", async () => {
  const { body, etag } = await prepare(report, viewed);
  assert.equal(etag, '"7"');
  assert.deepEqual(body.required_review_ids, [id(5)]);
  assert.equal(body.report_content_sha256, viewed.report_content_sha256);
  assert.equal(body.bundle_manifest_sha256, viewed.bundle_manifest_sha256);
});

test("different ETag blocks preparation", () => assert.rejects(prepare(report, viewed, '"8"'), /版本/));
for (const field of ["tenant_id", "review_case_id", "report_content_sha256", "bundle_manifest_sha256"]) {
  test(`matching omissions of ${field} cannot establish the reviewed scope`, () =>
    assert.rejects(prepare({ ...report, [field]: undefined }, { ...viewed, [field]: undefined }), /版本/));
}

test("a version read finishing after the actor changes must not request a signing package", async () => {
  const version = Promise.withResolvers();
  let active = true;
  let packageReads = 0;
  const pending = prepareFreeze({
    getReportVersion: () => version.promise,
    async getSigningPackage() { packageReads++; throw new Error("unexpected package read"); },
  }, report, viewed, () => active);
  active = false;
  version.resolve({ value: viewed, etag: '"7"' });
  await assert.rejects(pending, /權限/);
  assert.equal(packageReads, 0);
});
