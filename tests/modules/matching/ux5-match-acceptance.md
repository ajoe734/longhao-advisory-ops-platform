# UX5-MATCH｜UC-03 差異表與驗收證據

規格為 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md)，設計為 `440793a2:docs/ux-v5/` 的 UC-03、S03.1、S03.2。本檔對照已合併的 UX4-MATCH 與 MATCH-DEV-2 至 DEV-21，只補剩餘差異。首輪交審，沒有既有退修。

**結果：[DEV-19 缺口表](ux5-matching-subflow-behavior.md)剩餘的 16 項補上 14 項，另補 DEV-20 留下的釐清按鈕。G16 與 G17 仍缺，修正位置不在本卡寫入範圍。**

- 實作起點 `53c664e6`，其後以一般合併接入 `origin/dev@6ab5e3f1`，已含 DEV-21 的合併版（PR #553）。
- 候選 SHA 記在 handoff 與 PR。

## 需要先知道的事

1. **G16 未修。** 原服務因適合度被暫停後，恢復適合也不會自動恢復。M02 `contracts_entitlements/service.py` 的 `_compute_target` 讓 `suspended` 永遠維持 `suspended`，須由 M02 區分人工暫停與適合度暫停。
2. **G17 未修。** 資料逾期時沒有通知客戶。需要通知模組訂閱事件並核定範本。只新增沒有訂閱者的事件不會真的送達，所以本卡沒有加。
3. **「重新評估」仍可在沒有新資料時按下。** 設計只在有新資料、新規則或核定事件時啟用。`tests/e2e/ux5_uat/matching.mjs` 的第二個視窗會在沒有新資料時按這個按鈕，該檔不在本卡範圍。重按只留稽核，不會產生新評估。
4. **瀏覽器畫面未實測。** 本機不得啟動瀏覽器。抽屜與表單的行為以 JSDOM 掛載正式 App 驗證，1440×900 的版面須由 hosted 或 Windows 驗收環境補跑。
5. **政策值待核定。** 投資期限、流動需求與偏好的題目代碼沿用 DEV-19 測試的暫定名稱。M05 型錄目前沒有期限與流動需求欄位，只有合成型錄會提供。沒有提供時不比對，也不自訂門檻。
6. **G15 只修了合成投影。** 正式的 M02 適合度來源也須套用同一規則：評估未涵蓋該申辦的服務時，不得改變它的狀態。

## 子流程差異表

「行為」指 [test_ux5_matching_subflow_behavior.py](test_ux5_matching_subflow_behavior.py)，「畫面」指 [ux5-clarification-case.test.mjs](ux5-clarification-case.test.mjs)，「契約」指 [qa/test_ux_v5_matching.py](../../../qa/test_ux_v5_matching.py)。

