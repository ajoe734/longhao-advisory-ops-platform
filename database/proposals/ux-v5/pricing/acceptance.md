# UX5-PRICING｜同意接續申辦、剩餘接線與差異表

[工作規格](../../../../project/ux-v5-workpackets/UX5-PRICING.md)。基準是 dev `a862e8e7`，含 DEV-20 `b1e64210` 與 UX5-SUBSCRIPTION `72ec973a`。S13 各步驟的細節沿用 [DEV-20 交接](../../../../project/ux-v5-evidence/UX5-PRICING/host-handoff.md)，這裡不重寫。

**本卡尚未完成。** 定價工作區還沒有接進正式 App，新欄位與定價路由也還沒有登錄公開契約。兩者都要寫現由其他卡持有的共用檔，補丁已備妥並驗證。

## 本次修改

會員在原本的 `POST /subscriptions/applications` 多帶 `accepted_quote`（報價編號與文件版本）即可接續申辦，沒有第二條申辦路徑。

| 規則 | 位置 |
| --- | --- |
| 請求不收金額、期間或服務。伺服器重查客戶、版本、有效期、方案、容量與聯絡限制後帶出 | `Subscriptions._accepted_quote` |
| 一份同意只開一個申辦。重送回同一件；申辦結束後也不能再用，須由公司另提新版 | `Subscriptions.create` |
| S13.3 只連結真正使用該份同意的申辦，同價的公開方案申辦不算 | `Subscriptions.application_for` |
| 申辦開啟後報價過期不影響原案；公司撤回或換版後不能簽署或承接 | `Subscriptions._quote_holds`、`agreed_period` |
| 契約起日必須是客戶同意的日期，長度依同意期間。跨閏日的一年是 366 天，不再固定 365 天 | `decide_company_acceptance` |
| 公司退回重簽時只能以原條件重簽，改方案須有新報價 | `Subscriptions.revise` |
| 對客錯誤不透露授權帶、容量或內部理由 | `Subscriptions._accepted_quote` |

會員申辦表單新增報價編號與版本兩欄（[Checkout.tsx](../../../../apps/admin/src/features/subscriptions/Checkout.tsx)）。

## 待套用的補丁

依序套用。三份都能在 `a862e8e7` 上乾淨套用。

| 補丁 | 檔案 | 等待 |
| --- | --- | --- |
| [pricing-host.patch](../../../../project/ux-v5-evidence/UX5-PRICING/pricing-host.patch) | `app.py`、`http.py`、`screens/operations.tsx` | 共用宿主的寫入者。UX5-ATTRIBUTION 的 `bb595914` 也改了 operations.tsx |
| [application-link.patch](application-link.patch) | `modules/pricing/host.py` 與兩個定價測試檔 | 這些路徑不在本卡 write_scopes。內容是讓 S13.3 預設讀 UC-04 的綁定，並移除已修復的 G9 xfail |
| [contract-integration.patch](contract-integration.patch) | `api/build_contracts.py`、`config/rbac-matrix.csv`、`qa/test-catalog.json` | UX5-DELIVERY-DEV-21（#798）釋放契約檔。套用後執行 `python api/build_contracts.py`，不要手改產出檔 |

契約補丁登錄 19 個既有定價操作、`accepted_quote` 與五個驗收案例，不改其他操作。若 #798 先改動相同行，以新的 dev 重做並重跑下列檢查。

## 驗證

Python 3.12.3。除另外註明，產品為本分支、`create_app` 為未套補丁的版本。

| 範圍 | 結果 |
| --- | --- |
| `qa/test_ux_v5_pricing.py` | 18 過 |
| 同一檔案，產品換成 `a862e8e7` | 18 敗。11 個行為案例失敗，其中申辦請求因不認得 `accepted_quote` 回 422；另外 7 個只因函式不存在，不算重現 |
| `tests/modules/pricing` | 779 過、101 略過（限 hosted PG16）、3 xfail（G9、G10、G15） |
| 訂閱、契約、持久化、模組整合與交付回歸 | 159 過；`tests/modules/ux5_subscription` 107 過 |
| 前端 | typecheck、build 通過。`subscription-states` 17 過，`subscription-change` 與 `subscription-layout` 116 過、2 略過 |
| 暫存副本套宿主補丁 | `qa/test_ux_v5_pricing.py` 18 過，定價工作區 72 過、1 略過 |
| 暫存副本再套連結補丁 | G9 案例通過，子流程檔 47 過、2 xfail；工作區新增的綁定案例通過 |
| 暫存副本套契約補丁 | validate_contracts、validate_docs、parity 通過。19 個定價操作都有實際成功回應，並與 schema 一致 |

