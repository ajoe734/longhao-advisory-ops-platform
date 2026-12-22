# UX5-CATALOG-DEV-10｜型錄儲存在 M05 正式宿主的重啟與原收據驗證

母卡 [UX5-CATALOG](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 的交付、相依與外部驗收不變。本卡沿用 DEV-9 的[型錄儲存](../../../apps/api/src/modules/catalog/postgres_repository.py)與[拋棄式測試庫](test_ux5_postgres_recovery.py)，確認它裝進 M05 正式宿主後，經簽章 HTTP 的行為仍然正確。

**結果：型錄儲存未發現缺陷，產品碼沒有修改。** 本卡只新增[測試](test_ux5_postgres_host.py)與本文。`pantheon_intake/plugin.py` 及其他共用檔也沒有需要回報的反例。

## 版本

- 基準為 `origin/dev@6449b1bd`，已確認包含 `29a5d294f3cb04375770a1fa3c60c6164d3b54be`（DEV-9）。
- 受測版本為 `9263ab0fff1a0e20041f471ad3e63d61bf5edecb`，其後的提交只加本文。候選完整 SHA 以 PR head 與 handoff 為準。
- Claude 為 owner，Antigravity2 獨審。

## 首次結果

先只寫重啟讀回與原收據重送兩案，對未修改的 `6449b1bd` 產品碼執行：

| 執行 | 原收據重送 | 重啟讀回 |
| --- | --- | --- |
| 第一次 | 通過 | 重啟前後的比對全部通過，之後因測試寫錯欄位而失敗（`KeyError: 'risk_snapshot'`，API 的欄位是 `risk_level`） |
| 更正測試欄位後 | 通過 | 通過 |

這次失敗出在測試本身，不是儲存缺陷。兩案保存於提交 `3b1ec42e`。後補的 8 案首次執行即全部通過。

## 逐項驗收

| 驗收項 | 案例 | 實測結果 |
| --- | --- | --- |
| 真實 PostgreSQL 儲存注入，走正式 HTTP 路由 | 全部 10 案 | `runtime.catalog_repository` 是 `PostgresCatalogRepository`，經未修改的 `plugin.register` 與 `create_app`，以 production 模式掛載。資料列另由資料庫擁有者連線直接核對。 |
| 重建後讀回相同版本、審查結果與來源沿革 | `test_rebuilt_host_reads_back_*` | 第一個程序送出三個來源版本：已核准、風險調高待審、隔離。程序結束後，另一個程序只做讀取，列表、詳情、沿革與 ETag 全部相同。 |
| 同鍵重送得到原收據，稽核與 outbox 不增加 | `test_rebuilt_host_answers_*` | 新程序重送 7 個命令，狀態碼、ETag 與回應位元組相同，並標示為重播。六張表逐列相同，不只筆數相同。 |
| 同鍵異內容遭拒，資料庫不變 | `test_same_key_with_other_content_*` | 收件與審查都回 409 `idempotency_payload_mismatch`。換新鍵送同一事件的不同內容，回 409 `catalog_event_payload_mismatch`。每次拒絕後六張表逐列不變。 |
| 兩個宿主並行審查只成功一筆 | `test_two_hosts_reviewing_*`（2 案） | 先占住租戶鎖，確認兩個請求都在排隊才放行。結果一筆 200，另一筆 412 `stale_version` 並附目前版本 2，落敗的一筆沒有留下資料。兩案為同一動作，以及產品核對對上暫停。 |
| 錯誤簽章、跨租戶與無權限均遭拒 | `test_bad_signatures_*`、`test_other_tenants_*`、`test_callers_without_permission_*` | 7 種錯誤簽章與重用 nonce 都回 401，六張表不變。他租戶身分在本宿主回 403，在他租戶自己的宿主查本租戶型錄回 404。角色不符回 403，只新增拒絕稽核。 |
| 連線失敗明確報錯，不退回記憶體 | `test_unreachable_database_*`、`test_connection_lost_*` | 資料庫拒絕新連線時，讀取、收件、審查與拒絕稽核都回 503 `catalog_persistence_unavailable`，回應不含庫名、帳號或驅動訊息。此時不能建立新儲存，M05 缺少型錄儲存也不掛載。審查途中切斷連線時整筆不成立，恢復後用原鍵可成功。 |
| 既有回歸通過 | 見「重跑與結果」 | 全部通過，0 略過。 |

## 測試替身

| 埠 | 使用的實作 |
| --- | --- |
| 型錄、研究候選、決策儲存 | 真實 PostgreSQL 儲存，套用正式 migrations 與既有提案 |
| 身分驗證 | 替身：bearer 值對應固定的合成身分 |
| 簽章驗證 | 沿用 `FakeWebhookSignatureVerifier` 的 HMAC 演算法，只改信任宣告。金鑰是測試專用值，不是開發金鑰 |
| 決策的來源權威、證據、研究、分析師與指派 | 替身：本卡不使用，查詢回空值，其餘被呼叫即失敗 |
| 型錄服務影響（`catalog_service_links`） | 未提供 |

## 破壞測試

在 `git archive` 副本中逐一破壞後重跑本檔，每次都還原，確認案例能抓到對應問題：

| 破壞 | 失敗案例數 |
| --- | ---: |
| 型錄改用標為可信的記憶體儲存 | 10 |
| 忽略已存的收據 | 2 |
| 不比對同鍵內容 | 1 |
| 移除租戶鎖 | 3 |
| 取得鎖之前先讀狀態 | 2 |
| 斷線時改回空的記憶體資料 | 1 |
| 忽略簽章驗證結果 | 1 |
| 宿主不核對租戶 | 1 |
| 審查不核對角色 | 1 |

## 重跑與結果

環境為 Python 3.12.3、psycopg 3.3.9 與 pgserver 的暫存 Unix socket 叢集（PostgreSQL 16.2）。每案使用獨立測試庫，未讀取外部 DSN。`catalog` 與 `decision` 有同名測試檔，須如 CI 分開執行。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -ra tests/modules/catalog/test_ux5_postgres_host.py
python3 -m pytest -q -ra tests/modules/catalog
python3 -m pytest -q -ra tests/modules/decision/test_ux5_host_registration.py
python3 -m pytest -q -ra tests/modules/pantheon_intake
python3 -m pytest -q -ra qa/test_ux_v4_catalog.py qa/test_catalog_counts.py
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/check_public_repository.py
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 開工前 `tests/modules/catalog` | 108 | 0 | 0 |
| 本版 `tests/modules/catalog` | 118 | 0 | 0 |
| 其中本卡新增 | 10 | 0 | 0 |
| `test_ux5_host_registration.py`（開工前後相同） | 23 | 0 | 0 |
| `tests/modules/pantheon_intake` | 95 | 0 | 0 |
| 上列兩個 QA 檔 | 19 | 0 | 0 |

四支檢查程式均退出 0。

託管 CI 會在 `tests/modules/catalog/` 印出 `UX5-CATALOG-DEV-10: 10 host cases executed on PostgreSQL`。共用的建庫 fixture 另會為本檔印一行 `UX5-CATALOG-DEV-9: 10 cases`，DEV-9 自己的那行仍是 27。

## 接回母卡

合併後在 UX5-CATALOG 差異表記錄：`runtime.catalog_repository` 可在 M05 正式宿主使用 PostgreSQL 儲存，重啟讀回、原收據、並行審查與拒絕情境已有 HTTP 證據。引用本文與 merge SHA。

## 未驗項目

- 同版託管 CI、獨審與 merge 由原流程收錄。
- 正式部署的啟動程式尚未注入這些儲存。本卡由測試組裝宿主，未連正式資料庫或 Pantheon。
- 已用過的 nonce 只記在簽章替身的記憶體中，重啟後不保留。正式簽章服務須自行保存，本卡沒有驗證這一點。
- 會員型錄路由另受公司服務核准閘門管制，不在本卡案例內。
- 母卡的畫面驗收、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍須另行完成。
