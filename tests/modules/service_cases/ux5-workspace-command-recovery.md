# UX5-SERVICE-DEV-9｜履約工作頁的未知命令

本卡接回 [UX5-SERVICE](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 UC-14，涵蓋 S14.1 履約登錄、S14.2 同案互動與交接，以及 S14.3 的回覆與既有結案入口。改動限於 [ServiceFulfillmentWorkbench.tsx](../../../apps/admin/src/features/service/ServiceFulfillmentWorkbench.tsx)、[專測](ux5-workspace-command-recovery.test.mjs) 和本文。母卡候選、共享 screens、結案元件、成本查詢和外部驗收維持原狀。

## 版本與分工

- 分支 `codex/ux5-service-dev-9`。開工 `git fetch origin` 後 HEAD 與 `origin/dev` 同為 `65150f284be21d81f58084cbb6fc1e25caa4d5e9`。以 `git merge-base --is-ancestor` 逐一核對 #194、#199、#204、#250、#252、#258、#272、#276 均退出 0。
- Supervisor 指定 release 的 `ai-status.sh list` 及逐卡 `show` 核對 38 張未完成卡，範圍重疊只有 backlog 母卡。Codex 是本卡唯一進行中的寫入者。原生 `validate_task_eligibility`、owner dispatch 與 `reviewer_eligible` 均通過，無前任 owner、舊候選或退修。Antigravity2 僅審查本候選。開工時沒有本卡遠端分支或 PR。舊 #66 與 #133 的工作頁與已合併 #74 同一 blob，#208 的工作頁與本次 base 同一 blob。
- 程式和測試 head 為 `be884e237f4088d976665c8ed17b589f3463c809`。之後僅補本文。含本文的完整 SHA 記於 PR head 和正式 handoff 的 `CANDIDATE_SHA`，獨審、CI 及合併由原流程記錄。
- 交接前再 fetch，`origin/dev` 已到 `00ceb9c2c1ba86427341765908fdf24a1b7baf34`。#278 只改 member_portfolio 及其測試。核對本機與遠端分支一致，當時尚無 PR、候選或 PR CI。保留原基準及已推送歷史。

## 正式入口與重播條件

[App](../../../apps/admin/src/App.tsx) 依 identity 建立 `authorizedFetch`。[ServiceWorkspaceCaseScreen](../../../apps/admin/src/screens/serviceWorkspace.tsx) 依路由取得案件 ID，切到「案件歷程」會卸載「處理與履約」。工作頁用登入 fetcher 作 WeakMap 鍵，按案件保存未決作業。切案或換登入會重建表單和頁碼。原請求只存在該登入的記憶體，無瀏覽器儲存或跨整頁重載恢復。相同 fetcher 和案件重新掛載後可接收仍在途的結果。

`CaseWorkbench.run` 在第一個 await 前上鎖。覆核文字只雜湊一次。不可變的原請求保存案件、租戶、客戶、版本、動作、本文與冪等鍵。`send` 沿用 [ServiceWorkspaceApi.recordFulfillment](../../../apps/admin/src/features/service/api.ts) 和 [FetchM13Api](../../../apps/admin/src/features/service_cases/api.ts) 六項既有命令。HTTP 408、5xx、斷線及無法解析的結果保留原筆。只有初次確定拒絕或確認成功才解除命令鎖。初次 401、403、404、412 會刷新案件。未知後的重播遭拒仍保留原筆，當拒絕涉及授權、資源或版本時，需洽主管核對。

「重讀原案件」只做 GET。沿用 [getCaseWithClosure](../../../apps/admin/src/features/service_cases/CaseDetail.tsx) 核對案件 ID、版本及 ETag，與互動、回覆及履約清單一併更新。讀取略過快取，失敗後移除舊比較。只有在最近一次未知結果之後開始且成功的讀取可供 `replayBlock` 核對。按下重送時再次檢查同一筆待處理命令。工作頁顯示原操作、版本與處理方式，不回顯原本文。版本不合、授權變更或找不到原草稿／核准紀錄時保持鎖定，請承辦人核對案件歷程、原筆回執或洽主管。沒有可靠的命令收據可由案件新版本反推出成功。

[OpenAPI](../../../api/openapi.yaml) 和 [M13 ServiceCaseService](../../../apps/api/src/modules/service_cases/service.py) 的 `_case_actions`、`_draft_actions`、`_run_command` 維持原狀。案件命令用原 ETag，草稿覆核用原草稿版本。伺服器以租戶、actor、operation 和鍵查找收據並比對請求指紋。身分與最終授權仍由伺服器負責。沒有契約、事件、資料表、migration、RBAC、部署或正式設定變更。

## 反例與驗收證據

專測以 Vite 編譯正式畫面，React 和 jsdom 操作原表單、分頁與按鈕。只在 fetch 邊界提供合成回應。`boundary.posts` 逐筆保存 path、案件 ID、If-Match、原始 JSON 字串及 Idempotency-Key，重播逐欄深比對。下列合成寫入數只計測試在斷線前接收的不同鍵，不代表資料庫實寫或真實通路回執。

| 情境 | 舊版重現 | 修正版與副作用 |
| --- | --- | --- |
| HTTP 408 | 重新填寫可送出 2 POST、2 鍵，If-Match 均為 `"3"` | 1 POST、1 鍵、0 合成寫入。重讀前無重送按鈕 |
| 提交後斷線，重讀取得 v4 | 同案同本文送出 2 POST、2 鍵。If-Match 從 `"3"` 換為 `"4"`，2 合成寫入 | 1 POST、1 鍵、1 合成寫入。顯示 v3、v4 及核對歷程提示 |
| 同版重讀 | 原版重讀直接解鎖，原鍵遺失 | 重讀增加 0 POST。即使改動 DOM 的摘要，手動重播合計 2 POST、1 鍵、同本文和版本。再遇 503 需重新核對，第三次仍沿用原鍵 |
| 切案、換登入、切分頁、連點及延遲回應 | 原版切案沿用 busy，切分頁則遺失命令 | 兩案分開保留，依 A、B、B、A 各重播原筆，另一登入 0 POST。同案原送與重播各連點只送 1 次。重掛載接到成功會讀到 v4 |
| 版本、權限或歸屬變更 | 重讀後可遺失鎖定與原筆 | 撤權、換租戶或客戶、版本變更、重讀 503 或 403 均無新 POST。權限查核失敗隱藏表單並保留重新整理入口 |
| 其餘六種工作頁操作 | 408 後無原筆可重讀，覆核重讀後失去原草稿請求 | 互動、指派、交接、建立草稿各檢查對應權限。覆核核對原草稿 ID、v7、內容、同案及草稿權限。排程核對原核准紀錄及案件權限。可重播時每種合計 2 POST、1 鍵，202 只顯示已記錄 |
| 確定拒絕及成功 | 原版 422 允許更正 | 422 後由使用者改 30 為 45 分鐘，再送 1 筆新命令。共 2 POST、2 鍵、1 次成功、更新至 v4。既有成本和結案測試均通過 |

首輪實測使用合成案 `00000000-0000-4000-8000-000000000001` 的 `/api/v1/service-cases/{case_id}/fulfillments`。原始 body 如下。時間由本機 Asia/Taipei 轉為 UTC。完整鍵僅為該輪測試隨機產生的合成值。

```json
{"occurred_at":"2026-12-01T02:15:00.000Z","minutes_spent":30,"outcome":"request_addressed","outcome_summary":"合成履約摘要","publication_id":null,"contract_service_id":"00000000-0000-4000-8000-000000000003"}
```

- 408 的兩個舊鍵為 `service_workspace:35a7e5aa-f1a1-4668-807e-9db919a65532` 與 `service_workspace:7a3f00d5-cfae-47a0-9e52-d69ef0ed698c`。
- 斷線後的兩個舊鍵為 `service_workspace:4ab62898-5276-4394-9ff7-12f0be621f36` 與 `service_workspace:1270c51e-9cbc-4e11-956b-2441b01e8450`。

### 前後版本與命令

以下使用 Node 22.23.5。專測指令為 `node --test tests/modules/service_cases/ux5-workspace-command-recovery.test.mjs`。窄測在 `--test` 後插入 `--test-reporter=spec --test-name-pattern="…"`。

| 版本 | 驗證結果 |
| --- | --- |
| `bd17fa19728356a5e0e30abbfb681439893e4130` → `8dd48ef53f68d7780a1b77fad9398dff4d90e5e0` | 僅加測試、產品碼同 base。408、斷線、同版重讀 3 敗退出 1 → 3 過退出 0 |
| `a0e727a302ac1c488327f0216659a024a6cc6dbf` | 七種操作及切換回歸 15 過退出 0。初版 202 斷言誤讀結案下拉選項，已限定實際 status，未計為產品缺陷 |
| `020dcd78f6ece41a34c21399cd4110065a837580` → `3ca09dd6c87f41a3ef2a74925d5e0bb4f2bcb505` | `upstream\|specialist\|refused replay` 窄測 3 敗退出 1 → 3 過退出 0。HTTP 408 本文誤報 400、專責資格移除、重播遭 412 後仍讀到同版，均阻擋新送出 |
| `3ca09dd6` 產品碼配最終專測 → `be884e23` | `strand the reader` 窄測 2 敗退出 1 → 2 過退出 0。無 detail 的 403 原本卡在載入中，字串格式的權限原本可被當成子字串命中。兩者均保留鎖定與重讀入口 |
| base 產品碼配最終專測 → `be884e23` | `git archive 65150f28 apps/admin` 匯至臨時目錄，連結相同 node_modules，以 `git show be884e23:tests/modules/service_cases/ux5-workspace-command-recovery.test.mjs` 放入同相對路徑。加 `--test-reporter=spec` 跑出 1 過、19 敗、0 略過，退出 1。多案在 408 失去重讀入口即停止。修正後 20 過、0 敗、0 略過，退出 0 |

### 最終程式與測試 head 的回歸

在 `be884e23` 執行下表。各命令退出 0，無失敗或略過，合計 326 項通過。

| 命令 | 通過 |
| --- | ---: |
| `node --test tests/modules/service_cases/ux5-workspace-command-recovery.test.mjs` | 20 |
| `node --test tests/modules/service_cases/ux5-cost-workbench.test.mjs` | 19 |
| `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` | 19 |
| `node --test tests/modules/service_cases/ux5-cost-http.test.mjs` | 10 |
| `python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/service_cases` | 244 |
| `python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_service.py qa/test_ui_registry.py` | 14 |

管理端在 `apps/admin` 執行下列檢查，`out` 為獨立的暫存目錄。TypeScript 7.0.2 及 Vite 8.3.8 均退出 0。建置 225 個模組，Vite 提示暫存輸出位於專案外，主 JS 969.19 kB 超出 500 kB 提示值。Python 3.12.3 的 Starlette TestClient 提示 httpx 相依將棄用。

```sh
node_modules/.bin/tsc -p tsconfig.app.json --noEmit --tsBuildInfoFile "$out/app.tsbuildinfo"
node_modules/.bin/tsc -p tsconfig.node.json --noEmit --tsBuildInfoFile "$out/node.tsbuildinfo"
node_modules/.bin/vite build --outDir "$out/dist"
```

交接前執行以下檢查。契約核對涵蓋 240 個操作、407 個 schema、64 個事件、447 個正例和 475 個反例。公開倉庫檢查為定向檢查。

```sh
python3 -B scripts/validate_contracts.py
python3 -B scripts/check_public_repository.py
git diff --exit-code 65150f28 HEAD -- api events database config apps/api apps/admin/src/screens apps/admin/src/features/service_cases apps/admin/src/features/service/api.ts
git diff --check 65150f28...HEAD
```

## 待驗界線

- 本次為首次送審。Antigravity2 對確切候選的獨立審查、同版 hosted CI 與合併，以 Supervisor 的候選紀錄為準。
- VM 未啟動服務、瀏覽器或 Docker Compose。未驗實機布局、鍵盤與讀屏、PG、真實通路或完整 UC-14。jsdom 的合成結果不提供外部驗收。實際對客發送、收據、成本來源、正式權限設定與原卡其他交付仍由 UX5-SERVICE 接回。
