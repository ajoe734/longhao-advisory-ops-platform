# PR #117 的 F20 鍵盤焦點取證

本工具屬於 `UX4-UAT-F20-FOCUS-DEV`。原卡 `UX4-UAT-F20-FOCUS` 的 Windows 可見 Edge 實測及人工覆核仍待執行。工具最多回報 `smoke_only`，一律保留 `acceptance=pending`。它不寫任務板、不核准產品、不使用整體 UX4-UAT 的 Binding。

## 執行前核對

使用獨立的完整 Git 工作樹。由排程取得經獨審、CI 並合併後指定的**工具提交**，在該版執行與核驗，五個工具檔都須與 HEAD 一致。不要將下列兩個產品提交當成工具提交。

| 產品來源 | 固定值 |
| --- | --- |
| #117 合併版 M | `023a7f0279880436335ec121d4e6e81297397553` |
| #117 受審候選 C | `40673a961a5fb30d9df5776b551086196196a374` |
| M 的唯一父版 P | `d44e65115c1b8bce95a7e29d28cd7534896c75b9` |
| C 與 P 的共同基準 B | `35c14c1d2a38e59d2cd08e549b6ef04e1e72f00d` |

在可連線的正常環境先核對本專案的可信 origin，取得完整 dev 歷史及 PR head。淺層或部分複製缺物件時先補齊。以下命令從儲存庫根目錄執行。

```powershell
git fetch origin refs/heads/dev:refs/remotes/origin/dev
git fetch origin refs/pull/117/head
git rev-parse FETCH_HEAD
git rev-parse HEAD
```

核對 FETCH_HEAD 為 C。`inspect_receipt.verify_binding` 僅查本地物件，禁用 replace 與隱式抓取，核對 PR 編號、dev 第一父鏈、兩個樹 ID、P、B、完整 `B → C` 及 `P → M` 的 raw diff（含模式、前後 blob ID 和所有路徑）。兩份差異都只含 `RecoveryWorkbench.tsx` 與 `recovery-return-focus.mjs`。#116 在兩版間加入九個 UAT 檔案，C、M 全樹不同。缺件或錯版即停止。`export_product` 只匯出 M，逐一對照全部 1,192 個 Git blob，包含正式入口、合成測資及前端。

## 離線開發檢查

需要 Python 3.12、M 的 `apps/api/pyproject.toml` 依賴、PyYAML、時區資料與 Node.js 22.12 以上。下列測試在新子程序中從完整匯出載入 M，使用原生 FastAPI TestClient，不開監聽埠或瀏覽器。測試用的收據與 PNG 只在暫存目錄存在。

```sh
python3 -B tools/ux4-f20-focus/test_runner.py -v
node --check tools/ux4-f20-focus/browser.mjs
```

## 取得 Windows 原件

僅限原卡排定的授權桌面。需要可見、未鎖定的 Windows 桌面、穩定版 Microsoft Edge、Git、Python 3.12、Node.js 22.12 以上與 npm。允許從核准的套件來源安裝依賴，請保持 Edge 在前景，勿手動干擾。請用新的外部目錄，勿放入 Git。

```powershell
$out = Join-Path $env:TEMP ("F20-" + [guid]::NewGuid().ToString())
py -3.12 -B tools/ux4-f20-focus/run_windows.py --authorized-desktop --out $out
$LASTEXITCODE
```

執行器以暫存 venv 安裝 M 的 API 依賴，在 M 內建置 admin，從該版載入 Playwright。只使用測試設定、合成身分與 M09 FakeChannelSendPort，服務綁定獨佔的 `127.0.0.1` 動態埠。瀏覽器拒絕跨來源與重新導向。禁止輸入現有服務網址或改用其他產品版本。關閉後保存原件，移除暫存產品與套件。

**另行保留主控台的 Independent receipt SHA-256 與工具完整 SHA**，透過既有交接管道分開交給覆核者。不要用收到的檔案自行重算摘要充當獨立來源。每次重跑都換新目錄，失敗原件保留供定位。未授權或非 Windows 會記錄 `not_executed`。執行期間失敗保留階段、`failure.txt`、已產生的事件與畫面，回傳非零。

