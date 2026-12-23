# UX5-PRICING-DEV-14｜服務方案版本與承接容量的 PostgreSQL 儲存

原卡為 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md)，接回位置是 W01、UC-13-A 與 S13.1。本卡承接 [DEV-13 的規則](ux5-plan-versions.md)，交付 [plan_repository.py](../../../apps/api/src/modules/pricing/plan_repository.py)、[資料表提案](../../../database/proposals/ux-v5/pricing/plan-versions.sql)、[儲存契約](../../../database/proposals/ux-v5/pricing/plan-persistence-contract.md)、[測試](test_ux5_plan_persistence.py)及本紀錄。目前沒有呼叫端，正式 migration 與 [plans.py](../../../apps/api/src/modules/pricing/plans.py) 未改。

## 開工查證

查證版本為 `origin/dev@16cd38f41c0a7c6cec2f7be5cfb6b5023ba0352c`，包含 DEV-13 的 `441ac1e8`。

- 以 `service_plan`、`PlanRepository`、`plan_repository` 搜尋整個版本。只有 DEV-13 的契約提到儲存待補，沒有資料表、repository 或呼叫端。
- `plans.py` 沒有定義儲存介面，因此在 `plan_repository.py` 定義最小介面。
- `plans.py` 的契約可以持久化，不需要停下。`Plan` 載入時無法辨識繞過 `decide` 的資料，這是 DEV-13 已記載的限制，由儲存層在寫入前重跑命令、讀回時比對證據表來處理。

## 驗收對照

案例都在 [test_ux5_plan_persistence.py](test_ux5_plan_persistence.py)，測試名省略 `test_`。結果以下節的 hosted 實跑為準。

| 驗收項 | 修改位置 | 測試 |
|---|---|---|
| 1 核實 dev 尚無正式儲存 | 見「開工查證」 | 不適用，內容核對 |
| 2 新連線與新程序讀回各版本、成本依據、容量核准與歷程 | `_restore`、`_Reader.load`、`_Reader.history` | `a_new_process_reads_*`：另開程序逐版比對九個狀態與歷程，`current`、`contracted` 的判定也相同 |
| 3 歷史不可改寫或刪除，生效版可追溯到核准 | 三張證據表的觸發器與授權、`_follows` | `stored_history_cannot_*`、`only_one_named_command_*`（9 案）、`a_state_that_disagrees_*`（4 案）、`the_effective_version_traces_*` |
| 4 同鍵同內容回原收據且只寫一次，異內容遭拒 | `_Transaction.replay`、`uq_pricing_plan_command_key` | `same_key_returns_*`（異內容、異版本、異操作、異方案、異人都拒絕）、`same_key_at_the_same_time_*`、`a_resent_decision_*`、`a_quote_and_a_plan_may_share_a_key` |
| 5 兩個連線只有一個成功，失敗交易全部回滾 | `PostgresPlanRepository.write`、`_advance` | `two_connections_on_one_version_*`（4 案）、`two_plans_at_the_same_time_*`、`a_failure_at_any_step_*`（10 案，含延遲到提交時才失敗）、`serialization_retry_is_bounded_*` |
| 6 跨租戶遭拒，特權或缺權限時拒絕啟用 | `_session`、四表的強制 RLS | `tenants_cannot_*`、`a_privileged_or_underprivileged_*`（14 案，啟動時與執行中都拒絕） |
| 7 資料庫中斷時回報不可用，不回落到記憶體 | `_session`、`write`、`read` | `a_stopped_server_*`（實際停止再重啟）、`a_connection_lost_*`、`an_unknown_commit_outcome_*` |
| 8 PostgreSQL 16 以上實跑且零略過，既有回歸通過 | CI 的 Module test suites | 見「執行結果」 |

