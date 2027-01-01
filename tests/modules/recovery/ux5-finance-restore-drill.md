# UX5-REFUND-DEV-8 退款還原防重

接回 `UX5-REFUND`（W01、W03、W04、W05）與 `UX5-OPS`（G17）。備份還原後，同一筆已核准退款不會再因換鍵而第二次出款。本卡不登錄母卡驗收。無 migration、OpenAPI 或 CI 設定變更。

分支 `claude/ux5-refund-dev-8`，基準 `e0506c1a83d43fb87cde634cbc2c8ef03eae5601`（含 #760 的 `efd828345f0b1e9db5bf5160c37717c4bb167c79`）。以 merge 承接 `antigravity2/ux5-refund-dev-8` 的 `53a6304762070d682f322ad50fd6620552e9ff3c`（#788）。程式與測試固定於 `465a35d271caa1b11cee2ebbc28dfc0fdd63917d`，其後只補本紀錄。

## 原因與修正

原本的 `execute_refund` 看到 approved 且資料庫無鍵，就把新鍵查無結果當成首次出款。還原會抹掉鍵，所以這個判斷不成立。

- `ports.py` 的 `RefundDispatchJournal` 記在業務庫之外，做法同 `finance/journal.py` 的 `PaymentJournal`。檔案是 `$XDG_STATE_HOME/longhao/refund-dispatch.sqlite3`，未設定時用 `~/.local/state`。記憶體版 repository 則隨物件保存，不受快照還原影響。
- `approve_refund` 在業務庫提交前預留一列。`execute_refund` 在呼叫付款端前把鍵綁進該列。
- 首次出款須有一列從未用過的預留紀錄。原鍵重送須付款端明確回覆 `not_submitted`，且鍵與業務庫或日誌所存相同。已知原鍵時，換鍵在查詢前就拒絕。
- 沒有紀錄、條款不符或設了 `LONGHAO_REFUND_LOOKUP_ONLY=1` 時，回 `409 refund_reconciliation_required`，不出款、不入帳，並保留待查標記。原鍵仍可查回並入帳。

承接後另修 `53a63047` 的三項缺陷。新測試在該版 4 敗 13 過，修正後全過。

| 缺陷 | `53a63047` 的結果 | 修正 |
| --- | --- | --- |
| 核准提交後才預留日誌 | 其間中斷，合法首次退款永遠待查 | 改在提交前預留，日誌不可用時核准不成立 |
| 業務庫已存原鍵，日誌缺鍵或遺失 | 付款端證明未送出也不能重送 | 認可業務庫所存原鍵，只查模式仍不送 |
| 日誌遺失後重新核准已有鍵的退款 | 預留列沒有原鍵，再次還原後第二把鍵會送出 | 預留時一併寫入業務庫所存原鍵 |

兩個並行測試原本假定勝出命令固定，偶發失敗，已改為讀取實際勝者。

## 六列結果

隔離 PostgreSQL 16.2，每列為同一筆 TWD 40。A、B 是 `provider-key-1`、`provider-key-2`。次數包含還原前的第一次送出。

| 還原版本 | 重試 | 基準：查詢／送出 | 修正後：查詢／送出 | 分錄 | 修正後結果 |
| --- | --- | --- | --- | ---: | --- |
| approved | A | A、A／A | A、A／A | 1 | `accounting_adjusted` |
| approved | B | A、B／**A、B** | A／A | 0 | `provider_idempotency_key_mismatch` |
| submitted | A | A、A／A | A、A／A | 1 | `accounting_adjusted` |
| submitted | B | A／A | A／A | 0 | `provider_idempotency_key_mismatch` |
| reconciliation_required | A | A、A／A | A、A／A | 1 | `accounting_adjusted` |
| reconciliation_required | B | A／A | A／A | 0 | `provider_idempotency_key_mismatch` |

業務庫與日誌都遺失時，approved 換 B 查詢 A、B，送出仍只有 A，結果 `refund_reconciliation_required`。接著用 A 查回，累計送出仍一次，分錄一筆。借貸合計各 40.000000。

## 驗收對照

命令皆以 `PYTHONPATH="$PWD/apps/api/src:$PWD"` 從 repo 根目錄執行。