| 步驟或例外 | 補前 | 現況 | 本次修改與證據 |
|---|---|---|---|
| A-1 必要條件 | 需修改（G1） | 已符合 | 期限與流動需求參與判斷，缺答案列待釐清。行為 `a_short_horizon_or_unmet_liquidity` |
| A-2 偏好排序 | 缺（G2） | 已符合 | 只排序合資格組合。行為 `eligible_models_follow_the_stated_preference` |
| A-3 檢視待釐清 | 需修改（G4、G5） | 已符合 | 抽屜顯示更新時點與期限，歷史評估保留當時的值。行為 `the_reviewer_sees_*` |
| A-4 交會員選擇 | 已符合 | 已符合 | 未修改。既有 `a_e01`、[qa v4](../../../qa/test_ux_v4_matching.py) |
| A-5 業務檢視 | 缺（G3） | 已符合 | 新增唯讀查詢與客戶頁區塊，不含任何原因。行為與畫面的 `sales_reads` |
| A-E01 目錄暫停 | 已符合 | 已符合 | 未修改。行為 `a_e01` |
| A-E02 資料缺少 | 已符合 | 已符合 | 未修改。既有 qa v4，DEV-21 補 503 |
| B-1 顯示無匹配與原因 | 需修改（G12） | 已符合 | 統計增加原因分布。行為 `the_statistics_explain` |
| B-2 區分誤填與不符合 | 缺（G7、G8），按鈕停用 | 已符合 | 可保存六種判斷，顯示網站更正案與回覆，無匹配也能請求釐清。行為 `the_open_website_correction` |
| B-3 確認無匹配 | 缺（G7） | 已符合 | 行為 `confirm_that_nothing_is_suitable`，畫面 `confirming No Match` |
| B-4 有新事實才重評 | 已符合 | 已符合 | 未修改。行為 `b_n01_no_match_stays` |
| B-E01 強行推銷 | 需修改（G9） | 已符合 | 可提規則檢討，結論不變。行為 `an_explanation_cannot_lift`、`a_rule_review` |
| B-E02 同步失敗 | 需修改（G11） | 已符合 | 回報後移出分母，原評估保留。行為 `caused_by_a_failed_sync` |
| C-1 只重評受影響項 | 需修改（G15） | 已符合，限合成環境 | 其他服務的否決不再暫停原服務。行為 `a_denial_for_another_service` |
| C-2 比較服務影響 | 缺（G13） | 已符合，限合成環境 | 接上契約來源，未使用模型的契約另列。行為 `the_contract_source`、`an_open_upgrade` |
| C-3 提出處理建議 | 缺（G14） | 已符合 | 只接受仍有效的本人契約，不改契約與權益。行為 `a_handling_can_be_proposed`、`a_terminated_contract` |
| C-4 保存新版結論 | 已符合 | 已符合 | 未修改。行為 `c_n01_a_model_risk_change` |
| C-5 恢復有效服務 | 缺（G16） | **缺** | 見上方第 1 點，保留 strict xfail |
| C-E01 逾期未更新 | 缺（G17、G18） | **部分缺** | 統計已顯示到期、完成與逾期件數。通知仍缺，保留 strict xfail |
| C-E02 升級不符 | 已符合 | 已符合 | 未修改。行為 `c_e02` |

## 畫面狀態差異表

| 畫面狀態 | 補前 | 現況 |
|---|---|---|
| S03.1 有合資格組合 | 需修改 | 新增「查看可申辦服務」，只列合資格組合。逐條原因、期限與資料時點在抽屜 |
| S03.1 沒有合適組合 | 需修改 | 「請求釐清」可用，確認結論後可重讀 |
| S03.1 資料無法取得 | 已符合 | DEV-9、DEV-10、DEV-21。回報傳輸失敗後也顯示此狀態 |
| S03.1 結果已過期 | 已符合 | DEV-14、DEV-15 |
| S03.2 可釐清 | 缺 | 已補，可寫結論，不能修改客戶原答案 |
| S03.2 等待客戶 | 缺 | 已補，列出更正案與最後回覆。收到新版資料後自動重評 |
| S03.2 判斷與規則衝突 | 缺 | 已補，只能提規則檢討，沒有放行單一客戶的操作 |
| S03.2 既有服務待決 | 缺 | 已補，在契約影響區塊逐件提出建議 |
| 共用狀態 | 已符合 | 載入、失敗、無權限、結果未知與版本衝突沿用共用 `StatePanel` 與原有恢復流程，沒有第二套狀態機 |

## 完成結果

| 驗收條件 | 證據 |
|---|---|
| 會員取得附理由的清單，選擇由會員決定 | qa v4 `comparison_is_deterministic`、行為 `a_e01` |
| 真正不適合者停止推薦 | 行為 `confirm_that_nothing_is_suitable`、`an_explanation_cannot_lift` |
| 資料錯誤能更正並重評 | 行為 `the_open_website_correction`、`b_n01_no_match_stays` |
| 新結論影響正確範圍並保留歷史 | 行為 `c_n01_*`，每案重讀舊評估。例外為 G16 |
| 負向權限 | 行為 `not_authorized`、契約 `another_tenant_and_a_withdrawn_approval` |
| 結果未知與恢復 | 畫面 `an unknown judgement`：先查詢，再以原鍵與原內容重播 |

## 契約與儲存

- 新增 4 個操作，既有評估回應的欄位不變。`PortfolioMatchingMetrics` 增加 5 個欄位，事件的 `action` 增加 6 個值。理由文字不進事件。
- 舊修訂不需要 migration 就能讀取，重新編碼後位元組相同。見[持久化契約](../../../database/proposals/ux-v5/matching/persistence-contract.md)與 `test_revisions_saved_before_the_new_fields_still_load_and_keep_their_bytes`。
- `synthetic-match-v1` 沒有改名，因為本卡範圍外的 `receipt.py` 與 qa v4 固定比對此值。新條件只在上架版寫明要求時生效，候選會記錄上架版本。
- 業務查詢沿用 M01 的範圍：`sales` 可讀同租戶客戶，沒有歸屬限制。
- 結果未知的判斷會暫存在該分頁的 `sessionStorage`，內容包含理由文字，以便原樣重播。確認結果後即刪除。

