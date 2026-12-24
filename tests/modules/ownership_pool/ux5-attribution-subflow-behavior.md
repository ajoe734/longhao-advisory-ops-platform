# UX5-ATTRIBUTION-DEV-13　UC-12-A 至 F 子流程逐案行為驗證

接回 [UX5-ATTRIBUTION 工作包](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md)第 4 節，對應 W01 至 W05。原卡的狀態、相依、候選、畫面驗收與 `operational_acceptance_sha` 都不變。

**二十六案都有測試或缺口紀錄，但另有二十七項缺口（G01 至 G27），不能視為二十六案全部驗收通過。** 建議優先處理會產生錯誤結果的八項：

- G21：正式回收接受未來時間，年費仍有效的客戶會被收回公司名單。
- G24：客訴未結的客戶仍可被認領、開商機並記錄銷售聯絡。
- G10、G11：業務可憑同事的證據取得歸屬，不存在的交易也能核准為成交。
- G13：同一筆收入可在兩個獎金批次各計一次。
- G14：撤約後只退 500 元，整筆成交歸屬就變成已沖回。
- G03：離職業務仍可處理舊案，並繼續分到新案。
- G25：服務已恢復的客戶仍可依舊的中斷紀錄被認領。

本卡只新增測試與本文，未改產品程式、契約或 CI。

## 版本與執行結果

- 分支 `claude2/ux5-attribution-dev-13`，已正常合併 `origin/dev@9f242240`，其中含 #494。
- 測試實跑版 `444a1e01b9e08473e3450a43f4a5380ae201cd60`，其後只提交本文。候選完整 SHA 記於 PR head 與 handoff 的 `candidate_sha`。
- 環境為本 VM，Python 3.12.3、pytest 9.2.0，`python3` 指主工作區 `.venv` 的直譯器。全用合成資料，未啟動伺服器、瀏覽器或 Compose。新增檔不連 PostgreSQL。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
# T：本卡新增案例
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py
# R1、R2、R3：三個模組全套，R1 含 T
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/ownership_pool
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/crm
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/commissions
# C：儲存測試登錄檢查
python3 -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
# Q：本文引用、且不在 R1 至 R3 內的既有案例
python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_crm.py \
  qa/test_ux_v5_workbench_assignment.py::test_pool_claim_race_names_one_owner_and_creates_no_award \
  qa/test_ux_v4_finance.py::test_uc16_earned_refund_reaches_original_commission_once \
  qa/test_ux_v4_analytics.py::test_uses_real_m14_batches_and_refund_evidence_without_guessing_costs \
  qa/test_ux_v4_analytics.py::test_module_three_chain_postings_reconcile_to_one_cost_statement \
  tests/modules/analytics/test_ux5_cost_completeness.py \
  tests/modules/analytics/test_ux5_improvement_handoff_http.py::test_submit_without_target \
  tests/modules/member_portfolio/test_ux5_execution_outcome_http.py::test_unconfigured_provider_stays_unknown_and_never_mutates_or_produces_profit \
  tests/modules/member_portfolio/test_ux5_execution_outcome_http.py::test_incomplete_period_withholds_profit_but_keeps_self_report_separate \
  tests/modules/member_portfolio/test_ux5_execution_outcome_http.py::test_correction_surfaces_version_and_change_without_any_frontend_recomputation
