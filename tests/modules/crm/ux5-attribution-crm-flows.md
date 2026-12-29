# UX5-ATTRIBUTION-DEV-16｜UC-12 CRM 驗證紀錄

分支 `codex2/ux5-attribution-dev-16`。基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，含 #619 `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`。事件、沖回、退稿先落在 6eb191db，服務與測試續於 a370fa99，轉交驗證與補測至 `f5ca4727fa80b4860eba7eb0357b744ce3261dd2`。後續 7b5979b8 僅加契約提案，`134b11cde3f773319d1459b01c23a1e1e10d0863` 僅補兩個測試。這些都是開發紀錄，未鎖交審候選。

由 [UX5-ATTRIBUTION 工作包](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) 第 4 節接回 UC-12-A 至 F、S12.1 至 S12.4。母卡保留正式契約、畫面、跨模組 E2E、operational_acceptance_sha 與 ux_v5_acceptance_report。未修改母卡、M11、分析、佣金、財會、共用契約或正式 migration。服務層增量詳見[契約提案](../../../database/proposals/ux-v5/attribution/crm-attribution-contract.md)。合成供應者與行程內 TestClient 只證明本機組合行為。

## 基準重現方法

使用 git archive b922c77e 在暫存目錄解出完整基準。取 [DEV-13 末段 Python](../ownership_pool/ux5-attribution-subflow-behavior.md) 為 test_crm_gaps.py。依 #619 調整 fixture，從同一測試模組匯入 WINDOWS，G17a、G19 的 settings 展開 **WINDOWS，G19 退回加 reason="修訂"，G07 改用 next_step_due_at，G07、G09 同時帶 channel="phone" 與 contacted_at=iso(now())。重現命令如下，使用 Python 3.12 與專案虛擬環境。

```sh
export PYTHONPATH=apps/api/src:.
python -c 'import yaml,pytest,sys; yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short -p no:cacheprovider test_crm_gaps.py -k 'g0 or g10 or g11 or g14 or g17 or g18 or g19 or g20 or g24 or g26'
```

退出 1，19 failed、2 passed、8 deselected。通過的是 G03b、G07。G07 的約定日期已由 #619 處理，G03b 見 [DEV-15 §1](../ownership_pool/ux5-pool-policy-lifecycle.md)。其他失敗的實際結果逐項列於下表。G02、G05、G18 依現有命令與報表分開驗證，未引入第二條更正路徑。

## 修正與驗證對照

表中服務檔均在 apps/api/src/modules/crm。O 為 test_ux5_opportunity_flows.py，A 為 test_ux5_attribution_crm_flows.py，W 為 test_crm_contract_worker_http.py。可用小寫編號搭配 pytest -k 篩選。O 的 _guarded 對轉交、更正、派案、未接通、承諾、規則命令核對越權、版本、異租戶、拒絕後業務狀態與 outbox 不變、同鍵重送。失敗稽核另存。新增商機無既有版次。

| 缺口 | 基準觸發與結果 | 修正位置與本機檢查 |
| --- | --- | --- |
| G01 | 預覽無人員 | ux_sources.list_source 顯示分群承接與預計新增，O g01 不寫入 |
| G02 | 改待辦承辦回 409 source_assignment_fixed | change_source_case 新增 transfer，O g02 檢查原指派、績效、待辦、舊承辦拒絕、空理由拒絕。原待辦命令不作轉交 |
| G03 | 離職仍分到一案，原案回 409。補登已回 202 | synthetic_sources.assignees、service._authorize_opportunity_owner 查 M11，A g03a 零派案且 403，g03b 保留 202 |
| G04 | capacity 回 422 | generate_source 只派 1+2，O g04 餘三筆下次取回，再跑零新增 |
| G05 | 獨立更正路徑 404 | change_source_case 沿用 reclassify，O g05 原分母 1、更正後 0、歷史 1 |
| G06 | M01 已改乙，CRM 仍甲 | workers/tasks/crm/consumer.py、service.record_ownership_assignment_changed 比對區間與指派，A g06、W assignment_close_after_successor_and_redelivery 驗晚到重送 |
| G07 | 調整日期欄位後 200 | O contact_results_carry_their_own_facts 覆蓋漏填、過期及改約，未另建流程 |
| G08 | 承諾送審 422 | service.record_sales_activity、domain.SalesActivity，O g08 待審、需重新同意、不得推薦或列促成。審核角色待核定 |
| G09 | 三次未接通無計數 | ux_sources._source_case，O g09 計三次，上限及冷卻期留空 |
| G10、G11 | 同事面談、虛構交易均核准 200 | service.decide_conversion、synthetic_sources.transaction_at，A g10 回 422、g11 回 409，W 使用合成交易埠。交易缺資料不可核准 |
| G14 | 終止再退 500 後 reversed、無促成人、成功 0 | reverse_conversion_for_refund 保留原決定，_source_case 與 _kpi 分列調整。A g14 原促成人、成功 1、淨 0，W 驗沖回事件。底層 reversed 保留給分析 |
| G17 | 假設 422，試算無範例 | change_source_rule、_simulate，O g17 保存假設及判斷差異，不自動判定誤判 |
| G18 | 規則與活動同變僅見空比較 | _comparison_limits，A g18 主管看 multiple_changes，禁止直接歸因，行銷不見明細 |
| G19 | 退回遠期草稿後近期修正 422 | change_source_rule，A g19 可訂明日，O g19 核准中和已核准仍限制 |
| G20 | 停止 422，仍可派 201 | change_source_rule、generate_source，O g20 停派後拒絕新增，舊案不變 |
| G24 | 客訴未結認領、開案、聯絡均 201 | service._check_complaint、_require_outreach，O g24 已投影高優先客訴阻擋開案及既有案聯絡，解除可重試。M13 至 M11 正式限制來源仍由 UX5-SERVICE 接回 |
| G26 | 帶來源 422，兩人皆可開案 | service.create_opportunity、synthetic_sources.current_claim，A g26 驗收據、敗方、偽造及重複開案，O g26 驗租戶、角色及重送 |

G12、G13 由 UX5-BONUS 接回，G15、G16 由 UX5-KPI 接回，G21–G23、G25 見 DEV-15，G27 由 UX5-LEDGER 接回。未授予正式審核權、啟用未核定冷卻與上限，亦未執行外部操作或瀏覽器驗收。

## 回歸與尚未交審的原因

本輪從 `ed4ac76599fea982fc851ed6fcef118b7daf5b9e` 續作。`645b6477433ccea80d3a045e418e2448923bfd87` 只改 A 的 G11 測試，兩版服務碼相同。以下以專案 Python 3.12 虛擬環境執行，每列獨立記退出碼。分析啟動時仍在 ed4ac765，前輪未跑完的分析紀錄未計入。

```sh
export PYTHONPATH=apps/api/src:.
run_crm_regression() {
  python -c 'import yaml,pytest,sys; yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short -p no:cacheprovider "$@"
}
run_crm_regression tests/modules/crm/test_ux5_attribution_crm_flows.py -k 'g10 or g11'
run_crm_regression tests/modules/crm
run_crm_regression tests/modules/analytics
python scripts/validate_contracts.py
python scripts/validate_docs.py
```

| 範圍 | 版本與結果 | 行為與限制 |
| --- | --- | --- |
| G10、G11 | 645b6477 測試內容，退出 0，6 通過、9 未選 | A 以合成 M02、M14 資料驗證本人證據與相符交易可核准。申辦、契約服務、付款單獨或全部換成不存在的 ID 均回 409，desk.books() 確認業務資料、收據與事件不變。引用他人證據回 422 |
| CRM | 645b6477，退出 1，209 通過、7 失敗、0 略過 | 失敗同前輪。test_ux5_opportunity_screens.py 使用 jsdom，未跑正式 S12 瀏覽器驗收 |
| 分析 | ed4ac765，退出 1，379 通過、1 失敗、13 xfailed、0 略過 | 下列 #619 案例在 b922c77e 單案也回 422。13 項預期失敗不計通過 |
| 契約、文件 | 645b6477，兩者各退出 0 | 321 操作、634 schema、76 事件契約、584 正例、597 反例。文件追蹤 253 驗收案例。未發布提案欄位 |
| 公司名單、QA | 前輪同服務碼的 pytest 摘要，tests/modules/ownership_pool 274 通過，qa/test_ux_v4_crm.py 7 通過，均無失敗或略過 | 未留完整執行 SHA 與退出碼，本輪未重跑，不作候選 CI 證明 |

### 需要 Supervisor 協調的測試前提

1. G11 的五處拒絕發生在 test_crm_security_automation.py:379、test_crm_ui_contract.py:69、test_crm_uat.py:110、146、558。裸 UUID 沒有交易來源，decide_conversion 回 conversion_not_effective。正向測試需注入可查證指定租戶、服務和交易的合成來源。UAT-010 後續還會記活動，來源須支援 departed。自助續約仍應無促成人，終態與補登斷言全保留。
2. G10 的 test_crm_uat.py:455、514 僅有甲面談，要求核准給乙，回 evidence_insufficient。UAT-008、009 須建立乙曾合法承辦時的本人事前活動及相符交易，再由甲承辦，保留四種歸屬、競爭請求與唯一裁定斷言。record_sales_activity 會核對當時承辦人。不可讓乙直接在甲名下補登或把甲的活動視為乙的證據。
3. 分析 test_ux5_remaining_product_gaps.py:1396 的 test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering 首次 record_outcome 即遭拒。依 ux_sources.py 的現行條件，interested 補 contacted_at=iso(t_int)、channel="phone" 及 need_summary，deferred 補未來的 next_step_due_at。保留歷史時間點與重排斷言。此檔由分析負責人協調。

