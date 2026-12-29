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

## 還原後不重複付款（G17）

業務資料回到付款之前，付款端仍保有原來的付款。`70687df2` 會再送一次。現在由[付款日誌](../../../database/proposals/ux-v5/ledger/spending-persistence-contract.md#付款日誌)擋下。

| 還原點 | `70687df2` 累計送出／不同鍵 | 修正後 |
| --- | --- | --- |
| 付款完成 | 1／1 | 1／1 |
| 放行前 | 2／1 | 1／1 |
| 組批前 | 2／2 | 1／1 |

`70687df2` 加上[草稿測試](test_ux5_spending_restore.py)的原版 25 案，結果為 23 失敗、2 通過，全部是斷言失敗。

| 範圍 | 測試檔 | 還原的方式 |
| --- | --- | --- |
| 正式 HTTP 路由，含矛盾證據、帳戶變更、舊鍵接管、日誌遺失與故障 | [test_ux5_spending_restore.py](test_ux5_spending_restore.py) | 換回記憶體資料 |
| 三個還原點、中斷後還原、日誌遺失、資料庫與日誌一起回退 | [test_ux5_spending_postgres.py](test_ux5_spending_postgres.py) | 由 PostgreSQL 資料庫副本啟動新的應用程式 |
| 六個程序同時送出同一鍵，六個程序各以不同鍵預留同一筆應付，送出前後強制終止，查詢與送出交錯 | [test_ux5_payment_journal.py](test_ux5_payment_journal.py) | 真正的獨立程序，付款端是檔案 |

與草稿不同的地方：

- 草稿把送出紀錄放在付款替身的記憶體內。現在是磁碟上的日誌，與付款端和資料庫都分開。
- 帳戶變更後重建批次，草稿會停在未知。現在沿用日誌中的原帳戶，查回原銀行明細，新帳戶不付款也不顯示已付款。
- 重送前也先查詢。付款端若已補上付款，就不再送出。
- 確認未執行的指令也能再查原筆，不必先申請重送。

改壞實驗：分別移除 15 項防護，每一項都至少有一個測試失敗。後加的兩個反例也做過：移除「其他有效指令」檢查，六程序預留測試失敗；不設定只查模式，一起回退的兩個案例都失敗。

資料庫與日誌一起回到付款之前時，分兩種情況：

| 付款端 | 只查模式的結果 |
| --- | --- |
| 仍記得原指令 | 重建的批次算出同一把鍵並查到付款。日誌沒有送出紀錄，因此顯示未知，待人工核對 |
| 已無紀錄，回覆「未執行」 | 停在需處理，附證明重送也拒絕，重新啟動後仍拒絕 |

第二種情況**只有**只查模式能擋。未設定時會重複付款。

## 同時修正的缺陷

放行剛提交、付款端尚未收到指令時，若有人查詢原筆，會得到「未執行」。原程式隨後丟棄放行得到的付款結果，批次停在需處理。現在以較晚送出的結果為準。`an_inquiry_that_overtakes…` 在舊邏輯得到 `repair_required`，修正後為 `paid`，付款端只收到一次。

## 未驗

付款端、供應商主檔、憑證與證據都是替身。資料庫副本由 `CREATE DATABASE … TEMPLATE` 產生，不是 `pg_basebackup` 或 WAL 還原。跨主機磁碟區、斷電、正式帳號權限與資料量由部署環境驗證。

資料庫與日誌同時遺失時，程式無法得知曾經付款，須依[還原步驟](../../../database/proposals/ux-v5/ledger/spending-persistence-contract.md#還原與首次升級)先設為只查。
