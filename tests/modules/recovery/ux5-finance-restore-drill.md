# UX5-OPS-DEV-29 財務還原演練

接回 UX5-OPS 的 G17（G-N01、G-E02）。本機 PostgreSQL 16.2 的合成演練確認一項未解風險。**核准後、送出前的備份若遺失退款鍵，換鍵重試會再出款。** 請 Supervisor 交 UX5-REFUND 接回，協調持有 `finance_control/service.py` 的 UX5-REFUND-DEV-6。本卡不改產品、不登錄母卡驗收，也不取代 #670。

## 如何重現

從 repo 根目錄執行。最小測試會建立相同的隔離資料庫，輸出 xfail 的查詢與送出紀錄。

```sh
export PYTHONPATH="$PWD/apps/api/src:$PWD"
python3 -m pytest -q -rx tests/modules/recovery/test_ux5_finance_restore_drill.py::test_approved_restore_changed_key_must_never_pay_twice
python3 scripts/recovery_drill.py --source finance
```

`status=passed` 與退出碼 0 表示備份還原完成。換鍵安全性另看 `refund_duplicate_detected`（本次 true）及 `refunds.approved.changed`，不得據此放行退款。每列從同一假付款端已收原請求的歷史獨立開始，使用不同命令冪等鍵。A、B 分別是 `provider-key-1`、`provider-key-2`。表中次數包含第一次送出，金額均為同一筆 TWD 40。

| 還原版本 | 重試 | 累計查詢 | 累計送出 | 結果 |
| --- | --- | --- | --- | --- |
| approved | A | 2（A、A） | 1（A） | 已調帳 |
| approved | B | 2（A、B） | 2（A、B） | 兩筆假付款，還原庫僅一張傳票 |
| submitted | A | 2（A、A） | 1（A） | 已調帳 |
| submitted | B | 1（A） | 1（A） | 拒絕換鍵 |
| reconciliation_required | A | 2（A、A） | 1（A） | 已調帳 |
| reconciliation_required | B | 1（A） | 1（A） | 拒絕換鍵 |

1. `_refund_backups` 用 `Durable`、正式 `PostgresRepository` 與 `FinanceControlService` 建立已付款發票及核准退款，備份 approved。第一次以 A 執行，假端收到款項指令時在回覆前備份 submitted，逾時寫回後備份 reconciliation_required。假端隨後確認 A。
2. 還原 approved 後，`execute_refund.prepare` 看到空的 `provider_idempotency_key`，將呼叫端的 B 寫入。第二階段只查 B，查無便送 B。原付款、幣別及金額均相同。另兩個還原點已保存 A，換鍵先報 `provider_idempotency_key_mismatch`。
3. 建議由服務依租戶、退款識別及不可變核准版本固定付款鍵，首次執行與災後重試都驗證同一鍵。既有未綁鍵資料須以獨立紀錄核對原筆，無法證明時限查原及人工對帳，禁止憑新鍵查無即送。修正後重新跑六列及未知結果重試，移除只捕捉 `DuplicateApprovedRefund` 的 strict xfail。其他例外仍失敗，意外通過也會令套件失敗。

## 驗證範圍

| 項目 | 原始碼與實測 |
| --- | --- |
| 入口 | 基準 `cd2aae3afd514c33dc0ace52c0a6bfc90af3cece` 的 `scripts/recovery_drill.py --source finance` 退出 2。現由同一 main 及 SOURCES 分派至 `scripts/recovery_finance_drill.py`。原三種來源無行為調整。 |
| 資料與權限 | 沿用兩個 PostgreSQL 測試檔的來源 fixture，套用 numbered migrations、M14/001、finance-control-persistence 與 spending-persistence 提案。只有來源初始化沿用範本。每次還原都以 pg_dump -Fc 與 pg_restore --single-transaction 寫入新空庫。逐一比較 35 張 finance 表的筆數、numeric 欄總額與完整列摘要，逐傳票查借貸，完成版一張傳票兩行，借貸各 40。還原後以無權角色、其他租戶操作付款和退款均拒絕（403、404）。 |
| 供應商 | `_supplier` 透過掛載的 HTTP 端點重送同一放行命令。庫外日誌與假付款端保留，放行前版本只查原筆，完成版回放原回執，均為 paid、同一指令、累計一次。另將日誌也回退並啟用只查模式，結果 unknown、payment_terms_unproven，累計仍一次。 |
| 故障 | 共用 _damage、_verify_manifest 與 SHA-256。損壞或遺失 dump／balances、版本不符皆於建庫前失敗。預建 finance schema 製造真實還原衝突，查 core、finance 無殘表並刪除失敗目標。逐例比較前後資料庫清單。缺工具退出 1。 |

只在私有 Unix socket、臨時日誌及合成身分下執行，未使用真實付款服務、正式資料或手動指定 DSN。無 UI、契約、migration 或 CI 設定變更。外部付款端查原能力、日誌獨立保存、正式備援目標及跨模組還原仍待原卡驗收。治理 PG 仍限 hosted。

## 執行紀錄

本次首次交審，程式與測試固定於 `de3b1f33ec90011b55e24ddc34cb108c823c3dd6`，後續僅補本紀錄。兩個財務既有套件及其他來源在開發期間執行，未改其測試與產品。候選完整 SHA、同版快檢與 PR 由交接紀錄對照。下表依序列通過、失敗、略過、預期失敗。CLI 每次算一例。

| 命令 | 退出碼 | 通過 / 失敗 / 略過 / xfail |
| --- | --- | --- |
| `PYTHONPATH=apps/api/src:. python3 -m pytest -q -rx tests/modules/recovery/test_ux5_finance_restore_drill.py` | 0 | 13 / 0 / 0 / 1 |
| `python3 scripts/recovery_drill.py --source m10` | 0 | 1 / 0 / 0 / 0 |
| `python3 scripts/recovery_drill.py --source people` | 0 | 1 / 0 / 0 / 0 |
| `python3 scripts/recovery_drill.py --source governance` | 1 | 0 / 1 / 0 / 0，hosted_postgres_required |
| `python3 scripts/recovery_drill.py --source finance` | 0 | 1 / 0 / 0 / 0，含換鍵重複警示 |
| `PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/modules/recovery/test_ux5_{,people_,governance_}restore_drill.py` | 0 | 60 / 0 / 8 / 0，治理 hosted 限制 |
| `python3 -m pytest -q tests/modules/finance/test_ux5_spending_postgres.py` | 0 | 46 / 0 / 0 / 0 |
| `python3 -m pytest -q tests/modules/finance_control/test_ux5_postgres_persistence.py` | 0 | 27 / 0 / 0 / 0 |
| `git diff cd2aae3 --check` | 0 | 差異檢查通過 |

既有三檔初跑未設 PYTHONPATH，退出 2，收集錯誤 3、實跑 0。指定此工作樹的 API 後重跑如表。快檢使用 `PYTHONPATH="$PWD/apps/api/src:$PWD" python3 scripts/run_quick_checks.py --base cd2aae3 --candidate HEAD`。完整 CI 在 Codex 獨審後由候選流程啟動。
