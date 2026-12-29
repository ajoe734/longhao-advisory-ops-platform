import { useLayoutEffect, useRef, useState } from "react";
import { idempotencyKey, navigate } from "../../shell/runtime";
import { M13ApiError } from "../service_cases/api";
import { CATEGORY, CHANNELS, PRIORITY } from "../service_cases/labels";
import type { CaseCategory } from "../service_cases/types";
import { refusal } from "./useCommand";
import type { ServiceOrigin, ServiceWorkspaceApi } from "./api";

const SUPPORT_CATEGORIES: CaseCategory[] = ["billing", "access", "technical", "application", "refund", "complaint", "other"];
export const SERVICE_ORIGINS: Record<ServiceOrigin, string> = {
  contract_service: "契約約定服務", annual_review: "年度回顧", professional_request: "會員專業需求", consented_event_followup: "已同意的活動後聯絡",
};

type IntakeCommand = {
  key: string;
  body: Readonly<Record<string, string | null>>;
  origin: ServiceOrigin | "";
  category: CaseCategory;
};

type Pending = { phase: "sending" | "unknown"; command: IntakeCommand };
type Session = {
  id: number;
  pending?: Pending;
  listeners: Set<(created: boolean) => void>;
};

// Queue loads can unmount the form without ending the authenticated API session.
const sessions = new WeakMap<ServiceWorkspaceApi, Session>();
let nextSession = 0;

type IntakeProps = {
  api: ServiceWorkspaceApi;
  followUp?: { customer_id: string; activity_id: string; contact_consent_id: string };
};

export function CaseIntake({ api, followUp }: IntakeProps) {
  let session = sessions.get(api);
  if (!session) {
    session = { id: ++nextSession, listeners: new Set() };
    sessions.set(api, session);
  }
  return <IntakeForm key={session.id} api={api} followUp={followUp} session={session} />;
}