以上四檔均不在本卡 write_scopes，未改測試前提或放寬服務。待範圍協調和回歸通過後才能交 Claude 審查。尚無同版 PR 快速檢查、完整 CI 或合併證據。

### G03 後續核對與分析輸入驗證

基準與上方相同。前版 `ae0df11228164b754144c88ac205b0109692a4c5` 只在 _authorize_opportunity_owner 檢查離職。工作包 W05、A-E01 要求離職生效即撤權，且不能接新案。O 新增 test_g03_departure_blocks_lists_and_manual_assignment，使用合成離職時間，經正式服務讀寫。在 O 執行 `run_crm_regression tests/modules/crm/test_ux5_opportunity_flows.py -k g03`，舊服務退出 1，5 例皆未拒絕。改至 `5973e212d1b5c4a5152c518c029269844be1c9d7` 的 service._authorize、_require_available_owner 後退出 0，5 通過、120 未選。離職前能讀，生效後歷史商機清單、待辦清單及手動開案回 403。同事派案、主管派待辦給離職者回 409 owner_departed。主管仍可查，拒絕前後商機、來源指派、派案決定、待辦、規則、outbox 相同。W 的合成交易埠補上在職回應。

在 5973e212 執行 `run_crm_regression tests/modules/analytics/test_ux5_remaining_product_gaps.py -k g6_g9 --tb=line` 退出 1，1 失敗、44 未選，首次回 422 contacted_at。另用 inspect.getsource 取得上方列出的 test_g6_g9 函式，在獨立記憶體副本只補 interested 的 contacted_at=iso(t_int)、channel="phone"、need_summary="合成聯絡需求"，deferred 的 next_step_due_at=iso(t_def+timedelta(days=7))，以 pytest.MonkeyPatch.context() 呼叫原流程。退出 0，13 個斷言全過，包含歷史快照與收據反序。未寫入分析檔，這是輸入驗證，不計入回歸通過數。本版未重跑整套分析。

5973e212 啟動回歸，期間 b4825d50 只更新提案與本文。合跑三套時 qa/conftest.py 遮蔽公司名單 conftest，收集階段 11 錯誤、退出 2。分開使用上文 run_crm_regression 重跑後結果如下，均 0 略過。

| 命令參數 | 退出碼 | 實際結果 |
| --- | --- | --- |
| tests/modules/crm | 1 | 214 通過、7 失敗。仍為前列 security_automation 的終態、UAT 002、003、008、009、010 及 ui_contract 的終態，無新增失敗 |
| tests/modules/ownership_pool | 0 | 274 通過，含 M11 PG 160002 組合測試 |
| qa/test_ux_v4_crm.py | 0 | 7 通過 |
| python scripts/validate_docs.py 與 python scripts/validate_contracts.py（各自直接執行） | 各 0 | 文件追蹤 253 案，契約 321 操作、634 schema、76 事件、584 正例、597 反例 |

尚需上列四個測試檔的範圍協調。未交審、未執行同版候選 CI 或正式畫面驗收。

## Supervisor 擴範圍後的首錯盤點

在 `85273ad79e60ff038bdf8f3584fc011113d3e1ae` 執行 `run_crm_regression tests/modules/crm/test_crm_{uat,security_automation,ui_contract}.py`，退出 1，42 通過、7 失敗、0 略過。首錯均在 CrmService.decide_conversion。409 為 ConflictError（confirmed matching application, service and payment required），422 為 ValidationError（no cited activity has sufficient two-way evidence for sales attribution）。

| 測試 | 首錯 | 缺少的前提 |
| --- | --- | --- |
| test_uat_002_self_service_renewal_is_not_sales_conversion | 409 conversion_not_effective | 自助續約也須有已確認交易，三個 UUID 沒有對應來源 |
| test_uat_003_sales_assisted_conversion_requires_prior_activity_and_transaction | 409 conversion_not_effective | 有面談但升級交易無來源 |
| test_uat_008_four_owner_types_are_independent | 422 evidence_insufficient | 主管指定乙，僅引用甲的面談，另缺交易來源 |
| test_uat_009_disputed_claims_never_double_pay | 422 evidence_insufficient | 乙引用甲電話，兩人只共用契約，申辦和付款各自隨機 |
| test_uat_010_late_entry_activity_cannot_backdate_attribution | 409 conversion_not_effective | 補登前的首次成交無交易來源 |
| test_claim_conversion_on_a_terminal_opportunity_is_rejected | 409 conversion_not_effective | 建立終態的第一筆續約無交易來源 |
| test_terminal_opportunity_has_no_allowed_actions | 409 conversion_not_effective | 查終態按鈕前的續約無交易來源 |

以上七項與分析組既有 422 分列。後者歸 UX5-KPI-DEV-27。

## DEV-16 本輪提交與逐案測試索引

下列縮寫對應同分支提交。測試路徑沿用前面 A、O、W 定義。每列均可用上文 run_crm_regression 指定檔名與 -k 編號重跑。

| 縮寫 | 完整 SHA |
| --- | --- |
| 初修 | `6eb191dbd11c6d81ce4d16a7216a11bfdc78a195` |
| 服務 | `a370fa9902bc4a0d21b5e294391d103a6573bb08` |
| 轉交 | `f5ca4727fa80b4860eba7eb0357b744ce3261dd2` |
| 提案 | `7b5979b8ee2c85e0da0f85eb6177445187b4e54d` |
| 隔離 | `134b11cde3f773319d1459b01c23a1e1e10d0863` |
| 錯配 | `645b6477433ccea80d3a045e418e2448923bfd87` |
| 測資 | `2c738ab0d574c10dc41ea8a251d3d629eabaf5f2` |
| 反例 | `454766f437d547add23193f5bcdc08f510e1080a` |
| 期間 | `c923259a70ac60f7982d69bdcf83f284e5b1de88` |
| 時序 | `48cc29dff081ac46406e80b23e5c894dc141cf66` |

| 缺口 | 實作與補測提交 | 測試函式 |
| --- | --- | --- |
| G01 | 服務 | O test_g01_g04_preview_capacity_and_remaining_queue |
| G02 | 服務、轉交、期間、時序 | O test_g02_g05_transfer_and_correct_without_rewriting_history、test_g02_g10_successor_cannot_backdate_influence_before_transfer |
| G04 | 服務 | O test_g01_g04_preview_capacity_and_remaining_queue |
| G05 | 服務 | O test_g02_g05_transfer_and_correct_without_rewriting_history |
| G06 | 初修、服務 | A test_g06_crm_shows_the_new_maintenance_owner_after_a_handover、W test_assignment_close_after_successor_and_redelivery |
| G08 | 服務 | O test_g08_g09_missed_calls_and_unapproved_promise |
| G09 | 服務 | O test_g08_g09_missed_calls_and_unapproved_promise |
| G10 | 服務、測資、反例、期間、時序 | A test_g10_nobody_is_credited_with_a_colleagues_evidence、test_g10_activity_outside_the_assignment_or_after_payment、O test_g02_g10_successor_cannot_backdate_influence_before_transfer |
| G11 | 服務、錯配、測資、反例、期間、時序 | A test_g11_a_conversion_needs_a_real_transaction、test_g11_existing_transaction_component_of_another_customer、test_g11_matching_transaction_and_own_evidence_allow_approval |
| G14 | 初修、服務、測資 | A test_g14_a_partial_refund_after_termination_keeps_the_original_ruling、W test_refund_confirmed_reverses_an_approved_conversion |
| G17 | 服務、轉交 | O test_g17_g20_stop_preserves_the_batch_and_trial |
| G18 | 服務、轉交 | A test_g18_changed_campaign_explains_the_missing_comparison |
| G19 | 初修 | A test_g19_a_returned_draft_does_not_delay_the_corrected_one、O test_g19_live_review_and_approval_still_reserve_effective_time |
| G20 | 服務、轉交 | O test_g17_g20_stop_preserves_the_batch_and_trial |
| G24 | 服務、隔離 | O test_g24_open_complaint_restricts_manual_sales、test_g24_existing_manual_case_cannot_contact_during_complaint |
| G26 | 服務、轉交、隔離 | A test_g26a_the_opportunity_keeps_its_pool_claim、test_g26b_someone_who_lost_the_claim_cannot_open_a_second_sales_case、test_g26_wrong_receipt_and_duplicate_open_do_not_create_cases、O test_g26_current_receipt_is_tenant_bound_and_create_replays |

### 合法前提及拒絕邊界

測資版執行 `run_crm_regression tests/modules/crm/test_crm_{uat,security_automation,ui_contract,contract_worker_http}.py`，71 通過、0 失敗、0 略過。W 的 confirmed_transaction 先建立合成交易，再交 claim_conversion，精確核對租戶、客戶、服務、申辦、契約服務、付款與時間。UAT-008、009 由乙開案及紀錄實際面談，再以 repository fixture 設定後續手動交接給甲。一般商機沒有來源案的轉交命令。O 另走正式來源 transfer，不以手動 fixture 代替 G02。UAT-009 兩人以同筆交易競爭。下列檢查均保留原斷言與錯誤碼。

