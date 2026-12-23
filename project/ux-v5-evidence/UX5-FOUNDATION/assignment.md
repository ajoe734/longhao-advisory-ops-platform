# UX5-FOUNDATION-DEV-2 我的工作：接手與轉派

原卡是 UX5-FOUNDATION，成果接回 S00.1「開啟工作；接手；轉派」。依據是原卡對 `1d44f8f9` 的獨立審查缺口 1，以及 [screen-acceptance.json](../../reviews/2026-12-15-ux5/screen-acceptance.json) 的 S00.1。本卡不代登原卡驗收。

## 做法

1. `GET /api/v1/work-items` 的每筆工作多一個 `assignment` 欄位，寫明原領域的命令、物件編號、可嘗試的動作與條件說明。這只是提示，不是授權。
2. 選取工作後，畫面先重讀原件，依原件目前的承辦人、權限與合資格名單決定是否顯示按鈕。
3. 確認後直接呼叫原領域命令，帶原件版本（`If-Match`）與請求識別碼（`Idempotency-Key`）。工作台沒有自己的指派儲存，後端也沒有新增寫入端點。

程式在 [work_items.py](../../../apps/api/src/longhao_platform/work_items.py) 的 `_ASSIGNMENT_RULES`、`_UNSUPPORTED_ASSIGNMENTS`，以及 [assignment.tsx](../../../apps/admin/src/shell/assignment.tsx) 的 `COMMANDS`、`Assignments`、`AssignmentPanel`。

## 各工作來源盤點

目前註冊的 8 個來源都列在下表，公司名單另列一行。`test_every_source_states_support_or_a_reason` 會核對來源名單，新增來源卻沒寫明時測試失敗。

| 來源 | 接手 | 轉派 | 依據 |
|---|---|---|---|
| M13 客服，投資專責案件 | 支援，須未指派，且本人在合資格名單內 | 支援 | `assign_service_case` 限客服主管。命令核驗投資資格，原件的 `eligible_handlers` 與命令核驗一致。案件須先交接到分析師佇列 |
| M13 客服，投訴案件 | 不支援 | 支援 | 同一命令另核驗獨立性。原件的 `eligible_handlers` 一律不列入查看者本人，畫面無法先核對本人資格。案件須先交接到客服主管或法遵佇列 |
| M13 客服，一般案件 | 支援，須未指派，且本人同時具客服主管與客服人員職權 | 不支援 | 同一命令對一般案件不核驗接手人資格 |
| M07 研究簽署 | 支援，本人須在合資格名單內 | 支援 | `change_people_work_item` 的 `assign` 限研究主管、限待簽階段，命令核驗資格、訓練與利益衝突，須附理由與證據 |
| M05 研究候選，有進行中的 M06 覆核 | 支援，須未指派，且本人同時具研究主管與分析師職權 | 不支援 | `assign_review_case` 限研究主管，不核驗接手人資格 |
| M05 研究候選，沒有進行中的覆核 | 不支援 | 不支援 | 沒有可指派的覆核物件 |
| M10 業務待辦，公司名單 | 支援，限業務本人 | 不支援 | 用 M11 的 `claim_pool_customer`，只能認領給自己。主管改派走維護歸屬 |
| M10 業務待辦，其他 | 不支援 | 不支援 | 沒有接手命令。`set_next_action` 會連同下一步改負責人，但不核驗資格，來源分派的機會也不准換人 |
| M14 對帳差異 | 不支援 | 不支援 | 只有處理結果的命令 |
| M04 AML 受限案件 | 不支援 | 不支援 | 依專責授權處理，沒有指派命令 |
| M09 交付回執 | 不支援 | 不支援 | 沒有個人承辦欄位與指派命令 |
| M01 網站註冊收件 | 不支援 | 不支援 | 沒有指派命令 |

已完成的工作一律不提供。不支援時畫面不顯示按鈕，改顯示條件說明。

### 交原領域任務處理

以下都不在本卡修改範圍，補上命令後在 `work_items.py` 登記即可接上。

