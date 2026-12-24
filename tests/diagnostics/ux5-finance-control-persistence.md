# UX5-LEDGER-DEV-9｜M14 財務控制 PostgreSQL 約束實測

接回 [UX5-LEDGER](../../project/ux-v5-workpackets/UX5-LEDGER.md) W01 至 W05 的正式儲存部分。欄位對應、接回事項與待核定項目見[儲存契約](../../database/proposals/ux-v5/ledger/finance-control-persistence-contract.md)。

**M14 尚未持久化。** 本卡只交付[補充 SQL](../../database/proposals/ux-v5/ledger/finance-control-persistence.sql) 與約束實測，不代表母卡驗收通過。

## 版本與範圍

- 分支 `claude/ux5-ledger-dev-9`，基準 `29606ee5d2efe97417c6bfcf10a3a79cdc881996`。
- 受測的 SQL、測試與契約為 `0c044f8ac98f6c5cfd9eb23f27da7250cfa50aa6`，之後的提交只加入本文。候選完整 SHA 以 handoff 與 PR head 為準。
- 只新增四個檔案：補充 SQL、儲存契約、[測試](test_ux5_finance_control_persistence.py)與本文。finance_control 模組、共用 migration、M14/001 及 UX5-REFUND 的檔案都沒有改動。

## 做法

- 每次執行都用 `initdb` 建立一次性的 PostgreSQL，只開私有 Unix socket，沒有 TCP，不讀環境 DSN。每個案例使用獨立資料庫。
- 應用連線是 `longhao_m14` 的非特權成員，受 RLS 限制。
- 測試資料由正式 `FinanceControlService` 以合成身分與替身供應商產生，涵蓋 `StoreState` 的每個集合。寫入資料表的 SQL 是測試程式，因為正式 repository 還不存在。
- 找不到 PostgreSQL 16 以上，或以 root 執行時，測試會**失敗**，不會略過。

## 驗收對照

| 驗收項 | 案例 | 結果 |
| --- | --- | --- |
| 契約逐項對應 `StoreState` | `test_contract_lists_every_collection_with_one_status` | 37 個集合各出現一次，名稱與程式一致 |
| 依序套用全部成功 | `test_applies_in_order_and_keeps_the_central_database_checks` | 空資料庫依序套用成功，再執行中央種子資料與 `database/tests` 三個檔案也通過。另在已有資料的資料庫套用成功。缺 M14/001 時中止 |
| 退款意圖可讀回且只能用一次 | `test_intent_*`、`test_two_connections_consume_one_intent`、`test_refund_must_match_its_intent`、`test_reserved_key_*`、`test_reserving_a_key_races_*` | 重連後鍵、原文、摘要、付款與製單人都相同。第二次使用、內容不符、只寫退款不消耗意圖，都被拒絕 |
| 同一供應商鍵只留一筆，未知結果不變 | `test_resending_with_the_same_provider_key_keeps_one_refund`、`test_provider_key_is_fixed_and_belongs_to_one_refund`、`test_unknown_outcome_is_unchanged_after_a_server_crash` | 重送只更新原列。強制終止資料庫再啟動後，仍為 `reconciliation_required`，原鍵、金額與版本不變 |
| 兩個連線同鍵只有一筆成功 | `test_same_dedup_key_on_two_connections_succeeds_once` | 退款、收入批次、結算匯入、結算交易、認列、意圖、回呼與命令收據共八種。先確認第二條連線正在等待，再提交或回滾第一條。提交時第二條被唯一約束拒絕，回滾時第二條成功 |
| 金額與幣別一致 | `test_amounts_and_currency_are_exact_at_the_declared_scale`、`test_finer_amounts_are_rounded_silently_so_the_adapter_must_compare` | 14 位整數加 6 位小數的上限值與最小值都一致，涵蓋 TWD、USD、JPY |
| 中途失敗全部回滾 | `test_failure_midway_leaves_nothing` | 在業務、意圖、稽核、outbox、收據寫入後及提交時各失敗一次，八張表筆數不變，之後重做成功 |
| 新表強制 RLS | `test_new_tables_are_exactly_the_listed_ones_and_force_rls`、`test_other_tenants_missing_tenant_and_other_roles_are_refused` | 十一張新表都強制 RLS。其他租戶與未設定租戶時讀到零列，寫入遭拒。M12 角色也遭拒 |
| 全集合讀回 | `test_every_collection_survives_a_server_crash` | 單一交易寫入全部集合，強制終止並重啟後，由新連線逐欄比對一致。稽核由管理連線核對筆數，因為 M14 沒有讀取權 |

