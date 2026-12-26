import { useState, type FormEvent } from "react";
import { confirmImpact } from "../../shell/states";
import { taipeiTime } from "../../shell/runtime";
import { EvidenceSelection, evidenceCandidates } from "./EvidenceSelection";
import { useDraftFields, type CaseDraft } from "./caseDraft";
import { INVESTIGATION_LABEL, ITEM_LABEL, RECOMMENDATION_LABEL, SCOPE_LABEL, codes, list } from "./labels";
import type { ActionDetail, AmlCaseInvestigation, DecisionDetail, InvestigationAction, Recommendation, RequestedItem,
  RestrictionScope, ReviewAction, ViewState } from "./types";

// Even a same-version reread may have different permissions or previews.
// A selection belongs to the exact detail response that the operator saw.
function useEvidenceSelection(state: ViewState<AmlCaseInvestigation>) {
  const [selection, select] = useState<{ snapshot: AmlCaseInvestigation; ids: string[] }>();
  const snapshot = state.kind === "ready" ? state.value : undefined;
  return [
    snapshot && selection?.snapshot === snapshot ? selection.ids : [],
    (ids: string[]) => select(snapshot ? { snapshot, ids } : undefined),
  ] as const;
}

export function RestoredDraft({ shown }: { shown: boolean }) {
  return shown ? <p role="status">已還原未送出的內容，證據須重新選取。</p> : null;
}

// The end of the chosen Taipei day. No statutory or company deadline is assumed.
const endOfDay = (date: string) => new Date(`${date}T23:59:59+08:00`).toISOString();

function Choices<K extends string>({ legend, labels, selected, onChange, disabled }: {
  legend: string; labels: Record<K, string>; selected: K[]; onChange: (next: K[]) => void; disabled: boolean;
}) {
  return <fieldset className="m04-choices" disabled={disabled}>
    <legend>{legend}</legend>
    {codes(labels).map(code => <label key={code}>
      <input type="checkbox" value={code} checked={selected.includes(code)}
        onChange={() => onChange(selected.includes(code) ? selected.filter(value => value !== code) : [...selected, code])} />
      {labels[code]}
    </label>)}
  </fieldset>;
}

// Synthetic wording. It can only ever contain the chosen items and the date.
export function customerNotice(items: readonly RequestedItem[], due: string | null | undefined) {
  return `為完成本次申辦的資料確認，請${due ? `於 ${taipeiTime(due)} 前` : ""}在網站補充：${list(ITEM_LABEL, items)}。`;
}

const nextStep: Record<InvestigationAction, string> = {
  record_investigation: "只保存調查紀錄，不改變關係狀態。",
  request_edd: "案件轉為審查中。勾選的項目會產生對客中性補證要求，由客戶網站接收。",
  request_information: "案件轉為審查中，並產生對客中性補證要求，由客戶網站接收。",
  escalate: "送主管核決。建議不是核決，關係狀態不變。",
  open_related_review: "建立一筆連到本案的新複核案。本案核決、限制與歷史都不變，新核決成立前維持原狀態。",
  close_case: "關係處置、申報回執或主管的不申報決定，以及下次覆核都交代後才能結案。結案不解除限制，紀錄繼續受限保存。",
};

type OfficerFields = {
  kind?: InvestigationAction; reason: string; items: RequestedItem[]; due: string;
  recommendation: Recommendation | ""; scope: RestrictionScope[];
};
const NO_ACTION: OfficerFields = { reason: "", items: [], due: "", recommendation: "", scope: [] };

export function OfficerActionForm({ state, busy, draft, onSubmit }: {
  state: ViewState<AmlCaseInvestigation> & { kind: "ready" | "stale" };
  busy: boolean;
  draft: CaseDraft;
  onSubmit: (kind: InvestigationAction, reasonCode: string, noteAssetId: string, detail: ActionDetail) => void;
}) {
  const item = state.value;
  const actions = item.available_case_actions ?? [];
  const [fields, change, restored] = useDraftFields(draft, "investigation", NO_ACTION);
  const { reason, items, due, recommendation, scope } = fields;
  const kind = fields.kind && actions.includes(fields.kind) ? fields.kind : actions[0];
  const [noteIds, setNoteIds] = useEvidenceSelection(state);
  if (!kind) return null;

  const requesting = kind === "request_edd" || kind === "request_information";
  const closing = kind === "close_case";
  const restricting = kind === "escalate" && recommendation === "restrict";
  const missing = !reason.trim() || !noteIds[0]
    || kind === "request_information" && !items.length
    || kind === "escalate" && !recommendation
    || restricting && !scope.length
    || closing && !due;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (busy || missing) return;
    if (closing && !confirmImpact({
      subject: "受限案件 " + item.id, version: item.version, amount: "不適用", effective: "送出後",
      consequence: `${nextStep.close_case}下次覆核 ${taipeiTime(endOfDay(due))}。`,
    })) return;
    onSubmit(kind, reason.trim(), noteIds[0]!, {
      ...((requesting || closing) && due && { due_at: endOfDay(due) }),
      ...(requesting && items.length && { requested_items: items }),
      ...(kind === "escalate" && recommendation && { recommendation }),
      ...(restricting && { restriction_scope: scope }),
    });
  };

  return <form className="m04-stack" onSubmit={submit}>
    <RestoredDraft shown={restored} />
    <div className="m04-decision-grid">
      <label>調查動作
        <select disabled={busy} value={kind} onChange={(event) => {
          change({ kind: event.target.value as InvestigationAction });
          setNoteIds([]);
        }}>
          {actions.map(action => <option key={action} value={action}>{INVESTIGATION_LABEL[action]}</option>)}
        </select>
      </label>
      <label>調查或處置理由<input disabled={busy} maxLength={80} value={reason} onChange={(event) => change({ reason: event.target.value })} required /></label>
      {(requesting || closing) && <label>{closing ? "下次覆核日（必填，週期待法遵核定）" : "補件期限（法定或核定時限待法遵設定）"}
        <input type="date" disabled={busy} value={due} onChange={(event) => change({ due: event.target.value })} required={closing} />
      </label>}
      {kind === "escalate" && <label>建議處置
        <select disabled={busy} value={recommendation} required
          onChange={(event) => change({ recommendation: event.target.value as Recommendation | "" })}>
          <option value="">請選擇</option>
          {codes(RECOMMENDATION_LABEL).map(code => <option key={code} value={code}>{RECOMMENDATION_LABEL[code]}</option>)}
        </select>
      </label>}
    </div>
    <p>{nextStep[kind]}</p>
    {requesting && <>
      <Choices legend={kind === "request_information" ? "要求補充的項目（必選）" : "要求補充的項目（未勾選時不通知客戶）"}
        labels={ITEM_LABEL} selected={items} onChange={items => change({ items })} disabled={busy} />
      {items.length > 0 && <CustomerNotice text={customerNotice(items, due && endOfDay(due))} />}
    </>}
    {restricting && <Choices legend="擬限制範圍（必選）" labels={SCOPE_LABEL} selected={scope} onChange={scope => change({ scope })} disabled={busy} />}
    <EvidenceSelection legend={kind === "open_related_review" ? "本次複核的新證據" : "本次調查引用的受限筆記"} mode="single" disabled={busy}
      candidates={evidenceCandidates(item)} selected={noteIds} onChange={setNoteIds} />
    <div className="m04-buttons"><button type="submit" className={["cleared", "rejected", "closed"].includes(item.state) ? undefined : "primary"} disabled={busy || missing}>送出調查作業</button></div>
  </form>;
}

