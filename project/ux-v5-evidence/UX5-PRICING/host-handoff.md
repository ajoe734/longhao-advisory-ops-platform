# UX5-PRICING-DEV-20｜S13 定價宿主、接線補丁與接回說明

接回原卡 [UX5-PRICING](../../ux-v5-workpackets/UX5-PRICING.md) 的 W01–W05、UC-13-A 至 E、S13.1–S13.3。

**S13.1–S13.3 已能從正式管理介面入口連續操作，但要先由 steward 套用 [pricing-host.patch](pricing-host.patch)，正式主線目前沒有接線。真實 Chrome 截圖尚未產生。** 原卡的驗收、狀態與候選都沒有更動，本文不是原卡的通過證明。

## 版本

| 項目 | 值 |
| --- | --- |
| base | `04403c090d633c0a865cdd1f23fa7d3928461351`（本機 `origin/dev` 仍指向此版，本輪 worker 不能做網路查詢，未核對遠端是否前進） |
| 分支 | `claude/ux5-pricing-dev-20` |
| 首輪候選（舊） | `bb6765d8aaba441700aa8988fbbeae5603184ccd` |
| 本輪受測版（新） | `75f53f03d9c243df4212b7862009e2624cfa3182`。其後只改本目錄與 `tests/modules/pricing/*.md` |
| head | 以 handoff 的 `candidate_sha` 為準 |
| 補丁 SHA-256 | `df12b029c7a70ea022e2c3a38d2a1a635325a38086da199e745d1d276e502baf`，本輪未修改 |

## 本次交付

- [host.py](../../../apps/api/src/modules/pricing/host.py)：`install_pricing(runtime, sources)` 是唯一的組裝入口，沿用 `compose_pricing`、既有 repository、authority、delivery 與 `application_progress`。新增 `GET /api/v1/pricing/workspaces/{opportunity_id}`，只讀，依登入者回傳可用的原件、版本與下一步。
- [PricingWorkspace.tsx](../../../apps/admin/src/features/pricing/PricingWorkspace.tsx)：把方案、內部評估、固定報價三個既有元件放進同一原案。
- 每個機會只有一份報價，每個服務代碼只有一個方案，編號由伺服器推導。瀏覽器自帶的編號會被拒絕。
- 原機會有指定契約時只認那一份，沒有指定時取建立當時唯一有效的契約。之後成立的新契約不會讓舊報價改綁。

### 組裝時發現並修正的問題

| 問題 | 修正 |
| --- | --- |
| 沒有來源指派的機會，M10 的聯絡規則 `_require_outreach` 不檢查銷售抑制，也不擋已結案的機會 | 宿主比照 `set_next_action` 兩項都查，另擋已結案 |
| 營運沒有報價內部讀權，工作頁因此不顯示送出按鈕 | 由工作區提供「查詢原筆」，重新取得原件 |
| 409 只顯示版本衝突，看不出是容量、停售或聯絡限制 | 只轉譯方案關卡的固定代碼，其他細節仍遮蔽 |
| S13.1 沒有顯示缺項、核定人、可承接日期、候補規則與服務條件 | 方案讀取補回這些欄位，畫面逐項顯示 |
| 需求變更後，舊的評估選擇直接消失 | 顯示舊快照版本，要求重新評估 |

## 首輪退修逐項回應

「舊」是 `bb6765d8`，以 `git archive` 取出副本執行；「新」是 `50a949b9`，交審的 `75f53f03` 另修正已有回執時仍顯示交付待查，不影響下列結果。`host:` 與 `ui:` 的意義見差異表。

