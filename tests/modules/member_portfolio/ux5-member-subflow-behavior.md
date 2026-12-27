# UX5-MEMBER-DEV-10｜UC-09 與 UC-10 六條子流程逐案行為驗證

> 目前結果見文末 DEV-13 接續兩輪退修後的離線差異表。前文保留各輪當時結果。

接回 [UX5-MEMBER](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 第 4 節。規格另據 [S09_1.txt](../../../docs/ux-v5/text/S09_1.txt)、[S09_2.txt](../../../docs/ux-v5/text/S09_2.txt)、[S10_1.txt](../../../docs/ux-v5/text/S10_1.txt) 與 [S10_2.txt](../../../docs/ux-v5/text/S10_2.txt)。第二輪交審，退修項目見「退修處理」。母卡、原候選與外部驗收都沒有變動。

**結果：二十案都有實際測試，17 案由本卡新增，3 案引用既有測試，這些測試全數通過。對照設計，2 案已符合，18 案仍有產品缺口。缺口共 23 項，其中 7 項需修改、16 項為缺，以 strict xfail 重現，不算通過。**

**後續更新：G5 已由 [UX5-MEMBER-DEV-11](ux5-recorded-gap-fix.md) 修正，G4 已由 [UX5-MEMBER-DEV-12](ux5-recorded-gap-fix.md#ux5-member-dev-12修正-g4資料過期後負責顧問仍可查看受限的工作區) 修正，兩者的測試都改為一般通過案例，斷言不變。剩餘 21 項缺口（22 例 xfail），其中 5 項需修改、16 項為缺。除另行標示 DEV-11 或 DEV-12 者外，本檔內容是 DEV-10 交審時的紀錄。**

判定標準：設計要求的行為或畫面資訊只要有一項不存在，該案就列為缺或需修改，即使其餘行為已經通過測試。

本卡只新增本檔與 [test_ux5_member_subflow_behavior.py](test_ux5_member_subflow_behavior.py)，沒有修改產品程式、契約產生檔、`registry.json` 或 `ci.yml`。

## 版本

- 分支 `claude2/ux5-member-dev-10`，基準 `origin/dev@0d05083221ad4597baebe8fded78601e0ca85200`，已含 `7331a9172a4889f2afbeb2a98c6e69bc5f372ba5`。
- 測試檔最終內容在 `41c72f178c336ed06df8fc42daa5b4b26213de0a`。之後只修改本檔，因此下方結果都適用於候選。
- 最終候選 SHA 記在 handoff 與 PR。請以 `git rev-parse HEAD`、遠端分支與 PR head 三方核對。
- 交審前 dev 前進到 `b799d46a`，沒有改動會員專屬組合或決策模組，所以不併入。另以 HEAD 與該版合併後的內容分兩段重跑本卡測試檔，同樣是 18 通過、24 xfail。

## 退修處理

候選 `cba7d38939880ac2f9640c83531b7daffc7fbfa0` 由 Antigravity2 退修。

| 項目 | 舊版 | 修正 | 重現結果 |
|---|---|---|---|
| F1：09-A-E02 | 標為已符合，漏列外部參照的申請與查詢 | 新增 G21，改列缺，並掛到 09-A-N01 步驟 3。原測試保留，範圍限本系統請求 | 申請 404、查詢 404，狀態停在 `source_required` |
| F2：10-B-E02 | 標為已符合，沒有對應 G13 | 改列缺並關聯 G13，註明測試只驗到 M09 交付層 | 沿用 G13 的測試，顧問的決策資料沒有送達或閱讀時間 |
| 同一標準複查其餘 4 個「已符合」 | 09-B-E02、10-A-N01 也缺少設計要求的顯示 | 新增 G22、G23，兩案改列需修改。09-C-E02 維持。10-B-E01 補上隔離清單的斷言後維持 | 見缺口表 |

## 二十案對照

測試名稱省去 `test_`。未註明檔案者在本卡測試檔。「已驗行為」只指測試實際斷言的內容。

| 案例 | 判定 | 測試 | 已驗行為 | 缺口 |
|---|---|---|---|---|
| UX5-UC-09-A-N01 | 需修改、缺 | `uc09_a_n01_one_reference_receives_decisions_and_an_analyst_still_has_to_act` | 授權與綁定各留一筆稽核與事件，只產生一個參照。參照屬於本人、本契約與指定顧問。新決策只開案，不自動簽署或發送 | G1、G2、G21（步驟 3） |
| UX5-UC-09-A-E01 | 缺 | `uc09_a_e01_without_consent_nothing_starts_and_the_same_contract_continues_after_it` | 未授權時綁定與決策都被拒，資料零增加。主管與其他會員不能代為授權。補齊後同一契約續行 | G3 |
| UX5-UC-09-A-E02 | 缺 | `uc09_a_e02_a_lost_reply_is_settled_by_the_original_request`（已建立、未送達兩種） | 只驗本系統的綁定請求：回應遺失後，以原請求取得結果。換鍵重試、同鍵改內容或換角色都不會產生第二個參照 | G21 |
| UX5-UC-09-B-N01 | 需修改、缺 | `uc09_b_n01_stale_data_stops_only_the_private_advice_and_nothing_old_returns` | 過期後只停專屬建議，會員仍看到原快照與時點。獨立契約與共用研究照常。更新後只收新決策，舊決策不補發 | G6、G7（G5 已由 DEV-11、G4 已由 DEV-12 修正） |
| UX5-UC-09-B-E01 | 缺 | `uc09_b_e01_both_sources_stay_on_record_and_no_older_or_pool_source_replaces_them` | 兩份來源與時點都保留。較舊資料、投資公司 pool 與他人資料都不能取代 | G8 |
| UX5-UC-09-B-E02 | 需修改 | `uc09_b_e02_fresh_data_without_a_valid_consent_stays_restricted` | 新資料不能取代授權，新授權也不能省略資料確認。兩者齊備才恢復 | G22 |
| UX5-UC-09-C-N01 | 缺 | `uc09_c_n01_withdrawal_stops_every_private_use_and_nothing_else` | 撤回後停止綁定、顧問檢視、新舊決策、待發訊息與私人報告。獨立契約、共用報告與歷史證據不變。重新授權不回溯 | G9 |
| UX5-UC-09-C-E01 | 缺 | `uc09_c_e01_nobody_can_clear_the_evidence_from_the_workspace` | 五種角色都不能從工作區刪除授權與來源歷史。逐類保留的判斷另見既有 [test_ux5_privacy_requests.py](../recovery/test_ux5_privacy_requests.py) 的 `delete_conflicts_and_safe_case_projection` | G10 |
| UX5-UC-09-C-E02 | 已符合 | `uc09_c_e02_consent_cannot_restart_a_terminated_service_but_a_new_contract_can` | 契約終止後不能重新授權或綁定。新契約使用新的工作區、授權與參照，舊參照仍無效 | 無 |
| UX5-UC-10-A-N01 | 需修改 | `uc10_a_n01_a_signed_private_advice_reaches_only_its_member` | 引用適用的共通研究，簽署綁定該決策與投組，只發給本人一次。其他會員與未指派的分析師讀不到。下一筆決策要重新簽署 | G23 |
| UX5-UC-10-A-E01 | 缺 | `uc10_a_e01_research_that_no_longer_fits_cannot_be_cited` | 方向不符的研究不能引用。可不採用決策，或以新研究重新簽署，時間不倒填 | G11 |
| UX5-UC-10-A-E02 | 需修改 | `uc10_a_e02_a_change_before_sending_holds_the_advice_until_new_advice_is_signed` | 送出前客戶資料改變，待發建議停止。原簽署紀錄不變，只有重新簽署的新建議會送出 | G7 |
| UX5-UC-10-B-N01 | 缺 | `uc10_b_n01_delivery_reading_adoption_and_execution_are_separate_facts` | 結果未知時查原訊息，不重送。已接受、送達、閱讀、採納與成交各自呈現。未採納不產生待辦 | G12 至 G14 |
| UX5-UC-10-B-E01 | 已符合 | `uc10_b_e01_advice_addressed_to_someone_else_is_blocked_until_it_is_corrected` | 錯戶事件被擋且不建案，並列入研究主管的隔離清單。更正後只有本人可讀，他人讀取遭拒並留稽核 | 無 |
| UX5-UC-10-B-E02 | 缺 | `uc10_b_e02_an_unread_advice_is_delivered_and_never_sent_again` | 只驗 M09 交付層，由交付作業員查詢：送達未讀不是失敗，也不重送。閱讀回執不改變原送達時間。S10.2 的顧問畫面看不到這些狀態 | G13 |
| UX5-UC-10-B-E03 | 缺 | 既有 [test_ux5_execution_outcome_http.py](test_ux5_execution_outcome_http.py) 的 `unconfigured_provider_stays_unknown_and_never_mutates_or_produces_profit`，以及 [test_ux5_execution_outcomes.py](test_ux5_execution_outcomes.py) 的 `no_statement_or_unverified_source_never_promotes_self_report` | 本人表示已下單時只列自述。沒有證據時，成交與損益都是未知 | G15 |
| UX5-UC-10-C-N01 | 缺 | 既有 `verified_execution_is_distinct_from_self_report_and_hides_internal_identifiers`、`access_control_matches_existing_binding_reporting_and_publication_checks`（HTTP 檔）與 `business_requires_separate_reader_permission_and_never_reuses_reporting`（outcomes 檔） | 資料完整時依期間、入出金與成本計算損益，並附來源參照。商業用途需要另一份許可 | G15 至 G18 |
| UX5-UC-10-C-E01 | 缺 | `uc10_c_e01_missing_costs_withhold_the_total_until_the_source_completes_them` | 缺成本或入出金時列出缺項，不給總損益。來源補正後以同一方法計算 | G15 |
| UX5-UC-10-C-E02 | 缺 | `uc10_c_e02_a_service_only_consent_never_opens_commercial_analysis` | 許可只含服務時，商業用途不讀取對帳單，也不帶出數字或自述。另有商業許可才開放，撤銷後關閉 | G15、G16 |
| UX5-UC-10-C-E03 | 需修改、缺 | 既有 `correction_replays_full_history_and_cancellation_never_resurrects_fills`（outcomes 檔，700 變 -400）與 `correction_surfaces_version_and_change_without_any_frontend_recomputation`（HTTP 檔） | 更正使獲利變虧損時，保留原版、版本鏈與差額。已取消的成交不會復活 | G15、G19 |

引用的既有測試已逐項核對斷言，沒有重寫。[qa/test_ux_v4_member_portfolio.py](../../../qa/test_ux_v4_member_portfolio.py) 與 [qa/test_ux_v4_member_research.py](../../../qa/test_ux_v4_member_research.py) 也已核對，涵蓋綁定重驗、私人決策隔離與會員研究的指派。G20 跨六條子流程，不列在單一案例。

### 使用替身的範圍

- **UC-10-C 四案與 UC-10-B-E03 的可信成交**：對帳單由測試替身提供，只證明判讀規則。正式來源不存在（G15），所以真實實績列為未驗，須等 UX5-DELIVERY 與可信來源。
- **UC-10-B-N01 的採納回報**：已發布的決策不會進入會員工作區（G12）。該案由 `workspace_decision` 依真實的決策、報告與發布紀錄補一筆讀取資料，才能驗回報規則。送達與閱讀則來自正式路徑。
- **其他合成來源**：持倉快照、訊息供應商與身分。研究、覆核、簽署、發布與交付都走既有合成環境的正式入口。

## 驗收條件的核對位置

| 條件 | 測試與斷言 |
|---|---|
| 從正式入口走到終態，不改寫儲存 | 業務變更只經 HTTP、簽章回呼與背景作業，測試只讀儲存內容。上節的替身例外 |
| 權限 | 每條子流程都有未授權角色遭拒：09-A-N01、09-B-E01、09-C-N01、10-A-N01、10-B-N01、10-C-E01 |
| 版本 | 09-A-E02 以舊版本重試，回 412 |
| 稽核與副作用次數 | `Portfolio.adds` 比對參照、綁定、稽核、事件、決策、簽署、發布、交付、實際發送與後續待辦共十類的增量，未列出的必須為零 |
| 恢復後不補發 | 09-B-N01、09-C-N01、10-A-E02 恢復後再執行背景作業，發送次數不變 |

## 缺口

重現單項：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --runxfail \
  tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py -k <測試名稱>
```

「實際輸出」取自 `--runxfail` 的失敗訊息。未註明目錄的檔案在 `apps/api/src/modules/member_portfolio/`。標 **C** 者會動到共用契約 `api/build_contracts.py` 及其產物，須排定單一寫入者。

| 編號 | 測試 | 判定 | 實際輸出 | 設計要求 | 位置與建議修正範圍 |
|---|---|---|---|---|---|
| G1 | `uc09_a_n01_gap_the_contract_operator_sees_the_activation_status` | 缺 | 403 `MEMBER_WORKSPACE_FORBIDDEN` | 09-A 步驟 1：契約營運開啟啟用案 | `service.py` `_authorize_reader`、`_visible`。只給啟用狀態，不給持倉。**C** |
| G2 | `uc09_a_n01_gap_an_external_reference_belongs_to_one_member` | 需修改 | 200，兩位會員共用 `synthetic-member-agent-01` | S09.2：不可共享其他客戶的專屬 reference | `service.py` `_bind_source` 只核對來源的客戶，沒有查參照是否已被使用。正式儲存需唯一限制 |
| G3 | `uc09_a_e01_gap_a_member_can_decline_and_the_choice_is_kept` | 缺 | 409 `AUTHORIZATION_NOT_FOUND` | 09-A 例外 1：客戶可選擇不提供，由契約承接人評估 | `service.py` `_set_authorization` 的空用途分支 |
| G4 | `uc09_b_n01_gap_the_advisor_still_sees_the_restricted_workspace` | **已由 DEV-12 修正** | 修正前 404 `MEMBER_WORKSPACE_NOT_FOUND`。修正後 200、`source_stale`，撤回後仍為 404 | 09-B 步驟 2：分析師確認受影響的建議 | `service.py` `_visible_status`，見 [DEV-12 說明](ux5-recorded-gap-fix.md#ux5-member-dev-12修正-g4資料過期後負責顧問仍可查看受限的工作區) |
| G5 | `uc09_b_n01_gap_staff_see_which_source_expired_and_when` | **已由 DEV-11 修正** | 修正前 `source_stale`，`portfolio` 與 `source_history` 為空。修正後兩者都有來源與時點 | 09-B 步驟 1：標明過期資料 | `service.py` `_status`、`detail`，見 [DEV-11 說明](ux5-recorded-gap-fix.md) |
| G6 | `uc09_b_n01_gap_staff_can_ask_the_member_to_update_the_data` | 缺 | 404，可用操作只有 `bind_member_portfolio_source` | S09.1：請求資料更新 | `http.py`、`service.py` 新命令與通知。**C** |
| G7 | `uc09_b_n01_gap_affected_decisions_are_marked_without_an_action`（過期、資料變更兩種） | 需修改 | `source_block` 為空。過期時案件仍為 `opened`，可用操作仍含 `supplement` | 09-B 步驟 1 標明受影響建議，10-A 例外 2 由分析師重新判斷 | `decision/service.py` `_view` 沒有核對來源，要等有人操作才標示 |
| G8 | `uc09_b_e01_gap_contradicting_sources_hold_new_advice` | 缺 | 狀態 `active`，新決策回 202 | 09-B 例外 1：核定可信基準後才恢復 | `ports.py` `MemberSourceSnapshot` 只有雜湊，沒有可比對的部位。須先定義矛盾判斷與核定人 |
| G9 | `uc09_c_n01_gap_the_contract_side_is_asked_about_the_remaining_service` | 缺 | 契約作業員與主管的待辦都是空的 | 09-C 步驟 4：判斷剩餘服務可否履行 | `member_portfolio.changed` 沒有接收者。須與 M02 協調 |
| G10 | `uc09_c_e01_gap_a_deletion_request_reaches_the_responsible_role` | 缺 | 五種角色都是 403 `PRIVACY_ACCESS_DENIED` | 09-C 例外 1：交資料權利案件處理 | `recovery/composition.py` 的 `GovernancePorts` 預設關閉。與 [UX5-OPS 的缺口表](../recovery/ux5-ops-subflow-behavior.md) 一併處理 |
| G11 | `uc10_a_e01_gap_the_analyst_sees_why_the_research_does_not_fit` | 缺 | `formal_research` 為空，沒有該報告或原因 | 10-A 例外 1：高亮不適用引用 | `decision/research.py` `find_shared` 直接略過不符者。**C** |
| G12 | `uc10_b_n01_gap_a_published_advice_can_be_answered_by_its_member` | 缺 | 會員 feed 有該建議，工作區決策為空，回報採納得 404 `MEMBER_DECISION_NOT_FOUND` | 10-B 步驟 3：會員自願回報採納 | `synthetic.py` `register_decision` 沒有產品呼叫端。須由 M05、M08 的事件建立讀取資料 |
| G13 | `uc10_b_n01_gap_the_advisor_sees_the_delivery_stages` | 缺 | 決策只有七個欄位，沒有送達或閱讀時間 | S10.2：分階顯示回執 | `service.py` `_decision_view`，需要 M09 的唯讀介面。**C** |
| G14 | `uc10_b_n01_gap_the_advisor_can_open_a_follow_up` | 缺 | 403 `forbidden`，客服以相同內容可建立 | 10-B 步驟 5：有明確問題時建立服務後續 | `service_cases/service.py` `_authorize_case_create`。也可改為轉交客服，由產品決定 |
| G15 | `uc10_b_e03_gap_a_verified_source_is_connected` | 缺 | `no_provider` | 10-B 步驟 4：核對實際執行 | `contracts_entitlements/plugin.py` 第 95 行沒有傳入 `executions` |
| G16 | `uc10_c_n01_gap_commercial_analysis_has_its_own_consent_and_entry` | 缺 | 授權回 422 `MEMBER_REQUEST_INVALID`，讀取用途固定為 `service` | 10-C 步驟 5 與例外 2 | `http.py` `PURPOSES`、`get_execution_outcome`。用途文字須先由資料權責核定。**C** |
| G17 | `uc10_c_n01_gap_the_result_shows_a_return_beside_the_model_and_pool` | 缺 | 沒有報酬率、模型與 pool 欄位 | 10-C 步驟 2：各口徑分欄 | `execution_view.py` `project`、`outcomes.py`。計算方法待核定 |
| G18 | `uc10_c_n01_gap_staff_can_report_a_data_discrepancy` | 缺 | 404，顧問沒有可用操作 | S10.2：提出資料差異 | 同 G6。**C** |
| G19 | `uc10_c_e03_gap_the_original_figure_stays_beside_the_corrected_one` | 需修改 | 損益 -600，差額為空，沒有原版 700 | 10-C 例外 3：展示原版與修正版 | `execution_view.py` `project` 只給差額，期間改變時差額也不計算 |
| G20 | `uc09_and_uc10_gap_the_dedicated_service_has_its_own_measures` | 缺 | 13 項指標都沒有啟用時間、資料覆蓋率與撤回落實時間 | 六條子流程的效益／品質 | `analytics/domain.py` `DEFINITIONS`。先定義資料來源與分母。**C** |
| G21 | `uc09_a_e02_gap_an_external_reference_request_can_be_traced` | 缺 | 申請與查詢都是 404，狀態仍為 `source_required`，可用操作只有 `bind_member_portfolio_source` | 09-A 步驟 3 與例外 2：送出一筆參照建立請求，結果未知時顯示映射待查，並查原請求 | `ports.py` 沒有外部參照的申請與查詢介面，`agent_ref` 只能由快照帶入。`service.py` `_summary` 沒有映射待查狀態，`http.py` 沒有命令與查詢。**C** |
| G22 | `uc09_b_e02_gap_staff_see_fresh_data_that_may_not_be_used` | 需修改 | `authorization_required`，`portfolio` 為空，`source_history` 為空 | 09-B 例外 2：顯示資料新鮮但使用權限不足 | `ports.py` `MemberInputPort` 只能以快照編號查詢，`service.py` `detail` 因此無法顯示新資料的時點。只給來源與時點，不給持倉 |
| G23 | `uc10_a_n01_gap_the_analyst_sees_the_member_snapshot_behind_the_decision` | 需修改 | `member_binding` 只有授權、Profile 與權益的識別及版本，沒有快照。分析師讀會員工作區得 403 | 10-A 步驟 1 與 S10.1：核對資料快照 | `decision/member_portfolio.py` `versions` 沒有輸出已保存的 `source_snapshot_id`，也沒有快照時點。**C** |

G6、G18、G21 的路由是本卡暫定，G17、G20 以欄位或名稱的字詞判斷。若產品採用其他名稱，要同步改寫該案，不能只移除 xfail。G21 目前沒有外部介面可模擬，所以只驗申請、狀態與查詢是否存在。實作後須另加外部已建立但回執遺失的案例，並核對不會產生第二個參照。

## 測試有效性

- **缺口停在正確位置。** 只有專用的 `SpecGap`（`AssertionError` 子類）算缺口，前置步驟失敗會使測試失敗。以 `--runxfail` 執行，24 例都停在 `SpecGap`（G7 有兩例）。
- **缺口可由修復轉為通過。** 以記憶體內替換模擬 G1 至 G5、G8、G19、G21 至 G23 的修復，十項都轉為通過。其餘 13 項沒有模擬。模擬不代表修復方案已核定。
- **通過案例能抓到錯誤。** 以相同方式注入 26 種錯誤行為，25 種至少使一案失敗，包含忽略過期、撤回無效、接受舊決策、重送再次執行、錯戶放行、自述當成交、送達當已讀、錯戶事件不留隔離紀錄與服務許可用於商業分析。
- **沒有抓到的一種**只移除共通研究的方向比對。報告類型與建議動作仍會排除該研究，所以結果不變。整段支持判斷移除時，10-A-E01 會失敗。

---

# UX5-MEMBER-DEV-13｜六條子流程、四個畫面與 G1–G23 全量完成對照

接回 [UX5-MEMBER](../../../project/ux-v5-workpackets/UX5-MEMBER.md)，基準 `origin/dev@5be3f5a444ff74f5df0a9fc0d9a275f8443db629`，分支 `antigravity2/ux5-member-dev-13`。跨模組與共用檔接合包見 [`database/proposals/ux-v5/member/complete-flow.patch`](../../../database/proposals/ux-v5/member/complete-flow.patch)（SHA-256 `0aca2fb3dd7a7c48c376986031fb927e0e60cff63e43d6c7d1cf0664d08219ab`，15 檔，與 44 檔 `write_scopes` 零重疊）與 [`complete-flow-verification.md`](../../../database/proposals/ux-v5/member/complete-flow-verification.md)。

**總結：基準 `5be3f5a4` 原有 21 項未解缺口（22 例 strict xfail）；本卡於 Branch HEAD 直接完成並移除 11 項標記（G1、G2、G3、G6、G8、G16、G17、G18、G19、G21、G22，保留 G4、G5 回歸），餘 10 項跨領域缺口（11 例 strict xfail：G7×2、G9、G10、G11、G12、G13、G14、G15、G20、G23）於隔離套用 `complete-flow.patch` 後全數轉為通過（42/42）。**

## 1. 六條子流程（UC-09-A 至 UC-10-C）完整差異表

| 案例 | 原基準 `5be3f5a4` | Branch HEAD | 隔離套用 `complete-flow.patch` | 剩餘外部／核定邊界 |
| --- | --- | --- | --- | --- |
| UC-09-A-N01（啟用與唯一參照） | 缺 G1、G2、G21 | **已實作**：遮罩啟用狀態、跨會員唯一鎖與 DB `agent_claim`、參照申請／查詢 | **42/42 通過**（含 `onboarding.tsx`、`api/build_contracts.py`、`plugin.py` 注入） | 真實 Pantheon 外部建立／查詢待供應商契約 |
| UC-09-A-E01（未同意不啟動／首次拒絕） | 缺 G3 | **已實作**：首次空用途明確拒絕並留紀錄（不影響雙重拒絕 409 與既有撤回零資格讀取） | **通過** | 無 |
| UC-09-A-E02（回執遺失查原請求） | 缺 G21 | **已實作**：`mapping_pending`、阻擋二次建立（409）、僅查原請求並以 `_latest_reference_requests` 收斂 | **通過**（含 `M02.member_reference_reconcile`） | 外部供應商契約待核驗 |
| UC-09-B-N01（資料過期限制） | G4/G5 已修；缺 G6、G7 | **已實作 G6**（資料更新請求）；G7 維持 strict xfail | **通過**（G7 `decision/service.py` 即時標示 `source_block`） | 過期門檻政策維持 `TBD` |
| UC-09-B-E01（來源矛盾） | 缺 G8 | **已實作**：同時間戳矛盾進入 `source_conflict` 暫停新建議，較新一致快照恢復 `active` | **通過** | 矛盾核定角色維持 `TBD` |
| UC-09-B-E02（資料新鮮但未授權） | 需修改 G22 | **已實作**：`authorization_required` 附 `fresh_source_notice`（僅來源與時點，不含持倉） | **通過** | 無 |
| UC-09-C-N01（撤回停止使用與剩餘履約） | 缺 G9 | 會員側撤回立即停權並保留零回溯與零資格讀取；G9 維持 strict xfail | **通過**（`member_portfolio.changed` 排空入 `WorkItemSource`） | 剩餘服務處理規則待業務核定 |
| UC-09-C-E01（刪除／資料權利交接） | 缺 G10 | 會員側禁止工作區刪除歷史；G10 維持 strict xfail（決定性 UUID5） | **通過**（`cms-operator` 200、其他 5 角色嚴格 403） | 正式保存年限待 OPS-02 |
| UC-09-C-E02（終止後不可重啟） | 已符合 | **回歸通過** | **通過** | 無 |
| UC-10-A-N01（私人簽署與依據快照） | 需修改 G23 | 原行為回歸通過；G23 維持 strict xfail | **通過**（`member_binding` 輸出 `source_snapshot_id`、`source_as_of`） | 與 `UX5-RESEARCH` 正式整合後重驗 |
| UC-10-A-E01（不適用研究標示） | 缺 G11 | 原阻擋引用通過；G11 維持 strict xfail | **通過**（`excluded_research` 顯示原因） | 與 `UX5-RESEARCH` 正式整合後重驗 |
| UC-10-A-E02（送出前資料變更） | 需修改 G7 | 原暫停與新簽署通過；G7 維持 strict xfail | **通過** | 無 |
| UC-10-B-N01（送達／閱讀／採納／成交分離） | 缺 G12、G13、G14 | `consumer.py` 與 `SyntheticDeliveryStageAdapter` 已就緒；G12–G14 維持 strict xfail | **通過**（`publication.created` 投影、分階回執、顧問建客服案） | 真實訊息與成交來源待接 |
| UC-10-B-E01（錯戶隔離） | 已符合 | **回歸通過** | **通過** | 無 |
| UC-10-B-E02（送達未讀不重送） | 缺 G13 | 分階欄位已就緒；G13 維持 strict xfail | **通過** | 無 |
| UC-10-B-E03（無可信成交維持未知） | 缺 G15 | `SyntheticExecutionEvidenceAdapter` 已就緒（未註冊時維持未知）；G15 維持 strict xfail | **通過**（`unavailable != "no_provider"`） | 正式成交來源待供應商 |
| UC-10-C-N01（多口徑、用途隔離、差異回報） | 缺 G15–G18 | **已實作 G16、G17、G18**；G15 維持 strict xfail | **通過** | 報酬公式與商業用途政策 `TBD` |
| UC-10-C-E01（缺成本不造總損益） | 缺 G15 | **回歸通過** | **通過** | 無 |
| UC-10-C-E02（服務授權不開商業分析） | 缺 G15、G16 | **已實作 G16**（雙重許可 + `_analysis_authorized_at`）；G15 維持 strict xfail | **通過** | 商業用途核定待治理 |
| UC-10-C-E03（原版與更正版並列） | 需修改 G19、缺 G15 | **已實作 G19**（原版／前版並列，期間變更不造差額）；G15 維持 strict xfail | **通過** | 正式對帳更正歷史保存待 steward |

## 2. G1–G23 全量狀態矩陣

| 編號 | 基準 `5be3f5a4` | Branch HEAD | 隔離 `complete-flow.patch` | 說明 |
| --- | --- | --- | --- | --- |
| G1 | SpecGap | **通過** | **通過** | `contract_operator`/`contract_supervisor` 遮罩狀態視圖（無持倉／無 `agent_ref`） |
| G2 | SpecGap | **通過** | **通過** | `_ensure_agent_ref_unique` + PG `member_portfolio_agent_claim` 並行唯一鎖 |
| G3 | SpecGap | **通過** | **通過** | 首次空用途拒絕留紀錄；雙重拒絕 409 與撤回零資格讀取不變 |
| G4 | 已修（DEV-12） | **回歸通過** | **回歸通過** | 來源過期後負責顧問可查受限 `source_stale` |
| G5 | 已修（DEV-11） | **回歸通過** | **回歸通過** | 來源過期後顯示過期來源與時點 |
| G6 | SpecGap | **通過** | **通過** | `POST .../data-requests` 記錄資料更新請求（主管與顧問皆可用） |
| G7（2 例） | SpecGap | strict xfail | **通過** | `decision/service.py` `_view` 即時標示 `source_block` 並凍結移交 |
| G8 | SpecGap | **通過** | **通過** | 同時間戳來源衝突進入 `source_conflict` 暫停新建議；較新一致快照恢復 |
| G9 | SpecGap | strict xfail | **通過** | `member_portfolio.changed` 排空至 `WorkItemSource`（撤回零資格讀取） |
| G10 | SpecGap | strict xfail | **通過** | 決定性 UUID5 登記 M14 刪除交接（`cms-operator` 200，其餘 5 角色 403） |
| G11 | SpecGap | strict xfail | **通過** | `decision/service.py` 輸出 `excluded_research` 顯示不適用原因 |
| G12 | SpecGap | strict xfail | **通過** | `publication.created` 投影至會員工作區供本人回報採納 |
| G13 | SpecGap | strict xfail | **通過** | `SyntheticDeliveryStageAdapter` 唯讀呈現 M09 接受／送達／閱讀分階 |
| G14 | SpecGap | strict xfail | **通過** | `service_cases/service.py` 允許 `member_portfolio_advisor` 建立服務後續 |
| G15 | SpecGap | strict xfail | **通過** | `plugin.py` 注入 `SyntheticExecutionEvidenceAdapter`（未註冊維持未知） |
| G16 | SpecGap | **通過** | **通過** | `internal_business_analysis` 雙重許可與 `_analysis_authorized_at` 連續鏈 |
| G17 | SpecGap | **通過** | **通過** | `member_return_bps`（`TBD`）、`model_reference`、`pool_reference` 分欄 |
| G18 | SpecGap | **通過** | **通過** | `POST .../decisions/{id}/discrepancies` 記錄差異不改原件或損益 |
| G19 | SpecGap | **通過** | **通過** | `original_*` 與 `previous_*` 並列呈現，期間不同不計算偽造差額 |
| G20 | SpecGap | strict xfail | **通過** | `analytics/domain.py` + `module_facts.py` 單一 M02 來源（對照 `UX5-KPI-DEV-26`） |
| G21 | SpecGap | **通過** | **通過** | `reference-requests` 申請／查原／`mapping_pending`／`reference_confirmed` |
| G22 | SpecGap | **通過** | **通過** | `authorization_required` 附 `fresh_source_notice`（無持倉洩漏） |
| G23 | SpecGap | strict xfail | **通過** | `decision/member_portfolio.py` + `repository.py` 輸出並持久化 `source_snapshot_id`／`source_as_of` |

## 3. 四個畫面（S09.1–S10.2）狀態與負向互動驗證矩陣

本 VM 限制禁止執行 Playwright／dev server／Docker Compose；四畫面已於真實 `App` + JSDOM（1440×900、繁體中文、`design/tokens.json` CSS 變數靜態稽核）完成離線驗證，實機瀏覽器截圖保留於母卡 `UX5-MEMBER`。

| 畫面 | 已驗證狀態與負向操作 | 證據 |
| --- | --- | --- |
| S09.1 專屬工作區總覽與來源 | `service_inactive`、`authorization_required`（含 `fresh_source_notice` 黃色警示）、`source_required`、`mapping_pending`、`reference_confirmed`、`source_conflict`（紅色警示）、`source_stale`、`active`；顧問與主管皆可見「請求資料更新原因」／「請求資料更新」表單 | `ux5-execution-outcome-panel.test.mjs`、`ux5-source-draft-retention.test.mjs` |
| S09.2 啟用與授權變更抽屜 | `檢視啟用條件` 抽屜、`pending_unknown` 隱藏重複建立並保留 `查原建立結果`、獨立商業分析勾選（標示 `TBD` 可不勾選）、撤回／未知結果重送原鍵與 412 鎖定 | `ux5-execution-outcome-panel.test.mjs`、`ux5-authorization-recovery.test.mjs` |
| S10.1 決策依據與研究限制 | 報告版本證據按需載入、錯版本／私密範圍隱藏、401/403/404 撤權清除證據、遲到回應丟棄；`source_block`／`excluded_research` 由隔離 `complete-flow.patch` 驗證 | `ux5-report-evidence.test.mjs`、`complete-flow-verification.md` |
| S10.2 交付分階、採納與實績對照 | `送達未讀（非失敗）` 等分階 chip、本人自述與可信成交分欄、無來源未知、缺成本不顯示金額、`member_return_bps`（`TBD`）與模型／pool 參照分欄、原版與更正版並列、顧問「提出資料差異」表單、無 `REPORTING` 隱藏查詢入口、409 整頁重載 | `ux5-execution-outcome-panel.test.mjs`（含 `styles.css` 無硬編碼色票靜態檢查） |

## 4. 實跑命令與結果

Python 執行器：`.venv/bin/python`（以 `yaml.SafeLoader = yaml.CSafeLoader` 加速 OpenAPI 解析，全數順序執行）。

| 範圍 | 結果 | 退出碼 |
| --- | --- | --- |
| `tests/modules/member_portfolio/test_ux5_member_postgres_store.py`（`pgserver` PG 16.2） | **27 passed, 0 failed, 0 skipped**（49.95s） | 0 |
| `tests/modules/member_portfolio/test_ux5_execution_outcomes.py` + `test_ux5_execution_view.py` + `test_ux5_execution_outcome_http.py` + `test_ux5_http_preconditions.py`（初跑 54/55，唯一 `partial_withdrawal` 已以 `_analysis_authorized_at` 修正後重跑） | 54/55 初跑＋**2 passed, 0 failed** 重跑（`partial_withdrawal`、`business_requires_separate`，19.47s） | 0 |
| `tests/modules/member_portfolio/test_ux5_recorded_gap_fix.py` | **25 passed, 0 failed, 0 skipped**（259.08s） | 0 |
| `tests/modules/member_portfolio/test_ux5_authorization_recovery.py` | **11 passed, 0 failed, 0 skipped**（於 `task-593` 同批通過） | 0 |
| `tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py`（無 `--runxfail`） | **31 passed, 11 xfailed（strict）, 0 failed, 0 skipped**（402.71s） | 0 |
| `qa/test_ux_v4_member_portfolio.py qa/test_ux_v4_member_research.py` | **10 passed, 0 failed, 0 skipped**（67.46s） | 0 |
| `apps/admin/node_modules/.bin/tsc --project apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null` | **PASS**（`TSC_OK`） | 0 |
| `node --test tests/modules/member_portfolio/ux5-*.test.mjs` | **139 passed, 0 failed, 0 skipped**（19.63s） | 0 |
| `node --test apps/admin/tests/member-portfolio-client.test.mjs` | **3 passed, 0 failed, 0 skipped**（0.40s） | 0 |
| 隔離重建副本 `complete-flow.patch`（tree `809f9bae42d9ef2e97ab5622132ed02fd5f3fe29`） | **42/42 subflow (`--runxfail`)、QA v4 10/10、G9/G10/G21 3/3、contracts parity & validate PASS、tsc PASS** | 0 |

替換程式只存在於執行環境，沒有提交。

## 實跑結果

Python 3.12.3、pytest 9.2.0。命令都先設 `PYTHONPATH=.:apps/api/src`，並加 `-p no:cacheprovider -q -rs`，在前景分段執行。

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py` | 0 | 18 通過、24 xfail、0 略過 |
| 同上，加 `--runxfail -k gap` | 1（預期） | 24 例全部停在 `SpecGap` |
| `tests/modules/member_portfolio` 的其餘 6 個 pytest 檔 | 各 0 | 92 通過、0 略過 |
| `qa/test_ux_v4_member_portfolio.py` 與 `qa/test_ux_v4_member_research.py` | 0 | 10 通過、0 略過 |
| `tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 通過，未登錄清單沒有本卡檔案 |

DEV-11 修正 G5 後，第一列改為 19 通過、23 xfail、0 略過，退出碼仍為 0。各檔的重跑結果見 [DEV-11 說明](ux5-recorded-gap-fix.md#實跑結果)。DEV-12 修正 G4 後為 20 通過、22 xfail、0 略過，退出碼 0。

模組全套單次執行超過十分鐘的前景上限，因此逐檔執行。單次完整執行以同版 CI 為準。

## 未驗證與接回

- 本卡沒有瀏覽器驗證，也沒有重跑既有 Node 測試。畫面操作留在母卡。
- 外部參照目前由合成快照直接帶入（G21），所以外部端回執遺失與回補映射都未驗。
- 未讀提醒的核定政策、資料更新門檻與計費規則都未定，本卡沒有自訂數值。
- `execution-outcome` 路由沒有列在 `api/openapi.yaml`，修正 G16 時一併處理。
- 缺口表接回 UX5-MEMBER：G1 至 G3、G21 屬 W01，G4 至 G10、G22 屬 W02（G5 已由 DEV-11、G4 已由 DEV-12 修正），G11、G23 屬 W03，G12 至 G15、G17 至 G19 屬 W04，G16、G20 屬 W05。
- 母卡對 UX5-FOUNDATION、UX5-RESEARCH 的相依與正式驗收都保留。


---

## Round 2 退修修正與複驗紀錄（回應 Codex #658）

- 基準（Base SHA）：`origin/dev@5be3f5a444ff74f5df0a9fc0d9a275f8443db629`
- 首輪退修候選：`4a56076f6ff419c0ce003356f7912a2ffc4bb609`（PR #658）
- Round 2 候選 SHA：以 `git rev-parse HEAD` / 遠端 `antigravity2/ux5-member-dev-13` / PR #658 head 三方一致為準
- `complete-flow.patch`：21 檔（與 44 檔 `write_scopes` 零重疊），SHA-256 `604183cd110cb7705c591c70836d348e7a499754189e88675519adb0ff242e75`，`git apply --check` 与 `git diff --check` 皆為 exit 0；隔離樹雜湊 `CLEAN_ROOM_CODE_TREE=baf91b20c26dd2d8bf4350f9c274da6e514b9f72`（重現命令見 [`complete-flow-verification.md`](../../../database/proposals/ux-v5/member/complete-flow-verification.md)）。

### 子流程與缺口修正摘要（UC-09-A 至 UC-10-C／G1–G23）

| 子流程／缺口 | Round 1 問題 | Round 2 修正 | 驗證結果 |
| --- | --- | --- | --- |
| UC-09-A（G2、G21） | DB commit 前先 `create_reference`；PG 缺 `outbox()`；並行 worker 回 `[1,1]` | 先持久化唯一 `request_id` 再發送外部請求；新增 `PostgresRepository.outbox()`；`MemberReferenceReconcileWorker` 僅在 `not result.replayed` 計數 | PG 回滾 0 列且 `create=0`；同鍵重送 `create=1, query=0`；重啟並行 race `[1,0]`、`query>=1`；`pending_unknown` 擋 `POST /portfolio` |
| UC-09-A（G1、G2、統一核驗） | `OTHER_ADVISOR + contract_operator` 雙角色越權；`agent_ref` 歷史未鎖；收據未核 `tenant_id` | `_visible_record` 遮罩隔離；`lookup_binding`/`detail` 讀後重核（`_service_key` 排除動態 `valid_until` 偽 409）；統一申請／綁定／查原核驗；公司 `service_activation` 門檻先於 provider；記憶體與 PG 皆鎖歷史 `agent_ref` | `test_finding2_*`、`test_finding3_*`、`test_dev13_agent_claim_*` 通過 |
| UC-09-B/C（G7、G8、G22） | 未存 `holdings_digest`；新來源自動解除矛盾；撤回期快照可綁定；freshness worker 觸發 `eligibility.contract()` | 儲存 `holdings_digest`；矛盾須明示核定理由解除；`_current_grant_window` 回傳 `last_withdrawal` 擋撤回期與重授權前快照；`MemberSourceFreshnessWorker` 僅做純本地檢查 | `test_finding4_*`、clean-room `qa/test_ux_v4_member_portfolio.py::test_owner_can_discover_and_withdraw_without_service_reads` 通過 |
| UC-09-C（G3、G9、G10） | 首次拒絕與撤回一律登記 delete；M14 缺真實主體；inbox 先標 seen | `consumer.py` 區分首次拒絕（無 M14 delete）、部分撤回（`stop_use`）、終止、明示刪除（`delete`）；handler 失敗不標 seen 支援重試與並行去重；M14 `privacy_request` 持久化真實 `origin.subject_id` 且 HTTP 回應不洩漏 PII | `test_finding5_*`、clean-room G10 `1 passed`、unpatched G10 `1 xfailed (strict)` |
| UC-09-B／UC-10-C（G6、G18） | 空白原因／任意 UUID 200；無補件結案流程；移除 `REPORTING` 仍見 `adopted` | 非空白與原件歸屬檢查；補齊 CAS／冪等補件與結案生命週期；移除 `REPORTING` 遮蔽採納紀錄並擋 `POST /discrepancies`；補 PG 差異寫入／結案重啟實測 | `test_finding6_*`、`test_dev13_agent_claim_*` 通過 |
| UC-10-A/B（G11–G14、G23） | 誤標 `shared`；M13 放寬全域建案與重複開案；缺 `DecisionDetails` 快照與排除原因 | `_resolve_member_publication` 檢查實際受眾與 `portfolio_kind`；M13 限本人負責客戶 `research_question`（201 建案、200 續接同案、200 讀回、錯戶／他類 403）；補 `DecisionDetails.tsx` 顯示 `source_snapshot_id`/`source_as_of`/`excluded_research` | Clean-room `G14_M13_OK 201 200`、`S10_1_DECISION_DETAILS_OK`、`test_ux5_member_subflow_behavior.py --runxfail` 42/42 |
| UC-10-C（G15–G20） | `freshness_window_seconds`/`return_policy_approved` 未生效；商業期間未隔離；原版幣別依新版隱藏；KPI 歷史覆寫 | 強制執行政策與商業同意（禁關閉）；`_analysis_authorized_at` 區分商業期間；`ExecutionOutcomesPanel` 依 `original_currency` 並列原版；接合注入 `benchmarks`；G20 固定歷史 `as_of`、首次綁定啟用、排除首次拒絕、實際落實時間非寫死 ZERO | `test_finding8_*`、`G17_BENCHMARKS_OK model pool`、`G20_ALL_CHECKS_PASSED`、`ux5-execution-outcome-panel.test.mjs` 18/18 |

### Round 2 實跑統計（Python 3.12.3、pytest 9.2.0、Node v22.23.5、PG 16.2）

- **Unpatched HEAD**：
  - `test_ux5_member_subflow_behavior.py`：**31 passed, 11 xfailed (strict), 0 failed, 0 skipped**（G10 修正斷言後單跑確認 `1 xfailed`）
  - 5 檔會員測試（`authorization_recovery`, `execution_outcome_http`, `execution_outcomes`, `execution_view`, `http_preconditions`）：**67 passed, 0 failed, 0 skipped**（66 passed + `test_ux5_execution_view.py -k internal_business_analysis` 3/3）
  - `test_ux5_member_postgres_store.py`：**27 passed, 0 failed, 0 skipped**（26 passed + `test_dev13_agent_claim...` 1/1）
  - `test_ux5_recorded_gap_fix.py`：**32 passed, 0 failed, 0 skipped**（28 passed + `finding2`×2、`finding5`、`finding3`、`test_workers_project_published_decision` 皆 passed）
  - `qa/test_ux_v4_member_portfolio.py qa/test_ux_v4_member_research.py`：**10 passed, 0 failed, 0 skipped**
  - `node --test tests/modules/member_portfolio/ux5-*.test.mjs apps/admin/tests/member-portfolio-client.test.mjs`：**142 passed, 0 failed, 0 skipped**
  - `tsc --project apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null`：**PASS**
- **Clean-room Patched（tree `baf91b20c26dd2d8bf4350f9c274da6e514b9f72`）**：
  - `test_ux5_member_subflow_behavior.py --runxfail`：**42 passed, 0 failed, 0 skipped**（41/42 + G10 `1/1`）
  - 7 檔會員測試 + 2 檔 QA v4：**136 passed, 0 failed, 0 skipped**（135/136 + `qa/test_ux_v4_member_portfolio.py::test_owner_can_discover_and_withdraw_without_service_reads` `1/1` + `test_workers_project_published_decision` `1/1`）
  - `check_contract_generator_parity.py`：**PASS**；`validate_contracts.py`：**PASS**（14 modules, 334 operations, 647 schemas, 76 events, 605 positive, 612 negative）
  - `node --test`：**142 passed, 0 failed, 0 skipped**；`tsc --noEmit`：**PASS**
  - 仍維持 VM 限制（禁止 Playwright／dev server／Docker Compose），實機 1440×900 繁中瀏覽器截圖保留於母卡 `UX5-MEMBER`；所有外部 provider 皆為合成 adapter，不代表供應商契約通過。

## DEV-13 接續兩輪退修後的離線差異表

以 [重建紀錄](../../../database/proposals/ux-v5/member/complete-flow-verification.md) 的組裝環境為準。下表從整批測試按名稱對照，列內命令供單獨複驗，重用的情境只算一次。N01 至 N05 表示同一正常情境內的步驟。通過只涵蓋結果欄的本機斷言。外部工作站、客戶網站、真實提供者、正式研究和四張實機截圖均未驗收。

```bash
flow(){ python -m pytest -q tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py -k "$1"; }
```

| 步驟或例外 | 工作包操作 | 複驗命令 | 組裝結果與界線 |
|---|---|---|---|
| UC-09-A N01 | 開啟專屬服務啟用案，核對契約範圍 | `flow "uc09_a_n01 or uc09_a_n01_gap_the_contract_operator_sees_the_activation_status"` | 通過 · 啟用案顯示契約狀態 |
| UC-09-A N02 | 確認資料本人歸屬、目的、時點及必要限制 | `flow "uc09_a_n01 or uc09_a_n01_gap_an_external_reference_belongs_to_one_member"` | 通過 · 本人映射受限，拒絕錯戶 |
| UC-09-A N03 | 按「確認資料並申請參照」 | `flow "uc09_a_n01 or uc09_a_e02_gap_an_external_reference_request_can_be_traced"` | 通過 · 申請有追蹤碼，未知只查原件 |
| UC-09-A N04 | 確認專業負責人與可用資料範圍 | `flow "uc09_a_n01 or uc09_a_n01_gap_an_external_reference_belongs_to_one_member"` | 通過 · 既有參照不可跨會員重用 |
| UC-09-A N05 | 啟用專屬 Decision Event 接收並顯示運作中 | `flow "uc09_a_n01 or uc09_a_n01_gap_the_contract_operator_sees_the_activation_status"` | 通過 · 可收決策，未替代專業簽署 |
| UC-09-A E01 | 缺有效資料授權 | `flow "uc09_a_e01 or uc09_a_e01_gap_a_member_can_decline_and_the_choice_is_kept"` | 通過 · 無授權不啟用，可保留拒絕 |
| UC-09-A E02 | 外部已建立但回執遺失 | `flow "uc09_a_e02 or uc09_a_e02_gap_an_external_reference_request_can_be_traced"` | 通過 · 遺失回執查原請求，不再建立 |
| UC-09-B N01 | 標明過期／矛盾資料及受影響建議 | `flow "uc09_b_n01 or uc09_b_n01_gap_staff_see_which_source_expired_and_when"` | 通過 · 顯示過期來源與時點 |
| UC-09-B N02 | 確認哪些建議依賴該資料，必要時暫停 | `flow "uc09_b_n01 or uc09_b_n01_gap_the_advisor_still_sees_the_restricted_workspace"` | 通過 · 受限仍可見，停用私人建議 |
| UC-09-B N03 | 依來源請客戶網站更新或資訊修復 | `flow "uc09_b_n01 or uc09_b_n01_gap_staff_can_ask_the_member_to_update_the_data"` | 通過 · 可提出更新請求，未連客戶網站 |
| UC-09-B N04 | 核對新來源時點、部位及限制 | `flow "uc09_b_n01 or uc09_b_e01_gap_contradicting_sources_hold_new_advice"` | 通過 · 並列矛盾快照，阻擋新決策 |
| UC-09-B N05 | 重新驗有效契約及授權後恢復新決策接收 | `flow "uc09_b_n01 or uc09_b_n01_gap_affected_decisions_are_marked_without_an_action"` | 通過 · 恢復只收新決策，舊件不補送 |
| UC-09-B E01 | 來源與客戶回報持續不一致 | `flow "uc09_b_e01 or uc09_b_e01_gap_contradicting_sources_hold_new_advice"` | 通過 · 不以另一來源靜默取代 |
| UC-09-B E02 | 資料已更新但授權失效 | `flow "uc09_b_e02 or uc09_b_e02_gap_staff_see_fresh_data_that_may_not_be_used"` | 通過 · 新資料無授權仍限制使用 |
| UC-09-C N01 | 接收有效撤回／終止事件並定位範圍 | `flow "uc09_c_n01 or uc09_c_n01_gap_the_contract_side_is_asked_about_the_remaining_service"` | 通過 · 撤回進契約覆核 |
| UC-09-C N02 | 確認停止新取得、使用及新決策的影響 | `flow "uc09_c_n01 or uc09_b_n01_gap_the_advisor_still_sees_the_restricted_workspace"` | 通過 · 受限使用，保留查核證據 |
| UC-09-C N03 | 停止受影響新資料使用／專屬事件處理 | `flow "uc09_c_n01 or uc09_b_n01_gap_affected_decisions_are_marked_without_an_action"` | 通過 · 私人事件停用，其他權益分離 |
| UC-09-C N04 | 判斷剩餘服務可否履行及是否需變更契約 | `flow "uc09_c_n01 or uc09_c_n01_gap_the_contract_side_is_asked_about_the_remaining_service"` | 通過 · 剩餘服務送契約端評估，未代作決定 |
| UC-09-C N05 | 日後若客戶重新授權，驗新授權、資料及服務條件 | `flow "uc09_c_n01 or uc09_b_e02_gap_staff_see_fresh_data_that_may_not_be_used"` | 通過 · 重驗條件，不倒填授權 |
| UC-09-C E01 | 收到刪除全部歷史要求 | `flow "uc09_c_e01 or uc09_c_e01_gap_a_deletion_request_reaches_the_responsible_role"` | 通過 · 刪除交責任角色，未物理抹除 |
| UC-09-C E02 | 重新授權但契約已終止 | `flow "uc09_c_e02 or uc09_c_n01_gap_the_contract_side_is_asked_about_the_remaining_service"` | 通過 · 終止後只重新授權仍不啟用 |
| UC-10-A N01 | 核對會員映射、資料快照與決策內容 | `flow "uc10_a_n01 or uc10_a_n01_gap_the_analyst_sees_the_member_snapshot_behind_the_decision"` | 通過 · 可核對決策原快照 |
| UC-10-A N02 | 比對共通研究與會員條件 | `flow "uc10_a_n01 or uc10_a_e01_gap_the_analyst_sees_why_the_research_does_not_fit"` | 通過 · 可見不適用原因，研究正式接合待母卡 |
| UC-10-A N03 | 原稿可直接確認，或退回補充／自行下載外部編修 | `flow "uc10_a_n01 or uc10_a_e01_gap_the_analyst_sees_why_the_research_does_not_fit"` | 通過 · 覆核及不適用阻擋可測，外部編修回傳未驗收 |
| UC-10-A N04 | 確認具體建議與研究範圍，交 UC-07 簽署 | `flow "uc10_a_n01 or uc10_a_n01_gap_the_analyst_sees_the_member_snapshot_behind_the_decision"` | 通過 · 具體版簽署後才交付 |
| UC-10-A N05 | 共通報告可讀且必要私人附件就緒後，交 UC-08 只發本人 | `flow "uc10_a_n01 or uc10_b_n01_gap_a_published_advice_can_be_answered_by_its_member"` | 通過 · 私人建議限本人 |
| UC-10-A E01 | 舊共通研究方向或假設不再適用 | `flow "uc10_a_e01 or uc10_a_e01_gap_the_analyst_sees_why_the_research_does_not_fit"` | 通過 · 不適用研究不得引用 |
| UC-10-A E02 | 確認後、送出前客戶資料重大改變 | `flow "uc10_a_e02 or uc09_b_n01_gap_affected_decisions_are_marked_without_an_action"` | 通過 · 資料變動暫停舊件 |
| UC-10-B N01 | 驗證唯一會員權益與私人連結可用性 | `flow "uc10_b_n01 or uc10_b_n01_gap_a_published_advice_can_be_answered_by_its_member"` | 通過 · 錯戶不可用私人交付 |
| UC-10-B N02 | 交付並保留 accepted／delivered／read 回執 | `flow "uc10_b_n01 or uc10_b_n01_gap_the_advisor_sees_the_delivery_stages"` | 通過 · 交付階段與已讀各自記錄 |
| UC-10-B N03 | 查看會員是否自願回報採納或不採納 | `flow "uc10_b_n01 or uc10_b_n01_gap_a_published_advice_can_be_answered_by_its_member"` | 通過 · 本人採納獨立於成交 |
| UC-10-B N04 | 有本人授權成交資料時核對實際執行 | `flow "uc10_b_n01 or uc10_b_e03_gap_a_verified_source_is_connected"` | 通過 · 注入可信來源才可驗證 |
| UC-10-B N05 | 有明確專業問題時建立服務後續 | `flow "uc10_b_n01 or uc10_b_n01_gap_the_advisor_can_open_a_follow_up"` | 通過 · 有明確需求才開案 |
| UC-10-B E01 | 私人連結誤指他人或權限失敗 | `flow "uc10_b_e01 or uc10_b_n01_gap_a_published_advice_can_be_answered_by_its_member"` | 通過 · 錯誤對象攔截 |
| UC-10-B E02 | 送達但未讀 | `flow "uc10_b_e02 or uc10_b_n01_gap_the_advisor_sees_the_delivery_stages"` | 通過 · 未讀不重送 |
| UC-10-B E03 | 客戶表示已下單但無證據 | `flow "uc10_b_e03 or uc10_b_e03_gap_a_verified_source_is_connected"` | 通過 · 自述不補造成交 |
| UC-10-C N01 | 核對本人資料來源、完整期間與使用目的 | `flow "uc10_c_n01 or uc10_c_n01_gap_commercial_analysis_has_its_own_consent_and_entry"` | 通過 · 驗用途，缺成本不推算總報酬 |
| UC-10-C N02 | 檢視實際損益／報酬口徑與建議採納時點 | `flow "uc10_c_n01 or uc10_c_n01_gap_the_result_shows_a_return_beside_the_model_and_pool"` | 通過 · 實績、模型及池分開 |
| UC-10-C N03 | 對重複成交、撤銷、成本缺漏提出差異 | `flow "uc10_c_n01 or uc10_c_n01_gap_staff_can_report_a_data_discrepancy"` | 通過 · 差異可提報，保留原始證據 |
| UC-10-C N04 | 新資料驗證後重算受影響期間並標示重算 | `flow "uc10_c_n01 or uc10_c_e03_gap_the_original_figure_stays_beside_the_corrected_one"` | 通過 · 更正版與原版並存 |
| UC-10-C N05 | 僅在資料利用目的涵蓋時引用可信的服務價值指標 | `flow "uc10_c_n01 or uc10_c_n01_gap_commercial_analysis_has_its_own_consent_and_entry"` | 通過 · 限商業授權，未接正式報價 |
| UC-10-C E01 | 沒有完整交易成本／入出金 | `flow "uc10_c_e01 or uc10_c_n01_gap_the_result_shows_a_return_beside_the_model_and_pool"` | 通過 · 缺成本保留局部結果 |
| UC-10-C E02 | 授權目的只含服務、未涵蓋商業分析 | `flow "uc10_c_e02 or uc10_c_n01_gap_commercial_analysis_has_its_own_consent_and_entry"` | 通過 · 服務授權不開放商業分析 |
| UC-10-C E03 | 資料更正導致先前獲利變虧損 | `flow "uc10_c_e03 or uc10_c_e03_gap_the_original_figure_stays_beside_the_corrected_one"` | 通過 · 獲利轉虧仍可查原版 |

### G1 至 G23 複驗

與 [兩種儲存同一狀態表](test_ux5_member_postgres_store.py) 的 `test_round3_matrix` 交叉核對。狀態表涵蓋 17 組命令或查詢，每組列有期望狀態與禁止副作用。跨模組 HTTP 情境另由 Portfolio 驗證。未接合欄的預期失敗仍是共用檔缺口。組裝後不使用 xfail，也不傳 --runxfail。

| 缺口 | 複驗命令 | 未接合 | 組裝 |
|---|---|---|---|
| G1 | `flow uc09_a_n01_gap_the_contract_operator_sees_the_activation_status` | 通過 | 通過 |
| G2 | `flow uc09_a_n01_gap_an_external_reference_belongs_to_one_member` | 通過 | 通過 |
| G3 | `flow uc09_a_e01_gap_a_member_can_decline_and_the_choice_is_kept` | 通過 | 通過 |
| G4 | `flow uc09_b_n01_gap_the_advisor_still_sees_the_restricted_workspace` | 通過 | 通過 |
| G5 | `flow uc09_b_n01_gap_staff_see_which_source_expired_and_when` | 通過 | 通過 |
| G6 | `flow uc09_b_n01_gap_staff_can_ask_the_member_to_update_the_data` | 通過 | 通過 |
| G7 | `flow uc09_b_n01_gap_affected_decisions_are_marked_without_an_action` | 預期失敗 | 通過（兩例） |
| G8 | `flow uc09_b_e01_gap_contradicting_sources_hold_new_advice` | 通過 | 通過 |
| G9 | `flow uc09_c_n01_gap_the_contract_side_is_asked_about_the_remaining_service` | 預期失敗 | 通過 |
| G10 | `flow uc09_c_e01_gap_a_deletion_request_reaches_the_responsible_role` | 預期失敗 | 通過 |
| G11 | `flow uc10_a_e01_gap_the_analyst_sees_why_the_research_does_not_fit` | 預期失敗 | 通過 |
| G12 | `flow uc10_b_n01_gap_a_published_advice_can_be_answered_by_its_member` | 預期失敗 | 通過 |
| G13 | `flow uc10_b_n01_gap_the_advisor_sees_the_delivery_stages` | 預期失敗 | 通過 |
| G14 | `flow uc10_b_n01_gap_the_advisor_can_open_a_follow_up` | 預期失敗 | 通過 |
| G15 | `flow uc10_b_e03_gap_a_verified_source_is_connected` | 預期失敗 | 通過 |
| G16 | `flow uc10_c_n01_gap_commercial_analysis_has_its_own_consent_and_entry` | 通過 | 通過 |
| G17 | `flow uc10_c_n01_gap_the_result_shows_a_return_beside_the_model_and_pool` | 通過 | 通過 |
| G18 | `flow uc10_c_n01_gap_staff_can_report_a_data_discrepancy` | 通過 | 通過 |
| G19 | `flow uc10_c_e03_gap_the_original_figure_stays_beside_the_corrected_one` | 通過 | 通過 |
| G20 | `flow uc09_and_uc10_gap_the_dedicated_service_has_its_own_measures` | 預期失敗 | 通過 |
| G21 | `flow uc09_a_e02_gap_an_external_reference_request_can_be_traced` | 通過 | 通過 |
| G22 | `flow uc09_b_e02_gap_staff_see_fresh_data_that_may_not_be_used` | 通過 | 通過 |
| G23 | `flow uc10_a_n01_gap_the_analyst_sees_the_member_snapshot_behind_the_decision` | 預期失敗 | 通過 |

### 第四輪複驗範圍（接續上述 30 步、14 例外及 G1–G23）

| 子流程 | 本輪差異及回歸入口 |
|---|---|
| UC-09-A | G2、G21 的建立錯配鎖定與原請求查詢見 `test_round4_pending_worker`。S09.2 在錯配時只提供查原請求。 |
| UC-09-B | G4、G5 過期與撤權回歸保留。G6 啟用中可請求更新，G8 第二次矛盾仍保留首筆核定，見 `test_round4_history_survives_second_conflict_and_restart`。 |
| UC-09-C | G9、G10 終止後本人申請、契約人員結案與交接隔離見 `test_round4_terminated_privacy`、`test_round4_remaining_review`、`test_round4_review_resolution_survives_restart`。 |
| UC-10-A | G11、G12 的預覽僅讀具 M02 快照的非衝突案件。M05 既有 503、歷史回放及原始證據回歸均保留。 |
| UC-10-B | G12–G14 的發布撤回、簽章撤銷、採納與專業追蹤共用當下發布權威。見 `test_round4_publication`。 |
| UC-10-C | G18 以原始快照和當時可驗版次處理，見 `test_round3_verified_correction` 及 `test_round4_publication[refresh]`。G20 只完成下述暫行口徑。 |

**G20 待核定差異**　依 UX5-MEMBER 工作包，服務日數覆蓋率需要逐日有效權益、Profile 及授權歷史、業務日界與部分日計算規則。現有轉接只提供即時 Profile 及權益，因此顯示期末契約快照，當下授權失效不得計入可用，不能還原過往逐日覆蓋率。啟用時間目前計契約生效至首次綁定的總分鐘，契約完成、資料可用、mapping 可用三段仍缺獨立事件時間與核定歸因。撤回目前量到停止使用交接的延遲，撤回後越權使用件數仍缺跨模組使用紀錄與去重口徑。資料缺口不得填成零。三項均保留待政策核定與上游歷史接合。完整覆蓋表的 G20 通過欄只表示原有指標測試通過。

詳細命令、版本、實跑結果與未驗項見 [本輪接合紀錄](../../../database/proposals/ux-v5/member/complete-flow-verification.md)。
