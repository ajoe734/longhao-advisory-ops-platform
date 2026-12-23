# UX5-DECISION-DEV-9｜M05 候選儲存的並行、權限與同庫並存驗證

母卡 [UX5-DECISION](../../../project/ux-v5-workpackets/UX5-DECISION.md) 的交付、相依與外部驗收不變。接回位置仍是 `runtime.pantheon_repository`。

**結果：dev 已有同等儲存，本卡沒有重做，也沒有修改產品碼或 SQL。** 本卡補上 15 個驗收案例，未發現產品缺陷。CI 的 PostgreSQL 16 工作不會執行這些案例，見「CI 選案缺口」。

## 與 dev 的差異

本卡依版本 `05a5a4d5` 的缺口開立。開工時 dev 已合併 [DEV-7 候選儲存](ux5-postgres-recovery.md)（#425，`04403a03`）與 [DEV-8 三個儲存共同組裝](../decision/ux5-postgres-composition.md)。依任務說明停止重做，只補缺少的案例。

| 本卡列出的產出 | 處理 |
| --- | --- |
| `postgres_repository.py` | 沿用 DEV-7，未修改。`atomic`、`read` 與 `is_fake = False` 已具備。 |
| `repository.py`、`service.py` | 未修改。交易介面不需要變更，`InMemoryRepository` 仍只供合成模式與測試。 |
| `candidate-persistence.sql`、`candidate-persistence-contract.md` | 沒有建立。DEV-7 的 [SQL](../../../database/proposals/ux-v5/decision/pantheon-intake-persistence.sql) 與[契約](../../../database/proposals/ux-v5/decision/pantheon-intake-persistence-contract.md)內容相同，再建一份會重複定義同名物件。 |
| `persistence-contract.md` | 「候選儲存仍待提供」已由 DEV-8 更新。本卡補上同庫並存的驗證連結。 |
| `automation_runs`、`safety_receipts` | DEV-7 已持久化，不需要在正式模式拒絕。 |

## 逐項驗收

「新增」案例在 [test_ux5_postgres_repository.py](test_ux5_postgres_repository.py)，其餘為既有案例，本次一併重跑。

| 驗收項 | 案例 | 結果 |
| --- | --- | --- |
| `is_fake` 為 False，經 `runtime.pantheon_repository` 由現有 `register` 掛載 | DEV-7 `test_constructor_*`、`test_decision_host_*`，DEV-8 全部 | 通過 |
| 新連線與新程序讀回全部集合 | DEV-7 `test_every_collection_survives_a_restart_in_a_separate_process`。新增的競爭案例也以另一程序比對。 | 通過 |
| 同內容重送不新增事件，異內容保留衝突且不覆寫 | DEV-7 `test_resend_adds_no_rows_*` | 通過 |
| 兩個連線同時提交新版本，只有一個有效 | 新增 `test_same_new_version_*`、`test_two_new_versions_*`（2 案）、`test_two_connections_on_the_same_row_version_*`（2 案）、`test_writer_that_ignores_the_lock_*` | 通過。同版異內容時，後到者收到 409，內容留作衝突收據。版本先後不同時，最新版為有效版本。驗證與退回競爭時，後到者收到版本過期。 |
| 失敗交易的候選、稽核與 outbox 全部回滾 | 新增 `test_new_version_whose_connection_is_cut_*`，DEV-7 `test_fault_rolls_back_*` | 通過。寫完未提交時切斷連線，等待中的另一連線看不到任何殘留。服務另記一筆 `error` 稽核，這是既有設計。 |
| 跨租戶遭拒 | DEV-7 `test_cross_tenant_*` | 通過 |
| 特權登入拒絕啟用 | 新增 `test_privileged_login_*`（7 案） | 通過。superuser、BYPASSRLS、CREATEROLE、CREATEDB、資料庫擁有者、兩種資料表擁有者都拒絕建構。執行中才取得特權也回 503，不寫入資料。 |
| 缺少必要權限拒絕啟用，斷線回 503 且不回落到記憶體 | DEV-7 `test_role_or_schema_damage_*`、`test_decision_host_*` | 通過 |
| 候選與決策共用 core 資料表時只處理各自的資料 | 新增 `test_candidate_and_decision_stores_*` | 通過。兩者以相同 actor、相同鍵同時寫入，互不等待，各自只載入自己的事件與收據。重送後三張共用表逐列不變，候選的發布與消費程式不會處理決策事件。 |
| PostgreSQL 16 案例在同版 CI 實跑且零略過 | 見「CI 選案缺口」 | **尚未滿足**，本機 16.2 已通過 |
| 既有回歸全數通過 | 見「重跑與結果」 | 見下表 |

