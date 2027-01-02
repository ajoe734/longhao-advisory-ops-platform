import { useCallback, useEffect, useMemo, useState } from "react";
import { StatePanel } from "../../shell/states";
import { ResearchApi, ResearchProblem } from "./api";
import type { Artifact, Revision, Snapshot, Workspace } from "./api";
import { Difference } from "./Difference";
import { AdoptSourceForm, PublicationScopeForm, ReviewForm, UploadForm } from "./ResearchForms";
import type { ReviewDraft } from "./ResearchForms";
import { CaseChoices, ConfirmContent, DownloadScope, IssueList, StopPanels, WorkSummary } from "./ResearchPanels";
import { dispositionLabels, errorText, reviewLabels, stateLabels, time, useWorkspace } from "./view";
import "./styles.css";

type UploadBase = Snapshot & { downloadedVersion?: string | null; editing?: boolean };

export function ResearchWorkbench({ fetcher, caseId }: { fetcher: typeof fetch; caseId: string }) {
  const api = useMemo(() => new ResearchApi(fetcher, caseId), [fetcher, caseId]);
  const [adopting, setAdopting] = useState(false);
  const [reviewDraft, setReviewDraft] = useState<ReviewDraft | null>(null);
  const [version, setVersion] = useState("");
  const [base, setBase] = useState("");
  const [tick, setTick] = useState(0);
  const [notice, setNotice] = useState("");
  const [downloadError, setDownloadError] = useState("");
  const load = useCallback((signal: AbortSignal) => api.get(version, base, signal), [api, version, base, tick]);
  const result = useWorkspace(load);
  // The screen keys this workbench by case and actor. Keep the native file input
  // mounted within that boundary across reads, including a failed refresh.
  const [pinnedBase, setPinnedBase] = useState<UploadBase | null>(null);
  const snapshot = result.state === "ready" ? result.snapshot : null;
  const workspace = snapshot?.value;
  const selected = workspace?.versions.find((row) => row.id === workspace.selected_version_id);
  const denied = result.state === "error" && result.error instanceof ResearchProblem
    && [401, 403, 404].includes(result.error.status);
  const current = workspace?.report && selected?.id !== workspace.report.current_version_id ? null : snapshot;
  const canKeepDraft = !denied && (!current || current.value.allowed_upload);
  // Idle uploads follow the latest read. A download (including the original, id null)
  // or the first edit pins both the document and the case ETag.
  const uploadBase: UploadBase | null = pinnedBase ?? current;
  useEffect(() => {
    if (!canKeepDraft && pinnedBase) setPinnedBase(null);
  }, [canKeepDraft, pinnedBase]);

  function reload(message: string, compareFrom = "") {
    setNotice(message);
    setVersion("");
    setBase(compareFrom);
    setTick((value) => value + 1);
  }

  async function download(file: Artifact, versionId: string | null = null) {
    setDownloadError("");
    try {
      const objectUrl = URL.createObjectURL(await api.download(file));
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = file.filename;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
      if (snapshot && canKeepDraft) {
        // A later reference download cannot change the base of an existing edit.
        setPinnedBase((previous) => previous?.editing
          ? previous : { ...snapshot, downloadedVersion: versionId });
      }
    } catch (error) {
      setDownloadError(errorText(error));
    }
  }

  return <section className="research-workbench" aria-labelledby="research-workbench-title">
    <h2 id="research-workbench-title">研究工作頁</h2>
    {notice && <p role="status">{notice}</p>}
    {downloadError && <p role="alert">{downloadError}</p>}
    {result.state === "loading" && <StatePanel kind="loading" title="研究工作頁" />}
    {result.state === "error" && (denied
      ? <StatePanel kind="denied" title="您目前不能開啟此研究案" reference={errorText(result.error)} />
      : <StatePanel kind="failed" title="研究工作頁載入失敗" reference={errorText(result.error)} retry={() => reload("")} />)}
    {workspace && (() => {
      const displayedFile = selected ? selected.artifact : workspace.source_artifact;
      const sources = [workspace.source_artifact, ...workspace.versions.map((row) => row.artifact)]
        .filter((file): file is Artifact => !!file && file.id !== displayedFile?.id);
      return <>
        <WorkSummary workspace={workspace} selected={selected} />
        <StopPanels api={api} snapshot={snapshot!} onChanged={reload} />
        {workspace.source_needs_attention && !workspace.source_changes && <p className="panel error" role="alert">來源已有變更或待確認，暫停編修與覆核。</p>}
        <div className="research-columns">
          <section className="panel">
            <h3>決策與研究依據</h3>
            <Origin workspace={workspace} />
            {workspace.source_artifact && <button type="button" onClick={() => void download(workspace.source_artifact!)}>
              下載原研究文件
            </button>}
          </section>
          <section className="panel">
            <h3>{workspace.report?.title ?? "原始研究預覽"}</h3>
            {workspace.versions.length > 0 && <label>查看報告版本
              <select value={selected?.id ?? ""} onChange={(event) => { setVersion(event.target.value); setBase(""); }}>
                {workspace.versions.map((row) => <option key={row.id} value={row.id}>
                  v{row.version_number} · {stateLabels[row.state] ?? row.state}
                </option>)}
              </select>
            </label>}
            {selected?.change_summary && <p>修改摘要：{selected.change_summary}</p>}
            {workspace.preview === null ? <p>原模組目前未提供此文件的合成內容。</p>
              : <pre className="research-preview" tabIndex={0}>{workspace.preview}</pre>}
            {displayedFile && <button type="button" onClick={() => void download(displayedFile, selected?.id)}>下載目前預覽</button>}
            {selected && <VersionEvidence version={selected}
              active={selected.id === workspace.report?.current_version_id && !workspace.closure && workspace.stage !== "closed"} />}
          </section>
        </div>
        {selected && <section className="panel">
          <h3>版本比較</h3>
          {sources.length > 0 && <label>比較基準
            <select value={workspace.comparison_base_asset_id ?? ""} onChange={(event) => setBase(event.target.value)}>
              <option value="">預設上一版或原研究</option>
              {sources.map((file) => <option value={file.id} key={file.id}>{file.filename}</option>)}
            </select>
          </label>}
          <Difference comparison={workspace.comparison} />
        </section>}
        {snapshot && <IssueList key={`issues:${snapshot.etag}`} api={api} snapshot={snapshot} onChanged={reload} />}
      </>;
    })()}
    {workspace?.adoption_blocker && <section className="panel">
      <p role="alert">{workspace.adoption_blocker}</p>
      <p><a href={`#/research/candidates/${encodeURIComponent(workspace.candidate_id)}`}>返回候選核對來源與補件</a></p>
      <button type="button" onClick={() => reload("")}>重新核對來源</button>
    </section>}
    {snapshot && workspace?.adoption && !workspace.report && !uploadBase?.editing &&
      <AdoptSourceForm key={workspace.adoption.digest} api={api} source={workspace.adoption}
        decision={workspace.decision} issues={workspace.open_issues} etag={snapshot.etag} onLock={setAdopting}
        onChanged={(message) => { setAdopting(false); setPinnedBase(null); reload(message); }} />}
    {canKeepDraft && uploadBase && <details className="research-revise" hidden={!current || adopting}
      open={!workspace?.adoption || !!pinnedBase || undefined}
      onChangeCapture={() => { if (!uploadBase.editing) setPinnedBase({ ...uploadBase, editing: true }); }}>
      <summary>外部編修、上傳新版本與差異（選用）</summary>
      {workspace && <DownloadScope workspace={workspace} />}
      <UploadForm api={api} workspace={uploadBase.value} etag={uploadBase.etag} baseId={uploadBase.downloadedVersion}
        discard={workspace?.adoption && uploadBase.editing ? () => { setPinnedBase(null); reload(""); } : undefined}
        comparison={{ current, reload: (assetId) => reload("", assetId),
          accept: (next) => setPinnedBase({ ...next, editing: true }) }}
        onChanged={(message) => { setPinnedBase(null); reload(message); }} />
    </details>}
    {current && selected && workspace && workspace.allowed_reviews.length > 0 &&
      <ReviewForm key={`${selected.id}:${selected.version}`} api={api} version={selected}
        types={workspace.allowed_reviews} issues={workspace.open_issues} draft={reviewDraft} onDraft={setReviewDraft} onChanged={reload} />}
    {current && selected && snapshot && workspace?.allowed_publication_scope &&
      <PublicationScopeForm key={`scope:${selected.id}:${snapshot.etag}`} api={api} version={selected}
        etag={snapshot.etag} shared={workspace.decision?.portfolio_kind !== "member"} onChanged={reload} />}
    {snapshot && selected?.id === workspace?.report?.current_version_id &&
      <ConfirmContent key={`confirm:${snapshot.etag}:${selected?.version}`} api={api} snapshot={snapshot} onChanged={reload} />}
    {current && <CaseChoices key={`choices:${current.etag}`} api={api} snapshot={current} onChanged={reload} />}
  </section>;
}

