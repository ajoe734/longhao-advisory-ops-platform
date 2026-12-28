# UX5-SERVICE 驗收探針依據

前半說明 S14.2 探針使用的兩個種子案件，後半說明 S14.1 至 S14.3 的 1440×900 流程。資料全部為合成，沒有連接外部系統。

## 逐案判定

M14 只有一筆退款，由客服在「帳單與服務期間」案上提出，狀態 `approval_pending`，尚待財會覆核。種子步驟在 `synthetic_seed.py` 的 `finance_operations()`，以 `case_id` 指明所屬案件。

| | 合成客服受理 | 帳單與服務期間 |
| --- | --- | --- |
| 建立者 | 客服，建案時連結契約 | 會員本人，沒有填契約 |
| 客戶 | 合成客戶甲 | 合成客戶甲 |
| 案件契約 | 甲的契約 | 未連結 |
| 退款的 `case_id` | 不是本案 | **是本案** |
| 退款的客戶、契約、原付款 | 同客戶、同契約，但屬於另一案 | 甲、甲的契約、甲的原付款 |
| `linked_refund_id` | 空值。本案沒有退款 | 空值。財會確認後才連結，待覆核不等於沒有退款 |
| 應否因退款擋結案 | 不應擋 | 應擋。客戶的退款請求還沒有結果 |
| `X-Service-Closure-Block` | `notice_required`（尚無本輪通知證據） | `refund_outcome_pending` |

產品只查 `case_id` 等於本案的退款（`SyntheticCaseSources.case_refund`），同客戶、同契約的其他案件不受影響。兩案判定都正確，因此更新探針的逐案預期。

## 查核時發現並修正的缺陷

「帳單與服務期間」這類會員自建案沒有契約與付款。退款確認後，歸屬核對一直回 `refund_ownership_mismatch`。承辦只能補連付款，不能補連契約，因此無法結案。

- 重現：在 `013d0c13` 上，`save_case_progress` 帶 `contract_id` 回 422 `unsupported fields: contract_id`。
- 修正（`8004bfc7`）：「儲存處理」可補連原契約。契約與付款分別由 M02、M14 核對為同一客戶，已連結者不可改換，不符回 409。退款歸屬的核對沒有放寬。
- 測試：`test_ux5_case_continuity.py::test_refund_blocks_only_the_case_it_was_requested_for` 同時證明同契約的另一案可以結案。畫面測試在 `service-workspace.test.mjs`。

## 已更新的探針

- `run.py`：佇列列改取自佇列查詢，另由 M13、M02、M14 的儲存庫匯出原始紀錄 `source.originals`。原本的 `cases` 取自明細回應，已含 `context`，不能作為獨立依據。執行前後的原始紀錄也須一致。
- `service.mjs`：逐案核對阻擋值、原話、退款狀態。明細只准比佇列列多出 `context`。
- `test_service.py`：逐案預期，並核對退款所屬的案件、客戶、契約與原付款。

## 合跑時的誤判（已修正）

`b2dd1af3` 的 hosted `ux5-uat`（run 51734915963）有 14 項失敗：13 項在 `test_service.py`，1 項是 `test_runner.py::test_all_selected_share_member_fixture`。前者起因於收據規則仍是舊的，見下節；後者另有本節的 `run.py` 誤判。

- 原因：`--all` 合跑時，S16.2 會為同一客戶新增一筆退款，`case_id` 為空。S14.2 的前後比對納入全部退款，因此誤判服務資料有變動，回 `service business effects`。
- 修正（`10904ed9`）：只比對有 `case_id` 的退款，以及本案的契約。
- 回歸：`test_service.py::test_refund_changes_that_concern_the_cases`。無案件的退款不算變動；任一案多出退款，或原退款狀態改變，都必須判為變動。
- 負向對照：同一組測試配上修正前的 `run.py`，無案件退款一例失敗，其餘三例通過。

## S14.2 收據規則（`4d19e9ca` 已套用）

