# UX5-OPS　原卡驗收對照

接回 [UX5-OPS 工作包](../../../project/ux-v5-workpackets/UX5-OPS.md)。設計來源為 `440793a2:docs/ux-v5/` 的 UC-21、S21.2 與 S21.3。對照基準是已合併的 UX4-OPS 與 DEV-4 至 DEV-27。

**2026-12-30 整合驗證進行中。G17 換鍵重複退款仍阻擋放行。** 最新結果見文末。原退修、舊版重現及歷史執行紀錄保留供對照，未登錄營運驗收。

本次之前，資安、個資與供應商三個工作頁雖然存在，但正式入口沒有案件來源，一律回 403。接上來源後，命令也會因事件未登錄而回 500，而且只能輸入 UUID 查單筆。

## 差異表：子流程與例外

「原狀」是本卡開工時的判定，「現況」是本候選。「部分」表示需修改或需跨模組補件。測試名稱省去 `test_`：**R** 是 [test_ux5_resolution.py](test_ux5_resolution.py)，**Q** 是 [test_ux_v5_ops.py](../../../qa/test_ux_v5_ops.py)，**N** 是 [ux5-governance-queues.test.mjs](ux5-governance-queues.test.mjs)。

| 案例 | 原狀 | 現況 | 本次補上 | 證據 |
| --- | --- | --- | --- | --- |
| C 步驟 1 開事故、指明影響 | 需修改 | 已符合 | 簽章、交付、付款、退款、發布與 LegendFlow 更正同步可查原。後兩類列未知原筆及有調查紀錄的恢復案件。發布、撤回、更正分列，職務待核 | R `an_expired_checkout_is_unknown…` |
| C 步驟 2 查原結果與版本 | 需修改 | 已符合 | M08 完整回執及前後租約、來源比對 | test_unknown_originals.py、test_recovery_workers.py |
| C 步驟 3 選恢復方案並送核 | 缺 | 部分 | 發布及 LegendFlow 同步只能查原與交接，沒有補回執或重播方案。其他四類的四種方案各有前置，未確認未成立時不能重播，由另一人核定 | R `only_a_confirmed_absence…`、`plan_approval_callback…` |
| C 步驟 4 驗證後結案 | 缺 | 部分 | 發布及 LegendFlow 同步須等 M08、M01 自行恢復，缺已確認回執寫回。未參與調查的另一人可結案，職務 TBD。其他四類原業務有正式結果且只成立一次，才由非提案人記錄根因與後續工作並結案。根因未明時必須選後續工作。後續送達、已讀或退款保留結案，結果改變才重開並保留原結案 | R `a_duplicate_business_result…`、`progress_keeps…`、`another_result_reopens…`，N 最後兩例 |
| C-E01 結果無法取得 | 已符合 | 已符合 | 供應商無法查詢時顯示依賴服務與受影響物件 | R `nothing_can_be_planned…` |
| C-E02 他人已更新 | 已符合 | 已符合 | 原筆更新後，舊方案自動失效 | R `a_new_result…withdraws_the_plan` |
| D 步驟 1 至 4 | 需修改 | 需修改 | ①受理並分列已知與未明範圍 ②查驗圍堵與保全證明，缺直接緊急限制權限 ③依核定對象查通知 ④各軸驗證後結案 | Q `incident_contains_first…` |
| D-E01 範圍未明 | 需修改 | 已符合 | 範圍擴大時仍顯示原圍堵，新範圍標示待補 | 同上，N 第 3 例 |
| D-E02 修補失敗、通知未知 | 需修改 | 已符合 | 失敗紀錄保留，通知逐筆查回 | Q `failed_repair_stays…` |
| E 步驟 1 至 4 | 需修改 | 已符合（合成） | ①受理並驗本人與範圍 ②查詢、更正另立版本 ③依保留理由限制停止利用與刪除 ④核准回覆並轉服務重評 | Q `correction_waits…`、`stopping_use…` |
| E-E01 本人或範圍不清 | 需修改 | 已符合 | 客服可看到待補項目代碼 | Q `correction_waits…`，N 第 4 例 |
| E-E02 保存義務、副本未確認 | 需修改 | 部分 | 逐類列保留理由。合成期限到期後另案評估同一契約版本，OPS-02 未核定，不執行刪除 | Q `deletion_lists…` |
| F 步驟 1 申請、連既有供應商 | 需修改 | 已符合 | 同一服務不得另立新案 | [G10 紀錄](ux5-vendor-duplicate-engagement.md) |
| F 步驟 2、3 評估與核定 | 需修改 | 已符合（合成） | ②條款與範圍須評估，擴大範圍需重審 ③異人核定才生效，舊版可查 | Q `insufficient_terms…` |
| F 步驟 4 續約或退出 | 缺 | 已符合 | 合約到期即失去取用資格，可續約或退出 | Q `an_ended_contract…` |
| F-E01 條款不足 | 需修改 | 已符合 | 退回的原評估仍可讀取 | Q `insufficient_terms…` |
| F-E02 退出證明不齊 | 需修改 | 已符合 | 可轉成資安事件，退出維持未完成 | Q `an_unproven_exit…`，N 第 2 例 |
| G 步驟 1、2 選復原點與核定 | 缺 | 已符合 | 新增演練申請、退回與異人核定。核定後批次或目標變更，可在原案退回或重新送核 | Q `drill_keeps_the_damaged…`、`an_approved_drill_whose_plan_changed…` |
| G 步驟 3 還原與核對 | 需修改 | 部分 | 合成的契約、研究簽署、發布、交付與財務紀錄可隔離還原並比對。PG16.2 財務 35 表還原相符，換鍵重複退款見文末（G17） | 同上 |
| G 步驟 4 獨立驗證 | 缺 | 已符合 | 申請、核定與執行人都不能驗證。目標未核定時不標達標 | 同上，Q `an_approved_target…` |
| G-E01 備份損毀 | 需修改 | 已符合 | 失敗批次、雜湊與損失窗口保留，可換復原點重驗 | 同上，N `a failed drill keeps…` |
| G-E02 可能重播外部動作 | 需修改 | 部分 | 演練不接供應商，並列出須先查原結果的筆數。G18 隔離還原已核對原鍵、參照及次數，G17 核准點換鍵仍會重複退款 | Q `drill_keeps_the_damaged…` |

## 退修 ff8b7d13 的四項

「舊版」是 `ff8b7d13` 的產品碼加本候選的測試，「新版」是本候選。每例都從正式 HTTP 路徑操作合成資料。

| 退修項目 | 修改位置 | 舊版結果 | 新版結果與回歸 |
| --- | --- | --- | --- |
| 1 已結清的付款列為未知 | `sources.py` 的 `COLLECTED`、`_payment`、`effects` | 全額退款與爭議付款都列為 `unknown` | 不列入清單，可結案。R `a_payment_refunded_in_full…`、`a_disputed_payment…`、`a_payment_disputed_during…` |
| 2 回呼確認的交付記為 0 次 | `sources.py` 的 `effects`、`service.py` 的 `_resolve` | 0 次仍回 200 結案 | 記為 1 次。成功但不是 1 次時回 409 `RECOVERY_EFFECT_UNCONFIRMED`。R `a_delivery_confirmed_only…` |
| 3 後續回執使結案消失 | `sources.py` 的 `result_revision`、`service.py` 的 `_closed`、`Resolution.tsx` | 送達、已讀或退款後 `closure` 變成 `null` | 保留結案。結果改變時重開，原根因與結案人仍可見。R `progress_keeps…`、`another_result_reopens…`、`a_closed_payment_keeps…`，N `delivery progress keeps…` |
| 4 演練核定後變更即卡死 | `drill.py` 的 `_change`、`_accepts`、`RecoveryDrillWorkbench.tsx` | 三個角色都沒有可用操作 | 申請人可重新送核，核定人可退回，原核定紀錄保留，畫面顯示變更的是批次或目標。Q `an_approved_drill_whose_plan_changed…`（4 例）、`a_plan_that_changes…`，N `an approved drill whose targets changed…` |

付款狀態的對應如下，`domain_state` 一律保留 M14 原值：

| M14 狀態 | 恢復狀態 | 說明 |
| --- | --- | --- |
| `paid`、`refund_pending`、`refunded`、`disputed` | `succeeded` | 款項曾成立。退款與爭議由 M14 接續處理，結案後才發生時不重開本案 |
| `failed` | `failed` | 無 |
| `pending`、`authorized` | 逾期前 `waiting`，逾期後 `unknown` | 已授權但逾期未請款，也不能推定結果 |

成立次數的計法：

- 付款：同一張發票有兩筆成立時不可結案，其中一筆全額退款後才可結案。本筆自己退款後仍算成立 1 次。
- 交付：同一則訊息重複查詢只算 1 次。舊版會算成 2 次而擋下結案，本次一併修正。R `looking_up_an_accepted…`。

保留的行為有逾期付款 `unknown`、重複結果不可結案、失敗且 0 次可結案，以及原結果改變後舊方案失效，都由 R 原有案例驗證。

契約有兩處新增：`RecoveryClosure.current` 與 `RecoveryDrill.plan_change`。演練退回原因多一項 `plan_changed`，只在批次或目標確實變更時接受。

## 候選 9ec3b81b 的 CI 失敗

run 51851359675 的 `ux5-uat`（job 160304742486）有 1 例失敗、1181 例通過。兩項修正都只動 `tests/modules/recovery/` 的測試設施，沒有改產品碼或斷言，也沒有改 `tests/e2e/ux5_uat/` 與 CI 設定。

