# UX5-PRICING-DEV-11｜內部價值評估頁的 HTTP 宿主適配與作用域隔離

接回 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 S13.2 內部價值評估。母卡保留原交付與外部驗收；本卡只新增一個可注入 `fetcher` 的唯讀 HTTP 適配，讓正式 [ValueAssessmentPanel](../../../apps/admin/src/features/pricing/ValueAssessmentPanel.tsx) 經此適配讀取既有 [GET /api/v1/pricing/opportunities/{id}/assessment](../../../apps/api/src/modules/pricing/assessment_http.py)。不新增替代端點、不寫入、不自動降級資料，未改原卡、候選或 `ValueAssessmentPanel.tsx`／[api.ts](../../../apps/admin/src/features/pricing/api.ts) 本身。

## 版本與交付位置

- 分支 `claude/ux5-pricing-dev-11` ← `dev`，於指定 isolated worktree 內工作。`git fetch origin` 後確認 `git merge-base --is-ancestor f4abbcfe0a6ec16bf567a10ad92a8a85f4220e69 HEAD` 退出 0，即 [UX5-PRICING-DEV-10 #402](../../../apps/api/src/modules/pricing/composition.py) 的宿主注入組裝入口已包含在內。Dispatch 時 `git status` 僅有既有 `apps/admin/node_modules` 連結，無其他未追蹤或未提交內容。
- 首輪，無相鄰退修。三個新檔：[assessmentHost.ts](../../../apps/admin/src/features/pricing/assessmentHost.ts)、[DOM／HTTP 測試](ux5-assessment-http-host.test.mjs) 與本紀錄，皆在 `write_scopes` 內。完整候選 SHA 以本卡 handoff 與 PR head 為準。

## 宿主接合契約

`createAssessmentHostRead(fetcher: typeof fetch)` 回傳 `ValueAssessmentPanel` 既有 `AssessmentHost["read"]` 型別的函式，不改變面板本身一行程式碼：

| 責任 | 行為 |
| --- | --- |
| 請求 | 沿用既有 `GET /api/v1/pricing/opportunities/{caseId}/assessment`，帶 `If-Match: "{revision}"`、`cache: no-store`、`redirect: error`、`credentials: same-origin`，並轉送呼叫端的 `AbortSignal`。不送本文、不新增端點、不送除 GET 以外的方法。案件 ID 先核對 UUID 格式（沿用 [api.ts 的 validId](../../../apps/admin/src/features/pricing/api.ts)），格式錯誤直接回 `failed`，不發出請求。 |
| 拒絕存取 | HTTP 401／403／404／412（依序對應後端 `AUTHENTICATION_REQUIRED`、`ASSESSMENT_ACCESS_DENIED`、`ASSESSMENT_NOT_FOUND`、`STALE_ASSESSMENT`）一律回 `{kind:"denied"}`。這四種狀態都代表「此次請求的身分、指派或版本當下已不成立」，不可從狀態碼以外的訊號（例如案件 ID 看起來合法）推導為允許。 |
| 暫時失敗 | 其餘非 2xx（422、428、503 等）與傳輸例外一律回或拋出 `failed`，由面板既有重試機制處理，不在適配內重送。 |
| 未知來源 | 回應 `{"kind":"unknown"}` 原樣轉為 `{kind:"unknown"}`。 |
| 已授權 | 逐欄驗證 `case_id`、`identity_scope`、`revision`、`source_version`（可為 `null`）均為非空字串，`result` 為物件，且回應 `ETag` header 必須等於帶引號的 `revision` 欄位；任一項不符即視為來源損毀，回 `failed`，不冒充已授權。通過後把 snake_case 欄位投影為面板契約的 `caseId`／`identityScope`／`revision`／`sourceVersion`／`result`，欄位值全部來自本次回應，從不回填呼叫端的請求 scope——案件、身分或版本不符的檢查完全交由 `ValueAssessmentPanel.tsx` 既有的請求比對邏輯（`response.caseId !== caseId` 等）處理，本適配不重複或繞過該檢查。 |

## 逐項驗證

| 驗收項 | 原始碼依據與修改位置 | 情境與結果 | 命令與證據 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| 正式面板經新增適配讀取既有 assessment HTTP 路徑 | [assessmentHost.ts](../../../apps/admin/src/features/pricing/assessmentHost.ts) 的 `createAssessmentHostRead`；[ValueAssessmentPanel.tsx](../../../apps/admin/src/features/pricing/ValueAssessmentPanel.tsx) 未修改 | 合成 `fetcher` 記錄請求，掛載正式 `ValueAssessmentPanel` 並注入本適配的 `read`；單次 GET 命中 `/api/v1/pricing/opportunities/{CASE_A}/assessment`，帶 `If-Match` 與有效 `AbortSignal`，渲染出試算金額 | `test("authorized round trip ...")`：pass | 僅行程內合成 `Response`；未跑真實 HTTP 伺服器或瀏覽器 |
| 請求綁定案件與預期版本並傳遞 AbortSignal | 同上；`cache/redirect/credentials` 固定值 | 斷言 URL 含案件 ID、`If-Match` 等於帶引號的 revision、`cache:"no-store"`、`redirect:"error"`、`credentials:"same-origin"`、`signal instanceof AbortSignal` 且初始未觸發 | 同上測試 | — |
| 回應案件及身分作用域或版本不符時拒絕顯示 | `authorized()` 的逐欄投影（不回填請求 scope）＋面板既有比對 | 回應 `case_id`／`identity_scope`／`revision` 任一與請求不同，面板顯示「需要授權」且不含金額 | `test("malformed envelopes, a case/identity/revision mismatch ...")` 前三案例：pass | 面板側比對邏輯本身屬既有程式碼，未重寫，只驗證適配未繞過它 |
| 涵蓋拒絕存取與未知來源及暫時失敗後重查 | `DENIED_STATUSES`、`envelope()` | 401/403/404/412 皆顯示「需要授權」且無重試按鈕；`{"kind":"unknown"}` 顯示「來源未知」；503 與擲出例外的網路錯誤皆顯示「載入失敗」＋重試按鈕，點擊後第二次請求成功並顯示金額 | `test("access denial, ...")`、`test("unknown source ...")`、`test("a temporary failure (503) and a network error ...")`：pass | 未覆蓋 400／422／428 個別案例逐一斷言，統一歸類於「暫時失敗」的網路錯誤分支已驗證同一分流邏輯 |
| 換案或換身分後晚到回應不能顯示舊資料 | 適配轉送 `AbortSignal`；面板既有 `key={JSON.stringify(scope)}` 與 `if (!signal.aborted)` 守門 | 受控延遲 fetcher：換案時前次 `signal.aborted` 變 `true`；刻意讓該次「忽略 abort」仍回傳舊案資料，畫面維持載入中、不顯示金額；新案回應後才顯示新案金額；換身分同樣驗證一次；另一測試驗證 unmount 後前次延遲回應解析不造成殘留渲染 | `test("switching case or identity discards a late, abort-ignoring response ...")`、`test("cancellation during an in-flight read ...")`：pass | 僅合成延遲 Promise，未涉及真實網路時序或瀏覽器分頁 |
| 所有案例零命令寫入且交同候選獨審及必要 CI | 適配僅發 `method:"GET"`，無任何 POST/PUT/PATCH/DELETE 呼叫 | 全檔共用的呼叫紀錄 `allCalls` 於所有情境後統一檢查方法 | `test("no request ever uses a write method ...")`：pass。本機另以兩處突變（移除 ETag 檢查、縮小 `DENIED_STATUSES`）重跑同檔，分別在對應案例單獨失敗（7 過 1 敗、7 過 1 敗），確認測試有偵測力後已還原 | 獨審與必要 hosted CI 待 Antigravity 核對同候選 SHA，不由本機結果代替 |

## 可重跑檢查

Node 22.23.5、jsdom 26.1.0、React 19（沿用既有 `apps/admin` 相依）、Python 3.12.3、FastAPI 0.165.0，於本任務 worktree 根目錄執行。

```bash
# 新測試本身
node --test tests/modules/pricing/ux5-assessment-http-host.test.mjs
# 既有 pricing Node 測試（含既有 ValueAssessmentPanel 面板測試）合跑，確認零回歸
node --test tests/modules/pricing/*.test.mjs
# TypeScript
(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null)
# 既有 assessment HTTP／authority 後端測試（只讀依據，未改動）
PYTHONPATH=.:apps/api/src:tests/modules/pricing python3 -m pytest -q tests/modules/pricing/test_ux5_assessment_http.py tests/modules/pricing/test_ux5_assessment_authority.py
# 完整 pricing pytest 套件
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs tests/modules/pricing
```

- 新測試檔 8 過、0 敗、0 略，退出 0。合跑既有 pricing Node 測試共 68 過、0 敗、0 略，退出 0（含既有 `ux5-value-assessment-panel.test.mjs` 7 例、`ux5-fixed-quote-workbench.test.mjs` 等均不受影響）。TypeScript 無輸出、退出 0。
- 既有 Python assessment HTTP／authority 測試共 60 過、0 敗、0 略，退出 0，確認本卡未改動的後端契約與原假設一致。完整 pricing pytest 套件 263 過、32 略（既有需 hosted 雙連線 PostgreSQL 16+ 的案例）、0 敗，退出 0。
- `python3 scripts/check_public_repository.py` 針對 2053 檔退出 0。
- 未開發起任何開發伺服器、瀏覽器或 Docker Compose（依本機限制）；正式宿主組裝、UC-04 與實機驗收仍保留給母卡與外部驗收。
