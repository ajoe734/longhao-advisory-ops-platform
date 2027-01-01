import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { idempotencyKey, navigate, useViewState, type DevIdentity } from "../../shell/runtime";
import { ActionError, describe } from "../../screens/common";
import { RecoveryLink } from "../recovery/RecoveryWorkbench";
import { FetchM07Api, M07ApiError, SignatureRequestUnknown, type Versioned } from "./api";
import { hasOriginal } from "./signatureRequestRecovery";
import { SignatureConfirmation, type SigningCredential } from "./SignatureConfirmation";
import { signatureStates, SigningOutcome } from "./SigningOutcome";
import { batchLimit, batchScope, BatchList, SigningPackage, exclusionLabels, type Selection } from "./SigningPackage";
import { querySigningQualification, type SigningQualification } from "./signingQualification";
import type { ReportVersion, SignatureOutcomeState, SigningBatch, SigningCandidate, SigningItem, SigningPackage as Package, ViewState } from "./types";
import { failedState } from "./viewState";

type SignPage = { view: ViewState<ReportVersion>; reviewed?: Versioned<ReportVersion>; outcomeOnly?: boolean };
type Preview = { value: Package; others: SigningCandidate[] };
type BatchReading = "current" | "reading" | "failed";
type SigningCheck = SigningQualification | { kind: "none" } | { kind: "loading" };

// Once a version has been sent, the page shows what became of it (S07.2) instead of the confirmation (S07.1).
const SENT = ["signature_pending", "signed", "superseded", "withdrawn"];

// Compare the ordered list and exclusion reasons without retaining report text or credentials.
function scopeOf(batch: { items: SigningItem[]; exclusions: SigningBatch["exclusions"] }, legacy = false) {
  // Older tabs recorded only version IDs. New confirmations also bind the frozen package.
  // SigningDesk._items sorts the review IDs before storing the receipt.
  const items = batch.items.map(item => legacy ? item.report_version_id : [
    item.report_version_id, item.version, item.report_content_sha256, item.bundle_manifest_sha256,
    Array.isArray(item.required_review_ids) ? [...item.required_review_ids].sort() : null,
  ]);
  return (legacy ? "" : "exact:") + JSON.stringify([items,
    batch.exclusions.map(item => [item?.report_version_id, item?.reason_code])]);
}

function matchesBatch(batch: SigningBatch, actor: string | undefined, id: string, scope?: string) {
  return !!actor && !!batch?.id && batch.signer_id === actor && batch.items?.[0]?.report_version_id === id &&
    Array.isArray(batch.exclusions) && Array.isArray(batch.items) && batch.items.every(item => item && (item.state === "not_sent" || Object.hasOwn(signatureStates, item.state))) &&
    (scope === undefined || scope === scopeOf(batch, !scope.startsWith("exact:")));
}

type PendingBatch = { key: string; tenant: string | null; scope?: string };

/** The batch request stays in this tab until its answer is known, so a lost reply is looked up and never sent twice. */
function batchStore(id: string, actorId?: string) {
  const name = `longhao.admin.m07.batch.v2:${actorId}:${id}`;
  const legacy = `longhao.admin.m07.batch.v1:${id}`;
  return {
    read(): PendingBatch | null {
      if (!actorId) return null;
      try {
        const raw = window.sessionStorage.getItem(name);
        if (raw) {
          const row = JSON.parse(raw);
          if (typeof row?.key === "string" && typeof row.tenant === "string") return { key: row.key, tenant: row.tenant, scope: row.scope };
        }
        // Old tabs did not record the signer. Only a positive lookup establishes ownership.
        const key = window.sessionStorage.getItem(legacy);
        return key ? { key, tenant: null } : null;
      } catch { return null; }
    },
    save(row: PendingBatch) {
      window.sessionStorage.setItem(name, JSON.stringify(row));
    },
    clear(row: PendingBatch) {
      // A late reply must not remove a newer request from a reopened screen.
      const slot = row.tenant === null ? legacy : name;
      const expected = row.tenant === null ? row.key : JSON.stringify(row);
      if (window.sessionStorage.getItem(slot) === expected) window.sessionStorage.removeItem(slot);
    },
  };
}

