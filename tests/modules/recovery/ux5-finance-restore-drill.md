## UX5-REFUND-DEV-8 退款還原原意圖防重與六列 PG16 正式重驗

接回 `UX5-REFUND`（W01、W03、W04、W05）與 `UX5-OPS`（G17）。基準為 `origin/dev@9a2f92d4ef00a9d46417489ae785b9052725aad1`（保留 `#760` `efd828345f0b1e9db5bf5160c37717c4bb167c79`），分支 `antigravity2/ux5-refund-dev-8`。本卡不修改母卡 `UX5-REFUND` 或其候選、不登錄母卡驗收；正式政策核定、S16.1 至 S16.3 畫面、Windows 原件、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 全數保留於母卡。合併後交 OPS 沿共同版補驗。無資料庫 schema、migration 或 OpenAPI 契約變更（`git diff --exit-code origin/dev...HEAD -- database api` 退出碼 0）。

### 修正前重現（`9a2f92d4ef00a9d46417489ae785b9052725aad1`）

- `PYTHONPATH="$PWD/apps/api/src:$PWD" python3 -m pytest -vv --runxfail tests/modules/recovery/test_ux5_finance_restore_drill.py::test_approved_restore_changed_key_must_never_pay_twice`：
  `FAILED DuplicateApprovedRefund: {'journals': 1, 'outcome': 'accounting_adjusted', 'queries': ['provider-key-1', 'provider-key-2'], 'rejections': ['forbidden', 'resource_not_found'], 'submissions': ['provider-key-1', 'provider-key-2']}`
- `PYTHONPATH="$PWD/apps/api/src:$PWD" python3 scripts/recovery_drill.py --source finance`：
  `refund_duplicate_detected: true`（`approved` 還原點換鍵後對外送出兩次）。

### 根因與修正摘要

- [ports.py](../../../apps/api/src/modules/finance_control/ports.py)：新增獨立於業務資料庫外的耐久出款帳本 `RefundDispatchJournal`（與 `modules/finance/journal.py` `PaymentJournal`、`modules/legendflow_delivery/ports.py` `SendJournal` 同架構），磁碟模式使用 `XDG_STATE_HOME/longhao/refund-dispatch.sqlite3` 搭配 `PRAGMA synchronous=FULL` 與 `BEGIN IMMEDIATE` 序列化跨程序存取，並支援 `LONGHAO_REFUND_LOOKUP_ONLY` 復原只查模式；合成模式使用記憶體 SQLite。同時為 `FakeRefundProvider` 補記 `query_calls` 與 `submitted_transfers`，並於 `RefundProviderPort.query` 註明 `None` 不證明未送出。
- [repository.py](../../../apps/api/src/modules/finance_control/repository.py)：在 `InMemoryRepository` 的 `_state` 之外掛載 `refund_journal`，使 `replace_for_test` 僅回退業務快照而不抹除獨立帳本。
- [service.py](../../../apps/api/src/modules/finance_control/service.py)：將 `resolved_refund_journal` 納入 `production` fake-adapter 檢查；`approve_refund` 以 `ON CONFLICT DO NOTHING` 預留 `(tenant_id, refund_id, terms_sha256)`（AML 重核不覆寫既有鍵或 `held`）；`execute_refund` 移除原本 `first_attempt = approved and original.provider_idempotency_key is None` 的啟發式判斷：
  1. 查詢通路前先查 `refund_journal` 與 `owner_of_key`，若既有綁定鍵或同租戶他案已占用則直接回 `409 provider_idempotency_key_mismatch`。
  2. 僅當 `durable_key is None`、`not lookup_only`、存在匹配條款的預留列且 `provider_key is None`、`sent=0`、`held=0` 才可首次送出；僅當通路明確回覆 `not_submitted` 且與既有綁定鍵相符（`not query_only`、`not lookup_only`、`not held`、條款一致）才可原鍵重試。
  3. 缺乏可證明的未送出依據（日誌遺失、`held=1`、條款不符或 `LONGHAO_REFUND_LOOKUP_ONLY=1`）且通路查無既有嘗試時，寫入 `held=1`（不寫入呼叫端新鍵至 `finance.refund.provider_idempotency_key`），回 `409 refund_reconciliation_required`，零提交、零分錄。
  4. 提交前以 `claim_for_submit` 原子綁定 `provider_key` 與 `sent=1`；`execute_refund.finalize` 與 `receive_refund_webhook` 確認後回寫 `record_known(..., hold=True)`。
