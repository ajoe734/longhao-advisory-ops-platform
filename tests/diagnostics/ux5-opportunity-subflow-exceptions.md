# UC-11 十八項例外的重現與修正對照

UC-11-A 至 F 共 18 項例外，UX5-OPPORTUNITY 修正後 **CRM 負責的部分 14 項已符合**。其餘 4 項的缺口在其他模組，仍可重現：D-E03、F-E01、F-E02、F-E04。E-E03 另有一處會員端缺口。

UX5-OPPORTUNITY-DEV-3 在 `0fe98c8ed090fa89f0d7fda04e8b879a8842a472` 重現原本的缺口，當時已符合 2 項、需修改 12 項、缺 4 項。原始重現步驟留在該提交的本檔。

**`test_gap_*` 通過表示缺口仍在，不等於符合設計。** `test_ok_*` 才是符合設計的案例。`.github/workflows/ci.yml` 沒有執行 `tests/diagnostics`，CI 綠燈不能證明本檔結果。

## 尚未修好的缺口

| 缺口 | 後果 | 負責 |
|---|---|---|
| F-E01 付款未知時可再次收款 | 同一張 24,000 元續約帳單收到 48,000 元，且沒有對帳差異 | `UX5-LEDGER` |
| F-E04 不續約只能登記成終止 | 登記後保留已付期間。到期未跑排程時仍可讀到 active，沒有取消自動續訂的操作 | `UX5-SUBSCRIPTION` |
| F-E02 付款事件宣告可重扣 | M14 事件固定寫 `retry_allowed: true`。CRM 待辦已改為待核定 | `UX5-LEDGER` |
| D-E03 回顧改約沒有 HTTP 路由 | S14.1 無法記錄未回覆與改約，只能由程式呼叫 | `UX5-SERVICE` |
| E-E03 會員端不能只撤回一次要求 | M01 沒有這個用途，只能由承辦業務登記撤回 | `UX5-PROFILE` |

自動續訂也沒有設定命令，所以 `qa/test_ux_v5_opportunity.py` 的 F-N01 直接設定 M02 的 `auto_renew` 欄位。

## 逐條對照

案例 ID 省略 `UX5-UC-11-` 前綴，規格為 [UX5-OPPORTUNITY 工作包](../../project/ux-v5-workpackets/UX5-OPPORTUNITY.md)第 4 節的同號例外。「原斷言」是缺口重現時的行為。

