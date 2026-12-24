# UC-21-F 供應商治理契約提案

[UX5-OPS 工作包](../../../../project/ux-v5-workpackets/UX5-OPS.md) 的 S21.2 供應商視圖由母卡接回。本提案對應 UX5-OPS-DEV-8 的 [單一命令入口](../../../../apps/api/src/modules/recovery/vendor.py)、[唯讀介面](../../../../apps/api/src/modules/recovery/vendor_ports.py) 與 [驗證紀錄](../../../../tests/modules/recovery/ux5-vendor-governance.md)。目前只在合成測試組裝，未登錄共享 App、HTTP、RBAC、事件或資料庫。

## 授權與歸屬

現有 [RBAC](../../../../config/rbac-matrix.csv) 的 `act_on_provider_recovery_case` 處理原筆恢復，[RecoveryAccess](../../../../apps/api/src/modules/people/policy.py) 處理既有職務與原簽署人範圍。兩者都未提供供應商核定權。請身分及整合契約維護者核對下表的職責分工、現行任職、資料與物件範圍、資格及授權撤銷來源，再決定正式對應。不得以維運、系統管理員或財務職權推定供應商權限。

| 呼叫 | 權責待核 | 合成核心輸入與結果 |
|---|---|---|
| `view` | 本案獲授權查閱者 | 回傳現行來源、版本、摘要、待補條款與退出清單。未送件為 `new`、版本 0 |
| `submit` | 服務權責人 | 只接受 `action, scope_digest`。取回來源及評估，建立新提案，缺條款為 `pending`，齊備為 `review` |
| `approve` | 獨立核定人 | 只接受 `action, revision, digest`。重查原件，核對精確提案後為 `approved` |
| `eligible` | 本案有資格查詢權的內部人員 | 必須帶指定提案的 `revision, digest`，核定與現況一致才回 true。沒有可重用憑證 |
| `begin_exit` | 退出權責人 | 只接受 `action`。針對歷次核定建立查證識別，立即進入 `exiting` 並停止取用資格 |
| `check_exit` | 退出查證人 | 只接受 `action`。只查未完成項目，齊備才進入終態 `exited` |

- 呼叫者為認證後的 `Principal`。缺 `VendorAccess` 或未明示允許即拒絕。測試以既有人員角色加逐租戶、身分、原案及動作的合成授權演練，沒有新增登入角色或正式權限。送件、評估、核定的 actor UUID 在合成規則中三者分離，正式職責組合待核。
- `VendorScopes.scope(tenant_id, engagement_id)` 由來源目錄給定同一供應商與服務的唯一案號。換供應商、服務或租戶不得沿用原案。範圍必須明示 `synthetic=True`。遵守[委外邊界](../../../../docs/11-security-rbac.md#7-公司與委外邊界)，不得輸入正式客戶、KYC、投資履歷、交易檔或密鑰。
- 只有 `VendorGovernance.execute` 可進入本命令。每個 bus 實例用私有隨機值隔離 handler，避免直接透過原角色重播。CAS 和快取回執前均先授權，重播後再查原件歸屬及權限。命令 403 只新增拒絕稽核。來源錯置 404，狀態或證據不合 409，版本過期 412，輸入不符 422，缺冪等鍵 428。

## 版本與證明

1. 來源 `version` 由目錄遞增。續約或內容更動必須換版。範圍包含租戶、案號、供應商、服務、合約版本 UUID、用途、非空資料分類與存取清單、非負十進位成本字串、幣別與合成標記。清單元素是受控代碼，必須涵蓋全部資料副本與帳號、連線或金鑰。計價期間等明細由不可變合約版本解析，實際費用回 UC-15。
2. `scope_digest` 為上述範圍的 SHA-256。UUID 轉字串、兩清單排序、物件鍵排序、UTF-8 緊密 JSON。唯讀 `assessment` 回應必須綁租戶、案號及該摘要。評估人、評估 ID 和責任、服務水準、資料用途、退出及事故條款逐項保存。只有五項均為布林 true 才能核定。原評估保留，補件必須用新評估 ID。
3. `revision` 為案內送件序號。核定摘要覆蓋 `revision, scope, assessment, maker`。核定留存該目標、核定人和 UTC 時間。讀取與核定重查範圍及評估。漂移時查閱顯示 `review_required`，舊回執僅供查原。正式接線須在同交易內提供一致的目錄、授權及評估快照與版本鎖。記憶體重讀不能保證跨系統原子性。
4. 每個已核定版本的每項資料或存取代碼均有獨立 `operation_id`。唯讀 `lookup` 的已驗證觀察須吻合租戶、案號、操作、核定摘要、類別及項目。觀察時間需含時區，介於啟動退出與查證時點，且不得倒退。合成規則要求每項有獨立證明 UUID。資料須 `returned` 或 `deleted`，存取須 `revoked`。逾時、未知、處理中、失敗或停付保留未完成。核實外部回執、證明保存責任及各資料適用處理方式由母卡接回。權限撤銷回 UC-21-A，事件或個資問題回 UC-21-D/E。

## 原子提交與接回

- 命令名 `m14.vendor_governance`，aggregate `vendor_engagement`，ID 為 `engagement_id`。每次變更以 `expected_version` 比對案內狀態版本，與來源版本、提案序號分開。沿用 [InMemoryAtomicStore.execute](../../../../apps/api/src/longhao_platform/store.py) 的租戶、actor、命令、鍵及請求雜湊。同鍵同內容回原收據，變更內容回 409。成功一次寫入狀態、歷程、稽核、事件與回執。
- 提案事件 `operations.vendor_governance_changed` v1.0.0，M14 產生，分類 internal。沿用標準信封，payload 和命令回應只有上表四個命令的 `action` 與 `pending | review | approved | exiting | exited` 的 `status`。不含合約、費用、權限、證明或執行指令。擬供 S21.2 重新查案，未指定正式消費者。正式目錄缺約會整筆回滾。現有事件與 API 無變更。
- 請資料維護者評估以 `(tenant_id, engagement_id)` 儲存狀態和整數版本、目錄唯一鍵、不可覆寫的提案與核定、退出項目和歷次觀察。UUID、UTC timestamptz、numeric、跨租戶複合 FK、RLS 與 [core.audit_event / outbox / idempotency_record](../../../../database/migrations/0001_domains.sql) 需在同交易驗證。此處無 migration、PG、持久化、真實帳號、撤權、支付或通知操作。
