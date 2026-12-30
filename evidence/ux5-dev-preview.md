# UX5 持續開發預覽部署與驗證證據

> **任務邊界聲明**：本文件僅記錄 `DEV-FIX-DB0EC92C33C82A0F`（同版本管理介面與 API 的持續回環開發預覽）之部署、第一輪獨審失敗保存、靜態修正、持久化恢復程序與運行環境 blocker。本預覽僅使用 `development` 模式、合成身分與 fake/synthetic providers，**不代表** `UX5-UAT` 之正式驗收、7 條 E2E、89 條子流程、60 個畫面、完整 CI 或真實外部整合通過。
>
> **當前狀態（2026-12-30 16:26 UTC / 2026-12-31 00:26 CST）**：`blocked`（見 §8）。第一輪候選 `be80cb2843e2ccbe2d7032539c941d18c0466517`（PR `#751`）已遭 `Codex` 退修；因本 VM 此次 dispatch 明確禁止啟停預覽／瀏覽器測試服務且本 VM 未安裝真實瀏覽器，**不得**宣稱 live UI 已恢復可瀏覽、已驗版或已通過瀏覽器驗證。

## 1. 任務識別、母卡接回與重查確認

| 欄位 | 內容 |
| --- | --- |
| Task ID | `DEV-FIX-DB0EC92C33C82A0F` |
| 標題 | UX5-DEV-PREVIEW：部署同版本管理介面與 API 並提供持續可瀏覽入口 |
| Owner / Reviewer | `Antigravity2` / `Codex` |
| 分支 / 工作樹 | `antigravity2/dev-fix-db0ec92c33c82a0f` / `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f`（注意：此 auto 工作樹會隨 worker 結束被回收，不可作為常駐服務目錄） |
| 目標持久化目錄（待有權限環境部署，目前尚未建立） | `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` |
| 原卡 / 保留義務 | `UX5-UAT`（保留 `operational_acceptance_sha`、`ux_v5_acceptance_report`、7 條 E2E、89 條子流程、60 畫面與負向防重驗收；本卡不改原卡或其候選） |
| 寫入範圍 | 僅 `evidence/ux5-dev-preview.md`（未修改任何產品程式碼、workflow、單元檔、登入設定或憑證） |
| 預覽入口（含尾斜線） | `http://127.0.0.1:8180/admin/`（`GET /admin` 會 `307` 轉向 `http://127.0.0.1:8180/admin/`；**目前 `/admin/` 為 `500` 故障狀態**，見 §3.1 與 §4.1） |
| 相關 PR | `https://github.com/ajoe734/longhao-advisory-ops-platform/pull/751` |

### 重查無同件與前次交付核對

- **正式看板與執行中服務重查**：第一輪執行 `ai-status.sh list`、`ss -tlnp`、`systemctl --user list-units` 與程序檢查後，確認看板與主機上皆**無**既有 `UX5-DEV-PREVIEW` 或 `127.0.0.1:8180` 預覽服務；因此建立本單一預覽服務（`longhao-ux5-dev-preview.service`），未啟動第二套。本輪修正亦沿用同件，未另起第二套。
- **既有開發交付重查**（皆已合併至 `DEPLOY_SHA` `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 之前，僅採其已交付範圍，不推定完整 CI 或 UAT 通過）：
  - `UX5-UAT-DEV-25`（PR `#672`，`status=done`，`merge_sha=04403c090d633c0a865cdd1f23fa7d3928461351`）
  - `UX5-UAT-DEV-26`（PR `#730`，`status=done`，`merge_sha=287bdc8b1a5fb90ffef316f8f27e7a5f00068a04`）
  - `UX5-UAT-DEV-27`（PR `#735`，`status=done`，`merge_sha=b989815019f4606d9bb993c9b1b41913a5886f5d`）
- **既有未動服務隔離確認**：本機原有 `127.0.0.1:5173`（Vite `node`，PID `4698`）與 `127.0.0.1:8080`（`longhao-api`，PID `4672`）運行自舊版 `/home/hsinping_hung_cctech_support_com/workspace/longhao-run`（SHA `0e8dfbc693293ac03f42722b1c1437d39ad794b1`），因 `apps/admin/vite.config.ts` 代理指向舊 `8080`，本次與本輪唯讀覆核均未停止或修改上述服務與目錄。

## 2. 固定部署版本、建置證據與第一輪退修版本記錄

- **部署目標版本（`DEPLOY_SHA`）**：`8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`（2026-12-30 `git ls-remote origin refs/heads/dev` 再次確認 `origin/dev` 仍為此完整 SHA，未納入任何其他卡未合併候選）。
- **第一輪候選版本（已退修）**：`be80cb2843e2ccbe2d7032539c941d18c0466517`（PR `#751`，父提交為 `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`，僅新增本證據檔 `evidence/ux5-dev-preview.md`；`Codex` 於 `2026-12-30T16:22:07Z` 執行第一輪獨審 `reopen` 退修）。
- **第一輪建置與啟動記錄（2026-12-30 23:58 CST；工作樹其後已遭回收，下列產物目前不存在於磁碟）**：
  - Python 執行環境：`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python3`，顯式設定 `PYTHONPATH=<第一輪 auto 工作樹>/apps/api/src`，載入來源曾核對為該工作樹。
  - 前端建置（`npm run build --prefix apps/admin`）：exit `0`，`tsc -b && vite build`（Vite `v8.3.8`，`294 modules transformed`，`4.21s`）：

| 建置產物（第一輪紀錄；現已因目錄回收不存在） | 大小 | SHA-256（第一輪基準，待持久化重部署後重新產生並校驗） |
| --- | ---: | --- |
| `apps/admin/dist/index.html` | 481 B | `687253f41645ac4f9f853bc687fc284921fd2696c685b2fcbbc07f900ef3e051` |
| `apps/admin/dist/assets/index-DD5yjbf8.css` | 49,908 B | `f8211d861c99efac84721145019fea96e1cabdfbd138cd0c9e4841f4981564b2` |
| `apps/admin/dist/assets/index-uFNxmsBV.js` | 1,698,668 B | `124ad0c5f03f54420f9edba54214f874a46fc55c82fdec355be05182b80db92e` |
| `apps/admin/dist/assets/index-uFNxmsBV.js.map` | 5,197,714 B | `ce2d0113ca911e7f927667185341a4d3cf3f50432688e07405417fec699eea02` |

  - Vite 提示主 JS chunk 大於 500 kB（非錯誤）。
  - 第一輪 API 就緒檢查（`longhao_platform.main --check`）：exit `0`；`status="ready"`、`environment="development"`、`provider_mode="synthetic"`、`module_count=14`、`loaded_modules=14`、`missing_module_count=0`、`broken_module_count=0`、`event_contracts=82`、`release_gate_passed=true`。