# G：缺口重現，由本文末段取出，不屬於版本庫測試
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/ownership_pool/ux5-attribution-subflow-behavior.md > /tmp/ux5_attribution_gaps.py
python3 -m pytest -q --tb=line -p no:cacheprovider --rootdir=. /tmp/ux5_attribution_gaps.py
```

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | ---: | --- |
| T | 0 | 22 | 0 | 0 | 每個函式一例 |
| R1 ownership_pool | 0 | 228 | 0 | 0 | 基底 206，加 T 的 22 |
| R2 crm | 0 | 77 | 0 | 0 | 與基底相同 |
| R3 commissions | 0 | 36 | 0 | 0 | 與基底相同 |
| C | 0 | 1 | 0 | 0 | 未登錄清單沒有本卡檔案 |
| Q | 0 | 25 | 0 | 0 | 既有案例 |
| G | 1 | 0 | 29 | 0 | G16 以外的 26 項，共 29 例，全部在規格斷言處失敗 |

T 單獨執行約兩分鐘；在 4 核 VM 上三組並行重跑時為 7 分 29 秒，R1 為 10 分 50 秒。這些時間會計入 CI 的 ownership_pool 套件。hosted CI 與 Claude 獨審由候選流程記錄，本文不預填。

另以執行期替換產品函式的方式做了 16 種破壞，對應案例全部能偵測：

- 歸屬與名單：草稿政策正式回收、略過版本檢查、任一服務到期就回收、忽略限制、離職者照常操作、交接改寫原承辦。
- 成交與獎金：未付款也核准、不合格活動也計入、沖回時改寫原獎金。
- 分派與聯絡：方案不符也推薦、未接通重置指派日。
- 績效與規則：略過最低樣本、流失案移出分母、退回的規則照樣生效、不同條件互相比較、回復時改寫舊案規則版。

第一輪有一種（交接改寫原承辦）沒有被抓到，補上原承辦人斷言後重跑通過。

## 二十六案對照

**新**指 [test_ux5_attribution_subflow_behavior.py](test_ux5_attribution_subflow_behavior.py)，名稱省去 `test_`。「已符合」只指所列行為。

來源縮寫：

- UAT [test_m11_uat.py](test_m11_uat.py)
- AUTH [test_authorization.py](test_authorization.py)
- V4 [qa/test_ux_v4_crm.py](../../../qa/test_ux_v4_crm.py)
- WB [qa/test_ux_v5_workbench_assignment.py](../../../qa/test_ux_v5_workbench_assignment.py)
- FIN [qa/test_ux_v4_finance.py](../../../qa/test_ux_v4_finance.py)
- AN [qa/test_ux_v4_analytics.py](../../../qa/test_ux_v4_analytics.py)
- CRM [test_crm_uat.py](../crm/test_crm_uat.py)
- CC [test_ux5_cost_completeness.py](../analytics/test_ux5_cost_completeness.py)
- EX [test_ux5_execution_outcome_http.py](../member_portfolio/test_ux5_execution_outcome_http.py)

| 案例 | 測試 | 已符合 | 需修改 | 缺 |
| --- | --- | --- | --- | --- |
| A-N01 | **新** `a_n01_one_batch_is_frozen_and_handover_changes_only_the_maintenance_owner`；V4 `source_scopes_consent_and_duplicate_fair_assignment` | 批次與分母固定、平均分派，維護人交接不影響原案 | G06 | G01、G02 |
| A-E01 | **新** `a_e01_a_departed_owner_is_replaced_by_a_proxy_and_history_stays`；AUTH `departed_salesperson_cannot_be_assigned_a_new_customer` | M11 立即撤權並回公司名單，代理接手，歷史與分母保留 | G03 | G02 |
| A-E02 | **新** `a_e02_an_unassigned_batch_waits_and_is_assigned_once_later` | 完全無人可派時整批保留，恢復後只派一次 | 無 | G04 |
| A-E03 | 無，見 G05。事前去重：V4 `source_scopes_consent_and_duplicate_fair_assignment` | 只有分派前去重 | 無 | G05，**事後更正整案未達成** |
| B-N01 | **新** `b_n01_every_contact_result_stays_in_the_original_batch` | 有需求、暫緩、拒絕、未聯絡都留在原批，結案不算成交 | 無 | G07 |
| B-E01 | **新** `b_e01_a_customer_stop_is_lifted_only_by_the_customers_own_consent`；V4 `revoked_consent_blocks_outreach_on_existing_assignment` | 停止後擋銷售、留履約通知，客戶本人重新同意才恢復 | 無 | 無 |
| B-E02 | **新** `b_e02_only_the_approved_offer_can_be_recommended` | 非核定內容不能成為正式方案 | 無 | G08 |
| B-E03 | **新** `b_e03_repeated_missed_calls_never_reset_the_batch_or_count_as_contact` | 指派日與分母不重置，未接通不算接觸 | 無 | G09 |
| C-N01 | **新** `c_n01_a_confirmed_deal_keeps_facilitator_owner_and_payee_apart`；V4 `verified_conversion_uses_the_fixed_offer_and_existing_m10_m12_path` | 促成人、維護人、受領人分開，試算、核准與發放分開 | G11、G13、G27 | 無 |
| C-E01 | **新** `c_e01_two_claims_are_ruled_once_and_both_stay_on_record`；CRM `uat_009_disputed_claims_never_double_pay` | 兩份主張都保留，裁定一次，只有一位受領人 | G10、G12 | 無 |
| C-E02 | **新** `c_e02_an_unknown_payment_waits_and_the_same_claim_continues` | 付款待查不影響已成立契約，查明後沿用原主張 | 無 | 無 |
| C-E03 | **新** `c_e03_refund_and_termination_only_add_an_adjustment`；FIN `uc16_earned_refund_reaches_original_commission_once` | **先退款後撤約**時只新增調整，原獎金、歸屬與分母可查 | G14，**先撤約後退款未達成** | 無 |
| D-N01 | **新** `d_n01_a_mature_batch_reports_everyone_and_not_only_the_wins`；V4 `rule_simulation_independent_approval_and_historic_cohorts` | 成熟批次含流失與未聯絡者，未成熟另計 | 無 | G15、G16 |
| D-E01 | AN `uses_real_m14_batches_and_refund_evidence_without_guessing_costs`、`module_three_chain_postings_reconcile_to_one_cost_statement`；CC `missing_category_withholds_all_chains_until_restored_at_same_snapshot` | 收入與現金分列，貢獻為未知且不補零，補齊後重算 | 無 | G15，尚無批次層級的貢獻 |
| D-E02 | EX `unconfigured_provider_stays_unknown_and_never_mutates_or_produces_profit`、`incomplete_period_withholds_profit_but_keeps_self_report_separate`、`correction_surfaces_version_and_change_without_any_frontend_recomputation` | 會員端缺實績時標未知，不以模型回報補值，更正保留版本 | 無 | G15，S12.3 沒有客戶實績欄位 |
| D-E03 | **新** `d_e03_a_small_or_different_group_is_not_ranked_until_it_has_enough` | 小樣本不給比率，客群分開，累積後才計算 | 無 | 無 |
| E-N01 | V4 `rule_simulation_independent_approval_and_historic_cohorts`、`public_api_restart_preserves_source_history_and_rejects_duplicate_replay` | 試算、異人核准、未來生效，舊批沿用原版 | 無 | G17 |
| E-E01 | **新** `e_e01_versions_are_compared_only_when_nothing_else_changed` | 方案或活動不同就不比較，條件相同才比較 | 無 | G18 |
| E-E02 | **新** `e_e02_a_returned_draft_never_replaces_the_rule_in_force` | 退回後以新草稿重新試算，生效規則不變 | G19 | G17 |
| E-E03 | **新** `e_e03_a_rollback_is_a_new_version_and_dispatched_cases_stay` | 以新版本恢復舊設定，已派案保留並逐一處置 | G19 | G20 |
| F-N01 | **新** `f_n01_a_returned_customer_is_redeveloped_and_only_the_new_deal_is_credited`；UAT `uat_m11_001`、`uat_m11_004` | 自助客戶歸公司，離職回名單，新成交歸新業務，前任受領人不變 | G26 | G26 |
| F-E01 | **新** `f_e01_an_active_annual_contract_blocks_reclaim_until_every_service_ended`；UAT `uat_m11_007`、`uat_m11_012` | 以目前時間計算時，月費到期但年費有效就不回收，全部結束才回收 | G21，**未來時間會誤回收** | 無 |
| F-E02 | **新** `f_e02_an_unapproved_policy_only_simulates`；UAT `uat_m11_008` | 未核定只產生模擬，核准後須另行執行才移轉 | G22 | G23 |
| F-E03 | **新** `f_e03_a_restricted_customer_is_neutral_and_never_reopened_by_itself`；UAT `uat_m11_009`、`009b`、`009c` | 限制旗標生效時中性顯示、不可認領，解除後不自動促銷 | G24，**客訴與退款沒有接上** | 無 |
| F-E04 | **新** `f_e04_one_claim_wins_and_an_outdated_correction_is_refused`；WB `pool_claim_race_names_one_owner_and_creates_no_award` | 同時認領只有一位主要承辦，過期操作遭拒，主管更正留理由 | G25、G26 | 無 |
| F-E05 | **新** `f_e05_a_claim_without_prior_influence_earns_nothing`；CRM `uat_002`、`uat_010` 系列 | 認領不計獎，缺事前證據或補登不能核准，自助續訂無業務獎金 | 無 | 無 |

## 驗收項目與核對方式

| 驗收 | 核對內容 |
| --- | --- |
| 正式入口 | 命令都經 `create_app` 掛載的 `/api/v1`。例外是 M11 的第二份契約，用 M02 事件送入正式 consumer。只調整模組時鐘與 port（名單來源、方案、承辦名單、限制旗標），store 只讀不寫 |
| 權限 | 每條子流程都有未授權角色遭拒。A：業務分派、他人操作、主管登錄離職。B：他人與主管記錄聯絡。C：業務自行裁定或建立調整。D：業務、客服與會員讀績效。E：業務改規則、提案人自核。F：行銷認領、業務核准政策、主管執行回收、提案人自核 |
| 版本與過期操作 | 裁定、聯絡、認領、改派與釋出都以舊版本或缺版本送出一次，確認遭拒 |
| 原收據 | 測試中以 `done` 送出的每個成功命令，都用原鍵重送，結果相同且三個模組零寫入 |
| 副作用 | 上述命令各恰好一筆收據及指定事件。以 `refused` 送出的命令，M10、M11、M12 除稽核外完全不變 |
| 未核定數值 | 七天、獎金率與成熟天數沿用既有合成設定，不是核定值，也沒有新增數值 |

## 缺口

每項都以末段程式在實跑版重現，斷言的是規格預期，因此**目前全部失敗**，修好後應轉為通過。測試中的新欄位與路徑名稱只作示意，由契約負責人決定。

「範圍」標示 **crm** 者位於 UX5-OPPORTUNITY 的 crm 檔案範圍，須與該卡協調。檔案省略 `apps/api/src/modules/`。新增欄位或路徑者另須改 `api/openapi.yaml`。

| 編號 | 分類／範圍 | 輸入 | 實際輸出 | 規格預期 | 應修改的檔案 |
| --- | --- | --- | --- | --- | --- |
| G01（A-N01） | 缺／crm | 主管讀分派預覽 | 每筆 `owner_id` 都是空值 | 分派前看到各業務承接數與難易比例 | `crm/ux_sources.py` `list_source`、`_preview` |
| G02（A-N01、E01） | 缺／crm | 主管把原案轉給另一位業務 | 409 `source_assignment_fixed`，也沒有其他轉交命令 | 核准新承辦，保留原指派與歸因 | `crm/service.py` `set_next_action`；`crm/ux_sources.py` `change_source_case` |
| G03（A-E01） | 需修改／crm、M11 | (a) 登錄離職後分派 S07，並由離職者推薦舊案；(b) 離職生效時間早於現任歸屬起點 | (a) 仍分到一案，推薦 200；(b) 422 `invalid_interval_order`，整筆離職未登錄 | 依生效時間立即撤權，不再接新案 | (a) `crm/service.py` `_authorize_opportunity_owner`、`crm/synthetic_sources.py` `assignees`、`workers/tasks/crm/consumer.py`；(b) `ownership_pool/service.py` `record_employee_departure`、`_close_interval` |
| G04（A-E02） | 缺／crm | 分派時給每人容量 | 422 `validation_failed`。只有全部分派或全部不分派 | 依容量分批，其餘留在待派 | `crm/ux_sources.py` `generate_source`；`crm/source_policy.py` `SourceInputs` |
| G05（A-E03） | 缺／crm | 申請更正事後發現的重複名單 | 404，沒有更正路徑 | 有權者覆核，原分母、修正分母與理由並存 | `crm/ux_sources.py` `source_cohorts`、`_kpi`；`crm/http.py` `ROUTES` |
| G06（A-N01） | 需修改／crm | 主管把客戶由甲改派給乙 | M01 顯示乙，CRM 的 `current_maintenance_owner_id` 仍是甲 | 兩處都顯示現任維護人 | `crm/service.py` `record_ownership_assignment_changed`，舊區間的結束事件會蓋掉新歸屬 |
| G07（B-N01） | 缺／crm | 暫緩並填約定日期 | 422 `validation_failed` | 保存約定日期，到期回原機會 | `crm/ux_sources.py` `change_source_case`；`crm/source_policy.py` `SourceAssignment` |
| G08（B-E02） | 缺／crm | 記錄承諾並註明須法遵處理 | 422 `validation_failed`。活動只有自由文字，沒有送審方式 | 轉主管或法遵，核定後重新取得客戶同意 | `crm/service.py` `record_sales_activity`。審核角色待核定 |
| G09（B-E03） | 缺／crm | 連續三次未接通 | 只留最後一次的結果與下一步，沒有次數 | 顯示次數與上限，依冷卻期暫緩 | `crm/ux_sources.py` `change_source_case`、`_source_case`。上限與冷卻期待核定 |
| G10（C-E01） | 需修改／crm | 乙引用甲的面談主張成交，主管核准給乙 | 200 `approved` | 促成人須有自己的事前證據 | `crm/service.py` `claim_conversion`、`decide_conversion`。只有來源案件會核對活動本人 |
| G11（C-N01） | 需修改／crm | 以不存在的申辦、契約與付款提出成交並核准 | 200 `approved` | 連回正式契約與財會條件才成立 | `crm/service.py` `decide_conversion`。只有來源案件會核對交易 |
| G12（C-E01） | 需修改／獎金 | 歸屬在爭議中時執行獎金批次 | 批次核准，業務獎金為 0，沒有保留 | 凍結爭議部分，裁定後才計 | `commissions/service.py` `_compute_lines`；`commissions/ports.py` `SalesConversionPort`；`apps/api/src/longhao_platform/synthetic_projections.py` `project_recognition_to_m12` |
| G13（C-N01） | 需修改／獎金 | 同一期間以新的截止時間再建一批 | 同一收入出現兩份業務獎金，各 2400 | 同一收入只計一次 | `commissions/service.py` `create_commission_run`、`run_calculation_job` |
| G14（C-E03） | 需修改／crm | 撤約後確認退款 500 元 | 歸屬變 `reversed`，促成人空白，成功數由 1 變 0 | 只新增調整，原歸屬與績效保留，另列淨額 | `crm/service.py` `reverse_conversion_for_refund`；`crm/ux_sources.py` `_source_case`、`_kpi` |
| G15（D-N01、E01、E02） | 缺／crm、分析 | 讀成熟批次 | 沒有事前預期、實現貢獻或客戶實績欄位 | 同批比較預期與實際，缺資料標暫估或未知 | `crm/ux_sources.py` `source_cohorts`；`analytics/service.py` `economics` |
| G16（D-N01 步驟 5） | 缺／分析 | 送出改善工作 | `not_connected`，由既有測試 `test_submit_without_target` 重現 | 送到對應負責人 | `analytics/http.py` `improvement_ports` |
| G17（E-N01、E02） | 缺／crm | (a) 草案附改版假設；(b) 試算後查誤判範例 | (a) 422 `validation_failed`；(b) 只有各原因的件數 | 每次變動附假設，退回時列出範例 | `crm/ux_sources.py` `change_source_rule`、`_simulation_counts` |
| G18（E-E01） | 缺／crm | 規則與活動同時改變 | `comparisons` 為空，沒有原因 | 標示多重變動，不可直接歸因 | `crm/ux_sources.py` `_compare_versions` |
| G19（E-E02、E03） | 需修改／crm | 退回一年後生效的草稿，再提明天生效的修正版 | 422 `validation_failed` | 退回的草稿不影響修正版或緊急回復 | `crm/ux_sources.py` `change_source_rule`，檢查生效時間時包含已退回版本 |
| G20（E-E03） | 缺／crm | 發現嚴重誤派後停止新派案 | 停止命令 422，再分派仍為 201 | 停止新派案，保留已派名單 | `crm/ux_sources.py` `change_source_rule`、`generate_source` |
| G21（F-E01） | 需修改／M11 | 年費有效時，以 400 天後的時間正式回收 | 202，原歸屬 `released` | 有任何有效涵蓋就不回收 | `ownership_pool/service.py` `evaluate_company_pool`，正式執行未限制 `as_of` |
| G22（F-E02） | 需修改／M11 | 第 1 版已核定、第 2 版仍是草稿時釋出客戶 | 名單引用草稿 `company_pool_lapse:2` | 引用已核定的現行版本 | `ownership_pool/service.py` `_require_tenant_policy`；`workers/tasks/ownership_pool/consumer.py` `_ensure_pool_baseline` |
| G23（F-E02） | 缺／M11 | 執行模擬 | 只有件數，沒有客戶與原因 | 顯示模擬候選與原因 | `ownership_pool/domain.py` `PoolEvaluation.to_api` |
| G24（F-E03） | 需修改／M11、crm | 客戶有未結高優先客訴時認領、開商機、記錄聯絡 | 三者都是 201 | 先由專責處理，不派銷售聯絡 | `ownership_pool/ports.py` `RestrictionPort` 與 `plugin.py` 的組裝；`crm/service.py` `create_opportunity`、`_require_outreach` |
| G25（F-E04） | 需修改／M11 | 中斷入列後服務恢復，再認領 | 仍列為中斷，認領 201 | 顯示新資料並拒絕過期操作 | `ownership_pool/service.py` `claim_pool_customer`、`_pool_entry_live_state` |
| G26（F-N01、E04） | 缺與需修改／crm | (a) 商機附認領來源；(b) 未認領到的業務也開商機 | (a) 422 `validation_failed`；(b) 201 | 商機連回認領，只有一位主要承辦 | `crm/service.py` `create_opportunity` |
| G27（C-N01、F 效益） | 需修改／財會，UC-15 | 年約剛開始就做當月收入認列 | 認列全年未稅額 34285.71，並成為獎金基礎 | 獎金只依已履約服務收入 | `finance_control/service.py` `create_invoice` 的認列排程與收入批次，與 UX5-LEDGER 協調 |

三項限制條件：

- G03(a) 的承辦名單與 G12 的歸屬投影來自合成組裝，正式來源尚未提供。
- G24 的合成組裝沒有任何模組設定限制旗標。正式組裝由宿主提供 `RestrictionPort`，其說明只列 M04 的合規限制，未涵蓋客訴與退款。
- 人事核准離職不會通知 M11，已記於 [UX5-PEOPLE-DEV-12](../people/ux5-subflow-behavior.md) 的 G14，本卡不重複編號。

## 保留給原卡

S12.1 至 S12.4 畫面與瀏覽器驗證、正式來源與政策核定、E2E-03 與 E2E-06、PostgreSQL 上的本卡案例及最終驗收，都未由本卡完成。合併後由 Supervisor 把上表接回 UX5-ATTRIBUTION 並決定續派。

## 缺口重現程式

```python
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from longhao_platform import synthetic_seed
from longhao_platform.synthetic_seed import iso, onboard_customer, seed_business_configuration, seed_configuration
from qa.test_ux_v4_finance import approve_and_send, confirmed_callback, refund_body, send_callback
from tests.modules.ownership_pool.test_ux5_attribution_subflow_behavior import (
    CHECKER, POLICIES, S01, SUPERVISOR, clock, claimed, desk, enact, rule, rule_step, source_deal,
)

