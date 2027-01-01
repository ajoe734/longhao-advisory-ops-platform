import { useId, useState } from "react";
import type { FormEvent } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import type { ResearchApi } from "./api";
import type { Adoption, Disposition, Issue, IssueInput, PublicationScope, Review, ReviewType, Revision, Snapshot, Upload, Workspace } from "./api";
import { useCommand } from "./command";
import { IssueFields, newIssue } from "./ResearchPanels";
import { dispositionLabels, errorText, issueStates, reviewLabels, time } from "./view";

const reviewChecklist: Record<keyof Review["checklist"], string> = {
  source_confirmed: "核對來源、決策與適用範圍",
  figures_confirmed: "核對表格、關鍵數字與結論",
  risks_confirmed: "核對風險揭露及證據依據",
};

function signalOf(version?: Revision) {
  return version?.channel_texts.find((row) => row.channel === "legendflow")?.body ?? "";
}

function reportMetadata(data: FormData) {
  return {
    title: String(data.get("title") ?? "").trim(),
    instrument: {
      market: String(data.get("market") ?? "").trim(),
      instrument_code: String(data.get("instrument_code") ?? "").trim(),
      instrument_type: String(data.get("instrument_type") ?? ""),
    },
  };
}

function ReportFields({ decision, adopting = false }: { decision: Workspace["decision"]; adopting?: boolean }) {
  return <div className="research-form-row">
    <label>報告標題<input name="title" required maxLength={200} /></label>
    <label>市場<input name="market" required maxLength={40}
      defaultValue={decision?.instrument.market ?? ""} readOnly={!!decision} /></label>
    <label>標的<input name="instrument_code" required maxLength={40}
      defaultValue={decision?.instrument.instrument_code ?? ""} readOnly={!!decision} /></label>
    <label>類型<select name="instrument_type" required>
      {adopting && <option value="">請選擇</option>}
      <option value="equity">股票</option><option value="etf">ETF</option><option value="fund">基金</option>
      <option value="bond">債券</option><option value="other_approved">其他已核准類型</option>
    </select></label>
  </div>;
}