```bash
export PYTHONPATH=.:apps/api/src
python -m pytest -q qa/test_ux_v5_pricing.py tests/modules/ux5_subscription tests/modules/pricing
node --test apps/admin/tests/subscription-states.test.mjs
```

**未執行**　1440×900 真實瀏覽器（本 VM 不得啟動）、PG16 與完整 CI。DEV-20 的 62 張 Chrome 圖屬 `75016df7`，不能代替本卡候選。

## 仍缺與限制

- 模型訊號方案依匹配計價，帶報價申辦會回 `quoted_plan_unsupported`。
- 一筆契約服務只有一個金額，因此年約月繳的報價會回 `quoted_period_unsupported`，不會開出只收一個月的契約。
- 服務日期沿用平台的 UTC 日曆日規則。臺北午夜屬前一天，會被拒絕，提示請承接人選上午 8:00 之後。是否改用臺北日須由契約、定價與財會一起決定。
- 報價綁定目前存在記憶體與 SQLite 檢查點。正式表需以（租戶、報價、文件版本）唯一，屬 UX5-SUBSCRIPTION 的 migration。
- 公司政策、授權帶、正式金額與 LegendFlow 都是合成替身，未核定一律僅可試算。

## UX4 差異表

「待接線」表示已在套用宿主補丁的副本驗證，正式 App 尚未提供。

