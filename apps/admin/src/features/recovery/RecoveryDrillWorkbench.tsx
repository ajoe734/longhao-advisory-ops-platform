import { useCallback, useLayoutEffect, useRef, useState } from "react";
import { ActionBar, StatePanel, confirmImpact } from "../../shell/states";
import { RecoveryProblem } from "./api";
import {
  checks, command, getBoard, planChanges, returnReasons, sendDrill, stages, targetResults,
  type Action, type Attempt, type Board, type Command, type Drill, type Input,
} from "./drill-api";
import { duration, time, useRecoveryData } from "./view";

const labels: Record<Action, string> = {
  request: "送核隔離復原演練", approve: "核定隔離演練", return: "退回補正", run: "執行核准演練", verify: "確認驗證結果",
};
const impacts: Record<Action, string> = {
  request: "以所選備份批次提出演練，須由另一人核定。", approve: "允許在隔離環境還原此批次。不對客戶送件、付款或通知。",
  return: "退回申請人更換復原點或補件，本次申請保留。", run: "只在隔離環境還原及核對，不連接外部供應商。",
  verify: "記錄獨立驗證結論。不通過時保留原結果並回到重新申請。",
};

function explain(error: unknown) {
  if (!(error instanceof RecoveryProblem)) return "無法核對演練內容或回執，請重新載入。";
  if (error.message === "DRILL_INDEPENDENT_APPROVAL_REQUIRED") return "申請人不得核定自己的演練。";
  if (error.message === "DRILL_INDEPENDENT_VERIFICATION_REQUIRED") return "申請、核定及執行人員不得驗證本次演練。";
  if (error.status === 401) return "登入已失效，請重新登入。";
  if (error.status === 403) return "此身分無權執行演練操作。";
  if (error.status === 412) return "演練版本、批次或目標已變更，請重新核對後再操作。";
  if (error.status === 409) return "演練狀態或結果證據不符，請重新核對。";
  return "演練服務暫時無法使用。";
}

// Unresolved commands survive a mode change within one identity. App makes a new fetcher per identity.
const sessions = new WeakMap<typeof fetch, Map<string, Command>>();
function pendingFor(fetcher: typeof fetch) {
  let pending = sessions.get(fetcher);
  if (!pending) sessions.set(fetcher, pending = new Map());
  return pending;
}

