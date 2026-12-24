# PR #118 訂閱申辦的 Windows 取證與離線核驗

本目錄屬於 `UX4-UAT-F10-VALIDATION-DEV`。接回位置是 [PR #118](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/118) 原卡 `UX4-UAT-F10-VALIDATION` 的 acceptance，以及 [UX4-UAT 的 F10-422 列](../../qa/ux4-uat.md)。本工具只檢查版本、操作紀錄和原件完整性。**退出 0 仍為 acceptance=pending，須人工逐圖覆核。** 工具不寫任務板、不上傳、不代替整體 UX4-UAT。

## 版本及原問題

| 來源 | 固定值 |
| --- | --- |
| 已審產品候選 C | `40f41eb95c88e604cfabe4bcc05daa837fb7dbdd` |
| 產品 squash M | `07b2ba8bffa8e5efe04810bde2725233ae4b5d59` |
| M 唯一父版 P | `023a7f0279880436335ec121d4e6e81297397553` |
| C 與 P 的共同基準 B | `35c14c1d2a38e59d2cd08e549b6ef04e1e72f00d` |
| C 的樹 | `ce811b041b721f1d72b17cb74739f2453036f40a` |
| M 的樹 | `58257732ed82db9c00c9a0984511593da5a1c9e9` |

開發基準 `bf2961901e99f545950107a31eb0cac729142e9d`。先查 `gh pr view 118 --json number,baseRefName,headRefOid,mergeCommit,state` 確認已合入 dev。以下從 repo 根目錄重現 M 的[通用工具](../../tests/e2e/ux4_uat/windows/README.md)拒絕，退出 1，`wrong squash or PR number`。其主旨要求、P 已整合進 C 及同樹條件仍適用於原通用流程。#118 的主旨以 `fix(admin)` 開頭，`git merge-base --is-ancestor "$M^" "$C"` 也退出 1。#116 和 #117 帶來另 11 檔差異。

```bash
C=40f41eb95c88e604cfabe4bcc05daa837fb7dbdd
M=07b2ba8bffa8e5efe04810bde2725233ae4b5d59
git show "$M:tests/e2e/ux4_uat/windows/product_binding.py" |
  python3 -B -c 'import sys;exec(sys.stdin.read());Binding(sys.argv[1],sys.argv[2],118).verify(".",sys.argv[1])' "$C" "$M"
```

`verify.py` 的 `check_history` 限定本地 origin/dev 第一父鏈、單親、PR 尾碼、唯一 merge-base 及兩樹。全量比較 B→C、P→M 的原始 Git 差異，含模式、完整前後 blob 和路徑，恰含 `Checkout.tsx`、`screens/common.tsx`、`tests/subscriptions.mjs`。缺物件即拒絕。取證只匯出 M，逐檔比對 1,192 個 blob。另以 Supervisor 獨立提供的**工具完整 SHA** 核對 HEAD 與本目錄四檔。工具版、C、M 分開保存，不從回件選版。

## 授權 Windows 桌面

等本開發卡同候選獨審、必要 CI 和合併後，由 Supervisor 交付工具版與排定的桌面。使用完整、乾淨、LF 的獨立工具 checkout，先確認本專案 origin。需要 Git、64 位 Python 3.12 與 py launcher、Node ≥22.12、npm、穩定版 Microsoft Edge、已解鎖的可見桌面及獲准的套件來源。測試帳號不帶業務憑證和 LONGHAO_* 覆寫。禁止在受限 VM 取證。

從 repo 根目錄用 PowerShell 執行。核驗者也應先完成至 `bind`。若缺歷史先補齊，指定工具提交若在工具 PR head，另按 Supervisor 的 PR 號取得該 head。

```powershell
$d = 'tools/ux4-f10-evidence'
$t = Read-Host 'Supervisor trusted full tool SHA'
git fetch origin refs/heads/dev:refs/remotes/origin/dev
if ($LASTEXITCODE) { throw 'Fetch full dev history' }
git fetch origin refs/pull/118/head
if ($LASTEXITCODE -or (git rev-parse FETCH_HEAD) -ne '40f41eb95c88e604cfabe4bcc05daa837fb7dbdd') { throw 'Wrong PR head' }
if ((git rev-parse HEAD) -ne $t) { throw 'Use the assigned tool checkout' }
py -3.12 -I -X utf8 -B "$d/verify.py" bind --tool-sha $t
if ($LASTEXITCODE) { throw 'Binding rejected' }
```

只用以下單一取證入口。不要操作鍵盤或滑鼠，保持 Edge 在前景。輸出指定 repo 外尚不存在的新目錄。

```powershell
$out = Join-Path $env:LOCALAPPDATA ("F10-" + [guid]::NewGuid())
node "$d/capture.mjs" --authorized-desktop --tool-sha $t --out $out
$code = $LASTEXITCODE
Write-Output "$out exit=$code"
```

執行器從 M 的 pyproject 建立暫存 venv，沿用 Windows 工具的 pytest、PyYAML、tzdata，依 M 的 package.json 安裝、建置及載入 Playwright 1.59.1。傳遞依賴沿用既有安裝方式。每輪獨立 Python 程序、獨佔 127.0.0.1 動態埠及瀏覽器 context。只允許同源、無重新導向，阻擋 WebSocket 與 service worker。使用 `subscription_bridge.py` 相同的 `SubscriptionSeeder`、`CompanyAuthorityFixture`、`prepare_catalog`，另建立有身分連結的合成會員乙。使用 test、synthetic、14 模組 ready，無正式簽約、金流或外部呼叫。

## 看圖及收件

原封保留 `receipt.json`、`blank.json`、`upgrade.json`、`desk.json` 和 39 張 PNG。**另經可信交接管道保存控制台的 Independent receipt SHA-256、工具 SHA、執行者及退出碼**，勿把摘要塞入原目錄，勿以收到的檔案自行算出的值代替。目錄可原封封裝運送，核驗對象為還原的完整目錄及獨立收據摘要。保留失敗或中斷原件，每次重跑用新目錄，禁止補圖拼輪。只交去識別合成資料，勿提交原包到公開 Git。

```powershell
$hash = Read-Host 'Independent receipt SHA-256'
py -3.12 -I -X utf8 -B "$d/verify.py" check $out --tool-sha $t --sha256 $hash
$LASTEXITCODE
```

`verify_files` 核對獨立摘要、封閉清單、各檔 SHA-256、PNG 區塊與解壓行長。`check_case` 依序核對三輪，缺件、多件、混輪、零案例、跳過、錯版、失敗或環境錯誤均非零。每個 `event` 的 `ms` 為 Node 單調時間，`utc` 為記錄時刻。各畫面及 request 的 `busy.trace` 保存自上個樣本起的可信 DOM 事件，依次為頁面毫秒、動作、欄位，只在同頁比較。HTTP 回應另記事件，無原始 headers。圖檔名為「輪名-事件.png」。座標為 CSS px 的 x、y、寬、高。核對人仍須逐圖確認遮蔽、字樣、焦點框及操作脈絡。摘要無法證明操作者、桌面可見性或圖中內容。

| 每輪順序 | 預期及來源 |
| --- | --- |
| empty-1、empty-2 | UI-03 `IdLookup` 連續由三個空格 Tab 到開啟再 Enter。不導頁，回焦輸入、ARIA 關聯與繁中提示完整同窗。 |
| bad、selection、bad-request、bad-response、invalid | `Checkout` 選 model-a、model-b，觀察 If-Match 與同輪交接。輸入 bad-contract，Enter 觸發原始 422 的 body.preceding_contract_id。解除停用後回焦、保值，欄位與 UUID 提示完整同窗。 |
| edited、move-request、moved、move-response、protected | 直接用 Ctrl+A、Backspace 及鍵盤改成 still-invalid 再 Enter。每次 POST 只延後轉送原請求。這次等停用後先點另一表單的查詢欄，再放行，422 後不可搶回焦點。 |
| unknown、unknown-request、unknown-response、problem | 回到原約欄，帶外側空白的不存在 UUID 經 trim，404 Problem Details 顯示對應 correlation，無格式錯誤標記。 |
| corrected、retry-request、retry-response、draft | 編輯清除舊提示。blank、desk 用空白送 null，upgrade 用當輪有效原約 UUID。Enter 重送，各次不同冪等鍵、同一交接，201 後 UI-04 顯示 2400.00 TWD 草稿。 |
| member-a，desk 加 sales、member-b、contract-operator | 重新載入同筆，依實際帶合成身分的訂閱 GET 核對 200、403、404、200。員工 `AcceptanceScreen` 另有獨立請求，其訊息不代表訂閱 API 結果。 |

## 開發證據與交接

在有 M 的 API 依賴、pytest、PyYAML 及完整本地 Git 物件的環境執行以下離線檢查。合成收據與圖只存暫存目錄，標有 `offline-test-only`。不啟動 listener 或瀏覽器。

```bash
d=tools/ux4-f10-evidence
w=tests/e2e/ux4_uat/windows
node --check "$d/capture.mjs"
python3 -B "$d/verify.py" bind --tool-sha "$(git rev-parse HEAD)"
python3 -B "$d/test_verify.py" -v
python3 -B -m unittest discover -s "$w" -p test_product_binding.py
python3 -B -m unittest discover -s "$w" -p test_receipt.py
python3 -B scripts/check_public_repository.py
git diff --check bf2961901e99f545950107a31eb0cac729142e9d HEAD
```

| 驗收／原觸發 | 實作及離線證據 | 未驗範圍 |
| --- | --- | --- |
| 通用 Binding 拒絕 #118 | `34845c7f` 的 HistoryTests 重現原錯及驗真實 C/M、隔離 Git 正例、錯 PR、錯基準、錯候選與額外差異，退出 0。 | 原通用流程保持不變。 |
| Antigravity 對 #113 `0b0524ced665c1d1534c5d382025087831606ced` 覆核 `635aa6f6c6ad49119d1b408765787262`，空查提示出窗、422 失焦 BODY | `be12f1e5` 的 M 匯出與兩組 TestClient 正式路徑，422、422、404、201 與四角色重查，退出 0。`capture.mjs` 的 observe、exercise 留下鍵序及幾何。 | TestClient 無排版，Windows 三輪尚待實測。 |
| 缺件、竄改、假通過 | `fd16358d` 的 EvidenceTests 7 項、通用版本 4 項與收據 14 項退出 0。涵蓋重算摘要、誤標測試圖、混輪、跳過、錯環境、失焦、提示裁切及權限。 | 靜態檢查與測試 PNG 無法代替實機原件。 |
| 同候選審查及必要 CI | 最終完整工具 SHA、執行版本、命令結果見本卡 dev PR 和 handoff。只新增本目錄四檔，產品 API、事件、授權、migration、CI 與外部專案無變更。 | 待 Antigravity 同 SHA 獨審，CI、合併由既有流程記錄。 |

合併後由 Supervisor 把工具 SHA 與本頁接回原卡。授權 Windows worker 交原包與獨立摘要給 Codex2 驗包，Antigravity 覆核。原卡的 `operational_acceptance_sha` 和 `ux_v4_acceptance_report` 繼續等待同版實機證據及覆核，本開發卡不登錄。