合併 dev `63967ad1`（含 PR 569 的後續 PR 611）後，`receipt.py` 改為：

- `context` 逐欄由 `source.originals` 重建，並核對種子的原話與事件。沒有任何欄位取自明細回應。
- 明細必須等於佇列列加上重建的 `context`，其餘欄位維持嚴格相等。舊的「明細等於佇列列」判讀已移除。
- 阻擋值依退款所屬案件決定，兩案不共用。

負例 `test_reject_service_context` 共 43 例。每例都重算雜湊，因此是由原始紀錄比對拒絕，並核對拒絕理由。

| 情境 | 例數 |
| --- | --- |
| 兩案各自缺 `context`、多出欄位、明細其他欄位不符 | 6 |
| 兩案各自竄改 `context` 的 13 個欄位 | 26 |
| 兩案的 `context` 互換 | 1 |
| 兩案各自用錯阻擋值、缺阻擋值，以及互換 | 5 |
| 佇列列混入 `context` | 1 |
| 原始紀錄的退款改屬另一案、改為已完成、原話不同、多出下一步 | 4 |

## 寫入紀錄的核對（合併後驗收 A1，`bf467257` 修正）

合併提交 `2aa55ba7` 的驗收（review `814d2e44`）發現，`service_flow()` 只檢查路徑含案件 ID、版本有值、時間在流程起訖之間，因此接受被竄改的寫入紀錄。這是驗收工具的缺陷，產品碼沒有修改。

| 竄改 | 案例 | 舊工具 | 修正後的依據 |
| --- | --- | --- | --- |
| 結案請求換成重開的路徑 | `wrong_endpoint` | 接受 | `SERVICE_PATHS` 核對每個操作的完整路徑 |
| 校正指向 `missing` 或另一筆履約 | `wrong_correction`、`other_fulfillment` | 接受 | 路徑中的履約 ID 必須是儲存庫的原紀錄 |
| If-Match 由 2 改為 3 | `wrong_version` | 接受 | `SERVICE_WRITES` 列出每筆的預期版本 |
| 重開早於前一筆結案 | `reverse_write` | 接受 | 時間不得早於前一筆 |
| 寫入時間、流程起點沒有時區 | `naive_write`、`naive_start` | `TypeError` 中斷 | 一律要求時區，以 `ValueError` 拒收 |
| 工時紀錄缺少、未指向原紀錄、ID 重複 | `missing_source`、`wrong_source`、`reused_source` | 沒有這項證據 | `ServiceFlow.evidence()` 匯出 `time_records`：兩筆紀錄的 ID 與所取代的 ID |

`test_reject_flow_write` 另對 13 筆寫入逐筆竄改端點、多餘路徑、案件、版本、先後與時區，共 78 種，全部以 `ValueError` 拒收。

舊工具（dev `870e7e3b` 的 `receipt.py`、`run.py`）配上新測試：上表 10 例與 13 個逐筆案例失敗，原有 34 項通過。逐筆案例的第 0、1 筆例外：舊工具會因重送比對而拒收，失敗的是理由不符。

## S14.1 至 S14.3 的 1440×900 流程

`service.mjs::serviceFlow` 在 S14.2 探針之後執行，只跑 1440×900。寫入由畫面操作送出，落在另外三個合成 App（`run.py::ServiceFlow`），不影響 S14.2 的唯讀核對。唯一例外是 `case-conflict` 的另一分頁儲存，由頁面內的請求送出。

收據規則 `receipt.py::service_flow` 逐張核對 26 張畫面的文字、不得出現的文字、停用的按鈕、入口、角色、版面溢出、表單欄位重疊與截圖雜湊；再核對 13 筆寫入的完整路徑、版本與先後，以及模組儲存庫的最終結果。

| 範圍 | 畫面 |
| --- | --- |
| S14.1 | `schedule-full`、`-outage`、`-denied`、`-empty`、`-due`、`-unknown`、`-booked`、`-unanswered`、`-moved` |
| S14.2 | `case-unknown`、`-progress`、`-load-failed`、`-waiting`、`-conflict`、`-withdrawn`、`-restricted` |
| S14.3 | `close-refund`、`-time`、`time-corrected`、`close-ready`、`-unknown`、`closed`、`reopened`、`close-silent`、`cost-estimated` |
| UC-14-E | `activity` |

