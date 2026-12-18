# UX5-OPS-DEV-13｜S21.2 供應商逐案操作權限

[UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 UC-21-F 接回 [S21.2 供應商風險與合約](../../../docs/ux-v5/text/S21_2.txt)。本卡接續 [DEV-12 #241](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/241) 的建置工作頁，使用 [DEV-11 路由提案](../../../database/proposals/ux-v5/ops/vendor-http-contract.md) 和 [DEV-8 核心](../../../database/proposals/ux-v5/ops/vendor-governance-contract.md)。母卡、其候選及外部驗收均未變更。

## 版本與範圍

- 分支 `codex/ux5-ops-dev-13`。開發 base `5632b5f60b37695d8c99fd7fdc1728d921b5273d` 包含 #241 合併 `6a6f71664f8b0b8f635af701a18ff415819c7d3f`。重查 `origin/dev` 至 `9706a1e6ac300397512a05b7b155590e4ce4aa40`，recovery 前後端及測試均無差異，未改寫發布歷史。查無其他同檔 open PR 或進行中任務。
- 舊核心重現版 `aa0c4518622286ddc23f07068ddc5939766631ec` 僅新增最小測試。第一版實作 `be21c6e7cb6fffffa4d416cd5e3eb47e5ec76db0`，補測至 `288f307f7315e2124b4e378a969b24e0b6065eed`。第一次複查修正 `68df9b66c0d64954349d7f59e31b5e01cc91b322`，工作頁流程 `d37fb6b0221f558fd61c6b52c034049085e7f2e0`。本輪程式與測試 head `42c66255123e41e1c93505e069d7dc6928c1aa50`。均為 owner 檢查點，尚未鎖候選。
- 修改 [vendor.py](../../../apps/api/src/modules/recovery/vendor.py)、[HTTP 與能力測試](test_ux5_vendor_capabilities.py)、[工作頁專測](ux5-vendor-capabilities.test.mjs) 及本文。未改共享 App、UI、契約生成器、正式目錄、RBAC、DB 或外部專案。既有 `apps/admin/node_modules` 連結只供建置使用。

## 權威來源與契約

[create_vendor_router](../../../apps/api/src/modules/recovery/vendor_http.py) 沿用平台認證的 `Principal`，由 `GET /api/v1/operations/vendor-engagements/{engagement_id}` 直接回傳 `VendorGovernance.view`。成功回應新增 `allowed_actions` 字串陣列，仍有強 ETag 與 `no-store`。現有人員、租戶、案號和動作由 [VendorAccess.allowed](../../../apps/api/src/modules/recovery/vendor_ports.py) 明示允許，`_scope`、`_identity` 核對合成來源及原供應商與服務。只有本案查閱權時可得空陣列，失去查閱權則拒絕整個 GET。資格查詢只傳 `eligible`，不查命令授權。

| 查案狀態 | 已有該命令逐案權時可能回傳 | 附加限制 |
|---|---|---|
| new、review_required | submit | 共用 `_validate_submission`，拒絕同版異文、重複送件、重用或錯綁評估。漂移不帶舊 target |
| pending | 空 | 缺條款待補件，來源重評後重查 |
| review | approve | 共用 `_validate_approval`，只核定精確提案，申請、評估、核定三個人員 UUID 互異 |
| approved | begin_exit | 現行版本已有核定。工作頁另要求查得本版可取用，單靠資格無法取得退出權 |
| exiting | check_exit | 有未完成證明，只可查原操作 |
| exited | 空 | 終態僅供查閱 |

`_read` 在來源和版本核對期間計算能力。來源或 aggregate 版本在讀取中改變回 412，當前提案的評估漂移則清空命令及舊目標。只複查先前可用的動作，讀取期間不新增授權。GET 不呼叫 `_begin_exit`、`_check_exit` 或回執 lookup。POST 仍走 `execute`、`_preflight`、`_handle` 和 [InMemoryAtomicStore.execute](../../../apps/api/src/longhao_platform/store.py)，重查授權、原案、版本及同鍵收據。命令不可帶入能力欄。狀態、收據、稽核及 outbox 仍由原交易提交。

[RecoveryWorkbench.Inbox](../../../apps/admin/src/features/recovery/RecoveryWorkbench.tsx) 傳入隨身分重建的 fetcher。[VendorGovernanceWorkbench.nextAction](../../../apps/admin/src/features/recovery/VendorGovernanceWorkbench.tsx) 及 [getVendor、command、sendVendor](../../../apps/admin/src/features/recovery/vendor-api.ts) 已讀取這個選用欄位。新專測用 1440×900 jsdom 操作建置後 App，將實際 URL、標頭與本文送入 FastAPI TestClient，將原回應文字、狀態與標頭直接交給工作頁。健康檢查、身分、原佇列、逐案授權、目錄、評估、回執與提案事件目錄使用合成輸入。沒有用角色補能力或模擬命令結果。

## 驗收與定位

下表的命令代號對應下節。舊版缺欄擋住命令流程，後續案例在可查能力後驗證。所有缺陷均為 owner 本地重現，尚無本卡獨審退修。

| 驗收項或觸發條件 | 原始碼與證據位置 | 舊版 → 修正版 | 命令、版本與退出碼 | 未驗項與限制 |
|---|---|---|---|---|
| GET 直接帶能力 | `view`、`test_initial_http_actions`、DOM 第 1 項 | 舊版 new v0 缺欄，畫面僅供查閱。修正後 owner 可送審，checker 得空陣列 | A 在 aa0c4518 各 1 敗，均退出 1。B、C 在 42c66255 退出 0 | 僅測試掛載 |
| 現行人員、租戶、案號、狀態 | `_authorize`、`_allowed_actions`、`test_tenant_case_and_current_grant_even_for_replay`、`test_eligibility_does_not_probe_command_access` | 跨租戶 403 或來源 404，別案權無效，偽造欄位 422，撤權後原鍵重播 403。七狀態見上表 | B、C 退出 0 | 原生權限對應待核 |
| 申請或評估人不得自核 | `_validate_approval`、`test_all_three_participants_must_be_distinct`、DOM 的 `approve` | 三種身分重疊均無核定權，直接 POST 403。獨立人員用原 revision、digest 核定 | B、C 退出 0 | 使用合成人員 |
| 漂移、撤權、終態 | `test_missing_terms_then_independent_review_and_drift`、`test_drift_does_not_offer_an_invalid_resubmission`、DOM 第 2–4 項 | 重評後重新送件，舊核定不能沿用。退出權已撤時資格 true 仍不顯示動作。終態無命令 | B、C 退出 0 | 無正式帳號操作 |
| 讀取中撤權或撤回重評 | `_read`、`test_revocation_during_capability_read`、`test_reassessment_withdrawn_during_read_cannot_offer_duplicate_submit` | 288f307f 核心曾多列 approve 或 submit。68df9b66 改為空陣列。失去 view 回 403 | D1 補測時 2 敗 2 過，退出 1。修後能力 17 過，退出 0 | 記憶體重讀 |
| 第二次讀評估才撤權 | `_allowed_actions`、`test_grant_revoked_when_assessment_is_rechecked` | d37fb6b0 核心仍列 submit、approve 或 begin_exit。42c66255 將授權複查移到評估之後，三案均無命令 | D2 補測時 3 敗，退出 1。修後能力 20 過，退出 0 | 正式一致快照待接回 |
| 讀取無副作用、版本競爭 | `Http.read` 比較交易前後快照，`actions` 比較 lookup，`test_change_during_capability_read` 用 `Case.act` 插入真命令 | 來源漂移回 412，評估變更不帶舊核定，其他人成功寫入時 GET 回 412，僅兩筆成功事件與稽核 | B 退出 0 | 可重現交錯執行，非 PG 壓測 |
| 未補欄工作頁正負流程 | DOM 第 2–4 項及 `test_unknown_exit_only_reads_original_unresolved_operations` | 送審、異人核定、查資格、啟動退出、缺撤權證明仍未知、補證後完成。五筆不同鍵，查證順序為資料、存取、原存取。另驗 v0 漂移 412，手動比較後再送遇撤權 403 即清空案情 | B、C 退出 0 | jsdom 未驗瀏覽器像素 |
| DEV-12 缺欄假設衝突 | [舊專測](ux5-vendor-workbench.test.mjs) 第 150–153、258–285、450–459 行 | 真 GET 已回 begin_exit 和 approve。兩個舊唯讀預期失效，其他情境預設覆寫真能力 | E 在 42c66255 第 3 項與第 4 項最小 probe 各退出 1。其餘 22 過，退出 0 | 待 Supervisor 擴充原卡範圍，不能宣稱整套通過 |
| 同候選獨審與必要 CI | Antigravity2、PR 與 GitHub bus | 尚未交審 | 未執行 | 修正舊專測並回歸後才鎖候選 |

## 可重跑檢查

在隔離工作樹使用 Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1、Node 22.23.5、jsdom 26.1.0。共用測試前綴如下。

```bash
export PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=.:apps/api/src
```

A 使用 `git archive aa0c4518 apps api config events project tests/modules/recovery` 解至空暫存目錄，沿用相同 admin 依賴，在該目錄執行。建置退出 0，HTTP 實際 `KeyError: 'allowed_actions'`，DOM 實際「伺服器未提供逐案操作權限，僅供查閱。」。

```bash
npm --prefix apps/admin run build
python3 -m pytest -q tests/modules/recovery/test_ux5_vendor_capabilities.py::test_initial_http_actions
node --test --test-reporter=spec tests/modules/recovery/ux5-vendor-capabilities.test.mjs
```

B 在 42c66255 執行。供應商 205 過，含能力 20 項。整個 recovery 模組 534 過，已含供應商項目。兩次均退出 0，無略過，有 TestClient 的 httpx 棄用警告。

```bash
python3 -m pytest -q tests/modules/recovery/test_ux5_vendor_{governance,http,capabilities}.py --tb=short
python3 -m pytest -q -p no:cacheprovider tests/modules/recovery --tb=short
```

C 在 42c66255 執行。建置成功，Vite 提示主檔超過 500 kB。新工作頁 4 過，其他前端回歸 66 過，時間顯示 1 過、Windows Edge 1 略過。均退出 0。

```bash
npm --prefix apps/admin run build
node --test --test-reporter=spec tests/modules/recovery/ux5-vendor-capabilities.test.mjs
node --test --test-concurrency=2 --test-reporter=spec apps/admin/tests/recovery-return-focus.mjs tests/modules/recovery/ux5-{command-recovery,privacy-workbench}.test.mjs
env -u LONGHAO_EDGE_EVIDENCE node --test --test-reporter=spec apps/admin/tests/recovery-time.mjs
```

D1、D2 分別以 68df9b66、42c66255 中的測試對上表相鄰舊核心重現。可在臨時解出的舊版放入對應測試重跑，無須重置工作樹。兩次修正後均重跑完整能力檔。

```bash
python3 -m pytest -q tests/modules/recovery/test_ux5_vendor_capabilities.py -k 'revocation_during or reassessment_withdrawn or eligibility_does' --tb=short
python3 -m pytest -q tests/modules/recovery/test_ux5_vendor_capabilities.py -k grant_revoked_when_assessment --tb=short
python3 -m pytest -q tests/modules/recovery/test_ux5_vendor_capabilities.py --tb=short
```

E 在 288f307f 同跑兩份 vendor DOM 測試，已見第 3 項失敗，後續程序記憶體超過 4 GB，終止該測試子程序，退出 1，未完成整套。在 42c66255 分開驗證。第 3 項第 269 行期待缺欄提示，實際為「啟動退出查證」。第 4 項以原始 fixture 和步驟讀至第 278 行，將第 279 行等價判斷改用布林輸出，避免展開整個 DOM 元素，實際印出 `[ 'approve' ] 核定本版方案`。這是記憶體內 probe，沒有寫入原測試。其餘 22 項含原鍵重播 412、舊版不解鎖、比較後手動確認，仍使用舊測試自身的替身。

```bash
node --test --test-reporter=spec --test-name-pattern="^unmodified DEV-11" tests/modules/recovery/ux5-vendor-workbench.test.mjs
(cd tests/modules/recovery && {
  sed -n '1,80p;106,241p;274,278p' ux5-vendor-workbench.test.mjs
  echo '  console.log(ui.replies[0].data.allowed_actions, ui.button("核定本版方案")?.textContent);'
  echo '  assert.ok(ui.button("核定本版方案") === undefined); });'
} | node --input-type=module)
node --test --test-reporter=spec --test-skip-pattern="^(unmodified DEV-11|no approval from read access)" tests/modules/recovery/ux5-vendor-workbench.test.mjs
```

另執行 `python3 scripts/validate_docs.py`、`python3 scripts/validate_contracts.py`、`python3 scripts/check_public_repository.py` 和 `git diff --check`，均通過。本文 14 個相對連結可讀，9 個完整 SHA 可解析為 commit。共享契約檢查不涵蓋尚未登錄的供應商提案。

## 尚待接回

- 依協作指南 §0.7 請 Supervisor 核對並將 `tests/modules/recovery/ux5-vendor-workbench.test.mjs` 加入本卡寫入範圍。移除成功回應的權限補欄，只有舊版缺欄反例才移除欄位。空清單由逐案撤權取得。第 12 項需保留自核拒絕與 403 的檢查，並驗真實查案不顯示自核。保留 DEV-12 第 24 項同鍵重播 412。CI 的 `ux5-uat` 會執行兩份專測，修正後須重跑兩份完整專測再交審。
- 正式路由未掛載。母卡仍須協調 API、事件與正式授權，隔離共享 `world.tick()`，驗證同交易的授權、來源及評估、持久化、RLS、供應商證明和真實環境。無 migration，未啟動伺服器、瀏覽器、Docker 或執行外部操作。未認列母卡驗收。