| 項 | 觸發 | 舊版 | 新版 | 修改位置 | 證據 |
| --- | --- | --- | --- | --- | --- |
| 1 | 機會指定隨機 `contract_id` 後建立報價 | 201 | 404，工作區說明不改用其他契約 | `host.py` `WorldCases.find`、`PricingCase.unbound` | host:a_contract_named_by_m10_is_never_replaced_by_another_one<br>ui:wrong-contract |
| 1 | 業務 B 帶 A 的條件原件 | 201，存入 A 的服務 | 409 `QUOTE_TERMS_MISMATCH` | `TermsOriginal`、`_QuoteAuthority.fixed_terms`、`_check_need` | host:terms_filed_for_another_case_or_service_open_nothing |
| 1 | 原約終止後送出 | 200 | 409 `contract_not_effective`，歷史仍可讀 | `_QuoteAuthority.sale_rights`，`bind` 只管身分 | host:an_ended_contract_stays_readable_and_sells_nothing |
| 1 | 服務起迄日 | 取整份契約最晚日 | 取對應服務，無法判定時標示待確認 | `WorldCases.find` | host:dates_come_from_the_service_the_case_is_about |
| 2 | 申辦的服務或金額與報價不同 | 仍提供申辦連結 | 保留同意，標示待查，不提供連結 | `QuoteCommands.application`、`subscription_progress` | host:only_an_application_with_the_same_terms_is_handed_over<br>ui:UC-13-B-D、UC-13-D-mismatch |
| 3 | 非合成平台重查同意 | 500 | 200，缺來源時申辦標示未知 | `PricingSources.applications`、`ApplicationReader` | host:a_formal_platform_reports_an_unread_application_as_unknown |
| 4 | 送出後、交付前重啟 | 供應端未收到 | 新程序交付一次 | `pending_sends`、`QuoteCommands.deliver_pending`，移除 `_SendQueue` | host:a_committed_send_is_delivered_by_a_new_process_exactly_once 等三例 |
| 5 | 原業務被拒後改價 | 200 | 409 `contact_restricted` | `refusals`，兩個 repository 不再排除原業務 | host:a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified |
| 5 | 回執未知時改價或撤回 | 200 | 409 `reply_unknown` | `QuoteCommands.change_hold` | host:an_unknown_reply_is_settled_before_the_terms_change |
| 5 | 已有申辦仍改價、已有契約仍撤回 | 200 | 409 `application_open`、`contract_exists` | 同上 | host:accepted_terms_stay_while_uc04_holds_an_application<br>host:a_signed_contract_is_ended_by_uc04_and_never_by_withdrawing_the_quote |
| 6 | v2 草案搭 v1 已承接數、過期讀值 9、即時讀值 | 顯示 3、顯示 9、判為不可用 | 分版顯示、不顯示、可承接 | `Plan.reads`、`create_plan_router`、`PlanVersion` | host:a_reading_is_shown_with_its_own_version_and_only_while_it_is_valid<br>ui:S13.1-versions |
| 7 | 營運開四種狀態、接受後容量不足 | 畫面相同、`accepted: false` | 各自顯示回執、限制與原筆查詢，`accepted: true` 另附 `blocked` | `PricingHost._standing`、`QuoteCommands.acceptance`、`Standing` | host:an_operator_can_tell_every_outcome_apart_without_internal_figures |
| 8 | 未建先讀得 404、同版失敗、版本衝突 | 建立按鈕不再出現 | 重新取得原件後可再操作，真正拒權與未知命令仍鎖住 | `FixedQuoteWorkbench` 的 `confirmed`、`refusedWrite` | Node 三例，舊元件全部失敗<br>ui:conflict、refused-then-recovered |
| 9 | 試算 1200 與政策 48000 並列、沒有選件 | 只推斷單一待辦 | 說明兩者關係，從公司原件選件，退回可指名條件並比較差異 | `PricingHost._options`、`VerifiedReview.fields`、`Proposals` | host:sales_pick_one_filed_original_and_a_return_names_the_items_to_change<br>ui:UC-13-B-D、S13.2-band |
| 10 | 收證缺口 | 19 案 | 26 案，記錄每步角色、動作、請求、完整回應與交付次數 | `ux5-workspace-browser.mjs` | 見實跑結果 |

判斷取捨：

- 回執未知的報價過期後可以另提新版。過期的同意不能再用，否則此案會永久鎖住。
- 尚無契約時仍可撤回已有申辦的報價，UC-04 必須在消費同意時重查。改價則要先結束原申辦。
- 供應端收到交付但始終查無結果時，系統不會重送，須由人查明。
- 需求變更後未重新評估，只有畫面擋下送核。試算是內部參考，不作為命令端的授權依據。

### 重現方式

項 1 至 7 的舊、新結果由同一支探針分別在兩個版本的根目錄執行，呼叫正式 router，只替換公司來源與供應端。主要步驟：

```python
desk.offered("rejected"); desk.receipt(case, "rejected"); desk.file_terms(case, amount="37000.00")
desk.send(SALES, "POST", f"/quotes/{case.quote}/revisions", {"terms_ref": ref}, version=version)   # 舊 200，新 409
```

