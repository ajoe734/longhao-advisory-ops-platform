import { useEffect, useMemo, useRef, useState } from "react";
import { idempotencyKey, taipeiTime, useViewState } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import type { FetchM07Api } from "./api";
import { ownerLabels } from "./SigningPackage";
import type { SignatureOutcomeState, SigningOutcomeModel, ViewState } from "./types";
import { failedState } from "./viewState";

export const signatureStates: Record<SignatureOutcomeState, string> = {
  not_requested: "尚未送簽", waiting: "簽署處理中", unknown: "結果未知", established: "供應商已確認簽署，待核驗證據",
  verified: "簽署成功，已核驗", failed: "明確失敗", cancelled: "分析師已取消", not_found: "查無原簽署，確認未成立", expired: "已逾時未簽",
  mismatch: "核驗不符，已隔離", revoked: "簽章已撤銷",
};
const readingStates: Record<SigningOutcomeModel["reading"]["state"], string> = {
  not_ready: "未發布，待簽署結果", publishing: "自動發布中", readable: "正式報告已可讀", blocked: "已簽署，報告尚不可讀",
  withdrawn: "已撤回", corrected: "已由更正版取代",
};
const deliveryStates: Record<SigningOutcomeModel["delivery"]["items"][number]["state"], string> = {
  waiting_basis: "待依據，未傳送", in_progress: "交付中", delivered: "已交付", exception: "有未知或失敗", stopped: "已停止", no_recipient: "目前沒有合資格受眾",
};
const events: Record<string, string> = {
  frozen: "固定簽署內容", requested: "送出簽署", verified: "核驗簽署證據", revoked: "撤銷簽章", published: "自動發布",
  query_waiting: "查詢原筆：仍在處理", query_unknown: "查詢原筆：仍未知", query_established: "查詢原筆：供應商已確認簽署",
  query_failed: "查詢原筆：明確失敗", query_cancelled: "查詢原筆：已取消", query_not_found: "查詢原筆：確認未成立",
  query_conflict: "查詢原筆：前後回執矛盾，已隔離待釐清",
  callback_accepted: "收到供應商回覆", callback_quarantined: "供應商回覆核驗不符，已隔離",
};
const settled: SignatureOutcomeState[] = ["failed", "cancelled", "not_found", "expired", "mismatch"];

