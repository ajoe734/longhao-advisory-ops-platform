# UX5-OPS-DEV-11｜UC-21-F 供應商治理 HTTP 與退出查證

[UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 接回 [UC-21-F](../../../docs/ux-v5/text/UC_21.txt) 與 [S21.2](../../../docs/ux-v5/text/S21_2.txt)「供應商風險與合約」。本卡新增[路由](../../../apps/api/src/modules/recovery/vendor_http.py)、[專項](test_ux5_vendor_http.py)、[HTTP 提案](../../../database/proposals/ux-v5/ops/vendor-http-contract.md) 和本文。首次交審，沒有前輪退修。母卡與其候選及外部驗收維持原狀。

## 版本與核對範圍

- 隔離工作樹分支 `codex/ux5-ops-dev-11`。指定比較基準 `215caafcb94f0ddf4f4a89be9a989dfe4527f2e2`。開工前核對 live 卡、派工收據與 Codex 的 start、並行卡、遠端分支及 PR，四個新檔無其他寫入者或等效候選。排除既有未追蹤的 `apps/admin/node_modules` 連結。
- `git fetch origin`、`git merge --ff-only origin/dev` 至實作 base `1dc45c5bb9ed7f5c6f1c1b26bf4689ed78a89498`，僅稽核模組前進。再 fetch 至 `4de886ba6d58b46d3ca6f31f047a6c380a0c81aa` 時只多 pricing 變更，未改本卡程式或測試。
- [DEV-8 PR #225](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/225) 已審候選 `cee7dda5583efb351089866ded2a9547addfcf2f`，合併 `1259772d741dd79366f0741beefb912babf13069`。核對祖先與 [vendor.py](../../../apps/api/src/modules/recovery/vendor.py)、[vendor_ports.py](../../../apps/api/src/modules/recovery/vendor_ports.py)、[核心專項](test_ux5_vendor_governance.py) 零差異。搜尋原呼叫端僅見核心專項。原 [recovery/http.py](../../../apps/api/src/modules/recovery/http.py)、[kinds](../../../apps/admin/src/features/recovery/api.ts) 與 [RecoveryWorkbench](../../../apps/admin/src/features/recovery/RecoveryWorkbench.tsx) 查原只含簽署、交付、退款。[RecoveryAccess](../../../apps/api/src/modules/people/policy.py) 未定義供應商授權。查無同等路由、原生 RBAC、事件與 migration，無舊實作要移除。
- 程式及測試 head `17794ef08456259e925672e8091b7cdc2328bb75`。其後只增兩份 Markdown。最終完整候選 head 由 PR 本文與本卡 handoff 的 `CANDIDATE_SHA` 記錄，下列指令可核對。

## 驗收對照

基準先以 TestClient 呼叫 [create_app](../../../apps/api/src/longhao_platform/http.py) 的 test runtime。查案、資格查詢、送件各自 404。改後在關閉模組探索的隔離平台 app 掛載一次路由，保留實際中介層與 Problem handler，沒有 synthetic world 或背景發送。使用 [runtime.authenticator](../../../apps/api/src/longhao_platform/app.py) 和只在測試實例註冊的合成人員，重用 DEV-8 的 Case、Synthetic 及事件提案。替身只供給身分、授權、來源、評估、查證回執和本地 schema。實際執行治理核心、CommandBus、[InMemoryAtomicStore](../../../apps/api/src/longhao_platform/store.py) 及 EventCatalog。

| 驗收／觸發 | 程式與專項名稱片段 | 修正後觀察與限制 |
|---|---|---|
| 認證入口，N01 步驟 1 | `create_vendor_router`、`vendor_entry_points`、`authentication_before_parsing` | 三條缺失入口掛載後 200。案號對應既有供應商、服務、目的、存取及成本。初始 v0、無資格。先認證再解析，無憑證 401、偽造租戶 400。只呼叫 view、eligible、execute |
| 送件、核定、範圍漂移，N01 步驟 2–3、E01 | `_action`、`_approve`、`_current`、`terms_and_independent_approval` | 缺事故條款 pending、核定 409。補件後舊件 412，保留原評估。送件人、評估人自核均 403。異人核定後改成本和存取範圍，舊核定收據可查但資格為 false。舊目標 409，重送核定後僅新目標有效 |
| 查證與補證，N01 步驟 4、E02 | `_check_exit`、`_observe`、`exit_checks_only_original`、`misbound_second` | 退出涵蓋歷次核定。單次核定案例在 v3 建兩個原操作，查無／逾時 v4 均 unknown，返還加停付 v5 仍 exiting。無撤權證明 409，補證後 v6 exited。兩次各查兩項，再兩次只查缺件帳號。重播不查，結案鎖定。第二筆錯案、錯租戶、錯原操作均撤回第一筆觀察。外部寫入 0 次 |
| 逐案授權、撤權和跨租戶 | `_authorize`、`_preflight`、`native_grant`、`read_grants`、`replay_rechecks`、`revoked_during_exit` | 缺原生授權、錯案、非有效人員或角色空集合拒絕。查案和查資格分權。同人同案同鍵換租戶，無權 403、來源錯置 404。撤權重播無舊內容、ETag 或重播標記。查證途中撤權立刻停止，恢復授權可用原鍵首次提交 |
| HTTP 欄位與防偽 | `_engagement`、`_preconditions`、`_payload`、`canonical_uuid`、`eligible_requires`、`duplicate_headers`、`exact_command`、`cannot_inject` | 缺前提 428，弱 ETag、錯鍵、額外或重複參數、重複前提、重複 JSON 鍵及型別錯誤 422，重複憑證 401。四種有效命令逐一夾帶來源、權限、條款、決定和證明等 16 種欄位均拒絕 |
| CAS、冪等與原子性 | `Http.committed/reject/replay`、`same_key_changed`、`concurrent_exit_checks`、`unregistered_event` | 同鍵換文或版本 409。兩個 TestClient 同版競爭，原操作只查一輪，v4 僅一次提交。同鍵另一筆重播，異鍵另一筆 412。正式事件目錄的首次送件及退出查證均 500 且整筆不寫入。還原測試提案後同鍵首次成功 |
| 獨審、CI 與正式驗收 | 同版 PR、handoff 與 GitHub bus | 交 Antigravity2 唯讀獨審，必要 CI 和合併分別取證。本文未授予獨審、CI、合併或正式驗收通過 |

成功逐筆核對回應與版本、aggregate 歷程、收據索引和 event ID、稽核主體與異動欄、事件內容及序號、伺服器 correlation UUID。讀取、拒絕及重播前後比對 aggregate、receipt、audit 及 outbox，治理命令 403 單列一筆拒絕稽核。記憶體 store 無公開收據查詢，測試僅於請求結束後取內部字典深拷貝。成功及 Problem 均確認禁止快取。

## 實跑

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1。於對應版本的獨立 checkout 跑專項可重現缺口及修正。回歸含兩組專項，勿相加。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=':memory:'
T=tests/modules/recovery/test_ux5_vendor_http.py
git rev-parse HEAD
git merge-base --is-ancestor 1259772d741dd79366f0741beefb912babf13069 HEAD
git diff --exit-code 1259772d HEAD -- apps/api/src/modules/recovery/{vendor,vendor_ports}.py tests/modules/recovery/test_ux5_vendor_governance.py
git diff --exit-code 17794ef08456259e925672e8091b7cdc2328bb75 HEAD -- apps/api/src/modules/recovery "$T"
python3 -m pytest -q "$T" --tb=short
python3 -m pytest -q tests/modules/recovery/test_ux5_vendor_governance.py --tb=short
python3 -m pytest -q tests/modules/recovery qa/test_ux_v4_recovery.py --tb=short
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check 1dc45c5bb9ed7f5c6f1c1b26bf4689ed78a89498 HEAD
```

| 執行版本與檢查 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| `6baed2fa6bb2d71188bb7533afb544bda051cf78` 原平台三例，均 404 | 0 | 3 | 0 | 1 |
| `b69cb9524f1fac2d5952918805507a20bf8de95c` 隔離掛載相同三例 | 3 | 0 | 0 | 0 |
| `0e9de108bf3b5d7427db3aa8a4f9361347a8569a` 擴充三條流程 | 3 | 0 | 0 | 0 |
| `17794ef08456259e925672e8091b7cdc2328bb75` HTTP 專項 | 106 | 0 | 0 | 0 |
| 同版 DEV-8 核心 | 79 | 0 | 0 | 0 |
| 同版 recovery 加既有 QA | 530 | 0 | 0 | 0 |

HTTP 專項 12.92 秒，核心 1.60 秒，整體回歸 124.10 秒。HTTP 專項與整體回歸各有一則既有 Starlette TestClient 使用 httpx 的棄用警告。契約檢查退出 0，涵蓋 14 模組、240 operations、407 schemas、64 events、447 正例及 475 反例。共享目錄仍未登錄本提案。

文件檢查退出 0，涵蓋 14 模組、240 API、224 驗收案例與 182 筆追蹤。另逐一核對兩份新文件共 27 個本地連結，全部存在。公開庫定向檢查退出 0，檢查清單共 1,634 項。

## 母卡接回

- S21.2 應依查案結果呈現 new、pending 缺項、review、approved、review_required、exiting 剩餘資料及帳號、exited。未實作畫面或執行瀏覽器驗收。未啟動開發伺服器或 Compose。
- 正式掛載與共用中介層的 `world.tick()` 隔離、版本 0 前提、API／事件登錄、授權、證明與保存政策見[提案](../../../database/proposals/ux-v5/ops/vendor-http-contract.md)。仍需真實來源、外部查證、UC-21-A 撤權及 UC-15 費用接回。未執行真實撤權、停付或對外操作。
- 無 migration 或資料庫變更，未驗 PG、RLS、跨來源一致快照或持久化。正式交易需將案號及版本與 [core.audit_event、outbox、idempotency_record](../../../database/migrations/0001_domains.sql) 一併驗證。合成資料與記憶體回滾證據限於本卡。
