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
- `tools/ux4-uat-operations-windows/run_operations.py`：新增 `BatchConfig`（含 `sibling_readme_rel_paths` 雙批次 README-only skip 支援）與 `run_cli(config, argv)`，將 `verify_bundle`、`collect`、`parse_readme_evidence_record`、`evaluate_readme_only_skip`、`format_skip_summary` 全數參數化；新增非預期 4xx（未標 `expected: true`）於 `passed` 項目之強制拒絕。
- `tools/ux4-uat-operations-uc08-14/operations.mjs` 與 `run_operations.py`：直接匯入並配置上述共用入口，移除重複的 `validateUc08To14Bundle`、`runBrowserOperations` 與重複 CLI 包裝；`UC-09.return` 與 `UC-09.recovered` 固定排在 `UC-10.*` 至 `UC-14.*` 之後執行。

## 第 1 輪獨審退修（R1–R8）對照與驗證（§0.7）

針對 `Claude2` 對候選 `c2b097ef08d63d32f7962e5f9f3bcc2e6c69b1b8` 之第 1 輪退修（R1–R8），已於 `d397fcad` 與 `b3dd6ad6` 逐項修復，並於 `b3dd6ad6` 完整重跑 35 項（未拼接舊收據）：

| Finding | 原始碼依據與修改位置 | 舊版重現（`c2b097ef`） → 修正版結果（`b3dd6ad6`） | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| R1（`UC-14.return`） | `ServiceFulfillmentWorkbench.tsx:179`（`記錄結案`）、`CaseDetail.tsx:45`（`結案`）；`operations.mjs` `evaluateComplaintResolveGuard`、`evaluatePositiveResolveControl`、`runUc14Return` | 舊版只在「處理與履約」數 exact `結案`（必為 0）且未等載入；新版等案件載入完成後核對「處理與履約」無 `記錄結案`、再切「案件歷程」`案件詳情` header 驗 `結案` 停用且 `title="目前角色或狀態不允許結案"`，並以 `support.case_id` 正向對照確認 `service-agent` 可見 `記錄結案` 與啟用之 `結案`。 | `node --test` R1 回歸測試退出 `0`；Run `51960658096`/1（`b3dd6ad6`）`UC-14.return` `passed`；截圖 `UC-14.return-complaint-work-tab.png`、`UC-14.return-after.png` | `d397fcad` Run `51958178285` 曾因 `main.m13-stack header.m13-panel h1` strict mode 命中 2 個 header 失敗，已於 `b3dd6ad6` 限縮至 `案件詳情` header |
| R2（`UC-14.exception`） | `operations.mjs` `runUc14Exception` | 舊版未等載入就數按鈕且 `after` 停在載入中畫面、403 分支硬寫 `case_version: 1`；新版等 `header`、`承辦人` 與 `實際履約` 區完整載入並捲入視窗截圖後才返回佇列，移除硬寫 `case_version: 1`，另加 `analyst-signer`（可見 `記錄實際履約`）與 `service-supervisor`（可見 `核對並指派`）正向對照。 | Run `51960658096`/1 `UC-14.exception` `passed`（`case_version: 4`）；截圖 `UC-14.exception-before.png`、`UC-14.exception-after.png`、`UC-14.exception-positive-control-analyst.png` | 無 |
| R3（`UC-12.entry`） | `SourcePerformance.tsx`；`operations.mjs` `isActiveCrmSourceStatus`、`parseCrmCohortCard`、`compareCohortSnapshots`、`readDomCohorts`、`runUc12Entry` | 舊版掃描整個 `section`（含 `S02` 頁籤文字）並誤寫 S01/S02 同源；新版由 `p[role="status"]` 核對作用中來源名稱，自 `S01` 切到 `S02` 再切回 `S01`，逐欄比對 DOM `offer`/`ruleVersion`/`month`/`segment`/`campaign`/`maturityDays` 完全一致。 | `node --test` R3 回歸測試退出 `0`；Run `51960658096`/1 `UC-12.entry` 與 `UC-12.recovered` 皆 `passed`；截圖 `UC-12.entry-before.png`、`UC-12.entry-after.png`、`UC-12.recovered-after.png` | `d397fcad` Run `51958178285` 曾因 `readDomCohorts` 內 `perf.locator("h3")` 相對篩選逾時，已於 `b3dd6ad6` 改為 `page.locator("h3")` |
| R4（`UC-08.recovered`、`UC-11.return`） | `operations.mjs` `runUc08Recovered`、`runUc11Return` | 舊版在未發生點擊處記入 `ctx.interact("click", ...)`；新版移除虛擬互動，兩項 `ui_interactions` 均僅記真實操作（`UC-08.recovered`: `[]`，`UC-11.return`: 僅記實際來源頁籤點擊）。 | Run `51960658096`/1 `operations.json` 查核通過 | 無 |
| R5（`UC-08.recovered`） | `publication/service.py:327,393,927`、`synthetic_identities.py:101`；`operations.mjs` `runUc08Recovered` | 舊版以無權角色 `service-agent` 檢視 UI-17 並將結果僅歸為缺第二筆發布（`not_run`）；新版改以唯一具 `link_publication_correction` 權限的 `analyst-reviewer` 開啟 UI-17，實測 `get_publication` 遺漏 `analyst_reviewer` 回 HTTP `403`（`無權限`），改列 **`failed`（`defect_classification: "product"`、`product_card: "UX5-DELIVERY"`）**，並將缺第二筆已發布替代發布另列 `separate_data_gap`。 | `node --test` `UC-08.recovered` 產品缺陷驗證退出 `0`；Run `51960658096`/1 `UC-08.recovered` `failed`（`product`）；截圖 `UC-08.recovered-before.png`、`UC-08.recovered-after.png` | 截至 `origin/dev`，`publication/service.py` `get_publication` 仍未含 `analyst_reviewer`；另仍缺第二筆已發布替代發布（追 `#111`） |
| R6（`UC-09.return`） | `member_portfolio/service.py:239`；`operations.mjs` `runUc09Return` | 舊版未揭露 `member-b` 本人仍見原 Portfolio／Agent 關聯，亦未加驗顧問與主管撤權後狀態；新版同時核對並截圖：本人保留顯示歷史關聯（`service.py:239`）、`member-portfolio-advisor` 已無該契約、`member-portfolio-supervisor` 狀態轉為 `待會員確認資料用途` 且 `目前沒有可使用的來源與 Agent 關聯。`（0 綁定欄位）。 | Run `51960658096`/1 `UC-09.return` `passed`；截圖 `UC-09.return-member-post-withdrawal.png`、`UC-09.return-advisor-hidden.png`、`UC-09.return-after.png` | 無 |
| R7（`UC-09.entry`） | `operations.mjs` `runUc09Entry` | 舊版斷言 `actual` 硬寫 `"checked"` 與 `true`；新版改記畫面實值 `headingText` 與 `expiryTimeText`（`2027-12-26T14:32:05.856818Z`）。 | Run `51960658096`/1 `UC-09.entry` `passed`；截圖 `UC-09.entry-after.png` | 無 |
| R8（`UC-13.recovered`） | `operations.mjs` `evaluateEntitlementRows`、`runUc13Recovered` | 舊版以 `some(active)` 驗證；新版改以 `every()` 且核對筆數等於 `upgrade.entitlements.length`（2 筆 `model_signal_subscription` 皆 `active`）。 | `node --test` R8 回歸測試退出 `0`；Run `51960658096`/1 `UC-13.recovered` `passed`；截圖 `UC-13.recovered-after.png` | 無 |

