# UC-11 十八項例外的重現與差異對照

UC-11-A 至 F 共 18 項例外，**已符合 2 項、需修改 12 項、缺 4 項**。拒絕升級、撤回要求與重複來源都沒有改動原契約及權益，也沒有重複建立機會。

本報告屬 `UX5-OPPORTUNITY-DEV-3`，接回原卡 `UX5-OPPORTUNITY` 的 W01、W03、W04、W05，以及 W02 尚未公開的年度回顧入口。原卡的 FOUNDATION 相依、瀏覽器、正式來源與外部驗收全部保留。本卡只新增本文與[診斷測試](test_ux5_opportunity_subflow_exceptions.py)，沒有修改產品碼、契約或共用測試。

**診斷測試通過不等於符合設計。** `test_gap_*` 斷言的是目前的缺口行為，通過表示缺口已重現。`test_ok_*` 才是符合設計的案例。同一個 `test_gap_*` 內已符合的部分以 `Met` 註記，缺口以 `GAP` 註記。

## 優先處理

| 順序 | 缺口 | 後果 |
|---|---|---|
| 1 | F-E01 付款未知時可再次收款 | 同一張 24,000 元續約帳單收到 48,000 元，且沒有對帳差異 |
| 2 | F-E04 不續約只能登記成終止 | 終止日填到期日，權益仍當場撤銷，客戶少用約一年 |
| 3 | D-E02 拒絕續約後又出現續約待辦 | 到期前 30 天內，掃描會產生所有業務都看得到的續約聯絡 |
| 4 | C-E01、C-E02 親帶升級不看容量，也記不下真正原因 | 額滿仍可推薦，沒有新增需求的客戶被記成「不適合」 |

前兩項不在 crm 目錄。F-E01 屬 `UX5-LEDGER` 的寫入範圍，F-E04 屬 `UX5-SUBSCRIPTION`，請 Supervisor 轉交。

## 逐條對照

案例 ID 省略 `UX5-UC-11-` 前綴。未註明檔案的測試都在本卡的診斷測試檔。

