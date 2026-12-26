import { useState } from "react";
import { Drawer } from "./Drawer";
import type { Candidate, Facts, PriorOpportunity, Rule, SourceView } from "./sourceApi";
import { checkLabels, day, EXCLUSIONS, handler, label, paymentLabels, serviceNames, short, time, viewOf, VIEWS } from "./sourceLabels";

export function FactList({ facts }: { facts: Facts }) {
  const { capacity, renewal } = facts;
  return <>
    {facts.data_items.length > 0 && <><dt>必要資料與用途</dt><dd><ul>{facts.data_items.map((item) =>
      <li key={item.item}>{label(item.item)}：{item.status === "unsuitable" ? "評估不通過" : label(item.status)}
        {item.required ? "" : item.item === "target_service_assessment" ? "（報價前須完成）" : "（非必要）"}・用途：{item.purpose}</li>)}</ul></dd></>}
    {capacity && <><dt>服務容量</dt><dd>{{ available: "目前可承接", full: "已滿", unknown: "無法確認，不得承諾開始日" }[capacity.status]}
      {capacity.next_available_on && `・可候補日期 ${capacity.next_available_on}`}</dd></>}
    {renewal && <><dt>續約方式與障礙來源</dt><dd>{renewal.mode === "automatic" ? "自動續訂中" : "需人工續約"}・{paymentLabels[renewal.payment]}
      {renewal.payment_id && `（原付款 ${short(renewal.payment_id)}）`}・契約到期 {day(renewal.ends_at)}
      {renewal.successor_contract_id && `・已由契約 ${short(renewal.successor_contract_id)} 接續`}</dd></>}
    {facts.existing_entitlement_id && <><dt>原方案權益</dt><dd>已包含此服務（{short(facts.existing_entitlement_id)}），請交客服依原案履約</dd></>}
  </>;
}

/** The finished case a new cycle continues from. Only its owner or a supervisor may open it. */
export function PriorCase({ prior, mayOpen }: { prior: PriorOpportunity; mayOpen: boolean }) {
  return <>{prior.source ?? "人工建立"}・因「{label(prior.outcome)}」結束・{time(prior.closed_at)}・
    {mayOpen ? <a href={`#/crm/opportunities/${prior.opportunity_id}`}>開啟原案 {short(prior.opportunity_id)}</a>
      : `原案 ${short(prior.opportunity_id)} 由其他承辦負責，請洽業務主管`}</>;
}

/** Checks that fail because a fact is missing or unconfirmed, not because the customer has no need. */
const DATA_REASONS = new Set(["demand_confirmation_required", "data_required", "capacity_unknown", "contract_dates_conflict", "payment_result_unknown"]);