| 項目 | 原因 | 修正 | 修正前 | 修正後 |
| --- | --- | --- | --- | --- |
| 1 CI 失敗：`test_ci_integration.py` 的 `test_database_job_pins_pg16…` | R 從含 PostgreSQL 案例的 `test_ux5_ops_subflow_behavior.py` 匯入 `Refund`，因此被當成未登錄的儲存測試。R 本身只用記憶體平台 | `Refund` 移到 [ux5_refund_case.py](ux5_refund_case.py)，內容不變 | `unregistered=['tests/modules/recovery/test_ux5_resolution.py']`。基準 `8bc15462` 通過 | 通過。試併 `origin/dev@998b0ce5` 後也通過 |
| 2 本機全套發現的不穩定案例 | 逾時的交付兩秒後可自動重試。機器忙碌時，人工核對為拒絕後 worker 會接著重送，案例便讀到已接受的結果。明確拒絕後可再送是 M09 的既有設計 | `test_ux5_remaining_gap_fix.py` 的 `delivery` 先把重試延後一小時 | M09 時鐘固定快 5 秒時，8 例中 4 例失敗 | 同樣條件 8 例通過 |

沒有把 R 加進 CI 的 PostgreSQL 清單，因為它沒有儲存案例，加入只會讓清單失準。R 仍由 `contracts-and-documentation` 執行。

## 差異表：S21.2 與 S21.3

| 畫面項目 | 現況 | 說明 |
| --- | --- | --- |
| S21.2 九個欄位 | 已符合 7、部分 2 | 「服務水準」只有條款是否符合，數值待合約來源。「影響物件」只列關聯業務物件，不彙整受影響客戶數 |
| S21.2 查原事件、送核、執行演練 | 已符合 | 各動作分開，條件不符時不提供按鈕 |
| S21.2 驗證結果並結案 | 已符合 | 保留根因、後續工作、起訖時間與成立次數 |
| S21.2 專屬狀態四項 | 已符合 | 外部未知、provider 不可用、供應商待核定／退出、演練失敗 |
| S21.3 八個欄位 | 已符合 7、部分 1 | 「適用期限」只顯示來源提供的期限，個資請求的期限尚無核定政策 |
| S21.3 立即圍堵 | 部分 | 記錄已查驗的圍堵證明，不直接停用帳號或系統，且須先記錄影響評估 |
| S21.3 補驗證、送核、查結果 | 已符合 | 無 |
| S21.3 專屬狀態四項 | 已符合 | 範圍未明、身分未驗、保存義務衝突、通知未知與回覆退回 |
| 共用狀態 | 已符合 | 載入、空清單、失敗、欄位錯誤、權限、版本衝突、處理中、未知、退回與恢復都有對應。清單讀不到時顯示錯誤，不顯示空清單 |

## 歷史缺口與重現（接回前）

| 缺口 | 現況與需要的條件 |
| --- | --- |
| **G18** 由較早備份還原後，已送出的交付會再送一次 | **未完成，待 Supervisor 安排**。重現結果是查詢 0 次、送出 2 次，兩次使用同一冪等鍵。未修前，實際還原不能視為安全 |
| **G17** 財務資料的持久化備份與還原 | **未完成**。M14 持久化由 UX5-LEDGER 的 `778e4c39` 承接，尚未合併進 `dev`。合併後補驗還原與出款不重複 |
| **G3 其餘** 發布與 LegendFlow 同步的結果未知 | **未完成，待 Supervisor 安排**。恢復清單對兩者都回 422 `RECOVERY_KIND_INVALID` |
| **G9** 保存期滿後再處理保留資料 | **未完成**，待 OPS-02 核定保存期限 |
| 演練紀錄持久化 | 需新增編號 migration，內容見[登錄紀錄](../../../database/proposals/ux-v5/ops/governance-registration.md) |

### G18 與 G3 的最小重現

程式是 [probe_ux5_open_gaps.py](probe_ux5_open_gaps.py)，不會被測試套件自動收集。在 `2c799dd3` 的結果是 3 例失敗、1 例通過。失敗的 3 例就是缺口，修好後應轉為通過。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/recovery/probe_ux5_open_gaps.py
```

| 缺口 | 需要修改的檔案 |
| --- | --- |
| G18 | `apps/api/src/modules/legendflow_delivery/service.py` 的 `process_job`。它只在訊息為 `unknown` 或留有 `provider_pending` 時先查通路，還原後的訊息是 `queued`，因此直接送出。還原後需先標記待核對，再由 worker 查原結果 |
| G3 發布 | M08 的 outbox 已保存 `publisher_unknown`（`workers/tasks/publication/tasks.py` 的 `_fail`），也能查詢，缺的是讀取介面。需改 `apps/api/src/modules/publication/service.py`，再接到 `recovery/sources.py` 與 `api/build_contracts.py` 的 `RECOVERY_KIND` |
| G3 同步 | 資料更正請求已保存 `legendflow_correction_unknown`，重試時只查不重送（`workers/tasks/customer_identity_application/tasks.py`）。需在 `apps/api/src/modules/customer_identity_application/service.py` 提供讀取介面，再接到同兩處 |

`publication` 與 `legendflow_sync` 是示意名稱，正式列舉值與可讀職務由契約負責人決定。

另外待核定：權限矩陣、OPS-01 復原目標、適用通報期限。目前的職務對應只用於合成環境，定義在 [synthetic.py](../../../apps/api/src/modules/recovery/synthetic.py)。付款沒有查詢供應商的介面，查詢一律回「無法查詢」，由驗證過的回呼決定結果。非合成環境的四個治理工作台維持關閉。

## 驗收項目

| 驗收 | 證據 | 狀態 |
| --- | --- | --- |
| 差異表 | 本文 | 已附 |
| 子流程逐步走通、例外可操作 | R、Q、N | 合成環境通過，缺口如上 |
| 畫面欄位、條件與操作 | N，內建 App 接正式 API | JSDOM 通過，真實瀏覽器未驗 |
| 未核定政策標 TBD | Q `an_approved_target…`、演練頁文字 | 通過 |
| 結果以測試證明 | 每個成功命令恰好一版、一筆稽核、一則事件，外部動作次數不變 | 通過 |
| 1440×900 瀏覽器 | 本 VM 不得啟動瀏覽器測試 | **未驗**，由 Windows 驗收環境補跑 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 合併後填寫 | 未到 |

## 執行結果

實測的產品碼版本是 `2c799dd3`，以 `ff8b7d13` 為基礎。`origin/dev` 之後的更新和本卡沒有衝突，因此沒有再併入。

| 本機檢查 | 通過 | 失敗 | 略過 |
| --- | --- | --- | --- |
| recovery Python 全套 | 811 | 0 | 19 |
| recovery Node 全套 | 150 | 0 | 0 |
| 受影響 qa，共 16 檔 | 265 | 0 | 0 |
| 客戶資料 Node | 17 | 0 | 0 |
| 退修的 Python 新案例，用舊版 `ff8b7d13` 產品碼 | 1 | 13 | 0 |
| 退修的 Node 新案例，用舊版 `ff8b7d13` 產品碼 | 0 | 2 | 0 |

- 舊版通過的 1 例是 `two_collections_on_one_invoice…`，用來確認重複收款仍會擋下結案，新舊版都應通過。
- 舊版失敗的 13 例中，`a_plan_that_changes…` 是因為舊版沒有 `plan_change` 欄位。舊版在核定前變更時本來就能退回，只是不說明原因。
- 兩個 Python 全套在 `2c799dd3` 提交前開始執行。其間只調整了兩個測試的斷言順序（R `a_closed_payment_keeps…`、Q `an_approved_drill_whose_plan_changed…`），產品碼沒有改變，兩者已在 `2c799dd3` 重跑通過。
- 契約重建後沒有差異，契約、文件檢查與後台建置都通過。
- 全套費時：recovery Python 約 41 分鐘，qa 約 48 分鐘。執行時限請設在一小時以上。
- `2c799dd3` 之後沒有再改產品碼。測試設施改到 `861e48fd`，其後只改本文。上表是 `2c799dd3` 的結果，最終候選的完整 SHA、重跑結果與同版 hosted CI 記在任務交接，避免補記結果時改變候選。

先啟用已安裝 `requirements-dev.txt` 的虛擬環境，DOM 測試也會呼叫其中的 `python3`。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
python3 api/build_contracts.py && git diff --exit-code -- api events mocks
python3 scripts/validate_contracts.py && python3 scripts/validate_docs.py
npm run build --prefix apps/admin
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/recovery
python3 -m pytest -q -rs -p no:cacheprovider \
  qa/test_ux_v4_{recovery,decision,matching,shell,profile}.py \
  qa/test_ux_v5_{ops,decision,matching,foundation,workbench_assignment,profile}.py \
  qa/test_{catalog_counts,ui_registry,module_integration,synthetic_identities,synthetic_world}.py
node --test --test-concurrency=2 apps/admin/tests/recovery-return-focus.mjs tests/modules/recovery/ux5-*.test.mjs
node --test apps/admin/tests/profile-review.test.mjs
```

本 VM 略過的 19 例都是 hosted 限定的 PostgreSQL 案例，由 CI 的 `contracts-and-documentation` 執行。

## 2026-12-26 退修追加驗證