| 例外 | 判定 | 測試 | 已符合的部分 |
|---|---|---|---|
| A-E01 只有出席、無聯絡意願 | 需修改 | `test_gap_a_e01_manual_opportunity_bypasses_the_missing_consent` | 來源名單會排除，日後主動要求另成 S07，原紀錄不變：`test_ok_a_e01_attendance_stays_and_a_later_request_is_its_own_event`、`qa/test_ux_v4_crm.py::test_source_scopes_consent_and_duplicate_fair_assignment` |
| A-E02 同人多來源重複 | 需修改 | `test_gap_a_e02_second_source_is_not_attached_to_the_original` | 只有一筆機會，重跑不增件 |
| B-E01 資料不足或只有閱讀熱度 | 需修改 | `test_gap_b_e01_a_count_alone_is_accepted_as_demand` | 未達門檻不派案，新事件可重評，原快照保留 |
| B-E02 抱怨其實是未交付 | 需修改 | `test_gap_b_e02_closing_the_complaint_reopens_the_sale_without_new_demand` | 申訴未結時暫停推薦 |
| B-E03 客戶拒絕升級 | **已符合** | `test_ok_b_e03_declined_upgrade_keeps_service_and_denominator` | 全部。申辦失敗的相鄰案例見 `qa/test_ux_v4_crm.py::test_failed_upgrade_preserves_original_contract_and_entitlement` |
| C-E01 親帶容量不足 | 缺 | `test_gap_c_e01_full_capacity_does_not_stop_the_guided_offer` | 原服務不變 |
| C-E02 只有費用潛力 | 需修改 | `test_gap_c_e02_fee_potential_only_has_no_truthful_ending` | 結案後不自動產生調價或續約案，原服務持續 |
| C-E03 不提供必要資料 | 缺 | `test_gap_c_e03_missing_data_is_reported_as_unsuitable` | 業務代送 KYC 得 403 |
| D-E01 到期日矛盾 | 需修改 | `test_gap_d_e01_renewal_trusts_an_end_date_the_contract_contradicts` | S06 已會要求釐清：`tests/modules/crm/test_ux5_annual_obligation.py::test_denials_and_original_event_version`、`tests/modules/service_cases/test_ux5_annual_review.py::test_clarify_dates_and_recover_the_original_command` |
| D-E02 不續約但仍在有效期 | 需修改 | `test_gap_d_e02_declined_renewal_returns_as_a_renewal_to_do` | 機會結束，契約與權益不變，同週期不再建案 |
| D-E03 回顧未約成 | 需修改 | `test_gap_d_e03_annual_review_reschedule_has_no_published_route` | M13 命令層已能記錄未回覆、改期且不重建義務：`tests/modules/service_cases/test_ux5_annual_review.py::test_unanswered_reschedule_completion_and_cost_use_one_original` |
| E-E01 要的是原方案權益 | 需修改 | `test_gap_e_e01_a_right_already_held_is_sold_again` | 標成客服問題的事件不建案，見 A-E01 所引 QA 案例 |
| E-E02 客服錯分商機 | 缺 | `test_gap_e_e02_a_misfiled_case_cannot_be_reclassified` | 原來源紀錄保留 |
| E-E03 客戶撤回要求 | 需修改 | `test_gap_e_e03_a_withdrawn_request_leaves_its_case_and_to_do_open` | 全客戶層級的停止聯絡有效，重複訊息不建案，原服務不變 |
| F-E01 付款結果未知 | 需修改 | `test_gap_f_e01_an_unknown_payment_can_be_charged_again` | CRM 不把未知當失敗，也不開業務案 |
| F-E02 寬限或重扣政策未核定 | 需修改 | `test_gap_f_e02_a_failed_charge_does_not_say_the_policy_is_undecided` | 權益沒有被延長或中止 |
| F-E03 自動續約遭搶歸因 | **已符合** | 引用 `tests/modules/crm/test_crm_uat.py` 的 `test_uat_002_self_service_renewal_is_not_sales_conversion`、`test_uat_004_blank_or_automated_contact_is_evidence_insufficient`、`test_uat_009_disputed_claims_never_double_pay`、`test_uat_010_late_entry_activity_cannot_backdate_attribution` | 服務層全部。未另跑 HTTP 組合 |
| F-E04 明示不續約、原約有效 | 缺 | `test_gap_f_e04_refusing_renewal_can_only_be_filed_as_immediate_termination` | 只結束業務機會時，原服務不變，見 D-E02 |

## 缺口與修正建議

路徑均省略 `/api/v1`。未另註明的檔案位於 `apps/api/src/modules/crm/`。新增欄位或原因碼時，須同步公開契約，以及 `apps/admin/src/features/crm/` 的 `sourceApi.ts`、`sourceLabels.ts` 與 `SourceCasePanel.tsx`。建議的原因碼名稱僅供討論，尚未核定。

### UC-11-A

**A-E01**
- 重現：S02 產生名單，得 `contact_consent_required`。業務再以同一客戶送 `POST /crm/opportunities` 與 `/next-actions`。
- 實際：兩次都成功，工作清單出現未抑制的 `call`。
- 預期：沒有適用聯絡依據時拒絕行銷待辦。
- 修改：`service.py` 的 `create_opportunity`、`set_next_action`、`_require_outreach`。後者對沒有來源指派的案直接放行。
- 回歸：無依據的手動建案與排程被拒，`resolve_issue` 等必要服務聯絡仍可用，有依據的 S07 仍可建案。

**A-E02**
- 重現：先產生 S01，再產生含同一客戶的 S02。
- 實際：S02 為 `duplicate_open_opportunity`，`opportunity_id` 是空值。原案只顯示 S01，內容完全沒變。
- 預期：原案顯示兩筆來源及各自時間，排除列可連回原案。
- 修改：`ux_sources.py` 的 `_unclosed_target`（目前只回傳真假）、`generate_source`、`_source_case`、`_decision_wire`，以及 `source_policy.py` 的 `SourceDecision`。
- 回歸：兩種到達順序都只有一案、兩筆證據，重播不增加，成交只計一次。

