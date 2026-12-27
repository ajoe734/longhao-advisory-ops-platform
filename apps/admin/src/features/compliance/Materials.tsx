import { Fragment, useEffect, useState } from "react";
import {
  audiences, channels, claimKinds, ComplianceApi, denied, documents, findingCategories, performanceBases, periods, purposes,
  retainsMaterialRevision, sameActivity, services, states, target,
  type Activity, type Claim, type Decision, type Material, type Queue, type Use, type Variant,
} from "./api";
import { StatePanel } from "../../shell/states";
import { SourceMetrics, Usage, money } from "./Usage";
import {
  ActionForm, Asset, Choices, DecisionRecord, Incomplete, Notes, Text, When, forgetAttempts, leaveMaterial, moment, sameEvidence, together, useCommands, value,
  type Commands,
} from "./forms";

const externalNotice = "內部撤回不會停止通路。撤回後系統會為仍在線的使用位置開立止用案件，並逐通路記錄待撤、未知與已停止。";
const active = (view: Material) => view.versions.find(row => row.revision === view.effective_revision);
const hasPeriod = (row?: Variant) => !!row?.valid_from && !!row.valid_until
  && Date.parse(row.valid_from) < Date.parse(row.valid_until);
const mayRecordUse = (view: Material) => view.approval_period === "in_period" && hasPeriod(active(view))
  && view.allowed_actions.includes("record_compliance_material_use");
const materialState = (state: Variant["state"]) => state === "withdrawn" ? "內部核准已撤回" : states[state];

// A version can be in date while a deviation or a missing policy blocks new use.
function approvalSummary(material: Material) {
  if (!material.effective_revision) return "目前無核准版";
  const period = material.approval_period;
  const available = mayRecordUse(material);
  return `目前${available ? "可用" : "核准"}版 v${material.effective_revision} · ${period && Object.hasOwn(periods, period) ? periods[period] : "有效期待核對"}`;
}

function describe(material: Material) {
  const row = material.versions.at(-1)!;
  return `v${row.revision} · ${materialState(row.state)} · ${row.title} · ${row.revision_sha256} · ${approvalSummary(material)}`;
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
  const place = (use: Use) => JSON.stringify([use.channel, use.placement_ref]);
  const listed = new Set(uses.map(place));
  const elsewhere = new Set(material.uses.map(place).filter(key => !listed.has(key))).size;
  return <section aria-label="撤回影響">
    <h4>撤回影響 · {row.title} v{row.revision}</h4>
    <p>素材 <code>{material.id}</code> · 核准通路 {channels[row.channel]} · 版次 SHA-256 <code>{row.revision_sha256}</code></p>
    <p>撤回內部核准後，系統將阻擋此版新增使用，保留歷史使用紀錄與成本。</p>
    <p>{externalNotice}</p>
    {elsewhere > 0 && <p>其他版次另有 {elsewhere} 個使用位置，未確認停止者也會列入同一案件。</p>}
    {uses.length === 0 ? <p>此版次與摘要尚無相符的使用紀錄。</p> : <>
      <p>{summary}</p>
      <ol>{uses.map(use => <li key={use.id}>
        <strong>使用位置 <code>{use.placement_ref}</code></strong> · {use.used_at}
        <UseEvidence use={use} />
      </li>)}</ol>
    </>}
  </section>;
}

// One row per claim, so a review can name the exact one. Rows without a text are not sent.
const claimRows = (row?: Variant) => Array.from({ length: Math.min(20, Math.max(6, (row?.claims?.length ?? 0) + 3)) }, (_, index) => index);
function readClaims(data: FormData, rows: number[]): Claim[] {
  return rows.flatMap(index => {
    const field = (name: string) => value(data, `claim_${index}_${name}`);
    if (!field("text") && (field("source") || field("basis") || field("as_of"))) throw new Incomplete(`宣稱 ${index + 1} 缺少宣稱文字`);
    return field("text") ? [{
      text: field("text"), kind: field("kind") as Claim["kind"], source_ref: field("source") || null,
      performance_basis: (field("basis") || null) as Claim["performance_basis"], data_as_of: field("as_of") || null,
    }] : [];
  });
}
const sameClaim = (left: Claim | undefined, right: Claim) => !!left && left.text === right.text && left.kind === right.kind
  && left.source_ref === right.source_ref && left.performance_basis === right.performance_basis && left.data_as_of === right.data_as_of;