## 執行紀錄

### 第一階段（`UC-08.entry` 單項驗證）

- 提交：`1d040ca960d59001529aab5d42380276b5cae67d`（PR `#594`）
- Run／attempt：[`51881817779`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51881817779)／1（`success`）
- 主控台 Operations Receipt SHA-256：`12104fc384ebcccf0f584163f5ce7a7d499ad30aafd58a77b17d4c7269fb5ef1`
- 結果：`passed: 1`、`failed: 0`、`not_run: 0`、`images_verified: 3`（離線 `--verify` 退出 `0`；3 張截圖已逐張目視核對）

### 第二階段（第 2 輪 Commit A 正式 35 項完整重跑收證）

> 本卡將「收證版本」與「結果紀錄」拆分為兩個提交：
> - **Commit A（`f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9`）**：分支 `antigravity2/ux4-uat-dev-10`（PR `#738`，接續 `9557b0a765ec1da93678a232404746c38104f819` 與 PR `#749` 退修）一次修完 `#749` 六組誤收退修（含 `UC-12.normal` 成熟群組 `sample == denominator`、`assigned == sample + immature`、唯一 UUID `opportunity_ids` 與前後切換一致性），在代管 Windows Edge 依 `EXECUTION_ORDER` 重跑 `UC-08` 至 `UC-14` 共 35 項（Run `52833891099`）。`UC-12.normal` 與 `UC-08.return` 通過。`UC-08.recovered` 仍因受測版 `7253c900` 的產品缺陷（`UX5-DELIVERY`，HTTP `403`）失敗，收證工作以退出碼 `1` 結束並上傳完整原件。
> - **Commit B（README-only 紀錄提交）**：直接接在 Commit A 之後，只改三份批次 README。符合略過條件時，工作流不重跑收證。**略過不算通過，實測結果以 Commit A 原件為準，其中 6 項凍結 `M` 產品缺陷仍失敗。**

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9` |
| Run／attempt | [52833891099](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52833891099)／1 |
| 主控台 Operations Receipt SHA-256 | `5b2ce485242ecaba4a3cb891eedcfee44472a05bb8a66d8ffd4cac2ccea8c15e` |
| `records.json` SHA-256 | `a1740b2b046d3412dd18eea36b179bd9b6cfd1be331363819b3d403cca3e0744` |
| `matrix_sha256`／`operations_sha256` | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`／`43714f2c1a22cbf9c83e6bab4d34cb5f06a0b2ea70cde36e920a50f19e4165da` |
| 產物 | artifact ID `18275521400`，原始 ZIP `5127511` bytes，SHA-256 `68703511dec915b4a1c0c893e8f8efcf070ee9687e328bd7965ad48bdc5a4b8e`。`81` 張 PNG，`72` 個相異雜湊。attempt 取自派工紀錄，原件沒有這個欄位 |
| 35 項結果統計 | **`passed: 32`、`failed: 1`、`not_run: 2`** |
| 離線核驗（本機） | `--verify --runner-sha f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9 --allow-item-failures` 退出 `0`；不加旗標（嚴格驗證）退出 `1`（`bundle contains 1 failed item(s)`）；錯版 `--runner-sha` 退出 `1`。`images_verified: 81`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `1`（因 1 項產品缺陷 `failed`，依規工作失敗但仍上傳全部原件並續跑不受影響項目） |

