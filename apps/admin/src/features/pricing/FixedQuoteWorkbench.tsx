import { useState } from "react";
import { readQuote, type QuoteRead } from "./api";

interface Props {
  fetcher: typeof fetch;
  source?: { quote_id: string; allowed_actions: readonly string[] };
}

export function FixedQuoteWorkbench({ fetcher, source }: Props) {
  const [read, setRead] = useState<QuoteRead>();
  const [failed, setFailed] = useState(false);
  async function load() {
    if (!source?.allowed_actions.includes("read_quote")) return;
    setRead(undefined);
    try {
      setRead(await readQuote(fetcher, source.quote_id));
    } catch {
      setFailed(true);
    }
  }
  return <section className="workbench">
    <h2>固定報價</h2>
    {source?.allowed_actions.includes("read_quote") &&
      <button type="button" onClick={load}>讀取最新報價</button>}
    {failed && <p role="alert">報價讀取失敗</p>}
    {read && <p>狀態版 {read.version} · 條件版 {read.number}</p>}
  </section>;
}