項 8 的重現是把本輪的 `ux5-fixed-quote-workbench.test.mjs` 複製到舊版副本，以 `--test-name-pattern` 選新增六例執行：舊版六例全敗，新版全過。探針檔沒有提交，同樣的觸發已寫成上表的回歸案例。

## 來源責任

缺少任何一項時，相關步驟回 503 或拒絕，畫面顯示來源無法使用，不會以合成值代替。

| 來源 | 提供者 | 現況 |
| --- | --- | --- |
| 機會、承辦、聯絡限制 | M10 | 已接，每次請求重讀 |
| 原契約、服務迄日、有效服務 | M02 | 已接，每次請求重讀 |
| 申辦進度與申辦服務 | UC-04 `subscriptions.progress`、M01 申辦 | 已接讀取。非合成平台須提供 `PricingSources.applications`。報價與申辦的綁定 `application_for` 待 UX5-SUBSCRIPTION |
| 政策、授權帶、固定條件與核決原件 | 公司，`QuoteOriginals` | 待公司具名核定及正式來源。條件原件須附所屬客戶、案件與原契約，可一次提供多份 |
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
4. 正式平台的 outbox 消費者對每個租戶呼叫 `PricingHost.deliver(tenant_id)`。可重複呼叫，重啟後也由此續送。合成平台已自動接上。

已核對：遠端 MATCH 與 SUBSCRIPTION 分支沒有修改這三檔。analytics 與 refund 的既有提案補丁各改到其中一檔的其他段落。其他 worker 尚未推送的修改無法查核。

## 實跑結果

隔離副本由 `test_ux5_workspace_host.py assemble` 建立，補丁只套在副本。T 為 `tests/modules/pricing`。

| 範圍 | 命令 | 通過 | 失敗 | 略過 | 未通過但預期 |
| --- | --- | ---: | ---: | ---: | ---: |
| 工作樹 Python | `python3 -m pytest -q $T` | 735 | 0 | 100 | 3 xfail |
| 工作樹 Node | `PRICING_DOM=1 node --test $T/*.test.mjs` | 116 | 0 | 1 | 0 |
| DOM 畫面案例 | `node $T/ux5-workspace-browser.mjs dom <新目錄>` | 26 | 0 | 0 | 0 |
| 副本 Python | 同第一列，於副本執行 | 734 | 0 | 101 | 3 xfail |
| 副本共用畫面 | `node --test` 七檔：評估往返、foundation、opportunity 兩檔、subscription 三檔 | 183 | 0 | 4 | 0 |
| 副本 QA | `qa/test_platform_runtime.py`、`test_ui_registry.py`、`test_ux_v5_foundation.py`、`test_ux_v4_subscriptions.py`、`test_ux_v4_crm.py` | 60 | 0 | 1 | 0 |
| 副本型別與 build | `tsc --noEmit`、`vite build` | 均退出 0 | 0 | 0 | 0 |

- 前三列在 `75f53f03` 執行。四個副本列在 `50a949b9` 執行，兩版只差 `commands.py` 的交付顯示判斷與對應測試。
- Python 略過的 100 例需要 hosted PostgreSQL 16，包含本輪新增的重啟續送與拒絕兩例。**兩段新的 PostgreSQL 查詢因此尚未實跑**，同一流程只在 SQLite 通過。
- 副本另略過 1 例，是因為不重複組裝。QA 略過 1 例是副本沒有 git 歷史。Node 略過的都需要 hosted Chrome。
- 3 個 xfail 是既有缺口：G9 申辦引用（SUBSCRIPTION）、G10 無契約開票（LEDGER）、G15 回寫原機會（OPPORTUNITY）。
- DOM 26 案共 151 個請求、28 個命令，每個請求都留有回應內容。操作期間供應端收到 2 份文件，出現在兩個完整送出流程，各一次。契約、權益、財會與歸屬紀錄不變。

### 快速檢查

執行 `python3 scripts/run_quick_checks.py --base origin/dev --candidate HEAD`（`e52650eb`，本機 refs）。空白、文件、契約、型別均過。**模組測試整體退出 1**，原因是我漏設 `PYTHONPATH=.:apps/api/src`，11 組在蒐集階段匯入失敗，另有 finance 與 crm 各一例失敗。補設後在 `75f53f03` 逐組重跑：