- **本輪退修確認（2026-12-30 16:22–16:26 UTC 唯讀核實）**：
  - `.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f` 為本次 dispatch 重建之新目錄（inode `13369393`），其下 `apps/admin/dist` 不存在（`ls: cannot access 'apps/admin/dist': No such file or directory`）。
  - 持久化預覽目錄 `.artifacts/previews` 尚未建立（`ls: cannot access '.../.artifacts/previews': No such file or directory`）。

## 3. 服務識別、啟動方式與第一輪獨審失敗保存

第一輪採用同一個 FastAPI 程序（`PlatformConfig.admin_root`）同時提供建置後 `/admin/` 靜態資產與 `/api/v1/*`、`/health/*`、`/internal/platform/*`，並以 `systemd-run --user` 建立暫態 user unit 保活。

| 項目 | 實際值（2026-12-30 16:19–16:26 UTC 唯讀重查仍相同） |
| --- | --- |
| Systemd user unit | `longhao-ux5-dev-preview.service`（transient unit，未寫入/修改任何 unit 檔） |
| Invocation ID | `19cbc9ca9ce6413d97423f692074b1e9` |
| 狀態 / 重啟次數 | `ActiveState=active`、`SubState=running`、`NRestarts=0` |
| MainPID | `2721536` |
| 啟動時間 | `Wed 2026-12-30 23:58:16 CST` |
| ControlGroup | `/user.slice/user-805130956.slice/user@805130956.service/app.slice/longhao-ux5-dev-preview.service` |
| 監聽位址與埠 | `127.0.0.1:8180`（僅回環，未對外開放） |
| 入口 URL | `http://127.0.0.1:8180/admin/` |
| SSH 轉送指令 | `ssh -N -L 8180:127.0.0.1:8180 <user>@hsinping-system-dev`（**須待 §6 持久化部署完成並驗證通過後，才可提供瀏覽**） |
| Log 檔案（第一輪） | `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f/ux5-dev-preview.log`（**現已 `(deleted)`**） |
| 顯式環境變數（第一輪） | `LONGHAO_ENV=development`、`LONGHAO_SYNTHETIC_PROVIDERS=true`、`LONGHAO_BIND_HOST=127.0.0.1`、`LONGHAO_PORT=8180`、`LONGHAO_ADMIN_ROOT=<auto 工作樹>/apps/admin/dist`、`LONGHAO_MODULE_MANIFEST=<auto 工作樹>/project/module-manifest.json`、`LONGHAO_EVENT_REGISTRY=<auto 工作樹>/events/registry.json`、`PYTHONPATH=<auto 工作樹>/apps/api/src`、`PYTHONUNBUFFERED=1` |

### 3.1 第一輪獨審退修失敗保存（`Finding #1`：阻斷可瀏覽性及版本核實）

- **Codex 獨立重連時間**：`2026-12-30 16:19–16:21 UTC`；**Owner 唯讀覆核時間**：`2026-12-30 16:22–16:26 UTC`（`2026-12-31 00:22–00:26 CST`）。
- **程序存活但底層目錄已遭刪除**：
  - `readlink /proc/2721536/cwd` → `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f (deleted)`
  - `readlink /proc/2721536/fd/1` → `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f/ux5-dev-preview.log (deleted)`
  - 原因：worker 結束時自動回收 `.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f`；`LONGHAO_ADMIN_ROOT`、`PYTHONPATH`、`LONGHAO_MODULE_MANIFEST`、`LONGHAO_EVENT_REGISTRY` 與 log fd 均指向該會被回收的路徑。
- **程式碼根因核對**：
  - `apps/api/src/longhao_platform/http.py:209-220`：`StaticFiles(directory=assets)` 與 `admin_shell` 的 `FileResponse(candidate)`／`FileResponse(admin_dist / "index.html")` 每次請求都直接讀取磁碟檔案，因此目錄消失後立刻回傳 `404`／`500`。
  - `apps/api/src/longhao_platform/app.py:226-249`：`readiness()` 僅檢查記憶體內的模組載入狀態（`14/14`）與 event contracts（`82`），不檢查靜態資產或磁碟來源目錄是否仍存在。因此 `/health/live` 與 `/health/ready` 即使在 UI 完全不可瀏覽時仍回傳 `200`。
  - `systemd` unit `Description` 僅是啟動當下傳入的文字字串，無法證明目前服務實際載入的磁碟版本與資產雜湊。
- **結論**：程序 `active/running` 與健康端點 `200` **不能**證明管理介面可瀏覽或版本正確；本問題必須透過 §6 將服務遷移至不受 worker 清理的持久化隔離目錄並以實際檔案／SHA-256／`/proc/<PID>/cwd` 核對後才能消除（目前受限於 VM 服務禁令，見 §8）。

### `--seed demo` 第一輪實際摘要（原 `ux5-dev-preview.log` 現已 `(deleted)`，僅留作歷史紀錄）

- `requests`: `94`、`relayed_events`: `41`、`failures`: `0`
- `seeded_customers`:
  - `合成客戶甲`（`stage=effective`，`customer_id=62231204-a08b-40fb-a281-98d395e00864`）
  - `合成客戶乙`（`stage=kyc_submitted`，`customer_id=3665be22-faad-4eb3-ab34-1be38e998c73`）
- `published_research`: `["0f3539f6-ce35-4aa0-aa71-ec583456b583"]`
- `month_close`: `{"recognized": {"amount": "187", "currency": "TWD"}, "commission_state": "calculated"}`
- `service_cases`: `["responded", "opened"]`
- `pending_refund_id`: `3300b4d3-8d3a-43b6-b408-f88ff285decc`
- `accounting_export_id`: `11d66088-5607-4e8d-951b-8228e4b172b2`
- 已知非阻斷警告：`fastapi.testclient` 的 `StarletteDeprecationWarning`（來自 seed 過程使用的 `TestClient`）。