| 驗收項 | 測試與修改位置 | 結果 |
| --- | --- | --- |
| 基準重現 | `pytest --runxfail tests/modules/recovery/test_ux5_finance_restore_drill.py::test_approved_restore_changed_key_must_never_pay_twice`，在 `e0506c1a` | 退出 1，`DuplicateApprovedRefund`，查詢與送出均為 A、B。`scripts/recovery_drill.py --source finance` 的 `refund_duplicate_detected` 為 true |
| 六列最多出款一次 | `test_ux5_finance_restore_drill.py`；記憶體版 `test_six_row_restore_matrix_in_memory` | 15 過；六列全過 |
| 查無不等於未送出 | `test_approved_restore_without_journal_or_lookup_only_stops_changed_key`、`test_a_new_approval_carries_the_stored_key_into_a_lost_journal` | 通過，零次新送出 |
| 正常首次、查原、未送出恢復、AML 重查、職責分離 | `test_a_stored_key_the_provider_never_received_can_be_sent_once_more`、`test_ux5_refund_guards.py`、`test_explicit_failure_and_dispute_and_sod_regressions` | 通過 |
| 重啟、並行、同鍵重播 | `test_ux5_postgres_persistence.py`，各命令用獨立 repository，重啟為 PG immediate stop | 42 過，出款與分錄各一次 |
| 移除 strict xfail | `test_ux5_finance_restore_drill.py` 已無 `DuplicateApprovedRefund` | 原防重斷言實跑通過 |
| 同候選快檢、完整 CI、Codex 獨審 | 候選流程 | 待交審後執行，本紀錄不代填 |

## 回歸

| 範圍 | 退出碼 | 通過 / 失敗 / 略過 / xfail |
| --- | --- | --- |
| `tests/modules/finance_control`，不含 PG 持久化 | 0 | 214 / 0 / 0 / 0 |
| `tests/modules/refund`、兩個 `tests/diagnostics` 財務檔、`qa` 的 v4 finance、v4 recovery、v5 ops | 0 | 158 / 0 / 0 / 12 |
| `tests/modules/aml_cft`、`bonus` | 0 | 254 / 0 / 0 / 12 |
| `tests/modules/service_cases`、`contracts_entitlements` | 0 | 464 / 0 / 0 / 0 |
| `tests/modules/finance` | 0 | 94 / 0 / 0 / 0 |
| `tests/modules/ux5_ledger` | 0 | 51 / 0 / 0 / 0 |
| `tests/modules/ux5_subscription` | 0 | 107 / 0 / 0 / 0 |
| `tests/modules/analytics` | 0 | 404 / 0 / 0 / 13 |
| `tests/e2e/ux5_uat/test_ci_integration.py -k pins_pg16` | 0 | 1 / 0 / 0 / 0 |
| `tests/modules/recovery`，不含財務還原檔 | 0 | 895 / 0 / 19 / 0，略過者均為限 hosted 的治理 PG |
| `python3 scripts/recovery_drill.py --source finance` | 0 | `status=passed`，`refund_duplicate_detected=false` |

本機 `run_quick_checks.py` 未跑完。契約、型別檢查及 34 組中的 2 組（people、decision）通過後，為避免工作階段逾時而主動停止。同 SHA 快檢以 PR 的 hosted 結果為準。

退款的 12 項 xfail 是母卡既有待辦（G2 至 G22），本卡未增減。

## 限制與待接回

- **上線前須把日誌放在持久磁碟區**，由所有 API 程序共用，並與業務庫分開備份。遺失時，已核准未送出的退款會全部停下待查。付款端查原能力也須實證。
- 日誌若也回退或遺失，須在還原前設定 `LONGHAO_REFUND_LOOKUP_ONLY=1`。否則還原到核准之前再重新核准的退款，會被視為首次。此模式下新核准的退款也會永久待查。
- 待查退款若從未送出，目前沒有解除入口。首次部署時已核准而沒有日誌的退款也是如此。需另定具名核對程序，請 steward 決定。
- 還原到退款申請建立之前再重新申請，會得到新的退款識別。日誌以退款識別防重，不涵蓋這種情況，需人工對帳。
- 以上均為合成身分與假付款端。S16.1 至 S16.3 畫面、UC-16 營運驗收、Windows 原件、政策核定及兩項 required_acceptance 仍屬母卡。

---

以下為 UX5-OPS-DEV-29 的歷史紀錄，其中 approved 換鍵的風險已由上文修正。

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
