# UX5-PRICING-DEV-20｜S13 定價宿主、接線補丁與接回說明

接回原卡 [UX5-PRICING](../../ux-v5-workpackets/UX5-PRICING.md) 的 W01–W05、UC-13-A 至 E、S13.1–S13.3。

**S13.1–S13.3 已能從正式管理介面入口連續操作，但要先由 steward 套用 [pricing-host.patch](pricing-host.patch)，正式主線目前沒有接線。真實 Chrome 截圖尚未產生。** 原卡的驗收、狀態與候選都沒有更動，本文不是原卡的通過證明。

## 版本

| 項目 | 值 |
| --- | --- |
| base | `04403c090d633c0a865cdd1f23fa7d3928461351`（交付時仍是 `origin/dev` 最新版） |
| 分支 | `claude/ux5-pricing-dev-20` |
| head | 以 handoff 的 `candidate_sha` 為準 |
| 本機受測版 | `fc0c129afc069134658971c9a379e4b0ffa0a2d2`。其後只改本目錄與 `tests/modules/pricing/*.md` |
| 補丁 SHA-256 | `df12b029c7a70ea022e2c3a38d2a1a635325a38086da199e745d1d276e502baf` |

## 本次交付

- [host.py](../../../apps/api/src/modules/pricing/host.py)：`install_pricing(runtime, sources)` 是唯一的組裝入口，沿用 `compose_pricing`、既有 repository、authority、delivery 與 `application_progress`。新增 `GET /api/v1/pricing/workspaces/{opportunity_id}`，只讀，依登入者回傳可用的原件、版本與下一步。
- [PricingWorkspace.tsx](../../../apps/admin/src/features/pricing/PricingWorkspace.tsx)：把方案、內部評估、固定報價三個既有元件放進同一原案。
- 每個機會只有一份報價，每個服務代碼只有一個方案，編號由伺服器推導。瀏覽器自帶的編號會被拒絕。
- 原契約取機會建立當時有效的那一份，之後成立的新契約不會讓舊報價改綁。

### 組裝時發現並修正的問題

| 問題 | 修正 |
| --- | --- |
| 沒有來源指派的機會，M10 的聯絡規則 `_require_outreach` 不檢查銷售抑制，也不擋已結案的機會 | 宿主比照 `set_next_action` 兩項都查，另擋已結案 |
| 營運沒有報價內部讀權，工作頁因此不顯示送出按鈕 | 由工作區提供「查詢原筆」，重新取得原件 |
| 409 只顯示版本衝突，看不出是容量、停售或聯絡限制 | 只轉譯方案關卡的固定代碼，其他細節仍遮蔽 |
| S13.1 沒有顯示缺項、核定人、可承接日期、候補規則與服務條件 | 方案讀取補回這些欄位，畫面逐項顯示 |
| 需求變更後，舊的評估選擇直接消失 | 顯示舊快照版本，要求重新評估 |

## 來源責任

缺少任何一項時，相關步驟回 503 或拒絕，畫面顯示來源無法使用，不會以合成值代替。

| 來源 | 提供者 | 現況 |
| --- | --- | --- |
| 機會、承辦、聯絡限制 | M10 | 已接，每次請求重讀 |
| 原契約、服務迄日、有效服務 | M02 | 已接，每次請求重讀 |
| 申辦進度 | UC-04 `subscriptions.progress` | 已接讀取。報價與申辦的綁定 `application_for` 待 UX5-SUBSCRIPTION |
| 政策、授權帶、固定條件與核決原件 | 公司，`QuoteOriginals` | 待公司具名核定及正式來源 |
| 方案內容、成本、容量、核決 | 公司，`PlanOriginals` | 待正式來源 |
| 評估授權與輸入 | 資料治理，`AssessmentAuthority`、`AssessmentSource` | 待正式來源 |
| 交付與回執 | LegendFlow adapter | 待供應端契約 |
| 方案與報價儲存 | 資料負責人，既有 PostgreSQL repository | migration 仍是提案 |

正式環境沒有 synthetic world，須另以 `PricingSources.cases` 提供 M10／M02 的讀取端，否則工作區回 503。

