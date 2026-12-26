# UX4-UAT 代管 Windows Edge 操作收證（UC-08 至 UC-14）

任務 `UX4-UAT-DEV-8`，成果接回原卡 `UX4-UAT`。**完成本卡不代表原卡 `UX4-UAT` 驗收通過。** 原卡 `UX4-UAT` 的候選、獨審、合併紀錄與兩項正式驗收（`operational_acceptance_sha`、`ux_v4_acceptance_report`）仍待補齊，本卡不改產品、不改原卡候選或合併紀錄。

## 固定版本與環境揭露

| 項目 | 值 |
| --- | --- |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 前批收證合併（`UX4-UAT-DEV-7`） | `f0afa814c3c126582f1f51cd5dd8f828d31e45b4`（PR `#582`） |
| 收據格式 | `UX4-UAT-Operations-Windows/1`（與 `UX4-UAT-DEV-7` 共用 schema，不冒充 `UX4-UAT-Edge/2`） |
| 執行環境 | GitHub 代管 `windows-latest`（Windows `10.0.26100`、有畫面 Microsoft Edge Stable `159.0.4402.55`、`1440x900`、`zh-TW`），僅用內建合成身分與 `127.0.0.1`，不連外部服務。**不是實體桌面，沒有人員在場操作。** |
| Workflow 安全 | 權限僅 `contents: read`，限同庫 PR，所有 actions 固定完整 SHA，不使用 secrets |
| 合成環境 | 唯讀沿用 `tests/e2e/ux4_uat/windows/manual_scenarios.py` 與 `tests/e2e/ux4_uat/windows/manual_matrix.json`（不改寫） |

## 共用架構重構（單一正式入口）

依 Supervisor 補齊範圍，已將共用 session、CLI、可見性檢查、寫入請求／`If-Match` 記錄、非預期 4xx 阻擋與驗證邏輯收斂為單一可配置入口：

- `tools/ux4-uat-operations-windows/operations.mjs`：匯出 `runOperationsSession(args, { scopes, executionOrder, run })`、`selectExecutionPlan`、`findUnexpected4xx`、`parseCliArgs`、`resolveRef`、`readDefinitionList`、`readStreamSha256`、`matchAuth`、`ensureVisibleInViewport`、`assertInViewport`，並讓 `validateEvidenceBundle(bundle, scope, scopes)` 支援多批次選案；移除舊 `runBrowserOperations`。
- `tools/ux4-uat-operations-windows/run_operations.py`：新增 `BatchConfig` 與 `run_cli(config, argv)`，將 `verify_bundle`、`collect`、`parse_readme_evidence_record`、`evaluate_readme_only_skip`、`format_skip_summary` 全數參數化；新增非預期 4xx（未標 `expected: true`）於 `passed` 項目之強制拒絕。
- `tools/ux4-uat-operations-uc08-14/operations.mjs` 與 `run_operations.py`：直接匯入並配置上述共用入口，移除重複的 `validateUc08To14Bundle`、`runBrowserOperations` 與重複 CLI 包裝；`UC-09.return` 與 `UC-09.recovered` 固定排在 `UC-10.*` 至 `UC-14.*` 之後執行。

## 執行紀錄

### 第一階段（`UC-08.entry` 單項驗證）

- 提交：`1d040ca960d59001529aab5d42380276b5cae67d`（PR `#594`）
- Run／attempt：[`51881817779`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51881817779)／1（`success`）
- 主控台 Operations Receipt SHA-256：`12104fc384ebcccf0f584163f5ce7a7d499ad30aafd58a77b17d4c7269fb5ef1`
- 結果：`passed: 1`、`failed: 0`、`not_run: 0`、`images_verified: 3`（離線 `--verify` 退出 `0`；3 張截圖已逐張目視核對）

> 註：初版 `ce1caa9e` 曾於 `UC-08.entry` 訪問未掛載之 `/publications`（`7253c900` 之 `registry.json` 僅註冊 `UI-17: /publications/:id`）並於 DEV-7 重跑缺 `manualTarget`/`guide` 參數，均已於 `1d040ca9` 修正並通過實測。

### 第二階段（Commit A 正式 35 項收證）