export function RecoveryDrillWorkbench({ fetcher, onBack }: { fetcher: typeof fetch; onBack: () => void }) {
  const pending = pendingFor(fetcher);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState("");
  const [point, setPoint] = useState("");
  const [reason, setReason] = useState<keyof typeof returnReasons | "">("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [problem, setProblem] = useState<Error>();
  const active = useRef<AbortController | null>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const load = useCallback((signal: AbortSignal) => getBoard(fetcher, signal), [fetcher, revision]);
  const data = useRecoveryData(load);
  const board = data.kind === "ready" ? data.value : null;
  const drill = board?.items.find(item => item.drill_id === selected);
  const waiting = [...pending.values()][0];

  useLayoutEffect(() => {
    title.current?.focus();
    return () => active.current?.abort();
  }, []);

  function reload() {
    setProblem(undefined);
    setRevision(value => value + 1);
  }

  async function send(input?: Input) {
    if (active.current || !board || (!input && !waiting) || (input && waiting)) return;
    let original = waiting;
    if (input) {
      const target = input.action === "request" ? board.points.find(row => row.point_id === input.point_id) : drill?.attempts.at(-1)?.point;
      if (!target || !confirmImpact({
        subject: [labels[input.action], drill?.drill_id ?? "新演練", target.label, target.batch_sha256].join(" · "),
        version: drill?.version ?? 0, amount: "不適用", effective: "本次演練", consequence: impacts[input.action],
      })) return;
      original = command(drill?.drill_id ?? crypto.randomUUID(), drill?.version ?? 0, input);
      pending.set(original.id, original);
    }
    if (!original) return;
    const { signal } = active.current = new AbortController();
    setBusy(true);
    setMessage("");
    setProblem(undefined);
    title.current?.focus();
    try {
      const receipt = await sendDrill(fetcher, original, signal);
      if (signal.aborted) return;
      pending.delete(original.id);
      setSelected(original.id);
      setReason("");
      setMessage("已記錄" + labels[original.action] + "，目前 " + stages[receipt.status] + "。");
      setRevision(value => value + 1);
    } catch (error) {
      if (signal.aborted) return;
      // Only an explicit refusal proves the command was not recorded.
      if (error instanceof RecoveryProblem && error.status < 500) {
        pending.delete(original.id);
        setRevision(value => value + 1);
      }
      setProblem(error instanceof Error ? error : new Error());
    } finally {
      if (!signal.aborted) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  const reference = problem instanceof RecoveryProblem && problem.correlation || "未提供";
  const failure = data.kind === "error" ? data.error : null;
  return <section className="workbench" aria-labelledby="drill-title">
    <header className="recovery-detail-title">
      <h2 id="drill-title" ref={title} tabIndex={-1}>S21.2 備份與復原演練</h2>
      <button type="button" onClick={onBack}>返回恢復清單</button>
    </header>
    <p>備份成功不等於可還原。本頁只使用合成資料，隔離演練不對外送件、付款或通知。</p>
    {data.kind === "loading" && <StatePanel kind="loading" title="載入備份批次與演練" />}
    {!!failure && (failure instanceof RecoveryProblem && [401, 403].includes(failure.status)
      ? <StatePanel kind="denied" title={explain(failure)} reference={failure.correlation ?? "未提供"} />
      : <StatePanel kind="failed" title={explain(failure)} reference="未提供" retry={reload} />)}
    {message && <p role="status">{message}</p>}
    {problem && !waiting && (problem instanceof RecoveryProblem && problem.status === 403
      ? <StatePanel kind="denied" title={explain(problem)} reference={reference} />
      : <StatePanel kind="failed" title={explain(problem)} reference={reference} retry={reload} />)}
    {waiting && (busy ? <StatePanel kind="pending" {...describe(waiting)} next="等待操作回執" />
      : <><StatePanel kind="unknown" {...describe(waiting)} query={reload}
          guidance="以原鍵核對時，已完成的還原不會再跑一次。" />
        <button type="button" onClick={() => void send()}>以原鍵核對操作回執</button></>)}
    {board && <div className="work-layout">
      <div className="panel work-items">
        <Points board={board} point={point} setPoint={setPoint} />
        {board.allowed_actions.includes("request") && !drill && <button type="button" disabled={busy || !!waiting || !point}
          onClick={() => void send({ action: "request", point_id: point })}>{labels.request}</button>}
        {drill && <button type="button" disabled={busy} onClick={() => setSelected("")}>另提新演練</button>}
        <h3>演練紀錄（{board.items.length} 件）</h3>
        {!board.items.length && <p role="status">尚無演練。備份批次未經還原驗證，不列為可恢復。</p>}
        {board.items.map(item => <button type="button" className="recovery-link" key={item.drill_id} disabled={busy}
          aria-current={item.drill_id === selected || undefined} onClick={() => setSelected(item.drill_id)}>
          {stages[item.status]} · 第 {item.attempts.length} 次<small>{item.attempts.at(-1)!.point.label}</small><small>{item.drill_id}</small>
        </button>)}
      </div>
      {drill && <Detail drill={drill} busy={busy || !!waiting} point={point} reason={reason} setReason={setReason} send={send} />}
    </div>}
  </section>;
}

function describe(original: Command) {
  return { request: [original.id, "v" + original.version, labels[original.action], original.key].join(" · "),
    owner: "目前登入者", sent: time(original.sent), last: "待核對" };
}

function Points({ board, point, setPoint }: { board: Board; point: string; setPoint: (value: string) => void }) {
  return <fieldset>
    <legend>備份批次與復原點</legend>
    {!board.points.length && <p role="status">沒有可用的備份批次。</p>}
    {board.points.map(row => <label key={row.point_id} style={{ display: "block" }}>
      <input type="radio" name="drill-point" value={row.point_id} checked={point === row.point_id}
        onChange={() => setPoint(row.point_id)} /> {row.label}
      <small style={{ display: "block" }}>{time(row.taken_at)} · {row.datasets.join("、")}</small>
      <small style={{ display: "block" }}>批次雜湊 {row.batch_sha256}</small>
    </label>)}
    <p>還原目標 {board.targets ? `${board.targets.policy_version} · 恢復 ${duration(board.targets.recovery_time_seconds)} · 損失窗口 ${duration(board.targets.recovery_point_seconds)}`
      : "未核定（OPS-01）。只顯示實測值，不判定達標。"}</p>
  </fieldset>;
}

function Detail({ drill, busy, point, reason, setReason, send }: {
  drill: Drill; busy: boolean; point: string; reason: keyof typeof returnReasons | "";
  setReason: (value: keyof typeof returnReasons | "") => void; send: (input: Input) => Promise<void>;
}) {
  const last = drill.attempts.at(-1)!;
  const target = { attempt: last.attempt, digest: last.digest };
  const can = (action: Action) => !busy && drill.allowed_actions.includes(action);
  const primary = can("run") ? { label: labels.run, run: () => void send({ action: "run" }) }
    : can("approve") ? { label: labels.approve, run: () => void send({ action: "approve", ...target }) }
    : can("verify") ? { label: "驗證通過", run: () => void send({ action: "verify", accepted: true }) }
    : can("request") && point ? { label: labels.request, run: () => void send({ action: "request", point_id: point }) } : undefined;
  return <div className="work-detail">
    <article className="work-item" aria-labelledby="drill-detail">
      <h3 id="drill-detail" role="status">{stages[drill.status]} · v{drill.version}</h3>
      {drill.plan_change && <StatePanel kind="returned" issue={`${planChanges[drill.plan_change]}，不能依原內容${drill.status === "approved" ? "執行" : "核定"}`}
        owner={drill.status === "approved" ? "申請維運人員或核定人員" : "核定人員"} method={drill.status === "approved" ? "選擇復原點重新送核，或由核定人員退回" : "退回申請人"}
        release="依目前批次與目標重新核定" reviewPoint="隔離演練核定" />}
      {drill.status === "returned" && last.returned && <StatePanel kind="returned" issue={returnReasons[last.returned.reason]}
        owner="申請維運人員" method="補件或改選其他復原點" release="重新送核" reviewPoint="隔離演練核定" />}
      {drill.status === "failed" && <StatePanel kind="returned" issue="還原核對或獨立驗證未通過" owner="維運人員"
        method="修補備份策略，或改選其他核定復原點" release="重新核定並重驗失敗項目" reviewPoint="隔離演練核定" />}
      {[...drill.attempts].reverse().map(row => <AttemptDetail key={row.attempt} row={row} latest={row === last} />)}
    </article>
    <aside className="panel work-items">
      <h3>核准、執行與驗證</h3>
      <p>案號 {drill.drill_id}</p>
      <p>申請 {last.requested_by}</p>
      <p>核定 {last.approval?.actor_id ?? "尚未核定"}</p>
      <p>執行 {last.run_by ?? "尚未執行"}</p>
      <p>驗證 {last.verification?.actor_id ?? "尚未驗證"}</p>
      <p>核定人不得為申請人，驗證人不得為申請、核定或執行人。</p>
      {can("return") && <form onSubmit={event => { event.preventDefault(); if (reason) void send({ action: "return", ...target, reason }); }}>
        <label>退回原因
          <select required value={reason} onChange={event => setReason(event.target.value as keyof typeof returnReasons | "")}>
            <option value="">選擇原因</option>
            {Object.entries(returnReasons).filter(([code]) => code !== "plan_changed" || drill.plan_change).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <button type="submit" disabled={!reason}>{labels.return}</button>
      </form>}
      {can("verify") && <button type="button" onClick={() => void send({ action: "verify", accepted: false })}>驗證不通過</button>}
      {can("request") && !point && <p>請先在左側選擇要重驗的復原點。</p>}
    </aside>
    <ActionBar primary={primary} condition={busy ? "原操作尚待核對。" : "目前沒有此身分可執行的操作。"} />
  </div>;
}

function AttemptDetail({ row, latest }: { row: Attempt; latest: boolean }) {
  const { report } = row;
  const content = <>
    <p>{row.point.label} · 復原點 {time(row.point.taken_at)}</p>
    <p>申請 {time(row.requested_at)}{row.approval && ` · 核定 ${time(row.approval.at)} ${row.approval.actor_id}`}{row.returned && " · 退回 " + returnReasons[row.returned.reason]}</p>
    {!report ? <p>尚無還原結果。</p> : <>
      <dl>
        <div><dt>實測恢復時間</dt><dd>{report.recovery_ms} 毫秒</dd></div>
        <div><dt>資料損失窗口</dt><dd>{duration(report.loss_window_seconds)}</dd></div>
        <div><dt>與目標比較</dt><dd>{targetResults[row.target_result]}</dd></div>
        <div><dt>新增外部動作</dt><dd>{report.external_effects} 筆</dd></div>
      </dl>
      <p>{report.blocked_actions} 筆未決送件或退款維持封鎖，須先向原供應商查結果，不得重播。</p>
      <table className="data" aria-label={"第 " + row.attempt + " 次核對清單"}>
        <thead><tr><th scope="col">核對項目</th><th scope="col">結果</th><th scope="col">備份時／還原後</th></tr></thead>
        <tbody>{report.checks.map(item => <tr key={item.code}>
          <th scope="row">{checks[item.code] ?? item.code}</th><td>{item.passed ? "相符" : "不符"}</td>
          <td style={{ overflowWrap: "anywhere" }}>{item.passed ? item.actual : `${item.expected} ／ ${item.actual}`}</td>
        </tr>)}</tbody>
      </table>
    </>}
  </>;
  return latest ? <section><h4>第 {row.attempt} 次</h4>{content}</section>
    : <details><summary>第 {row.attempt} 次（保留原結果）</summary>{content}</details>;
}