| 例外 | 判定 | 原斷言（舊測試） | 新斷言（現行測試） |
|---|---|---|---|
| A-E01 只有出席、無聯絡意願 | 已符合 | 手動建案與排電話都成功（`test_gap_a_e01_manual_opportunity_bypasses_the_missing_consent`） | 建案得 409 `contact_consent_required`，零機會、零待辦（`test_ok_a_e01_a_manual_opportunity_needs_a_contact_basis_too`） |
| A-E02 同人多來源重複 | 已符合 | 原案不變，兩邊互不相連（`test_gap_a_e02_second_source_is_not_attached_to_the_original`） | 原案列出兩筆來源及各自時間，重跑不變，仍只有一案（`test_ok_a_e02_a_second_source_joins_the_original`） |
| B-E01 資料不足或只有閱讀熱度 | 已符合 | 次數達 2 就派案（`test_gap_b_e01_a_count_alone_is_accepted_as_demand`） | 次數 99 但沒有提問，得 `demand_confirmation_required`。新事件帶提問才派案，舊快照保留（`test_ok_b_e01_a_count_alone_is_not_demand`） |
| B-E02 抱怨其實是未交付 | 已符合 | 結案後立即可再推薦，也沒有顯示服務案（`test_gap_b_e02_closing_the_complaint_reopens_the_sale_without_new_demand`） | 顯示服務案編號。結案後得 409 `need_reconfirmation_required`，客戶再次確認才恢復同一案（`test_ok_b_e02_a_solved_complaint_still_needs_a_confirmed_need`） |
| B-E03 客戶拒絕升級 | 已符合 | 同一提問的新事件被當成新需求並重派 | 同一提問得 `need_already_answered`，零新機會並接回原案。新提問才建新週期，且帶原案編號與結束原因（`test_ok_b_e03_declined_upgrade_keeps_service_and_denominator`） |
| C-E01 親帶容量不足 | 已符合 | 沒有容量輸入，額滿仍可推薦，候補得 422（`test_gap_c_e01_full_capacity_does_not_stop_the_guided_offer`） | 額滿不派案並顯示可候補日期。派案後額滿或讀數不明都不能推薦，可記候補，恢復後回同一案（`test_ok_c_e01_full_capacity_waits_and_comes_back_to_the_same_case`） |
| C-E02 只有費用潛力 | 已符合 | 仍可推薦，真正原因得 422，只能記成不適合（`test_gap_c_e02_fee_potential_only_has_no_truthful_ending`） | 未確認需求不能推薦，以 `no_new_service_need` 結案。自訂原因仍得 422，結案後零新機會（`test_ok_c_e02_fee_potential_only_ends_with_its_own_reason`） |
| C-E03 不提供必要資料 | 已符合 | 缺資料與評估不通過都顯示 `not_suitable`（`test_gap_c_e03_missing_data_is_reported_as_unsuitable`） | 評估過期得 `data_required`，列出項目與用途，有效後以同一事件重評。`not_suitable` 分開顯示，業務代送 KYC 仍得 403（`test_ok_c_e03_outdated_data_is_not_a_failed_assessment`） |
| D-E01 到期日矛盾 | 已符合 | 直接派出續約案（`test_gap_d_e01_renewal_trusts_an_end_date_the_contract_contradicts`） | 得 `contract_dates_conflict` 並交契約營運，零機會。更正事件依正式日期重評（`test_ok_d_e01_a_contradicted_end_date_waits_for_contract_operations`）。已派案留下更正原因見 `tests/modules/crm/test_ux5_opportunity_flows.py::test_d_e01_a_correction_stays_on_the_case_it_changes` |
| D-E02 不續約但仍在有效期 | 已符合 | 到期前 29 天又產生續約待辦（`test_gap_d_e02_declined_renewal_returns_as_a_renewal_to_do`） | 到期前 29、15、1 天掃描都沒有續約待辦，契約與權益不變（`test_ok_d_e02_a_declined_renewal_is_not_offered_again_this_period`）。同週期的新事件也不再派案，見 `qa/test_ux_v5_opportunity.py` 的 `test_d_step1_*` |
| D-E03 回顧未約成 | **缺口仍在** | 未變更 | `test_gap_d_e03_annual_review_reschedule_has_no_published_route` |
| E-E01 要的是原方案權益 | 已符合 | 再賣一次同一服務（`test_gap_e_e01_a_right_already_held_is_sold_again`） | 得 `already_entitled`，帶原權益編號並交客服，零機會。不同服務仍可建案（`test_ok_e_e01_a_right_already_held_goes_to_service`） |
| E-E02 客服錯分商機 | 已符合 | 無法更正，留在業務分母（`test_gap_e_e02_a_misfiled_case_cannot_be_reclassified`） | 主管更正後建立一件服務案，保存更正者與原因，分母為 0、錯分為 1。業務自行更正得 403（`test_ok_e_e02_a_misfiled_case_moves_to_service_and_leaves_the_denominator`） |
| E-E03 客戶撤回要求 | 已符合，會員端缺口仍在 | 撤回得 422，案件與待辦維持開啟（`test_gap_e_e03_a_withdrawn_request_leaves_its_case_and_to_do_open`） | 撤回結束該案與待辦並保存時間，重複撤回不改首次時間。全客戶停止聯絡仍有效（`test_ok_e_e03_a_withdrawal_ends_that_request_and_keeps_its_time`）。M01 仍拒絕會員自行撤回（`test_gap_e_e03_the_member_cannot_withdraw_the_request_themselves`） |
| F-E01 付款結果未知 | **缺口仍在** | 未變更 | `test_gap_f_e01_an_unknown_payment_can_be_charged_again`。CRM 顯示待查並交財會見 `qa/test_ux_v5_opportunity.py::test_f_n01_an_ordinary_automatic_renewal_never_reaches_sales` |
| F-E02 寬限或重扣政策未核定 | **M14 缺口仍在** | 事件允許重扣，CRM 待辦為 `complete_documents`（`test_gap_f_e02_a_failed_charge_does_not_say_the_policy_is_undecided`） | 事件斷言不變。CRM 待辦改為 `resolve_issue`，原因加上 `payment_policy_pending`（`test_gap_f_e02_the_payment_event_still_allows_a_retry_nobody_approved`） |
| F-E03 自動續約遭搶歸因 | 已符合 | 未變更 | `tests/modules/crm/test_crm_uat.py` 的 `test_uat_002`、`004`、`009`、`010`，HTTP 組合見 `tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py::test_f_e05_a_claim_without_prior_influence_earns_nothing` |
| F-E04 明示不續約、原約有效 | **缺口仍在** | 改驗已付期末前後及排程後 | `test_gap_f_e04_no_auto_renewal_control_and_cutoff_requires_tick` |

