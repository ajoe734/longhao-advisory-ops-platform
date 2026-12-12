import { useEffect, useState } from "react";
import {
  audiences, channels, ComplianceApi, documents, purposes, services, states, target,
  type Material, type Queue, type Variant,
} from "./api";
import { ActionForm, Asset, Choices, DecisionRecord, Notes, Text, value } from "./forms";

const money = (cents: number) => `NT$ ${(cents / 100).toLocaleString("zh-TW", { minimumFractionDigits: 2 })}`;
function Draft({ api, material, onSaved }: { api: ComplianceApi; material?: Material; onSaved: (saved: Material, message: string) => void }) {
  const row = material?.versions.at(-1);
  const label = material ? "建立補正版" : "建立素材草稿";
  return <ActionForm label={label} complete="已保存草稿。" submit={async (data, key) => {
    const title = value(data, "title");
    const asset = await api.evidence(title, value(data, "content"));
    const body = {
      title, content_asset_id: asset.asset_id, purpose: value(data, "purpose"), audience: value(data, "audience"),
      channel: value(data, "channel"), service_scope: value(data, "service_scope"), source_ref: value(data, "source_ref"),
    };
    const path = material ? `/materials/${material.id}/versions` : "/materials";
    return async () => onSaved(await api.post<Material>(path, body, key, material?.version), "已保存草稿。");
  }}>
    <Text name="title" label="素材名稱" initial={row?.title} />
    <Choices name="purpose" label="用途" options={purposes} initial={row?.purpose} />
    <Choices name="audience" label="受眾" options={audiences} initial={row?.audience} />
    <Choices name="channel" label="通路" options={channels} initial={row?.channel} />
    <Choices name="service_scope" label="服務範圍" options={services} initial={row?.service_scope} />
    <Text name="source_ref" label="活動／歸因來源識別碼" initial={row?.source_ref} />
    <Notes name="content" label="合成素材內容" initial={row?.content} maxLength={12000} />
  </ActionForm>;
}