> DEV-8 前版 Commit A `3bf6e2173cba6fcb6f503ec60a9a6a607f22145c`／Run [`52810448403`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52810448403)／1：收據 `2554940c477f2ea3d264ff101bc24e01ce49fe4677f2b253380c22eef13d689d`，`records` `d2d46a0ab1118f8285805dfc2dc323a70c21e9b0db2139555f52d376d2415eb1`，`operations` `48f11cc1ec839d9d69c840fc89da192e4ac9149bb8d7fb4284a87c224477b069`，產物 `18266150996`／`5131721` bytes／ZIP SHA-256 `893ec603482360a56e2fb9dab6bacce56ae56845fb2743de3fd56df092241e3b`／`81` PNGs／`72` unique，`32/1/2`。

> DEV-8 前版 Commit A `df149b911be8a314fcf194d8984156d2eb3030c9`／Run [`52785023979`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52785023979)／1：收據 `13fa150f5162549342d79cdbccb4aab551acd215a3463b9d15354a3028736fbe`，`records` `7cb734308cb336233b95b8f67757785e7a3ac3334e5fbdf9500a0b6ae79b1b43`，`operations` `6809a6bd34095c365d5fdf2739b950df435a679718fa27097692a05f59431b8e`，產物 `18255426382`／`5124406` bytes／ZIP SHA-256 `7ea6767751e0942ef75bd84ec326c3e50423dd1c6a4852f7c3655cefa43d0004`／`81` PNGs，`32/1/2`。

> DEV-8 前版 Commit A `bd73acb5aaa1f3e06607c5c312b26544da4c3591`／Run [`52740310807`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52740310807)／1：收據 `ec9f7053d6e9d1c52d1436d543f2ac30570ca8d871cee63784ae03dec8c7ed46`，`records` `6bade2c943134891fd46f2683f95253b6bd648ea86e4697565b235e8372e84fe`，`operations` `ea6c24a4b486d648f619a40d6fdcc4f40d4e1cd1a3759955de4bf92596a72526`，產物 `18235479279`／`5154619` bytes／ZIP SHA-256 `1154371da413a27edc446f9b10adc9819d9dff5563aa19326ed8b8e6c36055ab`／`81` PNGs，`32/1/2`。

> DEV-8 前版 Commit A `a58304411116b9bf8ad1d9b8f643e1a3794b4d20`／Run [`52683251130`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52683251130)／1：收據 `86fd5ac85696a501aab76e589c499805265e5671ecc165de7d043379fcacbc61`，`records` `36202953de93f3c135db630f1d2d8a331d62535c257489db6574545ce21d4cce`，`operations` `ea942bf530c925dcc6702579693d859e19ba9cc46b587afa98dad3551f1170ad`，產物 `18213575582`／`5118678` bytes／`81` PNGs，`32/1/2`。

> 歷史基準：前輪 DEV-10 `c2ee3738cff9b35e8ff79f2e1a4e73cae431d0a8`（Run [`52653033886`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52653033886)／2，收據 `c3efd2527b8168e12c2227792efdf433d87ac0830adffc3d5afba9f06e383e9b`，`records` `ea9735a159805cea4bc3dcd76f557b9b179aacb02f22264be9530e8d6833dc00`，`operations` `ef5f1972264a3fb9ab9fce8df1b3915b5cfcb0561ce522bb413c6b8d8b37f995`，產物 `18201142542`／`5113471` bytes／`81` PNGs，`32/1/2`；attempt 1 收據 `ed272493acd7585233e378240f2269a5c34ed2b47e7a15256e4b206f3b8ab1a5`，`30/3/2`）；DEV-8 第 2 輪 Commit A `b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a`（Run [`51960658096`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658096)／1，收據 `f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065`，`records` `a126adf07cff202deb2e9efc62d0fd4155e0ce0571b5d8dd71f6110deed0d66d`，`operations` `a9c40509a911591d292ae736bb0951c17ca8d1d18fde1d864acf81a8d13fdc57`，產物 `17917620979`／`5067870` bytes／`81` PNGs，`31/1/3`）；第 1 輪 Commit A（`8906383dde222fcf9f93c746b24cda42f3c3f599` / Run `51885639498`/1，收據 `223c406600d6fa540dd195c76367fba82330bdf3528039feb106f0dd24625605`，`31/0/4`）、`c2b097ef`（Run `51950214856`/1，收據 `5186b05dacbbbc0fc235390b45e3a0c704046d570a2ced510f0bcf20a2c97375`，`31/0/4`）、`d397fcad`（Run `51958178285`/1，收據 `f69138dccf4ca7757edd08f300b98a4ba54362c8200af1cea7ac8a0892f30b0d`，`28/4/3`）。

## 本批新發現之產品缺陷（`UC-08.recovered` → `UX5-DELIVERY`）