| 要求 | 證明方式 |
| --- | --- |
| 負向權限 | 業務人員開啟履約日程，只看到無權限說明，沒有義務內容 |
| 結果未知 | 回應遺失後以同一金鑰重送，伺服器回 `Idempotency-Replayed`，義務仍只有一筆約定 |
| 未送達 | 先重讀原案才可重送原請求，只留一筆處理紀錄 |
| 版本衝突 | 另一分頁先儲存後，舊分頁得到 412，內容未寫入 |
| 結案結果未知 | 查詢後顯示已結案，舊操作不再提供，處置只有一筆 |
| 改期與未回覆 | 原到期日不變，完成次數仍為 0 |
| 登錄時校正工時 | 保留來源 18 分鐘、登錄 15 分鐘與理由 |
| 事後校正工時 | 原執行人再校正為 14 分鐘，15 分鐘的原紀錄保留並標為已取代；主管查看顧問的履約時沒有校正表單 |
| 活動與銷售分開 | 不同意聯絡者完成活動後，商機資料不變 |

負例：`test_reject_flow_screen` 26 例，逐一移除每個必要文字、加入禁止文字、啟用應停用的按鈕；`test_reject_flow_evidence` 33 例，涵蓋缺件、角色、案件、截圖、重送、衝突與最終結果。

這條流程找出並修正的缺陷：

| 觸發情境 | 位置 | 修正前 → 修正後 | 測試 |
| --- | --- | --- | --- |
| 讀取原案時斷線 | `ServiceFulfillmentWorkbench.tsx::readable` | 直接顯示瀏覽器的英文 `Failed to fetch` → 說明原案未完整載入，未送出的內容保留 | `service-workspace.test.mjs`「S14.2 losing the connection…」；流程 `case-load-failed` |
| 帶入來源工時，或選擇核准紀錄 | `service/styles.css`；`service.mjs::observe` | 選單過寬，蓋住「實際時間」與「通路」，文字無法閱讀 → 欄位不超出自己的格子（`a09c9185`） | 舊版以 run 51971790886 的 `service-close-time-1440.png` 為證；新版由流程的 `covered` 檢查，須真實瀏覽器 |
| 查看首次回應期限、履約、通知與回執時間 | `ServiceFulfillmentWorkbench.tsx`、`CaseDetail.tsx` | 顯示 UTC 原字串，易誤讀 8 小時 → 臺北時間（`a09c9185`） | S14.2 標頭由 `receipt.py::taipei_time` 獨立計算比對；流程 `close-ready` |
| 收據中重送使用新的金鑰 | `receipt.py::service_flow` | `KeyError` 中斷 → 以 `wrong service flow replay` 拒絕（`af5a8695`） | `test_reject_flow_evidence[new_key]` |

## `20ad7a9e` 退修的修復

審查來源：Antigravity 對 `20ad7a9ef4d74d6cf2a33a422f720287b94531d7` 的退修。「舊版」指該 SHA 的產品碼配上本次新增的測試。