| 組別 | 通過 | 失敗 | 略過 | xfail |
| --- | ---: | ---: | ---: | ---: |
| pricing | 735 | 0 | 100 | 3 |
| people | 170 | 0 | 0 | 0 |
| matching | 369 | 0 | 13 | 0 |
| audit | 335 | 0 | 7 | 0 |
| compliance | 156 | 0 | 7 | 0 |
| catalog | 419 | 0 | 0 | 0 |
| research | 20 | 0 | 0 | 10 |
| payables | 123 | 0 | 0 | 0 |
| ux5_ledger | 49 | 0 | 0 | 0 |
| finance | 94 | 0 | 0 | 0 |
| crm | 229 | 1 | 0 | 0 |
| analytics | 388 | 0 | 0 | 13 |
| recovery | 877 | 0 | 19 | 0 |

- crm 的失敗是 `test_g14_a_partial_refund_after_termination_keeps_the_original_ruling`。首輪已在乾淨的 base `04403c09` 重現同一例，屬既有問題，PR 的快速檢查可能因此失敗。
- finance 首次失敗的是資料庫停機案例 `test_a_stopped_database_is_an_outage_and_not_an_empty_list`，重跑通過，原因未查。
- `tests/e2e/ux5_uat/test_ci_integration.py` 50 過。
- 其餘 20 組在首次執行時退出 0，但同樣漏設環境變數，只供參考。這些組別沒有引用定價模組。以 PR 的快速檢查為準。
## 畫面狀態

分母是十五個專屬狀態、四個共用狀態與七個流程案例，共 26 案。DOM 欄以完整 App、正式 `create_app` 與實際路由逐案操作，不代表排版已驗。「請求／命令／交付」是該案的 HTTP 請求數、寫入命令數與供應端收到的文件數。

| 畫面 | 狀態或流程 | 案例 | 請求／命令／交付 | DOM | Chrome 1440×900 |
| --- | --- | --- | --- | --- | --- |
| S13.1 | 草案 | `S13.1-draft` | 2／0／0 | 通過 | 未跑 |
| S13.1 | 有效 | `S13.1-effective` | 2／0／0 | 通過 | 未跑 |
| S13.1 | 容量不足 | `S13.1-capacity` | 2／0／0 | 通過 | 未跑 |
| S13.1 | 版本失效 | `S13.1-lapsed` | 2／0／0 | 通過 | 未跑 |
| S13.1 | 載入失敗 | `S13.1-failed` | 3／0／0 | 通過 | 未跑 |
| S13.2 | 僅可試算 | `S13.2-trial` | 3／1／0 | 通過 | 未跑 |
| S13.2 | 資料未知 | `S13.2-unknown` | 2／0／0 | 通過 | 未跑 |
| S13.2 | 預期效益下降 | `S13.2-declining` | 2／0／0 | 通過 | 未跑 |
| S13.2 | 超出授權帶 | `S13.2-band` | 2／0／0 | 通過 | 未跑 |
| S13.2 | 客戶需求已變 | `S13.2-changed` | 2／0／0 | 通過 | 未跑 |
| S13.3 | 待核准 | `S13.3-pending` | 21／5／1 | 通過 | 未跑 |
| S13.3 | 待客戶決定 | `S13.3-awaiting` | 4／0／0 | 通過 | 未跑 |
| S13.3 | 接受但尚未成立 | `S13.3-accepted` | 5／0／0 | 通過 | 未跑 |
| S13.3 | 拒絕／過期 | `S13.3-rejected` | 10／0／0 | 通過 | 未跑 |
| S13.3 | 回執未知 | `S13.3-unknown` | 6／0／0 | 通過 | 未跑 |
| S13 | 權限不足 | `denied` | 1／0／0 | 通過 | 未跑 |
| S13 | 資料用途受限 | `restricted` | 2／0／0 | 通過 | 未跑 |
| S13 | 他人已修改 | `conflict` | 7／2／0 | 通過 | 未跑 |
| S13 | 聯絡限制 | `contact` | 3／1／0 | 通過 | 未跑 |
| 流程 | 方案建立、更新、送核、退回、修訂、核准、暫停與恢復 | `UC-13-A` | 27／9／0 | 通過 | 未跑 |
| 流程 | 修訂中與現行版本分列，過期讀值不顯示 | `S13.1-versions` | 3／0／0 | 通過 | 未跑 |
| 流程 | 同服務下期從選件、退回重評、送出到查看相符申辦 | `UC-13-B-D` | 24／7／1 | 通過 | 未跑 |
| 流程 | 同意保留、申辦條款不符時不交接 | `UC-13-D-mismatch` | 2／0／0 | 通過 | 未跑 |
| 流程 | 未成立可撤回，已有契約時拒絕 | `UC-13-E-withdraw` | 8／1／0 | 通過 | 未跑 |
| 流程 | 原機會指定的契約不符時不改用其他契約 | `wrong-contract` | 1／0／0 | 通過 | 未跑 |
| 流程 | 同版被拒後重新取得原件可再操作 | `refused-then-recovered` | 4／2／0 | 通過 | 未跑 |

