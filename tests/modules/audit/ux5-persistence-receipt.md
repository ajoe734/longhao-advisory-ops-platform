# UX5-AUDIT-DEV-16 稽核 PostgreSQL 逐案收據

[UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的 [DEV-15 恢復驗證](ux5-persistence-recovery.md) 及 [RLS 驗證](ux5-population-schema.md) 共用此觀測入口。原 job 僅有 199 passed，無法補認兩案通過。未重派該 job。

分支 `codex2/ux5-audit-dev-16`，fetch 後起點與 origin/dev 同為 `e1736cf22692877a839b35c8475b97bd029b4a34`，`git merge-base --is-ancestor 9fd1b2f8e5d41eb6d5954514df6f5f0c6ddc386e origin/dev` 退出 0。交審 head 以本卡 CANDIDATE_SHA 和 PR head 核對。下表的程式驗證版為 `f0dbb31721c5c866ebccc23aa5e059b25cfacf8b`，後續只補本頁。

## 如何讀取

[ci.yml](../../../.github/workflows/ci.yml) 的 contracts-and-documentation 使用完整 Git 歷史。於 Module test suites 的 tests/modules/audit/ 群組搜尋單行 `AUDIT_PG_RECEIPT `，取其後 JSON。原入口為 `python -m pytest -q -p no:cacheprovider tests/modules/audit/`。缺收據、無法解析、同次有多份或與原生 run 不符時均不得接回。

- [conftest.py](conftest.py) 每次註冊一個 [PersistenceReceipt](persistence_receipt.py)。只從 pytest_runtest_logreport 完整比對下列 cases 鍵。每鍵依 setup、call、teardown 記錄 passed、failed、skipped，未收到為 null。重複階段或意外 XPASS 保守記 failed。無 traceback、略過訊息、命令列、任意 nodeid 或環境傾印。
- pytest_sessionfinish 僅在 hosted、scope 為 audit_directory、兩案六階段全 passed、pytest 成功且版本與執行資訊齊備時給 result=passed。hosted 目錄入口遇篩選、缺案、略過、失敗或綁定不全，給 failed 並確保非零退出。本機與單檔定向只給 observed。定向及只收集標 targeted。
- checkout 取自實際 Git HEAD，必須等於 github_sha。pull_request 的 candidate_sha 取測試合併提交第二親，須另與 PR head、Antigravity 的 REVIEWED_SHA 核對。非 PR 不推定候選。run_id、attempt 分別比對 GITHUB_RUN_ID、GITHUB_RUN_ATTEMPT 及 GitHub 原生紀錄。最終 merge SHA 另記。

```text
tests/modules/audit/test_ux5_persistence_recovery.py::test_postgres_restart_and_transactions
tests/modules/audit/test_ux5_population_schema.py::test_hosted_forced_rls
```

## 可重跑證據

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q tests/modules/audit/test_ux5_persistence_receipt.py::test_success --tb=short
python3 -m pytest -q -p no:cacheprovider -rs tests/modules/audit/test_ux5_persistence_{receipt,recovery}.py tests/modules/audit/test_ux5_population_schema.py --tb=short
python3 -m pytest -q -p no:cacheprovider --collect-only tests/modules/audit/
```

| 驗收與觸發 | 實作與驗證 | 結果與限制 |
| --- | --- | --- |
| 同次逐案收據 | [隔離測試](test_ux5_persistence_receipt.py) observe、test_success，第一命令 | 初版子程序換 HOME 找不到 pytest，排除該次。修正後 `16f8a72fcf6a5d6f4c1c585efeceb7242a456868` 子程序 2 passed、零收據，外層退出 1。新版第二命令含成功案例，逐欄核對單行 JSON。 |
| 缺案、略過、三階段錯誤 | test_missing_exact_node、test_missing_rls、test_each_phase_required | 第二命令內各合成反例子程序退出 1，未執行的 call 保持 null，teardown 錯誤即使 call 通過也失敗。 |
| 完整識別與範圍 | 同前綴、參數化、類別同名、單 node、-k、目錄篩選及本機略過 | 第二命令內 18 個隔離案例通過。第三命令退出 0，收集 217 項，含兩完整鍵，六階段皆 null。 |
| 候選與測試合併樹 | revisions、test_success、test_invalid_binding | tmp_path 另建 Git 合併樹，僅複製觀測程式與合成測試，子程序使用合成 CI 欄位。錯 SHA、缺 run、非法 attempt 均拒絕。未對真 PG 設定 hosted 身分。 |
| 原斷言與 hosted 限制 | [cluster](test_ux5_persistence_recovery.py)、[test_hosted_forced_rls](test_ux5_population_schema.py) 未改 | 第二命令退出 0，22 passed、2 skipped、1 Starlette 棄用警告。targeted、observed。恢復案 skipped/null/passed，RLS 案 passed/skipped/passed。離線約束通過。 |
| 同候選獨審及正式執行 | Antigravity 與 GitHub bus | 待正式目錄回歸及同候選逐案回讀。本機未跑整個目錄或多連線 PG。 |

首版 hook `81c1ea4520b90fa9af93744a8348f1e25f44c115` 在 no:cacheprovider 下缺 lf，改用選用屬性，另修正安靜模式進度字元黏住收據。第二命令覆蓋這兩個條件。

兩案及獨審確認後才供 AUDIT-W01 鎖樣、W02 底稿、W03 缺失及 W04 原件存取判讀。僅新增測試觀測，API、事件、權限、migration 和 UI 均未改。正式 migration、來源、UI、FOUNDATION、外部整合及母卡完整驗收仍保留。
