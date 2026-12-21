import { useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { idempotencyKey, navigate } from "../../shell/runtime";
import { ActionError, describe } from "../../screens/common";
import { StatePanel } from "../../shell/states";
import { M14ApiError } from "../finance_control/api";
import type { Money, Refund } from "../finance_control/types";
import {
  financeRequest, lookupRefundIntent, readPendingRefund, refundSlot, totalMoney,
  type OriginalRefund, type PaymentTrace, type PendingRefund, type RefundPreview,
} from "./api";
import { AllocationTable, money, OriginalRefundDetails, PaymentDetails } from "./TraceDetails";

interface AllocationInput {
  key: string;
  line: string;
  recognition: string;
  unearned: string;
  earned: string;
  tax: string;
}

function allocationInput(): AllocationInput {
  return { key: crypto.randomUUID(), line: "", recognition: "", unearned: "0", earned: "0", tax: "0" };
}

type Submission =
  | { kind: "editing"; returned?: string }
  | { kind: "blocked" | "denied" }
  | { kind: "pending" | "checking" | "unknown"; pending: PendingRefund }
  | { kind: "retry"; pending: PendingRefund; body: string; original: OriginalRefund };

const storageFailure = { kind: "blocked" } as const;

function denied(failure: unknown) {
  return failure instanceof M14ApiError && [401, 403].includes(failure.problem.status);
}

export function RefundDraft({ fetcher, payment }: { fetcher: typeof fetch; payment: PaymentTrace }) {
  const invoice = payment.invoice;
  const [allocations, setAllocations] = useState(() => [allocationInput()]);
  const [preview, setPreview] = useState<{
    value: RefundPreview; body: string; key: string; sha256: string;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [submission, setSubmission] = useState<Submission>(storageFailure);
  const [lastQuery, setLastQuery] = useState("尚未查詢");
  const active = useRef(false);

  // A late response after an account, payment or route change must neither
  // navigate the new screen nor remove its predecessor's recovery reference.
  function current(pending: PendingRefund) {
    if (!active.current) return false;
    const saved = readPendingRefund(payment);
    if (saved?.key === pending.key && saved.sha256 === pending.sha256 && saved.preview === pending.preview) return true;
    setSubmission(storageFailure);
    return false;
  }

  function openOriginal(pending: PendingRefund, refund: Refund, amount: Money) {
    if (!current(pending)) return;
    if (!invoice || !/^[a-f0-9-]{36}$/.test(refund.id) || refund.tenant_id !== invoice.tenant_id ||
        refund.customer_id !== invoice.customer_id || refund.contract_id !== invoice.contract_id ||
        refund.original_payment_id !== payment.payment_id || refund.requested_amount.currency !== amount.currency ||
        totalMoney([refund.requested_amount.amount]) !== totalMoney([amount.amount]) || !refund.state || !(refund.version > 0)) {
      throw new Error("無法核對退款回執。");
    }
    window.localStorage.removeItem(refundSlot(payment));
    navigate("/finance/refunds/" + refund.id);
  }

  async function query(pending: PendingRefund) {
    try {
      if (!current(pending)) return;
      setSubmission({ kind: "checking", pending });
      setLastQuery(new Date().toISOString());
      const result = await lookupRefundIntent(fetcher, payment, pending);
      if (!current(pending)) return;
      if (result.status === "accepted") {
        openOriginal(pending, result.refund, result.requested_amount);
      } else if (result.status === "returned" && result.code && result.code !== "idempotency_conflict") {
        window.localStorage.removeItem(refundSlot(payment));
        setPreview(null);
        setSubmission({ kind: "editing", returned: result.code });
      } else if (result.status === "retry_allowed") {
        const original: OriginalRefund = JSON.parse(result.body);
        if (original.original_payment_id !== payment.payment_id || original.customer_id !== invoice?.customer_id ||
            original.contract_id !== invoice?.contract_id || original.preview_sha256 !== pending.preview ||
            original.requested_amount.amount !== result.requested_amount.amount ||
            original.requested_amount.currency !== result.requested_amount.currency) throw new Error("原試算有異。");
        setSubmission({ kind: "retry", pending, body: result.body, original });
      } else {
        setSubmission({ kind: "unknown", pending });
      }
    } catch (failure) {
      if (active.current) setSubmission(denied(failure) ? { kind: "denied" } : { kind: "unknown", pending });
    }
  }

  useLayoutEffect(() => {
    active.current = true;
    try {
      const pending = readPendingRefund(payment);
      if (pending) void query(pending);
      else setSubmission({ kind: "editing" });
    } catch {
      setSubmission(storageFailure);
    }
    return () => { active.current = false; };
  }, [fetcher, payment]);

  function canEdit() {
    if (busy || submission.kind !== "editing") return false;
    try {
      const pending = readPendingRefund(payment);
      if (!pending) return true;
      void query(pending);
    } catch {
      setSubmission(storageFailure);
    }
    return false;
  }

  if (submission.kind === "denied") return <StatePanel kind="denied" reference="退款送核" />;
  if (!invoice) return <p role="status">原付款缺少發票連結，無法試算。</p>;

  const calculate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canEdit()) return;
    const form = new FormData(event.currentTarget);
    setError(null);
    setPreview(null);
    setBusy(true);
    try {
      const currency = payment.original_payment.currency;
      const amount = (value: string) => ({ amount: value, currency });
      const body = {
        customer_id: invoice.customer_id,
        contract_id: invoice.contract_id,
        original_payment_id: payment.payment_id,
        reason_code: form.get("reason"),
        calculation_policy_version: form.get("policy"),
        customer_request_evidence_id: form.get("evidence"),
        requested_amount: amount(totalMoney(allocations.flatMap(row => [row.unearned, row.earned, row.tax]))),
        allocations: allocations.map(row => ({
          invoice_line_ref: row.line,
          recognition_id: row.recognition || null,
          unearned_amount: amount(row.unearned),
          earned_reversal_amount: amount(row.earned),
          tax_adjustment_amount: amount(row.tax),
        })),
      };
      const key = idempotencyKey("request_refund");
      const { value, scope, digest } = await financeRequest<RefundPreview>(fetcher, "/finance/refunds/preview", {
        body, key: idempotencyKey("preview_refund"), intentKey: key,
      });
      if (!digest || !/^[a-f0-9]{64}$/.test(digest) || scope !== payment.refundIntentScope ||
          value.original_payment_id !== payment.payment_id) throw new Error("無法核對製單人與原付款，請重新查詢。");
      setPreview({ value, body: JSON.stringify({ ...body, preview_sha256: value.preview_sha256 }), key, sha256: digest });
      setSubmission({ kind: "editing" });
    } catch (failure) {
      if (denied(failure)) setSubmission({ kind: "denied" });
      else setError(describe(failure));
    } finally {
      setBusy(false);
    }
  };

  async function send(pending: PendingRefund, body: string, amount: Money) {
    setError(null);
    try {
      if (!current(pending)) return;
      setSubmission({ kind: "pending", pending });
      const { value, scope, digest } = await financeRequest<Refund>(fetcher, "/finance/refunds", {
        body, key: pending.key, intentDigest: pending.sha256,
      });
      if (scope !== payment.refundIntentScope || digest !== pending.sha256) throw new Error("無法核對原送核回執。");
      openOriginal(pending, value, amount);
    } catch (failure) {
      if (!active.current) return;
      if (denied(failure)) setSubmission({ kind: "denied" });
      else if (failure instanceof M14ApiError && [409, 412, 422].includes(failure.problem.status)) {
        // The error alone does not prove that this key has no accepted application.
        await query(pending);
      } else setSubmission({ kind: "unknown", pending });
    }
  }

  function submit() {
    if (!preview || !canEdit()) return;
    const pending = {
      key: preview.key, sha256: preview.sha256, preview: preview.value.preview_sha256, sent: new Date().toISOString(),
    };
    try {
      window.localStorage.setItem(refundSlot(payment), JSON.stringify(pending));
      void send(pending, preview.body, preview.value.requested_amount);
    } catch {
      setSubmission(storageFailure);
    }
  }

  const update = (key: string, patch: Partial<AllocationInput>) =>
    setAllocations(rows => rows.map(row => row.key === key ? { ...row, ...patch } : row));

  return <section className="panel">
    <h2>依原發票試算退款</h2>
    <PaymentDetails trace={payment} />
    <ActionError error={error} />
    {submission.kind === "blocked" && <p role="alert">無法安全保存或讀取送核紀錄。請重新查詢原付款，確認原案前請勿再送。</p>}
    {submission.kind === "editing" && submission.returned && <StatePanel kind="returned"
      issue={submission.returned === "refund_preview_stale" ? "原付款可退餘額已變更，原試算未受理。" : "送核未受理（" + submission.returned + "）"}
      owner="退款製單人" method="核對原付款與分配後重新試算" release="確認新試算及可退餘額" reviewPoint="獨立覆核" />}
    {(submission.kind === "pending" || submission.kind === "checking") &&
      <section role="status" data-state="pending" aria-busy="true">
        {submission.kind === "pending" ? "正在送交獨立覆核，請勿重送。" : "正在查詢原送核申請。"}
      </section>}
    {submission.kind === "unknown" && <StatePanel kind="unknown" request="退款送核" owner="原製單人"
      sent={submission.pending.sent} last={lastQuery} guidance="請查詢原申請。這一步不會向金流商出款。"
      query={() => void query(submission.pending)} />}
    {submission.kind === "retry" && <section className="panel worklist-state" role="status">
      <h3>原送核意圖尚未使用</h3>
      <OriginalRefundDetails original={submission.original} />
      <p>請核對原申請與分配。恢復送核只會送交獨立覆核，不會直接出款。</p>
      <button type="button" onClick={() => void query(submission.pending)}>查詢原筆</button>
      <button type="button" onClick={() => void send(submission.pending, submission.body, submission.original.requested_amount)}>依原試算恢復送核</button>
    </section>}
    {(submission.kind === "editing" || preview) && <form onSubmit={calculate} onChange={() => setPreview(null)}>
      <fieldset disabled={busy || submission.kind !== "editing"}>
        <label>退款理由代碼 <input name="reason" required maxLength={80} /></label>
        <label>試算政策版本 <input name="policy" required maxLength={80} /></label>
        <label>客戶退款申請證據 ID <input name="evidence" required /></label>
        {allocations.map((row, index) => {
          const line = invoice.lines.find(item => item.invoice_line_id === row.line);
          const recognized = payment.recognitions.filter(item => item.invoice_line_id === row.line ||
            (!item.invoice_line_id && item.contract_service_id === line?.contract_service_id));
          return <fieldset key={row.key}>
            <legend>分配 {index + 1}（{payment.original_payment.currency}）</legend>
            <label>原發票明細 <select required value={row.line} onChange={event => update(row.key, {
              line: event.target.value, recognition: "",
            })}>
              <option value="">選擇發票明細</option>
              {invoice.lines.map(item => <option key={item.invoice_line_id} value={item.invoice_line_id}>
                {item.service_period_start} 至 {item.service_period_end} · {money(item.untaxed_service_amount)} · {item.invoice_line_id}
              </option>)}
            </select></label>
            <label>原收入認列 <select value={row.recognition} onChange={event => update(row.key, { recognition: event.target.value })}>
              <option value="">未沖回收入</option>
              {recognized.map(item => <option key={item.recognition_id} value={item.recognition_id}>
                {item.period_start} 至 {item.period_end} · {money(item.original_untaxed)} · {item.recognition_id}
              </option>)}
            </select></label>
            <label>未履約沖還 <input required inputMode="decimal" value={row.unearned} onChange={event => update(row.key, { unearned: event.target.value })} /></label>
            <label>已認列沖回 <input required inputMode="decimal" value={row.earned} onChange={event => update(row.key, { earned: event.target.value })} /></label>
            <label>稅額調整 <input required inputMode="decimal" value={row.tax} onChange={event => update(row.key, { tax: event.target.value })} /></label>
            {allocations.length > 1 && <button type="button" onClick={() => {
              setAllocations(rows => rows.filter(item => item.key !== row.key));
              setPreview(null);
            }}>移除分配</button>}
          </fieldset>;
        })}
        <button type="button" disabled={allocations.length >= 100} onClick={() => {
          setAllocations(rows => [...rows, allocationInput()]);
          setPreview(null);
        }}>新增分配</button>
        <button type="submit">試算</button>
      </fieldset>
    </form>}
    {preview && submission.kind === "editing" && <section aria-label="退款試算結果">
      <p>退款 {money(preview.value.requested_amount)} · 可退餘額 {money(preview.value.available_payment_amount)}</p>
      <p>政策 {preview.value.calculation_policy_version} · 正式核定 {preview.value.policy_status}</p>
      <AllocationTable rows={preview.value.allocations} />
      <p>核對上方契約、原付款與分配後送核。獨立覆核前不會出款或入帳。</p>
      <button type="button" disabled={busy} onClick={submit}>送交獨立覆核</button>
    </section>}
  </section>;
}