## 原件內容與核驗

覆核者在同一工具提交、備妥上述本地歷史後執行。`$receiptSha` 使用另一管道取得的 64 字元摘要，`$out` 指向本次完整證據目錄。

```powershell
py -3.12 -B tools/ux4-f20-focus/inspect_receipt.py $out --sha256 $receiptSha
$LASTEXITCODE
```

`receipt.json` 記錄工具提交、產品版本、Windows、Python、Node、npm、時間、各步驟退出碼與內表捲動狀態 `inner_scroll`。其摘要保護 `manifest.sha256` 的摘要，清單涵蓋下列全部原件。核驗器離線重算清單、檢查完整檔名集合與 PNG 尺寸及區塊 CRC，並重新核對事件和 API 結果。缺件、多件、竄改、未執行或失敗均回傳非零。摘要本身無法證明操作者身分或畫面品質。

| 原件 | 應逐項確認的內容 |
| --- | --- |
| `seed.json` | `PlatformRuntime.bootstrap`、`create_app`、`seed_app`、`publish_research`、`Seeder.call` 與合成通道建立 13 筆 delivery/unknown。只有最舊的 recoverable 先經正式查原，再由假供應商設定已受理。setup 與測量分列。 |
| `browser.json` | 可見 Edge 版本、Playwright、loopback 來源與四次實際 POST 的原件 ID、動作、原因、If-Match 和冪等鍵摘要。 |
| `events.jsonl` | 每行 UTC 與 Node 單調毫秒。keydown 的 ms 是頁面事件時間，只比較同頁按鍵順序。Enter 後立即 Shift+Tab，等待記錄實際焦點才放行 POST。`*-post` 由 Edge response 事件即時記錄。佇列 GET 另行暫緩，詳細 GET 與佇列 GET 都回到 200 並重繪後才取 `*-ready`。未改寫 HTTP 內容與狀態。 |
| `provider.json` | 關閉後以正式 GET 比對原件、最後觀察與時間線。合成發送仍為 13 次，測量期間僅三次對原鍵的 lookup。 |
| 16 張 PNG | queue、四組 shift／ready、move-again，以及 original、second、scroll 各自開啟前和返回後。逐張核對焦點框、遮蔽、原列、篩選與捲動，機器檢查不能取代人眼覆核。 |

先套 delivery 與 unknown，核對全部列 ID。`vanish` 對 recoverable 再查一次，讓正在等候還原的列真正退出未知篩選，驗證詳情仍開啟且焦點落在可見標題。`move` 使用另一列，在刷新卸載清單時再以鍵盤移至搜尋欄，刷新後不得搶回。最後以同一筆未做前置操作的後段 target 各查原、交接一次，分別關閉返回。交接理由為 `provider_confirmation_required`，負責角色為 `delivery_operator`。兩次都應維持未知、焦點可見、查原觀察一致，時間線恰為查原及交接兩筆。

主流程固定 1440×900。另以原列重開、關閉檢查雙容器，依序量測寬 1440、800、480、390、360、320 的原生溢位，採第一個可捲動寬度，高 900。M 的 `.recovery-scroll` 沒有垂直高度上限，故接受實際水平或垂直位移。記錄開啟前、關閉前與返回後內外座標和可捲範圍，頁面垂直位移須非零，返回位置允差 1 CSS px。不注入 CSS。窄畫面也不能補作 1440×900 下的溢位證據。

### 內表捲動狀態 `inner_scroll`

核驗器從 `events.jsonl` 推導狀態，收證時寫入收據，核驗時重新推導並比對。收據缺少此欄或與事件不符即退出非零。收證與核驗的主控台都印出同一個值。

| 狀態 | 條件 | 意義 |
| --- | --- | --- |
| `observed` | 量到有溢位的寬度，並在該寬度停止量測 | 內表位移須非零且不超過可捲範圍，返回誤差不超過 1 CSS px，否則拒絕 |
| `evidence_missing` | 六個寬度依序全數量測，`extent` 都是 `[0, 0]` | 內表沒有可捲動的情境，**內表捲動缺證** |

