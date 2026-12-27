# UX5 全範圍證據索引與原件匯入校驗工具（`UX5-UAT-DEV-24`）

本工具接回母卡 [UX5-UAT](../../project/ux-v5-workpackets/UX5-UAT.md)（W01–W05），直接沿用既有官方校驗器 [tests/e2e/ux5_uat/receipt.py](../../tests/e2e/ux5_uat/receipt.py) 的 355 列 ledger、設計來源 SHA 固定與原件重建規則，新增獨立的證據索引、原件匯入校驗、負向測試與驗收缺口對照輸出。

**不修改** `tests/e2e/ux5_uat/run.py`、`receipt.py`、CI 工作流程、產品程式或其他任務的測試；**不代行**母卡兩項正式驗收（`operational_acceptance_sha`、`ux_v5_acceptance_report`）。

## 檔案與產物

| 路徑 | 用途 |
| --- | --- |
| [build_index.py](build_index.py) | 載入官方 355 列 ledger、匯入並以對應 `tool_sha` 的 `receipt.py` 實跑核實原件、輸出 `coverage-index.json`、進行原件重驗或離線結構檢查與產生確定性 Markdown 缺口表 |
| [test_index.py](test_index.py) | 以隔離暫存 git repo 與真實 `receipt.py` 執行正向多版本／多輪分離、全部負向拒絕與 Codex2 退修回歸測試（不 mock 被驗證邏輯） |
| [coverage-index.json](../../project/ux-v5-evidence/UX5-UAT/coverage-index.json) | 由真實可讀 CI 原件（Runs `52059164556` 與 `51761435621`）匯入產生之全範圍索引與缺件表 |
| [project/verification.md](../../project/verification.md) | 工程交付、合併、產品驗收與外部未接線之四方分離總表、逐節點／雙軸 E2E、逐案例 288 列流程明細、60 畫面缺件與 §8 退修證據表 |

## 常用命令

於 repo 根目錄使用 Python 3.12（本 worktree 環境可直接使用 `python3`／`pytest`，canonical 根目錄亦提供 `.venv/bin/python`）：

```bash
PY=python3

# 1. 從 manifest 匯入真實可讀原件並產生 coverage-index.json（可選擇以 --base-sha 固定基準 commit）
"$PY" tools/ux5-coverage-index/build_index.py \
  --manifest path/to/evidence-manifest.json \
  --base-sha 423b9079a68d6175e3a73fc34d47acb5d93732ae \
  --output project/ux-v5-evidence/UX5-UAT/coverage-index.json

# 2a. 完整驗證（推薦）：以獨立 --manifest 與可讀原件重跑對應 tool_sha 的官方 receipt.py
#     可選加 --index-sha256 <64-hex> 與 --base-sha <40-hex> 驗證獨立 pin
"$PY" tools/ux5-coverage-index/build_index.py \
  --verify-index project/ux-v5-evidence/UX5-UAT/coverage-index.json \
  --manifest path/to/evidence-manifest.json \
  --index-sha256 "<64-char-sha256>" \
  --base-sha 423b9079a68d6175e3a73fc34d47acb5d93732ae
#     輸出: {"valid": true, "verification_mode": "originals_reverified", "structure_valid": true, "originals_verified": true, ...}

# 2b. 離線結構檢查（明確標示未核實原件，不輸出 valid=true）
"$PY" tools/ux5-coverage-index/build_index.py \
  --verify-index project/ux-v5-evidence/UX5-UAT/coverage-index.json \
  --structure-only
#     輸出: {"verification_mode": "structure_only_unverified_originals", "structure_valid": true, "originals_verified": false, "warning": "..."}

# 3a. 由已核實原件產生確定性 Markdown 對照表（無離線警告）
"$PY" tools/ux5-coverage-index/build_index.py \
  --render-markdown project/ux-v5-evidence/UX5-UAT/coverage-index.json \
  --manifest path/to/evidence-manifest.json

# 3b. 離線渲染 Markdown（頂部自動加入 > [!WARNING] 離線結構檢查未核實原件警語）
"$PY" tools/ux5-coverage-index/build_index.py \
  --render-markdown project/ux-v5-evidence/UX5-UAT/coverage-index.json \
  --structure-only

# 4. 執行負向、正向與退修回歸測試
pytest -p no:cacheprovider -q tools/ux5-coverage-index/test_index.py --tb=short
```

## 驗證與 CLI 模式嚴格區分

- `--verify-index` 與 `--render-markdown` **必須**明確指定 `--manifest <path>`（完整原件重驗）**或** `--structure-only`（離線結構檢查），兩者互斥；未指定或混用一律以 exit 2 拒絕。
- `--manifest`、`--output`、`--verify-index`、`--render-markdown` 須對應唯一模式，拒絕不適用組合（如在 build 模式傳 `--structure-only` 或 `--index-sha256`）。
- `--operational-acceptance-sha`、`--base-sha` 與 `--index-sha256` 在 verify／render／build 模式皆**實際執行核對**，絕不靜默忽略（例如對局部／多輪／多版本索引傳入 `--operational-acceptance-sha <40個0>` 一律回傳 exit 2）。
- 完整重驗模式執行：
  1. Top-level / run / observation / excluded source 封閉鍵值與版本檢查。
  2. 每輪 `run.selected` 與 `cases[].observations` 嚴格一對一對應、重算 `totals`／`executed_total`／`skipped_total`／`result`／`exit_code`。
  3. 負例輪次必為 `S00.1` 單選且不得為 `PASS`；`FAIL` 與因執行問題而 `BLOCKED` 皆為正式結果。
  4. 同輪防錯掛：核對每筆觀測的 `test_id`、`entry`、`scope` 與必要 `evidence_files` 鍵值（含 `*.json`／`*-world.json`／退款鏈三檔）。
  5. 由 ledger 與觀測完整重算 `by_product_sha`、全部 355 筆 `cases`（含 `gap.responsible_tasks`、`screen_gap_detail`、`journey_detail`、`side_effect_verification`）及 `gap_summary`（含 `screens.with_full_11_states_3_widths_keyboard_verified`）。
  6. 依 `--manifest` 呼叫各 `tool_sha` 暫存 checkout 之官方 `receipt.py` 完整重建索引並做封閉比對，任何摘要竄改（例如 `evidence_files.browser.json` 改為 64 個 0）皆遭拒絕。
