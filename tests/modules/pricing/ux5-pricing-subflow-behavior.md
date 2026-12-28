# UX5-PRICING-DEV-15　UC-13 五條子流程逐案行為驗證

> DEV-20 的宿主、畫面串接與逐步差異表見 [host-handoff.md](../../../project/ux-v5-evidence/UX5-PRICING/host-handoff.md)。

> DEV-18 的最新逐項結果及實跑版本見本文末節。以下保留歷史基線。
> **後續更新**：
> - **DEV-16（`b6e802fe55aaae57e93d9c9aae2c5d161d998947`）** 已修復 **G2**（5 例），詳見 [ux5-recorded-gap-fix.md](ux5-recorded-gap-fix.md)。
> - **DEV-17** 已修復 **G12** 報價端（`overlap`、`break` 2 例，詳見 [ux5-quote-period-gap.md](ux5-quote-period-gap.md)），契約端仍保留於 UC-04 G9。本檔其餘內容保留 DEV-15 基準紀錄（現況為 19 通過、15 xfail）。

接回 [UX5-PRICING 工作包](../../../project/ux-v5-workpackets/UX5-PRICING.md)第 4 節與第 5 節特別驗收。原卡的狀態、候選與外部驗收不變。本卡只新增[測試](test_ux5_pricing_subflow_behavior.py)與本文。

**二十案都有對應，但不能視為全部驗收通過。** 已符合 5 案，需修改 10 案，缺 5 案。產品缺口共 16 項（G1 至 G16）。

建議先處理會產生錯誤結果的四項：

- G2：未核准、超負荷或已暫停的方案仍可報價，客戶接受後也照樣放行。
- G10：財會可以拿報價編號當契約編號開出應收，系統不檢查契約是否存在。
- G12：新服務期與原契約重疊或留空窗，報價仍可核准，沒有任何提示。
- G16：客戶拒絕後，另一位業務可以立刻對同一服務再報價。

G9 是 UC-13-D 的主要斷點：UC-04 申辦無法引用已接受的報價。

## 版本與執行結果

