import type { AmlCaseInvestigation, ScreeningState } from "./types";

export const SCREENING_LABEL: Record<ScreeningState, string> = {
  pending: "待檢核", clear: "已通過", possible_match: "可能命中", confirmed_match: "確認命中",
  identity_conflict: "資料矛盾", edd_required: "需加強審查", error: "檢核發生異常",
};

export const ACTION_LABEL: Record<string, string> = {
  request_edd: "要求加強審查", request_information: "要求補件", record_investigation: "記錄調查",
  escalate: "移交主管", decision_request_information: "主管退回補正", decision_approve: "核定解除",
  decision_deny: "核定限制", record_filing_reference: "登錄歷史申報引用",
  open_related_review: "建立關聯複核", close_case: "受限結案",
};

export interface EvidenceCandidate {
  asset_id: string;
  source: "screening" | "action_note" | "cited" | "submission";
  label: string;
  detail: string;
}

const MAX_DECISION_EVIDENCE = 50; // AmlDecisionRequest.restricted_evidence_ids.maxItems

// History alone does not establish current availability. M04 _case_detail
// projects restricted previews only for references on this case and for the
// customer's latest supplement, which an officer may cite into the case.
function availableEvidence(item: AmlCaseInvestigation) {
  const cited = new Set(item.restricted_evidence_ids);
  return new Set([
    ...item.evidence_previews.filter(({ asset_id }) => cited.has(asset_id)),
    ...item.customer_submission?.documents ?? [],
  ].filter(({ asset_id, text }) => typeof asset_id === "string" && asset_id.trim() && typeof text === "string" && text.trim())
    .map(({ asset_id }) => asset_id));
}

export function canCite(item: AmlCaseInvestigation, ids: readonly string[]) {
  const available = availableEvidence(item);
  return ids.length > 0 && ids.length <= MAX_DECISION_EVIDENCE
    && new Set(ids).size === ids.length && ids.every(id => available.has(id));
}

export function evidenceCandidates(item: AmlCaseInvestigation): EvidenceCandidate[] {
  const available = availableEvidence(item);
  const candidates: EvidenceCandidate[] = [];
  const add = (candidate: EvidenceCandidate) => {
    if (!available.delete(candidate.asset_id)) return;
    candidates.push(candidate);
  };
  for (const row of item.screenings) {
    if (row.result_asset_id) add({
      asset_id: row.result_asset_id, source: "screening",
      label: `篩檢結果（${SCREENING_LABEL[row.result]}）`,
      detail: `${row.provider || "來源未提供"}・名單 ${row.list_version ?? "未提供"}・政策 ${row.policy_version}・${row.screened_at}`,
    });
  }
  for (const row of item.actions) {
    add({
      asset_id: row.note_asset_id, source: "action_note",
      label: `先前處理紀錄（${ACTION_LABEL[row.action] ?? row.action}）`,
      detail: `處理人 ${row.actor_id}・${row.occurred_at}・原理由 ${row.reason_code}`,
    });
  }
  for (const preview of item.evidence_previews) {
    add({ asset_id: preview.asset_id, source: "cited", label: "已引用受限證據", detail: preview.text });
  }
  for (const row of item.customer_submission?.documents ?? []) {
    add({ asset_id: row.asset_id, source: "submission", label: "客戶補件，尚未引用", detail: row.text ?? "" });
  }
  return candidates;
}

export function EvidenceSelection({
  legend, candidates, selected, onChange, mode, disabled,
}: {
  legend: string;
  candidates: EvidenceCandidate[];
  selected: string[];
  onChange: (next: string[]) => void;
  mode: "single" | "multiple";
  disabled: boolean;
}) {
  if (!candidates.length) {
    return <p role="alert" className="m04-evidence-selection-empty">目前沒有可引用的受限證據，請先取得授權證據來源後再試。</p>;
  }
  return (
    <fieldset className="m04-evidence-selection" disabled={disabled}>
      <legend>{legend}{mode === "multiple" && `（最多 ${MAX_DECISION_EVIDENCE} 筆）`}</legend>
      {candidates.map((candidate) => {
        const checked = selected.includes(candidate.asset_id);
        return (
          <label key={candidate.asset_id} className="m04-evidence-candidate">
            <input
              type={mode === "single" ? "radio" : "checkbox"}
              name={mode === "single" ? legend : undefined}
              value={candidate.asset_id}
              checked={checked}
              disabled={disabled || (!checked && selected.length >= MAX_DECISION_EVIDENCE)}
              onChange={() => {
                if (mode === "single") { onChange([candidate.asset_id]); return; }
                onChange(checked ? selected.filter((assetId) => assetId !== candidate.asset_id) : [...selected, candidate.asset_id]);
              }}
            />
            {candidate.label}
            <small>證據 {candidate.asset_id}・{candidate.detail}</small>
          </label>
        );
      })}
    </fieldset>
  );
}
