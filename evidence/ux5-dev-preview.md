# UX5 持續開發預覽部署與驗證證據

> **任務邊界聲明**：本文件僅記錄 `DEV-FIX-DB0EC92C33C82A0F`（同版本管理介面與 API 的持續回環開發預覽）之第一輪失敗保存、`a5737db3` 缺陷修正、**離線發布包建置與實跑收據**、分離後之離線／受限操作程序與仍保留之外部／運行環境驗收缺口。本預覽僅使用 `development` 模式、合成身分與 fake/synthetic providers，**不代表** `UX5-UAT` 之正式驗收、7 條 E2E、89 條子流程、60 個畫面、完整 CI 或真實外部整合通過。
>
> **當前狀態（2026-12-30 16:37 UTC / 2026-12-31 00:37 CST）**：**已完成同版離線發布包建置、摘要清單、Python 來源／`contracts.ROOT` 定位、無監聽埠 `--check` 與正常維護週期後複核；但預覽服務尚未恢復、不得宣稱已可瀏覽或結案。** 第一輪候選 `be80cb2843e2ccbe2d7032539c941d18c0466517`（PR `#751`）已遭 `Codex` 退修，checkpoint `a5737db32683b602b243a9e8762284d57966f83c` 之舊 §6.3/§6.4 缺陷已於本輪移除修正。目前 `127.0.0.1:8180/admin/` 仍為 `500` 故障狀態，真實瀏覽器驗證與服務重部署／重連／停止恢復演練仍保留待有權管道執行（見 §8）。

## 1. 任務識別、母卡接回與重查確認

| 欄位 | 內容 |
| --- | --- |
| Task ID | `DEV-FIX-DB0EC92C33C82A0F` |
| 標題 | UX5-DEV-PREVIEW：部署同版本管理介面與 API 並提供持續可瀏覽入口 |
| Owner / Reviewer | `Antigravity2` / `Codex` |
| 分支 / 工作樹 | `antigravity2/dev-fix-db0ec92c33c82a0f` / `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f`（注意：此 auto 工作樹會隨 worker 結束被回收，不可作為常駐服務目錄） |
| 離線發布包絕對路徑（本輪已建立，非 Git worktree、無 `.git`） | `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` |
| 發布包來源清單（`RELEASE_MANIFEST.json`） | `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32/RELEASE_MANIFEST.json`（`173,590 B`，SHA-256 `b04e4b936cd2395cd03defaa26780028448587b61f3c66dfd9cf7fbb5df6fd04`） |
| 原卡 / 保留義務 | `UX5-UAT`（保留 `operational_acceptance_sha`、`ux_v5_acceptance_report`、7 條 E2E、89 條子流程、60 畫面與負向防重驗收；本卡不改原卡或其候選） |
| 寫入範圍 | 僅 `evidence/ux5-dev-preview.md`（未修改任何產品程式碼、workflow、單元檔、派工器／清理設定、登入設定或憑證） |
| 預覽入口（含尾斜線） | `http://127.0.0.1:8180/admin/`（`GET /admin` 會 `307` 轉向 `http://127.0.0.1:8180/admin/`；**目前 `/admin/` 仍為 `500` 故障狀態**，本輪未啟停服務，見 §3.1 與 §4.1） |
| 相關 PR | `https://github.com/ajoe734/longhao-advisory-ops-platform/pull/751` |

### 重查無同件與前次交付核對

- **正式看板與執行中服務重查**：第一輪執行 `ai-status.sh list`、`ss -tlnp`、`systemctl --user list-units` 與程序檢查後，確認看板與主機上皆**無**既有 `UX5-DEV-PREVIEW` 或 `127.0.0.1:8180` 預覽服務；因此建立本單一預覽服務（`longhao-ux5-dev-preview.service`），未啟動第二套。本輪修正亦沿用同件與原 PR `#751`，未另起第二套。
- **既有開發交付重查**（皆已合併至 `DEPLOY_SHA` `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 之前，僅採其已交付範圍，不推定完整 CI 或 UAT 通過）：
  - `UX5-UAT-DEV-25`（PR `#672`，`status=done`，`merge_sha=04403c090d633c0a865cdd1f23fa7d3928461351`）
  - `UX5-UAT-DEV-26`（PR `#730`，`status=done`，`merge_sha=287bdc8b1a5fb90ffef316f8f27e7a5f00068a04`）
  - `UX5-UAT-DEV-27`（PR `#735`，`status=done`，`merge_sha=b989815019f4606d9bb993c9b1b41913a5886f5d`）
- **既有未動服務隔離確認（`2026-12-30T16:37:01Z` `ss -tlnp`）**：
  - `127.0.0.1:5173`：Vite `node`（PID `4698`），運行自舊版 `/home/hsinping_hung_cctech_support_com/workspace/longhao-run`（SHA `0e8dfbc693293ac03f42722b1c1437d39ad794b1`），未異動。
  - `127.0.0.1:8080`：`longhao-api`（PID `4672`），同上舊版目錄，未異動。
  - `127.0.0.1:8180`：`python3`（PID `2721536`），本卡第一輪暫態程序，本輪依禁令未啟停、未異動。

### 正式獲准部署管道查證（結論：未取得）

本輪唯讀查證下列路徑與主機設定後，確認**目前沒有針對本 VM `127.0.0.1:8180` 管理預覽服務的正式獲准部署管道**，故本輪依禁令不自行啟動或重啟服務：

- `.github/workflows/`：僅為 GitHub Actions hosted runners 工作流程（無法連線本 VM 回環位址 `127.0.0.1:8180`），無部署或預覽服務流程。
- `tools/development-orchestrator/systemd/`：僅管理 supervisor、dashboard、health、claude-keepalive、canonical-root-watch 等開發編排服務，無管理介面預覽單元。
- `systemctl --user list-timers --all`：僅有 `dev-supervisor.timer`、`longhao-native-rollout.timer`、`launchpadlib-cache-clean.timer`，無產品預覽部署計時器或服務定義。
- `docs/15-deployment-runbooks.md` 與 `docs/20-release-handoff.md`：明載正式 provider／IaC 帳戶尚未指定；`infra/compose.dev.yaml` 僅供本平台資料庫測試。

## 2. 固定部署版本、離線發布包收據與歷史紀錄

### 2.1 版本鏈與 `a5737db3` 缺陷追溯

