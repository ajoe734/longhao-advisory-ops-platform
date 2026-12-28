# UX5-OPPORTUNITY 差異表與驗收對照

UC-11-A 至 F 與 S11.1 至 S11.3 的 CRM 部分已補齊。付款、續訂控制和會員自行撤回仍有跨模組缺口，見[例外對照](../../diagnostics/ux5-opportunity-subflow-exceptions.md)。候選 SHA、命令與實跑結果記在 PR。

「原判定」是修改前對照 UX4-CRM 的結果。已符合的功能沒有重寫。測試簡稱：

- **QA**：`qa/test_ux_v5_opportunity.py`，經組合後的 HTTP 入口
- **流程**：`tests/modules/crm/test_ux5_opportunity_flows.py`，M10 命令層
- **畫面**：`apps/admin/tests/source-opportunity.test.mjs`，建置後的 App 接行程內正式 API，由 `test_ux5_opportunity_screens.py` 執行
- **例外**：`tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py`

## 子流程步驟

| 流程與步驟 | 原判定 | 本卡差異 | 測試 |
|---|---|---|---|
| A1 來源事件去重 | 已符合 | — | QA `test_a_n01` |
| A2 檢查聯絡方式與用途 | 需修改 | 手動建案也須有聯絡依據 | 例外 `test_ok_a_e01_*` |
| A3 查看排除與疑似重複 | 需修改 | 逐條顯示條件、負責人與原案連結 | 畫面 S11.1 第 1 項 |
| A4 同目的補上來源證據 | 缺 | 第二來源接回原案，原案進一版並發布一次 | QA `test_a_n01`、流程 `test_a_e02_*` |
| A5 確認需要與下一步 | 需修改 | 留資須有客戶原話或已記錄的需求才能評估與報價，沒有需求以 `no_new_service_need` 結案 | QA `test_a_n01`、`test_a_step5_*` |
| B1 套用 S03 必要條件 | 需修改 | 增加具體需求、既有權益、必要資料與容量 | QA `test_b_n01` |
| B2 顯示入選與排除 | 缺 | 次數不能代替提問，得 `demand_confirmation_required` | 例外 `test_ok_b_e01_*` |
| B3 先確認原服務能否解決 | 缺 | 已含權益者交客服，派案後才取得權益也不能評估或報價。未結申訴暫停銷售 | 例外 `test_ok_b_e02_*`、`test_ok_e_e01_*`、QA `test_s11_2_a_right_gained_*` |
| B4 確認增加互動的內容 | 需修改 | 客戶確認需求後才能送評估，目標服務再評估有效後才能報價 | QA `test_b_n01`、畫面 S11.2 第 1 項 |
| B5 準備標準服務報價 | 已符合 | 固定方案沿用，原契約不變 | QA `test_b_n01` |
| C1 既有服務與需求 | 需修改 | 同 B1，目標為親帶 | QA `test_c_n01` |
| C2 查看需求與待承接量 | 缺 | 獲利資料未核准用於篩選。顯示容量 | 流程 `test_a_field_without_approved_use_*`、例外 `test_ok_c_e01_*` |
| C3 確認服務範圍 | 需修改 | 記錄客戶實際表達的需求 | QA `test_c_n01` |
| C4 再評估與資料可得性 | 缺 | 列出缺少項目與用途，持倉未提供就顯示未提供。目標服務未再評估不能報價 | QA `test_c_n01`、例外 `test_ok_c_e03_*` |
| C5 有容量才報價 | 缺 | 額滿或讀數不明不能報價，可候補 | 例外 `test_ok_c_e01_*`、畫面 S11.2 第 2 項 |
| D1 需人工才產生 S05 | 需修改 | 核對正式到期日，自動續訂不派案。已續新約、明確終止或同週期有案不重建，事件接回原案 | 例外 `test_ok_d_e01_*`、`test_ok_d_e02_*`、QA `test_d_step1_*` |
| D2 S06 只建履約義務 | 已符合 | UX5-OPPORTUNITY-DEV-2 已完成 | QA `test_d_n01` |
| D3 同客戶查看兩條工作 | 需修改 | 機會頁顯示同客戶服務案 | 畫面 S11.2 第 2 項 |
| D4 完成回顧 | 缺 | SERVICE 已公開讀寫，未回覆可改約，真正完成另記履約 | 例外 `test_ok_d_e03_*`、年度 `test_original_schedule` |
| D5 續約提案或原價保留 | 已符合 | 拒絕續約不影響回顧與契約 | QA `test_d_n01` |
| E1 保存請求並辨識目的 | 已符合 | S07 事件本身就是客戶對該服務的要求，視為需求已確認（見下方 F5） | v4 QA `test_source_scopes_*` |
| E2 只依本次要求聯絡 | 需修改 | S07 的依據只適用同一服務 | 流程 `test_a_e01_attendance_*` |
| E3 查同目的未結商機 | 需修改 | 多通路訊息接回原案 | QA `test_e_n01` |
| E4 釐清需求與可承接服務 | 需修改 | 已持有同一服務者交客服。會員要求的服務須先有有效評估才能報價 | 例外 `test_ok_e_e01_*`、QA `test_e_step4_*` |
| E5 報價或結束查詢 | 需修改 | 可記答覆、撤回時間與分類更正 | QA `test_e_n01`、例外 `test_ok_e_e02_*`、`test_ok_e_e03_*` |
| F1 辨識正常自助續約 | 缺 | 得 `automatic_renewal`，零機會、零待辦 | QA `test_f_n01` |
| F2 異常連到原契約與付款 | 缺 | 固定事件依目前付款、後繼契約、終止登記與期初權益重評，結果相同不增歷程。終止生效時間不晚於本期末，登記及執行後皆保留 non_renewal_registered，交契約營運，原案停止提案。同服務後繼契約須未登記終止，或終止生效時間晚於本期 valid_until，才算接續。若在期末前或恰於期末終止，自登記起即排除，執行後亦同，繼續找其他有效後繼契約。已接續或已開通續期權益，後來終止、撤權或到期仍為 already_renewed。自動續訂跨期無付款且未接續，不論有無帳單及聯絡同意，均交契約營運並顯示沒有續約付款。人工自然到期不套用。未決先交財會。指定續期收據或同張帳單收足才算付清，保留成功編號。未收足交財會，有失敗優先保留失敗原筆，否則保留部分收款原筆。人工已付未續或期初已付未開通交契約營運查原同步案，自動已付在期初前正常。續期完成為已續。重複收款防護屬 `UX5-LEDGER` | QA `test_m1_*`、`test_l1_*`、`test_l2_*`、`test_l_control_*`、`test_k_*`、`test_g3_*`、`test_j1_*`、`test_j2_*`、`test_h1_*`、`test_h2_*`、`test_f_n01`、例外 `test_gap_f_e01_*` |
| F3 排除付款或交付障礙 | 需修改 | 待辦改為查原付款，標明政策待核定 | 流程 `test_f_e02_*` |
| F4 分清障礙與不續約意向 | 缺 | 未付款且符合條件時，明示不滿或取消才可建留存機會。已付款則交客服處理原問題，不能再銷售 | 流程 `test_f_only_a_renewal_*` |
| F5 可履行固定方案 | 已符合 | — | v4 QA `test_verified_conversion_*` |
| F6 判斷業務介入歸因 | 已符合 | — | `test_crm_uat.py`、ownership_pool `test_f_e05_*` |

## 畫面專屬狀態

| 畫面 | 狀態 | 原判定 | 畫面測試 |
|---|---|---|---|
| S11.1 | 正常 | 需修改 | 預覽不寫入、分派一次、抽屜關閉後焦點與篩選不變 |
| S11.1 | 無候選 | 需修改 | S03 沒有符合者時顯示資料時點 |
| S11.1 | 資料載入失敗 | 缺 | 候選數顯示「不可計算」，恢復後重新載入 |
| S11.1 | 規則尚未核定 | 缺 | 試算名單可讀，分派停用 |
| S11.1 | 聯絡限制 | 需修改 | 停止聯絡的客戶列在排除原因 |
| S11.2 | 待聯絡 | 缺 | 顯示要確認的提問，評估與報價停用 |
| S11.2 | 等客戶回覆 | 缺 | 暫緩須有約定時間，並顯示停留原因 |
| S11.2 | 原服務問題未解 | 需修改 | 連到原服務案，結案後仍須再次確認需求 |
| S11.2 | 不適合／拒絕 | 需修改 | 二次確認後結束，原服務仍有效。舊提問不能重開，新要求建新週期並顯示原案、結束原因與連結 |
| S11.2 | 多人同時更新 | 缺 | 412 後比較差異，草稿保留 |
| S11.3 | 草案 | 需修改 | 可修改與試算，零分派 |
| S11.3 | 資料用途不符 | 缺 | 列出欄位與原因，移除後可試算 |
| S11.3 | 抽樣不合格 | 缺 | 列出誤判客戶與原因，修訂後重新送審 |
| S11.3 | 核准生效 | 需修改 | 第二位主管核准，歷史結果連到 S12.3 原版本 |