```bash
node tests/modules/pricing/ux5-workspace-browser.mjs dom [新目錄]
node tests/modules/pricing/ux5-workspace-browser.mjs chrome <新目錄>   # 僅限 hosted runner
```

**Chrome 未跑的原因：** 本 VM 沒有 Chrome，也禁止啟動瀏覽器測試伺服器。本輪 worker 不能做網路查詢，無法自行觸發 hosted workflow。

**取得方式：** 完整檢查的 `ux5-uat` 工作會以候選 SHA 執行同一批案例。成品 `ux5-uat-<run>-<attempt>` 的 `pair/pricing/` 內有 `work-*.png` 原圖、`browser.json` 的逐步角色、動作、請求與回應，以及 `receipt.json` 的 SHA、補丁摘要、案例分母與圖檔雜湊。任一案失敗，該工作就失敗。Chrome 路徑從未實跑，首次執行可能需要修正。

## UX4 差異表

基準是已合併的 UX4-SUBSCRIPTION。`host:` 為 [test_ux5_workspace_host.py](../../../tests/modules/pricing/test_ux5_workspace_host.py) 的案例（省略 `test_`），`ui:` 為 [ux5-workspace-browser.mjs](../../../tests/modules/pricing/ux5-workspace-browser.mjs) 的案例。機器可讀版是 [host-coverage.json](host-coverage.json)。