export function SignWorkspace({ id, fetcher, identity }: { id: string; fetcher: typeof fetch; identity: DevIdentity | null }) {
  const api = useMemo(() => new FetchM07Api("/api/v1", fetcher), [fetcher]);
  const actorId = identity?.actor_id;
  const [credentialId, setCredentialId] = useState("");
  const [check, setCheck] = useState<SigningCheck>({ kind: "none" });
  const [pending, setPending] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [selection, setSelection] = useState<Selection>({});
  const [changed, setChanged] = useState<string[]>([]);
  const [outcome, setOutcome] = useState(false);
  const [outcomeRevision, setOutcomeRevision] = useState(0);
  const [batch, setBatch] = useState<SigningBatch | null>(null);
  const [batchReading, setBatchReading] = useState<BatchReading>("current");
  // The signature state S07.2 shows now, or null while it is read again or not on the page.
  const [signature, setSignature] = useState<SignatureOutcomeState | null>(null);
  const store = useMemo(() => batchStore(id, actorId), [id, actorId]);
  const [lostBatch, setLostBatch] = useState(() => store.read());
  const [{ view, reviewed, outcomeOnly }, reread, setPage] = useViewState<SignPage>(
    () => api.getReportVersion(id).then((result) => ({ view: { kind: "ready" as const, value: result.value }, reviewed: result }))
      .catch(async (failure) => {
        const view = failedState<ReportVersion>(failure);
        // A member report closes to its signer once it is sent. They still follow their own request (S07.2).
        const own = view.kind === "denied" && !!identity?.roles.includes("analyst_signer");
        return { view, outcomeOnly: own && await api.getSigningOutcome(id).then(() => true, () => false) };
      }),
    { view: { kind: "loading" } }, [api, id],
  );
  // Replies to a superseded attempt are dropped, and a superseded signature stops before dispatch.
  const attempt = useRef(0);
  // Reads of the page in progress. Only the last one started may change what is shown.
  const versionRead = useRef(0);
  const batchRead = useRef(0);
  const currentBatch = useRef<SigningBatch | null>(null);
  const confirmedDifference = useRef("");
  useLayoutEffect(() => {
    setCheck({ kind: "none" });
    setPending(false);
    return () => { attempt.current++; };
  }, [api]);

  const drop = (next: SigningCheck = { kind: "none" }) => {
    attempt.current++;
    setCheck(next);
    setCredentialId("");
    setPending(false);
  };
  const showBatch = (next: SigningBatch) => {
    batchRead.current++;
    currentBatch.current = next;
    setBatch(next);
    setBatchReading("current");
  };
  /** Read the same batch again by its id. This never sends anything. */
  const refreshBatch = () => {
    const original = currentBatch.current;
    if (!original) return;
    const turn = ++batchRead.current;
    setBatchReading("reading");
    api.getSigningBatch(original.id).then((next) => {
      if (turn !== batchRead.current) return;
      if (next?.id !== original.id || !matchesBatch(next, actorId, id, scopeOf(original))) {
        return setBatchReading("failed");
      }
      showBatch(next);
    },
      () => { if (turn === batchRead.current) setBatchReading("failed"); });
  };
  const reload = () => {
    versionRead.current++;
    refreshBatch();
    drop();
    setPreview(null);
    setSelection({});
    setUnknown(false);
    setError(null);
    reread();
  };
  /** Read the outcome, the version and the batch again without taking the S07.2 page away. Every S07.2 control uses this. */
  const refresh = () => {
    setOutcome(true);
    setOutcomeRevision((now) => now + 1);
    refreshBatch();
    const turn = ++versionRead.current;
    void api.getReportVersion(id).then((result) => {
      if (turn === versionRead.current) setPage({ view: { kind: "ready", value: result.value }, reviewed: result });
    }).catch(() => undefined);
  };

  /** A receipt is only what was true when it was written, so the batch is read by its new id at once. */
  const openBatch = (next: SigningBatch) => {
    showBatch(next);
    // The result is shown before anyone confirms again. An item that was never sent has none.
    if (stateIn(next, id) !== "not_sent") setOutcome(true);
    reload();
  };
  // The outcome and the batch are two reads, and an answer from the provider can land between them. When they differ,
  // both are read once more. The same difference again is real: the report was signed again on its own, or revoked.
  useEffect(() => {
    const row = batch && stateIn(batch, id);
    if (batchReading !== "current" || !signature || !row || row === signature) return;
    const difference = [batch.id, row, signature].join(" ");
    if (confirmedDifference.current === difference) return;
    confirmedDifference.current = difference;
    refresh();
  }, [batch, batchReading, signature]);

  const approved = check.kind === "qualified" ? check : null;
  const deadline = approved && reviewed
    ? Math.min(Date.parse(approved.validUntil), Date.parse(reviewed.value.valid_until)) : null;
  const expired: SigningCheck = { kind: "blocked", reason: "簽署資格或報告期限已到，請重新查詢" };
  useEffect(() => {
    if (deadline === null || pending) return;
    let timer: ReturnType<typeof setTimeout>;
    const wait = () => {
      const remaining = deadline - Date.now();
      if (remaining > 0) timer = setTimeout(wait, Math.min(remaining, 2_147_483_647));
      else drop(expired);
    };
    wait();
    return () => clearTimeout(timer);
  }, [deadline, pending]);

  const reviewMissing = view.kind === "ready" && !view.value.required_review_ids.length;
  const signable = view.kind === "ready" && view.value.state === "ready_to_sign" && !reviewMissing &&
    view.value.allowed_actions.includes("request_analyst_signature");
  const query = async () => {
    if (!reviewed || !actorId) return;
    // Repeating the lookup takes the credential from the new answer, not from the previous one.
    const entered = approved ? "" : credentialId.trim();
    drop({ kind: "loading" });
    setCredentialId(entered);
    setError(null);
    const current = attempt.current;
    const result = await querySigningQualification(fetcher, reviewed, actorId);
    if (current !== attempt.current) return;
    const opened = await open(reviewed);
    if (current !== attempt.current) return;
    if (result.kind === "qualified" && entered && entered.toLowerCase() !== result.credentialId.toLowerCase()) {
      setCheck({ kind: "blocked", reason: "輸入的憑證未經核定。請清空後重新查詢，以帶入本人核定憑證" });
      return;
    }
    setPreview(typeof opened === "string" ? null : opened);
    // A person confirms what they can read. Without the package there is nothing to confirm.
    if (result.kind === "qualified" && typeof opened === "string") return setCheck({ kind: "blocked", reason: opened });
    setCheck(result);
    if (result.kind === "qualified") setCredentialId(result.credentialId);
  };
  const open = async ({ value }: Versioned<ReportVersion>): Promise<Preview | string> => {
    try {
      const [found, rows] = await Promise.all([api.getSigningPackage(value.id), api.listSigningCandidates(value.id)]);
      if (found.report_version_id !== value.id || found.version !== value.version) return "整包預覽與目前版本不符，請重載版本";
      const ids = value.recommendation_version_ids;
      if (!ids.length || found.decisions.length !== ids.length ||
        ids.some(id => !found.decisions.some(decision => decision.recommendation_version_id === id && decision.messages.length))) {
        return "建議版本不完整，請回研究頁核對發布範圍";
      }
      return { value: found, others: rows.filter((row) => row.id !== value.id) };
    } catch { return "整包預覽暫時無法載入，請重新查詢"; }
  };
  // A version that cannot be signed yet still shows what is missing and who handles it.
  const waiting = view.kind === "ready" && ["draft", "in_review", "changes_requested"].includes(view.value.state) ? reviewed : undefined;
  useEffect(() => {
    let live = true;
    if (waiting) void api.getSigningPackage(waiting.value.id).then((value) => { if (live) setPreview({ value, others: [] }); }).catch(() => undefined);
    return () => { live = false; };
  }, [api, waiting]);

  const { chosen, excluded } = batchScope(preview?.others ?? [], selection);
  const overLimit = chosen.length + 1 > batchLimit || excluded.length > batchLimit;
  const blocker = preview?.value.blockers[0]?.detail ?? (preview && preview.value.report_text === null ? "無法讀取報告原件" : undefined);

  const sign = async () => {
    if (blocker || !preview || overLimit || !approved || !reviewed || !actorId || deadline === null) return;
    if (Date.now() >= deadline) return drop(expired);
    const { value, etag } = reviewed;
    const current = ++attempt.current;
    setPending(true);
    setError(null);
    try {
      const latest = await api.getReportVersion(id);
      if (current !== attempt.current) return;
      if (JSON.stringify([latest.etag, latest.value]) !== JSON.stringify([etag, value])) {
        drop();
        setPage({ view: { kind: "conflict", value, currentVersion: latest.value.version, message: "報告內容或版本已變更，請重載並重新檢視後再確認。" } });
        return;
      }
      const again = await querySigningQualification(fetcher, reviewed, actorId);
      if (current !== attempt.current) return;
      if (again.kind !== "qualified" || again.credentialId !== approved.credentialId) {
        drop(again.kind === "blocked" ? again : { kind: "blocked", reason: "核定憑證已變更，請重新查詢並確認" });
        return;
      }
      if (preview?.others.length) return await signBatch([value, ...chosen], approved.credentialId, current);
      // Always the package the signer reviewed. A later version is rejected, never substituted.
      await api.requestSignature(id, etag, {
        report_content_sha256: value.report_content_sha256, bundle_manifest_sha256: value.bundle_manifest_sha256,
        credential_id: approved.credentialId, required_review_ids: value.required_review_ids, signing_intent_confirmed: true,
      }, idempotencyKey("request_analyst_signature"));
      if (current !== attempt.current) return;
      setOutcome(true); // Also when the provider has already refused it and the version is ready to sign again.
      reload();
    } catch (failure) {
      if (current !== attempt.current) return;
      drop();
      const failed = failedState(failure, value);
      if (failed.kind === "conflict") return setPage({ view: failed });
      setError(describe(failure));
      if (failure instanceof SignatureRequestUnknown) setUnknown(true);
      else if (!(failure instanceof M07ApiError) || failure.problem.status === 412) {
        setPage({ view: { kind: "stale", value, message: "請重載並重新檢視後再確認。" } });
      }
    }
  };
  /** One confirmation, one frozen list. Nothing is sent when any item differs from what was read. */
  const signBatch = async (items: [ReportVersion, ...ReportVersion[]], credential: string, current: number) => {
    const others = await api.listSigningCandidates(id);
    if (current !== attempt.current) return;
    const latest = new Map(others.map((row) => [row.id, JSON.stringify(row)]));
    markChanged(chosen.filter((row) => latest.get(row.id) !== JSON.stringify(row)).map((row) => row.id), others);
    if (chosen.some((row) => latest.get(row.id) !== JSON.stringify(row))) return;
    const key = idempotencyKey("request_signing_batch");
    const body = {
      credential_id: credential, signing_intent_confirmed: true,
      items: items.map((row) => ({
        report_version_id: row.id, version: row.version, report_content_sha256: row.report_content_sha256,
        bundle_manifest_sha256: row.bundle_manifest_sha256, required_review_ids: row.required_review_ids,
      })),
      exclusions: excluded.map((row) => ({
        report_version_id: row.id, reason_code: row.blocked_reason ?? selection[row.id]?.reason ?? "not_reviewed" })),
    };
    const request = { key, tenant: items[0].tenant_id, scope: scopeOf(body) };
    store.save(request);
    try {
      const sent = await api.requestSigningBatch(body, key);
      if (!matchesBatch(sent, actorId, id, request.scope)) throw new Error("無法核對原批次");
      store.clear(request);
      if (current !== attempt.current) return;
      openBatch(sent);
    } catch (failure) {
      const refused = failure instanceof M07ApiError && failure.problem.status >= 400 && failure.problem.status < 500 &&
        failure.problem.status !== 408 && failure.problem.retryable === false &&
        !["signing_batch_pending", "signing_batch_receipt_unavailable", "idempotency_conflict"].includes(failure.problem.code);
      if (refused) store.clear(request);
      if (current !== attempt.current) return;
      if (!refused) {
        drop();
        setLostBatch(request);
        return setError("批次簽署結果未知。請先查詢原批次，勿重新簽署。");
      }
      if (failure.problem.code !== "signing_batch_changed") throw failure;
      markChanged(failure.problem.field_errors?.map((row) => row.field) ?? [], await api.listSigningCandidates(id));
    }
  };
  /** Only the changed items lose their confirmation. The others stay chosen, and the new list is confirmed again. */
  const markChanged = (ids: string[], rows: SigningCandidate[]) => {
    if (!ids.length) return;
    drop();
    setChanged(ids);
    setSelection((now) => Object.fromEntries(Object.entries(now).map(([key, row]) =>
      [key, ids.includes(key) ? { include: false, reason: "content_changed" as const } : row])));
    setPreview((now) => now && { ...now, others: rows.filter((row) => row.id !== id) });
    setError(ids.includes(id) ? "主報告在確認後已有變動，整批未送出。請重載版本後重新檢視。"
      : "部分項目在確認後已有變動，整批未送出。請重新檢視變動項目，再查詢資格並確認新的清單。");
  };
  const findBatch = async () => {
    if (!lostBatch || (!reviewed && !outcomeOnly)) return;
    if (lostBatch.tenant && reviewed && lostBatch.tenant !== reviewed.value.tenant_id) {
      return setError("批次所屬公司不同，請切回原公司查詢。");
    }
    const current = ++attempt.current;
    setPending(true);
    setError(null);
    try {
      const found = await api.findSigningBatch(lostBatch.key);
      if (current !== attempt.current) return;
      if (!matchesBatch(found, actorId, id, lostBatch.scope)) throw new Error("無法核對原批次");
      store.clear(lostBatch);
      setLostBatch(null);
      openBatch(found);
    } catch (failure) {
      if (current !== attempt.current) return;
      setPending(false);
      if (failure instanceof M07ApiError && failure.problem.status === 404 && failure.problem.code === "resource_not_found" &&
          lostBatch.tenant && lostBatch.tenant === reviewed?.value.tenant_id) {
        store.clear(lostBatch);
        setLostBatch(null);
        setError("查無原批次，確認沒有送出任何簽署。請重新查詢資格並確認清單。");
      } else if (lostBatch.tenant === null && failure instanceof M07ApiError && failure.problem.status === 404) {
        setError("無法確認舊批次歸屬，請由原簽署人切回原公司查詢。");
      } else setError("原批次仍待查，請稍後再查詢。");
    }
  };
  const recover = async () => {
    const current = ++attempt.current;
    setPending(true);
    setError(null);
    try {
      const original = await api.recoverSignatureRequest(id);
      if (current !== attempt.current) return;
      // Recovery has checked the tenant, package and original correlation. S07.2
      // can now query a waiting session without sending a second signature.
      if (original) setOutcome(true);
      return reload();
    } catch (failure) {
      if (current !== attempt.current) return;
      if (failedState(failure).kind === "denied") return reload(); // The request went out, so the outcome page answers.
      setError(describe(failure));
    }
    setPending(false);
  };

  // Recheck the authorized recovery detail before releasing a tab's interlock,
  // including when the signer opened S07.2 again after losing the response.
  useEffect(() => {
    if (!signature || !["verified", "failed", "cancelled", "expired", "not_found"].includes(signature)) return;
    let live = true;
    if (!reviewed) return;
    void (async () => {
      if (hasOriginal(reviewed.value)) await api.recoverSignatureRequest(id);
    })().catch((failure) => {
      if (live) setError(describe(failure));
    });
    return () => { live = false; };
  }, [api, id, signature, outcomeRevision, reviewed?.value.id]);

  const signer: SigningCredential = {
    signerDisplayName: identity?.label ?? "未登入",
    credentialId: approved?.credentialId ?? (credentialId || "（請輸入資格憑證 ID）"),
    qualificationStatus: approved && !blocker && !lostBatch ? "qualified" : "unknown",
    validUntil: approved?.validUntil,
    blockingReason: overLimit ? "簽署或排除清單超過 20 件，請移出部分項目" : lostBatch ? "批次簽署結果待查，請先查詢原批次" : unknown ? "簽署結果待查，請先查詢原筆" : check.kind === "loading" ? "正在查詢本人簽署資格，暫不能簽署"
      : check.kind === "blocked" ? check.reason : reviewMissing ? "缺任一必要覆核，暫不能簽署" : blocker,
  };
  const sent = outcomeOnly || view.kind === "ready" && (outcome || SENT.includes(view.value.state));
  // Leaving before sending changes nothing. The research keeps its versions and conclusions.
  const research = preview ? `/reviews/${encodeURIComponent(preview.value.review_case_id)}`
    : view.kind === "ready" ? `/reports/${encodeURIComponent(view.value.report_id)}/versions` : "/reviews";
  return (
    <>
      <RecoveryLink kind="signature" roles={identity?.roles} />
      {view.kind === "ready" && <p><button onClick={() => navigate(`/reports/${encodeURIComponent(view.value.report_id)}/versions`)}>查看所有報告版本</button></p>}
      {batch && <BatchResult api={api} batch={batch} current={id} reading={batchReading} onReload={sent ? refresh : refreshBatch} />}
      {sent ? <>
        {lostBatch && <section className="panel" role="status">
          <p>批次簽署結果待查，請依原批次鍵找回完整清單，不會重新送出簽署。</p>
          <button type="button" disabled={pending || (!reviewed && !outcomeOnly)} onClick={() => void findBatch()}>查詢原批次</button>
        </section>}
        <ActionError error={error} />
        <SigningOutcome api={api} reportVersionId={id} revision={outcomeRevision} onState={setSignature} onRefresh={refresh} onRetry={() => { setOutcome(false); reload(); }} />
        {/* The version on record, to read only. Signing starts again from S07.1. */}
        {!outcomeOnly && <SignatureConfirmation state={view} signer={signer} onReload={reload} />}
      </> : <>
        <section className="panel">
          <label>資格憑證 ID<input value={credentialId} disabled={pending || unknown || !!lostBatch} onChange={(event) => {
            drop();
            setCredentialId(event.target.value);
          }} /></label>
          {unknown ? <button type="button" disabled={pending} onClick={recover}>查詢原筆簽署</button>
            : lostBatch ? <button type="button" disabled={pending || (!reviewed && !outcomeOnly)} onClick={() => void findBatch()}>查詢原批次</button>
              : <button type="button" disabled={!signable || !actorId || pending} onClick={query}>
                {check.kind === "none" ? "查詢本人簽署資格" : "重新查詢簽署資格"}</button>}
          <p>查詢後會核對本人資格並展開整包預覽。</p>
        </section>
        <ActionError error={error} />
        <SignatureConfirmation state={view} signer={signer} onConfirmSign={sign} onReload={reload}
          scope={JSON.stringify([preview?.value, chosen, excluded, selection])}>
          {preview && <>
            <SigningPackage value={preview.value} />
            <BatchList rows={preview.others} selection={selection} changed={changed} disabled={pending} onChange={setSelection} />
          </>}
        </SignatureConfirmation>
        {view.kind === "ready" && !pending && !unknown && !lostBatch && <p className="m07-actions">
          <button type="button" onClick={() => navigate(research)}>返回研究修改</button>
          <button type="button" onClick={() => navigate(research)}>取消</button>
          {/* Leaving S07.1 ends its lookup and its confirmation. A late answer is dropped. */}
          <button type="button" onClick={() => { drop(); refresh(); }}>檢視先前簽署紀錄</button>
        </p>}
      </>}
    </>
  );
}

