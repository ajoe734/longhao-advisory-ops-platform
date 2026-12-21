# UX5-DECISION-DEV-4 決策詳情命令防重

Codex2 在 `codex2/ux5-decision-dev-4` 開發，合併後由 [UX5-DECISION](../../../project/ux-v5-workpackets/UX5-DECISION.md) W01 接回 S05.2 詳情操作，W02 接回同案重送。保留 #130、#262、#340（含 `cd6fea21680abf318520b35476a6aa12de33be08`）與原卡外部驗收。

## 版本與重現

- Supervisor 查證基準 `90a5117d93fd14afa86fa371d5d6d3234b2a0e9e`。執行 `git fetch origin`、`git merge --ff-only origin/dev` 後 base 為 `2730a11cf12bb520bf14ed604cb1e2854e2649f2`，決策 UI 與決策測試在兩版間無差異。
- `3a2f095c7bdd8e7a48fde6cd1750e41b58806c20` 僅加入前兩案。下方第一條 Node 命令退出 1，0 通過、2 失敗、0 略過。兩次事件在同一個 React act 內觸發，舊 submit 讀到同一份 pending，重送按鈕也能再次進入 send。
- `5cd0503a3fc87279dee9aedcd2125bb86bd033c5` 修正後同命令退出 0，2 通過、0 失敗、0 略過。
- 程式與測試 head `6ad9715587e2b46e45139976b61cd308b12fcf36`。最後一筆僅加本文，候選完整 SHA 以 PR 與 handoff 的 CANDIDATE_SHA 核對，候選 checkout 可執行 `git rev-parse HEAD`。

[DecisionInbox](../../../apps/admin/src/features/decision/DecisionInbox.tsx) 以 fetcher 建立 DecisionApi，選案以 id 作 React key。[DecisionDetails.tsx](../../../apps/admin/src/features/decision/DecisionDetails.tsx) 沿用 API 實例和案件 id 分槽。DecisionActionForm.send 在 await 前呼叫 CommandSlot.acquire，空槽才發新鍵。重送須為槽內同一份已查詢的未知結果，沿用整份 Attempt。查詢和版本更新也核對槽內物件，避免舊畫面寫回過時狀態。保留 allowed_actions、選項、版本及 ETag 檢查。

## 驗收對照

[新增測試](ux5-command-slot-reentry.test.mjs) 以 jsdom 掛載正式元件和同次建置的 [DecisionApi](../../../apps/admin/src/features/decision/api.ts)。只用合成案例及假 fetch，逐筆比對 GET /api/v1/decision-cases/{id} 和 POST 同路徑的 /actions、If-Match、鍵及本文。計數依序為 GET／POST／新 UUID／onChanged，量測用戶端副作用。

| 觸發情境 | 位置與舊版證據 | 修正後具名案例順序與結果 |
| --- | --- | --- |
| 同輪提交與成功 | submit → acquire，舊版兩筆不同鍵 | 1 · 2／1／1／1，處理中再提交無效，成功清稿 |
| 未知後同輪重送 | canReplay → acquire，舊版同鍵重送兩筆 | 2 · 4／3／1／3，斷線和 503 後各須重查，重送 options 完全一致 |
| 跨案件與返回 | commandSlot，既有行為回歸 | 3 · 6／3／2／2，A 未完成時 B 可送，返回 A 仍鎖定，未知後重開沿用原鍵 |
| 412 | onStale，既有行為回歸 | 4 · 3／2／2／2，保留原因，確認後用 v2 新鍵 |
| 403 | onFailure，既有行為回歸 | 5 · 3／2／2／1，隱藏表單，重新授權後草稿已清空 |
| 權限與版本變更 | canReplay、版本 effect，既有行為回歸 | 6 · 4／1／1／3，ETag 不符或失權不能重送，升版後提示比對 |
| 同候選獨審與 CI | Antigravity、GitHub bus | 交接後待核對同 SHA 的 review、CI 及 merge |

## 本機檢查

Node v22.23.5、Python 3.12.3、pytest 9.2.0、TypeScript 7.0.2。在工作樹根目錄執行，直接用 node 列出具名案例。

```sh
node tests/modules/decision/ux5-command-slot-reentry.test.mjs
node tests/modules/decision/ux5-source-recovery.test.mjs
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/decision qa/test_ux_v4_decision.py tests/modules/pantheon_intake/test_uat.py qa/test_ux_v5_foundation.py::test_decision_and_pool_workbench_read_boundaries --tb=short
(cd apps/admin && node_modules/.bin/tsc -b --force)
git diff --check 2730a11cf12bb520bf14ed604cb1e2854e2649f2
```

上述五項退出碼皆為 0。新增 6 案、既有來源恢復 18 案、Python 118 案均全數通過，失敗與略過均為 0。Python 耗時 394.15 秒，Starlette TestClient 使用 httpx 有一則棄用警告。TypeScript 無診斷，diff 無空白錯誤。

無 API、事件、資料庫結構、migration、視覺設計或正式環境設定變更。未執行真實瀏覽器、外部來源、簽署或發布；未驗證真實後端副作用。既有命令槽的保存範圍仍限同一 DecisionApi 實例。
