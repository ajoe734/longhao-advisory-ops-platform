# UX5-PRICING-DEV-11｜內部價值評估頁的 HTTP 宿主適配與作用域隔離

接回 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 S13.2 內部價值評估。母卡保留原交付與外部驗收；本卡只新增一個可注入 `fetcher` 的唯讀 HTTP 適配，讓正式 [ValueAssessmentPanel](../../../apps/admin/src/features/pricing/ValueAssessmentPanel.tsx) 經此適配讀取既有 [GET /api/v1/pricing/opportunities/{id}/assessment](../../../apps/api/src/modules/pricing/assessment_http.py)。不新增替代端點、不寫入、不自動降級資料，未改原卡、候選或 `ValueAssessmentPanel.tsx`／[api.ts](../../../apps/admin/src/features/pricing/api.ts) 本身。

## 版本與交付位置

- 分支 `claude/ux5-pricing-dev-11` ← `dev`，於指定 isolated worktree 內工作。`git fetch origin` 後確認 `git merge-base --is-ancestor f4abbcfe0a6ec16bf567a10ad92a8a85f4220e69 HEAD` 退出 0，即 [UX5-PRICING-DEV-10 #402](../../../apps/api/src/modules/pricing/composition.py) 的宿主注入組裝入口已包含在內。Dispatch 時 `git status` 僅有既有 `apps/admin/node_modules` 連結，無其他未追蹤或未提交內容。
- 首輪，無相鄰退修。三個新檔：[assessmentHost.ts](../../../apps/admin/src/features/pricing/assessmentHost.ts)、[DOM／HTTP 測試](ux5-assessment-http-host.test.mjs) 與本紀錄，皆在 `write_scopes` 內。完整候選 SHA 以本卡 handoff 與 PR head 為準。

### 第二輪（Codex 退修）

Codex 對首輪候選 `252ef8c1a30baf2d9110cab76e7d4121225d9ef8`（PR #407，base `299c3674fa3d369df67d612580a862ca90c00475`）的獨審提出兩項 finding，記於下方「退修逐項紀錄」。兩項均只動 `assessmentHost.ts` 與測試檔本身；`ValueAssessmentPanel.tsx`、`api.ts` 及後端 `assessment_http.py`／`assessment_service.py` 全程唯讀，未修改一行。

## 宿主接合契約

`createAssessmentHostRead(fetcher: typeof fetch)` 回傳 `ValueAssessmentPanel` 既有 `AssessmentHost["read"]` 型別的函式，不改變面板本身一行程式碼：

| 責任 | 行為 |
| --- | --- |
| 請求 | 沿用既有 `GET /api/v1/pricing/opportunities/{caseId}/assessment`，帶 `If-Match: "{revision}"`、`cache: no-store`、`redirect: error`、`credentials: same-origin`，並轉送呼叫端的 `AbortSignal`。不送本文、不新增端點、不送除 GET 以外的方法。案件 ID 先核對 UUID 格式（沿用 [api.ts 的 validId](../../../apps/admin/src/features/pricing/api.ts)），格式錯誤直接回 `failed`，不發出請求。 |
| 拒絕存取 | HTTP 401／403／404／412（依序對應後端 `AUTHENTICATION_REQUIRED`、`ASSESSMENT_ACCESS_DENIED`、`ASSESSMENT_NOT_FOUND`、`STALE_ASSESSMENT`）一律回 `{kind:"denied"}`。這四種狀態都代表「此次請求的身分、指派或版本當下已不成立」，不可從狀態碼以外的訊號（例如案件 ID 看起來合法）推導為允許。 |
| 暫時失敗 | 其餘非 2xx（422、428、503 等）與傳輸例外一律回或拋出 `failed`，由面板既有重試機制處理，不在適配內重送。 |
| 未知來源 | 回應 `{"kind":"unknown"}` 時，先核對回應 `ETag` header 是否等於帶引號的請求 `revision`（後端 `_response()` 對 `unknown` 與 `authorized` 一律回同一把 `grant.revision` 當 ETag，`AssessmentService.read()` 也已強制 `expected_revision == grant.revision` 否則 412，故合法回應的 ETag 必與請求版本相符）；相符才轉為 `{kind:"unknown"}`，缺失或不符一律回 `failed`，不可能把未經版本核對的「來源未知」當成當前版本的結果顯示。 |
| 已授權 | 逐欄驗證 `case_id`、`identity_scope`、`revision`、`source_version`（可為 `null`）均為非空字串，`result` 為物件，且回應 `ETag` header 必須等於帶引號的 `revision` 欄位；任一項不符即視為來源損毀，回 `failed`，不冒充已授權。通過後把 snake_case 欄位投影為面板契約的 `caseId`／`identityScope`／`revision`／`sourceVersion`／`result`，欄位值全部來自本次回應，從不回填呼叫端的請求 scope——案件、身分或版本不符的檢查完全交由 `ValueAssessmentPanel.tsx` 既有的請求比對邏輯（`response.caseId !== caseId` 等）處理，本適配不重複或繞過該檢查。 |

## 逐項驗證

| 驗收項 | 原始碼依據與修改位置 | 情境與結果 | 命令與證據 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| 正式面板經新增適配讀取既有 assessment HTTP 路徑 | [assessmentHost.ts](../../../apps/admin/src/features/pricing/assessmentHost.ts) 的 `createAssessmentHostRead`；[ValueAssessmentPanel.tsx](../../../apps/admin/src/features/pricing/ValueAssessmentPanel.tsx) 未修改 | 合成 `fetcher` 記錄請求，掛載正式 `ValueAssessmentPanel` 並注入本適配的 `read`；單次 GET 命中 `/api/v1/pricing/opportunities/{CASE_A}/assessment`，帶 `If-Match` 與有效 `AbortSignal`，渲染出試算金額 | `test("authorized round trip ...")`：pass | 僅行程內合成 `Response`；未跑真實 HTTP 伺服器或瀏覽器 |
| 請求綁定案件與預期版本並傳遞 AbortSignal | 同上；`cache/redirect/credentials` 固定值 | 斷言 URL 含案件 ID、`If-Match` 等於帶引號的 revision、`cache:"no-store"`、`redirect:"error"`、`credentials:"same-origin"`、`signal instanceof AbortSignal` 且初始未觸發 | 同上測試 | — |
| 回應案件及身分作用域或版本不符時拒絕顯示 | `authorized()` 的逐欄投影（不回填請求 scope）＋面板既有比對 | 回應 `case_id`／`identity_scope`／`revision` 任一與請求不同，面板顯示「需要授權」且不含金額 | `test("malformed envelopes, a case/identity/revision mismatch ...")` 前三案例：pass | 面板側比對邏輯本身屬既有程式碼，未重寫，只驗證適配未繞過它 |
| 涵蓋拒絕存取與未知來源及暫時失敗後重查 | `DENIED_STATUSES`、`envelope()` | 401/403/404/412 皆顯示「需要授權」且無重試按鈕；`{"kind":"unknown"}` 僅在回應 `ETag` 等於請求 `revision` 時才顯示「來源未知」，缺失或不符改顯示「載入失敗」；503 與擲出例外的網路錯誤皆顯示「載入失敗」＋重試按鈕，點擊後第二次請求成功並顯示金額 | `test("access denial, ...")`、`test("unknown source renders distinctly ..., but only when its ETag matches the requested revision")`、`test("a temporary failure (503) and a network error ...")`：pass | 未覆蓋 400／422／428 個別案例逐一斷言，統一歸類於「暫時失敗」的網路錯誤分支已驗證同一分流邏輯 |
| 換案或換身分後晚到回應不能顯示舊資料 | 適配轉送 `AbortSignal`；面板既有 `key={JSON.stringify(scope)}` 與 `if (!signal.aborted)` 守門 | 改用真正「忽略 abort」的傳輸（見下方「退修逐項紀錄」finding 2）：換案、同案換身分、單獨換 revision、撤權（`allowed:false`）四種情境各自讓前次請求在切換當下仍在途；切換後故意延後、逐一手動 resolve 前次請求（帶各自獨有的 `source_version` 字串），斷言畫面從未顯示該字串或任何金額，僅後續新請求的回應能更新畫面；撤權情境另斷言面板維持「需要授權」 | `test("switching case, then identity, discards every late abort-ignoring reply ...")`、`test("switching only the revision discards a late abort-ignoring reply ...")`、`test("revoking access during an in-flight read discards a late abort-ignoring reply ...")`、`test("a transport that honors cancellation ...")`、`test("cancellation during an in-flight read never surfaces a late, abort-ignoring reply after unmount")`：pass | 僅合成 Promise，未涉及真實網路時序、瀏覽器分頁或真正的 `fetch()`／`AbortController` 互動 |
| 所有案例零命令寫入且交同候選獨審及必要 CI | 適配僅發 `method:"GET"`，無任何 POST/PUT/PATCH/DELETE 呼叫 | 全檔共用的呼叫紀錄 `allCalls` 於所有情境（含本輪退修新增的四個換案／換身分／換 revision／撤權情境）後統一檢查方法 | `test("no request ever uses a write method ...")`：pass。本機另以多處突變重跑同檔，確認測試有偵測力後已還原，見下方「退修逐項紀錄」 | 獨審與必要 hosted CI 待 Antigravity 核對同候選 SHA，不由本機結果代替 |

## 退修逐項紀錄（Codex 獨審 PR #407 第一輪，候選 `252ef8c1a30baf2d9110cab76e7d4121225d9ef8`）

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1. 未知來源跳過版本驗證：`assessmentHost.ts` 對 `{"kind":"unknown"}` 直接回 `{kind:"unknown"}`，未比對回應 `ETag` 與請求 `revision`，使面板顯示「來源未知」即便該回應其實是另一版本或遭竄改的 ETag。後端 `assessment_http.py:57-61` 的 `_response()` 對 `unknown`／`authorized` 一律把 `grant.revision` 放進 `ETag`，`assessment_service.py:116-117` 的 `read()` 也強制 `expected_revision == grant.revision` 否則 412；`test_ux5_assessment_http.py` 的 `get()`（第 56-60 行）因此斷言 `ETag == If-Match`——`unknown` 分支理應享有與 `authorized` 分支相同的版本保證，但舊版 `envelope()` 未落實。修改位置：`assessmentHost.ts:30-36`（`envelope()` 新增 `expectedRevision` 參數與比對）、`assessmentHost.ts:61`（呼叫端傳入 `scope.revision`） | 舊版（候選 `252ef8c1`）：`{"kind":"unknown"}` 帶 `If-Match:"read-1"` 的請求，回應 ETag 為 `"read-1"`（相符）、`"read-2"`（不符）、省略（缺失）三種情境，面板一律顯示「來源未知」——後兩種本不該被採信。修正版（本候選）：僅相符時顯示「來源未知」，不符或缺失改顯示「載入失敗」。本機以 `python3` 暫時還原 `envelope()` 為舊版邏輯重現：新測試第 158 行案例中「mismatched ETag」子案例由 pass 轉為 fail（`actual` 顯示仍為「來源未知」、`expected` 要求「載入失敗」），還原修正後 3 子案例全部回到 pass | `node --test --test-reporter=spec tests/modules/pricing/ux5-assessment-http-host.test.mjs`：11 過、0 敗、0 略，退出 0（命令見下方「可重跑檢查」）。突變重現：手動 patch `envelope()` 移除 ETag 檢查 → 同指令 10 過 1 敗（失敗於 `unknown source ... "mismatched ETag"` 斷言），退出 1；還原後重跑恢復 11 過 0 敗，退出 0 | 僅驗證 Node 行程內合成 `Response` 的 ETag header 比對；未另外對後端 `_response()` 的 ETag 產生邏輯做變更或重新測試（該段落本卡唯讀、未改動，既有 60 例 pytest 仍全過） |
| 2. 晚到回應測試與證據不符：舊版 `deferredFetcher()`（`ux5-assessment-http-host.test.mjs:89-95`）在 `AbortSignal` 觸發時立刻 `reject(abortError())`，使該筆請求的 Promise 已經 settle；之後測試在換案、換身分或卸載後對同一筆 `pending[i]` 呼叫 `.resolve(...)`，依 Promise 規格屬於對已 settle 之 promise 的二次呼叫，是不會有任何效果的 no-op，並非「忽略 abort 的傳輸真正延遲送達」。舊版第 187-224 行（換案／換身分）與 210-224 行（卸載後）兩個測試的敘述與既有文件因此與實際重現不符：斷言之所以通過，是因為 resolve 呼叫本身被規格忽略，而不是因為適配或面板真的讀取、比對並捨棄了舊回應。修改位置：測試檔新增 `cancelingFetcher()`（原 `deferredFetcher()` 改名，行為不變，供需要「传输本身会取消」語意的案例使用）與 `ignoringFetcher()`（真正不在 abort 時自行 settle，只由測試手動 `resolve`／`reject`），並重寫換案／換身分／換 revision／撤權四個情境與卸載情境的測試本體 | 舊版（候選 `252ef8c1`）：依上述重現，第 187-224 行測試對已因 abort 而 reject 的 `pending[0]`／`pending[1]` 再呼叫 `.resolve()` 為 no-op；本機以 Node REPL 直接重現「對已 reject 的 promise 呼叫 resolve 無任何可觀察效果」此 Promise 規格行為（非程式缺陷，而是測試用例未反映意圖）。修正版（本候選）：改用 `ignoringFetcher()`，`.resolve()` 第一次呼叫即為該請求唯一一次 settle，證實為真正的晚到回應；新增四個情境（換案、同案換身分、單獨換 revision、`allowed:false` 撤權）逐一驗證切換當下 `signal.aborted` 確實變 `true`，且稍後手動 resolve 的舊回應（以獨有 `source_version` 字串區分新舊）從未覆蓋畫面；另補一個使用 `cancelingFetcher()` 的測試，驗證真正會取消的傳輸在 abort 時 reject 也不會留下殘留的「載入失敗」畫面 | 同上 `node --test` 指令，11 過、0 敗、0 略，退出 0。突變重現（證明新測試確有偵測力，而非只是通過）：暫時移除 `ValueAssessmentPanel.tsx` 的 `if (!signal.aborted)` 守門「且」把面板 `key` 固定為常數字串（同時移除 remount 隔離與 signal 守門兩層防護）後重跑，11 過降為 8 過 3 敗（換案／換 revision／取消情境三個新測試各自在舊回應覆蓋畫面處失敗），確認新測試能偵測到此一防護被破壞；兩處暫時修改皆已還原，`ValueAssessmentPanel.tsx` 最終與候選 `252ef8c1` 完全一致（`diff` 無輸出） | 僅驗證單純移除 `key` 或移除 `signal.aborted` 守門「其中任一項」不足以讓新測試失敗（因另一層防護仍在），需同時移除兩層才會失敗；這代表目前兩層防護有重疊，但未進一步驗證兩者各自的獨立必要性，亦未改動 `ValueAssessmentPanel.tsx` 本身（寫入範圍不含該檔） |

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

- 第二輪：新測試檔 11 過（首輪 8 例 + 本輪退修新增 3 例：`switching only the revision ...`、`revoking access during an in-flight read ...`、`a transport that honors cancellation ...`；原「switching case or identity ...」與「cancellation during an in-flight read ...」兩例改寫後仍計 2 例）、0 敗、0 略，退出 0。合跑既有 pricing Node 測試共 71 過（68 + 3 淨增）、0 敗、0 略，退出 0（含既有 `ux5-value-assessment-panel.test.mjs` 7 例、`ux5-fixed-quote-workbench.test.mjs` 等均不受影響）。TypeScript 無輸出、退出 0。
- 既有 Python assessment HTTP／authority 測試共 60 過、0 敗、0 略，退出 0，確認本卡未改動的後端契約與原假設一致。完整 pricing pytest 套件 263 過、32 略（既有需 hosted 雙連線 PostgreSQL 16+ 的案例）、0 敗，退出 0。
- `python3 scripts/check_public_repository.py` 針對 2054 檔退出 0。
- 突變重現證據見上方「退修逐項紀錄」；兩輪均未開發起任何開發伺服器、瀏覽器或 Docker Compose（依本機限制）；正式宿主組裝、UC-04 與實機驗收仍保留給母卡與外部驗收。
