# UX5 持續開發預覽部署與驗證證據

> **任務邊界聲明**：本文件僅記錄 `DEV-FIX-DB0EC92C33C82A0F`（同版本管理介面與 API 的持續回環開發預覽）之部署、實測與恢復證據。本預覽僅使用 `development` 模式、合成身分與 fake/synthetic providers，**不代表** `UX5-UAT` 之正式驗收、7 條 E2E、89 條子流程、60 個畫面、完整 CI 或真實外部整合通過。

## 1. 任務識別、母卡接回與重查確認

| 欄位 | 內容 |
| --- | --- |
| Task ID | `DEV-FIX-DB0EC92C33C82A0F` |
| 標題 | UX5-DEV-PREVIEW：部署同版本管理介面與 API 並提供持續可瀏覽入口 |
| Owner / Reviewer | `Antigravity2` / `Codex` |
| 分支 / 工作樹 | `antigravity2/dev-fix-db0ec92c33c82a0f` / `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f` |
| 原卡 / 保留義務 | `UX5-UAT`（保留 `operational_acceptance_sha`、`ux_v5_acceptance_report`、7 條 E2E、89 條子流程、60 畫面與負向防重驗收；本卡不改原卡或其候選） |
| 寫入範圍 | 僅 `evidence/ux5-dev-preview.md`（未修改任何產品程式碼、單元檔、登入設定或憑證） |
| 預覽入口（含尾斜線） | `http://127.0.0.1:8180/admin/`（`GET /admin` 會 `307` 轉向 `http://127.0.0.1:8180/admin/`） |

### 重查無同件與前次交付核對

- **正式看板與執行中服務重查**：執行 `ai-status.sh list`、`ss -tlnp`、`systemctl --user list-units` 與程序檢查後，確認看板與主機上皆**無**既有 `UX5-DEV-PREVIEW` 或 `127.0.0.1:8180` 預覽服務；因此建立本單一預覽服務，未啟動第二套。
- **既有開發交付重查**（皆已合併至 `DEPLOY_SHA` `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 之前，僅採其已交付範圍，不推定完整 CI 或 UAT 通過）：
  - `UX5-UAT-DEV-25`（PR `#672`，`status=done`，`merge_sha=04403c090d633c0a865cdd1f23fa7d3928461351`）
  - `UX5-UAT-DEV-26`（PR `#730`，`status=done`，`merge_sha=287bdc8b1a5fb90ffef316f8f27e7a5f00068a04`）
  - `UX5-UAT-DEV-27`（PR `#735`，`status=done`，`merge_sha=b989815019f4606d9bb993c9b1b41913a5886f5d`）
- **既有未動服務隔離確認**：本機原有 `127.0.0.1:5173`（Vite，PID `4698`）與 `127.0.0.1:8080`（`longhao-api`，PID `4672`）運行自舊版 `/home/hsinping_hung_cctech_support_com/workspace/longhao-run`（SHA `0e8dfbc693293ac03f42722b1c1437d39ad794b1`），因 `apps/admin/vite.config.ts` 代理指向舊 `8080`，本次完全未停止或修改上述服務與目錄。

## 2. 固定部署版本與建置證據

- **部署版本（`DEPLOY_SHA`）**：`8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`（`git fetch origin` 後核對 `HEAD == origin/dev`，未納入任何其他卡未合併候選）。
  - 注意：`CANDIDATE_SHA` 為後續僅新增本檔案 `evidence/ux5-dev-preview.md` 的 commit，其父提交即為 `DEPLOY_SHA` `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`。
- **隔離目錄**：`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f`
- **Python 執行環境**：`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python3`，顯式設定 `PYTHONPATH=<隔離目錄>/apps/api/src`，確認實際載入來源如下（避免 `.venv` 可編輯安裝指回較舊的 canonical checkout `375492c616420008ce27aa196dc0088b0449ccaf`）：
  - `longhao_platform`: `<隔離目錄>/apps/api/src/longhao_platform/__init__.py`
  - `ROOT`: `<隔離目錄>`
  - `modules`: `['<隔離目錄>/apps/api/src/modules']`
- **前端建置（`npm run build --prefix apps/admin`）**：exit `0`，`tsc -b && vite build`（Vite `v8.3.8`，`294 modules transformed`，`4.21s`）：

