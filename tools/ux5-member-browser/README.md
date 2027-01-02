# UX5-MEMBER 固定產品版收證

本工具接回 [UX5-MEMBER 工作包第 4 節](../../project/ux-v5-workpackets/UX5-MEMBER.md) 與 [流程](../../project/reviews/2026-12-15-ux5/flow-acceptance.json)、[畫面](../../project/reviews/2026-12-15-ux5/screen-acceptance.json) 清單。DEV-15 只改本目錄五個檔案及 [workflow](../../.github/workflows/ux5-member-browser.yml)（接續 DEV-14 合併版 `42f437e2a5eee1d2d60ac67533b2b80d7e1fadfd`）。產品、資料庫、共用測試、API、事件與權限契約均無變更，無 migration。

## 唯一正式入口

同庫往 `dev` 的 PR 與 `workflow_dispatch` 皆會執行完整收證流程（`init`、`bind`、管理端建置、`capture`、`verify` 與原件上傳）；fork PR 不執行。工作流只有 `contents: read` 權限，所有 actions 固定完整 SHA，不使用 secrets，兩次 checkout 都不留認證。

- **固定產品版（`PRODUCT_SHA`）**：`72ec973a42b4e3a4f9af4533e1ce490bb896a286`（#794，已確認 `7038daa9aab7cccf21764dd733e3baec71106b9c` 與 `72ec973a42b4e3a4f9af4533e1ce490bb896a286` 皆在 `origin/dev` 歷史內），與工具 SHA（`TOOL_SHA`）分開記錄與核對。`workflow_dispatch` 預設使用此版，亦可明確指定其他已在 `origin/dev` 歷史上的完整 40 碼 SHA。
- **雙瀏覽器矩陣（各自成包、不混輪）**：
  - `linux-chrome`：`ubuntu-24.04` + Google Chrome，1440×900，`zh-TW`，artifact 名稱 `member-linux-chrome-$TOOL_SHA-$RUN_ID-$ATTEMPT`。
  - `windows-edge`：`windows-latest` + Microsoft Edge，1440×900，`zh-TW`，artifact 名稱 `member-windows-edge-$TOOL_SHA-$RUN_ID-$ATTEMPT`。
- 兩平台共用同一份 20 案、66 步清單與四畫面共 20 個專屬狀態判定；每個專屬狀態僅允許 `passed`、`failed` 或 `not_run` 且必附原因。

```sh
gh workflow run ux5-member-browser.yml --ref "$TOOL_REF" -f product_sha="$PRODUCT_SHA"
gh run download "$RUN_ID" -n "member-$LANE-$TOOL_SHA-$RUN_ID-$ATTEMPT" -D "$EVIDENCE"
```

在對應工具 checkout 核驗下載原件。另備乾淨的同庫產品 checkout，HEAD 必須等於指定產品 SHA，且要有包含此版的 `origin/dev` 歷史。核驗不啟動服務。

```sh
# 嚴格核驗：產品失敗、缺件、錯版、混輪、略過、副作用非零或圖檔損壞均退出非零
python3 tools/ux5-member-browser/run_member.py verify "$EVIDENCE" \
  --product "$PRODUCT_DIR" --product-sha "$PRODUCT_SHA" --tool-sha "$TOOL_SHA" \
  --run "$RUN_ID" --attempt "$ATTEMPT" --lane "$LANE"

# 完整性與缺口摘要：驗證原件完整性、圖檔、綁定與副作用為零，但不將產品失敗寫成驗收通過
python3 tools/ux5-member-browser/run_member.py inspect "$EVIDENCE" \
  --product "$PRODUCT_DIR" --product-sha "$PRODUCT_SHA" --tool-sha "$TOOL_SHA" \
  --run "$RUN_ID" --attempt "$ATTEMPT" --lane "$LANE"

# 產生含 SHA-256 摘要封印的 README 紀錄區塊（原件毀損、錯版或副作用非零時拒絕輸出）
python3 tools/ux5-member-browser/run_member.py record "$EVIDENCE" \
  --product "$PRODUCT_DIR" --product-sha "$PRODUCT_SHA" --tool-sha "$TOOL_SHA" \
  --run "$RUN_ID" --attempt "$ATTEMPT" --lane "$LANE"
```

### 兩段提交（收證提交 A + README-only 紀錄提交 B）

比照 [ux5-delivery-windows.yml](../../.github/workflows/ux5-delivery-windows.yml)，因固定產品版 `72ec973a` 尚有產品缺口，同庫 PR 收證工作流在收集提交上必然維持紅燈並上傳全部原件；採兩段提交讓審查與 CI 不會被其他工作流的紅燈卡住：

1. **收證提交 A**：包含工具或工作流變更。`check-skip` 回傳 `skip=false`，雙平台（`linux-chrome`、`windows-edge`）完整執行 `init`、離線回歸、`product` 檢出、`bind`、建置、`capture`、`verify`（產品失敗維持非零）、原件上傳與 `record` 輸出。
2. **紀錄提交 B**：只改本檔，將同一輪（同 A、同 run、同 attempt、各自不同收據 SHA-256）兩個平台的 `record` 區塊原樣貼入檔末「收證紀錄」。`check-skip` 僅在下列條件**全部成立**時略過重複收集，否則一律重收：
   - 事件為 `pull_request`（`workflow_dispatch`、`push` 等一律重收）；
   - 工具 checkout 為完整非淺層歷史且 `HEAD` 等於 `TOOL_SHA`；
   - 本檔恰含 `linux-chrome` 與 `windows-edge` 各一個 `<!-- evidence ... -->` 區塊、摘要相符、表頭與計數／案例／20 個專屬狀態／副作用（`0 / 0 / 0`）／產品狀態與 `verify` 退出碼彼此自洽，且產品 SHA 為 `72ec973a42b4e3a4f9af4533e1ce490bb896a286`；
   - `A` 是 `HEAD` 的祖先且 `A != HEAD`，`A..HEAD` 的差異**只有** `tools/ux5-member-browser/README.md`。

**略過不算通過。** 紀錄提交 B 上仍會無條件執行 `test_member.mjs` 與 `test_receipt.py` 離線回歸，並在 `GITHUB_STEP_SUMMARY` 明列 A 的產品狀態、收據摘要與全部失敗項。

- `init` 先列出全部未跑項。驗證輸入格式後在獨立目錄檢出產品，`bind` 比對兩個 HEAD、提交 tree、索引與受版控內容，檢查產品是 `origin/dev` 的祖先，並記錄 `lane/platform/browser`。工具目錄的 jsdom 回歸在記憶體編譯管理端。收證另在產品目錄安裝獨立依賴，直接建置該版管理端。執行前後重驗，無組裝或改寫產品步驟。
- `capture` 在 GitHub 託管 runner（Ubuntu Chrome / Windows Edge）以產品自己的 FastAPI、身分、會員模組、fixture 及 `admin/dist` 執行。每案重新建立 test 世界。瀏覽器只連 loopback，停用 service worker、阻擋 WebSocket，逐筆放行預定會員命令。身分選單遮罩，原件保留合成角色、契約、路由、請求、關聯 ID、回應摘要、命令前後版本、冪等鍵摘要與回讀。禁止報告簽署、啟用發布權限與實際發送。
- `receipt.json` 為分項報告，列出 `summary`（案例／步驟／專屬狀態各分母與 `passed/failed/not_run` 計數及副作用總計）、六條流程、20 案、四畫面各五個專屬狀態（`status` 僅 `passed`/`failed`/`not_run` 並附 `reason` 與 `images`），以及 66 項操作與原件索引。`binding.json` 獨立記錄 `product_sha/product_tree/tool_sha/tool_tree/run/attempt/lane/platform/browser`。逐案 `UX5-UC-*.json` 含樣本、版本、副作用及失敗資訊（含產品失敗時仍記錄 `effects` 與第一個失敗原因）。每步 `<案例>.<操作>.json` 記錄瀏覽器種類與版本並對應同名 PNG。另保留 `build.log`、`product.log`、`product.xml`。失敗也上傳全部已取得原件，保留 14 天。
- `verify` 逐案重建報告。產品測試須逐 ID 各通過一次，缺案例、skip、空樣本、錯版、混輪、錯瀏覽器、失敗、異常副作用、原件增減、錯圖摘要或損壞 PNG 均不通過。`inspect` 僅驗證原件完整性並輸出分項摘要（含 `verdict: "product_failed_integrity_only"`），不得寫成驗收通過。原件來源須另核對同次 Actions run、job 結論及 artifact。不得把格式測試、HTTP 回讀或未經檢視的圖片當成畫面通過。