const stateIn = (batch: SigningBatch, id: string) => batch.items.find((row) => row.report_version_id === id)?.state;

/** What became of every item of the batch just confirmed. */
function BatchResult({ api, batch, current, reading, onReload }: { api: FetchM07Api; batch: SigningBatch; current: string; reading: BatchReading; onReload: () => void }) {
  return <section className="m07-outcome" aria-labelledby="batch-result-title">
    <h2 id="batch-result-title">本次批次（{batch.items.length} 件）</h2>
    {reading !== "current" && <p role={reading === "failed" ? "alert" : "status"}>
      {reading === "failed" ? "批次結果更新失敗，以下是先前的結果。" : "正在更新批次結果，以下是先前的結果。"}
      <button type="button" onClick={onReload}>重新載入批次</button></p>}
    <ul>{batch.items.map((row) => <li key={row.report_version_id}>
      {row.report_version_id === current ? row.title : <a href={`#/report-versions/${row.report_version_id}/sign`}>{row.title}</a>}
      {row.decision_scope && ` · ${row.decision_scope.portfolio_ref}`}：{row.state === "not_sent" ? "本批未送出，請開啟此項查看目前狀態" : signatureStates[row.state]}</li>)}</ul>
    {batch.exclusions.length > 0 && <>
      <h3>排除 {batch.exclusions.length} 件，回原研究案處理</h3>
      {batch.exclusions.map(row => <ExcludedResearch key={batch.id + row.report_version_id} api={api} row={row} />)}
    </>}
    <p>批次編號 {batch.id}。只有列出的項目會在各自簽署成功後發布。</p>
  </section>;
}