function ClaimFields({ row }: { row?: Variant }) {
  return <details open={!!row?.claims?.length || undefined}><summary>宣稱、績效與研究來源（逐項填寫，留空不送出）</summary>
    {claimRows(row).map(index => {
      const claim = row?.claims?.[index];
      const name = `claim_${index}`;
      return <fieldset key={index}><legend>宣稱 {index + 1}</legend>
        <Text name={`${name}_text`} label="宣稱文字" initial={claim?.text} maxLength={500} required={false} />
        <Choices name={`${name}_kind`} label="類別" options={claimKinds} initial={claim?.kind} />
        <Choices name={`${name}_basis`} label="績效基礎" options={{ "": "非績效宣稱", ...performanceBases }} initial={claim?.performance_basis ?? ""} />
        <Text name={`${name}_source`} label="研究或績效來源識別碼" initial={claim?.source_ref ?? undefined} required={false} />
        <label>資料時點<input name={`${name}_as_of`} type="date" defaultValue={claim?.data_as_of ?? undefined} /></label>
      </fieldset>;
    })}
  </details>;
}

function ClaimList({ row, gaps }: { row: Variant; gaps: Material["claim_gaps"] }) {
  const problems = { source_missing: "缺少可信來源", performance_basis_changed: "同一來源曾標為 pool 或模型績效，不能改列客戶實績" };
  return <>
    {row.claims?.length ? <ol>{row.claims.map((claim, index) => {
      const gap = gaps?.find(item => item.claim_index === index);
      return <li key={index}>{claim.text} · {claimKinds[claim.kind]}{claim.performance_basis && ` · ${performanceBases[claim.performance_basis]}`}
        {" · "}來源 {claim.source_ref ?? "未提供"} · 資料時點 {claim.data_as_of ?? "未提供"}
        {gap && <strong> · {problems[gap.code]}</strong>}</li>;
    })}</ol> : <p>未逐項申報宣稱來源。</p>}
    <p>揭露／警語：{row.disclosure ?? "未填寫"}</p>
    <p>申請有效期：{row.valid_from ? `${row.valid_from} ～ ${row.valid_until}` : "未申報。公司尚未核定預設期限（TBD）。"}</p>
  </>;
}

// Marks what a reviewer must look at again. Everything else in the two revisions is the same.
function Changes({ row, previous }: { row: Variant; previous: Variant }) {
  const terms = ({ purpose, audience, channel, service_scope, source_ref, claims, disclosure, valid_from, valid_until }: Variant) => ({
    "用途、受眾或通路": [purpose, audience, channel, service_scope], 來源: [source_ref], 宣稱與績效來源: claims ?? [],
    "揭露／警語": [disclosure], 有效期: [valid_from, valid_until],
  });
  const before = terms(previous);
  const changed = Object.entries(terms(row)).filter(([name, value]) =>
    JSON.stringify(value) !== JSON.stringify(before[name as keyof typeof before])).map(([name]) => name);
  const old = previous.content.split("\n"), now = row.content.split("\n");
  const added = now.filter(line => !old.includes(line));
  if (row.content !== previous.content) changed.unshift("內容");
  return <>
    <p><strong>{changed.length ? `與前版不同：${changed.join("、")}` : "與前版內容及範圍相同"}</strong></p>
    <pre>{old.map((line, index) => <span key={index}>{index > 0 && "\n"}{now.includes(line) ? line : <del>{line}</del>}</span>)}</pre>
    {added.length > 0 && <><p>本版新增或改寫：</p><pre>{added.map((line, index) => <span key={index}>{index > 0 && "\n"}<ins>{line}</ins></span>)}</pre></>}
  </>;
}