| 步驟 | 畫面 | 動作 | UX4 | 本候選 | 邊界 | 證據 |
| --- | --- | --- | --- | --- | --- | --- |
| UC-13-A-1 | S13.1 | 列出具體服務與頻率 | 缺。固定目錄 PLANS，沒有方案維護畫面 | 已符合・待 steward 接線 | 內容來自伺服器原件 PlanOriginals.content，瀏覽器只送 terms_ref | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>ui:S13.1-draft<br>ui:UC-13-A |
| UC-13-A-2 | S13.1 | 估算服務成本及承接容量 | 缺 | 已符合・待 steward 接線 | 四類成本與共用研究分攤分列，缺項逐項列出 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>test_ux5_plan_versions.py |
| UC-13-A-3 | S13.1 | 明確與原契約關係 | 需修改。只有 preceding_contract_id | 已符合・待 steward 接線 | relationship 與 relationship_terms 為必要欄位。起迄日取自本案對應的契約服務，不取整份契約最晚日 | ui:S13.1-effective<br>host:dates_come_from_the_service_the_case_is_about |
| UC-13-A-4 | S13.1 | 核准固定費用及生效日 | 缺 | 已符合・待 steward 接線 | 主管本人、非製作人、同版摘要 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>ui:UC-13-A |
| UC-13-A-5 | S13.1 | 發出新有效版本 | 缺 | 已符合・待 steward 接線 | 修訂中與現行銷售版本各自顯示完整條件、單位與容量，讀值不跨版 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>host:a_reading_is_shown_with_its_own_version_and_only_while_it_is_valid<br>ui:S13.1-versions |
| UC-13-A-E01 | S13.1 | 成本或容量缺依據 | 缺 | 已符合・待 steward 接線 | 停在草案，補件後回原草案。主管退回後以修訂版重送 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>ui:S13.1-draft<br>ui:UC-13-A |
| UC-13-A-E02 | S13.1 | 要求提高價格但內容未改 | 缺 | 已符合・待 steward 接線 | 變更欄位只列 fee | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold |
| UC-13-A-E03 | S13.1 | 服務品質超負荷 | 缺 | 已符合・待 steward 接線 | 滿額、讀值失效、暫停都拒絕新報價，恢復後才放行。讀取後才取時間驗證有效期，失效時不顯示數值 | host:a_full_unreadable_or_stopped_plan_takes_no_new_quote<br>ui:S13.1-capacity<br>host:a_reading_is_shown_with_its_own_version_and_only_while_it_is_valid<br>ui:UC-13-A<br>ui:S13.1-versions |
| UC-13-B-1 | S13.2 | 查看實際結果與資料品質 | 缺 | 已符合・待 steward 接線 | 用途授權須同時符合 M10 現在的客戶與承辦 | host:the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot<br>ui:S13.2-unknown<br>ui:S13.2-declining |
| UC-13-B-2 | S13.2 | 選報價類型 | 缺 | 已符合・待 steward 接線 | 類型由 M10 記錄的需求服務與原契約決定。業務從公司建檔的原件中選一份，選錯類型會說明原因，不能輸入金額 | test_ux5_pricing_subflow_behavior.py<br>test_ux5_quote_period_gap.py<br>ui:S13.3-pending<br>host:sales_pick_one_filed_original_and_a_return_names_the_items_to_change<br>ui:UC-13-B-D |
| UC-13-B-3 | S13.2 | 比較固定費用、留存與成本情境 | 缺 | 已符合・待 steward 接線 | 保存選擇不改價。畫面說明試算提案與報價版本是否一致 | host:the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot<br>ui:S13.2-trial<br>ui:S13.2-band<br>ui:UC-13-B-D |
| UC-13-B-4 | S13.2 | 檢視整體預期效益 | 缺 | 已符合・待 steward 接線 | 下降時提示比較原價與其他方案 | ui:S13.2-declining |
| UC-13-B-5 | S13.2 | 送固定報價核准 | 缺 | 已符合・待 steward 接線 | 以同一原案送核。需求或來源變更後，畫面須先重新評估並保存。評估是內部參考，命令端不以它擋下送核 | ui:S13.3-pending<br>host:a_changed_need_is_reported_until_the_assessment_is_saved_again<br>ui:UC-13-B-D |
| UC-13-B-E01 | S13.2 | 資料用途未涵蓋商業評估 | 缺 | 已符合・待 steward 接線 | 不顯示試算 | host:the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot<br>ui:restricted |
| UC-13-B-E02 | S13.2 | 實績未知／只是客戶自述 | 缺 | 已符合・待 steward 接線 | 不以投資池或模型績效代替 | ui:S13.2-unknown |
| UC-13-B-E03 | S13.2 | 個別固定報價政策未核定 | 缺 | 已符合・待 steward 接線 | 可存試算，不能核准、預覽或送出，核定後須出新版本 | host:an_unapproved_policy_allows_a_trial_only_and_a_higher_band_needs_its_own_approver<br>ui:S13.2-trial |
| UC-13-C-1 | S13.3 | 檢視價格內容與容量 | 缺 | 已符合・待 steward 接線 | 條件原件須屬於同一租戶、客戶、案件、原契約與服務，授權帶由伺服器原件決定 | host:an_unapproved_policy_allows_a_trial_only_and_a_higher_band_needs_its_own_approver<br>ui:S13.2-band<br>host:terms_filed_for_another_case_or_service_open_nothing<br>host:a_contract_named_by_m10_is_never_replaced_by_another_one<br>ui:wrong-contract |
| UC-13-C-2 | S13.3 | 核准或退回具體欄位 | 缺 | 已符合・待 steward 接線 | 退回附理由，可指名須修改的條件。指名的條件未改時，修訂會被拒絕 | host:a_returned_quote_comes_back_as_a_new_version_and_customers_see_no_internal_reason<br>ui:S13.3-pending<br>host:sales_pick_one_filed_original_and_a_return_names_the_items_to_change<br>ui:UC-13-B-D |
| UC-13-C-3 | S13.3 | 預覽對客完整條件 | 缺 | 已符合・待 steward 接線 | 逐字檢查不含內部理由、授權帶與留存資訊 | host:a_returned_quote_comes_back_as_a_new_version_and_customers_see_no_internal_reason<br>ui:S13.3-pending |
| UC-13-C-4 | S13.3 | 送既有 LegendFlow 接受流程 | 缺 | 已符合・待 steward 接線 | 由已提交的送出紀錄找回待交付件，重啟後可續送。保留後逾時只查原件，已被取代的版本不送。正式供應端仍未接 | host:send_reaches_the_provider_once_and_a_lost_reply_is_only_looked_up<br>ui:S13.3-pending<br>ui:S13.3-awaiting<br>host:a_committed_send_is_delivered_by_a_new_process_exactly_once<br>host:a_reserved_send_is_only_looked_up_after_a_restart<br>host:a_replaced_version_is_never_delivered_after_a_restart<br>ui:UC-13-B-D |
| UC-13-C-5 | S13.3 | 檢查接受版本與有效期 | 缺 | 已符合・待 steward 接線 | 同意、狀態與承接障礙分欄回覆，只回可否交 UC-04，不建申辦 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record<br>ui:S13.3-accepted<br>host:an_operator_can_tell_every_outcome_apart_without_internal_figures |
| UC-13-C-E01 | S13.3 | 主管退回價格或內容 | 缺 | 已符合・待 steward 接線 | 新版本重送，原核決歷史保留 | ui:S13.3-pending |
| UC-13-C-E02 | S13.3 | 客戶接受舊版或過期版 | 缺 | 已符合・待 steward 接線 | 另存待澄清原件，不推進報價 | host:consent_to_an_old_or_expired_version_opens_nothing |
| UC-13-C-E03 | S13.3 | 送達／接受回執未知 | 缺 | 已符合・待 steward 接線 | 業務與營運都能查原件。未知期間不能改價或撤回，也不重送 | host:send_reaches_the_provider_once_and_a_lost_reply_is_only_looked_up<br>ui:S13.3-unknown<br>host:an_unknown_reply_is_settled_before_the_terms_change |
| UC-13-D-1 | S13.3 | 開啟 UC-04 原申辦 | 需修改。申辦沒有報價引用 | 已符合・待 steward 接線 | 伺服器重查客戶、案件、原契約、摘要、服務與條款，全部相符才提供連結。不符時保留同意並標示待查。唯一消費同意與寫入引用屬 UX5-SUBSCRIPTION | host:acceptance_names_the_missing_conditions_and_changes_no_business_record<br>ui:S13.3-accepted<br>host:only_an_application_with_the_same_terms_is_handed_over<br>host:a_formal_platform_reports_an_unread_application_as_unknown<br>ui:UC-13-B-D<br>ui:UC-13-D-mismatch |
| UC-13-D-2 | UC-04 | 完成契約及必要檢核條件 | 已符合（UX4-SUBSCRIPTION） | 缺・他卡負責 | UX5-SUBSCRIPTION。定價只讀 progress 並列出尚缺條件 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record |
| UC-13-D-3 | UC-04 | 建立新服務及原權益關係 | 已符合（UX4-SUBSCRIPTION） | 缺・他卡負責 | UX5-SUBSCRIPTION | 無 |
| UC-13-D-4 | UC-15 | 確認款項、預收與收入排程 | 需修改 | 缺・他卡負責 | UX5-LEDGER。發票仍可能引用無契約的編號（G10 strict xfail） | test_ux5_pricing_subflow_behavior.py |
| UC-13-D-5 | S12.2 | 確認促成歸屬 | 需修改 | 缺・他卡負責 | UX5-ATTRIBUTION。定價不寫業績 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record |
| UC-13-D-6 | S14.1 | 接收實際履約義務 | 需修改 | 缺・他卡負責 | UX5-SERVICE | 無 |
| UC-13-D-E01 | UC-04 | 付款未知或必要條件未齊 | 需修改 | 已符合・待 steward 接線 | 逐項列出尚缺條件，不倒退契約 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record |
| UC-13-D-E02 | S13.3 | 升級取代日期與原契約衝突 | 缺 | 已符合・待 steward 接線 | 報價端列重疊、空窗與待核費用。契約端修正屬 UX5-SUBSCRIPTION | test_ux5_quote_period_gap.py |
| UC-13-D-E03 | S13.3 | 服務容量臨時不足 | 缺 | 已符合・待 steward 接線 | 接受後失去容量時保留同意，另列承接限制。已成立契約的替代與退費屬 UC-04／UC-16 | host:a_full_unreadable_or_stopped_plan_takes_no_new_quote<br>host:an_operator_can_tell_every_outcome_apart_without_internal_figures<br>ui:S13.3-accepted |
| UC-13-E-1 | S13.3 | 辨識尚在報價或已簽契約 | 缺 | 已符合・待 steward 接線 | 修訂或撤回已接受的報價前先查申辦與契約。已有契約時命令端與畫面都拒絕，導向 UC-04／UC-16 | test_ux5_pricing_subflow_behavior.py<br>host:accepted_terms_stay_while_uc04_holds_an_application<br>host:a_signed_contract_is_ended_by_uc04_and_never_by_withdrawing_the_quote<br>ui:UC-13-E-withdraw |
| UC-13-E-2 | S13.3 | 記錄真實拒絕原因 | 缺 | 已符合・待 steward 接線 | 客戶原因與內部理由分欄，可未提供 | host:a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified<br>ui:S13.3-rejected |
| UC-13-E-3 | S13.2 | 比較原價保留或其他實際方案 | 缺 | 已符合・待 steward 接線 | 替代條件須為新版本並重取同意。被拒絕後須先有經核實的新需求 | host:consent_to_an_old_or_expired_version_opens_nothing<br>host:a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified |
| UC-13-E-4 | S13.3 | 維持原有效契約及權益 | 已符合（UX4-SUBSCRIPTION） | 已符合・待 steward 接線 | 契約、權益、財會與歸屬快照不變 | host:a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified<br>ui:S13.3-rejected |
| UC-13-E-5 | S12.3 | 回寫原批次結果 | 缺 | 缺・他卡負責 | UX5-OPPORTUNITY（G15 strict xfail） | test_ux5_pricing_subflow_behavior.py |
| UC-13-E-E01 | S13.3 | 公司已核准但容量突然不足 | 缺 | 已符合・待 steward 接線 | 核准、預覽、送出與交付前都重查容量。已送者在報價現況標示承接限制 | host:a_full_unreadable_or_stopped_plan_takes_no_new_quote<br>test_ux5_pricing_subflow_behavior.py<br>host:an_ended_contract_stays_readable_and_sells_nothing |
| UC-13-E-E02 | S13.3 | 客戶已簽約才要求取消 | 需修改 | 已符合・待 steward 接線 | 以 UC-04 真實成立的契約測試撤回，報價與契約都不變。終止退款屬 UC-04／UC-16 | test_ux5_pricing_subflow_behavior.py<br>host:a_signed_contract_is_ended_by_uc04_and_never_by_withdrawing_the_quote<br>ui:UC-13-E-withdraw |
| UC-13-E-E03 | S13.3 | 拒絕後又收到另一業務催銷 | 缺 | 已符合・待 steward 接線 | 同客戶同服務的拒絕對所有業務有效，包含原業務。經核實的新需求才重啟 | host:a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified<br>host:the_contact_rules_of_m10_block_a_new_offer<br>ui:contact |

