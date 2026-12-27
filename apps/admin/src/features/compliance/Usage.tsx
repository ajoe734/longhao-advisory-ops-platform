import { useEffect, useState, type ReactNode } from "react";
import {
  audiences, channels, ComplianceApi, purposes, sameUsageTarget,
  type Material, type Metrics, type Observation, type ReviewedUse, type UsageCase, type UsageOperation, type UsageReview, type UsageTarget,
} from "./api";
import { StatePanel } from "../../shell/states";
import {
  ActionForm, Asset, Choices, DecisionRecord, Notes, When, moment, reviewPath, sameEvidence, useCommands, value, type Commands,
} from "./forms";

const contentStatus = { matched: "使用相符", deviated: "與核准不符", content_unverified: "通路內容未核對" };
const targetStatus = { pending: "待撤回", unknown: "結果未知", stopped: "已確認停止" };
const filingStatus = { undetermined: "尚未判斷", not_required: "已判斷無須申報", receipt_missing: "欠申報回執", filed: "已有申報回執" };
const differences: Record<string, string> = {
  content: "內容改文", purpose: "用途", audience: "受眾", channel: "通路", period: "超出有效期", approval_withdrawn: "核准已撤回",
};
const kinds = { deviation: "未核准改文或超出範圍", withdrawal: "核准撤回後的逐通路止用" };
const policyNames: Record<string, string> = { filing_type: "申報類型", retention_period: "保存期限", validity_period: "有效期" };
export const money = (cents: number) => `NT$ ${(cents / 100).toLocaleString("zh-TW", { minimumFractionDigits: 2 })}`;
// The source's own words can fall outside the approved vocabulary.
const named = (names: Record<string, string>, key: string) => Object.hasOwn(names, key) ? names[key] : key;
const place = (item: Pick<UsageTarget, "channel" | "placement_ref">) => `${named(channels, item.channel)}／${item.placement_ref}`;
const list = (items: string[]) => items.map(item => named(differences, item)).join("、");
const find = (view: UsageReview, id: string) => view.deviations.find(item => item.id === id);
const findTarget = (view: UsageReview, id: string, target: UsageTarget) =>
  find(view, id)?.targets.find(item => sameUsageTarget(item, target));
const progress = (item: UsageCase) => (["pending", "unknown", "stopped"] as const).map(status =>
  `${targetStatus[status]} ${item.targets.filter(target => target.status === status).length}`).join(" · ");

export function describeReview(view: UsageReview) {
  const open = view.deviations.filter(item => item.state === "open");
  return `使用 ${view.uses.length} 筆 · 未結止用案件 ${open.length} 件${open.map(item => `（${progress(item)}）`).join("")}`;
}

export function SourceMetrics({ rows }: { rows: Metrics[] }) {
  return <>{rows.map(metrics => <dl key={metrics.source_ref}>
    <dt>{metrics.source_ref}</dt>
    <dd>{metrics.first_used_at} ～ {metrics.last_used_at} · {metrics.uses} 筆合成使用 · {money(metrics.cost_twd_cents)}</dd>
    <dd>轉換 {metrics.conversions}／{metrics.opportunities} · {metrics.conversion_rate_bps === null ? "不可計算" : `${metrics.conversion_rate_bps / 100}%`}</dd>
    <dd>每次轉換成本 {metrics.cost_per_conversion_twd_cents === null ? "不可計算" : money(metrics.cost_per_conversion_twd_cents)}</dd>
    {metrics.consented_contacts !== undefined && <dd>有效同意且去重 {metrics.consented_contacts} 人 · 每人成本 {
      metrics.cost_per_consented_contact_twd_cents == null ? "不可計算" : money(metrics.cost_per_consented_contact_twd_cents)}</dd>}
  </dl>)}</>;
}

function Seen({ item }: { item: Observation }) {
  return <li>
    <strong>{place(item)}</strong> · {named(audiences, item.audience)} · {named(purposes, item.purpose)} · 讀取 {item.observed_at}
    <br />{item.differences.length ? <strong>差異：{list(item.differences)}</strong> : "與核准版一致"}
    <pre>{item.content}</pre><p>實際內容 SHA-256 <code>{item.content_sha256}</code></p>
  </li>;
}

type Command = { commands: Commands<UsageReview>; view: UsageReview };