### UC-11-B

**B-E01**
- 重現：同一線上會員的 S03 訊號，次數 1 得 `threshold_not_met`，次數 2 的新事件得 `assigned`。
- 實際：`SourceSignal` 只有次數，無法分辨閱讀與提問，決策也沒有需求證據。
- 預期：沒有具體問題或要求時顯示需求待確認，不列為升級候選。
- 修改：`source_policy.py` 的 `SourceSignal`、`ux_sources.py` 的 `_evaluate`、`synthetic_sources.py`。
- 回歸：只有高次數不派案，附需求證據才派案，補件重評後兩份快照都在。

**B-E02**
- 重現：S03 派案後開立申訴，推薦得 409 `service_restricted`。申訴經獨立處理結案後重讀原案。
- 實際：同一案立即可再推薦，也沒有顯示是哪一件服務案造成暫停。
- 預期：顯示原服務案，結案後須確認客戶仍有新增需求才恢復。
- 修改：`service.py` 的 `_outreach_exclusion`、`record_support_case_resolved`，`ux_sources.py` 的 `_source_case`、`change_source_case`。
- 回歸：結案後未確認需求仍不可推薦，確認後回到同一案，不另建案。

### UC-11-C

**C-E01 容量不足（已實際執行）**
- 重現：以正式方案規則建立容量上限 1、已承接 1 的親帶方案，`Plan.status` 回 `capacity_insufficient`，讀數附可開始日期。另由 S04 派案並送 `recommend`。
- 實際：CRM 正常派案，推薦成功。回應沒有容量或候補日期，`waitlisted` 結果得 422。
- 預期：顯示可候補日期，容量確認前不可推薦立即開始。
- 修改：`source_policy.py` 的 `SourceInputs` 新增容量讀取，`ux_sources.py` 的 `_evaluate`、`_source_case`、`change_source_case` 使用該結果。讀數由 `UX5-PRICING` 依 `apps/api/src/modules/pricing/plans.py` 的 `VerifiedAvailability` 提供。
- 回歸：額滿候補、來源不明不當成有容量、容量恢復後回同一案，原服務全程不變。
- 限制：方案規則尚未接到 CRM，兩邊是分別執行，只證明缺少連線。

**C-E02 只有費用潛力（已實際執行）**
- 重現：S04 派案後，以 `/activities` 記錄「客戶確認沒有新增服務需求」，再嘗試結案。
- 實際：記錄後仍可推薦。`no_new_service_need`、`no_new_demand`、`fee_potential_only` 都得 422，測試改以 `unsuitable` 結案。結案後跑 S03、S04、S05、S07 與背景作業，沒有新增任何案。
- 預期：以「無新增服務需求」結束本次 S04，原因可追溯。
- 修改：`ux_sources.py` 的 `FAILURES`、`change_source_case`。入選端與 B-E01 共用需求證據。
- 回歸：正確原因可保存，結案後零新機會、零報價。另有合格下期事件時才由 S05 或 S07 獨立建案。

**C-E03**
- 重現：S04 訊號的 `eligible` 設為否，另以未提供持倉資料的會員送原生訊號。
- 實際：前者只顯示 `not_suitable`，後者直接派案且可推薦。兩者都沒有缺少項目或資料用途。
- 預期：分開顯示缺少資料與評估不適合，列出項目及用途，由客戶在 LegendFlow 補充。
- 修改：`source_policy.py` 的 `SourceSignal`、`SourceInputs`，`service.py` 的 `_outreach_exclusion`，`ux_sources.py` 的 `_source_case`。
- 回歸：缺資料時等待並列出項目，客戶提供新版本後重評，業務代填仍被拒。

### UC-11-D