競爭案例不靠時間巧合。第一個命令寫完所有資料後停在提交前，再由 `pg_locks` 確認第二個命令正在等待，然後才放行。

## 破壞驗證

本卡沒有舊版缺陷可重現。改以暫存副本逐一改壞產品碼，確認案例會失敗。未改動的對照組 15 案全過。

| 改壞的地方 | 失敗案例數 |
| --- | ---: |
| 移除租戶鎖 | 6 |
| 先讀資料再取得鎖 | 5 |
| 更新時不比對版本 | 1 |
| 交易中途提交 | 7 |
| 載入所有 M05 outbox 事件 | 1 |
| 載入所有操作的收據 | 1 |
| 與決策儲存共用同一把鎖 | 1 |
| 不檢查登入的特權屬性 | 3 |
| 不檢查資料表擁有者 | 2 |
| 不檢查資料庫擁有者 | 1 |

不檢查特權屬性時，superuser 仍被擁有者檢查擋下，所以只有 3 案失敗。

## CI 選案缺口

- `database-runtime-and-isolation` 是唯一使用 PostgreSQL 16 的工作，只執行 `verify_database.py`，不執行 pytest。
- 模組測試在 `contracts-and-documentation` 執行。`ubuntu-latest` 目前是 ubuntu-26.04，內建 PostgreSQL 18。以 PR #458 的 run 51298866229 為例，記錄為 `PostgreSQL 180007`。
- 因此同版 CI 會執行這 15 案，但版本是 18。DEV-7、DEV-8 的案例情況相同。

本測試檔已支援 `LONGHAO_TEST_DATABASE_URL`。要在 16 上執行這 15 案，只需在 database 工作最後加上：

```yaml
      - run: python -m pip install -e apps/api
      - run: PYTHONPATH=.:apps/api/src python -m pytest -q -p no:cacheprovider tests/modules/pantheon_intake/test_ux5_postgres_repository.py
```

`.github/workflows/ci.yml` 不在本卡寫入範圍，需由 Supervisor 擴充範圍或另開任務。DEV-7 的案例不讀這個變數，要在 16 上執行須另外修改。

## 重跑與結果

環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9 與 pgserver 的 PostgreSQL 16.2。產品碼基準為 `origin/dev@31f3981f`。候選完整 SHA 以 PR head 與 handoff 為準。Claude2 為 owner，Antigravity2 獨審。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -ra tests/modules/pantheon_intake
python3 -m pytest -q -ra tests/modules/decision
python3 -m pytest -q -ra tests/modules/catalog
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 新增 15 案，自建叢集 | 15 | 0 | 0 |
| 新增 15 案，`LONGHAO_TEST_DATABASE_URL` 指向一次性伺服器，連跑兩次 | 15、15 | 0 | 0 |
| `pantheon_intake` 全目錄（含新增 15 案） | 110 | 0 | 0 |
| `decision` 全目錄 | @DECISION@ | 0 | 0 |
| `catalog` 全目錄 | @CATALOG@ | 0 | 0 |

使用外部伺服器時，測試建立的資料庫與登入都會刪除。migrations 建立的 `longhao_*` 群組角色會留在該伺服器，所以只能指向一次性伺服器。

審查時請在 `contracts-and-documentation` 的 `tests/modules/pantheon_intake/` 核對 `UX5-DECISION-DEV-9: 15 cases executed on PostgreSQL`，找不到 PostgreSQL 16 以上時案例會失敗，不會略過。

## 接回母卡與未驗項目

合併後在 UX5-DECISION 差異表記錄本文與 merge SHA：候選儲存的雙連線競爭、特權登入與同庫並存已有證據。

- 同版 hosted CI、獨審與 merge 由原流程收錄。
- 身分與內容都是合成資料，未連正式資料庫、Pantheon 或 Agora，未量測容量與鎖等待。
- 母卡的 FOUNDATION 相依、差異表、畫面證據與最終驗收全部保留。
