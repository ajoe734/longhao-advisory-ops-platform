# UX5-MATCH-DEV-19｜UC-03 三條子流程逐案行為驗證

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) 第 4 節的 UC-03-A、UC-03-B、UC-03-C。規格另據 [UC_03.txt](../../../docs/ux-v5/text/UC_03.txt)、[S03_1.txt](../../../docs/ux-v5/text/S03_1.txt) 與 [S03_2.txt](../../../docs/ux-v5/text/S03_2.txt)。首輪交審，沒有既有退修。母卡、原候選與外部驗收都沒有變動。

**結果：九案都有實際測試。其中兩案引用既有測試，七案由本卡新增且全數通過。對照設計另有 18 項產品缺口，其中 7 項需修改、11 項為缺，以 strict xfail 重現，不算通過。**

**後續更新：G6 已由 [UX5-MATCH-DEV-20](ux5-recorded-gap-fix.md) 修正，G10 已由 [UX5-MATCH-DEV-21](ux5-reevaluation-gap-fix.md) 修正，兩者的測試都改為一般通過案例。當時剩餘 16 項。除另行標示 DEV-20 或 DEV-21 者外，本檔內容是 DEV-19 交審時的紀錄。**

**母卡更新：[UX5-MATCH](ux5-match-acceptance.md) 再補上 14 項，G16 與 G17 仍缺，G13 至 G15 另有正式來源的限制。目前狀態以該檔為準，下方缺口表保留當時的重現結果。**

本卡只新增本檔與 [test_ux5_matching_subflow_behavior.py](test_ux5_matching_subflow_behavior.py)，沒有修改產品程式。

## 版本

- 分支 `claude2/ux5-match-dev-19`，基準 `origin/dev@8820221673528f4fa85b5247478cdb5fdf10cc36`，已含 DEV-18 合併版 `16cd38f41c0a7c6cec2f7be5cfb6b5023ba0352c`。
- 測試檔最終內容在 `22ad9cf21709e8bf076b7e143f33275a71bf353b`。之後只新增本檔，因此下方結果都適用於候選。
- 最終候選 SHA 記在 handoff 與 PR。請以 `git rev-parse HEAD`、遠端分支與 PR head 三方核對。
- 交審前 dev 已前進到 `2c7d5bda`。匹配、適合度、契約、訂閱、客戶、平台組裝與 API 契約都沒有變動，所以不併入。

## 九案對照

測試名稱省去 `test_`。未註明檔案者在本卡測試檔。「已符合」只指所列行為。

| 案例 | 實際測試 | 已符合 | 缺口 |
|---|---|---|---|
| UX5-UC-03-A-N01 | 既有 [qa/test_ux_v4_matching.py](../../../qa/test_ux_v4_matching.py)：`comparison_is_deterministic_and_member_projection_is_minimal`、`handoff_uses_fixed_prices_and_counts_confirmed_subscription_separately`、`staff_and_member_actions_commit_one_correlated_event_per_receipt` | 逐一核對五個候選的狀態與理由。會員只看到合資格組合與固定價格，選定後取得交接。每個命令留一筆稽核與一筆事件 | G1 至 G5 |
| UX5-UC-03-A-E01 | `a_e01_a_pause_during_evaluation_keeps_the_other_model_and_voids_the_old_choice` | 評估讀取目錄後 model-a 才暫停。下一次評估改列不可訂閱，model-b 仍合資格。舊交接申辦回 409，改選 model-b 後才能申辦 | 無 |
| UX5-UC-03-A-E02 | 既有 `comparison_is_deterministic_and_member_projection_is_minimal`，以及 [test_ux5_validity_snapshot.py](test_ux5_validity_snapshot.py) 的 `missing_profile_stays_absent_when_only_catalog_is_missing_later` | 缺資料時為待釐清且沒有候選，審查人可登記釐清。資料到齊後重新計算，原評估保留。缺 Profile 與缺目錄的理由不同 | 無 |
| UX5-UC-03-B-N01 | `b_n01_no_match_stays_until_the_facts_change_and_a_correction_is_no_guarantee` | 三個組合各有不同的排除原因，不湊推薦。同樣事實重跑不產生新評估。第一次更正後仍無匹配，第二次才合資格。全程沒有新申辦或契約 | G7、G8、G12（G6 已由 DEV-20 修正） |
| UX5-UC-03-B-E01 | `b_e01_nobody_can_force_a_match_and_only_an_approved_change_leads_to_a_new_result` | 六種其他身分都回 403，四種強制內容都回 422，資料零增加。目錄核定新版後才能重評為合資格 | G9 |
| UX5-UC-03-B-E02 | `b_e02_a_failed_source_is_not_a_no_match_and_recovery_evaluates_again` | 來源失敗為 `needs_review / source_unavailable`，不計入分母。真正無匹配為 `no_match / no_eligible_listing`，計入分母。資料恢復後可重評為合資格 | G11（G10 已由 DEV-21 修正） |
| UX5-UC-03-C-N01 | `c_n01_a_model_risk_change_only_affects_that_model_and_keeps_the_history` | 風險改版只改變 model-b 的結論。舊評估不變，原服務仍有效。舊交接不能申辦，新申辦引用新評估 | G13 至 G16 |
| UX5-UC-03-C-E01 | `c_e01_an_overdue_profile_pauses_new_choices_but_not_the_running_service` | 到期後不能選擇或申辦，原服務仍有效。補齊並重評後恢復，舊交接仍無效 | G17、G18 |
| UX5-UC-03-C-E02 | `c_e02_an_unsuitable_upgrade_is_refused_and_the_original_service_continues` | 升級申辦的適合度為不適合。原答案、契約與服務不變。沒有新事實時，重評結論相同 | 無 |