| 步驟 | 畫面 | 內容 | UX4 基準 | 目前 | 依據 |
| --- | --- | --- | --- | --- | --- |
| UC-13-A-1 | S13.1 | 列出具體服務與頻率 | 缺 | DEV-20 已符合，待接線 | `S13.1-draft`、`UC-13-A` |
| UC-13-A-2 | S13.1 | 估算服務成本及承接容量 | 缺 | DEV-20 已符合，待接線 | `test_a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold`、`test_ux5_plan_versions.py` |
| UC-13-A-3 | S13.1 | 明確與原契約關係 | 需修改 | DEV-20 已符合，待接線 | `S13.1-effective`、`test_dates_come_from_the_service_the_case_is_about` |
| UC-13-A-4 | S13.1 | 核准固定費用及生效日 | 缺 | DEV-20 已符合，待接線 | `S13.1-target`、`UC-13-A` |
| UC-13-A-5 | S13.1 | 發出新有效版本 | 缺 | DEV-20 已符合，待接線 | `S13.1-target`、`S13.1-versions` |
| UC-13-A-E01 | S13.1 | 成本或容量缺依據 | 缺 | DEV-20 已符合，待接線 | `S13.1-draft`、`UC-13-A` |
| UC-13-A-E02 | S13.1 | 要求提高價格但內容未改 | 缺 | DEV-20 已符合，待接線 | `test_a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold` |
| UC-13-A-E03 | S13.1 | 服務品質超負荷 | 缺 | DEV-20 已符合，待接線 | `S13.1-capacity`、`S13.1-target` |
| UC-13-B-1 | S13.2 | 查看實際結果與資料品質 | 缺 | DEV-20 已符合，待接線 | `S13.2-changed`、`S13.2-declining` |
| UC-13-B-2 | S13.2 | 選報價類型 | 缺 | DEV-20 已符合，待接線 | `S13.3-pending`、`UC-13-B-D` |
| UC-13-B-3 | S13.2 | 比較固定費用、留存與成本情境 | 缺 | DEV-20 已符合，待接線 | `S13.2-band`、`S13.2-trial` |
| UC-13-B-4 | S13.2 | 檢視整體預期效益 | 缺 | DEV-20 已符合，待接線 | `S13.2-declining` |
| UC-13-B-5 | S13.2 | 送固定報價核准 | 缺 | DEV-20 已符合，待接線 | `S13.2-changed`、`S13.2-stale-page` |
| UC-13-B-E01 | S13.2 | 資料用途未涵蓋商業評估 | 缺 | DEV-20 已符合，待接線 | `restricted`、`test_the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot` |
| UC-13-B-E02 | S13.2 | 實績未知／只是客戶自述 | 缺 | DEV-20 已符合，待接線 | `S13.2-stale-page`、`S13.2-unknown` |
| UC-13-B-E03 | S13.2 | 個別固定報價政策未核定 | 缺 | DEV-20 已符合，待接線 | `S13.2-trial`、`test_an_unapproved_policy_allows_a_trial_only_and_a_higher_band_needs_its_own_approver` |
| UC-13-C-1 | S13.3 | 檢視價格內容與容量 | 缺 | DEV-20 已符合，待接線 | `S13.2-band`、`denied` |
| UC-13-C-2 | S13.3 | 核准或退回具體欄位 | 缺 | DEV-20 已符合，待接線 | `S13.3-pending`、`UC-13-B-D` |
| UC-13-C-3 | S13.3 | 預覽對客完整條件 | 缺 | DEV-20 已符合，待接線 | `S13.3-pending`、`test_a_returned_quote_comes_back_as_a_new_version_and_customers_see_no_internal_reason` |
| UC-13-C-4 | S13.3 | 送既有 LegendFlow 接受流程 | 缺 | 合成供應端通過，待接線 | `S13.3-awaiting`、`S13.3-pending` |
| UC-13-C-5 | S13.3 | 檢查接受版本與有效期 | 缺 | DEV-20 已符合，待接線 | `S13.3-accepted`、`S13.3-accepted-original` |
| UC-13-C-E01 | S13.3 | 主管退回價格或內容 | 缺 | DEV-20 已符合，待接線 | `S13.3-pending` |
| UC-13-C-E02 | S13.3 | 客戶接受舊版或過期版 | 缺 | DEV-20 已符合，待接線 | `UC-13-C-E02`、`test_consent_to_an_old_or_expired_version_opens_nothing` |
| UC-13-C-E03 | S13.3 | 送達／接受回執未知 | 缺 | DEV-20 已符合，待接線 | `S13.3-unknown`、`UC-13-C-E03` |
| UC-13-D-1 | S13.3 | 開啟 UC-04 原申辦 | 需修改 | 本次補齊 | qa：`test_one_deal_…`、`test_a_consent_opens_one_application_…`、`test_only_a_current_consent_…`、`test_another_customer_…`。同意以報價編號與文件版本進入原申辦，價格由伺服器取得 |
| UC-13-D-2 | UC-04 | 完成契約及必要檢核條件 | 已符合（UX4-SUBSCRIPTION） | 已符合＋本次補齊 | qa：`test_one_deal_…`、`test_a_withdrawn_offer_…`、`test_returned_terms_…`。簽署與承接前重查同意 |
| UC-13-D-3 | UC-04 | 建立新服務及原權益關係 | 已符合（UX4-SUBSCRIPTION） | 本次補齊 | qa：`test_one_deal_…`、`test_the_contract_takes_the_agreed_start_and_length`。並行為兩份有效契約，原契約與權益不變，起日與長度依同意條件 |
| UC-13-D-4 | UC-15 | 確認款項、預收與收入排程 | 需修改 | 已驗證，G10 仍缺 | qa：`test_one_deal_…`：發票與收入排程對應新契約，收款後尚未認列。財會仍接受無契約的編號開票（G10，strict xfail），屬 UX5-LEDGER |
| UC-13-D-5 | S12.2 | 確認促成歸屬 | 需修改 | 已驗證 | qa：`test_one_deal_…`：付款確認前核准歸屬回 409 `conversion_not_effective`，確認後才核准。沿用 M10，未改 |
| UC-13-D-6 | S14.1 | 接收實際履約義務 | 需修改 | 未驗證 | 合成來源只為 STANDARD_ADVISORY、GUIDED_ADVISORY 產生履約義務，本次服務代碼沒有義務可讀。屬 UX5-SERVICE |
| UC-13-D-E01 | UC-04 | 付款未知或必要條件未齊 | 需修改 | 已驗證 | qa：`test_one_deal_…`：承接後未付款時契約保留、權益未開，S13.3 只列 payment、contract |
| UC-13-D-E02 | S13.3 | 升級取代日期與原契約衝突 | 缺 | 本次補齊 | qa：`test_the_contract_takes_…`：起日不符時不成立契約，取得客戶對新起日的同意後可承接 |
| UC-13-D-E03 | S13.3 | 服務容量臨時不足 | 缺 | DEV-20 已符合，待接線 | `S13.3-accepted`、`test_a_full_unreadable_or_stopped_plan_takes_no_new_quote` |
| UC-13-E-1 | S13.3 | 辨識尚在報價或已簽契約 | 缺 | 已符合＋本次補齊 | 撤回後申辦保留但不可簽署；契約成立後撤回回 `contract_exists`。qa：`test_a_withdrawn_offer_…`、`test_one_deal_…` |
| UC-13-E-2 | S13.3 | 記錄真實拒絕原因 | 缺 | DEV-20 已符合，待接線 | `S13.3-rejected`、`test_a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified` |
| UC-13-E-3 | S13.2 | 比較原價保留或其他實際方案 | 缺 | DEV-20 已符合，待接線 | `S13.3-rejected`、`UC-13-C-E03` |
| UC-13-E-4 | S13.3 | 維持原有效契約及權益 | 已符合（UX4-SUBSCRIPTION） | DEV-20 已符合，待接線 | `S13.3-rejected`、`test_a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified` |
| UC-13-E-5 | S12.3 | 回寫原批次結果 | 缺 | 缺 | G15，strict xfail。原機會與批次不會收到報價結果，屬 UX5-ATTRIBUTION／UX5-OPPORTUNITY 的 CRM 範圍 |
| UC-13-E-E01 | S13.3 | 公司已核准但容量突然不足 | 缺 | DEV-20 已符合，待接線 | `test_a_full_unreadable_or_stopped_plan_takes_no_new_quote`、`test_an_ended_contract_stays_readable_and_sells_nothing` |
| UC-13-E-E02 | S13.3 | 客戶已簽約才要求取消 | 需修改 | DEV-20 已符合，待接線 | `UC-13-E-withdraw`、`test_a_signed_contract_is_ended_by_uc04_and_never_by_withdrawing_the_quote` |
| UC-13-E-E03 | S13.3 | 拒絕後又收到另一業務催銷 | 缺 | DEV-20 已符合，待接線 | `contact`、`test_a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified` |