- **部署目標版本（`DEPLOY_SHA`）**：`8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`（`2026-12-30` 本輪 `git fetch origin dev` 與 `git ls-remote origin refs/heads/dev` 均再次核實為此完整 SHA，未納入任何其他卡未合併候選）。
- **第一輪候選版本（已退修）**：`be80cb2843e2ccbe2d7032539c941d18c0466517`（PR `#751`，父提交為 `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`；`Codex` 於 `2026-12-30T16:22:07Z` 執行第一輪獨審 `reopen` 退修）。
- **前次 checkpoint（`a5737db32683b602b243a9e8762284d57966f83c`）缺陷追溯與已移除項目**：
  1. **舊 §6.3 使用 `git worktree add`**：經核對現役 `.artifacts/releases/orchestrator-63f3b9f670fe11fbe9313ec035e9a399e8ed0bee/tools/development-orchestrator/control_plane/infra/worktree_maintenance.py`，`cleanup_inactive_worker_worktrees` 每 `60s`（`release_interval_seconds=60`）以 `respect_retention=False` 列舉 `git worktree list --porcelain` 中的**全部**已註冊 worktree；`_protected_worktree` 僅保護 canonical checkout、active worker roots、`.artifacts/releases/*` 與 `.orchestrator-session`。因此 `.artifacts/previews/` 下若以 `git worktree add` 建立，仍會被回收。本輪改以固定 SHA `git archive` 建立**不含 `.git`、未註冊為 worktree、非 auto 工作樹子目錄**的獨立發布包。
  2. **舊 §6.3 誤檢查 `longhao_platform.main.ROOT`**：經核對 `apps/api/src/longhao_platform/main.py` 與 `contracts.py:15`，`main` 模組無 `ROOT` 屬性，`ROOT = Path(__file__).resolve().parents[4]` 定義於 `longhao_platform.contracts`。且 `.venv` 含指向 canonical `apps/api/src` 的 editable path，因此必須顯式設定 `PYTHONPATH="$RELEASE_DIR/apps/api/src"` 並同時核對 `longhao_platform.__file__`、`longhao_platform.contracts.ROOT` 與實際 `modules.*` 匯入路徑。本輪已更正並實跑通過（見 §2.3）。
  3. **舊 §6.4 依賴發布目錄 `git HEAD` 驗版**：發布包改採 `git archive`（無 `.git`）後已改用 `RELEASE_MANIFEST.json` 逐檔 SHA-256 清單取代 `git HEAD`（與前次草擬但未產生之 `PREVIEW_MANIFEST.json` 一併取代統一）。
  4. **新增發現（M05 預設寫入 `ROOT/.local`）**：首次離線實跑 `longhao_platform.main --check` 時，因 `apps/api/src/modules/decision/synthetic.py:32` 預設 `DEFAULT_DECISION_DATABASE_PATH = ROOT / ".local" / "longhao" / "m05-decision-inbox.sqlite"`，確實在發布包內建立了 `.local/longhao/m05-decision-inbox.sqlite`（反向印證 `contracts.ROOT` 確為發布包路徑）。本輪已移除該 `.local/` 目錄，並確認該路徑可透過 `LONGHAO_DECISION_SQLITE_PATH` 導向外部可寫狀態目錄，再重跑乾淨離線 `--check` 通過（見 §2.3 與 §6.4）。

### 2.2 本輪離線發布包建置、摘要清單與 `git archive` 交叉核對（`2026-12-30T16:35Z–16:37Z`）

- **磁碟容量（建置前）**：`/dev/root` 掛載 `/`，總計 `193G`（`206,900,281,344 B`）、已用 `102G`（`109,113,348,096 B`）、可用 `92G`（`97,770,156,032 B`），使用率 `53%`。
- **發布包容量（建置後）**：`18,976,999 B`（`du -sh` 顯示 `21M`，遠低於可用空間）。
- **建立方式（不含 `.git`、不複製 canonical 工作區未提交檔案／秘密／個資、事前確認目標目錄不存在不覆寫）**：
  ```bash
  git -C /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform \
    archive --format=tar 8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32 -- \
    apps/api apps/admin workers project/module-manifest.json events api \
    | tar -x -C /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
  ```
- **前端建置命令、工具版本與退出碼**：
  - 建置命令：`npm run build --prefix /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32/apps/admin`（`tsc -b && vite build`，暫時掛接 canonical `apps/admin/node_modules` symlink 僅供建置，`trap` 確保建置結束即刻移除；結束後 `find "$RELEASE_DIR" -type l` 輸出為空，`0` 個 symlink，執行期不依賴任何 `node_modules`）。
  - 工具版本：`git 2.43.0`、`node v22.23.5`、`npm 10.9.9`、`tsc 7.0.2`、`vite 8.3.8`、`Python 3.12.3`（venv：`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python3`）。
  - 結果：`BUILD_RC=0`；`294 modules transformed`，`built in 2.78s`（Vite 提示主 JS chunk 大於 500 kB，非錯誤）。
- **發布包檔案權限說明**：受本 worker 環境 umask 影響，解包與產物為目前擁有者 `hsinping_hung_cctech_support_com` 專屬讀寫（如 `-rw-------`）；若後續由不同執行帳戶讀取，需另行授權調整權限。

#### 完整前端 `dist` 逐檔清單（共 `4` 檔，`6,946,741 B`，`dist_inventory_sha256`: `198e57e84c97332d256a0ddf3f193f21aca1f6a6b8199631ab78534103ceccab`）

| 相對路徑（`apps/admin/dist/`） | 大小（bytes） | SHA-256（產品 SHA `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`） |
| --- | ---: | --- |
| `apps/admin/dist/index.html` | 481 | `687253f41645ac4f9f853bc687fc284921fd2696c685b2fcbbc07f900ef3e051` |
| `apps/admin/dist/assets/index-DD5yjbf8.css` | 49,908 | `f8211d861c99efac84721145019fea96e1cabdfbd138cd0c9e4841f4981564b2` |
| `apps/admin/dist/assets/index-uFNxmsBV.js` | 1,698,668 | `124ad0c5f03f54420f9edba54214f874a46fc55c82fdec355be05182b80db92e` |
| `apps/admin/dist/assets/index-uFNxmsBV.js.map` | 5,197,684 | `3385d9d6d903a3e3e07d95de3ef605c465081bc4e3259a3b4445308175cc2211` |

> 註：與第一輪（§2.5）相比，`index.html`、`index-DD5yjbf8.css` 與 `index-uFNxmsBV.js` 之位元組數與 SHA-256 **完全一致**；`index-uFNxmsBV.js.map` 為 `5,197,684 B`（第一輪 auto 工作樹為 `5,197,714 B`，差異來自 sourcemap 內路徑長度不同）。

#### 來源子樹彙整摘要（共 `927` 檔，`11,856,668 B`，`source_inventory_sha256`: `0f176b6955cd98c4ce03b23561c5fcde05dc2e86b5da6d77d7d484fe971003b8`）

全部 `927` 個來源檔之逐檔相對路徑、大小與 SHA-256 皆完整保存於 `$RELEASE_DIR/RELEASE_MANIFEST.json` 的 `source_files` 陣列，且已與記憶體中重新執行 `git archive` 之輸出完成 **927/927 `(path, bytes, sha256)` 100% 精確比對（exit `0`）**，確認零未提交檔案、秘密或個資外溢。

