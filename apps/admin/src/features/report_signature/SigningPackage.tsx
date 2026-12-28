import { taipeiTime } from "../../shell/runtime";
import type { AttachmentRole, ExclusionReason, SigningCandidate, SigningPackage as Package } from "./types";

const roles: Record<AttachmentRole, string> = {
  internal_source: "內部取證來源", common_research: "對客共通研究", member_private: "會員私密補充",
};
const actions: Record<string, string> = { entry: "進場", update: "更新", exit: "出場", hold: "持有", correction: "更正" };
export const ownerLabels: Record<string, string> = {
  analyst: "承辦分析師", analyst_reviewer: "專業覆核人", compliance_reviewer: "法遵覆核人", research_supervisor: "研究主管",
  delivery_operator: "交付營運",
};
export const exclusionLabels: Record<ExclusionReason, string> = {
  not_reviewed: "本次未檢視", content_changed: "內容已變動", review_incomplete: "覆核未完成", source_changed: "來源已有新版",
  expired: "已逾有效期限", not_applicable: "不適用本研究", insufficient_data: "資料不足", signature_pending: "簽署結果待查",
  not_eligible: "本人不適任", research_blocked: "研究頁仍有未解事項",
};

/** The whole package, split into what is published and what only stays inside. */
export function SigningPackage({ value }: { value: Package }) {
  return <>
    {value.blockers.length > 0 && <section className="panel error" role="alert">
      <h3>資格或必要覆核不足</h3>
      <ul>{value.blockers.map((row) => <li key={row.code}>{row.detail}處理人：{ownerLabels[row.owner_role] ?? row.owner_role}</li>)}</ul>
      <p>須由處理人補正，不能在此勾選略過。</p>
    </section>}
    <section aria-labelledby="sign-package-title">
      <h2 id="sign-package-title">整包預覽：{value.title} v{value.version_number}</h2>
      <h3>支持的具體建議（{value.decisions.length} 件）</h3>
      <ul className="m07-items">{value.decisions.map((row) => <li key={row.recommendation_version_id}><details open>
        <summary>{actions[row.action] ?? row.action} · {value.instrument_refs.map((item) => `${item.market} ${item.instrument_code}`).join("、")}</summary>
        <p>{row.rationale ?? "建議理由未附於簽署包"}</p>
        <p>適用 {taipeiTime(row.valid_from)} 至 {taipeiTime(row.valid_until)}</p>
        {row.messages.map((message) => <p key={message.channel}><strong>{message.channel}</strong>（{message.template_version}）：{message.body}</p>)}
      </details></li>)}</ul>
      <h3>將發布的文件與僅內部留存的附件</h3>
      {(Object.keys(roles) as AttachmentRole[]).map((role) => {
        const rows = value.attachments.filter((row) => row.role === role);
        return <section key={role}><h4>{roles[role]}（{rows.length}）</h4>
          {rows.length ? <ul>{rows.map((row, index) => <li key={index}>{row.name} · {row.published ? "簽署成功後自動發布" : "僅內部留存，不對外"}</li>)}</ul>
            : <p>無</p>}</section>;
      })}
      <p>{value.common_reading ? `報告本文開放有效會員共同閱讀，來源再散布授權 ${value.common_reading.source_distribution_ref}。建議訊息仍只交付本次受眾。`
        : value.attachments.some((row) => row.role === "member_private") ? "本報告只供該會員本人閱讀。" : "報告本文只供本次受眾閱讀。"}</p>
      <details open><summary>報告全文</summary>
        {value.report_text === null ? <p role="alert">無法讀取與簽署摘要一致的報告原件，暫不能簽署。</p>
          : <pre className="m07-report" tabIndex={0}>{value.report_text}</pre>}
      </details>
      <p>必要覆核：{value.missing_reviews.length ? "尚未完成" : "已完成"}。簽署方式：向簽章供應商建立本人簽署程序
        {value.signing_method.synthetic && "（目前為合成供應商）"}。正式簽署方法待公司與法遵核定，此處不代表已具 CA 數位簽章效力。</p>
    </section>
  </>;
}

export type Selection = Record<string, { include: boolean; reason: ExclusionReason }>;
export const batchLimit = 20;
export function batchScope(rows: SigningCandidate[], selection: Selection) {
  const chosen = rows.filter(row => !row.blocked_reason && selection[row.id]?.include);
  const excluded = rows.filter(row => !chosen.includes(row) && (rows.length <= batchLimit || selection[row.id]));
  return { chosen, excluded, outside: rows.length - chosen.length - excluded.length };
}