function Draft({ commands }: { commands: Commands<Material> }) {
  const { api, current: material } = commands;
  const row = material?.versions.at(-1);
  const label = material ? "建立補正版" : "建立素材草稿";
  const rows = claimRows(row);
  return <ActionForm commands={commands} label={label} complete="已保存草稿。"
    draft={row && { action: "revise_compliance_material", row }}
    operation={material ? "revise_compliance_material" : "create_compliance_material"}
    subject={material ? `素材 ${material.id} 補正` : "新增素材"} describe={describe}
    path={material ? `/materials/${material.id}/versions` : "/materials"}
    reapply={{ fields: ["title", "source_ref", "content", "disclosure",
      ...rows.flatMap(index => [`claim_${index}_text`, `claim_${index}_source`])], allowed: next =>
      !!row && sameRevision(next.versions.at(-1), row) && next.allowed_actions.includes("revise_compliance_material") }}
    prepare={async data => {
      const title = value(data, "title");
      const content = value(data, "content");
      const claims = readClaims(data, rows);
      const asset = await api.evidence(title, content);
      const body = {
        title, content_asset_id: asset.asset_id, purpose: value(data, "purpose"), audience: value(data, "audience"),
        channel: value(data, "channel"), service_scope: value(data, "service_scope"), source_ref: value(data, "source_ref"),
        claims: claims.length ? claims : undefined, disclosure: value(data, "disclosure") || undefined,
        valid_from: moment(data, "valid_from"), valid_until: moment(data, "valid_until"),
      };
      return { body, verifyResult: (next, actor) => {
        const saved = next.versions[row?.revision ?? 0];
        return !!saved && saved.revision === (row?.revision ?? 0) + 1 && saved.created_by === next.created_by
          && saved === next.versions.at(-1) && saved.state === "draft" && (!actor || saved.created_by === actor)
          && saved.title === title && saved.content === content && sameEvidence(saved.content_evidence, asset)
          && saved.purpose === body.purpose && saved.audience === body.audience && saved.channel === body.channel
          && saved.service_scope === body.service_scope && saved.source_ref === body.source_ref
          && (saved.claims?.length ?? 0) === claims.length && claims.every((claim, index) => sameClaim(saved.claims?.[index], claim))
          && saved.disclosure === body.disclosure && saved.valid_from === body.valid_from && saved.valid_until === body.valid_until;
      } };
  }}>
    <Text name="title" label="素材名稱" initial={row?.title} />
    <Choices name="purpose" label="用途" options={purposes} initial={row?.purpose} />
    <Choices name="audience" label="受眾" options={audiences} initial={row?.audience} />
    <Choices name="channel" label="通路" options={channels} initial={row?.channel} />
    <Choices name="service_scope" label="服務範圍" options={services} initial={row?.service_scope} />
    <Text name="source_ref" label="活動／歸因來源識別碼" initial={row?.source_ref} />
    <Notes name="content" label="合成素材內容" initial={row?.content} maxLength={12000} />
    <ClaimFields row={row} />
    <Notes name="disclosure" label="揭露／警語（不能補救不實內容）" initial={row?.disclosure} required={false} />
    <When name="valid_from" label="申請有效期開始" initial={row?.valid_from} required />
    <When name="valid_until" label="申請有效期結束" initial={row?.valid_until} required />
    <p>有效期由申請人填寫、法遵覆核。公司尚未核定預設期限（TBD）。</p>
  </ActionForm>;
}

function readFindings(data: FormData): NonNullable<Decision["findings"]> {
  return [0, 1, 2].flatMap(index => {
    const field = (name: string) => value(data, `finding_${index}_${name}`);
    return together(`問題 ${index + 1} 的頁次與修正要求須一併填寫`, field("location"), field("comment")) ? [{
      claim_index: field("claim") ? Number(field("claim")) : null, location: field("location"), comment: field("comment"),
      category: field("category") as keyof typeof findingCategories,
    }] : [];
  });
}

function Review({ row, unready }: { row: Variant; unready: string }) {
  return <>
    {unready && <p role="alert">核准停用：{unready}</p>}
    <Choices name="decision" label="覆核結果" options={unready ? { return: "退回補正" } : { return: "退回補正", approve: "核准合成使用" }} />
    <details><summary>逐項退修問題（退回時至少一項）</summary>
      {[0, 1, 2].map(index => <fieldset key={index}><legend>問題 {index + 1}</legend>
        <Choices name={`finding_${index}_claim`} label="對應宣稱" options={{ "": "整份素材",
          ...Object.fromEntries((row.claims ?? []).map((claim, at) => [String(at), `宣稱 ${at + 1}：${claim.text}`])) }} />
        <Text name={`finding_${index}_location`} label="頁次或段落" required={false} />
        <Choices name={`finding_${index}_category`} label="問題分類" options={findingCategories} />
        <Text name={`finding_${index}_comment`} label="修正要求" maxLength={1000} required={false} />
      </fieldset>)}
    </details>
    {!unready && <details><summary>送件／備查適用判斷（核准時填寫）</summary>
      <Choices name="filing" label="此素材是否須送件" options={{ "": "尚未判斷", required: "需要，須連實際回執", not_required: "不需要" }} />
      <Text name="filing_basis" label="判斷依據" maxLength={2000} required={false} />
    </details>}
  </>;
}