## 反例

SQL 先於測試寫成，因此以移除約束的方式確認案例確實會失敗。以下都在暫存副本執行。

| 改動 | 所選案例結果 |
| --- | --- |
| 完全不套用補充 SQL | 27 失敗、45 錯誤、1 通過。通過的是只讀契約文件的案例 |
| 移除供應商鍵不可更改的觸發器 | 1 失敗，舊鍵可被覆寫 |
| 移除未知結果必須有供應商鍵的檢查 | 1 失敗 |
| 移除結算交易唯一索引 | 2 失敗，同一交易可由另一批次再入帳 |
| 移除結算檔唯一索引 | 2 失敗 |
| 移除意圖單次使用觸發器 | 5 失敗 |
| 移除提交時的意圖消耗檢查 | 4 失敗 |
| 移除退款鍵的交易鎖 | 2 失敗，保留與使用同一鍵可同時成功 |
| 移除原文摘要檢查 | 1 失敗 |
| 移除意圖內容不可改的觸發器 | 4 失敗 |
| 移除分錄改掛匯出的限制 | 1 失敗 |
| 移除 FORCE RLS | 1 失敗 |
| 讀取政策改為不分租戶 | 11 失敗 |
| 金額改為兩位小數 | 4 失敗 |
| 清空分配順序 | 1 失敗，讀回順序不同 |

過程中發現原本驗證意圖不可改寫的案例太弱，移除觸發器仍通過。已改為在結案的同時改寫內容，上表為修正後的結果。

## 命令與結果

工作樹根目錄，Python 3.12.3、pytest 9.2.0、psycopg 3.3.9，pgserver 0.1.4 隨附的 PostgreSQL 16.2。

```bash
export PYTHONPATH=.:apps/api/src
python3 -B -m pytest -q -rs -p no:cacheprovider tests/diagnostics/test_ux5_finance_control_persistence.py
python3 -B -m pytest -q -rs -p no:cacheprovider tests/modules/finance_control
python3 -B -m pytest -q -rs -p no:cacheprovider tests/modules/refund
python3 -B scripts/validate_docs.py
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/check_public_repository.py
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 本卡 PostgreSQL 案例 | 73 | 0 | 0 |
| `finance_control` 回歸 | 53 | 0 | 0 |
| `refund` 回歸 | 4 | 0 | 0 |

四支檢查程式都退出 0。`validate_sql.py` 不含提案檔，補充 SQL 另以 pglast 解析通過，並由上述案例實際套用。

## CI 是否選入

**沒有。** [ci.yml](../../.github/workflows/ci.yml) 的模組測試只跑 `tests/modules/*/`，不含 `tests/diagnostics`。`database-runtime-and-isolation` 只驗正式 migrations 與種子資料，不套用提案。因此 hosted CI 綠燈**不能**當作本卡 PostgreSQL 案例的證據，審查時請用上面的第一個命令重跑。

## 未驗項目

- 只在 PostgreSQL 16.2 執行過，未在 hosted runner 或其他 16.x 執行。
- 正式 repository、HTTP 路徑、重試與組裝都不存在，未驗。
- 鎖等待、容量、既有正式資料回填與降版未測。
- 沒有連接正式環境、真實金流或會計系統。
