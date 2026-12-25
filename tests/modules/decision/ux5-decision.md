# UX5-DECISION　決策收件、來源衝突與修復：差異表與驗收證據

設計依據為 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/` 的 UC_05、S05_1、S05_2 與 States。比較基準是 UX4-DECISION 與已合併的 UX5-DECISION-DEV 系列。本文的「修改前」指 `origin/dev@42e0dc43`。

DEV-10 的 [八案驗證](ux5-subflow-behavior.md)列出 G1 至 G11 共十一項缺口，DEV-11 修正了 [G6](ux5-recorded-gap-fix.md)。本卡處理其餘十項。沒有重寫已合格的收件、去重、簽章、冪等、儲存或命令防重。

測試檔縮寫：**V5** 是 [qa/test_ux_v5_decision.py](../../../qa/test_ux_v5_decision.py)，**SUB** 是 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)，**SCR** 是 [ux5-source-repair-screen.test.mjs](ux5-source-repair-screen.test.mjs)，**REC** 是 [ux5-source-recovery.test.mjs](ux5-source-recovery.test.mjs)，**PG** 是 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)，**1440** 是 [decision-layout.test.mjs](../../../apps/admin/tests/decision-layout.test.mjs)。

## 子流程差異

| 流程與步驟 | 修改前 | 本卡處理 | 證據 |
| --- | --- | --- | --- |
| A-1 接收並比對事件 | 已符合 | 未改 | SUB `a_n01` |
| A-2 看得出未分派件、負責人與期限 | 缺（G10） | 清單新增負責人、分析師、期限與下一步。受阻的案件排最前，結案的排最後 | V5 `the_queue_names_the_owner`、`stopped_work_leads_the_queue`；SCR 第 1 例 |
| A-3 看方向、假設、風險與來源時點 | 缺（G8） | 候選報告帶出簽署證據所載的方向、假設、風險與適用時間 | V5 `a_usable_report_shows_what_it_supports` |
| A-4 延續同一研究工作 | 已符合 | 未改 | SUB `a_n01` |
| A-E01 來源未上架或投資公司不符 | 需修改（G5） | 模型來源被拒也留下隔離回執與稽核，並寫明由誰修正。修正後以原事件進案，只建一案 | SUB `a_e01`（三例）；SCR 第 3 例 |
| B-1 相同內容只新增回執 | 需修改（G11） | 每次重送的回執保有自己的時間，可在來源現況查得。案件版本與研究不變 | V5 `each_resend_adds_a_receipt` |
| B-2 不同內容隔離，不覆蓋原稿 | 已符合 | 未改 | SUB `b_n01` |
| B-3 查詢原事件 | 缺（G4） | 新增 `query_source`，只查詢並記錄，不處置衝突 | V5 `the_original_event_can_be_queried`；SCR 第 7 例 |
| B-4 採用經核驗版本 | 缺（G3） | 新增 `adopt_version`。只有來源確認、且不早於目前版本者可採用。被取代的版本完整保留 | V5 `a_confirmed_version_is_adopted`、`only_a_version_the_source_confirms`；PG `an_adopted_version`；SCR 第 6 例 |
| B-E01 查詢結果未知 | 已符合；已對客影響缺（G2） | 維持阻擋，顯示查詢時間並可續查。已對客影響另列 | V5 同 B-3；SUB `b_e01`；SCR 第 7、9 例 |
| C-1 顯示缺少哪份資料 | 已符合（DEV-11） | 另提供逐件附件狀態，缺件與查詢未完成分開 | V5 `the_status_view_tells_missing_from_unknown` |
| C-2 要求補齊具體項目 | 缺（G7） | 要求可逐項列出欄位、資料期、引用與回覆時間。畫面強制填寫項目與時間 | V5 `missing_items_are_named`；SCR 第 5 例 |
| C-3 新資料新增版本，不回填時點 | 已符合 | 採版後，原時點仍留在被取代的版本 | V5 同上 |
| C-4 重驗後回研究，或不採用 | 不採用缺 | 新增 `decline`，終態不可重開，只能由新事件再開始 | V5 `a_declined_case_has_a_clear_end` |
| C-E01 撤銷且曾對客 | 需修改（G1）、缺（G2） | 來源通知由背景工作自動入案。撤銷後不能再寫稿、凍結、簽署或發布。列出發布件與受眾並連到發布詳情 | V5 `a_withdrawn_source_stops`、`a_withdrawal_after_publication`、`a_source_notice_closes`；SUB `c_e01`；SCR 第 10 例 |
| D-1 列可用報告及適用時間 | 缺（G8） | 同 A-3，並列出不適用者的狀態 | V5 `a_usable_report`、`an_excluded_report` |
| D-2、D-3 逐項比對後引用或補研 | 已符合 | 引用時一併留存支持範圍 | V5 `a_usable_report` |
| D-4 既有簽署不涵蓋新決策 | 已符合 | 畫面明示引用不等於簽署 | SUB `d_n01`；SCR 第 11 例 |
| D-E01 方向相反或假設過期 | 缺（G9） | 列出被排除的報告與原因，直接指定引用時也回具體原因。原報告閱讀資格不變 | V5 `an_excluded_report`；SUB `d_e01` |

## 畫面狀態差異

| 畫面 | 狀態 | 修改前 | 本卡處理 | 證據 |
| --- | --- | --- | --- | --- |
| S05.1 | 可檢視 | 需修改，缺負責人、期限、下一步 | 七欄清單與案件摘要列 | SCR 第 1 例；1440 |
| S05.1 | 來源衝突 | 需修改，用語為「異 hash 隔離」 | 顯示「來源衝突」與處置人 | SCR 第 1、12 例 |
| S05.1 | 沒有待辦／收件失敗 | 需修改，兩者只有文字差異 | 掛共用狀態元件。失敗時保留舊資料並標時點，遇拒絕存取則清除 | SCR 第 2 例 |
| S05.1 | 事件已更新 | 已符合；離開畫面會遺失草稿 | 草稿、篩選與捲動位置跨畫面保留，並比較版本 | SCR 第 4 例；REC |
| S05.2 | 待來源補齊 | 缺 | 共用「退回補正」狀態，列缺項與要求時間，不提供代填 | SCR 第 5 例 |
| S05.2 | 原事件查無 | 需修改 | 與逾時分開，提示不可自行建立來源事件 | SCR 第 6 例 |
| S05.2 | 衝突解決 | 需修改，只能維持原版 | 顯示採用版本、決定人、理由與被取代的版本 | SCR 第 6 例 |
| S05.2 | 來源撤銷 | 需修改，沒有對客影響 | 終態列影響與發布件。查不到時明示尚未查明 | SCR 第 10 例 |

採版與不採用都屬不可逆處置，送出前會先列影響對象、版本、生效時間與後果。取消則不送出（SCR 第 6 例）。

## 完成條件對應

| 條件 | 證據 |
| --- | --- |
| 事件與研究工作唯一連結，責任人明確 | SUB `a_n01`；V5 `the_queue_names_the_owner` |
| 相同事件不重複研究、不重複推播 | SUB `b_n01`；V5 `each_resend_adds_a_receipt`，逐項比對十種資料筆數 |
| 內容衝突有核驗結論 | V5 `a_confirmed_version_is_adopted`、`the_original_event_can_be_queried` |
| 只把目前仍可支持的決策送覆核 | V5 `a_withdrawn_source_stops`。依舊版完成覆核的草稿，採版後設定發布範圍會被拒（409 `decision_version_changed`） |
| 過期和撤銷均有清楚終態 | V5 `a_source_notice_closes`（過期、撤銷各一例） |
| 可共用者一次形成研究，多名會員引用 | SUB `d_n01`；[test_ux5_shared_research_support.py](test_ux5_shared_research_support.py) |
| 不能把同標的當足夠依據 | V5 `an_excluded_report`；SUB `d_e01` |
| 時效由研究主管核定 | V5 `the_queue_names_the_owner`。系統不推算期限，未核定時顯示「待核定」 |

## 限制與待核定

- **時效規則**（BIZ-RES-01）仍待核定，自動分派規則也是。本卡只記錄研究主管對個案的核定。
- **採版權限**：設計寫「授權分析師」。本卡沿用既有衝突處置規則，由研究主管執行。「維運」查詢原事件的角色也未核定，目前由案件負責的分析師或研究主管操作。
- **補件要求**：API 仍接受沒有項目的舊格式，因為已合併的 v4 案例與 Windows 驗收腳本使用它。畫面不允許這樣送出。這一點只部分滿足 G7。
- **會員案件交研究後不能換版**，因為會員研究包綁定原摘要。此時只能維持原版，或不採用並由來源建立新事件。
- 來源權威、會員歸屬與證據都是合成替身。真實 Pantheon 查詢與撤銷通知尚未接線，正式部署也還沒有排程來源通知工作。
- 本機依規定不能開瀏覽器，1440 版面案例在本機列為略過，由 hosted CI 以 Chrome 執行。Windows 驗收環境的真實瀏覽器驗收待合併後補跑。


## 執行結果

產品程式最後一次變更在 `7f1f39d94249e76ec83a134187903e88b70962da`，其後只更正本文。候選 SHA 以 PR #563 的 head 與 handoff 紀錄為準。

| 檢查 | 版本 | 結果 |
| --- | --- | --- |
| hosted `ux5-uat`，含 Chrome 1440×900 與 1280×800 | `7f1f39d9`，[run 51689653435](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51689653435) | Node／DOM 3432 通過、0 失敗、0 略過。三個畫面狀態都沒有橫向溢出 |
| hosted PostgreSQL 16 | `7f1f39d9`，同上 | 56 檔 1487 案，0 失敗、0 略過。其中決策模組 68 案 |
| hosted `qa` 全套，含 V5 的 19 案 | `1b6da860`，[run 51683671962](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51683671962) | 322 通過 |
| hosted 全部模組套件 | `1b6da860`，同上 | 只有 `test_ux5_host_registration.py` 的 4 案失敗，因為路由清單未列入新的讀取操作。`7f1f39d9` 已修正，該檔 23 案在本機與 PostgreSQL job 都通過 |
| 契約、產生器一致性、文件、SQL、公開版本庫、TypeScript | 本機 | 全部通過 |

實作期間以測試先重現、再修正的缺陷有兩項，都在 SCR：

- 「查詢原事件」本身結果未知時，查回原筆後不能重送，案件會卡住（第 9 例）。
- 只查詢、沒有輸入內容時，離開會誤問是否保留草稿（第 8 例）。

重現命令：

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
python -m pytest -q qa/test_ux_v5_decision.py tests/modules/decision
node --test tests/modules/decision/ux5-*.test.mjs
npm run build --prefix apps/admin && node --test apps/admin/tests/decision-layout.test.mjs   # 需要 Chrome
```

尚未執行：Windows 驗收環境的真實瀏覽器驗收，以及合併後在 merge SHA 重跑的驗收。
