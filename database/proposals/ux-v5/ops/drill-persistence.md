# UC-21-G 隔離演練持久化提案

本提案以 `origin/dev` 的 `e72cfeef5146d271e76280a784ae54355ba84c32` 與現行
[0010](../../../migrations/0010_recovery_governance.sql) 為基準。核心編號和正式套用由 DB steward 決定。
[升級](drill-persistence.up.sql) 和 [降級](drill-persistence.down.sql) 僅用於一次性合成測試庫。

## 組裝和權限

在 `PlatformRuntime.bootstrap(PlatformConfig(environment="test"))` 之後、
`create_app(runtime)` 之前呼叫
`configure_isolated_drills(runtime, DrillPersistenceConfig(postgres, batch_dir))`。
`postgres` 是包含隔離 DSN 與稽核鏈介面的 `PostgresConfig`。
`batch_dir` 是兩個程序均可讀取的專用本機目錄，需支援同一檔案系統的硬連結與
`O_NOFOLLOW`。重啟時提供同一設定，無需讓上一個程序傳回批次內容。

入口限定合成租戶、平台建立的合成世界、合成認證器與指定的簽署、退款和交付替身。
其他環境、缺漏設定與重複組裝會失敗。既有 D/E/F 命令不切換儲存。
未選配持久化的開發世界維持單程序行為。已選配的演練若連線、角色、RLS 或資料表失效，
回傳 `503 GOVERNANCE_PERSISTENCE_UNAVAILABLE`，不會改讀記憶體。查詢、命令及歷史重放
都須符合職務，且 `core.actor` 同租戶、同身分、為人員、啟用中、沒有離職時間。
認領的 INSERT 也會重新查核人員狀態。

## 交易邊界與恢復

[PostgresDrillRepository](../../../../apps/api/src/modules/recovery/drill_postgres_repository.py)
沿用治理 repository 的租戶交易、鎖定順序、版本、回執、稽核與修訂寫入。每個演練只用這個實例。
核定摘要綁定嘗試序號、復原點和目標。處理器只在命令通過授權、冪等與預期版本檢查後執行。

| 已提交的證據 | 中斷後的處理 |
| --- | --- |
| `drill_batch` | PG 保有租戶、復原點、預期與實存摘要、八項核對基準及合成標示。原件是隔離目錄中的合成 JSON 投影。先驗實存摘要再解碼。缺檔或替換時在認領前拒絕。刻意建立的損毀批次保留失敗報告。 |
| 尚無 `drill_attempt` | 認領提交失敗時還沒開始還原，可以重試。 |
| 有 `drill_attempt`、無 `drill_report` | 結果未知。同鍵和新鍵都回 `409 DRILL_REPORT_MISSING`，不再還原，不自動宣告成功或釋放認領。 |
| 有 `drill_report`、命令尚未提交 | 取回原報告。若核定計畫仍相符，重試可完成原命令。 |
| 已提交 `governance_revision` | 狀態、audit、outbox 和回執同交易。合法同鍵重放回傳原結果，舊版新鍵回 412。 |

原件先寫暫存檔再建立不可覆蓋的名稱，最後登記 PG。檔案和 PG 不共用交易。
登記前中斷可能留下未登記檔，讀取時只採用 PG 清冊，不掃目錄推定來源，也不自動刪除。
還原範圍限合成業務投影，不是正式資料庫整機還原。未核定 OPS-01 時顯示
`target_not_approved`。OPS-02 保持停用。

## 升降級保護

升級鎖定 `recovery.governance_revision`，核對既有類別、關聯、強制 RLS 和不可變觸發器。
新增 `recovery_drill`、嘗試序號約束和部分唯一索引 `recovery_drill_run_once`。
三張附表只許合成紀錄，限制 `longhao_m14` 按租戶讀取與新增，複合外鍵連結批次、認領和報告。
`expected_checks` 以 `IS TRUE` 排除 JSON 缺鍵產生的 SQL NULL。
不改原有 D/E/F ACL，不把備份檔、憑證或個資放進 PG 或事件。

降級先凍結寫入，核對結構並鎖定四表。任何演練修訂、批次、認領或報告仍存在時，
以 SQLSTATE `55000` 拒絕降級。保留原證據，採應用程式回退或向前修復。
無演練紀錄時恢復原三類約束，驗證既有 D/E/F 修訂、回執、稽核和事件逐列不變。

## 複驗

既有 `database-runtime-and-isolation` 執行
[test_ux5_ops_subflow_behavior.py](../../../../tests/modules/recovery/test_ux5_ops_subflow_behavior.py)，
以正式編號清單建立隔離範本，再對副本套用本提案。PG16 job 嚴格檢查主版號及零略過。
一般模組 job 另驗證較新 PG 的相容性。測試命令、案例及限制見
[UX5-OPS-DEV-28 證據](../../../../tests/modules/recovery/ux5-drill-persistence-evidence.md)。