ANNUAL = ("member-a", "合成客戶甲", "+886900000101")
EVALUATE = "/ownership/pool-evaluations"


def now():
    return datetime.now(timezone.utc)


def code(response):
    return response.status_code, response.json().get("code")


def lapsed(desk):
    """公司名單中的客戶，唯一的月費已於十天前結束"""
    desk.policy()
    customer = desk.customer()
    desk.contract_event(customer, now() - timedelta(days=40), now() - timedelta(days=10))
    return customer


def leave(desk, person, at=None):
    return desk.send("hr-operator", "/ownership/departures", {
        "employee_id": desk.actor(person), "effective_at": iso(at or now()), "reason_code": "resignation",
        "hr_evidence_asset_id": desk.asset("合成離職證明").asset_id})


def followed(desk, monkeypatch):
    """業務甲已面談並成交，尚未提出歸因"""
    configuration, business = seed_configuration(desk), seed_business_configuration(desk)
    monkeypatch.setattr(synthetic_seed, "_claim_conversion", lambda *args: {})
    deal = onboard_customer(desk, configuration, *ANNUAL, salesperson="sales")
    return deal, business, f"/crm/opportunities/{deal['opportunity_id']}"


def claim(desk, actor, deal, path):
    return desk.send(actor, path + "/conversion-claims", desk.claim_body(actor, deal, deal["sales_activity_id"]),
                     desk.call("sales", "GET", path).etag)