引用的既有測試已逐項核對斷言，沒有重寫。另有既有測試驗證重試與並行：`automatic_refresh_rollback_and_competing_retries`、[test_ux5_evaluation_recovery.py](test_ux5_evaluation_recovery.py)。

## 驗收條件的核對位置

| 條件 | 測試與斷言 |
|---|---|
| 終態、版本與稽核 | A-E01 核對選擇後的版本與稽核版本。B-N01 核對稽核的人員與原因。B-E02 核對稽核關聯編號。C-N01 核對自動重評只增一筆稽核與一筆事件 |
| 歷史不變 | `assert_unchanged` 以指定評估版本重讀，比對時間、規則、狀態、原因、候選、適合度引用與 Profile 版本。七案都有使用 |
| 舊交接不能申辦 | A-E01、C-N01、C-E01 都以舊交接呼叫正式申辦，回 409 `match_handoff_unavailable` |
| 越權遭拒 | B-E01，403 `matching_staff_required` |
| 過期版本遭拒 | A-E01，412 `matching_version_conflict` |
| 同一命令重送 | A-E01 以同鍵重送，內容相同，工作區、稽核與事件都不變 |

業務操作都經 `create_app` 的 HTTP 路由或背景作業，測試只讀儲存內容。以下由合成來源或替身提供：會員資料、模型目錄、公司核定、身分與時鐘。A-E01 另以替身控制目錄在讀取後才暫停。

## S03.2 抽屜的五個固定欄位

[ClarificationDrawer.tsx](../../../apps/admin/src/features/matching/ClarificationDrawer.tsx) 在基準版仍把這五欄寫死為「尚未取得」。[ux5-clarification-drawer.test.mjs](ux5-clarification-drawer.test.mjs) 第 164 行也固定了這個結果，修正時要一併更新。

下表的「契約」指 `PortfolioMatchingStaffView`，定義在 [build_contracts.py](../../../api/build_contracts.py) 第 748 行。五欄目前都不在其中。

| 欄位（行） | 資料來源 | 判定與修正 |
|---|---|---|
| Profile 更新時點（165） | 有。M03 保存適合度的 `assessed_at` 與 KYC 的 `submitted_at`、`reviewed_at`，匹配的 `Profile` 沒有帶入 | 需修改，G5。先決定以哪個時點為準，再改 `domain.py`、來源、`service.py`、契約與抽屜 |
| 資料有效期限（166） | 有。[rules.py](../../../apps/api/src/modules/matching/rules.py) 第 48 行的 `profile_valid_until` 已隨每次評估保存，[service.py](../../../apps/api/src/modules/matching/service.py) 的 `_view` 沒有帶出 | 需修改，G4。檔案見下 |
| 網站更正案與最後回覆（185） | 部分。M01 有更正要求與狀態，但沒有「最後回覆」欄位，也沒有連到評估。未結要求目前只有 `cms_operator` 能讀 | 缺，G8。須先定義回覆的來源與審查人的讀取權 |
| 專業判斷結論（186） | 無。沒有命令、儲存欄位或事件 | 缺，G7 |
| 契約與既有服務影響（187） | 部分。DEV-17 的路由與 DEV-18 的面板已能顯示，但正式組裝沒有接上契約來源，結果一律未知。該路由也不在 OpenAPI | 缺，G13。來源接上後，抽屜可改為指向同頁面板 |

G4 需要改的檔案：

1. `apps/api/src/modules/matching/service.py` 的 `_view` 與 `_pending`
2. `api/build_contracts.py` 及其產物 `openapi.yaml`、`operation-catalog.json`、`schema-index.json`
3. `apps/admin/src/features/matching/MatchingScreen.tsx` 的 `MatchingView`
4. `ClarificationDrawer.tsx` 第 166 行與上述前端測試