function UsageForm({ commands, view, operation, path, subjectId, targetId, label, subject, complete, fields = [], prepare, children }: Command & {
  operation: UsageOperation; path: string; subjectId: string; targetId?: string; label: string; subject: string; complete: string;
  fields?: string[]; children?: ReactNode;
  prepare: (data: FormData) => Promise<{ body: object; verifyResult: (next: UsageReview, actor?: string) => boolean }>;
}) {
  const offered = (next: UsageReview) => next.allowed_actions.some(item =>
    item.action === operation && item.subject_id === subjectId && item.target_id === (targetId ?? null));
  if (!offered(view)) return null;
  return <ActionForm commands={commands} label={label} subject={subject} complete={complete} operation={operation}
    describe={describeReview} path={`${reviewPath(view.material_id)}/${path}`} draft={{ usage: `${subjectId}:${targetId ?? ""}` }}
    reapply={{ fields, allowed: offered }} prepare={prepare}>{children}</ActionForm>;
}

function Filing({ commands, view, id, filing, subject }: Command & { id: string; filing: ReviewedUse["filing"]; subject: string }) {
  const { api } = commands;
  return <>
    <p>申報判斷：{filingStatus[filing.status]}</p>
    {filing.history.map((item, index) => <p key={index}>{item.at} · {item.actor_id} · {
      item.requirement === "required" ? "須申報" : "無須申報"} · {item.basis}{item.receipt && <> · <Asset evidence={item.receipt} /></>}</p>)}
    <UsageForm commands={commands} view={view} operation="record_compliance_usage_filing" path="filings" subjectId={id}
      label="保存申報判斷" subject={`${subject} 申報判斷`} complete="已保存申報判斷。" fields={["basis"]}
      prepare={async data => {
        const text = value(data, "receipt");
        const receipt = text ? await api.evidence("合成申報回執", text) : null;
        const body = { subject_id: id, requirement: value(data, "requirement"), basis: value(data, "basis"),
          receipt_asset_id: receipt?.asset_id ?? null };
        return { body, verifyResult: (next, actor) => {
          const saved = (next.uses.find(item => item.id === id) ?? find(next, id))?.filing.history;
          const record = saved?.at(-1);
          return saved?.length === filing.history.length + 1 && !!record && (!actor || record.actor_id === actor)
            && record.requirement === body.requirement && record.basis === body.basis
            && (receipt ? !!record.receipt && sameEvidence(record.receipt, receipt) : record.receipt === null);
        } };
      }}>
      <Choices name="requirement" label="本次申報判斷" options={{ required: "須申報", not_required: "無須申報" }} />
      <Notes name="basis" label="判斷依據（公司尚無核定規則，須逐案記錄）" />
      <Notes name="receipt" label="合成申報回執（須申報時檢附，未到可先留空）" required={false} />
    </UsageForm>
  </>;
}

