import { useEffect, useMemo, useRef, useState } from "react";
import { ActionError, describe, type ScreenProps } from "../../screens/common";
import { attachSyntheticEvidence, idempotencyKey, navigate, routeParam, useViewState } from "../../shell/runtime";
import { AmlCaseDetail, AmlCaseList } from "./AmlWorkbench";
import { CheckStatusPanel } from "./CheckStatusPanel";
import { FetchM04Api, M04ApiError } from "./api";
import type { AmlCase, AmlCaseInvestigation, InvestigationAction, Page, ReviewAction, ViewState } from "./types";
import { failedState } from "./viewState";
import "./styles.css";

export function AmlQueueScreen({ fetcher, identity }: ScreenProps) {
  const api = useMemo(() => new FetchM04Api("/api/v1", fetcher), [fetcher]);
  const roles = identity?.roles ?? [];
  const restricted = roles.includes("aml_officer") || roles.includes("aml_supervisor")
    || (roles.includes("internal_auditor") && !roles.includes("platform_admin"));
  return restricted ? <RestrictedQueue api={api} /> : <CheckStatusPanel api={api} />;
}

function RestrictedQueue({ api }: { api: FetchM04Api }) {
  const [reference, setReference] = useState("");
  const [query, setQuery] = useState<{ reference?: string; cursor?: string; asOf?: string }>({});
  const [state, setState] = useState<ViewState<Page<AmlCase>>>({ kind: "loading" });
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    let active = true;
    setState({ kind: "loading" });
    api.listCases({ ...query, limit: 25 }).then((page) => {
      if (active) setState(page.items.length ? { kind: "ready", value: page }
        : { kind: "empty", message: "目前沒有符合條件的受限案件。" });
    }).catch((failure: unknown) => { if (active) setState(failedState(failure)); });
    return () => { active = false; };
  }, [api, query]);

  const page = state.kind === "ready" ? state.value : null;
  const renderSearch = state.kind !== "denied";
  return <section className="m04-stack">
    <h2 ref={heading} tabIndex={-1}>AML/CFT 受限工作區</h2>
    {renderSearch && <form className="lookup" onSubmit={(event) => {
      event.preventDefault();
      heading.current?.focus();
      setQuery({ reference: reference.trim() || undefined });
    }}>
      <label>案件、申請或原付款 ID<input value={reference} onChange={(event) => setReference(event.target.value)} /></label>
      <button type="submit">搜尋受限案件</button>
      <button type="button" onClick={() => { setReference(""); setQuery({}); }}>清除搜尋</button>
    </form>}
    <AmlCaseList state={state} onSelect={(id) => navigate(`/aml/cases/${id}`)} onReload={() => setQuery({ ...query })} />
    {page?.next_cursor && <button onClick={() => setQuery({
      reference: query.reference, cursor: page.next_cursor ?? undefined, asOf: page.as_of,
    })}>下一頁</button>}
  </section>;
}

type CaseCommand = {
  readonly original: AmlCaseInvestigation;
  readonly send: () => Promise<unknown>;
};

export function AmlCaseScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM04Api("/api/v1", fetcher), [fetcher]);
  const retry = useRef<CaseCommand | null>(null);
  const [pending, setPending] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [state, reload, setState] = useViewState<ViewState<AmlCaseInvestigation>>(
    () => id ? api.getCase(id).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => failedState<AmlCaseInvestigation>(failure))
      : Promise.resolve({ kind: "empty", message: "請由工作佇列選擇一筆案件。" }),
    { kind: "loading" }, [api, id],
  );
  const refresh = () => {
    retry.current = null;
    setUncertain(false);
    setError(null);
    reload();
  };
  // GET exposes case history without a command identifier. Even an identical
  // action and evidence can belong to another request. Only POST has a receipt.
  const queryOriginal = async () => {
    if (!id || pending || !retry.current) return;
    setPending(true);
    setError(null);
    try {
      const { value } = await api.getCase(id);
      setState({ kind: "ready", value });
      setError("原請求結果仍未確認。可沿用原請求重送，或稍後再查。");
    } catch (failure) {
      const reason = failedState<AmlCaseInvestigation>(failure);
      if (reason.kind === "denied") {
        setState(reason);
        retry.current = null;
        setUncertain(false);
      } else {
        setError("重讀案件失敗，原請求仍待查。可沿用原請求重送，或稍後再查。");
      }
    } finally {
      setPending(false);
    }
  };
  const submit = async (command: CaseCommand) => {
    if (!id || pending || state.kind !== "ready") return;
    retry.current = command;
    setPending(true);
    setError(null);
    setMessage("");
    try {
      await command.send();
      setMessage("作業已記錄。");
      refresh();
    } catch (failure) {
      const reason = failedState(failure, command.original);
      if (reason.kind === "conflict" || reason.kind === "denied") {
        setState(reason);
        retry.current = null;
        setUncertain(false);
      } else if (uncertain || !(failure instanceof M04ApiError) || failure.problem.retryable || failure.problem.status >= 500) {
        setUncertain(true);
        setError("結果尚未確認。可沿用原請求重送，或查原案件核對處理紀錄。");
      } else {
        retry.current = null;
        setUncertain(false);
        setError(describe(failure));
      }
    } finally {
      setPending(false);
    }
  };
  const act = async (scope: "investigation" | "review", kind: InvestigationAction | ReviewAction, reason: string) => {
    if (!id || pending || state.kind !== "ready" || retry.current) return;
    const original = state.value;
    const etag = `"${original.version}"`;
    const key = idempotencyKey("aml_case");
    setPending(true);
    setMessage("");
    setError(null);
    let evidence: string;
    try {
      evidence = await attachSyntheticEvidence(fetcher, "AML 合成作業證據", "aml_restricted");
    } catch (failure) {
      setPending(false);
      if (failure instanceof Error && /^EVIDENCE_UPLOAD_FAILED_(401|403|404)$/.test(failure.message)) {
        setState({ kind: "denied" });
        return;
      }
      setError("證據上傳失敗，尚未送出案件作業。請重試。");
      return;
    }
    if (scope === "investigation") {
      const body = { action: kind, reason_code: reason, restricted_note_asset_id: evidence };
      await submit({ original, send: () => api.addCaseAction(id, etag, body, key) });
    } else {
      const body = {
        decision: kind, risk_level: kind === "deny" ? "high" : original.risk_level,
        reason_code: reason, restricted_evidence_ids: [evidence],
      };
      await submit({ original, send: () => api.decideCase(id, etag, body, key) });
    }
  };
  return <div className="m04-stack">
    <a href="#/aml/cases">返回工作佇列</a>
    {message && <p role="status">{message}</p>}
    <ActionError error={error} />
    {uncertain && <div className="m04-buttons">
      <button onClick={() => retry.current && void submit(retry.current)} disabled={pending}>重送原請求</button>
      <button onClick={() => void queryOriginal()} disabled={pending}>查原案件</button>
    </div>}
    <AmlCaseDetail state={state} busy={pending || uncertain} onInvestigate={(kind, reason) => act("investigation", kind, reason)}
      onReview={(kind, reason) => act("review", kind, reason)} onReload={refresh} />
  </div>;
}