### 固定產品版 `72ec973a` 基準與實測缺口狀態（DEV-15）

在 `72ec973a42b4e3a4f9af4533e1ce490bb896a286`（已含 UX5-RESEARCH `7038daa9` 與 UX5-SUBSCRIPTION `72ec973a`）核讀原始碼並實測 DEV-14 所列五項基準缺口，另於實測發現隱私刪除交接缺口（G6，與 G1 `member_portfolio_consumer` 未接線直接相關）。全部缺口皆仍存在；本工具不在工具層補接產品服務，亦不放寬斷言，保留失敗供原負責人整批接回。

| 缺口 | 固定版 `72ec973a` 核查位置與根因 | 影響案例／步驟／狀態 | 接回卡號 |
|---|---|---|---|
| G1 M02 會員服務與消費者未接線 | `apps/api/src/modules/contracts_entitlements/plugin.py`（L113–L133）建立 `MemberPortfolioService` 未注入 `executions`/`benchmarks`/`delivery_stages`，`world.bind(...)` 未登錄 `member_portfolio_service` 與 `member_portfolio_consumer` | `10-A-N01`（`consumer`）、`10-B-N01`、`10-B-E02`、`10-B-E03`、`10-C-N01`、`10-C-E01`、`10-C-E02`、`10-C-E03`（`S10.2` 送達未讀／未提供執行資料／資料不完整） | `UX5-SUBSCRIPTION` |
| G2 `EntitlementsScreen` 未將契約營運導向會員模式 | `apps/admin/src/screens/onboarding.tsx::EntitlementsScreen`（L741–L747）僅導向 `member`、`member_portfolio_advisor`、`member_portfolio_supervisor`，未含 `contract_operator`，落入 `EntitlementDirectory` | `09-A-N01`（`contract`）、`09-C-N01`（`remaining`） | `UX5-SUBSCRIPTION` |
| G3 決策 API 與 S10.1 缺會員快照 | `apps/api/src/modules/decision/member_portfolio.py::MemberPortfolioBinding.versions()` 未回傳 `source_snapshot_id`；`apps/admin/src/features/decision/DecisionDetails.tsx` 未渲染「會員資料快照」 | `10-A-N01`（`snapshot`、`supported`；`S10.1` 可覆核） | `UX5-DECISION` / `UX5-MEMBER` |
| G4 來源過期／Profile 變更後仍開放補研／引用 | `apps/api/src/modules/decision/service.py::DecisionInbox._actions`（L914–L952）在過期或 `/source-status` 回報 `changed`（「來源綁定已變更」）後仍回傳 `link_research`、`supplement` | `09-B-N01`、`10-A-E02`（`changed`；`S10.1` 客戶資料已更新） | `UX5-DECISION` |
| G5 S10.1 缺原稿與新版比較元件 | `7038daa9` 僅在 `#/reviews/:id` 新增編修差異元件，未處理 S10.1 的 `WorkspaceRevision`；`DecisionDetails.tsx` 未掛載 `RevisionCompare`，且 `apps/admin/src/screens/research.tsx::ReviewWorkspaceScreen`（L222）仍寫死 `revisions: []` | `10-A-E01`（`revision`；`S10.1` 外部編修回傳） | `UX5-RESEARCH` |
| G6 會員隱私刪除請求未交到 M14，收件回 `403 PRIVACY_ACCESS_DENIED` | `apps/api/src/modules/recovery/composition.py::compose_recovery`（L282–L286）在 `test`＋`synthetic` 且未另綁定時**會自動接 `synthetic_ports`**。`72ec973a` 實測無額外 binding 下，`cms-operator` 對內建案 `_id("privacy", "delete")`（`0748ff37-8b6c-52ad-9355-858fe421f044`）執行 `receive` 回 **HTTP `200`**；唯會員刪除案回 `403`。根因為：(a) `contracts_entitlements/plugin.py` 未登錄 `MemberPortfolioEventConsumer`（直接受制於 **G1**），雖 `workers/tasks/member_portfolio/consumer.py` 已有 `on_privacy_handoff` 卻不會執行；(b) `apps/api/src/modules/recovery/synthetic.py::SyntheticGovernance._requests` 僅固定種子 4 筆案件（`correct`/`delete`/`access`/`stop_use`），無 M02→M14 動態交接註冊機制 | `09-C-E01` | `UX5-SUBSCRIPTION`（G1 consumer 接線）/ `UX5-OPS` / `UX5-MEMBER` |

#### G1–G6 正式重現步驟與第一個失敗斷言（固定版 `72ec973a`）

