# UX5-LEDGER-DEV-2｜M14 收入認列的單幣檢查

[原卡 W01、W04、W05／UC-15-B、S15.2](../../../project/ux-v5-workpackets/UX5-LEDGER.md) · [G20-08](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/correction-plan.json#L1654-L1716) · [#191 原始診斷](../../diagnostics/ux5-ledger-mixed-currency.md)

兩張合成應收各收 1050，未稅 1000、稅 50。一張 TWD、一張 USD 時，舊版把兩筆未稅額加成 2000，交換排程順序就改變回應幣別。正式和試跑各兩次均回 202。修正後四次均回 **409 `revenue_run_mixed_currency`**，沒有批次 ID 或金額，每次僅追加一筆拒絕稽核。

## 版本與實際入口

- 反例版 `d0fbb4aeed51b87c3357f54eef3190107aad83c9` 用 `git archive` 暫存副本執行。派工工作樹 `codex/ux5-ledger-dev-2` 的起始 `origin/dev` 為 `2418d977bd9a697f5e13ebbe690171310aa4c205`，含 #191 `02e27a9c6eee6991c4ee722ce5dbfd155d1e8154`。兩版 M14 服務與診斷相同，診斷 SHA-256 為 `798edcf9927e40b50c38d6aea70d8acf135b74e62f69a79f27aa02807472cf56`。
- 本機完整程式與測試版 `b7ef1efb39e3d4388a02449a15b1b1b20365adc3`。後續只加入本紀錄。候選完整 SHA、同版重跑及 PR 連結見本卡 handoff 與 PR 本文。
- [回歸測試](test_ux5_revenue_currency.py) 用 `PlatformRuntime.bootstrap` 的 test 環境、M14 plugin、FastAPI TestClient 和 Seeder。M02 合成接受及生效事件經 M14 consumer，應收、付款意圖和已付回呼經正式 HTTP。身分、稅務設定、證據和供應商為合成替身，儲存使用 M14 的 `InMemoryRepository`。沒有啟動伺服器或送出真實款項。
- `plugin._context_resolver` 由登入身分取得租戶與角色。[M14Controller](../../../apps/api/src/modules/finance_control/http.py) 把 `finance_operator` 的 `POST /api/v1/finance/revenue-runs` 送到 [FinanceControlService.run_revenue_recognition](../../../apps/api/src/modules/finance_control/service.py)。期間、截止、政策、已認列、付款、契約與 `prepaid_after_refund_hold` 篩選完後，`_revenue_currency` 驗證實際入選排程，才加總未稅與剩餘預收、建立 manifest 和批次。未引入匯率。
- 交易內的 `ConflictError` 觸發 `_run_command` 回滾，`_audit_failure` 另留 `denied`。測試核對租戶、操作者、動作、關聯 ID，移除這筆後比對完整快照。已成功的同鍵同文仍讀原收據。新鍵命中既有 run key 及 `finance_checker` 經 `POST /api/v1/finance/revenue-runs/{run_id}/approval` 核准時，也檢查原入選集合與批次幣別。讀取與退回仍可用。

## G20-08 逐項結果

| 情境 | 正式入口測試 | 實際結果 |
| --- | --- | --- |
| 正反序、正式與試跑、同鍵再送 | `test_mixed_currency_denies_atomically_on_first_call_and_retry` | 四組各兩次 409。每次 run、run key、認列、認列鍵、分錄、成功冪等、outbox 增量全為 0，只有 denied +1。 |
| 同幣多筆、授權、過帳與晚到資料 | `test_single_currency_posts_only_reviewed_schedules_once` | TWD、USD 各兩筆，試跑 calculated、正式 review_pending，未稅 2000、剩餘預收維持原值 100。覆核者建批 403，核准試跑 409，錯版 412。晚到異幣在新截止日遭拒。原批 GET 重讀 manifest、異人核准後為 posted v2，兩筆認列、一張借貸各 2000 的分錄、兩筆對應的 finance.revenue_recognized。過帳前後重播原收據不增加寫入。 |
| 退回及恢復 | `test_denied_key_recovers_after_posting_one_period` | 兩期混幣先拒，單獨送核一月 TWD，再用原鍵原文只選到未過帳的二月 USD。兩個批次、兩張各自幣別的分錄，保留原拒絕稽核。 |
| 零額與空集合 | `test_zero_schedule_has_currency_even_when_total_is_zero` | 一月免費、二月付費的 USD 應收，一月試跑入選一筆 0 USD。加入 TWD 仍拒。截止早於全部排程時維持 0 筆、兩個 0 TWD。 |
| 既有異幣批次 | `test_existing_mixed_batch_cannot_be_resubmitted_or_posted` | 僅本例用 `replace_for_test` 模擬已建批後第二筆排程幣別變動。新鍵重送與核准各回 409，原版次仍可讀，可選 reject 退回為 failed，無過帳。 |
| 退款保留額 | `test_refund_holds_filter_before_currency_check_and_block_stale_approval`、`test_posting_respects_reserved_future_period` | 走退款預覽及帶摘要送核，未執行退款。保留額變動使原覆核回 409。TWD 全額保留列為例外，USD 兩期保留一期後只計 1000、剩餘 0。單幣可過帳一月，二月保留款不能重認。 |

## 實跑命令

Python 3.12.3、pytest 9.2.0，從工作樹根目錄執行。下列診斷未改判準，新增測試由 CI 既有模組套件收集。

```bash
python3 -B tests/diagnostics/ux5-ledger-mixed-currency.py
python3 -B tests/diagnostics/ux5-ledger-mixed-currency.py --controls-only
python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/finance_control
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v4_finance.py qa/test_ux_v4_analytics.py qa/test_synthetic_world.py
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/e2e/ux5_uat/test_revenue.py::test_ledger_and_http_boundary tests/e2e/ux4_uat/windows/test_scenario_fixture.py::test_taipei_periods_and_recognition
python3 -B scripts/validate_contracts.py
```

| 執行版本與檢查 | 退出碼與觀察 |
| --- | --- |
| 反例版、起始版各跑兩條診斷 | 兩版均完整退出 1、violations=4，同幣對照退出 0、violations=0。舊混幣每次多一批、一個索引、一筆成功收據及一筆成功稽核，診斷沒有執行過帳。 |
| `8451964d7d48f4a637b2e8e454a96b76c11b93c6` → `bc6a7306c3f4ec3b76236b066040cb7ef9dd1cfb` | `python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/finance_control/test_ux5_revenue_currency.py -k mixed_currency` 從退出 1、四例誤回 202 變為退出 0、四例通過。 |
| `54db9542f844c583e5e9902a1f8a92f61c71740f` | 同一測試檔改用 `-k 'not mixed_currency_denies'`，退出 1。四例通過，既有混幣批次的覆核仍回 200 posted，據此延伸檢查既有批次重送。 |
| `afc1a581e83ee6e445355d5104f371fcb374d27f` → `1904dba93b8d08295fc17ffbd04c29214d751016` | 同一測試檔改用 `-k 'existing_mixed_batch or refund_holds'`，從退出 1、兩例失敗（重送 202、核准 200 posted）、一例通過，變為退出 0、三例通過。 |
| 完整程式與測試版的兩條診斷 | 各退出 0、violations=0。完整診斷四次 409，四次同幣對照 202。 |
| 同版 M14 | 退出 0，53 通過，含本卡 12 例。 |
| 同版財會、分析及合成世界 QA | 退出 0，44 通過。 |
| 同版 S15.2 讀取邊界、台北期間與認列 | 退出 0，兩項不開監聽埠的 HTTP 測試通過。 |
| 同版契約驗證 | 退出 0，240 operations、407 schemas、64 event contracts。 |

三組 pytest 均無略過，各有一則 Starlette TestClient 搭配 httpx 的棄用警告。完整診斷會逐行輸出合成入選 ID、HTTP 問題與前後計數，可用上述命令重取。

## 驗收邊界及交接

[OpenAPI](../../../api/openapi.yaml) 的 RevenueRunRequest 沒有幣別或逐案篩選欄位。可依既有期間分開時已驗恢復，完全重疊的異幣排程仍會阻擋，需另經契約決策才可直接按幣別選案。維持 RevenueRun 單幣及原有預收口徑，BIZ-FIN-01 稅務、認列政策仍待核定。未改 API、RBAC、事件或 migration。靜態核對 `0001_domains.sql` 的單一 currency 及 numeric(20,6) 金額、`0003_business_guards.sql` 的 `finance.guard_recognition_run`。部署回退不需資料轉換。若撤回檢查，須先停用混幣建批及覆核以免重現錯加。未驗 PostgreSQL、跨程序重啟、實機畫面與外部會計。

Antigravity 同 SHA 獨審、GitHub 同候選 CI、合併及合併後驗收待原生流程記錄。合併後由 UX5-REFUND-DEV-2 同步再接手同檔。母卡 UX5-LEDGER 保留全部 W、UC-15、G20-05／06、完整畫面及整鏈驗收，含 E2E-05、`operational_acceptance_sha` 與 `ux_v5_acceptance_report`。