| 子樹（不含 `apps/admin/dist` 與 `RELEASE_MANIFEST.json`） | 檔案數 | 總位元組數 | `inventory_sha256`（排序後 `path\tbytes\tsha256\n`） |
| --- | ---: | ---: | --- |
| `apps/api` | 345 | 5,553,963 | `c0f616221317f2890529594c76211ddc3b108bf8f2c5e3fa3a64c43a39651a54` |
| `apps/admin`（原始碼） | 345 | 3,415,243 | `441366628ecae0885e76664abc4703d66452e4b074d4097688e028693cd68af8` |
| `workers` | 62 | 463,160 | `11fade415178deccd02b3233f841cd02f6c8c856f693f5b81be5af542e6a9edb` |
| `project`（僅 `module-manifest.json`） | 1 | 9,361 | `54fc363d43aaf443269a343bde3205eb92e28d4abfa6337c4f3ffb2c11897a97` |
| `events` | 166 | 406,482 | `075a227c63b70d0825e0255c7cdd4e5abd672f533bf0f398c0e2b18db96983a3` |
| `api` | 8 | 2,008,459 | `42eabf1431763ff95295b13977ef71c6f7b0e03954d2641893255c32f8b02a27` |

#### 關鍵來源與契約檔逐檔摘要

| 相對路徑 | 大小（bytes） | SHA-256 |
| --- | ---: | --- |
| `api/openapi.yaml` | 1,410,563 | `f48a5a85d4eb9078717d24439df3e7355e628098e5130aeb11ba462c0b438916` |
| `apps/admin/index.html` | 371 | `c9c37577cc5fe304fbd5145a0b1a094cdb001ee5fabeac494a7db79c05200f9f` |
| `apps/admin/package.json` | 634 | `ae28db1b7c5e227d0d9ffbf7d0d2bbf0b3ff62b93991545267ef0e52fbd116e0` |
| `apps/admin/vite.config.ts` | 409 | `6cae3e64a184971450cdd5833c8e3fd94d192ff9b823f28d95710299f5f1edfe` |
| `apps/api/src/longhao_platform/app.py` | 11,682 | `aa22dcb36d53c64b37435bae0c8ff4471da8f3e9de967c14ca44f42db46b8afd` |
| `apps/api/src/longhao_platform/contracts.py` | 6,552 | `3b80d2953eed71105f395e57c5bc4895fb40b83d15b4a0ae4d4792cdc0fb94f9` |
| `apps/api/src/longhao_platform/http.py` | 11,857 | `1718dc1aa2653046b7bfdccfddbdaa18dceedcac41a46d8338981ed676cbdf94` |
| `apps/api/src/longhao_platform/main.py` | 2,837 | `c47151d6fe931b4eabc52488107fee4ebb38d4693099e3e76b2fc30f06bcf1ea` |
| `apps/api/src/longhao_platform/synthetic_seed.py` | 50,011 | `ccea9d952eae6f669f15e4315981113184b20b4621e65f1cfda6b7c2dec1c69f` |
| `apps/api/src/longhao_platform/synthetic_world.py` | 14,996 | `8110676ed8a51d5a3d6b573369855d042a2c05c2d39a1377c69f4186acc6b5d7` |
| `events/registry.json` | 47,260 | `d304c983ca8ebc88af68b14f7b2ff6cf62587772174e7c794a187f7251b3bd5a` |
| `project/module-manifest.json` | 9,361 | `37a2d1b223a2fe9e7ae703121c951def78d757cca082ec86b6aef512075efd87` |

### 2.3 從發布包實跑 Python 來源定位與離線 `--check`（無監聽埠）

- **Python 來源與 `contracts.ROOT` 定位驗證（`PROBE_EXIT=0`）**：
  - `longhao_platform.__file__`: `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32/apps/api/src/longhao_platform/__init__.py`
  - `longhao_platform.contracts.ROOT`: `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`
  - `modules.customer_identity_application.plugin.__file__`: `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32/apps/api/src/modules/customer_identity_application/plugin.py`
  - `PlatformConfig.from_env()`: `environment='development'`, `bind_host='127.0.0.1'`, `port=8080`, `synthetic_providers=True`, `allow_missing_modules=True`, `manifest_path=.../project/module-manifest.json`, `event_registry_path=.../events/registry.json`, `admin_root=.../apps/admin/dist`（全部位於發布包內；注意 `--check` 不啟動監聽埠）。
- **離線 `longhao_platform.main --check`（無 `--port`、無 `--seed`、不開監聽埠，`CHECK_EXIT=0`）**：
  - 首次實跑（未設 `LONGHAO_DECISION_SQLITE_PATH`）：`CHECK_EXIT=0`，並發現 M05 在發布包內建立 `.local/longhao/m05-decision-inbox.sqlite`（已據此移除 `.local/`）。
  - 乾淨重跑（設 `PYTHONDONTWRITEBYTECODE=1`、顯式 `PYTHONPATH`/`LONGHAO_MODULE_MANIFEST`/`LONGHAO_EVENT_REGISTRY`/`LONGHAO_ADMIN_ROOT`，並以 `LONGHAO_DECISION_SQLITE_PATH` 與 `XDG_STATE_HOME` 導向發布包外暫存目錄）：`CHECK_EXIT=0`，發布包維持 `932` 檔（`927` 來源 + `4` dist + `1` `RELEASE_MANIFEST.json`）、`0` extra、`0` missing、`0` symlinks、`0` `.pyc`/`__pycache__`。
  - 完整 JSON 輸出：

```json
{
  "status": "ready",
  "environment": "development",
  "provider_mode": "synthetic",
  "module_count": 14,
  "loaded_modules": 14,
  "missing_module_count": 0,
  "broken_module_count": 0,
  "event_contracts": 82,
  "release_gate_passed": true,
  "missing_modules": [],
  "broken_modules": [],
  "modules": [
    { "module_id": "M01", "slug": "customer_identity_application", "title": "客戶身分與申請", "status": "loaded", "error_code": null },
    { "module_id": "M02", "slug": "contracts_entitlements", "title": "契約與權限", "status": "loaded", "error_code": null },
    { "module_id": "M03", "slug": "kyc_suitability", "title": "KYC與適合度", "status": "loaded", "error_code": null },
    { "module_id": "M04", "slug": "aml_cft", "title": "AML/CFT", "status": "loaded", "error_code": null },
    { "module_id": "M05", "slug": "pantheon_intake", "title": "Pantheon候選接收", "status": "loaded", "error_code": null },
    { "module_id": "M06", "slug": "agora_review", "title": "Agora研究協作", "status": "loaded", "error_code": null },
    { "module_id": "M07", "slug": "report_signature", "title": "報告覆核與簽章", "status": "loaded", "error_code": null },
    { "module_id": "M08", "slug": "publication", "title": "自動發布", "status": "loaded", "error_code": null },
    { "module_id": "M09", "slug": "legendflow_delivery", "title": "LegendFlow與訊息交付", "status": "loaded", "error_code": null },
    { "module_id": "M10", "slug": "crm", "title": "CRM業務工作清單", "status": "loaded", "error_code": null },
    { "module_id": "M11", "slug": "ownership_pool", "title": "維護歸屬與公司Pool", "status": "loaded", "error_code": null },
    { "module_id": "M12", "slug": "commissions", "title": "獎金與結算", "status": "loaded", "error_code": null },
    { "module_id": "M13", "slug": "service_cases", "title": "客服客訴", "status": "loaded", "error_code": null },
    { "module_id": "M14", "slug": "finance_control", "title": "帳務與內控", "status": "loaded", "error_code": null }
  ]
}
```