export function AdoptSourceForm({ api, source, decision, issues = [], etag, onChanged, onLock }: {
  api: ResearchApi; source: NonNullable<Workspace["adoption"]>; decision: Workspace["decision"]; issues?: Issue[];
  etag: string; onChanged: (text: string) => void; onLock: (locked: boolean) => void;
}) {
  // Only answered issues can be closed. An unanswered one keeps the source from being adopted.
  const own = issues.filter((row) => row.raised_as === "analyst");
  const unanswered = own.some((row) => row.state === "open");
  const command = useCommand((body: Adoption, key: string) => api.adopt(body, etag, key), onChanged, (error) => {
    onLock(false);
    if ([401, 403, 404, 409, 412].includes(error.status)) onChanged(errorText(error));
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (command.busy || command.retry || unanswered) return;
    const data = new FormData(event.currentTarget);
    onLock(true);
    void command.send({
      ...reportMetadata(data), source_digest: source.digest,
      signal_text: String(data.get("signal_text") ?? "").trim(),
      risks: String(data.get("risks") ?? "").trim(), audience: String(data.get("audience") ?? "").trim(),
      source_confirmed: data.has("source_confirmed"), recommendation_confirmed: data.has("recommendation_confirmed"),
      risks_confirmed: data.has("risks_confirmed"), audience_confirmed: data.has("audience_confirmed"),
      ...(own.length ? { resolved_issue_ids: own.map((row) => row.id) } : {}),
    }, idempotencyKey("research-adopt"), "已採用原稿建立首版，請交由另一位人員覆核。");
  }
  return <section className="panel">
    <h3>直接採用原稿</h3>
    <p>原稿未修改也可直接確認，不需要下載或重新上傳。</p>
    <p>{source.artifact.external_id} · v{source.artifact.version} · 資料可用於 {time(source.available_at)}
      {" · "}原稿建立於 {time(source.created_at)} · 授權 {source.license}</p>
    <details><summary>來源附件（{source.attachments.length}）</summary>
      <ul>{source.attachments.map(({ id, ref, preview }) => <li key={id + ref.external_id}>
        {ref.external_id} · <code>{ref.checksum_sha256}</code>
        <pre className="research-preview" tabIndex={0}>{preview}</pre>
      </li>)}</ul>
    </details>
    <form onSubmit={submit} onChange={(event) => {
      if (!event.target.matches('input[type="checkbox"]')) {
        event.currentTarget.querySelectorAll<HTMLInputElement>('input[type="checkbox"]').forEach(check => {
          check.checked = false;
        });
      }
    }}>
      <fieldset className="research-form" disabled={command.busy || !!command.retry}>
        <legend>保留原文建立草稿，覆核後仍須由合格本人確認簽署</legend>
        <ReportFields decision={decision} adopting />
        <label>對客建議草案<textarea name="signal_text" required maxLength={12000} /></label>
        <label>主要風險<input name="risks" required maxLength={200} /></label>
        <label>適用受眾<input name="audience" required maxLength={200} /></label>
        <label><input type="checkbox" name="source_confirmed" required />我已確認本版原稿、附件與時點有效</label>
        <label><input type="checkbox" name="recommendation_confirmed" required />原稿支持本次建議</label>
        <label><input type="checkbox" name="risks_confirmed" required />我已核對風險揭露</label>
        <label><input type="checkbox" name="audience_confirmed" required />我已確認受眾範圍</label>
        {own.map((row) => <label key={row.id}><input type="checkbox" required disabled={row.state === "open"} />
          退修問題已解決：{row.description}{row.state === "open" && "（尚未回覆）"}</label>)}
        <button type="submit" className="research-primary" disabled={unanswered}>採用此來源版本</button>
      </fieldset>
    </form>
    {command.error && <p role="alert">{command.error}</p>}
    {command.busy && <p role="status">正在確認首版…</p>}
    {command.retry && <button type="button" disabled={command.busy} onClick={command.retry}>查回原筆採用結果（未建立時依原條件重送）</button>}
  </section>;
}

export function UploadForm({ api, workspace, etag, onChanged, comparison, discard, baseId = workspace.report?.current_version_id }: {
  api: ResearchApi; workspace: Workspace; etag: string; onChanged: (text: string) => void;
  baseId?: string | null; discard?: () => void;
  comparison?: { current: Snapshot | null; reload: (assetId: string) => void; accept: (snapshot: Snapshot) => void };
}) {
  // The workspace at the start of editing stays pinned until explicit reconfirmation.
  const base = workspace.versions.find((row) => row.id === baseId);
  const baseFile = base ? base.artifact : workspace.source_artifact;
  const current = comparison ? comparison.current : { value: workspace, etag };
  const latest = current?.value.versions.find((row) => row.id === current.value.report?.current_version_id);
  const compare = () => comparison?.reload(baseFile?.id ?? "");
  const upload = useCommand((body: Upload, key: string) => api.upload(body, etag, key), onChanged, (problem) => {
    if (problem.status === 412 || problem.code === "RESEARCH_BASE_MISMATCH") compare();
    else if ([401, 403, 404].includes(problem.status)) onChanged(errorText(problem));
  });
  const fileErrorId = useId();
  const [fileError, setFileError] = useState("");
  const [reading, setReading] = useState(false);
  const stale = upload.problem?.status === 412 || upload.problem?.code === "RESEARCH_BASE_MISMATCH"
    || current?.etag !== etag || base?.id !== latest?.id;
  const blocked = !current || reading || upload.busy || !!upload.retry || stale;
  const unchanged = upload.problem?.code === "RESEARCH_UNCHANGED";
  const decision = workspace.decision;

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (blocked) return;
    const data = new FormData(event.currentTarget);
    const file = data.get("file");
    if (!(file instanceof File) || !file.size || file.size > 65_536) {
      setFileError("請選擇 64 KiB 以內的 UTF-8 文字文件。");
      return;
    }
    setReading(true);
    setFileError("");
    let content: string;
    try {
      const bytes = await file.arrayBuffer();
      content = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    } catch {
      setFileError("無法讀取編修文件。請將檔案另存為 UTF-8 純文字後重新選擇。");
      return;
    } finally {
      setReading(false);
    }
    await upload.send({
      filename: file.name, content,
      change_summary: String(data.get("change_summary") ?? "").trim(),
      signal_text: String(data.get("signal_text") ?? "").trim(),
      ...(base ? { base_version_id: base.id } : {}),
      ...(!workspace.report ? {
        ...reportMetadata(data),
      } : {}),
    }, idempotencyKey("research-upload"), "已建立新版草案，可由另一位人員覆核。");
  }

  return <section className="panel">
    <h3>上傳修訂版本</h3>
    <p>可上傳 64 KiB 以內的 UTF-8 TXT、Markdown 或 CSV。新草稿須重新覆核。</p>
    {workspace.privacy_check && <p>共用研究不可含{workspace.privacy_check.kinds.join("、")}，查到即擋下。
      檢查規則 {workspace.privacy_check.policy_version}（待核定）只比對格式，不能取代人工去識別。</p>}
    {current && stale && !upload.retry && !upload.busy && <section>
      <h4>基底版本過舊</h4>
      <p>請核對最新稿與對客訊號，合併後再確認上傳。原版本會保留。</p>
      {baseFile && current.value.comparison_base_asset_id === baseFile.id && current.value.comparison
        ? <StatePanel kind="changed" viewed={`${base ? "v" + base.version_number : "原稿"}（案件 ${etag}）`}
          current={`${latest ? "v" + latest.version_number : "原稿"}（案件 ${current.etag}）`}
          differences={<>
            <p>請對照上方完整新稿及版本比較。共 {current.value.comparison.change_count} 列有變更。</p>
            <p>基底訊號：{signalOf(base) || "未提供"}</p>
            <p>最新訊號：{signalOf(latest) || "未提供"}</p>
            <p>套入後會保留編修文件、摘要與訊號。請確認已合併修改，再另行送出。</p>
          </>}
          reapplyValid={comparison && current.value.allowed_upload ? () => {
            upload.clear();
            comparison.accept(current);
          } : undefined} />
        : <><p role="alert">尚未取得上傳基底與最新稿的差異，暫停送出。</p>
          {baseFile && <button type="button" onClick={compare}>比較上傳基底與最新稿</button>}</>}
      <button type="button" onClick={() => onChanged("已捨棄這次編修，請重新檢視目前版本。")}>捨棄草稿並返回原稿</button>
    </section>}
    <form onSubmit={(event) => void onSubmit(event)} onChange={() => { if (!stale) upload.clear(); }}>
      <fieldset className="research-form" disabled={blocked}>
        <legend>基底 {base ? `v${base.version_number}` : "原稿"} ／ 目前 {latest ? `v${latest.version_number}` : "原稿"}</legend>
        {!workspace.report && <ReportFields decision={decision} />}
        <label>編修文件<input name="file" type="file" accept=".txt,.md,.csv" required
          aria-invalid={fileError ? true : undefined} aria-describedby={fileError ? fileErrorId : undefined}
          onChange={() => setFileError("")} /></label>
        {fileError && <p id={fileErrorId} role="alert">{fileError}</p>}
        <label>修改摘要<textarea name="change_summary" maxLength={200} rows={2} required /></label>
        <label>對客訊號草案<textarea name="signal_text" maxLength={12000} rows={3}
          defaultValue={signalOf(base)} required /></label>
        <button type="submit">上傳並建立新版本</button>
      </fieldset>
    </form>
    {discard && !stale && <button type="button" disabled={blocked} onClick={discard}>捨棄編修並返回原稿</button>}
    {unchanged && !stale && <>
      <p role="status">無實質變更。文件與對客訊號都與原稿一致，未建立新版。</p>
      <button type="button" onClick={() => onChanged("已返回原稿，可直接審查。")}>返回原稿</button>
    </>}
    {upload.error && !unchanged && (!stale || upload.retry) && <p role="alert">{upload.error}</p>}
    {(reading || upload.busy) && <p role="status">正在建立報告版次…</p>}
    {upload.retry && <>
      <p>恢復時沿用原版本、文件與摘要。若已建立草稿，會取回原回執。若尚未建立，會依原條件送出。</p>
      <button type="button" disabled={upload.busy || !current} onClick={upload.retry}>恢復原筆上傳</button>
    </>}
  </section>;
}

