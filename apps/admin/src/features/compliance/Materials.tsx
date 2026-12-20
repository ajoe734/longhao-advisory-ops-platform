import { useEffect, useState } from "react";
import {
  audiences, channels, ComplianceApi, denied, documents, purposes, retainsMaterialRevision, services, states, target,
  type Material, type Queue, type Use, type Variant,
} from "./api";
import { StatePanel } from "../../shell/states";
import { ActionForm, Asset, Choices, DecisionRecord, Notes, Text, forgetAttempts, leaveMaterial, sameEvidence, useCommands, value, type Commands } from "./forms";

const money = (cents: number) => `NT$ ${(cents / 100).toLocaleString("zh-TW", { minimumFractionDigits: 2 })}`;
const externalNotice = "外部通路撤下狀態未知。尚無撤下回執，請逐一核實各使用位置。";
const active = (view: Material) => view.versions.find(row => row.revision === view.effective_revision);
const materialState = (state: Variant["state"]) => state === "withdrawn" ? "內部核准已撤回" : states[state];

function describe(material: Material) {
  const row = material.versions.at(-1)!;
  return `v${row.revision} · ${materialState(row.state)} · ${row.title} · ${row.revision_sha256} · 可用版 ${material.effective_revision ?? "無"} · 全版本使用 ${material.uses.length} 筆`;
}

function sameRevision(row: Pick<Variant, "revision" | "revision_sha256"> | undefined, original: Variant) {
  return row?.revision === original.revision && row.revision_sha256 === original.revision_sha256;
}

function withdrawalScope(material: Material, row: Variant) {
  // Source metrics can include other revisions of the same material.
  const uses = material.uses.filter(use => sameRevision(use, row));
  const cost = uses.reduce((sum, use) => sum + use.cost_twd_cents, 0);
  return { uses, summary: `歷史使用 ${uses.length} 筆（合成） · 成本合計 ${money(cost)}` };
}

function describeWithdrawal(material: Material) {
  const row = active(material);
  if (!row) return "目前無可撤回的核准版";
  return `核准版 v${row.revision} · ${row.title} · ${row.revision_sha256} · ${withdrawalScope(material, row).summary}`;
}

function UseEvidence({ use }: { use: Use }) {
  return <>
    <p>{purposes[use.purpose]}／{audiences[use.audience]}／{channels[use.channel]} · 來源 <code>{use.source_ref}</code> · 成本 {money(use.cost_twd_cents)}</p>
    <p>使用回執 <code>{use.id}</code></p>
    <p>使用證據 <Asset evidence={use.evidence} /></p>
    <p>核准證據 <Asset evidence={use.approval_evidence} /></p>
  </>;
}

function WithdrawalImpact({ material, row }: { material: Material; row: Variant }) {
  const { uses, summary } = withdrawalScope(material, row);
  return <section aria-label="撤回影響">
    <h4>撤回影響 · {row.title} v{row.revision}</h4>
    <p>素材 <code>{material.id}</code> · 核准通路 {channels[row.channel]} · 版次 SHA-256 <code>{row.revision_sha256}</code></p>
    <p>撤回內部核准後，系統將阻擋此版新增使用，保留歷史使用紀錄與成本。</p>
    <p>{externalNotice}</p>
    {uses.length === 0 ? <p>此版次與摘要尚無相符的使用紀錄。</p> : <>
      <p>{summary}</p>
      <ol>{uses.map(use => <li key={use.id}>
        <strong>使用位置 <code>{use.placement_ref}</code></strong> · {use.used_at}
        <UseEvidence use={use} />
      </li>)}</ol>
    </>}
  </section>;
}