| 缺口 | 角色 | 前置 | 正式操作／API | 預期 | 實際 | 第一個失敗斷言（`run 53266181018` 原件基準） |
|---|---|---|---|---|---|---|
| G1 | `member-a` / `member-portfolio-advisor` | 啟用契約、建立決策並綁定會員投組（`consumer`、`delivery_stages`、`executions` 皆未接線） | 1. `GET /api/v1/member-portfolio-workspaces/{contract}`（`10-B-N01.deliveryUnknown`、`10-B-E02.unread`）<br>2. `GET .../decisions/{decision}/execution-outcome`（`10-B-E03.unverified`、`10-C-*`） | 1. 回傳 `delivery_state`／`delivery_id`／`accepted_at`／`delivered_at`<br>2. 未授權／未驗證回 `unavailable="access_denied"`；已接假來源回 `verified_execution=true` | 1. 決策列無交付分階欄位<br>2. `10-B-E03` 回 `unavailable="no_provider"`；`10-C-*` 回 `verified_execution=null` | - `10-B-N01.deliveryUnknown`：`Expected values to be strictly equal: undefined !== 'unknown'`<br>- `10-B-E02.unread`：`assert.ok(row.delivery_state && row.delivery_id && row.accepted_at && row.delivered_at)`<br>- `10-B-E03.unverified`：`Expected values to be strictly equal: 'no_provider' !== 'access_denied'`<br>- `10-C-N01.verified`／`10-C-E01.incomplete`／`10-C-E02.service`／`10-C-E03.original`：`Expected values to be strictly equal: null !== true` |
| G2 | `contract-operator` | 已建立會員專屬契約（`09-A-N01` 未啟用；`09-C-N01` 已撤回授權） | 開啟 `#/entitlements`（`EntitlementsScreen`） | 導向 `MemberPortfolioScreen` 並發出 `GET /api/v1/member-portfolio-workspaces` | 落入 `EntitlementDirectory`（全客戶服務權限一覽），未發出會員工作區請求 | `09-A-N01.contract` / `09-C-N01.remaining`：`page.waitForResponse: Timeout 10000ms exceeded while waiting for event "response"` |
| G3 | `analyst` | 已啟用會員投組、接收決策事件、注入合成共通研究（`10-A-N01`） | 開啟 `#/research/candidates/decision-inbox?case={case}` 並 `GET /api/v1/decision-cases/{case}` | `member_binding.source_snapshot_id` 等於樣本快照 ID，畫面顯示「會員資料快照」 | API 未回傳 `source_snapshot_id`（`undefined`），S10.1 未顯示該欄位 | `10-A-N01.snapshot`：`Expected values to be strictly equal: undefined !== '<snapshot_id>'` |
| G4 | `analyst` | `09-B-N01` 來源已過期；`10-A-E02` 收件後變更 Profile | `GET /api/v1/decision-cases/{case}` 與 `GET /api/v1/decision-cases/{case}/source-status`（並在畫面點「重新查詢來源現況」） | 來源已過期／已變更後，`allowed_actions` 不含 `link_research`、`supplement`，畫面無交接選項 | API 仍回傳 `['link_research', 'supplement', 'request_evidence', 'return_to_source', 'decline']`，畫面仍顯示交接控制 | - `09-B-N01`：`AssertionError: assert 'supplement' not in ['link_research', 'supplement', 'request_evidence', 'return_to_source', 'decline']`<br>- `10-A-E02.changed`：`stale decision still offers research handoff` |
| G5 | `analyst` | `10-A-E01` 經 `supplement`、`assign_research`、開對話、請求修訂並送 HMAC 回呼，M06 工作區投影已 `completed` | 開啟 `#/research/candidates/decision-inbox?case={case}` | `.decision-detail [aria-labelledby="revision-compare-title"]` 呈現原稿、新版與重大差異 | `DecisionDetails.tsx` 未掛載 `RevisionCompare`，DOM 無該元件 | `10-A-E01.revision`：`locator.waitFor: Timeout 10000ms exceeded. Call log: - waiting for locator('.decision-detail [aria-labelledby="revision-compare-title"]') to be visible` |
| G6 | `cms-operator`（前置 `member-a`） | 已啟用契約，`member-a` 送出 `POST /api/v1/member-portfolio-workspaces/{contract}/privacy-requests`（`{"kind":"delete", ...}`）並執行 `world.tick()`；無額外 governance binding | `POST /api/v1/operations/privacy-requests/{target}/actions`（`{"action":"receive"}`，`If-Match: "0"`） | 與內建 `_id("privacy","delete")` 同回 HTTP `200` | 內建 `_id("privacy","delete")` 回 `200`；會員刪除 handoff 回 `403 PRIVACY_ACCESS_DENIED`（且 `M02.member_portfolio_consumer` 為 `None`） | `09-C-E01`：`AssertionError: {"type":"https://example.invalid/problems/privacy_access_denied","title":"PRIVACY_ACCESS_DENIED","status":403,"code":"PRIVACY_ACCESS_DENIED",...} assert 403 in (200, 201, 202)` |

DEV-15 實測 run/attempt、雙瀏覽器（`linux-chrome`、`windows-edge`）各分母與通過／失敗／未跑數、逐張原圖與上述缺口詳見本卡 PR 說明與交接證據。本卡不修改 `UX5-MEMBER`，亦不登錄 `operational_acceptance_sha` 或 `ux_v5_acceptance_report`。

## 差異與收證對照

基準 `59835aaa1682fb0a9835142a5fd50ed126597fe9`，產品 tree `0e22ad17cf9d05cb0133d383ff3c41f21b913e60`，已含 DEV-13 合併 `64e71ab37992415c4fefa7ef52a0a13a6b97f50a`。重用 #163、#179、#215、#253、#265、#278、#409、#418 的授權恢復、實績投影與 UI，#468 的儲存邊界，#534、#559、#591 的逐案及來源限制，以及 #668 的會員旅程。沿用 [原產品差異表](../../tests/modules/member_portfolio/ux5-member-subflow-behavior.md) 和 [DEV-13 歷次驗證](../../database/proposals/ux-v5/member/complete-flow-verification.md)。下列「已有／部分／缺」描述原收證涵蓋程度，全部案例仍需固定產品版實測。案例前綴為 `UX5-UC-`。

| 案例 | 原收證 | 實際操作與阻擋、恢復、終態 |
|---|---|---|
| 09-A-N01 | 部分 | 契約營運檢視遮罩 → 主管開未申請抽屜、申請參照 → 核對顧問及映射、綁定 → 本人讀運作版本。以申請所得參照收件，錯版隔離 |
| 09-A-E01 | 缺 | 無授權拒絕綁定與主管代授權 → 抽屜無申請動作 → 本人只同意分析與回報 → 同案可申請 |
| 09-A-E02 | 缺 | 假供應商已建立但遺失回執 → 映射待查、拒絕重建 → 抽屜查原 ID → 確認一次建立一次查詢、恢復綁定 |
| 09-B-N01 | 缺 | 持倉逾期 → 顧問讀舊時點、請求更新 → 主管確認限制並換新快照 → 舊案不可補研，接收新事件 |
| 09-B-E01 | 缺 | 同時點雙來源矛盾 → 顯示兩 ID、拒新事件 → 退回釐清 → 新快照及核定理由解除限制 |
| 09-B-E02 | 缺 | Profile 改變且新資料無使用權 → 拒綁、顯示權限不足 → 重授權後仍待來源 → 綁定恢復 |
| 09-C-N01 | 缺 | 本人撤回 → 立即阻擋顧問與事件 → 主管檢視保留規則、契約營運讀剩餘服務 → 重授權拒中斷期資料，僅新來源恢復 |
| 09-C-E01 | 缺 | 本人提出刪除 → 展開授權履歷、比對原紀錄 → 另案由資料權責收件，查隱私案件 ID |
| 09-C-E02 | 缺 | 終止後禁止重授權與綁定 → 主管見無專屬服務 → 本人契約清單空、工作區關閉，獨立撤回面板仍列出原授權且允許撤回 |
| 10-A-N01 | 部分 | 分析師開原決策 → 核對會員、快照、Profile → 選擇可引用的共通版本並核對連結 → 同決策交接後核對另一個私人補充版本、本人可讀與他人拒讀 |
| 10-A-E01 | 缺 | 重新查同標的反向報告及排除理由 → 下拉選單無引用、選補研並填原因，另驗伺服器拒引 → 同案編修須呈現原稿、新版、數字和結論差異 |
| 10-A-E02 | 缺 | 收件後改 Profile → 重新查來源，依 API 狀態核對中文提示及禁止交接 → 無研究職務的會員見拒絕面板，無個別資料 |
| 10-B-N01 | 部分 | 顧問見交付未知與勿重送 → 本人讀分階回執、只送一筆無執行時間的採納 → 查無成交權限與未知值 → 換戶拒讀、切回原戶核對只增一版 |
| 10-B-E01 | 部分 | 錯收件人決策不顯示且明細拒讀 → 另一會員無案 → 正確私人補充僅本人可見 |
| 10-B-E02 | 缺 | 顧問見送達未讀 → 原筆閱讀回執更新、原送達時間不變，發送數維持零 |
| 10-B-E03 | 缺 | 本人送出自述執行時間 → 查實績仍無驗證成交、損益或報酬 |
| 10-C-N01 | 缺 | 顧問查本人對帳來源、期間與淨損益，模型與 pool 分欄 → 以原證據版提出差異 → 有獨立目的才查商業分析 |
| 10-C-E01 | 缺 | 缺成本與入出金時隱藏總額 → 假來源提供第 2 版 → 重讀補齊後淨損益 700 分 |
| 10-C-E02 | 缺 | 服務用途可讀 → 另查商業目的無權且不含自述及損益 |
| 10-C-E03 | 缺 | 原版 700 分 → 第 2 版 −600 分 → 原件並列、差額 −1300 分與更正原因 |