export type ReviewDraft = { target: string; label: string; disposition: Disposition | ""; note: string; issues: IssueInput[] };

export function ReviewForm({ api, version, types, issues = [], draft, onDraft, onChanged }: {
  api: ResearchApi; version: Revision; types: ReviewType[]; issues?: Issue[]; onChanged: (text: string) => void;
  draft?: ReviewDraft | null; onDraft?: (draft: ReviewDraft | null) => void;
}) {
  // Someone else may review or replace the version meanwhile. The opinion stays, the decision is made again.
  const target = `${version.id}:${version.version}`, label = `v${version.version_number}（覆核版次 ${version.version}）`;
  const [stale, setStale] = useState(!!draft && draft.target !== target);
  const [kind, setKind] = useState<ReviewType>(types[0]!);
  const [disposition, setDisposition] = useState<Disposition | "">(stale ? "" : draft?.disposition ?? "");
  const [note, setNote] = useState(draft?.note ?? "");
  const [rows, setRows] = useState<IssueInput[]>(draft?.issues ?? [newIssue()]);
  const [solved, setSolved] = useState<string[]>([]);
  const own = issues.filter((row) => row.raised_as === kind);
  const known = rows.map((row) => !row.issue_id || own.some((item) => item.id === row.issue_id) ? row : newIssue());
  const command = useCommand((body: Review, key: string) => api.review(version.id, body, version.version, key), (text) => {
    onDraft?.(null);
    onChanged(text);
  }, (problem) => {
    onDraft?.({ target, label, disposition, note, issues: rows });
    if (problem.status === 412 || problem.code === "RESEARCH_REVIEW_UNAVAILABLE" || problem.code === "RESEARCH_ISSUE_UNAVAILABLE") {
      onChanged("版次已更新。您的意見已保留，請閱讀差異後重新判斷。");
    }
  });
  const returning = disposition === "request_evidence" || disposition === "return";
  const unsolved = disposition === "approve" && own.some((row) => row.state !== "answered" || !solved.includes(row.id));
  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!disposition || unsolved || command.busy || command.retry) return;
    const data = new FormData(event.currentTarget);
    const asked = known.map((row) => ({ ...row, description: row.description.trim() })).filter((row) => row.description);
    const body: Review = {
      review_type: kind, disposition, note: note.trim(),
      checklist: {
        source_confirmed: data.has("source_confirmed"),
        figures_confirmed: data.has("figures_confirmed"),
        risks_confirmed: data.has("risks_confirmed"),
      },
      ...(disposition === "approve" && own.length ? { resolved_issue_ids: own.map((row) => row.id) } : {}),
      ...(returning ? { issues: asked.length ? asked : [{ ...known[0]!, description: note.trim() }] } : {}),
    };
    void command.send(body, idempotencyKey("research-review"), `已記錄 v${version.version_number} 的${dispositionLabels[disposition]}。`);
  }
  return <section className="panel">
    <h3>覆核確切版本</h3>
    {stale && <StatePanel kind="changed" viewed={draft!.label} current={label}
      differences={<p>請核對上方目前版本、比較結果與他人的覆核。原先填寫的意見與問題已帶回，覆核結果須重新選擇。</p>}
      reapplyValid={() => setStale(false)} />}
    <form onSubmit={onSubmit}>
      <fieldset className="research-form" disabled={command.busy || !!command.retry || stale}>
        <legend>v{version.version_number} · {version.report_content_sha256}</legend>
        <label>覆核職務<select name="review_type" value={kind} onChange={(event) => { setKind(event.target.value as ReviewType); setSolved([]); }}>
          {types.map((type) => <option key={type} value={type}>{reviewLabels[type]}</option>)}
        </select></label>
        <label>覆核結果<select required value={disposition} onChange={(event) => setDisposition(event.target.value as Disposition | "")}>
          <option value="">選擇結果</option>
          {Object.entries(dispositionLabels).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
        </select></label>
        {Object.entries(reviewChecklist).map(([key, label]) =>
          <label className="research-check" key={key}><input name={key} type="checkbox" required={disposition === "approve"} />{label}</label>,
        )}
        {disposition === "approve" && own.length > 0 && <fieldset className="research-form">
          <legend>逐項確認退修問題已解決，並核對新版的其他影響</legend>
          {own.map((row) => <label className="research-check" key={row.id}>
            <input type="checkbox" disabled={row.state !== "answered"} checked={solved.includes(row.id)}
              onChange={(event) => setSolved((now) => event.target.checked ? [...now, row.id] : now.filter((id) => id !== row.id))} />
            {row.description}（{issueStates[row.state]}）</label>)}
          {unsolved && <p role="status">問題未逐項解決前不能確認。補回內容無關時，請再次退回同一問題。</p>}
        </fieldset>}
        {returning && <IssueFields rows={known} setRows={setRows} open={own} optional />}
        {disposition === "reject" && <p role="status">不予確認後，此版不再接受覆核。承辦分析師可建立新版，或不採用本研究。</p>}
        <label>覆核原因<textarea name="note" required maxLength={200} rows={3} value={note} onChange={(event) => setNote(event.target.value)} /></label>
        <button type="submit" disabled={!disposition || unsolved}>送出覆核</button>
      </fieldset>
    </form>
    {command.error && <p role="alert">{command.error}</p>}
    {command.busy && <p role="status">正在儲存覆核…</p>}
    {command.retry && <button type="button" disabled={command.busy} onClick={command.retry}>重試同一筆覆核</button>}
  </section>;
}

