# M14 財務控制的 PostgreSQL 接線驗證

[儲存契約](../../../database/proposals/ux-v5/ledger/finance-control-persistence-contract.md) · [差異表](../finance/ux5-ledger-difference.md)

`runtime.m14_host` 設定後，M14 改用 [postgres_repository.py](../../../apps/api/src/modules/finance_control/postgres_repository.py)。未設定時仍用記憶體。所需資料表還是提案，尚未編入正式 migration，因此正式環境不能啟用。

## 重現

原缺口 P1：收款後以新的程序讀同一筆付款軌跡，舊組裝回 404。同一案例經宿主組裝後讀回原紀錄。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -p no:cacheprovider tests/modules/finance_control/test_ux5_postgres_persistence.py
```

測試以 `initdb` 建立一次性 PostgreSQL 16 以上叢集，不能用 root 執行。缺工具時失敗，不會略過。

## 驗證內容

| 項目 | 測試 |
| --- | --- |
| 強制中斷後續做收款、認列、關帳、更正與匯出 | `the_whole_money_trail…`、`a_closed_month…` |
| 另一個程序接手，重送取回原結果 | `another_process…`、`a_resent_command…` |
| 退款結果未知時以原鍵查詢 | `an_unknown_payout…` |
| 兩個程序同鍵只留一筆，兩位覆核人只過帳一次 | `two_processes…`、`two_reviewers…` |
| 寫入中途失敗全部回滾，同一命令之後可成功 | `a_failure_while_writing…` |
| 租戶鎖以外的變動不會被覆蓋 | `a_row_changed_outside…` |
| 欄位放不下的金額拒絕，不自行捨入 | `amounts_the_columns_cannot_hold…` |
| 角色、schema 或宿主不完整時不提供服務 | `only_the_module_role…`、`an_incomplete_host…` |
| 資料庫停止時回報錯誤，不改用記憶體 | `a_stopped_database…` |

## 未驗

真實金流、稅務對照、會計檔案與憑證系統都是替身。備份還原、正式帳號權限與資料量由部署環境驗證。應付另有[自己的 PostgreSQL 驗證](../payables/ux5-persistent-composition.md)。付款批次與成本紀錄另見[付款與成本持久化](../finance/ux5-spending-persistence.md)。