| 觸發情境 | 位置 | 舊版 → 修正後 | 測試 |
| --- | --- | --- | --- |
| F1：執行人事後要校正工時 | `service.py::_fulfillment_actions`、`fulfillment.py::to_api`、`build_contracts.py`（`ServiceFulfillment`）、`ServiceFulfillmentWorkbench.tsx` | 畫面看案件層權限，伺服器從不提供，表單永遠不出現 → 每筆履約各自帶 `allowed_actions`，只有原執行人可校正自己尚未被取代的紀錄 | C `only_the_performer…`（兩名承辦、主管、403 負例、舊分頁）；U「a corrected entry…」「work by two people…」；流程 `time-corrected`、`cost-estimated` |
| F1：校正結果未知後重送 | `ServiceFulfillmentWorkbench.tsx::replayBlock` | 看案件層權限 → 核對目標履約列；該列不在或已無權限就不得重送 | U「a correction with an unknown result…」三例 |
| F2：先記行政工時，後補連契約 | `costs.py::CostEvidence.query`、`ServiceCostEvidence.tsx::hasCostEvidence` | 成本永久回 409 → 行政工時可沒有契約；指向其他契約，或使用契約服務卻沒有契約，仍拒絕 | C `work_recorded_before…[billing]`；`test_ux5_service_costs.py::test_administrative_work_may_predate…`、`…revision_read_before…`；U「administrative time recorded before…」 |
| 註記：已有他案併入的案件再併入更早案件 | `case_context.py::link_original_case` | 最早的原案漏列第一次併入的案件 → 已併入的案件一起改指最早原案，各案留下併案紀錄 | C `joining_a_case_that_others_joined…`；P `continuity`（需 PostgreSQL） |

修復時一併處理的同類問題：

- 先記行政工時，再把案件改列專業提問。後端可算出成本，畫面卻因案件已在顧問佇列而拒絕顯示。已移除該條件，測試為 C `work_recorded_before…[research_question]` 與 U 同一例。
- 校正送出後，已送出的內容仍被當成未送出的草稿保留。現在會清除，測試為 U「a correction with an unknown result…」第一例。

舊版實際結果：後端 6 例、畫面 6 例全部失敗；修正後全部通過。

### 履約回應新增欄位對既有測試的影響

履約列現在依讀取者帶不同的 `allowed_actions`，因此「執行人的寫入回應等於他人讀到的清單」不再成立。這類斷言改為他人讀到的 `allowed_actions` 必須是空清單，其餘欄位仍須完全相同：`test_ux5_annual_review.py` 1 處、`test_ux5_service_subflow_behavior.py` 4 處、`qa/test_ux_v4_service.py` 1 處（第 207 行）。

三個檔案都已改。第 207 行在 `96d1e01a` 改為比對完整物件，其餘 schema、跨租戶、冪等與欄位斷言不變：

```diff
-    assert page["items"] == [logged.body]
+    assert page["items"] == [{**logged.body, "allowed_actions": []}]
```

### 年度測試檔的交接

`test_ux5_crm_annual_lifecycle.py` 可單檔交接給 UX5-OPPORTUNITY。本分支沒有修改過它，內容與 dev `11b71a98` 相同，也沒有其他本卡工作樹在改它。其他測試只引用它的 `diagnostic` fixture，請保留該名稱：`test_ux5_case_continuity.py`、`test_ux5_service_subflow_behavior.py`、`qa/test_ux_v5_service.py`，以及分析模組的 `test_ux5_analytics_subflow_behavior.py`。

## `4ba4e0a3` 接回後的核銷

產品修正與測試在 `96d1e01a`，已合併 dev `11b71a98`（只改 `ownership_pool`，無衝突）。「舊版」指 `4ba4e0a3` 的檔案；併案遺漏一列只把該行改回舊寫法。