### 2.4 註冊狀態與正常維護週期後覆核（未自行觸發回收）

- **Git worktree 隔離確認**：`$RELEASE_DIR/.git` 不存在；`git -C /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform worktree list --porcelain` **不包含** `$RELEASE_DIR`；路徑不在 `.artifacts/worktrees/auto/` 之下。
- **正常維護週期觀測（未修改設定、未手動觸發回收）**：
  - 建置前 `worker_workspace_cleanup.last_attempt_at`（`T0`）：`2026-12-30T16:34:37Z`（`checked=12, removed=0, skipped=12, failed=0`）。
  - 發布包 `RELEASE_MANIFEST.json` 建立時間（`created_at_utc`）：`2026-12-30T16:35:55Z`。
  - 建置後最近一次正常排程週期（`T1`）：`2026-12-30T16:36:53Z`（`checked=12, removed=0, skipped=12, failed=0`；`T1 > created_at_utc`）。
  - 註：`scratch_cleanup`（`3600s` 週期，上次 `2026-12-30T16:22:41Z`）僅掃描 `/tmp`，不掃描 `.artifacts/previews/`。
- **維護週期後覆核結果（`2026-12-30T16:36:55Z–16:37:01Z`，exit `0`）**：
  - 目錄存在、`test ! -e "$RELEASE_DIR/.git"` 通過、仍未出現於 `git worktree list --porcelain`。
  - `RELEASE_MANIFEST.json` 大小 `173,590 B`、SHA-256 `b04e4b936cd2395cd03defaa26780028448587b61f3c66dfd9cf7fbb5df6fd04`（未變）。
  - `932/932` 檔案（`927` 來源 + `4` dist + `1` `RELEASE_MANIFEST.json`）逐檔 bytes 與 SHA-256 **100% 一致**，`0` extra、`0` missing、`0` symlinks、`0` `.pyc`/`__pycache__`。
  - `ss -tlnp` 確認監聽埠未變動（`5173` PID `4698`、`8080` PID `4672`、`8180` PID `2721536`），未新增任何監聽埠。

### 2.5 第一輪建置與退修確認（歷史紀錄，已因 auto 目錄回收不存在）

- **第一輪建置與啟動記錄（`2026-12-30 23:58 CST`；該 auto 工作樹其後已遭回收）**：
  - Python：`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python3`，`PYTHONPATH=<第一輪 auto 工作樹>/apps/api/src`。
  - 前端建置：`npm run build --prefix apps/admin`，exit `0`（Vite `v8.3.8`，`294 modules transformed`，`4.21s`）：

| 建置產物（第一輪紀錄；現已因目錄回收不存在） | 大小 | SHA-256（第一輪紀錄） |
| --- | ---: | --- |
| `apps/admin/dist/index.html` | 481 B | `687253f41645ac4f9f853bc687fc284921fd2696c685b2fcbbc07f900ef3e051` |
| `apps/admin/dist/assets/index-DD5yjbf8.css` | 49,908 B | `f8211d861c99efac84721145019fea96e1cabdfbd138cd0c9e4841f4981564b2` |
| `apps/admin/dist/assets/index-uFNxmsBV.js` | 1,698,668 B | `124ad0c5f03f54420f9edba54214f874a46fc55c82fdec355be05182b80db92e` |
| `apps/admin/dist/assets/index-uFNxmsBV.js.map` | 5,197,714 B | `ce2d0113ca911e7f927667185341a4d3cf3f50432688e07405417fec699eea02` |

  - 第一輪 API `--check`：exit `0`；`status="ready"`、`14/14`、`82` events、`release_gate_passed=true`。

## 3. 服務識別、啟動方式與第一輪獨審失敗保存

第一輪採用同一個 FastAPI 程序（`PlatformConfig.admin_root`）同時提供建置後 `/admin/` 靜態資產與 `/api/v1/*`、`/health/*`、`/internal/platform/*`，並以 `systemd-run --user` 建立暫態 user unit 保活。

| 項目 | 實際值（本輪未啟停，維持第一輪暫態故障服務） |
| --- | --- |
| Systemd user unit | `longhao-ux5-dev-preview.service`（transient unit，未寫入/修改任何 unit 檔） |
| Invocation ID | `19cbc9ca9ce6413d97423f692074b1e9` |
| 狀態 / 重啟次數 | `ActiveState=active`、`SubState=running`、`NRestarts=0` |
| MainPID | `2721536` |
| 啟動時間 | `Wed 2026-12-30 23:58:16 CST` |
| ControlGroup | `/user.slice/user-805130956.slice/user@805130956.service/app.slice/longhao-ux5-dev-preview.service` |
| 監聽位址與埠 | `127.0.0.1:8180`（僅回環，未對外開放） |
| 入口 URL | `http://127.0.0.1:8180/admin/` |
| SSH 轉送指令 | `ssh -N -L 8180:127.0.0.1:8180 <user>@hsinping-system-dev`（**須待有權管道依 §6.4 啟動並通過 §6.5/§7.2 驗證後，才可提供瀏覽**） |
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
- **結論**：程序 `active/running` 與健康端點 `200` **不能**證明管理介面可瀏覽或版本正確；本輪已完成不受 worktree 回收影響之離線發布包（§2.2–§2.4），但**尚未**啟動或切換服務（見 §8）。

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

### 埠隔離現況證據（`2026-12-30T16:37:01Z` `ss -tlnp`）

- `127.0.0.1:5173`：`node` PID `4698`（未變動）
- `127.0.0.1:8080`：`longhao-api` PID `4672`（未變動）
- `127.0.0.1:8180`：`python3` PID `2721536`（本卡第一輪暫態程序；本輪未啟停，待有權管道依 §6.4 切換，不啟第二套）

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

- 第一輪 §2 資產 hash 探測在 Codex 獨立重連時 **5/5 失敗（exit `1`）**。本輪離線作業未重打服務。

### 4.2 UX5 畫面標註更正與真實瀏覽器驗證清單（Finding #3）

> **重要聲明**：
> 1. 下方「第一輪歷史 `jsdom` 紀錄」**不是**真實瀏覽器驗證，無法證明瀏覽器對 HTML/JS/CSS/字型/圖片的實際載入、排版或路由互動無阻斷錯誤。
> 2. 本 Linux VM **未安裝** Chrome / Chromium / Edge（`which chromium chromium-browser google-chrome msedge playwright` 均無輸出），且本次 dispatch 禁止執行 Playwright 或啟動瀏覽器測試服務，故真實瀏覽器實測目前為 **未執行（保留待授權真實瀏覽器收據）**。
> 3. 本節保留已依 `docs/ux-v5/coverage.md` 與實際前端原始碼更正之 `S00.2`、`S05.1`、`S14.1` 對照與可重現操作劇本。