function Draft({ commands }: { commands: Commands<Material> }) {
  const { api, current: material } = commands;
  const row = material?.versions.at(-1);
  const label = material ? "建立補正版" : "建立素材草稿";
  return <ActionForm commands={commands} label={label} complete="已保存草稿。"
    draft={row && { action: "revise_compliance_material", row }}
    operation={material ? "revise_compliance_material" : "create_compliance_material"}
    subject={material ? `素材 ${material.id} 補正` : "新增素材"} describe={describe}
    path={material ? `/materials/${material.id}/versions` : "/materials"}
    reapply={{ fields: ["title", "source_ref", "content"], allowed: next =>
      !!row && sameRevision(next.versions.at(-1), row) && next.allowed_actions.includes("revise_compliance_material") }}
    prepare={async data => {
      const title = value(data, "title");
      const content = value(data, "content");
      const asset = await api.evidence(title, content);
      const body = {
        title, content_asset_id: asset.asset_id, purpose: value(data, "purpose"), audience: value(data, "audience"),
        channel: value(data, "channel"), service_scope: value(data, "service_scope"), source_ref: value(data, "source_ref"),
      };
      return { body, verifyResult: (next, actor) => {
        const saved = next.versions[row?.revision ?? 0];
        return !!saved && saved.revision === (row?.revision ?? 0) + 1 && saved.created_by === next.created_by
          && saved === next.versions.at(-1) && saved.state === "draft" && (!actor || saved.created_by === actor)
          && saved.title === title && saved.content === content && sameEvidence(saved.content_evidence, asset)
          && saved.purpose === body.purpose && saved.audience === body.audience && saved.channel === body.channel
          && saved.service_scope === body.service_scope && saved.source_ref === body.source_ref;
      } };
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

function MaterialDetail({ commands, material, canCreate }: {
  commands: Commands<Material>; material: Material; canCreate: boolean;
}) {
  const { api } = commands;
  const latest = material.versions.at(-1)!;
  const effective = active(material);
  const allowed = (action: string) => material.allowed_actions.includes(action);
  const base = `/materials/${material.id}`;
  function decision(row: Variant, withdraw: boolean) {
    const label = withdraw ? "撤回核准版" : "提交覆核決定";
    const action = withdraw ? "withdraw_compliance_material" : "decide_compliance_material";
    return <ActionForm commands={commands} label={label} draft={{ action, row }} path={base + "/decisions"} operation="decide_compliance_material"
      complete={withdraw ? `v${row.revision} 內部核准已撤回，已阻擋此版新增使用。` : "已保存法遵決定。"}
      subject={`素材 ${material.id} v${row.revision} ${withdraw ? "撤回內部核准" : "覆核"}`}
      describe={withdraw ? describeWithdrawal : describe}
      reapply={{ fields: ["reason"], allowed: next => next.allowed_actions.includes(action)
        && sameRevision(withdraw ? active(next) : next.versions.at(-1), row) }}
      prepare={async data => {
        const evidence = await api.evidence(`素材 v${row.revision} 覆核`, value(data, "evidence"));
        const body = { ...target(row), decision: withdraw ? "withdraw" : value(data, "decision"),
          reason: value(data, "reason"), evidence_asset_id: evidence.asset_id };
        return { body, verifyResult: (next, actor) => {
          const saved = next.versions[row.revision - 1];
          const record = saved?.decisions.at(-1);
          return !!saved && retainsMaterialRevision(saved, row)
            && (withdraw ? saved.state === "withdrawn" && next.effective_revision === null
              : body.decision === "approve" ? saved.state === "approved" && next.effective_revision === row.revision
                : saved.state === "returned")
            && saved.decisions.length === row.decisions.length + 1 && !!record?.actor_id
            && (!actor || record.actor_id === actor) && record.actor_id !== saved.created_by
            && record.decision === body.decision && record.reason === body.reason && sameEvidence(record.evidence, evidence);
        } };
    }}>
      {withdraw ? <WithdrawalImpact material={material} row={row} /> :
        <Choices name="decision" label="覆核結果" options={{ return: "退回補正", approve: "核准合成使用" }} />}
      <Notes name="reason" label={withdraw ? "撤回原因" : "核准依據或退修要求"} />
      <Notes name="evidence" label="合成覆核證據" />
    </ActionForm>;
  }
  return <section className="panel">
    <h3>{latest.title}</h3>
    <p>最新版 v{latest.revision} · {materialState(latest.state)} · 目前可用版 {effective ? `v${effective.revision}` : "無"}</p>
    {material.versions.slice().reverse().map((row) => {
      const previous = material.versions[row.revision - 2];
      return <details key={row.revision} open={row.revision === latest.revision || undefined}>
      <summary>v{row.revision} · {materialState(row.state)} · {row.title}</summary>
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
    {allowed("revise_compliance_material") && <details><summary>另立新版本</summary><Draft commands={commands} /></details>}
    {allowed("submit_compliance_material") && <ActionForm commands={commands} label={`送審 v${latest.revision}`}
      operation="submit_compliance_material"
      subject={`素材 ${material.id} 送審`} describe={describe} path={base + "/submissions"} complete="已送交法遵。"
      prepare={async () => ({ body: target(latest), verifyResult: (next, actor) => {
        const saved = next.versions[latest.revision - 1];
        return !!saved && saved === next.versions.at(-1) && retainsMaterialRevision(saved, latest)
          && (!actor || (saved.created_by === actor && next.created_by === actor))
          && saved.state === "submitted" && !latest.submitted_at && !!saved.submitted_at;
      } })} />}
    {allowed("decide_compliance_material") && decision(latest, false)}
    {effective && allowed("withdraw_compliance_material") && decision(effective, true)}
    {effective && allowed("record_compliance_material_use") &&
      <ActionForm commands={commands} label={`記錄 v${effective.revision} 合成使用`} complete="已保存使用回執。"
        draft={{ action: "record_compliance_material_use", row: effective }}
        operation="record_compliance_material_use"
        subject={`素材 ${material.id} v${effective.revision} 使用`} describe={describe} path={base + "/uses"}
        reapply={{ fields: ["placement", "cost", "opportunities", "conversions"], allowed: next =>
          next.allowed_actions.includes("record_compliance_material_use") && sameRevision(active(next), effective) }}
        prepare={async data => {
          const placement = value(data, "placement");
          const evidence = await api.evidence(`素材使用：${placement}`, value(data, "evidence"));
          const body = { ...target(effective), purpose: effective.purpose, audience: effective.audience, channel: effective.channel,
            placement_ref: placement, evidence_asset_id: evidence.asset_id, cost_twd_cents: Number(value(data, "cost")),
            opportunities: Number(value(data, "opportunities")), conversions: Number(value(data, "conversions")) };
          return { body, verifyResult: (next, actor) => {
            const use = next.uses.at(-1);
            return next.uses.length === material.uses.length + 1 && retainsMaterialRevision(active(next), effective)
              && !!use?.actor_id && (!actor || use.actor_id === actor) && use.mode === "synthetic"
              && sameRevision(use, effective) && use.purpose === body.purpose
              && use.audience === body.audience && use.channel === body.channel && use.source_ref === effective.source_ref
              && use.placement_ref === placement && sameEvidence(use.evidence, evidence) && use.cost_twd_cents === body.cost_twd_cents
              && use.opportunities === body.opportunities && use.conversions === body.conversions;
          } };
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
    <h4>歷史使用、來源與成本（全部版本）</h4>
    {material.versions.filter(row => row.state === "withdrawn").map(row =>
      <p key={row.revision}>v{row.revision} 內部核准已撤回。{externalNotice}</p>)}
    {material.metrics_by_source.length === 0 && <p>尚無使用證據。</p>}
    {material.metrics_by_source.map((metrics) => <dl key={metrics.source_ref}>
      <dt>{metrics.source_ref}</dt>
      <dd>{metrics.first_used_at} ～ {metrics.last_used_at} · {metrics.uses} 筆合成使用 · {money(metrics.cost_twd_cents)}</dd>
      <dd>轉換 {metrics.conversions}／{metrics.opportunities} · {metrics.conversion_rate_bps === null ? "不可計算" : `${metrics.conversion_rate_bps / 100}%`}</dd>
      <dd>每次轉換成本 {metrics.cost_per_conversion_twd_cents === null ? "不可計算" : money(metrics.cost_per_conversion_twd_cents)}</dd>
    </dl>)}
    {material.uses.slice().reverse().map((use) => <details key={use.id}>
      <summary>v{use.revision} · {use.placement_ref} · {use.used_at}</summary>
      <p>版次 <code>{use.revision_sha256}</code> · 轉換 {use.conversions}／{use.opportunities}</p>
      <UseEvidence use={use} />
      {use.policy_versions.map((row) => <p key={row.document}>{documents[row.document]} v{row.revision} · <code>{row.revision_sha256}</code></p>)}
    </details>)}
  </section>;
}

function Selected({ api, id, canCreate, refresh, restrict }: {
  api: ComplianceApi; id: string; canCreate: boolean; refresh: () => void; restrict: () => void;
}) {
  const { commands, current, panel } = useCommands<Material>(api, `/materials/${id}`, {
    onSaved: refresh, onDenied: restrict,
  });
  return <>{panel}{current && <MaterialDetail key={current.version} commands={commands} material={current} canCreate={canCreate} />}</>;
}

function CreateMaterial({ api, restrict, saved }: {
  api: ComplianceApi; restrict: () => void; saved: (material: Material) => void;
}) {
  const [create, setCreate] = useState(false);
  const draft = useCommands<Material>(api, "/materials", {
    onDenied: restrict,
    onSaved: next => { setCreate(false); saved(next); },
  });
  return <>
    <button type="button" onClick={() => setCreate(shown => !shown)}>{create ? "關閉新增表單" : "新增素材"}</button>
    {draft.panel}
    {create && <Draft commands={draft.commands} />}
  </>;
}

// The list can display new status codes and older responses that omit null fields.
type Summary = Queue["items"][number];
type QueueView = {
  items: Array<Pick<Summary, "id" | "title" | "latest_revision"> & {
    state: string; effective_revision?: Summary["effective_revision"];
  }>;
  next_cursor?: Queue["next_cursor"];
};
const knownState = (state: string): state is Summary["state"] => Object.hasOwn(states, state);
const objectRow = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);
const nonBlank = (value: unknown): value is string => typeof value === "string" && !!value.trim();
const revision = (value: unknown) => typeof value === "number" && Number.isSafeInteger(value) && value > 0;

function validQueue(value: unknown): value is QueueView {
  if (!objectRow(value) || !Array.isArray(value.items)) return false;
  // Lone surrogates would throw in encodeURIComponent on the next page.
  const cursor = value.next_cursor;
  if (cursor != null && (!nonBlank(cursor) || /[\uD800-\uDFFF]/u.test(cursor))) return false;
  return value.items.every((row: unknown) => objectRow(row)
    && nonBlank(row.id) && /^[a-zA-Z0-9_-]+$/.test(row.id) && nonBlank(row.title)
    && revision(row.latest_revision) && (row.effective_revision == null || revision(row.effective_revision))
    && nonBlank(row.state) && !Object.hasOwn(Object.prototype, row.state));
}

export function Materials({ api, canCreate }: { api: ComplianceApi; canCreate: boolean }) {
  const [queue, setQueue] = useState<QueueView>();
  const nextCursor = queue?.next_cursor;
  const [selected, setSelected] = useState<string>();
  const [cursor, setCursor] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [reloadId, setReloadId] = useState(0);
  const [error, setError] = useState("");
  const [restricted, setRestricted] = useState(false);
  const restrict = () => { setRestricted(true); setQueue(undefined); setSelected(undefined); };
  const refresh = () => setTick(n => n + 1);

  useEffect(() => {
    if (restricted) return;
    const abort = new AbortController();
    const suffix = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
    api.get<unknown>(`/materials${suffix}`, abort.signal).then(next => {
      if (abort.signal.aborted) return;
      if (!validQueue(next)) throw new Error();
      setQueue(next);
      setError("");
    }).catch((failure: unknown) => {
      if (abort.signal.aborted) return;
      if (denied(failure)) {
        if (failure.status !== 404) forgetAttempts(api);
        restrict();
      } else {
        setQueue(undefined);
        setError("無法取得素材清單，請重新載入。");
      }
    });
    return () => abort.abort();
  }, [api, cursor, tick, restricted]);

  const select = (id: string) => {
    if (selected && selected !== id && !leaveMaterial(api, selected)) return false;
    setSelected(id);
    return true;
  };
  const reload = () => {
    if (selected && !leaveMaterial(api, selected)) return;
    setQueue(undefined); setRestricted(false); setError(""); setReloadId(n => n + 1); refresh();
  };
  if (restricted) return <>
    <StatePanel kind="denied" title="目前無權讀取素材" reference="COMPLIANCE_ACCESS" />
    <button type="button" onClick={reload}>重新載入</button>
  </>;
  return <>
    <section className="panel">
      <h3>素材與使用證據</h3>
      <button type="button" onClick={reload}>重新載入</button>
      {canCreate && queue && <CreateMaterial api={api} restrict={restrict}
        saved={next => { if (select(next.id)) setReloadId(n => n + 1); refresh(); }} />}
      {error ? <p role="alert">{error}</p> : !queue ? <p role="status">載入素材中…</p> :
        queue.items.length === 0 ? <p>尚無素材。</p> : <ul>
          {queue.items.map((row) => <li key={row.id}>
            <button type="button" aria-pressed={selected === row.id} onClick={() => select(row.id)}>
              {row.title} · v{row.latest_revision} · {knownState(row.state) ? materialState(row.state) : "未知狀態"}
              {row.effective_revision && ` · 可用 v${row.effective_revision}`}
            </button>
          </li>)}
        </ul>}
      {cursor && <button type="button" onClick={() => { setQueue(undefined); setError(""); setCursor(null); }}>回第一頁</button>}
      {nextCursor && <button type="button" onClick={() => { setQueue(undefined); setError(""); setCursor(nextCursor); }}>下一頁</button>}
    </section>
    {selected && <Selected key={`${selected}:${reloadId}`} api={api} id={selected}
      canCreate={canCreate} refresh={refresh} restrict={restrict} />}
  </>;
}