## 補丁與接回

| 共用檔 | 基準 blob | 修改 | 消費者 |
| --- | --- | --- | --- |
| `apps/api/src/longhao_platform/app.py` | 見補丁 index 行 | 增加 `pricing_sources` 屬性，預設 None | 啟動平台的可信程序 |
| `apps/api/src/longhao_platform/http.py` | 同上 | `create_app` 掛載路由前呼叫 `install_pricing` | 全部 API 使用者。已自行組裝的宿主保留原組裝 |
| `apps/admin/src/screens/operations.tsx` | 同上 | UI-20 機會頁掛上工作區，契約作業員只看定價 | 業務、主管、契約作業員 |

1. 由這三個檔案目前的寫入者執行 `git apply project/ux-v5-evidence/UX5-PRICING/pricing-host.patch`。若與現役候選衝突，保留本補丁並交原卡協調。
2. registry、OpenAPI、RBAC、事件與 migration 都沒有修改。新路由仍須由 API steward 登錄。
3. 可信程序在 `create_app` 前設定 `runtime.pricing_sources = PricingSources(...)`。

已核對：遠端 MATCH 與 SUBSCRIPTION 分支沒有修改這三檔。analytics 與 refund 的既有提案補丁各改到其中一檔的其他段落。其他 worker 尚未推送的修改無法查核。

## 實跑結果

隔離副本由 `test_ux5_workspace_host.py assemble` 建立，補丁只套在副本。T 為 `tests/modules/pricing`。

| 範圍 | 命令 | 通過 | 失敗 | 略過 | 未通過但預期 |
| --- | --- | ---: | ---: | ---: | ---: |
| 工作樹 Python | `python -m pytest -q $T` | 706 | 0 | 98 | 3 xfail |
| 工作樹 Node | `PRICING_DOM=1 node --test $T/*.test.mjs` | 105 | 0 | 1 | 0 |
| 副本 Python | 同上，於副本執行 | 705 | 0 | 99 | 3 xfail |
| 副本共用畫面 | `node --test` 五檔：評估往返、opportunity、source-opportunity、foundation、subscription | 138 | 0 | 4 | 0 |
| 副本 QA | `qa/test_platform_runtime.py`、`test_ui_registry.py`、`test_ux_v5_foundation.py`、`test_ux_v4_subscriptions.py`、`test_ux_v4_crm.py` | 61 | 0 | 0 | 0 |
| 副本型別與 build | `tsc --noEmit`、`vite build` | 均退出 0 | 0 | 0 | 0 |

- 工作樹 Python 是在 `fc0c129a` 之前兩個 commit 執行，之後改過的測試已在副本重跑。候選版的結果見下方快速檢查。
- 略過的 98 例需要 hosted PostgreSQL 16，另 1 例是副本內不重複組裝。Node 略過的都需要 hosted Chrome。
- 3 個 xfail 是既有缺口：G9 申辦引用（SUBSCRIPTION）、G10 無契約開票（LEDGER）、G15 回寫原機會（OPPORTUNITY）。
- 副本的 foundation 首次在 build 之前執行，因缺 `dist` 失敗 109 例。build 後重跑即上表結果。

### 快速檢查

在 `5da32416b7611b942ffe1927dedd95d65ab22492` 本機執行 `python scripts/run_quick_checks.py --base origin/dev --candidate HEAD`，其後只補本節文字。

- **整體退出 1。** 格式、文件、契約、型別均過。33 組中 28 組通過，定價組通過。
- compliance、payables、finance、finance_control 四組的失敗發生在過長的 `TMPDIR`。compliance 的錯誤是 PostgreSQL 無法啟動，socket 路徑 195 字元。四組改用短路徑後全部通過，依序 156、123、94、80 例，compliance 另略過 7 例。
- crm 改用短路徑後 229 過、1 敗：`test_g14_a_partial_refund_after_termination_keeps_the_original_ruling`，退款預覽回 409 `refund_allocation_exceeds_source`。乾淨的 base `04403c09` 單獨執行同一例，以同一代碼失敗，屬既有問題。原因未查，本卡未修改，PR 的快速檢查可能因此失敗。
- `tests/e2e/ux5_uat/test_ci_integration.py` 50 過。定價 Node 105 過、1 略過。

