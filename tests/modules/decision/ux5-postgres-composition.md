# UX5-DECISION-DEV-8｜M05 三個 PostgreSQL 儲存共同組裝驗證

母卡 [UX5-DECISION](../../../project/ux-v5-workpackets/UX5-DECISION.md) 的交付、相依與外部驗收不變。本卡把決策、研究候選、型錄三個正式儲存裝進同一個 M05 宿主與同一個測試庫，驗證重啟、缺件拒絕與單一儲存斷線。

**結果：未發現產品缺陷，產品碼沒有修改。** 本卡只新增[測試](test_ux5_postgres_composition.py)與本文，並更新[儲存契約](../../../database/proposals/ux-v5/decision/persistence-contract.md)。

## 版本

- 基準為 `origin/dev@838c2afc70a173878213838f6ae7bd55af5c25e7`，以 `git merge-base --is-ancestor` 確認包含 `29a5d294`（型錄儲存）與 `04403a03`（候選儲存）。
- 受測的測試碼為 `acb46e49`，之後的提交只改文件。候選完整 SHA 以 PR head 與 handoff 為準。
- Claude 為 owner，Antigravity2 獨審。

## 與既有案例的分工

開工時已比對 PR443（UX5-CATALOG-DEV-10）。該卡雖也注入三個 PostgreSQL 儲存，但只送型錄請求。型錄的並行審查、同鍵異內容、七種錯誤簽章與角色細節由該卡負責，本卡不重複，也未修改其檔案。決策與候選的單項行為見 [DEV-6](ux5-host-registration.md) 與 [DEV-7](../pantheon_intake/ux5-postgres-recovery.md)。

## 首次結果

先寫重啟與斷線共 7 案，對未修改的產品碼執行，6 通過、1 失敗。失敗是測試讀錯欄位（`KeyError: 'status'`，候選 API 的欄位是 `state`），當時重啟前後的比對已通過。更正欄位後通過。後補的 13 案首次執行即全部通過。

## 逐項驗收

| 驗收項 | 案例 | 實測結果 |
| --- | --- | --- |
| 同一測試庫供三個正式儲存使用，不以記憶體類別替代 | 全部 20 案 | 三個儲存都是正式 PostgreSQL 類別，連到同一個庫，各用一個非特權登入。記憶體類別只出現在「必須拒絕」的案例。 |
| 經 `plugin.register` 與 `create_app` 各完成一次收件 | `test_rebuilt_host_*` | production 模式下三個簽章 POST 均回 202，三類員工操作（接手、退回、產品核對）均到第 2 版。每個命令各有一筆收據與一筆 outbox。 |
| 重啟後讀回資料、版本與原收據，重送不增加筆數 | `test_rebuilt_host_*` | 寫入、只讀、重送各在不同程序，以新連線重建宿主。清單、詳情與 ETag 相同。重送 6 個命令，回應與原收據相同並標示重播，決策收件依既有契約把 `status` 改為 `duplicate`。整個庫每張表逐列不變，不只筆數相同。 |
| 缺件或未受信任時註冊失敗 | `test_one_missing_or_untrusted_*`（9 案） | 三個儲存各試缺少、記憶體版、未宣告可信的正式類別。均拋出 `RuntimeError`，沒有路由、合成世界或 SQLite 檔，三類端點都回 404，資料庫不變。換回正式儲存後，同一 runtime 可註冊。 |
| 執行中斷線明確失敗，無部分寫入 | `test_connection_cut_*`（3 案） | 先讓命令寫完業務列、停在 outbox，再由 PostgreSQL 切斷該連線。請求回 503，業務列、收據與 outbox 都沒有留下，另外兩類資料不變。原鍵重送成功，且是首次執行。候選服務會另記一筆 `error` 稽核，這是既有設計。 |
| 單一儲存連不上時，其他儲存照常 | `test_unreachable_store_*`（3 案） | 只拒絕一個儲存的登入。該類讀取、操作、重送與新收件均回 503，錯誤內容不含庫名、帳號或驅動訊息。另外兩類可正常提交。恢復後原鍵重播原收據。 |
| 跨租戶、無權限、錯誤簽章遭拒 | `test_refused_callers_*`、`test_other_tenants_host_*`、`test_store_bound_to_another_tenant_*`（2 案） | 錯誤簽章與以員工登入代替簽章均回 401。他租戶身分在候選與型錄回 403，在決策清單為空、詳情與操作回 404。無權限角色均回 403，候選與型錄共新增 6 筆拒絕稽核，三類業務資料、收據與 outbox 不變。他租戶自己的宿主在同一個庫也看不到本租戶資料。 |
| PostgreSQL 案例在同版 CI 實跑且零略過 | 全部 20 案 | 本機零略過。CI 找不到 PostgreSQL 16 以上時，本檔會直接失敗，不會略過。hosted 結果待交審後收錄。 |
| 既有測試回歸通過 | 見「重跑與結果」 | 三個目錄全部通過，0 略過。`test_ux5_host_registration.py` 與 `test_ux5_persistent_composition.py` 含在 decision 目錄內。 |

## 需要部署端注意

- `plugin.register` 只核對決策儲存的租戶。候選或型錄儲存若綁到其他租戶，註冊仍會成功，之後的收件回 403 `tenant_mismatch`，不寫入資料。這是既有行為，已寫入契約。
- 三個儲存沒有共同交易。一個失敗時，另外兩個不會一起回滾。

## 測試替身

三個儲存、服務、路由與註冊都是正式程式。替身只有以下幾項：

- 身分驗證：bearer 值對應固定的合成員工與角色。
- 簽章驗證：沿用既有 HMAC 替身，使用測試專用金鑰，不是開發金鑰。
- 決策的來源、會員、證據與研究服務：沿用 DEV-5 的測試埠，沒有連接供應商。

## 重跑與結果

環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9，以及 pgserver 的暫存 Unix socket 叢集（PostgreSQL 16.2）。套用全部正式 migrations 與五份 M05 提案，每案使用獨立測試庫，未讀取外部 DSN。各模組目錄有同名測試檔，須分開執行。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -ra tests/modules/decision/test_ux5_postgres_composition.py
python3 -m pytest -q -ra tests/modules/decision
python3 -m pytest -q -ra tests/modules/pantheon_intake
python3 -m pytest -q -ra tests/modules/catalog
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/check_public_repository.py
```

| 範圍 | 開工前通過 | 本版通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: |
| `tests/modules/decision`（含本卡 20 案） | 127 | 147 | 0 | 0 |
| `tests/modules/pantheon_intake` | 95 | 95 | 0 | 0 |
| `tests/modules/catalog` | 108 | 108 | 0 | 0 |

CI 的 `contracts-and-documentation` 會在 `tests/modules/decision/` 印出 `UX5-DECISION-DEV-8: 20 cases executed on PostgreSQL`，審查時請核對這一行。

## 接回母卡

合併後在 UX5-DECISION 差異表記錄：M05 正式宿主可同時使用三個 PostgreSQL 儲存，重啟、缺件拒絕與單一儲存斷線已有 HTTP 證據。引用本文與 merge SHA，再補畫面收證。

## 未驗項目

- 同版 hosted CI、獨審與 merge 由原流程收錄。
- 沒有做破壞測試（故意改壞產品碼，確認案例會失敗）。
- 正式部署的啟動程式尚未注入這些儲存。未連正式資料庫、Pantheon 或 Agora，也未量測容量。
- UX5-FOUNDATION 驗收、真實供應商接線、母卡的 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均保留。