def decide(desk, response, body):
    return desk.send(SUPERVISOR, f"/crm/conversions/{response.json()['id']}/decision", body, response.headers["ETag"])


def commission_run(desk, business):
    start, end = synthetic_seed._month(desk.now)
    run = desk.call("commission-operator", "POST", "/commissions/runs", {
        "policy_id": business["commission_policy_id"], "period_start": start, "period_end": end, "revenue_cutoff_at": iso(now())})
    return run.body["id"]


def test_g01_the_preview_shows_who_would_receive_each_case(desk):
    assert all(row["owner_id"] for row in desk.read(SUPERVISOR, S01)["preview"])


def test_g02_a_supervisor_can_transfer_the_original_case(desk):
    row = desk.generate()[0]
    path, other = f"/crm/opportunities/{row['opportunity_id']}", "sales-2" if desk.seller(row) == "sales" else "sales"
    response = desk.send(SUPERVISOR, path + "/next-actions", {
        "owner_id": desk.actor(other), "action_type": "call", "due_at": iso(now()), "reason_code": "handover"}, '"1"')
    assert response.status_code == 201, code(response)


def test_g03a_a_departed_person_gets_no_new_case_and_cannot_act_on_old_ones(desk):
    desk.policy()
    row = next(row for row in desk.generate() if desk.seller(row) == "sales")
    assert leave(desk, "sales").status_code == 202
    added = desk.call(SUPERVISOR, "POST", "/crm/sources/S07/generations", {"number": 1}, etag='"1"').body["decisions"]
    acted = desk.send("sales", f"/crm/opportunities/{row['opportunity_id']}/source-case", {"action": "recommend"}, '"1"')
    given = [item for item in added if item["owner_id"] == desk.actor("sales")]
    assert (len(given), acted.status_code) == (0, 403)