const directions: Record<string, string> = { entry: "進場", increase: "增持", exit: "出場", decrease: "減持", rebalance: "再平衡" };

function Origin({ workspace }: { workspace: Workspace }) {
  const { decision, source_ref } = workspace;
  return <dl className="research-facts">
    {decision && <>
      {decision.rationale && <><dt>方向與理由</dt><dd>{directions[decision.decision_type ?? ""] ?? "未提供方向"} · {decision.rationale}</dd></>}
      <dt>決策事件</dt><dd>{decision.event_id} · {time(decision.decided_at)}</dd>
      <dt>Portfolio</dt><dd>{decision.portfolio_ref} · {decision.instrument.market} {decision.instrument.instrument_code}</dd>
      <dt>資料時點</dt><dd>{time(decision.data_at)}</dd>
      <dt>事件 SHA-256</dt><dd><code>{decision.event_sha256}</code></dd>
      {decision.linked_report_version_id && <>
        <dt>已關聯正式研究</dt><dd><a href={`#/report-versions/${decision.linked_report_version_id}/sign`}>檢視正式研究版次</a></dd>
      </>}
    </>}
    <dt>來源資料</dt><dd>{source_ref.system} · {source_ref.external_id}</dd>
    <dt>來源 SHA-256</dt><dd><code>{source_ref.checksum_sha256 ?? "未提供"}</code></dd>
    <dt>覆核案件</dt><dd>{workspace.review_case_id}</dd>
  </dl>;
}

