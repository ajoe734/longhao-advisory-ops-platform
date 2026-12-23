# UX5-PRICING-DEV-14｜服務方案版本與承接容量的 PostgreSQL 儲存

原卡為 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md)，接回位置是 W01、UC-13-A 與 S13.1。本卡承接 [DEV-13 的規則](ux5-plan-versions.md)，交付 [plan_repository.py](../../../apps/api/src/modules/pricing/plan_repository.py)、[資料表提案](../../../database/proposals/ux-v5/pricing/plan-versions.sql)、[儲存契約](../../../database/proposals/ux-v5/pricing/plan-persistence-contract.md)、[測試](test_ux5_plan_persistence.py)及本紀錄。目前沒有呼叫端，正式 migration 與 [plans.py](../../../apps/api/src/modules/pricing/plans.py) 未改。

## 開工查證

查證版本為 `origin/dev@16cd38f41c0a7c6cec2f7be5cfb6b5023ba0352c`，包含 DEV-13 的 `441ac1e8`。

- 以 `service_plan`、`PlanRepository`、`plan_repository` 搜尋整個版本。只有 DEV-13 的契約提到儲存待補，沒有資料表、repository 或呼叫端。
- `plans.py` 沒有定義儲存介面，因此在 `plan_repository.py` 定義最小介面。
- `plans.py` 的契約可以持久化，不需要停下。`Plan` 載入時無法辨識繞過 `decide` 的資料，這是 DEV-13 已記載的限制，由儲存層在寫入前重跑命令、讀回時比對證據表來處理。

## 執行結果

hosted CI 執行中，結果待補。