| 畫面 | 專屬狀態 | UX4 基準 | 目前 | DEV-20 案例 |
| --- | --- | --- | --- | --- |
| S13.1 | 草案 | 缺 | DEV-20 已符合，待接線 | `S13.1-draft` |
| S13.1 | 有效 | 缺 | DEV-20 已符合，待接線 | `S13.1-effective` |
| S13.1 | 容量不足 | 缺 | DEV-20 已符合，待接線 | `S13.1-capacity` |
| S13.1 | 版本失效 | 缺 | DEV-20 已符合，待接線 | `S13.1-lapsed` |
| S13.1 | 載入失敗 | 缺 | DEV-20 已符合，待接線 | `S13.1-failed` |
| S13.2 | 僅可試算 | 缺 | DEV-20 已符合，待接線 | `S13.2-trial` |
| S13.2 | 資料未知 | 缺 | DEV-20 已符合，待接線 | `S13.2-unknown` |
| S13.2 | 預期效益下降 | 缺 | DEV-20 已符合，待接線 | `S13.2-declining` |
| S13.2 | 超出授權帶 | 缺 | DEV-20 已符合，待接線 | `S13.2-band` |
| S13.2 | 客戶需求已變 | 缺 | DEV-20 已符合，待接線 | `S13.2-changed` |
| S13.3 | 待核准 | 缺 | DEV-20 已符合，待接線 | `S13.3-pending` |
| S13.3 | 待客戶決定 | 缺 | DEV-20 已符合，待接線 | `S13.3-awaiting` |
| S13.3 | 接受但尚未成立 | 缺 | DEV-20 已符合，待接線 | `S13.3-accepted` |
| S13.3 | 拒絕／過期 | 缺 | DEV-20 已符合，待接線 | `S13.3-rejected` |
| S13.3 | 回執未知 | 缺 | DEV-20 已符合，待接線 | `S13.3-unknown` |