| 建置產物 | 大小 | SHA-256 |
| --- | ---: | --- |
| `apps/admin/dist/index.html` | 481 B | `687253f41645ac4f9f853bc687fc284921fd2696c685b2fcbbc07f900ef3e051` |
| `apps/admin/dist/assets/index-DD5yjbf8.css` | 49,908 B | `f8211d861c99efac84721145019fea96e1cabdfbd138cd0c9e4841f4981564b2` |
| `apps/admin/dist/assets/index-uFNxmsBV.js` | 1,698,668 B | `124ad0c5f03f54420f9edba54214f874a46fc55c82fdec355be05182b80db92e` |
| `apps/admin/dist/assets/index-uFNxmsBV.js.map` | 5,197,714 B | `ce2d0113ca911e7f927667185341a4d3cf3f50432688e07405417fec699eea02` |

- Vite 提示主 JS chunk 大於 500 kB（非錯誤，不阻斷建置與載入）。
- **API 就緒檢查（`longhao_platform.main --check`）**：exit `0`；`status="ready"`、`environment="development"`、`provider_mode="synthetic"`、`module_count=14`、`loaded_modules=14`、`missing_module_count=0`、`broken_module_count=0`、`event_contracts=82`、`release_gate_passed=true`。

## 3. 服務識別、啟動方式與存活證據

採用同一個 FastAPI 程序（`PlatformConfig.admin_root`）同時提供建置後 `/admin/` 靜態資產與 `/api/v1/*`、`/health/*`、`/internal/platform/*`，並以 `systemd-run --user` 建立獨立暫態 user unit 保活（因 worker service 為 `KillMode=control-group`，若用 `nohup`/`setsid` 會在 worker 退出時遭結束）。

| 項目 | 實際值 |
| --- | --- |
| Systemd user unit | `longhao-ux5-dev-preview.service`（transient unit，未寫入/修改任何 unit 檔） |
| Invocation ID | `19cbc9ca9ce6413d97423f692074b1e9` |
| 狀態 / 重啟次數 | `ActiveState=active`、`SubState=running`、`NRestarts=0`、`Restart=on-failure` |
| MainPID | `2721536` |
| 啟動時間 | `Wed 2026-12-30 23:58:16 CST` |
| ControlGroup | `/user.slice/user-805130956.slice/user@805130956.service/app.slice/longhao-ux5-dev-preview.service` |
| 監聽位址與埠 | `127.0.0.1:8180`（僅回環，未對外開放） |
| 入口 URL | `http://127.0.0.1:8180/admin/` |
| SSH 轉送指令 | `ssh -N -L 8180:127.0.0.1:8180 <user>@hsinping-system-dev`（本機再瀏覽 `http://127.0.0.1:8180/admin/`） |
| Log 檔案（未進 Git） | `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f/ux5-dev-preview.log` |
| 顯式環境變數 | `LONGHAO_ENV=development`、`LONGHAO_SYNTHETIC_PROVIDERS=true`、`LONGHAO_BIND_HOST=127.0.0.1`、`LONGHAO_PORT=8180`、`LONGHAO_ADMIN_ROOT=<隔離目錄>/apps/admin/dist`、`LONGHAO_MODULE_MANIFEST=<隔離目錄>/project/module-manifest.json`、`LONGHAO_EVENT_REGISTRY=<隔離目錄>/events/registry.json`、`PYTHONPATH=<隔離目錄>/apps/api/src`、`PYTHONUNBUFFERED=1` |

### `--seed demo` 實際摘要（擷取自 `ux5-dev-preview.log`）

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

### 服務啟動前後埠隔離證據（`ss -tlnp`）

- `127.0.0.1:5173`：`node` PID `4698`（未變動）
- `127.0.0.1:8080`：`longhao-api` PID `4672`（未變動）
- `127.0.0.1:8180`：`python3` PID `2721536`（本卡新增）

## 4. 靜態資源、UX5 畫面與合成 API 實測

### 4.1 入口與靜態資源檢查（對 `http://127.0.0.1:8180` 實發請求）