// Entered only for something that was held. Attendance alone authorizes no contact.
function readActivity(data: FormData): Omit<Activity, "consent_evidence_asset_id"> | undefined {
  const held_at = moment(data, "held_at"), ended_at = moment(data, "ended_at"), attendees = value(data, "attendees");
  const consent_refs = [...new Set(value(data, "consent_refs").split(/\r?\n/).map(line => line.trim()).filter(Boolean))];
  const people = [0, 1, 2].map(index => ["name", "ref", "until"].map(key => value(data, `speaker_${index}_${key}`)));
  if (!together("活動開始與結束時間須一併填寫", held_at, ended_at)) {
    if (attendees || consent_refs.length || value(data, "consent_evidence") || people.flat().some(Boolean)) {
      throw new Incomplete("活動開始與結束時間須填寫");
    }
    return;
  }
  if (!attendees) throw new Incomplete("出席人數須填寫");
  const speakers = people.flatMap(([name = "", qualification_ref = "", until], index) => {
    const message = `講者 ${index + 1} 的姓名與資格識別碼須一併填寫`;
    if (!together(message, name, qualification_ref)) {
      if (until) throw new Incomplete(message);
      return [];
    }
    return [{ name, qualification_ref, qualification_valid_until: until || null }];
  });
  if (!speakers.length) throw new Incomplete("至少須填寫一位講者");
  return { held_at: held_at!, ended_at: ended_at!, attendees: Number(attendees), consent_refs, speakers };
}