前文「仍缺」與差異表保留原輪判定。Claude 複審來源為候選
`7b59c783a110a226755a855e3f3016e80cbd609f` 合併後的
`a09d2b272a502c25292be47d94101ee0f60a0622`，原件在
`.artifacts/ux5-ops-acceptance-a09d2b27-r2/acceptance-record.md`。
本輪基準為 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`，含交付 #608。
以下是工作分支驗證，未鎖定新候選。

| 項目 | 依據與修正 | 舊版 → 本輪 | 驗證及限制 |
| --- | --- | --- | --- |
| G3 發布與同步 | recovery/sources.py 的 RecoverySources.read、lookup 讀 M08 outbox 與 M01 更正原案，service.py 重讀版本。RecoveryWorkbench 增加兩個篩選項 | 舊 GET 422。新 GET 可查，未套契約時 POST 仍為 500 EVENT_SCHEMA_VALIDATION_FAILED。套提案後兩類可查原、拒絕越權與舊版、同鍵不重發 | 下列隔離驗證。待 steward 同步 RECOVERY_KIND、api/openapi.yaml、events/schemas/operations.recovery_recorded.v1.schema.json。只擴增 enum，fixtures 不變。角色 TBD，發布查詢無綁定時顯示不可用 |
| G9 | SyntheticGovernance._expired_contract 保留原回覆與版本，另案試算 | 原本期滿無後續案。注入合成期限後僅出現一案，原案不變 | 下列 expired_contract。OPS-02 保存期限未核定，預設不啟用，無正式刪除 |
| G18 | M09 process_job 與送件日誌由交付模組修正 | 舊查 0 送 2，基準含 #608，合成還原查 1 送 1 | 下列 g18_。非正式環境還原或外部通路驗收 |
| G17 與演練紀錄 | [持久化提案](../../../database/proposals/ux-v5/ops/drill-persistence.md) | 無新增 migration | 財務還原與不重複出款待驗，演練表待 steward 編號 |
| S21.2、S21.3 | [操作案例](../../../apps/admin/tests/ux5/UX5-OPS/journeys.mjs)與 [Windows 說明](../../../tools/ux5-ops-windows/README.md) | 原本僅退款唯讀，現有七組操作腳本 | cf1a4e4fbfbc78941a4d1deaeaf2e1c4ea4652f8 的說明內兩條離線命令，Node 1、Python 7 通過，退出 0。尚無 Edge 截圖 |
| operational_acceptance_sha、ux_v5_acceptance_report | 交由合併後同 SHA 收證 | 兩項均未填 | 尚缺新候選獨審、CI、合併、PG 零略過及 Windows 操作收據。不採用 run 51817092808 |

在隔離匯出副本執行下列命令。兩次生成結果一致，契約驗證 281 operations、529 schemas、74 events，pytest 7 通過、23 未選，退出 0。這份結果包含提案，不能視為工作分支直接通過。

```bash
set -euo pipefail
copy=$(mktemp -d)
git archive e8a914e2f86306a35c74bf1a70b72b3846784648 | tar -x -C "$copy"
cd "$copy"
git apply database/proposals/ux-v5/ops/recovery-kind.patch
python3 api/build_contracts.py
find api events mocks -type f -print0 | sort -z | xargs -0 sha256sum > generated.sha
python3 api/build_contracts.py
sha256sum -c --quiet generated.sha
python3 scripts/validate_contracts.py
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/recovery/{test_unknown_originals,probe_ux5_open_gaps}.py qa/test_ux_v5_ops.py -k 'expired_contract or unknown_original or g3_ or g18_'
```

工作分支未套提案的對照回歸從 `af49ba1a2ecf83dc12710d1d58dc42ffa778b081`
啟動，執行期間只新增 Windows 收證工具、瀏覽器案例與本文。
`PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v5_ops.py qa/test_ux_v4_recovery.py tests/modules/recovery`
退出 1，1784.57 秒，851 通過、19 略過、2 失敗、2 警告。
兩例均為 test_unknown_original 的 publication 與 legendflow_sync，
失敗在 POST 的 operations.recovery_recorded 事件 payload/kind 驗證。
交接後需在含正式契約產物的新 SHA 重跑。上述 7 例不能取代整體回歸。

### G3 查詢期間版本競爭（2026-12-26）

接續 `1743be10b8f5ad7f38a21f52023129e6b649f990`，基底仍為 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`。
本次測試版本 `75c69dc1d544a5ab1c8325b1e369fb382d4987d7`。僅擴充
`tests/modules/recovery/test_unknown_originals.py`，未改產品碼或 migration。