- **ID／分類**：`UC-08.recovered` — **`failed`（`defect_classification: "product"`、`product_card: "UX5-DELIVERY"`）**
- **受測產品檔**：`apps/api/src/modules/publication/service.py`（`327`, `393`, `927`）與 `apps/api/src/longhao_platform/synthetic_identities.py:101`
- **觸發情境與預期／實際差異**：`link_publication_correction` 僅授權 `{"analyst_reviewer"}`，而合成身分 `analyst-reviewer` 僅具 `analyst_reviewer` 角色；但 `get_publication`（`service.py:393`）僅授權 `{"analyst", "service_agent", "compliance_reviewer"}`，遺漏 `analyst_reviewer`。因此 `analyst-reviewer` 開啟 UI-17 `/publications/:id` 回 HTTP `403`（「無權限：此發布不存在或不在你的授權範圍。」），無法查看或使用更正表單。
- **`origin/dev` 現況**：截至本輪查核，`origin/dev` 的 `publication/service.py:472` 仍未包含 `analyst_reviewer`。本卡只收證不改產品，交 `UX5-DELIVERY` 承接。
- **獨立資料缺件（另列）**：`MODEL-SYN-01` 於 `manual_scenarios.py` 僅預置單一已發布版本，另缺第二筆已發布替代發布與撤回情境（追 `#111`）。

## 35 項逐項結果（UC-08 至 UC-14）

執行順序固定為 `UC-08.*` → `UC-09.entry/normal/exception` → `UC-10.*` → `UC-11.*` → `UC-12.*` → `UC-13.*` → `UC-14.*` → **`UC-09.return`** → **`UC-09.recovered`**（`UC-09.return` 撤銷原授權，依矩陣排在 `UC-10` 與 `UC-09` 正向／例外之後）。

| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明／缺件／產品缺陷 |
| --- | --- | --- | --- | --- | --- |
| `UC-08.entry` | `passed` | `service-agent, delivery-operator` | `GET 200` | `UC-08.entry-before.png`, `UC-08.entry-deliveries-list.png`, `UC-08.entry-after.png` | UI-17 `/publications/:id` 核對 `published`／`受眾人數：1`／`報告版本`，`/deliveries?publication=...` 篩選會員恰 1 筆並展開核對會員、交付、權益與快照版本；註：`CorrectionWorkspace` 未渲染 `signature_id`／`audience_snapshot_id`／`snapshot_sha256`／`rule_version`，已以 `api_only_*` 註記核對 |
| `UC-08.normal` | `passed` | `delivery-operator` | `GET 200` | `UC-08.normal-before.png`, `UC-08.normal-model-detail.png`, `UC-08.normal-after.png` | `model.delivery` 為 `delivered`（`read_at` 未提供／不支援），`private.delivery` 為 `accepted`（`delivered_at` 未提供），兩交付與會員明確分離未混算 |
| `UC-08.exception` | `passed` | `delivery-operator` | `GET 200` | `UC-08.exception-before.png`, `UC-08.exception-after.png` | `recovery.unknown.0` 顯示 `目前狀態：unknown`、`結果未明，僅查詢原交付，不重送。`，且 `送出重驅申請` 停用 |
| `UC-08.return` | `passed` | `delivery-operator` | `GET 200, POST 202` | `UC-08.return-before.png`, `UC-08.return-after.png` | 送出 `POST /api/v1/deliveries/{id}/reconciliation`（`202`）後保持原交付 ID，狀態由 `unknown` 更新為 `accepted`、顯示 `synthetic-original-message` 且版本遞增 |
| `UC-08.recovered` | `failed` | `delivery-operator, analyst-reviewer` | `GET 200, GET 403` | `UC-08.recovered-before.png`, `UC-08.recovered-after.png` | **產品缺陷（`UX5-DELIVERY`）**：已核對 `model.delivery` 原始回執去重為 1 筆（`c66be720-...` / 事件 `28e5c464-...`）；但唯一具 `link_publication_correction` 權限之 `analyst-reviewer` 開啟 UI-17 回 HTTP `403`（「無權限」），因 `publication/service.py:393` `get_publication` 遺漏 `analyst_reviewer`。另列資料缺件：`MODEL-SYN-01` 僅預置單一已發布版本，缺第二筆已發布替代發布與撤回情境（追 `#111`）。無虛擬點擊（`ui_interactions: []`） |
| `UC-09.entry` | `passed` | `member-portfolio-advisor` | `GET 200` | `UC-09.entry-before.png`, `UC-09.entry-after.png` | 親帶顧問開啟 `private.contract`，畫面核對 `專屬投組可使用`、契約標題與 `親帶權益效期` 實值（`2027-12-30T11:29:10.447089Z`） |
| `UC-09.normal` | `passed` | `member-portfolio-supervisor` | `GET 200` | `UC-09.normal-before.png`, `UC-09.normal-after.png` | 主管核對 `授權用途`（含 `專屬投組分析`）、`授權版本`、`Member Portfolio reference`（`private.portfolio`）與 `Pantheon Agent reference` |
| `UC-09.exception` | `passed` | `member-a` | `GET 200` | `UC-09.exception-before.png`, `UC-09.exception-after.png` | `member-a` 在 F12 看不到 `private.contract`（顯示 `目前沒有可檢視的親帶契約。` 與 `目前沒有可撤回的資料授權。`），鍵盤跳轉主要內容後另核對本人申辦版本 |
| `UC-09.return` | `passed` | `member-b, member-portfolio-advisor, member-portfolio-supervisor` | `GET 200, POST 200` | `UC-09.return-before.png`, `UC-09.return-withdrawn.png`, `UC-09.return-member-post-withdrawal.png`, `UC-09.return-advisor-hidden.png`, `UC-09.return-after.png` | **排在 `UC-10.*`～`UC-14.*` 之後執行**：`member-b` 撤回授權（`POST /authorization` 回 `200`），可撤回清單清空，工作區轉為 `待會員確認資料用途` 與 `尚無有效用途授權`；已揭露 `member-b` 本人依 `member_portfolio/service.py:239` 仍可見原 Portfolio／Agent 關聯，同時核對顧問已看不到該契約、主管顯示 `目前沒有可使用的來源與 Agent 關聯。`（0 綁定欄位） |
| `UC-09.recovered` | `passed` | `member-portfolio-supervisor, member-b` | `GET 200` | `UC-09.recovered-before.png`, `UC-09.recovered-after.png` | 主管畫面確認 `待會員確認資料用途` 且 `目前沒有可使用的來源與 Agent 關聯。`；`member-b` 展開 `授權履歷` 核對版本 2（`撤回`）與版本 1（`分析與回報`）之時點與歷史完整保留（依 `member_portfolio/service.py`，`authorization_history` 僅對本人回傳） |
| `UC-10.entry` | `passed` | `analyst` | `GET 200` | `UC-10.entry-before.png`, `UC-10.entry-after.png` | F04 搜尋 `private.event` 開啟 `private.decision`，畫面顯示事件與乙之專屬投組 `private.portfolio` |
| `UC-10.normal` | `passed` | `delivery-operator` | `GET 200` | `UC-10.normal-before.png`, `UC-10.normal-after.png` | `/deliveries?publication=<private.publication>` 僅 1 筆唯一收件人（`member-b`），不含 `member-a` |
| `UC-10.exception` | `passed` | `member-a` | `GET 200` | `UC-10.exception-before.png`, `UC-10.exception-after.png` | `member-a` 在 F12 看不到 `private.contract`，無任何 `送出本人回報` 按鈕 |
| `UC-10.return` | `passed` | `member-portfolio-supervisor` | `GET 200, POST 404` | `UC-10.return-before.png`, `UC-10.return-after.png` | 以不存在來源快照 UUID 送出重綁（預期 `POST /portfolio` 回 `404`），畫面顯示 `找不到屬於本會員的已驗證資料來源。`，原 `Member Portfolio reference` 保持不變 |
| `UC-10.recovered` | `not_run` | `member-b` | `GET 200` | `UC-10.recovered-before.png`, `UC-10.recovered-after.png` | 已在畫面核對既有合成決策 `ef9e09cf-...` 顯示 `未採納・執行狀態未知` 及展開 `回報歷史` 無成交證據（並以正向對照確認 `member-b` 可見 `送出本人回報`）；但補研決策 `private.decision`（`871dc981-...`）未出現在 F12 `decisions` 清單（依矩陣不得冒充） |
| `UC-11.entry` | `passed` | `sales-supervisor` | `GET 200` | `UC-11.entry-before.png`, `UC-11.entry-s04.png`, `UC-11.entry-after.png` | 逐一點選 `S01`–`S07`，確認 7 來源皆為 `v1` `生效中` 且各自條件相異（正向對照：`sales-supervisor` 可見 `產生名單並公平分派`） |
| `UC-11.normal` | `passed` | `sales` | `GET 200` | `UC-11.normal-before.png`, `UC-11.normal-after.png` | `sales` 僅見本人獲派商機（無 `產生名單並公平分派` 按鈕），開啟後核對 `機會承辦`、`入選條件`、`聯絡同意` |
| `UC-11.exception` | `passed` | `sales-supervisor` | `GET 200` | `UC-11.exception-before.png`, `UC-11.exception-after.png` | `S02` 顯示 `已有未結商機，抑制重複` 且未建立重複商機連結（正向對照：已指派列含商機連結） |
| `UC-11.return` | `not_run` | `sales` | `GET 200` | `UC-11.return-before.png`, `UC-11.return-after.png` | 合成環境未預置 `contact_consent_revoked` 候選，且 F06 無撤回聯絡同意操作入口（矩陣註記：撤銷與跨案件負例另跑 `crm`）；無虛擬點擊 |
| `UC-11.recovered` | `passed` | `sales, sales-supervisor` | `GET 200, POST 200` | `UC-11.recovered-before.png`, `UC-11.recovered-after.png` | `sales` 對原商機記錄聯絡結果 `contacted`／`uc11_follow_up`，主管以原商機 ID 檢視顯示 `成功聯絡・下一步：uc11_follow_up` 且版本遞增 |
| `UC-12.entry` | `passed` | `sales-supervisor` | `GET 200` | `UC-12.entry-before.png`, `UC-12.entry-after.png` | F07 `/crm/funnel` 核對 `S01` 狀態列（`新客留資・...`）與分群卡 `online@offer-2026.11・v1・2026-12`／`初次接觸／合成來源批次・7 天觀察期`，切至 `S02`（`活動後同意聯絡・...`）再切回同一來源 `S01`，逐欄核對方案、規則版、月份、客群、活動與觀察期前後完全一致 |
| `UC-12.normal` | `passed` | `sales-supervisor` | `GET 200` | `UC-12.normal-before.png`, `UC-12.normal-after.png` | `runUc12Normal` 僅採切回 S01 後之實際 `cohorts` 回應（`s01_return_cohorts_200`）與當前 DOM 逐項核對成熟分母（`2／2`）、規則（`v1`）與觀察窗（`7` 天），移除切換前回應及預設 `?? 1` 值（`s01_mature_denominator_visible_after_roundtrip`、`s01_rule_and_window_visible_after_roundtrip`）；同時維持樣本不足（`sample=2 < 3`，`success_rate=null`）不影響 `UC-12.exception` |
| `UC-12.exception` | `passed` | `sales-supervisor` | `GET 200` | `UC-12.exception-before.png`, `UC-12.exception-after.png` | `S01` 來源整體列顯示 `樣本不足` 與 `不可計算`，未顯示假 `0%` |
| `UC-12.return` | `passed` | `sales-supervisor, sales-supervisor-2` | `GET 200, POST 200` | `UC-12.return-before.png`, `UC-12.return-after.png` | 建立並模擬 `v2` 後由獨立主管 `sales-supervisor-2` 退回；`v2` 顯示 `已退回`，`v1` 列維持 `生效中` |
| `UC-12.recovered` | `passed` | `sales-supervisor, sales-supervisor-2` | `GET 200, POST 200` | `UC-12.recovered-before.png`, `UC-12.recovered-worklist-after.png`, `UC-12.recovered-after.png` | 建立並模擬 `v3` 後由 `sales-supervisor-2` 核准生效排程（`已核准`）；重查 F07 逐張核對歷史分群卡仍保留 `v1` |
| `UC-13.entry` | `passed` | `sales, contract-operator` | `GET 200, GET 403` | `UC-13.entry-before.png`, `UC-13.entry-after.png` | F09 `sales` 見固定價、期間、容量且無會員申辦按鈕（背景 `GET /api/v1/applications` 為預期 RBAC `403`）；另核對有效契約版本 |
| `UC-13.normal` | `passed` | `member-a` | `GET 200` | `UC-13.normal-before.png`, `UC-13.normal-after.png` | 勾選 1 模型為 `1200.00 TWD`，勾選 2 模型為 `2400.00 TWD` |
| `UC-13.exception` | `passed` | `member-a` | `GET 200` | `UC-13.exception-before.png`, `UC-13.exception-after.png` | 核對申辦表單所有輸入元件，可編輯價格／金額／折扣／幣別欄位數為 `0`（API 層改價負例依矩陣另跑 `subscriptions`） |
| `UC-13.return` | `passed` | `member-a, contract-operator` | `GET 200` | `UC-13.return-before.png`, `UC-13.return-after.png` | 拒絕升級案顯示 `公司承接：拒絕`，原契約 `standard.contract_id` 維持 `effective` |
| `UC-13.recovered` | `passed` | `sales, contract-operator` | `GET 200, GET 403` | `UC-13.recovered-before.png`, `UC-13.recovered-after.png` | 重查 F09 固定方案（背景 `GET /api/v1/applications` 為預期 RBAC `403`），再查 `upgrade.contract_id` 契約 `effective` 且以 `every()`＋筆數核對 `2` 筆 `model_signal_subscription` 權益皆 `active` |
| `UC-14.entry` | `passed` | `service-agent` | `GET 200, POST 201` | `UC-14.entry-before.png`, `UC-14.entry-after.png` | 於原案附加 `line` 通路來訊（`201`），切至 `案件歷程` 分頁核對 `跨通路時間軸` 顯示同案 `line`／`uc14_cross_channel_check` |
| `UC-14.normal` | `passed` | `service-agent` | `GET 200` | `UC-14.normal-before.png`, `UC-14.normal-advisory.png`, `UC-14.normal-after.png` | 切換 `行政客服與申訴` 與 `顧問服務` 雙佇列（`aria-pressed="true"`），再開啟 `support.case_id` 核對預置草稿 `support.draft` |
| `UC-14.exception` | `passed` | `service-agent, analyst-signer, service-supervisor` | `GET 200` | `UC-14.exception-before.png`, `UC-14.exception-after.png`, `UC-14.exception-positive-control-analyst.png` | 等 `實際履約` 區完整載入並截圖，確認 `service-agent` 檢視顧問案 `standard.case_id` 無 `記錄實際履約` 與 `核對並指派`；正向對照：`analyst-signer` 可見 `記錄實際履約`、`service-supervisor` 可見 `核對並指派` |
| `UC-14.return` | `passed` | `service-supervisor, service-agent` | `GET 200, POST 200` | `UC-14.return-before.png`, `UC-14.return-assigned.png`, `UC-14.return-complaint-work-tab.png`, `UC-14.return-after.png` | 主管指派獨立合資格承辦處理 `support.complaint`（`200`）；原 `service-agent` 重開該案等載入完成後，於 `處理與履約` 分頁無 `記錄結案`、於 `案件歷程` 分頁 `案件詳情` 內 `結案` 按鈕停用且 `title="目前角色或狀態不允許結案"`；正向對照：`support.case_id` 兩分頁皆允許結案 |
| `UC-14.recovered` | `passed` | `analyst-signer` | `GET 200` | `UC-14.recovered-before.png`, `UC-14.recovered-after.png` | 核對 `實際履約` 顯示 `35 分鐘`、`contract_service_id` 與 `report_version_id`，並切換分頁往復確認 |

