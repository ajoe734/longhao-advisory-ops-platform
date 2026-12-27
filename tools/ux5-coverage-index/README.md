# UX5 全範圍證據索引與原件匯入校驗工具（`UX5-UAT-DEV-24`）

本工具接回母卡 [UX5-UAT](../../project/ux-v5-workpackets/UX5-UAT.md)（W01–W05），直接沿用既有官方校驗器 [tests/e2e/ux5_uat/receipt.py](../../tests/e2e/ux5_uat/receipt.py) 的 355 列 ledger、設計來源 SHA 固定與原件重建規則，新增獨立的證據索引、原件匯入校驗、負向測試與驗收缺口對照輸出。

**不修改** `tests/e2e/ux5_uat/run.py`、`receipt.py`、CI 工作流程、產品程式或其他任務的測試；**不代行**母卡兩項正式驗收（`operational_acceptance_sha`、`ux_v5_acceptance_report`）。

## 檔案與產物

| 路徑 | 用途 |
| --- | --- |
| [build_index.py](build_index.py) | 載入官方 355 列 ledger、匯入並以對應 `tool_sha` 的 `receipt.py` 實跑核實原件、輸出 `coverage-index.json`、驗證已儲存索引與產生確定性 Markdown 缺口表 |
| [test_index.py](test_index.py) | 以隔離暫存 git repo 與真實 `receipt.py` 執行正向多版本／多輪分離與全部負向拒絕測試（不 mock 被驗證邏輯） |
| [coverage-index.json](../../project/ux-v5-evidence/UX5-UAT/coverage-index.json) | 由真實可讀 CI 原件（Runs `52059164556` 與 `51761435621`）匯入產生之全範圍索引與缺件表 |
| [project/verification.md](../../project/verification.md) | 工程交付、合併、產品驗收與外部未接線之四方分離總表與 7 E2E / 89 子流程 / 199 例外 / 60 畫面對照 |

## 常用命令

於 repo 根目錄使用 `.venv/bin/python`（Python 3.12）：

```bash
VENV_PY=.venv/bin/python

# 1. 從 manifest 匯入真實可讀原件並產生 coverage-index.json（可選擇以 --base-sha 固定基準 commit）
"$VENV_PY" tools/ux5-coverage-index/build_index.py \
  --manifest path/to/evidence-manifest.json \
  --base-sha 423b9079a68d6175e3a73fc34d47acb5d93732ae \
  --output project/ux-v5-evidence/UX5-UAT/coverage-index.json

# 2. 驗證已保存之 coverage-index.json（不變量、355 列完整性、防混版／防假 PASS）
"$VENV_PY" tools/ux5-coverage-index/build_index.py \
  --verify-index project/ux-v5-evidence/UX5-UAT/coverage-index.json

# 3. 由 coverage-index.json 產生確定性 Markdown 對照表
"$VENV_PY" tools/ux5-coverage-index/build_index.py \
  --render-markdown project/ux-v5-evidence/UX5-UAT/coverage-index.json

# 4. 執行負向與正向校驗測試
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: \
  "$VENV_PY" -m pytest -q tools/ux5-coverage-index/test_index.py --tb=short
```

## Manifest 格式

每筆 `receipts` 項目皆須提供完整 pin，並由工具於獨立暫存 detached checkout（對應其 `tool_sha`）內呼叫該版本的官方 `tests/e2e/ux5_uat/receipt.py` 進行 `binding`、`validate_selection` 與 `verify`：

```json
{
  "receipts": [
    {
      "label": "ci-52059164556-catalog",
      "source_ref": "gh-actions://ajoe734/longhao-advisory-ops-platform/runs/52059164556/artifacts/ux5-uat-52059164556-1/catalog",
      "folder": "/path/to/downloaded/catalog",
      "product_sha": "<40-char lowercase hex>",
      "tool_sha": "<40-char lowercase hex>",
      "run_id": "ci-52059164556-1-catalog",
      "channel": "chrome",
      "negative": false,
      "selected": ["S02.1"],
      "receipt_sha256": "<64-char lowercase hex from external run log>"
    }
  ],
  "excluded_non_official_sources": [
    {
      "source_ref": ".artifacts/ux5-profile-dev-14-590-1227/51880396998-1/receipt.json",
      "kind": "non_official_receipt_schema",
      "reason": "Schema is UX5-Profile-Windows/1, not UX5-UAT/1."
    }
  ]
}
```

