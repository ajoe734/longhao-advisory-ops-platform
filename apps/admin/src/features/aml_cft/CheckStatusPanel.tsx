import { useEffect, useRef, useState } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { FetchM04Api, M04ApiError } from "./api";
import { CHECK_STATUS_LABEL, checkStatusCsv } from "./checkStatusExport";
import type { CheckStatusList } from "./types";

type Query = { application_id?: string; cursor?: string };

export function CheckStatusPanel({ api }: { api: FetchM04Api }) {
  const [input, setInput] = useState("");
  const [query, setQuery] = useState<Query>({});
  const [result, setResult] = useState<CheckStatusList | null>(null);
  const [loadError, setLoadError] = useState("");
  const [paymentId, setPaymentId] = useState("");
  const [referral, setReferral] = useState("");
  const [sending, setSending] = useState(false);
  const referralKey = useRef<{ paymentId: string; key: string } | null>(null);

  useEffect(() => {
    let active = true;
    setResult(null);
    setLoadError("");
    api.listCheckStatuses({ ...query, limit: 25 })
      .then((page) => { if (active) setResult(page); })
      .catch((error: unknown) => {
        if (active) setLoadError(error instanceof M04ApiError && error.problem.status === 403
          ? "目前無權檢視檢核狀態。"
          : "檢核狀態讀取失敗。");
      });
    return () => { active = false; };
  }, [api, query]);

  const refer = async () => {
    const ref = paymentId.trim();
    if (!ref || sending) return;
    if (referralKey.current?.paymentId !== ref) {
      referralKey.current = { paymentId: ref, key: idempotencyKey("refer_third_party_payment") };
    }
    setSending(true);
    setReferral("");
    try {
      await api.referThirdPartyPayment(ref, referralKey.current.key);
      setReferral("已收件。");
      setPaymentId("");
      setQuery({ ...query });
    } catch (failure) {
      setReferral(failure instanceof M04ApiError && failure.problem.status === 404
        ? "找不到已確認且連到既有申請的付款。"
        : "本次未能確認收件，請核對原付款 ID 後重試。");
    } finally {
      setSending(false);
    }
  };

  const download = () => {
    if (!result?.items.length) return;
    const url = URL.createObjectURL(new Blob(["\uFEFF", checkStatusCsv(result.items)], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "check-status.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  };

  return <section className="m04-panel m04-stack" aria-labelledby="m04-check-status-title">
    <h2 id="m04-check-status-title">申請檢核狀態</h2>
    <form className="lookup" onSubmit={(event) => {
      event.preventDefault();
      setQuery({ application_id: input.trim() || undefined });
    }}>
      <label>申請 ID<input value={input} onChange={(event) => setInput(event.target.value)} /></label>
      <button type="submit">查詢</button>
      <button type="button" onClick={() => { setInput(""); setQuery({}); }}>全部申請</button>
    </form>
    {loadError && <p role="alert">{loadError} <button onClick={() => setQuery({ ...query })}>重試</button></p>}
    {!result && !loadError && <p role="status">載入中…</p>}
    {result && <div className="m04-stack">
      {result.items.length ? <div className="m04-table-scroll"><table>
        <thead><tr><th scope="col">申請</th><th scope="col">檢核狀態</th></tr></thead>
        <tbody>{result.items.map(({ application_id, status }) => <tr key={application_id}>
          <td><button type="button" onClick={() => { setInput(application_id); setQuery({ application_id }); }}>{application_id}</button></td>
          <td>{CHECK_STATUS_LABEL[status]}</td>
        </tr>)}</tbody>
      </table></div> : <p>目前沒有符合條件的申請。</p>}
      <div className="m04-buttons">
        <button type="button" onClick={download} disabled={!result.items.length}>匯出本頁 CSV</button>
        {result.next_cursor && <button type="button" onClick={() => setQuery({ ...query, cursor: result.next_cursor ?? undefined })}>下一頁</button>}
      </div>
    </div>}
    {(result?.allowed_actions.includes("refer_third_party_payment") || referral) && <div>
      {result?.allowed_actions.includes("refer_third_party_payment") && <form className="lookup" onSubmit={(event) => { event.preventDefault(); void refer(); }}>
        <label>第三人付款的原付款 ID<input value={paymentId} disabled={sending} onChange={(event) => setPaymentId(event.target.value)} required /></label>
        <button type="submit" disabled={sending || !paymentId.trim()}>轉介原付款</button>
      </form>}
      {referral && <p role="status">{referral}</p>}
    </div>}
  </section>;
}