> 本卡將「收證版本」與「結果紀錄」拆分為兩個提交：
> - **Commit A（`8906383dde222fcf9f93c746b24cda42f3c3f599`）**：於代管 Windows Edge 依 `EXECUTION_ORDER` 完整實跑 `UC-08` 至 `UC-14` 共 35 項。嚴格 `--verify`（不加 `--allow-item-failures`）退出碼 `0`，`failed: 0`，無任何工具回歸或新增產品缺陷。
> - **Commit B（本 README-only 紀錄提交）**：僅修改本檔 `tools/ux4-uat-operations-uc08-14/README.md`，記錄 Commit A 完整 SHA、run、attempt、收據摘要、35 項結果與 DEV-7 非回歸對照。workflow 先以 PR head 完整歷史核對「A 為 head 祖先」且「`A..head` 差異僅含本檔」，兩者都成立才略過重複收證；**略過不算通過**。

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `8906383dde222fcf9f93c746b24cda42f3c3f599` |
| Run／attempt | [51885639498](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51885639498)／1 |
| 主控台 Operations Receipt SHA-256 | `223c406600d6fa540dd195c76367fba82330bdf3528039feb106f0dd24625605` |
| `records.json` SHA-256 | `f2977e89ea70839d13de286284d24ff8fa404a12a471923db144385de9b1bfb0` |
| `matrix_sha256`／`operations_sha256` | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`／`999b30ecb17804155f09fd19f6de986d37b0dd6fc47c957e2f07be86e64f39df` |
| 產物 | `ux4-uat-operations-uc08-14-windows-51885639498-1`（ID `17888245871`，大小 `4962343` bytes，保留至 `2027-03-26T02:43:18Z`，ZIP SHA-256 `e991dcd61cf356b851da9be212c0c475472ffde0c107402b3f82fd4f8351f9d4`，共 `77` 張 PNG） |
| 35 項結果統計 | **`passed: 31`、`failed: 0`、`not_run: 4`** |
| 離線核驗（代管與本機） | 嚴格 `--verify` 退出 `0`；`images_verified: 77`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `0`（無失敗項，全部 77 張 PNG 與收據摘要核驗通過） |

## 35 項逐項結果（UC-08 至 UC-14）

執行順序固定為 `UC-08.*` → `UC-09.entry/normal/exception` → `UC-10.*` → `UC-11.*` → `UC-12.*` → `UC-13.*` → `UC-14.*` → **`UC-09.return`** → **`UC-09.recovered`**（`UC-09.return` 撤銷原授權，依矩陣排在 `UC-10` 與 `UC-09` 正向／例外之後）。

| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明／缺件／產品缺陷 |
| --- | --- | --- | --- | --- | --- |
| `UC-08.entry` | `passed` | `service-agent, delivery-operator` | `GET 200` | `UC-08.entry-before.png`, `UC-08.entry-deliveries-list.png`, `UC-08.entry-after.png` | UI-17 `/publications/:id` 核對 `published`／`受眾人數：1`／`報告版本`，`/deliveries?publication=...` 篩選會員恰 1 筆並展開核對會員、交付、權益與快照版本；註：`CorrectionWorkspace` 未渲染 `signature_id`／`audience_snapshot_id`／`snapshot_sha256`／`rule_version`，已以 `api_only_*` 註記核對 |
| `UC-08.normal` | `passed` | `delivery-operator` | `GET 200` | `UC-08.normal-before.png`, `UC-08.normal-model-detail.png`, `UC-08.normal-after.png` | `model.delivery` 為 `delivered`（`read_at` 未提供／不支援），`private.delivery` 為 `accepted`（`delivered_at` 未提供），兩交付與會員明確分離未混算 |
| `UC-08.exception` | `passed` | `delivery-operator` | `GET 200` | `UC-08.exception-before.png`, `UC-08.exception-after.png` | `recovery.unknown.0` 顯示 `目前狀態：unknown`、`結果未明，僅查詢原交付，不重送。`，且 `送出重驅申請` 停用 |
| `UC-08.return` | `passed` | `delivery-operator` | `GET 200, POST 202` | `UC-08.return-before.png`, `UC-08.return-after.png` | 送出 `POST /api/v1/deliveries/{id}/reconciliation`（`202`）後保持原交付 ID，狀態由 `unknown` 更新為 `accepted`、顯示 `synthetic-original-message` 且版本遞增 |
| `UC-08.recovered` | `not_run` | `delivery-operator, service-agent` | `GET 200` | `UC-08.recovered-before.png`, `UC-08.recovered-after.png` | 已在畫面核對 `model.delivery`（`a6aecad7-...`）原始回執去重為 1 筆（`9dbd5549-...` / 事件 `ce804f4a-...`）；但 `manual_scenarios.py` 對 `MODEL-SYN-01` 僅預置單一已發布版本，缺第二筆已發布替代發布供 UI-17 驗證更正連結／撤回追溯（追 `#111`） |
| `UC-09.entry` | `passed` | `member-portfolio-advisor` | `GET 200` | `UC-09.entry-before.png`, `UC-09.entry-after.png` | 親帶顧問開啟 `private.contract`，顯示 `專屬投組可使用` 與親帶權益效期 |
| `UC-09.normal` | `passed` | `member-portfolio-supervisor` | `GET 200` | `UC-09.normal-before.png`, `UC-09.normal-after.png` | 主管核對 `授權用途`（含 `專屬投組分析`）、`授權版本`、`Member Portfolio reference`（`private.portfolio`）與 `Pantheon Agent reference` |
| `UC-09.exception` | `passed` | `member-a` | `GET 200` | `UC-09.exception-before.png`, `UC-09.exception-after.png` | `member-a` 在 F12 看不到 `private.contract`（顯示 `目前沒有可檢視的親帶契約。` 與 `目前沒有可撤回的資料授權。`），鍵盤跳轉主要內容後另核對本人申辦版本 |
| `UC-09.return` | `passed` | `member-b` | `GET 200, POST 200` | `UC-09.return-before.png`, `UC-09.return-withdrawn.png`, `UC-09.return-after.png` | **排在 `UC-10.*`～`UC-14.*` 之後執行**：`member-b` 撤回授權（`POST /authorization` 回 `200`），可撤回清單清空，工作區轉為 `待會員確認資料用途` 與 `尚無有效用途授權` |
| `UC-09.recovered` | `passed` | `member-portfolio-supervisor, member-b` | `GET 200` | `UC-09.recovered-before.png`, `UC-09.recovered-after.png` | 主管畫面確認 `待會員確認資料用途` 且 `目前沒有可使用的來源與 Agent 關聯。`；`member-b` 展開 `授權履歷` 核對版本 2（`撤回`）與版本 1（`分析與回報`）之時點與歷史完整保留（依 `member_portfolio/service.py`，`authorization_history` 僅對本人回傳） |
| `UC-10.entry` | `passed` | `analyst` | `GET 200` | `UC-10.entry-before.png`, `UC-10.entry-after.png` | F04 搜尋 `private.event` 開啟 `private.decision`，畫面顯示事件與乙之專屬投組 `private.portfolio` |
| `UC-10.normal` | `passed` | `delivery-operator` | `GET 200` | `UC-10.normal-before.png`, `UC-10.normal-after.png` | `/deliveries?publication=<private.publication>` 僅 1 筆唯一收件人（`member-b`），不含 `member-a` |
| `UC-10.exception` | `passed` | `member-a` | `GET 200` | `UC-10.exception-before.png`, `UC-10.exception-after.png` | `member-a` 在 F12 看不到 `private.contract`，無任何 `送出本人回報` 按鈕 |
| `UC-10.return` | `passed` | `member-portfolio-supervisor` | `GET 200, POST 404` | `UC-10.return-before.png`, `UC-10.return-after.png` | 以不存在來源快照 UUID 送出重綁（預期 `POST /portfolio` 回 `404`），畫面顯示 `找不到屬於本會員的已驗證資料來源。`，原 `Member Portfolio reference` 保持不變 |
| `UC-10.recovered` | `not_run` | `member-b` | `GET 200` | `UC-10.recovered-before.png`, `UC-10.recovered-after.png` | 已在畫面核對既有合成決策 `8e499776-...` 顯示 `未採納・執行狀態未知` 及展開 `回報歷史` 無成交證據；但補研決策 `private.decision`（`3635bcb1-...`）未出現在 F12 `decisions` 清單（依矩陣不得冒充） |
| `UC-11.entry` | `passed` | `sales-supervisor` | `GET 200` | `UC-11.entry-before.png`, `UC-11.entry-s04.png`, `UC-11.entry-after.png` | 逐一點選 `S01`–`S07`，確認 7 來源皆為 `v1` `生效中` 且各自條件相異 |
| `UC-11.normal` | `passed` | `sales` | `GET 200` | `UC-11.normal-before.png`, `UC-11.normal-after.png` | `sales` 僅見本人獲派商機（無 `產生名單並公平分派` 按鈕），開啟後核對 `機會承辦`、`入選條件`、`聯絡同意` |
| `UC-11.exception` | `passed` | `sales-supervisor` | `GET 200` | `UC-11.exception-before.png`, `UC-11.exception-after.png` | `S02` 顯示 `已有未結商機，抑制重複` 且未建立重複商機連結 |
| `UC-11.return` | `not_run` | `sales` | `GET 200` | `UC-11.return-before.png`, `UC-11.return-after.png` | 合成環境未預置 `contact_consent_revoked` 候選，且 F06 無撤回聯絡同意操作入口（矩陣註記：撤銷與跨案件負例另跑 `crm`） |
| `UC-11.recovered` | `passed` | `sales, sales-supervisor` | `GET 200, POST 200` | `UC-11.recovered-before.png`, `UC-11.recovered-after.png` | `sales` 對原商機記錄聯絡結果 `contacted`／`uc11_follow_up`，主管以原商機 ID 檢視顯示 `成功聯絡・下一步：uc11_follow_up` 且版本遞增 |
| `UC-12.entry` | `passed` | `sales-supervisor` | `GET 200` | `UC-12.entry-before.png`, `UC-12.entry-after.png` | F07 `/crm/funnel` 核對 `S01` 與 `S02` 同源同方案 `v1` 觀察期與 `篩選品質` |
| `UC-12.normal` | `not_run` | `sales-supervisor` | `GET 200` | `UC-12.normal-before.png`, `UC-12.normal-after.png` | F07 `S01` 群組為未成熟（`6 未成熟`、`denominator=0`，比較區顯示缺少成熟比較樣本），尚未滿觀察期不得補值（矩陣註記：成熟分群另跑 `crm`） |
| `UC-12.exception` | `passed` | `sales-supervisor` | `GET 200` | `UC-12.exception-before.png`, `UC-12.exception-after.png` | `S01` 來源整體列顯示 `樣本不足` 與 `不可計算`，未顯示假 `0%` |
| `UC-12.return` | `passed` | `sales-supervisor, sales-supervisor-2` | `GET 200, POST 200` | `UC-12.return-before.png`, `UC-12.return-after.png` | 建立並模擬 `v2` 後由獨立主管 `sales-supervisor-2` 退回；`v2` 顯示 `已退回`，`v1` 列維持 `生效中` |
| `UC-12.recovered` | `passed` | `sales-supervisor, sales-supervisor-2` | `GET 200, POST 200` | `UC-12.recovered-before.png`, `UC-12.recovered-worklist-after.png`, `UC-12.recovered-after.png` | 建立並模擬 `v3` 後由 `sales-supervisor-2` 核准生效排程（`已核准`）；重查 F07 歷史分群仍保留 `v1` |
| `UC-13.entry` | `passed` | `sales, contract-operator` | `GET 200, GET 403` | `UC-13.entry-before.png`, `UC-13.entry-after.png` | F09 `sales` 見固定價、期間、容量且無會員申辦按鈕（背景 `GET /api/v1/applications` 為預期 RBAC `403`）；另核對有效契約版本 |
| `UC-13.normal` | `passed` | `member-a` | `GET 200` | `UC-13.normal-before.png`, `UC-13.normal-after.png` | 勾選 1 模型為 `1200.00 TWD`，勾選 2 模型為 `2400.00 TWD` |
| `UC-13.exception` | `passed` | `member-a` | `GET 200` | `UC-13.exception-before.png`, `UC-13.exception-after.png` | 核對申辦表單所有輸入元件，可編輯價格／金額／折扣／幣別欄位數為 `0`（API 層改價負例依矩陣另跑 `subscriptions`） |
| `UC-13.return` | `passed` | `member-a, contract-operator` | `GET 200` | `UC-13.return-before.png`, `UC-13.return-after.png` | 拒絕升級案顯示 `公司承接：拒絕`，原契約 `standard.contract_id` 維持 `effective` |
| `UC-13.recovered` | `passed` | `sales, contract-operator` | `GET 200, GET 403` | `UC-13.recovered-before.png`, `UC-13.recovered-after.png` | 重查 F09 固定方案（背景 `GET /api/v1/applications` 為預期 RBAC `403`），再查 `upgrade.contract_id` 契約 `effective` 且兩筆 `model_signal_subscription` 權益皆 `active` |
| `UC-14.entry` | `passed` | `service-agent` | `GET 200, POST 201` | `UC-14.entry-before.png`, `UC-14.entry-after.png` | 於原案附加 `line` 通路來訊（`201`），切至 `案件歷程` 分頁核對 `跨通路時間軸` 顯示同案 `line`／`uc14_cross_channel_check` |
| `UC-14.normal` | `passed` | `service-agent` | `GET 200` | `UC-14.normal-before.png`, `UC-14.normal-advisory.png`, `UC-14.normal-after.png` | 切換 `行政客服與申訴` 與 `顧問服務` 雙佇列（`aria-pressed="true"`），再開啟 `support.case_id` 核對預置草稿 `support.draft` |
| `UC-14.exception` | `passed` | `service-agent` | `GET 200` | `UC-14.exception-before.png`, `UC-14.exception-after.png` | `service-agent` 檢視顧問案 `standard.case_id` 無 `記錄實際履約` 與 `核對並指派` 按鈕 |
| `UC-14.return` | `passed` | `service-supervisor, service-agent` | `GET 200, POST 200` | `UC-14.return-before.png`, `UC-14.return-assigned.png`, `UC-14.return-after.png` | 主管指派獨立合資格承辦處理 `support.complaint`（`200`）；原 `service-agent` 重開該案無 `結案` 按鈕 |
| `UC-14.recovered` | `passed` | `analyst-signer` | `GET 200` | `UC-14.recovered-before.png`, `UC-14.recovered-after.png` | 核對 `實際履約` 顯示 `35 分鐘`、`contract_service_id` 與 `report_version_id`，並切換分頁往復確認 |

