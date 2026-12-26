import { useState } from "react";
import { StatePanel } from "../../shell/states";
import { timestamp } from "./ClarificationDrawer";
import { denied, isRecord, reference } from "./MatchingScreen";

const states = {
  available: "有可申辦的既有組合", none: "目前無可提供的合適組合", pending: "資料待確認，目前沒有可說明的組合",
};
interface Offer { service_name: string; term_months: number; amount: string; currency: string }
interface Services {
  customer_id: string; evaluated_at: string | null; state: keyof typeof states; declined: boolean;
  services: { portfolio_ref: string; name: string; description: string; offer: Offer }[]; selected_portfolio_refs: string[];
}
type Result = { kind: "idle" | "loading" } | { kind: "denied" | "failed"; reference: string } | { kind: "ready"; data: Services };

function valid(data: unknown, customer: string): data is Services {
  return isRecord(data) && data.customer_id === customer && typeof data.state === "string" && Object.hasOwn(states, data.state)
    && typeof data.declined === "boolean" && (data.evaluated_at === null || typeof data.evaluated_at === "string")
    && Array.isArray(data.selected_portfolio_refs) && Array.isArray(data.services) && data.services.every(row =>
      isRecord(row) && typeof row.portfolio_ref === "string" && typeof row.name === "string"
      && typeof row.description === "string" && isRecord(row.offer) && typeof row.offer.service_name === "string"
      && typeof row.offer.amount === "string" && typeof row.offer.currency === "string" && typeof row.offer.term_months === "number");
}

// Read only. Sales may explain what is on offer, never change or see the reasons behind it.
export function AvailableServices({ fetcher, customerId }: { fetcher: typeof fetch; customerId: string }) {
  const [result, setResult] = useState<Result>({ kind: "idle" });
  async function read() {
    setResult({ kind: "loading" });
    let code = "MATCHING_SERVICES";
    try {
      const response = await fetcher(`/api/v1/customers/${encodeURIComponent(customerId)}/available-services`, { cache: "no-store" });
      code = reference(response);
      const data: unknown = response.status === 200 ? await response.json() : null;
      setResult(denied(response) ? { kind: "denied", reference: code }
        : valid(data, customerId) ? { kind: "ready", data } : { kind: "failed", reference: code });
    } catch {
      setResult({ kind: "failed", reference: code });
    }
  }
  return <section className="panel" aria-labelledby="available-services-title">
    <h3 id="available-services-title">可申辦服務</h3>
    {result.kind === "loading" && <StatePanel kind="loading" title="查詢可申辦服務中" />}
    {result.kind === "denied" && <StatePanel kind="denied" title="無權限或找不到客戶" reference={result.reference} />}
    {result.kind === "failed" && <StatePanel kind="failed" title="暫時無法取得可申辦服務" reference={result.reference}
      retry={() => void read()} />}
    {result.kind === "ready" && <>
      <p role="status">{states[result.data.state]}{result.data.declined && " · 會員已放棄本次推薦"}</p>
      <p>評估時點 {result.data.evaluated_at ? timestamp(result.data.evaluated_at) : "尚未評估"}。最終選擇由會員在網站決定，業務不能解除限制。</p>
      {result.data.services.length > 0 && <table>
        <caption>可申辦的既有組合</caption>
        <thead><tr><th scope="col">組合與核准說明</th><th scope="col">固定方案</th><th scope="col">會員選擇</th></tr></thead>
        <tbody>{result.data.services.map(row => <tr key={row.portfolio_ref}>
          <td><strong>{row.name}</strong><div>{row.description}</div></td>
          <td>{row.offer.service_name}<div>{row.offer.currency} {row.offer.amount} · {row.offer.term_months} 個月</div></td>
          <td>{result.data.selected_portfolio_refs.includes(row.portfolio_ref) ? "已選擇" : "未選擇"}</td>
        </tr>)}</tbody>
      </table>}
    </>}
    {(result.kind === "idle" || result.kind === "ready") && <button type="button" className="worklist-reload"
      onClick={() => void read()}>{result.kind === "idle" ? "查詢可申辦服務" : "重新查詢"}</button>}
  </section>;
}