| 任務 | 缺口 |
|---|---|
| UX5-SERVICE | 投訴案件的合資格名單與命令核驗不一致。`get_service_case` 把查看者當成發起人排除，`assign_service_case` 排除的卻是交接人 `handoff_actor_id`。客服主管看不到自己在名單內，但直接送出命令指派自己會得到 200。須先決定主管能否接手投訴案，再讓兩處一致 |
| UX5-SERVICE | 一般案件的指派不核驗接手人資格，也沒有合資格名單。客服人員不能自行接手，目前只有主管能指派 |
| UX5-RESEARCH | 覆核指派不核驗接手人是否為分析師，也沒有合資格名單。分析師不能自行接手 |
| UX5-OPPORTUNITY | 業務待辦沒有接手與轉派命令 |
| UX5-LEDGER、UX5-AML、UX5-DELIVERY、UX5-PROFILE | 對帳差異、AML 案件、交付回執、註冊收件沒有接手與轉派命令，是否需要由各領域判定 |

## 逐項驗收

| 驗收項 | 行為 | 測試 |
|---|---|---|
| 只有可認領且未被占用的工作顯示接手，不產生成交或獎金 | 已有承辦人或原件不允許時不顯示。成功後重讀清單並更新負責人 | 後端 `test_general_case_take_over_has_one_winner`、`test_pool_claim_race_names_one_owner_and_creates_no_award`，前後比對 M10 成交與 M12 獎金紀錄不變。前端 `take over uses the module command once` 四種命令 |
| 只有有權者可轉派，接手人須具資格，送出前顯示對象與未完項目並保留原責任歷史 | 對象只能從原件的合資格名單選。確認表列出目前承辦人、對象、未完項目與歷史保留方式 | 後端 `test_complaint_transfer_needs_a_qualified_person_and_keeps_the_previous_one`、`test_signing_transfer_requires_eligibility_and_keeps_history`。前端 `transfer confirms the target, open work and history` |
| 無權限或不適用時不顯示按鈕並說明條件，伺服器端同樣拒絕 | 原件讀不到時也不顯示按鈕，只提供重新核對 | 後端測試直接送出命令並得到 403 或 409。前端 `no button when …`、`unsupported source …`、`refusal keeps the original …` |
| 兩人同時接手只有一人成功 | 原件版本檢查只讓一筆成立，另一筆得 412，畫面顯示目前承辦人 | 後端用兩條執行緒同時送出，結果為一筆成功、一筆 412，涵蓋客服、公司名單與簽署。研究覆核是依序送出舊版本，得 412。前端 `lost race shows the current holder` |
| 重送不重複指派，結果不明時先查原筆 | 逾時後只提供「查詢原筆」。原件版本未變才能重送，沿用同一識別碼、版本與內容。原件已變就不再重送 | 後端 `test_repeated_take_over_is_recorded_once`。前端 `unknown result …`、`resending after the original moved …` |
| 列出每個來源是否支援及依據 | 見上表 | 後端 `test_every_source_states_support_or_a_reason`、`test_sources_without_a_command_offer_nothing` |
| 既有 foundation 與返回焦點測試通過並附同版 CI | 沿用既有測試，未修改 | 本機結果見下節，同版 CI 以 PR 的執行結果為準 |

清單載入失敗時，未決的指派仍可查詢原筆。該處按鈕原本落在共用樣式之外，會變成瀏覽器原生灰色按鈕，與原卡缺口 3 同類，已在本卡修正，並由 `unknown result survives …` 核對。修正前該測試失敗，修正後通過。

## 執行結果

對照的舊版是 `aadb679f`（origin/dev，未含本卡），新版程式是 `559fd6bf`，已併入該版 dev。這是第一版候選 `00fc94c6` 的結果，退修後的結果見下一小節。環境是 Node 22.23.5、Python 3.12。

| 命令 | 舊版 | 新版 |
|---|---|---|
| `node --test apps/admin/tests/workbench-assignment.test.mjs` | 29 項全部失敗 | 29 通過 |
| `pytest qa/test_ux_v5_workbench_assignment.py` | 11 失敗、1 通過。通過的是重送測試，原領域命令本來就支援 | 12 通過 |
| `node --test` 跑 `apps/admin/tests/*.test.mjs`、`workbench-return-focus.mjs`、`recovery-return-focus.mjs`、`research-revision-validation.mjs` | 未跑 | 176 通過、0 略過，含 foundation 與返回焦點 |
| `pytest qa` | 未跑 | 297 通過 |
| `pytest tests/modules/<模組>` | 未跑 | people 136、service_cases 306、crm 77、ownership_pool 206、customer_identity_application 155 通過。recovery 739 通過、18 略過。agora_review 109 通過、1 失敗，見下方 |
| `node --test tests/modules/*/ux5-*.test.mjs` | 未跑全部 | 2,940 通過、1 失敗，見下方 |
| `validate_docs.py`、`validate_contracts.py`、`check_public_repository.py` | 未跑 | 通過 |

