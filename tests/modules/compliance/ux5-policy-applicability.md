# UX5-COMPLIANCE-DEV-3｜制度版本的現行適用與改版進度

接回 **UX5-COMPLIANCE** 的 W03、W04，對應 UC-18-C 第 3、4 步與 S18.3。進入後台 `#/compliance` →「制度版本」即可在收合的文件摘要核對兩版。展開同一文件可查歷史、退回理由與附件。公司核定、對客顯示及服務啟用分別依伺服器結果呈現。未改母卡或前作候選。

## 版本與修改範圍

- `codex/ux5-compliance-dev-3` 分支點與首次同步的 `origin/dev` 均為 `c80cd53d85c7afd5c504877590446c9b415e410b`。本卡首次開發，無前輪退修。
- [#142 命令恢復](ux5-command-recovery.md) 候選 `6e7eb32218562bc05d30c010743450460e301d03`，合併 `1b83e503bc39a4fc10c958fd936747ad94381d8d`。[#157 撤回影響](ux5-withdrawal-impact.md) 候選 `b29bc9caf052583d4e65f660fdbbd696123767cf`，合併 `4fa14736e32f7537b57f834c35e5d3409b93de8e`。核對各自候選與合併後的法遵前端及測試目錄，內容一致。兩次交付間僅變動 Materials 與撤回專項，#157 至本輪基準無差異。
- 產品與測試提交 `f8ea344cd853bdb9ed5d7301e172f86b08622fef`。僅改 [Policies.tsx](../../../apps/admin/src/features/compliance/Policies.tsx)，新增 [App 測試](ux5-policy-applicability.test.mjs)、[HTTP 測試](test_ux5_policy_applicability.py) 和本文。含本文的完整候選 SHA 記於本卡 PR 說明及同代 handoff 的 `CANDIDATE_SHA`，由本機 HEAD、遠端分支與 PR head 三方比對。

## 判定來源

- `App.tsx` 依身分掛載畫面並建立 `authorizedFetch`。由 `screens/compliance.tsx` 的 `ComplianceScreen` 傳入 API 及 actor ID。`Policies` 沿用 `forms.tsx` 的 `useCommands` 讀取 `GET /api/v1/compliance/policies`。載入、失敗、拒絕時不保留舊適用結論。
- `api/openapi.yaml` 的 `CompliancePolicyBoard`、`CompliancePolicyLine`、`CompliancePolicyVersion` 與前端 `api.ts` 提供服務、文件、版次、狀態、摘要及時間。後端 `apps/api/src/modules/compliance/service.py` 的 `_propose` 按版次追加，`_policy_decide` 只允許異人決定最後一筆待審版，核准時才取代前版。`policy.py` 的 `effective_references` 只採用 `approved`，`_use` 把當次引用寫進使用紀錄。
- `DocumentLine` 只列同服務、同文件的唯一核准版。最新一筆屬於 `submitted` 或 `returned` 才列為改版。`VersionSummary` 列出 `revision`、`state`、`change_summary`、完整 `revision_sha256` 及合成生效資訊。核准時間取 `effective_at`，缺值明示未提供，待審與退回均尚未生效。既有原件與 `DecisionRecord` 留在版本歷史。
- `gate.py` 的 `ServiceCapabilityGate.status` 另查公司核定來源。合成核准不開正式權限。仍由 `canPropose`、`canDecide`、`ActionForm` 依身分、最新版本和 `allowed_actions` 提供原有命令。`http.py` 及命令匯流排負責租戶、職務、版本、冪等與稽核。未新增核准入口或修改 API、事件、資料庫、權限與遷移。`database/proposals/ux-v4/compliance/001_compliance.sql` 的版本及使用引用為既有提案，本輪沒有套用。回退可還原摘要顯示，已存紀錄不需轉換。

## 逐項重現和驗證

| 觸發與驗收 | 原始碼與修正 | 實際結果與證據 | 界線 |
|---|---|---|---|
| v1 已核准而 v2 待審或退回 | `DocumentLine` 以兩列取代最新一版摘要 | 僅加測試的 `f7b37399d0e67ec05109f2e6a1bff264187f30aa` 對基準 App 跑下表 Node 專項，退出 1，兩例均失敗。實際為「服務契約 · v2 待法遵覆核 · 公司核定 TBD」或「服務契約 · v2 退回補正 · 公司核定 TBD」。`3777c2734c7ea95e013bbb32883c6e8f753a9a08` 重建後同兩例退出 0。最終 Node 7、8 驗兩版、時間、退回理由與唯一原覆核表單。 | HTTP 回應為合成資料。 |
| 核准版切換，歷史與引用不變 | `_policy_decide`、`_use` 與版本明細 | HTTP `approve-v2`、`return-v2-approve-v3` 分別驗直接核准及退回補正。自審 403，直接核准退回版 409。v1 僅狀態改為 `superseded`，退回紀錄保留。每次使用均逐筆比對四份文件的版次與完整摘要，最後 GET 核對全部歷史回執。Node 2、3 核對舊證據及舊退回版未再次列為待辦。 | 走 FastAPI TestClient、實際命令與記憶體 store，合成素材使用。 |
| 尚無核准版、載入、503、無效看板、403 及恢復 | `useCommands`、`DocumentLine` | Node 1、5 驗無版本、首次送審及退回、重讀期間、錯誤與撤權清除，恢復後重列。HTTP 缺適用制度時使用被拒 409。 | 全部 8 個 App 案例監看所有非 GET 請求，含附件及命令，共 0 次。 |
| 文件版本歸屬不一致 | `DocumentLine` 隔離該文件並提示重讀 | 在 `99ff4d4e32aa31ba73e7c87f7f8eec0e5aeedc01` 的 App 加入最終 Node 6，使用 `node --test --test-name-pattern='inconsistent document' tests/modules/compliance/ux5-policy-applicability.test.mjs` 退出 1，跨服務 v1 仍誤列為現行。修正後驗跨服務、跨文件、兩個核准版及缺版本陣列，復原後才顯示原命令。 | 刻意注入不一致的讀取結果。 |
| 合成核准、公司核定及個別用途 | `Policies` 保留服務層級三項結果 | Node 2、4、7、8 及 HTTP 核對 TBD 仍關閉，另一服務僅允許顯示時啟用仍關閉。 | 正式公司核定來源與訓練、申報、過渡方案另驗。 |
| 受影響回歸與交接 | 見下表與候選 PR | 指定 Claude 獨審。依候選流程記錄相同 SHA 的 CI、實際 checkout、審查與後續 merge SHA。 | 本機結果不抵獨審、CI、合併或母卡驗收。 |

## 本機實跑

在上述產品與測試提交的工作樹根目錄執行，Node 22.23.5、Python 3.12.3，Python 先設定 `export PYTHONPATH=.:apps/api/src`。下表測試均為 0 失敗、0 跳過，專項包含在模組數量內。

| 命令 | 退出碼 | 結果 |
|---|---|---|
| `npm run build --prefix apps/admin` | 0 | TypeScript 與 Vite，209 模組。主檔 `index-CbpnHaDX.js` 的 SHA-256 為 `b8c8d1e54331efcc9c6d3822e8fb9e511e61f6c164383f152c9e35ed3f7c9d7e`。 |
| `node --test tests/modules/compliance/ux5-policy-applicability.test.mjs` | 0 | 8 通過。 |
| `node --test tests/modules/compliance/*.test.mjs` | 0 | 31 通過，含命令恢復 15、撤回影響 8、制度適用 8。 |
| `node --test apps/admin/tests/foundation.test.mjs` | 0 | 107 通過。 |
| `python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance/test_ux5_policy_applicability.py` | 0 | 2 通過。 |
| `python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance/` | 0 | 6 通過，命令恢復、撤回影響、制度適用各 2。 |
| `python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_compliance.py` | 0 | 13 通過。 |
| `git diff --check c80cd53d85c7afd5c504877590446c9b415e410b..HEAD` | 0 | 無空白錯誤。 |

Vite 提醒主 JS 超過 500 kB，pytest 有 Starlette TestClient 使用 httpx 的既有棄用警告。沿用工作樹預置的 admin 依賴連結，未改相依套件或鎖檔。

App 以 jsdom 從 `apps/admin/dist/index.html` 載入正式建置，僅替換 HTTP 邊界。未在 VM 啟動開發、預覽、瀏覽器測試伺服器或 Compose。未在本機執行 PostgreSQL 或實機版面驗收。完整 UC-18、1440×900 瀏覽器、正式公司核定與外部使用或撤下回執仍由母卡驗收。未對真實客戶、外部服務或外部專案執行操作。