結果未知時沿用原操作編號查詢，離開頁面後仍保留，伺服器只有一筆紀錄。權限不足、他人案件與行銷角色都有負例。

## 6d95ac0e 審查中斷時的發現

Claude 的執行 `claude-20261225T111043Z-12f804d6` 在 2026-12-25 11:30 因 dev 衝突被中止，沒有裁決。紀錄留有探測檔與輸出，已在正式命令層重現。R1 至 R5 是缺陷。R6 當時還在查依據，核對後確認也是缺陷。

| 編號 | `6d95ac0e` 的行為 | 修正後 | 規格 | 回歸測試 |
|---|---|---|---|---|
| R1 | 第 1 版參數未核定。第 2 版核准後，第 1 版期間的事件仍依第 1 版派案 | 零機會，預覽顯示相同。原因代碼後來改為 `rule_version_undecided`，見下方 N2 | 未核定不啟用自動派案 | 流程 `test_an_event_of_an_undecided_version_*` |
| R2 | 到期日與契約矛盾，又缺聯絡同意或有未結申訴時，錯誤日期被寫成原案的更正 | 契約確認的日期才寫入更正，矛盾交契約營運 | D-E01 | 流程 `test_d_e01_a_date_the_contract_does_not_confirm_*` |
| R3 | 續約付款未知，又缺聯絡同意時，交給行銷且不再重評 | 先交財會查原付款，查明後以同一事件重評 | F-E01、UC-11-F 步驟 2 | 流程 `test_f_e01_finance_gets_*`、QA `test_f_e01_*` |
| R4 | S07 要求親帶，投資屬性評估缺少、過期或不通過，仍可報價 | 照常承接，報價得 409 `data_required` 或 `not_suitable` | S11.2 提出固定報價、UC-11-E 步驟 4 | 流程 `test_e_step4_*`、QA `test_e_step4_*` |
| R5 | 聯絡通路傳入陣列時程式出錯 | 得 422，零寫入。更正分類與抽樣編號一併修正 | 錯誤輸入須可更正 | 流程 `test_a_value_of_the_wrong_type_*`、QA `test_a_contact_channel_*` |
| R6 | 目標服務沒有再評估，仍可對會員報價 | 得 409 `target_assessment_required`。再評估不擋派案，原權益不變 | UC-11-B、UC-11-C 交接、S11.2 可推薦服務狀態 | 流程 `test_a_member_is_assessed_*`、QA `test_b_n01`、`test_c_n01`、畫面 S11.2 第 1 項 |

首次訂購沒有既有評估，仍在自己的申辦中完成評估，不受 R4 與 R6 限制。S06 只建立履約義務，不套用 R1 的派案限制。

R6 讀取會員最近一次評估是否涵蓋目標服務。只重評單一服務會蓋掉先前否決的問題屬於 UX5-MATCH，本卡沒有修改。

因 R6 增加前置步驟的既有測試有四項，斷言沒有放寬：v4 `test_failed_upgrade_*`（多驗證未評估得 409）、v4 `test_revoked_consent_*`、例外 `test_ok_b_e02_*` 與 `test_ok_c_e01_*`。再評估會讓 M02 重驗原權益，更新版本、更新時間與 `last_decision_id`。共用的 `reassess` 驗證權益其他欄位完全不變，其後仍逐欄比對原契約與權益。本卡自己的 QA `test_b_n01` 另把開案時的報價阻擋由一項改為兩項。

## 206f42d1 退修

F1 至 F5 都先在 `206f42d1` 重現再修正。審查探測 `/tmp/rev206/test_http_probe.py` 在舊版有 4 項失敗，即 F1 至 F4。

| 編號 | `206f42d1` 的行為 | 修正後 | 修改位置 | 回歸測試 |
|---|---|---|---|---|
| F1 | 續約結案後，同週期的新事件再派一案。M02 已有新約仍派案 | 零新機會，事件接回原案。得 `renewal_period_closed` 或 `already_renewed` | `ux_sources.py` `_renewal_ended`、`service.py` `_renewal_case`（派案與待辦掃描共用）、`synthetic_sources.py` `renewal` | QA `test_d_step1_*`、流程 `test_d_step1_*` |
| F2 | 拒絕後以同一提問重開 | 得 `need_already_answered` 並接回原案，冷卻期過後也不改變 | `ux_sources.py` `_finished_target`、`_answered_by` | QA `test_b_e03_*`、流程 `test_b_e03_*` |
| F3 | 新週期沒有原案編號 | 決策與機會回應都有 `prior_opportunity`：原案編號、來源、承辦、結束原因與時間。S11.1 說明抽屜與 S11.2 顯示並可開啟 | `api/build_contracts.py` `CrmPriorOpportunity`、`ScreeningDrawer.tsx` `PriorCase`、提案 SQL `prior_opportunity_id` | QA `test_b_e03_*`、流程 `test_s11_2_a_new_request_*`、畫面「names the refused one」 |
| F4 | 已取得目標權益仍可送評估 | 409 `already_entitled`、零寫入、按鈕停用。S05 除外 | `ux_sources.py` `_step_blockers` | QA `test_s11_2_a_right_gained_*`、流程同名、畫面「already has the service」 |
| F5 | S01 未確認需求即可報價 | 409 `need_confirmation_required`。客戶原話或已記錄的需求才算確認 | `source_policy.py` `REQUEST_SOURCES`、`ux_sources.py` `_need_confirmed` | QA `test_a_step5_*`、流程 `test_a_step5_*`、畫面「quotes a lead」 |

**S05 同週期的判定**

「同週期」是同一契約、同一服務、同一到期日。原到期日還沒過時，日期不同視為更正，不是下一期。

| 本期已有結果後收到的事件 | 處理 |
|---|---|
| 一般續約事件，或拒絕前說過的話 | 接回原案，不需處理 |
| 新的不滿或取消要求 | 接回原案並交客服，得 `renewal_closed_service_issue`，零新機會。續約問題已有結果，後續是履約或依契約取消 |
| 客戶在拒絕後主動提問或要求續約 | 建新週期並連原案，依據是 S11.2「若日後客戶新要求」。已成交或已續新約者不適用 |
| 原案已更正分類 | 本期視為尚無結果，可再派案並連原案。已轉服務案的同一段不滿不會再當成新的留存意向 |
| M02 有接續同一服務的已承接契約 | 得 `already_renewed`。只升級到其他服務的契約不算續約。未結的 S05 案也不能再評估或報價 |
| 本期客戶終止已生效 | 得 `non_renewal_registered`，零新機會。自動續訂未扣款且未接續、無本期終止才得 `prior_service_inactive`。 |
| 同客戶、同服務另有未結機會 | 優先接到未結的案，得 `duplicate_open_opportunity`，讓目前承辦看得到。原案仍列在 `prior_opportunity` |

**S01 至 S04、S07 的新需求判定**

以客戶表達的時間為準：有提問看提問時間，沒有提問看事件時間。同一提問編號即使換了時間，仍是舊提問。撤回以客戶撤回時間為準。更正為服務問題的案件，同一提問不再派案。因來源資料錯誤而更正的案件沒有回答過客戶，同一提問可重派。

**S07 維持開案即確認需求的依據**

UC-11-E 的入口條件是「收到客戶主動詢問服務／費用／升級」，步驟 1 在 S14.2 先辨識目的，帳務與投資問題不會成為 S07。會員仍須通過 F4 與 R4、R6 才能報價。S01 只有聯絡方式，所以不適用。

**不阻擋事項**

| 編號 | 處理 |
|---|---|
| N1 | 到期日更正事件重評後仍留在原案，來源維持 2 筆，案件版本不重複增加。流程 `test_d_e01_a_corrected_event_stays_*` |
| N2 | 未核定舊版期間的事件改為終態 `rule_version_undecided`，不再標示等待業務主管。出口是客戶的下一個事件，由核准版本判定。S05 沒有機會時，續約待辦掃描仍會提醒。欄位用途未核准的事件仍會等待，因為用途之後可以核准 |
| N3 | 承辦不能更正自己的案件，即使兼任業務主管也得 403，與提案 SQL 一致。流程 `test_e_e02_a_supervisor_who_owns_*` |

已結束的案件接回事件時，只有來源清單增加。狀態、版本與已發布事件都不變。原案由其他業務承辦時，只顯示編號、原因與時間，開啟仍依原案權限。

## 既有測試的斷言變更

### 本輪（206f42d1 之後）

