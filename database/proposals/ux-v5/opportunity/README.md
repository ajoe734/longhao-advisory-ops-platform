# UX5-OPPORTUNITY 持久化提案

[source-case-facts.sql](source-case-facts.sql) 延伸 [M10 來源政策提案](../../M10/002_source_policy_recovery.sql)，只增加欄位、狀態值與一張聯絡紀錄表。正式 migration 編號由資料 steward 指定。

| 內容 | 原因 |
|---|---|
| 規則的 `data_fields`、`sample_review`、`return_reason`，狀態增加 `sample_failed`、`submitted` | S11.3 的資料用途、抽樣與退回 |
| 決策的 `checks`、`facts`、`history`、`linked_opportunity_id` | S11.1 的逐條結果、等待後重評、事件接回未結或已結束的原案 |
| 決策的 `prior_opportunity_id` | S11.2 拒絕後的新要求建新週期並連原案。結束原因與時間讀原案，不另存副本 |
| 分派的需求確認、再接洽、撤回、到期日更正與分類更正 | S11.2，以及 UC-11-D-E01、E-E02、E-E03 |
| `crm.source_contact` | 每次聯絡各自留存 |

在安裝 pgserver 的環境，從倉庫根目錄執行 `python3 tests/modules/crm/verify_opportunity_proposal.py`。單使用者 PostgreSQL 依序套用正式 migrations、合成 seed、M10 的兩份提案及本提案，驗證合法聯絡、禁止自審、資料欄位型別、暫緩期限與未來時間限制。此檢查沒有啟動監聽服務。合成 CRM 使用記憶體或 SQLite，尚未驗證正式 PostgreSQL repository、RLS 或併發。