def test_g03b_a_late_departure_record_still_revokes_access(desk):
    customer = lapsed(desk)
    desk.assign(customer, "sales")
    response = leave(desk, "sales", now() - timedelta(hours=1))
    assert response.status_code == 202, code(response)


def test_g04_a_batch_is_dispatched_up_to_capacity(desk):
    response = desk.send(SUPERVISOR, S01 + "/generations", {
        "number": 1, "capacity": {desk.actor("sales"): 1, desk.actor("sales-2"): 1}}, '"1"')
    assert response.status_code == 201, code(response)


def test_g05_a_confirmed_duplicate_corrects_the_denominator(desk):
    row = desk.generate()[0]
    response = desk.send(SUPERVISOR, S01 + "/cohort-corrections", {
        "opportunity_id": row["opportunity_id"], "reason_code": "confirmed_duplicate"})
    assert response.status_code == 201, response.text


def test_g06_crm_shows_the_new_maintenance_owner_after_a_handover(desk):
    desk.policy()
    customer = desk.customer()
    desk.lead(customer)
    row = next(row for row in desk.generate() if row["customer_id"] == customer)
    first = desk.assign(customer, "sales")
    desk.assign(customer, "sales-2", first.etag, previous_assignment_id=first.body["id"])
    case = desk.read(SUPERVISOR, f"/crm/opportunities/{row['opportunity_id']}/source-case")
    profile = desk.read("cms-operator", f"/customers/{customer}")
    assert (profile["maintenance_owner_id"], case["current_maintenance_owner_id"]) == (desk.actor("sales-2"),) * 2


