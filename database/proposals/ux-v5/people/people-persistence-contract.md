# 人員資格與職權 PostgreSQL 儲存契約

UX5-PEOPLE-DEV-10 接回 [UX5-PEOPLE](../../../../project/ux-v5-workpackets/UX5-PEOPLE.md)。[PostgresPeopleRepository](../../../../apps/api/src/modules/people/postgres_repository.py) 提供與 [SQLitePeopleRepository](../../../../apps/api/src/modules/people/repository.py) 相同的 `read` 和 `command`，[PeopleService](../../../../apps/api/src/modules/people/service.py) 不需修改。資料表沿用 [ux-v4 提案](../../ux-v4/people/001_people_projection.sql)，未另建第二套。[驗證紀錄](../../../../tests/modules/people/ux5-postgres-recovery.md)

這仍是提案。沒有正式 migration，也沒有任何宿主使用此 repository。

## 資料對應

在 0001–0004 之後套用。測試依序套用全部正式 migrations 再加本提案。

| 資料 | 儲存位置 | 說明 |
| --- | --- | --- |
| 人員異動、人員版次、待辦指派、迴避與歷史 | `people.projection.payload`，每租戶一列 | 與 SQLite 相同的 `Projection` JSON。`revision` 每次命令加一。 |
| 命令收據與核准證據 | `people.command_event`，每命令一列 | `(tenant_id, actor_id, operation, idempotency_key)` 唯一。`response` 是原回應，`response_revision` 是原 ETag。 |
| 投影與證據的對應 | `command_event.projection_revision` | 每個投影版次恰有一筆事件。讀取時核對投影版次等於最新事件版次。 |
| 下游投遞進度 | `people.delivery_receipt` | 沿用原提案。投影 worker 尚未實作，本 repository 不讀寫，也未授權。 |

## 提案逐項核對

| 項目 | 服務實際產生的值 | 結果 |
| --- | --- | --- |
| `operation` | `request_change`、`decide_change`、`change_work` | 相符，未改。 |
| `event_type` | `people.change_requested`、`_approved`、`_returned`，`people.work_assign`、`_recuse` | 相符，未改。五種都由正式服務寫入測試庫。 |
| `resource_id uuid` | 異動 ID 為 `uuid4`，待辦為正規化後的 M07 報告版本 ID | 相符，未改。 |
| `actor_id` 外鍵 | 已驗證的員工 ID | 保留。員工須先存在於 `core.actor`，否則整筆命令回滾並回 503。合成 SQLite 沒有這項要求。 |
| `response_revision` | 異動版次或待辦版次，恆為正整數 | 相符，未改。`Result.revision` 型別允許空值，但三種命令都不會產生。 |
| `payload`、`response` 型別 | 歷史依 `changes` 的鍵順序呈現。文字欄位可含跳脫的 NUL。 | **由 `jsonb` 改為 `json`。** `jsonb` 會重排鍵，使重啟後的歷史順序改變，也會拒絕 NUL。 |
| 證據不可變 | 不適用 | **補上 TRUNCATE 觸發器。** 原本只擋 UPDATE 和 DELETE，列觸發器不會因 TRUNCATE 執行。 |
| 執行角色 | 不適用 | **補上授權。** 原提案撤回 PUBLIC 後沒有授權任何角色。 |
| 套用方式 | 不適用 | **補上 BEGIN／COMMIT**，套用失敗不留半套結構。 |

角色採 `longhao_m14`，因為 0004 已由它管理員工憑證與撤銷。投影可 SELECT、INSERT、UPDATE，事件只可 SELECT、INSERT，兩者都不可 DELETE。M14 同時服務財務、法遵與稽核，持有該角色的登入也能讀到人員申報內容。是否改用 People 專屬角色由資料庫 steward 決定，更換時需同步修改 repository 的 `_ROLE`。

## 交易與鎖定

每次呼叫開一條連線、一個交易，結束即關閉，沒有程序內快取。

1. 核對登入與 `longhao_m14` 都不是特權角色，再 `SET LOCAL ROLE`。核對資料表權限、強制 RLS，且登入不是資料表擁有者。
2. 以交易範圍設定 `app.tenant_id`。租戶來自已驗證的 principal。
3. 寫入時取得該租戶的 advisory transaction lock。首次命令還沒有投影列可鎖，因此不用列鎖。交易為 READ COMMITTED，等到鎖之後才讀取，會看到前一筆已提交的結果。
4. 查收據。同呼叫者、同操作、同鍵、同摘要回原結果。摘要不同回 409 `PEOPLE_IDEMPOTENCY_CONFLICT`。別人用同一鍵時查不到收據，照新命令判斷。
5. 讀投影、執行 `apply`、寫投影與事件，一起提交。任何一步失敗則全部回滾。

兩人同時裁決時，後取得鎖者依新版次重新判斷，得到既有的 412 `PEOPLE_VERSION_STALE`。以新版次再送則得到 409 `PEOPLE_CHANGE_DECIDED`。

重播只回原結果，授權仍由服務重新判斷。離職者拿原鍵重送會被拒絕。

## 失敗處理

資料庫、角色、RLS、租戶或結構有問題時，一律回 503 `PEOPLE_PERSISTENCE_UNAVAILABLE`，`retryable` 為真，不帶驅動訊息，也不改用 SQLite。建構時同樣檢查，不符即拒絕建立。鎖等待上限 10 秒，與 SQLite 相同。

- 未知租戶，或投影遺失、落後於證據時拒絕讀寫。若當成新租戶，已離職或撤權的人會恢復原職權。
- 提交時斷線，呼叫端無法得知是否已提交。用原鍵重送即可查明，已提交會取回原收據，未提交則重新執行。
- `apply` 執行時持有租戶鎖。目前其中只有證據查詢是外部呼叫，正式的證據查詢須有自己的逾時。

## 尚未接線

- 正式宿主。[build_people](../../../../apps/api/src/modules/people/integration.py) 只在合成環境建立服務，並固定使用 SQLite。正式環境仍回 503 `PEOPLE_POLICY_NOT_CONFIGURED`。
- [recovery_drill.py](../../../../scripts/recovery_drill.py) 與合成宿主繼續使用 SQLite。舊儲存的移除及既有資料轉換另案處理，合成紀錄不得匯入正式庫。
- 提案晉升為正式 migration，並與 `database/catalog.json`、資料字典及權限矩陣同步。
- `core.actor` 的員工開通與離職來源，也就是正式 IdP。
- 事件投遞 worker、其執行角色，以及與 `core.outbox`、`core.audit_event` 的關係。
- 連線池與容量。每次請求會多次讀取整個租戶投影，每次寫入會重寫它，寫入按租戶排隊。員工數與歷史量增加前需先量測。

## 待核定的保留政策

以下未經核定，本提案沒有設定任何天數或清理程序。

- 人員異動、申報、核准證據及冪等收據各自的保留期間。收據與證據目前是同一列，不能只清收據。
- 合法保留的適用範圍，以及個人申報內容的刪除或遮蔽請求。`payload` 與 `response` 都有完整內容。
- 清理程序與執行角色。目前證據不可刪除。日後清理須保留每租戶最新一筆事件，否則版次核對會拒絕該租戶的所有讀寫。
- 備份、還原與復原演練的週期及責任人。
