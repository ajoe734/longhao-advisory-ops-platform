# UX5-PRICING-DEV-15　UC-13 五條子流程逐案行為驗證

接回 [UX5-PRICING 工作包](../../../project/ux-v5-workpackets/UX5-PRICING.md)第 4 節與第 5 節特別驗收。原卡的狀態、候選與外部驗收不變。

本檔為第一版：盤點 `origin/dev@2d34b694c`（含 `5859b66c` 與 `d3cc6302`）的既有斷言，列出要補的測試與疑似缺口。結果欄在各子流程的測試實跑後更新。

盤點結論：二十案沒有全部等價涵蓋。方案、試算與報價各自的規則測試完整，但報價命令沒有查方案，報價接受沒有接到 UC-04、UC-12 與 UC-15。

## 二十案對照

測試名省略 `test_`。

| 案例 | 既有斷言 | 要補或要查 |
| --- | --- | --- |
| A-N01 | `plan_versions`：`version_keeps_*`、`approval_binds_*`、`scheduled_then_*`、`revision_leaves_*` | 方案命令入口、未核准方案能否報價 |
| A-E01 | `plan_versions`：`e01_*`、`each_undecided_term_*`、`unapproved_expired_*` | 無 |
| A-E02 | `plan_versions`：`e02_*`、`service_change_*` | 無 |
| A-E03 | `plan_versions`：`e03_*`、`only_matching_*`、`a_version_approved_*` | 超負荷時報價命令是否停止 |
| B-N01 | `value_assessment`：`higher_fixed_fee_*`；`assessment_http`：`whole_assessment_view_*` | 同一機會從試算到對客預覽、報價類型、保存試算 |
| B-E01 | `assessment_http`：`version_drift_*`；`value_assessment`：`customer_evidence_*` | 受限時仍可用核定方案報價、受限原因 |
| B-E02 | `assessment_authority`：`forecasts_do_not_*`；`assessment_http`：`last_decimal_*` | 無 |
| B-E03 | `quote_commands`：`policy_approval_needs_*` | 經 HTTP 核對不能對客、不建應收，核定後須重新確認版本 |
| C-N01 | `quote_http`：`full_http_flow_*`、`internal_and_preview_*` | 送出、送達、已讀分列；送出入口 |
| C-E01 | `quote_http`：`return_and_revision_*`；`quote_commands`：`policy_approval_needs_*` | 修訂差異說明 |
| C-E02 | `quote_http`：`verified_receipt_must_*`；`quote_commands`：`cannot_rebind_*` | 取得新同意後接續、舊版接受的待澄清紀錄 |
| C-E03 | `quote_http`：`unknown_lookup_*` | 未知期間契約與應收不變 |
| D-N01 | `quote_versions`：`quote_outcomes_*` | 接受後各模組不變、UC-04 能否引用報價 |
| D-E01 | `ux5_subscription`：`uc04_a_n01_*` | 報價端是否列出缺哪項條件 |
| D-E02 | `ux5_subscription`：`uc04_d_e03_gap_g9_*`（缺口） | 日期重疊或空窗的報價 |
| D-E03 | 無 | 接受後容量不足的提示 |
| E-N01 | `quote_versions`：`quote_outcomes_*` | HTTP 拒絕與過期、拒絕原因、回寫原機會 |
| E-E01 | `quote_commands`：`withdrawal_survives_*` | 已送出的撤回與新版本、容量不足時未送報價 |
| E-E02 | `ux5_subscription`：`uc04_d_n01_*`、`uc04_d_e02_*` | 報價端是否提示已有正式契約 |
| E-E03 | `crm`：`uat_006_*` | 拒絕後另一業務重新報價 |