#### 更正後之實際 UX5 畫面／路由對照（已對照原始碼）

| UX5 畫面（`docs/ux-v5/coverage.md`） | 修正前錯誤標註 | 正確元件、路徑與觸發操作 | 實際來源碼依據 | 對應合成 API |
| --- | --- | --- | --- | --- |
| `UI-01`（非 `S00.2`）客戶搜尋入口 | 第一輪誤標為 `S00.2 / UI-01` | `#/customers`（`CustomerSearchScreen`）是客戶搜尋與總覽入口，不可代替 `S00.2` | `apps/admin/src/screens/onboarding.tsx:39-64` | `GET /api/v1/customers?limit=50` |
| **`S00.2`** 客戶 360：同一客戶的工作上下文 | 第一輪混列 `UI-01` 與 `UI-02` | **`UI-02`** 客戶 360：`#/customers/<customer_id>`（由 `#/customers` 點選客戶進入） | `apps/admin/src/screens/onboarding.tsx:66-100`（`Customer360Screen`） | `GET /api/v1/customers/:id/360` |
| **`S05.1`** 決策收件與事件工作頁 | 第一輪誤以 `UI-11` 研究候選清單代替 | 先進 `#/research/candidates`（`UI-11` `CandidateQueueScreen`），**點擊連結「投資決策事件佇列」**進入 `#/research/candidates/decision-inbox`（`DecisionInbox`） | `apps/admin/src/screens/research.tsx:108-127,129-136`；`apps/admin/src/features/decision/view.ts:8-9`（`INBOX_PATH`） | `GET /api/v1/decision-cases?...`（`apps/admin/src/features/decision/api.ts:224`） |
| **`S14.1`** 履約日程與待安排工作 | 第一輪誤以預設客服案件佇列代替 | 先進 `#/support`（`ServiceWorkspaceQueueScreen`，預設 `area="cases"` 僅讀取 `/service-cases`），**點擊按鈕「履約日程」**切換為 `area="schedule"` 掛載 `<ServiceSchedule>` | `apps/admin/src/screens/serviceWorkspace.tsx:24-39`；`apps/admin/src/features/service/ServiceSchedule.tsx:24-45` | `GET /api/v1/service-schedule?limit=25&view=unscheduled`（`ServiceWorkspaceApi.schedule` 於 `apps/admin/src/features/service/api.ts`） |

#### 待於授權真實瀏覽器執行之可重現驗證劇本（至少 3 個實際 UX5 畫面）

待 §8 解除（有權管道依 §6.4 啟動 `8180` 預覽並於授權 Chrome/Edge 經 `ssh -N -L 8180:127.0.0.1:8180` 或授權瀏覽器主機連線）後，逐項執行並記錄 DevTools Network（HTML/JS/CSS/API 狀態與大小）與 Console（`console.error`／`pageerror`／failed requests）：

1. **`S00.2`（`UI-02` 客戶 360）**：
   - 開啟 `http://127.0.0.1:8180/admin/?as=cms-operator#/customers`（`UI-01` 搜尋入口，確認 `/admin/` HTML、主 JS/CSS 皆 `200` 且 `GET /api/v1/customers?limit=50` 為 `200`）→ 點選「合成客戶甲」導覽至 `#/customers/<新 seed customer_id>`。
   - 預期結果：畫面渲染 `UI-02・M01 :: Customer 360`；觸發 `GET /api/v1/customers/<customer_id>/360` (`200`)；顯示契約／權益區塊且無資源 `4xx/5xx` 或未捕捉錯誤。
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
- 注意：上述 API 結果係因第一輪 FastAPI 模組仍駐留記憶體而成立，**不涵蓋也不代表 UI 靜態資產、新發布包或瀏覽器可用**。

### 4.4 實測發現的缺口與如實記錄

- **已消除（離線層）**：已建立不含 `.git`、未註冊為 worktree、無 symlink／`node_modules` 執行期依賴之 `git archive` 同版離線發布包，完成 `RELEASE_MANIFEST.json` 逐檔摘要、`927/927` `git archive` 比對、`contracts.ROOT` 定位、乾淨離線 `--check` 與正常維護週期後一致性覆核（§2.2–§2.4）。
- **仍保留（阻斷性運行缺口）**：
  - live `127.0.0.1:8180` 仍指向已刪除的第一輪 auto 工作樹，`/admin/` 與 `/admin/index.html` 為 `500`，JS/CSS/map 為 `404`。
  - 未取得正式獲准部署管道（§1），故未執行 §6.3–§6.5 停機／啟動／停止恢復演練與 HTTP／合成 API 實測。
  - 真實瀏覽器未執行（本 VM 無 Chrome/Chromium/Edge，禁跑 Playwright；hosted CI 無法連線本機 `127.0.0.1:8180` 且未涵蓋 `S05.1`／`S14.1`）。
  - `Codex` 尚未於服務重啟後獨立重連確認存活與實際執行版本。
- **資料範圍限制**：`--seed demo` 未播種 `catalog/portfolios`、`aml/cases`、`service-schedule` 到期義務與 `platform-admin` 待辦（皆合法 `200` 空狀態）；除 M05 合成 SQLite（已可由 `LONGHAO_DECISION_SQLITE_PATH` 外置）外，主要業務狀態仍為記憶體內 synthetic providers，重啟會重置。
- **既有舊 `8080`/`5173` 未動**：`longhao-run`（SHA `0e8dfbc6...`）持續隔離保留，未使用該組埠。

