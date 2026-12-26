# UX4-UAT 固定合併版的代管 Windows 煙霧與 16 步重播收證

任務 `UX4-UAT-DEV-6`，成果接回原卡 `UX4-UAT`。

**目前狀態：代管 Windows 煙霧（4 項）與 16 步重播收證及主控台摘要核驗皆退出 0，等待獨立審查者 `Claude2` 逐張核對 27 張截圖。** 本卡未執行 `--manual`，人工矩陣 159 項與原型導覽 231 項維持未執行（`not_run`），收據 `acceptance` 維持 `pending`。

## 執行方式與環境揭露

`.github/workflows/ux4-uat-replay-windows.yml` 在同庫 PR 變動本卡檔案時執行，也可在合併後透過 `workflow_dispatch` 手動觸發。權限僅限 `contents: read`，所有 actions 固定完整 40 碼 SHA，不使用 secrets。

- 工具／PR #120 候選 `C`：`6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`）
- 受測產品合併版 `M`：`7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`，同樹 `5011e4f20f1a42369fd8ef283aafc88058bb8ebd`）
- **代管環境揭露**：本 workflow 在 GitHub 代管的 Windows Server 虛擬機（`windows-latest`）執行，**不是實體桌面**，也沒有人員在場操作。鍵盤與滑鼠事件由 Playwright 送進有畫面的 Microsoft Edge Stable。
- 僅使用工具內建的合成身分與 `127.0.0.1`，不連外部系統；安裝依賴時會連線 PyPI 與 npm。
- Checkout 前設定 `core.autocrlf=false` 與 `core.longpaths=true`，並將 `TEMP`、`TMP` 與 `LOCALAPPDATA` 正規化為完整長路徑，避免 Windows 8.3 短路徑破壞產品根目錄或工具檢核。
- 使用 Node `24.24.0`（滿足 `>=22.12.0` 並內附 npm 11），避免 npm 10 在 Windows 將 `npm install --prefix <目錄>` 視為全域安裝。
- 收據摘要在取證當下直接取自 `run_windows.py --replay` 的主控台輸出（`Receipt SHA-256 <64-hex>`），寫入工作摘要（`$GITHUB_STEP_SUMMARY`），再以同一值執行 `inspect_receipt.py`，不由下載後的檔案重算。
- 無論成功或失敗都會上傳原件產物並保留 90 天。失敗時僅在 `evidence/` 之外記錄 `failure.txt` 與 `npm-logs/`，不觸碰 `evidence/` 內的封存原件。

## 執行紀錄

| 項目 | 結果 |
| --- | --- |
| Run／attempt | [51754927106](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51754927106)／1，本卡 anchor 提交 `39f9a855de2fbd15672a2d23616c45c9ea1defd8` |
| 主控台收據 SHA-256 | `131019ab01defa1d7f6a301e56b50ea6f6931fd58c22366fe11f08a95a0d0bf6`（於取證當下寫入工作摘要，未由下載檔重算） |
| `run_windows.py --replay` | 退出 0；內部十步驟（`node`、`npm`、`product`、`archive`、`venv`、`dependencies`、`admin`、`build`、`fixture`、`browser`）皆退出 0 |
| `inspect_receipt.py`（代管） | 以主控台摘要核驗退出 0：`{"replay_checks": 16, "smoke_checks": 4, "manual_captures": 0, "not_run": 390, "visual_review_required": true, "acceptance": "pending"}` |
| `inspect_receipt.py`（本機複核） | 於固定提交 `6d0f8743` 乾淨工作樹以同一主控台摘要核驗下載原件，退出 0 |
| 原件檔案 | `receipt.json`、`browser.json` 與 27 張 PNG（4 張煙霧 + 16 張步驟圖 + 7 張補圖），共 29 個檔案 |
| 收據時間（UTC） | `2026-12-25T08:25:58.425540+00:00` 至 `2026-12-25T08:26:44.939087+00:00` |
| 執行環境 | Windows `10.0.26100`（映像 `windows-2025-vs2026` `20261213.340.1`）、Edge `159.0.4402.55`、Python `3.12.10`（64-bit）、Node `v24.24.0`、npm `11.21.3`、Playwright `1.59.1`（`apps/admin/package.json` 固定版） |
| 視窗／環境 | `1440x900`、`zh-TW`、`channel=msedge`、`platform=win32`、`environment=test`、`provider_mode=synthetic`、`loaded_modules=14` |
| 產物 | `ux4-uat-replay-windows-51754927106-1`（ID `17835604409`），保留至 `2027-03-25T08:25:15Z`，壓縮檔 SHA-256 `1e31b0721b075431921a0a90d9124d72fb935c3f4e85d9a7a313eccc11862f43` |