/** S07.2. Three separate facts, the original request and whoever has to act. There is no publish button. */
export function SigningOutcome({ api, reportVersionId, revision, onState, onRetry, onRefresh }: {
  api: FetchM07Api; reportVersionId: string;
  /** Raised by the page for every refresh. The outcome is read again with each new value. */
  revision: number;
  /** The state on the page, and null while there is none, so the page can compare it with the batch. */
  onState: (state: SignatureOutcomeState | null) => void;
  /** Back to S07.1. Offered only when nothing was sent, or once the original is known not to have been signed. */
  onRetry: () => void;
  /** The only way to read again, so this outcome, the version and the batch are never refreshed apart. */
  onRefresh: () => void;
}) {
  const [state] = useViewState<ViewState<SigningOutcomeModel>>(
    () => api.getSigningOutcome(reportVersionId).then((value) => ({ kind: "ready" as const, value }))
      .catch((failure) => failedState<SigningOutcomeModel>(failure)), { kind: "loading" }, [api, reportVersionId, revision]);
  useEffect(() => {
    onState(state.kind === "ready" ? state.value.signature.state : null);
    return () => onState(null);
  }, [state, onState]);
  const [querying, setQuerying] = useState(false);
  const [message, setMessage] = useState("");
  // An unanswered query keeps its key, so asking again reads the same receipt.
  const key = useRef<{ request: string, value: string } | null>(null);
  // An answer that arrives after the signer went back to S07.1 must not bring S07.2 back.
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  const retryRule = useMemo(() => "原筆已確認未成立且內容未變，才能重新確認後送出新的簽署。原紀錄會保留。", []);
  if (state.kind === "loading") return <StatePanel kind="loading" title="簽署結果" />;
  if (state.kind === "denied") return <StatePanel kind="denied" reference={state.correlationId ?? "未提供"} />;
  if (state.kind !== "ready") return <StatePanel kind="failed" title="簽署結果載入失敗"
    reference={state.kind === "error" ? state.problem.correlation_id : reportVersionId} retry={onRefresh} />;
  const { value } = state;
  const { signature, reading, delivery, blocker } = value;
  const last = signature.attempts.at(-1);

  async function query(request: string) {
    setQuerying(true);
    setMessage("");
    if (key.current?.request !== request) key.current = { request, value: idempotencyKey("query_original_signature") };
    try {
      const { result } = await api.queryOriginalSignature(reportVersionId, request, key.current.value);
      if (!live.current) return;
      key.current = null;
      setMessage(events[`query_${result}`] ?? "已查詢原筆。");
      onRefresh();
    } catch (failure) {
      if (!live.current) return;
      const problem = failedState(failure);
      if (problem.kind === "error" && problem.problem.code === "signature_already_settled") { key.current = null; onRefresh(); }
      else setMessage("查詢未完成，原筆仍待查。請稍後再查詢，勿重新簽署。");
    } finally { setQuerying(false); }
  }

  return <section className="m07-outcome" aria-labelledby="outcome-title">
    <h1 id="outcome-title">簽署結果與發布</h1>
    <p>{value.title} v{value.version_number} · 更新 {taipeiTime(value.checked_at)}</p>
    <div className="m07-facts-row">
      <section data-fact="signature"><h2>簽署證據</h2><p><strong>{signatureStates[signature.state]}</strong></p>
        {signature.evidence ? <dl>
          <dt>簽署時間</dt><dd>{taipeiTime(signature.evidence.signed_at)}</dd>
          <dt>核驗時間</dt><dd>{taipeiTime(signature.evidence.verified_at)}</dd>
          <dt>簽署人</dt><dd>{signature.evidence.signer_id}</dd>
          <dt>簽署編號</dt><dd>{signature.evidence.signature_id}</dd>
          <dt>內容比對</dt><dd>{signature.evidence.matches_report ? "與報告版本一致" : "與報告版本不符"}</dd>
        </dl> : <p>待取得確定簽署結果。不能手工改為成功，也不能補簽為較早時間。</p>}
      </section>
      <section data-fact="reading"><h2>正式報告可讀</h2><p><strong>{readingStates[reading.state]}</strong></p>
        <ul><li>報告原件：{reading.report_stored ? "已保存且摘要一致" : "無法核對"}</li>
          <li>發布件：{reading.published ? "已建立" : "尚未建立"}</li>
          <li>會員端連結：{reading.readable ? "可讀" : "尚不可讀"}</li>
          <li>受眾授權：{reading.published ? `${reading.recipient_count} 位可收，${reading.stopped_count} 位停止` : "待發布後核對"}</li></ul>
      </section>
      <section data-fact="delivery"><h2>建議交付</h2>
        <p><strong>{delivery.waiting_count ? `${delivery.waiting_count} 件待依據`
          : reading.readable ? `${delivery.items.length} 件已解除依據限制` : "目前不可讀，以下保留交付紀錄"}</strong></p>
        <ul>{delivery.items.map((row, index) => <li key={row.recommendation_version_id}>建議 {index + 1}：{deliveryStates[row.state]}
          {row.publication_id && ["in_progress", "delivered", "exception"].includes(row.state) &&
            `（送達 ${row.delivered}，未知 ${row.unknown}，失敗 ${row.failed}，停止 ${row.stopped}）`}</li>)}</ul>
      </section>
    </div>
    {(signature.state === "unknown" || signature.state === "waiting" || signature.state === "established") && last && <StatePanel
      kind={signature.state === "waiting" ? "pending" : "unknown"} request={last.signature_request_id} owner="簽署本人或法遵覆核人"
      sent={taipeiTime(last.requested_at)} last={last.last_queried_at ? taipeiTime(last.last_queried_at) : "尚無查詢結果"}
      next="供應商回覆或查詢原筆" guidance={signature.state === "established" ? "供應商已確認簽署，等待簽署證據。收到並核驗後自動發布。" : "查明前不發布，也不能再次簽署。"} />}
    {settled.includes(signature.state) && <section className="panel" role="status"><h3>{signatureStates[signature.state]}</h3>
      <p>{signature.state === "mismatch" ? "供應商回覆與目前報告的摘要或範圍不符。須先查明簽署與版本來源，不能人工改為成功。"
        : signature.state === "cancelled" ? "本次簽署由分析師取消，沒有發布。" : "本次簽署沒有成立，沒有發布。"}
        {last?.reason_code && ` 原因代碼 ${last.reason_code}。`}</p><p>{retryRule}</p></section>}
    {signature.state === "verified" && reading.state === "readable" && <p role="status">報告已自動發布且可讀，建議依受眾交付，沒有另外的人工發布步驟。</p>}
    {blocker && <section className="panel error" role="alert"><h3>{reading.state === "blocked" ? "發布阻塞" : "已隔離"}</h3>
      <p>{blocker.detail}</p><p>處理人：{ownerLabels[blocker.owner_role] ?? blocker.owner_role}。
        {reading.state === "blocked" && (["source_changed", "package_replaced", "decision_version_changed", "decision_ended"].includes(blocker.code)
          ? "保留原簽署紀錄。請回原研究核對來源與授權。來源已被取代時，須重新覆核新版並確認建議範圍後簽署，舊版不再用於交付。"
          : "簽署保留有效，修復後由系統以原簽署包自動發布一次，同一內容不需重簽。須修改研究內容時，請回研究頁建立新版並重新簽署。")}</p></section>}
    <p role="status">{message}</p>
    <div className="m07-actions">
      {signature.can_query && last && <button type="button" disabled={querying} aria-busy={querying} onClick={() => void query(last.signature_request_id)}>查詢原簽署</button>}
      {signature.can_retry && <button type="button" onClick={onRetry}>返回簽署重試</button>}
      {signature.state === "not_requested" && <button type="button" onClick={onRetry}>返回簽署</button>}
      {blocker && <a href={blocker.open === "decision" ? `#/research/candidates/decision-inbox?case=${blocker.target_id}`
        // The shell opens the publication list on this placeholder.
        : blocker.open === "publication" ? `#/publications/${blocker.target_id ?? "synthetic-id"}` : "#/operations/jobs"}>檢視發布阻塞</a>}
      {reading.publication_ids[0] && <a href={`#/deliveries?publication=${reading.publication_ids[0]}`}>前往交付</a>}
      <a href={`#/reviews/${value.review_case_id}`}>回原研究</a>
      <button type="button" onClick={onRefresh}>重新載入結果</button>
    </div>
    <details><summary>證據時間軸（{value.timeline.length}）</summary>
      <ol>{value.timeline.map((row, index) => <li key={index}>{taipeiTime(row.at)} · {events[row.event] ?? row.event}{row.ref && ` · ${row.ref}`}</li>)}</ol>
      <dl><dt>報告摘要</dt><dd><code>{value.report_content_sha256}</code></dd><dt>簽署包摘要</dt><dd><code>{value.bundle_manifest_sha256}</code></dd></dl>
      {signature.attempts.length > 1 && <p>共送簽 {signature.attempts.length} 次，先前結果：
        {signature.attempts.slice(0, -1).map((row) => signatureStates[row.state]).join("、")}。</p>}
    </details>
  </section>;
}
