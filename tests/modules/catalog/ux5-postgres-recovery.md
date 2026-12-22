# UX5-CATALOG-DEV-9｜型錄上架審查持久化驗證

母卡 [UX5-CATALOG](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 的交付、相依與外部驗收不變。接回位置是 `runtime.catalog_repository`，作為 UC-02 風險更版、重評與恢復的持久化基礎。欄位對應、錯誤碼與身分缺口見[儲存契約](../../../database/proposals/ux-v5/catalog/catalog-persistence-contract.md)。

## 版本與範圍

- 基準為 `origin/dev@04403a03`。開工時與同步後都查過，型錄目錄沒有 PostgreSQL 實作。
- 受測的產品碼、SQL 與測試為 `3901c46e`，後續提交只加文件。候選完整 SHA 以 PR head 與 handoff 為準。Claude 為 owner，Antigravity2 獨審。
- 只新增五個檔案：[repository](../../../apps/api/src/modules/catalog/postgres_repository.py)、[SQL 提案](../../../database/proposals/ux-v5/catalog/catalog-persistence.sql)、儲存契約、[測試](test_ux5_postgres_recovery.py)與本文。未改任何既有檔案。

## 逐項驗收

案例均在上述測試檔。這是新功能，沒有舊版缺陷可重現，改以下節的破壞測試確認案例有效。

| 驗收項 | 案例 | 實測結果 |
| --- | --- | --- |
| `is_fake` 為 False，可由現有接點注入 | `test_registered_routes_recover_*`、`test_repository_is_real_*` | 正式模式下經未修改的 `plugin.register` 掛載，M05 的三個 PostgreSQL repository 同時使用。錯誤角色、特權登入、斷線、未知租戶與無效參數均拒絕建構。 |
| 重啟後一致，同鍵回原回應與原 ETag | `test_registered_routes_recover_*`、`test_source_offset_digest_*` | 兩個不同程序各送一次簽章收件、三段審查與暫停。第二次全部標示重播，狀態碼、ETag 與回應位元組相同，六張表筆數不變（含稽核與 outbox）。 |
| 維持原錯誤碼，並行只成立一筆 | `test_every_refusal_keeps_*`、`test_concurrent_*`（5 案） | 同一組 18 個命令分別對記憶體版與 PostgreSQL 執行，結果、錯誤碼、歷史、會員目錄與稽核順序全部相同，涵蓋 9 種錯誤碼。並行首次收件（同鍵、同事件異鍵、同來源版本）只有一筆快照與一筆事件。 |
| 寫入失敗整筆回滾，拒絕稽核獨立留存 | `test_failed_write_*`（4 案）、`test_denial_inside_*`、`test_only_a_denial_audit_*` | 在稽核、outbox、outbox 提交時與原回應注入失敗，以不回滾的 sequence 證明已觸發。收件與審查都完整回復，原鍵重試成功。`review` 內部的拒絕留下一筆稽核，其餘不變，且沒有等到鎖逾時。 |
| RLS 與租戶綁定，來源不可改寫，審查只能追加 | `test_tenants_are_isolated_*`、`test_source_rows_are_immutable_*`、`test_callback_cannot_*`（5 案） | 不帶租戶條件的 SQL 只見本戶資料，跨戶新增與跨戶審查參照被拒。18 個固定欄位逐一更新、三張表刪除、審查與原回應更新，模組角色與特權連線都被拒。 |
| 託管 CI 實際執行並列出案例數 | `cluster` fixture | 執行後印出 `UX5-CATALOG-DEV-9: <數量> cases executed on PostgreSQL <版本>`。託管環境缺 PostgreSQL 16 以上時直接失敗，不會略過。結果待 handoff 後的同版 CI。 |
| 既有測試全數通過，同候選獨審 | 見「重跑與結果」 | 既有測試通過。獨審待 Antigravity2。 |

另有案例確認：相同時刻但不同時區位移的重送仍判為異內容（`test_source_offset_digest_*`）、不同操作人可用相同的鍵（`test_one_client_key_*`）、未登記身分不會被補造（`test_unregistered_identities_*`）、稽核與事件共用關聯 ID（`test_audit_and_event_*`）、讀取不混用兩次提交（`test_reader_never_*`）、無法存入的內容不外洩（`test_content_postgresql_*`）。

## 破壞測試

逐一移除保護後重跑本檔，每次都還原：

| 破壞 | 失敗案例數 |
| --- | ---: |
| 移除租戶鎖 | 5（全部並行案例） |
| 命令內的拒絕改走完整交易 | 3 |
| 移除提交前的讀回比對 | 5 |
| 來源時間改以 UTC 還原 | 1 |
| 讀取改為 READ COMMITTED | 1 |
| outbox 直接用呼叫端的鍵 | 1 |
| 移除操作人登記檢查 | 1 |
| 未登記者的拒絕仍連到 `core.actor` | 1 |
| 不統一關聯 ID 大小寫 | 1 |
| 原回應改用 `jsonb` | 1 |
| RLS 不檢查寫入 | 1 |
| 審查外鍵不帶租戶 | 1 |
| 移除快照固定欄位 trigger | 1 |

## 重跑與結果

環境為 Python 3.12.3、psycopg 3.3.9 與 pgserver 的暫存 Unix socket 叢集（PostgreSQL 16.2）。依序套用全部正式 migrations、M05/002、本提案及 M05 另外三份提案，每個案例使用獨立測試庫。未讀取外部 DSN。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -ra tests/modules/catalog
python3 -m pytest -q -ra qa/test_ux_v4_catalog.py qa/test_catalog_counts.py
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/check_public_repository.py
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 開工前 `tests/modules/catalog` | 81 | 0 | 0 |
| 本版 `tests/modules/catalog` | 108 | 0 | 0 |
| 其中新增的 PostgreSQL 案例 | 27 | 0 | 0 |
| 上列兩個 QA 檔 | 19 | 0 | 0 |

四支檢查程式均退出 0。`validate_sql.py` 不含提案目錄，本提案由上述叢集實際套用。

## 未驗項目

- 同版託管 CI、獨審與 merge 由原流程收錄。審查時請在 `tests/modules/catalog/` 的紀錄核對案例數為 27、略過數為 0。
- 身分、簽章金鑰與決策研究服務是合成替身。未連正式資料庫或 Pantheon，未做部署、還原演練與容量量測。
- 整合身分的登記流程、收據清理與正式 migration 編號仍待決定，見契約。正式畫面接線與母卡驗收不在本卡範圍。