### 埠隔離現況證據（2026-12-30 16:22 UTC `ss -tlnp`）

- `127.0.0.1:5173`：`node` PID `4698`（未變動）
- `127.0.0.1:8080`：`longhao-api` PID `4672`（未變動）
- `127.0.0.1:8180`：`python3` PID `2721536`（本卡既有暫態程序；待 §8 解除後原地遷移，不啟第二套）

## 4. 靜態資源、UX5 畫面與合成 API 實測（區分歷史紀錄與失敗現況）

### 4.1 入口與靜態資源檢查（第一輪成功 vs 退修後失敗現況）

| 路徑 | 第一輪啟動當下（23:58 CST） | Codex 獨審（16:19–16:21 UTC） | Owner 唯讀覆核（16:22–16:26 UTC） | 說明 |
| --- | ---: | ---: | ---: | --- |
| `GET /health/live` | `200` | `200` | `200` | 僅反映程序存活 |
| `GET /health/ready` | `200` | `200` | `200` | `app.py:226-249` 未檢查磁碟資產，故仍顯示 `14/14`、`82` events |
| `GET /admin` | `307` | `307`（轉向失敗 `/admin/`） | `307` | 導向 `/admin/` 後同樣 `500` |
| `GET /admin/` | `200`（SHA-256 `MATCH`） | `500` | `500` | `admin_shell` 讀不到已刪除 `dist/index.html` |
| `GET /admin/index.html` | `200` | `500` | `500` | 同上 |
| `GET /admin/assets/index-uFNxmsBV.js` | `200`（SHA-256 `MATCH`） | `404` | `404` | `StaticFiles` 讀不到已刪除 `dist/assets` |
| `GET /admin/assets/index-DD5yjbf8.css` | `200`（SHA-256 `MATCH`） | `404` | `404` | 同上 |
| `GET /admin/assets/index-uFNxmsBV.js.map` | `200` | `404` | `404` | 同上 |
| `GET /internal/platform/dev-identities` | `200`（`64` 個合成身分） | 未重複列數 | 未重打（保留 Codex 已驗結果） | `tenant_id=3e624789-e990-5c6b-bf39-82de2afce2c8` |

- 第一輪 §2 資產 hash 探測在 Codex 獨立重連時 **5/5 失敗（exit `1`）**。

### 4.2 UX5 畫面標註更正與真實瀏覽器驗證清單（Finding #3）

> **重要聲明**：
> 1. 下方「第一輪歷史 `jsdom` 紀錄」**不是**真實瀏覽器驗證，無法證明瀏覽器對 HTML/JS/CSS/字型/圖片的實際載入、排版或路由互動無阻斷錯誤。
> 2. 本 Linux VM **未安裝** Chrome / Chromium / Edge（`which chromium chromium-browser google-chrome msedge playwright` 均無輸出），且本次 dispatch 禁止執行 Playwright 或啟動瀏覽器測試服務，故真實瀏覽器實測目前為 **BLOCKED（未執行）**。
> 3. 本節已依 `docs/ux-v5/coverage.md` 與實際前端原始碼更正第一輪三項錯誤畫面標註：`S00.2`、`S05.1`、`S14.1`。

#### 更正後之實際 UX5 畫面／路由對照（已對照原始碼）

| UX5 畫面（`docs/ux-v5/coverage.md`） | 修正前錯誤標註 | 正確元件、路徑與觸發操作 | 實際來源碼依據 | 對應合成 API |
| --- | --- | --- | --- | --- |
| `UI-01`（非 `S00.2`）客戶搜尋入口 | 第一輪誤標為 `S00.2 / UI-01` | `#/customers`（`CustomerSearchScreen`）是客戶搜尋與總覽入口，不可代替 `S00.2` | `apps/admin/src/screens/onboarding.tsx:39-64` | `GET /api/v1/customers?limit=50` |
| **`S00.2`** 客戶 360：同一客戶的工作上下文 | 第一輪混列 `UI-01` 與 `UI-02` | **`UI-02`** 客戶 360：`#/customers/<customer_id>`（由 `#/customers` 點選客戶進入） | `apps/admin/src/screens/onboarding.tsx:66-100`（`Customer360Screen`） | `GET /api/v1/customers/:id/360` |
| **`S05.1`** 決策收件與事件工作頁 | 第一輪誤以 `UI-11` 研究候選清單代替 | 先進 `#/research/candidates`（`UI-11` `CandidateQueueScreen`），**點擊連結「投資決策事件佇列」**進入 `#/research/candidates/decision-inbox`（`DecisionInbox`） | `apps/admin/src/screens/research.tsx:108-127,129-136`；`apps/admin/src/features/decision/view.ts:8-9`（`INBOX_PATH`） | `GET /api/v1/decision-cases?...`（`apps/admin/src/features/decision/api.ts:224`） |
| **`S14.1`** 履約日程與待安排工作 | 第一輪誤以預設客服案件佇列代替 | 先進 `#/support`（`ServiceWorkspaceQueueScreen`，預設 `area="cases"` 僅讀取 `/service-cases`），**點擊按鈕「履約日程」**切換為 `area="schedule"` 掛載 `<ServiceSchedule>` | `apps/admin/src/screens/serviceWorkspace.tsx:24-39`；`apps/admin/src/features/service/ServiceSchedule.tsx:24-45` | `GET /api/v1/service-schedule?limit=25&view=unscheduled`（`ServiceWorkspaceApi.schedule` 於 `apps/admin/src/features/service/api.ts`） |

#### 待於授權真實瀏覽器執行之可重現驗證劇本（至少 3 個實際 UX5 畫面）

待 §8 解除（持久化 `8180` 預覽恢復並於授權 Chrome/Edge 經 `ssh -N -L 8180:127.0.0.1:8180` 或授權瀏覽器主機連線）後，逐項執行並記錄 DevTools Network（HTML/JS/CSS/API 狀態與大小）與 Console（`console.error`／`pageerror`／failed requests）：