## `UX4-UAT-DEV-7` 既有 4 項 `failed` 與 6 項 `not_run` 盤點（及共用重構非回歸驗證）

依據主線 `f0afa814c3c126582f1f51cd5dd8f828d31e45b4`（Commit A `ff055e5a3573f5cf0f85d899da61beb8a3ca6118`、Run [`51824306556`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51824306556)／1、收據 `f9330dc2fb9d4d63f28f53781a0c0b9fb74b7649a1ac99b0ba8ae34ecf98e472`）：涵蓋 `UC-01` 至 `UC-07` 共 35 項（`passed: 25`、`failed: 4`、`not_run: 6`），與本卡 `UC-08`..`UC-14` **零重疊**。

### 共用檔重構後 DEV-7 重跑非回歸對照（工具回歸 `0` 項）

因本 PR 修改 `tools/ux4-uat-operations-windows/{operations.mjs,run_operations.py,test_operations.mjs}`，依原觸發規則同步重跑既有 DEV-7 工作流（未修改 DEV-7 workflow、未放寬斷言、不將紅燈冒充綠燈）：

| 提交 | Run／attempt | 統計 | 失敗分類（產品缺陷 vs 工具回歸） |
| --- | --- | --- | --- |
| `1d040ca9` | [`51881817790`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51881817790)／1 | `passed: 25`、`failed: 4`、`not_run: 6`（收據 `df6f2ea7...c5e`、`68` PNGs） | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |
| `c392956b` | [`51883205354`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51883205354)／1 | `passed: 25`、`failed: 4`、`not_run: 6` | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |
| `c3b0eca3` | [`51884760588`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51884760588)／1 | `passed: 25`、`failed: 4`、`not_run: 6` | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |

