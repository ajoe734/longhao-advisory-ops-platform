import React from "react";
import type { ReportVersion, ViewState } from "./types";
import { isAllowed } from "./viewState";
import { taipeiTime } from "../../shell/runtime";

export interface SigningCredential {
  signerDisplayName: string;
  credentialId: string;
  qualificationStatus: "qualified" | "unknown";
  /** Why the qualification is not confirmed, when the server or query said so. */
  blockingReason?: string;
  validUntil?: string;
}

// Snapshot the JSON contract by value, including nested channel, audience and
// review data. The caller may update an existing object between renders.
function previewKey(state: ViewState<ReportVersion>, signer: SigningCredential, scope: string) {
  return JSON.stringify([state, scope, signer.credentialId, signer.qualificationStatus, signer.signerDisplayName]);
}

export function SignatureConfirmation({ state, signer, scope = "", children, onConfirmSign, onReload }: {
  state: ViewState<ReportVersion>;
  signer: SigningCredential;
  /** What else the signer confirms, as text. Any change to it needs a new confirmation. */
  scope?: string;
  /** The package and the list of decisions, shown before the confirmation. */
  children?: React.ReactNode;
  /** Left out where the version is only shown (S07.2). Nothing can then be ticked or signed, whatever the signer's qualification. */
  onConfirmSign?: () => void | Promise<void>;
  onReload: () => void;
}) {
  const [recheck, setRecheck] = React.useState<{
    tenantId: string; reportId: string; versionId: string; minimumVersion: number;
  }>();
  const preview = previewKey(state, signer, scope);
  const [reviewedPreview, setReviewedPreview] = React.useState<string>();
  const reviewed = reviewedPreview === preview;
  const [submission, setSubmission] = React.useState<"idle" | "pending" | "error">("idle");
  const pending = submission === "pending";
  const activeRequest = React.useRef<{ previewChanged: boolean } | null>(null);
  React.useLayoutEffect(() => {
    // A reload goes through loading and may fail. Keep the version we must
    // catch up to, but never carry a confirmation to another read or signer.
    setReviewedPreview(undefined);
    // A new preview invalidates feedback, but cannot release an outstanding request.
    if (activeRequest.current) activeRequest.current.previewChanged = true;
    setSubmission(previous => previous === "error" ? "idle" : previous);
    if (state.kind !== "conflict" && state.kind !== "stale") return;
    const { tenant_id: tenantId, report_id: reportId, id: versionId, version } = state.value;
    const minimum = state.kind === "conflict" ? state.currentVersion : version;
    setRecheck(previous => ({
      tenantId, reportId, versionId,
      minimumVersion: previous && previous.tenantId === tenantId && previous.versionId === versionId
        ? Math.max(previous.minimumVersion, minimum) : minimum,
    }));
  }, [state, preview]);

  const waiting = pending && <p id="sign-pending" role="status">簽署請求送出中，請稍候。</p>;
  if (state.kind === "loading") return <p role="status">簽署確認頁載入中…</p>;
  if (state.kind === "denied") return <p role="alert">無權限或版本不存在。</p>;
  if (state.kind === "error") return <div role="alert">
    <p>{state.problem.code}（{state.problem.correlation_id}）</p>
    {waiting}
    {state.problem.retryable && <button type="button" disabled={pending} onClick={onReload}>重載版本</button>}
  </div>;
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind === "processing") return <p role="status">簽署請求處理中，收據：{state.receiptId}</p>;
  const version = state.value;
  const reinspection = recheck !== undefined && recheck.tenantId === version.tenant_id && recheck.reportId === version.report_id;
  // currentVersion is the CAS version of this resource, not the report's edition number.
  const mustReload = state.kind !== "ready"
    || (reinspection && recheck.versionId === version.id && version.version < recheck.minimumVersion);
  let blockedReason: string | undefined;
  if (mustReload) {
    blockedReason = state.kind === "stale"
      ? "顯示資料可能已過期，請重載並重新檢視後再簽署"
      : "版本衝突，請重載並重新檢視後再簽署";
  } else if (["signature_pending", "signed", "superseded", "withdrawn"].includes(version.state)) {
    blockedReason = "此版本已送簽，不能重複簽署。結果請看簽署結果與發布";
  } else if (!onConfirmSign) {
    blockedReason = "這裡只供查看先前的簽署紀錄，不能簽署。要簽署時，請返回簽署頁重新查詢資格並確認整包內容";
  } else if (version.state !== "ready_to_sign") {
    blockedReason = "缺任一必要覆核或凍結尚未完成，暫不能簽署";
  } else if (!isAllowed(version.allowed_actions, "request_analyst_signature")) {
    blockedReason = "目前角色或資格不允許簽署";
  } else if (signer.qualificationStatus !== "qualified") {
    blockedReason = signer.blockingReason ?? "目前簽署者資格未確認，暫不能簽署";
  }
  const showReview = !blockedReason;
  const reviewAction = reinspection ? "重新檢視" : "檢視";
  const missingReason = showReview && !reviewed ? `請先確認已${reviewAction}此版本` : blockedReason;
  const allowed = !pending && missingReason === undefined;

  async function confirmSign() {
    // A second activation can arrive before React commits the disabled button.
    if (!onConfirmSign || !allowed || activeRequest.current || previewKey(state, signer, scope) !== reviewedPreview) return;
    const request = { previewChanged: false };
    activeRequest.current = request;
    setSubmission("pending");
    let rejected = false;
    try {
      const completion = onConfirmSign();
      if (completion) await completion;
    } catch {
      rejected = true;
    } finally {
      // SignScreen owns the API result. Never infer signature or publication success here.
      if (activeRequest.current === request) {
        setSubmission(rejected && !request.previewChanged ? "error" : "idle");
      }
      // Also guard synchronous returns and throws for the rest of this turn.
      queueMicrotask(() => {
        if (activeRequest.current === request) activeRequest.current = null;
      });
    }
  }

  return <section className="m07-panel" aria-labelledby="sign-confirm-title">
    <h1 id="sign-confirm-title">簽署確認</h1>
    {mustReload && <div role={state.kind === "stale" ? "status" : "alert"}>
      <strong id="sign-blocked">{missingReason}</strong>
      {state.message && <p>{state.message}</p>}
      <button type="button" disabled={pending} onClick={onReload}>重載版本</button>
    </div>}
    <dl>
      <dt>將簽的精確版本</dt><dd>{version.id}（v{version.version_number}）</dd>
      <dt>內容雜湊</dt><dd>{version.report_content_sha256}</dd>
      <dt>訊息包雜湊</dt><dd>{version.bundle_manifest_sha256}</dd>
      <dt>有效期限</dt><dd>{version.valid_from} — {version.valid_until}</dd>
      {version.decision_scope && <>
        <dt>已簽決策事件</dt><dd>{version.decision_scope.event_id} · {version.decision_scope.event_sha256}</dd>
        <dt>已簽 Portfolio</dt><dd>{version.decision_scope.portfolio_kind} · {version.decision_scope.portfolio_ref}</dd>
      </>}
      <dt>簽署者</dt><dd>{signer.signerDisplayName}</dd>
      <dt>有效資格</dt><dd>{signer.credentialId}（{signer.qualificationStatus === "qualified" ? "資格有效" : "資格未確認"}）</dd>
      {signer.qualificationStatus === "qualified" && signer.validUntil && <>
        <dt>資格期限</dt><dd>{taipeiTime(signer.validUntil)}</dd>
        <dt>資格範圍</dt><dd>分析師簽署研究報告，僅限此報告版本</dd>
      </>}
    </dl>
    <section aria-labelledby="sign-channels-title">
      <h2 id="sign-channels-title">所有渠道文案與受眾規則</h2>
      <ul>
        {version.channel_texts.map(text => <li key={text.channel}><strong>{text.channel}</strong>：{text.body}</li>)}
      </ul>
      <p>受眾服務範圍：{version.audience_policy.service_codes.join("、")}（需 entitlement 狀態：{version.audience_policy.required_entitlement_state}）</p>
    </section>
    {children}
    <p role="status" className="m07-auto-publish-notice">簽署後自動發布；成功驗證簽章後系統會自動依上列通路與受眾規則發布，沒有另外的人工發布步驟。</p>
    {showReview && <label>
      <input type="checkbox" disabled={pending} checked={reviewed} onChange={event => setReviewedPreview(event.target.checked ? preview : undefined)} />
      我已{reviewAction}此版本的內容、通路文案與受眾規則
    </label>}
    {missingReason && !mustReload && <p id="sign-blocked" role="status">{missingReason}</p>}
    {waiting}
    {submission === "error" && <p role="alert">無法確認簽署結果，請先查詢原筆狀態。</p>}
    <button type="button" disabled={!allowed} title={missingReason} aria-busy={pending}
      aria-describedby={missingReason ? "sign-blocked" : pending ? "sign-pending" : undefined}
      onClick={allowed ? confirmSign : undefined}>
      確認簽署（簽署後自動發布）
    </button>
  </section>;
}
