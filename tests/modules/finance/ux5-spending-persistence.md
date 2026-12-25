# 付款批次與成本紀錄的 PostgreSQL 驗證

[儲存契約](../../../database/proposals/ux-v5/ledger/spending-persistence-contract.md) · [差異表](ux5-ledger-difference.md)

## 重現

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -p no:cacheprovider tests/modules/finance/test_ux5_spending_postgres.py
```

測試以 `initdb` 建立一次性的 PostgreSQL 16 以上叢集，不能用 root 執行。缺工具時失敗，不會略過。每個案例使用獨立資料庫，套用全部正式 migration、M14/001 與兩份補充 SQL。

[test_ux_v5_ledger.py](../../../qa/test_ux_v5_ledger.py) 中 UC-15-C、E、F 的 HTTP 案例會在 PostgreSQL 上再跑一次，另加下列只有資料庫能證明的案例。

| 項目 | 測試 |
| --- | --- |
| 強制中斷資料庫、換新的程序後，六種清單逐欄相同，並可繼續查詢 | `every_record_is_read_back…` |
| 同一放行命令重送，付款端只收到一次 | `a_resent_release…` |
| 付款端已收款但結果未存，重送與新批次都不再付款，只查原筆 | `a_crash_before_the_answer…` |
| 過期版本不改變任何資料 | `a_stale_version…` |
| 兩個程序同時放行、建批次或歸類成本，只成功一次 | `two_processes…` |
| 直接寫資料庫也不能加第二筆有效指令、改金額或改成本歸屬 | `the_database_keeps…` |
| 其他租戶與其他模組讀不到 | `other_tenants…` |
| 任一表寫入失敗全部回滾，同一命令之後可成功 | `a_failed_write…` |
| 資料庫停止或缺表時回 503，不顯示為零筆 | `a_stopped_database…`、`a_database_without…` |

## 同時修正的缺陷

放行剛提交、付款端尚未收到指令時，若有人查詢原筆，會得到「未執行」。原程式隨後丟棄放行得到的付款結果，批次停在需處理。現在以較晚送出的結果為準。`an_inquiry_that_overtakes…` 在舊邏輯得到 `repair_required`，修正後為 `paid`，付款端只收到一次。

## 未驗

付款端、供應商主檔、憑證與證據都是替身。備份還原、正式帳號權限與資料量由部署環境驗證。