**`evidence_missing` 不等於通過。** 此時核驗器退出 0，只代表其餘機器檢查成立。雙容器捲動的驗收仍未滿足，須由 `UX4-UAT` 補證。少測寬度、順序錯誤，或任何有列的畫面出現非零內表座標或可捲範圍，都會拒絕。頁面垂直位移與返回位置、可見焦點、原列、篩選及四次操作的檢查，在兩種狀態下相同。未完成核驗的執行在主控台顯示 `not_verified`，收據不含此欄。

## 本卡驗證與接回位置

接手基準 `5ea959fdaad8eeaa7b2bb6467c2b5d2dcbe3f1b1`，沿用 Claude2 未交審提交 `7b102bcdcf6ae90a318b7703c6bf0dc598fa56e7`。原卡 Codex2 的三項工具靜態發現與本卡回歸如下。該版並無 Windows 實測結果。

| 觸發情境 | 修正與離線證據 |
| --- | --- |
| 版本可替換、缺物件自動抓取，直接取未篩選清單末列 | `verify_binding`、`build_fixture`、`browser.mjs collect`。`ProductTests` 涵蓋真實歷史、只有 M 缺 C、錯版、完整匯出、前置查原、測量操作與重交 409。 |
| 舊腳本在讀焦點後補記回應時間，HTTP 200 即可放行 BODY | `intercept`、`act`、`verify_actions`。`ReceiptTests` 拒絕錯序、錯原件、焦點遺失、隱藏、查原消失、重複提交或重送。 |
| 舊腳本重載關閉詳情、先關閉再篩選、捲動寫死成功 | `vanish`、`move`、`dualScroll`、`verify_returns`。離線檢查拒絕未消失、再移焦被搶回、錯篩選、錯原列、零位移與位置偏差。 |
| 舊 `ReceiptFixtures.base_receipt` 加 false 檢查，僅 summary.txt 仍由舊核驗器回傳 0 | `inspect` 與 `RunTests` 拒絕缺圖、竄改、非 Windows 及部分失敗，檢查新目錄與失敗留件。 |
| 同版審查、CI、外部驗收 | 工具候選完整 SHA、命令、退出碼和執行版本列在本卡 PR 本文。Antigravity 依該 SHA 獨審，CI 及合併由既有流程登錄。沒有 API、事件、授權或 migration 變更。 |

工具合併後由 Supervisor 將工具提交、以上兩條 Windows 命令與核驗方法接回 `UX4-UAT-F20-FOCUS` 的 F20 外部驗收。原排程取得 M 的 Windows 原件並經獨立覆核前，`operational_acceptance_sha` 與 `ux_v4_acceptance_report` 保持缺件。任何離線結果、工具 CI 或煙霧檢查均不代填。

## 內表捲動缺證的修正（`DEV-FIX-F4222930C2D7A30C`）

原卡為 `UX4-UAT-F20-FOCUS-DEV-2`。其代管 Windows 收證 [run 51621009475](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51621009475) 以工具 `56ffbf8e36704c5a142ce68ea2858ad102896ce7` 執行，六個寬度的 `extent` 都是 `[0, 0]`，停在 `verify: no real inner scroll`。原件的收據 SHA-256 為 `30a7cbe1dfccd28e4f90aefaf2de86f68f47f89023f74cb871d435cb4e71c45e`。

以下在 Linux 唯讀重播該 run 的原始事件，只供診斷。

| 核對函式 | 修正前 | 修正後 |
| --- | --- | --- |
| `events_by_name` | 通過 | 通過，六個寬度齊全 |
| `verify_actions` | 通過 | 通過 |
| `verify_returns` | 拒絕，`no real inner scroll` | 其餘返回檢查通過，回傳 `evidence_missing` |
| `inspect_receipt.py` 核驗整份收據 | 退出 1，`not a completed Windows capture` | 退出 1，`not a completed Windows capture` |

該 run 仍是失敗收證，不得改列為通過。合併後由 Supervisor 將新的工具合併 SHA 接回 `UX4-UAT-F20-FOCUS-DEV-2` 的原分支與 PR #547，重新執行代管 Windows 收證。收據格式改為 `UX4-F20-FOCUS-DEV/3`，舊收據須以產生它的工具提交核驗。本卡不登錄任何原卡驗收。
