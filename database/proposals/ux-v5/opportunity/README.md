# UX5-OPPORTUNITY 持久化提案

[source-case-facts.sql](source-case-facts.sql) 延伸 [M10 來源政策提案](../../M10/002_source_policy_recovery.sql)，只增加欄位、狀態值與一張聯絡紀錄表。正式 migration 編號由資料 steward 指定。

| 內容 | 原因 |
|---|---|
| 規則的 `data_fields`、`sample_review`、`return_reason`，狀態增加 `sample_failed`、`submitted` | S11.3 的資料用途、抽樣與退回 |
| 決策的 `checks`、`facts`、`history`、`linked_opportunity_id` | S11.1 的逐條結果、等待後重評、事件接回未結或已結束的原案 |
| 決策的 `prior_opportunity_id` | S11.2 拒絕後的新要求建新週期並連原案。結束原因與時間讀原案，不另存副本 |
| 分派的需求確認、再接洽、撤回、到期日更正與分類更正 | S11.2，以及 UC-11-D-E01、E-E02、E-E03 |
| `crm.source_contact` | 每次聯絡各自留存 |

本機只做語法解析，沒有在 PostgreSQL 執行，也沒有 production repository。合成環境使用記憶體或 SQLite adapter。