## 5. §0.7 退修 Finding 與驗收對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 本輪結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **Finding #1**：阻斷可瀏覽性及版本核實（`be80cb28...` 退出後 `/admin/` `500`、資產 `404`） | `apps/api/src/longhao_platform/http.py:209-220`、`app.py:226-249`；`evidence/ux5-dev-preview.md` §2–§4.1、§6 | 第一輪重現 `cwd`/`fd/1` `(deleted)`、`/admin/` `500`、hash 5/5 fail → **本輪已完成**不受 worktree 回收影響之 `git archive` 離線發布包並通過正常維護週期覆核（§2.2–§2.4） | `git archive`、`npm run build` (`BUILD_RC=0`)、`927/927` 交叉比對 (`exit 0`)、`T0=16:34:37Z` → `T1=16:36:53Z` 後 `932/932` 一致 (`exit 0`)；`DEPLOY_SHA=8bba80d0...` | **保留未驗**：尚未啟停或切換 live `127.0.0.1:8180`（無獲准部署管道），目前線上 `/admin/` 仍為 `500` |
| **Finding #2**：舊 §6.3 `git worktree add` 與 `main.ROOT`、舊 §6.4 `git HEAD` 驗版錯誤 | `worktree_maintenance.py`（`respect_retention=False` 列舉全部 worktree）；`apps/api/src/longhao_platform/contracts.py:15`（`ROOT`）；`modules/decision/synthetic.py:32-39`（`LONGHAO_DECISION_SQLITE_PATH`）；`evidence/ux5-dev-preview.md` §6、§7 | `a5737db3` 使用 `worktree add`／`main.ROOT`／`git HEAD` → 本輪全數移除，改用 `git archive`（無 `.git`）、`contracts.ROOT`、`RELEASE_MANIFEST.json` 驗版，並將離線準備與受限啟動分離，外置 M05 SQLite | Python 定位探針 (`PROBE_EXIT=0`)、乾淨離線 `longhao_platform.main --check` (`CHECK_EXIT=0`, `14/14`, `82` events, `0` extra)、`git worktree list` 無該目錄 | **保留未驗**：未在主機執行 §6.3–§6.5 啟動、重連驗版與停止／恢復演練 |
| **Finding #3**：§4.2 缺真實瀏覽器載入與導覽證據，且 `S00.2`／`S05.1`／`S14.1` 標註有誤 | `docs/ux-v5/coverage.md`；`onboarding.tsx`、`research.tsx`、`decision/view.ts`、`decision/api.ts`、`serviceWorkspace.tsx`、`ServiceSchedule.tsx` | 舊 §4.2 標註錯誤 → 已更正並保留歷史 `jsdom` 勘誤與真實瀏覽器可重現操作劇本 | 靜態核對上述檔案與 `coverage.md`；本 VM 無 Chrome/Chromium/Edge | **保留未驗**：缺授權真實瀏覽器對同版 `S00.2`／`S05.1`／`S14.1` 之載入與導覽收據 |
| 驗收 1：固定最新 `origin/dev` 完整 SHA 並同版建置管理介面與啟動 API | `evidence/ux5-dev-preview.md` §2、§6.1、§6.4 | `origin/dev` = `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`；**已完成**同版離線發布包、前端 `dist`、逐檔摘要與離線 `--check` | `RELEASE_MANIFEST.json`（`b04e4b93...`）、`BUILD_RC=0`、`PROBE_EXIT=0`、`CHECK_EXIT=0` | **部分完成（不宣稱整項通過）**：API 實機啟動仍受服務禁令與無獲准部署管道約束 |
| 驗收 2：在未占用回環埠提供可瀏覽 `/admin/` 且合成資料經正常 API 讀取 | `127.0.0.1:8180`、`longhao-ux5-dev-preview.service` | 僅留第一輪 API 層 18 項 `200`／負向 `403`（`Codex` 已驗）；現況 `/admin/` `500`、資產 `404` | §4.1 失敗紀錄；未重啟服務 | **等外部條件**：缺有權部署管道啟動及 HTTP／合成 API 實測 |
| 驗收 3：實測具體 UX5 畫面載入及導覽，無阻斷錯誤 | `evidence/ux5-dev-preview.md` §4.2 | 僅有標註更正與劇本，無真實瀏覽器收據 | 無 | **等外部條件**：缺授權真實瀏覽器 `S00.2`／`S05.1`／`S14.1` 實測（`jsdom` 不替代） |
| 驗收 4：執行者結束後獨立審查者重連確認存活並核對實際版本 | `evidence/ux5-dev-preview.md` §3、§7.2 | 第一輪 `Codex` 重連確認目錄已刪除、`/admin/` `500`、hash 5/5 失敗 | `Codex` 退修紀錄（`2026-12-30T16:22:07Z`） | **等外部條件**：待有權啟動後由 `Codex` 依 §7.2 獨立重連（存活與 health/ready `200` 不足以通過） |
| 驗收 5：交付完整 SHA、網址、埠、隔離目錄、存活證據及停止／恢復方式 | `evidence/ux5-dev-preview.md` §1–§8 | 已交付完整 SHA、實際離線發布包路徑、摘要清單、`RELEASE_MANIFEST.json` 驗版及分離後停止／恢復程序 | §2.2–§2.4、`validate_docs.py`、`validate_contracts.py`、`git diff --check` | **部分完成**：存活證據與停止／恢復實演保留待實測 |

## 6. 離線發布包驗證與受限服務操作程序（完全分離）

> [!WARNING]
> **已作廢（不得再使用）**：
> 1. 第一輪 §6 沿用 `.artifacts/worktrees/auto/...` 的啟動方式（會遭 worker 結束回收）。
> 2. 前次 checkpoint `a5737db3` §6.3 的 `git worktree add` 與 `longhao_platform.main.ROOT`、§6.4 的 `git HEAD` 驗版與 `PREVIEW_MANIFEST.json`（會被現役 `worktree_maintenance.py` 列舉回收，且 `main` 無 `ROOT` 屬性）。

### 6.1 離線發布包完整性驗證（不啟停服務，可隨時重驗）

本輪已由上述 §2.2 步驟建立發布包；任何審查者或操作者可於離線狀態直接重驗（不含 `.git`、不依賴 `git HEAD` 或 `node_modules`）：

