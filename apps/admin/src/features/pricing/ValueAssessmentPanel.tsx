import { Fragment, useEffect, useEffectEvent, useId, useRef, useState } from "react";
import { StatePanel } from "../../shell/states";
import { assessmentView } from "./assessmentView";

type Scope = { caseId: string; identityScope: string; revision: string };
type Reply = { kind: "restricted" | "denied" | "failed" | "unknown" }
  | ({ kind: "authorized"; result: unknown; sourceVersion: string | null; savedChoice?: string; savedVersion?: number } & Scope);

// identityScope binds tenant, principal and session. Rotate revision on access or snapshot change.
export type AssessmentHost = Scope & {
  allowed: boolean;
  // The fixed terms on file. They are never derived from this trial.
  offers?: readonly { label: string; amount: string; currency: string; start: string; end: string }[];
  save?: (scope: Scope, choice: "trial" | "proposal" | "original", key: string, version: number) => Promise<number>;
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

const plain = (amount: string) => amount.includes(".") ? amount.replace(/0+$/, "").replace(/\.$/, "") : amount;

/** Two different numbers side by side need a sentence saying which one can be offered. */
function Relation({ trial, offers }: { trial: View["original"]; offers: NonNullable<AssessmentHost["offers"]> }) {
  return <section className="panel" aria-label="試算與報價版本">
    <h3>試算與報價版本</h3>
    <p>試算提案 {trial.fee ?? "未知"} {trial.currency} · {trial.start} 至 {trial.end}，只供內部比較，不會改變報價。</p>
    {offers.map(offer => <p key={offer.label}>{offer.label} {offer.amount} {offer.currency} · {offer.start} 至 {offer.end} ·{" "}
      {trial.fee !== null && plain(trial.fee) === plain(offer.amount) && trial.currency === offer.currency
        && trial.start === offer.start && trial.end === offer.end ? "與試算提案一致"
        : "與試算提案不同，這份試算不能當作此版本的評估依據"}</p>)}
  </section>;
}

function Details({ view, version }: { view: View; version: string }) {
  return <section className="panel" aria-label="內部價值評估" style={{ overflowWrap: "anywhere" }}>
    <h2>內部價值評估</h2>
    <p>評估假設版本 {view.policy} · 評估政策尚未核定，僅供內部試算</p>
    <p>資料來源：{view.source} · {view.quality} · {view.usage}</p>
    <p>來源時點：{view.at ?? "未知"} · 來源版本：{version}</p>
    <p>客戶實際投資結果：未知。不可用投資池或模型績效代替。</p>
    <p role="status">預期貢獻差額（提案減原方案）：
      {view.delta === null ? "未知" : view.delta + " " + view.original.currency}
      {view.declining && " · 預期效益下降"}</p>
    {view.declining && <p className="notice">提高費用後的留存風險超過收益。請比較原價與其他核定方案，主管核決時仍須附具體理由。</p>}
    <Scenario title="原方案" data={view.original} />
    <Scenario title="提案" data={view.proposal} />
  </section>;
}

const denied = <StatePanel kind="denied" reference="S13.2" />;

function Request({ caseId, identityScope, revision, offers, read, save }: AssessmentHost) {
  const [state, setState] = useState<State>("loading");
  const [attempt, retry] = useState(0);
  const submitting = useRef(false);
  const [receipt, report] = useState<{version: number; key: string; message: string}>();
  const [choice, select] = useState<"trial" | "proposal" | "original">("trial");
  const group = useId();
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
  if (state === "unknown") return <><p role="status">內部價值評估來源未知，無可用試算。</p>
    <p>請依客戶主動需求與既有核定方案評估，不推估獲利。</p></>;
  if (state === "failed") return <StatePanel kind="failed" reference="S13.2"
    title="內部價值評估載入失敗" retry={() => retry(n => n + 1)} />;
  const version = state.savedVersion;
  const locked = receipt && version !== undefined && version <= receipt.version;
  async function submit() {
    if (!save || version === undefined || locked || submitting.current) return;
    submitting.current = true;
    const key = crypto.randomUUID();
    report({key, version, message: "保存中"});
    try {
      const result = await save({caseId, identityScope, revision}, choice, key, version);
      report({key, version, message: "已保存內部試算 · 版本 " + result});
    } catch (error) {
      const status = (error as {status?: number} | null)?.status;
      if (status === 401 || status === 403 || status === 404) setState("denied");
      else report({key, version, message: status === 412 ? "版本已更新，請重查並比較原件。"
        : status === 409 ? "保存條件衝突，請核對原件。"
        : "無法確認保存結果，請查原件與版本，勿重送。"});
    } finally {
      submitting.current = false;
    }
  }
  return <><Details {...state} />
    {!!offers?.length && <Relation trial={state.view.proposal} offers={offers} />}
    {!!version && !state.savedChoice && <p className="notice" role="status">客戶需求或來源已變，
      已保存的版本 {version} 不適用於目前資料。舊快照保留，請更新需求後重新評估並送新版本。</p>}
    {state.savedChoice && <p>已保存版本 {version} · {state.savedChoice}</p>}
    {save && version !== undefined && <>
      <section className="panel"><fieldset disabled={!!locked}>
        <legend>保存本次假設與選擇</legend>
        {(["trial", "original", "proposal"] as const).map(item =>
          <label key={item}><input type="radio" name={group} checked={item === choice} onChange={() => select(item)} />
            {{trial:"僅試算", original:"保留原方案", proposal:"提案"}[item]}</label>)}
        <button type="button" onClick={submit}>保存試算</button>
      </fieldset>{locked && <p role="status">{receipt.message}</p>}</section>
      <button type="button" disabled={receipt?.message === "保存中"}
        onClick={() => retry(n => n + 1)}>重查評估原件</button>
    </>}
  </>;
}

export function ValueAssessmentPanel(host: AssessmentHost) {
  const scope = [host.caseId, host.identityScope, host.revision];
  if (host.allowed !== true || !scope.every(value => value?.trim())) return denied;
  return <Request key={JSON.stringify(scope)} {...host} />;
}