- `source_ref` 必須可攜，禁止保存本機 `/home/...` 使用者目錄路徑。
- `--base-sha` 可指定完整 40 碼小寫基準 commit SHA 寫入 `index_base_sha`（預設 `HEAD`），避免重建索引時混入任務分支的中間 commit SHA。
- 355 筆案例皆明列 `formal_entry`、`executed_count`、`skipped_count`、`observed_product_shas`、`observed_tool_shas` 與 `evidence_locations`；未映射案例允許登錄官方 `receipt.py` 核實的 `BLOCKED`（`executed=0`），但任何 `PASS`／`FAIL` 或偽造觀測一律拒絕。
- 可重現命令（`reproducible_command`）會將案例 ID 的 `.` 轉為 `-`（例如 `S00.1` → `--run-id ux5-s00-1-01`），符合 `receipt.py` 的 `RUN_ID_RE` 規範。
- 歷史 `tool_sha`（如 `f4e9c65b...` 與 `4a331bb4...`）一律在暫存 worktree checkout 執行 `receipt.py`，不會切換活躍工作樹 HEAD。

## 強制拒絕條件（負向邊界）

- **案例 ID 與 ledger 完整性**：缺列（非 355 列）、重複列、重複 JSON key、重複 `selected`／`run_id`／`label`、截短 ID（如 `UX5-UC-01-A-N0`、`S00`、`E2E-0`）、簡寫 flow group（如 `UC-01-A`）、同名前綴混淆（如 `S01.10`、`S00.10`、`UX5-UC-01-A-E010`）及以檔名推斷覆蓋。
- **版本與摘要綁定**：短 SHA、大寫 SHA、不存在 commit、`product_sha`／`tool_sha` 不符、`same_revision` 探測分離版本、`receipt_sha256` 不符、PNG／`browser.json`／`effects-*.json` 被改寫、缺原件或 symlink。
- **略過與假 PASS**：任何 `skipped > 0`、`PASS` 但 `executed != 1`、瀏覽器 trace 含 `skip`/`skipped` 標記、偽造 `coverage="FULL"` 或 `acceptance="PASS"`。
- **非官方來源與混版拼接**：workflow 成功、pytest／Node 總測試數、預檢通過或非 `UX5-UAT/1` schema（例如實測確認拒絕 `UX5-Profile-Windows/1`）；對局部、負例、跨 `product_sha` 或跨 `run_id` 收據要求設定 `--operational-acceptance-sha` 一律拒絕。

## 重下載與重驗已索引之 CI 原件

目前 `coverage-index.json` 匯入兩組不同產品版本的真實可讀原件，兩者嚴格分列於 `by_product_sha`：

```bash
gh run download 52059164556 -R ajoe734/longhao-advisory-ops-platform \
  -n ux5-uat-52059164556-1 \
  -n ux5-refund-chrome-52059164556-1 \
  -n ux5-refund-msedge-52059164556-1 \
  -n ux5-diagnostics-chrome-52059164556-1 \
  -D /tmp/ux5-52059164556

gh run download 51761435621 -R ajoe734/longhao-advisory-ops-platform \
  -p 'ux5-uat-edge-*' \
  -D /tmp/ux5-51761435621
```

## 分工與母卡界線

- `UX5-LEDGER`：財務產品與共享整合測資修正（`S15.*`、`UC-15-*`）。
- `UX5-AUDIT-DEV-22`：UC-20 固定產品版雙瀏覽器十二列收證（`S20.*`、`UC-20-*`）。
- `UX5-UAT`：保留全部 23 項 `depends_on`、`operational_acceptance_sha` 與 `ux_v5_acceptance_report`。本工具完成**不代表**任何母卡或 E2E 流程正式通過。
