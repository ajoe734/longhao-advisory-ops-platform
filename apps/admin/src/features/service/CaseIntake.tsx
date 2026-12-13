import { useState } from "react";
import { idempotencyKey, navigate } from "../../shell/runtime";
import type { CaseCategory, IntakeChannel } from "../service_cases/types";
import type { ServiceOrigin, ServiceWorkspaceApi } from "./api";

export const CHANNELS: Record<IntakeChannel, string> = { web: "網站", line: "LINE", email: "電子郵件", phone: "電話", onsite: "現場" };
const SUPPORT_CATEGORIES: Partial<Record<CaseCategory, string>> = {
  billing: "帳務", access: "登入與權益", technical: "網站問題", application: "申辦", refund: "退款", complaint: "申訴", other: "其他",
};
export const SERVICE_ORIGINS: Record<ServiceOrigin, string> = {
  contract_service: "契約約定服務", annual_review: "年度回顧", professional_request: "會員專業需求", consented_event_followup: "已同意的活動後聯絡",
};

export function CaseIntake({ api }: { api: ServiceWorkspaceApi }) {
  const [category, setCategory] = useState<CaseCategory>("billing");
  const [origin, setOrigin] = useState<ServiceOrigin | "">("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const advisory = !!origin;
  const contractRequired = origin === "contract_service" || origin === "annual_review";
  return <details className="panel">
    <summary>受理新案件</summary>
    <form className="ux-service-form" onSubmit={async (event) => {
      event.preventDefault();
      const values = new FormData(event.currentTarget);
      const value = (key: string) => String(values.get(key) ?? "").trim();
      setBusy(true);
      setError("");
      try {
        const opened = await api.cases.createCase({
          intake_channel: value("channel"), customer_id: value("customer") || null,
          category: advisory ? (origin === "professional_request" ? "research_question" : "contract") : category,
          service_origin: origin || null, subject: value("subject"), description: value("description"), priority: value("priority"),
          ...(contractRequired || origin === "professional_request" ? { contract_id: value("contract") || null } : {}),
          ...(origin === "consented_event_followup" ? {
            contact_consent_id: value("consent"), original_content_asset_id: value("source"),
          } : {}),
        }, idempotencyKey("create_service_case"));
        navigate(`/support/${opened.value.id}`);
      } catch (failure) {
        setError(failure instanceof Error ? failure.message : "受理失敗。");
      } finally {
        setBusy(false);
      }
    }}>
      <label>來源<select value={origin} onChange={(event) => setOrigin(event.target.value as ServiceOrigin | "")}>
        <option value="">行政客服</option>
        {Object.entries(SERVICE_ORIGINS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      {!advisory && <label>客服分類<select value={category} onChange={(event) => setCategory(event.target.value as CaseCategory)}>
        {Object.entries(SUPPORT_CATEGORIES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>}
      <label>通路<select name="channel">
        {Object.entries(CHANNELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label>優先層級<select name="priority"><option value="normal">一般</option><option value="high">高</option><option value="urgent">緊急</option></select></label>
      <label>已驗證客戶 ID<input name="customer" required={contractRequired || origin === "consented_event_followup"} /></label>
      {(contractRequired || origin === "professional_request") && <label>契約 ID<input name="contract" required={contractRequired} /></label>}
      {origin === "consented_event_followup" && <>
        <label>聯絡同意記錄 ID<input name="consent" required /></label>
        <label>活動來源證據 ID<input name="source" required /></label>
      </>}
      <label>案件主旨<input name="subject" maxLength={200} required /></label>
      <label>問題摘要<textarea name="description" maxLength={12000} required /></label>
      <button type="submit" disabled={busy}>建立案件</button>
      {error && <p role="alert">{error}</p>}
    </form>
  </details>;
}