function VersionEvidence({ version, active }: { version: Revision; active: boolean }) {
  return <>
    <p><strong>v{version.version_number}</strong> · {time(version.created_at)} · {stateLabels[version.state] ?? version.state}</p>
    {active && version.publication_scope_pending && <p role="status">發布範圍待整合驗證，此版可編修及覆核。</p>}
    {!version.publication_scope_pending && version.decision_scope && <p role="status">正式簽章包已固定決策事件 {version.decision_scope.event_id}、Portfolio {version.decision_scope.portfolio_ref} 與對客範圍；實質變更須重新覆核。</p>}
    <details>
      <summary>訊號、版次與覆核證據</summary>
      <dl className="research-facts">
        {version.adoption && <>
          <dt>原稿確認</dt><dd>{time(version.adoption.confirmed_at)} · <code>{version.adoption.digest}</code></dd>
          <dt>主要風險</dt><dd>{version.adoption.risks}</dd>
          <dt>適用受眾</dt><dd>{version.adoption.audience}</dd>
        </>}
        <dt>文件 SHA-256</dt><dd><code>{version.report_content_sha256}</code></dd>
        <dt>審查包 SHA-256</dt><dd><code>{version.bundle_manifest_sha256}</code></dd>
        {version.decision_scope && <>
          <dt>簽章決策事件</dt><dd>{version.decision_scope.event_id} · <code>{version.decision_scope.event_sha256}</code></dd>
          <dt>簽章 Portfolio</dt><dd>{version.decision_scope.portfolio_kind} · {version.decision_scope.portfolio_ref}</dd>
        </>}
        {version.channel_texts.map((row) => <div className="research-field" key={row.channel}>
          <dt>{row.channel} 訊號</dt><dd>{row.body}<br /><code>{row.body_sha256}</code></dd>
        </div>)}
      </dl>
      {version.reviews.length === 0 ? <p>此版尚無覆核。</p> : <ul>{version.reviews.map((review) => <li key={review.id}>
        {reviewLabels[review.review_type]} · {review.disposition ? dispositionLabels[review.disposition] : review.decision}
        {" · "}{time(review.reviewed_at)} · {review.reviewer_id}
        {review.note && <p>{review.note}</p>}
        <small>覆核證據 {review.checklist_result_asset_id}</small>
      </li>)}</ul>}
    </details>
  </>;
}