| 測試 | 舊斷言 | 新斷言 | 規格依據 |
|---|---|---|---|
| 流程 `test_cooldown_holds_*` | 拒絕後以舊提問在冷卻期過後重派 | 冷卻期改由另一服務的聯絡觸發。拒絕後的舊提問由 `test_b_e03_what_was_said_*` 驗證永不重派 | B-E03 |
| 例外 `test_ok_b_e03_*` | 同一提問視為新需求 | 同一提問零新機會並接回原案，新提問才派案且帶原案 | B-E03、S11.2 |
| 流程 `test_an_event_of_an_undecided_version_*` | 等待業務主管 | 終態，並驗證下一個事件可派案 | N2 |
| v4 `test_verified_conversion_*`、QA `test_the_offer_stays_*`、歸因 `source_deal`、`test_b_e01`、`test_b_e02`、analytics `_build_s01_six_outcome_cohort` | S01 開案後直接推薦 | 先記錄客戶需求才推薦，其後斷言不變。v4、歸因與 analytics 另驗證未記錄時得 409 | A5、S11.2 |


多出的 `crm.opportunity_changed` 來自 UC-11-A 第 4 步與 A-E02：S02 事件接回 S01 原案，原案由第 1 版進到第 2 版。事件已登錄在 `events/registry.json`，每個機會的每一版恰好發布一次。

### `qa/test_ux_v4_crm.py`

| 測試 | 舊斷言 | 新斷言 | 規格依據 |
|---|---|---|---|
| `test_source_scopes_consent_and_duplicate_fair_assignment` | 機會異動事件數等於機會數 9 | 9 個機會的第 1 版各一筆，另只有被接回的原案多第 2 版一筆，並核對連結 | UC-11-A 步驟 4、A-E02 |
| `test_public_api_restart_preserves_source_history_and_rejects_duplicate_replay` | 試算後直接核准 | 試算、抽樣送覆核、異人核准。重啟後的比對不變 | S11.3 送規則覆核 |
| `test_rule_simulation_independent_approval_and_historic_cohorts` | 試算後由另一主管核准 | 未抽樣得 409 `sample_review_required`，送審後自審得 403、舊版本得 412，最後由另一主管核准。原有負例全部保留 | S11.3 抽樣正確性、核定與生效 |
| `test_failed_upgrade_preserves_original_contract_and_entitlement` | 開案後直接推薦 | 未確認需求得 409 `need_confirmation_required`，確認後才推薦。其後斷言不變 | UC-11-B 步驟 4、S11.2 提出固定報價 |
| `test_revoked_consent_blocks_outreach_on_existing_assignment` | 開案後即可推薦，撤回後得 409 | 先顯示缺少需求確認，確認後可推薦，撤回後得 409 且只剩結案 | UC-11-B 步驟 4 |

### `tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py`

| 測試 | 舊斷言 | 新斷言 | 規格依據 |
|---|---|---|---|
| `test_b_n01` | 暫緩不帶日期即成功，待辦只有一筆 | 缺日期得 422 且零寫入，帶約定日才成功。待辦為原追蹤與約定日兩筆，核對到期時間與承辦 | S11.2 下一步與約定時間 |
| `test_e_e01`、`test_e_e03` 共用的 `enact` | 試算後直接核准 | 未抽樣核准得 409，送審後自審得 403，異人核准才生效。版本比較與已派案件的斷言不變 | S11.3 送規則覆核 |
| `test_e_e02` | 試算後退回，退回版與命令回應相同 | 送審後附原因退回，自退得 403，退回後不可核准。頁面另有 `first_batch_at`，退回版必為空 | S11.3 核准生效「首個生效批次」 |

### `tests/modules/analytics/test_ux5_analytics_subflow_behavior.py`

這個檔案由 #548 合入，前置步驟仍走舊流程，在 `52a4f51e` 有 6 項失敗。原因全在前置步驟，不是產品缺陷。修正提交是 `47d3a76e`。

| 測試 | 舊流程的結果 | 前置步驟的修改 | 規格依據 |
|---|---|---|---|
| `test_n01_step1_full_population_*`、`test_gap_g6_n01_step1_each_*`、`test_gap_g7_*`，共用 `_build_s01_six_outcome_cohort` | 已接觸未帶時間與通路，得 422 | 先確認缺少時間與通路得 422 `contacted_at`，再帶實際時間與通路記錄 | S11.2 聯絡時間與通路 |
| `test_gap_g5_*` 的 `source`、`service`、`rule_version` | S01 第 2 版試算後直接核准，得 409 | 先確認未抽樣得 409 `sample_review_required`，抽樣送覆核後由另一主管核准，並補上觀察窗口與冷卻期 | S11.3 送規則覆核 |

指標數值、分母、權限與來源斷言都沒有改。step1 的 7 個案例在 dev 原版與本分支各跑一次，通過與缺口的分類相同，`SpecGap` 列出的數值也相同。唯一差異是規則修訂號由 `S01@2.3` 變成 `S01@2.4`，因為多了送覆核這一步。其餘 20 個案例沒有改動，21 個 strict xfail 全部保留。

其他負例：`test_contact_results_carry_their_own_facts`（缺時間或通路）、`test_rule_needs_a_trial_a_passed_sample_and_another_supervisor`（未抽樣即核准）。

共用的合成參數 `WINDOWS` 只供測試。缺少任一值時不能核准，也不能分派。

診斷檔的新舊斷言逐項列在[例外對照](../../diagnostics/ux5-opportunity-subflow-exceptions.md)。

## 待核定與未驗項目

- 需求次數、觀察窗口、冷卻期、成熟期、可接受的誤判比例都維持 TBD。合成設定標明不是公司政策，未核定的版本只能試算。
- M18 續約率只把 `duplicate_open_opportunity` 認作重播。同週期結案後再收到事件時，該權益仍顯示「判定衝突，無法比較」，與 `206f42d1` 相同。決策現在直接帶原案編號，M18 可據此合併，修改位置是 `apps/api/src/modules/analytics/module_facts.py` 的 `_renewal_replay`，不在本卡範圍。
- 固定報價送出後的 S13.2 工作頁由 `UX5-PRICING` 接續，本卡只記錄已提出。
- 畫面測試在 jsdom 執行，沒有版面。1440×900 的 Chromium 與 Edge 畫面須由 Windows 驗收環境補跑。
- 持久化仍為提案 SQL。單使用者 PostgreSQL 的套用與限制驗證見末節。
- `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 待合併後以合併版取證。

## PR #567 交接後的核對

Codex2 在隔離分支合併 dev `63967ad1e6b3ffa1c912bcd569de1517384bf50f` 和 Claude2 原稿 `ff325063b730c2349d9a7e95f6314bf5075155fd`，合併點為 `0cd19abfa6836cc591b6c36a45df730e7887e77f`。變更清單以 `git diff --name-status 63967ad1...HEAD` 查詢。上方保留 Claude 對 `206f42d1` 的 F1–F5、N1–N3 觸發情境、修正位置及對應案例。

| 觸發情境 | 原件與修改 | 重現及回歸 |
|---|---|---|
| UC-11-D/F 同約自助續期已付，仍列首期銷售工作 | SUBSCRIPTION §11.6。M10 `SyntheticSourceInputs.renewal` 按 M02 服務前期、同約、同服務及日期銜接查 `payments.period_ref`。原約 ID 也是此續期的接續契約 ID。未付修約不能當已付，也不代表授權自動續訂。 | 在 0cd19abf 加入 `test_ux5_paid_renewal.py`，支付下一期後 GET 仍回 open，退出 1。c5b9d6cd 連同流程測試 100 passed，退出 0。新期不會被自己的付款誤判為已有下期。 |
| 延遲掃描重複計入已完成提醒 | `CrmService.sweep_worklists` 按原到期週期找既有待辦。逾期不新建，完成後不再增加版本或更新數。 | 71f3011d 加入 `test_d_step1_late_payment_closes_the_reminder_only_once`，第二次 updated 為 1，應為 0。dc113f16 重跑通過。 |
| F-E04、歸屬 C-E03/F-E01 及 QA D1 的終止通知 | SUBSCRIPTION §10.6、§10.9、§10.11。dev 未含該 helper，從 ac262487 取回 `tests/modules/contracts_entitlements/termination.py` 原件到本卡 `tests/modules/crm/termination.py`，blob `13952a40b46308f0030ba5313bf70d39838bc014`。原件綁本人、契約、用途、時間、原因與退款旗標。 | 原 F-E04 預期登記即撤權，與 dev 的排程終止矛盾。見例外表的三個時間點。排程前讀取缺口及逐期授權操作仍待 M02。dev 僅檢查附件存在，本輪未驗未合併的 M02 內容驗證。 |
| S11.1 行銷角色頁面尚在取資料即關閉測試程序 | `source-opportunity.test.mjs` 等可核對的空清單訊息與已排入的請求完成，保留所有權限斷言。 | 0cd19abf 首輪 Node 11 passed、1 failed，角色隔離案例出現 ERR_STREAM_WRITE_AFTER_END。 |

### 重跑方式

從 repo 根目錄執行。QA 與 ownership_pool 各自執行，避免後者的無限定名稱 `from conftest import` 誤載 QA fixtures。兩者合跑曾在收集時退出 2，不計產品結果。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q --tb=short tests/modules/{crm,ownership_pool,analytics}
python3 -m pytest -q --tb=short qa/test_ux_v4_crm.py qa/test_ux_v5_opportunity.py tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py
python3 -m pytest -q --tb=short tests/modules/crm -k 'not test_opportunity_screens'
node --test apps/admin/tests/source-opportunity.test.mjs
python3 -m pytest -q --tb=short tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py -k 'gap_f_e04 or c_e03_refund or f_e01_an_active'
python3 -m pytest -q --tb=short qa/test_ux_v5_opportunity.py -k terminated_contract
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_contracts.py
python3 -c "from pglast import parse_sql; print(len(parse_sql(open('database/proposals/ux-v5/opportunity/source-case-facts.sql').read())))"
```