function Target({ commands, view, item, target }: Command & { item: UsageCase; target: UsageTarget }) {
  const { api } = commands;
  const { takedown } = target;
  const receipt = takedown?.receipt;
  const last = takedown?.lookups.at(-1);
  const ids = { case_id: item.id, target_id: target.id };
  const common = { commands, view, subjectId: item.id, targetId: target.id };
  const subject = `止用 ${place(target)}`;
  return <li data-target={target.status}>
    <strong>{place(target)}</strong> · <strong>{targetStatus[target.status]}</strong>
    <p>原因 {list(target.differences)} · 最後看到上線 {target.last_observed_at}{target.revisions && ` · 涉及版次 ${target.revisions.map(n => `v${n}`).join("、")}`}</p>
    {takedown && <p>原要求 <code>{takedown.request_id}</code> · {takedown.requested_at} · {takedown.requested_by} · {takedown.reason}</p>}
    {target.status === "unknown" && takedown && <StatePanel kind="unknown" request={takedown.request_id} sent={takedown.requested_at}
      owner={takedown.requested_by} last={last ? `${last.at}（查無停止回執）` : "尚未查詢"}
      guidance="此通路可能仍在曝光。請查原撤回結果，查無回執時改由未參與者人工核驗。" />}
    {receipt && <p>停止 {receipt.stopped_at} · 確認 {receipt.confirmed_at} · {receipt.verified_by
      ? <>人工核驗 {receipt.verified_by} · {receipt.reason}{receipt.evidence && <> · <Asset evidence={receipt.evidence} /></>}</>
      : <>通路回執 <code>{receipt.reference}</code>{receipt.executed_by && ` · 執行 ${receipt.executed_by}`}</>}</p>}
    {!!takedown?.lookups.length && <details><summary>查詢紀錄 {takedown.lookups.length} 次</summary>
      <ol>{takedown.lookups.map((entry, index) => <li key={index}>{entry.at} · {entry.actor_id} · {
        entry.outcome === "stopped" ? "已停止" : "結果未知"}{entry.reference && ` · ${entry.reference}`}</li>)}</ol></details>}
    <UsageForm {...common} operation="request_compliance_usage_takedown" path="takedowns" label={`發起止用：${place(target)}`}
      subject={subject} complete="已登記止用要求。尚未證明通路已停止，請查原撤回結果。" fields={["reason"]}
      prepare={async data => {
        const reason = value(data, "reason");
        return { body: { ...ids, reason }, verifyResult: (next, actor) => {
          const saved = findTarget(next, item.id, target);
          return saved?.status === "unknown" && saved.takedown?.reason === reason && !saved.takedown.lookups.length
            && (!actor || saved.takedown.requested_by === actor);
        } };
      }}><Notes name="reason" label="止用原因" /></UsageForm>
    <UsageForm {...common} operation="recheck_compliance_usage_takedown" path="takedown-checks" label={`查原撤回結果：${place(target)}`}
      subject={`${subject} 查原`} complete="已查詢原要求。結果請見該通路狀態。"
      prepare={async () => ({ body: ids, verifyResult: (next, actor) => {
        const saved = findTarget(next, item.id, target)?.takedown;
        return !!saved && !!takedown && saved.request_id === takedown.request_id && saved.lookups.length === takedown.lookups.length + 1
          && (!actor || saved.lookups.at(-1)?.actor_id === actor);
      } })} />
    <UsageForm {...common} operation="verify_compliance_usage_takedown" path="takedown-verifications" label={`保存人工核驗：${place(target)}`}
      subject={`${subject} 人工核驗`} complete="已保存人工核驗證據。" fields={["reason"]}
      prepare={async data => {
        const reason = value(data, "reason");
        const stoppedAt = moment(data, "stopped_at");
        const evidence = await api.evidence("合成通路人工核驗", value(data, "evidence"));
        return { body: { ...ids, stopped_at: stoppedAt, reason, evidence_asset_id: evidence.asset_id },
          verifyResult: (next, actor) => {
            const saved = findTarget(next, item.id, target);
            const proof = saved?.takedown?.receipt;
            return saved?.status === "stopped" && !!proof?.evidence && sameEvidence(proof.evidence, evidence) && proof.reason === reason
              // The server omits zero fractions on whole seconds. Do not round a different instant.
              && (proof.stopped_at === stoppedAt || proof.stopped_at === stoppedAt?.replace(/\.000Z$/, "Z"))
              && saved.takedown?.request_id === takedown?.request_id && (!actor || proof.verified_by === actor);
          } };
      }}>
      <When name="stopped_at" label="核驗到的停止時間" required />
      <Notes name="reason" label="核驗方法與結論" /><Notes name="evidence" label="合成核驗證據" />
    </UsageForm>
  </li>;
}

function Case({ commands, view, item }: Command & { item: UsageCase }) {
  const { api } = commands;
  const { approval } = item;
  const subject = `止用案件 ${item.id}`;
  return <details open={item.state === "open" || undefined} data-case={item.kind}>
    <summary>{kinds[item.kind]} · 核准版 v{approval.revision} · {item.state === "open" ? "未結" : "已結案"} · {progress(item)}</summary>
    <p>開案 {item.opened_at} · 核准範圍 {purposes[approval.purpose]}／{audiences[approval.audience]}／{channels[approval.channel]}
      {" · "}核准內容 SHA-256 <code>{approval.content_sha256}</code></p>
    {item.withdrawal && <DecisionRecord decision={item.withdrawal} />}
    {item.use && <p>原使用回執 <code>{item.use.id}</code> · {item.use.placement_ref} · {item.use.used_at}（保留，不計入合格使用）</p>}
    {item.observations.length > 0 && <><h5>通路實際內容</h5><ul>{item.observations.map((seen, index) => <Seen key={index} item={seen} />)}</ul></>}
    <h5>逐通路止用結果</h5>
    <ul>{item.targets.map(target => <Target key={target.id} commands={commands} view={view} item={item} target={target} />)}</ul>
    <Filing commands={commands} view={view} id={item.id} filing={item.filing} subject={subject} />
    {item.escalation && <p>已轉事故 · 轉出編號 <code>{item.escalation.id}</code> · {item.escalation.at} · {item.escalation.reason} · {item.escalation.incident_ref
      ? <>UC-21 已受理 · 事故 <code>{item.escalation.incident_ref}</code></>
      : item.state === "open" ? "尚無事故受理回執，本案維持未結。" : "尚無事故受理回執。"}</p>}
    <UsageForm commands={commands} view={view} operation="escalate_compliance_usage_case" path="escalations" subjectId={item.id}
      label="證據不足，轉事故處理" subject={`${subject} 轉事故`} complete="已記錄轉出。本案維持未結。" fields={["reason"]}
      prepare={async data => {
        const reason = value(data, "reason");
        return { body: { case_id: item.id, reason }, verifyResult: (next, actor) => {
          const saved = find(next, item.id);
          return saved?.state === "open" && saved.escalation?.reason === reason && (!actor || saved.escalation.actor_id === actor);
        } };
      }}><Notes name="reason" label="轉事故原因" /></UsageForm>
    <UsageForm commands={commands} view={view} operation="close_compliance_usage_deviation" path="closures" subjectId={item.id}
      label="複驗結案" subject={`${subject} 結案`} complete="已結案。原使用、核准與通路紀錄均保留。" fields={["reason"]}
      prepare={async data => {
        const reason = value(data, "reason");
        const evidence = await api.evidence("合成止用複驗", value(data, "evidence"));
        return { body: { case_id: item.id, reason, evidence_asset_id: evidence.asset_id }, verifyResult: (next, actor) => {
          const saved = find(next, item.id);
          return saved?.state === "closed" && !!saved.closure && saved.closure.reason === reason
            && sameEvidence(saved.closure.evidence, evidence) && (!actor || saved.closure.actor_id === actor);
        } };
      }}><Notes name="reason" label="複驗結論" /><Notes name="evidence" label="合成複驗證據" /></UsageForm>
    {item.closure && <>
      <p>結案 {item.closure.at} · {item.closure.actor_id} · {item.closure.reason} · <Asset evidence={item.closure.evidence} /></p>
      {item.kind === "withdrawal" && <StatePanel kind="terminal" status="已撤回" effective={item.closure.at}
        impact={`${item.targets.length} 個使用位置均已確認停止`} />}
    </>}
  </details>;
}

