# UX5-UAT-DEV 工作台探測與逐案收據

接回 [UX5-UAT-PREP W01、W02、W04、W05](../../../project/ux-v5-workpackets/UX5-UAT-PREP.md) 及 [UX5-UAT W01–W03](../../../project/ux-v5-workpackets/UX5-UAT.md)。只登錄 `browser.mjs::workbench`，範圍是 S00.1 的客服工作清單讀取與篩選。領域案例仍由原 owner 實作。此版本一律標示 `coverage=PARTIAL`、`acceptance=NOT_RUN`，不會簽出整體 PASS。

## 離線檢查

在 repo 根目錄使用 Python 3.12、requirements-dev.txt、apps/api 的依賴及 Node ≥22.12。使用正式工具 commit 的乾淨 checkout，Git 必須可讀兩個 commit。以下測試無須瀏覽器或開埠。兩個 UAT 目錄有同名測試檔，分開執行。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q tests/e2e/ux5_uat --tb=short
python3 -m pytest -q qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py --tb=short
node --check tests/e2e/ux5_uat/browser.mjs
```

[選案資料](../../../project/reviews/2026-12-15-ux5/) 由工具 SHA 固定。`receipt.ledger` 讀取 `flow-acceptance.json` 的 89 個 normal_case 和 199 個 exception_cases、`screen-acceptance.json` 的 60 個 screen_id，並用 `e2e-acceptance-plan.md` 標題與責任任務核對 `e2e-task-map.json` 的 7 組 journeys。每份收據保留全部 355 列。流程 ID 會展開正常與全部例外。重複、未知、空選案與來源漂移均拒絕。

下例只選尚未接線的案例，無須啟動服務。應得到退出碼 2，所選列為 BLOCKED，未選列為 NOT_RUN。使用不同的新目錄和唯一 run ID，避免覆蓋舊證據。

```bash
U=tests/e2e/ux5_uat
TOOL=$(git rev-parse HEAD)
PRODUCT=884c89bba3253272053f1151df6a1022c8eda8ac
python3 "$U/run.py" artifacts/ux5-gaps --product-sha "$PRODUCT" --tool-sha "$TOOL" \
  --run-id gaps-01 --case UC-01-A --case UX5-UC-11-C-E01 --case E2E-07
```

## 授權環境的真瀏覽器正負例

**限可啟動工作台服務的隔離環境**。Supervisor VM 不可執行本節。使用上方變數，產品 SHA 換成該輪確認的完整受驗版本。使用該版 Python 依賴、npm 與已安裝的 Google Chrome。工具在暫存目錄執行 git archive、npm install、build 及 Playwright 版本檢查。安裝沿用產品 package.json 並關閉安裝腳本及 lockfile 寫入。只信任經審查的本 repo 版本。

```bash
python3 "$U/test_runner.py" artifacts/ux5-pair --product-sha "$PRODUCT" --tool-sha "$TOOL" --run-id pair-01
```

Windows 桌面另以可見的 Microsoft Edge stable 執行。PowerShell 範例如下。

```powershell
$Tool = git rev-parse HEAD
$Product = "884c89bba3253272053f1151df6a1022c8eda8ac"
python tests/e2e/ux5_uat/test_runner.py artifacts/ux5-edge --product-sha $Product --tool-sha $Tool --run-id edge-01 --channel msedge
```

- `test_runner.py` 作為程式執行才會跑兩次 `run.py`。各自建立獨立合成世界，分別寫入 `positive/`、`negative/`，run ID 各加 `-positive`、`-negative`。不得跨輪拼接。直接執行 `run.py` 預設選 S00.1，可加 `--negative` 只跑故意失敗的斷言。`--all` 包含 S00.1，亦需授權環境。
- `run.fixture` 載入產品版 UX4 `build_fixture("smoke")` 與 `apps/admin/tests/serve-workbench.py`。服務只監聽本輪的 127.0.0.1 動態埠。核對 test、synthetic、14 個模組、`/internal/platform/dev-identities`、`/internal/platform/world` 與 `synthetic_identities.SYNTHETIC_TENANT_ID`。合成 tenant 固定，每輪以 run ID 和程序隔離。無自訂產品 URL。
- 以 `/admin/?as=service-agent#/work` 進入 `App.tsx` 的 Workbench。在 1280、1440、1600 × 900、zh-TW、Asia/Taipei 選「近期完成」並搜尋合成案件。比對畫面與客服身分 `GET /api/v1/work-items` 讀到的 12 個 support 原件。平台管理員只讀事件轉送數與 outbox 筆數，核對前後一致及頁面寫請求為零。未驗任何業務命令、真 provider 呼叫或持久化。
- 正例必須退出 0 且三個寬度一致。負例在首個寬度取得同樣 12 筆後故意期待 13，必須退出 1、留下 FAIL 與 `completed-count`。雙例程式核對兩次收據、校驗器及 runner 退出碼，其他失敗原因均不能通過。缺瀏覽器或依賴會中止，沒有 DOM 替代。