- dc113f1645164ee181614930a4afaf605ca6a90a 的 CRM 非畫面 178 passed、1 deselected，立即終止 QA 1 passed、18 deselected。終止通知三項在 de0aca96 的測試內容上 3 passed、38 deselected。各退出 0。
- 合併時只在 OpenAPI 與 schema-index 出現衝突。從合併後的 `api/build_contracts.py` 重新產生，兩父提交 schema 名稱與 operation ID 的聯集均無遺失。parity 與 validate 各退出 0，共 536 schemas、281 operations、74 events，正例 513、負例 533。pglast 解析 15 個敘述，退出 0。未套用 migration。

### Codex2 交審前結果

產品與測試最後修改於 `dc113f1645164ee181614930a4afaf605ca6a90a`。其後的 `af44819fddc07941eead4f36080ed0bc0698350d` 與交審提交只更新本文件。完整候選 SHA 見 PR 與任務交接。

| 核對範圍 | 執行版本與結果 |
|---|---|
| S11.1–S11.3 正式 App 與行程內 API | 上列 Node 命令在 71f3011db5807cea3543d27cf1246e828076a420 啟動，12 passed，0 failed，0 skipped。後續 dc113f16 改動限於待辦掃描與其回歸。沒有瀏覽器版面證據。 |
| v4 CRM、v5 機會及例外 | 上列 QA 合跑初次 44 passed、1 failed，F-E04 在排程前實際為 effective。依 SUBSCRIPTION 分開驗證登記、截止與排程後，af44819f 重跑 45 passed，0 failed，0 skipped。含五個 test_gap 案例，僅證明 D-E03、E-E03、F-E01、F-E02、F-E04 的跨模組缺口仍在，見[例外表](../../diagnostics/ux5-opportunity-subflow-exceptions.md)。 |
| 歸屬與分析 | 三模組合跑自 0cd19abf 期間啟動，紀錄中止於 65%，沒有退出碼，不計通過。af44819f 另跑下列受影響兩檔，退出 0，28 passed、21 xfailed、0 failed、0 skipped。分析的嚴格預期失敗仍待處理。 |
| 契約與 SQL | af44819f 重跑上述 parity、validate、pglast 均退出 0，數量與上列相同。git diff --check origin/dev...HEAD 退出 0。未執行提案 SQL。 |

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py tests/modules/analytics/test_ux5_analytics_subflow_behavior.py
```

本 VM 禁止啟動預覽與瀏覽器測試服務。1440×900 繁中畫面、正式資料庫行為、同版 CI 及合併後兩項驗收均未在本機認定通過。

## PR #619 退修 G1–G3（Claude 審查 402a370c）

舊候選 `402a370c7debd48a35bab03221cf2400bd7ccb8c`，與 dev 的共同基點 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`。本輪初驗版 `093d302f58050c3ac27d865431462303a4202659`，相容性修正後的程式版 `85e7ddb5eeb00b1a08fa7e0568450559e1feeb2a`。沿用上面的 UC-11-A 至 F 與 S11.1–S11.3 差異表。本輪只調整 M10 判斷、合成來源與回歸，沒有變更 API、事件、權限或 migration。

| 觸發與驗收 | 正式路徑與修正邊界 | 修正前 → 修正後 | 命令與限制 |
|---|---|---|---|
| G1，已聯絡 S01 再收 S02、S04 開案後容量額滿 | `apps/api/src/modules/crm/ux_sources.py` 的 `_evaluate` 先檢查用途、授權、聯絡限制與有效需求，再將同目的未結案優先於新案資料、容量及冷卻檢查。保留各項檢查結果。 | 兩案原先都沒有連結，退出 1。c19a1531 兩案通過，退出 0。S11.2 原案列兩筆來源，承辦可見合格事件，缺同意的事件仍不可見。 | 下方 QA 選 `-k g1`。S01/S02 用內建事件並另送無授權事件，S04 以合成容量讀值模擬額滿。 |
| G2，首期付款失敗重試及次期未有新付款 | `apps/api/src/modules/crm/synthetic_sources.py` 的 `renewal` 以 M02 前後期及 M14 InvoiceLine 的服務、期初、客戶、契約匹配。容許修約前用原服務編號請款。 | dc675486 人工與自動皆誤報 payment_obstacle，第二期誤報 settled，3 failed 退出 1。a5ee35e1 三案通過，退出 0。下期未知及失敗仍交財會，保留原付款 ID。 | 下方選 `-k 'g2 or paid_extension'`。自動旗標由合成 M02 設置。第二期另見 `tests/modules/crm/test_ux5_paid_renewal.py`。 |
| G3，S05 提案與會談後同約續期 | 同檔 `signals`、`offer`、`_continues`、`conversion_progress`。簽約種子版 offer-2026.11 依 M02 guard_renewal 只能原條件續期，為標準及親帶設專用合成續期方案，保留固定版本、價格、幣別、數量與週期核對。續期以直接後繼服務建立時間、起日及實際啟用權益綁定的付款判定。 | aafe9ae8 新期權益已 active 且對應同筆付款，主管仍得 409 source_conversion_not_effective，退出 1。e78b52e9 主管核准且 state=approved，退出 0。保留 service.py 的事前雙向證據及主管審查。 | 下方 QA 選 `-k g3`。同步 M02、M10、M14 及訂閱時鐘，合成上游 clearance 有效至次期開始後 30 天。真實 HTTP 路由用行程內 TestClient，未接外部供應商。 |

**拒絕結案的非阻擋判定**　維持現行聯絡證據口徑。S01 只記 declined 結案時，`_answered_by` 排除已處理的舊事件，`_cooling_down` 只讀實際活動與聯絡時間。因此翌日新 S02 若有適用授權且無其他限制，仍可能派案。有記聯絡則依版本化冷卻天數抑制推送。拒絕本次方案、撤回聯絡同意及停止行銷是不同紀錄。未獲核定前不從結案時間推定聯絡時間，也不把此口徑視為正式政策。