export function CustomerNotice({ text }: { text: string }) {
  return <aside className="m04-notice" aria-label="對客中性通知預覽">
    <strong>對客中性通知預覽</strong>
    <p>{text}</p>
    <small>合成文案，正式模板待核定。通知不含命中、調查或申報內容。</small>
  </aside>;
}

const decisionImpact: Record<ReviewAction, string> = {
  request_information: "退回 AML 專責補正。若原本已限制，補正期間維持原限制。",
  approve: "核准承接或維持關係。原限制與歷史紀錄保留，另產生新的生效事件。",
  deny: "限制所列範圍。業務端只收到中性狀態，解除須有新證據並重新核決。",
};

type DecisionFields = { reason: string; items: RequestedItem[]; scope: RestrictionScope[]; conditionText: string };
const NO_DECISION: DecisionFields = { reason: "", items: [], scope: [], conditionText: "" };

export function DecisionForm({ state, busy, draft, onSubmit }: {
  state: ViewState<AmlCaseInvestigation> & { kind: "ready" | "stale" };
  busy: boolean;
  draft: CaseDraft;
  onSubmit: (kind: ReviewAction, reasonCode: string, evidenceIds: string[], detail: DecisionDetail) => void;
}) {
  const item = state.value;
  const [{ reason, items, scope, conditionText }, change, restored] = useDraftFields(draft, "review", NO_DECISION);
  const [evidenceIds, setEvidenceIds] = useEvidenceSelection(state);
  const conditions = conditionText.split("\n").map(line => line.trim()).filter(Boolean);
  const conditionsValid = conditions.length > 0 && conditions.length <= 10 && conditions.every(line => line.length <= 200);
  const incomplete = busy || !reason.trim() || !evidenceIds.length;

  const decide = (kind: ReviewAction) => {
    if (!confirmImpact({
      subject: "受限案件 " + item.id, version: item.version, amount: "不適用", effective: "核決後",
      consequence: decisionImpact[kind] + (kind === "deny" ? `限制範圍：${list(SCOPE_LABEL, scope)}。`
        : kind === "request_information" ? `退回項目：${list(ITEM_LABEL, items)}。` : ""),
    })) return;
    onSubmit(kind, reason.trim(), evidenceIds, {
      ...(kind === "request_information" && { requested_items: items }),
      ...(kind === "deny" && { restriction_scope: scope, release_conditions: conditions }),
    });
  };

  return <div className="m04-stack">
    <RestoredDraft shown={restored} />
    <label className="m04-field">核定或退回理由<input disabled={busy} maxLength={80} value={reason} onChange={(event) => change({ reason: event.target.value })} /></label>
    <EvidenceSelection legend="本次核決引用的受限證據" mode="multiple" disabled={busy}
      candidates={evidenceCandidates(item)} selected={evidenceIds} onChange={setEvidenceIds} />
    <Choices legend="退回項目（退回補正時必選）" labels={ITEM_LABEL} selected={items} onChange={items => change({ items })} disabled={busy} />
    <Choices legend="限制範圍（核定限制時必選）" labels={SCOPE_LABEL} selected={scope} onChange={scope => change({ scope })} disabled={busy} />
    <label className="m04-field">解除條件（核定限制時必填，每行一項，最多 10 項）
      <textarea rows={3} disabled={busy} autoComplete="off" spellCheck={false} value={conditionText}
        onChange={(event) => change({ conditionText: event.target.value })} />
    </label>
    <p>風險分級、限制政策與核決權限待法遵核定。未勾選的服務不列入本次限制範圍。</p>
    <div className="m04-buttons">
      <button disabled={incomplete || !items.length} onClick={() => decide("request_information")}>退回補正</button>
      <button disabled={incomplete} onClick={() => decide("approve")}>核定解除</button>
      <button disabled={incomplete || !scope.length || !conditionsValid} onClick={() => decide("deny")}>核定限制</button>
    </div>
  </div>;
}
