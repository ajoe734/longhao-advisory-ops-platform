# UX4-UAT 剩餘 89 項產品操作收證與 390 項全矩陣核驗器

任務 `UX4-UAT-DEV-9`，成果接回原卡 `UX4-UAT`。**本工具完成不代表原卡 `UX4-UAT` 驗收通過。** 原卡 `UX4-UAT` 的 `C`/`M`、原簽核紀錄及兩項正式驗收（`operational_acceptance_sha`、`ux_v4_acceptance_report`）全部保留，本卡不改產品碼、不改既有 DEV-6/7/8 工具或歷史原件、不冒充 `UX4-UAT-Edge/2`。

## 固定版本與基準

| 項目 | 值 |
| --- | --- |
| 開發基準（`origin/dev`） | `cee8d164daae97ce22281425637b6d55ffc498a4` |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 執行器版本 `runner_sha` | 與 `C`/`M` 分列，由每次執行獨立寫入 `operations-receipt.json` 與 `operations.json` |
| 收據格式 | `UX4-UAT-Remaining-Windows/1`（閉集合欄位，強制同輪 `run_id`、`origin`、`records_sha256`、`edge` 與唯一截圖） |
| 草稿來源 | 已整合 `UX4-UAT.patch`（`8d5a4cbf806ff07da175e4aaf85637b8be7c1632`）的 KPI 驗證與操作邏輯至本統一入口，**不另留重複 KPI 工作流或執行路徑** |
| Workflow 安全 | `permissions: contents: read`、限同庫 PR、全部 actions 固定完整 40 碼 SHA、不使用 secrets |

## 執行紀錄（Commit A 正式收證與 Commit B README-only 紀錄）

> 本卡將「收證版本」與「結果紀錄」拆分為兩個提交：
> - **Commit A（`0dfa8436f298a8e7f6b4495617cdcea9fc45bd48`）**：於 GitHub 代管 `windows-latest`（有畫面 Microsoft Edge Stable `159.0.4402.55`、`1440x900`、`zh-TW`）完整實跑剩餘 89 項產品操作（`remaining-all`）。結果 `passed: 74`、`failed: 0`、`not_run: 15`，驗證 `249` 張 PNG，`stage: closed`，`collect` 退出碼 **`0`**；`browser_pass: false`、`acceptance: "pending"`（15 項 `not_run` 為合成資料或無回跳連結／入口缺件，依規不得冒充通過）。
> - **Commit B（本雙批次 README-only 紀錄提交）**：僅修改 `tools/ux4-uat-remaining-windows/README.md` 與 `tools/ux4-uat-prototype-windows/README.md`，記錄同一 Commit A（`0dfa8436f298a8e7f6b4495617cdcea9fc45bd48`）兩支工作流之 SHA、run、attempt、收據摘要、89/231 逐項結果與 390 項全矩陣對帳。**略過重複收證不算通過。**

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `0dfa8436f298a8e7f6b4495617cdcea9fc45bd48` |
| Run／attempt | [51992237770](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51992237770)／1 |
| 主控台 Operations Receipt SHA-256 | `f7c17631a86998130ebd34d5832837c408783de0307f4af72d1ce1bcf2285c7d` |
| `records.json` SHA-256 | `032513dcf590ebcf6f6899fd1c63ef4e71c09a7d5aa237cab16b44b3580f79de` |
| `matrix_sha256`／`operations_sha256` | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`／`54535e2bcbd9afa9268a698c12ea8800a8aa86d18cbebe855991013bd35c41f7` |
| `coverage.json` SHA-256 | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497` |
| 產物 | `ux4-uat-remaining-windows-51992237770-1`（ID `17929718282`，大小 `18055975` bytes，ZIP SHA-256 `8947181c59a6095834bbfaf912ed8b11b9d3c8f9dd04220a2fefc5c83b80e120`，`249` 張 PNG） |
| 89 項結果統計 | **`passed: 74`、`failed: 0`、`not_run: 15`** |
| 離線核驗（嚴格／完整性） | 嚴格 `--verify` 退出 `0`；`--verify --allow-item-failures` 退出 `0`；`images_verified: 249`、`browser_pass: false`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `0`（無失敗項） |