**D-E01**
- 重現：契約約一年後到期，S05 訊號卻寫 20 天後到期。
- 實際：直接派出續約案。更正事件另得 `outside_renewal_window`，已派案維持開啟，也沒有變更原因。
- 預期：與契約不一致時暫停並退契約營運，更正後在原案留下原因。
- 修改：`ux_sources.py` 的 `_evaluate`、`generate_source`，`synthetic_sources.py` 的 `current_service_active`（目前不比對到期日）。
- 回歸：矛盾時零派案，更正後重評，已派案保留更正前後日期與原因。

**D-E02**
- 重現：到期前 40 天以 `declined` 結案，到期前 29 天執行背景掃描。
- 實際：新增無人承辦、未抑制的 `renewal_offer` 待辦。
- 預期：客戶已拒絕本週期，不再產生續約聯絡。
- 修改：`service.py` 的 `sweep_worklists`、`_upsert_work_item`。目前去重鍵只有客戶與清單類型，應納入契約週期及客戶決定。
- 回歸：同週期掃描任意次都無待辦，下一週期或未拒絕的契約仍會產生。

**D-E03**
- 重現：檢查組合後 app 公開的 operationId。
- 實際：`receive_annual_review_due`、`get_annual_review`、`update_annual_review` 都沒有 HTTP 路由，只能由程式呼叫。
- 預期：S14.1 可查看原義務、記錄未回覆並改約。
- 修改：`apps/api/src/modules/service_cases/http.py` 的 `ROUTES` 與公開契約，由 `UX5-SERVICE` 處理。
- 回歸：經 HTTP 完成未回覆及改期，仍為同一案、同一義務，未完成前履約數為零。

### UC-11-E

**E-E01**
- 重現：已有標準服務的會員送出標準方案的 S07 要求。
- 實際：建立 `new_subscription` 並可推薦同一項服務，原權益欄位為空。
- 預期：顯示現有權益與服務入口，轉 UC-14 處理。
- 修改：`ux_sources.py` 的 `_evaluate`、`_source_case`，並由 `SourceInputs` 提供現有權益。
- 回歸：同服務要求零建案，不同服務要求仍可建案，權益到期後重新判斷。

**E-E02**
- 重現：對 S07 案送 `reclassify` 或 `misclassified`，再以 `unsuitable` 結案並查 cohort。
- 實際：前兩者得 422。結案後仍計入該業務的分母，沒有產生服務案。
- 預期：可更正分類並轉服務案，保存更正者及原因，排除於有效分母。
- 修改：`ux_sources.py` 的 `change_source_case`、`source_cohorts`、`_kpi`，並透過 port 或事件交給 M13，不直接改 M13 資料。
- 回歸：更正後原來源仍可查，分母減一且列入錯分率，重播只轉一案。

**E-E03**
- 重現：S07 派案並排定 `call`，再嘗試以撤回同意、`withdrawn` 結案及客服停止聯絡三種方式處理。
- 實際：前兩者得 422。第三種只能停止該客戶的所有業務聯絡，原案仍為 `open`，待辦只是被隱藏，也沒有撤回時間。
- 預期：只結束該請求與待辦，保存撤回時間。
- 修改：`ux_sources.py` 的 `FAILURES`、`change_source_case`、`_source_case`。若由客戶端撤回，另需 M01 `apps/api/src/modules/customer_identity_application/service.py` 的 `_CONSENT_PURPOSES`，由 `UX5-PROFILE` 處理。
- 回歸：撤回後該案與待辦結束，其他合格機會不受影響，重複撤回不改首次時間。

### UC-11-F

**F-E01**
- 重現：同一張續約帳單先後送兩次 `POST /finance/payment-intents`，第一筆尚無結果，再讓兩筆都回報付款成功。
- 實際：兩筆都建立並接受，帳單應收 24,000、已收 48,000，沒有對帳項目。
- 預期：原交易未查明前拒絕第二筆，並指出原付款。
- 修改：`apps/api/src/modules/finance_control/service.py` 的 `create_payment_intent`、`receive_payment_webhook`。
- 回歸：未知時零新付款，確認失敗後才可依授權恢復，已收足的帳單再收到付款須進對帳。