- 退款沖回由 W 驗事件、原促成人與 reversed，A G14 驗原績效、調整及淨額。
- 已決成交由 UAT-009 和 test_reclaim_after_supervisor_rejection_is_blocked_not_reset_to_proposed 驗 conversion_already_decided。test_claim_conversion_on_a_terminal_opportunity_is_rejected 驗換另一契約仍不可重開，UI test_terminal_opportunity_has_no_allowed_actions 驗終態無動作。
- 自助續約 UAT-002 核准後 approved_salesperson_id 仍為空。UAT-010 成交後補登仍是 late_entry_pending_approval。
- test_sales_cannot_decide_conversion 驗業務無裁定權，test_sales_supervisor_cannot_claim_conversion 驗主管不能主張。

反例版執行 `run_crm_regression tests/modules/crm/test_ux5_attribution_crm_flows.py -k 'g10 or g11' --tb=line`，3 失敗、8 通過、9 未選。開案前活動被核准，另兩案（同事活動、付款後活動）雖拒絕仍寫入冪等收據。期間版在 record_sales_activity 保存當時承辦起點，轉交才重設起點。decide_conversion 限定本人活動發生在起點至實際登錄間、早於成交。證據不足改走失敗交易，只有拒絕稽核，商機、成交、收據及 outbox 等均不動。SyntheticSourceInputs.transaction_at 加查 M01 申辦客戶，跨客戶三例皆用實際存在的另一組合成交易。時序版 O 另測交接前一分鐘與交接當下，並驗越權、跨租戶、舊版本、重送。

### 共用合成交易的時間衝突

期間版另跑 `run_crm_regression tests/modules/crm/test_crm_{uat,security_automation,ui_contract,contract_worker_http}.py tests/modules/crm/test_ux5_attribution_crm_flows.py --tb=line`，83 通過、8 失敗，pytest 退出 1（包裝腳本最後的 tail 退出 0）。同版 CRM 全套 218 通過、8 失敗，退出 1。兩次均為 A 的 G11，合成面談在開案前，先回 422 evidence_insufficient，因而沒進入預期的 409 或核准。G10 三個失敗均已消除。時序版 A.followed 在合成申辦過程用真實 CRM 命令先開案、再面談，之後才設定合成交易時間。測試不模擬歸屬裁定。

同一問題還影響下列共用合成流程。期間版逐套分開執行，0 略過，未改動公司名單、QA 或共用合成檔。

| 命令 | 結果 | 失敗函式 |
| --- | --- | --- |
| run_crm_regression tests/modules/ownership_pool --tb=line | 退出 1，272 通過、2 失敗 | test_c_e01_two_claims_are_ruled_once_and_both_stay_on_record、test_f_n01_a_returned_customer_is_redeveloped_and_only_the_new_deal_is_credited |
| run_crm_regression qa/test_ux_v4_crm.py --tb=line | 退出 1，5 通過、2 失敗 | test_failed_upgrade_preserves_original_contract_and_entitlement、test_revoked_consent_blocks_outreach_on_existing_assignment |

四案中 apps/api/src/longhao_platform/synthetic_seed.py 的 _follow_up 先建立商機，再以 s.now 減兩小時填 occurred_at。onboard_customer 又沿用流程開始時的 s.now 作為公司接受與付款時間。四案首次指定本人核准皆回 422 evidence_insufficient，未抵達後續驗收。修正邊界限合成流程，不能允許開案前面談取得成交。

在時序版以 Python 3.12 於兩個獨立行程分別跑下列記憶體探針。公司名單 2 通過、20 未選，QA 2 通過、5 未選，各退出 0，均無失敗或略過。僅定位用途，不計入正式回歸。未將記憶體修改寫入共用檔。兩處改動需 Supervisor 核對該檔的 write_scopes。

```python
import inspect, sys, yaml, pytest
yaml.SafeLoader = yaml.CSafeLoader
from longhao_platform import synthetic_seed as seed

for func in (seed._follow_up, seed.onboard_customer):
    source = inspect.getsource(func).replace(
        "iso(s.now - timedelta(hours=2))", "iso(datetime.now(timezone.utc))"
    ).replace(
        "out.update(_follow_up(s, customer, salesperson))",
        "out.update(_follow_up(s, customer, salesperson))\n        s.now = datetime.now(timezone.utc)",
    )
    exec(source, vars(seed))
# 分別選用其中一組參數
args = ["tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py", "-k", "returned_customer or two_claims_are_ruled"]
# args = ["qa/test_ux_v4_crm.py", "-k", "failed_upgrade or revoked_consent"]
sys.exit(pytest.main(["-q", "--tb=line", "-p", "no:cacheprovider", *args]))
```

### 本輪整套複驗

沿用上方 Python 3.12、PYTHONPATH 及 run_crm_regression 定義，各套獨立執行。期間版→時序版只變更 A、O 測試，時序版→`216a6c3cfb1bf2f8cce1b709d44eeb212e109fce` 只改提案及本文，服務程式完全相同。

| 版本 | 命令 | 結果 |
| --- | --- | --- |
| 時序 | run_crm_regression tests/modules/crm --tb=line | 退出 0，227 通過、0 失敗、0 略過，含 jsdom |
| 216a6c3c | run_crm_regression tests/modules/crm/test_crm_{uat,security_automation,ui_contract,contract_worker_http}.py tests/modules/crm/test_ux5_opportunity_flows.py -k 'uat_002 or uat_003 or uat_008 or uat_009 or uat_010 or refund_confirmed or sales_cannot_decide or supervisor_cannot_claim or reclaim_after_supervisor or terminal_opportunity or g02_g10' --tb=line | 退出 0，16 通過、0 失敗、0 略過、181 未選 |
| 216a6c3c | python scripts/validate_docs.py | 退出 0，14 模組、321 操作、253 驗收案例、182 追蹤列 |
| 216a6c3c | python scripts/validate_contracts.py | 退出 0，321 操作、634 schema、76 事件、584 正例、597 反例 |
| 期間 | run_crm_regression tests/modules/analytics --tb=line | 退出 1，379 通過、1 失敗、13 xfailed、0 略過。唯一失敗為 test_ux5_remaining_product_gaps.py:1396 的 test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering，聯絡命令 422，歸 UX5-KPI-DEV-27 |

本輪新增阻礙為公司名單及 QA 的四個合成交易時序案例，與上述分析失敗無關。尚未交 Claude 獨審、未有候選 CI 或合併。取得共用合成流程修改範圍後，修正前述兩個時間，再複驗整套。符合條件時交 Claude 首輪一次列全問題和同類反例。UX5-KPI-DEV-27 合併後以一般合併同步 dev，新版重新驗證、獨審與 CI。母卡兩項正式驗收仍保留。

### G10 付款邊界複驗（UX5-ATTRIBUTION-DEV-16）

基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，前版 `0321bf2b1f0d24262ce52f549d54e1a983e139cc`，實作與測試版 `8f9e8dbb8c9cf88e609b26b7d2416789f33760f3`。本輪為 owner 自查，尚未送獨審。

前版加上 A 的 at_payment、payment_before_open 後執行 `run_crm_regression tests/modules/crm/test_ux5_attribution_crm_flows.py -k g10_activity --tb=line`，退出 0，4 通過、18 未選。活動與付款同時、付款早於開案均拒絕，除拒絕稽核外零寫入。既有期間檢查使開案前成交不可能取得合格活動，故移除 service.decide_conversion 改採付款意向時間的分支。source_policy、synthetic_sources 與 W 的 transaction_at 統一回傳單一時間或 None，採契約生效與付款較早者，再與既有上游時間取早。未改公開 HTTP、事件、資料庫或正式政策。

以下沿用上方 run_crm_regression，附加 --tb=line。先合跑公司名單與 QA 發生 11 個收集錯誤（退出 2），分開重跑得到下表。各套均 0 略過。

| 8f9e8dbb 命令 | 退出碼 | 結果 |
| --- | --- | --- |
| run_crm_regression tests/modules/crm | 0 | 229 通過，含上述 4 例和 jsdom |
| run_crm_regression tests/modules/ownership_pool | 1 | 272 通過、2 失敗，同上 C-E01、F-N01 |
| run_crm_regression qa/test_ux_v4_crm.py | 1 | 5 通過、2 失敗，同上 failed_upgrade、revoked_consent |
| run_crm_regression tests/modules/analytics | 1 | 379 通過、1 失敗、13 xfailed，同上 UX5-KPI-DEV-27 的 historical_crm_contact_outcomes |
| python scripts/validate_docs.py && python scripts/validate_contracts.py | 0 | 文件與契約通過，321 操作、634 schema、76 事件、584 正例、597 反例 |

以前述探針兩個檔案合併選取，使用 `-k 'returned_customer or two_claims_are_ruled or failed_upgrade or revoked_consent'`。前版原始測資退出 1，4 失敗（422）、25 未選。8f9e8dbb 原始測資見整套結果。8f9e8dbb 僅於記憶體套用上述兩處時間修正後退出 0，4 通過、25 未選。仍須 Supervisor 擴充範圍至 apps/api/src/longhao_platform/synthetic_seed.py 後落地複驗。未變更共用檔、原斷言或母卡驗收。

