import { createRoot } from "react-dom/client";
import { StatePanel, ActionBar, confirmImpact } from "../src/shell/states";
import "../src/styles.css";

const mark = (value: string) => () => { document.body.dataset.action = value; };
const request = { request: "synthetic-1", owner: "合成承辦", sent: "10:00", last: "10:10", query: mark("query") };
createRoot(document.getElementById("root")!).render(<>
  <StatePanel kind="loading" title="載入中" />
  <StatePanel kind="empty" scope="待我決定" updated="10:01" clear={mark("clear")} />
  <StatePanel kind="failed" reference="synthetic" previous={{ at: "09:00", content: "舊項目" }} retry={mark("retry")} />
  <StatePanel kind="invalid" issues={[{ id: "reason", message: "請填原因" }]} />
  <input id="reason" aria-describedby="error" aria-invalid="true" /><span id="error">請填原因</span>
  <StatePanel kind="denied" reference="restricted" transfer={mark("transfer")} />
  <StatePanel kind="changed" viewed="v1" current="v2" differences="期限已變更" reapplyValid={mark("apply")} />
  <StatePanel kind="pending" {...request} next="10:30" />
  <StatePanel kind="unknown" {...request} guidance="請查原筆" />
  <StatePanel kind="returned" issue="不一致" owner="合成人員" method="更正" release="收到新版" reviewPoint="原審查" />
  <StatePanel kind="recovered" restored="項目甲" stopped="項目乙" failedAt="09:00" recoveredAt="11:00" />
  <StatePanel kind="terminal" status="已撤回" effective="10:30" impact="合成對象" createReferenced={mark("new")} />
  <ActionBar condition="具備覆核權限後可送出" />
  <ActionBar condition="僅限授權人員" primary={{label: "撤回", run: () => {
    if (confirmImpact({ subject: "合成對象", version: 3, amount: "不適用", effective: "10:30", consequence: "停止交付" })) mark("withdraw");
  }}} />
</>);
