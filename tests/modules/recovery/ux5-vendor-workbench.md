# UX5-OPS-DEV-12｜S21.2 供應商風險與合約

本卡交付 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 [S21.2](../../../docs/ux-v5/text/S21_2.txt) 供應商切面，對應 UC-21-F。未改母卡或其候選。正式 HTTP 路由尚未掛載。本次沒有開通帳號、撤權、停付、發信或其他外部操作。

## 基線、入口與資料歸屬

- 分支 `codex/ux5-ops-dev-12` 從指定工作樹的 `93affcb7a20f410179899dae0ab5f45604817d9a` 快轉至開發 base `0ea511fdd6bb22159e3b939dd255960b31863cdc`。核對 [DEV-11 #236](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/236) 候選 `1d118cb0c983fdcf31dc7905b7b168d4180b418d`、合併 `50723f8b4ab46fd30965cc73ad95668536546cf0` 及下列核心與測試零差異。查無重複工作頁或在審候選。後續 fetch 的 `9a1f97955799fc0d82d568ff1028f6b349586565` 僅前進簽署模組，未重寫已推送的歷史。
- 首輪程式與測試 head `bf3a3538a245e251a780e3d43a73401ec956fa37`，補本文後首次交審 `46128dca66ba2033fed697c784c9427b3d2b7dc3`。退修後程式與測試 head `0e6f157b5f7a2c58a80e123140a6475be332ca22`，其後只更新本文。最終完整候選 SHA 於 [PR #241](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/241) 本文、遠端分支及同版 handoff 的 `CANDIDATE_SHA` 核對。Codex 單一作者，首筆測試 anchor 沿用工作樹預設 Git 顯示名稱 Claude2，所有提交均有 Codex 任務 trailer。未追蹤的既有 `apps/admin/node_modules` 連結未納入。
- `#/operations/jobs` → [OperationsScreen](../../../apps/admin/src/screens/operations.tsx) → [RecoveryWorkbench.Inbox](../../../apps/admin/src/features/recovery/RecoveryWorkbench.tsx) → 供應商風險與合約 → [VendorGovernanceWorkbench](../../../apps/admin/src/features/recovery/VendorGovernanceWorkbench.tsx)。沿用 [App](../../../apps/admin/src/App.tsx) 隨身分重建的 `authorizedFetch`，沒有沿用簽署、投遞或退款角色授予供應商權限。保留個資入口與原三類清單、詳情及篩選。版面沿用 [元件契約](../../../design/component-contracts.md)、[tokens](../../../design/tokens.json)、[UI-34](../../../docs/10-ui-ux.md) 與共用工作台樣式。
- [vendor-api.ts](../../../apps/admin/src/features/recovery/vendor-api.ts) 直接走 [DEV-11 提案](../../../database/proposals/ux-v5/ops/vendor-http-contract.md) 的單案 GET、精確 revision 和 digest 的 GET eligible、POST actions。只接受合成來源、既有 UUID、強 ETag 和可安全表示的整數，超出 JS 安全整數拒絕操作。沒有清單、建立供應商或自訂權限端點。命令僅送契約欄位，租戶、案號歸屬、核定及退出證明依 [vendor_http.py](../../../apps/api/src/modules/recovery/vendor_http.py)、[VendorGovernance](../../../apps/api/src/modules/recovery/vendor.py)、[vendor_ports.py](../../../apps/api/src/modules/recovery/vendor_ports.py) 判斷。
- [DOM 專項](ux5-vendor-workbench.test.mjs) 與本文是其餘兩檔。未改共享 App、路由、生成器、RBAC、正式事件、DB、CI 或外部專案。無 migration 或資料回滾步驟。

## 三種測試邊界

1. 未註冊路由的共享 `create_app` 使用 test runtime，單案查詢實際 404。工作頁顯示路由缺口，沒有成功備援。
2. 原樣 [DEV-11 Http](test_ux5_vendor_http.py) 隔離掛載可查案、查資格。現行 `view` **未傳 allowed_actions**，只顯示唯讀內容及明確的資格查詢。即使伺服器回覆 eligible 為 true 也不能推導核定或退出權。
3. 命令情境只在測試成功查案回應補上選用的逐案 `allowed_actions`，由 [DEV-8 Case](test_ux5_vendor_governance.py) 的 `Synthetic.allowed(actor, uid, action)` 產生。此欄待上游提供，未在產品內合成。測試替身另提供健康檢查、身分選單、原佇列、來源、評估、回執、測試事件目錄及指定延遲、掉包和異常回應。建置後 App 實際送出的路徑、本文、版本和鍵經 FastAPI TestClient 進入原路由，命令由核心重查逐案授權、異人、CAS、收據和原始證明，走 CommandBus 與 InMemoryAtomicStore。未啟動伺服器。正式事件目錄另驗拒絕。

## 驗收與修復對照

以下編號依專項測試順序。基線缺入口，原先無可操作的供應商頁可測其餘步驟。首輪 #1–23 保留，退修新增 #24。

| 觸發與驗收 | 原始碼位置與測試 | 實際結果及限制 |
|---|---|---|
| 進入、返回、鍵盤與 1440 | Inbox、VendorDetail，#1、3 | 原版找不到入口。修正後不預載、焦點進案號、鍵盤啟動返回並復位入口、保留篩選。1440×900 jsdom 載入建置 CSS，核對 grid、右欄、抽屜與實際互動。Enter 預設 click 由測試補發，未驗像素、原生 Tab、Windows 或瀏覽器截圖。 |
| N01 步驟 1，既有案號與權限 | getVendor、nextAction，#2–5 | 格式錯誤零請求。來源帶回用途、成本、合約版本、資料與存取項目。無逐案能力或空清單均不顯示核定操作。取消零 POST，連點僅一次。 |
| N01 步驟 2–3、E01 | validTerms、command、getEligibility，#5–6、12 | 首送 If-Match 為 "0"。缺服務水準、事故通報時列補正，重評後重送，異人以精確提案 v2 核定。資格限當次，無核定權的讀者不取得決策按鈕。同人即使有廣泛授權仍由核心拒絕。變更成本或存取後資格為 false，重讀顯示須重新送審。 |
| N01 步驟 4、E02 | validExit、VendorDetail，#7、17、23 | 已核定、逐案允許且本版已查得資格才提供啟動退出。逐項列原操作、歷程、證據及未完成數。未知、停付、失敗或缺撤權證明不結案。缺證明 409，後續補證 v6 完成。兩次核定覆蓋四項，第二輪僅查兩筆未撤權項目。九種不一致終態回應均阻擋。 |
| 授權失效、首次 503、晚回 | fail、load、checkEligibility，#8–12、15、18–21 | GET 503 重讀僅 GET，弱 ETag 不放行。401、403 與撤權清除內容。查案、查資格、命令在切換身分後晚回皆不顯示。正式事件缺約 500，版本、收據、稽核與 outbox 均為 0。 |
| 未知結果、同鍵查回 | requestsFor、send、consistent，#14–16 | 只在同身分記憶體保留未核對原件。換頁回來先 GET，新版本本身不確認成功。原案、租戶、供應商、服務相符且版號已推進才允許使用原鍵、原版、原文查回。退出命令回應遺失後，五次異常回執仍未知，第六次重播核對成功。原兩次查證、四筆收據及事件不增加。已收到回執而讀取失敗只重查 GET。 |
| 412 版本與來源衝突 | changed、StatePanel，#13、22 | 讀取失敗仍保留衝突。看到原版舊內容不能解鎖，範圍摘要已變即使仍是 v0 也可比較。確認後不自動送出，另選送審才使用新摘要和新鍵。 |
| 既有撤權回歸 | Inbox 導覽按鈕，既有 focus 和 command 測試 | 初版共用案件操作列 class 讓撤權後仍能找到操作列。改用具名導覽按鈕群組及 token 間距，原測試不變。 |
| 同候選獨審與 CI | PR、handoff、GitHub bus | 交 Antigravity2 唯讀獨審。獨審、CI checkout、合併 SHA 與合併後驗收分別取證，本文未宣告通過。 |

### PR #241 首輪退修 · 同鍵核對收到 412 後無法繼續

Antigravity2 於 2026-12-17 22:44:51 UTC 對 `46128dca66ba2033fed697c784c9427b3d2b7dc3` 提出一項阻塞問題（本卡 `reopen`）。本輪比對 `origin/dev` 的 `ceba144bac657eadec3b76888148f5f6b4ba326a`，自開發 base 以來 recovery 前後端及測試無異動。保留既有分支歷史。

[sendVendor](../../../apps/admin/src/features/recovery/vendor-api.ts) 沿用原案、原鍵、原文和 If-Match。[act](../../../apps/api/src/modules/recovery/vendor_http.py) 重新認證，[VendorGovernance.execute](../../../apps/api/src/modules/recovery/vendor.py) 重查逐案權限與歸屬。[InMemoryAtomicStore.execute](../../../apps/api/src/longhao_platform/store.py) 先按租戶、人員、命令及鍵查收據，未命中才比對版本。因此在本案重播收到 `412 STALE_AGGREGATE_VERSION` 時，應結束未知狀態並比較原案。已提交但回覆遺失的路徑仍核對原收據（#14），撤權仍拒絕（#15）。

| 觸發情境 | 原始碼與修改位置 | 舊版重現 → 修正版結果 | 命令、版本與退出碼 | 未驗項與限制 |
|---|---|---|---|---|
| #24 首次退出查證未送達，另一人推進版本，再以原鍵核對 | [VendorGovernanceWorkbench.send](../../../apps/admin/src/features/recovery/VendorGovernanceWorkbench.tsx) 僅移除 412 分支的 `!waiting`。比照 [view.ts](../../../apps/admin/src/features/recovery/view.ts) 設定衝突並重讀。沿用 [StatePanel](../../../apps/admin/src/shell/states.tsx) 及 `changed(view, waiting)` | 兩版均收到真實 412。舊版同時顯示 `failed` 和 `unknown`。修正後僅顯示 `changed`，比較 v3 與 v4 後才可手動確認，確認後恢復查證按鈕，沒有自動送出 | 下列窄測在 `46128dca` 建置上 1 失敗，退出 1。在 `0e6f157b` 建置上 1 通過，退出 0。兩次建置均退出 0 | jsdom 與隔離 TestClient。未驗正式掛載、資料庫或真實供應商 |

[專項 #24](ux5-vendor-workbench.test.mjs) 只在第一次 POST 進入 TestClient 前模擬斷線，確認狀態、收據、稽核、事件和查證次數均未變。合成人員 `other` 取得本案查證權後由 `Http.act(CHECK, "exiting", who="other")` 提交 v4。原人員 GET 讀到 v4 仍不能發新命令。手動核對送出與首筆完全相同的 v3 POST，412 後自動 GET。工作頁共送 GET、POST、GET、POST、GET。比較與確認不再增加請求，核心快照與他人提交後相同。#13、22 另驗重讀失敗及讀回未變更時仍鎖定。

舊版先建置，再只新增測試重現，產品碼保持 `46128dca`。兩次使用相同測試檔（Git blob `9e74397f5312f4b3736fe9de840e00f9f96bb288`），均執行下列命令。

```bash
npm --prefix apps/admin run build
TZ=America/New_York node --test --test-name-pattern='uncommitted exit check replay' tests/modules/recovery/ux5-vendor-workbench.test.mjs
```

## 可重跑檢查

從工作樹根目錄執行。Node 22.23.5、npm 10.9.9、Vite 8.3.8、jsdom 26.1.0、Python 3.12.3。DOM 使用當次 admin build，不啟動瀏覽器服務。

```bash
git rev-parse HEAD
git merge-base --is-ancestor 50723f8b4ab46fd30965cc73ad95668536546cf0 HEAD
git diff --exit-code 1d118cb0 HEAD -- apps/api/src/modules/recovery/vendor{,_http,_ports}.py tests/modules/recovery/test_ux5_vendor*
git diff --exit-code 0e6f157b HEAD -- apps/admin/src/features/recovery tests/modules/recovery/ux5-vendor-workbench.test.mjs
npm --prefix apps/admin run build
TZ=America/New_York node --test tests/modules/recovery/ux5-vendor-workbench.test.mjs
env -u LONGHAO_EDGE_EVIDENCE TZ=America/New_York node --test --test-concurrency=2 \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/recovery-time.mjs \
  tests/modules/recovery/ux5-command-recovery.test.mjs tests/modules/recovery/ux5-privacy-workbench.test.mjs
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -B -m pytest -q -p no:cacheprovider tests/modules/recovery/test_ux5_vendor_governance.py \
  tests/modules/recovery/test_ux5_vendor_http.py --tb=short
git diff --check 0ea511fd HEAD
python3 scripts/check_public_repository.py
```

| 版本與命令 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| base 建置配首筆測試 da07ccb5，同一 node --test 專項，缺入口 | 0 | 1 | 0 | 1 |
| 21637fb0 同一入口測試 | 1 | 0 | 0 | 0 |
| ff8d5ae7 上述既有前端回歸，導覽 class 問題 | 62 | 5 | 1 | 1 |
| 63e1dfae 既有撤權窄測 | 5 | 0 | 0 | 0 |
| 435cb727 新增矛盾收據與未變更 412 反例，另兩測試通過 | 2 | 2 | 0 | 1 |
| bf3a3538 修正同一窄測 | 4 | 0 | 0 | 0 |
| bf3a3538 admin build | 1 | 0 | 0 | 0 |
| bf3a3538 新供應商 DOM | 23 | 0 | 0 | 0 |
| bf3a3538 既有 recovery 前端 | 67 | 0 | 1 | 0 |
| bf3a3538 供應商核心與 HTTP | 185 | 0 | 0 | 0 |
| bf3a3538 契約原檔差異、空白及公開庫檢查 | 3 | 0 | 0 | 0 |
| 0e6f157b 退修後 admin build（tsc -b、Vite） | 1 | 0 | 0 | 0 |
| 0e6f157b 供應商 DOM #1–24，含 1440×900 及同鍵 412 | 24 | 0 | 0 | 0 |
| 0e6f157b 既有 recovery 前端，含 unknown 後 412 與撤權 | 67 | 0 | 1 | 0 |
| 0e6f157b 供應商核心與 HTTP | 185 | 0 | 0 | 0 |
| 0e6f157b DEV-11 契約原檔差異、空白及公開庫檢查 | 3 | 0 | 0 | 0 |

窄測只作定位，不與完整回歸重複計數。Vite 報既有大於 500 kB 的 bundle 警告，TestClient 報 Starlette 的 httpx 棄用警告。略過 1 項為既有 recovery-time.mjs 的 Windows Edge 52 筆回執 1440 排版，需 Windows Edge 與 LONGHAO_EDGE_EVIDENCE。

```bash
node --test --test-name-pattern='signature access change|delayed success cannot replace the view after (queue|detail) denial' \
  apps/admin/tests/recovery-return-focus.mjs tests/modules/recovery/ux5-command-recovery.test.mjs
node --test --test-name-pattern='lost exit|official event|stale identical|renewal exit' tests/modules/recovery/ux5-vendor-workbench.test.mjs
```

## 母卡接回

在 UX5-OPS 接回 [create_vendor_router](../../../apps/api/src/modules/recovery/vendor_http.py) 前，仍須確認原生逐案能力、任職、職責分離與撤權投影、版本零及事件契約、共享中介層的 `world.tick()` 隔離、DB 持久化和跨登入查回。此卡未驗 PG、RLS、跨分頁或重新登入恢復、真實供應商證明、外部帳號及成本處置、Windows 畫面或母卡 E2E。未變更 Pantheon、LegendFlow、Agora 或 Servant。