1. **`S00.2`（`UI-02` 客戶 360）**：
   - 開啟 `http://127.0.0.1:8180/admin/?as=cms-operator#/customers`（`UI-01` 搜尋入口，確認 `/admin/` HTML、主 JS/CSS 皆 `200` 且 `GET /api/v1/customers?limit=50` 為 `200`）→ 點選「合成客戶甲」導覽至 `#/customers/62231204-a08b-40fb-a281-98d395e00864`。
   - 預期結果：畫面渲染 `UI-02・M01 :: Customer 360`；觸發 `GET /api/v1/customers/62231204-a08b-40fb-a281-98d395e00864/360` (`200`)；顯示契約／權益區塊且無資源 `4xx/5xx` 或未捕捉錯誤。
2. **`S05.1`（決策收件與事件工作頁）**：
   - 開啟 `http://127.0.0.1:8180/admin/?as=analyst#/research/candidates`（確認 `GET /api/v1/research-candidates?limit=50` 為 `200`）→ **點擊「投資決策事件佇列」連結**導覽至 `#/research/candidates/decision-inbox`。
   - 預期結果：掛載 `DecisionInbox`；觸發 `GET /api/v1/decision-cases?...` (`200`，第一輪種子含 `2` 筆 `pending`）；確認無 `4xx/5xx` 資源或 Console 錯誤。
3. **`S14.1`（履約日程與待安排工作）**：
   - 開啟 `http://127.0.0.1:8180/admin/?as=service-agent#/support`（預設為 `cases` 頁籤，讀取 `GET /api/v1/service-cases?limit=25&queue=support` `200`）→ **點擊「履約日程」按鈕**切換至 `schedule` 區域。
   - 預期結果：掛載 `<ServiceSchedule>`；觸發 `GET /api/v1/service-schedule?limit=25&view=unscheduled` (`200`，目前 `--seed demo` 為合法空清單並顯示「目前沒有待安排的到期義務」)；確認無 `4xx/5xx` 資源或 Console 錯誤。
4. **附加抽查（可選，非替代上述 3 項）**：`S00.1`（`?as=service-agent#/work` → `/api/v1/work-items` `200`）與 `S15.1`（`?as=finance-operator#/finance/reconciliation` → `/api/v1/finance/reconciliation-items?limit=30&state=open` `200`）。

#### 第一輪歷史 `jsdom` 紀錄（非瀏覽器驗證，僅保存歷史與標註勘誤）

> 註：以下係第一輪（2026-12-30 23:58 CST，`127.0.0.1:8180` 當下尚有舊目錄時）透過 Node + `jsdom` 執行 `index-uFNxmsBV.js` 之非瀏覽器結果，**不能**取代上述真實瀏覽器實測，且原標註已依 `coverage.md` 勘誤。

| 原紀錄畫面標註（括號為勘誤） | URL 路徑與合成身分 | 第一輪 `jsdom` API 狀態 | 歷史顯示結果摘要 |
| --- | --- | --- | --- |
| `S00.1` 我的工作（管理員） | `/admin/?as=platform-admin#/work` | `dev-identities` / `health/ready` / `work-items` (`200`) | 空工作清單態（`0 項工作・無待辦`） |
| `S00.1` 我的工作（客服） | `/admin/?as=service-agent#/work` | `dev-identities` / `health/ready` / `work-items` (`200`) | `2` 筆服務案件工作項 |
| 原標 `S00.2 / UI-01`（**勘誤：僅為 `UI-01` 搜尋入口，非 `S00.2`**） | `/admin/?as=cms-operator#/customers` | `GET /api/v1/customers?limit=50` (`200`) | 列出 `合成客戶甲`、`合成客戶乙` |
| `S00.2` / `UI-02` 客戶 360 | `/admin/?as=cms-operator#/customers/62231204-a08b-40fb-a281-98d395e00864` | `GET /api/v1/customers/62231204-.../360` (`200`) | 顯示 `合成客戶甲` 版本 `8` |
| `S02.1` / `UX4-02` 模型目錄 | `/admin/?as=product-operator#/catalog` | `GET /api/v1/catalog/portfolios` (`200`) | 空狀態提示（`--seed demo` 未播種型錄） |
| 原標 `S05.1 / UI-11`（**勘誤：僅測 `UI-11` 清單，未點入 `S05.1` `#/research/candidates/decision-inbox`**） | `/admin/?as=analyst#/research/candidates` | `GET /api/v1/research-candidates?limit=50` (`200`) | `1` 筆研究候選 |
| `S08.1` / `UI-18` 通路交付 | `/admin/?as=delivery-operator#/deliveries` | `GET /api/v1/deliveries?limit=50` (`200`) | `1` 筆交付 |
| `S11.1` / `UI-19` CRM 工作清單 | `/admin/?as=sales#/crm/worklists` | `crm/sources/S01` / `crm/worklists?limit=50` (`200`) | `4` 筆工作項 |
| 原標 `S14.1 / UI-26`（**勘誤：僅測預設 `UI-26` 案件佇列 `/service-cases`，未點擊「履約日程」觸發 `/service-schedule`**） | `/admin/?as=service-agent#/support` | `GET /api/v1/service-cases?limit=25&queue=support` (`200`) | `2` 筆客服案件 |
| `S15.1` / `UI-28` 財務對帳 | `/admin/?as=finance-operator#/finance/reconciliation` | `GET /api/v1/finance/reconciliation-items?limit=30&state=open` (`200`) | `1` 筆未配對對帳差異（`1200 TWD`） |

### 4.3 直接 API 與負向授權驗證（Codex 第一輪獨審已重查通過，不含 UI）

Codex 於 `2026-12-30 16:19–16:21 UTC` 以正式開發身分重新核對 `127.0.0.1:8180`：
- §4.2–4.3 之 **18 項正向 `GET` 全數 `200`**（包含 `decision-cases`、`finance/refunds/...`、`service-cases/...`、`aml/cases`、`internal/platform/modules`、`outbox`、`world` 等）。
- 負向授權：`GET /internal/platform/modules`（`as=sales`）→ HTTP `403`（如預期拒絕）。
- 另測 `GET /api/v1/service-schedule` → HTTP `200`（空清單）。
- 注意：上述 API 結果係因 FastAPI 模組仍駐留記憶體而成立，**不涵蓋也不代表 UI 靜態資產或瀏覽器可用**。

### 4.4 實測發現的缺口與如實記錄

- **阻斷性缺口（Finding #1）**：live `127.0.0.1:8180` 指向已刪除的 auto 工作樹，`/admin/` 與 `/admin/index.html` 為 `500`，JS/CSS/map 為 `404`。
- **阻斷性缺口（Finding #2）**：原 §6「原地重啟」沿用會被回收的 auto 工作樹，且 `DEPLOY_SHA` 僅作 systemd `Description`，無法驗證實際執行版本；本輪已修正 §6 與 §7 程序，但受限於 VM 服務禁令尚未在主機執行切換與驗版演練。
- **阻斷性缺口（Finding #3）**：真實瀏覽器未執行（本 VM 無 Chrome/Chromium/Edge，且禁跑 Playwright）；hosted CI（`ci.yml` 的 `ux5-uat`／`ux5-browser-evidence`）無法連線本機 `127.0.0.1:8180`，且其矩陣未涵蓋 `S05.1`（`decision-inbox`）與 `S14.1`（`service-schedule`）。
- **資料範圍限制**：`--seed demo` 未播種 `catalog/portfolios`、`aml/cases`、`service-schedule` 到期義務與 `platform-admin` 待辦（皆合法 `200` 空狀態）；全數為 synthetic providers 與記憶體內狀態，重啟會重置。
- **既有舊 `8080`/`5173` 未動**：`longhao-run`（SHA `0e8dfbc6...`）持續隔離保留，未使用該組埠。

## 5. §0.7 退修 Finding 與驗收對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **Finding #1**：阻斷可瀏覽性及版本核實（`be80cb28...` 退出後 `/admin/` `500`、資產 `404`） | `apps/api/src/longhao_platform/http.py:209-220`（`StaticFiles`／`admin_shell` 每次讀磁碟）、`apps/api/src/longhao_platform/app.py:226-249`（`readiness()` 不查資產）；證據文件 `evidence/ux5-dev-preview.md` §2–§4.1 | `Codex` 獨審 `16:19–16:21 UTC` 與 owner `16:22–16:26 UTC` 均重現：PID `2721536` `cwd`/`fd/1` 為 `(deleted)`、`/admin/` `500`、JS/CSS/map `404`、hash 5/5 fail (`exit 1`)；本輪如實保存失敗與根因，**尚未**能重部署 | `readlink /proc/2721536/cwd` & `fd/1`（含 `(deleted)`）、`curl` HTTP 碼 (`500`/`307`/`500`/`404`/`404`/`404`/`200`/`200`)；版本 `be80cb28...`／`origin/dev` `8bba80d0...` | **BLOCKED**：受 VM 禁止啟停預覽服務限制，未遷移至持久化目錄；須見 §8 |
| **Finding #2**：§6 原地重啟沿用會回收路徑、`DEPLOY_SHA` 僅作描述、§7 驗版不足 | `evidence/ux5-dev-preview.md` §6、§7（本輪廢除 auto 工作樹重啟法，改寫持久化隔離目錄 + pre-switch gates + `/proc/<PID>`／git HEAD／HTML 解析 SHA-256 驗版程序） | 舊 §6 沿用 `.artifacts/worktrees/auto/...` 且未驗磁碟檔案／來源／雜湊 → 新 §6 固定 `.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`，含 `PREVIEW_MANIFEST.json`、身分/埠隔離檢查與獨立重連驗版指令 | 靜態檢查：`git diff --check` (`exit 0`)、`python3 -B scripts/validate_docs.py` (`exit 0`)、單檔公開庫規則檢查 (`exit 0`)（實際執行結果見本次 commit 紀錄） | **BLOCKED**：未在主機實際執行部署、停止／恢復演練與 worker 退出後重連驗證（見 §8） |
| **Finding #3**：§4.2 缺真實瀏覽器載入與導覽證據，且 `S00.2`／`S05.1`／`S14.1` 標註有誤 | `docs/ux-v5/coverage.md`；`apps/admin/src/screens/onboarding.tsx:39-64,66-100`；`apps/admin/src/screens/research.tsx:108-127,129-136`；`apps/admin/src/features/decision/view.ts:8-9`；`apps/admin/src/features/decision/api.ts:224`；`apps/admin/src/screens/serviceWorkspace.tsx:24-39`；`apps/admin/src/features/service/ServiceSchedule.tsx:24-45` | 舊 §4.2 混標 `UI-01` 為 `S00.2`、以 `UI-11` 代 `S05.1`、以 `/service-cases` 代 `S14.1` → 新 §4.2 已依原始碼完全更正標註，區分歷史 `jsdom` 與正式瀏覽器要求，並補齊 3+ 畫面可重現操作劇本 | 靜態核對上述原始碼檔案與 `docs/ux-v5/coverage.md`（`exit 0`）；本 VM `which chromium chromium-browser google-chrome msedge playwright` 無輸出 | **BLOCKED**：無本地真實瀏覽器且禁跑 Playwright；hosted CI 無法直連本機 `127.0.0.1:8180`（見 §8） |
| 驗收 1：固定最新 `origin/dev` 完整 SHA 並同版建置 UI 與啟動 API | `evidence/ux5-dev-preview.md` §2、§6 | `git ls-remote origin refs/heads/dev` 仍為 `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`；第一輪建置產物已隨 auto 目錄回收消失 | 第一輪 `npm run build` (`exit 0`) 紀錄保留；本輪唯讀確認 `apps/admin/dist` 不存在 | **未重驗／BLOCKED**：須於持久化目錄重跑同 SHA 建置與 API 啟動 |
| 驗收 2：在未占用回環埠提供可瀏覽 `/admin/` 且合成資料經正常 API 讀取 | `127.0.0.1:8180`、`longhao-ux5-dev-preview.service` | API 層 18 項正向 GET `200`、負向 `403`、履約日程 `200` 空清單（`Codex` 已驗）；**但 `/admin/` 為 `500`、JS/CSS 為 `404`** | `curl` 探測 `/admin/` `500`、`/health/ready` `200`（`16:22–16:26 UTC`） | **BLOCKED**：UI 不可瀏覽，須待持久化切換 |
| 驗收 3：實測具體 UX5 畫面載入及導覽，無阻斷錯誤 | `evidence/ux5-dev-preview.md` §4.2 | 僅完成標註更正與操作劇本撰寫，未有同版真實瀏覽器收據 | 無（禁止在本 VM 跑 Playwright，且未裝 Chrome/Edge） | **BLOCKED**：須於授權真實瀏覽器對同版 `127.0.0.1:8180` 實測 |
| 驗收 4：執行者結束後獨立審查者重連確認存活並核對實際版本 | `evidence/ux5-dev-preview.md` §3、§6、§7 | 第一輪 `Codex` 重連確認服務雖存活但底層目錄已刪除、`/admin/` `500`、5/5 hash 失敗 | `Codex` 第一輪獨審退修紀錄（`2026-12-30T16:22:07Z`） | **BLOCKED**：須待 §6 持久化部署後由 `Codex` 重新連線驗版 |
| 驗收 5：交付完整 SHA、網址、埠、隔離目錄、存活證據及停止／恢復方式 | `evidence/ux5-dev-preview.md` §1–§8 | 已交付完整 SHA、目標持久化隔離目錄與含檔案／雜湊驗證之停止／恢復與驗版程序 | `validate_docs.py`、`git diff --check`、單檔公開庫規則檢查 | 實機執行證據待 §8 解除後補齊 |

## 6. 僅針對本預覽的持久化部署、停止與恢復方式

以下指令**僅操作 `longhao-ux5-dev-preview.service`（`127.0.0.1:8180`）**，絕不啟動第二套預覽、絕不影響 `5173`、`8080` 或其他服務。

> [!WARNING]
> **已作廢（不得再使用）**：第一輪 §6「原地重啟（沿用 `.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f`）」會因 worker 退出回收而導致 `/admin/` `500` 與資產 `404`，**已正式作廢**。所有部署與恢復一律使用下方不受 worker 清理之 `.artifacts/previews/ux5-<DEPLOY_SHA>` 持久化目錄。

### 6.1 唯讀狀態與存活檢查（不啟停服務）

```bash
PREVIEW_DIR=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
PID=$(systemctl --user show longhao-ux5-dev-preview.service -p MainPID --value)
systemctl --user show longhao-ux5-dev-preview.service -p Id -p ActiveState -p SubState -p MainPID -p NRestarts -p InvocationID -p WorkingDirectory
test -n "$PID" && test "$PID" != "0"
echo "cwd=$(readlink /proc/$PID/cwd)"
echo "fd1=$(readlink /proc/$PID/fd/1)"
ss -tlnp | grep -E ':(5173|8080|8180)\b'
curl -fsS http://127.0.0.1:8180/health/live
curl -fsS http://127.0.0.1:8180/health/ready
curl -sS -o /dev/null -w "admin/:%{http_code}\n" http://127.0.0.1:8180/admin/
```

### 6.2 僅停止本預覽（須在有權限操作預覽服務之環境執行）

```bash
systemctl --user stop longhao-ux5-dev-preview.service
# 若 failed 狀態需清除紀錄：
systemctl --user reset-failed longhao-ux5-dev-preview.service 2>/dev/null || true
# 確認 8180 已釋放，且 5173 / 8080 PID 未變：
ss -tlnp | grep -E ':(5173|8080|8180)\b'
```

### 6.3 持久化隔離部署與預切換驗證（須在有權限操作預覽服務之環境執行）

```bash
set -euo pipefail
REPO=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform
DEPLOY_SHA=8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
PREVIEW_DIR="$REPO/.artifacts/previews/ux5-${DEPLOY_SHA}"
VENV_PY="$REPO/.venv/bin/python3"

# 0. 記錄切換前 5173/8080 PID（完成後比對必須不變）
ss -tlnp | grep -E ':(5173|8080|8180)\b' || true

# 1. 建立不受 worker auto 清理之獨立 detached worktree（若已存在先核對 SHA 與乾淨狀態）
mkdir -p "$REPO/.artifacts/previews"
if [ ! -d "$PREVIEW_DIR" ]; then
  git -C "$REPO" fetch origin dev
  git -C "$REPO" worktree add --detach "$PREVIEW_DIR" "$DEPLOY_SHA"
fi
test "$(git -C "$PREVIEW_DIR" rev-parse HEAD)" = "$DEPLOY_SHA"
git -C "$PREVIEW_DIR" merge-base --is-ancestor "$DEPLOY_SHA" refs/remotes/origin/dev
test -z "$(git -C "$PREVIEW_DIR" status --porcelain)"

# 2. 安裝／連結 admin 依賴並建置同 SHA dist（建議於隔離目錄保留獨立 node_modules 或確認版本一致）
ln -sfn "$REPO/apps/admin/node_modules" "$PREVIEW_DIR/apps/admin/node_modules"
npm run build --prefix "$PREVIEW_DIR/apps/admin"

# 3. 確認 Python 實際載入來源為 $PREVIEW_DIR/apps/api/src（非 canonical checkout 或舊工作樹）
PYTHONPATH="$PREVIEW_DIR/apps/api/src" "$VENV_PY" -c '
import pathlib, sys
import longhao_platform, longhao_platform.main as m
root = pathlib.Path(sys.argv[1]).resolve()
assert pathlib.Path(longhao_platform.__file__).resolve().is_relative_to(root), longhao_platform.__file__
assert pathlib.Path(m.ROOT).resolve() == root, m.ROOT
print("OK python source:", longhao_platform.__file__, "ROOT:", m.ROOT)
' "$PREVIEW_DIR"

# 4. 產生實際來源與資產 SHA-256 清單（PREVIEW_MANIFEST.json）
PREVIEW_DIR="$PREVIEW_DIR" DEPLOY_SHA="$DEPLOY_SHA" "$VENV_PY" -c '
import hashlib, json, os, pathlib, datetime
d = pathlib.Path(os.environ["PREVIEW_DIR"])
dist = d / "apps/admin/dist"
files = {}
for p in sorted(dist.rglob("*")):
    if p.is_file():
        files[str(p.relative_to(dist))] = {
            "bytes": p.stat().st_size,
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        }
manifest = {
    "deploy_sha": os.environ["DEPLOY_SHA"],
    "preview_dir": str(d),
    "built_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "module_manifest_sha256": hashlib.sha256((d / "project/module-manifest.json").read_bytes()).hexdigest(),
    "event_registry_sha256": hashlib.sha256((d / "events/registry.json").read_bytes()).hexdigest(),
    "dist_files": files,
}
(d / "PREVIEW_MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("WROTE", d / "PREVIEW_MANIFEST.json", "dist_count=", len(files))
'

# 5. API readiness 預檢（不啟動監聽埠）
PYTHONPATH="$PREVIEW_DIR/apps/api/src" \
LONGHAO_ENV=development \
LONGHAO_SYNTHETIC_PROVIDERS=true \
LONGHAO_ADMIN_ROOT="$PREVIEW_DIR/apps/admin/dist" \
LONGHAO_MODULE_MANIFEST="$PREVIEW_DIR/project/module-manifest.json" \
LONGHAO_EVENT_REGISTRY="$PREVIEW_DIR/events/registry.json" \
"$VENV_PY" -m longhao_platform.main --check

# 6. 以上 pre-switch gates 全數通過後，才停止舊暫態預覽並切換至持久化目錄（沿用同 unit 與 127.0.0.1:8180）
systemctl --user stop longhao-ux5-dev-preview.service 2>/dev/null || true
systemctl --user reset-failed longhao-ux5-dev-preview.service 2>/dev/null || true
systemd-run --user \
  --unit=longhao-ux5-dev-preview \
  --description="Longhao UX5 dev preview (127.0.0.1:8180, SHA ${DEPLOY_SHA})" \
  --working-directory="$PREVIEW_DIR" \
  --property=Restart=on-failure \
  --property=RestartSec=3 \
  --property="StandardOutput=append:${PREVIEW_DIR}/ux5-dev-preview.log" \
  --property="StandardError=append:${PREVIEW_DIR}/ux5-dev-preview.log" \
  --setenv=PYTHONPATH="${PREVIEW_DIR}/apps/api/src" \
  --setenv=LONGHAO_ENV=development \
  --setenv=LONGHAO_SYNTHETIC_PROVIDERS=true \
  --setenv=LONGHAO_BIND_HOST=127.0.0.1 \
  --setenv=LONGHAO_PORT=8180 \
  --setenv=LONGHAO_ADMIN_ROOT="${PREVIEW_DIR}/apps/admin/dist" \
  --setenv=LONGHAO_MODULE_MANIFEST="${PREVIEW_DIR}/project/module-manifest.json" \
  --setenv=LONGHAO_EVENT_REGISTRY="${PREVIEW_DIR}/events/registry.json" \
  --setenv=PYTHONUNBUFFERED=1 \
  "$VENV_PY" -m longhao_platform.main --port 8180 --seed demo
```

### 6.4 恢復後必做之檔案／版本／雜湊自我驗證

```bash
set -euo pipefail
DEPLOY_SHA=8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
PREVIEW_DIR="/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-${DEPLOY_SHA}"
PID=$(systemctl --user show longhao-ux5-dev-preview.service -p MainPID --value)
test -n "$PID" && test "$PID" != "0"

# 1. 實際 cwd 與 log fd 不得為 (deleted)，且須位於 $PREVIEW_DIR
CWD=$(readlink "/proc/$PID/cwd")
FD1=$(readlink "/proc/$PID/fd/1")
case "$CWD" in *"(deleted)"*) echo "FAIL deleted cwd: $CWD"; exit 1;; esac
case "$FD1" in *"(deleted)"*) echo "FAIL deleted fd1: $FD1"; exit 1;; esac
test "$CWD" = "$PREVIEW_DIR"
test -f "$FD1"
test "$(git -C "$CWD" rev-parse HEAD)" = "$DEPLOY_SHA"

# 2. 驗證即時 HTTP 回應（/admin -> 307, /admin/ -> 200, HTML 引用的 JS/CSS -> 200）並與 PREVIEW_MANIFEST.json 比對 SHA-256
DEPLOY_SHA="$DEPLOY_SHA" PREVIEW_DIR="$PREVIEW_DIR" python3 - <<'PY'
import hashlib, json, os, pathlib, re, urllib.request

d = pathlib.Path(os.environ["PREVIEW_DIR"])
manifest = json.loads((d / "PREVIEW_MANIFEST.json").read_text(encoding="utf-8"))
assert manifest["deploy_sha"] == os.environ["DEPLOY_SHA"], "manifest SHA mismatch"

def fetch(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read()

status, html_bytes = fetch("http://127.0.0.1:8180/admin/")
assert status == 200, f"/admin/ status={status}"
html_sha = hashlib.sha256(html_bytes).hexdigest()
assert html_sha == manifest["dist_files"]["index.html"]["sha256"], "index.html SHA mismatch"

html = html_bytes.decode("utf-8")
refs = sorted(set(re.findall(r'/admin/assets/[^"\'\s>]+', html)))
assert refs, "no asset refs found in index.html"
for ref in refs:
    rel = ref.removeprefix("/admin/")
    st, data = fetch("http://127.0.0.1:8180" + ref)
    assert st == 200, f"{ref} status={st}"
    got = hashlib.sha256(data).hexdigest()
    exp = manifest["dist_files"][rel]["sha256"]
    assert got == exp, f"{ref} sha mismatch: {got} != {exp}"
    print("OK asset:", ref, st, got)

st, ready_bytes = fetch("http://127.0.0.1:8180/health/ready")
ready = json.loads(ready_bytes)
assert st == 200 and ready["environment"] == "development" and ready["provider_mode"] == "synthetic"
assert ready["loaded_modules"] == 14 and ready["event_contracts"] == 82
print("OK ready & html:", html_sha)
PY

# 3. 確認 5173/8080 PID 與切換前相同，僅 8180 為本預覽程序
ss -tlnp | grep -E ':(5173|8080|8180)\b'
```

## 7. 獨立審查者（`Codex`）重連核對清單（不單靠 `Description`／環境變數）

1. 確認 `longhao-ux5-dev-preview.service` 為 `active (running)`、`NRestarts=0`、監聽 `127.0.0.1:8180`，且 `5173`（`4698`）／`8080`（`4672`）未被異動、無第二套預覽程序。
2. **實際來源與檔案存活核對**（不可只信 unit `Description` 或環境變數）：
   - `readlink /proc/<MainPID>/cwd` 與 `/proc/<MainPID>/fd/1` 均**不含 `(deleted)`**，且實際指向 `.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`。
   - `git -C "$(readlink /proc/<MainPID>/cwd)" rev-parse HEAD` 等於 `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 且工作樹乾淨。
   - 核對 `/proc/<MainPID>/environ` 中 `PYTHONPATH`、`LONGHAO_ADMIN_ROOT`、`LONGHAO_MODULE_MANIFEST`、`LONGHAO_EVENT_REGISTRY` 均位於該持久化目錄，且以 `PREVIEW_MANIFEST.json` 交叉比對 `module-manifest.json` 與 `events/registry.json` SHA-256。
3. **即時 HTTP 與資產雜湊核對**：執行 §6.4 腳本確認 `GET /admin` (`307` → `/admin/`)、`GET /admin/` (`200`)、`GET /admin/index.html` (`200`)、HTML 實際引用的 JS/CSS 全部 `200` 且 SHA-256 與 `dist` 及 `PREVIEW_MANIFEST.json` 一致；確認 `/health/live` 與 `/health/ready` (`200`, `development`/`synthetic`, `14/14`, `82` events)。
4. **合成 API 與負向授權核對**：核對 `service-agent` 的 `/api/v1/work-items`、`/api/v1/service-cases`、`/api/v1/service-schedule?limit=25&view=unscheduled`；`cms-operator` 的 `/api/v1/customers?limit=50` 與 `/api/v1/customers/<id>/360`；`analyst` 的 `/api/v1/research-candidates?limit=50` 與 `/api/v1/decision-cases`；`delivery-operator` 的 `/api/v1/deliveries`；`sales` 的 `/api/v1/crm/worklists`；`finance-operator` 的 `/api/v1/finance/reconciliation-items`；以及負向授權 `sales` 讀 `/internal/platform/modules` → `403`。
5. **真實瀏覽器驗證收據核對**：確認已附至少 3 個更正後實際 UX5 畫面（`S00.2`、`S05.1`、`S14.1`）在真實瀏覽器之操作步驟、路徑、資源 200、API 狀態與 `0` 阻斷錯誤紀錄。
6. **範圍檢查**：核對 PR `#751` 僅變更 `evidence/ux5-dev-preview.md`，未改 `UX5-UAT` 或其他產品檔案，且未誇稱完整 UAT 通過。

## 8. 運行環境 Blocker 與解鎖條件（`2026-12-30T16:26Z`）

依 `AI_COLLABORATION_GUIDE.md` §0.7 與本次 dispatch VM 限制，本卡目前於下列兩項具體條件**正式 blocked**（禁止在受限 VM 硬啟停服務或假稱驗證通過）：

1. **Blocker A — VM 預覽服務操作禁令（阻斷 Finding #1、#2 實機修復與重連驗版）**
   - 本次 dispatch 規則明確規定：「*must not start product development servers, preview/browser test servers, or Docker Compose infrastructure here*」，審查輪亦禁止啟停服務或演練恢復。
   - 因此目前無法停止現有指向 `(deleted)` 目錄的 PID `2721536`、無法部署 `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 至 `.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`、無法執行 §6.3–6.4 切換／停止／恢復演練，亦無法提供 worker 退出後可瀏覽的 `127.0.0.1:8180/admin/`。
2. **Blocker B — 無本地真實瀏覽器且 hosted CI 無法直連本機回環埠（阻斷 Finding #3）**
   - 本 Linux VM 未安裝 Chrome／Chromium／Edge，且禁止執行 `playwright test`／`pnpm exec playwright`。
   - GitHub Actions hosted runners（`.github/workflows/ci.yml` 的 `ux5-uat`、`ux5-browser-evidence`）僅能測 runner 內臨時服務，無法連線驗證本機 `127.0.0.1:8180`，且其預設矩陣未涵蓋 `S05.1`（`decision-inbox`）與 `S14.1`（`service-schedule`）。

### 具體解鎖路徑（供 Supervisor／有權環境執行）

1. **持久化部署切換**：由有權限在主機啟停開發預覽服務之部署流程（不受 worker VM 禁令限制），依 §6.3 將 `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 部署至 `.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`，通過 pre-switch gates 後切換既有 `longhao-ux5-dev-preview.service`（`127.0.0.1:8180`，不動 `5173`/`8080`），並跑完 §6.4 驗證退出碼 `0` 與停止／恢復演練。
2. **真實瀏覽器實測**：由授權 Chrome／Edge 瀏覽器環境（例如透過 `ssh -N -L 8180:127.0.0.1:8180 <user>@hsinping-system-dev` 或授權瀏覽器主機）依 §4.2 實測至少 `S00.2`（`UI-02` 客戶 360）、`S05.1`（點入 `#/research/candidates/decision-inbox`）、`S14.1`（點「履約日程」觸發 `/api/v1/service-schedule`），保存可重現操作、資源 HTTP 碼、合成 API 結果與 Console/error 記錄至本檔。
3. **獨立重連驗版與交審**：由 `Antigravity2` 更新本檔收據並以 `handoff` 鎖定新候選，交 `Codex` 於部署指令退出後依 §7 獨立重連驗版核可。

## 9. 本輪靜態與文件檢查紀錄（`2026-12-30T16:26Z`）

- 檢查命令與結果見本次 checkpoint commit／回覆：`git diff --check`、`python3 -B scripts/validate_docs.py`、單檔 `evidence/ux5-dev-preview.md` 公開庫規則檢查（整庫 `scripts/check_public_repository.py` 會被 dispatch 預建之未追蹤絕對 symlink `apps/admin/node_modules` 阻擋，未將該 symlink 納入 stage 或 commit）。
- 遠端分支核對：`git ls-remote origin refs/heads/dev` = `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`；`origin/antigravity2/dev-fix-db0ec92c33c82a0f` 基準 = `be80cb2843e2ccbe2d7032539c941d18c0466517`。
- **明確未執行項目**：`longhao-ux5-dev-preview.service` 啟停／重部署／恢復演練、真實瀏覽器載入與導覽、`handoff`（因 §8 兩項 blocker 尚未解除）。