以下命令從 repo 根目錄執行，以同一批測試重放舊版 M10，保留原工作樹。QA 檔為 `qa/test_ux_v5_opportunity.py`。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
old=$(mktemp -d)
git archive 402a370c apps/api/src/modules/crm | tar -x -C "$old"
export OLD_CRM="$old/apps/api/src/modules/crm"
python3 -c 'import os,modules.crm,pytest; modules.crm.__path__=[os.environ["OLD_CRM"]]; raise SystemExit(pytest.main(["-q","--tb=short","qa/test_ux_v5_opportunity.py","tests/modules/crm/test_ux5_paid_renewal.py","-k","g1 or g2 or g3 or paid_extension"]))'
python3 -m pytest -q --tb=short qa/test_ux_v5_opportunity.py tests/modules/crm/test_ux5_paid_renewal.py -k 'g1 or g2 or g3 or paid_extension'
```

### 本輪實測結果與未解項

沿用前節「重跑方式」環境及命令。下列舊版重放僅替換 M10 套件，測試檔及其他模組相同。

| 項目 | 版本與結果 | 證據限制 |
|---|---|---|
| G1–G3 同組重放 | 402a370c 退出 1，6 failed、1 passed（無介入拒絕）。85e7ddb5 加跑 v4 相容性共 8 passed，退出 0，命令見下。 | 兩項 G1、兩項簽約重試、第二期與有介入成交均由失敗轉通過。 |
| QA v4、v5 及例外 | 初驗 093d302f 合跑退出 1，50 passed、1 failed。v4:444 收到 standard-renewal。85e7ddb5 改用含版本的內部查詢鍵，提案重查同一來源鍵，對外保留 standard。該案重跑通過，另跑 D、F 相關 8 passed，退出 0。 | 未在 85e7ddb5 重跑全部 51 案。前列五項 test_gap 僅重現跨模組缺口。 |
| CRM 與 S11.1–S11.3 | 85e7ddb5 非畫面 178 passed、1 deselected，退出 0。初驗版啟動的 Node 12 passed、0 skipped，退出 0。 | Node 為 jsdom 與行程內 HTTP。VM 禁止啟動瀏覽器測試服務，未驗 1440×900。 |
| 歸屬、分析及契約 | 093d302f 兩個 subflow 檔 28 passed、21 xfailed，退出 0。parity 與 validate 退出 0，281 operations、536 schemas、74 events、正例 513、負例 533。pglast 解析 15 敘述，退出 0。 | 未套用 PostgreSQL 提案。分析預期失敗未算通過。 |
| 待 Supervisor 擴權的年度回顧重播 | [402a370c CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51965313439/job/160667608703) 與本機舊版、85e7ddb5 都在 `tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py:90` 失敗。本機 4 passed、4 errors，退出 1。 | 第 85 行要求所有 renewal 項目重播增版。M10 `service.py:sweep_worklists` 自 dc113f16 跳過已完成提醒。093d302f 暫存副本只對 open、assigned、snoozed 的 renewal 期待增版，8 passed，退出 0。原檔不在寫入範圍，尚未修改。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 均待同版審查、CI、合併及正式驗收。 | 此次不認定外部驗收或正式上線。 |

```bash
python3 -m pytest -q --tb=short qa/test_ux_v4_crm.py qa/test_ux_v5_opportunity.py tests/modules/crm/test_ux5_paid_renewal.py -k 'standard_upgrade_renewal or g1 or g2 or g3 or paid_extension'
python3 -m pytest -q --tb=short qa/test_ux_v5_opportunity.py tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k 'test_d_ or test_f_ or test_ok_d_'
python3 -m pytest -q --tb=short tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py
probe=$(mktemp -d)/test_annual_probe.py
sed -e "s|Path(__file__).resolve().parents\[2\]|Path.cwd() / 'tests'|" -e 's/if item.worklist == "renewal" else item/if item.worklist == "renewal" and item.status in {"open", "assigned", "snoozed"} else item/' tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py >"$probe"
python3 -m pytest -q --tb=short --rootdir=. "$probe"
```

## PR #619 接續驗證（2026-12-27）

開發共同基點為 `2aa55ba752d3b5556ba1d18e12085ed6202bbf41`（SERVICE #575）。`f21fe666ea3096b09b6b7f67ff6623531ff8d6b0` 保留 `c1650baaa459c31ee078fee04195b404d9f201fb` 並合入該基點。以 `git diff --stat 2aa55ba7...56ab4e08` 核對本卡 52 個檔案。從同步點到 `56ab4e085686dae9b4763f8ae27de0fccfea14b9` 的新增修正限 13 檔。analytics 檔案沿用舊分支內容，本輪唯讀。公開 API、事件和既有 migration 都沒有在同步後變更。

沿用「重跑方式」的 PYTHONPATH，設定 `LONGHAO_DECISION_SQLITE_PATH=:memory:`。下表前三列是前次留下的完整結果，原程序退出碼與執行當下的工作樹快照未保存，列出相應程式提交供重跑。未把不完整的輸出算作通過。

| 驗證 | 程式與最小重現 | 實測與限制 |
|---|---|---|
| D1–D5 兩種次序 | `8f482c51` 的 `test_ux5_crm_annual_lifecycle.py::generate.replay` 保留完整 effects 比對。先明確核對唯一提醒的狀態，只對尚未派案的 open 提醒增加預期版本。 | 前節原版 4 errors。修正後 `python3 -m pytest -q --tb=short tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py` 8 passed。 |
| F1–F5、G1–G3 命令層與 D/F | `32bd9877` 的 `test_f_finance_hold_prevents_reconfirmation_after_complaint` 重現申訴解除後仍可寫聯絡。先前另有已續約還能聯絡的過時預期。`e6c6b964` 的 `_skip_renewal_reminder`、`RenewalFacts.offer_blocker` 與聯絡前檢查涵蓋未知、失敗、已續、已登記終止和留存需求。 | `python3 -m pytest -q --tb=short tests/modules/crm -k 'not test_opportunity_screens'` 190 passed、1 deselected。畫面另跑。付款未決只交財會，M10 不發起收款。 |
| PG | `252b7278`，`python3 tests/modules/crm/verify_opportunity_proposal.py` | 10 個 migrations、seed、3 個提案及 probe 全部 PASS。無正式 CRM PG repository 或隔離驗收。 |
| A、F2、F3、G1 | `a48e21f01a2b779a05712e698ab42a2f958bc9e3`，`python3 -m pytest -q --tb=short qa/test_ux_v5_opportunity.py -k cross_source_decline` | 退出 0，2 passed、25 deselected。拒絕前的活動接回舊案，翌日新活動有實際通話才等冷卻，期滿只開一案並追溯原案，原版本不變。七天是合成政策。 |
| D-E03 | SERVICE 已在 `service_cases/http.py` 公開 GET/POST `/service-cases/{case_id}/annual-review`，舊診斷仍要求兩者不存在。`ebd5c3802a81798b872df947e12c525778c5909e`，`python3 -m pytest -q --tb=short tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k d_e03` | 退出 0，2 passed、18 deselected。合成顧問時段、時鐘、送達回執。正式 HTTP 排約、未回覆、改期與讀回，義務、週期、原到期日及財務不變，未新增履約或成交。 |
| QA v4、v5 與例外 | `56ab4e08` 收集的 `python3 -m pytest -q --tb=short qa/test_ux_v4_crm.py qa/test_ux_v5_opportunity.py tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py` | 退出 1，50 passed、1 failed，唯一失敗為舊 `test_gap_d_e03_annual_review_reschedule_has_no_published_route`，新版單測見上。另四個 gap 通過代表重現 M01 單次撤回、M14 重複付款與重扣旗標、M02 自動續約控制缺口。 |
| 歸屬與分析 | `56ab4e08`，`python3 -m pytest -q --tb=short tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py tests/modules/analytics/test_ux5_analytics_subflow_behavior.py` | 退出 0，28 passed、21 xfailed，預期失敗未列入通過。 |
| 契約 | `56ab4e08`，`python3 scripts/validate_contracts.py` | 退出 0，14 模組、319 operations、630 schemas、75 events、581 正例與 594 負例。前次 parity 紀錄 PASS。 |
| S11.1–3 | `56ab4e08`，`node --test apps/admin/tests/source-opportunity.test.mjs` | 退出 0，12 passed、0 skipped，建置 App + jsdom + FastAPI，含負向權限、載入失敗、412 比較、回應遺失後離頁再查及單筆寫入。 |
| 1440×900 | hosted Chrome 執行 `npm run build --prefix apps/admin` 後以 `UX5_SHA=$(git rev-parse HEAD) OPPORTUNITY_SCREENSHOTS=$(mktemp -d) node --test apps/admin/tests/opportunity-layout.test.mjs` 驗證 zh-TW 與 PNG 尺寸、權限、未知及查詢原筆。 | 本 VM 未跑。CI 的 ux5-uat 收集 TAP，依候選 SHA 檢查各圖摘要與測試結果。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 交審版完整 SHA、遠端與 hosted 結果見 PR #619。 | 尚未取得。合併後需以 merge SHA 另跑並從原生入口登錄，不沿用分支或舊版結果。 |

### PR #619 退修 H1、H2（Claude，2026-12-27）

本輪起點 `16cb759a826ee6d84ee79ea399a8de894d80b1ca`，與本次 fetch 的 dev `9c7fd41f6c243b59aca86644fd5c0671ff007de7` 共同基線 `2aa55ba752d3b5556ba1d18e12085ed6202bbf41`。保留既有候選歷史。以下對應 UC-11-F 步驟 1–4、F-E01、UC-11-D 與 S11.1、S11.2。

| Finding | 入口與判定 | 重現及修正範圍 |
| --- | --- | --- |
| H1 人工續期已收款，M02 未接續 | M14 以現行服務編號開下一期帳單。CRM `source_policy.RenewalFacts`、`ux_sources._renewal_fact_checks`、`service._outreach_exclusion` 和 `_skip_renewal_reminder` 共用已付款判定。 | 舊版派案且已開案解除限制。改為 `paid_pending_activation`，由契約營運查原同步案件，保留原付款編號。零新商機、零續約提醒，既有案件拒絕聯絡及報價。拒絕及申訴限制仍列於逐項證據，保留原案。 |
| H1 自動與跨期 | `SourceDecision.activation_due` 讓已預付事件在期初重評。M02 的續期收據與新期有效權益分開讀。 | 期初前正常自動續訂不派案，期初後尚未開通交契約營運。原事件可重評為 `already_renewed`，原案進入新期也顯示已續，保留正式成交申請的介入檢核。 |
| H1 已付款後明示不滿或取消 | 依 F4 先解原問題與 D 同期不重賣，沿用 `renewal_closed_service_issue`，交客服處理已付款服務。 | 修正 QA `test_f_n01` 舊派案預期。未付款、無付款障礙且明示留存需求的合法正向仍測。CRM 不代客終止、退款、延權或成立歸因。 |
| H2 同一帳單兩筆付款 | `synthetic_sources.renewal` 保留租戶、客戶、契約、服務與次期期初篩選。未決優先，再查指定續期收據或成功付款，最後才是失敗。 | 舊版先成功後失敗誤指失敗原筆，反序則仍派案。兩序都驗未決原筆及最終成功編號。`ScreeningDrawer.FactList` 與 `sourceLabels` 在清單及案件顯示完整原付款編號與處理指示。 |

本卡僅分流。UC-04 原權益同步案件及外部回執屬 UX5-SUBSCRIPTION（W03），CRM 尚無提供原同步案件編號的介面，無法直連該案。沒有對外發送、扣款、重扣或操作 LegendFlow。測試使用合成會員、M02 自動旗標、時鐘、來源事件及付款回報，正式命令與 HTTP 分流未替換。沿用既有理由字串、角色與付款欄位，無 API、事件、RBAC 或 migration 修改。

重跑先設 `export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:`。各版在其獨立檢出目錄執行。

| 驗證版與項目 | 命令與實際結果 |
| --- | --- |
| `2257ceb45a970bfa75693363b99a6ccbabde8698`，僅加測試、產品仍為 16cb759a | `python3 -m pytest -q --tb=short qa/test_ux_v5_opportunity.py -k 'h1 or h2 or f_n01'` 退出 1，8 failed、1 passed、26 deselected。人工派案、期初未複查、取消或不滿仍派案、原案恢復聯絡、兩種嘗試順序均重現。初版提醒測試在窗口內先建帳單，未命中首次掃描。 |
| `e691d412` 的提醒測試配 16cb759a 產品 | 以 `old=$(mktemp -d)`、`git archive 16cb759a apps/api/src/modules \| tar -x -C "$old"` 匯出舊模組。`PYTHONPATH=.:$old/apps/api/src:apps/api/src python3 -m pytest -q --tb=short qa/test_ux_v5_opportunity.py -k h1_no_offer` 退出 1，1 failed、34 deselected。先付款再進入窗口，首次掃描誤建提醒。 |
| `76f69477` 首次修復 | 同 2257ceb4 的 QA 命令，退出 0，9 passed、26 deselected。CRM 與年度履約命令見下，退出 1，197 passed、1 failed、1 deselected。拒絕後收到成功付款時，需追查同步且保留拒絕案連結。e579cb9d 修正連結，另驗拒絕限制仍在。 |
| `15b03a805f5e1363744870bdceee3abcb8abad3f` | `python3 -m pytest -q --tb=short tests/modules/crm/test_ux5_opportunity_flows.py tests/modules/crm/test_ux5_paid_renewal.py` 退出 0，114 passed。`python3 -m pytest -q --tb=short qa/test_ux_v5_opportunity.py -k 'h1 or h2 or test_f_ or g2 or g3'` 退出 0，14 passed、21 deselected，含明示取消、未解申訴及跨期介入有無。 |
| S11.1–3，合成 API 透過 stdio | 76f69477 起跑 `node --test apps/admin/tests/source-opportunity.test.mjs` 退出 0，12 passed。7c4ceb7c 新增的 `node --test --test-name-pattern='paid attempt' apps/admin/tests/source-opportunity.test.mjs` 退出 0，1 passed。兩次皆 0 skipped。新測試驗證成功原筆、契約營運指示、無更新付款提示與聯絡表單、報價停用。 |
| 合併 dev `991d0cf8cdb4fe0717008e928b6dc0a28cfb1599` 後 `77644153494db8efd6ab9b08fd0d542b8ed07242` | `python3 api/build_contracts.py` 由合併後來源解決 openapi.yaml 與 schema-index.json 衝突。`python3 scripts/validate_contracts.py` 退出 0，321 operations、634 schemas、76 events、584 正例及 597 負例。`python3 -m pytest -q --tb=short tests/modules/crm tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py -k 'not test_opportunity_screens'` 退出 0，199 passed、1 deselected。畫面分開執行如上。 |
| 最終程式 `d006a227171cef20e2502473afbbea0662e2d602` | `python3 -m pytest -q --tb=short tests/modules/crm/test_ux5_paid_renewal.py qa/test_ux_v5_opportunity.py -k 'paid_extension or h1 or h2'` 退出 0，9 passed、28 deselected。含首次提醒掃描、尚未開通到正式開通，以及新期也屆滿後舊期仍為已續。pytest 有 TestClient 的 httpx 棄用警告。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 交審 SHA 由 PR #619 與 handoff 登錄。合併後尚待同版營運驗收及 UX v5 報告。VM 未跑 1440×900、PG、完整 CI 或外部供應商驗收。1440×900 命令沿用前節 hosted Chrome 流程。 |

本輪修改位置為 `apps/api/src/modules/crm/{source_policy,service,ux_sources,synthetic_sources}.py`、`apps/admin/src/features/crm/{ScreeningDrawer.tsx,sourceLabels.ts}`、`apps/admin/tests/{opportunity_bridge.py,source-opportunity.test.mjs}`、`qa/test_ux_v5_opportunity.py`、`tests/modules/crm/{test_ux5_opportunity_flows.py,test_ux5_paid_renewal.py,ux5-opportunity-acceptance.md}`。合併 dev 的共用契約產物另見 77644153。

### PR #619 退修 J1、J2（Claude，2026-12-27）

相鄰候選 16cb759a、5b142ea7f4fc3a905f96e54c8476047ec0900cbe。Claude 的 test_probe2.py、test_probe3.py 已轉成 9fd28bfb6ce20e59a47e9e09898000162cd51462 的 HTTP 斷言。依 UC-11-F 2–3，先定位再修正。

| 觸發 | 5b142ea7 實際路徑 | 修正邊界 |
| --- | --- | --- |
| J1 延續 H1，期末前 20 日先掃 S05，再收款，期初後一小時仍無下一期 | ux_sources._pending → SourceDecision.activation_due 只接受上次已付且原因為自動或已續，固定事件仍顯示 none。缺同意也漏評。新 ID 對照能交契約營運。相同原因又會略過付款更新。 | 原事件按 M14 付款與 M02 續期現況重評。無須新事件或銷售同意，不變時不重寫。正常不派案，未決與失敗交財會，已付未開通交契約營運，恢復後已續。 |
| J2 帳單 24,000 只收 12,000，另筆失敗或無另筆 | synthetic_sources.renewal 讀到 paid 就回 settled，誤交契約營運。 | 保留未決優先、原服務期與帳單篩選。按 M14 同張帳單累收判斷，未收足交財會，保留失敗或部分付款原筆。M02 指定續期收據由 subscriptions.renewed_periods_paid 核對全額。 |

測試環境為 `export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:`。以 TestClient 走正式 HTTP、合成會員與付款提供者，M02 自動續訂旗標用 fixture 設定。J1 的後繼契約用 follow_on 合成，G3 另走同契約修約、付款與 M02 tick。J2 沿用 API 既有 failed 表示續約整體未收足，partial 只在讀取 M14 時內部使用。S11 的文字依整體餘額說明，不宣稱單筆部分付款失敗。沒有更動 M14 帳、扣款方式、API 列舉、事件、權限或資料庫，無需遷移。

| 項目與版本 | 驗證及結果 |
| --- | --- |
| 9fd28bfb 僅新增測試，產品為 5b142ea7 | `python3 -m pytest -q --tb=short qa/test_ux_v5_opportunity.py -k 'j1 or j2'` 退出 1，10 failed、2 passed、35 deselected。J1 三種結果均無新增決策，來源移除後清單仍為 automatic_renewal，缺同意者跨期無決策。J2 三種未收足情形誤判 paid_pending_activation，合計付清及未決對照通過。 |
| J1 3aa8f16e22bb6657277a8791b7c81198cb64c792 | `python3 -m pytest -q --tb=short -x qa/test_ux_v5_opportunity.py -k 'j1 or f_n01'` 退出 0，8 passed、39 deselected。ux_sources._renewal_changed 讀現況，生成時比對 SourceDecision.renewal_snapshot，保留同原因不同付款的更新與原事件歷程。 |
| J2 c0d755d3f722e2f9dfd4e0f96823f0e928d62d58、回歸 86ecb0102d9587860412cf7d4f92d719b1de1625 | synthetic_sources.SyntheticSourceInputs.renewal 核對同帳單 paid_amount 與 total_amount。qa/test_ux_v5_opportunity.py 使用 tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py 的可指定金額付款輔助函式，涵蓋部分成功、成功與失敗兩種順序、兩筆收足、部分加未決。J1 同時核對固定來源事件與移出清單後的原事件，另驗同約修約的 M02 tick。 |
| S11.2 與 S11.1–3 回歸 | apps/admin/src/features/crm/sourceLabels.ts 區分款項未收足與已付款。apps/admin/tests/opportunity_bridge.py 提供兩種合成付款金額。Node 22.23.5 執行 `node --test apps/admin/tests/source-opportunity.test.mjs` 退出 0，14 passed、0 skipped。第 13、14 項確認兩種處理指示、原付款 ID 與禁止報價。 |
| 契約與整合 | `python3 scripts/validate_contracts.py` 退出 0，321 operations、634 schemas、76 events、584 正例、597 負例。dev 基點 991d0cf8cdb4fe0717008e928b6dc0a28cfb1599，`git merge-tree --write-tree HEAD origin/dev` 對 5be3f5a444ff74f5df0a9fc0d9a275f8443db629 無衝突。 |

本輪整體驗證版本為 dc97dc5e7e8dc6156df45b6717318eafb260b618，後續僅補本文。兩組 pytest 首次用預設 Python YAML 解析器時耗時過長，手動中止（各退出 2），以下改用 PyYAML CSafeLoader 從頭執行相同案例。沿用上述環境變數。

```bash
python3 -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short qa/test_ux_v4_crm.py qa/test_ux_v5_opportunity.py tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py tests/modules/crm tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py -k 'not test_opportunity_screens'
python3 -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short qa/test_ux_v5_subscriptions.py qa/test_ux_v4_finance.py tests/modules/ux5_subscription tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py tests/modules/analytics/test_ux5_analytics_subflow_behavior.py
```

- 第一組退出 0，274 passed、1 deselected。包括 J1、J2 的 12 項 HTTP 斷言全過及同約 M02 開通。排除的 test_opportunity_screens 封裝已由上述 Node 指令直接執行。診斷內 4 項 test_gap 驗證既有缺口仍可重現，不代表缺口消除。
- 第二組退出 0，113 passed、21 xfailed。分析模組的 21 項既有 SpecGap 預期失敗未計為通過。兩組各有一則 TestClient 使用 httpx 的棄用警告。
- operational_acceptance_sha 與 ux_v5_acceptance_report 均待合併後取證。候選完整 SHA 見 PR #619 及同版 handoff。此版 ci.yml 無 quick-checks，依 candidate-lifecycle 以本機驗證交審。VM 未跑 PG、瀏覽器、完整 CI 或真實供應商。1440×900 繁中畫面沿用上文 hosted Chrome 命令。

### PR #619 退修 K1、K2（Claude，2026-12-27）

J1 前版 5b142ea7，J1 修正後候選 ba16b3444851826ae46c296676df62cff5263dde。最小重現與定位見本輪退修、QA 607bbe918a5082d2be5591d28c963043b5a90bf9 的 test_k_automatic_original_matches_fresh_event。標準會員期末前 20 天產生 S05，移除上游事件，改變下列事實，再與同時點新 ID 比對。

| 觸發 | 舊路徑與差異 | 修正邊界 |
| --- | --- | --- |
| K1 無付款，有或無帳單 | ux_sources._pending → _renewal_changed 遇 none 略過。新事件缺同意時，contact_basis 又早於 prior_service_active | 自動續訂期初後未接續交契約營運，不稱已付，補扣後循既有付款與權益流程。人工自然到期不套用。 |
| K2 首評後登記到期終止 | POST /contracts/{id}/termination 成功，RenewalFacts.wire 不含內部 termination_registered，原事件漏判 | 期初前後均先辨認已登記不續約，保留未決與失敗付款優先順序。 |
| 同服務後繼契約，無付款 | 原事件停在原判斷，新事件跨期先判原權益失效 | 期初前後均已續，保留不滿或取消的客服分流。 |

只比對原事件的續約事實及判斷結果。未變更不新增歷程，已指派事件不重派。M02、M14、API、事件及資料表維持原契約。

本輪基點 991d0cf8cdb4fe0717008e928b6dc0a28cfb1599。修正後程式及測試版本 d19a1856f4702c603f960b8f087af7603247999d，後續只記錄證據。測試環境同 J1，Python 3.12，TestClient 行程內 HTTP。合成時鐘、會員、支付提供者與事件來源，M02 自動續訂旗標由 fixture 設定。後繼契約用 follow_on 寫入 M02，另由 G3 走同契約正式修約、付款 webhook 與 M02 tick 查核實際權益。K2 使用契約營運身分及 ETag 呼叫終止路由。

| 驗證項 | 結果與證據 |
| --- | --- |
| 原版對照 | 607bbe91 僅加測試，產品為 ba16b344。下方 run_cases qa/test_ux_v5_opportunity.py -k test_k_ 退出 1，12 failed、20 passed、48 deselected。無付款跨期 4 組、終止 4 組及後繼契約 4 組失敗。未決、失敗、部分及全額付款對照 16 組全過。 |
| K1、K2 與後繼契約 | apps/api/src/modules/crm/ux_sources.py 的 _renewal_changed 比對付款、原筆 ID、後繼契約及 _renewal_fact_checks 的結果。_evaluate 在聯絡限制之前用同一組檢查。沿用 prior_service_inactive 與 contract_operations。S11.1 ScreeningDrawer.tsx 使用 sourceLabels.ts 的 none「沒有續約付款」。 |
| 中途回歸 | d8a590ac 無付款 8 passed，退出 0。CRM 非畫面退出 1，190 passed、1 failed、1 deselected。test_d_step1_a_misfiled_case_leaves_the_period_unanswered 顯示僅改模式誤重開已轉客服的案，7b23f5e3 限定比對欄位。037b5d34 的 G3 與人工對照退出 1，4 passed、1 failed。期初後補扣會直接開通，d19a1856 改驗已續及 active 權益與收款編號，保留期初前扣款未開通的斷言。 |

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
run_cases() {
  python3 -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short "$@"
}
run_cases tests/modules/crm qa/test_ux_v4_crm.py tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py -k 'not test_opportunity_screens'
run_cases qa/test_ux_v5_opportunity.py -k 'test_k_automatic and (billed or none or successor or terminated)'
run_cases qa/test_ux_v5_opportunity.py -k 'test_k_automatic and not (billed or none or successor or terminated)'
run_cases qa/test_ux_v5_opportunity.py -k 'not test_k_automatic and not (j1 or j2 or h1 or h2 or g3)'
run_cases qa/test_ux_v5_opportunity.py -k 'j1 or j2 or h1 or h2 or g3'
run_cases tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py
node --test apps/admin/tests/source-opportunity.test.mjs
python3 scripts/validate_contracts.py
```