```bash
set -euo pipefail
REPO=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform
DEPLOY_SHA=8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
RELEASE_DIR="$REPO/.artifacts/previews/ux5-${DEPLOY_SHA}"
VENV_PY="$REPO/.venv/bin/python3"

# 1. 目錄存在、無 .git、未註冊為 worktree、不在 auto 目錄、0 symlink、0 .pyc
test -d "$RELEASE_DIR"
test ! -e "$RELEASE_DIR/.git"
if git -C "$REPO" worktree list --porcelain | grep -F "$RELEASE_DIR"; then
  echo "FAIL: found in git worktree list"; exit 1
fi
case "$RELEASE_DIR" in *"/.artifacts/worktrees/auto/"*) echo "FAIL: inside auto worktrees"; exit 1;; esac
test -z "$(find "$RELEASE_DIR" -type l)"
test -z "$(find "$RELEASE_DIR" \( -name "*.pyc" -o -name "__pycache__" \))"

# 2. 逐檔核對 RELEASE_MANIFEST.json（含 source_files 與 dist_files，並與 git archive 交叉比對）
REPO="$REPO" DEPLOY_SHA="$DEPLOY_SHA" RELEASE_DIR="$RELEASE_DIR" "$VENV_PY" -B - <<'PY'
import hashlib, io, json, os, pathlib, subprocess, tarfile

repo = pathlib.Path(os.environ["REPO"])
sha = os.environ["DEPLOY_SHA"]
d = pathlib.Path(os.environ["RELEASE_DIR"])
mp = d / "RELEASE_MANIFEST.json"
m = json.loads(mp.read_text(encoding="utf-8"))
assert m["product_sha"] == sha, m["product_sha"]
assert m["release_dir"] == str(d), m["release_dir"]
assert m["build"]["exit_code"] == 0
assert m["build"]["build_time_node_modules_symlink_removed"] is True

expected = {e["path"]: e for e in m["source_files"]}
expected.update({e["path"]: e for e in m["dist_files"]})
expected["RELEASE_MANIFEST.json"] = None
actual_paths = {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()}
assert actual_paths == set(expected), f"extra={sorted(actual_paths-set(expected))} missing={sorted(set(expected)-actual_paths)}"
for rel, entry in expected.items():
    if entry is None:
        continue
    data = (d / rel).read_bytes()
    assert len(data) == entry["bytes"], f"bytes mismatch: {rel}"
    assert hashlib.sha256(data).hexdigest() == entry["sha256"], f"sha256 mismatch: {rel}"

raw_tar = subprocess.check_output(["git", "-C", str(repo), "archive", "--format=tar", sha, "--", *m["archive_paths"]])
archive_entries = []
with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:") as tf:
    for member in tf.getmembers():
        if member.isfile():
            data = tf.extractfile(member).read()
            archive_entries.append({"path": member.name.lstrip("./"), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
archive_entries.sort(key=lambda e: e["path"])
assert archive_entries == m["source_files"], "source_files differ from git archive"
print("PASS manifest & git archive:", len(m["source_files"]), "source,", len(m["dist_files"]), "dist,", "manifest_sha256=", hashlib.sha256(mp.read_bytes()).hexdigest())
PY

# 3. 驗證 Python 來源與 longhao_platform.contracts.ROOT 定位，並執行無監聽埠 --check（狀態導向暫存目錄，不污染發布包）
TMP_STATE=$(mktemp -d)
trap 'rm -rf "$TMP_STATE"' EXIT
cd "$RELEASE_DIR"
PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="$RELEASE_DIR/apps/api/src" \
LONGHAO_ENV=development \
LONGHAO_SYNTHETIC_PROVIDERS=true \
LONGHAO_MODULE_MANIFEST="$RELEASE_DIR/project/module-manifest.json" \
LONGHAO_EVENT_REGISTRY="$RELEASE_DIR/events/registry.json" \
LONGHAO_ADMIN_ROOT="$RELEASE_DIR/apps/admin/dist" \
"$VENV_PY" -B -c '
import pathlib, sys
import longhao_platform
import longhao_platform.contracts as c
import modules.customer_identity_application.plugin as m01
root = pathlib.Path(sys.argv[1]).resolve()
cfg = c.PlatformConfig.from_env()
assert pathlib.Path(longhao_platform.__file__).resolve().is_relative_to(root), longhao_platform.__file__
assert pathlib.Path(c.ROOT).resolve() == root, c.ROOT
assert pathlib.Path(m01.__file__).resolve().is_relative_to(root), m01.__file__
assert cfg.manifest_path.resolve() == (root / "project/module-manifest.json").resolve()
assert cfg.event_registry_path.resolve() == (root / "events/registry.json").resolve()
assert cfg.admin_root.resolve() == (root / "apps/admin/dist").resolve()
print("OK python source:", longhao_platform.__file__, "contracts.ROOT:", c.ROOT)
' "$RELEASE_DIR"

PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="$RELEASE_DIR/apps/api/src" \
LONGHAO_ENV=development \
LONGHAO_SYNTHETIC_PROVIDERS=true \
LONGHAO_MODULE_MANIFEST="$RELEASE_DIR/project/module-manifest.json" \
LONGHAO_EVENT_REGISTRY="$RELEASE_DIR/events/registry.json" \
LONGHAO_ADMIN_ROOT="$RELEASE_DIR/apps/admin/dist" \
LONGHAO_DECISION_SQLITE_PATH="$TMP_STATE/m05-decision-inbox.sqlite" \
XDG_STATE_HOME="$TMP_STATE/state" \
"$VENV_PY" -B -m longhao_platform.main --check
```

### 6.2 唯讀狀態與存活檢查（不啟停服務）

```bash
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

### 6.3 僅停止本預覽（**未執行；須由正式獲准部署管道操作**）

```bash
systemctl --user stop longhao-ux5-dev-preview.service
systemctl --user reset-failed longhao-ux5-dev-preview.service 2>/dev/null || true
# 確認 8180 已釋放，且 5173 / 8080 PID 未變：
ss -tlnp | grep -E ':(5173|8080|8180)\b'
```

### 6.4 從已建置之離線發布包受限啟動（**未執行；須由正式獲准部署管道操作**）

> 此程序直接使用 §2.2 已建置完成之離線發布包，**不執行** `git worktree add`、`npm run build` 或依賴任何 `node_modules`；並將可寫執行期狀態／日誌置於發布包外的專用目錄（以免寫入不可變發布包，也不會寫入會被回收的 auto 目錄）。

```bash
set -euo pipefail
REPO=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform
DEPLOY_SHA=8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
RELEASE_DIR="$REPO/.artifacts/previews/ux5-${DEPLOY_SHA}"
RUNTIME_DIR="$REPO/.artifacts/previews/ux5-${DEPLOY_SHA}-runtime"
VENV_PY="$REPO/.venv/bin/python3"

# 1. 記錄切換前 5173/8080 PID，並先通過 §6.1 離線發布包完整性與 --check 檢查
ss -tlnp | grep -E ':(5173|8080|8180)\b' || true
mkdir -p "$RUNTIME_DIR/logs" "$RUNTIME_DIR/state"

# 2. 停止舊暫態預覽並切換至已驗證之離線發布包（沿用同 unit 與 127.0.0.1:8180）
systemctl --user stop longhao-ux5-dev-preview.service 2>/dev/null || true
systemctl --user reset-failed longhao-ux5-dev-preview.service 2>/dev/null || true
systemd-run --user \
  --unit=longhao-ux5-dev-preview \
  --description="Longhao UX5 dev preview (127.0.0.1:8180, SHA ${DEPLOY_SHA})" \
  --working-directory="$RELEASE_DIR" \
  --property=Restart=on-failure \
  --property=RestartSec=3 \
  --property="StandardOutput=append:${RUNTIME_DIR}/logs/ux5-dev-preview.log" \
  --property="StandardError=append:${RUNTIME_DIR}/logs/ux5-dev-preview.log" \
  --setenv=PYTHONDONTWRITEBYTECODE=1 \
  --setenv=PYTHONPATH="${RELEASE_DIR}/apps/api/src" \
  --setenv=LONGHAO_ENV=development \
  --setenv=LONGHAO_SYNTHETIC_PROVIDERS=true \
  --setenv=LONGHAO_BIND_HOST=127.0.0.1 \
  --setenv=LONGHAO_PORT=8180 \
  --setenv=LONGHAO_ADMIN_ROOT="${RELEASE_DIR}/apps/admin/dist" \
  --setenv=LONGHAO_MODULE_MANIFEST="${RELEASE_DIR}/project/module-manifest.json" \
  --setenv=LONGHAO_EVENT_REGISTRY="${RELEASE_DIR}/events/registry.json" \
  --setenv=LONGHAO_DECISION_SQLITE_PATH="${RUNTIME_DIR}/state/m05-decision-inbox.sqlite" \
  --setenv=XDG_STATE_HOME="${RUNTIME_DIR}/state" \
  --setenv=PYTHONUNBUFFERED=1 \
  "$VENV_PY" -B -m longhao_platform.main --port 8180 --seed demo