`pytest qa` 執行期間，前端另修了清單載入失敗時的按鈕樣式。Python 程式與測試在那之後沒有變動，兩組 `node --test` 整批都是在該修正之後跑的。

兩項失敗都不是本卡造成的，但沒有計為通過：

- agora_review 的 `test_outbox_lease_retry_dead_letter_and_dispatch_survive_restart`：第一次重試只延後 2 秒，整批並行時機器較慢，超過 2 秒就會失敗。單獨重跑，新版 3 次與舊版 1 次都通過。
- `tests/modules/analytics/ux5-cost-conservation.test.mjs`：Node 用完本機約 2 GB 的預設堆積而中止，舊版單獨跑也一樣。新版加上 `--max-old-space-size=4096` 後 570 例全部通過。

### 退修：投訴案件的接手

依 Claude2 對 `00fc94c6` 的獨立審查。舊版是 `00fc94c6`，修正版程式是 `4b60c49b`，之後只改本文件。

| 發現 | 修改位置 | 舊版 → 修正版 |
|---|---|---|
| 阻擋：投訴案交接後未指派，清單提供接手，畫面卻不顯示按鈕，並說本人不符合條件 | `work_items.py` 的 `_service_case_assignment` 對投訴案只提供轉派並寫明原因。`assignment.tsx` 的 `AssignmentPanel` 在清單未提供接手時改顯示該原因 | 後端 `test_complaint_transfer_needs_a_qualified_person_and_keeps_the_previous_one`、前端 `complaint explains why take over is missing and can still be transferred`：失敗 → 通過 |
| 同上，投資專責案件須維持接手 | 規則未改 | 新增後端 `test_investment_take_over_follows_the_original_list`：兩版都通過 |
| 不阻擋：沒有業務角色的人看公司名單項目時，條件誤寫成沒有接手命令 | `work_items.py` 的 `_read_pool_claims` 改用公司名單的認領條件 | 後端 `test_pool_claim_race_names_one_owner_and_creates_no_award`：失敗 → 通過 |

| 命令 | 修正版 |
|---|---|
| `pytest qa` | 298 通過，含本卡 13 項 |
| `node --test --test-concurrency=2` 跑同上的 admin 測試 | 177 通過、0 略過，含本卡 30 項、foundation 與返回焦點 |
| `pytest tests/modules/<模組>` | service_cases 306、crm 77、ownership_pool 206 通過 |
| `ux5-registration-workbench.test.mjs` | 24 通過 |
| `npm run build`，含 `tsc -b` | 通過 |
| `validate_docs.py`、`validate_contracts.py`、`check_public_repository.py` | 通過 |

其他模組的測試與其餘 `ux5-*.test.mjs` 這次沒有重跑，上表的舊結果不代表修正版。審查第 1 次整批 DOM 測試有 1 項失敗，案例名稱未留下。本次單獨跑一次沒有重現，原因仍不明。

## 限制

- 投訴案件在工作台只能轉派，不能接手。這是畫面不提供，不是伺服器端禁止：客服主管直接呼叫原命令，仍可把符合核驗的投訴案指派給自己。原因見上方 UX5-SERVICE 缺口。
- 現有合成身分沒有人同時具備主管與承辦職權，所以一般客服案件與研究覆核的「接手」在現有合成身分下不會出現。測試另建兩個雙職權身分驗證。
- 投資專責案件的「接手」也一樣：現有的客服主管只有投訴資格，沒有投資資格。後端測試另行登記投資資格，驗證名單、命令與接手結果一致。
- 前端測試用 jsdom 掛載建置後的 App，HTTP 回應是模擬的。後端測試走正式 ASGI App 與記憶體儲存，沒有驗 PostgreSQL 下的同時送出。
- 本 VM 不可開瀏覽器，S00.1 新按鈕的實際尺寸、三種寬度版面與 Edge 沒有驗，留給原卡在合併後的版本重跑。
- 未決的指派只留在目前登入的頁面記憶體。整頁重新整理後提示會消失，但畫面會重讀原件。若原請求已成立，會顯示新的承辦人。若尚未成立，再次送出仍受原件版本檢查。
