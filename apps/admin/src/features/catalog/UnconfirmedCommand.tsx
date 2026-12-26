import { useState } from "react";
import { StatePanel } from "../../shell/states";
import { formatTime, listingLabel } from "./PortfolioSourceDetails";
import type { PortfolioCatalogRecord, SentCommand } from "./types";

/** A command that got no answer. The original can be looked up, or sent again with its own key. */
export function UnconfirmedCommand({ command, find, resend }: {
  command: SentCommand;
  find: (id: string) => Promise<{ value: PortfolioCatalogRecord }>;
  resend: (command: SentCommand) => Promise<void>;
}) {
  const [answer, setAnswer] = useState({ at: "尚未查詢", text: "" });
  const [busy, setBusy] = useState(false);
  const { record } = command;

  async function run(work: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    await work();
    setBusy(false);
  }

  const query = () => run(async () => {
    let text = "查詢原筆失敗，結果仍未知。";
    try {
      const { value } = await find(record.id);
      if (value.id === record.id && value.tenant_id === record.tenant_id) text = value.version === record.version
        ? `目前仍是 v${value.version}，尚未看到這筆決定，但原請求可能仍在處理。`
        : `目前為 v${value.version}・${listingLabel(value)}。請以原鍵重送，取得這筆請求的原回應。`;
    } catch { /* keep the unknown wording */ }
    setAnswer({ at: formatTime(new Date().toISOString()), text });
  });

  return <div className="catalog-unconfirmed">
    <StatePanel kind="unknown" owner="目前登入者" sent={formatTime(command.sent)} last={answer.at}
      request={`${command.label}・${record.portfolio_ref} v${record.version}（${command.key}）`} query={() => void query()}
      guidance="原請求內容與冪等鍵已保留。需要重送時只能用原鍵，伺服器不會因此產生第二筆。" />
    {answer.text && <p role="status">{answer.text}</p>}
    <button type="button" className="worklist-reload" disabled={busy} onClick={() => void run(() => resend(command))}>以原鍵重送</button>
  </div>;
}