function MaterialDetail({ api, material, canCreate, onSaved }: { api: ComplianceApi; material: Material; canCreate: boolean; onSaved: (saved: Material, message: string) => void }) {
  const latest = material.versions.at(-1)!;
  const effective = material.versions.find((row) => row.revision === material.effective_revision);
  const allowed = (action: string) => material.allowed_actions.includes(action);
  const base = `/materials/${material.id}`;
  const post = async (suffix: string, body: object, key: string, message: string) => {
    onSaved(await api.post<Material>(`${base}/${suffix}`, body, key, material.version), message);
  };
  function decision(row: Variant, withdraw: boolean) {
    const label = withdraw ? "撤回核准版" : "提交覆核決定";
    return <ActionForm key={`${row.revision}-${label}`} label={label} complete="已保存法遵決定。" submit={async (data, key) => {
      const evidence = await api.evidence(`素材 v${row.revision} 覆核`, value(data, "evidence"));
      const body = { ...target(row), decision: withdraw ? "withdraw" : value(data, "decision"),
        reason: value(data, "reason"), evidence_asset_id: evidence.asset_id };
      return () => post("decisions", body, key, "已保存法遵決定。");
    }}>
      {!withdraw && <Choices name="decision" label="覆核結果" options={{ return: "退回補正", approve: "核准合成使用" }} />}
      <Notes name="reason" label={withdraw ? "撤回原因" : "核准依據或退修要求"} />
      <Notes name="evidence" label="合成覆核證據" />
    </ActionForm>;
  }
  return <section className="panel">
    <h3>{latest.title}</h3>
    <p>最新版 v{latest.revision} · {states[latest.state]} · 目前可用版 {effective ? `v${effective.revision}` : "無"}</p>
    {material.versions.slice().reverse().map((row) => {
      const previous = material.versions[row.revision - 2];
      return <details key={row.revision} open={row.revision === latest.revision || undefined}>
      <summary>v{row.revision} · {states[row.state]} · {row.title}</summary>
      <p>{purposes[row.purpose]}／{audiences[row.audience]}／{channels[row.channel]} · {services[row.service_scope]} · 來源 {row.source_ref}</p>
      <p>建立 {row.created_at} · {row.created_by}{row.submitted_at && ` · 送審 ${row.submitted_at}`}{row.effective_at && ` · 生效 ${row.effective_at}`}</p>
      <p>版次 SHA-256 <code>{row.revision_sha256}</code></p>
      <pre>{row.content}</pre><p><Asset evidence={row.content_evidence} /></p>
      {previous && <details>
        <summary>比較前版 v{previous.revision}</summary>
        <p>{previous.title} · {purposes[previous.purpose]}／{audiences[previous.audience]}／{channels[previous.channel]} · {services[previous.service_scope]} · 來源 {previous.source_ref}</p>
        <pre>{previous.content}</pre>
      </details>}
      {row.decisions.map((record, index) => <DecisionRecord decision={record} key={index} />)}
    </details>;
    })}
    {allowed("revise_compliance_material") && <details><summary>另立新版本</summary><Draft api={api} material={material} onSaved={onSaved} /></details>}
    {allowed("submit_compliance_material") && <ActionForm label={`送審 v${latest.revision}`} complete="已送交法遵。" submit={async (_data, key) =>
      () => post("submissions", target(latest), key, "已送交法遵。")} />}
    {allowed("decide_compliance_material") && decision(latest, false)}
    {effective && allowed("withdraw_compliance_material") && decision(effective, true)}
    {effective && allowed("record_compliance_material_use") &&
      <ActionForm label={`記錄 v${effective.revision} 合成使用`} complete="已保存使用回執。" submit={async (data, key) => {
        const placement = value(data, "placement");
        const evidence = await api.evidence(`素材使用：${placement}`, value(data, "evidence"));
        const body = { ...target(effective), purpose: effective.purpose, audience: effective.audience, channel: effective.channel,
          placement_ref: placement, evidence_asset_id: evidence.asset_id, cost_twd_cents: Number(value(data, "cost")),
          opportunities: Number(value(data, "opportunities")), conversions: Number(value(data, "conversions")) };
        return () => post("uses", body, key, "已保存使用回執。");
      }}>
        <p>{purposes[effective.purpose]}／{audiences[effective.audience]}／{channels[effective.channel]} · {effective.source_ref}</p>
        <Text name="placement" label="使用位置／活動場次識別碼" />
        <Notes name="evidence" label="合成發布／現場證據" />
        <label>成本（新臺幣分）<input name="cost" type="number" min="0" max="1000000000" step="1" required /></label>
        <label>有效機會數<input name="opportunities" type="number" min="0" max="1000000000" step="1" required /></label>
        <label>轉換數<input name="conversions" type="number" min="0" max="1000000000" step="1" required /></label>
      </ActionForm>}
    {canCreate && effective && effective.service_scope !== "existing_services" && !allowed("record_compliance_material_use") &&
      <p>此服務受制度覆核限制，請查閱制度版本。</p>}
    <h4>來源與成本</h4>
    {material.metrics_by_source.length === 0 && <p>尚無使用證據。</p>}
    {material.metrics_by_source.map((metrics) => <dl key={metrics.source_ref}>
      <dt>{metrics.source_ref}</dt>
      <dd>{metrics.first_used_at} ～ {metrics.last_used_at} · {metrics.uses} 筆合成使用 · {money(metrics.cost_twd_cents)}</dd>
      <dd>轉換 {metrics.conversions}／{metrics.opportunities} · {metrics.conversion_rate_bps === null ? "不可計算" : `${metrics.conversion_rate_bps / 100}%`}</dd>
      <dd>每次轉換成本 {metrics.cost_per_conversion_twd_cents === null ? "不可計算" : money(metrics.cost_per_conversion_twd_cents)}</dd>
    </dl>)}
    {material.uses.slice().reverse().map((use) => <details key={use.id}>
      <summary>v{use.revision} · {use.placement_ref} · {use.used_at}</summary>
      <p>回執 <code>{use.id}</code> · 版次 <code>{use.revision_sha256}</code></p>
      <p>{purposes[use.purpose]}／{audiences[use.audience]}／{channels[use.channel]} · {use.source_ref} · {money(use.cost_twd_cents)} · {use.conversions}／{use.opportunities}</p>
      <p>使用證據 <Asset evidence={use.evidence} /></p><p>核准證據 <Asset evidence={use.approval_evidence} /></p>
      {use.policy_versions.map((row) => <p key={row.document}>{documents[row.document]} v{row.revision} · <code>{row.revision_sha256}</code></p>)}
    </details>)}
  </section>;
}

