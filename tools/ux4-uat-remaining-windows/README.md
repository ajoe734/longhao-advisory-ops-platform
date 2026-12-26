# UX4-UAT 剩餘 89 項產品操作收證與 390 項全矩陣核驗器

任務 `UX4-UAT-DEV-9`，成果接回原卡 `UX4-UAT`。**本工具完成不代表原卡 `UX4-UAT` 驗收通過。** 原卡 `UX4-UAT` 的 `C`/`M`、原簽核紀錄及兩項正式驗收（`operational_acceptance_sha`、`ux_v4_acceptance_report`）全部保留，本卡不改產品碼、不改既有 DEV-6/7/8 工具或歷史原件、不冒充 `UX4-UAT-Edge/2`。

## 固定版本與基準

| 項目 | 值 |
| --- | --- |
| 開發基準（`origin/dev`） | `cee8d164daae97ce22281425637b6d55ffc498a4` |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 執行器版本 `runner_sha` | 與 `C`/`M` 分列，由每次執行獨立寫入 `operations-receipt.json` 與 `operations.json` |
| 收據格式 | `UX4-UAT-Remaining-Windows/1`（閉集合欄位，強制同輪 `run_id`、`origin`、`records_sha256`、`edge` 與唯一截圖） |
| 草稿來源 | 已整合 `UX4-UAT.patch`（`8d5a4cbf806ff07da175e4aaf85637b8be7c1632`）的 KPI 驗證與操作邏輯至本統一入口，**不另留重複 KPI 工作流或執行路徑** |
| Workflow 安全 | `permissions: contents: read`、限同庫 PR、全部 actions 固定完整 40 碼 SHA、不使用 secrets |

## 涵蓋範圍（89 項剩餘產品操作）

| Scope | 項目數 | 範圍 |
| --- | ---: | --- |
| `kpi` | 13 | `KPI-*`（F21 期間套用、分層、全分頁重算、來源回跳與越權拒絕） |
| `interactions` | 5 | `keyboard`, `forms`, `handoff`, `receipts`, `midnight` |
| `flows` | 5 | `flow-model`, `flow-standard`, `flow-private`, `flow-sales`, `flow-control` |
| `screens` | 21 | `F01`–`F21` |
| `cross` | 10 | `X1`–`X10` |
| `uc15-uc21` | 35 | `UC-15.entry`–`UC-21.recovered` |
| `remaining-all`（預設） | **89** | 與 DEV-7（35）＋DEV-8（35）完全互斥，合計 `70 + 89 = 159` 項人工產品矩陣，再加原型 `231` 項等於 `390` 項 |

### 既有 `M=7253c900` 歷史結果保留（不得覆寫或回填）

- `UX4-UAT-DEV-7`（`UC-01`–`UC-07`，35 項）：`passed: 25`、`failed: 4`、`not_run: 6`
- `UX4-UAT-DEV-8`（`UC-08`–`UC-14`，35 項）：`passed: 31`、`failed: 1`、`not_run: 3`
- 五項已知產品失敗（核驗器與 390 項對帳器皆強制拒絕將其標記為 `passed`）：
  - `UC-01.return`
  - `UC-02.return`
  - `UC-06.entry`
  - `UC-06.recovered`
  - `UC-08.recovered`

## 離線驗證指令

```sh
node --check tools/ux4-uat-remaining-windows/operations.mjs
node --test tools/ux4-uat-remaining-windows/test_operations.mjs
node --test tools/ux4-uat-operations-windows/test_operations.mjs
node --test tools/ux4-uat-operations-uc08-14/test_operations.mjs
python3 -B -m py_compile tools/ux4-uat-remaining-windows/run_operations.py tools/ux4-uat-remaining-windows/test_receipt.py
python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v
```

## 嚴格核驗與 390 項全矩陣對帳

```sh
# 嚴格核驗（含 failed 或 browser!=0 則退出碼 1）
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --verify <evidence_dir> --sha256 "$RECEIPT_SHA" \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --runner-sha "$RUNNER_SHA" --uat-pr 120 --scope remaining-all

# 僅核對原件完整性（輸出 integrity_only=true, browser_pass=false，不得充當通過）
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --verify <evidence_dir> --sha256 "$RECEIPT_SHA" \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --runner-sha "$RUNNER_SHA" --uat-pr 120 --scope remaining-all --allow-item-failures

# 禁止任何 not_run（必要項目不得略過）
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --verify <evidence_dir> --sha256 "$RECEIPT_SHA" --scope remaining-all --reject-not-run

# 390 項全矩陣對帳並產出逐 ID 報告
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --reconcile-matrix \
  --batch <dev7_receipt_or_dir> \
  --batch <dev8_receipt_or_dir> \
  --batch <remaining_receipt_or_dir> \
  --batch <prototype_receipt_or_dir> \
  --require-complete-390 \
  --report-json /tmp/ux4-matrix-390.json \
  --report-md /tmp/ux4-matrix-390.md
```

## 驗收邊界分列

- **合成驗收（本工具範圍）**：僅於代管 `windows-latest` 有畫面 Microsoft Edge 與本機 `127.0.0.1` 合成世界操作，不等於實體人員桌面驗收。
- **真實外部接線（尚未完成）**：LegendFlow、Pantheon、Agora/Servant、PSP／銀行、AML、憑證簽章等正式外部 provider 接線仍屬獨立缺口。
- **法遵與公司正式核定（尚未完成）**：定價、S01–S07 規則、AML 門檻、獎金與會計政策等 `TBD` 項目待公司正式核定。

> 註：Commit A 實機執行結果將於代管 Windows Edge 跑完後補入 Commit B 紀錄區。
