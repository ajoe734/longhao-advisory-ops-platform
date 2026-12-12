import { useState, type FormEvent } from "react";
import { idempotencyKey, navigate } from "../../shell/runtime";
import { ActionError, describe } from "../../screens/common";
import type { Refund } from "../finance_control/types";
import { financeRequest, totalMoney, type PaymentTrace, type RefundPreview } from "./api";
import { AllocationTable, money, PaymentDetails } from "./TraceDetails";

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

export function RefundDraft({ fetcher, payment }: { fetcher: typeof fetch; payment: PaymentTrace }) {
  const invoice = payment.invoice;
  const [allocations, setAllocations] = useState(() => [allocationInput()]);
  const [preview, setPreview] = useState<{
    value: RefundPreview; body: Record<string, unknown>; submitKey: string;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!invoice) return <p role="status">原付款缺少發票連結，無法試算。</p>;

  const calculate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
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
      const { value } = await financeRequest<RefundPreview>(fetcher, "/finance/refunds/preview", {
        body, key: idempotencyKey("preview_refund"),
      });
      setPreview({ value, body, submitKey: idempotencyKey("request_refund") });
    } catch (failure) {
      setError(describe(failure));
    } finally {
      setBusy(false);
    }
  };

  const submit = async () => {
    if (!preview || busy) return;
    setError(null);
    setBusy(true);
    try {
      const { value } = await financeRequest<Refund>(fetcher, "/finance/refunds", {
        body: { ...preview.body, preview_sha256: preview.value.preview_sha256 }, key: preview.submitKey,
      });
      navigate("/finance/refunds/" + value.id);
    } catch (failure) {
      setError(describe(failure));
    } finally {
      setBusy(false);
    }
  };

  const update = (key: string, patch: Partial<AllocationInput>) =>
    setAllocations(rows => rows.map(row => row.key === key ? { ...row, ...patch } : row));

  return <section className="panel">
    <h2>依原發票試算退款</h2>
    <PaymentDetails trace={payment} />
    <ActionError error={error} />
    <form onSubmit={calculate} onChange={() => setPreview(null)}>
      <fieldset disabled={busy}>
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
    </form>
    {preview && <section aria-label="退款試算結果">
      <p>退款 {money(preview.value.requested_amount)} · 可退餘額 {money(preview.value.available_payment_amount)}</p>
      <p>政策 {preview.value.calculation_policy_version} · 正式核定 {preview.value.policy_status}</p>
      <AllocationTable rows={preview.value.allocations} />
      <button type="button" disabled={busy} onClick={submit}>送交獨立覆核</button>
    </section>}
  </section>;
}