export function Materials({ api, canCreate }: { api: ComplianceApi; canCreate: boolean }) {
  const [queue, setQueue] = useState<Queue>();
  const [selected, setSelected] = useState<string>();
  const [material, setMaterial] = useState<Material>();
  const [cursor, setCursor] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [error, setError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [notice, setNotice] = useState("");
  const [create, setCreate] = useState(false);

  useEffect(() => {
    const abort = new AbortController();
    const suffix = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
    api.get<Queue>(`/materials${suffix}`, abort.signal).then(setQueue).catch((failure: Error) => {
      if (!abort.signal.aborted) setError(failure.message);
    });
    return () => abort.abort();
  }, [api, cursor, tick]);

  useEffect(() => {
    if (!selected || selected === material?.id) return;
    const abort = new AbortController();
    api.get<Material>(`/materials/${selected}`, abort.signal).then(setMaterial).catch((failure: Error) => {
      if (!abort.signal.aborted) setDetailError(failure.message);
    });
    return () => abort.abort();
  }, [api, selected, material?.id, tick]);

  const reload = () => {
    setQueue(undefined); setError(""); setMaterial(undefined); setDetailError(""); setTick((n) => n + 1);
  };
  const saved = (next: Material, message: string) => {
    setNotice(message); setMaterial(next); setSelected(next.id); setCreate(false); setTick((n) => n + 1);
  };
  return <>
    <section className="panel">
      <h3>素材與使用證據</h3>
      <button type="button" onClick={reload}>重新載入</button>
      {canCreate && <button type="button" onClick={() => setCreate((shown) => !shown)}>{create ? "關閉新增表單" : "新增素材"}</button>}
      {notice && <p role="status">{notice}</p>}
      {error ? <p role="alert">{error}</p> : !queue ? <p role="status">載入素材中…</p> :
        queue.items.length === 0 ? <p>尚無素材。</p> : <ul>
          {queue.items.map((row) => <li key={row.id}><button type="button" aria-pressed={selected === row.id} onClick={() => {
            setSelected(row.id); setDetailError(""); setNotice("");
          }}>{row.title} · v{row.latest_revision} · {states[row.state]}{row.effective_revision && ` · 可用 v${row.effective_revision}`}</button></li>)}
        </ul>}
      {cursor && <button type="button" onClick={() => { setQueue(undefined); setError(""); setCursor(null); }}>回第一頁</button>}
      {queue?.next_cursor && <button type="button" onClick={() => { setQueue(undefined); setError(""); setCursor(queue.next_cursor); }}>下一頁</button>}
      {create && <Draft api={api} onSaved={saved} />}
    </section>
    {detailError && <p role="alert">{detailError}</p>}
    {material?.id === selected && material ?
      <MaterialDetail key={`${material.id}:${material.version}`} api={api} material={material} canCreate={canCreate} onSaved={saved} /> :
      selected && !detailError && <p role="status">載入版本與證據中…</p>}
  </>;
}