## 舊版重現

起點 `53c664e6` 的行為測試檔有 16 個 strict xfail，各自停在缺口表所列的 `SpecGap`。本次將其中 14 個改為一般案例，斷言改用新的釐清端點，並補上拒絕、重播與歷史不變的檢查。原本暫定的命令名稱已換成正式名稱。

## 實跑結果

Python 3.12.3、Node 22.23.5。Python 命令都設 `PYTHONPATH=.:apps/api/src`，並加 `-p no:cacheprovider -q -rs`。`node` 測試需要專案 venv 在 `PATH` 前面，`apps/admin/tests` 另需先執行 `npx vite build`。

合併 `origin/dev` 之前的完整回歸：

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `tests/modules/matching/test_ux5_matching_subflow_behavior.py` | 0 | 28 通過、2 xfail（G16、G17） |
| `tests/modules/matching` 其餘 pytest | 0 | 277 通過、12 略過 |
| `qa/test_ux_v5_matching.py`、`qa/test_ux_v4_matching.py` | 0 | 17 通過 |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 175 通過 |
| `tests/modules/kyc_suitability` | 0 | 34 通過 |
| `tests/modules/contracts_entitlements` | 0 | 42 通過 |
| `tests/modules/ux5_subscription`、`qa/test_ux_v4_subscriptions.py` | 0 | 17 通過、10 xfail（既有） |
| `tests/modules/customer_identity_application` | 0 | 219 通過、22 xfail（既有） |
| `tests/modules/legendflow_delivery` | 0 | 326 通過 |
| `tests/diagnostics/test_ux5_subscription_persistence.py` | 0 | 12 通過 |
| 客戶模組與 `apps/admin/tests` 的 Node 測試 | 0 | 219 通過、1 略過 |
| `tests/e2e/ux5_uat/test_matching.py`、`test_ci_integration.py`、契約 patch、catalog 計數 | 1 | 114 通過、2 失敗，見下 |

- **兩項失敗都在 `test_ci_integration.py`。** `test_checkout_and_pair_across_tool_product_and_mixed_commits` 的內層腳本改用系統 `python3`，本機沒有安裝 pytest。`test_pg16_module_storage_step_enforces_junit_counts_and_zero_skips` 逾時，兩次執行失敗在不同參數（先是 `[pass]`，單獨重跑時是 `[empty]`），各參數都至少通過過一次。沒有在基準版上重現成功，結果以同版 hosted CI 為準。
- **12 項略過** 是既有的 PostgreSQL 多連線案例，只在 hosted 執行。

合併 `origin/dev@6ab5e3f1` 之後重跑。主線差異只有客服模組與型錄測試，匹配檔案與起點相同。重跑期間只刪除了 `synthetic.py` 檔尾的一個空行：

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| UC-03 行為測試檔、`qa/test_ux_v5_matching.py` | 0 | 37 通過、2 xfail、0 略過 |
| DEV-21 回歸、儲存編碼、契約影響兩檔、`tests/e2e/ux5_uat/test_matching.py` | 0 | 249 通過、0 xfail、0 略過 |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 175 通過、0 略過 |
| `npx tsc -b`（`apps/admin`） | 0 | 通過 |
| `scripts/validate_contracts.py` | 0 | 244 操作、426 schema、64 事件 |
| `scripts/check_contract_generator_parity.py`、`validate_docs.py`、`check_public_repository.py`、`git diff --check` | 各 0 | 通過 |

## 未驗與接回

- 1440×900 瀏覽器畫面、PostgreSQL 多連線案例，以及上述兩項 CI 整合測試，以同版 hosted CI 與 Windows 驗收環境為準。
- G16 交 M02（UX5-SUBSCRIPTION），G17 交通知範圍的負責人，「重新評估」的啟用條件須與 UX5-UAT 同步調整。
- `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 須在合併後以 merge SHA 重跑再提交，目前沒有。