function ActivityFields() {
  return <details><summary>活動場次、講者與同意聯絡（活動使用時填寫）</summary>
    <When name="held_at" label="活動開始" /><When name="ended_at" label="活動結束" />
    <label>出席人數<input name="attendees" type="number" min="0" max="1000000000" step="1" /></label>
    {[0, 1, 2].map(index => <fieldset key={index}><legend>講者 {index + 1}</legend>
      <Text name={`speaker_${index}_name`} label="姓名" required={false} />
      <Text name={`speaker_${index}_ref`} label="資格識別碼" required={false} />
      <label>資格有效至<input name={`speaker_${index}_until`} type="date" /></label>
    </fieldset>)}
    <Notes name="consent_refs" label="明確同意聯絡的識別碼（每行一筆，出席不代表同意）" required={false} />
    <Notes name="consent_evidence" label="合成同意證據（有同意者必填）" required={false} />
  </details>;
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
    // The content must be on this page before anyone can approve it.
    const unready = !row.content?.trim() ? "內容未載入，請重新取得檔案。不能只憑標題核准。"
      : !hasPeriod(row) ? "未填有效期，請退回製作者另立新版。"
      : material.claim_gaps?.length ? "仍有宣稱缺少可信來源，只能退回修訂。" : "";
    return <ActionForm commands={commands} label={label} draft={{ action, row }} path={base + "/decisions"} operation="decide_compliance_material"
      complete={withdraw ? `v${row.revision} 內部核准已撤回，已阻擋此版新增使用。` : "已保存法遵決定。"}
      subject={`素材 ${material.id} v${row.revision} ${withdraw ? "撤回內部核准" : "覆核"}`}
      describe={withdraw ? describeWithdrawal : describe}
      reapply={{ fields: ["reason"], allowed: next => next.allowed_actions.includes(action)
        && sameRevision(withdraw ? active(next) : next.versions.at(-1), row) }}
      prepare={async data => {
        const decided = withdraw ? "withdraw" : value(data, "decision");
        const findings = readFindings(data);
        const requirement = value(data, "filing"), basis = value(data, "filing_basis");
        const filing = together("送件判斷與判斷依據須一併填寫", requirement, basis) ? { requirement, basis } : undefined;
        if (decided === "return" && !findings.length) throw new Incomplete("退回須至少指出一項具體問題");
        if (findings.length && decided !== "return") throw new Incomplete("退修問題只能隨退回送出");
        if (filing && decided !== "approve") throw new Incomplete("送件判斷只能隨核准送出");
        const evidence = await api.evidence(`素材 v${row.revision} 覆核`, value(data, "evidence"));
        const body = { ...target(row), decision: decided, reason: value(data, "reason"), evidence_asset_id: evidence.asset_id,
          findings: findings.length ? findings : undefined, filing };
        return { body, verifyResult: (next, actor) => {
          const saved = next.versions[row.revision - 1];
          const record = saved?.decisions.at(-1);
          return !!saved && retainsMaterialRevision(saved, row)
            && (withdraw ? saved.state === "withdrawn" && next.effective_revision === null
              : body.decision === "approve" ? saved.state === "approved" && next.effective_revision === row.revision
                : saved.state === "returned")
            && saved.decisions.length === row.decisions.length + 1 && !!record?.actor_id
            && (!actor || record.actor_id === actor) && record.actor_id !== saved.created_by
            && record.decision === body.decision && record.reason === body.reason && sameEvidence(record.evidence, evidence)
            && record.findings?.length === body.findings?.length && findings.every((item, index) => {
              const saved = record.findings?.[index];
              return saved?.comment === item.comment && saved.location === item.location && saved.category === item.category
                && saved.claim_index === item.claim_index;
            })
            && record.filing?.requirement === body.filing?.requirement && record.filing?.basis === body.filing?.basis;
        } };
    }}>
      {withdraw ? <WithdrawalImpact material={material} row={row} /> :
        <Review row={row} unready={unready} />}
      <Notes name="reason" label={withdraw ? "撤回原因" : "核准依據或退修要求"} />
      <Notes name="evidence" label="合成覆核證據" />
    </ActionForm>;
  }
  return <section className="panel">
    <h3>{latest.title}</h3>
    <p>最新版 v{latest.revision} · {materialState(latest.state)} · {approvalSummary(material)}
      {canCreate && effective && material.approval_period === "in_period" && !allowed("record_compliance_material_use")
        && " · 暫停新增使用，請核對止用案件與適用制度。"}</p>
    {effective && material.approval_period === "expired" && <p role="alert">核准有效期已過，不可用於新發布。請另立新版重新評估，舊核准不會沿用。</p>}
    {effective && material.approval_period === "undeclared" && <p role="alert">原核准未載明有效期間，不能新增使用。請另立新版重審。</p>}
    {effective && (!material.approval_period || (material.approval_period === "in_period" && !hasPeriod(effective))) &&
      <p role="alert">核准期間資料不完整，暫停新增使用。請重新載入。</p>}
    {material.versions.slice().reverse().map((row) => {
      const previous = material.versions[row.revision - 2];
      return <details key={row.revision} open={row.revision === latest.revision || undefined}>
      <summary>v{row.revision} · {materialState(row.state)} · {row.title}</summary>
      <p>{purposes[row.purpose]}／{audiences[row.audience]}／{channels[row.channel]} · {services[row.service_scope]} · 來源 {row.source_ref}</p>
      <p>建立 {row.created_at} · {row.created_by}{row.submitted_at && ` · 送審 ${row.submitted_at}`}{row.effective_at && ` · 生效 ${row.effective_at}`}</p>
      <p>版次 SHA-256 <code>{row.revision_sha256}</code></p>
      <pre>{row.content}</pre><p><Asset evidence={row.content_evidence} /></p>
      <ClaimList row={row} gaps={row === latest ? material.claim_gaps : undefined} />
      {previous && <details>
        <summary>比較前版 v{previous.revision}</summary>
        <p>{previous.title} · {purposes[previous.purpose]}／{audiences[previous.audience]}／{channels[previous.channel]} · {services[previous.service_scope]} · 來源 {previous.source_ref}</p>
        <Changes row={row} previous={previous} />
        <ClaimList row={previous} gaps={undefined} />
      </details>}
      {row.decisions.map((record, index) => <DecisionRecord decision={record} key={index} />)}
    </details>;
    })}
    {allowed("revise_compliance_material") && <details><summary>另立新版本</summary><Draft commands={commands} /></details>}
    {allowed("revise_compliance_material") && latest.state === "draft" && !hasPeriod(latest) &&
      <p role="status">此版未填有效期，不能送審。請另立新版補上有效期間。</p>}
    {allowed("submit_compliance_material") && hasPeriod(latest) && <ActionForm commands={commands} label={`送審 v${latest.revision}`}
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
    {effective && mayRecordUse(material) &&
      <ActionForm commands={commands} label={`記錄 v${effective.revision} 合成使用`} complete={saved => saved.uses.length > material.uses.length ? "已保存使用回執。"
          : "通路實際內容與核准版不符。已保存為止用案件，不計入合格使用。"}
        draft={{ action: "record_compliance_material_use", row: effective }}
        operation="record_compliance_material_use"
        subject={`素材 ${material.id} v${effective.revision} 使用`} describe={describe} path={base + "/uses"}
        reapply={{ fields: ["placement", "cost", "opportunities", "conversions"], allowed: next =>
          mayRecordUse(next) && sameRevision(active(next), effective) }}
        prepare={async data => {
          const placement = value(data, "placement");
          const held = readActivity(data);
          const consent = held && value(data, "consent_evidence") ? await api.evidence("合成同意聯絡", value(data, "consent_evidence")) : null;
          const activity = held && { ...held, consent_evidence_asset_id: consent?.asset_id ?? null };
          const evidence = await api.evidence(`素材使用：${placement}`, value(data, "evidence"));
          const body = { ...target(effective), purpose: effective.purpose, audience: effective.audience, channel: effective.channel,
            placement_ref: placement, evidence_asset_id: evidence.asset_id, cost_twd_cents: Number(value(data, "cost")),
            opportunities: Number(value(data, "opportunities")), conversions: Number(value(data, "conversions")), activity };
          return { body, verifyResult: (next, actor) => {
            const use = next.uses.at(-1);
            // The channel showed something else. The fact is kept in a case below instead.
            if (next.uses.length === material.uses.length) {
              return retainsMaterialRevision(active(next), effective) && next.uses.every((item, index) => item.id === material.uses[index]?.id)
                && !next.allowed_actions.includes("record_compliance_material_use");
            }
            return next.uses.length === material.uses.length + 1 && retainsMaterialRevision(active(next), effective)
              && !!use?.actor_id && (!actor || use.actor_id === actor) && use.mode === "synthetic"
              && sameRevision(use, effective) && use.purpose === body.purpose
              && use.audience === body.audience && use.channel === body.channel && use.source_ref === effective.source_ref
              && use.placement_ref === placement && sameEvidence(use.evidence, evidence) && use.cost_twd_cents === body.cost_twd_cents
              && use.opportunities === body.opportunities && use.conversions === body.conversions
              && sameActivity(use, activity)
              && (consent ? !!use.consent_evidence && sameEvidence(use.consent_evidence, consent) : use.consent_evidence == null);
          } };
      }}>
        <p>{purposes[effective.purpose]}／{audiences[effective.audience]}／{channels[effective.channel]} · {effective.source_ref}</p>
        <Text name="placement" label="使用位置／活動場次識別碼" />
        <Notes name="evidence" label="合成發布／現場證據" />
        <label>成本（新臺幣分）<input name="cost" type="number" min="0" max="1000000000" step="1" required /></label>
        <label>有效機會數<input name="opportunities" type="number" min="0" max="1000000000" step="1" required /></label>
        <label>轉換數<input name="conversions" type="number" min="0" max="1000000000" step="1" required /></label>
        {(effective.channel === "event" || effective.purpose === "event") && <ActivityFields />}
      </ActionForm>}
    <h4>歷史使用、來源與成本（全部版本）</h4>
    {material.versions.filter(row => row.state === "withdrawn").map(row =>
      <p key={row.revision}>v{row.revision} 內部核准已撤回。各通路是否停止，以「實際使用、活動證據與撤回」的逐通路結果為準。</p>)}
    {material.metrics_by_source.length === 0 && <p>目前沒有可計入統計的使用。實際曝光與止用案件請查閱「實際使用與撤回」。</p>}
    <SourceMetrics rows={material.metrics_by_source} />
    {material.uses.slice().reverse().map((use) => <details key={use.id}>
      <summary>v{use.revision} · {use.placement_ref} · {use.used_at}</summary>
      <p>版次 <code>{use.revision_sha256}</code> · 轉換 {use.conversions}／{use.opportunities}</p>
      <UseEvidence use={use} />
      {use.policy_versions.map((row) => <p key={row.document}>{documents[row.document]} v{row.revision} · <code>{row.revision_sha256}</code></p>)}
    </details>)}
  </section>;
}

