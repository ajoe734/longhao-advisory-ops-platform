import type { M07Api } from "./api";
import type { AdvisoryReport, ReportVersion, SigningPackage } from "./types";

const changed = "報告版本、內容或權限已變更，請重新載入並核對後再凍結。";
const incomplete = "尚未取得核准的必要覆核紀錄，請回研究頁核對此版本。";
const uuid = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;

function approvalIds(pkg: SigningPackage): string[] {
  if (!Array.isArray(pkg.missing_reviews) || !Array.isArray(pkg.blockers) || !Array.isArray(pkg.reviews)) {
    throw new Error(incomplete);
  }
  if (pkg.missing_reviews.length) {
    const missing = pkg.missing_reviews.map(kind =>
      kind === "professional" ? "專業覆核" : kind === "compliance" ? "法遵覆核" : "必要覆核");
    throw new Error(`此版本缺少有效的${missing.join("、")}，請回研究頁補齊後再凍結。`);
  }
  // The package describes signing. Freezing itself clears only this one blocker.
  const blocker = pkg.blockers.find(item => item.code !== "not_frozen");
  if (blocker) throw new Error(blocker.detail || incomplete);

  // M07 supplies record order, including ties on reviewed_at. Resolve each
  // discipline before checking the decision so a later return cannot disappear.
  const latest = new Map(pkg.reviews.map(row => [row.review_type, row]));
  if (!latest.has("professional") || latest.size > 10) throw new Error(incomplete);
  const ids = new Set<string>();
  for (const { review_type, decision, id } of latest.values()) {
    if ((review_type !== "professional" && review_type !== "compliance") ||
        decision !== "approve" || typeof id !== "string" || !uuid.test(id) || ids.has(id)) throw new Error(incomplete);
    ids.add(id);
  }
  return [...ids];
}

/** Keep the version the analyst saw, even when a newer read succeeds. */
export async function prepareFreeze(api: Pick<M07Api, "getReportVersion" | "getSigningPackage">,
  report: AdvisoryReport, viewed: ReportVersion, isActive: () => boolean = () => true) {
  if (![report.id, report.tenant_id, report.review_case_id, viewed.id].every(id => typeof id === "string" && uuid.test(id)) ||
      ![viewed.report_content_sha256, viewed.bundle_manifest_sha256].every(hash => typeof hash === "string" && /^[a-f0-9]{64}$/i.test(hash)) ||
      !Number.isSafeInteger(viewed.version) || !Number.isSafeInteger(viewed.version_number)) {
    throw new Error(changed);
  }
  const { value: current, etag } = await api.getReportVersion(viewed.id);
  if (report.current_version_id !== viewed.id || report.id !== viewed.report_id || report.tenant_id !== viewed.tenant_id ||
      current.id !== viewed.id || current.report_id !== viewed.report_id || current.tenant_id !== viewed.tenant_id ||
      current.version !== viewed.version || current.version_number !== viewed.version_number || etag !== `"${viewed.version}"` ||
      current.report_content_sha256 !== viewed.report_content_sha256 || current.bundle_manifest_sha256 !== viewed.bundle_manifest_sha256 ||
      current.state !== "in_review" || viewed.state !== current.state || !current.allowed_actions.includes("freeze_report_version")) {
    throw new Error(changed);
  }
  // required_review_ids is the result of freeze, never a substitute for approvals.
  if (viewed.required_review_ids.length || current.required_review_ids.length) throw new Error(changed);
  if (!isActive()) throw new Error(changed);
  const pkg = await api.getSigningPackage(viewed.id);
  if (pkg.report_id !== report.id || pkg.review_case_id !== report.review_case_id || pkg.report_version_id !== viewed.id ||
      pkg.version !== viewed.version || pkg.version_number !== viewed.version_number || pkg.state !== viewed.state) {
    throw new Error(changed);
  }
  return { etag, body: {
    report_content_sha256: viewed.report_content_sha256,
    bundle_manifest_sha256: viewed.bundle_manifest_sha256,
    required_review_ids: approvalIds(pkg),
    canonicalization: "RFC8785",
  } };
}