## 共用時間修正落地與逐項複驗

本節取代前述「待擴充 synthetic_seed.py」的狀態。基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，前版 `6484326502a959b34fbf6f3512c833f082dd821a`，程式版 `84256006defef47d486f6bd253ba57989df9a16a`。修改前執行 `git diff origin/dev...origin/codex2/ux5-ledger -- apps/api/src/longhao_platform/synthetic_seed.py`，LEDGER `c1fe12e65abaefa108af65c4320450ae910574b8` 僅涉及匯入、財務、支出及 run，未重疊。只在 _follow_up 建立商機後取 UTC 面談時間，onboard_customer 有 salesperson 時待面談完成再更新 s.now。無業務的路徑、產品判定及測試斷言均未改。沒有新增契約或 migration，未發布欄位仍見原契約提案。

沿用上方 run_crm_regression。以下同一命令前版退出 1（13 過、4 失敗、34 未選），程式版退出 0（17 過、34 未選）。公司名單與 QA 四案均轉綠。A:218–257 的 before_assignment、after_payment、at_payment、payment_before_open 仍全部拒絕，除稽核外快照不變。

```sh
run_crm_regression tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py qa/test_ux_v4_crm.py tests/modules/crm/test_ux5_attribution_crm_flows.py -k 'returned_customer or two_claims_are_ruled or failed_upgrade or revoked_consent or g10 or g11' --tb=line
```

依本文「修正與驗證對照」的基準與測試名稱逐項回查。下列各項均在 CRM 全套執行，G03 與 #619 已修的 G07 亦保留原回歸。

| 編號 | 程式版驗證結果 |
| --- | --- |
| G01、G04 | 預覽六筆無寫入，容量 1+2 後三筆待派，再派完不重複 |
| G02、G05 | 轉交只移交承辦與待辦，原指派、歸因與批次不變。更正後原分母 1、有效分母 0 |
| G06 | 舊結束事件晚到、重送皆保留新維護人 |
| G08、G09 | 送審待同意，不計促成。三次未接通仍只計數，審核角色、上限和冷卻期未核定 |
| G10、G11 | 本人事前活動及相符交易可核准，同事證據、時間不合、缺件或異客交易均拒絕 |
| G14 | 撤約退款保留原促成人、成功 1，調整後淨 0 |
| G17、G18 | 假設與試算差異可查，多條件同變不直接歸因 |
| G19、G20 | 退回版本不佔排程，送審或已核准仍限制。停派阻擋新案，舊批不動 |
| G24、G26 | 已投影高優先客訴阻擋銷售，認領敗方不能另開，商機可回查認領 |

下表各路徑分開執行 `run_crm_regression <路徑> --tb=line`，預期失敗另計。

| 路徑 | 退出碼 | 結果 |
| --- | --- | --- |
| tests/modules/ownership_pool | 0 | 274 過 |
| qa/test_ux_v4_crm.py | 0 | 7 過 |
| qa/test_ux_v4_uat.py | 0 | 1 過 |
| qa/test_ux_v4_finance.py | 0 | 6 過 |
| qa/test_synthetic_world.py | 0 | 16 過 |
| tests/diagnostics/test_ux5_bonus_refund_chain.py | 0 | 2 過 |
| tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py | 0 | 20 過 |
| tests/modules/bonus/test_ux5_bonus_subflow_behavior.py | 1 | 8 過、1 失敗、11 xfailed |
| tests/modules/crm | 0 | 229 過 |
| tests/modules/analytics | 1 | 379 過、1 失敗、13 xfailed |

另執行 `python scripts/validate_docs.py`、`python scripts/validate_contracts.py`，均退出 0。文件 253 案、182 追蹤列，契約 321 操作、634 schema、76 事件、584 正例、597 反例。

### 範圍外失敗與接回條件

- **獎金 G7 屬分支回歸**。以 git archive 解出上述 origin/dev，在獨立目錄跑同一獎金檔全套，退出 0（8 過、12 xfailed）。加 `-k gap_g7 -rx` 單案退出 0，原本進入 M12 未重算的 SpecGap。前版 64843265 單跑 `-k gap_g7 --tb=line` 已退出 1，本版 `-k gap_g7 --tb=short` 同樣退出 1，均 1 失敗、19 未選。本版在 tests/modules/bonus/test_ux5_bonus_subflow_behavior.py:1343 裁定即回 422 evidence_insufficient，未進入 M12 斷言。
- 該檔 196–200 行先不帶業務跑至 accepted，再直接呼叫 _follow_up，略過 synthetic_seed.py:175 的時鐘更新。付款在第 171 行沿用舊 demo.now。唯讀追蹤 service.py:685 的裁定區域變數，UTC 2026-12-27 成交界線 16:20:19.923246，開案 16:20:26.748213，面談 16:20:26.950020，登錄 16:20:26.963642。依 service.py:680–682 正確拒絕。請 Supervisor 協調獎金測試負責人於第 196–198 行沿用 onboard_customer 的 salesperson="sales" 與 stop_after="accepted"，移除第 199 行額外面談，保留付款、爭議及重算斷言後複驗。此為待驗建議，未修改該檔。
- **分析為基準既有失敗**。在同一基準目錄執行 `run_crm_regression tests/modules/analytics/test_ux5_remaining_product_gaps.py -k g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering`，退出 1（1 失敗、44 未選）。與本版相同，第 1396 行缺 contacted_at 與通路，回 422，歸 UX5-KPI-DEV-27。
- 本輪未改上述兩檔。獎金 G7 未解除，暫不建立候選或交審。解除後重跑並普通推送，交 Claude 首輪列全問題與同類反例。DEV-27 合併後依原指示普通合併 origin/dev 並重新驗證、獨審與 CI。正式畫面、公開接線與兩項驗收仍歸 UX5-ATTRIBUTION。

## G7 共用面談路徑修正與交審前回歸

基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。在 `03f2a21d4ae85a5382c7c08612065782042fddf8` 重跑下表獎金檔加 `-k gap_g7`，退出 1（1 失敗、19 未選，M10 裁定 422 evidence_insufficient）。核對直接呼叫端後，撤回上節修改獎金測試的建議。程式版 `8b4a5924d6bc04ecfd3de3d5e2aa44d13dce3f38` 將 synthetic_seed.py 的時鐘更新由 onboard_customer 移到 _follow_up 成功登錄面談之後。一般申辦與 BonusPlatform.onboard_paid_with_disputed_conversion 都在下次付款前取得更新時間。未改獎金檔、G10/G11 判斷或斷言。原命令加 `-rx` 退出 0（1 xfailed、19 未選），已到達 M12 爭議解除後未重算的原有缺口。

下表沿用上文 `run_crm_regression <路徑> --tb=line`，每列獨立執行，無略過。合成交易只驗證本機流程。

| 路徑 | 退出碼 | 實測 |
| --- | --- | --- |
| tests/modules/bonus/test_ux5_bonus_subflow_behavior.py | 0 | 8 過、12 xfailed，與基準相同 |
| tests/modules/crm | 0 | 229 過 |
| tests/modules/ownership_pool | 0 | 274 過 |
| qa/test_ux_v4_crm.py qa/test_ux_v4_uat.py qa/test_ux_v4_finance.py qa/test_synthetic_world.py tests/diagnostics/test_ux5_bonus_refund_chain.py tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py | 0 | 52 過 |
| tests/modules/analytics | 1 | 379 過、13 xfailed、1 失敗，與上節基準相同的 test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering，歸 UX5-KPI-DEV-27 |

`python scripts/validate_docs.py` 與 `python scripts/validate_contracts.py` 均退出 0，數量同上節。無新增 migration、公開請求欄位或畫面，未執行瀏覽器與外部驗收。母卡接回位置及待核定政策同本文首節與契約提案。分析全綠、同版 CI 和 Claude 獨審仍待確認。

## PR #678 首次完整 CI 退回後的契約修正

基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。上一候選 `dae8aace09cf26963c49e4ee133aab3915a758c7` 的 [GitHub 工作紀錄](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52138603893/job/161221971717) 顯示 contracts-and-documentation 的模組測試步驟失敗。QA 579 過、18 失敗，分析 379 過、13 xfailed、1 失敗。其餘五項工作成功只適用該舊版。此次來源為 CI，尚無 Claude 獨審結論。

