import React, { useState } from "react";
import type { Publication, ViewState } from "./types";
import { isAllowed } from "./viewState";

export function CorrectionWorkspace({
  original,
  replacement,
  onLookup,
  onReload,
  onSubmit,
}: {
  original: ViewState<Publication>;
  replacement: ViewState<Publication> | null;
  onLookup: (id: string) => void;
  onReload: () => void;
  onSubmit: (replacementPublicationId: string, replacementReportVersionId: string, reasonCode: string) => void;
}) {
  const [replacementPublicationId, setReplacementPublicationId] = useState("");
  const [reasonCode, setReasonCode] = useState("");
  const [lookup, setLookup] = useState<{ id: string; previous: Publication | null } | null>(null);
  const [minimumVersion, setMinimumVersion] = useState(0);

  // PublicationScreen keys this workspace by the original publication ID.
  // A failed reload must not erase a newer version already reported by a 412.
  const current = original.kind === "ready" ? original.value : null;
  const observedVersion = original.kind === "conflict" ? original.currentVersion
    : original.kind === "stale" ? original.value.version : current?.version;
  const behind = current !== null && current.version < minimumVersion;
  const canCorrect = current !== null && !behind && isAllowed(current.allowed_actions, "link_publication_correction");
  React.useLayoutEffect(() => {
    if (observedVersion !== undefined) setMinimumVersion(previous => Math.max(previous, observedVersion));
    // Keep the draft, but never transfer a lookup across versions or grants.
    setLookup(null);
  }, [canCorrect, current?.tenant_id, current?.id, observedVersion]);

  React.useLayoutEffect(() => {
    if (replacement?.kind === "loading") {
      // After a new read starts, even an unchanged response can be verified.
      setLookup(request => request && { id: request.id, previous: null });
    } else if (replacement?.kind !== "ready") {
      setLookup(null);
    }
  }, [replacement?.kind]);

  if (original.kind === "loading") return <main aria-busy="true"><p role="status">正在載入原發布內容…</p></main>;
  if (original.kind === "denied") return <main><h1>無權限</h1><p>此發布不存在或不在你的授權範圍。</p></main>;
  if (original.kind === "error") return <main>
    <h1>資料載入失敗</h1>
    <p role="alert">{original.problem.code}（{original.problem.correlation_id}）</p>
    {original.problem.retryable && <button type="button" onClick={onReload}>重新載入</button>}
  </main>;
  if (original.kind === "processing") return <main><p role="status">背景處理中，收據：{original.receiptId}</p></main>;
  if (original.kind === "empty") return <main><p>{original.message}</p></main>;

  const originalPublication = original.value;
  const result = replacement?.kind === "ready" ? replacement.value : null;
  // onLookup starts a read. The result held by the parent before that click
  // is not evidence of a new read, even when the requested ID is unchanged.
  const replacementPublication = canCorrect && lookup && result && result !== lookup.previous
    && result.id === lookup.id && result.tenant_id === originalPublication.tenant_id ? result : null;
  const replacementMatchesInput = replacementPublication !== null
    && replacementPublication.state === "published"
    && replacementPublication.id !== originalPublication.id
    && replacementPublicationId.trim() === replacementPublication.id;

  return (
    <main className="m08-stack">
      {(original.kind === "conflict" || behind) && (
        <aside role="alert"><strong>版本衝突</strong><p>{original.message} 伺服器版本：{original.kind === "conflict" ? original.currentVersion : minimumVersion}</p><button onClick={onReload}>重載並比較</button></aside>
      )}
      {original.kind === "stale" && <aside role="status"><strong>部分資料已過期</strong><p>{original.message}</p><button onClick={onReload}>重新載入</button></aside>}
      <header className="m08-panel">
        <p className="m08-eyebrow">更正工作頁</p>
        <h1>原發布 {originalPublication.id}</h1>
        <p>已送內容永久可稽核；更正不會覆寫原訊息，只會新增關聯。</p>
      </header>
      <section className="m08-correction-grid">
        <article aria-labelledby="original-heading" className="m08-panel">
          <h2 id="original-heading">原內容</h2>
          <p>狀態：{originalPublication.state}</p>
          <p>受眾人數：{originalPublication.recipient_count}</p>
          <p>報告版本：{originalPublication.report_version_id}</p>
          <p>有效期限：{new Date(originalPublication.valid_until).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })}</p>
        </article>
        <article aria-labelledby="replacement-heading" className="m08-panel">
          <h2 id="replacement-heading">更正內容（需為已發布的新版本）</h2>
          {replacementPublication ? (
            <>
              <p>狀態：{replacementPublication.state}</p>
              <p>報告版本：{replacementPublication.report_version_id}</p>
              {!replacementMatchesInput && (
                <p role="status">請核對輸入的 ID，替代內容須為另一筆已發布的版本。</p>
              )}
            </>
          ) : (
            <p>{replacementPublicationId.trim() ? "請重新查詢並核對替代發布後再送出。" : "請先輸入已簽署且已發布的替代發布 ID。"}</p>
          )}
        </article>
      </section>
      <form
        className="m08-panel"
        aria-label="建立更正關聯"
        onSubmit={(event) => {
          event.preventDefault();
          if (canCorrect && replacementMatchesInput && reasonCode.trim()) {
            onSubmit(replacementPublication.id, replacementPublication.report_version_id, reasonCode.trim());
          }
        }}
      >
        <label htmlFor="replacement-publication-id">替代發布 ID</label>
        <input
          id="replacement-publication-id"
          value={replacementPublicationId}
          onChange={(event) => setReplacementPublicationId(event.target.value)}
          disabled={!canCorrect}
        />
        <button type="button" disabled={!canCorrect || !replacementPublicationId.trim() || replacement?.kind === "loading"}
          onClick={() => {
            const id = replacementPublicationId.trim();
            setLookup({ id, previous: result });
            onLookup(id);
          }}>查詢替代發布</button>
        {replacement?.kind === "loading" && <p role="status">正在核對替代版本…</p>}
        {replacement && ["error", "denied", "empty"].includes(replacement.kind) &&
          <p role="alert">無法讀取替代發布，請核對 ID 與權限。</p>}
        <label htmlFor="correction-reason">更正理由</label>
        <input id="correction-reason" value={reasonCode} onChange={(event) => setReasonCode(event.target.value)} disabled={!canCorrect} maxLength={80} />
        <button type="submit" disabled={!canCorrect || !replacementMatchesInput || !reasonCode.trim()}>
          建立更正連結
        </button>
        {!canCorrect && <p role="status">{current && !behind
          ? "目前狀態或角色不允許建立更正。只有已發布或部分失敗的訊息可被更正。"
          : "請先重載原發布，再重新核對替代發布。"}</p>}
      </form>
    </main>
  );
}