| 工作單元 | 流程 | 本候選 | 尚缺 |
| --- | --- | --- | --- |
| UX5-PRICING-W01 | UC-13-A | 已符合・待 steward 接線 | 正式金額、容量與門檻待公司核定。方案表 migration 待資料負責人 |
| UX5-PRICING-W02 | UC-13-B | 已符合・待 steward 接線 | 正式實績、成本與用途來源未接 |
| UX5-PRICING-W03 | UC-13-B、UC-13-E | 部分 | 定價只從 M10 既有機會進入，不自行產生升級或調價工作。合法觸發事件屬 UX5-OPPORTUNITY |
| UX5-PRICING-W04 | UC-13-C、UC-13-E | 已符合・待 steward 接線 | 正式核決參數、LegendFlow 供應端未接 |
| UX5-PRICING-W05 | UC-13-D | 部分 | 唯一消費與契約成立屬 UX5-SUBSCRIPTION。accepted_quote 至 contribution 的 KPI 未接 |

## 限制

- 測試中的政策、金額、授權帶、核決、容量、評估輸入、方案儲存與 LegendFlow 都是合成替身。M10、M02、UC-04、權限、報價儲存（SQLite）與路由是產品程式。
- 續送依賴有人定期呼叫 `PricingHost.deliver`。正式平台的排程尚未接上，屬平台 steward。
- UC-04 目前的方案版本是固定字串。報價的方案版本須與申辦相同才會提供連結，測試因此使用同一版本名稱。
- 宿主直接呼叫 M10 的兩個私有規則，因為 M10 沒有公開查詢。建議 M10 負責人提供公開讀取端。
- 契約作業員目前以機會編號或連結進入，「我的工作」沒有待送報價。

## 原卡驗收鍵

- `operational_acceptance_sha`：未登錄。補丁接回、SUBSCRIPTION 完成且合併後，在合併 SHA 重跑上列命令再由原卡登錄。
- `ux_v5_acceptance_report`：本文可作輸入。未滿足項為補丁接回、Chrome 證據、同意的唯一消費與契約成立、公司政策與正式來源、PostgreSQL 與供應端整合、W03 觸發事件及 W05 KPI。
