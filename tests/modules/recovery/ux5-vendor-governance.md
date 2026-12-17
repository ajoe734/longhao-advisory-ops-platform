# UX5-OPS-DEV-8｜UC-21-F 供應商核定與退出證據

[母卡工作包](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 UC-21-F 接回 S21.2 供應商風險與合約分頁及 W01–W03 的查原、重播與來源界線。交付範圍為合成核心，保留母卡原候選、`operational_acceptance_sha` 和 `ux_v5_acceptance_report`。本輪首次派工，無前輪獨審退修。

## 基準及既有路徑

- Supervisor 已建立 `codex/ux5-ops-dev-8`，原指向 `86c3b8b199fa336f9dde632b2fec8b149e41ceaf`。查無本分支遠端、PR、候選或 CI，未找到其他供應商寫入者。執行 `git fetch origin`、`git merge --ff-only origin/dev`，初次實作 base 為 `3dbc951e4965f99d525264a8f5762ff76420f0aa`。未納入既有未追蹤的 `apps/admin/node_modules` 連結。
- 對上述 base 逐筆 `git merge-base --is-ancestor` 退出 0。DEV、DEV-2、DEV-3 為 [#146](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/146) `884c89b` 原筆恢復、[#154](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/154) `0bd333a` CRM 還原、[#162](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/162) `6915181` 人員還原。DEV-4 至 DEV-7 為 [#175](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/175) `11ea5b3` 個資核心、[#205](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/205) `25935ac` HTTP、[#220](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/220) `84561a0` 工作頁、[#221](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/221) `3dbc951` 可用動作。
- `show UX5-OPS-DEV-7` 的候選、獨審、CI 與 `gh pr view 221` 的 head 都是 `6ffc8199d220c5ca9429a62916f5e16d4775e6b8`。該 PR 已合併到上述 base，`git diff --exit-code origin/codex/ux5-ops-dev-7 HEAD -- $(git diff --name-only HEAD^ HEAD)` 於快轉後核對五檔，退出 0。驗證期間 dev 前進至 `d9ebf77c9f5bb2ef658862c737068c9ab16fc8b8`，#224 僅更新 S20.1 UAT 與 CI，未改供應商程式，但造成下述同版 CI 相依問題。
- 核對[固定原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-21_Design.md)、[S21.2](../../../docs/ux-v5/text/S21_2.txt)、[kinds](../../../apps/admin/src/features/recovery/api.ts)、[readRoles](../../../apps/admin/src/features/recovery/RecoveryWorkbench.tsx) 和 [RecoveryWorkbench](../../../apps/api/src/modules/recovery/service.py)。原筆只支援 signature、delivery、refund。[PrivacyRequests](../../../apps/api/src/modules/recovery/privacy.py) 處理 UC-21-E。原生角色、API、事件及 migration 查無供應商接入治理。維持既有路徑，未掛新 HTTP 或畫面。
- 本卡只新增 [vendor.py](../../../apps/api/src/modules/recovery/vendor.py)、[vendor_ports.py](../../../apps/api/src/modules/recovery/vendor_ports.py)、[專項測試](test_ux5_vendor_governance.py)、[契約提案](../../../database/proposals/ux-v5/ops/vendor-governance-contract.md) 與本文。後續由母卡組裝 `VendorGovernance`。原始範圍、條款、回執為唯讀，S21.2 應顯示待補、待核、需重評、已核、退出待查與已退出。實際使用前獨立重查 `eligible`，不得以歷史回執授予取用資格。

## 實作與修復證據

[專項測試](test_ux5_vendor_governance.py) 使用實際 [CommandBus](../../../apps/api/src/longhao_platform/bus.py)、[Principal](../../../apps/api/src/longhao_platform/types.py)、[InMemoryAtomicStore](../../../apps/api/src/longhao_platform/store.py) 和 [EventCatalog](../../../apps/api/src/longhao_platform/contracts.py)。只有來源、授權、外部回執與獨立提案 schema 為測試替身。每筆成功命令比對 aggregate 版本、audit 身分／關聯、outbox 信封／精簡 payload 和回執。拒絕或失敗核對完整前後快照，403 多一筆拒絕 audit，其餘不變。唯讀不寫入，合成 provider 對未定義動作計數並拋錯，外部寫入全程 0。

| 驗收／觸發 | 原始碼與測試名稱片段 | 實測結果及限制 |
|---|---|---|
| UX5-UC-21-F-N01 步驟 1–3 | `_validate_scope`、`_submit`、`_approve`、`eligible`，`normal_flow`、`invalid_source`、`client_cannot_supply` | 查案 v0，送件 v1、核定 v2，精確版本及摘要才可取用。用途、分類、存取、合約與成本由來源提供。核定不建立帳號。 |
| E01 條款或資料處理承諾不足 | `_assessment`、`_current`，`insufficient_terms`、`missing_control`、`no_assessment`、`misplaced_assessment` | 五項缺一留 pending，拒絕核定。補件換評估後另送新版，保留原評估。錯租戶、案號、摘要或非布林結論均擋下。 |
| N01 步驟 4 續約／範圍漂移 | `_read`、`_current`、`_submit`，`drift_before_and_after`、`expanded_scope`、`changed_assessment` | 任何受核欄位或評估變動，舊案重查失去資格。拒絕沿用相同版本擴權，換版送件須再核准。 |
| N01 步驟 4 退出及 E02 缺證明 | `_begin_exit`、`_observe`、`_check_exit`，`normal_flow`、`partial_exit`、`stopping_payment`、`older_exposure` | 進入退出即停止資格。停付後 2 項皆未完成。缺資料或撤權各測 1 次缺件、逾時、失敗及補齊，共 5 次唯讀查證。返還或刪除加撤權的正常流程皆為 v4、4 筆成功 audit、4 筆 outbox。新版未核仍追歷次已核範圍。 |
| 現行授權與同人衝突 | `_authorize`、`_preflight`、`_approve`，`independent_approval`、`no_native_authority`、`invalid_actor`、`removed_authority` | 無原生授權預設拒絕，非合成、停權、服務身分、管理員無逐案授權、同人兼任與直送 bus 重播皆拒絕。 |
| 查原、租戶隔離、冪等與 CAS | `execute`、`_identity`，`misplaced_scope`、`tenant_scoped`、`simultaneous_approvals`、`stale_submission` | 同人同案號同鍵於兩租戶各 v1、各 1 audit／1 outbox。原租戶同鍵異內容回 409。雙執行緒同鍵重播，異鍵其中一筆 412，兩者均只有一次核定。 |
| 處理失敗完整回滾 | `_observe`、`_handle`、store.execute，`misplaced_second_receipt`、`invalid_proof`、`receipt_projection_failure`、`event_failure` | 錯置、過舊、未來、錯用途、無證明、重用證明或第二筆讀取失敗，不留下第一筆觀察。正式事件缺約與提案 schema 不合均無部分提交，補回測試契約或來源後原鍵仍可首次提交。 |
| 讀取中變更，owner 自查 | `_handle`、`_read`、`_check_exit`，`-k during` | 下表列失敗和修正。核定及資格查詢再次核對條款，退出逐項查權，撤權後只查 1 筆並回滾。 |
| 同候選獨審、必要 CI 與合併 | PR、原生 handoff 及 GitHub bus | 由 Antigravity2 獨審。最終候選、reviewed SHA、CI checkout 與 merge SHA 分開記錄，本文未給尚未完成的驗收背書。 |

## 版本與執行

Python 3.12.3、pytest 9.2.0。程式與測試 head `b8662ac86c8231638f60e97bb6b0a7130ca8a63e`，此後本卡只修改文件並同步下述 dev 合併。最終完整 HEAD 寫入 PR 本文和本卡 handoff 的 `CANDIDATE_SHA`，以 `git diff --exit-code b8662ac HEAD -- apps/api/src/modules/recovery tests/modules/recovery/test_ux5_vendor_governance.py` 核對程式及專項。回歸包含專項，不重複加總。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=':memory:'
python3 -m pytest -q tests/modules/recovery/test_ux5_vendor_governance.py -k during --tb=short
python3 -m pytest -q tests/modules/recovery/test_ux5_vendor_governance.py --tb=short
python3 -m pytest -q tests/modules/recovery qa/test_ux_v4_recovery.py --tb=short
```

| 提交與範圍 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| `f0392c3201bb073789b74953bbbf718fbd191fd5` 先寫三反例，基準缺模組，收集錯誤 1 | 0 | 未執行 | 0 | 2 |
| `e885e7ebee2afdad7b367afc074ff54c5402a9ce` 三反例 | 3 | 0 | 0 | 0 |
| `d060d8711e651b32253b8f8454b73fb927a949c6` 專項 | 75 | 0 | 0 | 0 |
| `0df1664f31c620089b8be53a759d4d126a4256c3` 讀取中變更，74 例未選取 | 2 | 3 | 0 | 1 |
| `b8662ac` 同一組讀取中變更，74 例未選取 | 5 | 0 | 0 | 0 |
| `b8662ac` 專項 | 79 | 0 | 0 | 0 |
| `b8662ac` recovery 加既有 QA | 235 | 0 | 0 | 0 |

基準直接呼叫 bus 回 404 `COMMAND_NOT_REGISTERED`，缺模組未當作行為重現。擴充 75 例時，首次 74 通過、1 失敗為測試輔助函式參數同名，退出 1，已修正並重跑。真正的讀取中變更反例為撤回條款仍可核定及取用、撤權後仍查第 2 筆回執。最後回歸僅 1 則既有 Starlette TestClient 的 httpx 棄用警告。

同輪另執行 `python3 scripts/validate_contracts.py`（240 operations、407 schemas、64 events、447 正例、475 反例）、`python3 scripts/validate_docs.py`（14 模組、224 驗收案例、182 筆追蹤）及 `python3 scripts/check_public_repository.py`，均退出 0。契約與文件檢查不計為產品案例。

## PR #225 首輪 CI 失敗與同版同步

- 已推送的 `6e7ccb07d78f524b334b0e67b7fa231cd2f86488` 尚未 handoff。[第一次執行](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50126636316) 的契約與文件、資料庫兩個 job 成功。[UX5 job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50126636316/job/154562622170) 確認 checkout 為該 SHA，離線 59 例、Node／DOM 1,060 例通過，S20.1 步驟退出 2。以 `gh api repos/{owner}/{repo}/actions/artifacts/17148299936/zip` 讀取 `audit/receipt.json`，SHA-256 為 `eb9584a55be83d080aae6ee6da9cd9fe4f3fb776cdbb38e38c6d0e103b613534`。只選 S20.1，1 BLOCKED、354 NOT_RUN，原因為 `no registered browser test`。
- [#224](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/224) 的工作流程執行 `--case S20.1`，而首次 PR head 的 `receipt.report` 只登錄 S00.1。等第一輪結束並核對無鎖定候選後，在本工作樹 `git fetch origin`、`git merge origin/dev`，保留原提交。**交審 base** 為 `d9ebf77c9f5bb2ef658862c737068c9ab16fc8b8`。合併提交 `ac8a5775df85f5c6942a87db6dd92f8ff9a5f8cb` 已包含 S20.1 的 `PROBES`、`audit.mjs` 及對應驗證器。未自行改寫共享工具。以下兩個差異檢查均退出 0。
- 在該合併提交重跑上表專項 79 例、含專項的回歸 235 例，以及下列離線工具驗證 89 例，全部通過、0 失敗、0 略過、退出 0。回歸和離線套件各 1 則相同 TestClient 棄用警告。工具測試無瀏覽器或產品驗收效力。合併提交至交審 head 僅更新本文。新一輪 hosted 結果由同 SHA 的 PR 及 handoff 另記。

```bash
git diff --exit-code origin/dev ac8a577 -- .github/workflows/ci.yml tests/e2e/ux5_uat
git diff --exit-code 6e7ccb0 ac8a577 -- apps/api/src/modules/recovery tests/modules/recovery database/proposals/ux-v5/ops
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=':memory:'
python3 -m pytest -q tests/e2e/ux5_uat/test_audit.py tests/e2e/ux5_uat/test_ci_integration.py tests/e2e/ux5_uat/test_receipt.py --tb=short
```

## 留給母卡

正式原生授權與政策、來源一致性與驗簽、事件登錄、共享 App／API、S21.2 工作頁、持久化及 RLS、UC-15 費用、UC-21-A 實際撤權與外部證明未驗。無 migration 或畫面變更。未啟動伺服器、瀏覽器或 Docker Compose，未對外開帳、停付、撤金鑰、通知或修改其他專案。合成通過僅涵蓋本核心。