| 畫面 | 入口與原差異 | 必核狀態 |
|---|---|---|
| S09.1 | `#/entitlements` 原有本人開案。新增契約營運、主管、顧問、失效與恢復 | 運作中、沒有專屬服務、來源不完整、資料撤回或過期、映射待查 |
| S09.2 | 同案抽屜。原有開關，新增授權、申請和原請求核對 | 尚未申請、可啟用、授權不足、建立結果未知、撤回待處理 |
| S10.1 | `#/research/candidates/decision-inbox?case=…` 原有快照。新增來源查詢、適用性與拒讀 | 可覆核、研究支持不足、客戶資料已更新、外部編修回傳、權限或資格不足 |
| S10.2 | `#/entitlements` 決策卡。原有採納和換戶，新增分階、實績、用途與版本 | 送達未讀、未提供執行資料、自述已採納、來源異常、私人權限不符 |

## 界線與既有缺口

- **工具提供的合成資料**。每案由 `scenario` 與 `Portfolio` 建立獨立世界。回執遺失時暫停該案排程查詢以量測使用者手動查原筆。S10.1 在決策建立後用實際案件、事件摘要、會員與快照限定 M05 合成讀取，沿用產品方向及適用性判斷。共通版本與 M09 閱讀憑據中的簽署時間、識別及發布識別都是測資，未建立簽章或發布件。M02 的 `qa.decision_for` 僅註冊該決策的私人讀取資料。M09 只對該版提供合成資格，仍查當前綁定。分階回執、對帳及編修只在已接線的假來源供值。各案 `signatures/publications/sent` 增量皆須為零。這些測試無法證明正式簽署、發布、投遞或外部供應商整合。
- **固定產品版的缺口**。`72ec973a` 的 `contracts_entitlements/plugin.py` 未登錄會員發布消費者、成交與交付分階服務，`EntitlementsScreen` 未將 `contract_operator` 導向會員模式。決策 API 的 `MemberPortfolioBinding.versions()` 與管理端缺會員快照。改 Profile 或來源過期後，來源顯示「來源綁定已變更」，產品 `DecisionInbox._actions` 仍提供補研／引用，工具會拒收。會員隱私刪除請求因 M02 未登錄 `MemberPortfolioEventConsumer` 且 `SyntheticGovernance._requests` 僅種子 4 筆固定案件，未交到 M14（詳見上表 G1–G6）。
- **編修回傳的接回位置**。10-A-E01 由合成分析師與研究主管透過正式 API 補研、指派、開對話及請求修訂。工具在該次 POST 內把同租戶、同案、同對話的 `review.revision_requested` 交給 [ServantDispatchPublisher](../../workers/tasks/agora_review/tasks.py) 與 `FakeServant`，其餘事件沿用原 consumer。確認一筆工作及 `running` 後，以 `FakeArtifactDiff` 登記原稿與新版摘要的差異。合成 `servant-adapter` 用 M06 測試金鑰對原始請求內容計算 HMAC，經行程內 TestClient 向 `/api/v1/webhooks/servant-revisions` 送一次綁定原修訂、對話與原稿的回呼。只驗回呼來源，不簽署報告、不連真實供應商。202 後仍須確認 `accepted` 並回讀 [M06 工作區投影](../../apps/api/src/modules/agora_review/service.py) 的 `completed`、新版與兩條重大差異。缺合成埠時記錄 `gap`，不補接產品服務。
- **S10.1 尚缺比較畫面**。公開 `Revision` 未含差異欄位，`get_review_case_workspace` 回傳的 `WorkspaceRevision` 才有 `significant_diff` 和 `diff_summary`。基準決策詳情未掛載 [RevisionCompare](../../apps/admin/src/features/agora_review/RevisionCompare.tsx)。依 [S10.1 原稿](../../docs/ux-v5/text/S10_1.txt)，母卡仍須實測同一決策的審查案、候選、原稿與新版識別、完成狀態及數字／結論差異。單獨編譯元件通過不能補足此畫面，缺比較時 `revision` 仍失敗。若整合版使用其他元件，須依該版契約調整定位後重跑。
- 正式簽署、發布、未讀提醒、其他獨立契約延續、資料保存核定、UC-14 服務案件及 S12.3／S13.2 下游成效與費用核決仍由母卡及相依驗收核對。資料來源、時效門檻、正式適用範圍及報酬方法待具名業務與治理核定。未核定時報酬率保持空值。此工具覆蓋 1440×900、zh-TW 的 Linux Chrome 與 Windows Edge 雙瀏覽器矩陣，不取代其他視窗尺寸、語系或真實外部服務驗收。
- `operational_acceptance_sha` 由母卡在實際合格後按既有規則登錄固定產品版。`ux_v5_acceptance_report` 由母卡附上分項報告、可查的原件與具名決議。工具不代填任一鍵，不變更母卡、候選或政策。

## 離線回歸及交審依據（DEV-14 基準 `59835aaa` 歷史紀錄）

以下指令供工具 checkout 離線回歸使用（Python 3.12、Node 22 和專案測試依賴；VM 禁止啟動瀏覽器或服務）。緊接的表格與兩節 Claude 退修紀錄均為 **DEV-14（基準 `59835aaa`）當時狀態**；DEV-15 固定產品版 `72ec973a` 的最新雙瀏覽器實測結果請見檔末「收證紀錄」。

```sh
export PYTHONPATH=.:apps/api/src:tests/modules/member_portfolio
npm install --prefix apps/admin --ignore-scripts --no-package-lock --no-audit --no-fund
python3 -m pytest -q --tb=short tools/ux5-member-browser/test_receipt.py
node --test tools/ux5-member-browser/test_member.mjs
node --test tests/modules/member_portfolio/ux5-*.test.mjs apps/admin/tests/member-portfolio-client.test.mjs
python3 -m pytest -q --tb=short tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py tests/modules/member_portfolio/test_ux5_authorization_recovery.py tests/modules/member_portfolio/test_ux5_execution_outcome_http.py -k 'uc09_a_n01_one or uc09_a_e02_a_lost or uc09_b_e01_gap or uc09_b_e02_fresh or uc09_b_n01_gap_the_advisor or uc09_c_e02_consent or withdrawal_restricts or correction_surfaces or incomplete_period_withholds or verified_execution_is_distinct'
```

| 驗收項（DEV-14 當時） | 重現與 DEV-14 當時結果 | 當時尚待核對 |
|---|---|---|
| 合併後入口、版本 | 基準舊工具 `python3 -m pytest -q tools/ux5-member-browser/test_receipt.py -k test_journey` 退出 1，缺 M02 consumer。原工作流只接受舊任務分支，原組裝檢查亦退出 1。新 `init`、`bind` 對同一產品成功，無實測 `verify` 退出 1 | 產品與工具完整 SHA、CI run 和 attempt 由本次 PR、handoff 及實測原件分別記錄 |
| 完整性及工作流 | 工具程式 `1f9c4e5bc5fca973160a0ec5ce19c561dd5b96d4` 的 Python 34、Node 6 通過，退出 0。完整格式測資只放 pytest 臨時目錄，錯版、混輪、缺件、空樣本、略過和產品失敗均拒收 | PR 快速檢查後交 Claude 全項獨審，核准後由既有 CI 對同候選做完整檢查 |
| 六條流程、四畫面 | 基準隔離副本 `npm run build --prefix apps/admin` 退出 0。既有 Node 145 通過，窄範圍 pytest 11 通過、60 未選，退出 0。跨 checkout `--collect-only` 列出 20 案 | DEV-14 當時未執行 hosted 瀏覽器驗收（DEV-15 已於固定產品版 `72ec973a` 完成雙瀏覽器收證，詳見檔末收證紀錄）；產品缺口、政策及外部驗收仍未通過。 |