**F-E02**
- 重現：續約帳單的付款回報失敗。
- 實際：事件固定寫 `retry_allowed: true`，CRM 待辦為 `complete_documents`，原因只有 `payment_not_authorized`。
- 預期：顯示政策待核定，不暗示可重扣或有寬限。
- 修改：`apps/api/src/modules/finance_control/service.py` 的 `receive_payment_webhook`、crm `service.py` 的 `record_payment_failed`。
- 回歸：無核定政策時不允許重扣且權益日期不變，核定後只適用生效後的事件。

**F-E04**
- 重現：以契約到期日送 `POST /contracts/{contract_id}/termination`。
- 實際：契約立即 `terminated`，權益立即 `revoked`。契約回應與公開路由都沒有自動續訂設定。
- 預期：取消下期續訂，服務保留至到期日。
- 修改：`apps/api/src/modules/contracts_entitlements/service.py` 的 `terminate_contract`，另需取消自動續訂的命令。兩處建立服務列時 `auto_renew` 都固定為否。
- 回歸：登記不續約後權益到期前有效、到期後停止，重複登記不改變結果，立即終止仍可使用。

## 執行結果

| 項目 | 值 |
|---|---|
| 開工基準 | `origin/dev` = `5859b66cba19fe01fd56313c9fc6e4ea6b935924` |
| 實跑提交 | `0fe98c8ed090fa89f0d7fda04e8b879a8842a472` |
| 測試檔 blob | `99c27c56de4eee93a62515229639a4a8df4e3c73` |
| 候選 SHA | 本文隨候選提交，完整 SHA 以 PR head 及交接的 `CANDIDATE_SHA` 為準 |
| 環境 | Python 3.12.3，已安裝 `requirements-dev.txt` 與 `apps/api` |

實跑提交之後只新增本文。在候選上執行以下命令可核對，輸出應只有本文一個檔案：

```bash
git diff --name-only 0fe98c8ed090fa89f0d7fda04e8b879a8842a472 HEAD
```

從 repo 根目錄重跑：

```bash
export PYTHONPATH=.:apps/api/src
for suite in tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py qa/test_ux_v4_crm.py qa/test_ux_v4_service.py \
  tests/modules/crm tests/modules/service_cases/test_ux5_annual_review.py tests/modules/pricing/test_ux5_plan_versions.py; do
  python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$suite"; echo "exit=$?"
done
```

| 範圍 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| 本卡診斷 | 18 | 0 | 0 | 0 |
| `qa/test_ux_v4_crm.py` | 7 | 0 | 0 | 0 |
| `qa/test_ux_v4_service.py` | 5 | 0 | 0 | 0 |
| `tests/modules/crm` | 77 | 0 | 0 | 0 |
| M13 年度回顧 | 14 | 0 | 0 | 0 |
| 方案版本規則 | 105 | 0 | 0 | 0 |

本卡 18 個測試中，2 個是符合設計，**16 個是缺口重現**。這 18 個測試與 18 項例外不是一對一：A-E01 有兩個，F-E03 只引用既有測試。

`.github/workflows/ci.yml` 沒有執行 `tests/diagnostics`，CI 綠燈不能證明本卡結果，須由 reviewer 在同一候選重跑上列命令。

## 模擬範圍與未驗項目

- 命令經組合後的 FastAPI app 與行程內 `TestClient` 送出，會員由合成 onboarding 建立有效契約。部分結果直接讀取記憶體 repository 核對。
- 替換的只有上游訊號內容、M10 時鐘與外部供應者。篩選、去重、指派、掃描及結案都執行產品碼。
- 系統沒有續約扣款命令，F-E01、F-E02 以財務作業員手開的下一期帳單代替。
- 未驗瀏覽器畫面、PostgreSQL、並行、跨程序重啟、真實金流與 LegendFlow。畫面修改位置依原始碼判讀。
- 沒有嘗試修正產品，因此各項回歸條件都尚未執行。