- d19a1856 上述六組 pytest 依序退出 0。CRM、v4 與年度 206 passed，排除 1 項重複的 Node 封裝。v5 QA 四組互斥篩選依序 16、16、26、24 passed（各 deselected 66、66、56、58），涵蓋全部 82 項。例外 20 passed，包含 4 項 test_gap 重現既有跨模組缺口。合計 308 passed，無 skip 或 xfail。每組均有 TestClient 使用 httpx 的棄用警告。
- K1、K2 及後繼契約的 16 組與付款對照 16 組全部通過。結果含原因、處理者、續期資料一致，重跑歷程不增加，零新機會。跨期一小時至七天未扣款保持異常，補扣後待同步再已續。G3 另驗期初後補扣直接開通。人工到期對照通過。
- Node 22.23.5 jsdom S11.1–3 與契約驗證於 d8a590ac 啟動，均退出 0。14 passed、0 skipped，含權限、結果未知與恢復。契約 321 operations、634 schemas、76 events、584 正例、597 負例。本輪無前端、契約或遷移變更。git merge-tree --write-tree HEAD origin/dev 對 423b9079a68d6175e3a73fc34d47acb5d93732ae 無衝突。
- 最終候選見 PR #619 與 handoff。ci.yml 無 quick-checks，按 candidate-lifecycle 以本機檢查交審。operational_acceptance_sha、ux_v5_acceptance_report 待合併後取證。VM 未跑 hosted 1440×900 瀏覽器、PG、完整 CI 或外部供應商驗收。畫面命令沿用上文 hosted Chrome 流程。未變更正式政策、核准設定或供應商。