function Selected({ api, id, canCreate, usageFirst, refresh, restrict }: {
  api: ComplianceApi; id: string; canCreate: boolean; usageFirst: boolean; refresh: () => void; restrict: () => void;
}) {
  const { commands, current, panel, reload } = useCommands<Material>(api, `/materials/${id}`, {
    onSaved: refresh, onDenied: restrict,
  });
  // Keep both editors mounted when the operator changes views on the same material.
  const detail = <Fragment key="material">
    {panel}{current && <MaterialDetail key={current.version} commands={commands} material={current} canCreate={canCreate} />}
  </Fragment>;
  const usage = <Usage key="usage" api={api} focused={usageFirst} material={{ id, version: current?.version }} restrict={restrict} changed={() => {
    refresh();
    // A material command still in flight settles against this new version by itself.
    if (commands.attempt?.kind !== "pending") reload();
  }} />;
  return usageFirst ? [usage, detail] : [detail, usage];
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
    state: string; effective_revision?: Summary["effective_revision"]; approval_period?: string | null;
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

const filters = { all: "全部", draft: "草稿", submitted: "待審", returned: "退修", approved: "核准", expired: "到期", withdrawn: "撤回" };
// A material can have a newer draft while an approved version is still in use, so it can be in both views.
const inView = (row: QueueView["items"][number], view: string) => {
  if (view === "approved") return !!row.effective_revision && row.approval_period !== "expired";
  if (view === "expired") return !!row.effective_revision && row.approval_period === "expired";
  return view === "all" || row.state === view;
};

function queueApproval(row: QueueView["items"][number]) {
  if (!row.effective_revision) return "";
  const status = row.approval_period && Object.hasOwn(periods, row.approval_period)
    ? periods[row.approval_period as keyof typeof periods] : "有效期待核對";
  return ` · 核准 v${row.effective_revision} · ${status}`;
}

export function Materials({ api, canCreate, usageFirst }: { api: ComplianceApi; canCreate: boolean; usageFirst: boolean }) {
  const [queue, setQueue] = useState<QueueView>();
  const nextCursor = queue?.next_cursor;
  const [selected, setSelected] = useState<string>();
  const [cursor, setCursor] = useState<string | null>(null);
  const [filter, setFilter] = useState("all");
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
      <h3>{usageFirst ? "通路與活動查詢" : "素材與使用證據"}</h3>
      {usageFirst && !selected && <p>選取素材以核對通路、活動及撤回結果。</p>}
      <button type="button" onClick={reload}>重新載入</button>
      {canCreate && queue && <CreateMaterial api={api} restrict={restrict}
        saved={next => { if (select(next.id)) setReloadId(n => n + 1); refresh(); }} />}
      {error ? <p role="alert">{error}</p> : !queue ? <p role="status">載入素材中…</p> :
        queue.items.length === 0 ? <p>尚無素材。</p> : <>
          <label>本頁素材狀態<select value={filter} onChange={event => setFilter(event.target.value)}>
            {Object.entries(filters).map(([key, name]) => <option key={key} value={key}>
              {name}（{queue.items.filter(row => inView(row, key)).length}）</option>)}</select></label>
          {!queue.items.some(row => inView(row, filter)) && <p role="status">本頁沒有此狀態的素材。{" "}
            <button type="button" onClick={() => setFilter("all")}>清除篩選</button></p>}
          <ul>{queue.items.filter(row => inView(row, filter)).map((row) => <li key={row.id}>
            <button type="button" aria-pressed={selected === row.id} onClick={() => select(row.id)}>
              {row.title} · v{row.latest_revision} · {knownState(row.state) ? materialState(row.state) : "未知狀態"}
              {queueApproval(row)}
            </button>
          </li>)}</ul>
        </>}
      {cursor && <button type="button" onClick={() => { setQueue(undefined); setError(""); setCursor(null); }}>回第一頁</button>}
      {nextCursor && <button type="button" onClick={() => { setQueue(undefined); setError(""); setCursor(nextCursor); }}>下一頁</button>}
    </section>
    {selected && <Selected key={`${selected}:${reloadId}`} api={api} id={selected}
      canCreate={canCreate} usageFirst={usageFirst} refresh={refresh} restrict={restrict} />}
  </>;
}