> 更新本 README 會再次觸發 workflow。最終候選提交對應的 run、attempt、主控台收據 SHA-256 與產物 ID 記錄於 PR #578 本文與交接訊息，不回寫本檔，以免形成無限提交循環。

## 4 項煙霧與 16 步重播結果

### 工作台煙霧（4 項全數 `passed`）

| 項目 | 狀態 | 觀測摘要 |
| --- | --- | --- |
| `WB-retry` | `passed` | `fault=503`、`completed=12` |
| `WB-return` | `passed` | `before=1600`、`after=1600`、`filter=completed`、`focus=original-row`、`keys=["Enter","Enter"]` |
| `WB-delivery` | `passed` | `filter=unknown_external_result`、`target=original-delivery` |
| `WB-denied` | `passed` | `identity=member-a`、`status=403` |

### 16 步重播（16 項全數 `passed`）

| 步驟 | 狀態 | 觀測摘要 |
| --- | --- | --- |
| `before` | `passed` | `2026-12-22` 至 `2026-12-23`（`Asia/Taipei`），實收 `1200`（`線上訂閱`，`2026-12-22 23:59:59`） |
| `after` | `passed` | `2026-12-23` 至 `2026-12-24`（`Asia/Taipei`），實收 `108000`（`標準會員` `36000` + `親帶會員` `72000`，皆 `2026-12-23 00:00:00`） |
| `midnight` | `passed` | `2026-12-22` 至 `2026-12-24`（`Asia/Taipei`），實收 `109200`（3 筆付款） |
| `costs` | `passed` | `共用研究` `300.01`、`AI` `150`、`資料` `90`、`人工` `300`、`履約` `60` |
| `trial-1` | `passed` | 批次 `464d5dbc-9926-480a-a50a-ff101d8c5c93`，`calculated`，1 筆，未稅 `1142.86`，`journals=0` |
| `trial-2` | `passed` | 批次 `048838fc-e7d7-42bc-97c8-6a126da5fcba`，`calculated`，2 筆，未稅 `35428.57`，`journals=0` |
| `trial-3` | `passed` | 批次 `0e8cfe7e-0265-40f9-aecf-8cd9ec8f0ee5`，`calculated`，3 筆，未稅 `104000`，`journals=0` |
| `posted` | `passed` | 批次 `024d408e-b700-493d-b2b2-01d2dfd058cd`，`posted`，3 筆，未稅 `104000`，`journals=1` |
| `X6-disabled` | `passed` | `status=200`、`version=867dea27-57cf-4877-9825-fd4d8dad479f`、`disabled=true` |
| `X6-return` | `passed` | `sameRow=true`、`focusVisible=true`、`collapsed=true` |
| `X6-original` | `passed` | `original=58eaec1f-afab-4b20-94af-3549e54e5916`、`related=true`、`unknown=true`、`timeout=true`、`noReceipt=true`、`history=1`、`queryEnabled=true` |
| `X6-denied` | `passed` | `status=404`、`requests=1`、`alert=true`、`rows=0`、`facts=0`、`actions=0` |
| `X6-version` | `passed` | `status=404`、`denied=true`、`panels=0` |
| `X6-compliance` | `passed` | `status=403`、`denied=true`、`drill=0`、`sources=0` |
| `X6-reviewer` | `passed` | `status=200`、`original=58eaec1f-afab-4b20-94af-3549e54e5916`、`pending=true` |
| `X6-history` | `passed` | `original=58eaec1f-afab-4b20-94af-3549e54e5916`、`related=true`、`unknown=true`、`timeout=true`、`noReceipt=true`、`history=1`、`unchanged=true` |