| 觸發情境 | 位置 | 舊版 → 修正後 | 測試 |
| --- | --- | --- | --- |
| 客服讀取顧問的履約 | `qa/test_ux_v4_service.py:207` | 兩項 QA 失敗，唯一差異是 `allowed_actions` → 兩項通過。產品授權沒有放寬 | `test_qualified_analyst_and_published_standard_member_fulfillment`、`test_fulfillment_is_evidence_without_inventing_labor_rate`；C `the_service_desk_reads…`（客服讀到空權限且校正回 403，顧問本人校正成功） |
| 併入同一原案的案件超過 20 筆 | `case_context.py::_related_cases`、`build_contracts.py`（`related_cases` 上限改用共用的 500） | 只列 20 筆，其餘無聲漏列 → 已確認併入的全部列出，只有同案建議限 20 筆 | C `every_confirmed_report…`（21 筆，舊寫法失敗） |
| 多層併案 | 沿用 `link_original_case` | 行為原本正確，補正式 HTTP 入口的證據：四案逐層併入後都指向最早原案；併入自己、較晚的案件或已併入他案的案件，都回 409 且資料不變 | C `a_chain_of_reports…` |
| 終止契約時的原件 | `test_ux5_service_subflow_behavior.py::termination_request` | 原件沒有綁定本人與契約 → 綁定本人、指定契約、用途、時間、原因與退款評估。原件不存在時回 422，契約不變 | B `d_e03`；C `contract_end…`。後者是同類問題，不在原退修清單內 |
| 查看佇列、案件歷程與成本明細 | `ServiceCaseQueue.tsx`、`CaseDetail.tsx`、`ServiceCostEvidence.tsx` | 顯示 UTC 原字串 → 臺北時間；`service.mjs` 與 `receipt.py` 同步改為獨立計算比對 | U「the queue and the case history…」；`ux5-cost-workbench.test.mjs`、`ux5-cost-render-validation.test.mjs` |

### 終止原件在 PR 607 的核對

目前的 dev 只檢查原件是否存在；內容核對在 PR 607（`af189c7a`），尚未合併。因此另在獨立 clone 合併兩者（無衝突）驗證：

- 本次的兩例都通過；`4ba4e0a3` 的兩例都以 `termination_notice_mismatch` 失敗。
- 暫時 probe 逐一改動持有人、契約、時間、原因與用途，5 例都回 422 且契約仍有效；同一請求換回正確原件後才終止。probe 沒有提交，因為在目前的 dev 上，這些不符原件仍會被接受。

只採用 `575-independent.patch` 的做法，沒有套用 `575-termination.patch`。

## Hosted 結果

`26dcb5b2` 的 run 51971790886：`ux5-uat` 通過。S14.2 收據綁定該 SHA，25 張流程畫面、4 次中斷、12 筆寫入與最終結果都符合，瀏覽器為 Chrome。資料庫與 browser evidence 工作也通過。

人工檢視截圖時發現上表的欄位遮蓋與時間顯示，因此修正後改用新的候選。新候選的 hosted 結果以 PR 該 SHA 的 run 為準。

`dd8e855a` 的 run 51990480744：`ux5-uat`、資料庫與 browser evidence 工作通過。`contracts-and-documentation` 的 461 項 QA 有 2 項失敗，即上述第 207 行的兩項；此數字取自 Supervisor 的根因核驗，本輪未自行查詢 GitHub。

`43402cdd` 的 run 51999221442：`ux5-uat`、資料庫與三項 browser evidence 工作通過；本輪只讀了工作結論，沒有另外讀回 S14.2 收據內容。`contracts-and-documentation` 失敗：QA 465 項中 463 項通過、2 項失敗，log 顯示兩項都停在 `qa/test_ux_v4_service.py:207`，唯一差異是 `allowed_actions`。其餘 32 個模組套件都是 0 失敗，其中 `service_cases` 371 項通過。失敗後的步驟（組合入口檢查、畫面建置、公開庫檢查、worktree 計畫、空白檢查）沒有執行。

`4ba4e0a3` 的 run 52009414681：`ux5-uat`、資料庫與三項 browser evidence 工作通過，`contracts-and-documentation` 失敗。本輪只讀到工作結論，沒有讀取失敗步驟；本機在同一 SHA 重現的是第 207 行的兩項。這個 run 不是新候選的證據。

## 本機結果與未驗項

`69c1f70b`（`37a6ab3c` 合併 dev `8da16ff8`）的結果。`37a6ab3c` 已通過審查，但與 dev 衝突而無法合併，因此產生這個新候選。衝突有三個檔案，產品碼沒有其他修改：

- `api/openapi.yaml`、`api/schema-index.json` 由合併後的產生器重建，連跑兩次一致。另以共同祖先、本分支、dev 逐項比對 OpenAPI 的 967 個操作與元件：沒有兩邊都改過的項目，合併結果全部符合。
- `qa/test-catalog.json` 按 ID 三方合併，沒有兩邊都改過的條目。模組案例 238、端到端 14。