def test_g07_a_deferral_keeps_the_agreed_date(desk):
    row = desk.generate()[0]
    response = desk.send(desk.seller(row), f"/crm/opportunities/{row['opportunity_id']}/source-case", {
        "action": "record_outcome", "outcome": "deferred", "next_step": "約定再談", "next_contact_at": iso(now() + timedelta(days=9))}, '"1"')
    assert response.status_code == 200, code(response)


def test_g08_a_promise_outside_the_offer_goes_to_review(desk):
    row = desk.generate()[0]
    note = desk.asset("合成通話").asset_id
    response = desk.send(desk.seller(row), f"/crm/opportunities/{row['opportunity_id']}/activities", {
        "activity_type": "meeting", "occurred_at": iso(now()), "activity_evidence_asset_id": note,
        "customer_response_evidence_id": note, "needs_summary": "已承諾保證年報酬 20%", "next_action": "成交",
        "next_action_due_at": iso(now()), "outcome": "proposal_requested", "promise_review": "compliance"}, '"1"')
    assert response.status_code == 201, code(response)


def test_g09_missed_calls_are_counted(desk):
    row = desk.generate()[0]
    seller, path = desk.seller(row), f"/crm/opportunities/{row['opportunity_id']}/source-case"
    for version in (1, 2, 3):
        case = desk.call(seller, "POST", path, {"action": "record_outcome", "outcome": "unreachable", "next_step": f"未接 {version}"},
                         etag=f'"{version}"').body
    assert case.get("contact_attempts") == 3, (case["outcome"], case["next_step"], case["activities"])