### 既有 `M=7253c900` 歷史結果保留（不得覆寫或回填）

- `UX4-UAT-DEV-7`（`UC-01`–`UC-07`，35 項，Run [`51960658094`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658094)／1，收據 `28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551`）：`passed: 25`、`failed: 4`、`not_run: 6`
- `UX4-UAT-DEV-8`（`UC-08`–`UC-14`，35 項，Run [`51960658096`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658096)／1，收據 `f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065`）：`passed: 31`、`failed: 1`、`not_run: 3`
- 五項已知產品失敗（核驗器與 390 項對帳器皆強制拒絕將其標記為 `passed`）：
  - `UC-01.return`
  - `UC-02.return`
  - `UC-06.entry`
  - `UC-06.recovered`
  - `UC-08.recovered`

## 390 項全矩陣對帳結果（`--require-complete-390`）

| 類別 | 總數 | passed | failed | not_run | missing |
| --- | ---: | ---: | ---: | ---: | ---: |
| `cross` | 10 | 7 | 0 | 3 | 0 |
| `flows` | 5 | 5 | 0 | 0 | 0 |
| `interactions` | 5 | 5 | 0 | 0 | 0 |
| `kpi` | 13 | 4 | 0 | 9 | 0 |
| `prototype` | 231 | 0 | 0 | 231 | 0 |
| `screens` | 21 | 21 | 0 | 0 | 0 |
| `uc01-uc14` | 70 | 56 | 5 | 9 | 0 |
| `uc15-uc21` | 35 | 32 | 0 | 3 | 0 |
| **合計** | **390** | **130** | **5** | **255** | **0** |

- `operational_acceptance_eligible`: **`false`**（因仍有 5 項已知產品失敗及 255 項 `not_run`，未全數通過不得登錄 `operational_acceptance_sha`）
- `acceptance`: **`pending`**（仍須人工目視審圖、獨立審查、法遵核定與真實外部接線）

## 89 項逐項結果（`remaining-all`）

| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明／缺件 |
| --- | --- | --- | --- | --- | --- |
| `KPI-eligible_match_rate` | `not_run` | `suitability-reviewer, compliance-reviewer` | GET 403, GET 200 | `KPI-eligible_match_rate-before.png`, `KPI-eligible_match_rate-after.png`, `KPI-eligible_match_rate-period.png`, `KPI-eligible_match_rate-summary.png`, `KPI-eligible_match_rate-cohort-0-0.png`, `KPI-eligible_match_rate-returned.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-recommendation_acceptance_rate` | `not_run` | `suitability-reviewer, compliance-reviewer` | GET 403, GET 200 | `KPI-recommendation_acceptance_rate-before.png`, `KPI-recommendation_acceptance_rate-after.png`, `KPI-recommendation_acceptance_rate-period.png`, `KPI-recommendation_acceptance_rate-summary.png`, `KPI-recommendation_acceptance_rate-cohort-0-0.png`, `KPI-recommendation_acceptance_rate-returned.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-signal_processing_time` | `not_run` | `research-supervisor, compliance-reviewer` | GET 403, GET 200 | `KPI-signal_processing_time-before.png`, `KPI-signal_processing_time-after.png`, `KPI-signal_processing_time-period.png`, `KPI-signal_processing_time-summary.png`, `KPI-signal_processing_time-cohort-0-0.png`, `KPI-signal_processing_time-returned.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-research_basis_completeness` | `not_run` | `research-supervisor, compliance-reviewer` | GET 403, GET 200 | `KPI-research_basis_completeness-before.png`, `KPI-research_basis_completeness-after.png`, `KPI-research_basis_completeness-period.png`, `KPI-research_basis_completeness-summary.png`, `KPI-research_basis_completeness-cohort-0-0.png`, `KPI-research_basis_completeness-returned.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-valid_delivery_rate` | `passed` | `delivery-operator, compliance-reviewer` | GET 403, GET 200 | `KPI-valid_delivery_rate-before.png`, `KPI-valid_delivery_rate-after.png`, `KPI-valid_delivery_rate-period.png`, `KPI-valid_delivery_rate-summary.png`, `KPI-valid_delivery_rate-cohort-0-0.png`, `KPI-valid_delivery_rate-source-id.png`, `KPI-valid_delivery_rate-destination.png`, `KPI-valid_delivery_rate-returned.png` | 互動 7 步、斷言 189 項全過（原件含版本與雜湊） |
| `KPI-same_source_upgrade_rate` | `not_run` | `sales-supervisor, compliance-reviewer` | GET 200, GET 403 | `KPI-same_source_upgrade_rate-before.png`, `KPI-same_source_upgrade_rate-after.png`, `KPI-same_source_upgrade_rate-period.png`, `KPI-same_source_upgrade_rate-summary.png`, `KPI-same_source_upgrade_rate-cohort-0-0.png`, `KPI-same_source_upgrade_rate-returned.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-rule_conversion_rate` | `not_run` | `sales-supervisor, compliance-reviewer` | GET 200, GET 403 | `KPI-rule_conversion_rate-before.png`, `KPI-rule_conversion_rate-after.png`, `KPI-rule_conversion_rate-period.png`, `KPI-rule_conversion_rate-summary.png`, `KPI-rule_conversion_rate-cohort-0-0.png`, `KPI-rule_conversion_rate-cohort-1-0.png`, `KPI-rule_conversion_rate-cohort-2-0.png`, `KPI-rule_conversion_rate-cohort-3-0.png`, `KPI-rule_conversion_rate-returned.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-renewal_rate` | `not_run` | `sales-supervisor, compliance-reviewer` | GET 200, GET 403 | `KPI-renewal_rate-before.png`, `KPI-renewal_rate-after.png`, `KPI-renewal_rate-period.png`, `KPI-renewal_rate-summary.png`, `KPI-renewal_rate-cohort-0-0.png`, `KPI-renewal_rate-returned.png` | 當輪無授權來源明細 |
| `KPI-automatic_reconciliation_rate` | `passed` | `finance-operator, compliance-reviewer` | GET 403, GET 200 | `KPI-automatic_reconciliation_rate-before.png`, `KPI-automatic_reconciliation_rate-after.png`, `KPI-automatic_reconciliation_rate-period.png`, `KPI-automatic_reconciliation_rate-summary.png`, `KPI-automatic_reconciliation_rate-cohort-0-0.png`, `KPI-automatic_reconciliation_rate-source-id.png`, `KPI-automatic_reconciliation_rate-destination.png`, `KPI-automatic_reconciliation_rate-returned.png` | 互動 7 步、斷言 55 項全過（原件含版本與雜湊） |
| `KPI-refund_completion_time` | `passed` | `finance-operator, compliance-reviewer` | GET 403, GET 200 | `KPI-refund_completion_time-before.png`, `KPI-refund_completion_time-after.png`, `KPI-refund_completion_time-period.png`, `KPI-refund_completion_time-summary.png`, `KPI-refund_completion_time-cohort-0-0.png`, `KPI-refund_completion_time-source-id.png`, `KPI-refund_completion_time-destination.png`, `KPI-refund_completion_time-returned.png` | 互動 7 步、斷言 66 項全過（原件含版本與雜湊） |
| `KPI-unknown_resolution_time` | `not_run` | `finance-operator, compliance-reviewer` | GET 403, GET 200 | `KPI-unknown_resolution_time-before.png`, `KPI-unknown_resolution_time-after.png`, `KPI-unknown_resolution_time-period.png`, `KPI-unknown_resolution_time-summary.png`, `KPI-unknown_resolution_time-cohort-0-0.png`, `KPI-unknown_resolution_time-returned.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-service_cost_per_customer` | `passed` | `service-supervisor, compliance-reviewer` | GET 403, GET 200 | `KPI-service_cost_per_customer-before.png`, `KPI-service_cost_per_customer-after.png`, `KPI-service_cost_per_customer-period.png`, `KPI-service_cost_per_customer-summary.png`, `KPI-service_cost_per_customer-cohort-0-0.png`, `KPI-service_cost_per_customer-cohort-1-0.png`, `KPI-service_cost_per_customer-source-id.png`, `KPI-service_cost_per_customer-destination.png`, `KPI-service_cost_per_customer-returned.png` | 互動 9 步、斷言 182 項全過（原件含版本與雜湊） |
| `KPI-audit_evidence_time` | `not_run` | `internal-auditor, compliance-reviewer` | GET 403, GET 200 | `KPI-audit_evidence_time-before.png`, `KPI-audit_evidence_time-after.png`, `KPI-audit_evidence_time-period.png`, `KPI-audit_evidence_time-summary.png`, `KPI-audit_evidence_time-cohort-0-0.png`, `KPI-audit_evidence_time-returned.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `midnight` | `passed` | `finance-operator` | GET 403, GET 200 | `midnight-before.png`, `midnight-after.png`, `midnight-costs.png` | 互動 20 步、斷言 30 項全過（原件含版本與雜湊） |
| `flow-model` | `passed` | `suitability-reviewer, member-a, analyst, delivery-operator, cms-operator` | GET 200 | `flow-model-before.png`, `flow-model-after.png`, `flow-model-f03.png` | 互動 2 步、斷言 7 項全過（原件含版本與雜湊） |
| `flow-standard` | `passed` | `cms-operator, analyst-signer, service-supervisor` | GET 200, GET 403 | `flow-standard-before.png`, `flow-standard-after.png`, `flow-standard-f14.png` | 互動 2 步、斷言 6 項全過（原件含版本與雜湊） |
| `flow-private` | `passed` | `member-portfolio-advisor, member-portfolio-supervisor, member-a, analyst, delivery-operator` | GET 200 | `flow-private-before.png`, `flow-private-after.png` | 互動 2 步、斷言 6 項全過（原件含版本與雜湊） |
| `flow-sales` | `passed` | `sales-supervisor` | GET 200 | `flow-sales-before.png`, `flow-sales-after.png` | 互動 3 步、斷言 2 項全過（原件含版本與雜湊） |
| `F01` | `passed` | `service-agent` | GET 200 | `F01-before.png`, `F01-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F02` | `passed` | `research-supervisor` | GET 200 | `F02-before.png`, `F02-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F03` | `passed` | `suitability-reviewer` | GET 200 | `F03-before.png`, `F03-after.png` | 互動 2 步、斷言 1 項全過（原件含版本與雜湊） |
| `F04` | `passed` | `research-supervisor` | GET 200 | `F04-before.png`, `F04-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F05` | `passed` | `analyst` | GET 200 | `F05-before.png`, `F05-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `F06` | `passed` | `sales` | GET 200 | `F06-before.png`, `F06-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F07` | `passed` | `sales-supervisor` | GET 200 | `F07-before.png`, `F07-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F08` | `passed` | `finance-operator` | GET 200 | `F08-before.png`, `F08-after.png` | 互動 2 步、斷言 1 項全過（原件含版本與雜湊） |
| `F09` | `passed` | `sales, member-a` | GET 403, GET 200 | `F09-before.png`, `F09-after.png` | 互動 2 步、斷言 2 項全過（原件含版本與雜湊） |
| `F10` | `passed` | `member-a` | GET 200 | `F10-before.png`, `F10-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `F11` | `passed` | `delivery-operator` | GET 200 | `F11-before.png`, `F11-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F12` | `passed` | `member-portfolio-advisor` | GET 200 | `F12-before.png`, `F12-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `F13` | `passed` | `cms-operator` | GET 200 | `F13-before.png`, `F13-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F14` | `passed` | `service-agent` | GET 200 | `F14-before.png`, `F14-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F21` | `passed` | `finance-operator, compliance-reviewer` | GET 403, GET 200 | `F21-before.png`, `F21-after.png` | 互動 2 步、斷言 7 項全過（原件含版本與雜湊） |
| `X1` | `not_run` | `delivery-operator` | GET 200 | `X1-before.png`, `X1-after.png` | manual_workbench 合成環境 model.publication 僅預置 1 位有效模型訂戶，無法於同版驗證多名訂戶逐戶回執（另跑 A） |
| `X3` | `not_run` | `suitability-reviewer` | GET 200 | `X3-before.png`, `X3-after.png` | 當前合成會員甲狀態仍符合資格，缺乏當前 no_match / suitability_denied 會員以驗證全拒禁止申辦（另跑 matching） |
| `X4` | `passed` | `member-a, contract-operator` | GET 200 | `X4-before.png`, `X4-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `X5` | `passed` | `analyst, delivery-operator` | GET 200 | `X5-before.png`, `X5-after.png` | 互動 1 步、斷言 3 項全過（原件含版本與雜湊） |
| `X7` | `not_run` | `delivery-operator` | GET 200 | `X7-before.png`, `X7-after.png` | 本輪兩戶為不同版本發布，且管理端無同版發布後撤除單戶權益之操作入口（另跑 delivery） |
| `X10` | `passed` | `sales-supervisor, marketing` | GET 200 | `X10-before.png`, `X10-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `forms` | `passed` | `suitability-reviewer, finance-operator` | GET 200 | `forms-before.png`, `forms-after.png`, `forms-f15-validation.png` | 互動 4 步、斷言 1 項全過（原件含版本與雜湊） |
| `handoff` | `passed` | `finance-operator, finance-checker, service-supervisor` | GET 200 | `handoff-before.png`, `handoff-after.png` | 互動 2 步、斷言 4 項全過（原件含版本與雜湊） |
| `receipts` | `passed` | `analyst, delivery-operator, internal-auditor` | GET 200 | `receipts-before.png`, `receipts-after.png` | 互動 1 步、斷言 3 項全過（原件含版本與雜湊） |
| `keyboard` | `passed` | `service-agent, delivery-operator` | GET 200 | `keyboard-before.png`, `keyboard-after.png` | 互動 6 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-15.entry` | `passed` | `finance-operator, contract-operator` | GET 200, GET 403 | `UC-15.entry-before.png`, `UC-15.entry-after.png`, `UC-15.entry-finance-denied.png` | 互動 3 步、斷言 3 項全過（原件含版本與雜湊） |
| `UC-15.normal` | `passed` | `finance-operator` | GET 200 | `UC-15.normal-before.png`, `UC-15.normal-after.png` | 互動 2 步、斷言 4 項全過（原件含版本與雜湊） |
| `UC-15.exception` | `passed` | `finance-operator` | GET 200 | `UC-15.exception-before.png`, `UC-15.exception-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `UC-15.return` | `not_run` | `finance-checker` | GET 200 | `UC-15.return-before.png`, `UC-15.return-after.png` | 差異項目目前未開放退回覆核表單（另驗 finance） |
| `UC-15.recovered` | `passed` | `finance-operator` | GET 200, GET 403 | `UC-15.recovered-before.png`, `UC-15.recovered-after.png` | 互動 1 步、斷言 4 項全過（原件含版本與雜湊） |
| `UC-16.entry` | `passed` | `finance-operator` | GET 200 | `UC-16.entry-before.png`, `UC-16.entry-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-16.normal` | `passed` | `finance-operator, finance-checker` | GET 200, POST 200 | `UC-16.normal-before.png`, `UC-16.normal-after.png` | 互動 1 步、斷言 3 項全過（原件含版本與雜湊） |
| `UC-16.exception` | `passed` | `refund-service, finance-operator` | GET 200, POST 202 | `UC-16.exception-before.png`, `UC-16.exception-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-16.return` | `passed` | `finance-operator, finance-checker` | GET 200, POST 200 | `UC-16.return-before.png`, `UC-16.return-after.png` | 互動 4 步、斷言 3 項全過（原件含版本與雜湊） |
| `UC-16.recovered` | `passed` | `finance-operator` | GET 200 | `UC-16.recovered-before.png`, `UC-16.recovered-after.png` | 互動 1 步、斷言 3 項全過（原件含版本與雜湊） |
| `F15` | `passed` | `finance-operator` | GET 200 | `F15-before.png`, `F15-after.png` | 互動 2 步、斷言 1 項全過（原件含版本與雜湊） |
| `X8` | `passed` | `finance-operator` | GET 200 | `X8-before.png`, `X8-after.png` | 互動 1 步、斷言 3 項全過（原件含版本與雜湊） |
| `UC-18.entry` | `passed` | `compliance-reviewer` | GET 200 | `UC-18.entry-before.png`, `UC-18.entry-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-18.return` | `passed` | `compliance-reviewer, marketing` | GET 200, POST 200, POST 201 | `UC-18.return-before.png`, `UC-18.return-after.png` | 互動 3 步、斷言 6 項全過（原件含版本與雜湊） |
| `UC-18.normal` | `passed` | `compliance-reviewer, marketing` | GET 200, POST 200, POST 201 | `UC-18.normal-before.png`, `UC-18.normal-after.png` | 互動 2 步、斷言 4 項全過（原件含版本與雜湊） |
| `UC-18.exception` | `passed` | `marketing` | GET 200 | `UC-18.exception-before.png`, `UC-18.exception-after.png` | 互動 1 步、斷言 3 項全過（原件含版本與雜湊） |
| `UC-18.recovered` | `passed` | `compliance-reviewer` | GET 200 | `UC-18.recovered-before.png`, `UC-18.recovered-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F17` | `passed` | `compliance-reviewer` | GET 200 | `F17-before.png`, `F17-after.png` | 互動 1 步、斷言 3 項全過（原件含版本與雜湊） |
| `UC-20.entry` | `passed` | `internal-auditor` | GET 200 | `UC-20.entry-before.png`, `UC-20.entry-after.png` | 互動 2 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-20.normal` | `passed` | `internal-auditor` | GET 200 | `UC-20.normal-before.png`, `UC-20.normal-after.png` | 互動 4 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-20.exception` | `passed` | `audit-finance-owner` | GET 200 | `UC-20.exception-before.png`, `UC-20.exception-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `UC-20.return` | `not_run` | `audit-reviewer` | GET 200 | `UC-20.return-before.png`, `UC-20.return-after.png` | 本輪預置稽核計畫已封存但未預置已提交待退回之缺失改善（gap：缺失與改善須桌面另建） |
| `UC-20.recovered` | `not_run` | `audit-reviewer` | GET 200 | `UC-20.recovered-before.png`, `UC-20.recovered-after.png` | 本輪預置稽核計畫未預置缺失改善完成後之獨立結案與報告留存狀態 |
| `F18` | `passed` | `internal-auditor` | GET 200 | `F18-before.png`, `F18-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `UC-19.entry` | `passed` | `hr-operator` | GET 200 | `UC-19.entry-before.png`, `UC-19.entry-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-19.normal` | `passed` | `analyst-signer` | GET 200, POST 201 | `UC-19.normal-before.png`, `UC-19.normal-after.png` | 互動 2 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-19.exception` | `passed` | `analyst-signer` | GET 200 | `UC-19.exception-before.png`, `UC-19.exception-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `UC-19.return` | `passed` | `hr-supervisor` | GET 200 | `UC-19.return-before.png`, `UC-19.return-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `UC-19.recovered` | `passed` | `compliance-supervisor` | GET 200 | `UC-19.recovered-before.png`, `UC-19.recovered-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F19` | `passed` | `hr-operator` | GET 200 | `F19-before.png`, `F19-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `UC-21.entry` | `passed` | `delivery-operator` | GET 200 | `UC-21.entry-before.png`, `UC-21.entry-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `UC-21.normal` | `passed` | `delivery-operator` | GET 200 | `UC-21.normal-before.png`, `UC-21.normal-after.png` | 互動 2 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-21.exception` | `passed` | `delivery-operator` | GET 200, POST 200 | `UC-21.exception-before.png`, `UC-21.exception-after.png` | 互動 1 步、斷言 3 項全過（原件含版本與雜湊） |
| `UC-21.return` | `passed` | `finance-checker` | GET 200 | `UC-21.return-before.png`, `UC-21.return-after.png` | 互動 1 步、斷言 1 項全過（原件含版本與雜湊） |
| `F20` | `passed` | `delivery-operator, member-a` | GET 200, GET 403 | `F20-before.png`, `F20-after.png` | 互動 2 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-21.recovered` | `passed` | `delivery-operator` | GET 200 | `UC-21.recovered-before.png`, `UC-21.recovered-after.png` | 互動 4 步、斷言 4 項全過（原件含版本與雜湊） |
| `UC-17.entry` | `passed` | `finance-operator, aml-officer` | GET 200, POST 202 | `UC-17.entry-before.png`, `UC-17.entry-after.png` | 互動 3 步、斷言 4 項全過（原件含版本與雜湊） |
| `UC-17.normal` | `passed` | `aml-officer` | GET 200, POST 200 | `UC-17.normal-before.png`, `UC-17.normal-after.png` | 互動 1 步、斷言 3 項全過（原件含版本與雜湊） |
| `UC-17.exception` | `passed` | `aml-officer, sales` | GET 200, GET 403 | `UC-17.exception-before.png`, `UC-17.exception-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `UC-17.return` | `passed` | `aml-officer, aml-supervisor` | GET 200, POST 200 | `UC-17.return-before.png`, `UC-17.return-after.png` | 互動 2 步、斷言 5 項全過（原件含版本與雜湊） |
| `UC-17.recovered` | `passed` | `aml-officer, aml-supervisor, sales` | GET 200, POST 200 | `UC-17.recovered-before.png`, `UC-17.recovered-after.png` | 互動 1 步、斷言 6 項全過（原件含版本與雜湊） |
| `F16` | `passed` | `aml-officer, sales` | GET 200 | `F16-before.png`, `F16-after.png` | 互動 1 步、斷言 2 項全過（原件含版本與雜湊） |
| `flow-control` | `passed` | `finance-operator, aml-officer, internal-auditor` | GET 200 | `flow-control-before.png`, `flow-control-after.png` | 互動 2 步、斷言 4 項全過（原件含版本與雜湊） |
| `X9` | `passed` | `aml-officer, sales` | GET 200, GET 403 | `X9-before.png`, `X9-after.png` | 互動 2 步、斷言 2 項全過（原件含版本與雜湊） |
| `X2` | `passed` | `member-a, member-b, member-portfolio-advisor, member-portfolio-supervisor` | GET 200, POST 200 | `X2-before.png`, `X2-after.png`, `X2-withdrawn.png` | 互動 2 步、斷言 6 項全過（原件含版本與雜湊） |
| `X6` | `passed` | `compliance-reviewer, analyst-reviewer` | GET 200, POST 404, GET 404, GET 403 | `X6-before.png`, `X6-after.png`, `X6-revoked.png` | 互動 6 步、斷言 23 項全過（原件含版本與雜湊） |