### PR #619 退修 L1、L2（Claude，2026-12-27）

基準 ca5b357cb43e540296657477834ac4b7fbdd481f，前輪 ba16b344 → ca5b357c 的 K2 只涵蓋終止登記。953c3dc1 先加斷言，產品碼仍與基準相同。依 UC-11-D 步驟 1、F 步驟 2、F-E04，S11.1 重評與 S11.2 原案提案共用 M10 synthetic_sources.renewal。M02、M10、M14 同步推進並執行 world.tick()。合成上游事件、會員、付款提供者與時鐘，follow_on 只建同服務後繼契約，終止均經契約營運 POST /contracts/{id}/termination 與 DueTerminationWorker。

| 觸發 | 定位與修正邊界 | 斷言 |
| --- | --- | --- |
| L1 本期客戶終止 | M02 _land_termination 保留 termination_effective_at，寫入 terminated_at。原 stopping 排除已執行者。依本期 valid_until 判斷，含相等。service._outreach_exclusion 也須在失效與窗口檢查前辨識本期終止。 | test_l1_stop_survives_worker 自動／人工 × 有無同意 × 期末／提前五天。登記、執行、原期末後三天比對新舊事件與重跑歷程。已派原案保留，確認需求後提案仍須被拒，不新增機會。 |
| L2 後繼契約終止 | 原 successor 只認 accepted、effective。保留同租戶、客戶、前約與服務限制，辨識後來結束的接續契約。 | test_l2_next_term_stop_preserves_completed_renewal 的 successor、paid_successor，登記與執行後逐欄比對上一期。 |
| L2 同契約續期終止 | 新期終止日期晚於原權益期末。M02 只在轉 active 時設定 payment_condition_ref，撤權保留該欄。只查直接接續的服務期，不能單憑 revoked 推斷曾經開通。 | 同測試 amendment 經修約、付款、開通、登記與撤權，核對 active → revoked 及上一期完整歷程。test_l_control_no_continuation 對照漏扣與已付未開通。 |