| 路徑 | HTTP 狀態 | Content-Type / 備註 | SHA-256 與 `dist` 一致 |
| --- | ---: | --- | --- |
| `GET /health/live` | `200` | `{"status":"alive"}` | 不適用 |
| `GET /health/ready` | `200` | `development` / `synthetic` / `14/14` / `82` event contracts | 不適用 |
| `GET /admin` | `307` | `Location: http://127.0.0.1:8180/admin/` | 不適用 |
| `GET /admin/` | `200` | `text/html; charset=utf-8`；`<title>龍好智慧投顧營運平台</title>`；`Cache-Control: no-store` | `MATCH`（`687253f4...e051`） |
| `GET /admin/assets/index-uFNxmsBV.js` | `200` | `text/javascript; charset=utf-8`（1,698,668 B） | `MATCH`（`124ad0c5...b92e`） |
| `GET /admin/assets/index-DD5yjbf8.css` | `200` | `text/css; charset=utf-8`（49,908 B） | `MATCH`（`f8211d86...64b2`） |
| `GET /admin/assets/index-uFNxmsBV.js.map` | `200` | `application/octet-stream`（5,197,714 B） | 產物存在且可讀 |
| `GET /internal/platform/dev-identities` | `200` | `tenant_id=3e624789-e990-5c6b-bf39-82de2afce2c8`，共 `64` 個合成身分 | 不適用 |

### 4.2 UX5 畫面載入、導覽與對應 API（Node + `jsdom` 實載建置後 bundle 直連 `127.0.0.1:8180`）

> 說明：本 Linux VM **未安裝** Chrome / Chromium / Edge 瀏覽器（已確認 `/usr`、`/opt`、`/snap`、`~/.cache` 無可執行檔），因此無法在本地宣稱真實瀏覽器視覺截圖或版面驗收。下列實測係透過 Node + `jsdom` 實際執行建置後 `/admin/assets/index-uFNxmsBV.js` 並直連活體 `http://127.0.0.1:8180` 驗證 DOM、導覽與真實 API 請求。全數 10 個有效路由**無任何 `pageerror` 或 `console.error`**（`ANY_PAGE_OR_CONSOLE_ERRORS: False`）。