| 觸發 | 定位與修正 | 反例及結果 |
| --- | --- | --- |
| 商機案件讀寫共 15 案違反 additionalProperties | http.py 的 M10Controller.handle 直接送出 ServiceResponse.data。ux_sources.py 的 _case_data 隔離 G02、G09、G14 欄位與 transfer 動作，活動和商機也套用公開投影 | 原 QA 使用 FastAPI 組合與現行 OpenAPI，修正版原 15 案過。G14 保留公開原歸屬與成功數，另從服務層驗證退款與淨額 |
| 來源清單 2 案多出 workloads，規則 1 案多出 hypothesis、stop | list_source 與 _rule_data 同時處理清單、單筆及 simulation.examples。source_cohorts 與 _kpi 覆蓋個人及批次，G18 的原因仍只提供主管 | 原 3 案過。G17、G20 檢查試算及停止後公開欄位，行銷仍看不到 G18 明細 |
| 未發布命令及重送可能跨越公開邊界 | service.py 的 attribution_preview() 只供明確呼叫的內部服務使用。原服務拒絕提案輸入。_run_command 在取得原收據後才交 _command_data 投影，不改寫收據 | test_ux5_opportunity_flows.py 的 test_published_contract_rejects_proposal_writes_and_projects_shared_receipts 驗證拒絕、零業務變更、跨介面重送、個人統計。test_ux5_attribution_crm_flows.py 的 G26 另驗公開 422、內部 201、錯誤認領及重複 409 |
| 分析歷史快照第一筆聯絡回 422 | tests/modules/analytics/test_ux5_remaining_product_gaps.py:1396 未傳 contacted_at 等事實。前述基準同案已失敗 | 仍失敗。UX5-KPI-DEV-27 負責補齊事實與暫緩日期。未改分析、未放寬聯絡檢查或既有 QA 斷言 |

以下沿用本文 run_crm_regression，均加 `--tb=line`，無 skip。舊版與 CI 的 18 個 pytest node ID 排序後 diff 退出 0。可用下列命令選出同一批案例。

```sh
gh run view 52138603893 --job 161221971717 --log-failed | cut -f3- | cut -c30- > /tmp/ux16-521386.log
run_crm_regression $(awk '/^FAILED qa/{print $2}' /tmp/ux16-521386.log) qa/test_ux_v4_crm.py --tb=line
```

- 舊候選執行 `qa/test_ux_v5_opportunity.py`，退出 1，85 過、18 失敗。
- `0f9f1ba4012f2ed6bcb46787dfb93603ebb18f66` 完成公開投影。隨後 `cd63e589142580c95a51a1a7e2f7535d37a2682a` 補服務層及公開拒絕測試，未改產品碼。第一輪 tests/modules/ownership_pool 退出 0，274 過。tests/modules/crm 退出 0，230 過。
- `f2c629691d17806209ed96bcf0c4da364b12eae4` 集中商機投影並補巢狀欄位測試。上述 18 案加 CRM QA 7 案退出 0，25 過。`tests/modules/crm/test_ux5_opportunity_flows.py -k 'published_contract or g01_g04 or g08_g09 or g17_g20 or g02_g05'` 退出 0，5 過、122 未選。之後僅改文件。
- `1927832c09d54bc8253510b8efa9deb3db099737` 執行 `tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering`，退出 1，公司名單 22 過，分析 1 失敗。
- 第一輪公開投影版另跑 `qa/test_ux_v5_opportunity.py qa/test_ux_v4_crm.py`，退出 0，110 過。`tests/modules/analytics` 退出 1，379 過、13 xfailed、1 失敗，僅上述同案。最終程式版 f2c62969 重跑 `tests/modules/crm`，退出 0，230 過。
- `python scripts/validate_docs.py`、`python scripts/validate_contracts.py` 均退出 0，321 操作、634 schemas、76 事件、584 正例、597 反例。未改共用 API、事件、migration 或畫面。服務投影限制見 [增量提案](../../../database/proposals/ux-v5/attribution/crm-attribution-contract.md)。此次沒有啟動瀏覽器或外部驗收。PR #678 新候選須由 Claude 獨審及同版 CI 驗證，母卡接回範圍不變。

## PR #678 同步 #684 後的回歸與重新交審

舊候選 `580fe6a5c5964ddc82082c5283398b519593c382` 的 [CI 52149002298](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52149002298/job/161255283330) 有一項失敗。Antigravity 對該版的核准只保留為歷史。原工作樹無已追蹤檔案修改，既有 apps/admin/node_modules 連結未提交。以舊候選為第一父版本，正常合併 `origin/dev` 的 `2a3368bcf5ddd06321de397378f39c1f663351a5`（含 `a3738cf1d39b7f32742c4e476238ffb0b3c0000b` 及 #619），產生 `09ab7aaaadbd90d3a1472f53d75c2aab42538a39`。相對 dev 的 15 檔均在本卡範圍內。合併未改 CRM 程式與測試，以下驗證後只補本文。

原反例為 `tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering`。舊版第一筆 interested 在 synthetic_seed.py 的 call 收到 422，錯誤欄位為 contacted_at。#684 補上 contacted_at、channel、need_summary 及 deferred 的 next_step_due_at。相同命令現已驗到收據反序後歷史仍依序顯示 interested、deferred、declined。本卡未重套分析修正或放寬斷言。

沿用上文 run_crm_regression，以 python3（3.12.3）執行，將 --tb=short 替換為 --tb=line。下表每列獨立執行，除首列前後對照外均為合併版，無 skip。預期失敗另列。

| run_crm_regression 參數 | 退出碼 | 結果 |
| --- | --- | --- |
| tests/modules/analytics/test_ux5_remaining_product_gaps.py -k g6_g9_historical | 1 → 0 | 舊版 1 失敗、44 未選，合併版 1 過、52 未選 |
| tests/modules/crm | 0 | 230 過，包含本文 G01–G11、G14、G17–G20、G24、G26 對照、公開契約重送及 jsdom |
| tests/modules/ownership_pool | 0 | 274 過，含 PG 認領競爭及租戶隔離 |
| tests/modules/analytics | 0 | 388 過、13 xfailed |
| tests/modules/bonus/test_ux5_bonus_subflow_behavior.py | 0 | 8 過、12 xfailed |
| qa/test_ux_v5_opportunity.py qa/test_ux_v4_crm.py qa/test_ux_v4_uat.py qa/test_ux_v4_finance.py qa/test_synthetic_world.py tests/diagnostics/test_ux5_bonus_refund_chain.py tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py | 0 | 155 過，包含前輪 18 個公開契約反例 |

`python3 scripts/validate_docs.py` 與 `python3 scripts/validate_contracts.py` 均退出 0，涵蓋 321 操作、634 schemas、76 事件、584 正例、597 反例。未新增 migration 或正式 HTTP 欄位。上限、冷卻期與審核角色仍待核定。Antigravity 前輪提醒 _comparison_limits 在同月多客群可能額外列出跨群 multiple_changes，留母卡正式整合時確認。UX5-ATTRIBUTION 仍接回公開契約、實際畫面、跨模組及外部驗收。本機未跑瀏覽器或外部服務。新候選需重新審查，保留 Claude 獨審要求，資格及容量交由原生入口核定。同版完整 CI 由 PR 觸發，結果另見候選紀錄。

## UX5-ATTRIBUTION-DEV-17｜撤約後退款的期間回歸

本節更新 [UC-12 工作包](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) §4 的工程證據。前文各輪結果保留在當時版本。本卡修正 G14 的合成月結及退款提案測試在淺層取碼時使用的基準，未修改正式認列、佣金、歸屬、QA helper、HTTP、事件、資料庫或畫面。無 migration 或回填。

- 分支 `codex/ux5-attribution-dev-17`，基準 `origin/dev` **`04403c090d633c0a865cdd1f23fa7d3928461351`**（含 #678、#665）。
- [G14](test_ux5_attribution_crm_flows.py) 修正 `3b2bc291a57cd660dcc82108658064320413b069`，加入[期間回歸](test_ux5_attribution_refund_periods.py) 後的測試版 **`35f404f706b407243f6d86b1616fe3eb446cddfc`**。至舊候選 `483c9324` 僅補本文。完整檢查退回後新增第四檔，見下方 #692 回歸。最終 head、快速檢查與交審版本見同一 PR 及本卡 handoff。兩次 checkpoint 均未交審。
- 2026-12-28 UTC 原案退出 1。原 `Desk.month_close` 取 `[2026-12-01, 2027-01-01)`，新契約只認列 TWD 125（`--showlocals --tb=long` 的 `_closed.recognized`）。`test_ux5_attribution_crm_flows.py:59` → `qa/test_ux_v4_finance.py:94` → `synthetic_seed.py:84`，在預覽即中止，未到歸屬斷言。

```text
SeedError: finance-operator POST  /finance/refunds/preview -> 409
code = refund_allocation_exceeds_source
detail = refund exceeds original recognition balance
retryable = false
```

`synthetic_seed.close_month` 把 `_month(s.now)` 送往 M14 及 M12。M14 `recognition.select` 依服務期間交集按日計算，`traceability.validate_refund_allocations` 依原認列餘額限制已賺取沖回。比照 [公司名單 C-E03](../ownership_pool/test_ux5_attribution_subflow_behavior.py)，只有月結使用 [earned_refund_window](../../../qa/test_ux_v4_finance.py) 的四週輸入。實際截止時間、服務規則及核決程序不變。

### 呼叫盤點與斷言

在基準與測試版各核對 `git grep -niE 'month_close|close_month|_month\b|seed_app|recogn[i]|revenue|earned|refund|reversal|reversed|approve_and_send|send_callback|termination_request|\.terminate\(|認列|退款|沖回' -- tests/modules/crm`。A、O、W 沿用 DEV-16 縮寫。