## 缺口

重現單項：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --runxfail \
  tests/modules/matching/test_ux5_matching_subflow_behavior.py -k <測試名稱>
```

「實際輸出」取自 `--runxfail` 的失敗訊息。未註明目錄的檔案在 `apps/api/src/modules/matching/`。標 **C** 者會動到共用契約 `api/build_contracts.py` 及其產物，須排定單一寫入者。

| 編號 | 測試 | 判定 | 實際輸出 | 設計要求 | 位置 |
|---|---|---|---|---|---|
| G1 | `a_n01_gap_a_short_horizon_changes_the_conclusion` | 缺 | 期限 3 個月且流動需求高，兩個組合仍合資格 | A 步驟 1：期限與限制是必要條件 | `domain.py` `Profile`、`rules.py` `_evaluate`。M03 只保存答案雜湊 |
| G2 | `a_n01_gap_eligible_models_follow_the_stated_preference` | 缺 | 偏好中風險，順序仍為 model-a、model-b | A 步驟 2：合資格者依偏好排序 | `domain.py` `Profile`、`rules.py` 第 128 行的排序 |
| G3 | `a_n01_gap_sales_can_read_the_available_services` | 缺 | 匹配與客戶 360 都回 403，基本資料回 200 但沒有可用服務 | A 步驟 5：業務可看合資格服務 | `http.py` `_staff` 與新的業務投影。**C** |
| G4 | `a_n01_gap_the_reviewer_sees_the_saved_deadline` | 需修改 | 回應 15 個欄位都沒有期限 | 顯示資料期限 | 見上節。**C** |
| G5 | `a_n01_gap_the_reviewer_sees_when_the_profile_changed` | 需修改 | 同上，沒有更新時點 | 顯示 Profile 來源時點 | 見上節。**C** |
| G6 | `b_n01_gap_a_disputed_no_match_can_be_clarified` | **已由 DEV-20 修正** | 修正前 409 `matching_clarification_unavailable`，修正後 200 | B 步驟 2：無匹配也要能區分誤填與真不合適 | `service.py` `staff_command`。畫面按鈕仍停用，見 [DEV-20 說明](ux5-recorded-gap-fix.md#未完成與接回) |
| G7 | `b_n01_gap_the_reviewer_can_confirm_that_nothing_is_suitable` | 缺 | 422 `matching_invalid_action` | B 步驟 3：確認無方案並保存理由 | `http.py`、`service.py` 新命令與事件。**C** |
| G8 | `b_n01_gap_the_open_website_correction_is_shown` | 缺 | 更正要求已受理，評估回應沒有該案 | S03.2：顯示哪個更正案阻塞 | `domain.py` `MatchingInputs`、M01 讀取。**C** |
| G9 | `b_e01_gap_a_rule_review_can_be_proposed_without_changing_the_result` | 缺 | 422 `matching_invalid_action` | B 例外 1：可提規則檢討，不改客戶結論 | 同 G7。**C** |
| G10 | `b_e02_gap_a_source_timeout_is_reported_as_unavailable` | **已由 DEV-21 修正** | 修正前 500，修正後 503 `matching_source_unavailable` | 來源不可用應為 503，並可重試 | `service.py` `_read_source`、`_read_subscribed`。沿用既有 `Error503`，沒有動到共用契約，見 [DEV-21 說明](ux5-reevaluation-gap-fix.md) |
| G11 | `b_e02_gap_a_no_match_caused_by_a_failed_sync_leaves_the_denominator` | 需修改 | 匹配 0、分母 1 | B 例外 2：校正報表分母 | `service.py` `metrics`。須先有標記誤判評估的依據 |
| G12 | `b_n01_gap_the_statistics_explain_why_nothing_matched` | 缺 | 統計只有八個彙總欄位 | 無匹配原因分布 | `service.py` `metrics`。**C** |
| G13 | `c_n01_gap_the_contract_source_is_connected` | 缺 | `unknown / unavailable` | C 步驟 2：比較現有服務影響 | [plugin.py](../../../apps/api/src/modules/kyc_suitability/plugin.py) 第 103、132 行沒有傳入 `contract_links` |
| G14 | `c_n01_gap_a_handling_can_be_proposed_for_an_affected_service` | 缺 | 422 `matching_invalid_action` | C 步驟 3：提出續行、限縮或契約調整 | 同 G7，並與 M02 協調。**C** |
| G15 | `c_n01_gap_a_denial_for_another_service_leaves_the_running_one_active` | 需修改 | 只評估高風險服務，原服務變 `suspended` | C 步驟 1：只影響受影響的服務 | [synthetic_projections.py](../../../apps/api/src/longhao_platform/synthetic_projections.py) 第 196 行與 M02 `_gates_satisfied`，兩者都以整筆申辦判斷 |
| G16 | `c_n01_gap_a_service_resumes_once_the_customer_is_suitable_again` | 需修改 | 恢復適合並重查後仍為 `suspended` | C 步驟 5：恢復仍有效的服務 | M02 [service.py](../../../apps/api/src/modules/contracts_entitlements/service.py) 第 1082 行 `_compute_target`。須區分人工暫停 |
| G17 | `c_e01_gap_the_member_is_told_when_the_profile_is_overdue` | 缺 | 只有一筆內部匹配事件 | C 例外 1：通知客戶仍有哪些服務 | `service.py` `refresh_tracked` 與通知模組。**C** |
| G18 | `c_e01_gap_the_statistics_show_an_overdue_reassessment` | 缺 | 到期前後除查詢時點外，統計完全相同 | 到期重評完成率 | `service.py` `metrics`。**C** |

G7、G9、G14 的命令名稱是本卡暫定，G3 只查現有三個入口。若產品採用其他名稱或路由，要同步改寫該案，不能只移除 xfail。

## 測試有效性

- **缺口停在正確位置。** 只有專用的 `SpecGap`（`AssertionError` 子類）算缺口，前置步驟失敗會使測試失敗。以 `--runxfail` 執行，18 項都停在 `SpecGap`。
- **通過案例不依賴缺口。** 在執行期以記憶體替換逐項模擬修復，共 18 次。每次該缺口與七個通過案例都通過。18 項同時模擬時，25 例全過。這只證明測試可由修復轉為通過，不代表修復方案已核定。
- **通過案例能抓到錯誤。** 另以替換注入 12 種錯誤行為，每種至少使一案失敗：
  - 結論：暫停組合仍合資格、來源失敗當成無匹配、忽略風險限制、忽略到期、忽略不適合結論、改寫歷史評估。
  - 命令：接受舊交接、不比對版本、重送再次執行、不限制角色、不寫稽核。
  - 影響範圍：升級被拒連帶停用原服務。

替換程式只存在於執行環境，沒有提交。

## 實跑結果

Python 3.12.3、pytest 9.2.0。Python 命令都先設 `PYTHONPATH=.:apps/api/src`，並加 `-p no:cacheprovider -q -rs`。

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `tests/modules/matching/test_ux5_matching_subflow_behavior.py` | 0 | 7 通過、18 xfail、0 略過 |
| 同上加 `--runxfail` | 1 | 7 通過、18 失敗，符合預期 |
| `tests/modules/matching` 的其餘 12 個 pytest 檔 | 各 0 | 259 通過、12 略過 |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 165 通過、0 略過 |
| `qa/test_ux_v4_matching.py` | 0 | 8 通過、0 略過 |

DEV-20 修正 G6 後，第一列改為 8 通過、17 xfail、0 略過。DEV-21 修正 G10 後，再改為 9 通過、16 xfail、0 略過。退出碼都是 0。其餘各列的重跑結果見 [DEV-20 說明](ux5-recorded-gap-fix.md#實跑結果)與 [DEV-21 說明](ux5-reevaluation-gap-fix.md#接手後的實跑結果)。

模組測試在本機逐檔執行，因為單次執行超過十分鐘的前景上限。略過的 12 例是既有的 PostgreSQL 多連線案例，只在 hosted CI 執行，其中沒有本卡的案例。單次完整執行與這 12 例以同版 CI 為準。

## 未驗證與接回

- 畫面操作只引用既有 Node 測試，本卡沒有新增瀏覽器驗證。
- 過時訊號不補發屬 UC-08，終止契約不復活屬 UC-04，本卡沒有驗證。後者已有 [test_ux5_subflow_behavior.py](../ux5_subscription/test_ux5_subflow_behavior.py) 的 `uc04_c_e02_terminated_contract_before_recovery_blocks_reactivation_and_requires_new_application`。
- 缺口表接回 UX5-MATCH：G4、G5、G10 至 G12 屬 W02（G10 已由 DEV-21 修正），G6 至 G9 屬 W03（G6 經 DEV-20 修正後只剩畫面按鈕），G13 至 G18 屬 W04。G1 至 G3 屬 UC-03-A 的條件、排序與業務檢視，沒有直接對應的 W 項，請 Supervisor 指定。
- G15、G16 會改變契約權益，修正前須與 M02 負責人協調。
- 母卡的 UX5-FOUNDATION 相依、桌面驗收與兩項驗收紀錄都保留。
