# UX5-OPS｜治理契約登錄與演練持久化提案

原卡 [UX5-OPS](../../../../project/ux-v5-workpackets/UX5-OPS.md) 已把本目錄的三份 HTTP 提案登錄為正式契約，並新增演練契約。來源是 [build_contracts.py](../../../../api/build_contracts.py)，OpenAPI、操作目錄、事件與 fixtures 都由它產生。權限矩陣、保存政策與復原目標仍待核定，登錄契約不代表核准正式使用。

## 已登錄

| 範圍 | 內容 |
| --- | --- |
| 事件 | `operations.security_incident_changed`、`operations.privacy_request_changed`、`operations.vendor_governance_changed`、`operations.recovery_drill_changed`，只含動作與狀態 |
| 路由 | 四個工作台各有清單、單案與動作，另有調查、核定通知、客服查閱與取用資格，共 16 個操作 |
| 既有恢復路由 | 動作新增 `propose_plan`、`approve_plan`、`close`，類型新增 `payment`。尚未調查的案件回應不變，查過原筆後才多出 `resolution` |

## 與原提案的差異

- **時間格式**：資安與供應商原本輸出 `+00:00`，不符合平台契約的 `Z` 格式。現在統一輸出 `Z`。摘要由材料計算，因此舊資料的摘要會改變，既有核定須重新評估。目前沒有正式環境資料。
- **資安**：多一個 `containment`，值為 `none`、`current` 或 `earlier_scope`。`contained` 仍只表示目前版本已圍堵。
- **個資**：客服查閱多一個 `missing`，只有項目代碼。
- **供應商**：範圍多一個 `valid_until`，另有 `expired`、`escalation`、`proposals`。到期後失去取用資格，可以續約或退出。缺少 `valid_until` 的舊提案會要求重新送審。
- **清單**：`unreadable` 是目前無法讀取的件數。來源不能列出案件時回 503，不回空清單。
- **版號 0**：四個工作台接受 `If-Match: "0"`，表示來源已知但尚無命令。共用的 `IfMatch` 參數沒有改。

## 演練持久化提案

正式 [0010](../../../migrations/0010_recovery_governance.sql) 只接受三種案件，所以演練目前只存在程序內，重啟後不保留。非合成環境一律拒絕演練。接回時由資料維護者另立編號 migration，內容如下，`cases` 查詢與 RLS 沿用原表。

```sql
ALTER TABLE recovery.governance_revision DROP CONSTRAINT governance_revision_aggregate_type_check;
ALTER TABLE recovery.governance_revision ADD CONSTRAINT governance_revision_aggregate_type_check
    CHECK (aggregate_type IN ('security_incident', 'privacy_request', 'vendor_engagement', 'recovery_drill'));
```

另需可信的備份批次來源、隔離還原執行者，以及核定後的 OPS-01 目標。