// Exclusions have only a version ID and a reason. Resolve the case under current access
// on demand, including when the batch was recovered without its original preview.
function ExcludedResearch({ api, row }: { api: FetchM07Api; row: SigningBatch["exclusions"][number] }) {
  const [result, setResult] = useState<"idle" | "loading" | "failed" | { id: string; title: string }>("idle");
  const lookup = async () => {
    setResult("loading");
    try {
      const value = await api.getSigningOutcome(row.report_version_id);
      if (value.report_version_id !== row.report_version_id || typeof value.review_case_id !== "string" ||
          !/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(value.review_case_id) || typeof value.title !== "string") {
        return setResult("failed");
      }
      setResult({ id: value.review_case_id, title: value.title });
    } catch { setResult("failed"); }
  };
  return <p>
    報告版本 <code>{row.report_version_id}</code>：{exclusionLabels[row.reason_code]}{" "}
    {typeof result === "object"
      ? <a href={`#/reviews/${result.id}`}>回原研究案：{result.title}</a>
      : <button type="button" disabled={result === "loading"} onClick={() => void lookup()}>
        {result === "loading" ? "查詢中…" : "查詢原研究案"}
      </button>}
    {result === "failed" && <span role="alert">無法核對原研究案，請確認權限後重試。</span>}
  </p>;
}