沿用 K 節的環境與 run_cases，加 -p no:cacheprovider。953c3dc1 執行 `run_cases qa/test_ux_v5_opportunity.py -k test_l` 退出 1，11 failed、2 passed、82 deselected。L1 八組全失敗，未派者執行後成 prior_service_inactive 或 contact_consent_required，原案成 prior_service_inactive 或 outside_renewal_window。L2 無付款後繼成 prior_service_inactive，有付款成 paid_pending_activation，同契約修約在登記時成 non_renewal_registered、執行後成 paid_pending_activation。漏扣與已付未開通兩組對照通過。

| 驗收項 | 修正版與可重跑結果 |
| --- | --- |
| L1、L2 與兩個對照 | 46a1c6f8 首測與 0570b473 重跑上述 test_l 命令均退出 0，各 13 passed、82 deselected。8 組本期終止均維持原結論，原派案 recommend 得 409。3 組新期終止上一期保持 already_renewed，歷程未增。2 組無接續仍交契約營運。 |
| 相鄰回歸 | 924a9d3f2cc7064ec82f86ed5d7890882a41d592 保留接續期查找順序，之後僅更新本文件。沿用 K 節六組 run_cases，第三組 v5 篩選改用 `not test_k_automatic and not (j1 or j2 or h1 or h2 or g3 or test_l)`，各命令退出 0。CRM、v4、年度 206 passed、1 deselected（另跑 Node）。v5 依序 16、16、26、24 passed，加 test_l 共 95 項。例外 20 passed，含 4 個 test_gap 既有缺口重現。合計 321 passed，TestClient 有 httpx 棄用警告。 |
| S11.1–3 與相容性 | 924a9d3f 啟動 `node --test apps/admin/tests/source-opportunity.test.mjs` 退出 0，14 passed、0 skipped，含權限、未知結果與恢復。0570b473 執行 `python3 scripts/validate_contracts.py` 退出 0，321 operations、634 schemas、76 events、584 正例、597 負例。本輪只改 apps/api/src/modules/crm/{synthetic_sources,service}.py、qa/test_ux_v5_opportunity.py 與本表。無 UI、M02、M14、API、事件、資料表、遷移或正式設定變更。 |
| 候選與未驗項 | 分支 codex2/ux5-opportunity，merge base 991d0cf8cdb4fe0717008e928b6dc0a28cfb1599，git merge-tree --write-tree HEAD origin/dev 對 313f3a1fdd0eb69b8635773cbe96caff33ff767c 退出 0。候選完整 SHA 見 PR #619 與 handoff。operational_acceptance_sha、ux_v5_acceptance_report 仍待合併後驗收。VM 禁起服務，本輪未跑 hosted 1440×900、PG、外部整合或完整 CI。既有畫面命令與待核定政策沿用上文。 |

## M1｜後繼契約未接續即取消（PR #619，Claude 退修 af04ec3f）

M02 的 Contract.termination_effective_at 為可空 datetime。terminate_contract 登記日期，_land_termination 保留日期並改為 terminated。CRM 的 SyntheticSourceInputs.renewal 原本只看後繼契約狀態，導致 S11.1 的 _renewal_fact_checks 與 S11.2 的 _outreach_exclusion 均誤認已續約。依 UC-11-D 步驟 1 與 UC-11-F 權益未更新例外，在選取 successor 前以原權益 valid_until 排除未接續者。同租戶、客戶、前約、服務及原本的付款、聯絡、派案規則均保留。

測試用 follow_on 在 M02 寫入 accepted、effective_at 為空的同服務後繼契約，未走完整簽約。終止使用 contract-operator 經 POST /contracts/{id}/termination，M02、M10、M14 同步推時並執行 world.tick()。沿用 K 節環境與 run_cases，加入 -p no:cacheprovider。

產品修正為 53d207bd3894cd41cfef9fdcea691eaeaf8206d6。首測 M1 六過、兩項已付案例失敗。追查 current_service_active 發現付款重評時原權益已 suspended，故 f68186ad420542a731e271207c20ac41f7403b00 沿用 L2 的合成 clearance 效期設定，讓原權益維持至期末。以下用相同測試比對，舊版完整匯出以免 qa/conftest.py 載入目前工作樹。

```bash
old=$(mktemp -d)
git archive af04ec3f068d885ae7ef11ab72e84ce97b5dde3f | tar -x -C "$old"
git show f68186ad:qa/test_ux_v5_opportunity.py > "$old/qa/test_ux_v5_opportunity.py"
(cd "$old" && run_cases qa/test_ux_v5_opportunity.py -k test_m1)
run_cases qa/test_ux_v5_opportunity.py -k 'test_m1 or test_l'
run_cases qa/test_ux_v5_opportunity.py -k 'test_j1 or test_j2'
run_cases qa/test_ux_v5_opportunity.py -k 'test_k_automatic and (none or successor or terminated)'
run_cases qa/test_ux_v5_opportunity.py -k 'test_k and not (test_k_automatic and (none or successor or terminated))'
run_cases qa/test_ux_v5_opportunity.py -k 'not (test_m1 or test_l or test_j1 or test_j2 or test_k or h1 or h2 or g3)'
run_cases qa/test_ux_v5_opportunity.py -k 'h1 or h2 or g3'
```

| 驗收項 | 重現與回歸證據 |
| --- | --- |
| af04ec3f → f68186ad | 舊版退出 1，8 failed、95 deselected。六組仍回傳被取消的 ID，原案仍受 already_renewed 限制，另簽一份仍指向排序較前的取消契約。新版 M1 八項與 L 系列十三項合跑退出 0，21 passed、82 deselected。 |
| S11.1 登記、執行、到期後 | 提前 15 天與恰於期末終止，均驗證原事件、新事件的續約資料一致及重跑不增歷程。自動無付款與已付款在期末前均為 automatic_renewal，跨期分別為 prior_service_inactive 與 paid_pending_activation，皆交契約營運。人工有同意只派一次，期內新事件連回原案，過期新事件為 prior_service_inactive，原派案保留。 |
| S11.2 與另一份後繼契約 | 已確認需求的原案在立即取消後解除限制，recommend 回 200。另簽有效契約時維持 already_renewed，successor_contract_id 指向新約，即使已取消者排序在前。 |
| 相鄰回歸 | 上方新版六組互斥篩選依序 21、12、12、21、25、12 passed，共 103 項，退出碼均 0，無 skip。第二、三組於 53d207bd 執行，其餘於 f68186ad 執行。TestClient 有 httpx 棄用警告。 |
| S11 與相容性 | 53d207bd 啟動 `node --test apps/admin/tests/source-opportunity.test.mjs`，14 passed、0 skipped，含權限、未知結果與恢復。`python3 scripts/validate_contracts.py` 通過 321 operations、634 schemas、76 events、584 正例、597 負例。兩者退出 0。僅改 apps/api/src/modules/crm/synthetic_sources.py、qa/test_ux_v5_opportunity.py 與本表，無 M02、M14、UI、API、事件、資料表、遷移或正式設定變更。 |
| 候選與未驗 | codex2/ux5-opportunity，dev merge base 991d0cf8cdb4fe0717008e928b6dc0a28cfb1599，完整候選 SHA 見 PR #619 與 handoff。operational_acceptance_sha、ux_v5_acceptance_report 待合併後驗收。VM 禁起服務，未跑 1440×900 瀏覽器、PG、完整 CI 或外部整合。正式政策仍待核定。 |