function CandidateDetail({ row, rule, mayOpen }: { row: Candidate; rule?: Rule; mayOpen: (owner: string | null) => boolean }) {
  const target = row.opportunity_id ?? row.linked_opportunity_id;
  const gaps = row.checks.flatMap((item) => item.reason && DATA_REASONS.has(item.reason) ? [label(item.reason)] : []);
  return <article className="m10-panel">
    <h4>客戶 {short(row.customer_id)}・{label(row.reason)}</h4>
    <dl className="m10-source-facts">
      <dt>現行服務</dt><dd>{row.current_service ? serviceNames[row.current_service] ?? row.current_service : "尚無服務"}
        {row.current_contract_id && `・契約 ${short(row.current_contract_id)}`}</dd>
      <dt>來源／活動／事件</dt><dd>{row.source}・{row.campaign}・事件 {short(row.signal_id)}・發生 {time(row.occurred_at)}</dd>
      <dt>目標與入選原因</dt><dd>{row.offer?.title ?? "方案待確認"}・
        {row.demand ? `${label(row.demand.kind)}：${row.demand.summary}（${time(row.demand.recorded_at)}）` : label(row.condition)}</dd>
      <dt>可聯絡依據</dt><dd>{label(row.consent_purpose)}・{row.consent_evidence_id ? `依據 ${short(row.consent_evidence_id)}` : "沒有依據"}</dd>
      <dt>規則與觀察窗口</dt><dd>v{row.rule_number}・{rule?.settings.observation_window_days ? `${rule.settings.observation_window_days} 天` : "待公司核定"}</dd>
      <dt>來源資料完整度</dt><dd>{gaps.length ? `不完整：${gaps.join("、")}。不代表客戶沒有需求` : "必要資料齊全"}</dd>
      <dt>負責處理</dt><dd>{handler(row.handler)}</dd>
      <dt>現有商機與承辦</dt><dd>{target ? <a href={`#/crm/opportunities/${target}`}>開啟 {short(target)}</a> : "沒有同目的機會"}
        {row.owner_id && `・承辦 ${short(row.owner_id)}`}</dd>
      {row.prior_opportunity && <><dt>上次同目的機會</dt><dd><PriorCase prior={row.prior_opportunity} mayOpen={mayOpen(row.prior_opportunity.owner_id)} /></dd></>}
      <FactList facts={row} />
    </dl>
    {([["必要條件", false], ["排除條件", true]] as const).map(([title, excluded]) => <section key={title}>
      <h5>{title}</h5>
      <ul className="m10-checks">{row.checks.filter((item) => EXCLUSIONS.has(item.code) === excluded).map((item) => <li key={item.code}>
        <strong>{item.passed ? "通過" : "未通過"}</strong>　{checkLabels[item.code] ?? item.code}{item.reason && `：${label(item.reason)}`}</li>)}</ul>
    </section>)}
    {row.history.length > 0 && <section><h5>先前評估</h5><ul>{row.history.map((item) =>
      <li key={item.evaluated_at}>{time(item.evaluated_at)}・v{item.rule_number}・{label(item.reason)}</li>)}</ul></section>}
    <p>評估時點 {time(row.evaluated_at)}{row.waiting && "。補齊後以同一事件重新評估，不需重建名單。"}</p>
  </article>;
}

/** S11.1 drawer: why these candidates are in or out, by reason and one by one. */
export function ScreeningDrawer({ config, rows, selected, actorId, onClose }: {
  config: SourceView; rows: Candidate[]; selected: string | null; actorId: string; onClose: () => void;
}) {
  const [reason, setReason] = useState<string | null>(null);
  const single = rows.find((row) => row.signal_id === selected);
  const groups = new Map<string, Candidate[]>();
  for (const row of rows) {
    if (!row.opportunity_id && row.reason !== "eligible") groups.set(row.reason, [...groups.get(row.reason) ?? [], row]);
  }
  const mayOpen = (owner: string | null) => config.allowed_actions.includes("generate") || owner === actorId;
  const shown = single ? [single] : groups.get(reason ?? "") ?? [];
  return <Drawer title={single ? "篩選說明" : "排除與暫緩原因"} onClose={onClose}>
    <p>資料時點 {time(config.as_of)}（台北）・規則 {config.active_rule ? `v${config.active_rule}` : "尚未核定"}・
      {config.configuration === "synthetic" ? "合成資料" : "已接設定"}</p>
    {!single && <>
      <p>待釐清不等於不適合。每組列出負責處理的人員。</p>
      {groups.size === 0 ? <p>沒有排除或暫緩的候選。</p> : <ul className="m10-reasons">{[...groups].map(([key, items]) => <li key={key}>
        <button type="button" aria-expanded={key === reason} onClick={() => setReason(key === reason ? null : key)}>
          {label(key)}　{items.length} 筆</button>　負責：{handler(items[0]!.handler)}・{VIEWS[viewOf(items[0]!)]}</li>)}</ul>}
    </>}
    {shown.map((row) => <CandidateDetail key={row.signal_id} row={row} mayOpen={mayOpen} rule={config.rules.find((item) => item.number === row.rule_number)} />)}
  </Drawer>;
}
