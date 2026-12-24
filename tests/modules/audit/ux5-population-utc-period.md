# UX5-AUDIT-DEV-14 稽核母體 UTC 期間

接回 [UX5-AUDIT W01、UC-20-A、S20.1](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的來源清單與鎖樣，並供 UC-20-B 封存原件授權重查使用。依[母體契約](../../../database/proposals/ux-v5/audit/population-lock-contract.md)核對 UTC 半開期間。

## 版本與重跑

隔離分支 `codex2/ux5-audit-dev-14` 同步 origin/dev `94902a37075efab31073bcced7b8c42e54d0339a`，含 DEV-13 `cfeb8845d10fe7d418db947666402e1915a4cf85`（git merge-base --is-ancestor 退出 0）。Python 3.12.3、pytest 9.2.0。僅 M14 來源頁與獨立清單宣告使用合成資料，透過正式 M14AuditEvidence 驗證。依序為 A 專測、B 既有回歸。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/audit/test_ux5_population_utc_period.py
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/audit/test_ux5_population_lock.py tests/modules/audit/test_ux5_snapshot_access.py
```

- 修前 `c41290c47a941e6106b5a3ed5a08181135122ee7` 僅加測試，A 退出 1，16 過、25 敗、0 略過。原函式探針未經過頁面驗證，正式入口先在 _page 回 AUDIT_POPULATION_INVALID_PAGE。測試將 created_at、updated_at 固定為 Z，隔離 occurred_at 的影響。
- 定位階段只套用修正版 audit_schema 變更，保留舊切片（evidence.py blob `da8fa60a30e2223f6de50ff3a8a0002af16908cc`）。A 退出 1，21 過、20 敗、0 略過。對 [2026-12-01, 2026-12-02)，12 月 1 日 00:30Z 納入，11 月 30 日 16:30-08:00 漏列。12 月 2 日 00:30Z 排除，12 月 1 日 16:30-08:00 誤納。
- 修正與新增兩項 metadata 驗證在 `f4d90145ba43f1481e07d93a6a74f697ef0dfecf`。交審提交僅再加入本紀錄，完整候選 SHA 由 handoff 與 PR head 核對。A 退出 0，43 過、0 敗、0 略過。
- 同版 B 退出 0，104 過、0 敗、0 略過，Starlette TestClient 使用 httpx 的棄用警告 1 則。

## 逐項驗證與限制

| 觸發情境 | apps/api/src/modules/audit/evidence.py 與呼叫端 | 修正結果與證據 | 未驗項 |
| --- | --- | --- | --- |
| 同瞬間正負偏移跨日、起訖點 | _rows 只解析一次，轉 UTC 後檢查核定上限，_observable 比較 UTC 日期，移除切片 | A test_utc_membership 覆蓋成功、失敗、拒絕、起點含、終點排除及前一微秒 | 合成來源 |
| 清單、擷取、封存重查 | service.py 透過 page、capture、require_source_access 共用 _rows | A 同一組向量逐筆核對清單與 manifest，範圍外兩入口均 404。B 回歸鎖樣與封存重查 | 未驗畫面 |
| 原件與版本漂移 | capture 沿用原始 occurred_at 與 population.digest，verify_population 核對獨立宣告 | A test_same_instant_does_not_hide_source_drift 等價時間改寫或事件版本改變均拒絕，原 snapshot 保留。B 覆蓋來源版本變動 | 正式來源回執待接 |
| 權限與核定時點 | _page、_rows、_observable | A 跨租戶、主體類型或 ID 不符、受限分類或動作均隱藏。晚於核定、時間格式無效或 metadata 偏移均拒絕 | 未驗 PG |
| 同候選審查與 CI | Antigravity 與 GitHub bus | 交審後依同一 SHA 記錄，待驗 | 未合併 |

OpenAPI 共用時間欄位限定 Z。audit_schema 僅對 M14 AuditEventPage 的 AuditEvent.occurred_at 使用獨立欄位副本接受數字時差，保留 date-time、精度及其他欄位驗證。未修改共用 OpenAPI、事件或 migration。既有 Z 資料相容，偏移原件若直接輸出至限定 Z 的 AuditSourceSnapshot 或清單仍有契約差異，正式對外接線前需 API steward 確認。未改母卡與外部專案。正式抽樣政策、來源完整性、持久化、正常 PostgreSQL RLS 十六項、畫面及其餘外部驗收均留在 UX5-AUDIT。