### Claude 首輪退修與第二版核驗

[PR #717](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/717) 的前候選為 `9234d67450c93fd8e3b6ee8393aa3df95c836b7d`。本輪下表及上列指令對應程式與測試版 `d6de0922ea077c2077d45d0663bd3b76516d7fec`，tree `fdb5c3ac8f3d55b5a94de73031a96da9a16a5c75`。後續只補本文，最終 SHA、PR head、同版 run／attempt 由本卡 handoff 記錄。前輪核准或其他 SHA 的 CI 結果均不沿用。

下列名稱可用上方工具 pytest 指令加 `-k 名稱` 重跑。舊版重現將新探針接到原收件函式、抽出的原畫面斷言及舊樣本準備流程。管理端由 `apps/admin/tests/matching-host.mjs` 編譯，以行程內 FastAPI TestClient 取得該身分的實際回應，再在 jsdom 操作真實元件。`test_member.mjs --dom` 由 pytest 透過 stdin 傳入，與 hosted 共用 `inspectEmpty`、`inspectResearch`、`inspectSupported` 和 `sourceLabel`。離線測試不產生瀏覽器收據。

| 項目 | 觸發、正式依據與改動位置 | 舊版 → 本輪 |
|---|---|---|
| F1 正常申請、回執遺失 | `decision/synthetic.py::SyntheticMemberPortfolioLookup` 讀取版本目錄。`activation` 只在授權、契約與原請求一致後短暫登記回傳的參照及第 1 版 | `original_reference` 兩案原為 409 `DECISION_MEMBER_BINDING_MISSING`，退出 1。現 202，錯版 409，離開範圍撤銷登記，2 通過 |
| F2 終止仍可撤回 | `MemberPortfolioScreen.tsx::WithdrawalPanel` 獨立於契約清單。`inspectEmpty` 等到正確授權版及按鈕可用，另核對無契約表與明細 | 原整區搜尋誤判。現 `terminated_list` 通過，停用撤回、重現契約列、換戶洩漏均拒收 |
| F3 舊決策 | `decision/view.ts::sourceStateLabels` 與 `SourceRepair.tsx::SourceStatusPanel`。`sourceLabel` 限定來源現況欄，依 changed、expired、withdrawn 分別核對 | 前輪詞彙不符。基準在舊斷言先因動作仍開放而失敗。現 `updated_profile` 驗證正確提示且拒收仍開放的動作，`blocked_source_labels` 以兩筆真實來源通知驗證可通過的阻擋畫面 |
| F4 拒讀 | `DecisionInbox._require_role`、`DecisionDetails.tsx` 與 `shell/states.tsx::StatePanel`。鎖定詳情區 403、錯誤代碼、轉交提示、關聯 ID，查無敏感內容與命令 | 舊定位等不到面板。現 `updated_profile` 通過，加入快照洩漏即拒收。F2–F4 及 F5 舊探針合跑為 3 failed，退出 1 |
| F5 不適用報告 | `DecisionActionForm` 依正式研究列表過濾選項。`research_input` 以 2330 新增事件、反向合成範圍及產品 `_support_gaps` 提供排除理由 | 原樣本空且 API 仍列引用。現 `excluded_research` 驗證 UI 無引用、可填補研、顯示同版本反向理由及 API 409，強加引用選項即拒收 |
| F6 共通版本與私人交付 | `research_advice` 在畫面選完後經正式 `link_research` 交接，`private_research_input` 將另一私人版本綁在同一決策、同一會員與現行權益 | `supported_and_private` 舊版缺同決策版本及交付，退出 1。現可選正確連結、本人可讀，錯版、他人及 Profile 變更後拒讀。基準缺快照，整案保留失敗 |
| F6 編修 | 第二版只改寫假供應商查詢，`isolatedComparison` 手填完成狀態與差異，漏查案末事件失敗 | Claude 第二輪確認仍有工具缺陷。修訂未送件，回傳也未進平台。下節記錄正式送件、合成回呼與投影回歸。S10.1 缺比較元件另列產品缺口 |
| 收據與副作用 | `run_member.py::check_step/check_research/check_case` 核對參照、撤回授權版、來源回讀、決策、共通與私人版本、編修及埠來源 | `mismatched_observation` 九種錯配均拒收。既有錯 SHA／tree、混 run／attempt、缺件、略過、空樣本、畫面與產品失敗檢查保持。兩個研究案例前後簽章、發布、發送皆為 0 |

本輪上列四條測試命令依序為 **50 passed、6 passed、145 passed、11 passed（另 60 未選）**，退出碼皆為 0。兩次 Python 套件測試各有一則 Starlette TestClient 相依套件棄用警告。`git diff --check 59835aaa..HEAD` 退出 0。以乾淨基準副本執行 `run_member.py init` 及 `bind` 成功，使用離線測試 run 101、attempt 2，未實測的 `verify` 如預期退出 1。於產品副本以 `MEMBER_BROWSER_DIR` 及上列 PYTHONPATH 執行 `python3 -m pytest -q --collect-only "$TOOL_DIR/test_receipt.py::test_product"` 收集 20 案，產品 `git diff --exit-code HEAD` 退出 0。未執行 hosted dispatch、Chrome、真實像素或外部驗收。母卡仍需就固定整合版取得 20 案 66 步的 1440×900 繁中原件、正式政策決議和驗收報告。

### Claude 第二輪退修與第三版核驗

#717 的首輪候選 `9234d67450c93fd8e3b6ee8393aa3df95c836b7d` 與第二輪候選 `05145bcfca73cf6c83d508c4a00a04e2f4291dcf` 都無法讓 10-A-E01 取得已完成的修訂。Claude 第二輪已確認 F1–F5、F6 共通與私人版本修正。下表只追蹤 F6 編修回傳及相鄰回歸。程式與測試版為 `17aca724db7d65bee95f065ebbff6163f970694a`，tree `eee5e799c97c20bb7b70e155fe7a19e6a3c8aae5`。後續只更新本文，最終候選、PR head 與同版 CI 見 UX5-MEMBER-DEV-14 的 handoff。

| 項目 | 呼叫路徑與修正範圍 | 前後結果與驗證 |
|---|---|---|
| G1 送件必敗 | `longhao_platform/http.py` 在 POST 回應前執行 `world.tick()`，`SyntheticWorld._deliver` 將送件事件交給只收候選事件的 `M06EventConsumer`。`test_receipt.py::prepare_revision` 限該次送件呼叫產品 publisher | 第二版 `unsupported` 無錯，`revision` 多一筆 `ValidationError: event type is not consumed by M06`。修正後回呼前為 `running`，一筆工作。所有離線會員案都在案末斷言 `world.failures` 為空 |
| G2 回傳與差異 | `get_revision_status` 只供送件前查重。`post_revision_callback` 經 M06 的 `receive_servant_revision` 建立結果。`workspace_revision` 以指派分析師身分讀同案投影，`test_member.mjs::isolatedComparison` 原樣交給比較元件 | 第二版再 tick 三次仍 `queued`，零工作、零結果。修正後 202 `accepted`，GET 與投影皆 `completed`，有一筆新版，原審查案及候選不變。重大差異為配置上限 8% → 4%、新增 → 暫緩。簽章、發布、發送增量全為零 |
| 錯綁與缺埠 | `revision_callback_rejects_wrong_scope` 分別改修訂 ID、對話或原稿的外部 ID，使用各自正確的合成 HMAC。`unwired_reads` 另移除 consumer、回呼金鑰來源或差異埠 | 三種錯綁都收到 `quarantined`，原件仍 `running`，結果與差異皆空。缺埠均保留 `gap`。含 `excluded_research` 在內的窄測共 5 通過、48 未選，退出 0（`06fb4090d29508a7a3d0edbcea25e9e526e460ff`） |
| 收據 | `run_member.py::check_research` 同時核對投影的 `revision_state`、畫面完成狀態及重大差異提示 | 舊檢查接受 queued 或漏掉兩種畫面文字之一，新增三項負測原為 3 failed，退出 1。修正後加上完整格式正例為 4 通過、52 未選，退出 0。原有錯版、混輪、缺件、略過與副作用檢查保留 |

在固定產品 `59835aaa1682fb0a9835142a5fd50ed126597fe9` 的乾淨副本，以兩版工具分別執行以下最小重現。從產品根目錄執行，`TOOL_DIR` 指向各版的 `tools/ux5-member-browser`。第二版退出 1，第三版退出 0。此探針只查送件與回傳，畫面另由上列工具 pytest 的 `test_offline_excluded_research` 檢查。

```sh
PYTHONPATH=.:apps/api/src:tests/modules/member_portfolio:"$TOOL_DIR" python3 - <<'PY'
from contextlib import closing
from pytest import MonkeyPatch
import test_receipt as t
from modules.agora_review.domain import ActorContext

with MonkeyPatch.context() as patch:
    t.decisions_in_memory.__wrapped__(patch)
    with closing(t.scenario.__wrapped__(patch)) as setup:
        p = t.portfolio.__wrapped__(None, next(setup), patch)
        s = t.sample_for(p)
        def show(through=None):
            print(through or "revision", [(f["event_type"], f["error"]) for f in p.world.failures])
        t.advice(p, "10-A-E01", s, show)
        for _ in range(3):
            p.world.tick()
        m = p.world.modules["M06"]
        ctx = ActorContext(p.world.tenant_id, p.seeder.actor("analyst"), t.PERSONAS_BY_KEY["analyst"].principal().roles)
        row, = m.services["service"].get_review_case_workspace(ctx, s["review"])["revisions"]
        http = p.get("analyst", "/revision-requests/" + s["revision"])
        print(http["state"], m.services["servant"].submitted_job_count(s["revision"]),
              m.repository.read(lambda state: len(state.revision_results)), row["significant_diff"], row["diff_summary"])
        assert not p.world.failures and row["state"] == "completed" and row["diff_summary"] == s["diff_summary"]
PY
```

第三版依上列四條測試命令執行，工具 pytest **56 通過**、工具 Node **6 通過**、既有會員 Node **145 通過**、會員 API **11 通過、60 未選**。另跑 `python3 -m pytest -q --tb=short tests/modules/agora_review/test_contract_worker_http.py tests/modules/agora_review/test_uat.py`，**20 通過**。各命令退出 0，工具與會員 API 各有一則 Starlette TestClient 棄用警告。固定產品副本不套補丁。首次副本仍指向工具 SHA，`bind` 拒絕，改以確實檢出基準的副本重測，離線 run 101、attempt 2 的 `init`、`bind` 退出 0，無原件的 `verify` 退出 1，跨目錄收集 20 案，產品 `git diff --exit-code HEAD` 及工具 `git diff --check 59835aaa..HEAD` 均退出 0。

本次沒有啟動服務、瀏覽器或 hosted dispatch。六子流程、四畫面與 20 案 66 步的實測及像素核對仍由 UX5-MEMBER 在整合版完成。既有唯讀工作流、固定 actions 及失敗原件保存規則未變。獨審與完整 CI 都須對應新候選。

## 收證紀錄（固定產品版 72ec973a）

以下為收證提交 A（`291b6bdedbc53608cd4694e21d4314c9b8f4aa7e`）於 GitHub Actions run [`53266181018`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53266181018) / attempt `1` 產出並以乾淨 `72ec973a42b4e3a4f9af4533e1ce490bb896a286` 副本核驗的原文紀錄區塊（與 CI 日誌摘要逐位元組相符，不含 ANSI 控制碼）。雙瀏覽器版本與視窗：`linux-chrome`（`chrome 158.0.8127.88`）、`windows-edge`（`msedge 159.0.4402.55`），皆為 `1440×900`、`zh-TW`（`zh-Hant`）。嚴格 `verify` 在兩平台皆退出 `1`（`ValueError: not a successful run`）；`inspect` 皆退出 `0`（`product_failed_integrity_only`）。**紀錄提交 B 略過重複收集不算通過。**

<!-- evidence linux-chrome 2aa84fcccdf9d69aeb9df41c9897d9106491b5ab686ba1d11fc11bbed802c424 -->
#### linux-chrome

| 欄位 | 值 |
| --- | --- |
| 工具 SHA（A） | `291b6bdedbc53608cd4694e21d4314c9b8f4aa7e` |
| 產品 SHA | `72ec973a42b4e3a4f9af4533e1ce490bb896a286` |
| run | `53266181018` |
| attempt | `1` |
| 平台／瀏覽器 | `linux / chrome` |
| 收據 SHA-256 | `5c12780bb5cbd2c7dd6f8c143f61c2f383f545b48294c8f11f09f667797f991a` |
| 產品狀態 | `failed` |
| verify 退出碼 | `1` |
| 副作用增量（signatures/publications/sent） | `0 / 0 / 0` |

| 統計 | 總數 | 通過 | 失敗 | 未執行 |
| --- | --- | --- | --- | --- |
| 案例 | 20 | 6 | 14 | 0 |
| 步驟 | 66 | 46 | 20 | 0 |
| 專屬狀態 | 20 | 14 | 6 | 0 |

| 案例 | 結果 | 步驟通過／總數 | 第一個失敗 |
| --- | --- | --- | --- |
| `UX5-UC-09-A-N01` | failed | 4/5 | contract: page.waitForResponse: Timeout 10000ms exceeded while waiting for event "response" |
| `UX5-UC-09-A-E01` | passed | 3/3 | - |
| `UX5-UC-09-A-E02` | passed | 5/5 | - |
| `UX5-UC-09-B-N01` | failed | 5/5 | AssertionError: assert 'supplement' not in ['link_research', 'supplement', 'request_evidence', 'return_to_source', 'decline'] |
| `UX5-UC-09-B-E01` | passed | 4/4 | - |
| `UX5-UC-09-B-E02` | passed | 5/5 | - |
| `UX5-UC-09-C-N01` | failed | 5/6 | remaining: page.waitForResponse: Timeout 10000ms exceeded while waiting for event "response" |
| `UX5-UC-09-C-E01` | failed | 2/2 | AssertionError: {"type":"https://example.invalid/problems/privacy_access_denied","title":"PRIVACY_ACCESS_DENIED","status":403,"code":"PRIVACY_ACCESS_DENIED","detail":"","correlation_id":"90057113-2d1a-4ff6-8b39-737a5e87cd9a","retryable":fa… |
| `UX5-UC-09-C-E02` | passed | 2/2 | - |
| `UX5-UC-10-A-N01` | failed | 1/3 | snapshot: Expected values to be strictly equal: + actual - expected + undefined - '4070f0ab-35bf-471b-b02b-1f8f75122876' |
| `UX5-UC-10-A-E01` | failed | 1/2 | revision: locator.waitFor: Timeout 10000ms exceeded. Call log: - waiting for locator('.decision-detail [aria-labelledby="revision-compare-title"]') to be visible |
| `UX5-UC-10-A-E02` | failed | 1/2 | changed: stale decision still offers research handoff |
| `UX5-UC-10-B-N01` | failed | 3/6 | deliveryUnknown: Expected values to be strictly equal: + actual - expected + undefined - 'unknown' |
| `UX5-UC-10-B-E01` | passed | 3/3 | - |
| `UX5-UC-10-B-E02` | failed | 0/2 | unread: The expression evaluated to a falsy value: assert.ok(row.delivery_state && row.delivery_id && row.accepted_at && row.delivered_at) |
| `UX5-UC-10-B-E03` | failed | 1/2 | unverified: Expected values to be strictly equal: + actual - expected + 'no_provider' - 'access_denied' |
| `UX5-UC-10-C-N01` | failed | 0/3 | verified: Expected values to be strictly equal: null !== true |
| `UX5-UC-10-C-E01` | failed | 0/2 | incomplete: Expected values to be strictly equal: null !== true |
| `UX5-UC-10-C-E02` | failed | 1/2 | service: Expected values to be strictly equal: null !== true |
| `UX5-UC-10-C-E03` | failed | 0/2 | original: Expected values to be strictly equal: null !== true |

| 畫面 | 專屬狀態 | 結果 | 原圖 | 原因 |
| --- | --- | --- | --- | --- |
| `S09.1` | 運作中 | passed | `UX5-UC-09-A-N01.active.png`, `UX5-UC-09-A-E02.active.png`, `UX5-UC-09-B-N01.active.png`, `UX5-UC-09-B-E01.active.png`, `UX5-UC-09-B-E02.active.png`, `UX5-UC-09-C-N01.active.png` | 已於實測步驟通過（UX5-UC-09-A-N01.active、UX5-UC-09-A-E02.active、UX5-UC-09-B-N01.active、UX5-UC-09-B-E01.active、UX5-UC-09-B-E02.active、UX5-UC-09-C-N01.active） |
| `S09.1` | 沒有專屬服務 | passed | `UX5-UC-09-C-E02.terminated.png` | 已於實測步驟通過（UX5-UC-09-C-E02.terminated） |
| `S09.1` | 來源不完整 | passed | `UX5-UC-09-B-E02.sourceNeeded.png` | 已於實測步驟通過（UX5-UC-09-B-E02.sourceNeeded） |
| `S09.1` | 資料撤回或過期 | passed | `UX5-UC-09-B-N01.stale.png` | 已於實測步驟通過（UX5-UC-09-B-N01.stale） |
| `S09.1` | 映射待查 | passed | `UX5-UC-09-A-E02.lost.png` | 已於實測步驟通過（UX5-UC-09-A-E02.lost） |
| `S09.2` | 尚未申請參照 | passed | `UX5-UC-09-A-N01.unmapped.png`, `UX5-UC-09-A-E01.unmapped.png` | 已於實測步驟通過（UX5-UC-09-A-N01.unmapped、UX5-UC-09-A-E01.unmapped） |
| `S09.2` | 可啟用 | passed | `UX5-UC-09-A-N01.create.png` | 已於實測步驟通過（UX5-UC-09-A-N01.create） |
| `S09.2` | 授權不足 | passed | `UX5-UC-09-A-E01.insufficient.png` | 已於實測步驟通過（UX5-UC-09-A-E01.insufficient） |
| `S09.2` | 建立結果未知 | passed | `UX5-UC-09-A-E02.pending.png` | 已於實測步驟通過（UX5-UC-09-A-E02.pending） |
| `S09.2` | 撤回待處理 | passed | `UX5-UC-09-C-N01.withdrawn.png` | 已於實測步驟通過（UX5-UC-09-C-N01.withdrawn） |
| `S10.1` | 可覆核 | failed | `UX5-UC-10-A-N01.supported.png` | Expected values to be strictly equal: + actual - expected + undefined - '4070f0ab-35bf-471b-b02b-1f8f75122876' |
| `S10.1` | 研究支持不足 | passed | `UX5-UC-10-A-E01.unsupported.png` | 已於實測步驟通過（UX5-UC-10-A-E01.unsupported） |
| `S10.1` | 客戶資料已更新 | failed | `UX5-UC-10-A-E02.changed.png` | stale decision still offers research handoff |
| `S10.1` | 外部編修回傳 | failed | `UX5-UC-10-A-E01.revision.png` | locator.waitFor: Timeout 10000ms exceeded. Call log: - waiting for locator('.decision-detail [aria-labelledby="revision-compare-title"]') to be visible |
| `S10.1` | 權限／資格不足 | passed | `UX5-UC-10-A-E02.researchDenied.png` | 已於實測步驟通過（UX5-UC-10-A-E02.researchDenied） |
| `S10.2` | 送達未讀 | failed | `UX5-UC-10-B-E02.unread.png` | The expression evaluated to a falsy value: assert.ok(row.delivery_state && row.delivery_id && row.accepted_at && row.delivered_at) |
| `S10.2` | 會員未提供執行資料 | failed | `UX5-UC-10-B-N01.unknown.png` | Expected values to be strictly equal: + actual - expected + 'no_provider' - 'access_denied' |
| `S10.2` | 本人自述已採納 | passed | `UX5-UC-10-B-N01.adopt.png` | 已於實測步驟通過（UX5-UC-10-B-N01.adopt） |
| `S10.2` | 資料不完整／來源異常 | failed | `UX5-UC-10-C-E01.incomplete.png` | Expected values to be strictly equal: null !== true |
| `S10.2` | 私人建議權限不符 | passed | `UX5-UC-10-B-N01.denied.png`, `UX5-UC-10-B-E01.denied.png` | 已於實測步驟通過（UX5-UC-10-B-N01.denied、UX5-UC-10-B-E01.denied） |
<!-- /evidence linux-chrome -->

<!-- evidence windows-edge c6a8af2b41fffa0dc9865fc2fffd0c5bc76401cd063388ff149917a607a81622 -->
#### windows-edge

| 欄位 | 值 |
| --- | --- |
| 工具 SHA（A） | `291b6bdedbc53608cd4694e21d4314c9b8f4aa7e` |
| 產品 SHA | `72ec973a42b4e3a4f9af4533e1ce490bb896a286` |
| run | `53266181018` |
| attempt | `1` |
| 平台／瀏覽器 | `windows / msedge` |
| 收據 SHA-256 | `0b4a34b097c0ae4dd7de257d15b16917f7ab8631743c6f15b72256130724346e` |
| 產品狀態 | `failed` |
| verify 退出碼 | `1` |
| 副作用增量（signatures/publications/sent） | `0 / 0 / 0` |

| 統計 | 總數 | 通過 | 失敗 | 未執行 |
| --- | --- | --- | --- | --- |
| 案例 | 20 | 6 | 14 | 0 |
| 步驟 | 66 | 46 | 20 | 0 |
| 專屬狀態 | 20 | 14 | 6 | 0 |

| 案例 | 結果 | 步驟通過／總數 | 第一個失敗 |
| --- | --- | --- | --- |
| `UX5-UC-09-A-N01` | failed | 4/5 | contract: page.waitForResponse: Timeout 10000ms exceeded while waiting for event "response" |
| `UX5-UC-09-A-E01` | passed | 3/3 | - |
| `UX5-UC-09-A-E02` | passed | 5/5 | - |
| `UX5-UC-09-B-N01` | failed | 5/5 | AssertionError: assert 'supplement' not in ['link_research', 'supplement', 'request_evidence', 'return_to_source', 'decline'] |
| `UX5-UC-09-B-E01` | passed | 4/4 | - |
| `UX5-UC-09-B-E02` | passed | 5/5 | - |
| `UX5-UC-09-C-N01` | failed | 5/6 | remaining: page.waitForResponse: Timeout 10000ms exceeded while waiting for event "response" |
| `UX5-UC-09-C-E01` | failed | 2/2 | AssertionError: {"type":"https://example.invalid/problems/privacy_access_denied","title":"PRIVACY_ACCESS_DENIED","status":403,"code":"PRIVACY_ACCESS_DENIED","detail":"","correlation_id":"c4cfe495-8e82-404d-af87-f65a64e49f7d","retryable":fa… |
| `UX5-UC-09-C-E02` | passed | 2/2 | - |
| `UX5-UC-10-A-N01` | failed | 1/3 | snapshot: Expected values to be strictly equal: + actual - expected + undefined - '668b80ef-dd61-4720-919d-316bfbf4de84' |
| `UX5-UC-10-A-E01` | failed | 1/2 | revision: locator.waitFor: Timeout 10000ms exceeded. Call log: - waiting for locator('.decision-detail [aria-labelledby="revision-compare-title"]') to be visible |
| `UX5-UC-10-A-E02` | failed | 1/2 | changed: stale decision still offers research handoff |
| `UX5-UC-10-B-N01` | failed | 3/6 | deliveryUnknown: Expected values to be strictly equal: + actual - expected + undefined - 'unknown' |
| `UX5-UC-10-B-E01` | passed | 3/3 | - |
| `UX5-UC-10-B-E02` | failed | 0/2 | unread: The expression evaluated to a falsy value: assert.ok(row.delivery_state && row.delivery_id && row.accepted_at && row.delivered_at) |
| `UX5-UC-10-B-E03` | failed | 1/2 | unverified: Expected values to be strictly equal: + actual - expected + 'no_provider' - 'access_denied' |
| `UX5-UC-10-C-N01` | failed | 0/3 | verified: Expected values to be strictly equal: null !== true |
| `UX5-UC-10-C-E01` | failed | 0/2 | incomplete: Expected values to be strictly equal: null !== true |
| `UX5-UC-10-C-E02` | failed | 1/2 | service: Expected values to be strictly equal: null !== true |
| `UX5-UC-10-C-E03` | failed | 0/2 | original: Expected values to be strictly equal: null !== true |

| 畫面 | 專屬狀態 | 結果 | 原圖 | 原因 |
| --- | --- | --- | --- | --- |
| `S09.1` | 運作中 | passed | `UX5-UC-09-A-N01.active.png`, `UX5-UC-09-A-E02.active.png`, `UX5-UC-09-B-N01.active.png`, `UX5-UC-09-B-E01.active.png`, `UX5-UC-09-B-E02.active.png`, `UX5-UC-09-C-N01.active.png` | 已於實測步驟通過（UX5-UC-09-A-N01.active、UX5-UC-09-A-E02.active、UX5-UC-09-B-N01.active、UX5-UC-09-B-E01.active、UX5-UC-09-B-E02.active、UX5-UC-09-C-N01.active） |
| `S09.1` | 沒有專屬服務 | passed | `UX5-UC-09-C-E02.terminated.png` | 已於實測步驟通過（UX5-UC-09-C-E02.terminated） |
| `S09.1` | 來源不完整 | passed | `UX5-UC-09-B-E02.sourceNeeded.png` | 已於實測步驟通過（UX5-UC-09-B-E02.sourceNeeded） |
| `S09.1` | 資料撤回或過期 | passed | `UX5-UC-09-B-N01.stale.png` | 已於實測步驟通過（UX5-UC-09-B-N01.stale） |
| `S09.1` | 映射待查 | passed | `UX5-UC-09-A-E02.lost.png` | 已於實測步驟通過（UX5-UC-09-A-E02.lost） |
| `S09.2` | 尚未申請參照 | passed | `UX5-UC-09-A-N01.unmapped.png`, `UX5-UC-09-A-E01.unmapped.png` | 已於實測步驟通過（UX5-UC-09-A-N01.unmapped、UX5-UC-09-A-E01.unmapped） |
| `S09.2` | 可啟用 | passed | `UX5-UC-09-A-N01.create.png` | 已於實測步驟通過（UX5-UC-09-A-N01.create） |
| `S09.2` | 授權不足 | passed | `UX5-UC-09-A-E01.insufficient.png` | 已於實測步驟通過（UX5-UC-09-A-E01.insufficient） |
| `S09.2` | 建立結果未知 | passed | `UX5-UC-09-A-E02.pending.png` | 已於實測步驟通過（UX5-UC-09-A-E02.pending） |
| `S09.2` | 撤回待處理 | passed | `UX5-UC-09-C-N01.withdrawn.png` | 已於實測步驟通過（UX5-UC-09-C-N01.withdrawn） |
| `S10.1` | 可覆核 | failed | `UX5-UC-10-A-N01.supported.png` | Expected values to be strictly equal: + actual - expected + undefined - '668b80ef-dd61-4720-919d-316bfbf4de84' |
| `S10.1` | 研究支持不足 | passed | `UX5-UC-10-A-E01.unsupported.png` | 已於實測步驟通過（UX5-UC-10-A-E01.unsupported） |
| `S10.1` | 客戶資料已更新 | failed | `UX5-UC-10-A-E02.changed.png` | stale decision still offers research handoff |
| `S10.1` | 外部編修回傳 | failed | `UX5-UC-10-A-E01.revision.png` | locator.waitFor: Timeout 10000ms exceeded. Call log: - waiting for locator('.decision-detail [aria-labelledby="revision-compare-title"]') to be visible |
| `S10.1` | 權限／資格不足 | passed | `UX5-UC-10-A-E02.researchDenied.png` | 已於實測步驟通過（UX5-UC-10-A-E02.researchDenied） |
| `S10.2` | 送達未讀 | failed | `UX5-UC-10-B-E02.unread.png` | The expression evaluated to a falsy value: assert.ok(row.delivery_state && row.delivery_id && row.accepted_at && row.delivered_at) |
| `S10.2` | 會員未提供執行資料 | failed | `UX5-UC-10-B-N01.unknown.png` | Expected values to be strictly equal: + actual - expected + 'no_provider' - 'access_denied' |
| `S10.2` | 本人自述已採納 | passed | `UX5-UC-10-B-N01.adopt.png` | 已於實測步驟通過（UX5-UC-10-B-N01.adopt） |
| `S10.2` | 資料不完整／來源異常 | failed | `UX5-UC-10-C-E01.incomplete.png` | Expected values to be strictly equal: null !== true |
| `S10.2` | 私人建議權限不符 | passed | `UX5-UC-10-B-N01.denied.png`, `UX5-UC-10-B-E01.denied.png` | 已於實測步驟通過（UX5-UC-10-B-N01.denied、UX5-UC-10-B-E01.denied） |
<!-- /evidence windows-edge -->