| 檢查 | 結果 |
| --- | --- |
| `tests/modules/service_cases` | 374 項通過，退出碼 0 |
| `qa` 受影響的 9 檔（service v4／v5、analytics、compliance、shell、合成資料、畫面註冊、工作指派、案例計數），加 `mocks/test_server.py`、`tests/test_run_module_tests.py` | 136 項通過，退出碼 0 |
| `tests/e2e/ux5_uat` 的 `test_service.py`、`test_runner.py`、`test_ci_integration.py` | 258 項通過，退出碼 0 |
| 服務畫面的 Node 與 DOM 測試 | 136 項通過，退出碼 0 |
| 隔離 clone 的公開庫檢查、畫面建置、worktree 計畫、空白檢查 | 通過 |
| 型別、文件、契約、SQL、組合入口、產生器一致性檢查 | 通過；產生器重跑後無差異 |

以上均無失敗或略過。其餘 `qa` 檔、其他模組套件、完整 Node 清單、PostgreSQL 與真實 Chrome 沒有在這個 SHA 重跑，以新候選的 hosted 完整檢查為準；舊候選的 run 不能移用。

型別檢查要用 `tsc -p apps/admin/tsconfig.app.json --noEmit`（332 個檔案）或 `npm run build`。`tsc -p apps/admin/tsconfig.json --noEmit` 只讀到專案參照，實際檢查 0 個檔案，不能當作型別證據。

`96d1e01a` 的結果：

| 檢查 | 結果 |
| --- | --- |
| `tests/modules/service_cases` | 374 項通過，退出碼 0 |
| `qa/test_ux_v4_service.py`、`qa/test_ux_v5_service.py`、`qa/test_ux_v4_analytics.py` | 37 項通過，退出碼 0 |
| `qa` 其餘 37 檔 | 434 項通過、0 略過，退出碼 0（分兩組各 217 項）；連同上一列，`qa` 共 471 項全部通過 |
| `tests/e2e/ux5_uat` 的 `test_service.py`、`test_runner.py` | 208 項通過，退出碼 0；含 jsdom 掛載正式畫面的完整流程 |
| 乾淨 clone 建置畫面後，CI 的完整 Node 與 DOM 清單 | 3618 項通過、0 失敗、8 略過（需要 hosted Chrome） |
| 乾淨 clone 的公開庫檢查、畫面建置 | 通過 |
| 型別、文件、契約、SQL、組合入口、產生器一致性檢查 | 通過；產生器重跑後無差異 |

以上都載入 `96d1e01a` 的產品與測試碼；其後的提交只改本文件與差異表。`qa` 其餘 37 檔和 Node 清單在凍結於該 SHA 的乾淨 clone 執行。先前一次完整 `qa` 中途停止，沒有採計。

dev 之後前進到 `841b6465`（#636），只改 `aml_cft`，與本分支沒有共同檔案，試併無衝突，因此沒有再同步。

其他模組套件與 PostgreSQL 測試本輪沒有在本機重跑，由新候選的 hosted CI 執行。真實 Chrome 的臺北時間畫面也以該 run 為準。

`04a4cebd`（`43402cdd` 合併 dev `230d4d6c`）解決三個檔案的衝突：`api/openapi.yaml`、`api/schema-index.json` 由合併後的產生器重建，連跑兩次一致；`qa/test-catalog.json` 按 ID 三方合併，沒有兩邊都改過的條目，模組案例 235、端到端 14。產品碼沒有其他修改。重跑：

| 檢查 | 結果 |
| --- | --- |
| `tests/modules/service_cases` | 371 項通過，退出碼 0 |
| `qa/test_ux_v5_service.py`、`qa/test_ux_v4_service.py`、`qa/test_ux_v4_audit.py`、`qa/test_ux_v5_audit.py` | 26 項通過、1 項失敗，退出碼 1；失敗即第 207 行 |
| `tests/e2e/ux5_uat` 的 `test_service.py`、`test_audit.py`、`test_runner.py` | 244 項通過，退出碼 0 |
| 服務畫面的 Node 與 DOM 測試 | 135 項通過，退出碼 0 |
| 型別、文件、契約、SQL、產生器一致性檢查 | 通過 |