## `UX4-UAT-DEV-7` 既有 4 項 `failed` 與 6 項 `not_run` 盤點（及共用重構非回歸驗證）

依據主線 `f0afa814c3c126582f1f51cd5dd8f828d31e45b4`（Commit A `ff055e5a3573f5cf0f85d899da61beb8a3ca6118`、Run [`51824306556`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51824306556)／1、收據 `f9330dc2fb9d4d63f28f53781a0c0b9fb74b7649a1ac99b0ba8ae34ecf98e472`）：涵蓋 `UC-01` 至 `UC-07` 共 35 項（`passed: 25`、`failed: 4`、`not_run: 6`），與本卡 `UC-08`..`UC-14` **零重疊**。

### 共用檔重構後 DEV-7 重跑非回歸對照（工具回歸 `0` 項）

因本 PR 修改 `tools/ux4-uat-operations-windows/{operations.mjs,run_operations.py,test_operations.mjs}`，依原觸發規則同步重跑既有 DEV-7 工作流（未修改 DEV-7 workflow、未放寬斷言、不將紅燈冒充綠燈）：

| 提交 | Run／attempt | 統計 | 失敗分類（產品缺陷 vs 工具回歸） |
| --- | --- | --- | --- |
| `1d040ca9` | [`51881817790`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51881817790)／1 | `passed: 25`、`failed: 4`、`not_run: 6`（收據 `df6f2ea7...c5e`、`68` PNGs） | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |
| `c3b0eca3` | [`51884760588`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51884760588)／1 | `passed: 25`、`failed: 4`、`not_run: 6` | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |
| `b9e3e118` | [`51887142393`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51887142393)／1 | `passed: 25`、`failed: 4`、`not_run: 6`（收據 `9337ce0b...d397`、`68` PNGs） | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |
| `d397fcad` | [`51958178273`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51958178273)／1 | `passed: 25`、`failed: 4`、`not_run: 6`（收據 `c5d70ddb...9987`、`68` PNGs） | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |
| `b3dd6ad6` | [`51960658094`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658094)／1 | `passed: 25`、`failed: 4`、`not_run: 6`（收據 `28788a2f...4551`、`68` PNGs） | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |
| `c2ee3738` | [`52653033856`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52653033856)／1 | `passed: 29`、`failed: 4`、`not_run: 2`（收據 `7bf114e1...5061`、`77` PNGs） | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |
| `a5830441` | [`52683251361`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52683251361)／1 | `passed: 29`、`failed: 4`、`not_run: 2`（收據 `537cc572...883d`、`77` PNGs） | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |
| **`bd73acb5`（目前 DEV-10）** | [`52740310917`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52740310917)／1 | `passed: 29`、`failed: 4`、`not_run: 2`（收據 `ad2195d9...c164`、`77` PNGs） | 既有 `7253c900` 產品缺陷 **`4`** 項、工具回歸 **`0`** 項 |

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