| 畫面 / 編號 | URL 路徑與合成身分 | 標題與狀態列 | 側欄工作區（無 `尚待掛載`） | 實際觸發 API（HTTP 狀態） | 顯示結果摘要 |
| --- | --- | --- | --- | --- | --- |
| `S00.1` 我的工作（管理員） | `/admin/?as=platform-admin#/work` | `S00.1・角色工作清單・跨模組 :: 我的工作`；`14/14 模組已載入` | 我的工作、法遵與 AML、人員與權限、內部稽核、系統與資安、經營分析（6） | `GET /internal/platform/dev-identities` (`200`)、`GET /health/ready` (`200`)、`GET /api/v1/work-items` (`200`) | 正確呈現空工作清單態（`0 項工作・無待辦`） |
| `S00.1` 我的工作（客服） | `/admin/?as=service-agent#/work` | `S00.1・角色工作清單・跨模組 :: 我的工作`；`14/14 模組已載入` | 我的工作、客戶與申辦、發布與交付、服務與客服、經營分析（5） | `GET /internal/platform/dev-identities` (`200`)、`GET /health/ready` (`200`)、`GET /api/v1/work-items` (`200`) | 載入 `2` 筆服務案件工作項（`帳單與服務期間`，狀態 `處理中`） |
| `S00.2` / `UI-01` 客戶搜尋 | `/admin/?as=cms-operator#/customers` | `UI-01・M01 :: 客戶搜尋與總覽`；`14/14 模組已載入` | 我的工作、客戶與申辦（2） | `GET /api/v1/customers?limit=50` (`200`) | 列出 `合成客戶甲`（active）、`合成客戶乙`（applicant）遮罩資料 |
| `S00.2` / `UI-02` 客戶 360 | `/admin/?as=cms-operator#/customers/62231204-a08b-40fb-a281-98d395e00864` | `UI-02・M01 :: Customer 360`；`14/14 模組已載入` | 我的工作、客戶與申辦（2） | `GET /api/v1/customers/62231204-.../360` (`200`) | 顯示 `合成客戶甲` 版本 `8`、契約與權益區塊及角色提示 |
| `S02.1` / `UX4-02` 模型目錄 | `/admin/?as=product-operator#/catalog` | `UX4-02・M05 :: 模型 Portfolio Catalog`；`14/14 模組已載入` | 我的工作、投資組合與訂閱（2） | `GET /api/v1/catalog/portfolios` (`200`) | 正常載入空狀態提示：`尚未收到可核對的 Pantheon 模型 Portfolio 快照`（`--seed demo` 未播種型錄快照） |
| `S05.1` / `UI-11` 研究候選佇列 | `/admin/?as=analyst#/research/candidates` | `UI-11・M05 :: 研究候選佇列`；`14/14 模組已載入` | 我的工作、研究與決策、服務與客服（3） | `GET /api/v1/research-candidates?limit=50` (`200`) | 載入 `1` 筆候選 `artifact-2330b623c6c7-b738-4134-b035-d6c9a5760a40`（`Persona 自主`／`通過（待覆核，非正式對客）`） |
| `S08.1` / `UI-18` 通路交付 | `/admin/?as=delivery-operator#/deliveries` | `UI-18・M09 :: 通路交付`；`14/14 模組已載入` | 我的工作、發布與交付、經營分析（3） | `GET /api/v1/deliveries?limit=50` (`200`) | 載入 `1` 筆交付（`publication_id=0f3539f6-ce35-4aa0-aa71-ec583456b583`，受理 `1`） |
| `S11.1` / `UI-19` CRM 工作清單 | `/admin/?as=sales#/crm/worklists` | `UI-19・M10 :: CRM 工作清單`；`14/14 模組已載入` | 我的工作、客戶與申辦、業務機會與績效（3） | `GET /api/v1/crm/sources/S01` (`200`)、`GET /api/v1/crm/worklists?limit=50` (`200`) | 顯示 `S01`–`S07` 來源分頁、`v1` 生效規則；API 總共回傳 `4` 筆工作項（`S01` 目前分派給 `sales` 為 `0` 筆） |
| `S14.1` / `UI-26` 客服案件 | `/admin/?as=service-agent#/support` | `UI-26・M13 :: 客服案件`；`14/14 模組已載入` | 我的工作、客戶與申辦、發布與交付、服務與客服、經營分析（5） | `GET /api/v1/service-cases?limit=25&queue=support` (`200`) | 載入 `2` 筆客服案件，含受理新案件表單與統一案件佇列 |
| `S15.1` / `UI-28` 財務對帳 | `/admin/?as=finance-operator#/finance/reconciliation` | `UI-28・M14 :: 財務對帳`；`14/14 模組已載入` | 我的工作、財會與獎金、經營分析（3） | `GET /api/v1/finance/reconciliation-items?limit=30&state=open` (`200`) | 載入 `1` 筆未配對對帳差異（應收 `0 TWD`／實收 `1200 TWD`／差額 `1200 TWD`） |

### 4.3 直接 API 與負向授權驗證

- `GET /api/v1/decision-cases`（`as=analyst`）：HTTP `200`，`items=2`（`pending=2`）。
- `GET /api/v1/finance/refunds/3300b4d3-8d3a-43b6-b408-f88ff285decc`（`as=finance-operator`）：HTTP `200`。
- `GET /api/v1/service-cases/cccfcec7-8a5b-4134-8199-56c7d575fd85`（`as=service-agent`）：HTTP `200`，`version=3`。
- `GET /api/v1/aml/cases`（`as=aml-officer`）：HTTP `200`，`items=0`（`--seed demo` 未播種 AML 案件）。
- `GET /internal/platform/modules`（`as=platform-admin`）：HTTP `200`；`GET /internal/platform/outbox`（`as=platform-admin`）：HTTP `200`（`items=0`）；`GET /internal/platform/world`（`as=platform-admin`）：HTTP `200`。
- 負向授權：`GET /internal/platform/modules`（`as=sales`）：HTTP `403`（`problem+json` 拒絕）。

### 4.4 實測發現的缺口與如實記錄