- [recovery_finance_drill.py](../../../scripts/recovery_finance_drill.py) 與 [test_ux5_finance_restore_drill.py](test_ux5_finance_restore_drill.py)：三個還原點全面強制驗換鍵拒絕；新增 `refund_unproven_history`（業務庫與日誌同時遺失）探測；移除 `DuplicateApprovedRefund` 與其 `@pytest.mark.xfail(strict=True, ...)`，保留原防重斷言並以正式測試全綠通過。

### 修正後 PG16 六列與日誌遺失實測結果

金額均為同一筆 TWD 40，完成後 `debit = credit = 40.000000`，`refund_duplicate_detected: false`，`supplier` 三例（`before_release`、`after_result`、`lookup_only`）全數只提交一次。A = `provider-key-1`，B = `provider-key-2`。

| 還原版本／條件 | 重試鍵 | 累計查詢 | 累計送出 | 分錄數 | 結果 |
| --- | --- | --- | --- | ---: | --- |
| approved（日誌保留） | A | 2（A、A） | 1（A） | 1 | `accounting_adjusted` |
| approved（日誌保留） | B | 1（A） | 1（A） | 0 | `provider_idempotency_key_mismatch` |
| submitted（日誌保留） | A | 2（A、A） | 1（A） | 1 | `accounting_adjusted` |
| submitted（日誌保留） | B | 1（A） | 1（A） | 0 | `provider_idempotency_key_mismatch` |
| reconciliation_required（日誌保留） | A | 2（A、A） | 1（A） | 1 | `accounting_adjusted` |
| reconciliation_required（日誌保留） | B | 1（A） | 1（A） | 0 | `provider_idempotency_key_mismatch` |
| approved（日誌亦遺失） | B（查無） | 2（A、B） | 1（A） | 0 | `refund_reconciliation_required`（阻擋出款，DB 維持 `approved` 無鍵） |
| approved（日誌亦遺失，續） | A（原鍵） | 3（A、B、A） | 1（A） | 1 | `accounting_adjusted`（安全查回並入帳） |

### 驗收與回歸證據（AI_COLLABORATION_GUIDE §0.7）

