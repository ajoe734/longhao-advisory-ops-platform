# UX5-LEDGER-DEV-3｜M14 請款至異人核准驗證

[母卡 UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) · [PR #323 固定修正要求 G20-05](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/correction-plan.json#L1196-L1280) · [API、事件、資料及唯一接線提案](../../../database/proposals/ux-v5/ledger/payables-contract.md)

## 版本與差異

- 分支 `codex/ux5-ledger-dev-3`，同步基線 `origin/dev@e1736cf22692877a839b35c8475b97bd029b4a34`。已執行 `git fetch origin`、`git merge-base --is-ancestor 1b4380feaa84c32ed03d2bb547fa9b77ef24613c origin/dev`，退出 0。完整程式與測試 head 為 `933ac86343f36c68f9e701ee36f145fb1bbd936a`。其後只加入本紀錄與提案。含文件的完整候選 SHA、PR 和同版重跑結果記在本卡 handoff 與 PR 本文。
- `git log --all -G 'class (Payable|ExpenseClaim|SupplierInvoice)|createPayable|approvePayable|supplier_invoice|/payables' -- apps/api/src tests/modules api/operation-catalog.json` 在實作前無命中。重跑時需排除本分支。另查開啟中的 PR、LEDGER 歷史與原生分支。#191、#363 涵蓋收入混幣診斷與修正，#369 處理退款重送。原 `finance_control/service.py::create_payment_intent` 的 payable 字樣指既有應收帳單，`commissions` 為獎金，UC-21-F 為供應商治理。舊版缺 UC-15-C 供應商應付操作，無舊請款命令可重播。
- 新增 `apps/api/src/modules/payables/` 下的 `__init__.py`、`ports.py`、`domain.py`、`service.py`、`http.py`、`composition.py`，本目錄 [命令測試](test_commands.py)、[HTTP 測試](test_http.py)、本紀錄及上列提案。未改中央產生器、事件、bootstrap、finance_control、UI、migration 或外部專案。
- 實跑 `PlatformRuntime.bootstrap(discover_modules=False)`、明示 `compose_payables`、`create_app` 與 FastAPI TestClient。合成身分沿用 `SyntheticAuthenticator`、`PeopleAuthenticator`，額外的兼職、撤權與跨戶案例只替換測試 issuer 的身分資料。原件、驗收及試算政策由本地 `Source` 提供。另以預設 discovery 驗證只載入一個 M14 且無應付路由。

## 驗收與原卡接回

| 驗收／觸發條件 | 正式行為與結果 | 證據與尚缺項 |
| --- | --- | --- |
| 1 原件、版本、重複發票，UC-15-C 步驟 1、E01 | `payable_id` 依租戶與權威原件識別產生。不同鍵、改版都指向原 ID，第二次建立回 409。同鍵併發回兩份同版收據，一份標重播。供應商、憑證、驗收、期間、金額、稅與成本欄位由 `PayableSource.current` 取得，缺動因與分攤版保留 null。 | A 的 `test_originals_receipts_and_financial_audit`、`test_new_source_versions_invalidate_submission_and_preserve_evidence`、`test_http_competition`。正式來源須提供穩定 ID 及同快照保證。 |
| 2 缺件、驗收及異人覆核，步驟 1–2 | draft → verified → submitted → approved。缺憑證／缺驗收 404，未驗收或跳步 409，來源失聯 503，原件或驗收換版 412。補件保留原案和舊版，重新送核。原建立人兼具兩角仍 403。 | A 的 `test_missing_evidence_recovery_and_no_implicit_policy`、`test_identity_and_separation`、`test_recheck_at_approval_and_recover`。S15.3 尚未接畫面。 |
| 3 身分、租戶、版本、收據與原子提交 | `Payables.execute` 先核對參與資格，再經 `runtime.commands` 及 `InMemoryAtomicStore.execute`。四次提交共 1 aggregate、4 收據、4 成功稽核、4 outbox，序號與版本各 1–4。歷史重播仍回舊版，GET 為最新版，副作用零增加。同鍵異文 409，缺前提 428。 | A 的 `test_real_router_and_historical_replay`、`test_spoofing_headers_and_write_shape`、`test_replay_cannot_restore_authority_or_bypass_entry`。僅記憶體交易，無持久化證據。 |
| 4 負向授權、競爭及回滾 | 未登入 401，偽租戶 header 400，跨戶讀寫 404，失效／服務／平台管理員無權 403。兩位覆核人競爭同一版，或同一覆核人用不同鍵經 HTTP 同時核准，均只成功一筆，另一筆 412。提案 schema 拒絕核准時比對整份 aggregate、receipt、audit、outbox 均不變，修復測試目錄後原鍵首次成功。 | A 的 `test_current_identity_before_receipt_and_tenant_isolation`、`test_two_checkers_compete`、`test_http_competition`、`test_catalog_failure_rolls_back_command_and_key`、`test_approval_schema_rollback_and_original_key_recovery`。PG 雙連線競爭與重啟待驗。 |
| 5 未確認付款、未核定政策，步驟 2、E02 部分 | `check_policy` 實跑零稅、合成稅率、上限含等號、超額、不同幣、稅別／稅額錯、政策缺漏／換版、超預算與帳戶未核實。非合成及 production 組裝拒絕。所有狀態固定 `simulation_only=true`、`payment_status=not_initiated`，不能自填已付。 | A 的 `test_trial_controls`、`test_zero_tax_policy_is_configurable`、`test_budget_and_account_block_submission`、`test_composition_cannot_enable_production_or_auto_register`。無公司核定政策，無支付命令或銀行結果。 |
| 6 同 SHA 審查、CI 與缺口 | 中央目錄未登錄時正式驗證回 500 `EVENT_CONTRACT_NOT_REGISTERED`，四類資料均為零。正例以臨時提案 schema 走實際 `EventCatalog.require/validate`。 | A 的 `test_central_registry_fails_closed_and_missing_port_stops`、`test_default_bootstrap_has_just_one_m14_and_no_payable_route`，另見 B–D。候選交 Antigravity 獨審及 GitHub bus 收錄 CI、merge。 |

## 自查發現及修正

三個最小案例保存在同一份 `test_commands.py`。在 `ebd3bf5d5ed758e52e9c077b68cda768ae82aeb4` 的程式與測試組合，命令 R 退出 1，3 失敗、37 未選。修正後 `933ac86343f36c68f9e701ee36f145fb1bbd936a` 退出 0，3 通過、37 未選。這是 owner 自查，尚無前輪獨審退修。

| 最小案例 | 修前 → 修後 | 修改位置 |
| --- | --- | --- |
| test_revoked_command_leaves_only_denial | 撤權重播 403 卻只有原 success → 多一筆 denied，原資源與 actor 相符，其餘不變 | `Payables.execute` 對可辨識的拒絕命令走平台 `record_denial` |
| test_approval_audit_tracks_actor_without_claiming_voucher_change | 核准誤列憑證、驗收和政策，漏核准人 → 只有 status 和 approved_by | `_handle` 比較提交前後欄位，補件另建歷史清單 |
| test_same_key_different_json_text_is_a_conflict | 用途末尾多空白被正規化成相同收據 → 409 | `execute` 讓平台對原始 JSON 欄位取指紋，僅保存時整理用途 |

## 實跑命令

工作樹根目錄，Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0。以下依序為 R、A、B、C、D、E、F。

```bash
export PYTHONPATH=.:apps/api/src
python3 -B -m pytest -q -p no:cacheprovider tests/modules/payables/test_commands.py -k 'revoked_command or approval_audit or different_json' --tb=short
python3 -B -m pytest -q -p no:cacheprovider tests/modules/payables --tb=short
python3 -B -m pytest -q -p no:cacheprovider tests/modules/finance_control --tb=short
python3 -B -m pytest -q -p no:cacheprovider qa/test_platform_runtime.py qa/test_synthetic_world.py qa/test_ux_v4_finance.py qa/test_ux_v4_analytics.py --tb=short
python3 -B scripts/validate_contracts.py
python3 -B scripts/check_public_repository.py
git diff --check e1736cf22692877a839b35c8475b97bd029b4a34...HEAD
```

程式 head 上 A、B、C 各退出 0，分別為 50（命令 40、HTTP 10）、53、55 通過，共 158 通過、0 失敗、0 跳過。每組各有一次 Starlette TestClient 使用 httpx 的棄用警告。D 退出 0，既有 14 模組、240 operations、407 schemas、64 events，正例 447、負例 475。E、F 退出 0。D 未涵蓋未晉升的提案。

合併後接回 LEDGER-W03 的正式支出來源、成本分攤／沖銷與 W05 的待核及月結阻塞。UC-15-C 步驟 3–4、E02 出款未知查原筆、銀行回執、會計接收、S15.3 瀏覽器及完整母卡 E2E 仍待驗。未啟動服務、Docker 或瀏覽器。母卡 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍需該卡合併版實證，本卡不代填。