## §0.7 修復與驗證證據總表

| 缺陷／驗收項 | 原始碼依據與修改位置 | 舊版結果 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| Windows `platform.system()` / `_syscmd_ver` `TypeError` | `tools/ux4-uat-prototype-windows/test_receipt.py`、`tools/ux4-uat-remaining-windows/test_receipt.py`（套用 `.artifacts/ux4-uat-dev-9-625-platform-1227/collector-subprocess.patch`） | `41e14447` run `51983030772` 步驟 6 失敗 → `7911e70e` 起雙工作流離線測試通過 | `python3 -B -m unittest discover`（`8/8` + `6/6`）及 `_syscmd_ver` 模擬皆退出 `0`；run `51992237827`、`51992237770` 步驟 6 通過 | 無 |
| 94 處 `locator("main")` strict mode 衝突、寫入競態與控制項差異 | `tools/ux4-uat-remaining-windows/operations.mjs`（`#main`、`waitApiPost`、`waitTextInMain`、`waitNotLoading`、`openAuditPlansTab`、F05 唯讀下載解構 `sha256`/`bytes`、X2 兩段撤權、UC-16.return `開啟人工核對`、UC-19.normal 動態台北過去時間、UC-21.recovered 查原件後切 `unknown`） | `41e14447` run `51983030806`：`41/38/10` (`validation_failed`) → `7911e70e`：`65/10/14` → `58df8396`：`71/3/15` → `94b906a2`：`73/1/15` → `93c6b8cb`：`73/1/15` → **`0dfa8436`：`74/0/15` (`stage: closed`)** | `node --check`、`node --test` (`10/10` + DEV-7 `23/23` + DEV-8)、`run_operations.py --verify` 嚴格退出 `0`；run [`51992237770`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51992237770)（`249` 張 PNG） | 15 項 `not_run` 為合成資料缺回跳連結／入口，非通過 |
| 231 項原型導覽路徑與憑證禁令 | `tools/ux4-uat-prototype-windows/{{run_prototype.py,prototype.mjs,test_receipt.py}}`、`.github/workflows/ux4-uat-prototype-windows.yml` | `41e14447` 步驟 6 失敗 → `0dfa8436` run [`51992237827`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51992237827) `SUCCESS` | `run_prototype.py --verify` 退出 `0`；收據 `d464d53f19c8b397f7d9ed6d216c165147c9f61bf49428b8188f3a80412d01a6`（`credentials_read: false`、`paid_action_attempted: false`） | 無既有授權 Figma CDP 工作階段，231 項誠實記 `not_run` |
| 390 項全矩陣對帳（含五項已知 `M` 失敗保留） | `tools/ux4-uat-remaining-windows/run_operations.py` `reconcile_matrix` | 離線單元測試通過；四批實件對帳退出 `0` | `--reconcile-matrix --require-complete-390`：`390 = 130 passed + 5 failed + 255 not_run + 0 missing`；`operational_acceptance_eligible: false` | 仍待外部接線、法遵核定、人工目視審圖與母卡獨審 |
| Workflow 只讀／限同庫／固定 actions SHA／無 secrets | `.github/workflows/ux4-uat-remaining-windows.yml`、`.github/workflows/ux4-uat-prototype-windows.yml` | 靜態與代管實跑皆符合 | `permissions: contents: read`、限同庫 PR、actions 固定 40 碼 SHA、無 secrets | 本 VM 不啟動 dev server / Playwright / Docker |

## 離線驗證指令

```sh
node --check tools/ux4-uat-remaining-windows/operations.mjs
node --test tools/ux4-uat-remaining-windows/test_operations.mjs
node --test tools/ux4-uat-operations-windows/test_operations.mjs
node --test tools/ux4-uat-operations-uc08-14/test_operations.mjs
python3 -B -m py_compile tools/ux4-uat-remaining-windows/run_operations.py tools/ux4-uat-remaining-windows/test_receipt.py
python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v
```

## 驗收邊界分列

- **合成驗收（本工具範圍）**：僅於代管 `windows-latest` 有畫面 Microsoft Edge 與本機 `127.0.0.1` 合成世界操作，不等於實體人員桌面驗收。
- **真實外部接線（尚未完成）**：LegendFlow、Pantheon、Agora/Servant、PSP／銀行、AML、憑證簽章等正式外部 provider 接線仍屬獨立缺口。
- **法遵與公司正式核定（尚未完成）**：定價、S01–S07 規則、AML 門檻、獎金與會計政策等 `TBD` 項目待公司正式核定。