獨立審查者 `Claude2` 核驗第 2 輪 Commit A（`b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a` / Run `51960658096`，原件已放置於唯讀 `/tmp/ux4-dev8-round2-51960658096/evidence`）：

```sh
python3 -B tools/ux4-uat-operations-uc08-14/run_operations.py \
  --verify /tmp/ux4-dev8-round2-51960658096/evidence \
  --sha256 f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065 \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --uat-pr 120 \
  --scope uc08-uc14 \
  --allow-item-failures
```

核對 `A..B` 差異僅含核准雙批次 README：

```sh
git diff --name-only b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a HEAD
```

測試雙批次 README-only skip：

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

## UX4-UAT-DEV-10 統一三批次 README-only skip 與同版結果（接回母卡 `UX4-UAT`）

- 本批 `DEV-8` `run_operations.py` 與共用 `DEV-7`／`DEV-9` 已統一三批次 `sibling_readme_rel_paths`，要求 Commit A 為 Commit B 直接父提交、非 README 變更不得略過、觸發批次 README 缺一不得略過、各組須綁定同一 Commit A 且收據摘要不得與前一版相同或跨組重複。
- Commit B 略過收證不算通過，實測結果以 Commit A（`f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9`）原件為準：DEV-7 `29/4/2`、DEV-8 `32/1/2`、DEV-9 `70/1/18`，合計 131 過、6 敗、22 筆非原型未執行、231 筆原型未執行，共 390 列不重不漏。前版 `3bf6e2173cba6fcb6f503ec60a9a6a607f22145c`、`df149b911be8a314fcf194d8984156d2eb3030c9`、`bd73acb5aaa1f3e06607c5c312b26544da4c3591` 與 `a58304411116b9bf8ad1d9b8f643e1a3794b4d20` 的計數相同。母卡 `UX4-UAT` 兩項驗收未登錄，維持 `acceptance: "pending"`。
- `DEV-8 node` 離線測試：`18/18` 通過（0 fail / 0 skipped；含 `runUc12Normal` 切回 S01 後 DOM 成熟分母／規則／觀察窗核對、移除預設 `?? 1` 值與 PR `#738` `--verify --runner-sha` 反例）。
- **PR `#738`（`d64b6a25` / Commit A `c2ee3738` → 最終 Commit A `a5830441`）Codex 獨審 §0.7 退修（DEV-8 範圍）**：
  - Findings 1–3：`verify_bundle` 強制校驗 40-hex `runner_sha`（不再硬鎖舊 `b3dd6ad6` 放行混版）；共用驗證器強制 `UC-12.normal` 綁定角色、操作、HTTP 路徑、`rule_version === "v" + rule_number`、`observation_window_days` 與 `mature_cohorts_count > 0`。
  - **已解除原 scope blocker 並完成實測**：新增授權 `tools/ux4-uat-operations-uc08-14/operations.mjs` 後，已重寫 `runUc12Normal`（匯出 `parseSampleDenominatorCell`、`matchMatureCohortInDom`、`readDomCohortDetails`），改僅依切回 S01 後之實際 `cohorts` 回應與當前 DOM 逐項核對成熟分母、規則與觀察窗，刪除切換前回應與預設值；Run `52683251130`/1 實測 `UC-12.normal` 通過、`UC-08.return` 確定性通過（`32/1/2`，0 `operation` 失敗）。
  - 變異負例實測：將真實 `a5830441` 原件 `UC-12.normal` `rule_version` 篡改為 `"v999"`，驗證器拒絕（`exit=1`）。