### `UX4-UAT-DEV-7` 的 4 項 `failed` 與承接產品卡

| ID | 原報告產品卡／位置 | 承接／追蹤卡 | 失敗摘要與 `dev` 後續狀態 |
| --- | --- | --- | --- |
| `UC-01.return` | `UX4-PROFILE`（`LegendFlowRegistrationReceipt.tsx`） | `UX4-PROFILE` | `POST /api/v1/legendflow/registrations/{id}/correction-requests` 回 `202` 但畫面未顯示更正回執或 ID；後續 `dev` 修正提交為 `2dadb61e`（`UX5-PROFILE-DEV`）／`b2431440`（`UX5-PROFILE-DEV-2`），固定受測版 `7253c900` 仍記 `failed`。 |
| `UC-02.return` | `UX4-CATALOG`（`CatalogWorkbench.tsx`） | `UX4-CATALOG` | `POST /api/v1/catalog/portfolios/{id}/reviews` 回 `200` 且揭露版次保留，但畫面未顯示 `reviews` 紀錄或退修理由；後續 `dev` 修正提交為 `8908fc66`（`UX5-CATALOG-DEV-3`），固定受測版 `7253c900` 仍記 `failed`。 |
| `UC-06.entry` | `M06-AGORA-REVIEW / UX4-RESEARCH`（`agora_review/service.py` `list_review_cases`） | **`UX5-RESEARCH-DEV-18` → `UX5-RESEARCH`**（不重複開案） | 以 `analyst` 開啟 `/reviews` 顯示 17 筆，其中 13 筆非本人受派（未指派）。已記在 `UX5-RESEARCH-DEV-18`，接回 `UX5-RESEARCH`。 |
| `UC-06.recovered` | `UX4-RESEARCH / M07`（`research.tsx` `ReportVersionsScreen.freeze`、`report_signature/service.py`） | **`UX5-RESEARCH-DEV-18` → `UX5-RESEARCH`**（不重複開案） | `v3` 雙覆核核准後點擊「凍結此版本」送出 `required_review_ids: []`，後端要求 `1–10` 筆回 `HTTP 422`。已記在 `UX5-RESEARCH-DEV-18`，接回 `UX5-RESEARCH`。 |