- **真實瀏覽器未執行**：本 VM 未安裝 Chromium/Chrome/Edge；畫面與版面像素驗收須由請求人經 SSH 轉送或 Windows 環境核對。
- **`--seed demo` 未涵蓋所有模組空資料**：`catalog/portfolios`、`aml/cases` 與 `platform-admin` 的 `work-items` 為合法 `200` 空清單，UI 正確顯示空狀態，非錯誤。
- **既有舊 `8080`/`5173` 仍存在**：`longhao-run`（SHA `0e8dfbc6...`）之 `vite.config.ts` 代理舊 `8080`，本次未使用該組埠，改由 `127.0.0.1:8180` 同程序提供 `/admin/` 與 API。
- **暫存路由筆記**：`decision-inbox` 實際前端路由為 `/research/candidates/decision-inbox`（見 `apps/admin/src/features/decision/view.ts` `INBOX_PATH`），直接造訪不存在的 `#/decision/inbox` 會正確顯示 `ROUTE-NOT-FOUND`。
- **尚未對外部真實服務整合**：全數為 synthetic providers 與記憶體內狀態，重啟 `longhao-ux5-dev-preview.service` 會重新執行 `--seed demo` 並重置合成資料。

## 5. §0.7 驗收對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 固定最新 `origin/dev` 完整 SHA 並以同版本建置 UI 與啟動 API | `apps/api/src/longhao_platform/main.py`、`contracts.py`（`PlatformConfig.admin_root`）、`http.py`；未改產品碼，僅新增本證據檔 | 舊預覽 `longhao-run` 停留在 `0e8dfbc6...` 且 `vite.config.ts` 代理舊 `8080` → 新建 `127.0.0.1:8180` 同程序提供 `8bba80d0...` 建置後 `/admin/` 與 API | `npm run build --prefix apps/admin` (exit `0`)、`longhao_platform.main --check` (exit `0`, 14/14, 82 events)；SHA `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` | 無 |
| 在未占用回環埠提供可瀏覽 `/admin/` 且合成資料經正常 API 讀取 | `127.0.0.1:8180`、`longhao-ux5-dev-preview.service`、`--seed demo` | `8180` 原本空閒 → 啟動後 `/admin/` HTTP `200`、資產 SHA-256 `MATCH`、合成 API 正常 `200`（RBAC `403` 生效） | `curl` 驗證 `/health/live`、`/health/ready`、`/admin` (`307`)、`/admin/` (`200`)、JS/CSS (`200`, SHA-256 `MATCH`)、API 探測（exit `0`） | 外部網路不可直連，須經 SSH 轉送 |
| 實測具體 UX5 畫面載入及導覽，無阻斷錯誤 | `apps/admin/dist/assets/index-uFNxmsBV.js`、`apps/admin/src/shell/workbench.tsx` | 實測 10 個有效路由（`S00.1`、`S00.2/UI-01`、`UI-02`、`S02.1/UX4-02`、`S05.1/UI-11`、`S08.1/UI-18`、`S11.1/UI-19`、`S14.1/UI-26`、`S15.1/UI-28`）全部 `0` `pageerror` / `0` `console.error` | Node + `jsdom` 直連 `http://127.0.0.1:8180` 實測記錄於 §4.2（exit `0`） | 本 VM 無 Chrome/Chromium/Edge，未做真實瀏覽器視覺截圖與版面驗收 |
| 執行者結束啟動命令後仍存活，交獨立審查者重連核對 | `systemd-run --user --unit=longhao-ux5-dev-preview`（獨立 cgroup，脫離 worker `KillMode=control-group`） | 啟動命令返回後 `ActiveState=active`、`SubState=running`、`MainPID=2721536`、`NRestarts=0` | `systemctl --user show longhao-ux5-dev-preview.service`、`ss -tlnp`（exit `0`）；待 `Codex` 獨立重連核實 | 獨審者重連驗證尚待 `Codex` 完成 |
| 交付完整 SHA、網址、埠、隔離目錄、存活證據及停止/恢復方式 | `evidence/ux5-dev-preview.md` | 完整記錄於 §2、§3、§6 | `scripts/validate_docs.py` 與 `scripts/check_public_repository.py`（見 PR/提交檢查） | 若隔離工作樹日後隨合併清理，須依 §6「潔淨重建恢復」重啟 |

## 6. 僅針對本預覽的停止、檢查與恢復方式

以下指令**僅操作 `longhao-ux5-dev-preview.service`（`127.0.0.1:8180`）**，絕不影響 `5173`、`8080` 或其他服務。

### 狀態與存活檢查

```bash
systemctl --user show longhao-ux5-dev-preview.service -p Id -p ActiveState -p SubState -p MainPID -p NRestarts -p ControlGroup -p WorkingDirectory
ss -tlnp | grep -E ':(5173|8080|8180)\b'
curl -fsS http://127.0.0.1:8180/health/live
curl -fsS http://127.0.0.1:8180/health/ready | jq -c '{status,environment,provider_mode,loaded_modules,event_contracts}'
curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8180/admin/
```