def test_g10_nobody_is_credited_with_a_colleagues_evidence(desk, monkeypatch):
    deal, _business, path = followed(desk, monkeypatch)
    response = decide(desk, claim(desk, "sales-2", deal, path), desk.ruling("approve", "sales-2"))
    assert response.status_code == 422, (response.status_code, response.json()["state"])


def test_g11_a_conversion_needs_a_real_transaction(desk, monkeypatch):
    deal, _business, path = followed(desk, monkeypatch)
    invented = {**deal, "application_id": str(uuid4()), "contract_service_id": str(uuid4()), "payment_id": str(uuid4())}
    response = decide(desk, claim(desk, "sales", invented, path), desk.ruling("approve", "sales"))
    assert response.status_code == 409, (response.status_code, response.json()["state"])


def test_g12_a_disputed_share_is_held_until_the_ruling(desk, monkeypatch):
    deal, business, path = followed(desk, monkeypatch)
    disputed = decide(desk, claim(desk, "sales", deal, path), desk.ruling("dispute"))
    _closed, entries = desk.month_close(business)
    assert decide(desk, disputed, desk.ruling("approve", "sales")).status_code == 200
    assert entries == [], {(row["state"], row["calculation"]["sales_award"]["amount"]) for row in entries}


def test_g13_one_recognition_is_awarded_once(desk, monkeypatch):
    deal, business, path = followed(desk, monkeypatch)
    decide(desk, claim(desk, "sales", deal, path), desk.ruling("approve", "sales"))
    desk.month_close(business)
    commission_run(desk, business)
    awards = {row["run_id"]: row["calculation"]["sales_award"]["amount"]
              for row in desk.read("commission-operator", "/commissions/entries")["items"]}
    assert len(awards) == 1, sorted(awards.values())


def test_g14_a_partial_refund_after_termination_keeps_the_original_ruling(desk):
    deal = source_deal(desk)
    ruling, path = claimed(desk, deal)
    desk.call(SUPERVISOR, "POST", path, desk.ruling("approve", deal["seller"]), etag=ruling.etag)
    _closed, entries = desk.month_close(deal["business"])
    desk.terminate(deal)
    request = refund_body(desk, deal, 500, recognition=entries[0]["calculation"]["recognition_id"], earned=500)
    _path, refund, _key = approve_and_send(desk, request)
    send_callback(desk, confirmed_callback(desk, refund, 500)[0])
    desk.m10._clock = lambda: now() + timedelta(days=8)
    case = desk.read(SUPERVISOR, deal["opportunity"] + "/source-case")
    shown = case["conversion"]["state"], case["facilitator_id"], desk.cohorts()[0]["successes"]
    assert shown == ("approved", desk.actor(deal["seller"]), 1)


def test_g15_a_mature_batch_compares_expected_and_realized_contribution(desk, clock):
    desk.generate()
    clock.advance(days=8)
    batch, = desk.cohorts()
    assert {"expected_contribution", "realized_contribution", "customer_results"} <= batch.keys(), sorted(batch)


def test_g17a_a_draft_records_its_hypothesis(desk):
    response = desk.send(SUPERVISOR, S01 + "/rules", {
        "action": "draft", "number": 2, "settings": {"maturity_days": 7, "minimum_sample": 3, "minimum_signals": 2},
        "effective_from": iso(now() + timedelta(days=1)), "hypothesis": "提高訊號門檻可減少誤派"}, '"1"')
    assert response.status_code == 200, code(response)


def test_g17b_a_simulation_lists_the_misjudged_examples(desk, clock):
    draft = rule(desk, clock, 2, '"1"', signals=2)
    simulation = rule_step(desk, SUPERVISOR, "simulate", 2, draft.etag).body["simulation"]
    assert "examples" in simulation, simulation


def test_g18_an_incomparable_version_says_why(desk, clock):
    desk.generate()
    enact(desk, clock, 2, '"1"')
    desk.leads(6, clock.now, campaign="新活動")
    desk.generate()
    clock.advance(days=8)
    comparisons = desk.read(SUPERVISOR, S01 + "/cohorts")["comparisons"]
    assert any("multiple_changes" in str(row) for row in comparisons), comparisons


def test_g19_a_returned_draft_does_not_delay_the_corrected_one(desk, clock):
    draft = rule(desk, clock, 2, '"1"', after=timedelta(days=365))
    returned = rule_step(desk, CHECKER, "return", 2, draft.etag)
    response = desk.send(SUPERVISOR, S01 + "/rules", {
        "action": "draft", "number": 3, "settings": {"maturity_days": 7, "minimum_sample": 3, "minimum_signals": 1},
        "effective_from": iso(clock.now + timedelta(days=1))}, returned.etag)
    assert response.status_code == 200, code(response)