| 入口 | 判斷與結果 |
| --- | --- |
| A `test_g14_a_partial_refund_after_termination_keeps_the_original_ruling` | 原組唯一先認列再退已賺取款項的案例。S01 成交、主管核定、四週月結，離開 context 後撤約。按原 `recognition_id` 預覽 500、`earned=500`、異人覆核、假供應者執行、500 回呼 `accepted`。公開原成交 ID、approved、促成人、成功 1 保留，不洩漏提案欄位。內部 `attribution_preview()` 核對同一退款與成交、reversed、原與有效分母均 6、成功 1、沖回 1、淨成功 0。 |
| 新檔 `test_interrupted_refund_close_restores_the_next_calendar_run` | 每日兩次 `Desk.month_close`。首次使用同一 helper，第二次刻意走一般曆月。空白合成世界以實際 POST 建立收入批次，只在收集覆核證據的 `desk.asset` 注入中斷。確認原函式身分已還原，再按不同 ID 從 GET /finance/revenue-runs 讀回兩組起訖。這五例驗證輸入與隔離，完整退款另跑下表的 G14。 |
| W `test_refund_confirmed_reverses_an_approved_conversion`、`test_refund_confirmed_for_unknown_contract_is_a_no_op` | 直接送 `finance.refund_confirmed` 至 consumer，核對一次沖回、重送去重與未知契約。沒有收入批次或退款申請。 |
| `test_crm_uat.py` 兩個 UAT-011 終止事件、`test_ux5_paid_renewal.py` 的 nonrenewal、`termination.py` | 前三處均為 `refund_evaluation_required=False`。共用 notice 只傳旗標與終止證據。續期付款不做認列。O 的 registered termination 驗停止招攬，`test_published_contract_rejects_proposal_writes_and_projects_shared_receipts` 驗公開欄位隔離。均不套用期間。 |
| 範圍外比對 | 公司名單 C-E03 是先退後撤，已限月結套用 helper。C-N01、C-E01、F-N01、F-E05 只讀獎金或受領人。DEV-13 文件內的舊 G14 是歷史反例。財務 QA 的 platform 已套用 helper，另驗超額 409、原交易不變、供應者零新增提交與回呼去重。未修改這些入口。 |

### 日期對照與可重跑命令

每格都是獨立行程跑同一 G14，全程經合成身分、行程內 TestClient、正式 M10/M14 命令與回呼。固定時鐘只用於本機比對，採 [LEDGER 的臨時時鐘套件](../finance/ux5-ledger-difference.md) `time-machine==3.6.0`，未新增專案相依。失敗均為上述預覽 409。每次明選一案，均零略過、零未選、零 xfail。

| UTC 起日 | 基準結果／退出碼 | 測試版結果／退出碼 | 修正後不含迄日 | 中斷後下一次一般月結 |
| --- | --- | --- | --- | --- |
| 2024-02-29 | 1 敗／1 | 1 過／0 | 2024-03-28 | 02-01 至 03-01 |
| 2025-02-28 | 1 敗／1 | 1 過／0 | 2025-03-28 | 02-01 至 03-01 |
| 2026-12-31 | 1 敗／1 | 1 過／0 | 2027-01-28 | 12-01 至次年 01-01 |
| 2027-01-01 | 1 過／0 | 1 過／0 | 2027-01-29 | 01-01 至 02-01 |
| 2027-04-30 | 1 敗／1 | 1 過／0 | 2027-05-28 | 04-01 至 05-01 |

使用專案虛擬環境 Python 3.12.3、pytest 9.2.0、Node 22.23.5。於各版本根目錄執行，`clock_dir` 指臨時安裝目錄。日期迴圈逐筆讀取 pytest 退出碼。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
G14=tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling
DATES=tests/modules/crm/test_ux5_attribution_refund_periods.py
run_crm_regression() { python3 -m pytest -q -ra --tb=short -p no:cacheprovider "$@"; }
run_crm_regression "$G14"
# 如需重建本機固定時鐘環境
# clock_dir=$(mktemp -d)
# python3 -m pip install --target "$clock_dir" time-machine==3.6.0
run_g14_day() {
  PYTHONPATH="$clock_dir:$PYTHONPATH" python3 -c '
import sys, time_machine, pytest
with time_machine.travel(sys.argv[1]+"T08:00:00+00:00", tick=True):
    sys.exit(pytest.main(["-q","-ra","--tb=short","-p","no:cacheprovider",sys.argv[2]]))
' "$1" "$G14"
}
for day in 2026-12-31 2027-01-01 2024-02-29 2025-02-28 2027-04-30; do
  run_g14_day "$day"
  echo "$day exit=$?"
done
```

下表每列以 `run_crm_regression` 加所列參數獨立執行。除標示外版本為 `35f404f7`，各列有重疊，不加總。全部 0 skip、0 xfail，無收集錯誤。FastAPI 兩則棄用警告，固定時鐘另有 pytest 已匯入套件的 assertion rewrite 警告。

| 驗收／命令參數 | 通過 | 失敗 | 未選 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| `"$G14"`，原基準 → `3b2bc291`，未換時鐘 | 0 → 1 | 1 → 0 | 0 | 1 → 0 |
| `"$DATES"`，新增五例，提交前與測試版內容相同 | 5 | 0 | 0 | 0 |
| `tests/modules/crm` 完整實跑 387.74 秒，含上述六例及 S11 jsdom | 235 | 0 | 0 | 0 |
| `qa/test_ux_v4_finance.py::test_earned_refund_window_restores_calendar_close_after_interruption` | 5 | 0 | 0 | 0 |
| `qa/test_ux_v4_finance.py` 含上述五例與 UC16 超額拒絕 | 11 | 0 | 0 | 0 |
| `tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py::test_c_e03_refund_and_termination_only_add_an_adjustment` | 1 | 0 | 0 | 0 |
| `tests/modules/ownership_pool/test_ux5_{attribution_subflow_behavior,recorded_gap_fix,pool_policy_lifecycle}.py` | 64 | 0 | 0 | 0 |
| `tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 1 | 0 | 49 | 0 |
| `tests/modules/analytics/test_ux5_improvement_handoff_http.py::test_submit_without_target`（G16 負例） | 1 | 0 | 0 | 0 |
| `tests/modules/ux5_ledger/test_ux5_subflow_behavior.py::test_fixed_b_n01_an_annual_prepayment_is_not_earned_in_its_first_month` 與同檔 `::test_b_n01_forty_days_across_two_closes_reconcile_to_the_payment` | 2 | 0 | 0 | 0 |
| 下方另抽 DEV-13 文件反例，非 CRM 套件。G27 過，G12、G13、G15 仍敗 | 1 | 3 | 25 | 1 |

```bash
python3 -c '
from pathlib import Path
from tempfile import TemporaryDirectory
import sys, pytest
md = Path("tests/modules/ownership_pool/ux5-attribution-subflow-behavior.md").read_text()
with TemporaryDirectory() as tmp:
    path = Path(tmp) / "test_uc12.py"
    path.write_text(md.split("```python\n")[1].split("```")[0])
    sys.exit(pytest.main(["-q", "-ra", "--tb=short", "-p", "no:cacheprovider", "--rootdir=.", str(path), "-k", "g12 or g13 or g15 or g27"]))
'
```

### PR #692 完整檢查退回後的退款提案回歸

舊候選 `483c93246d73a1cf0aeacc69bf93283753849e60` 的 [run 52318781277，job 161807866281](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52318781277/job/161807866281) 首次失敗在 `ux5-uat` 第 21 步 `Run built admin and UX5 module Node and DOM tests`。Node 共 3745 過、1 敗、0 略過，退出 1。[CI](../../../.github/workflows/ci.yml) 的淺層取碼缺少退款基準，舊測試第 34 行把舊補丁套到已變動的 HEAD，五個 DOM 案例都還沒開始。

```text
error: patch failed: apps/admin/src/screens/finance.tsx:9
error: apps/admin/src/screens/finance.tsx: patch does not apply
Error: Command failed: git apply --include=apps/admin/** --whitespace=error
```