export function PublicationScopeForm({ api, version, etag, shared = true, onChanged }: {
  api: ResearchApi; version: Revision; etag: string; shared?: boolean; onChanged: (text: string) => void;
}) {
  const [common, setCommon] = useState(false);
  const command = useCommand((body: PublicationScope, key: string) => api.scope(version.id, body, etag, key), onChanged);
  const signal = version.channel_texts.find((row) => row.channel === "legendflow")?.body ?? "";
  const now = new Date();
  const validUntil = new Date(now.getTime() + 30 * 24 * 60 * 60 * 1000);
  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (command.busy || command.retry) return;
    const data = new FormData(event.currentTarget);
    const action = String(data.get("action")) as PublicationScope["action"];
    const continued = String(data.get("supersedes_recommendation_version_id") ?? "").trim();
    const body: PublicationScope = {
      action,
      rationale: String(data.get("rationale") ?? "").trim(),
      signal_text: String(data.get("signal_text") ?? "").trim(),
      template_version: String(data.get("template_version") ?? "").trim(),
      audience_policy: {
        policy_id: String(data.get("policy_id") ?? "").trim(),
        policy_version: String(data.get("policy_version") ?? "").trim(),
        service_codes: String(data.get("service_codes") ?? "").split(",").map((code) => code.trim()).filter(Boolean),
        restriction_policy_version: String(data.get("restriction_policy_version") ?? "").trim(),
      },
      valid_from: String(data.get("valid_from") ?? "").trim(),
      valid_until: String(data.get("valid_until") ?? "").trim(),
      ...(continued ? { supersedes_recommendation_version_id: continued } : {}),
      ...(common ? { common_reading: { source_distribution_ref: String(data.get("source_distribution_ref") ?? "").trim() } } : {}),
    };
    void command.send(body, idempotencyKey("research-publication-scope"), "已建立含決策與對客範圍的正式版次；請重新完成正式覆核。 ");
  }
  return <section className="panel">
    <h3>確認正式發布範圍</h3>
    <p>此操作會把決策事件、Portfolio、對客文案與受眾規則固定進新的簽章包。它不會覆寫草稿，且新包必須重新覆核。</p>
    <form onSubmit={onSubmit}>
      <fieldset className="research-form" disabled={command.busy || !!command.retry}>
        <legend>以 v{version.version_number} 建立正式簽章包</legend>
        <label>建議動作<select name="action" defaultValue="entry"><option value="entry">進場</option><option value="update">更新</option><option value="exit">出場</option><option value="hold">持有</option><option value="correction">更正</option></select></label>
        <label>延續的建議版本（進場以外必填）<input name="supersedes_recommendation_version_id" inputMode="text" /></label>
        <label>建議理由<textarea name="rationale" required maxLength={12000} rows={3} /></label>
        <label>對客訊號<textarea name="signal_text" required maxLength={12000} rows={3} defaultValue={signal} /></label>
        <label>文案範本版本<input name="template_version" required maxLength={80} defaultValue="research-formal-v1" /></label>
        <label>受眾政策 ID（UUID）<input name="policy_id" required /></label>
        <label>受眾政策版本<input name="policy_version" required maxLength={80} /></label>
        <label>服務代碼（逗號分隔）<input name="service_codes" required maxLength={2400} /></label>
        <label>限制政策版本<input name="restriction_policy_version" required maxLength={80} /></label>
        <label>有效起日（RFC3339）<input name="valid_from" required defaultValue={now.toISOString()} /></label>
        <label>有效迄日（RFC3339）<input name="valid_until" required defaultValue={validUntil.toISOString()} /></label>
        {shared ? <>
          <label className="research-check"><input type="checkbox" checked={common} onChange={(event) => setCommon(event.target.checked)} />
            開放報告本文供有效會員共同閱讀。建議訊息仍只交付上列受眾，附件不對外</label>
          {common && <label>來源再散布授權編號<input name="source_distribution_ref" required maxLength={200} /></label>}
        </> : <p>會員專屬研究只供本人閱讀，不能開放共同閱讀。</p>}
        <button type="submit">建立正式簽章包</button>
      </fieldset>
    </form>
    {command.error && <p role="alert">{command.error}</p>}
    {command.busy && <p role="status">正在固定發布範圍…</p>}
    {command.retry && <button type="button" disabled={command.busy} onClick={command.retry}>重試同一筆範圍確認</button>}
  </section>;
}