| 觸發情境 | 正式路徑及結果 | 命令與限制 |
| --- | --- | --- |
| 查原請求已送出，回執尚未返回時原筆更新 | 新增 test_unknown_original_changes_during_lookup。假查詢端在回傳成立前經 repository.atomic 增加 M08 outbox.attempt_count 或 M01 correction_requests.version。RecoveryWorkbench._handle_command 重讀後回 412 RECOVERY_SOURCE_CHANGED。GET 版本加一、無回執或時間線，舊版本重試未再查詢。越權 403，送件 0 次 | 前輪只測前次操作後沿用舊版。分支執行下列命令加 `-k changes_during_lookup`，2 過、2 未選、退出 0 |
| 原筆未變，查原應可記錄未知或成立 | 分支兩類仍於首筆合法 POST 回 500，operations.recovery_recorded 的 payload/kind 不接受新增類別 | 下列命令 2 過、2 失敗、1 警告、退出 1。未交審 |
| 同版隔離套用契約提案 | 上節匯出步驟將 git archive 的版本改為本次測試版本，兩次生成一致，validate_contracts 通過 281 操作、529 schemas、74 events。G3、G18 與 G9 合計 9 過、23 未選、1 警告、退出 0 | 仍待共用契約唯一寫入交接。核對 #617、#613、#609 等 PR 的 generator 均未含新兩類。未改其分支 |
| Windows 離線防線與兩項驗收 | tools/ux5-ops-windows/README.md 兩條離線命令 Node 1 過、Python 7 過，均退出 0 | 未執行 Edge、PG 或外部整合。G17、演練持久化、OPS-02 與兩項 required_acceptance 限制同上 |

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/recovery/test_unknown_originals.py
```

## 2026-12-27 整合驗證

從 `bc5864775d31b2204734fa6bf515e1c309d45c33` 正常合併 `origin/dev@8da16ff86ff1bacd72d298b10f28f764b8e021fe`。
下列 A 為 `35a4e2f3fd0408e9763f45221c34b1a0fe3ca4a0`，B 為 `ac3298ba55b7052e02f4280616c0531cb17a8f65`。A 至 B 只調整測試與取證工具。
命令從倉庫根目錄執行，P 代表 `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short`。僅用合成身分、隔離資料及 fake providers。

| 退修與依據 | 變更與可重現結果 | 邊界 |
| --- | --- | --- |
| G3，#620 e72cfeef | `api/build_contracts.py` 已把 RECOVERY_KIND 六類接到事件及 OpenAPI。A 執行 `python3 scripts/validate_contracts.py`，退出 0，306 操作、596 schemas、75 事件。A 執行 `P tests/modules/recovery/{test_unknown_originals,probe_ux5_open_gaps}.py qa/test_ux_v5_ops.py -k 'expired_contract or unknown_original or g3_ or g18_'`，9 過、23 未選、退出 0。先前兩個 500 已消除，403、查原期間 412、同鍵重讀與未發送均有斷言 | 未套歷史 patch。M08 未綁查詢端時維持未知，M01 只讀更正回執。角色仍待核 |
| G9，OPS-02 | A 上述到期案例以 SyntheticGovernance._expired_contract 產生唯一後續案。提前一秒無新案，期限到達只試算原版本，完成後舊回覆不變 | 未設定期限不啟用。未核定保存期限、通報及實際銷毀 |
| G18，#635 e57fda92 | `d927a6d55fb069a01492d39b129c3f86b8b35e75` 上 `P tests/modules/recovery/probe_ux5_open_gaps.py -k g18_` 四例在首次送出即未知，退出 1。動態匯入 m09 漏了 isolated_journal，重用鍵會讀到前一個 fake 的日誌。接回原 fixture 後以 5b74fd1502d7c221f6eb02650a322b2a50eb1c98 的內容重跑，4 過、3 未選、退出 0 | 首送查 0 送 1，還原後查 1 送 0。未知、錯鍵或錯參照時不採信，關掉只查模式後再查 1 次仍未重送。比對 message id、鍵及參照 |
| G18，PG16.2 | B 執行 `P tests/modules/recovery/test_ux5_ops_subflow_behavior.py -k test_g_e02`，2 過、38 未選、退出 0。每例的兩個庫共用專屬日誌。已接受者還原前後查 0／0，逾時者查 1／1，均送 1／0，復原副本保留原參照，來源未變 | M09 測試資料缺上游，pg_restore 只允許 copied() 列出的四個外鍵錯誤。不可據此宣稱全庫還原 |
| S21.2、S21.3 | A 的 `node --test tools/ux5-ops-windows/test_ops.mjs` 1 過。新增主機端查原計數與參照驗證後 `python3 -B tools/ux5-ops-windows/test_receipt.py` 8 過，均退出 0。缺證、查錯次數、重送或錯參照均拒絕 | [Windows 入口](../../../tools/ux5-ops-windows/README.md)尚未執行。七組操作仍需核對實際畫面及收據 |
| UC-21-C 六類、退修 ff8b7d13 第 1 至 3 項及 #635 | A 跑 `P qa/test_ux_v4_recovery.py tests/modules/recovery/test_ux5_resolution.py tests/modules/legendflow_delivery/test_ux5_{journal_loss,restore_delivery}.py`，104 過、退出 0。含授權撤回、重複回執、失去日誌及 202 後繼續查原 | 不以 202 或同鍵代替送件次數。未測真實端點 |
| S21.2 與 S21.3、退修第 4 項 | 起初缺 dist，7 檔未載入。A 執行 `(cd apps/admin && npm run build) && node --test tests/modules/recovery/*.test.mjs` 建置成功，124 過、1 敗。UI-34 仍只預期四類。010117b88826666963d489e34332732b38fdee40 更新六類斷言並逐一從個資頁返回交付、發布、同步，重跑 Node 127 過、退出 0 | 真正 App 的 DOM 與合成 TestClient。核定後計畫變更、退回、重驗、權限及焦點均保留。無 Windows 截圖 |
| #626 37545443，UC-21-G | A 啟動 `P tests/modules/recovery/test_ux5_ops_subflow_behavior.py -k 'not test_c_ and not test_d_ and not test_e_ and not test_f_'`，26 過、2 敗、12 未選、退出 1。交付 accepted 回 unknown，另有 _spawn 等待中斷子程序逾時。執行中測試檔已更新，以後述固定版本整檔重跑為準。B 交付兩例結果見上，B 另以相反選取式執行 C 至 F，12 過。010117b8 單跑 `-k cross_process_interruption` 1 過，未改 120 秒上限 | PG 16.2、0010 後套用 [up](../../../database/proposals/ux-v5/ops/drill-persistence.up.sql) 及 [down](../../../database/proposals/ux-v5/ops/drill-persistence.down.sql)。正式編號由 DB steward 管理，本卡無核心 migration 寫入權 |

### 最終程式與測試版 8325b90d3e1fbddb0245b8904b1caa04b1429ca4

下列命令退出碼均為 0。每組 pytest 有一項 Starlette TestClient 相依套件棄用警告。其後提交只更新本文。

| 命令 | 通過 | 失敗 | 略過 | 驗證內容 |
| --- | ---: | ---: | ---: | --- |
| `P tests/modules/recovery/test_ux5_ops_subflow_behavior.py --durations=5` | 40 | 0 | 0 | 872.07 秒。UC-21-C 至 G 正常及例外。PG 160002、升降級、既有資料、RLS 缺子句拒絕、競爭、認領中斷、四表交易、不同 PID 重啟讀回同報告且沒有重跑。原中斷案 49.12 秒，重啟重播案 114.85 秒 |
| `P qa/test_ux_v5_ops.py tests/modules/recovery/test_unknown_originals.py tests/modules/recovery/probe_ux5_open_gaps.py` | 35 | 0 | 0 | 531.36 秒。原 500、舊版 412、403、查原、G9、G18、D 至 G 官方路由及合成資料 |
| `P tests/modules/recovery/test_ops_windows_fixture.py` | 1 | 0 | 0 | 114.22 秒。以 TestClient 取代網路監聽，使用 Windows 取證相同的合成資料與查原鉤子。異人結案成立一次，查 1 送 0，原參照相符 |
| `env -u LONGHAO_EDGE_EVIDENCE node --test apps/admin/tests/recovery-{return-focus,time}.mjs` | 26 | 0 | 1 | 焦點與臺北時間。略過 Windows Edge 兩頁 52 筆回執截圖 |

### 待合併版取證

- **G17 未通過驗收**。演練只覆蓋合成投影及 fake provider 計數，UX5-LEDGER 仍須交付正式付款持久化還原與不重複出款證據。G18 限上列隔離測試。
- **operational_acceptance_sha 未填**。需 Claude 獨審、同候選完整 CI、合併，再依同一合併 SHA 收集 PG16、跨程序、核對金額與外部作用次數及 Windows Edge 實機證據。不得使用 run 51817092808。
- **ux_v5_acceptance_report 未填**。本文是候選差異表及本地檢查紀錄。合併後須附 workflow run、job、收據與截圖原件，分列通過、失敗、略過和尚缺項。合成結果不可替代外部驗收。
- 權限矩陣、緊急處置、服務水準、備援目標、通報與保存政策仍待核定。未修改外部專案，未執行正式整合或生產資料還原。


## 2026-12-27　PR #644 第二次核對 G3

Claude 退修的是 `1f7d8be1491803733daf60a5aca731a0cf02d969`。合併基底為 `8da16ff86ff1bacd72d298b10f28f764b8e021fe`。
`5749f67a4154885013ca96b9fc39e09d369255fb` 僅加 worker 回歸案例。後端測試版為 `17352f339a0622e0a3779a0b802554f3b7cc24be`，畫面與完整程式版為 `8401f01311ecb7a59a23e2da37d039f1334c440a`。交審版只再更新本表，完整 SHA 見 PR 與 handoff。

| 退修項目 | 原始碼與邊界 | 舊版 → 新版 | 證據與限制 |
| --- | --- | --- | --- |
| 1 發布、撤回、更正 | M08 OutboxPublisher._deliver、_fail → RecoverySources._integration_rows → view.ts originalLabel | 原先只列 created 未知，改為三類從 retry 到 dead_letter 皆可辨識 | test_publication_worker 與下列 DOM 操作。domain_state 由事件名及狀態碼組成，維持原字串契約 |
| 2 首次逾時 | 同一路徑及 M01 LegendFlowCorrectionWorker。只接受指定未知、逾時及未確認回執代碼 | 原先漏掉 local_bus_timeout 和首次 legendflow_correction_timeout。新版首次即列，publisher_not_accepted 一直排除 | test_publication_worker、test_worker_recovery。使用正式 worker 與合成外端，無真實發布或同步 |
| 3a 調查、交接後上游恢復 | 原 test_unknown_originals 斷言 404。現由 RecoveryWorkbench._original、_resolutions 和 RecoverySources.effects 核對歷程、處理人及原模組結果 | 有歷程可重讀，無調查紀錄的正常成功案不列。發布以 published 原事件計次，同步須 completed 工作、sent 原案與有效參照。結案再讀並要求一次成立 | test_worker_recovery 驗證舊版本 412、自己結案 409、另一人 200。test_unknown_originals 保留 403、競爭 412、同鍵一次查詢、恢復操作送件 0 次。只計本地原件，不證明外端去重 |
| 3a 畫面及職務 | RecoveryWorkbench.tsx、Resolution.tsx、synthetic_identities.py | 已交接改提示追蹤原模組，恢復後提示異人核對。增加同職務第二位合成人員 | OPS-02 結案職務 TBD。沿用 compliance_reviewer 與 delivery_operator 範圍，排除所有查原與交接人 |
| 3b 查到成立但上游未恢復 | M08 dead_letter、M01 manual_recovery 缺補寫已確認回執的模組命令 | 仍維持未知，無方案、不可結案。請 Supervisor 安排兩模組處理 | 本卡沒有原業務寫入權，未改 M08、M01 或外部專案 |
| #620 已套用 | 移除 database/proposals/ux-v5/ops/recovery-kind.patch | 既有六類 enum 與事件不變 | 刪除前 git apply --reverse --check 退出 0。本輪無資料表變更，演練 migration 仍待 steward |

從倉庫根目錄執行下列命令。首行 probe 是 reviewer 暫存檔，SHA256 為 `6b65b03f07c73be61f9a2aeb88bf188fc590015e9ebf4c0b6d7f25431e093b1e`。可攜回歸見第二行起的倉庫測試。

```bash
PYTHONPATH=.:apps/api/src:workers python3 -m pytest -q -p no:cacheprovider --rootdir=. /tmp/ux5ops-probe/test_probe.py
PYTHONPATH=.:apps/api/src:workers python3 -m pytest -q tests/modules/recovery/{test_recovery_workers,test_unknown_originals}.py -x
PYTHONPATH=.:apps/api/src:workers python3 -m pytest -q tests/modules/recovery/{probe_ux5_open_gaps,test_ops_windows_fixture}.py qa/test_ux_v5_ops.py -k 'expired_contract or g3_ or g18_ or ops_windows'
PYTHONPATH=.:apps/api/src:workers python3 -m pytest -q qa/test_synthetic_identities.py -k 'exact_marker or separation_pairs or maker_and_checker or original_markers'
npm --prefix apps/admin run build
node --test --test-name-pattern='distinguishes publication' tests/modules/recovery/ux5-governance-queues.test.mjs
python3 scripts/validate_contracts.py
```

- 舊版跑 reviewer probe 2 過、6 敗，退出 1。上述純測試版只跑 test_recovery_workers.py，1 過、4 敗，退出 1。漏列與無法區別事件種類均已重現。
- 後端版跑 probe 8 過、兩個原筆測試檔共 9 過、G3／G18／G9 與 Windows 合成 API 9 過（23 未選）。程式版合成身分 12 過（11 未選）。各命令退出 0、無失敗或略過，均有 Starlette TestClient 棄用警告。
- 程式版後台建置退出 0，有 chunk 大小警告。1440×900 繁中 jsdom 搭 TestClient 1 過、0 敗、0 略過，退出 0。三類並列後操作撤回，查原、交接、上游恢復、異人結案共三筆 POST，另兩筆無調查記錄的成功案消失。契約檢查退出 0，306 操作、596 schemas、75 事件。
- operational_acceptance_sha 與 ux_v5_acceptance_report 均未填。VM 不啟動瀏覽器伺服器或 Compose，本輪未重跑 Edge 七組、PG、全套 DOM 或完整 CI。G17 待 UX5-LEDGER，政策與演練 migration 限制沿用上節。

### PR #644 退修 16e706e2，UC-21-C 步驟 1、2、4

Claude 審查來源為本卡 3a 續修及 probe2。舊候選 `16e706e2beb88da4b3cb800bacfaa89f5a7d55ff`，本輪程式與測試版 `97322a07e193d2614078a3e10ef770c3e1062be6`。最後一筆只更新本證據，候選完整 SHA 見同一張卡 handoff。與 dev `432dddcad0b3a369e2374fd427ff7284d66e6311` 的共同基底為 `8da16ff86ff1bacd72d298b10f28f764b8e021fe`。

| 觸發情境 | 正式呼叫與修正邊界 | 舊版 → 修正版 | 驗證與限制 |
|---|---|---|---|
| M01 更正通過、申請撤回 | M01 HTTP → LegendFlowCorrectionWorker → 異人結案 → CustomerIdentityApplicationService 的 _resolve_corrections。recovery/sources.py 的 _integration_rows 從 sent 版本扣除一次更正結束的版本增量，原筆 revision 保留 request.version | sent 3 → 4 時結案失效 → 兩種情況結案均保留、無 close | A 前兩例、B 的 test_correction_investigation。沿用原通知結果，不寫 M01 |
| M08 撤回逾時後再遭拒收 | OutboxPublisher.run_once → _integration_rows → recovery/service.py 的 list、_original 共用 _history_only | 詳情 404 → 原查詢、交接仍在，清單與詳情 unknown，異人結案 409 | A、B 的 test_publication_investigation。B 的 test_publication_worker 另驗三種未調查拒收至 dead_letter 都不列且詳情 404 |
| M08、M01 重試取走後中斷 | 兩個正式 worker 的 _lease，僅保留已有調查的案件。依原租戶、角色、物件及 timeline 判斷 | 兩種清單漏列 → 清單、詳情留存，仍未知且不可結案 | B 的 leased 兩例。僅模擬外部供應者，沒有對外送件 |
| 3b、operational_acceptance_sha、ux_v5_acceptance_report | M01、M08 缺已確認回執補寫命令，仍請 Supervisor 協調 | 3b 未解，兩鍵未填 | 步驟 3、4 維持部分。G17 待 UX5-LEDGER，演練 migration 待 steward，政策及結案職務待核。VM 未跑 PG、Edge 七組、完整 CI 或真實端點，未變更畫面、契約或資料表 |

在倉庫根目錄使用 Python 3.12。A 為審查者暫存檔，SHA256 `de934de8ffa598ec15edec5e35dd99918103cef7bee089978363c6d3678180cb`。B 為可攜回歸。

```bash
export PYTHONPATH=.:apps/api/src:workers
python3 -m pytest -q -p no:cacheprovider --rootdir=. /tmp/ux5ops-probe2/test_probe2.py --tb=short
python3 -m pytest -q -p no:cacheprovider --rootdir=. tests/modules/recovery/{test_recovery_workers,test_unknown_originals}.py --tb=short
python3 scripts/validate_contracts.py
git diff --check 16e706e2 HEAD
git merge-tree --write-tree HEAD 432dddcad0b3a369e2374fd427ff7284d66e6311
```

- A 舊候選 4 敗，退出 1。程式版 4 過，退出 0。
- B 只選 test_recovery_workers.py，純測試版 f9ebdb94 加 `-k 'investigation and leased'` 兩例清單都缺原筆，退出 1。e0e63571 加 `-k 'correction_investigation and not leased'` 兩例通過，退出 0。
- 程式版 B 共 14 過、0 敗、0 略過，退出 0，含舊版本 412、職務隔離與異人結案。A、B 均有 Starlette TestClient 棄用警告。契約檢查 306 操作、596 schemas、75 事件，退出 0。空白檢查及試併均退出 0。

## 2026-12-27　UC-21-C 步驟 2 查原與步驟 4 防誤結案

本輪退修來自收件 `61628faa30d14336a5fa095464e2b510`，原候選 `6bc12abd310001f98d2b6986190f0f1a6a1d885c`（#644 合併 `5be3f5a444ff74f5df0a9fc0d9a275f8443db629`）。原審查重現異租戶、版本、本文仍查得成功，worker 二送且異人可結案。

本輪基底 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` 已含 #655（`33f6414aef08e5eddf109443161a2f0ce262981f`）。同步後檔案樹與基底一致。沿用該版 M08 的 `EventLookupResult`、`receipt_matches` 及完整遲到回執 fixture（含 S21.2）。純測試版 `e20a28d171cc8052fda7a1f5f23f72243791f95c`，程式版 `e212bbab700abe7ba32ebf5bbea0f035a2875e76`，交審版僅再更新本表，完整 SHA 見 PR 與 handoff。

| 項目 | 依據與變更 | 驗證範圍與限制 |
| --- | --- | --- |
| C-2、E01 同 ID 不同信封 | `sources.py` 的 `_publication_lookup` 以 M08 的 `OutboxEvent.envelope()` 為準。供應商回執及本地副本均須與完整信封相符。 | A 覆蓋無信封、空物件、租戶、事件 ID／類型、聚合類型／ID／版本、序號、payload 及其摘要。錯配保持 unknown、無 provider_ref、零發布。保留正例、403、同鍵單查。 |
| C-2、E02 查詢間來源變更 | `Original.envelope_digest` 保留原信封摘要。`_publication_lookup` 在 adapter I/O 前後重讀同租戶原件，以 `_integration_rows` 比較原投影，包含重試版本與信封摘要。 | B 在正式 API 讀取目標後、查原前修改 M08 合成資料。舊版租戶變更 404、重試版次變更仍查 provider、聚合版本及本文變更回 200。新版應先回 412 RECOVERY_SOURCE_CHANGED，零查詢、零發布。 |
| C-4 異人結案 | `test_recovery_workers.py` 使用正式 OutboxPublisher、合成 LocalEventBus、查原及交接 API。 | D 正例完整遲到回執全程只發布一次，異人結案 effects=1。四種錯配須只發布一次，轉 dead_letter，異人結案 409。E 驗 S21.2 合成畫面。 |
| 3b、G17 | M08 dead_letter 與 M01 manual_recovery 補寫回執仍待模組命令。G17 持久還原不重複出款待 UX5-LEDGER。 | C-3、C-4 仍為部分。未修改他模組、API、事件、畫面或 migration。 |
| operational_acceptance_sha | 未登錄 | 尚缺同合併 SHA 的 PG16 零略過與 Windows Edge 1440×900 七組截圖收據。 |
| ux_v5_acceptance_report | 未登錄 | 尚缺上述實機證據、演練正式 migration、政策核定及跨模組缺項。合成端點無外部驗收效力。 |

Python 3.12.3、Node 22.23.5。從倉庫根目錄執行，A 使用獨立匯出副本，B 在純測試版執行，C 至 E 在程式版執行。

```bash
export PYTHONPATH=.:apps/api/src:workers
old=$(mktemp -d)
git archive 6bc12abd | tar -x -C "$old"
cp tests/modules/recovery/test_unknown_originals.py "$old/tests/modules/recovery/"
(cd "$old" && python3 -m pytest -q tests/modules/recovery/test_unknown_originals.py -k accepted_without_matching --tb=short)
python3 -m pytest -q tests/modules/recovery/test_unknown_originals.py -k source_changed_before --tb=short
python3 -m pytest -q tests/modules/recovery/test_unknown_originals.py --tb=short
python3 -m pytest -q tests/modules/recovery/test_recovery_workers.py --tb=short
npm --prefix apps/admin run build
node --test --test-name-pattern='distinguishes publication' tests/modules/recovery/ux5-governance-queues.test.mjs
python3 scripts/validate_contracts.py
git diff --check b922c77e HEAD
```

- A 退出 1，11 敗，8 未選。全部實得 succeeded，預期 unknown。B 退出 1，4 敗，15 未選。
- C 19 過、D 21 過，均退出 0，零失敗、零略過，含 A、B 全部反例及 worker 全程驗證。Starlette TestClient 有棄用警告。
- E 建置退出 0（有大於 500 kB 的產物警告），JSDOM 指定案例 1 過、0 略過，退出 0。未啟動伺服器。
- 契約檢查退出 0，321 操作、634 schemas、76 事件。空白檢查退出 0。此基底 ci.yml 無 quick-checks，依 candidate-lifecycle 以本地驗證交審，完整 CI 另計。

## 2026-12-27　PR #670 完整 CI 的 analytics 阻擋

基底 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，已審候選 `76819a7394b437809f865db8d78c24b043487858`。[完整 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52121822914/job/161168229788) 六個 job 中五個成功。contracts-and-documentation 的 recovery 910 過，analytics 379 過、13 xfail、1 敗。候選與基底的差異僅在 recovery 的四個檔案。

| 觸發 | 正式路徑與結果 | 修正邊界 |
| --- | --- | --- |
| analytics 歷史聯絡快照 | `test_ux5_remaining_product_gaps.py:1396,1404` 透過 Seeder POST source-case，進入 #619 的 `apps/api/src/modules/crm/ux_sources.py::_record_contact`。原案例首筆 422 contacted_at。只補時間及 phone 仍 422 need_summary。兩次均退出 1。 | interested 補聯絡時間、管道和需求，deferred 補未來約定時間。下列記憶體探測退出 0，三次命令及反轉順序後的歷史斷言均通過。保留 M10 檢核。analytics 測試檔超出本卡範圍，尚未落檔。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 兩者仍待驗收。 | 本次僅定位 CI，未變更產品、契約或 migration。未新增瀏覽器、持久復原或外部驗收證據。 |

在上述候選以 Python 3.12 執行。兩條命令均有 Starlette TestClient 棄用警告。第二條僅替換合成資料，沿用正式 API 和原測試的全部斷言。

```bash
PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering --tb=short
PYTHONPATH=apps/api/src:. python3 - <<'PY'
import inspect,pytest,textwrap
from tests.modules.analytics import test_ux5_remaining_product_gaps as m
f=m.test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering
src=textwrap.dedent(inspect.getsource(f))
old='"next_step": "call back"'
assert src.count(old)==1
ns=vars(m).copy()
exec(src.replace(old,old+', "contacted_at": iso(t_int), "channel": "phone", "need_summary": "合成研究訂閱需求"').replace('"next_step": "next week"', '"next_step": "next week", "next_step_due_at": iso(t_def + timedelta(days=7))'),ns)
with pytest.MonkeyPatch.context() as mp:
    probe = ns[f.__name__]
    probe(mp)
print("probe passed")
PY
```

## 2026-12-30　#670 同步與重驗

原分支 `767875eac12aba8384996c861856ea6050917136` 的 [run 52130023521](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52130023521) 失敗。前一候選 76819a73 的獨審和 run 52121822914 另見上節。普通合併 dev `562b9208c53ce31f21b87e36b9c8174ebcdab7f2`（含 #684、#729），得 A `815bfdec19eb41c0df2e2fe541fa1e000578c9f9`。B `9124fbbaff987da9befd5c6148bba3cecef620c3` 為重現與文件修正，C `0aef6dc93a50fa2c94cc8f776ed1043307c811c8` 為產品修正，D `ba6b3f4cf81a43f5bc6a2dc65090d5a83ee15167` 加入收證回歸。候選 SHA、同版快檢及後續測試結果對照 #670 和原生交接。下列命令從倉庫根目錄執行，Python 命令使用 `PYTHONPATH=apps/api/src:.`。

| 觸發與位置 | 命令與結果 | 邊界 |
| --- | --- | --- |
| 文件、#684、契約 | A 的 `python3 scripts/validate_docs.py` 退出 1，舊探測的索引加呼叫被當成 mp 連結。分開取函式與呼叫後退出 0。A 的 `python3 -m pytest -o faulthandler_timeout=60 -q tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering --tb=short` 退出 0，1 過，90.76 秒。同步後 `python3 scripts/validate_contracts.py` 退出 0，358 操作、702 schemas、82 事件 | 未改 analytics、事件、OpenAPI、正式 migration 或共用寫入者檔案。治理既有 0010 與演練提案分開。 |
| C-E02 同次數換租約或 retry 轉 dead_letter | `python3 -m pytest -q tests/modules/recovery/test_unknown_originals.py -k worker_transition --tb=short`，B 退出 1，4 敗。C 退出 0，4 過，兩次各 19 未選。查前零查、查中一次，均 412、零發布 | 顯示錯誤碼會遮住底層狀態。Original.publication_source_digest 同時綁信封、狀態、錯誤、租約及下次重試。RecoverySources.lookup → _publication_lookup 在取得全部副本後再讀，失聯也必查。RecoveryWorkbench._handle_command 另核職務與原件。 |
| C-E01 回執 | 查核 M08 兩個 receipt_matches 呼叫端，另一個為 OutboxPublisher._classify_lookup。字串 accepted 須有完整本地信封，結構化回覆的每份副本皆須相符，無獨立僅看狀態的成功分支。查原不呼叫 publish | M01 更正用 lookup_correction，M09 交付走 reconcile_delivery，兩者並非 M08 信封。3b 的 dead_letter／manual_recovery 權威回寫仍缺，不由查詢越權處理。 |
| G17 #725 | A 上 `python3 scripts/recovery_drill.py --source finance` 退出 0，PG16.2 還原 35 表、筆數、金額及摘要相符，借貸各 40。供應商放行前、完成後、只查三種副本各累計一次。退款三個點原鍵均只送一次。submitted、reconciliation_required 換鍵均拒絕。**approved 換鍵失敗**，refund_duplicate_detected=true，查 A、B 各一次，送 A、B 各一次，僅一張傳票 | [六列重現與修正邊界](ux5-finance-restore-drill.md)。apps/api/src/modules/finance_control/service.py 的 execute_refund.prepare 在原鍵為空時接受新鍵，查新鍵無結果便 submit。需 UX5-REFUND 協調。不可把 CLI 成功或 strict xfail 當成防重成功。 |
| 治理還原 | A 上 `python3 scripts/recovery_drill.py --source governance` 退出 1，hosted_postgres_required | 只允許 contracts-and-documentation 的 GitHub hosted 作業。獨審後完整 CI 需檢查治理原件、重播及隔離，不冒用其他作業。 |
| S21.2、S21.3 | D 的 `npm --prefix apps/admin run build` 退出 0，有大於 500 kB 的 chunk 警告。`node --test --test-name-pattern='tabs open real queues\|distinguishes publication' tests/modules/recovery/ux5-governance-queues.test.mjs` 退出 0，2 過。使用 1440×900 JSDOM、合成身分及 TestClient，資安與個資拒絕均無案件操作，發布未知查原後異人結案 | `node --test tools/ux5-ops-windows/test_ops.mjs` 1 過、`python3 -B tools/ux5-ops-windows/test_receipt.py` 9 過，均退出 0。七組中 denied 須依次附三張拒絕畫面。未啟動服務或瀏覽器。 |
| operational_acceptance_sha | 未登錄。需新候選獨審、同版完整 CI、合併、同一合併版實測 | G17 未過。Windows 收證入口要求 product_sha 已合入 dev，`gh workflow view ux5-ops-windows.yml` 回預設分支 404，待工作流可派送。 |
| ux_v5_acceptance_report | 未登錄。需保留 PG 與 Windows 原件、版本、動作數、異常及獨立驗收 | 權限、緊急處置、服務水準、備援目標、通報及保存政策待核定。合成身分、假付款端與假投遞均無正式供應商驗收效力。 |

D 的 PG16.2 另跑下列命令，退出 0，3 過、37 未選、零略過，175.86 秒。M09 已接受及逾時兩例還原前各送一次，還原後各送零次，查詢各零／一次，原參照與來源資料保留。只允許 copied 中列明的四個上游 fixture 缺漏外鍵。演練以正式 0010 加隔離提案執行，兩個 PID 重讀報告及冪等回執，重跑次數零，失效版本 412。合成簽署、出款、交付、開通四軸的非空基線、筆數與內容摘要均未改變。此例未覆蓋上列 M14 換鍵風險。

```bash
PYTHONPATH=apps/api/src:. python3 -m pytest -q --tb=short tests/modules/recovery/test_ux5_ops_subflow_behavior.py -k 'test_g_e02 or test_cross_process_restart_replay_and_g17_side_effect_conservation' -rs
```

### 2026-12-30　#735 合入後重驗 #670

原候選 `af549a0482cd3accafd880698458836f1d44ef26` 的完整 CI 52589849530（job 162728217477）在 QA 通過 629/630。跨年時 `qa/test_ux_v4_crm.py:261` 預期 7，實際 6。普通合併 dev `b989815019f4606d9bb993c9b1b41913a5886f5d` 後，執行版為 `87e38f59f18700da25623aa15ea3a8dc0c2fe626`。#735 在 `test_rule_simulation_independent_approval_and_historic_cohorts` 固定來源時間並分別驗證台北同月及跨年群組。同步未改 OPS 產品程式、契約或 migration。後續提交僅補本節。

| 項目 | 執行版結果 |
| --- | --- |
| CRM、S21.2／S21.3 API、外部未知原筆 | `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short qa/test_ux_v4_crm.py qa/test_ux_v5_ops.py tests/modules/recovery/test_unknown_originals.py -rx` 退出 0，55 過，無略過，459.45 秒。Starlette TestClient 棄用警告 1 則。 |
| Windows 收證工具 | `node --test tools/ux5-ops-windows/test_ops.mjs` 1 過，`python3 -B tools/ux5-ops-windows/test_receipt.py` 9 過，均退出 0。未跑瀏覽器。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 兩項均未登錄。上表未解項保留，尤其 G17 approved 換鍵重複退款仍待 M14。新候選仍須獨審、完整 CI、合併及同合併版 PG 和 Windows 原件。 |

## 2027-01-01　UC-21-F 重新開案後查核取用資格

#670 的候選與審查版為 `9142db4b1fbb04bb5963e6b8025c8c12c80ba628`，CI 52663242251 成功，合併版為 `7f6a5ce403f11a540ae6f7ed5ec7c5f29bafea70`。本次從 dev `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915` 接續，旅程修正版為 `248f1f0afd3efa5e1f36856c2521cee7f68a7ab3`。

| 項目 | 證據與修正 | 驗證範圍與未驗項 |
| --- | --- | --- |
| UC-21-F 步驟 4 | Supervisor 複核 Windows 53029938989/1，收據完整，6 過 1 敗。vendor-failure.png 停在已核定 v2、取用資格尚未查核，只送 submit、approve。舊版 journeys.mjs:82 直接按退出，VendorGovernanceWorkbench.tsx 的 nextAction 要求 eligible 為 true。 | [journeys.mjs](../../../apps/admin/tests/ux5/UX5-OPS/journeys.mjs) 的 exercise／vendor 第三段以核定回執案號等原案 GET，確認未查核時退出鈕為零。按查核後核對同案 GET /eligible 的 revision、digest 與原案 target、HTTP 200 和 eligible 為 true。等合格提示才 begin_exit、check_exit。新提示只用 waitFor，保留四次截圖與四次寫入。產品、契約、migration、DOM 測試與收證工具未改。 |
| operational_acceptance_sha | 未登錄。G17 還原後更換付款鍵可能重複出款，仍待退款工作流修正。 | 兩項修正合併後須於同版重收 hosted PG16 六列及 Windows Edge 七組。 |
| ux_v5_acceptance_report | 未登錄。VM 禁止啟動瀏覽器測試服務，未跑 Edge。 | #769 同步後須移除 vendor 已知缺陷標記並重跑，兩個退出動作仍待 Edge 驗證。正式驗收須逐張人工核圖，既有政策 TBD 與其他缺口保留。 |

本機使用 Node v22.23.5 及專案 Python 虛擬環境。同步後建置退出 0，有 chunk 超過 500 kB 警告。旅程修正版語法檢查退出 0，兩支 DOM 測試退出 0，35 過、0 敗、0 略過。JSDOM 操作正式元件，透過 TestClient 使用合成案件，未執行 Edge 旅程。

```bash
npm --prefix apps/admin run build
node --check apps/admin/tests/ux5/UX5-OPS/journeys.mjs
node --test tests/modules/recovery/ux5-{governance-queues,vendor-workbench}.test.mjs
```

### 2027-01-01　#780 與 #760 合併前相容性檢查

共同基底 `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915`。下列兩個 PR 的暫時合併樹為 `e97525bd31befeca5d7f1aabedf39dbd6147398b`，未建立合併提交。以 git archive 解至空目錄，沿用專案虛擬環境、管理端依賴與 Node 22.23.5。所有命令退出 0。

```bash
tree=$(git merge-tree --write-tree 43b1789000b458fe0d9349e506dea75f51ce7b40 130ea4ddd238147b85517c5edf33e27a0d39f079)
# 在該樹解出的根目錄執行
export PYTHONPATH="$PWD/apps/api/src:$PWD"
python -m pytest -q tests/modules/finance_control/test_m14_uat.py -k m14_010
node --check apps/admin/tests/ux5/UX5-OPS/journeys.mjs
npm --prefix apps/admin run build
node --test tests/modules/recovery/ux5-{governance-queues,vendor-workbench}.test.mjs
python -m pytest -q tests/modules/recovery qa/test_ux_v5_ops.py -rs
```

| 項目 | 結果及限制 |
| --- | --- |
| #780 快檢 [53074328131](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53074328131) | test_m14_uat.py:679 固定期限到期，預期 ready 卻得到 expired。#760 將期限改成執行時起算一天，保留 ready 斷言。暫時合併樹 1 過、15 未選。dev 尚未含修正，合併後另驗正式候選。 |
| UC-21-F 與 ux_v5_acceptance_report | 語法與建置通過，有 chunk 大小警告。JSDOM 35 過、0 略過。未跑 Edge 七組或逐張核圖，報告未登錄。 |
| operational_acceptance_sha | recovery 與 QA 共 932 過、19 項 hosted PostgreSQL 限定略過、1 項預期失敗、3 則警告。test_ux5_finance_restore_drill.py:58 仍觸發 DuplicateApprovedRefund，核准後還原換鍵可能重複出款。保留 [G17 修正邊界](ux5-finance-restore-drill.md) 與同版 PG16 六列驗收要求，未登錄。 |

### 2027-01-01　UC-21-F 直接重跑新舊 exercise("vendor")

在 `0fd77ecdd429e0796a37d72f6a8da3d06f3e32d7` 執行上節建置（退出 0，仍有 chunk 大小警告）。同一份 App 與 TestClient 分別載入 dev `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915` 及本機 HEAD 的 journeys.mjs。以下探針原跑用 origin/dev、HEAD，重跑指令已固定當時兩個 SHA。Node 22.23.5 退出 0，2 過、0 略過，Starlette 棄用警告 1 則。

- 舊版符合預期失敗條件。只送 submit、approve，畫面停在已核定 v2、取用資格尚未查核，等不到啟動退出查證按鈕。
- 新版同一案號的 GET /eligible 與 submit、approve、begin_exit、check_exit 四筆 POST 均為 200。四個標記依序為待異人核定 v1、已核定 v2、退出查證中 v3、僅已停付。未宣告退出完成。
- 探針以 JSDOM 轉接定位、換頁及回應等待，呼叫正式元件與 API。capture 只記文字，未測 Edge 的定位嚴格性、排版或截圖。兩項 acceptance 仍待上節條件。

<details>
<summary>從建置後的儲存庫根目錄重跑，需保有兩版 Git 物件</summary>

```bash
cd tests/modules/recovery
{ sed '/^test("1440/,$d' ux5-governance-queues.test.mjs
cat <<'JS'
import {execFileSync} from 'node:child_process';
const fixed='2fd95cb1b9c424be705ccf7c4bbb8d880a798c38';
const cases=process.env.RECEIPTS
  ? [['b4303a8f23ba23d7246c04c2d00c7ba1a4a9e25d',true],[fixed,false],[fixed,true]]
  : [['c0fdbf2e05f36f2b6aa9fe16201359bbd4086915'],['0fd77ecdd429e0796a37d72f6a8da3d06f3e32d7']];
for (const [sha,mismatch] of cases) test(sha+(mismatch?' wrong check_exit id':''), async t=>{
  const src=execFileSync("git",["show",sha+":apps/admin/tests/ux5/UX5-OPS/journeys.mjs"]);
  const {exercise}=await import('data:text/javascript;base64,'+src.toString('base64'));
  await call({reset:true});
  let ui,waiters=[],writes=[],labels=[];
  const intercept=async(r,send)=>{
    const response=await send();
    const url=new URL(r.url,'https://synthetic.invalid');
    if(url.pathname.includes("vendor-engagements")){
      const action=r.body && JSON.parse(r.body).action;
      if(action) writes.push(action);
      console.log(r.method,url.pathname,action??'',response.status);
    }
    const reply={request:()=>({method:()=>r.method,postDataJSON:()=>JSON.parse(r.body)}),url:()=>url.href,status:()=>response.status,json:()=>{
      const data=JSON.parse(response.body);
      if(mismatch && r.body && JSON.parse(r.body).action==='check_exit')
        data.engagement_id='00000000-0000-4000-8000-000000000001';
      return data;
    }};
    waiters=waiters.filter(([p,resolve])=>{if(!p(reply)) return true; resolve(reply);return false});
    return response;
  };
  const root={
    getByRole:(_,o)=>({click:()=>ui.click(o.name),count:()=>Number(!!ui.button(o.name))}),
    getByText:s=>({first(){return this},waitFor:()=>ui.see(s)}),
    locator:s=>({filter:({hasText})=>({click:async()=>{
      const find=()=>[...ui.document.querySelectorAll('.screen '+s)].find(el=>el.textContent.includes(hasText));
      await until(find,hasText);find().click();
    }})})
  };
  const page={goto:async url=>{ui=await mount(t,new URL(url).searchParams.get('as'),{intercept})},
    locator:s=>s==='.screen'?root:{waitFor:()=>until(()=>ui.document.querySelector(s),s),inputValue:()=>ui.document.querySelector(s).value},
    waitForResponse:p=>new Promise(resolve=>waiters.push([p,resolve]))
  };
  const run=exercise('vendor',page,'https://synthetic.invalid',null,async (_,label)=>labels.push(label));
  if(sha==='c0fdbf2e05f36f2b6aa9fe16201359bbd4086915'){
    await assert.rejects(run,/Timed out waiting for button 啟動退出查證/);
    assert.match(ui.text(),/取用資格尚未查核/);
    assert.deepEqual(writes,['submit','approve']);
  }else if(mismatch && sha===fixed){
    await assert.rejects(run,/check_exit engagement_id/);
    assert.deepEqual(writes,['submit','approve','begin_exit','check_exit']);
  }else{
    await run;
    assert.deepEqual(writes,['submit','approve','begin_exit','check_exit']);
    assert.equal(labels.length,4);
  }
  console.log(labels);
});
JS
} | node --input-type=module
```

</details>

### 2027-01-01　UC-21-F 四筆回執一致性

基底 `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915`，修正 `2fd95cb1b9c424be705ccf7c4bbb8d880a798c38`。依 `vendor_http.py::act` 的 engagement_id、version，`journeys.mjs::vendorAction` 以送審原案為準，逐筆比對四次寫入 v1 至 v4，並確認查核前讀到核定版 v2。只改測試與證據。產品、API 與 migration 未變。

| 項目 | 實測結果 |
| --- | --- |
| check_exit 回執誤連他案 | 在上一節命令前執行 `export RECEIPTS=1`。只替換旅程讀到的最後回執案號，App 仍收到 TestClient 原回覆。舊版 b4303a8f 誤收並記四張，新版在第四張前拒絕，正常回覆仍記四張且停在「僅已停付」。Node 22.23.5 退出 0，3 過。 |
| 畫面回歸 | 上述 npm build（b4303a8f，後續未改 App）、node --check 與兩支 node --test 退出 0，35 過、0 略過。仍有 chunk 大小與 Starlette 棄用警告。 |
| #769 舊例外 | 以下離線合成收據探針退出 0。相同逾時在舊摘要 1c98ad3f 登記為已知失敗，新摘要 a2cfcd4d 未登記、禁止合併。兩者 product_ok 均為 false。未改另一分支，待同步清理標記。 |
| #780 快檢 | 同版重跑上節 pytest -k m14_010 退出 1，1 敗、15 未選，仍是 test_m14_uat.py:679 expired。#760 快檢 53098284621 過，尚待合入 dev。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 均未登錄。G17 重複出款、政策核定、同版 hosted PG16 六列與 Edge 七組人工核圖仍待。 |

```bash
source ../../../../.venv/bin/activate
tmp=$(mktemp -d)
git archive f43a5d97d77bff950b91720c892c976c308f347b tools/ux5-ops-windows | tar -x -C "$tmp"
PYTHONPATH="$tmp/tools/ux5-ops-windows" python - <<'PY'
from test_receipt import Receipt, run_ops, hashlib, Path
for old in (True, False):
    r=Receipt()
    r.setUp()
    digest=run_ops.KNOWN_DEFECTS["vendor"]["journeys_sha256"] if old else hashlib.sha256(Path(run_ops.JOURNEYS_REL_PATH).read_bytes()).hexdigest()
    r.data["journeys"].update(tool_sha256=digest, product_sha256=digest, same_as_product=True)
    r.make_case_failed("vendor",message='page.waitForResponse: Timeout 30000ms exceeded while waiting for event "response"',keep_steps=2,keep_writes=2,kind="journey_timeout",error_name="TimeoutError",step_labels=["待異人核定 · v1","已核定 · v2"],blocked_reasons=[])
    r.seal()
    _,v=r.check()
    print(digest,v)
    assert not v["product_ok"] and v["merge_allowed"] is old
    r.doCleanups()
PY
```

### 2027-01-01　G17 取消預期失敗標記後的重現

以 dev `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915` 為基底，OPS `ae05e83632250241f564d13059d233c7e2908d02` 與 #760 `130ea4ddd238147b85517c5edf33e27a0d39f079` 的暫時合併樹為 `314f0cf437b4910feaabadf094b45eeb5e6252e4`。使用專案虛擬環境與本機 PostgreSQL 16.2，保留原測試與 strict xfail，僅透過 pytest 參數揭露失敗。

```bash
tree=$(git merge-tree --write-tree ae05e83632250241f564d13059d233c7e2908d02 130ea4ddd238147b85517c5edf33e27a0d39f079)
tmp=$(mktemp -d)
git archive "$tree" | tar -x -C "$tmp"
cd "$tmp"
export PYTHONPATH="$PWD/apps/api/src:$PWD"
python -m pytest -q tests/modules/finance_control/test_m14_uat.py -k m14_010
python -m pytest -q tests/modules/recovery/test_ux5_finance_restore_drill.py --runxfail --tb=short
```

| 核對項目 | 實測與限制 |
| --- | --- |
| M14_010 | OPS 單獨執行退出 1，expired。合併樹退出 0，1 過、15 未選。 |
| G17 與 operational_acceptance_sha | 合併樹退出 1，13 過、1 敗。test_approved_restore_changed_key_must_never_pay_twice 第 67 行拋出 DuplicateApprovedRefund。合成付款端依序查詢並送出 provider-key-1、provider-key-2，結果 accounting_adjusted，僅 1 筆分錄。#760 的 finance_control/service.py 第 1682–1684、1752–1753 行仍允許 approved 無原鍵時將新鍵查無視為首次送出。須由退款模組修正，保留原 G17 邊界與 hosted PG16 六列要求，未登錄。 |
| UC-21-F 與 ux_v5_acceptance_report | OPS 在缺少 dist/index.html 時兩個測試檔無法載入。依上文建置後，語法、建置、DOM 35 項及 RECEIPTS=1 三項均退出 0，無略過。未跑 Edge 或人工核圖，政策仍待核定，未登錄。 |
| OPS 回歸 | ae05e836 執行 `python -m pytest -q tests/modules/recovery qa/test_ux_v5_ops.py -rs`，退出 0，932 過、19 項 hosted PostgreSQL 限定略過、1 項預期失敗、3 則警告，耗時 1432.20 秒。測試期間僅補此文件，未改產品、契約或 migration。 |

### 2027-01-01　PR #780 合入 #760 後的正式分支重驗

原工作樹 `codex2/ux5-ops` 的 `418c0b149676a3ca6687d97399e9a5f790585c63` 保留已發布的 `43b1789000b458fe0d9349e506dea75f51ce7b40` 及其後六筆提交。正常合併 dev `efd828345f0b1e9db5bf5160c37717c4bb167c79` 後，以下執行版為 **`4d3b6ddf20e1546e8efd03a3994acd44479317e2`**。相對 dev 僅有 OPS journeys.mjs 與本文，未改產品、契約、正式 migration 或平行卡工具。後續只補本文，交審 SHA 由 #780 與看板鎖定。

從工作樹根目錄使用專案虛擬環境、Node 22.23.5 與隔離 PostgreSQL 16.2。分檔回歸與 G17 揭露命令各自執行，兩者的案例數不可相加。

```bash
source ../../../../.venv/bin/activate
export PYTHONPATH="$PWD/apps/api/src:$PWD"
python -m pytest -q tests/modules/finance_control/test_m14_uat.py::test_uat_m14_010_evidence_export_manifest_traces_audit_chain
npm --prefix apps/admin run build
node --check apps/admin/tests/ux5/UX5-OPS/journeys.mjs
node --test tests/modules/recovery/ux5-{governance-queues,vendor-workbench}.test.mjs
printf '%s\n' tests/modules/recovery/test*.py qa/test_ux_v5_ops.py | xargs -P4 -n1 python -m pytest -q -rs --tb=short
python -m pytest -q tests/modules/recovery/test_ux5_finance_restore_drill.py --runxfail --tb=short
```

| 觸發情境 | 結果及核對位置 |
| --- | --- |
| #780 的 M14_010 到期 | 舊版 expired，合併後指定節點 1 過，退出 0。解除等待 #760。 |
| UC-21-F 查核前退出、誤連他案 | build、語法及 DOM 均退出 0，35 過、0 敗、0 略過。沿用上文 RECEIPTS=1 探針，將 const fixed 改為本節完整執行版，退出 0，3 過。b4303a8f 誤收錯案。新版 exercise 的 vendorAction 核對同案及逐版回執，退出前讀取本案明細及符合 revision、digest 的 eligible 回覆。正常四筆寫入、四個狀態至「僅已停付」，錯案在第四張前拒絕。1440×900 正式 App、JSDOM、TestClient 與合成資料。保留建置 chunk 大小及套件棄用警告。 |

#### G17 交 UX5-REFUND 原線

本次揭露命令退出 **1**，13 過、1 敗、0 略過。A、B 為合成端 provider-key-1、provider-key-2，次數包含備份後的首次送出。各列均驗證 forbidden、resource_not_found 拒絕。下表僅計本次本機實跑，沒有沿用暫時合併樹。

| 還原狀態 | 重試鍵 | 查詢順序 | 送出順序 | 本機斷言 | 同版 hosted PG16 |
| --- | --- | --- | --- | --- | --- |
| approved | A | A、A | A | 過，已調帳 | 未跑 |
| approved | B | A、B | A、B | **敗**，已調帳卻只記一張傳票 | 未跑 |
| submitted | A | A、A | A | 過，已調帳 | 未跑 |
| submitted | B | A | A | 過，拒絕換鍵 | 未跑 |
| reconciliation_required | A | A、A | A | 過，已調帳 | 未跑 |
| reconciliation_required | B | A | A | 過，拒絕換鍵 | 未跑 |

[test_approved_restore_changed_key_must_never_pay_twice](test_ux5_finance_restore_drill.py#L58) 第 67 行仍拋 DuplicateApprovedRefund，outcome=accounting_adjusted、journals=1。核准備份無原鍵時，finance_control/service.py 的 execute_refund.prepare（1682–1684）容許 B，1752–1753 將 B 查無視為首次送出。請退款原線依[原修正邊界](ux5-finance-restore-drill.md)處理並重驗六列。保留 strict xfail。供應商付款三個還原點均只送一次，借貸各 40，無真實出款。

#### 同版驗收缺口

- operational_acceptance_sha 未登錄。G17 仍失敗，須於修正合入後同一合格版本取得 hosted PG16 六列及獨立核驗。
- ux_v5_acceptance_report 未登錄。DEV-30 的 Windows Edge 七組 denied、delivery、vendor、incident、privacy、returned、drill 本輪各組均未跑，逐圖獨審未做。待 DEV-30 工具及 UAT-DEV-28 定價轉頁回歸，收齊同版七組、負向結果及 PG16 證據。VM 未啟動瀏覽器或產品服務。
- 權限矩陣、緊急處置、服務水準、備援目標、通報及保存政策仍待具名核定。真實外部接線與 provider 契約驗證另待，合成測試不作核定或外部通過證明。

#### 整體回歸與防重界線

上述分檔命令從本節執行版啟動，執行期間僅提交本文 `33ff407795812da34c4fc07a791d7aac826b01fb`。29 檔各自退出 0，Recovery 908 過、QA 24 過，合計 932 過、0 非預期失敗、1 預期失敗（上列 G17）、19 項 hosted 限定略過（治理 migration 1、持久化 10、還原 8）。`test_ux5_ops_subflow_behavior.py` 40 過、0 略過，含以下兩項。

- test_cross_process_restart_replay_and_g17_side_effect_conservation 在 PG 160002 以 0010 及演練提案驗證合成簽署、出款、交付、開通非空基線不變。跨 PID 重讀與重播取得原報告，過期版本 412、不可用 409、重跑 0 次。
- test_g_e02_a_restored_delivery_is_checked_with_the_provider_and_never_sent_again 驗證已接受及逾時兩種交付還原後均無重送。以上結果不能排除獨立財務還原的換鍵反例。

在 33ff4077 執行 `python scripts/validate_docs.py` 通過，`python scripts/validate_contracts.py` 通過（359 操作、703 schemas、83 事件）。上述結果供 Claude 對 #780 新候選逐項獨審，非完整 CI 或營運驗收。
