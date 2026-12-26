# UX5-OPS　G10：同一供應商與服務可重複立案

接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 第 4 節 UC-21-F 步驟 1，缺口來自 [DEV-25](ux5-ops-subflow-behavior.md#缺口)。

**為什麼不是 G4**：派工要求先做 G4。在 `origin/dev@2bfed5be8` 重跑 DEV-25 的重現程式，G4 已由 #549 修好，所以改做 G10。

| 項目 | 內容 |
| --- | --- |
| 重現 | 提交 `ddf11568` 只有測試。同一供應商與服務用另一案號送審，實際得到 200，規格要求先連既有供應商 |
| 根因 | `VendorGovernance` 只核對單一案號，未查同租戶的其他案件 |
| 修正 | 首次送審先找同一供應商與服務的未退出案件，找到就回 409 `VENDOR_SERVICE_ALREADY_ENGAGED`。有權查看原案的人才看得到原案號 |
| 並行 | PostgreSQL 以供應商加服務取得交易鎖，後到的命令會讀到先提交的案件 |
| 沿用行為 | 已完成退出的案件不擋新案。規格沒有明文，請審查者確認 |

修正版 `0ec63d66` 在隔離副本逐檔執行 `tests/modules/recovery` 與 `qa/test_ux_v4_recovery.py`，共 23 檔，全部退出 0：798 通過、19 略過。略過的是 hosted 限定的 PostgreSQL 案例，其中包含跨連線競爭 `test_one_open_vendor_case_per_service_across_connections`。該版 hosted `database-runtime-and-isolation` 已通過，見 [PR #564](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/564)。