### `UX4-UAT-DEV-7` 的 6 項 `not_run` 與缺件

| ID | 缺少的資料或情境 |
| --- | --- |
| `UC-01.recovered` | 管理端 F13 無 LegendFlow 註冊事件重送（webhook replay）操作介面；`POST /webhooks/legendflow/registrations` 為外部 `legendflow-adapter` 入口。 |
| `UC-02.recovered` | 同一合成環境僅預置 v1（隔離）與 v2（已退修），F02 無 Pantheon 新版 snapshot（v3）intake 入口，亦無前版已上架基準可驗「暫停不回舊版」。 |
| `UC-03.exception` | 已核對目前第 7 次跨境排除與歷次評估第 5 次「無匹配」（`no_eligible_listing`、`candidates=0`）；但該會員當前第 7 次仍「符合資格」，F10 僅讀當前狀態，同環境無當前 `no_match / suitability_denied` 會員可驗「全拒時不得申辦」。 |
| `UC-03.recovered` | 管理端 F03／型錄無變更 `SyntheticMatchingInputs` 之入口；`matching/service.py _update` 在決策未變時維持冪等不建新 `evaluation_version`（無法產生 `> 7` 之新版），無法於畫面驗證「新版保留舊規則及釐清原因」。 |
| `UC-04.exception` | 同一合成環境 `upgrade` 已同步完成（`acknowledged`），管理端無注入同步延遲控制入口。 |
| `UC-07.return` | 本合成環境未預置未簽版之取消簽署／簽署失敗案件（依規不得推定通過）。 |