## 未執行範圍

| 項目 | 數量 | 狀態 | 說明 |
| --- | ---: | --- | --- |
| 人工產品矩陣（非原型） | 159 | `not_run` | 未執行 `--manual`，不代填也不以重播結果折抵 |
| 原型導覽（`prototype: true`） | 231 | `not_run` | 留待獲准的原型 Present 工作階段獨立實測 |
| 人工項目合計 | 390 | `not_run` | 收據維持 `outcome=smoke_only`、`visual_review_required=true`、`acceptance=pending` |

## 截圖初檢筆記（不取代獨立審查）

實作者已檢視 run `51754927106` 的全部 27 張 PNG；這**不取代** `Claude2` 的獨立審查：

- **`WB-return.png`**：藍色焦點框清楚圍繞第 12 張卡片「合成瀏覽器驗收案件 12」。
- **`WB-delivery.png`**：上方 M09 表格在 `1440x900` 出現水平捲軸與 UUID 折行，下方詳情與「結果未明，僅查詢原交付，不重送。」文字清楚可見。
- **`before-snapshot.png`／`after-snapshot.png`／`midnight-snapshot.png`**：`<input type="date">` 顯示 Windows 系統語系格式（`MM/DD/YYYY`），但快照文字清楚顯示 ISO 日期與 `Asia/Taipei`。`before-total`／`after-total`／`midnight-total` 的總服務成本與服務貢獻欄位皆保留 `—`，未回填。
- **`midnight.png` 與 `costs-start.png` 雜湊相同**（`05733d2043cdcac8022c72154c2d0df9fad50fd2b12c062587c881072ff1f0f7`）：前者捲動至首筆 `實收`，後者捲動至首個成本標題 `共用研究 300.01`，停在同一視窗位置；`costs.png` 顯示其餘三項成本標題（`資料 90`、`人工 300`、`履約 60`）。
- **`X6-disabled.png`／`X6-original.png`／`X6-version.png`／`X6-history.png`**：洋紅色遮罩依 `browser.mjs` 設定遮蔽資格憑證 ID、簽署確認區、通道文案與恢復詳情敏感欄位；`X6-disabled.png` 的「確認簽署（簽署後自動發布）」按鈕為停用。
- **`X6-return.png`**：藍色焦點框清楚圍繞 `分析師簽章 58eaec1f-afab-4b20-94af-3549e54e5916`。
- **`X6-denied.png`／`X6-version.png`／`X6-compliance.png`**：撤權與越權拒絕狀態皆清楚顯示且無殘留資料。
- **`X6-reviewer.png`／`X6-history.png`**：分析覆核員可見 1 筆 `M07 signature_unknown` 待結果來源，且恢復詳情仍保留 1 筆歷史紀錄、無查原與交接按鈕。

## 原件雜湊（run `51754927106`／attempt `1`）

以下為下載產物 `evidence/` 目錄內全部 29 個檔案的 SHA-256。`receipt.json` 與主控台摘要一致，`browser.json` 與 `receipt.json["browser_sha256"]` 一致，27 張 PNG 皆與 `browser.json["images"]` 一致。

