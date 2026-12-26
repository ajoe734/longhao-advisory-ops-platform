# UC-21-G 演練紀錄持久化提案

待 DB steward 編號、審查與 PostgreSQL 16 升降級演練。未套用。現行 0010 僅接受 D/E/F，G 的 SyntheticDrills._reports 與工作台仍在記憶體。不可將 pickle、備份內容或個資寫入事件。

## 升級草案

在 0010 之後取得 migration lock，核對 pg_constraint 的名稱與原三類集合、租戶 RLS、證據保護 trigger 和三組 core 外鍵，任一不符即中止。沿用 governance_revision 的權限、唯一鍵與不可變紀錄。

```sql
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE recovery.governance_revision
  DROP CONSTRAINT governance_revision_aggregate_type_check,
  ADD CONSTRAINT governance_revision_aggregate_type_check CHECK
    (aggregate_type IN ('security_incident','privacy_request','vendor_engagement','recovery_drill'));
CREATE UNIQUE INDEX recovery_drill_run_once
  ON recovery.governance_revision
    (tenant_id, aggregate_id, (jsonb_array_length(state->'attempts')))
  WHERE aggregate_type = 'recovery_drill' AND response->>'action' = 'run';
COMMIT;
```

## 寫入與重啟

* 將 m14.recovery_drill 接入 PostgresRepository.execute 前，擴充其命令白名單及可信來源組裝。依 tenant、案號和 action 重查人員、分工與 journal 版本，先鎖案再查冪等及版本，舊鍵只回原版本。單交易寫 state、response、audit、receipt、operations.recovery_drill_changed。拒絕跨租戶、來源落後及同人核定或驗證。
* 保留 drill.py 的 attempts 全歷史。每版綁定 point_id、batch_sha256、datasets、taken_at、targets（OPS-01 未核定為 null）、digest、申請／核定／退回／驗證者與時間。來源以 tenant、drill_id、attempt 鎖定唯一報告，隔離 worker 先保存不可變原件再回報。崩潰後只查同筆，查無原件或結果未知時封鎖重跑。run 讀取原件，保存起訖、逐項 expected/actual、阻擋數、外部作用數與失敗結果。批次不符或外部作用非零必須失敗。修復後另開 attempt，原紀錄不可覆寫。
* 上線前以兩連線驗證同版競爭、同鍵重讀、不同鍵同一 attempt、撤權、錯租戶、寫入中斷四表回滾、重啟取回原報告及 D/E/F 既有資料無變化。查核每案版本從 1 連續、三項外鍵同租戶、run 次數與獨立報告一致。G17、G18 尚未驗收前禁止實際還原。
* 降級先凍結 G 命令。在同一交易取得 ACCESS EXCLUSIVE 鎖。若已有 G 紀錄，保留結構與證據，回退應用並向前修復。確認零列才移除該索引並還原 0010 三類約束。不得刪除歷史。