## 離線驗收據

使用獨立保存的工具、產品、選案、run ID 與執行時印出的 receipt SHA256。以下以正例為例，`RECEIPT_SHA256` 應來自受信任的執行紀錄。負例請改用對應路徑、ID、雜湊並加 `--negative`。Edge 加 `--channel msedge`，可跨平台離線核對。

```bash
python3 "$U/receipt.py" artifacts/ux5-pair/positive --product-sha "$PRODUCT" --tool-sha "$TOOL" \
  --run-id pair-01-positive --receipt-sha256 "$RECEIPT_SHA256"
```

| 退出碼 | 意義 |
|---|---|
| 0 | 僅選定的工作台探測成功，結果 PARTIAL。加 `--require-full` 會拒絕局部結果並退出 2 |
| 1 | 瀏覽器已實跑且斷言或操作失敗，結果 FAIL |
| 2 | 有 BLOCKED、缺依賴、無效證據或參數錯誤。無可信版本、選案或可用輸出目錄時直接拒絕，不寫收據 |

`receipt.json` 保存來源與 fixture 雜湊、命令退出碼、逐列 SHA、run/tenant、test ID、入口、實跑與略過數、結果、原因與證據 SHA256。未接線列保留空 test ID 與入口。每個 test 跨寬度只算一次。`browser.json` 是去識別的操作與斷言紀錄，`work-<width>.png` 和 `effects-<width>.json` 是對應的截圖與副作用核對。保留整個輸出目錄和獨立的收據雜湊。校驗器重建每列並比對，不信任傳入總數。雜湊無法證明操作者或業務正確性，須獨審畫面。不得上傳含 headers 或憑證的原始網路紀錄。

## 驗收紀錄與接回位置

初始 d195250229c5bb19ce0239b116cdea733fce9624 快轉至開發基準 `884c89bba3253272053f1151df6a1022c8eda8ac`。該基準無此工具。本輪新增功能，無舊退修。下表為程式 checkpoint `01302937d23960718119be35e2374b43b8bc3d46` 的本機紀錄。最終 candidate、重跑、PR 的實際 CI checkout、獨審與 merge SHA 依同卡 handoff、PR 和 GitHub bus 分開追蹤。

| 驗收項 | 實作與可重跑證據 | 已知限制 |
|---|---|---|
| 工作台入口、同輪合成 tenant | `run.prepare` 對開發基準匯出、安裝、build、Playwright 載入各退出 0。`test_workbench_fixture_without_listener` 禁止 bind，行程內驗到相同租戶、12 筆原件及穩定的計數 | 未啟動網路服務 |
| 正式識別、SHA、空樣本、skip 與缺證 | 上方 UX5 pytest 退出 0，49 passed、0 skipped。含 Chrome／Edge 合成檔案、失敗退出碼、不同輪與副作用反例。上方缺案命令實跑與校驗均退出 2，5 BLOCKED、350 NOT_RUN、0 PASS | 格式測試不給實機信用 |
| 正負例辨識 | `test_browser_count_assertion_only` 直接執行 JS 斷言，12 與故意要求 13 分別退出 0、1。`node --check` 退出 0 | VM 禁啟服務，真瀏覽器雙例與 Windows Edge 尚待授權環境執行 |
| 相容性 | 上方 FOUNDATION 與 UX4 pytest 退出 0，27 passed、0 skipped。兩組 pytest 各有 Starlette TestClient 棄用警告。無 API、事件、DB、migration、權限或產品頁面變更 | 不含全量回歸、外部整合或上線核准 |
| UX5-UAT-PREP W03、同版獨審 | Claude 獨審同一候選。現有 ci.yml 執行舊 UX4 測試與 admin build，ux-v4-audit-browser.yml 固定歷史產品 | CI steward 另接 UX5 pytest、相關 Node 案例與上述雙例，固定 checkout，失敗亦保存退出碼、去識別操作紀錄、截圖及收據。現有 CI 無 UX5 browser job |

母卡仍保留全部相依、`operational_acceptance_sha` 與 `ux_v5_acceptance_report`。各 owner 後續按原始 case_id 登錄正式入口、具體斷言與原件讀回，擴充 `receipt.report` 對應的證據校驗。合併後在同一產品 SHA 補全流程、例外、畫面、E2E、鍵盤與 11 狀態，另核帳務、audit/outbox、真供應商與政策缺口。