- **`a5830441` 之後的修正**：分支 `claude/ux4-uat-dev-10` 收緊了共用驗證器，並調整 DEV-9 收證動作。逐項重現、尚未取得的同版 Edge 原件與離線結果見 [DEV-9 README 第五節](../ux4-uat-remaining-windows/README.md)。
- **`bd73acb5` 同版原件（前版紀錄）**：21 筆逐案結果、圖像核對限制與 390 列對帳見 [DEV-9 README 第七節](../ux4-uat-remaining-windows/README.md)。
- **PR `#749` 退修（`6fb02c90` → `df149b91`）**：`UC-12.normal` 及對照案 `UC-12.entry`，JS 與 Python 兩端都核對完整步驟、請求順序、輸入與實測值。留有缺件說明、含 5xx 或實測狀態碼不符的項目不得通過。群組儲存格須完整等於樣本／分母，`2／20` 不再因前綴相同而通過。`bd73acb5` 的 DEV-8 原件仍通過新驗證器。新版同版原件結果見下一條與 [DEV-9 README 第八、九節](../ux4-uat-remaining-windows/README.md)。
- **`df149b91` 同版原件（前版紀錄）**：Run `52785023979`／1、artifact `18255426382`（ZIP SHA-256 `7ea6767751e0942ef75bd84ec326c3e50423dd1c6a4852f7c3655cefa43d0004`、收據 `13fa150f5162549342d79cdbccb4aab551acd215a3463b9d15354a3028736fbe`），`32/1/2`，嚴格驗證退出 `1`、完整性驗證退出 `0`；54 項實件反例、雙向混版反例與 Node `18/18` 詳見 [DEV-9 README 第九節](../ux4-uat-remaining-windows/README.md)。
- **`423bc564` 同版原件與本輪修正**：Run `52864996214`／1、artifact `18287378337`，`32/1/2`，見 [DEV-9 README 第十二節](../ux4-uat-remaining-windows/README.md)。`UC-10.recovered`、`UC-11.return` 只把狀態改成通過曾被接受，現由共用驗證器的 `PASSED_OPERATIONS` 拒收，其餘通過案也須保有完整步驟、請求與斷言。修正後的同版原件未收，上方主表仍是 `f39033d3`。
- **`f39033d3` 同版原件（目前正式紀錄）**：修正 `#749` 六組退修（`UC-12.normal` 依 M `crm/ux_sources.py:307-374` 強化 `sample == denominator > 0`、`assigned == sample + immature`、唯一 UUID `opportunity_ids`、`minimum_sample >= 1` 與 `expected`/`actual` 雙側核對；`UC-12.entry` 補齊完整控制項斷言；並同步 `manual_matrix.json` metadata 綁定）。Run `52833891099`／1、artifact `18275521400`（ZIP `5127511` bytes、SHA-256 `68703511dec915b4a1c0c893e8f8efcf070ee9687e328bd7965ad48bdc5a4b8e`、收據 `5b2ce485242ecaba4a3cb891eedcfee44472a05bb8a66d8ffd4cac2ccea8c15e`），`32/1/2`，`81` PNG（`72` unique），嚴格驗證退出 `1`、完整性驗證退出 `0`、錯版 `--runner-sha` 退出 `1`。詳見 [DEV-9 README 第十一節](../ux4-uat-remaining-windows/README.md)。
- **`3bf6e217` 同版原件（前版紀錄）**：僅移除 DEV-7 `operations.mjs:704` 行尾空白（修正 `quick-checks` Run `52793479992` `whitespace exit=2`）。Run `52810448403`／1、artifact `18266150996`（ZIP `5131721` bytes、SHA-256 `893ec603482360a56e2fb9dab6bacce56ae56845fb2743de3fd56df092241e3b`、收據 `2554940c477f2ea3d264ff101bc24e01ce49fe4677f2b253380c22eef13d689d`），`32/1/2`，`81` PNG（`72` unique），嚴格驗證退出 `1`、完整性驗證退出 `0`。詳見 [DEV-9 README 第十節](../ux4-uat-remaining-windows/README.md)。
- **`ebfdeac6` 狀態**：Run `52892454112`／1 的原件尚未取得，日誌為 `32/1/2`，不能當成核驗結果。`UC-12.normal` 只能記為日誌未列失敗或未執行。本批沒有新增缺口，詳見 [DEV-9 README 第十三節](../ux4-uat-remaining-windows/README.md)。
- **共用夾具更新**：`X10` 的收證需要共用驗證器多收 `as_of` 與名單產生回應，並多允許一種寫入 `POST /crm/sources/{source}/generations`。本批案例與判讀未改，`19/19` 通過，`423bc564` 的 35 筆原件逐案結果不變。共用檔已變更，所以本批也要重收同版原件。見 [DEV-9 README 第十四節](../ux4-uat-remaining-windows/README.md)。