DEV-FIX-8EEC1887D0A0D0D6 釋出[退款提案測試](../refund/ux5-refund-candidate.test.mjs)給本卡。沿用上述基準與舊候選，只從 [#696](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/696) 的 `f8b97abcba7bae21aa2c34558159f4f5ac1f529b` 取這一檔，`git rev-parse "$source_sha:$refund"` 及 `git hash-object "$refund"` 均為 `f63017c820089142751616409ccd9adbaace5c5e`。下表測試版為舊候選加此 blob，兩個 CRM 測試檔不變。未合併 #696，退款說明文件仍歸原卡，未動產品、CI、補丁或 QA helper。

- 移除 `hasBase` 及 HEAD 退路。`cat-file` 只決定從本庫或 origin 取碼。暫存庫以 `--depth=1` 抓取 `423b9079a68d6175e3a73fc34d47acb5d93732ae`，核對 FETCH_HEAD 與 tree `1461d856180e6071b4fe34615fdc1ccf76a953fe` 後才匯出其 admin 子樹。
- 兩種歷史深度都先驗補丁 SHA-256 `5ec5e3269009bf1fb2d5023bca74ad5f26589151e5865c0a51ca4587a120b61c`。三組正例以 `GIT_TRACE2_EVENT` 各觀察到七個不同路徑執行 `git hash-object --no-filters`，結果全符補丁 index。涵蓋 finance 的 RefundDraft、TraceDetails、api，finance_control 的 RefundApproval、types，以及 screens 的 finance、operations。
- Node 22.23.5、Git 2.43.0。以下在各 checkout 根目錄執行 `node --test "$refund"`。失敗列各為一個檔案載入失敗，零個 DOM 案例執行。正例涵蓋 S16.1 取原收據與角色限制、S16.2 版本與證據單次送出、未知結果唯讀、退回與拒絕，以及 S16.3 拒付回覆與限制。GitHub HTTPS 列是本機測試，hosted `ux5-uat` 仍待新 SHA 完整檢查。

| 版本與前提 | 通過 | 失敗 | 略過 | 退出碼 | 核對結果 |
| --- | ---: | ---: | ---: | ---: | --- |
| 舊候選，depth=1 | 0 | 1 | 0 | 1 | 重現上述 `finance.tsx:9` 錯誤 |
| 測試版，完整歷史 | 5 | 0 | 0 | 0 | 本庫有基準 |
| 測試版，depth=1，file:// 本機 origin | 5 | 0 | 0 | 0 | 原淺層庫無基準 |
| 測試版，depth=1，GitHub HTTPS origin | 5 | 0 | 0 | 0 | 透過 git-remote-https 取得指定提交，原庫仍無基準 |
| 淺層副本的補丁末尾追加換行 | 0 | 1 | 0 | 1 | `AssertionError [ERR_ASSERTION]: refund proposal integrity`，尚未呼叫 Git |
| 還原副本補丁，origin 改為空 bare 庫 | 0 | 1 | 0 | 1 | `cannot fetch pinned refund baseline 423b9079a68d6175e3a73fc34d47acb5d93732ae` |

每次新版 Node 測試前後分別保存 `checkout_state` 輸出，`cmp` 均退出 0。完整庫保持非淺層，副本保持淺層，HEAD、索引內容與檔案摘要、shallow 及 FETCH_HEAD 均未變。本輪以 `git restore --source="$source_sha" --worktree -- "$refund"` 取檔。以下重現命令使用兩份暫存副本，以便分支前進後仍可比對同一舊版。從含上述提交及 admin 相依的完整庫執行。

```bash
set -e
refund=tests/modules/refund/ux5-refund-candidate.test.mjs
patch_path=database/proposals/ux-v5/refund/refund-lifecycle.patch
source_sha=f8b97abcba7bae21aa2c34558159f4f5ac1f529b
probe=$(mktemp -d)
checkout_state() {
  git rev-parse HEAD --is-shallow-repository
  git ls-files -s | sha256sum
  for component in index shallow FETCH_HEAD; do
    path=$(git rev-parse --git-path "$component")
    if test -f "$path"; then sha256sum "$path"; else echo "$component absent"; fi
  done
}
check_refund() (
  cd "$probe/$1" || exit 1
  checkout_state > "$probe/$2.before"
  result=0
  GIT_TRACE2_EVENT="$probe/$2.trace" node --test "$refund" || result=$?
  checkout_state > "$probe/$2.after"
  echo "$2 exit=$result"
  cmp "$probe/$2.before" "$probe/$2.after" && test "$result" = "$3"
)
git clone --no-checkout --local . "$probe/full"
git -C "$probe/full" checkout --detach 483c93246d73a1cf0aeacc69bf93283753849e60
git clone --depth=1 "file://$probe/full" "$probe/shallow"
for mode in full shallow; do
  ln -s "$PWD/apps/admin/node_modules" "$probe/$mode/apps/admin/node_modules"
done
check_refund shallow old 1
git show "$source_sha:$refund" > "$probe/full/$refund"
cp "$probe/full/$refund" "$probe/shallow/$refund"
check_refund full full 0
check_refund shallow shallow 0
git -C "$probe/shallow" remote set-url origin https://github.com/ajoe734/longhao-advisory-ops-platform.git
check_refund shallow ghshallow 0
printf '\n' >> "$probe/shallow/$patch_path"
check_refund shallow corrupt 1
git -C "$probe/shallow" restore --worktree -- "$patch_path"
git init --bare --quiet "$probe/empty.git"
git -C "$probe/shallow" remote set-url origin "file://$probe/empty.git"
check_refund shallow unavailable 1
```

本輪沿用上方 `run_crm_regression`、`run_g14_day` 和五個固定日期，各列有重疊，均無 xfail。基準以 `git archive origin/dev` 解至獨立目錄。CRM 全組耗時 366.72 秒，含原有 S11 jsdom 測試，只有一則 Starlette TestClient 棄用警告。

| 版本與命令 | 通過 | 失敗 | 略過 | 未選 | 退出碼 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 基準 `run_crm_regression "$G14"`，預覽 409 `refund_allocation_exceeds_source` | 0 | 1 | 0 | 0 | 1 |
| 測試版 `run_crm_regression "$G14"` | 1 | 0 | 0 | 0 | 0 |
| `run_g14_day "$day"`，五日各跑一案 | 5 | 0 | 0 | 0 | 各 0 |
| `run_crm_regression "$DATES"`，中斷與下一次曆月 | 5 | 0 | 0 | 0 | 0 |
| `run_crm_regression qa/test_ux_v4_finance.py::test_earned_refund_window_restores_calendar_close_after_interruption` | 5 | 0 | 0 | 0 | 0 |
| `run_crm_regression qa/test_ux_v4_finance.py` | 11 | 0 | 0 | 0 | 0 |
| `run_crm_regression tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py::test_c_e03_refund_and_termination_only_add_an_adjustment` | 1 | 0 | 0 | 0 | 0 |
| `run_crm_regression tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 1 | 0 | 0 | 49 | 0 |
| `run_crm_regression tests/modules/crm` | 235 | 0 | 0 | 0 | 0 |

### UC-12 交付沿革與剩餘工作索引

下列四個 merge 均在本次基準內。歷史來源為原卡工作包、各 PR、同卡 `show` 的 candidate／reviewed／merge 欄及本文前段，首輪審查可由各列定位。

| 來源 | 獨審候選 → merge | 交付與退修邊界 |
| --- | --- | --- |
| [DEV-13 #503](../ownership_pool/ux5-attribution-subflow-behavior.md) | Claude `4f0e3d54c7bb0befc6c52005cb7090cf4a7c605e` → `cd25ea24ffd08972b46bbf59b096714790803c0f` | 六正常、二十例外對照，22 個新測試。G01–G27 原始缺口中，文件探針當時 29 敗，G16 另測；不能把舊介面直接當現況。 |
| [DEV-14 #524](../ownership_pool/ux5-recorded-gap-fix.md) | Antigravity2 `50799a558383067ab2ca866082a523b886a8d5de` → `b5437d063c807591f95df925000bb54d2dda9246` | G25 由舊認領 201 改為 409，依新測試保留原版本、歷史及競爭證據。原探針已無可認領列可取。 |
| [DEV-15 #629](../ownership_pool/ux5-pool-policy-lifecycle.md) | Claude `0424944b823af2c21a15cf865da050ff74995554` → `11b71a98245df5eada29bdf0d4fb805ab79a22a2` | `ad9f8f62` 的 B1–B5、M1、M3 與混合批次修正見該文 §2。M2 的 S12.4 宿主錯誤處理仍待接回。 |
| DEV-16 [#678](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/678) | Antigravity `d96f159f6661b2ab6c278c98ecf13edc03973e34` → `e387f25eb416adcd5584625d7ddde341617442c0` | 前文保留交易證據與時序修補。CI `dae8aace` 的 18 個公開欄位反例由投影隔離處理，`580fe6a5` 的分析聯絡輸入由 #684 接回。#665 改為按日認列後，本卡補 G14 月底前提。 |

A、O、W 的完整測試名見上文「DEV-16 本輪提交與逐案測試索引」。P 指 DEV-13 的 `test_ux5_attribution_subflow_behavior.py`，L 指 DEV-15 的 `test_ux5_pool_policy_lifecycle.py`。N 為 N01，E 為同子流程例外。以下「內部」只涵蓋服務層，公開欄位、命令、重送與事件仍須按 [M10 提案](../../../database/proposals/ux-v5/attribution/crm-attribution-contract.md) 及 [M11 提案](../../../database/proposals/ux-v5/attribution/pool-evaluation-contract.md) 經 steward 整合。

| 缺口／流程 | 現行證據 | 剩餘工作與責任 |
| --- | --- | --- |
| G01 A-N | O g01_g04 預覽分群、承接量且零派案 | 內部 workloads，母卡接 S12.1 分層與容量 |
| G02 A-N/E01 | O g02_g05、g02_g10 轉交待辦，保留原指派，拒絕交接前補登 | 內部 transfer，母卡接轉交原因與原案 |
| G03 A-E01 | A g03a/b、O g03、L g03b/B2/B3 驗離職拒派、撤權與非空區間 | PEOPLE、OPPORTUNITY 與母卡驗正式離職事件及代理交接 |
| G04 A-E02 | O g01_g04 容量 1+2，三筆待派，補派不重複 | 內部 capacity，待接正式承辦來源 |
| G05 A-E03 | O g02_g05 更正後原分母 1、有效 0 | 內部 confirmed_duplicate，待公開申請、異人覆核及原因 |
| G06 A-N | A g06、W assignment_close_after_successor_and_redelivery，晚到結束事件不覆蓋現任 | SUBSCRIPTION 接正式事件、重放與持久化 |
| G07 B-N/E01 | #619 O contact_results_carry_their_own_facts、P b_n01/b_e01，暫緩須有約定，停止聯絡後須重新同意 | OPPORTUNITY、母卡驗 S11.2 原案恢復及必要通知隔離 |
| G08 B-E02 | O g08_g09、P b_e02，未核准承諾不能推薦或計促成 | 內部送審，待核角色、解除與重新同意 |
| G09 B-E03 | O g08_g09、P b_e03，未接通只計次，原批不重置 | 上限、冷卻期及自動處置待核 |
| G10 C-E01 | A g10、O g02_g10、P c_e01，本人事前證據及異人裁定，拒絕他人或逾時活動 | 母卡接真實證據選取、爭議補件及凍結 |
| G11 C-N/E02 | A g11、P c_e02，交易或客戶不符拒絕，付款待查後沿原主張續辦 | SUBSCRIPTION、LEDGER 接申辦、有效契約與付款權威投影 |
| G12 C-E01 | DEV-13 原探針仍敗，爭議時已建三列，狀態 approved、業務獎金 0 | UX5-BONUS 於裁定前保留、裁定後重算，核對 M12 `_compute_lines` |
| G13 C-N | 原探針仍敗，換截止時間後同一認列出現兩批，各 26.25 | UX5-BONUS 在 `create_commission_run`／`run_calculation_job` 驗跨批防重 |
| G14 C-E03 | A g14 及新檔涵蓋撤約後退款，P c_e03 涵蓋先退後撤，W 驗沖回事件去重 | 本卡修測資。母卡接 S12.2 原始／調整／淨額，BONUS 與 LEDGER 驗原批一次追調 |
| G15 D-N/E01–03 | P d_n01/d_e03 驗完整分母及小樣本。原探針仍缺 expected_contribution、realized_contribution、customer_results | UX5-KPI 接凍結預期、成本暫估、未知實績、樣本限制與品質下鑽 |
| G16 D-N 步驟 5 | `test_submit_without_target` 實回 not_connected、work_id 為空 | UX5-KPI 接 `analytics.http.improvement_ports` 真實責任人與恢復 |
| G17 E-N/E02 | O g17_g20 提案假設與模擬差異，P e_e02 保留舊版 | 內部 hypothesis、examples，母卡接 S11.3 人工抽查誤判 |
| G18 E-E01 | A g18、P e_e01，多重變動不作直接歸因 | 母卡核對同月多客群 `_comparison_limits` 可能額外列出跨群差異 |
| G19 E-E02/E03 | A g19、O g19、P e_e02/e_e03，排除退回版，保留送審及核准版時序 | 母卡驗未來生效、回復、歷史批次 |
| G20 E-E03 | O g17_g20 停新派且舊批不變 | 內部 stop，待接核定版本恢復與逐案更正 |
| G21 F-E01 | L g21、P f_e01，有效年約阻擋回收，正式拒絕未來時間 | 母卡接多約聯集時間軸與正式服務同步 |
| G22 F-E02 | L g22/B4/B5、P f_e02，正式核對生效與現行核定版，草稿只模擬 | 政策待核，保留歷史引用 |
| G23 F-E02 | L g23、mixed_batch，模擬候選及原因，預覽與執行邊界一致 | M11 公開結果尚缺候選細節，母卡接 S12.4 |
| G24 F-E03 | L g24/B1/M3 限制未知即阻擋，O g24 已投影高優先客訴阻擋開案與聯絡 | UX5-SERVICE 接真實客訴及退款限制，OPPORTUNITY 與母卡驗中性狀態和解除後重查 |
| G25 F-E04 | DEV-14 `test_a_resumed_service_refuses_the_outdated_claim`、L g25、P f_e04，服務恢復拒絕舊認領，競爭只留一人 | 復訂連續性、再中斷起算及畫面提示待核 |
| G26 F-N/E04/E05 | A g26、O g26、P f_n01/f_e05，拒絕敗方與偽造收據，認領本身不計獎 | 內部來源與承辦引用，母卡接真實後續介入及前任歷史 |
| G27 C-N/F 效益 | #665 `6cedab03d3c9bda14ef764d2d8a70116c26b909a`，舊年約探針已過，跨兩期 40 天合計 3757 | UX5-LEDGER 保留正式財務來源、退款分攤及認列證據，仍需對帳與驗收 |

### 母卡接回與驗收門檻

母卡 UX5-ATTRIBUTION 保留 UX5-FOUNDATION、UX5-OPPORTUNITY 相依與 [26 案逐案證據](../ownership_pool/ux5-attribution-subflow-behavior.md)。沿用 [UX4-CRM 與 #619 對照](ux5-opportunity-acceptance.md)，依 [UC-12](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) 逐步驗正常、阻擋、退回與恢復。以下路由均為候選入口，本次沒有 S12 正式畫面驗收。

| 畫面與流程 | 工程接回點 | 母卡仍須驗證的狀態 |
| --- | --- | --- |
| S12.1 A1–5、B1–4 | `/crm/worklists`，串 S11.2 分層預覽、分派、聯絡、轉交與分母更正 | 待分派、無可用承辦、轉交中、更正申請、讀取失敗 |
| S12.2 C1–5、F7 | `/crm/opportunities/:id`，OpportunityDetail 仍有手填 ID。須由原案帶入交易與活動，拆分來源、維護、承辦、促成及受領，接補證、裁定與 UC-15/16 原批 | 待確認交易、爭議、補證、生效後退費、裁定權限不足、計獎政策未核定 |
| S12.3 B5、D1–5、E1–5 | `/crm/funnel`，接整批比較、貢獻下鑽、品質與 S11.3 修訂、回復 | 成熟、未成熟、資料缺漏、小樣本或不可比、不同來源合計 |
| S12.4 F1–6、A5 | `/ownership/pool`、`/ownership/transfers`，接預覽、正式回收、唯一認領及原機會。核對 `operations.tsx` 的 CompanyPoolContent.claim 仍攔截錯誤，須接回 409/412/503 分類及重查 | 有效自助、只可模擬、仍有年約、受限待處理、認領衝突或服務更新 |

- UX5-SUBSCRIPTION 保留 M10/M11/M14 正式事件消費及持久化接合。DEV-FIX-2B0E7D8C6C906E9E 負責合法寫入範圍移交與現役入口支援。觀察期、品質門檻、獎金率、扣回、回收及寬限須由具名業務治理核定，未核定維持版本化配置、模擬或禁用。
- [#692](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/692) 快速檢查通過後交 Claude 獨審，首輪列全四檔問題與同類反例，退修逐項接續本節。舊版核准及 CI 不沿用。快檢不執行 `ux5-uat`。核准後由派工器在同一 SHA 跑一次[完整檢查](../../../config/ci-check-policy.json)，六項必要工作全過才合併。
- 合併後由 DEV-FIX-8EEC1887D0A0D0D6 普通合併 origin/dev 並核對同一 blob，僅留文件及盤點，記錄合併版本與 `ux5-uat` 結果後再交 Claude。#625、#677、#681、#688、#691、#673 等由各 owner 同步並重驗，新 SHA 重新獨審。保留 audit [#677](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/677) 的 `e4ed46af5d36b0e502c6dc15199ef5ec41008e47` 與四檔，不代推、重跑、簽核或整合。
- `operational_acceptance_sha` 留待母卡合併後在母卡 merge SHA 驗證。`ux_v5_acceptance_report` 須附同版 1440×900 繁中 Windows 瀏覽器、共用狀態、欄位與 CTA、越權／跨租戶、過期版本、結果未知及恢復、原件與副作用，以及 [E2E-03、E2E-06](../../../project/reviews/2026-12-15-ux5/e2e-acceptance-plan.md) 跨模組證據。本機合成回歸未驗正式 PG、外部供應者或業務政策，兩鍵均未代填。

### DEV-17 驗收對照

| 項目 | 依據與結果 | 未驗或接回 |
| --- | --- | --- |
| 1 原錯 | 基準 A G14，125 元不足沖回 500，409／退出 1。修正後同案退出 0 | 只調整合成期間 |
| 2 呼叫盤點 | 見呼叫表與 git grep。A 唯一同類準備已沿用 QA helper | 其餘事件與一般月結保留 |
| 3 金額與歸屬 | 日期表五次完整 G14 及 P c_e03，核對原決定、一次沖回和淨額 | 公開調整欄位仍待整合 |
| 4 中斷還原 | 新檔五次實際 M14 前後讀回，加 QA helper 五例，均退出 0 | 無跨案共享時鐘 |
| 5 完整回歸 | CRM 235 過，無新增略過或預期失敗，其他卡的三個反例獨立列示 | S11 與退款提案 S16 僅驗 jsdom |
| 6 範圍及審查 | A、期間回歸、本文與退款提案測試共四檔。`git diff --check origin/dev`、`python3 scripts/validate_docs.py`、`python3 scripts/validate_contracts.py` 均退出 0，358 操作、702 schema、82 事件、653 正例、664 反例 | 最終 diff、快速檢查見 PR，獨審及同版完整 CI 由候選流程記錄 |
| 7 母卡責任 | G01 至 G27 與四畫面索引保留原分工及相依 | 正式契約、畫面、跨模組與兩項驗收仍由母卡接回 |