function UseRow({ commands, view, use, hidden }: Command & { use: ReviewedUse; hidden: boolean }) {
  const { api } = commands;
  const { activity } = use;
  const subject = `使用 ${use.placement_ref}`;
  return <details data-use={use.content_status} hidden={hidden}>
    <summary>v{use.revision} · {place(use)} · {contentStatus[use.content_status]} · {use.confirmation ? "已確認" : "未確認"} · {use.used_at}</summary>
    <p>登錄 {use.actor_id} · 使用證據 <Asset evidence={use.evidence} /> · 登錄成本 {money(use.cost_twd_cents)}</p>
    {activity && <>
      <p>來源碼 <code>{use.source_ref}</code> · 使用編號 <code>{use.id}</code> · 轉換 {use.conversions}／{use.opportunities}</p>
      {use.expense ? <p>UC-15 支出憑證 <code>{use.expense.voucher_id}</code> · 分攤版次 v{use.expense.allocation_version}
        {" · "}活動實支 {money(use.expense.amount_twd_cents)} · {use.expense.amount_twd_cents === use.cost_twd_cents
          ? "與登錄成本相符" : <strong role="alert">與登錄成本不符，請財會核對分攤。</strong>}</p>
        : <p>尚無 UC-15 支出憑證，登錄成本待財會核對。</p>}
      <p>活動 {activity.held_at} ～ {activity.ended_at} · 出席 {activity.attendees} 人 · 同意聯絡 {activity.consent_refs.length} 人（出席不代表同意）</p>
      <ul>{activity.speakers.map((person, index) => <li key={index}>講者 {person.name} · 資格 {person.qualification_ref} · {
        person.qualification_valid_until ? `有效至 ${person.qualification_valid_until}` : "未載明期限"}</li>)}</ul>
      {use.consent_evidence && <p>同意證據 <Asset evidence={use.consent_evidence} /></p>}
    </>}
    {use.channel === "event" && !activity && <p>未登錄活動場次與講者，無法核對資格，不能確認使用。</p>}
    {use.content_status === "content_unverified" && <p>通路尚未提供可核對的內容，不能視為相符，也不能視為未上線。</p>}
    {use.match && <><p>{use.content_status === "matched" ? "通路讀取" : "歷史相符紀錄"} <code>{use.match.readback_reference}</code></p>
      <ul>{use.match.observations.map((item, index) => <Seen key={index} item={item} />)}</ul></>}
    {use.checks.map((item, index) => <p key={index}>核對 {item.at} · {item.actor_id} · {contentStatus[item.status]}</p>)}
    <UsageForm commands={commands} view={view} operation="recheck_compliance_material_use" path="use-checks" subjectId={use.id}
      label={`重新核對實際內容：${place(use)}`} subject={`${subject} 核對`} complete="已重新讀取通路內容。結果請見該筆使用。"
      prepare={async () => ({ body: { use_id: use.id }, verifyResult: (next, actor) => {
        const saved = next.uses.find(item => item.id === use.id)?.checks;
        return saved?.length === use.checks.length + 1 && (!actor || saved.at(-1)?.actor_id === actor);
      } })} />
    {use.content_status !== "deviated" && <Filing commands={commands} view={view} id={use.id} filing={use.filing} subject={subject} />}
    <UsageForm commands={commands} view={view} operation="confirm_compliance_material_use" path="confirmations" subjectId={use.id}
      label={`確認實際使用：${place(use)}`} subject={`${subject} 確認`} complete="已保存實際使用確認。" fields={["reason"]}
      prepare={async data => {
        const reason = value(data, "reason");
        const evidence = await api.evidence("合成實際使用確認", value(data, "evidence"));
        return { body: { use_id: use.id, reason, evidence_asset_id: evidence.asset_id }, verifyResult: (next, actor) => {
          const saved = next.uses.find(item => item.id === use.id)?.confirmation;
          return !!saved && saved.reason === reason && sameEvidence(saved.evidence, evidence) && (!actor || saved.actor_id === actor);
        } };
      }}><Notes name="reason" label="確認結論" /><Notes name="evidence" label="合成確認證據" /></UsageForm>
    {use.confirmation && <p>確認 {use.confirmation.at} · {use.confirmation.actor_id} · {use.confirmation.reason} · <Asset evidence={use.confirmation.evidence} /></p>}
  </details>;
}