`6e487974`（`dd8e855a` 合併 dev `e72cfeef`，無衝突，產品碼沒有其他修改）重跑：

| 檢查 | 結果 |
| --- | --- |
| `tests/modules/service_cases` | 371 項通過，退出碼 0 |
| `qa/test_ux_v5_service.py`、`qa/test_ux_v4_service.py`、`qa/test_ux_v5_catalog.py` | 27 項通過、1 項失敗，退出碼 1；失敗即第 207 行 |
| `tests/e2e/ux5_uat` 的 `test_service.py`、`test_runner.py`、`test_catalog.py` | 283 項通過，退出碼 0 |
| 服務畫面的 Node 與 DOM 測試 | 135 項通過，退出碼 0 |
| 型別、文件、契約、SQL、產生器一致性檢查 | 通過；產生器重跑後無差異 |

以下是較早版本的結果，合併後沒有重跑其餘套件。


`a09c9185` 重跑受影響的部分：`test_service.py` 169 項，服務畫面的 Node 與 DOM 測試 130 項，`test_runner.py`、`test_catalog.py`、UI 契約與兩份 qa 131 項，全部通過；型別檢查通過。

下表是修正前 `af5a8695` 的完整結果：

| 檢查 | 結果 |
| --- | --- |
| `tests/e2e/ux5_uat` | 1288 項通過，退出碼 0 |
| 服務模組與兩份 qa | 380 項通過，退出碼 0 |
| 文件、契約、SQL 檢查，重跑契約產生器 | 通過；產生器重跑後無差異 |
| 公開庫檢查 | 乾淨 clone 通過。工作樹因未追蹤的 `node_modules` 連結而失敗 |
| 畫面建置 | 通過 |
| Node 與 DOM 測試，第一次 | 2866 通過、163 失敗、8 略過（需要 hosted Chrome） |
| 上列失敗檔，乾淨 clone 重跑 | 1142 通過、1 略過；`ux5-cost-conservation.test.mjs` 因 Node 記憶體上限中止 |
| 該檔單獨以 `--max-old-space-size=6144` 重跑 | 570 項通過 |

第一次的 163 項中，161 項是因為建置輸出放在別處，或上述記憶體中止。另兩項在 `ux5-improvement-handoff-ui.test.mjs`，重跑通過，當時主機負載偏高，未進一步定位；該檔與 dev 相同。

- 本 VM 沒有啟動瀏覽器或伺服器。`apps/admin/tests/service-flow-dom.mjs` 以 jsdom 掛載正式畫面，接真正的組合 API，執行同一支 `serviceFlow`。它證明操作、文字、請求與儲存結果，不證明版面、欄位重疊、焦點或截圖；測試中的圖片是空白替身。
- 真實 Chrome 由 `ux5-uat` 執行，以 PR 該 SHA 的 run 為準。
- Windows Edge 尚未執行。`ux5-uat-edge-windows.yml` 的 `TESTED_SHA` 是合併後才更新的 dev SHA。流程以 `*.localhost` 區分三個 App，其中兩處回應遺失的模擬會經 Node 解析該名稱；Windows 的解析結果未驗。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/service_cases qa/test_ux_v5_service.py qa/test_ux_v4_service.py
node --test --test-concurrency=2 apps/admin/tests/*.test.mjs tests/modules/*/ux5-*.test.mjs
# 真實瀏覽器，由 CI 執行
python3 tests/e2e/ux5_uat/run.py <輸出目錄> --case S14.2 --channel chrome --product-sha <SHA> --tool-sha <SHA> --run-id <ID>
```

工具檔有未提交的修改時，`receipt.py` 會拒絕執行。