## 畫面狀態

分母是十五個專屬狀態加四個共用案例，共 19 案。DOM 欄以完整 App、正式 `create_app` 與實際路由逐案操作，不代表排版已驗。

| 畫面 | 狀態 | 案例 | DOM | Chrome 1440×900 |
| --- | --- | --- | --- | --- |
| S13.1 | 草案 | `S13.1-draft` | 通過 | 未跑 |
| S13.1 | 有效 | `S13.1-effective` | 通過 | 未跑 |
| S13.1 | 容量不足 | `S13.1-capacity` | 通過 | 未跑 |
| S13.1 | 版本失效 | `S13.1-lapsed` | 通過 | 未跑 |
| S13.1 | 載入失敗 | `S13.1-failed` | 通過 | 未跑 |
| S13.2 | 僅可試算 | `S13.2-trial` | 通過 | 未跑 |
| S13.2 | 資料未知 | `S13.2-unknown` | 通過 | 未跑 |
| S13.2 | 預期效益下降 | `S13.2-declining` | 通過 | 未跑 |
| S13.2 | 超出授權帶 | `S13.2-band` | 通過 | 未跑 |
| S13.2 | 客戶需求已變 | `S13.2-changed` | 通過 | 未跑 |
| S13.3 | 待核准 | `S13.3-pending` | 通過 | 未跑 |
| S13.3 | 待客戶決定 | `S13.3-awaiting` | 通過 | 未跑 |
| S13.3 | 接受但尚未成立 | `S13.3-accepted` | 通過 | 未跑 |
| S13.3 | 拒絕／過期 | `S13.3-rejected` | 通過 | 未跑 |
| S13.3 | 回執未知 | `S13.3-unknown` | 通過 | 未跑 |
| S13 | 權限不足 | `denied` | 通過 | 未跑 |
| S13 | 資料用途受限 | `restricted` | 通過 | 未跑 |
| S13 | 他人已修改 | `conflict` | 通過 | 未跑 |
| S13 | 聯絡限制 | `contact` | 通過 | 未跑 |

```bash
node tests/modules/pricing/ux5-workspace-browser.mjs dom
node tests/modules/pricing/ux5-workspace-browser.mjs chrome <新目錄>   # 僅限 hosted runner
```

**Chrome 未跑的原因：** 本 VM 沒有 Chrome，也禁止啟動瀏覽器測試伺服器。本輪 worker 又不得使用 `gh`，無法自行觸發 hosted workflow。

**取得方式：** 完整檢查的 `ux5-uat` 工作會以候選 SHA 執行同一批案例。成品 `ux5-uat-<run>-<attempt>` 的 `pair/pricing/` 內有 `work-*.png` 原圖、`browser.json` 的實際請求與回應，以及 `receipt.json` 的 SHA、補丁摘要、案例分母與圖檔雜湊。任一案失敗，該工作就失敗。Chrome 路徑從未實跑，首次執行可能需要修正。

## UX4 差異表

基準是已合併的 UX4-SUBSCRIPTION。`host:` 為 [test_ux5_workspace_host.py](../../../tests/modules/pricing/test_ux5_workspace_host.py) 的案例（省略 `test_`），`ui:` 為 [ux5-workspace-browser.mjs](../../../tests/modules/pricing/ux5-workspace-browser.mjs) 的案例。機器可讀版是 [host-coverage.json](host-coverage.json)。

