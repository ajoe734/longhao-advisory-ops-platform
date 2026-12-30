# UX5-PRICING-DEV-20｜S13 定價宿主、接線補丁與接回說明

接回原卡 [UX5-PRICING](../../ux-v5-workpackets/UX5-PRICING.md) 的 W01–W05、UC-13-A 至 E、S13.1–S13.3。

**接線範圍**　正式 App 與 create_app 在隔離副本套 [pricing-host.patch](pricing-host.patch) 後驗證。共用三檔仍由 steward 接回。這份交接不登錄母卡驗收。

## 版本與接回

| 項目 | 版本或位置 |
| --- | --- |
| dev | `b989815019f4606d9bb993c9b1b41913a5886f5d`，含 #735，以普通 merge 併入，保留原候選歷史 |
| 前兩輪 dev | `59835aaa1682fb0a9835142a5fd50ed126597fe9`、`640649903569935fa3451967f363dddb0c3f2010`（含 #692） |
| 舊基準 | `04403c090d633c0a865cdd1f23fa7d3928461351`，三個補丁目標的 blob 到 b9898150 均未變 |
| 首輪及第二輪退修 | `bb6765d8aaba441700aa8988fbbeae5603184ccd`、`0cf2c15870c252b5ab00f5d0d9b6b9f3be995fd6`，Codex 分別於 2026-12-28 16:30、19:57 UTC reopen |
| 接手 | #706 原 head `3cfe851595cb294f4a7053c52f6dd1d5a3089bc8` 已在本機同步版 `b7043ef8f4f79957a22376f6b2eae5134bf4760e` 內，專用分支快轉保留兩者 |
| 本輪程式與收證入口 | `8eafc9380cad56fbb5a88dac5ab95698481fcf0c`。Python、Node、DOM、型別與 build 都在此版實跑。hosted Chrome 原件仍屬 `75016df72e394c93d456bcdad7f22e3f9a9a1964`，本版結果待取得。前輪 DOM 為 `75016df72e394c93d456bcdad7f22e3f9a9a1964`，更早為 `bad9efbf8c3fac4f5e2e4f25bade29c4c5ec8e90`，再前輪為 `b22b12507e6b099ec1f80ef72382a6239c00c396`，只留作歷史 |
| 最終候選 | `codex2/ux5-pricing-dev-20` 與 [PR #723](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/723)。以 handoff 的 candidate_sha 與 PR head 核對，審查者 Claude2。`8eafc9380cad56fbb5a88dac5ab95698481fcf0c` 之後只改本目錄兩份交接文件。#706 停在 f41cff8e，不再作為候選 |
| 補丁 SHA-256 | `df12b029c7a70ea022e2c3a38d2a1a635325a38086da199e745d1d276e502baf`，保留原補丁 |

DEV-1 至 DEV-19 沿用定價歷史 `b52f5acd` 至 `0e49e6dc`。DEV-1、5、8、9、11、12 提供試算、精度、授權與面板往返，DEV-2–4、6、7 提供版本、命令、HTTP、儲存與工作頁，DEV-10 組裝，DEV-13、14、16、17 提供方案、容量、期間與儲存，DEV-15、18、19 提供子流程、保存、交付、澄清與申辦條款驗證。既有 assessment_http_bridge.py 繼續負責評估的 HTTP 測試。本卡工作區從正式路由讀寫，不使用該測試橋接器作為資料來源。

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

## 完整檢查失敗的修正

`a33d0d9ea7ce8b905df3bbc9d27e7b2e0bb6a06d` 的 [完整檢查 52642912692](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52642912692) 有兩個互不相關的失敗。

| 工作 | 紀錄中的事實 | 原因與修正 | 舊版 → 新版 |
| --- | --- | --- | --- |
| contracts-and-documentation（162908892743） | 首個失敗步驟是 Module test suites and qa。全部模組只有 qa 失敗，629 過 1 敗：`qa/test_ux_v4_crm.py::test_rule_simulation_independent_approval_and_historic_cohorts`，期望 (1, 7, 0)，實得 (1, 6, 0.0) 與另一列。其後 build、公開內容與空白檢查未執行 | 候選未含 #735 的 CRM 測試時鐘修正。普通 merge b9898150，未改 CRM 檔案 | 同一檔案本機同步前 1 敗 6 過，同步後 8 過 |
| ux5-uat（162908892543） | 工作顯示為取消，實際先有本卡 Chrome 案例 `not ok 3247`，600 秒逾時。50 張圖在約 80 秒內完成，之後從 S13.2-stale-page 起沒有進展，也沒有收據。S13.3-application 缺圖，前後約隔 16 秒 | 見下方 | Chrome 0 份收據 → 34 案、62 張圖通過 |

**停住的原因**　`see` 以 `Promise.all(reading)` 無上限等待回應內容。Playwright 1.59.1 的 `Response.body()` 要等請求結束事件，換頁丟棄進行中的請求時該事件可能不會到。替身頁面重現了同樣的無限等待。原執行沒有留下當時等待的請求，當時只能推定。下一次完整檢查留下了直接紀錄，見「第二次完整檢查失敗」。

**S13.3-accepted 的原因未確定**　缺圖與 15 秒逾時相符，但舊版在逾時後遺失錯誤內容。本輪同一案例通過，不能證明偶發原因已消除。若再發生，紀錄會直接指出動作、請求與畫面。

修正都在 [ux5-workspace-browser.mjs](../../../tests/modules/pricing/ux5-workspace-browser.mjs) 與 [ux5-fixed-quote-workbench.test.mjs](../../../tests/modules/pricing/ux5-fixed-quote-workbench.test.mjs)，當時產品程式、案例與斷言未改：

- 換頁前先等全部請求結束並記錄。10 秒未結束就讓該案失敗並列出請求，不帶到下一案。
- 每案上限 90 秒。無法繼續時停止，其餘計入 not_run，仍寫收據並以失敗退出。
- 失敗當下把動作、最近請求、網址、畫面文字寫入紀錄，Chrome 另存 `work-failed-<案例>.png`。這類圖不是證據，verify 會拒絕含有它的資料夾。
- 測試逾時會一併結束子程序，不再拖到整個工作被取消。

新增兩個回歸案例 `a body that never arrives fails its own case by name and not the next one`、`the page is left only after its requests have been answered and recorded`。舊等待邏輯兩例都不通過（等待未結束），新版兩例通過。另以臨時副本插入一個失敗與一個永不結束的案例，結果為 1 過、2 敗、31 not_run，退出 1。

## 第二次完整檢查失敗

已核准的 `5519a2d02fe621db66c6e5f5e7015422e7f3421a` 在 [完整檢查 52675580263](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52675580263) 只有 ux5-uat（163016962928）失敗，其餘必要工作成功。本卡 Chrome 案例 `not ok 3247` 有兩案不通過。

| 案例 | 紀錄中的事實 | 原因與修正 |
| --- | --- | --- |
| S13.2-stale-page | 舊頁送核已得 409，但同案的 GET assessment 10 秒內沒有完整回應。下一案的最近請求列出它的狀態是 412 | assessmentHost.ts 遇拒絕回應時不讀內容，Chrome 因此不結束該請求。讀取與保存現在都先讀完內容再判斷，畫面結果不變 |
| restricted | 遲到的 412 被記入這一案，紀錄為 `a response was not recorded` | 前一案連帶造成。放棄等待的請求之後才回來時，不再記入下一案 |

412 只在需求變更早於首次評估讀取時出現，所以 `75016df7` 同一案例能通過。S13.2-stale-page 現在先完成一次評估再變更需求，並重查評估，每次都走到 412。該案請求數由 8 變 9，斷言沒有減少。

新增六例 `a refused read or save is read to the end`（401、403、404、409、412、503），並加強 `a body that never arrives fails its own case by name and not the next one`。舊程式七例全敗，新程式全過。Chrome 不結束請求的行為無法在本 VM 重現，修正是否足夠仍須由 hosted Chrome 確認。

## Claude2 第三輪退修

前輪 10 組及 8 組沿用下方回歸。Claude2 在 `47cd00d8ecea7f95a295aa28fbd19da1483c55d7` 提出下列六項。這次以 dev `59835aaa1682fb0a9835142a5fd50ed126597fe9` 和原候選合併的 `1f4f0580e99c6ec154a0dee45cb429f455463311` 為起點。以 `git diff 1f4f0580 HEAD` 查本輪定價程式、測試及交接差異。沒有修改共用檔、補丁、DB schema、外部專案或母卡。

| 情境 | 舊版與修正 | 檢驗位置 |
| --- | --- | --- |
| 1 契約已生效且機會成交 | 舊版誤告客戶拒絕。commands.py 的 acceptance 和 host.py 的 _standing 只在 application 核對到 contract_review 後跳過銷售關卡。新申辦與未成立前的容量檢查保留，結案另回 opportunity_terminal | test_effective_conversion_has_no_sales_warning、test_the_contact_rules_of_m10_block_a_new_offer、UC-13-E-withdraw。原 accepted 案例仍由 test_a_signed_contract_is_ended_by_uc04_and_never_by_withdrawing_the_quote 保護 |
| 2 作業員未見收件人 | 舊 workspace 及 preview 缺 customer_id。PricingHost.quote 與 QuoteCommands.preview 取同一 QuoteScope，api.ts 分開收件人與對客條款。FixedQuoteWorkbench 比對預覽、原件和收件人後才可確認送出。POST 仍只傳 digest，QuoteVersion.digest 已涵蓋客戶 | test_operator_sees_actual_recipient 核對合成供應端的兩個參數。S13.3-pending 檢查預覽和確認框，另測另一收件人不可送出 |
| 3 兼任業務及契約作業員 | 舊版非承辦可見授權帶、方案、評估及業務命令。_workspace_router.view 依 M10 承辦關係移除非承辦的 sales 角色，再建各區。既有主管權限獨立 | test_operator_with_sales_role_only_sees_assigned_internal_data 兩種承辦關係及 GET /quotes 的 200、403 |
| 4 只改費用，開始條件未改 | 舊版仍列 work。_options 回傳 unchanged 及對客條件，省略 work。PricingWorkspace.Proposals 顯示未改欄位並停用送核。直接送 revisions 仍由 Quote.revise 拒絕 | test_sales_pick_one_filed_original_and_a_return_names_the_items_to_change、S13.3-pending 核對改齊後可修訂 |
| 5 保留後中斷 | 舊畫面宣稱已交付，非預期 lookup 值也會當確認。QuoteDelivery 與 delivery_request 限定 sent，保留後只查詢。已驗證的客戶回執仍可佐證交付。無法確認時由營運查證，見限制 | test_reservation_crash_does_not_prove_receipt_or_allow_resend、UC-13-C-E03 及過期案例 |
| 6 方案變更及 409 | 舊版顯示 fee、capacity 並附原始 detail。api.ts 的 planGap 和 planConflict 僅翻譯已知代碼，其他欄位顯示通用文字。PlanVersion 沿用原佈局 | ux5-fixed-quote-workbench.test.mjs 的 translates plan fields 同跑 409、412，檢查未知內容不外露 |

在 git archive 47cd00d8 解開的臨時副本放入本輪同名測試，以同套依賴重跑下列選案。舊版 Python 退出 1，6 敗、1 過（正確承辦）。含結案回 contact_restricted、非預期供應端回值被誤認 confirmed。新版 7 過、66 未選，退出 0。Node 舊版 4 敗，退出 1。新版 4 過，退出 0。完整回歸與 DOM 分母見實跑結果及 host-coverage.json。補丁與資料庫邊界維持上一版。

```bash
T=tests/modules/pricing
python -m pytest -q --tb=short "$T/test_ux5_workspace_host.py" -k 'reservation_crash or effective_conversion or operator_with or actual_recipient or sales_pick_one or contact_rules'
node --test --test-name-pattern='translates plan fields|another recipient|pinned digest' "$T/ux5-fixed-quote-workbench.test.mjs"
```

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
| 5 | 已有申辦仍改價、已有契約仍撤回 | 200 | 409 `application_open`、`contract_exists` | `QuoteCommands.change_hold` | host:accepted_terms_stay_while_uc04_holds_an_application<br>host:a_signed_contract_is_ended_by_uc04_and_never_by_withdrawing_the_quote |
| 6 | v2 草案搭 v1 已承接數、過期讀值 9、即時讀值 | 顯示 3、顯示 9、判為不可用 | 分版顯示、不顯示、可承接 | `Plan.reads`、`create_plan_router`、`PlanVersion` | host:a_reading_is_shown_with_its_own_version_and_only_while_it_is_valid<br>ui:S13.1-versions |
| 7 | 營運開四種狀態、接受後容量不足 | 畫面相同、`accepted: false` | 各自顯示回執、限制與原筆查詢，`accepted: true` 另附 `blocked` | `PricingHost._standing`、`QuoteCommands.acceptance`、`Standing` | host:an_operator_can_tell_every_outcome_apart_without_internal_figures |
| 8 | 未建先讀得 404、同版失敗、版本衝突 | 建立按鈕不再出現 | 重新取得原件後可再操作，真正拒權與未知命令仍鎖住 | `FixedQuoteWorkbench` 的 `confirmed`、`refusedWrite` | Node 三例，舊元件全部失敗<br>ui:conflict、refused-then-recovered |
| 9 | 試算 1200 與政策 48000 並列、沒有選件 | 只推斷單一待辦 | 說明兩者關係，從公司原件選件，退回可指名條件並比較差異 | `PricingHost._options`、`VerifiedReview.fields`、`Proposals` | host:sales_pick_one_filed_original_and_a_return_names_the_items_to_change<br>ui:UC-13-B-D、S13.2-band |
| 10 | 收證缺口 | 19 案 | 首輪 26 案，本輪 34 案，記錄每步角色、動作、請求、完整回應與交付次數 | `ux5-workspace-browser.mjs` | 見實跑結果 |

## 第二輪退修與接手回歸

以 `git archive 0cf2c158` 建立隔離副本，只覆入本輪的 test_ux5_workspace_host.py。確認匯入副本的 modules.pricing.commands。下列十例在舊版退出 1，覆蓋八組問題。新結果與首輪回歸見實跑表。以下 `host` 測試名稱省略 test_ 前綴。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
T=tests/modules/pricing
python -m pytest -q --tb=short "$T/test_ux5_workspace_host.py" -k 'a_case_moved_to_another_contract or m02-service or m01-price or m01-repeated or a_slow_application_read or an_unresolved_delivery or accepted_terms_stay_while or a_plan_decision_names or consent_to_an_old_or_expired or terms_never_rest_on'
```

| 項 | 0cf2c158 重現 | 修正邊界與驗證 |
| --- | --- | --- |
| 1 原案改綁 | 換成同客另一原約仍顯示舊申辦 | host.PricingHost.quote 與 QuoteCommands._scope 共用 same_case。矛盾阻擋，無關後約不改綁，終止後保留唯讀。host a_case_moved_to_another_contract_shows_nothing_of_the_earlier_quote、moved-contract |
| 2 申辦明細 | M02 改服務、M01 改單價或重複明細均仍給進度 | WorldApplications.records、subscription_progress 與 QuoteCommands.application 比對同案完整明細及金額。讀取中換案、資料不符或缺正式讀端均保留同意但不給連結。host only_an_application_with_the_same_terms_is_handed_over、UC-13-D-mismatch |
| 3 時點 | 等申辦時跨期仍回 accepted | acceptance、details、PricingHost.quote 在慢速申辦讀取後取政策與時點。工作區用同一筆申辦判斷修訂與撤回。過期不交新交易，已綁相符申辦由營運唯讀追蹤。host a_slow_application_read_cannot_hand_over_an_expired_consent、UC-13-D-tracking |
| 4 未知交付 | 交付已保留但回應遺失時無修訂限制 | 兩個 pending_sends 及 delivery_request 依 journal 區分尚未交付與已保留。保留後跨重啟及新增回執都只查原摘要，過期也不能再發。未保留已換版不送。host an_unresolved_delivery_stops_new_terms_until_the_original_is_found、UC-13-C-E03 兩案 |
| 5 終態 | 接受但尚無申辦時可改價 | change_block 與 FixedQuoteWorkbench 擋重發。交付已確認且只剩未知的客戶決定，過期後才可重提。保留原回執與已成立契約。host accepted_terms_stay_while_uc04_holds_an_application、S13.3-accepted-original、UC-13-E-withdraw |
| 6 方案核決 | 沒有 target，舊確認框混用草案 | _plan_work、PlanBooks.save 與 ServicePlanWorkbench 皆按核決摘要確認 v1 36000，保留 v2 39000。失效讀值不顯示可承接。host a_plan_decision_names_the_version_it_acts_on、S13.1-target、S13.1-versions |
| 7 營運澄清 | standing 缺 clarifications | QuoteCommands.clarifications、Standing 顯示版本及客戶文件。舊版與過期同意皆為 409，當前版本不變。host consent_to_an_old_or_expired_version_opens_nothing、UC-13-C-E02 |
| 8 需求變更 | read-1 換 read-2 後仍可送核 | AssessmentService.reliance、holds 及 QuoteCommands._check_need 重驗評估依據。可重評時先重評，來源故障拒絕，無實績且有合法需求時另按核准方案處理。host terms_never_rest_on_a_need_that_has_changed、S13.2-stale-page |

### 接手後的最小重現

同一命令在 `81ca1efe2e3dc613b670ca9f5506610f5306bb62` 七例全敗，`606f50079544370f0a3f9b71fabc41287acf579a` 七例全過（退出 1 → 0）。M01、M02 各自換租戶，M02 改申辦 ID 或以布林值冒充數量一，原先都可取得連結。修正後四例回 unknown／verify_before_action。正式讀端須由各自儲存紀錄提供 tenant_id 與 application_id，不能用查詢參數回填。另三例為慢查申辦時業務讀到過期的有效同意、工作區同次回 accepted 與 pending、交付未明卻過期改價。保留已確認交付後的新版本正例。SQLite 與 PG16 使用相同的 check_unresolved_deliveries。

```bash
python -m pytest -q --tb=short "$T/test_ux5_workspace_host.py" "$T/test_ux5_quote_commands.py" -k 'm01-tenant or m02-tenant or m02-id or m02-bool or workspace_policy_and_status or a_slow_application or a_document_handed_over'
```

## 來源責任

必要來源缺失時，對應步驟拒絕或明示未知。確認另一項來源仍可用後，才可繼續該項操作。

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
| `apps/api/src/longhao_platform/app.py` | `68c7e7bd7d2ec8d52aaf87bdc5b01bf1aec47c85` | 增加 `pricing_sources` 屬性，預設 None | 啟動平台的可信程序 |
| `apps/api/src/longhao_platform/http.py` | `7f2e60028fa2c656cce945075fdb469426706a93` | `create_app` 掛載路由前呼叫 `install_pricing` | 全部 API 使用者。已自行組裝的宿主保留原組裝 |
| `apps/admin/src/screens/operations.tsx` | `5f0d8311b78455144f4dc67cffcbae03c5e1b49d` | UI-20 機會頁掛上工作區，契約作業員只看定價 | 業務、主管、契約作業員 |

1. 由這三個檔案目前的寫入者執行 `git apply project/ux-v5-evidence/UX5-PRICING/pricing-host.patch`。若與現役候選衝突，保留本補丁並交原卡協調。
2. registry、OpenAPI、RBAC、事件與 migration 都沒有修改。新路由、作業員預覽新增的 customer_id、退回選件的 unchanged 分支與 opportunity_terminal 代碼仍須由 API steward 登錄。對客條款、送出命令及供應端參數不變。
3. 可信程序在 `create_app` 前設定 `runtime.pricing_sources = PricingSources(...)`。
4. 正式平台的 outbox 消費者對每個租戶呼叫 `PricingHost.deliver(tenant_id)`。尚未保留時可交付，已保留但結果未知時重啟也只查原摘要。合成平台已自動接上。

補丁以正式 OpportunityScreen 進入 PricingWorkspace，再由原 FixedQuoteWorkbench、ServicePlanWorkbench 與 ValueAssessmentPanel 操作既有命令。只增加工作區讀取。申辦按鈕沿用 /applications/{id}。不另建付款、契約、權益或業績寫入入口。移除接線可回到原入口，既有證據及資料表不動。

## 快速檢查與失敗定位

兩個乾淨副本使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5 與專案 .venv。設 PYTHONPATH=.:apps/api/src、PYTHONDONTWRITEBYTECODE=1，未設 GITHUB_ACTIONS。確認 run_module_tests、run_quick_checks 都從對應副本 scripts 匯入，modules.pricing.commands 亦為該副本 apps/api/src。用 scripts/run_quick_checks.py 的 changes 與 select 對實際 Git 差異選案。

| 檢查 | 64064990 相對 04403c09 | b7043ef8 相對 64064990 |
| --- | --- | --- |
| 正式選案 | 4 檔，含共用路徑，33 組全選、略過 0 | 33 檔，產品相依不封閉，33 組全選、略過 0 |
| python -m pytest -q tests/test_run_quick_checks.py | 42 過，退出 0 | 42 過，退出 0 |
| python -m pytest -q tests/test_run_module_tests.py | 18 過，退出 0 | 17 過 1 敗，退出 1 |
| tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling | 1 過，退出 0 | 1 過，退出 0 |

- [舊 PR 快檢 52384907578](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52384907578/job/162034550948) 在 3cfe8515 只敗 CRM G14。#692 已合入 64064990，連同 refund 測試基準修正一起保留。[#692 快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52334035226/job/161860140736) 位於 639bb8a5，與基準的 Git tree 同為 0d5c179c5f428478d8dce9ca0a8e3d625e4e13d3。這兩份舊結果只用來定位。新候選仍須獨立執行 `env -u GITHUB_ACTIONS python scripts/run_quick_checks.py --base "$BASE" --candidate "$CANDIDATE"`。
- [舊完整檢查 52384897587](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52384897587/job/162034527677) 與乾淨接手版都在 tests/test_run_module_tests.py:163 的 test_only_the_customer_suite_writes_the_shared_admin_build 失敗。首個 traceback 為 `AssertionError: Extra items in the left set: 'tests/modules/pricing/test_ux5_workspace_host.py'`。原第 1708 行指定共用建置路徑。49e4d46a 改為 API 與 DOM 使用空目錄，Chrome 只讀隔離副本的 pricing-admin。原守門單例退出 0，共用檔未改。
- 另外在四個共用名額均被占用時，乾淨 64064990 的同檔第一例重跑退出 1。首個 traceback 為 tests/test_run_module_tests.py:53 → :40 → subprocess.py:1253，`waiting for shared pytest slot: alpha` 與 beta 後 `subprocess.TimeoutExpired ... timed out after 120 seconds`。名額空出時的同一基準 18 過。共用名額機制由 HOST-MODULE-TESTS-SHARED-SLOTS-20261226（Codex2，#610，92074126）引入，兩個 runner 檔案自該提交未變。未調整名額、逾時、測試或略過規則。舊終端的 FFFF 沒有 traceback，無法直接歸因。
- 87168fb2 執行同一 runner 測試時 13 過 5 敗，退出 1。首例同上，另四例為 failure、fixture error、import error、crash，均列出等待名額後 TimeoutExpired 120 秒。確認名額釋出，以 b22b1250 原參數重跑（只差瀏覽器等待條件，runner、選案與 Python 未改），18 過 0 敗。正式選案測試 42 過 0 敗，皆退出 0。
- [舊 Chrome 工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52384897587/job/162034527575) 的 artifact 18088227715 僅 31/33 過。browser.json 第 111、166 筆為 GET 報價 200 但內容為 null，角色已切到下一位。UC-13-C-E03 與 UC-13-E-withdraw 都未取得完整回應。49e4d46a 先等讀取結束再切換。87168fb2 加入逐案反查後，在 UC-13-A 發現摘要 27 筆、原件 28 筆。b22b1250 讓查詢方案、預覽與同意也等本次 GET 回應，逐筆核對通過。

## 實跑結果

除標明 hosted Chrome 的一列外，本輪結果皆為 `8eafc9380cad56fbb5a88dac5ab95698481fcf0c`。僅在臨時副本套用補丁，終版以 handoff 鎖定。Python 3.12.3、pytest 9.2.0、Node 22.23.5。

```bash
T=tests/modules/pricing
export PYTHONPATH=.:apps/api/src:$T PYTHONDONTWRITEBYTECODE=1
git diff --check b9898150 HEAD
git apply --check project/ux-v5-evidence/UX5-PRICING/pricing-host.patch
copy=$(mktemp -d)
python -B "$T/test_ux5_workspace_host.py" assemble "$copy"
(cd "$copy" && npm run typecheck --prefix apps/admin && npm run build --prefix apps/admin -- --outDir "$copy/pricing-admin")
python -m pytest -q --tb=short "$T"
PRICING_DOM=1 node --test "$T"/*.test.mjs
node "$T/ux5-workspace-browser.mjs" dom "$copy/dom"
```

| 範圍 | 實際結果 |
| --- | --- |
| 空白、補丁、組裝、型別、build | 退出 0。三個基準 blob 相符，產物含定價工作區。Vite 提示輸出目錄位於前端專案外及大於 500 kB 的分塊 |
| Python | 退出 0。共 883，779 過、0 敗、101 略過（plan_persistence 61、quote_persistence 40，限 hosted PG16）、3 個既有嚴格 xfail（G9 申辦承接、G10 財務契約識別、G15 回寫原機會）。含隔離副本正式入口 |
| Node | 退出 0。135 項，134 過、0 敗，僅略過限 hosted 的 Chrome 1 項 |
| 正式 App DOM | 退出 0，34 過、0 敗、0 略過、0 未跑。207 個 HTTP 請求均有回應，含 36 筆 POST，操作觸發交付 4 份。連同建案共 19 次送出，19 個不同摘要，查原件 5 次。契約、權益、財會與歸屬紀錄未因畫面操作改變 |
| CRM 與文件 | `qa/test_ux_v4_crm.py` 8 過，屬 `75016df7`，本輪未重跑。validate_docs、validate_contracts 本輪退出 0 |
| hosted Chrome | 本版在 [run 52686730636](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52686730636) 執行，撰寫時 ux5-uat 尚未結束，結果未取得。以下為 `75016df7` 的歷史結果。[run 52655892542](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52655892542) 的 ux5-uat 成功。34 過、0 敗、0 略過、0 未跑，206 個回應、62 張 1440×900 圖。下載後以 verify 命令離線核對，退出 0。前次缺的 12 張圖已由 owner 逐張目視，其餘 50 張只做雜湊與尺寸核對。該工作的 Node 與 DOM 共 3805 過、0 略過 |
| hosted PG16 | 本版 run 52686730636 的 database-runtime-and-isolation（163053536082）成功，JUnit 計數未下載核對。以下計數屬 `75016df7` 的 run 52655892542。plan_persistence 62 過、quote_persistence 42 過，0 敗、0 略過，含 test_a_document_handed_over_is_only_looked_up_until_its_result_is_known |
| 新候選 PR 快檢、Claude2 獨審、完整 CI | 依同一 candidate_sha 的 #723 與機器交接紀錄核對。run 52655892542 與 52686730636 都由 owner 在交審前手動啟動，SHA 早於最終候選，不能代替最終候選的完整檢查 |

## 畫面狀態

十五個專屬狀態、四個共用情境與十五個流程及恢復案例。每列顯示 DOM 實際請求、POST、交付次數。各案的預期截圖 ID 在 [host-coverage.json](host-coverage.json) 的 expected_images。DOM 零張圖，Chrome 62 張。DOM 欄屬 `8eafc938`。Chrome 欄屬 `75016df7`，只作歷史。標「待驗」的兩案在 `5519a2d0` 失敗，尚無修正版的 Chrome 結果。全部 34 案都須由最終候選重新產生。

| 畫面 | 狀態或流程 | 案例 | 請求／命令／交付 | DOM | Chrome 1440×900 |
| --- | --- | --- | --- | --- | --- |
| S13.1 | 草案 | `S13.1-draft` | 2／0／0 | 通過 | 通過 |
| S13.1 | 有效 | `S13.1-effective` | 2／0／0 | 通過 | 通過 |
| S13.1 | 容量不足 | `S13.1-capacity` | 2／0／0 | 通過 | 通過 |
| S13.1 | 版本失效 | `S13.1-lapsed` | 2／0／0 | 通過 | 通過 |
| S13.1 | 載入失敗 | `S13.1-failed` | 3／0／0 | 通過 | 通過 |
| S13.2 | 僅可試算 | `S13.2-trial` | 3／1／0 | 通過 | 通過 |
| S13.2 | 資料未知 | `S13.2-unknown` | 2／0／0 | 通過 | 通過 |
| S13.2 | 預期效益下降 | `S13.2-declining` | 2／0／0 | 通過 | 通過 |
| S13.2 | 超出授權帶 | `S13.2-band` | 2／0／0 | 通過 | 通過 |
| S13.2 | 客戶需求已變 | `S13.2-changed` | 2／0／0 | 通過 | 通過 |
| S13.3 | 待核准 | `S13.3-pending` | 23／5／1 | 通過 | 通過 |
| S13.3 | 待客戶決定 | `S13.3-awaiting` | 4／0／0 | 通過 | 通過 |
| S13.3 | 接受但尚未成立 | `S13.3-accepted` | 5／0／0 | 通過 | 通過 |
| S13.3 | 拒絕／過期 | `S13.3-rejected` | 10／0／0 | 通過 | 通過 |
| S13.3 | 回執未知 | `S13.3-unknown` | 6／0／0 | 通過 | 通過 |
| S13 | 權限不足 | `denied` | 1／0／0 | 通過 | 通過 |
| S13 | 資料用途受限 | `restricted` | 2／0／0 | 通過 | 待驗 |
| S13 | 他人已修改 | `conflict` | 7／2／0 | 通過 | 通過 |
| S13 | 聯絡限制 | `contact` | 3／1／0 | 通過 | 通過 |
| 流程 | 方案建立、更新、送核、退回、修訂、核准、暫停與恢復 | `UC-13-A` | 28／9／0 | 通過 | 通過 |
| 流程 | 修訂中與現行版本分列，過期讀值不顯示 | `S13.1-versions` | 4／0／0 | 通過 | 通過 |
| 流程 | 同服務下期從選件、退回重評、送出到查看相符申辦 | `UC-13-B-D` | 24／7／1 | 通過 | 通過 |
| 流程 | 同意保留、申辦條款不符時不交接 | `UC-13-D-mismatch` | 2／0／0 | 通過 | 通過 |
| 流程 | 未成立可撤回，契約生效且機會成交後不誤報承接限制 | `UC-13-E-withdraw` | 9／1／0 | 通過 | 通過 |
| 流程 | 原機會指定的契約不符時不改用其他契約 | `wrong-contract` | 1／0／0 | 通過 | 通過 |
| 流程 | 同版被拒後重新取得原件可再操作 | `refused-then-recovered` | 4／2／0 | 通過 | 通過 |
| 流程 | 主管確認暫停與恢復的生效版，保留另一份草稿 | `S13.1-target` | 9／3／0 | 通過 | 通過 |
| 流程 | 接受但尚無申辦，舊頁與重新開啟均不可重發 | `S13.3-accepted-original` | 4／0／0 | 通過 | 通過 |
| 流程 | 有效時查看申辦，過期後僅追蹤相符的既有申辦 | `UC-13-D-tracking` | 5／0／0 | 通過 | 通過 |
| 流程 | 舊版與過期同意均未推進，營運可查待澄清原件 | `UC-13-C-E02` | 3／0／0 | 通過 | 通過 |
| 流程 | 交付逾時、插入未知回執、重啟查原摘要、確認交付後原版過期另提新版 | `UC-13-C-E03` | 12／2／1 | 通過 | 通過 |
| 流程 | 交付未明即使過期仍禁止改價，重啟只查原摘要 | `UC-13-C-E03-expired` | 6／1／1 | 通過 | 通過 |
| 流程 | 原案改綁，營運、業務與主管都看不到舊報價或申辦 | `moved-contract` | 4／0／0 | 通過 | 通過 |
| 流程 | 變更需求後舊頁送核被拒，無實績可改依可信需求 | `S13.2-stale-page` | 9／2／0 | 通過 | 待驗 |

### 同 SHA 原件核對

1. 完整 ci.yml 的 ux5-uat 在 hosted Chrome 使用 zh-TW、Asia/Taipei、1440×900 與本卡同一批案例。下載 `ux5-uat-<run>-<attempt>`。於同一 Git SHA 執行 `node tests/modules/pricing/ux5-workspace-browser.mjs verify <解壓目錄>/pair/pricing`。逐案重算 browser.json、核對 receipt.json 的 head、補丁、HTTP 雜湊、失敗與略過、圖檔清單、PNG 尺寸及每張 SHA-256。DOM 收據不能通過此命令。
2. 下載同一次的 `pg16-module-storage-<run>-<attempt>`。核對 test_ux5_plan_persistence.py 及 test_ux5_quote_persistence.py 各自的 JUnit、PG16-JUNIT 計數及失敗、錯誤與略過。確認 test_a_document_handed_over_is_only_looked_up_until_its_result_is_known 實跑。使用正式 migration 加定價提案，非正式部署。保留完整 CI 分母及其他模組失敗。
3. 由 Claude2 對上述三輪、七個反例、W01–W05、41 步、15 狀態與七項驗收一次列出問題。不得沿用 0cf2c158 審查。完整檢查結果及後續合併另記於 machine truth，不回寫鎖定的候選提交。

## UX4 差異表

基準是已合併的 UX4-SUBSCRIPTION。`host:` 為 [test_ux5_workspace_host.py](../../../tests/modules/pricing/test_ux5_workspace_host.py) 的案例（省略 `test_`），`ui:` 為 [ux5-workspace-browser.mjs](../../../tests/modules/pricing/ux5-workspace-browser.mjs) 的案例。機器可讀版是 [host-coverage.json](host-coverage.json)。

| 步驟 | 畫面 | 動作 | UX4 | 本候選 | 邊界 | 證據 |
| --- | --- | --- | --- | --- | --- | --- |
| UC-13-A-1 | S13.1 | 列出具體服務與頻率 | 缺。固定目錄 PLANS，沒有方案維護畫面 | 已符合・待 steward 接線 | 內容來自伺服器原件 PlanOriginals.content，瀏覽器只送 terms_ref | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>ui:S13.1-draft<br>ui:UC-13-A |
| UC-13-A-2 | S13.1 | 估算服務成本及承接容量 | 缺 | 已符合・待 steward 接線 | 四類成本與共用研究分攤分列，缺項逐項列出 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>test_ux5_plan_versions.py |
| UC-13-A-3 | S13.1 | 明確與原契約關係 | 需修改。只有 preceding_contract_id | 已符合・待 steward 接線 | relationship 與 relationship_terms 為必要欄位。起迄日取自本案對應的契約服務，不取整份契約最晚日 | ui:S13.1-effective<br>host:dates_come_from_the_service_the_case_is_about |
| UC-13-A-4 | S13.1 | 核准固定費用及生效日 | 缺 | 已符合・待 steward 接線 | 方案核決原件指明作用版與摘要。草案 v2 並存時，暫停、恢復均確認生效 v1 的金額和期間。 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>ui:UC-13-A<br>host:a_plan_decision_names_the_version_it_acts_on<br>ui:S13.1-target |
| UC-13-A-5 | S13.1 | 發出新有效版本 | 缺 | 已符合・待 steward 接線 | 修訂中與現行銷售版本各自顯示完整條件、單位與容量，讀值不跨版 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>host:a_reading_is_shown_with_its_own_version_and_only_while_it_is_valid<br>ui:S13.1-versions<br>host:a_plan_decision_names_the_version_it_acts_on<br>ui:S13.1-target |
| UC-13-A-E01 | S13.1 | 成本或容量缺依據 | 缺 | 已符合・待 steward 接線 | 停在草案，補件後回原草案。主管退回後以修訂版重送 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold<br>ui:S13.1-draft<br>ui:UC-13-A |
| UC-13-A-E02 | S13.1 | 要求提高價格但內容未改 | 缺 | 已符合・待 steward 接線 | 純調價只列「費用」，方案變更與衝突訊息使用繁中標籤 | host:a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold |
| UC-13-A-E03 | S13.1 | 服務品質超負荷 | 缺 | 已符合・待 steward 接線 | 滿額、讀值失效、暫停都拒絕新報價，恢復後才放行。讀取後才取時間驗證有效期，失效時不顯示數值 | host:a_full_unreadable_or_stopped_plan_takes_no_new_quote<br>ui:S13.1-capacity<br>host:a_reading_is_shown_with_its_own_version_and_only_while_it_is_valid<br>ui:UC-13-A<br>ui:S13.1-versions<br>ui:S13.1-target |
| UC-13-B-1 | S13.2 | 查看實際結果與資料品質 | 缺 | 已符合・待 steward 接線 | 用途授權須同時符合 M10 現在的客戶與承辦 | host:the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot<br>ui:S13.2-unknown<br>ui:S13.2-declining<br>host:an_unreadable_assessment_source_is_no_permission_to_go_on<br>ui:S13.2-changed |
| UC-13-B-2 | S13.2 | 選報價類型 | 缺 | 已符合・待 steward 接線 | 類型由 M10 記錄的需求服務與原契約決定。業務從公司建檔的原件中選一份，選錯類型會說明原因，不能輸入金額 | test_ux5_pricing_subflow_behavior.py<br>test_ux5_quote_period_gap.py<br>ui:S13.3-pending<br>host:sales_pick_one_filed_original_and_a_return_names_the_items_to_change<br>ui:UC-13-B-D |
| UC-13-B-3 | S13.2 | 比較固定費用、留存與成本情境 | 缺 | 已符合・待 steward 接線 | 保存選擇不改價。畫面說明試算提案與報價版本是否一致 | host:the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot<br>ui:S13.2-trial<br>ui:S13.2-band<br>ui:UC-13-B-D |
| UC-13-B-4 | S13.2 | 檢視整體預期效益 | 缺 | 已符合・待 steward 接線 | 下降時提示比較原價與其他方案 | ui:S13.2-declining |
| UC-13-B-5 | S13.2 | 送固定報價核准 | 缺 | 已符合・待 steward 接線 | 已保存評估所依賴的需求或來源變更時，伺服器拒絕舊頁送核，核准、預覽、送出與首次交付也重查。先重評另送新版，無可用實績時可改依已記錄需求與核定方案，金額只取公司原件。 | ui:S13.3-pending<br>host:a_changed_need_is_reported_until_the_assessment_is_saved_again<br>ui:UC-13-B-D<br>host:terms_never_rest_on_a_need_that_has_changed<br>host:an_unreadable_assessment_source_is_no_permission_to_go_on<br>ui:S13.2-stale-page<br>ui:S13.2-changed |
| UC-13-B-E01 | S13.2 | 資料用途未涵蓋商業評估 | 缺 | 已符合・待 steward 接線 | 不顯示試算 | host:the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot<br>ui:restricted |
| UC-13-B-E02 | S13.2 | 實績未知／只是客戶自述 | 缺 | 已符合・待 steward 接線 | 缺可靠實績不推算，仍可依可信需求與核定方案提出固定條件。來源故障與資料未知分開。 | ui:S13.2-unknown<br>host:a_recorded_need_is_enough_when_no_result_can_be_assessed<br>host:an_unreadable_assessment_source_is_no_permission_to_go_on<br>ui:S13.2-stale-page |
| UC-13-B-E03 | S13.2 | 個別固定報價政策未核定 | 缺 | 已符合・待 steward 接線 | 可存試算，不能核准、預覽或送出，核定後須出新版本 | host:an_unapproved_policy_allows_a_trial_only_and_a_higher_band_needs_its_own_approver<br>ui:S13.2-trial |
| UC-13-C-1 | S13.3 | 檢視價格內容與容量 | 缺 | 已符合・待 steward 接線 | 核對租戶、原案、客戶、契約、服務與已存快照。改綁時不顯示舊報價、申辦或操作。 | host:an_unapproved_policy_allows_a_trial_only_and_a_higher_band_needs_its_own_approver<br>ui:S13.2-band<br>host:terms_filed_for_another_case_or_service_open_nothing<br>host:a_contract_named_by_m10_is_never_replaced_by_another_one<br>ui:wrong-contract<br>host:a_case_moved_to_another_contract_shows_nothing_of_the_earlier_quote<br>host:a_later_contract_does_not_rebind_an_existing_quote<br>host:only_the_assigned_people_can_open_the_case<br>host:without_company_sources_the_case_is_real_and_every_step_is_refused<br>ui:moved-contract<br>ui:denied<br>host:operator_with_sales_role_only_sees_assigned_internal_data |
| UC-13-C-2 | S13.3 | 核准或退回具體欄位 | 缺 | 已符合・待 steward 接線 | 主管指名的欄位未改齊，選件列出缺項、停用送核，直接送出也拒絕 | host:a_returned_quote_comes_back_as_a_new_version_and_customers_see_no_internal_reason<br>ui:S13.3-pending<br>host:sales_pick_one_filed_original_and_a_return_names_the_items_to_change<br>ui:UC-13-B-D |
| UC-13-C-3 | S13.3 | 預覽對客完整條件 | 缺 | 已補收件人・待 steward 接線 | 同案客戶識別與條件逐項預覽，排除內部理由、授權帶與留存資訊。收件人不符不得送出 | host:a_returned_quote_comes_back_as_a_new_version_and_customers_see_no_internal_reason<br>ui:S13.3-pending<br>host:operator_sees_actual_recipient |
| UC-13-C-4 | S13.3 | 送既有 LegendFlow 接受流程 | 缺 | 合成供應端通過・正式交付待接 | 確認框列收件人。供應端以相同客戶識別與公開條款接收，重啟只續送未保留件，已保留只查原件。查無紀錄須人工核對 | host:send_reaches_the_provider_once_and_a_lost_reply_is_only_looked_up<br>ui:S13.3-pending<br>ui:S13.3-awaiting<br>host:a_committed_send_is_delivered_by_a_new_process_exactly_once<br>host:a_reserved_send_is_only_looked_up_after_a_restart<br>host:a_replaced_version_is_never_delivered_after_a_restart<br>ui:UC-13-B-D<br>host:a_receipt_before_the_hand_over_does_not_lose_the_document<br>host:an_unresolved_delivery_stops_new_terms_until_the_original_is_found<br>ui:UC-13-C-E03<br>host:operator_sees_actual_recipient<br>host:reservation_crash_does_not_prove_receipt_or_allow_resend |
| UC-13-C-5 | S13.3 | 檢查接受版本與有效期 | 缺 | 已符合・待 steward 接線 | 申辦與方案讀取後判定有效政策及時點。有效同意與承接限制分欄。已失效的同意不授權新交易，僅提供相符既有申辦的進度。 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record<br>ui:S13.3-accepted<br>host:an_operator_can_tell_every_outcome_apart_without_internal_figures<br>host:one_reply_never_accepts_a_consent_it_calls_ended<br>host:a_slow_application_read_cannot_hand_over_an_expired_consent<br>host:workspace_policy_and_status_use_the_same_read<br>ui:UC-13-D-tracking<br>ui:S13.3-accepted-original |
| UC-13-C-E01 | S13.3 | 主管退回價格或內容 | 缺 | 已符合・待 steward 接線 | 新版本重送，原核決歷史保留 | ui:S13.3-pending |
| UC-13-C-E02 | S13.3 | 客戶接受舊版或過期版 | 缺 | 已符合・待 steward 接線 | 舊版或過期同意回 409，保存待澄清的原文件與原因。營運可查原件，不能推進或取得內部理由。 | host:consent_to_an_old_or_expired_version_opens_nothing<br>ui:UC-13-C-E02 |
| UC-13-C-E03 | S13.3 | 送達／接受回執未知 | 缺 | 已補保留狀態・待人工核對 | 交付已保留但供應端結果未知時，即使過期也只查原摘要，不重送、不改價、不撤回。交付已確認而客戶決定仍未知，過期後才可另提新版。 | host:send_reaches_the_provider_once_and_a_lost_reply_is_only_looked_up<br>ui:S13.3-unknown<br>host:an_unknown_reply_is_settled_before_the_terms_change<br>host:an_unresolved_delivery_stops_new_terms_until_the_original_is_found<br>ui:UC-13-C-E03<br>ui:UC-13-C-E03-expired<br>test_ux5_quote_commands.py::test_a_document_handed_over_is_only_looked_up_until_its_result_is_known<br>test_ux5_quote_persistence.py::test_a_document_handed_over_is_only_looked_up_until_its_result_is_known<br>host:reservation_crash_does_not_prove_receipt_or_allow_resend |
| UC-13-D-1 | S13.3 | 開啟 UC-04 原申辦 | 需修改。申辦沒有報價引用 | 已符合・待 steward 接線 | 同租戶、客戶、原案、原約、報價摘要、申辦、版本、套件、服務明細、數量、單價與總額都相符才連結。錯配保留同意並標示待查。UC-04 唯一消費與寫入屬 UX5-SUBSCRIPTION。 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record<br>ui:S13.3-accepted<br>host:only_an_application_with_the_same_terms_is_handed_over<br>host:a_formal_platform_reports_an_unread_application_as_unknown<br>ui:UC-13-B-D<br>ui:UC-13-D-mismatch<br>host:a_slow_application_read_cannot_hand_over_an_expired_consent<br>host:a_case_moved_to_another_contract_shows_nothing_of_the_earlier_quote<br>ui:UC-13-D-tracking<br>ui:moved-contract<br>test_ux5_pricing_composition.py::test_subscription_progress_binds_application_to_identity_and_digest |
| UC-13-D-2 | UC-04 | 完成契約及必要檢核條件 | 已符合（UX4-SUBSCRIPTION） | 缺・他卡負責 | UX5-SUBSCRIPTION。定價只讀 progress 並列出尚缺條件 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record |
| UC-13-D-3 | UC-04 | 建立新服務及原權益關係 | 已符合（UX4-SUBSCRIPTION） | 缺・他卡負責 | UX5-SUBSCRIPTION | 無 |
| UC-13-D-4 | UC-15 | 確認款項、預收與收入排程 | 需修改 | 缺・他卡負責 | UX5-LEDGER。發票仍可能引用無契約的編號（G10 strict xfail） | test_ux5_pricing_subflow_behavior.py |
| UC-13-D-5 | S12.2 | 確認促成歸屬 | 需修改 | 缺・他卡負責 | UX5-ATTRIBUTION。定價不寫業績 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record |
| UC-13-D-6 | S14.1 | 接收實際履約義務 | 需修改 | 缺・他卡負責 | UX5-SERVICE | 無 |
| UC-13-D-E01 | UC-04 | 付款未知或必要條件未齊 | 需修改 | 已符合・待 steward 接線 | 逐項列出尚缺條件，不倒退契約 | host:acceptance_names_the_missing_conditions_and_changes_no_business_record |
| UC-13-D-E02 | S13.3 | 升級取代日期與原契約衝突 | 缺 | 已符合・待 steward 接線 | 報價端列重疊、空窗與待核費用。契約端修正屬 UX5-SUBSCRIPTION | test_ux5_quote_period_gap.py |
| UC-13-D-E03 | S13.3 | 服務容量臨時不足 | 缺 | 已符合・待 steward 接線 | 契約成立前容量不足時保留同意並列限制。核對到正式契約後不再跑銷售關卡，變更、終止與退款交 UC-04／UC-16 | host:a_full_unreadable_or_stopped_plan_takes_no_new_quote<br>host:an_operator_can_tell_every_outcome_apart_without_internal_figures<br>ui:S13.3-accepted<br>host:effective_conversion_has_no_sales_warning |
| UC-13-E-1 | S13.3 | 辨識尚在報價或已簽契約 | 缺 | 已符合・待 steward 接線 | 接受但未成立時回原案，不重發。修訂或撤回前重查，查不明先停止，已有契約導向 UC-04／UC-16。 | test_ux5_pricing_subflow_behavior.py<br>host:accepted_terms_stay_while_uc04_holds_an_application<br>host:a_signed_contract_is_ended_by_uc04_and_never_by_withdrawing_the_quote<br>ui:UC-13-E-withdraw<br>host:an_accepted_version_makes_room_for_new_terms_only_once_it_has_ended<br>ui:S13.3-accepted-original<br>ui:UC-13-D-tracking |
| UC-13-E-2 | S13.3 | 記錄真實拒絕原因 | 缺 | 已符合・待 steward 接線 | 客戶原因與內部理由分欄，可未提供 | host:a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified<br>ui:S13.3-rejected |
| UC-13-E-3 | S13.2 | 比較原價保留或其他實際方案 | 缺 | 已符合・待 steward 接線 | 替代條件須為新版本並重取同意。被拒絕後須先有經核實的新需求 | host:consent_to_an_old_or_expired_version_opens_nothing<br>host:a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified<br>host:an_unknown_reply_is_settled_before_the_terms_change<br>ui:S13.3-rejected<br>ui:UC-13-C-E03 |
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

- 保留後中斷由契約營運依原案、條件版與摘要向供應端查證。lookup 回 None 代表查無紀錄，unknown 代表無法判定，兩者都不能排除在途請求。供應端須補可驗證回執或確認原摘要已永久取消且不再受理。後者須交平台負責人核對稽核紀錄與協調解除，本版沒有授權取消或解鎖的介面。未核實前不得刪除保留、重送、改價或撤回，即使過期也維持鎖定。此為本地 port 提案，正式取消及復原程序尚未接通。
- 測試中的政策、金額、授權帶、核決、容量、評估輸入、方案儲存與 LegendFlow 都是合成替身。M10、M02、UC-04、權限、報價儲存（SQLite）與路由是產品程式。
- 續送依賴有人定期呼叫 `PricingHost.deliver`。正式平台的排程尚未接上，屬平台 steward。
- UC-04 目前的方案版本是固定字串。報價的方案版本須與申辦相同才會提供連結，測試因此使用同一版本名稱。
- 宿主直接呼叫 M10 的兩個私有規則，因為 M10 沒有公開查詢。建議 M10 負責人提供公開讀取端。
- 契約作業員目前以機會編號或連結進入，「我的工作」沒有待送報價。

## 原卡驗收鍵

- `operational_acceptance_sha`：未登錄。補丁接回、SUBSCRIPTION 完成且合併後，在合併 SHA 重跑上列命令再由原卡登錄。
- `ux_v5_acceptance_report`：本文可作輸入。未滿足項為補丁接回、最終候選 SHA 的完整檢查原件、同意的唯一消費與契約成立、公司政策與正式來源、PostgreSQL 與供應端整合、W03 觸發事件及 W05 KPI。