```text
a0b02e7d4a2d9cdb6cc6c5abac5f393063b7c14d00763970883393f65119c464  WB-delivery.png
af9254c2736293eb482378ed75a7cf94d78b287dbb2e4a924acedf77a610e9e7  WB-denied.png
908a7053796cd2157a06c13dffdd53b5d2fa2038c7b8ecb7b73f1cd34d7d301b  WB-retry.png
802b9c516496f8701564a608aa0385ceee7e23aa728c06abd26ff15227cea13c  WB-return.png
2a97abb60eb9ecde1632f3fab4816056956b232ddb26d45b5867e0ba01a1b71b  X6-compliance.png
0f96a68f1a03e02703e82b51b15e3aa30e94f7e3a0f7ac4f74aaea0e566c34c6  X6-denied.png
ba176ecb02799362dc26f0f5b0be6d8fdb3411d07afbd9e99fc46bade9dbdb7e  X6-disabled.png
35acbf4152f94d1609c6ce755bff21e1456db03cd8bf04115787719d17251a19  X6-history.png
8443ec075ce531d497fe508882e1469bc7e8c7eb239fe3b10dc8fcab11773533  X6-original.png
15b0e8bf52e4e52304d45c80224eb81fc956ce9d947fb6c5eaac25377b633257  X6-return.png
8c8a8fa83bd2e02d2d3bb9f8c650fed64dc891374f84c7860ccd47070bc9ac76  X6-reviewer.png
22d5d08be1b95e13753683f17ab7531072e08db4cfc62d4bede8ac96782fb0b2  X6-version.png
a8bb02e3ee58c8fbe51b610d3b272089aafd2232f28b395340376c25ff4ecb49  after-snapshot.png
ad275642db7a386e2cf7cec1abf5ab2440a6ce2c027bcbb887fe37e9cdd674ff  after-total.png
ecd045be363caad257bfb46ce7765dc5caafeadd355b5e24dece89b7484cd857  after.png
c2603d92a6105cb1ae5820bb2481543c2647709e66a1166832bc27041ca6f42c  before-snapshot.png
cee5a1ee705d88a461b60aa4edbb6c02b8e26ade92e7672bb325b507e2cd7ec8  before-total.png
2744470a22deb4a7355a88ef2a062d4780a6a7cdb520110b4ebe9fa0437ce2d8  before.png
7ad6496860cb5ae7452e9fb6950be6a0bdd10fa11e4173efb50268fb6d07dbbe  browser.json
05733d2043cdcac8022c72154c2d0df9fad50fd2b12c062587c881072ff1f0f7  costs-start.png
b1a23fb2ccdd993b4f4f575a5a8953913aabbd273c609ae343f72de0327c59f5  costs.png
9c79273ce0640460e8bcae04a87c2fa66135a95141e43414de795415d2c13721  midnight-snapshot.png
73ea76b987f58a087cea10865493d854ae92b7de72ba40b234add1be7289bc1a  midnight-total.png
05733d2043cdcac8022c72154c2d0df9fad50fd2b12c062587c881072ff1f0f7  midnight.png
5c73df60a201d03b3f4011e5b250c787f5b75b9c16d1e863f260d2eae168b10f  posted.png
131019ab01defa1d7f6a301e56b50ea6f6931fd58c22366fe11f08a95a0d0bf6  receipt.json
5c41d270d1fb5d2f227fc758580f3b58b9019dfd8626e3a8658f31eff07aa51c  trial-1.png
4cd05e79588470641a8a27141f6168643fc02ffb7d031fc26773493b5cc0441b  trial-2.png
d74bde9a2063b7abae9d0fecbd34b3cc040216e71c197ae3e36b5a40388ad439  trial-3.png
```

## 覆核與接回

在工具提交 `6d0f8743eeb086827dec7559f3f8f829a19edeec` 的完整工作樹（含 `refs/remotes/origin/dev` 歷史）中，下載產物後以上表的主控台摘要核驗：

```sh
python3 -B tests/e2e/ux4_uat/windows/inspect_receipt.py <下載目錄>/evidence \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --uat-pr 120 \
  --sha256 <主控台收據 SHA-256>
```

獨立審查者 `Claude2` 須逐張核對 27 張截圖，並判斷代管環境證據是否滿足本卡要求。合併後由 Supervisor 將 run、attempt、摘要與審查結論接回原卡 `UX4-UAT`，據以安排人工矩陣 159 項與原型導覽 231 項的後續收證。本卡不登錄 `operational_acceptance_sha` 或 `ux_v4_acceptance_report`，也不代表母卡 `UX4-UAT` 通過。
