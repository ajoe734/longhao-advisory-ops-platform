# UX5-AML　差異表與驗收證據

規格為 [UX5-AML 工作包](../../../project/ux-v5-workpackets/UX5-AML.md)。設計文字固定在 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/text/` 的 `UC_17.txt`、`S17_1.txt` 至 `S17_3.txt` 與 `States.txt`。

**本卡補完 UC-17 四條子流程在 M04 內的差異，但有三項仍未達成，見[未達成與接回位置](#未達成與接回位置)。** 其中最重要的是 AML 未放行時，財務模組仍會送出退款。UC-17-B-E02 補上前，本卡不得登錄為通過。

全部使用合成資料與合成通路。風險分級、週期、時限、供應商、核決與限制政策均為 TBD（BIZ-AML-01）。

## 差異表

「原況」指已合併的 UX4-AML 與 UX5-AML-DEV 系列。「已符合」的功能沒有重寫。

測試檔代號：

- Q：[qa/test_ux_v5_aml.py](../../../qa/test_ux_v5_aml.py)
- W：[aml-workspace.test.mjs](../../../apps/admin/tests/aml-workspace.test.mjs)，正式 App 組建後由 jsdom 操作
- C：[aml-layout.test.mjs](../../../apps/admin/tests/aml-layout.test.mjs)，1440×900 與 1280×800 的 Chrome
- S：[test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)
- G：[test_ux5_subflow_gap_fixes.py](test_ux5_subflow_gap_fixes.py)
- P：[test_ux5_persistence_recovery.py](test_ux5_persistence_recovery.py)，PostgreSQL 16
- F：`test_ux5_filing_lifecycle.py`、`test_ux5_filing_http.py`、`test_ux5_filing_composition.py` 與 `ux5-filing-workbench.test.mjs`

### UC-17-A

| 步驟／例外 | 原況 | 本卡處理 | 證據 |
| --- | --- | --- | --- |
| 1 自動檢核，正常自動留存 | 已符合 | 正常檢核不進任何佇列，指定申請時才可查 | Q `s17_1_unfinished_check…` 首段 |
| 2 只接收例外，看差異與版本 | 需修改 | 佇列加五種視圖。核實資料與命中候選並排，各標來源、名單版與政策版 | Q `s17_1_views…`；W 1；C |
| 3 提出排除或升級建議 | 需修改 | 建議處置為必填代碼，送出後仍是待主管，不改關係狀態 | Q `s17_1_views…`；W 1 |
| 4 主管核定，業務只得中性狀態 | 已符合 | 無 | S `a_n01`；W 9 |
| E01 供應商失敗或資料缺失 | 缺「查原檢核」（G6） | 新增未完成檢核清單與檢核歷程。重檢只新增紀錄。回應遺失時以原鍵核對 | Q `s17_1_unfinished_check…` 兩例；S `a_e01`；W 2 |
| E02 週期檢核發現新風險 | 部分符合（G8） | 登錄的複核日到期後自動建立關聯複核，原核決並列。只看最新主管核決案的日期，較早案件的日期不再觸發 | S `a_e02`；Q `s17_3_lost_receipt…` 末段、`d_a_later_decision…` 三例；P `review_date…` 八例 |

### UC-17-B

| 步驟／例外 | 原況 | 本卡處理 | 證據 |
| --- | --- | --- | --- |
| 1 原付款進受限案 | 已符合 | 無 | S `b_n01` |
| 2 列必要問題與對客中性補證 | 缺（G7） | 可指定項目與期限，產生只含項目代碼與期限的 `application.information_requested`，畫面預覽中性文案。每次補證是獨立聚合，不佔用中性狀態的序號 | Q `s17_2_request_restrict…`、`s17_2_requests_never…`；W 3 |
| 3 核對補件，建議限制或維持 | 需修改 | 顯示客戶最新補件，承辦引用後才列為本案證據。建議可帶限制範圍 | Q `s17_2_customer_supplement…`；W 3 |
| 4 主管核決 | 缺範圍與解除條件（G5） | 核定限制時畫面要求範圍與解除條件，API 為相容舊呼叫仍可省略。範圍為受限案內的紀錄，中性狀態仍以整筆申請為單位 | Q `s17_2_request_restrict…`；W 4 |
| E01 未補證或矛盾 | 需修改 | 缺口、期限與逾期逐項顯示，可用「無法完成審查」呈核 | S `b_e01`；W 3、4 |
| E02 退款轉第三人帳戶 | **未達成**（G1） | 原退款不重建已符合。未放行時鎖住出款屬財務模組 | S `b_e02` |

### UC-17-C

| 步驟／例外 | 原況 | 本卡處理 | 證據 |
| --- | --- | --- | --- |
| 1 整理事實、依據與附件 | 已符合 | 時限來源顯示待法遵核定 | F |
| 2 主管核決申報或其他處置 | 缺「其他處置」 | 核准與退回已符合。新增整案的不申報決定，記錄理由、依據與核決人。適用標準待核定（TBD） | F；Q `s17_3_closing_needs…` 兩例、`s17_3_a_new_draft…`；P `decision_not_to_file…` 兩例；W 7 |
| 3 提交精確核准版本 | 已符合 | 無 | F |
| 4 補正、後續監測與結案 | 缺結案與工作清單 | 新增申報清單五種視圖與受限結案。結案須有關係核決、已接收的回執或主管的不申報決定，以及下次覆核日 | Q `s17_3_lost_receipt…` 兩例、`s17_3_undecided…`、`s17_3_closing_needs…`；F `closing needs…`；W 6 |
| E01 核決退回 | 已符合 | 無 | F |
| E02 無回執或要求補正 | 已符合 | 待回執與補正可由清單找到。通路的補正項目與期限沒有結構化欄位 | F；Q `s17_3_lost_receipt…`；W 6 |

### UC-17-D

| 步驟／例外 | 原況 | 本卡處理 | 證據 |
| --- | --- | --- | --- |
| 1 在原案下建立關聯複核 | 缺（G2） | 新複核案帶入原限制範圍、理由與解除條件，原案與版本不變 | Q `d_linked_review…`；W 5 |
| 2 比對是否滿足解除條件 | 需修改 | 原條件列在右欄，新證據由承辦引用 | Q `d_linked_review…`；W 5 |
| 3 主管核定維持、限縮或解除 | 需修改 | 只有新核決會產生新生效事件。建立複核的人不能核決 | Q `d_linked_review…`、`d_maker…`；S `d_n01` |
| 4 更新下次檢核與保存 | 部分符合（G8） | 結案登錄下次覆核日，後續核決取代較早案件的日期。法律保全下不清除已符合 | Q `s17_3_lost_receipt…`、`d_a_later_decision…`；P `review_date…`；`test_uat.py` M04-011 |
| E01 資料仍不足 | 逾時會改寫拒絕（G3） | 逾時、錯誤、正常重檢與補證都不改變原限制 | G `g3_…`；P `timeout_…`；Q `d_linked_review…` |
| E02 解除事件同步失敗 | 需修改 | 核決與送達分開顯示，重播同一事件後更新 | Q `d_e02…`；S `d_e02`；W 5 |

### 畫面狀態

| 畫面 | 專屬狀態 | 結果 | 證據 |
| --- | --- | --- | --- |
| S17.1 | 正常自動完成、命中待判斷 | 已符合／本卡補並排比對 | Q、W 1、C |
| S17.1 | provider 中斷或結果未知 | 本卡補 | W 2、C |
| S17.1 | 權限不足 | 已符合，新清單同樣拒絕並留稽核 | Q `restricted_lists…`；W 9；C |
| S17.2 | 補證中、核決退回、無法完成審查 | 本卡補 | W 3、4；C |
| S17.2 | 核定限制 | 本卡補範圍與條件 | W 4、5 |
| S17.3 | 等待外部結果、退回補正 | 已符合，本卡補清單入口 | F；W 6；C |
| S17.3 | 已結案仍保留 | 本卡補。保存期限待核定，未顯示日期 | W 6 |
| S17.3 | 非授權角色 | 已符合 | F；Q `restricted_lists…` |

共用規則：

- 載入、空清單、失敗、權限、版本衝突、處理中、未知與退回都用 `StatePanel`，核決與結案用 `confirmImpact`。
- 返回清單時保留視圖與搜尋，焦點回到原列（W 1）。
- 離開時會詢問是否保留未送出內容。草稿只在該登入者的記憶體，換人即清除，證據一律重選（W 8）。命令被拒時還原輸入（W 2、4）。申報稿遇版本衝突時只供比對，不自動套回。
- 1280 寬時右欄移到主工作區下方，沒有做成抽屜。

## 未達成與接回位置

| 項目 | 現況 | 需要的修改 | 接回 |
| --- | --- | --- | --- |
| G1 退款鎖定（B-E02） | AML 為待處理或拒絕時，退款仍可核准並送出 | `finance_control` 在核准與執行前查 M04 中性狀態 | UX5-REFUND。該卡的驗收與 next 尚無此項，審查已請 Supervisor 補入 |
| 客戶網站收件（B 步驟 2） | 事件已發出，註冊表的 consumer 為空，客戶還看不到 | 申請端與 LegendFlow 接收並顯示 | 整合端 |
| 名單更新自動重檢（A 觸發） | 名單改版不會自動建立檢核。到期只依承辦登錄的日期 | 核定週期與名單改版通知來源 | BIZ-AML-01 |

## `217b57b3` 退修

審查來源為 Claude2 對 PR #583 候選 `217b57b3954731b488029c957c0734318c8e068f` 的退修。兩項都沒有新增 migration。

| Finding | 修改位置 | `217b57b3` 的結果 | 修正後 |
| --- | --- | --- | --- |
| R1 到期複核重開已由後續核決處理的舊案 | `reviews.py` 的 `standing_decision_case`、`review_is_due`。`postgres_repository.py` 的案件清單改為一併讀取核決紀錄，worker 與「週期到期」視圖用同一判斷 | 後續案未結案、以較晚日期結案、跨到期日核決三種時序，都多開一案。Q 三例、P 記憶體與 PostgreSQL 各三例失敗。沒有後續核決的對照兩例通過 | 十一例全部通過。新日期到期時，只就最新核決案開一次 |
| R2 沒有申報判斷也能結案，且沒有不申報核決 | `filing.py` 的 `decline`、`standing_no_filing`，`service.py` 的 `_require_closable`、`command_aml_filing`（`no_filing`），`FilingWorkbench.tsx`、契約與 `close_case` 說明 | P `decision_not_to_file…` 兩種儲存都直接結案成功，沒有拒絕 | 無判斷回 `filing_undecided`。有稿而無收件回執或有效決定時回 `filing_unresolved` |

重現舊版結果時，把本版的 Q 與 P 放入舊版原始碼。舊版沒有不申報命令，R1 案例因此略過該步驟。

R2 的規則：

- 決定存入既有的 `aml.case_action`，代碼為 `decision_no_filing`。理由、依據與所判斷的稿版在加密欄位內，已由 PostgreSQL 讀回並以原鍵重播驗證。
- 只有未經手本案、也沒有寫過本案申報稿的主管可以決定。案件須先完成關係核決，因此決定後只有新稿會改變申報事實。
- 決定後新增稿件即失效，須重新判斷，原決定保留。所判斷的稿件不能再核准或提交。
- 已提交而未取得回執，或通路要求補正時，不能改以不申報結案。
- 決定只出現在受限申報查詢與清單，不寫入一般案件明細、內稽調閱、事件或業務角色回應。稽核紀錄只留動作代碼。
- 已核決但沒有申報判斷的案件列入「待核決」，直到結案。上線前已核決而未結案的案件也會出現在此清單。

## Codex2 接續驗證

以 dev `3bd10f83811dbc146a53e1306f5d64f53e6737c3` 合入 `b246c9f2983ad32e95bb4a96a11d8d57c1c1e4f4`。相較 dev，`modules/compliance/usage_review.py` 無異動。保留上列退修與原始重現，沿用原有結案命令。測試提交為 `8706bd6d5fd455cfc3e9b59856f41b658664517b`。

| 退修 | 本輪追加查核 | P 記憶體 | P PostgreSQL 16 以上 |
| --- | --- | --- | --- |
| R1 | Q 與 P 同步推進 worker 與核決時鐘，檢查持久化的核決時間確實在原到期日之後。另驗未結案、較晚結案與沒有後續核決的對照 | 4 通過，0 略過 | 4 通過，0 略過 |
| R2 | P 透過正式服務與 repository 驗證無判斷拒絕、讀回與重播、新稿重判、雙角色撰稿人拒絕自核、業務拒讀及重新核決後結案 | 1 通過，0 略過 | 1 通過，0 略過 |

P 使用正式 migrations、合成 seed、受限角色及合成外部通路。重跑雙儲存子集可用 `PYTHONPATH=.:apps/api/src python3 -m pytest -v -rs tests/modules/aml_cft/test_ux5_persistence_recovery.py -k 'review_date or decision_not_to_file'`。Q 另經正式 HTTP 驗證清單、中性狀態與業務回應。最終候選 SHA、整套結果、退出碼及代管檢查連結隨接續 PR 記錄。G1 由 UX5-REFUND 接回，`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均待正式驗收。

