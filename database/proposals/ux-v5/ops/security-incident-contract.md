# UC-21-D 資安事件合成治理契約提案

[UX5-OPS 工作包](../../../../project/ux-v5-workpackets/UX5-OPS.md) W04 接回 [S21.3](../../../../docs/ux-v5/text/S21_3.txt) 資安事件分頁。[SecurityIncidents](../../../../apps/api/src/modules/recovery/security_incident.py) 僅在[合成測試](../../../../tests/modules/recovery/test_ux5_security_incident.py) 組裝。[唯讀 ports](../../../../apps/api/src/modules/recovery/security_incident_ports.py) 只查本地可信投影。正式角色、政策、HTTP、事件、資料表、畫面及實機操作均未啟用。

## 唯一命令與授權

`SecurityIncidents.execute(Command, Principal)` 使用 `m14.security_incident`、aggregate `security_incident`、原案 UUID、`expected_version`、冪等鍵及 correlation UUID。租戶和人員從已認證的 Principal 取得。每列的 payload 只接受 `action` 和列出的附加欄位。動作名稱用於介面核對，不授予任何正式職權。

| action | 附加欄位 | 必要依據與結果 |
|---|---|---|
| assess | digest | 比對當前 Impact，建立首版或追加較新來源版本。已知範圍和待查維度可並存，保留原判斷與處置 |
| contain | 無 | 影響待查時亦可記錄核實的限定圍堵證據。沒有停帳、改權限或系統操作 |
| preserve | 無 | 獨立記錄保全證明，不刪除、釋放或改寫原件 |
| approve | digest | 範圍已明、兩項控制齊備、修復與通報方案完整。核定人須與本版製單人不同，且符合當前有效的原核定證明 |
| verify | 無 | 讀取綁本版核定 ID 的修復驗證，保留每次 passed 或 failed。只以最新驗證判定修復軸。驗證人不得在本案任一來源版本執行過 contain，換版不解除此限制，違反時回 403 `INCIDENT_INDEPENDENT_VERIFICATION_REQUIRED`，只新增一筆拒絕稽核。這是合成治理規則，不是已核定的正式職權。評估、保全及核定人能否驗證尚待核定，目前只看逐案授權 |
| lookup | operation_id | 對已核准的單筆原通知查回執，保留查詢時間與原觀察。沒有發送或重送能力 |

- `IncidentAccess.allowed` 必須依現行任職、原生職責、租戶、原案、用途及動作明示授權。緊急處置的範圍、核准、時效及事後稽核由權威來源負責。缺 port、停用、非人員、無角色或缺逐案授權均拒絕。既有 [RecoveryAccess](../../../../apps/api/src/modules/people/policy.py) 和原筆恢復職務無此授權。測試中使用的角色不構成新 RBAC 對應。
- 比照同模組 VendorGovernance，以實例私有隨機值隔離 bus 入口，進入 handler 即移除。原生角色無法直接從 bus 取快取收據。命令在 CAS／重播前重查授權和原案，重播後再次核對。只有原命令的歷史動作可由原鍵取回，不能作為現行核定。
- `view` 只投影版本、影響、圍堵、保全、核定、期限、修復、通知及計算完成值。另授權的 `investigation` 才能取得原材料、摘要及歷程。另授權的 `approved_notice` 只回該核定操作的安全內容 SHA-256，無調查資料、對象清單或正文。正式對客交付仍需核驗收件人與安全通路。

## 版本與證據

1. `IncidentEvidence.impact` 給定同租戶同原案、不變來源及偵測時點、責任人、分級、調查證據 UUID、系統／資料分類／人群代碼和待查維度。任何待查維度都保留 unknown。空清單代表來源已明示該維度無項目，未知必須另標。任何材料變更須提高來源 revision。每一版各自保留完整快照和含人員、版本、關聯、時間的歷程。
2. `Impact.digest` 覆蓋整份快照，含租戶、案號、revision、合成標記、政策版本、修復方案雜湊、每項通知的原操作 UUID、受眾 UUID、安全內容雜湊及適用期限。UUID 轉字串，有時區的時間轉 UTC ISO 8601，保留陣列順序，用鍵排序的緊密 JSON、UTF-8 和 SHA-256。內容或政策漂移時舊核定顯示 stale，必須補證、換版和重核。歷次已核准的原操作 ID 不得改派。
3. `IncidentEvidence.evidence` 依租戶、案號、動作及**命令前** aggregate 版本查驗。證據必須為已驗證的合成原件，操作者 UUID、材料摘要、用途、結果、時點及適用核定 ID 都要相符。核定查詢只回仍有效的原決定。撤回時回空。使用前後重查，原證明 ID 不能挪用。
4. 通知方案為空值即待判。缺政策版本、修復方案或必要期限顯示 pending_approval（待核定）。沒有預設通報時數。空陣列僅在明確核定後才代表 not_required。其餘通知按原操作區分，逐項核對 `IncidentReceipts.lookup` 的租戶、案號、核定 ID、摘要、操作、對象及內容。驗證證明、合成標記與有時區的時點，拒絕核定前、未來、倒退或同時點矛盾的回執。逾時／查無原件記 unknown。可重查同一不可變回執。
5. pending、unknown、sent、failed、returned 皆未完成。多項結果不同顯示 partial。有效核定、最新驗證 passed 且全部必要通知 delivered 或核定免通知才顯示 complete。沒有全復原或結案命令。畫面需由各軸及受限歷程查明差異，再接 UC-18 改善、UC-20 查核和客服核定內容。

## 事件與資料接回

- [CommandBus](../../../../apps/api/src/longhao_platform/bus.py) 和 [InMemoryAtomicStore](../../../../apps/api/src/longhao_platform/store.py) 以租戶、人員、命令及鍵識別收據，另核對請求指紋。成功交易同時寫狀態、歷程、稽核、outbox 及收據。403 僅新增拒絕稽核，原件錯置 404，證明或同鍵衝突 409，版本競爭或材料變更 412，格式錯誤 422，缺有效鍵 428。處理失敗、事件缺約或驗證失敗不留部分寫入。
- M14 提案事件 `operations.security_incident_changed` v1.0.0，分類 internal，沿用標準信封。payload 和回應僅有上表的 `action`，例如 `{"action":"lookup"}`，供授權後重查。禁止放入證據、內容或發送指令。尚未指定正式 consumer，測試單獨提供 schema，未改共享 registry。
- 建議資料維護者以租戶和原案 UUID 作複合鍵，整數 CAS 版本和來源版本分列，歷程採追加式保存，調查投影限制存取。須以 UTC timestamptz、跨租戶隔離、複合 FK、RLS 及 [core.audit_event、outbox、idempotency_record](../../../../database/migrations/0001_domains.sql) 同交易驗證。正式接線需提供一致的授權、核定及材料快照與版本鎖，驗證原件真實性和保全義務。記憶體重讀無跨系統交易保證。無 migration 或 PG 驗收，見[實測紀錄](../../../../tests/modules/recovery/ux5-security-incident.md)。
