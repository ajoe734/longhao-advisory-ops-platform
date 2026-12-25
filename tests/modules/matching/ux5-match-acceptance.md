# UX5-MATCH｜UC-03 差異表與驗收證據

規格為 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md)，設計為 `440793a2:docs/ux-v5/` 的 UC-03、S03.1、S03.2。本檔對照已合併的 UX4-MATCH 與 MATCH-DEV-2 至 DEV-21，只補剩餘差異。首輪候選 `d7614a04` 獨審退回 5 項，處理結果見[第二輪退修](#第二輪退修)。

**結果：退修 F1、F2、F3、F5 已修，範圍外的兩個檔案經 Supervisor 核定後已同步。F4 的 G16、G17 仍缺，已指定歸屬，見[F4 分工與接回](#f4-分工與接回)。**

**UC-03-C 步驟 5 與 UC-03-C-E01 未完成。兩項仍由 UX5-MATCH 驗收，在 G16、G17 交付並重跑通過前，不得登錄母卡正式驗收。**

- 實作起點 `53c664e6`，目前已用一般合併接入 `origin/dev@15473b76`。
- 候選 SHA 記在 handoff 與 PR。

## 需要先知道的事

1. **G16 未修。** 原服務因適合度被暫停後，恢復適合也不會自動恢復。M02 `contracts_entitlements/service.py` 的 `_compute_target` 讓 `suspended` 永遠維持 `suspended`，由 UX5-SUBSCRIPTION 單獨修改，本卡不碰。
2. **G17 未修。** 資料逾期時沒有通知客戶。通知工程不在本候選內，合併後由 Supervisor 另派。只新增沒有訂閱者的事件不會真的送達，所以本卡沒有加。
3. **「重新評估」仍可在沒有新資料時按下。** 設計只在有新資料、新規則或核定事件時啟用。`tests/e2e/ux5_uat/matching.mjs` 的第二個視窗會在沒有新資料時按這個按鈕，該檔不在本卡範圍。重按只留稽核，不會產生新評估。
4. **瀏覽器畫面未實測。** 本機不得啟動瀏覽器。抽屜與表單的行為以 JSDOM 掛載正式 App 驗證，1440×900 的版面須由 hosted 或 Windows 驗收環境補跑。
5. **政策值待核定。** 投資期限、流動需求與偏好的題目代碼沿用 DEV-19 測試的暫定名稱。M05 型錄目前沒有期限與流動需求欄位，只有合成型錄會提供。沒有提供時不比對，也不自訂門檻。
6. **服務歸屬只接在合成投影。** 正式的 M02 適合度來源也須套用同一規則：評估未涵蓋、或規則只否決其他服務時，不得改變該申辦服務的狀態。
7. **無法歸屬的否決會停掉全部受評服務。** 核決人推翻規則結論時，評估只有一個總結論，沒有逐項服務的決定。系統採保守處理，畫面不會列出「不合適的服務」。要細分須由 M03 增加逐項核決。
8. **同一收件只能提出一次更正。** M01 沒有結束更正案的命令，客戶回覆後再提會回 `correction_already_open`（`customer_identity_application/repository.py` 的 `open_corrections`）。待辦會提示先查原要求，但第二次更正須另有收件，或由 UC-01 補上結束方式。
9. **處理建議沒有結案。** 契約作業員讀得到建議，契約變更仍走 UC-04 既有流程。UC-04 沒有接收或結案的命令，所以建議會一直列在待辦，直到同一契約有新建議取代。

## 第二輪退修

「probe」指審查人的 `.orchestrator/evidence/ux5-match-d7614a0422fd/test_review_probe.py`，內容未改。

| 退修 | 修改位置 | `d7614a04` 的實際值 | 修正後 | 回歸 |
|---|---|---|---|---|
| F1 缺客戶答案與模型要求 | `rules.py` 的 `Decision.profile` 隨評估保存完整 Profile。`service.py` 的 `_clarification_view` 回傳 `customer_profile` 與 `requirements`。畫面為 `CustomerProfileFacts.tsx` | P2 只有 `horizon_too_short` | 同一評估列出客戶 3 個月與要求 12 個月，歷史評估顯示當時值，會員與業務回應都沒有 | 行為 `the_reviewer_sees_the_answer_next_to`，畫面 `the page and the drawer put`、`a run saved without the answers` |
| F2 等待客戶與更正案脫節 | `service.py` 的 `_progress`、`_standing_judgement`、`work_items`，`work_items.py`，`domain.py` 的 `ANSWER_FIELDS` | P1 沒有更正案仍為 `waiting_customer`，客戶回覆後不變。P4 無關更正也算等待 | P1 依序為 `correction_pending`、`waiting_customer`、`customer_replied`。P4 為 `clarifiable` | 行為 `a_requested_correction_reaches`、`only_a_related_open`、`survives_a_catalog_change`，畫面 `never reads as waiting` |
| F3 合評否決停掉原服務 | M03 保存 `service_decisions`，`denied_services` 判斷範圍。`synthetic_projections.py` 與 `service_impact.py` 依此處理 | P3 合評後原服務為 `suspended` | P3 合評後與單獨重評後都是 `active`。契約影響改列依原契約條件判斷 | 行為 `a_denial_for_another_service`、`a_denial_that_no_rule_ties`，契約影響 `a_denied_upgrade_service` |
| F4 G16、G17 | G16 由 UX5-SUBSCRIPTION 修改，G17 由 Supervisor 另派 | 缺 | **仍缺**，見[F4 分工與接回](#f4-分工與接回) | 兩個 strict xfail |
| F5 建議沒有送到契約負責人 | `work_items.py` 接上共用「我的工作」，畫面文字改為實際去向 | 只有審查人能讀 | `contract_operator` 讀得到契約、建議與理由，其他角色讀不到 | 行為 `a_handling_can_be_proposed`，契約 `another_tenant_and_a_withdrawn_approval` |

- **沿用 UC-01。** 匹配沒有建立更正案的命令。客戶作業員從待辦開啟本戶收件，再用既有的更正要求。該畫面只能選「問卷版本」等項目，所以要求 `answers_version` 也算相關更正。
- **待辦不是另一份資料。** 清單每次由匹配工作區與 M01 更正案算出，沿用 FOUNDATION 的 `WorkItemSource`，與 M01 收件來源相同，不列入公開契約。
- **既有評估回應沒有加欄位。** `tests/e2e/ux5_uat/receipt.py` 會逐欄比對該回應，所以新資料放在釐清端點，S03.1 載入評估後自動讀取。

## F4 分工與接回

依 Supervisor 2026-12-25 的核定。兩項的重現都在 [test_ux5_matching_subflow_behavior.py](test_ux5_matching_subflow_behavior.py)，以 `--runxfail` 執行時必須失敗在 `SpecGap`：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --runxfail \
  tests/modules/matching/test_ux5_matching_subflow_behavior.py \
  -k "gap_a_service_resumes or gap_the_member_is_told"
```

| 項目 | G16 適合後服務不恢復 | G17 逾期沒有通知客戶 |
|---|---|---|
| 影響的驗收 | UC-03-C 步驟 5 | UC-03-C-E01 |
| 測試（省去 `test_`） | `c_n01_gap_a_service_resumes_once_the_customer_is_suitable_again` | `c_e01_gap_the_member_is_told_when_the_profile_is_overdue` |
| 最小重現 | 1. 契約生效後，由核決人把 `RESEARCH_ACCESS` 判為不適合，服務變 `suspended`<br>2. 建立新的適合評估<br>3. 對原契約執行 `POST /contracts/{id}/entitlement-evaluations` | 1. 會員有有效匹配<br>2. 時鐘前進 200 天，超過 Profile 期限<br>3. 執行背景重評 |
| 實際結果 | 服務仍是 `suspended` | 只有一筆內部事件 `portfolio_matching.action_recorded` |
| 預期結果 | 契約仍有效、其他條件符合時恢復 `active`。人工暫停與已終止的契約不得因此恢復 | 客戶收到通知，內容說明新匹配已暫停，以及哪些服務仍有效 |
| 原因 | M02 `contracts_entitlements/service.py` 的 `_compute_target` 對 `suspended` 一律回傳 `suspended`，也沒有記錄暫停原因 | 沒有通知模組接收逾期事件，也沒有核定的對客範本 |
| 接手 | **UX5-SUBSCRIPTION** | 本候選合併後，由 **Supervisor 另派**並指定寫入範圍 |
| 缺件 | M02 修改 | 事件訂閱、寄送與回執。對客範本文字 **TBD**，通知期限 **TBD** |

接手卡交付後，由 UX5-MATCH 移除對應的 xfail 並重跑。strict 設定會在缺口修好時讓測試失敗，提醒同步更新。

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
| B-2 區分誤填與不符合 | 缺（G7、G8），按鈕停用 | 已符合 | 答案與要求並列，可保存六種判斷，更正要求交到客戶作業員。第二次更正受 M01 限制，見第 8 點。行為 `the_reviewer_sees_the_answer_next_to`、`a_requested_correction_reaches` |
| B-3 確認無匹配 | 缺（G7） | 已符合 | 行為 `confirm_that_nothing_is_suitable`，畫面 `confirming No Match` |
| B-4 有新事實才重評 | 已符合 | 已符合 | 未修改。行為 `b_n01_no_match_stays` |
| B-E01 強行推銷 | 需修改（G9） | 已符合 | 可提規則檢討，結論不變。行為 `an_explanation_cannot_lift`、`a_rule_review` |
| B-E02 同步失敗 | 需修改（G11） | 已符合 | 回報後移出分母，原評估保留。行為 `caused_by_a_failed_sync` |
| C-1 只重評受影響項 | 需修改（G15） | **部分符合**，限合成環境 | 規則能歸屬的否決不影響其他服務。無法歸屬時仍停掉全部受評服務，見第 7 點。行為 `a_denial_for_another_service`、`a_denial_that_no_rule_ties` |
| C-2 比較服務影響 | 缺（G13） | 已符合，限合成環境 | 接上契約來源，未使用模型的契約另列。升級不合適時原契約依自己的條件判斷。行為 `the_contract_source`、`an_open_upgrade`，契約影響 `a_denied_upgrade_service` |
| C-3 提出處理建議 | 缺（G14） | **部分符合** | 只接受仍有效的本人契約，建議送到契約作業員，不改契約與權益。UC-04 沒有結案，見第 9 點。行為 `a_handling_can_be_proposed`、`a_terminated_contract` |
| C-4 保存新版結論 | 已符合 | 已符合 | 未修改。行為 `c_n01_a_model_risk_change` |
| C-5 恢復有效服務 | 缺（G16） | **未完成** | 由 UX5-SUBSCRIPTION 修改 M02，UX5-MATCH 驗收。保留 strict xfail |
| C-E01 逾期未更新 | 缺（G17、G18） | **未完成** | 統計已顯示到期、完成與逾期件數。通知待 Supervisor 另派，UX5-MATCH 驗收。保留 strict xfail |
| C-E02 升級不符 | 已符合 | 已符合 | 未修改。行為 `c_e02` |

## 畫面狀態差異表

| 畫面狀態 | 補前 | 現況 |
|---|---|---|
| S03.1 有合資格組合 | 需修改 | 新增「查看可申辦服務」，只列合資格組合。逐條原因、期限與資料時點在抽屜 |
| S03.1 沒有合適組合 | 需修改 | 「請求釐清」可用，確認結論後可重讀 |
| S03.1 資料無法取得 | 已符合 | DEV-9、DEV-10、DEV-21。回報傳輸失敗後也顯示此狀態 |
| S03.1 結果已過期 | 已符合 | DEV-14、DEV-15 |
| S03.2 可釐清 | 缺 | 已補，規則、模型要求與客戶答案並列，可寫結論，不能修改客戶原答案 |
| S03.2 等待客戶 | 缺 | 已補，分開待建立更正案、等待客戶與已回覆待重評，只計相關更正案，列出最後回覆 |
| S03.2 判斷與規則衝突 | 缺 | 已補，只能提規則檢討，沒有放行單一客戶的操作 |
| S03.2 既有服務待決 | 缺 | 已補，在契約影響區塊逐件提出建議，契約作業員在「我的工作」收到 |
| 共用狀態 | 已符合 | 載入、失敗、無權限、結果未知與版本衝突沿用共用 `StatePanel` 與原有恢復流程，沒有第二套狀態機 |

## 畫面欄位與操作差異表

逐項對照 `project/reviews/2026-12-15-ux5/screen-acceptance.json`。「補前」為 UX4-MATCH 與 DEV-2 至 DEV-21。

| S03.1 | 補前 | 現況 |
|---|---|---|
| Profile 版本／評估時點 | 已符合 | 已符合。頁面列版本與評次，時點在抽屜與歷次評估 |
| 風險承受／投資期限／流動需求 | 缺 | 已符合。客戶答案與核定風險分列，沒有回答時顯示尚未回答，不帶預設值 |
| 市場及產品限制 | 缺 | **部分符合**。列出市場限制。產品限制沒有資料來源 |
| 既有模型候選及目錄版 | 已符合 | 已符合。上架版在抽屜，暫停者列為已排除 |
| 合資格狀態與逐條原因 | 已符合 | 已符合。頁面列狀態，逐條原因在抽屜 |
| 偏好排序依據 | 缺 | 已符合。列出客戶偏好，並註明只排序合資格組合、不代表勝率或收益 |
| 目前有效服務與變更影響 | 需修改 | **部分符合**。有兩次評估後可查契約影響，首次評估不列目前服務 |
| 操作：檢視需釐清事項 | 已符合 | 已符合。沒有需釐清項目時改為檢視評估依據 |
| 操作：重新評估 | 需修改 | **需修改**。沒有新資料仍可按，見第 3 點 |
| 操作：查看可申辦服務 | 缺 | **部分符合**。只篩出合資格組合，沒有連到 UC-04 申辦資料 |

| S03.2 | 補前 | 現況 |
|---|---|---|
| 觸發規則／版本 | 已符合 | 已符合。沒有修改門檻的操作 |
| 事實矛盾項目 | 缺 | 已符合。每個模型並列要求與客戶答案 |
| 釐清內容及來源 | 缺 | **部分符合**。理由與依據以文字填寫，不能附證據檔 |
| 判斷結論 | 缺 | 已符合。必填理由，需更正時交 UC-01 |
| 既有服務影響 | 缺 | 已符合。在頁面的契約影響區塊逐項選建議，抽屜內有指引 |
| 對客處理說明 | 缺 | **部分符合**。只有中性說明與禁止事項，核定模板 TBD，不會通知客戶 |
| 重新評估條件 | 已符合 | 已符合。重新評估週期待核定 |
| 操作：完成釐清並重評 | 缺 | **部分符合**。保存說明與重新評估是兩個操作，說明本身不會改變規則結果 |
| 操作：請客戶更正 | 缺 | 已符合。沿用 UC-01，回覆後回到本案 |
| 操作：確認無可提供方案 | 缺 | 已符合。傳輸失敗是另一個選項，確認後不改其他權益 |

## 完成結果

| 驗收條件 | 證據 |
|---|---|
| 會員取得附理由的清單，選擇由會員決定 | qa v4 `comparison_is_deterministic`、行為 `a_e01` |
| 真正不適合者停止推薦 | 行為 `confirm_that_nothing_is_suitable`、`an_explanation_cannot_lift` |
| 資料錯誤能更正並重評 | 行為 `a_requested_correction_reaches`、`b_n01_no_match_stays` |
| 新結論影響正確範圍並保留歷史 | 行為 `c_n01_*`，每案重讀舊評估。例外為 G16，以及無法歸屬的否決 |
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

## 第二輪實跑結果

產品程式與測試的最終內容在 `fb9d5359`，之後只改本檔。Node 與靜態檢查在 `f262bcda` 執行，其後只改了 `work_items.py` 的一個連結與對應的 Python 測試。

| 命令對象 | 退出碼 | 結果 |
|---|---|---|
| `tests/modules/matching/test_ux5_matching_subflow_behavior.py` | 0 | 34 通過、2 xfail（G16、G17） |
| `qa/test_ux_v5_matching.py`、`qa/test_ux_v4_matching.py` | 0 | 17 通過 |
| `tests/modules/matching` 其餘 pytest（全目錄） | 0 | 281 通過、12 略過（PostgreSQL 多連線，只在 hosted 執行） |
| `tests/modules/kyc_suitability` | 0 | 34 通過 |
| `tests/e2e/ux5_uat/test_matching.py` | 0 | 51 通過 |
| `tests/modules/contracts_entitlements` | 0 | 42 通過 |
| `tests/modules/ux5_subscription`、`qa/test_ux_v4_subscriptions.py` | 0 | 17 通過、10 xfail（既有） |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 180 通過 |
| `node --test apps/admin/tests/*.test.mjs`、客戶模組的 Node 測試 | 0 | 142 通過、1 略過；81 通過 |
| `npx tsc -b`、`vite build` | 0 | 通過 |
| 契約驗證、產生器 parity、文件檢查、公開檢查 | 各 0 | 244 操作、428 schema、64 事件 |
| `qa/test_ux_v5_foundation.py`、`qa/test_ux_v4_shell.py` | **1** | 37 通過、**1 失敗**，見下 |

**失敗的一項需要擴充範圍。** 兩份平台測試完整列舉「我的工作」的來源，新增 `portfolio_matching` 後必須同步，兩個檔案都不在本卡 `write_scopes`：

- `qa/test_ux_v4_shell.py` 的 `test_normal_empty_response_and_unauthorized_staff_boundary`：預期來源加上 `"portfolio_matching"`。
- `apps/api/src/longhao_platform/work_items.py` 的 `_UNSUPPORTED_ASSIGNMENTS`：加上 `"portfolio_matching": "適合度交接沒有接手或轉派命令，由對應角色處理原案件"`。缺這一行時 `qa/test_ux_v5_workbench_assignment.py` 的 `test_every_source_states_support_or_a_reason` 也會失敗。

在 `fb9d5359` 的檔案副本套上這兩行後，`qa/test_ux_v5_workbench_assignment.py` 與 `qa/test_ux_v4_shell.py` 共 22 項通過。本分支沒有套用。

## 首輪實跑結果

以下為 `d7614a04` 的紀錄，不代表目前候選。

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

- **缺件：1440×900 瀏覽器實跑。** 本機不得啟動瀏覽器，畫面行為只用 JSDOM 驗證過，須由 Windows 驗收環境補跑。
- PostgreSQL 多連線案例與首輪兩項 CI 整合測試，以同版 hosted CI 為準。
- G16、G17 的歸屬見[F4 分工與接回](#f4-分工與接回)。「重新評估」的啟用條件須與 UX5-UAT 同步調整。
- `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 須在合併後以 merge SHA 重跑再提交，且等 G16、G17 通過，目前沒有。
