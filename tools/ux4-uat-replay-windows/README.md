# UX4-UAT 固定合併版的代管 Windows 煙霧與 16 步重播收證

任務 `UX4-UAT-DEV-6`，成果接回原卡 `UX4-UAT`。

**目前狀態：等待首輪代管 Windows 收證執行完成。** 本卡只執行 4 項煙霧與 16 步重播（`--replay`），不執行 `--manual`。人工矩陣 159 項與原型導覽 231 項維持未執行（`not_run`），收據 `acceptance` 維持 `pending`。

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

## 未執行範圍

| 項目 | 數量 | 狀態 | 說明 |
| --- | ---: | --- | --- |
| 人工產品矩陣（非原型） | 159 | `not_run` | 未執行 `--manual`，不代填也不以重播結果折抵 |
| 原型導覽（`prototype: true`） | 231 | `not_run` | 留待獲准的原型 Present 工作階段獨立實測 |
| 人工項目合計 | 390 | `not_run` | 收據維持 `outcome=smoke_only`、`visual_review_required=true`、`acceptance=pending` |

## 執行紀錄

待首輪代管 Windows workflow 執行完成後補齊 run、attempt、主控台收據 SHA-256、環境版本、4 項煙霧與 16 步重播結果及 29 個原件雜湊。

## 覆核與接回

本卡不登錄 `operational_acceptance_sha` 或 `ux_v4_acceptance_report`，也不代表母卡 `UX4-UAT` 通過。獨立審查者為 `Claude2`，需逐張核對 27 張截圖並判斷代管環境證據範圍。合併後由 Supervisor 將 run、attempt、摘要與審查結論接回 `UX4-UAT`。