其他案例：同一方案名稱版本或核決原件不能跨方案重用（`an_offer_version_*`）、無法保存的文字回 422 而非誤報中斷（`text_without_*`）、兩份提案的套用順序與授權互不影響（`the_two_pricing_proposals_*`）、稽核與事件不含條款內容（`audit_and_outbox_*`）。

**模擬範圍。** 金額、核定、人員與稽核鏈前筆雜湊都是合成值。命令處理端尚未存在，測試以 `handle()` 依契約順序呼叫正式 repository 與 `Plan` 命令。資料表、角色與 RLS 使用正式 0001–0004 及本提案，沒有另造資料表。提交結果未知一例以替換 `Transaction.__exit__` 在真實提交後拋錯來模擬。

## 執行結果

[PR #471](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/471) 先推送失敗版，再推送實作。兩版的測試與 `plan-versions.sql` 相同。環境為 GitHub Actions、Python 3.12.16、psycopg 3.3.9、**PostgreSQL 18.7**，由 `contracts-and-documentation` 的 Module test suites 執行 `python -m pytest -q -p no:cacheprovider tests/modules/pricing/`。

| 版本 | 實跑的資料庫案例 | pricing 通過 | 失敗 | 略過 |
|---|---:|---:|---:|---:|
| 失敗版 `a3ffb58e04f4f8236a37f4075c0828aea9eb7a85`（[job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51341146016/job/158612445332)，checkout `88cb95e7`） | 60 | 402 | 59 | 0 |
| 實作版 `f7692aa652f7d00644f6784728c9ca1b4421139d`（[job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51341634002/job/158614112595)，checkout `6d35749f`） | 60 | **461** | **0** | **0** |

- 失敗版的介面存在但固定回 503，59 例都因缺少儲存行為而失敗，沒有缺套件或 fixture 錯誤。未失敗的一例只檢查兩份 SQL 提案的套用與授權。
- 461 例包含既有報價的 PostgreSQL 案例，在該 job 也沒有略過。實作版的另外兩個 job（`ux5-uat`、`database-runtime-and-isolation`）都成功。
- 日誌以 `[plan persistence] PostgreSQL <版本>: <數量> database cases ran` 印出伺服器版本與實跑數。在 GitHub Actions 找不到 PostgreSQL 16 以上時案例會失敗，不會略過。
- 中間版 `a0901523` 的 [CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51341245777) 失敗，原因是契約連到尚未建立的本紀錄，在文件檢查就停止，沒有跑到模組測試。`f7692aa6` 補上本檔後通過。
- 實作版之後只改本紀錄。候選完整 SHA 與同版 CI 見 handoff 及 PR head。

本機檢查依協作規範 §0.7 不啟動 PostgreSQL 伺服器：

| 命令（`PYTHONPATH=.:apps/api/src`，Python 3.12.3） | 結果 |
|---|---|
| `python3 -m pytest -q -rs -p no:cacheprovider tests/modules/pricing` | 369 通過、92 略過。略過的都是限 hosted 的資料庫案例 |
| `validate_contracts.py`、`validate_sql.py`、`validate_docs.py`、`check_public_repository.py`、`git diff --check` | 全部退出 0 |
| PostgreSQL 16.2 離線單使用者模式套用 0001–0004 與兩份提案，先後順序各一次，另單獨套用本提案 | 全部成功。此模式不能證明 RLS 或併發 |

## 未驗與接續

- 資料庫案例實跑在 18.7。16 只驗過 DDL 套用，因為 CI 唯一的 PostgreSQL 16 工作不執行 pytest。
- 正式稽核鏈服務、真實核決來源、正式部署、容量與鎖等待都未驗證。
- 合併後接回 UX5-PRICING，下一段是方案命令的 HTTP 與 S13.1 畫面，項目見[儲存契約](../../../database/proposals/ux-v5/pricing/plan-persistence-contract.md)。報價接受的銜接仍等 UX5-SUBSCRIPTION。原卡相依與全部驗收保留。
- 尚無呼叫端也未套用 migration，回退只需移除本卡五個檔案。