## 其他模組待修內容

路徑均省略 `/api/v1`。

**D-E03**
- 重現：檢查組合後 app 公開的 operationId。
- 實際：`receive_annual_review_due`、`get_annual_review`、`update_annual_review` 都沒有 HTTP 路由，只能由程式呼叫。
- 預期：S14.1 可查看原義務、記錄未回覆並改約。
- 修改：`apps/api/src/modules/service_cases/http.py` 的 `ROUTES` 與公開契約，由 `UX5-SERVICE` 處理。
- 回歸：經 HTTP 完成未回覆及改期，仍為同一案、同一義務，未完成前履約數為零。

**E-E03（會員端）**
- 重現：會員以 `requested_contact` 送出不同意。
- 實際：得 422，M01 沒有這個用途。
- 修改：`apps/api/src/modules/customer_identity_application/service.py` 的 `_CONSENT_PURPOSES`，由 `UX5-PROFILE` 處理。
- 回歸：會員撤回單一要求後，對應機會與待辦結束，其他合格機會不受影響。

**F-E01**
- 重現：同一張續約帳單先後送兩次 `POST /finance/payment-intents`，第一筆尚無結果，再讓兩筆都回報付款成功。
- 實際：兩筆都建立並接受，帳單應收 24,000、已收 48,000，沒有對帳項目。
- 預期：原交易未查明前拒絕第二筆，並指出原付款。
- 修改：`apps/api/src/modules/finance_control/service.py` 的 `create_payment_intent`、`receive_payment_webhook`。
- 回歸：未知時零新付款，確認失敗後才可依授權恢復，已收足的帳單再收到付款須進對帳。

**F-E02**
- 重現：續約帳單的付款回報失敗。
- 實際：事件固定寫 `retry_allowed: true`。
- 預期：顯示政策待核定，不暗示可重扣或有寬限。
- 修改：`apps/api/src/modules/finance_control/service.py` 的 `receive_payment_webhook`。
- 回歸：無核定政策時不允許重扣且權益日期不變，核定後只適用生效後的事件。

**F-E04**
- 重現：以契約到期日送 `POST /contracts/{contract_id}/termination`。
- 實際：dev 63967ad1 登記後仍有效，期末前一微秒權益不變。期末讀取仍為 `active`，排程後才是 `terminated`／`revoked`。契約回應與公開路由都沒有自動續訂設定。
- 預期：取消下期續訂，服務保留至到期日。
- 修改：`apps/api/src/modules/contracts_entitlements/service.py` 的 `list_customer_entitlements` 應在到期時即反映撤權，另需取消自動續訂的命令。兩處建立服務列時 `auto_renew` 都固定為否。
- 回歸：登記不續約後權益到期前有效、到期後停止，重複登記不改變結果，立即終止仍可使用。

## 重跑

從 repo 根目錄，Python 3.12，已安裝 `requirements-dev.txt` 與 `apps/api`：

```bash
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py
```

共 19 個測試：14 個 `test_ok_*`，5 個 `test_gap_*`。候選 SHA 與實跑結果記在 PR。

## 模擬範圍與未驗項目

- 命令經組合後的 FastAPI app 與行程內 `TestClient` 送出，會員由合成 onboarding 建立有效契約。部分結果直接讀取記憶體 repository 核對。
- 替換的只有上游訊號內容、方案容量讀數、M10 時鐘與外部供應者。篩選、去重、指派、掃描及結案都執行產品碼。
- 系統沒有續約扣款命令，F-E01、F-E02 以財務作業員手開的下一期帳單代替。
- 未驗 PostgreSQL、並行、跨程序重啟、真實金流與 LegendFlow。畫面操作由 `apps/admin/tests/source-opportunity.test.mjs` 驗證，不含真實瀏覽器版面。