### 僅停止本預覽

```bash
systemctl --user stop longhao-ux5-dev-preview.service
```

（若 `failed` 狀態需清紀錄，再補 `systemctl --user reset-failed longhao-ux5-dev-preview.service`。）

### 原地重啟（隔離工作樹仍存在時）

```bash
WORKTREE=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f
VENV_PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python3
DEPLOY_SHA=8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32

systemctl --user stop longhao-ux5-dev-preview.service 2>/dev/null || true
systemctl --user reset-failed longhao-ux5-dev-preview.service 2>/dev/null || true
systemd-run --user \
  --unit=longhao-ux5-dev-preview \
  --description="Longhao UX5 dev preview (127.0.0.1:8180, SHA ${DEPLOY_SHA})" \
  --working-directory="$WORKTREE" \
  --property=Restart=on-failure \
  --property=RestartSec=3 \
  --property="StandardOutput=append:${WORKTREE}/ux5-dev-preview.log" \
  --property="StandardError=append:${WORKTREE}/ux5-dev-preview.log" \
  --setenv=PYTHONPATH="${WORKTREE}/apps/api/src" \
  --setenv=LONGHAO_ENV=development \
  --setenv=LONGHAO_SYNTHETIC_PROVIDERS=true \
  --setenv=LONGHAO_BIND_HOST=127.0.0.1 \
  --setenv=LONGHAO_PORT=8180 \
  --setenv=LONGHAO_ADMIN_ROOT="${WORKTREE}/apps/admin/dist" \
  --setenv=LONGHAO_MODULE_MANIFEST="${WORKTREE}/project/module-manifest.json" \
  --setenv=LONGHAO_EVENT_REGISTRY="${WORKTREE}/events/registry.json" \
  --setenv=PYTHONUNBUFFERED=1 \
  "$VENV_PY" -m longhao_platform.main --port 8180 --seed demo
```

### 潔淨重建恢復（若自動工作樹在合併後被清理）

```bash
REPO=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform
PREVIEW_DIR="$REPO/.artifacts/previews/ux5-8bba80d0"
DEPLOY_SHA=8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
VENV_PY="$REPO/.venv/bin/python3"

git -C "$REPO" worktree add --detach "$PREVIEW_DIR" "$DEPLOY_SHA"
ln -sfn "$REPO/apps/admin/node_modules" "$PREVIEW_DIR/apps/admin/node_modules"
npm run build --prefix "$PREVIEW_DIR/apps/admin"
# 再以上述 systemd-run 指令，將 WORKTREE 改為 "$PREVIEW_DIR" 啟動。
```

## 7. 獨立審查者（`Codex`）重連核對清單

1. 確認 `longhao-ux5-dev-preview.service` 仍為 `active (running)`、監聽 `127.0.0.1:8180`、且 `5173`/`8080` 未被異動。
2. 確認 `/proc/<MainPID>/environ`（或 `systemctl --user show longhao-ux5-dev-preview.service -p Environment -p WorkingDirectory -p Description`）指向 `DEPLOY_SHA` `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`、隔離目錄、`LONGHAO_ENV=development`、`LONGHAO_SYNTHETIC_PROVIDERS=true`、`LONGHAO_BIND_HOST=127.0.0.1`。
3. 重新連線 `GET /health/live`、`GET /health/ready`、`GET /admin/`、`GET /admin/assets/index-uFNxmsBV.js`、`GET /admin/assets/index-DD5yjbf8.css`，核對 HTTP `200` 與 SHA-256。
4. 重新連線驗證合成 API（例如 `service-agent` 的 `/api/v1/work-items` 與 `/api/v1/service-cases`、`cms-operator` 的 `/api/v1/customers`、`analyst` 的 `/api/v1/research-candidates` 與 `/api/v1/decision-cases`、`delivery-operator` 的 `/api/v1/deliveries`、`sales` 的 `/api/v1/crm/worklists`、`finance-operator` 的 `/api/v1/finance/reconciliation-items`）及負向授權 `403`。
5. 核對 `evidence/ux5-dev-preview.md` 未誇稱完整 UAT / 瀏覽器截圖，且僅變更此單一檔案。
