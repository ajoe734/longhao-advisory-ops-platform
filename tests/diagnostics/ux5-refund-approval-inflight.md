# UX5-REFUND-DEV-3｜退款核決的同步連點與換案晚回覆

**同案核決仍在等待時，連點核准或先核准再拒絕，兩次點擊都進入 `onDecision`。** [完整診斷](ux5-refund-approval-inflight.test.mjs) 退出 1，17 案中 7 過、10 敗，取消、略過與待辦均為 0。另有換案沿用前案理由的情形。下表只計元件回呼，沒有量測 HTTP、持久化、退款執行或實際出款。

接回 [UX5-REFUND W01／W03](../../project/ux-v5-workpackets/UX5-REFUND.md) 的 [S16.2](../../docs/ux-v5/text/S16_2.txt)。W01 涵蓋原案與異人核決，W03 要求未知先查原件。這裡只驗待核階段。初次申請失聯由 [DEV-2](../modules/refund/ux5-refund-original-intent.md) 處理，核准後的 provider 查回仍由母卡另驗。

## 基準與重跑

- 分支 `codex/ux5-refund-dev-3` 快轉至開工時的 `origin/dev`，產品基準為 `0375f1fcc0f7352b6d6becb61078e492afd286b6`。DEV-2 [#369](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/369) 合併 `6a4818de528357b060ed33eddd78bdbdb3074d4d` 已在其歷史中。
- 最小重現 `0dd9c16e52dd98a6bb3bbd07e2bdf3f901d1b337` 跑下列完整診斷命令退出 1，當時只有單擊兩案過、核准起手的同步連點兩案敗。下表、篩選命令及回歸的實跑版為 `956784f75babcfcde40c12cc0d3b1799c3ec67d1`。交審版僅再加入本文，候選全 SHA 見同次 PR head 與 handoff。無產品修正版。
- 在工作樹根目錄執行，各命令獨立讀取退出碼。使用 Node v22.23.5、React／React DOM 19.3.1、JSDOM 26.1.0、Vite 8.3.8。乾淨環境依 [CI](../../.github/workflows/ci.yml) 以 `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund` 準備依賴，本輪使用既有安裝。無須啟動伺服器。

```sh
git merge-base --is-ancestor 6a4818de528357b060ed33eddd78bdbdb3074d4d 0375f1fcc0f7352b6d6becb61078e492afd286b6
node --check tests/diagnostics/ux5-refund-approval-inflight.test.mjs
node --test --test-reporter=tap tests/diagnostics/ux5-refund-approval-inflight.test.mjs
node --test --test-reporter=tap --test-name-pattern='^same turn approve then ' tests/diagnostics/ux5-refund-approval-inflight.test.mjs
node --test --test-reporter=tap --test-name-pattern='^(single |rejected Promise|late A completion|permission withdrawn|denied |blank reason)' tests/diagnostics/ux5-refund-approval-inflight.test.mjs
```

前兩條退出 0。完整診斷退出 1，十項失敗均為實際回呼序列與預期不同的 `ERR_ASSERTION`。只跑核准起手兩案退出 1，兩案均敗。只跑七個對照退出 0。必要 CI 的 Node 測試清單未包含 `tests/diagnostics/`，須明確執行完整命令。產品修復後沿用相同斷言重跑。

## 逐案結果

Vite 在記憶體編譯正式 [RefundApproval.tsx](../../apps/admin/src/features/finance_control/RefundApproval.tsx)。每案以 React `createRoot` 掛載於 JSDOM，經原生 input 事件輸入前後帶空白的理由，點實際按鈕。同步案例在一次 `act` 中連續呼叫兩次 `.click()`，中間不等待、不重繪、不結束 Promise。每次回呼各回傳獨立的受控 Promise，測試端不去重。TAP 印出預期與實際總數及有序參數，斷言逐筆核對案件、決定與去空白後理由。

A、B 為不同退款、付款及契約，皆為同租戶的 `approval_pending` v1。案件 ID 由渲染時的回呼閉包標記，元件實際只傳決定與理由。換案使用同一掛載實例依序顯示 A、loading、B。表中「准／拒」代表 `approve`／`reject`，預設 A 用 `CHECK_A`、B 用 `CHECK_B`。次數為各案累計，括號內為實際順序。

| TAP | 觸發情境 | 預期次數 | 實際次數與回呼 | 結果 |
| --- | --- | --- | --- | --- |
| 1 | 單擊核准 | 1 | 1（A准） | 過 |
| 2 | 同輪核准兩次 | 1 | 2（A准、A准） | 敗 |
| 3 | 同輪核准再拒絕 | 1 | 2（A准、A拒） | 敗 |
| 4 | 單擊拒絕 | 1 | 1（A拒） | 過 |
| 5 | 同輪拒絕再核准 | 1 | 2（A拒、A准） | 敗 |
| 6 | 同輪拒絕兩次 | 1 | 2（A拒、A拒） | 敗 |
| 7 | A 核准在途，跨輪重繪同案同版後拒絕 | 1 | 2（A准、A拒） | 敗 |
| 8 | 首次核准的 Promise 被拒，確認無自動送出，再手動重試並成功回覆 | 1 → 2 | 1 → 2（A准、A准） | 過 |
| 9 | A 在途，切 B 未填理由就點核准 | A 1、B 0 | A 1、B 1（A准、B准沿用 CHECK_A） | 敗 |
| 10 | 同上，在點 B 前讓 A 晚成功 | A 1、B 0 | A 1、B 1（A准、B准沿用 CHECK_A） | 敗 |
| 11 | 切 B 填新理由，A 晚成功後才核准 B | A 1、B 1 | A 1、B 1（A准、B准） | 過 |
| 12 | A、B 已各核准一次，兩案仍在途，再拒絕 B | A 1、B 1 | A 1、B 2（A准、B准、B拒） | 敗 |
| 13 | B 核准在途，A 晚成功，再拒絕 B | A 1、B 1 | A 1、B 2（A准、B准、B拒） | 敗 |
| 14 | B 核准在途，A 晚失敗，再拒絕 B | A 1、B 1 | A 1、B 2（A准、B准、B拒） | 敗 |
| 15 | 已填理由後撤除 `approve_refund`，兩鈕停用 | 0 | 0 | 過 |
| 16 | 切至 denied，顯示無權限，移除輸入與按鈕 | 0 | 0 | 過 |
| 17 | 理由只有空白，依次點兩鈕 | 0 | 0 | 過 |

第 9、12 案分別是第 10、13–14 案的未回覆對照。A 尚未回覆就能重現理由跨案和 B 的重複回呼，因此無法歸因於 A 晚回覆解除了 B 的鎖。第 8 案僅驗明確失敗後仍可手動操作，不能由此推論目前有鎖，也不授權未知結果重送。

## 原始碼定位與交接

| 驗收／觸發 | 正式依據 | 交由原卡驗證的界線 |
| --- | --- | --- |
| 1–8、12–14，同案最多一次 | [RefundApproval.submit](../../apps/admin/src/features/finance_control/RefundApproval.tsx#L23-L26) 只要理由非空就呼叫 `onDecision`，回傳型別為 void。兩鈕僅檢查權限與理由。 | 原卡唯一產品寫入者檢查核准、拒絕共用的同步防重入，舊案完成不得釋放新案在途操作。保留合法重試。 |
| 9–11，換案與理由 | 元件以 `useState` 保存理由。[RefundScreen](../../apps/admin/src/screens/operations.tsx#L433-L466) 掛載時未依 ID 設 key，[useViewState](../../apps/admin/src/shell/runtime.ts#L74) 在切換時重載。 | 核對換案後理由歸屬、B 新輸入與晚回覆隔離。測試沒有注入重掛或自行清空理由。 |
| 15–17，權限與契約 | [isAllowed](../../apps/admin/src/features/finance_control/viewState.ts) 讀 [Refund.allowed_actions](../../apps/admin/src/features/finance_control/types.ts#L86)。[M14](../../apps/api/src/modules/finance_control/service.py#L2611) 的 `_refund_actions` 依待核狀態、finance_checker 及異於製作人決定可用動作。 | 診斷注入正式 ViewState 形狀。伺服器仍須在 `approve_refund` 核對授權、異人、版本與狀態。 |
| 呼叫鏈與現行路由 | [operations.tsx 的 decide](../../apps/admin/src/screens/operations.tsx#L448-L458) 先 GET 原退款，再把最新 ETag、決定、理由及每次新建的 [冪等鍵](../../apps/admin/src/shell/runtime.ts#L50) 交給 [FetchM14Api.approveRefund](../../apps/admin/src/features/finance_control/api.ts#L72) 送至 `/approval`。成功重載，失敗由宿主捕捉。 | 本測試以 Promise 取代回呼邊界，未執行該宿主。第 8、14 案直接拒絕 Promise，與宿主捕捉錯誤後返回的行為有別。[registry](../../apps/admin/src/registry.json) 的 UI-29、UX4-15 經 [screens/index.ts](../../apps/admin/src/screens/index.ts) 指向 [FinanceRefundScreen／RefundDetails／FinanceCommandForm](../../apps/admin/src/screens/finance.tsx#L226)，需另驗正式路由。 |

## 回歸與保留驗收

```sh
PYTHONDONTWRITEBYTECODE=1 node --test --test-reporter=tap tests/modules/refund/ux5-refund-original-intent.test.mjs
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q -p no:cacheprovider tests/modules/refund tests/modules/finance_control/test_m14_uat.py
git diff --exit-code 0375f1fcc0f7352b6d6becb61078e492afd286b6 HEAD -- apps/ api/ database/ config/ events/ .github/
git diff --exit-code 956784f75babcfcde40c12cc0d3b1799c3ec67d1 HEAD -- tests/diagnostics/ux5-refund-approval-inflight.test.mjs
git diff --check 0375f1fcc0f7352b6d6becb61078e492afd286b6 HEAD
```

DEV-2 送核恢復回歸退出 0（五個子情境及上層共 6 過）。Python 3.12.3、pytest 9.2.0 的原意圖與 M14 回歸退出 0（20 過）。兩組各見一次 Starlette TestClient 的 httpx 棄用警告。使用合成資料與假供應商。三項 Git 檢查退出 0，交付僅本診斷及本文，無宿主、替代產品補丁、API／事件、migration、正式設定或 CI 修改。

交 Antigravity 對同一候選獨審診斷有效性。保留 LEDGER 共用範圍交接，原 UX5-REFUND 由取得唯一寫入權的 owner 修復、重跑並核對正式路由、原收據、版本與副作用。未啟動服務、瀏覽器或 Compose，未驗 PG、實機、外部金流、完整 UC-16 或 E2E。母卡的 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍須對其合併版另行驗收。