def test_g20_dispatch_can_be_stopped_after_a_serious_error(desk, clock):
    wrong = enact(desk, clock, 2, '"1"')
    stopped = desk.send(SUPERVISOR, S01 + "/rules", {"action": "stop", "number": 2}, wrong.etag)
    generated = desk.send(SUPERVISOR, S01 + "/generations", {"number": 2}, wrong.etag)
    assert (stopped.status_code, generated.status_code) == (200, 409)


def test_g21_a_future_time_cannot_reclaim_a_customer_with_an_active_service(desk):
    configuration = seed_configuration(desk)
    desk.policy()
    customer = onboard_customer(desk, configuration, *ANNUAL)["customer_id"]
    desk.assign(customer, "sales")
    response = desk.send("ownership-service", EVALUATE, desk.evaluation(customer, now() + timedelta(days=400), dry_run=False))
    owner, = desk.history(customer)
    assert (response.status_code, owner["state"]) == (422, "active")


def test_g22_a_draft_policy_is_not_cited_by_a_formal_release(desk):
    customer = lapsed(desk)
    owner = desk.assign(customer, "sales")
    desk.call(SUPERVISOR, "POST", POLICIES, {"lapse_days": 30, "departure_immediate": True})
    released = desk.call(SUPERVISOR, "POST", f"/ownership/assignments/{owner.body['id']}/release", {"reason_code": "handoff"}, etag=owner.etag)
    current = desk.read(SUPERVISOR, POLICIES + "/current")["policy_version"]
    assert released.body["policy_version"] == current


def test_g23_a_simulation_lists_its_candidates_and_reasons(desk):
    customer = lapsed(desk)
    result = desk.send("ownership-service", EVALUATE, desk.evaluation(customer, now(), dry_run=True)).json()
    assert customer in str(result), sorted(result)


def test_g24_an_open_complaint_blocks_claim_and_sales_contact(desk):
    customer = lapsed(desk)
    desk.call("member-a", "POST", "/service-cases", {
        "customer_id": customer, "intake_channel": "web", "category": "complaint", "subject": "合成申訴", "description": "合成申訴內容",
        "priority": "high"})
    _entry, path, etag = desk.available(customer)
    taken = desk.send("sales", path, desk.pool_claim("sales"), etag)
    opened = desk.send("sales", "/crm/opportunities", {
        "customer_id": customer, "type": "reactivation", "service_code": "RESEARCH_ACCESS", "reason_code": "pool_redevelopment",
        "owner_id": desk.actor("sales"), "due_at": iso(now())})
    note = desk.asset("合成通話").asset_id
    contacted = desk.send("sales", f"/crm/opportunities/{opened.json().get('id')}/activities", {
        "activity_type": "completed_call", "occurred_at": iso(now()), "activity_evidence_asset_id": note, "needs_summary": "推銷",
        "next_action": "再聯絡", "next_action_due_at": iso(now()), "outcome": "contacted"}, opened.headers.get("ETag"))
    assert [row.status_code for row in (taken, opened, contacted)] == [409, 409, 409]


def test_g25_a_claim_rechecks_a_service_that_has_resumed(desk):
    customer = lapsed(desk)
    owner = desk.assign(customer, "sales")
    desk.call("ownership-service", "POST", EVALUATE, desk.evaluation(customer, now(), dry_run=False))
    assert desk.history(customer)[0]["id"] == owner.body["id"]
    desk.contract_event(customer, now(), now() + timedelta(days=365))
    entry, path, etag = desk.available(customer)
    response = desk.send("sales-2", path, desk.pool_claim("sales-2"), etag)
    assert (entry["entry_reason"], response.status_code) == ("paid_service_lapse", 409)


def test_g26a_the_opportunity_keeps_its_pool_claim(desk):
    customer = lapsed(desk)
    entry, path, etag = desk.available(customer)
    desk.call("sales", "POST", path, desk.pool_claim("sales"), etag=etag)
    response = desk.send("sales", "/crm/opportunities", {
        "customer_id": customer, "type": "reactivation", "service_code": "RESEARCH_ACCESS", "reason_code": "pool_redevelopment",
        "owner_id": desk.actor("sales"), "due_at": iso(now()), "source_pool_entry_id": entry["id"]})
    assert response.status_code == 201, code(response)


def test_g26b_someone_who_lost_the_claim_cannot_open_a_second_sales_case(desk):
    customer = lapsed(desk)
    _entry, path, etag = desk.available(customer)
    desk.call("sales", "POST", path, desk.pool_claim("sales"), etag=etag)
    opened = [desk.send(actor, "/crm/opportunities", {
        "customer_id": customer, "type": "reactivation", "service_code": "RESEARCH_ACCESS", "reason_code": "pool_redevelopment",
        "owner_id": desk.actor(actor), "due_at": iso(now())}).status_code for actor in ("sales", "sales-2")]
    assert opened == [201, 409]


def test_g27_commission_uses_only_the_service_already_delivered(desk):
    configuration, business = seed_configuration(desk), seed_business_configuration(desk)
    onboard_customer(desk, configuration, *ANNUAL)
    closed, _entries = desk.month_close(business)
    assert float(closed["recognized"]["amount"]) < 36000 / 1.05 / 2, closed["recognized"]
```