- 基準 `origin/dev@2d34b694c`，含 `5859b66cba19fe01fd56313c9fc6e4ea6b935924` 與 `d3cc6302e7a9326cccc0d6665e9214d3d5bba604`。分支 `claude2/ux5-pricing-dev-15`。
- 測試實跑版 `2ff1718959642a0a45b863762bd7f6190838c5a9`，2026-12-24 執行，其後只提交本文。候選完整 SHA 記於 PR head 與 handoff 的 `candidate_sha`。
- 環境為本 VM，使用專案 `.venv`，Python 3.12.3、pytest 9.2.0。全用合成資料與程序內 HTTP，未啟動伺服器、瀏覽器或 Compose，也未連外部服務。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
T=tests/modules/pricing/test_ux5_pricing_subflow_behavior.py
python3 -m pytest -q -rs -p no:cacheprovider $T
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/pricing
node --test tests/modules/pricing/*.test.mjs
python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_subscriptions.py
# PG 16 儲存測試清單的離線檢查
python3 -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
# 引用的他模組案例
python3 -m pytest -q -p no:cacheprovider tests/modules/ux5_subscription -k "a_n01 or d_n01 or d_e02 or gap_g9"
python3 -m pytest -q -p no:cacheprovider tests/modules/crm -k uat_006
python3 -m pytest -q -p no:cacheprovider tests/modules/finance_control -k uat_m14_006
# 重現全部缺口並顯示實際輸出。單項重現時改加 -k <測試名稱>
python3 -m pytest -q --runxfail --tb=line -p no:cacheprovider $T
```

| 命令 | 退出碼 | 通過 | xfail | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 本卡新增檔 | 0 | 12 | 22 | 0 | 0 |
| `tests/modules/pricing` 的 pytest | 0 | 381 | 22 | 0 | 92 |
| `tests/modules/pricing` 的 Node 測試 | 0 | 85 | 不適用 | 0 | 0 |
| `qa/test_ux_v4_subscriptions.py` | 0 | 5 | 0 | 0 | 0 |
| `covers_all_storage` | 0 | 1 | 0 | 0 | 0 |
| 引用：UC-04 | 0 | 3 | 2 | 0 | 0 |
| 引用：CRM | 0 | 4 | 0 | 0 | 0 |
| 引用：M14 退款 | 0 | 2 | 0 | 0 | 0 |
| 缺口重現（`--runxfail`） | 1 | 12 | 不適用 | 22 | 0 |

略過的 92 例都在既有的兩個 PostgreSQL 測試檔，需要 hosted PostgreSQL 16，由 CI 的 `pg16-module-storage` 執行。本卡新增的案例沒有略過。

通過的 12 例來自 9 個函式，22 個 xfail 來自 20 個函式。每個 xfail 都設 `strict=True` 且只接受 `AssertionError`，前置步驟失敗會丟出 `BrokenSetup`，不會被算成缺口。已逐一核對 `--runxfail` 的失敗行，22 個都停在該測試最後的缺口斷言。

另以一次性的程序內補丁模擬 G2 接線，未提交。結果恰好是 G2 的五例轉為 `XPASS(strict)`，其餘 17 個 xfail 與 12 個通過都不變。其他缺口沒有做這種模擬。

## 二十案對照

- 測試名省略 `test_`。**新**表示本卡新增，其餘為既有測試，已核對斷言，沒有重寫。
- `plan` 指 [test_ux5_plan_versions.py](test_ux5_plan_versions.py)，`store` 指 [test_ux5_plan_persistence.py](test_ux5_plan_persistence.py)，`value` 指 [test_ux5_value_assessment.py](test_ux5_value_assessment.py)，`authority` 指 [test_ux5_assessment_authority.py](test_ux5_assessment_authority.py)，`assess` 指 [test_ux5_assessment_http.py](test_ux5_assessment_http.py)，`command` 指 [test_ux5_quote_commands.py](test_ux5_quote_commands.py)，`http` 指 [test_ux5_quote_http.py](test_ux5_quote_http.py)，`version` 指 [test_ux5_quote_versions.py](test_ux5_quote_versions.py)。
- `uc04` 指 [UC-04 逐案測試](../ux5_subscription/test_ux5_subflow_behavior.py)。該卡的缺口寫成「UC-04 的 G1」，與本文編號無關。

### UC-13-A　方案、成本與容量

方案規則與 PostgreSQL 儲存都已完成，但沒有 HTTP 或命令入口。A 的「已符合」只到規則與儲存層。

| 案例 | 測試 | 結果 |
| --- | --- | --- |
| `UX5-UC-13-A-N01` | `plan`：`version_keeps_every_required_term_and_maps_to_the_quote_terms`、`approval_binds_the_exact_digest_and_verified_evidence`、`scheduled_then_effective_then_expired_at_exact_boundaries`、`revision_leaves_the_approved_original_for_existing_contracts`；`store`：`the_effective_version_traces_to_its_approval` | **需修改**：規則通過，缺口 G1、G2 |
| `UX5-UC-13-A-E01` | `plan`：`e01_missing_basis_returns_to_the_same_draft_then_recalculates`、`each_undecided_term_keeps_the_draft_and_is_named`、`unapproved_expired_or_future_basis_is_a_gap` | **已符合**：停在草案並列出缺項，補齊後回原草案 |
| `UX5-UC-13-A-E02` | `plan`：`e02_price_only_revision_does_not_claim_more_service_or_touch_old_fees` | **已符合**：只改價格時形成新版本，舊費用不變 |
| `UX5-UC-13-A-E03` | `plan`：`e03_overload_stops_new_business_and_a_new_version_resumes_it`、`suspension_needs_authority_and_reason_and_works_without_a_reading` | **需修改**：規則通過，報價命令沒有套用，缺口 G2 |

### UC-13-B　內部評估

| 案例 | 測試 | 結果 |
| --- | --- | --- |
| `UX5-UC-13-B-N01` | **新** `b_n01_a_forecast_stays_inside_and_the_customer_sees_only_the_fixed_terms`；`value`：`higher_fixed_fee_can_reduce_expected_contribution` | **需修改**：比較與對客隔離通過，缺口 G3、G4 |
| `UX5-UC-13-B-E01` | **新** `b_e01_a_restricted_purpose_gives_no_figures_and_approved_terms_can_still_be_quoted`；`value`：`customer_evidence_never_sets_price_or_becomes_a_score` | **需修改**：不產生分數、可用核定條件報價、合法後取得新快照均通過，缺口 G5 |
| `UX5-UC-13-B-E02` | `authority`：`forecasts_do_not_establish_customer_returns`；`assess`：`last_decimal_digit_and_explicit_gaps_are_distinct_from_absent_source`、`version_drift_and_limited_purpose_never_expose_previous_reply`；[面板測試](ux5-value-assessment-panel.test.mjs)：`gaps, restricted use, unverified source and absent snapshot stay distinct` | **已符合**：標示來源可信度，不顯示已賺金額，新版本須重讀 |
| `UX5-UC-13-B-E03` | **新** `b_e03_without_an_approved_policy_a_quote_is_only_a_trial_until_it_is_confirmed_again`；`command`：`policy_approval_needs_revision_and_return_preserves_history` | **已符合**：只能保存試算，不能核准、預覽或收同意，不建應收。政策核定後須產生新版本 |

### UC-13-C　核定、退回與同意

| 案例 | 測試 | 結果 |
| --- | --- | --- |
| `UX5-UC-13-C-N01` | **新** `c_n01_delivery_and_reading_are_not_consent_and_each_step_is_recorded_once`；`http`：`full_http_flow_keeps_original_contract_and_subscription_unchanged`、`only_authenticated_roles_and_originals_authorize` | **需修改**：核准、預覽、回執分列與同意通過，缺口 G6 |
| `UX5-UC-13-C-E01` | `http`：`return_and_revision_preserve_authorized_history`；`command`：`policy_approval_needs_revision_and_return_preserves_history` | **需修改**：退回不能對客、新版本重送、原核定與理由保留均通過，缺口 G7 |
| `UX5-UC-13-C-E02` | **新** `c_e02_consent_to_an_old_or_expired_version_opens_nothing_until_a_new_consent`（舊版、過期各一）；`command`：`cannot_rebind_used_evidence_to_revision` | **需修改**：拒絕舊同意並等待新同意通過，缺口 G8 |
| `UX5-UC-13-C-E03` | **新** `c_e03_an_unknown_reply_waits_for_the_original_event_on_the_same_version`；`http`：`unknown_lookup_replay_and_expiry_do_not_confer_consent`；[工作台測試](ux5-fixed-quote-workbench.test.mjs)：`an unresolved receipt followed by read is still unknown, query only the original` | **已符合**：待查期間不建契約，查明後回同一版本 |

### UC-13-D　成交後銜接

| 案例 | 測試 | 結果 |
| --- | --- | --- |
| `UX5-UC-13-D-N01` | **新** `d_n01_an_accepted_quote_changes_no_contract_receivable_revenue_or_credit`；`uc04`：`uc04_a_n01_new_subscription_separates_signing_acceptance_payment_activation_and_sync` | **缺**：接受報價不改契約、應收、收入與業績，此點通過。銜接未接線，缺口 G9、G10 |
| `UX5-UC-13-D-E01` | `uc04`：同上，付款與權益分列；`uc04_a_n01_gap_g1_*` 為既有缺口 | **缺**：報價端看不到缺哪項條件，缺口 G11 |
| `UX5-UC-13-D-E02` | `uc04`：`uc04_d_e03_gap_g9_*` 為既有缺口，契約端同樣靜默接受 | **需修改**：缺口 G12 |
| `UX5-UC-13-D-E03` | 只有缺口測試 | **缺**：缺口 G2 |

### UC-13-E　拒絕、過期與撤回

| 案例 | 測試 | 結果 |
| --- | --- | --- |
| `UX5-UC-13-E-N01` | **新** `e_n01_a_refused_or_expired_offer_closes_and_the_member_keeps_the_original_service`（拒絕、過期各一）；`version`：`quote_outcomes_leave_active_contract_entitlements_and_original_checkout_intact` | **需修改**：提案結束且原契約與權益有效，此點通過。缺口 G13、G14、G15 |
| `UX5-UC-13-E-E01` | **新** `e_e01_a_withdrawn_approval_stops_the_offer_and_new_terms_need_a_new_consent`（未送、已送達各一） | **需修改**：人工撤回、新版本重新同意、舊回執不變均通過。容量不足不會自動停止，缺口 G2 |
| `UX5-UC-13-E-E02` | `uc04`：`uc04_d_n01_*` 驗證終止原契約，`uc04_d_e02_*` 驗證終止日不等退款；[M14 退款](../finance_control/test_m14_uat.py)：`uat_m14_006_*` | **缺**：他模組的終止與退款通過，報價端不提示已有契約，缺口 G11 |
| `UX5-UC-13-E-E03` | [CRM](../crm/test_crm_uat.py)：`uat_006_*`，只驗證人工或客訴造成的聯絡限制 | **缺**：報價被拒不會形成限制，缺口 G16 |

## 缺口

「實際輸出」取自上述 `--runxfail` 命令。`pricing/`、`subscriptions/`、`crm/`、`finance_control/` 都在 `apps/api/src/modules/` 下。重現時以 `-k` 帶表中的測試名。

| 編號 | 測試（省略 `test_gap_`） | 輸入 | 實際輸出 | 規格預期 | 修正所需檔案 |
| --- | --- | --- | --- | --- | --- |
| G1 | `a_n01_a_plan_can_be_drafted_submitted_and_approved` | 查 `/pricing` 下的操作 | 只有報價與評估，沒有方案 | S13.1 可建立、送審、核准與暫停 | 新增方案命令與 HTTP；`pricing/composition.py`；`api/openapi.yaml` |
| G2 | `a_n01_a_plan_that_was_never_approved_*`、`a_e03_*`、`d_e03_*`、`e_e01_*` | 方案不存在、超負荷或暫停時建立、預覽報價及重查接受 | 建立 `201 pending_approval`，預覽 `200`，重查 `accepted: true` | 未核准不可售。容量不足停止新報價，已接受者顯示風險 | `pricing/commands.py` 的 `QuoteAuthority`、`_apply`、`preview`、`accepted_for_application`；接法見[方案契約](../../../database/proposals/ux-v5/pricing/plan-version-contract.md) |
| G3 | `b_n01_the_same_service_cannot_be_sold_again_*` | 以現有同一服務、較高價格提出「並行」報價 | `201 pending_approval` | 同服務調價不得當成新增服務 | `pricing/quotes.py` `FixedTerms`；`pricing/commands.py` `QuoteScope` 補原契約服務 |
| G4 | `b_n01_an_assessment_can_be_saved` | `POST` 評估 | `405` | 保存資料時點、假設與選擇 | `pricing/assessment_http.py`、`pricing/assessment_service.py`，另需儲存 |
| G5 | `b_e01_the_owner_learns_*` | 承辦讀用途受限的案件 | `404 ASSESSMENT_NOT_FOUND`，與不存在的案件相同 | 顯示用途受限，轉資料治理 | `pricing/assessment_service.py` `_evaluate`。現況是[讀取契約](../../../database/proposals/ux-v5/pricing/assessment-read-contract.md)的遮蔽設計，須由資料治理決定是否揭露 |
| G6 | `c_n01_an_approved_quote_can_be_sent` | 核准後找送出入口 | 寫入只有建立、修訂、核決、回執 | 營運可送 LegendFlow | `pricing/commands.py`、`pricing/http.py`；`legendflow_delivery/` |
| G7 | `c_e01_a_revision_explains_*` | 退回後以完全相同的條件重送 | `200 pending_approval`，沒有差異說明 | 修改指定項目並說明差異 | `pricing/commands.py` `_FIELDS`；`pricing/quotes.py` `revise`；`pricing/http.py` |
| G8 | `c_e02_consent_to_an_old_version_*` | 客戶接受舊版 | `409 QUOTE_DECISION_INVALID`，與過期同一代碼，報價與稽核都沒有紀錄 | 顯示版本不符並交營運澄清 | `pricing/commands.py` `execute`；`pricing/repository.py`、`pricing/postgres_repository.py` |
| G9 | `d_n01_an_accepted_quote_opens_*` | 會員申辦時附上已接受的報價 | `422 extra_forbidden` | 帶報價與同意進入原申辦 | `subscriptions/http.py` `SubscriptionCreate`；`subscriptions/service.py` `create`、`_terms` |
| G10 | `d_n01_a_quote_without_a_contract_*` | 財會以報價編號為契約編號開發票 | `201 issued`，1200 元 | 契約成立後才建應收 | `finance_control/service.py` `create_invoice`，查無契約時沒有拒絕 |
| G11 | `d_e01_*`、`e_e02_*` | 讀已接受報價；撤回已接受報價 | 只有 `accepted: true`；`200 withdrawn`，沒有契約欄位 | 列出契約、承接、付款缺哪項；已有契約時轉變更流程 | `pricing/http.py` `read`、`acceptance`；須先完成 G9 |
| G12 | `d_e02_*` | 取代報價早於原約迄日 10 天，或晚 10 天 | 兩者皆 `awaiting_customer`，沒有提示 | 列出重疊或空窗與費用影響 | `pricing/commands.py` `QuoteScope`、`_apply`；契約端為 UC-04 的 G9 |
| G13 | `e_n01_an_expired_quote_reads_*` | 過期後讀報價 | 與過期前完全相同 | 顯示已過期 | `pricing/http.py` `read`；`pricing/commands.py` `get` |
| G14 | `e_n01_a_refusal_keeps_*` | 客戶拒絕後讀報價 | 沒有客戶原因欄位，`reason` 是核准者的理由 | 分類保存原因，也允許未提供 | `pricing/quotes.py` `VerifiedReceipt`；`pricing/http.py` `read` |
| G15 | `e_n01_the_original_opportunity_*` | 對 CRM 原機會的報價遭拒 | 機會仍為 `open`，內容不變 | 回寫原批次結果 | `workers/tasks/crm/consumer.py` 與 `crm/service.py`，並登錄 `pricing.quote_changed` |
| G16 | `e_e03_*` | 遭拒後另一位業務報同一服務 | `201 pending_approval` | 顯示拒絕與聯絡限制，合併重複機會 | `pricing/commands.py` `_apply`；`crm/service.py` `create_opportunity` |

`tells()` 以欄位名稱的關鍵字判斷是否有揭露，正式欄位名由契約負責人決定。G7、G11、G12、G14 修正時若用了其他名稱，須同步調整測試。G9 送出的 `accepted_quote` 也是暫用名稱。

另有一項既有缺口與「未成立不計業績」有關，直接引用：[UC-12 紀錄](../ownership_pool/ux5-attribution-subflow-behavior.md)的 G11，以不存在的契約主張成交仍可獲核准。

## 驗收項目與核對方式

| 驗收 | 核對內容 |
| --- | --- |
| 正式入口 | 新增案例先以 `compose_pricing` 組裝，再由 `create_app` 掛載。報價、評估、申辦、CRM 與財會命令都經 HTTP，沒有改寫儲存狀態。方案沒有入口，以 `plans.py` 的正式命令產生 |
| 終態、版本與稽核 | C-N01 核對六個版本、六筆稽核的動作與人員，以及事件筆數。B-E03 核對三筆稽核與保留的試算版。C-E02、E-E01 核對舊版本內容不變 |
| 被拒時零寫入 | `refuses` 比對該報價的五張資料表，並核對狀態碼與錯誤碼 |
| 原契約與權益 | `untouched` 要求原契約為 `effective` 且有 `active` 權益，並比對全部模組快照、訂閱紀錄與事件 |
| 對客內容 | B-N01 逐欄比對完整預覽，不含續約機率、成本底線或核准理由 |
| 越權 | C-N01：業務、主管、營運與會員都不能代送同意，跨租戶得 404。B-N01：營運不能讀評估，業務不能讀對客預覽 |
| 過期版本與重送 | C-N01：舊版本號得 412，同鍵重送回原結果且五張表不變。C-E03：重送同一查詢不新增版本 |
| 報價、契約、收入分列 | D-N01：接受後契約、應收、收入與歸屬都不變。反例見 G10 與 UC-12 的 G11 |

身分、核決、回執、政策、方案讀數與評估來源都是替身，沿用模組既有的合成資料。報價存於暫存 SQLite，正式 PostgreSQL 行為引用既有兩個儲存測試檔。

## 保留給原卡

- **TBD，待公司核定**：正式金額、授權帶與超額核決者、容量門檻與超負荷標準、報價期限、舊報價撤銷政策、再次聯絡條件。測試中的數值都是合成值。
- 未驗：超出授權帶時轉送正確核決者。目前查無核決原件一律回 `403 QUOTE_REVIEW_UNVERIFIED`，沒有轉送功能。
- 未驗：方案單位預期貢獻、報價轉換率等效益指標，S13.1 至 S13.3 桌面畫面，真實 LegendFlow 與金流。
- UX5-FOUNDATION 與 UX5-SUBSCRIPTION 相依、桌面驗收及兩項驗收紀錄都保留在原卡。
- 合併後由 Supervisor 安排修正。G9 與 G11 會動到 `subscriptions/`，須與 UX5-SUBSCRIPTION 指定單一寫入者。G10 屬 UX5-LEDGER 的檔案，G15、G16 涉及 CRM。

## UX5-PRICING-DEV-18 逐案接回與驗證

本節更新上方 DEV-15 至 DEV-17 盤點。原卡 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md)
接回 W01–W05、UC-13-A–E 與 S13.1–S13.3。母卡、其候選和外部驗收未變更。

### operational_acceptance_sha

- 分支 `codex2/ux5-pricing-dev-18`。基準 `origin/dev@11b71a98245df5eada29bdf0d4fb805ab79a22a2`，
  已含 DEV-17 `78ecd95b1d504d820845e678e7fc4b9d40a0febf`。
- 回溯 DEV-1 至 DEV-17 依次為 `b52f5acd`、`2315035d`、`4de886ba`、`2d305970`、`9df8aa97`、
  `8b5056e8`、`2730a11c`、`0d85634a`、`d2ebc218`、`f4abbcfe`、`c5543a84`、`aef7042f`、
  `441ac1e8`、`5859b66c`、`2cf11015`、`b6e802fe`、`78ecd95b`。
- 本機受測程式、提案及測試版 `efb7149f22920613571012844ce2a0b6c73df465`。
  後續僅追加本節與 DOM 證據。完整候選 SHA 以 PR head 與 Supervisor handoff 同值為準。
  尚無 merge SHA 或正式驗收 SHA。合併後須以實際受測合併版另行登錄，禁止沿用本機 SHA。

### ux_v5_acceptance_report

以下 HTTP 測試指 [test_ux5_pricing_subflow_behavior.py](test_ux5_pricing_subflow_behavior.py)。
測試經 `compose_pricing`、平台 TestClient、正式權限與領域邏輯。合成身份與來源、時鐘、
方案儲存替身、SQLite 報價資料庫、fake provider 與申辦快照的驗證範圍各自獨立。
實際 PG 交易及外部供應商通過與否另判。

| 缺口 | 基準重現與修正位置 | 本次驗證及未接線 |
| --- | --- | --- |
| G1 | 原無入口。API `http.create_plan_router` 使用既有 Plan 與 PlanRepository | A-N01 由建立、送核、拒絕非主管、核准、生效到容量不足、暫停，報價重查同一方案。PG 重播及重啟案例待 hosted |
| G2 | DEV-16 已通過。保留 `QuoteCommands._gate`，送出時再查 | 原 A-E03、D-E03、E-E01 與 `test_ux5_recorded_gap_fix.py` 保留歷史、撤回及已接受證據 |
| G3 | 原同服務並行 201。以 `sale_rights` 的契約服務代碼比對 | B-N01 阻擋重售。期間測試的合法並行改用不同服務代碼，保留原期間斷言 |
| G4 | POST 405。新增 `AssessmentService.save/saved` 與 `PricingJournal` | B-N01 驗證拒絕、授權、原件時點與假設、重播、換內容 409、版本 412、撤權。僅保存內部選擇 |
| G5 | 受限與隱藏皆 404。grant 預設不揭露 | B-E01 分別測無政策、本人核定測試版 403、隱藏案件 404。未知用途維持遮蔽 |
| G6 | 原無送出。新增 /send 與 `delivery_request` | C-N01 驗證固定摘要、角色、同鍵重播、重送拒絕。fake 首送逾時，恢復與重複消費只 lookup，sent 不當同意 |
| G7 | 退回可原樣重提。Quote.revise 保留差異及舊原件 | C-E01 不變更即拒絕，`test_returned_terms_diff_and_original_can_be_traced` 檢查前後金額與退回理由 |
| G8 | 舊同意只回 409。另存已查驗原件並綁原摘要 | C-E02 核對舊版號、重複原件、改綁拒絕、當前無同意，舊原件不得開申辦 |
| G9 | UC-04 拒收報價參照 | strict xfail 保留，待 SUBSCRIPTION。不得用接受查詢自行建立申辦 |
| G10 | 發票入口仍可能用報價編號成立應收 | strict xfail 保留，待 LEDGER。定價不開票 |
| G11 | 原只有 accepted，撤回不顯示契約影響 | `subscription_progress` 以伺服器版次綁定呼叫 UC-04 progress。D-E01、E-E02 驗證缺申辦、錯契約、未過條件與已成立影響，G9 正式對照尚缺 |
| G12 | DEV-17 期間重疊與空窗已通過 | 保留 `test_ux5_quote_period_gap.py`，UI 顯示日期衝突類型、天數與費用待核定 |
| G13 | 截止時讀取原無變化。最新讀取計算狀態 | E-N01 截止時即 expired，預覽 409，歷史不可當同意 |
| G14 | 原無客戶理由。VerifiedReceipt.customer_reason 與內部 reason 分開 | E-N01 同測未提供及實際合成理由，對客預覽不含內部欄位 |
| G15 | 原機會拒絕後仍開啟 | strict xfail 保留，待 OPPORTUNITY 實接結果與跨渠道抑制 |
| G16 | 換業務後再次建立原為 201 | E-E03 從同租戶報價歷程查同客戶同服務拒絕，另測 CRM 聯絡限制拒絕預覽及送出。未寫其他模組 |

### 接線、畫面與回復

- [S13.1–S13.3 合成 DOM](ux5-fixed-quote-workbench.md) 使用既有元件與工作台樣式。
  方案內容、核決與授權動作由宿主提供原件。授權不足、競爭、結果未知不自動重送。
  S13.2 可查回已保存版本。S13.3 操作送出前須比對對客預覽。真實瀏覽器與桌面截圖待授權環境。
- [方案](../../../database/proposals/ux-v5/pricing/plan-persistence-contract.md)、
  [評估](../../../database/proposals/ux-v5/pricing/assessment-read-contract.md)、
  [固定報價](../../../database/proposals/ux-v5/pricing/quote-http-contract.md)
  及 [SQL](../../../database/proposals/ux-v5/pricing/quote-lifecycle.sql) 均為提案。
  未動共用產物或正式 migration。正式角色、政策、容量、條件原件、申辦關聯、傳送及回執驗證需由宿主與 steward 串接。
  回復先停新指令與新傳送，保留所有報價、方案、journal、稽核、待送事件與重播鍵，
  先查未決原件再恢復。未執行正式異動或復原演練。
- 未啟動產品服務、瀏覽器伺服器、Docker 或真實外部程序。未修改其他卡、外部專案或核准任何正式政策。
  G9、G10、G15、共用 API/Event、PG16、必要 CI、Antigravity 獨審、合併及原卡外部驗收仍在交付門檻內。

### DEV-18 實跑紀錄

在指定 worktree，PATH 前置本庫共用 .venv/bin，設定
`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:`。
下表 `T=tests/modules/pricing`，除基準列外，程式與測試均對應上列受測版。
首次未設 PYTHONPATH 時誤載另一工作樹，收集失敗，排除該次結果。

| 命令 | 退出碼與實際結果 |
| --- | --- |
| 基準 `python -m pytest $T/test_ux5_pricing_subflow_behavior.py --runxfail -q --tb=line` | pytest 1，19 通過、15 失敗。G2 與 G12 已過 |
| `python -m pytest -q --runxfail --tb=line -p no:cacheprovider $T/test_ux5_pricing_subflow_behavior.py` | 1，36 通過、3 失敗。G9 回 422 extra_forbidden，G10 回 201 issued，G15 機會仍 open |
| `python -m pytest -q $T --tb=short -p no:cacheprovider` | 0，506 通過、94 略過、3 strict xfail、0 其他失敗，兩則套件棄用警告 |
| `PRICING_DOM=1 node --test $T/*.test.mjs` | 0，90 通過、0 略過、0 失敗 |
| 在 apps/admin 執行 `node_modules/.bin/tsc -p tsconfig.app.json --tsBuildInfoFile /tmp/ux5pricing18.tsbuildinfo` | 0，無型別錯誤 |
| `python -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage -p no:cacheprovider --tb=line` | 0，1 通過，48 未選。僅驗證 CI 清單 |
| `git diff --check origin/dev` | 0 |

本機 PostgreSQL 16.2 單使用者 SQL 載入案例通過。hosted 限定的 61 項方案及 33 項報價案例略過，
其中新增 `test_plan_http_replay_competition_and_restart` 與 `test_journal_is_atomic_with_core_audit_and_outbox`。
不可由 SQLite、儲存替身或單使用者驗證推論 RLS、跨連線競爭或正式環境已通過。

中間回歸曾出現未配置的唯讀端 POST 改回 428、用途遮蔽多查 grant、
接受查詢欄位及一般讀取契約影響欄位不符。已保留唯讀端 405 及原遮蔽查詢次數，
契約影響只在接受查詢及撤回後顯示，完整回歸已覆蓋。未改母卡驗收結論。

## DEV-18 首輪獨審退修與接回

接回原卡 UX5-PRICING 的 W01–W05。沿用上節 G1 至 G16 矩陣與外部責任分工。
Antigravity 退回 [PR #637](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/637)
候選 `b4f408fc0987d65c780deb205e79ea2c969c1cde`。基線
`11b71a98245df5eada29bdf0d4fb805ab79a22a2`。分支 `codex2/ux5-pricing-dev-18` 保留已發布歷史。
Python 與 SQL 受測版 `bed61a88c4575dc511c49e1c961fb31667d11578`，其後僅新增四個 Node 案例及文件。
前端最終受測版 `ff0771ef4a75c06ed7a1b097406ef282fe87bf46`。候選完整 SHA 以實際推送後
Supervisor handoff 的 candidate_sha 及同版 PR head 核對。尚無合併或 operational_acceptance_sha，
不得以此取代合併後的 ux_v5_acceptance_report。

### 修復邊界與最小重現

沿用上節環境，令 `T=tests/modules/pricing`、`F=$T/test_ux5_pricing_subflow_behavior.py`。
先在退回版執行 `python -m pytest $F --runxfail -q --tb=line`，36 通過，3 失敗。
將首批回歸放入退回版後，`python -m pytest -q $F -k 'review_ or assessment_can_be_saved or approved_quote_can_be_sent' --tb=line`
退出 1，8 失敗，37 未選。原始現象按下表列出。後續擴充正式入口與負例，以下測試名稱均可用 pytest -k 定位。

| Finding 與觸發條件 | 舊候選結果、實作依據 | 修正版證據與限制 |
| --- | --- | --- |
| F1 評估寫入及重播 | SQLite 已有 journal，audit 和 outbox 各 0。repository._Transaction 改用同一交易與雜湊鏈追加，依種類區分同資源同版，分別外鍵連向 history 或 journal | assessment_can_be_saved 確認兩者各 1、同 correlation_id。journal_outbox_failure 注入 outbox 錯誤，原件與稽核一起回滾。澄清額外產生的兩筆紀錄亦逐表驗證 |
| F1 SERIALIZABLE 同鍵及不同鍵競爭 | 原 PricingJournal.append 在 INSERT 0 列直接拋 412。現拋共用 _StaleSnapshot，PostgresQuoteRepository.write 重新核權、重讀指紋及版本。SQL 提案增租戶、同租戶 actor 外鍵以及 kind、正版本、指紋檢查 | test_journal_race 三案及 test_journal_zero_rows_retries_visible_winner 使用正式 PG adapter，後者以 trigger 強制零列。此處只核對程式路徑，兩連線情境須 hosted。原有預期版本不符仍為 412 |
| F2 G1 方案 HTTP | 非建立操作查無原件回 412、建立回 200，缺項 detail 遺失。http.create_plan_router 在保留鍵前檢查存在性，PlanBlocked 保留具體欄位。建立與 PG 收據同為 201 | review_plan_missing_and_get_body、review_plan_incomplete、review_plan_source_outage 驗證 404、GET 帶內容 422、201、追蹤 ID、缺項 409 與來源失敗 503。composition 額外保留 /pricing/plans，manual_router 三路均拒重複 |
| F2 最新為草案時停售、恢復 | 原取 releases[-1] 將已核准版誤報 draft。HTTP 依已驗決定的 version_digest 取目標版，PlanRepository 回對應 number 與 digest | review_controls_target 依序建立、送核、核准、另開草稿、停售、恢復，控制回 suspended、effective，GET 保留 draft。正式容量權威及 PG 回放待接 |
| F3 G5 用途遮蔽 | 草稿字串原回 403。assessment_service.DisclosurePolicy 限正版本、核定且生效的半開期間，受限案先遮蔽非本人，assessment_http 在提示前複驗身份 | review_unapproved_disclosure、gap_b_e01、restricted_policy_rechecks_issuer 驗草稿、未生效、過期、非承辦主管及授權漂移 404，僅本人有效政策有提示，撤權 403 不洩用途。正式設定預設關閉 |
| F4 G8 撤回後收到舊同意 | 原同版無澄清、嚴格驗證器回 403；倒序搜尋會把撤回版當核准版。QuoteCommands._clarify 依時間序逐摘要核對首次核准，驗證後保留原件並回 409 | review_withdrawn_consent 兩案均記 v2，涵蓋 v3 撤回及再修訂重核。既有 expired、replaced、cannot_rebind 案核對報價不前進、稽核和事件各增一筆、不可移用 |
| F5 G3、G16 權利與跨業務拒絕 | 錯型別原回 409，拒絕後仍可預覽。_gate 驗 bool、frozenset，QuoteScope 驗解除原件集合，preview 和 accepted_for_application 依實際製單者查其他拒絕 | review_invalid_rights 回 503。review_other_refusal 先核准兩筆，再由另一承辦人記拒絕，預覽 409、申辦不可用，解除指定原件後才放行 |
| F5 G4、G6、G11 追蹤與查回 | 收 sent 後用原版 recover 曾拋 QUOTE_DELIVERY_UNAVAILABLE。delivery_request 依已提交預約版查原 digest，application 捕捉來源 ValueError，assessment_service.save 沿用請求追蹤 ID | approved_quote_can_be_sent 驗逾時、查回及版本前進後僅查原件。review_progress_value_error 顯示 unknown 與 verify_before_action。只用合成傳送端及申辦來源 |
| F6、F7 畫面 | 保存版、重掛、換帳號與回應驗證 | [原工作頁證據](ux5-fixed-quote-workbench.md) 有逐案重現、修正、命令與本版 DOM |

中間迭代曾有 SQLite 建表順序錯誤、舊斷言未計澄清事件、共用合成客戶已有拒絕、修訂 fixture
重用了 offer_version。已更正建表、明列額外事件並確認報價歷程不變，改用獨立客戶和新方案版號。
UI 衝突後驗證查詢及比較兩個操作，無提交入口。偽造欄位須顯示回應不符。

### 最終驗證與未驗項

- `python -m pytest -q --runxfail --tb=line -p no:cacheprovider $F` 退出 1，46 通過、3 失敗。
  G9 申辦拒絕 accepted_quote (422)，G10 無契約仍開出應收 (201)，G15 原機會仍 open。
  三案 strict xfail 原樣保留，依序等待 SUBSCRIPTION、LEDGER、OPPORTUNITY。
- `python -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage -p no:cacheprovider --tb=line`
  退出 0，1 通過、48 未選，僅核對清單。
- 完整異動以 `git diff --name-only b4f408fc HEAD` 查閱。只修改定價前後端、測試與提案。
  SQLite 為新建合成庫，未遷移舊測試檔。正式資料庫、共用 API/Event、對客傳送及簽驗、
  申辦對照、獨審、同 SHA CI、合併和母卡驗收均另待核對。
- `python -m pytest -q $T --tb=line -p no:cacheprovider` 退出 0，519 通過、98 略過、
  3 strict xfail、0 其他失敗、2 則相依套件棄用警告。單使用者載入 SQL 案例通過。
  61 項方案與 37 項報價 hosted PG 案例未執行，包含新增四項 journal 競爭與零列重試。
- `python scripts/validate_sql.py`、`python scripts/validate_contracts.py`、
  `python scripts/validate_docs.py`、`git diff --check origin/dev` 各退出 0。
  主庫語法檢查涵蓋 14 檔 2819 敘述。另對 database/proposals/ux-v5/pricing 的兩個 SQL
  以 `pglast.parse_sql` 解析，quote-lifecycle 33、plan-versions 28 敘述，退出 0。
  共用契約檢查 295 操作、555 schemas、74 事件，未把定價提案當作已登錄契約。
- `git diff --exit-code ff0771ef HEAD -- apps/api apps/admin 'tests/modules/pricing/*.py' 'tests/modules/pricing/*.mjs' 'database/proposals/ux-v5/pricing/*.sql'`
  退出 0。最後只更新文字與 DOM 證據。前端 104 項通過及 TypeScript 結果見工作頁證據。

## DEV-20 兩輪退修後的行為

早期測試數與缺口只記錄當時狀態。兩輪逐項結果、現有邊界與原件核對見 [host-handoff.md](../../../project/ux-v5-evidence/UX5-PRICING/host-handoff.md)。

- 客戶拒絕同一服務後，原業務也須有經核實的新需求才能再報價。機會改綁不能沿用舊報價、申辦或同意。
- 已有契約時撤回報價回 409 `QUOTE_CHANGE_BLOCKED`。申辦進行中或待查時不能改價，申辦待查也不能撤回。
- 交付結果未明時，即使條件過期也不能撤回或改價。重啟只查已保留的原摘要。確認交付後另按回執及有效期限判定。
- 申辦進度須與 M01、M02 的租戶、申辦、客戶、原契約、方案和逐項服務一致，否則標示未知。過期同意不能開新交易，營運仍可唯讀追蹤已綁定且相符的申辦。