```

### 6.5 啟動後以 `RELEASE_MANIFEST.json` 驗版（**未執行；無 `git HEAD` 依賴**）

```bash
set -euo pipefail
DEPLOY_SHA=8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
RELEASE_DIR="/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-${DEPLOY_SHA}"
RUNTIME_DIR="/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-${DEPLOY_SHA}-runtime"
PID=$(systemctl --user show longhao-ux5-dev-preview.service -p MainPID --value)
test -n "$PID" && test "$PID" != "0"

# 1. 實際 cwd 與 log fd 不得為 (deleted)，且須位於指定目錄
CWD=$(readlink "/proc/$PID/cwd")
FD1=$(readlink "/proc/$PID/fd/1")
case "$CWD" in *"(deleted)"*) echo "FAIL deleted cwd: $CWD"; exit 1;; esac
case "$FD1" in *"(deleted)"*) echo "FAIL deleted fd1: $FD1"; exit 1;; esac
test "$CWD" = "$RELEASE_DIR"
test "$FD1" = "${RUNTIME_DIR}/logs/ux5-dev-preview.log"
test -f "$FD1"

# 2. 驗證即時 HTTP 回應並與 RELEASE_MANIFEST.json 逐檔比對 SHA-256（不依賴 git HEAD）
DEPLOY_SHA="$DEPLOY_SHA" RELEASE_DIR="$RELEASE_DIR" python3 -B - <<'PY'
import hashlib, json, os, pathlib, re, urllib.request

d = pathlib.Path(os.environ["RELEASE_DIR"])
manifest = json.loads((d / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
assert manifest["product_sha"] == os.environ["DEPLOY_SHA"], "manifest product_sha mismatch"
dist_map = {e["path"]: e["sha256"] for e in manifest["dist_files"]}

def fetch(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read()

status, html_bytes = fetch("http://127.0.0.1:8180/admin/")
assert status == 200, f"/admin/ status={status}"
html_sha = hashlib.sha256(html_bytes).hexdigest()
assert html_sha == dist_map["apps/admin/dist/index.html"], "index.html SHA mismatch"

html = html_bytes.decode("utf-8")
refs = sorted(set(re.findall(r'/admin/assets/[^"\'\s>]+', html)))
assert refs, "no asset refs found in index.html"
for ref in refs:
    rel = "apps/admin/dist/" + ref.removeprefix("/admin/")
    st, data = fetch("http://127.0.0.1:8180" + ref)
    assert st == 200, f"{ref} status={st}"
    got = hashlib.sha256(data).hexdigest()
    assert got == dist_map[rel], f"{ref} sha mismatch: {got} != {dist_map[rel]}"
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

## 7. 獨立審查者（`Codex`）核對清單

### 7.1 本輪可立即執行之離線發布包獨審

1. 確認發布包 `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 存在、無 `.git`、未出現在 `git worktree list --porcelain`、非 `.artifacts/worktrees/auto/` 子目錄、`0` symlink、`0` `.pyc`/`__pycache__`。
2. 執行 §6.1 腳本，獨立核對 `RELEASE_MANIFEST.json` SHA-256（`b04e4b936cd2395cd03defaa26780028448587b61f3c66dfd9cf7fbb5df6fd04`）、`927` 來源檔與 `git archive 8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 100% 吻合、`4` 個 `dist` 檔逐檔 SHA-256 一致。
3. 核對 Python 來源定位（`longhao_platform.__file__`、`longhao_platform.contracts.ROOT`、`modules.customer_identity_application.plugin.__file__`）與離線 `--check`（`14/14`、`82` events、`development`/`synthetic`、`exit 0`、無監聽埠）。
4. 核對本輪 PR `#751` 僅修改 `evidence/ux5-dev-preview.md`，並已移除舊 `git worktree add`／`main.ROOT`／`git HEAD` 段落、區分離線準備與受限啟動、保存第一輪失敗與未取得部署管道結論，且**未**宣稱預覽已恢復或結案。

### 7.2 未來服務啟動後之獨立重連核對（保留待實測）

1. 確認 `longhao-ux5-dev-preview.service` 為 `active (running)`、`NRestarts=0`、監聽 `127.0.0.1:8180`，`5173`（`4698`）／`8080`（`4672`）未異動、無第二套預覽程序。
2. 核對 `/proc/<MainPID>/cwd` 與 `/proc/<MainPID>/fd/1` 不含 `(deleted)` 且指向 `$RELEASE_DIR`／`$RUNTIME_DIR/logs/ux5-dev-preview.log`；核對 `/proc/<MainPID>/environ` 中的 `PYTHONPATH`、`LONGHAO_ADMIN_ROOT`、`LONGHAO_MODULE_MANIFEST`、`LONGHAO_EVENT_REGISTRY`、`LONGHAO_DECISION_SQLITE_PATH`、`XDG_STATE_HOME`。
3. 執行 §6.5 確認 `GET /admin` (`307`)、`GET /admin/` (`200`)、實際引用 JS/CSS 全部 `200` 且 SHA-256 與 `RELEASE_MANIFEST.json` 一致；確認 `/health/live` 與 `/health/ready` (`200`)。
4. 核對各合成身分 API 正向 `200`（含 `service-schedule`、`decision-cases`、`customers/:id/360` 等）及負向授權 `sales` 讀 `/internal/platform/modules` → `403`。
5. 核對授權真實瀏覽器對 `S00.2`、`S05.1`、`S14.1` 之實際載入、導覽、資源 `200`、API 狀態與 `0` 阻斷錯誤收據。

## 8. 保留驗收缺口與交付方式

> **本輪僅完成離線發布包，預覽尚未恢復、任務未結案。** 下列項目須待正式獲准部署管道及授權真實瀏覽器取得真實收據後再逐項驗收：

1. **有權管道啟停與切換服務**：停止仍指向 `(deleted)` 目錄的 PID `2721536`，並由 §6.4 啟動已建置之離線發布包至 `127.0.0.1:8180`（不動 `5173`/`8080`）。
2. **`8180` HTTP 與合成 API 實測**：以 §6.5 實測 `/admin/`、`index.html`、引用 JS/CSS SHA-256 與 §7.2 合成 API 正向／負向授權。
3. **真實瀏覽器實測（`S00.2`、`S05.1`、`S14.1`）**：於授權 Chrome/Edge（例如透過 `ssh -N -L 8180:127.0.0.1:8180 <user>@hsinping-system-dev` 或授權瀏覽器主機）依 §4.2 實測並附 Network／Console 收據（`jsdom` 不替代）。
4. **執行者退出後獨立重連**：由 `Codex` 依 §7.2 重新連線確認服務存活並核對實際版本、`/proc/<PID>`、資產 SHA-256 與 API。
5. **停止／恢復演練**：於有權環境實演 §6.3 停止與 §6.4–§6.5 恢復，保存退出碼與前後 `5173`/`8080` PID 未變收據。

**離線發布包交付方式**：直接引用主機絕對路徑 `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 與摘要檔 `RELEASE_MANIFEST.json`（SHA-256 `b04e4b936cd2395cd03defaa26780028448587b61f3c66dfd9cf7fbb5df6fd04`），並以 §6.1 命令重驗。
