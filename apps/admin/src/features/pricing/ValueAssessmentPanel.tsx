import { Fragment, useEffect, useEffectEvent, useState } from "react";
import { StatePanel } from "../../shell/states";
import { assessmentView } from "./assessmentView";

type Scope = { caseId: string; identityScope: string; revision: string };
type Reply = { kind: "restricted" | "denied" | "failed" | "unknown" }
  | ({ kind: "authorized"; result: unknown; sourceVersion: string | null; savedChoice?: string; savedVersion?: number } & Scope);

// identityScope binds tenant, principal and session. Rotate revision on access or snapshot change.
export type AssessmentHost = Scope & {
  allowed: boolean;
  save?: (scope: Scope, choice: "trial" | "proposal" | "original", key: string) => Promise<number>;
  read: (scope: Scope, signal: AbortSignal) => Promise<Reply>;
};

type View = ReturnType<typeof assessmentView>;
type State = "restricted" | "loading" | "failed" | "unknown" | "denied" | { view: View; version: string; savedChoice?: string; savedVersion?: number };

function Scenario({ title, data }: { title: string; data: View["original"] }) {
  const amount = (value: string | null) => value === null ? "未知" : value + " " + data.currency;
  return <section className="panel" aria-label={title}>
    <h3>{title}</h3>
    <dl>
      <dt>服務期間</dt><dd>{data.start} 至 {data.end}（不含迄日）</dd>
      <dt>幣別</dt><dd>{data.currency}</dd>
      <dt>固定費</dt><dd>{amount(data.fee)}</dd>
      <dt>留存機率</dt><dd>{data.retention ?? "未知"}</dd>
      <dt>假設版本</dt><dd>{data.version}</dd>
      <dt>分攤依據</dt><dd>{data.basis ?? "未知"}</dd>
      {data.lines.map(line => <Fragment key={line.ref}>
        <dt>{line.kind}（{line.ref}）</dt><dd>{amount(line.amount)}</dd>
      </Fragment>)}
      <dt>預期貢獻</dt><dd>{amount(data.contribution)}</dd>
    </dl>
    <p>資料完整度：{data.missing.length ? "缺少 " + data.missing.join("、")
      : data.contribution === null ? "未知" : "試算輸入完整"}</p>
  </section>;
}

function Details({ view, version }: { view: View; version: string }) {
  return <section className="panel" aria-label="內部價值評估" style={{ overflowWrap: "anywhere" }}>
    <h2>內部價值評估</h2>
    <p>政策版本 {view.policy} · 政策尚未核定，僅供內部試算</p>
    <p>資料來源：{view.source} · {view.quality} · {view.usage}</p>
    <p>來源時點：{view.at ?? "未知"} · 來源版本：{version}</p>
    <p>客戶實際投資結果：未知。不可用投資池或模型績效代替。</p>
    <p role="status">預期貢獻差額（提案減原方案）：
      {view.delta === null ? "未知" : view.delta + " " + view.original.currency}
      {view.declining && " · 預期效益下降"}</p>
    <Scenario title="原方案" data={view.original} />
    <Scenario title="提案" data={view.proposal} />
  </section>;
}

const denied = <StatePanel kind="denied" reference="S13.2" />;

function Request({ caseId, identityScope, revision, read, save }: AssessmentHost) {
  const [state, setState] = useState<State>("loading");
  const [attempt, retry] = useState(0);
  const readCurrent = useEffectEvent(read);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setState("loading");
    async function load(): Promise<State> {
      const response = await readCurrent({ caseId, identityScope, revision }, signal);
      if (response.kind === "restricted") return "restricted";
      if (response.kind === "failed" || response.kind === "unknown") return response.kind;
      if (response.kind !== "authorized" || response.caseId !== caseId
        || response.identityScope !== identityScope || response.revision !== revision) return "denied";
      if (response.result == null) return "unknown";
      return { view: assessmentView(response.result), savedChoice: response.savedChoice, savedVersion: response.savedVersion, version: response.sourceVersion?.trim() || "未知" };
    }
    void load().then(result => { if (!signal.aborted) setState(result); },
      () => { if (!signal.aborted) setState("failed"); });
    return () => controller.abort();
  }, [caseId, identityScope, revision, attempt]);
  if (state === "restricted") return <p role="status">此資料用途受限，無法顯示試算。</p>;
  if (state === "denied") return denied;
  if (state === "loading") return <StatePanel kind="loading" title="內部價值評估" />;
  if (state === "unknown") return <p role="status">內部價值評估來源未知，無可用試算。</p>;
  if (state === "failed") return <StatePanel kind="failed" reference="S13.2"
    title="內部價值評估載入失敗" retry={() => retry(n => n + 1)} />;
  return <><Details {...state} />
    {state.savedChoice && <p>已保存版本 {state.savedVersion} · {state.savedChoice}</p>}
    {save && <SaveTrial save={save} scope={{caseId, identityScope, revision}} />}
    {save && <button type="button" onClick={() => retry(n => n + 1)}>重查評估原件</button>}
  </>;
}

function SaveTrial({ save, scope }: { save: NonNullable<AssessmentHost["save"]>; scope: Scope }) {
  const [choice, select] = useState<"trial" | "proposal" | "original">("trial");
  const [message, report] = useState("");
  const [key] = useState(() => crypto.randomUUID());
  async function submit() {
    report("保存中");
    try {
      const version = await save(scope, choice, key);
      report("已保存內部試算 · 版本 " + version);
    } catch {
      report("無法確認保存結果，請查原件與版本。");
    }
  }
  return <section className="panel"><fieldset disabled={!!message}>
    <legend>保存本次假設與選擇</legend>
    {(["trial", "original", "proposal"] as const).map(item =>
      <label key={item}><input type="radio" checked={item === choice} onChange={() => select(item)} />
        {{trial:"僅試算", original:"保留原方案", proposal:"提案"}[item]}</label>)}
    <button type="button" onClick={submit}>保存試算</button>
  </fieldset><p role="status">{message}</p></section>;
}

export function ValueAssessmentPanel(host: AssessmentHost) {
  const scope = [host.caseId, host.identityScope, host.revision];
  if (host.allowed !== true || !scope.every(value => value?.trim())) return denied;
  return <Request key={JSON.stringify(scope)} {...host} />;
}