| 步驟 | 畫面 | 動作 | UX4 | 本候選 | 邊界 | 證據 |
| --- | --- | --- | --- | --- | --- | --- |
| UC-13-A-1 | S13.1 | 列出具體服務與頻率 | 缺。固定目錄 PLANS，沒有方案維護畫面 | 已符合・待 steward 接線 | 內容來自伺服器原件 PlanOriginals.content，瀏覽器只送 terms_ref | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>ui:S13.1-draft |
| UC-13-A-2 | S13.1 | 估算服務成本及承接容量 | 缺 | 已符合・待 steward 接線 | 四類成本與共用研究分攤分列，缺項逐項列出 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>test_ux5_plan_versions.py |
| UC-13-A-3 | S13.1 | 明確與原契約關係 | 需修改。只有 preceding_contract_id | 已符合・待 steward 接線 | relationship 與 relationship_terms 為必要欄位 | ui:S13.1-effective |
| UC-13-A-4 | S13.1 | 核准固定費用及生效日 | 缺 | 已符合・待 steward 接線 | 主管本人、非製作人、同版摘要 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold |
| UC-13-A-5 | S13.1 | 發出新有效版本 | 缺 | 已符合・待 steward 接線 | 修訂草案期間原核准版照常可售，畫面並列現行版本 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold |
| UC-13-A-E01 | S13.1 | 成本或容量缺依據 | 缺 | 已符合・待 steward 接線 | 停在草案，補件後回原草案 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>ui:S13.1-draft |
| UC-13-A-E02 | S13.1 | 要求提高價格但內容未改 | 缺 | 已符合・待 steward 接線 | 變更欄位只列 fee | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold |
| UC-13-A-E03 | S13.1 | 服務品質超負荷 | 缺 | 已符合・待 steward 接線 | 滿額、讀數不明、暫停都拒絕新報價，恢復後才放行 | host:a_full_unreadable_or_stopped_plan_takes_no_new_quote<br>ui:S13.1-capacity |
| UC-13-B-1 | S13.2 | 查看實際結果與資料品質 | 缺 | 已符合・待 steward 接線 | 用途授權須同時符合 M10 現在的客戶與承辦 | host:the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot<br>ui:S13.2-unknown<br>ui:S13.2-declining |
| UC-13-B-2 | S13.2 | 選報價類型 | 缺 | 已符合・待 steward 接線 | 依 M02 有效契約的服務判斷同服務或新增服務，同服務並行會被拒 | test_ux5_pricing_subflow_behavior.py<br>test_ux5_quote_period_gap.py<br>ui:S13.3-pending |
| UC-13-B-3 | S13.2 | 比較固定費用、留存與成本情境 | 缺 | 已符合・待 steward 接線 | 保存選擇不改價 | host:the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot<br>ui:S13.2-trial |
| UC-13-B-4 | S13.2 | 檢視整體預期效益 | 缺 | 已符合・待 steward 接線 | 下降時提示比較原價與其他方案 | ui:S13.2-declining |
| UC-13-B-5 | S13.2 | 送固定報價核准 | 缺 | 已符合・待 steward 接線 | 以同一原案建立報價 | ui:S13.3-pending |
| UC-13-B-E01 | S13.2 | 資料用途未涵蓋商業評估 | 缺 | 已符合・待 steward 接線 | 不顯示試算 | host:the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot<br>ui:restricted |
| UC-13-B-E02 | S13.2 | 實績未知／只是客戶自述 | 缺 | 已符合・待 steward 接線 | 不以投資池或模型績效代替 | ui:S13.2-unknown |
| UC-13-B-E03 | S13.2 | 個別固定報價政策未核定 | 缺 | 已符合・待 steward 接線 | 可存試算，不能核准、預覽或送出，核定後須出新版本 | host:an_unapproved_policy_allows_a_trial_only_and_a_higher_band_needs_its_own_approver<br>ui:S13.2-trial |
| UC-13-C-1 | S13.3 | 檢視價格內容與容量 | 缺 | 已符合・待 steward 接線 | 授權帶由伺服器原件決定，核決原件的權限須與該帶一致 | host:an_unapproved_policy_allows_a_trial_only_and_a_higher_band_needs_its_own_approver<br>ui:S13.2-band |
| UC-13-C-2 | S13.3 | 核准或退回具體欄位 | 缺 | 已符合・待 steward 接線 | 退回附理由，修訂列前後差異 | host:a_returned_quote_comes_back_as_a_new_version_and_customers_see_no_internal_reason<br>ui:S13.3-pending |
| UC-13-C-3 | S13.3 | 預覽對客完整條件 | 缺 | 已符合・待 steward 接線 | 逐字檢查不含內部理由、授權帶與留存資訊 | host:a_returned_quote_comes_back_as_a_new_version_and_customers_see_no_internal_reason<br>ui:S13.3-pending |
| UC-13-C-4 | S13.3 | 送既有 LegendFlow 接受流程 | 缺 | 已符合・待 steward 接線 | 提交後由宿主交付一次，未知時只查原件。正式供應端仍未接 | host:send_reaches_the_provider_once_and_a_lost_reply_is_only_looked_up<br>ui:S13.3-pending<br>ui:S13.3-awaiting |
| UC-13-C-5 | S13.3 | 檢查接受版本與有效期 | 缺 | 已符合・待 steward 接線 | 只回可否交 UC-04，不建申辦 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record<br>ui:S13.3-accepted |
| UC-13-C-E01 | S13.3 | 主管退回價格或內容 | 缺 | 已符合・待 steward 接線 | 新版本重送，原核決歷史保留 | ui:S13.3-pending |
| UC-13-C-E02 | S13.3 | 客戶接受舊版或過期版 | 缺 | 已符合・待 steward 接線 | 另存待澄清原件，不推進報價 | host:consent_to_an_old_or_expired_version_opens_nothing |
| UC-13-C-E03 | S13.3 | 送達／接受回執未知 | 缺 | 已符合・待 steward 接線 | 查原件，不重送 | host:send_reaches_the_provider_once_and_a_lost_reply_is_only_looked_up<br>ui:S13.3-unknown |
| UC-13-D-1 | S13.3 | 開啟 UC-04 原申辦 | 需修改。申辦沒有報價引用 | 已符合・待 steward 接線 | 申辦引用由伺服器綁定。唯一消費同意與寫入引用屬 UX5-SUBSCRIPTION | host:acceptance_names_the_missing_conditions_and_changes_no_business_record<br>ui:S13.3-accepted |
| UC-13-D-2 | UC-04 | 完成契約及必要檢核條件 | 已符合（UX4-SUBSCRIPTION） | 缺・他卡負責 | UX5-SUBSCRIPTION。定價只讀 progress 並列出尚缺條件 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record |
| UC-13-D-3 | UC-04 | 建立新服務及原權益關係 | 已符合（UX4-SUBSCRIPTION） | 缺・他卡負責 | UX5-SUBSCRIPTION | 無 |
| UC-13-D-4 | UC-15 | 確認款項、預收與收入排程 | 需修改 | 缺・他卡負責 | UX5-LEDGER。發票仍可能引用無契約的編號（G10 strict xfail） | test_ux5_pricing_subflow_behavior.py |
| UC-13-D-5 | S12.2 | 確認促成歸屬 | 需修改 | 缺・他卡負責 | UX5-ATTRIBUTION。定價不寫業績 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record |
| UC-13-D-6 | S14.1 | 接收實際履約義務 | 需修改 | 缺・他卡負責 | UX5-SERVICE | 無 |
| UC-13-D-E01 | UC-04 | 付款未知或必要條件未齊 | 需修改 | 已符合・待 steward 接線 | 逐項列出尚缺條件，不倒退契約 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record |
| UC-13-D-E02 | S13.3 | 升級取代日期與原契約衝突 | 缺 | 已符合・待 steward 接線 | 報價端列重疊、空窗與待核費用。契約端修正屬 UX5-SUBSCRIPTION | test_ux5_quote_period_gap.py |
| UC-13-D-E03 | S13.3 | 服務容量臨時不足 | 缺 | 已符合・待 steward 接線 | 報價端停止新承接。已成立契約的替代與退費屬 UC-04／UC-16 | host:a_full_unreadable_or_stopped_plan_takes_no_new_quote |
| UC-13-E-1 | S13.3 | 辨識尚在報價或已簽契約 | 缺 | 已符合・待 steward 接線 | 撤回時顯示契約影響，不終止原約 | test_ux5_pricing_subflow_behavior.py |
| UC-13-E-2 | S13.3 | 記錄真實拒絕原因 | 缺 | 已符合・待 steward 接線 | 客戶原因與內部理由分欄，可未提供 | host:a_refusal_closes_the_offer_and_blocks_another_salesperson_until_cleared<br>ui:S13.3-rejected |
| UC-13-E-3 | S13.2 | 比較原價保留或其他實際方案 | 缺 | 已符合・待 steward 接線 | 替代條件須為新版本並重取同意 | host:consent_to_an_old_or_expired_version_opens_nothing |
| UC-13-E-4 | S13.3 | 維持原有效契約及權益 | 已符合（UX4-SUBSCRIPTION） | 已符合・待 steward 接線 | 契約、權益、財會與歸屬快照不變 | host:a_refusal_closes_the_offer_and_blocks_another_salesperson_until_cleared<br>ui:S13.3-rejected |
| UC-13-E-5 | S12.3 | 回寫原批次結果 | 缺 | 缺・他卡負責 | UX5-OPPORTUNITY（G15 strict xfail） | test_ux5_pricing_subflow_behavior.py |
| UC-13-E-E01 | S13.3 | 公司已核准但容量突然不足 | 缺 | 已符合・待 steward 接線 | 核准、預覽、送出與交付前都重查容量 | host:a_full_unreadable_or_stopped_plan_takes_no_new_quote<br>test_ux5_pricing_subflow_behavior.py |
| UC-13-E-E02 | S13.3 | 客戶已簽約才要求取消 | 需修改 | 已符合・待 steward 接線 | 提示正式契約已存在。終止退款屬 UC-04／UC-16 | test_ux5_pricing_subflow_behavior.py |
| UC-13-E-E03 | S13.3 | 拒絕後又收到另一業務催銷 | 缺 | 已符合・待 steward 接線 | M10 聯絡限制與同服務拒絕都擋下，經核定原件才重啟 | host:a_refusal_closes_the_offer_and_blocks_another_salesperson_until_cleared<br>host:the_contact_rules_of_m10_block_a_new_offer<br>ui:contact |