## 未執行範圍

| 項目 | 數量 | 狀態 |
| --- | ---: | --- |
| 其餘人工產品矩陣（非原型，159 − 35[DEV-7] − 35[DEV-8]） | 89 | `not_run` |
| 原型導覽（`prototype: true`） | 231 | `not_run` |
| 合計尚未涵蓋 | 320 | `not_run` |

## 本機驗證與獨審核驗指令

```sh
node --check tools/ux4-uat-operations-windows/operations.mjs
node --check tools/ux4-uat-operations-uc08-14/operations.mjs
node --test tools/ux4-uat-operations-windows/test_operations.mjs
node --test tools/ux4-uat-operations-uc08-14/test_operations.mjs
python3 -B -m py_compile tools/ux4-uat-operations-windows/run_operations.py tools/ux4-uat-operations-uc08-14/run_operations.py
python3 -B -c "import yaml; yaml.safe_load(open('.github/workflows/ux4-uat-operations-uc08-14-windows.yml', encoding='utf-8'))"
git diff --check
python3 -B scripts/check_public_repository.py
```

獨立審查者 `Claude2` 核驗 Commit A（`8906383dde222fcf9f93c746b24cda42f3c3f599` / Run `51885639498`）下載原件：

```sh
python3 -B tools/ux4-uat-operations-uc08-14/run_operations.py \
  --verify <下載目錄>/evidence \
  --sha256 223c406600d6fa540dd195c76367fba82330bdf3528039feb106f0dd24625605 \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --uat-pr 120 \
  --scope uc08-uc14
```

核對 `A..B` 差異僅含本檔：

```sh
git diff --name-only 8906383dde222fcf9f93c746b24cda42f3c3f599 HEAD
```

測試 README-only skip：

```sh
python3 -B tools/ux4-uat-operations-uc08-14/run_operations.py \
  --check-skip . \
  --head-sha <Commit B SHA> \
  --event-name pull_request \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --uat-pr 120 \
  --scope uc08-uc14
```

> 備註：工作樹預存未追蹤軟連結 `apps/admin/node_modules`（指向 canonical worktree 絕對路徑），非本卡變更。本卡不啟動瀏覽器、產品伺服器或 Docker。
