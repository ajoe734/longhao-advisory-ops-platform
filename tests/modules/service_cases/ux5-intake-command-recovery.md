# UX5-SERVICE-DEV-10｜受理防重入與未知結果恢復

接回 [UX5-SERVICE](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 UC-14 服務與客服佇列。[ServiceWorkspaceQueueScreen](../../../apps/admin/src/screens/serviceWorkspace.tsx) 在 service_agent 有可用頁面時掛載 [CaseIntake](../../../apps/admin/src/features/service/CaseIntake.tsx)。沿用 panel、表單、按鈕及文字警示。另改 [正式元件專測](ux5-intake-command-recovery.test.mjs) 和本文。母卡、screens、共享契約與外部系統無異動。

## 版本及驗證方法

- 分支 `codex2/ux5-service-dev-10` 從 dev `3d12389022f686350618fd5f19bc7afb23fd6c5c` 開發。已含 DEV-9 `4fb3d73cf9ce9f8346fc91a9ec540b435ad024ec`，祖先檢查退出 0，兩版 CaseIntake 相同。再次 fetch 時 dev 前進至 `bc4839f69c130f21815aeb50555676d946c53f7b`，僅歸屬釋出相關變更。未查到本分支既有遠端、PR 或 CI，保留開發基準。
- A 為上述 dev 基準。B 為 `b11fee90bfec898456d6bd63be91b9bc60fe95ad`。C 為 `fc99e94e031c6166648832e7338bc04f78e1572c`。C 後只補本文，完整候選以 PR head 和 handoff 的 CANDIDATE_SHA 為準。
- Node v22.23.5，專測命令 `node --test --test-reporter=spec tests/modules/service_cases/ux5-intake-command-recovery.test.mjs`。以 git archive 取 A 的 apps/admin，在暫存目錄套 B 專測與相同 admin 相依，退出 1，2 過 9 敗。B 配 B 專測在全組 79 過，退出 0。B 配 C 專測新增 429 和重送遭拒提示斷言，退出 1，8 過 4 敗。C 配 C 專測退出 0，12 過，均無跳過。
- Vite 編譯原元件，React 與 jsdom 掛載，使用 requestSubmit 及實際按鈕。只替換 fetch 傳輸。正式 ServiceWorkspaceApi.cases → FetchM13Api.createCase → POST /api/v1/service-cases。測試逐筆比較路徑、Idempotency-Key 和原始 JSON。合成提交集合依鍵計數，未測真實資料庫寫入。

| 觸發與驗收 | 實作依據 | 專測結果 | 限制 |
| --- | --- | --- | --- |
| 同輪雙送、等待中及成功後再送 | IntakeForm.onSubmit 在 await 前設定 sending | A 失敗，C 全程 1 POST | jsdom |
| 提交後斷線 | unresolved 保存凍結本文及原鍵，手動重送 | A 失敗，C 2 POST、1 個唯一鍵、0 GET，回執導向原案 | 合成回執 |
| 408、503、缺案號，改值後重送遇 403 | disabled 加原命令快照，拒絕不解除未知狀態 | A 三敗，B 缺重送拒絕提示，C 三案均 3 POST 同鍵同本文、0 GET | 無獨立收據查詢 |
| 首次明確拒絕後修正 | M13ApiError.problem.status 依 OpenAPI 分流 | 422 在 A、C 均可修正，429 在 B 鎖住，C 提示稍後再送。兩者均留值、手動修正換鍵 | 客戶端未暴露 Retry-After 秒數 |
| 卸載、換 API 後遲到成功或失敗 | useLayoutEffect 清除 active，依 API 更換表單實例 | A 四案中三敗，C 四過，舊結果無導頁或新警示，新 API 可獨立建案 | API 物件為隔離邊界 |
| 同 API 佇列換頁後重掛 | WeakMap 依 API 保存未決命令 | A 失敗，C 恢復同意與活動證據、通路、優先度和本文，無自動重送，手動重播成功後清除 | 僅記憶體，整頁重載或新 API 不恢復 |
| 同版獨審及 CI | PR 與候選流程 | 交 Antigravity 獨審，CI、合併待記錄 | 母卡年度義務分流、真實供應者及完整營運驗收保留 |

[OpenAPI](../../../api/openapi.yaml) 的 create_service_case 要求冪等鍵。[ServiceCaseService._run_command](../../../apps/api/src/modules/service_cases/service.py) 以租戶、actor、操作與鍵查收據，核對本文指紋。授權仍歸伺服器。未新增查詢端點、持久化、migration、事件、正式設定或部署。VM 未執行瀏覽器、PG 或外部驗收。

## 整體回歸

| 命令 | 版本與結果 |
| --- | --- |
| `node --test --test-reporter=spec tests/modules/service_cases/*.test.mjs` | C 退出 0，80 過，含上述 12 項，0 敗、0 跳過 |
| `npm --prefix apps/admin run build` | C 退出 0，tsc -b 和 Vite 8.3.8 成功，主 JS 976.38 kB 超過 500 kB 警告 |
| `python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/service_cases` | Python 3.12.3，B 啟動、C 時結束，兩版 Python 與 API 相同。退出 0，244 過、0 敗、0 跳過，Starlette TestClient 使用 httpx 的棄用警告 1 則 |

## PR #294 退修 1A–1C（Antigravity）

審查來源為 UX5-SERVICE-DEV-10 的 REVIEWED_SHA `cb279fe42048484c22dcf90617d0d19fd9bc91e7`。分支基準仍為 A，fetch 後 origin/dev 的 bc4839f6 僅改歸屬模組與 operations 畫面，PR 可合併，未重寫或重套 DEV-9。D 為只補測試的 `9b1dd997f4869c1499e52578564026c63676a220`（產品碼同退修版），E 為 `10ac2b3bf909d073ad3584b4c9e101bcf1190950`，其後僅更新本文。

正式宿主 ServiceWorkspaceQueueScreen 以 fetcher 記憶 API，loading 期間 page 為空而拆下 CaseIntake。六個 queue resolves 測試直接在上述 React 測具切換 null 與同 API 的正式元件，合成傳輸控制 POST 結算時點。未操作宿主分頁按鈕或啟動瀏覽器。沿用上列 Node 版本及專測命令，D 退出 1（13 過、5 敗），加 `--test-name-pattern='queue resolves'` 退出 1（1 過、5 敗），E 專測退出 0（18 過），均無跳過。

| 觸發與驗收 | 原始碼及修正 | D → E | 限制 |
| --- | --- | --- | --- |
| 1A 進行中重掛再雙送 | CaseIntake.sessions 依 API 保存 pending，IntakeForm 比對命令狀態並在 await 前同步設 sending | 201、422、503 三組均 2 POST → 各 1 POST；受理中禁用按鈕與欄位 | 同一 API 記憶體內 |
| 1B 首次 422 | catch 先清除 session.pending，active 只限制原表單提示 | 卸載時拒絕後誤鎖 → 可編輯，重掛後才拒絕亦保留主旨，修正換鍵 | 卸載期間已拒絕不另存草稿 |
| 1C 有案號的 201 | 成功通知同 API 監聽者重設表單，僅原掛載仍有效時導頁 | 卸載時成功後誤鎖 → 兩種時序皆無導頁、無舊主旨，可新鍵受理 | 合成成功回執 |
| 503、重播拒絕及前輪驗收 | update 在無掛載時仍保存 unknown，讀取 failure.problem?.status | 卸載期間 503 兩版均可原鍵原文重播，E 重掛後才收到 503 也可恢復。前輪 12 項均通過，含換 API 隔離、同輪防重、缺案號、408、斷線、拒絕重播、422 與 429 | 非物件錯誤防護僅核碼，未獨立注入 |
| 同版審查與 CI | PR #294 後續 handoff 的完整 SHA | 待 Antigravity 與 hosted CI 核對 | 不沿用舊候選 CI，母卡驗收與前述外部限制維持 |

E 使用上方「整體回歸」三條相同命令。Node 86 過（含專測 18），Python 3.12.3 共 244 過（264.90 秒，Starlette TestClient 棄用警告 1 則），兩組皆 0 敗、0 跳過。admin build 的 tsc -b 與 Vite 8.3.8 成功，主 JS 976.58 kB 觸發 500 kB 警告。三條命令均退出 0。執行期間僅補本文，無契約、migration 或正式環境設定變更。