- 離線 `--structure-only` 模式執行上述步驟 1–5，明確回傳 `verification_mode="structure_only_unverified_originals"`、`structure_valid=true`、`originals_verified=false`（不輸出 `valid=true`）。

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
- 單筆觀測之 `probe_revision_profile`、`observed_http_statuses`、`observed_assertions` 與 `observed_side_effect_controls` 依實際 `tool_sha`、`evidence_files`、`result` 與 `negative` 動態判定；未執行探測不掛載已驗證斷言，且 `4a331bb4` 唯讀 `S14.2` 不混用 `f4e9c65b` `service_flow` 或 `423b9079` `SERVICE_PATHS`。
- 副作用四分類（簽署、出款、交付、開通）逐類記錄，缺正式入口或計數證據者一律維持 `unverified`。
- `BLOCKED`（`executed=0`）、`FAIL` 與 `negative` 觀測與正向局部 `PASS` 嚴格分列：零實跑 `BLOCKED` 不計入 `with_verified_partial_observation`、不標記 `partial_probe_only_not_full_acceptance`，並保留 `blocked_reasons`。
- 負例只有在正式原因為 `completed-count` 時才是預期失敗（`negative_expected_fail`），並登錄筆數斷言與零寫入計數。其他原因記為 `negative_unexpected_fail`，不登錄斷言或副作用。
- 每筆畫面觀測另存 `width_results`，內容取自正式 trace 的 `checks`：

  | `result` | 意義 |
  | --- | --- |
  | `PASS`／`FAIL` | 正式校驗器已核對該寬度的結果 |
  | `INTERRUPTED` | `S15.2` 在該寬度中斷，整輪為 `BLOCKED` |
  | `UNVERIFIED` | trace 有該寬度，但正式校驗器因同輪失敗或中斷而未核實 |

  `screen_gap_detail.widths` 只列有實跑、trace 已到達且有該寬度畫面原件的項目，其餘原因寫入 `missing_width_notes`。
- 已註冊探測的 `BLOCKED` 只接受兩種來源：整輪執行問題（原因須與 `run.problem` 相同，且沒有原件），或 `S15.2` 中斷（須恰有 trace、world 與中斷寬度的截圖）。兩者都不計為實跑或已驗副作用。
- 60 個畫面逐一輸出 `screen_gap_detail`（寬度 1280/1440/1600、鍵盤斷言缺口、11 共用狀態、同版雙瀏覽器判定），嚴格區分 `hosted_ci` 與實體 Windows Edge（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／`UX4-UAT` 入口）；跨 `product_sha` 的 Chrome 與 hosted Edge 不合併為同版成對通過。
- Markdown §3.1 列出 7 條 E2E 逐節點／雙軸（含 `E2E-05` 終止權益軸與退款對帳軸）與例外恢復缺件；§4 逐案例輸出全部 288 列（89 正常 + 199 例外），每筆觀測含 `product_sha`、`tool_sha`、`run_id`、`channel`、`result`、`exec`/`skip`，不合併案例或輪次。

## 強制拒絕條件（負向邊界）

- **案例 ID 與 ledger 完整性**：缺列（非 355 列）、重複列、重複 JSON key、重複 `selected`／`run_id`／`label`、截短 ID（如 `UX5-UC-01-A-N0`、`S00`、`E2E-0`）、簡寫 flow group（如 `UC-01-A`）、同名前綴混淆（如 `S01.10`、`S00.10`、`UX5-UC-01-A-E010`）及以檔名推斷覆蓋。
- **版本與摘要綁定**：短 SHA、大寫 SHA、不存在 commit、`product_sha`／`tool_sha` 不符、`same_revision` 探測分離版本、`receipt_sha256` 或 `--index-sha256` 不符、PNG／`browser.json`／`effects-*.json` 被改寫、缺原件或 symlink。
- **已儲存索引竄改與同輪錯掛**：`FAIL` 改 `PASS`、刪觀測同步減計數、`evidence_files` 改 64 個 0（`--manifest` 拒絕且離線不回 `valid=true`）、竄改 `by_product_sha` 桶欄位、竄改 `gap_summary` 或 `gap.responsible_tasks`、同輪跨案例互換或錯掛觀測、竄改 `source_ref`／`label`／`verifier`、把非預期失敗改標為預期負例、改寫 `width_results`，或為 `BLOCKED` 附上無關原件。
- **略過與假 PASS**：任何 `skipped > 0`、`PASS` 但 `executed != 1`、瀏覽器 trace 頂層或任一 `checks` 項目含 `skip`/`skipped` 鍵（不論值為何，含 `S15.2` 中斷的 `BLOCKED` 收據）、偽造 `coverage="FULL"` 或 `acceptance="PASS"`。
- **非官方來源與混版拼接**：workflow 成功、pytest／Node 總測試數、預檢通過或非 `UX5-UAT/1` schema（例如 `UX5-Profile-Windows/1`）；對局部、負例、跨 `product_sha` 或跨 `run_id` 收據要求設定 `--operational-acceptance-sha` 一律拒絕。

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