環境：Python 3.12.3、pytest 9.2.0、隔離 PostgreSQL 16.2（私有 Unix socket）、合成身分與假通路；未啟動產品伺服器、瀏覽器或 Compose。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| approved 備份還原後換鍵防重 | `ports.py` `RefundDispatchJournal`、`repository.py` `InMemoryRepository`、`service.py` `approve_refund`/`execute_refund`/`receive_refund_webhook` | `9a2f92d4`：`DuplicateApprovedRefund`（送 A、B 兩次）→ 修正版：`provider_idempotency_key_mismatch`（只送 A 一次，零新查詢／零分錄） | `PYTHONPATH=apps/api/src:. python -m pytest -vv tests/modules/recovery/test_ux5_finance_restore_drill.py` → exit 0，15 過 / 0 敗 / 0 略 / 0 xfail | 真實金流 adapter 契約與正式持久卷部署由原卡與 OPS 負責 |
| 六列財務還原與日誌遺失 | `scripts/recovery_finance_drill.py` `_refund_replay`/`_run`、`test_ux5_finance_restore_drill.py` | `9a2f92d4`：`refund_duplicate_detected=true` → 修正版：`refund_duplicate_detected=false`，六列＋日誌遺失全過，借貸 40.000000 | `PYTHONPATH=apps/api/src:. python scripts/recovery_drill.py --source finance` → exit 0，`status=passed` | 僅涵蓋合成 M14 PG16 還原；未覆蓋正式環境備援目標 |
| PG16 還原、lookup-only 與跨程序競態 | `tests/modules/finance_control/test_ux5_postgres_persistence.py` | 新增：完整日誌回退換鍵拒、日誌遺失＋`LONGHAO_REFUND_LOOKUP_ONLY`（`None`/`not_submitted`）、3 路競態＋精確重播 | `PYTHONPATH=apps/api/src:. python -m pytest -q tests/modules/finance_control/test_ux5_postgres_persistence.py` → 首次 39 過 1 敗（測試刪 row 漏刪 `refund_allocation`），補刪後重跑相關 4 項 exit 0 全過（合計 40/40） | 跨主機共用磁碟鎖與正式維運演練需 OPS 補驗 |
| 記憶體、HTTP 與六列矩陣 | `tests/modules/finance_control/test_ux5_refund_restore_identity.py`、`test_ux5_refund_guards.py` | 新增 11 項單元／六列／競態／AML／失敗／拒付／SoD，及 HTTP 回退與日誌遺失案例 | `test_ux5_refund_restore_identity.py`（修 2 測試夾具後重跑 11/11 過 exit 0）；`test_ux5_refund_guards.py`（82 過 exit 0） | 合成身分與假通路 |
| 既有退款、AML、帳務、訂閱、獎金、客服、分析與復原回歸 | 各既有套件未改動 | 確認無破壞既有 AML 重查／重核、未知查原、明確失敗、拒付、重複收款保留收入與同鍵重播 | 各別 exit 0：`test_m14_uat.py` 16 過；`test_m14_contract_worker_http.py` 44 過；`test_m14_security_automation.py` 7 過；`test_ux5_payment_collection.py` 31 過；`test_ux5_revenue_currency.py` 12 過；`tests/modules/refund` 29 過 / 12 xfail（母卡既有）；`qa/test_ux_v4_finance.py` 11 過；`qa/test_ux_v4_recovery.py` 16 過；`test_ux5_remaining_gap_fix.py` 13 過；`test_ux5_command_recovery.py` 3 過；`test_ux5_restore_drill.py` + `test_ux5_people_restore_drill.py` 41 過；`ux5_ledger` 51 過；`bonus` 9 過 / 12 xfail（既有）；`aml_cft` 245 過；`ux5_subscription` 107 過；`service_cases` 375 過；`analytics` 404 過 / 13 xfail（既有）；`diagnostics/test_ux5_finance_control_persistence.py` 76 過 | 各 xfail 為母卡既有待辦，非本次退化 |
| 契約、文件、CI 清單與型別檢查 | 未改 `database/`、`api/`、`.github/` | 確認 `test_ux5_refund_restore_identity.py` 未誤觸 PG16 清單偵測 | `test_ci_integration.py::test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests` 1 過 exit 0；`validate_contracts.py` 過（360 ops / 705 schemas / 84 events）；`validate_docs.py` 過；`git diff --exit-code origin/dev...HEAD -- database api` exit 0；`git diff --check` exit 0 | 完整 CI 與 Codex 獨審待 PR 流程完成 |

### 未驗與保留項

- `UX5-REFUND` 母卡保留：S16.1–S16.3 繁中畫面、UC-16 三流程共同版營運驗收、Windows 原件、`operational_acceptance_sha`、`ux_v5_acceptance_report`。
- 外部條件保留：終止判定、退費公式、替代退款路徑與拒付政策維持 TBD；真實付款端與獨立持久卷 `XDG_STATE_HOME/longhao/refund-dispatch.sqlite3` 維運部署尚未上線。
- 歷史紀錄保留如下。

---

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