const choosable: ExclusionReason[] = ["not_reviewed", "not_applicable", "insufficient_data"];

/** Other decisions on the same research. Each is read and chosen on its own. */
export function BatchList({ rows, selection, changed, disabled, onChange }: {
  rows: SigningCandidate[]; selection: Selection; changed: string[]; disabled: boolean; onChange: (selection: Selection) => void;
}) {
  if (!rows.length) return null;
  const { chosen, excluded, outside } = batchScope(rows, selection);
  const large = rows.length > batchLimit;
  const remove = (id: string) => {
    const next = { ...selection };
    delete next[id];
    onChange(next);
  };
  return <section aria-labelledby="sign-batch-title">
    <h2 id="sign-batch-title">同一研究的其他建議（{rows.length} 件）</h2>
    <p>逐項檢視後才納入本次確認。本次共簽署 {chosen.length + 1} 件，排除 {excluded.length} 件。簽署後新增的決策不會自動加入，也不預先授權未來內容。</p>
    <p>含主報告最多簽署 20 件，另可記錄 20 件排除理由。
      {large && <>本批範圍外 {outside} 件，不送出也不記入排除清單。請逐項選擇要簽署或記錄排除的建議。</>}</p>
    <ul className="m07-items">{rows.map((row) => {
      const included = chosen.includes(row);
      const recorded = excluded.includes(row);
      const reason = selection[row.id]?.reason ?? "not_reviewed";
      const scope = row.decision_scope;
      const directionText = row.recommendation_actions?.length
        ? row.recommendation_actions.map((action) => actions[action] ?? action).join("、")
        : "依對客訊息與簽署包為準";
      const readingScope = row.common_reading
        ? `報告本文開放有效會員共同閱讀，來源再散布授權 ${row.common_reading.source_distribution_ref}。建議訊息仍只交付本次受眾。`
        : scope?.portfolio_kind === "member"
          ? "會員私密，只供該會員本人閱讀。"
          : "報告本文只供本次受眾閱讀。";
      return <li key={row.id}>
        <details><summary>{row.title} · {scope ? `${scope.portfolio_kind === "member" ? "會員專屬" : "模型"} ${scope.portfolio_ref} · ${scope.instrument.instrument_code}` : "一般研究"} · v{row.version_number}</summary>
          {row.channel_texts.map((text) => <p key={text.channel}><strong>{text.channel}</strong>：{text.body}</p>)}
          <p>適用 {taipeiTime(row.valid_from)} 至 {taipeiTime(row.valid_until)} · 受眾 {row.audience_policy.service_codes.join("、")}</p>
          {scope && <p>決策 {scope.event_id} · 資料時點 {taipeiTime(scope.data_at)}</p>}
          <p>簽署包 <code>{row.bundle_manifest_sha256}</code></p>
        </details>
        <p>具體方向：{directionText} · 閱讀範圍：{readingScope}</p>
        {changed.includes(row.id) && <p role="alert">此項在確認後已有變動，須回研究頁重新檢視。其他項目不受影響。</p>}
        {row.blocked_reason ? <p>不能納入：{exclusionLabels[row.blocked_reason]}</p> : <>
          <label className="m07-check"><input type="checkbox" checked={included}
            disabled={disabled || (!included && chosen.length + 1 >= batchLimit)}
            onChange={(event) => !event.target.checked && large ? remove(row.id)
              : onChange({ ...selection, [row.id]: { include: event.target.checked, reason } })} />已檢視內容與條件，納入本次簽署</label>
          {recorded && <label>排除理由<select value={reason} disabled={disabled}
            onChange={(event) => onChange({ ...selection, [row.id]: { include: false, reason: event.target.value as ExclusionReason } })}>
            {(choosable.includes(reason) ? choosable : [reason, ...choosable]).map((code) => <option key={code} value={code}>{exclusionLabels[code]}</option>)}
          </select></label>}
        </>}
        {large && !included && (recorded
          ? <p>本批排除 <button type="button" disabled={disabled} onClick={() => remove(row.id)}>移出本批</button></p>
          : <p>本批範圍外 <button type="button" disabled={disabled || excluded.length >= batchLimit}
            onClick={() => onChange({ ...selection, [row.id]: { include: false, reason } })}>列入本批排除</button></p>)}
      </li>;
    })}</ul>
  </section>;
}