function IntakeForm({ api, session, followUp }: IntakeProps & { session: Session }) {
  const [pending, setPending] = useState(session.pending);
  const [revision, setRevision] = useState(0);
  const original = pending?.command;
  const [category, setCategory] = useState<CaseCategory>(original?.category ?? "billing");
  const [origin, setOrigin] = useState<ServiceOrigin | "">(original?.origin ?? (followUp ? "consented_event_followup" : ""));
  const [error, setError] = useState("");
  const locked = !!pending;
  const busy = pending?.phase === "sending";
  const active = useRef(false);
  useLayoutEffect(() => {
    active.current = true;
    function receive(created: boolean) {
      if (!active.current) return;
      setPending(session.pending);
      setError("");
      if (created) {
        // A previous mount completed. Never offer its submitted values as a new case.
        setRevision(value => value + 1);
        setCategory("billing");
        setOrigin("");
      }
    }
    session.listeners.add(receive);
    receive(false);
    return () => {
      active.current = false;
      session.listeners.delete(receive);
    };
  }, [session]);
  function update(next: Pending | undefined, created = false) {
    session.pending = next;
    session.listeners.forEach(receive => receive(created));
  }
  const initial = original ? original.body : followUp;
  const advisory = !!origin;
  const contractRequired = origin === "contract_service";
  return <details className="panel" open={followUp ? true : undefined}>
    <summary>受理新案件</summary>
    <form key={revision} className="ux-service-form" onSubmit={async (event) => {
      event.preventDefault();
      if (!active.current || busy || session.pending !== pending) return;
      const values = new FormData(event.currentTarget);
      const value = (key: string) => String(values.get(key) ?? "").trim();
      const command = original ?? {
        key: idempotencyKey("create_service_case"), origin, category,
        body: Object.freeze({
          intake_channel: value("channel"), customer_id: value("customer") || null,
          category: advisory ? (origin === "professional_request" ? "research_question" : "contract") : category,
          service_origin: origin || null, subject: value("subject"), description: value("description"), priority: value("priority"),
          ...(contractRequired || origin === "professional_request" || (!advisory && value("contract")) ? { contract_id: value("contract") || null } : {}),
          ...(origin === "consented_event_followup" ? {
            contact_consent_id: value("consent"),
            activity_id: value("activity"),
            ...(value("source") ? { original_content_asset_id: value("source") } : {}),
          } : {}),
          ...(!advisory && value("delivery") ? { delivery_id: value("delivery") } : {}),
          ...(!advisory && value("payment") ? { payment_id: value("payment") } : {}),
          ...(value("publication") ? { publication_id: value("publication") } : {}),
        }),
      };
      update({ phase: "sending", command });
      let id: string;
      try {
        const opened = await api.cases.createCase(command.body, command.key);
        id = opened.value?.id;
        if (typeof id !== "string" || !id.trim()) throw new Error("Missing case ID");
      } catch (failure) {
        const status = failure instanceof M13ApiError ? failure.problem?.status : undefined;
        // A rejected recovery cannot resolve a previously lost response.
        const refused = status && [400, 401, 403, 404, 409, 412, 422, 428, 429].includes(status);
        if (!original && refused) {
          update(undefined);
          if (active.current && failure instanceof M13ApiError) {
            setError(status === 429 ? "已達速率限制（429），請稍後再送出。" : `受理遭拒（${status}）。${refusal(failure)}`);
          }
        } else {
          update({ phase: "unknown", command });
          if (active.current && refused) setError(`重送遭拒（${status}），原受理結果仍未確認。請洽主管核對原案，勿另建同案。`);
        }
        return;
      }
      // Keep the submitting form locked through navigation. Other mounts reset.
      const shouldNavigate = active.current;
      active.current = false;
      update(undefined, true);
      if (shouldNavigate) navigate(`/support/${encodeURIComponent(id)}`);
    }}>
      <label>來源<select disabled={locked} value={origin} onChange={(event) => setOrigin(event.target.value as ServiceOrigin | "")}>
        <option value="">行政客服</option>
        {Object.entries(SERVICE_ORIGINS).filter(([key]) => key !== "annual_review").map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      {!advisory && <label>客服分類<select disabled={locked} value={category} onChange={(event) => setCategory(event.target.value as CaseCategory)}>
        {SUPPORT_CATEGORIES.map(key => <option key={key} value={key}>{CATEGORY[key]}</option>)}
      </select></label>}
      <label>通路<select name="channel" disabled={locked} defaultValue={original?.body.intake_channel ?? undefined}>
        {Object.entries(CHANNELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label>優先層級<select name="priority" disabled={locked} defaultValue={original?.body.priority ?? undefined}>
        {Object.entries(PRIORITY).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label>已驗證客戶 ID<input name="customer" disabled={locked} defaultValue={initial?.customer_id ?? undefined} required={contractRequired || origin === "consented_event_followup"} /></label>
      {(contractRequired || origin === "professional_request" || !advisory) && <label>契約 ID<input name="contract" disabled={locked} defaultValue={original?.body.contract_id ?? undefined} required={contractRequired} /></label>}
      {origin === "consented_event_followup" && <>
        <label>聯絡同意記錄 ID<input name="consent" disabled={locked} defaultValue={initial?.contact_consent_id ?? undefined} required /></label>
        <label>會員活動 ID<input name="activity" defaultValue={initial?.activity_id ?? undefined} required disabled={locked} /></label>
        <label>活動來源證據 ID（選填）<input name="source" disabled={locked} defaultValue={original?.body.original_content_asset_id ?? undefined} /></label>
      </>}
      {!advisory && <>
        <label>原交付 ID（選填）<input name="delivery" disabled={locked} defaultValue={original?.body.delivery_id ?? undefined} /></label>
        <label>原付款 ID（選填）<input name="payment" disabled={locked} defaultValue={original?.body.payment_id ?? undefined} /></label>
      </>}
      {(!advisory || origin === "professional_request") && <label>原研究發布 ID（選填）<input name="publication" disabled={locked} defaultValue={original?.body.publication_id ?? undefined} /></label>}
      <label>案件主旨<input name="subject" disabled={locked} defaultValue={original?.body.subject ?? undefined} maxLength={200} required /></label>
      <label>問題摘要<textarea name="description" disabled={locked} defaultValue={original?.body.description ?? undefined} maxLength={12000} required /></label>
      <button type="submit" disabled={busy}>{busy ? "受理中…" : original ? "重送原請求" : "建立案件"}</button>
      {original && !busy && !error && <p role="alert">受理結果尚未確認。請重送原請求以確認結果，勿另建同案。</p>}
      {error && <p role="alert">{error}</p>}
    </form>
  </details>;
}