| 工作單元 | 流程 | 本候選 | 尚缺 |
| --- | --- | --- | --- |
| UX5-PRICING-W01 | UC-13-A | 已符合・待 steward 接線 | 正式金額、容量與門檻待公司核定。方案表 migration 待資料負責人 |
| UX5-PRICING-W02 | UC-13-B | 已符合・待 steward 接線 | 正式實績、成本與用途來源未接 |
| UX5-PRICING-W03 | UC-13-B、UC-13-E | 部分 | 定價只從 M10 既有機會進入，不自行產生升級或調價工作。合法觸發事件屬 UX5-OPPORTUNITY |
| UX5-PRICING-W04 | UC-13-C、UC-13-E | 已符合・待 steward 接線 | 正式核決參數、LegendFlow 供應端未接 |
| UX5-PRICING-W05 | UC-13-D | 部分 | 唯一消費與契約成立屬 UX5-SUBSCRIPTION。accepted_quote 至 contribution 的 KPI 未接 |

## 限制

- 測試中的政策、金額、授權帶、核決、容量、評估輸入、方案儲存與 LegendFlow 都是合成替身。M10、M02、UC-04、權限、報價儲存（SQLite）與路由是產品程式。
- 送出佇列在程序記憶體內，重啟後不會自動續送。報價仍標示已登記送出且不能重送，正式環境須由平台 outbox 消費者呼叫 `PricingHost.deliver` 或同等流程。
- 宿主直接呼叫 M10 的兩個私有規則，因為 M10 沒有公開查詢。建議 M10 負責人提供公開讀取端。
- 契約作業員目前以機會編號或連結進入，「我的工作」沒有待送報價。

## 原卡驗收鍵

- `operational_acceptance_sha`：未登錄。補丁接回、SUBSCRIPTION 完成且合併後，在合併 SHA 重跑上列命令再由原卡登錄。
- `ux_v5_acceptance_report`：本文可作輸入。未滿足項為補丁接回、Chrome 證據、同意的唯一消費與契約成立、公司政策與正式來源、PostgreSQL 與供應端整合、W03 觸發事件及 W05 KPI。
