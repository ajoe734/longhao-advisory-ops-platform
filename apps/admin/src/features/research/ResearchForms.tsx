import { useId, useState } from "react";
import type { FormEvent } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { ResearchApi, ResearchProblem } from "./api";
import type { Disposition, PublicationScope, Review, ReviewType, Revision, Upload, Workspace } from "./api";
import { dispositionLabels, errorText, reviewLabels } from "./view";

const reviewChecklist: Record<keyof Review["checklist"], string> = {
  source_confirmed: "核對來源、決策與適用範圍",
  figures_confirmed: "核對表格、關鍵數字與結論",
  risks_confirmed: "核對風險揭露及證據依據",
};

function useCommand<T>(submit: (body: T, key: string) => Promise<unknown>, onChanged: (text: string) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState<{ body: T; key: string; success: string } | null>(null);
  async function send(body: T, key: string, success: string) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await submit(body, key);
      setRetry(null);
      onChanged(success);
    } catch (failure) {
      if (failure instanceof ResearchProblem && failure.status === 412) {
        onChanged("版次已更新，請重新核對後送出。");
      } else {
        setError(errorText(failure));
        setRetry(!(failure instanceof ResearchProblem) || failure.status >= 500 ? { body, key, success } : null);
      }
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, retry, send };
}

export function UploadForm({ api, workspace, etag, onChanged }: {
  api: ResearchApi; workspace: Workspace; etag: string; onChanged: (text: string) => void;
}) {
  const upload = useCommand((body: Upload, key: string) => api.upload(body, etag, key), onChanged);
  const fileErrorId = useId();
  const [fileError, setFileError] = useState("");
  const [reading, setReading] = useState(false);
  const latest = workspace.versions.find((row) => row.id === workspace.report?.current_version_id);
  const decision = workspace.decision;

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (reading || upload.busy || upload.retry) return;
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
      ...(latest ? { base_version_id: latest.id } : {}),
      ...(!workspace.report ? {
        title: String(data.get("title") ?? "").trim(),
        instrument: {
          market: String(data.get("market") ?? "").trim(),
          instrument_code: String(data.get("instrument_code") ?? "").trim(),
          instrument_type: String(data.get("instrument_type") ?? ""),
        },
      } : {}),
    }, idempotencyKey("research-upload"), "已建立新版草案，可由另一位人員覆核。");
  }

  return <section className="panel">
    <h3>上傳修訂版本</h3>
    <p>可在外部編修後上傳 UTF-8 TXT、Markdown 或 CSV。每次送出建立獨立版次。</p>
    <form onSubmit={(event) => void onSubmit(event)}>
      <fieldset className="research-form" disabled={reading || upload.busy || !!upload.retry}>
        <legend>{latest ? `基於 v${latest.version_number}` : "第一版研究"}</legend>
        {!workspace.report && <div className="research-form-row">
          <label>報告標題<input name="title" required maxLength={200} /></label>
          <label>市場<input name="market" required maxLength={40}
            defaultValue={decision?.instrument.market ?? ""} readOnly={!!decision} /></label>
          <label>標的<input name="instrument_code" required maxLength={40}
            defaultValue={decision?.instrument.instrument_code ?? ""} readOnly={!!decision} /></label>
          <label>類型<select name="instrument_type">
            <option value="equity">股票</option><option value="etf">ETF</option><option value="fund">基金</option>
            <option value="bond">債券</option><option value="other_approved">其他已核准類型</option>
          </select></label>
        </div>}
        <label>編修文件<input name="file" type="file" accept=".txt,.md,.csv" required
          aria-invalid={fileError ? true : undefined} aria-describedby={fileError ? fileErrorId : undefined}
          onChange={() => setFileError("")} /></label>
        {fileError && <p id={fileErrorId} role="alert">{fileError}</p>}
        <label>修改摘要<textarea name="change_summary" maxLength={200} rows={2} required /></label>
        <label>對客訊號草案<textarea name="signal_text" maxLength={12000} rows={3}
          defaultValue={latest?.channel_texts.find((row) => row.channel === "legendflow")?.body ?? ""} required /></label>
        <button type="submit">上傳並建立新版本</button>
      </fieldset>
    </form>
    {upload.error && <p role="alert">{upload.error}</p>}
    {(reading || upload.busy) && <p role="status">正在建立報告版次…</p>}
    {upload.retry && <button type="button" onClick={() => {
      const pending = upload.retry;
      if (pending) void upload.send(pending.body, pending.key, pending.success);
    }}>重試同一筆上傳</button>}
  </section>;
}

export function ReviewForm({ api, version, types, onChanged }: {
  api: ResearchApi; version: Revision; types: ReviewType[]; onChanged: (text: string) => void;
}) {
  const command = useCommand((body: Review, key: string) => api.review(version.id, body, version.version, key), onChanged);
  const [disposition, setDisposition] = useState<Disposition | "">("");
  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!disposition || command.busy || command.retry) return;
    const data = new FormData(event.currentTarget);
    const body: Review = {
      review_type: String(data.get("review_type")) as ReviewType, disposition,
      note: String(data.get("note") ?? "").trim(),
      checklist: {
        source_confirmed: data.has("source_confirmed"),
        figures_confirmed: data.has("figures_confirmed"),
        risks_confirmed: data.has("risks_confirmed"),
      },
    };
    void command.send(body, idempotencyKey("research-review"), `已記錄 v${version.version_number} 的${dispositionLabels[disposition]}。`);
  }
  return <section className="panel">
    <h3>覆核確切版本</h3>
    <form onSubmit={onSubmit}>
      <fieldset className="research-form" disabled={command.busy || !!command.retry}>
        <legend>v{version.version_number} · {version.report_content_sha256}</legend>
        <label>覆核職務<select name="review_type">
          {types.map((kind) => <option key={kind} value={kind}>{reviewLabels[kind]}</option>)}
        </select></label>
        <label>覆核結果<select required value={disposition} onChange={(event) => setDisposition(event.target.value as Disposition | "")}>
          <option value="">選擇結果</option>
          {Object.entries(dispositionLabels).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
        </select></label>
        {Object.entries(reviewChecklist).map(([key, label]) =>
          <label className="research-check" key={key}><input name={key} type="checkbox" required={disposition === "approve"} />{label}</label>,
        )}
        <label>覆核原因<textarea name="note" required maxLength={200} rows={3} /></label>
        <button type="submit" disabled={!disposition}>送出覆核</button>
      </fieldset>
    </form>
    {command.error && <p role="alert">{command.error}</p>}
    {command.busy && <p role="status">正在儲存覆核…</p>}
    {command.retry && <button type="button" onClick={() => {
      const pending = command.retry;
      if (pending) void command.send(pending.body, pending.key, pending.success);
    }}>重試同一筆覆核</button>}
  </section>;
}

export function PublicationScopeForm({ api, version, etag, onChanged }: {
  api: ResearchApi; version: Revision; etag: string; onChanged: (text: string) => void;
}) {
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
        <button type="submit">建立正式簽章包</button>
      </fieldset>
    </form>
    {command.error && <p role="alert">{command.error}</p>}
    {command.busy && <p role="status">正在固定發布範圍…</p>}
    {command.retry && <button type="button" onClick={() => {
      const pending = command.retry;
      if (pending) void command.send(pending.body, pending.key, pending.success);
    }}>重試同一筆範圍確認</button>}
  </section>;
}