## 前次交審前修正與驗證

| 觸發情境 | 修改位置 | `18f57ad1` 的結果 | 修正後 |
| --- | --- | --- | --- |
| 補證事件與中性狀態共用 `business_clearance` 聚合。M01、M02 沒有訂閱補證事件，因此不再檢查序號連續，漏收一筆核決也不會發現 | `api/build_contracts.py` 將事件聚合改為 `information_request`，事件本文加 `information_request_id`。`service.py` 的 `add_aml_case_action` 與 `_emit` 以該次補證為聚合。事件尚未合併，版本維持 1.0.0 | `qa/test_event_ordering.py` 的 M02 案例與新回歸各失敗一例 | 兩檔 36 例通過 |

重跑命令（在 repo 根目錄，已安裝 `requirements-dev.txt` 與 `apps/api`）：

```bash
export PYTHONPATH=.:apps/api/src
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
python3 -m pytest -q qa/test_ux_v5_aml.py qa/test_ux_v4_aml.py qa/test_event_ordering.py
python3 -m pytest -q tests/modules/aml_cft
npm run build --prefix apps/admin
node --test apps/admin/tests/aml-*.test.mjs tests/modules/aml_cft/ux5-*.test.mjs
```

P 需要 `pgserver` 或本機的 PostgreSQL 16 執行檔，測試會自行建立並移除拋棄式資料庫。C 需要 Chrome，在開發 VM 列為略過，由 hosted CI 執行。候選 SHA、各 job 結果與連結以接續 PR 為準。原分支歷史見 [PR #583](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/583)。