export function Usage({ api, material, focused, changed, restrict }: {
  api: ComplianceApi; material: Pick<Material, "id"> & { version?: number }; focused: boolean; changed: () => void; restrict: () => void;
}) {
  const [filter, setFilter] = useState("all");
  const visible = (use: ReviewedUse) => !focused || filter === "all"
    || (filter === "activity" ? !!use.activity || use.channel === "event" : use.content_status === filter);
  const { commands, current: view, panel, reload, failed } = useCommands<UsageReview>(api, reviewPath(material.id), {
    onSaved: changed, onDenied: restrict,
  });
  // Both projections share one version, so a saved material command makes this one stale. Read once
  // for each new material version. A server that still answers with an old one must not cause a loop.
  useEffect(() => {
    if (view && !commands.attempt && (material.version ?? 0) > view.version) reload();
  }, [material.version]);
  return <section className="panel" aria-label="實際使用與撤回">
    <h3>實際使用、活動證據與撤回</h3>
    {panel}
    {failed && <p role="alert">使用紀錄讀取失敗，屬於缺資料，不代表未上線或已停止。{" "}
      <button type="button" onClick={reload}>重新讀取使用紀錄</button></p>}
    {view && <div key={view.version}>
      {view.allowed_actions.length > 0 && (view.deviations.some(item => item.escalation) || view.uses.some(item => item.activity)) &&
        <button type="button" onClick={reload} disabled={!!commands.attempt}>查詢事故受理與活動支出</button>}
      <p>{Object.keys(view.policy_status).map(name => policyNames[name] ?? name).join("、")}：公司尚未核定（TBD），以下不作法定期限判定。</p>
      {view.new_use_blocked && <p role="alert">尚有未結的止用案件，暫停新增使用。內部撤回不等於通路已停止，請逐通路確認。</p>}
      {view.deviations.slice().reverse().map(item => <Case key={item.id} commands={commands} view={view} item={item} />)}
      <h4>通路實際使用</h4>
      {focused && view.uses.length > 0 && <label>使用紀錄篩選{" "}
        <select aria-label="使用紀錄篩選" value={filter} onChange={event => setFilter(event.target.value)}>
          <option value="all">全部使用</option>
          <option value="activity">活動場次</option>
          {Object.entries(contentStatus).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>}
      {view.uses.length > 0 && !view.uses.some(visible) && <p role="status">此篩選沒有符合的使用紀錄。</p>}
      {view.uses.length === 0 ? <p>已成功讀取，目前沒有使用紀錄。</p> : view.uses.slice().reverse().map(use =>
        <UseRow key={use.id} commands={commands} view={view} use={use} hidden={!visible(use)} />)}
      <h4>內容相符使用的來源與成本</h4>
      {view.uses.some(item => item.activity) && <p>以下統計依登錄成本計算，活動實支以各筆財會分攤憑證為準。</p>}
      {view.matched_metrics_by_source.length ? <SourceMetrics rows={view.matched_metrics_by_source} /> : <p>尚無內容相符的使用可計算。</p>}
    </div>}
  </section>;
}
