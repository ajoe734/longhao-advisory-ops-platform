# UX5-OPS Windows 驗收收證工具

本工具屬於 `UX5-OPS` 的可獨立開發子任務 `UX5-OPS-DEV-30`，供 Windows Edge 1440×900 繁體中文（`zh-TW`、`Asia/Taipei`）預跑與正式收證使用。僅使用合成測試身分、fake channel 與本機回環位址（`127.0.0.1`），本 VM 不啟動瀏覽器或服務，也不與其他共享環境並行。

## 工作流觸發與安全邊界

[`.github/workflows/ux5-ops-windows.yml`](../../.github/workflows/ux5-ops-windows.yml) 具備兩種觸發方式：

- **同庫 PR（預跑）**：對 `dev` 的 `pull_request`（`paths` 限本工作流與 `tools/ux5-ops-windows/**`，且限同庫 PR `head.repo.full_name == github.repository`）。`PRODUCT_SHA` 固定為 `7f6a5ce403f11a540ae6f7ed5ec7c5f29bafea70`（安裝前核對為 `origin/dev` 祖先），`TOOL_SHA` 取 `github.event.pull_request.head.sha`（不可用合併暫存提交）。
- **手動派送（正式收證）**：保留 `workflow_dispatch`，`product_sha` 輸入完整 `dev` 合併 SHA（未來退款換鍵修正合併後，可對同一共同版本派送，允許 `PRODUCT_SHA == TOOL_SHA`）。
- **權限與隔離**：僅 `permissions: contents: read`，所有 Actions 固定完整 SHA，不使用 secrets，設定 `concurrency: ux5-ops-windows`（`cancel-in-progress: false`）。合成 API 套件安裝於 `product` checkout 之外，執行期檔案寫入暫存目錄，收證前後皆核對 `product` 與 `tool` 乾淨且 HEAD 與預期 SHA 一致。

## 離線檢查與產物重驗

下列離線命令只驗證寫入防線、錯誤分類、跨語言清單一致性與收據防竄改校驗，不啟動瀏覽器或服務：

```sh
node --test tools/ux5-ops-windows/test_ops.mjs
python3 -B tools/ux5-ops-windows/test_receipt.py
```

下載 `ux5-ops-<run_id>-<attempt>` 後，從同一 run 的 `console.txt`（或工作流日誌）取得 `OPS receipt SHA-256` 作為 `$CONSOLE_SHA256`，以相同工具 SHA 執行獨立重驗：

```sh
python3 -B tools/ux5-ops-windows/run_ops.py verify \
  --output "$OUT/evidence" \
  --product-sha "$PRODUCT_SHA" --tool-sha "$TOOL_SHA" \
  --run "$RUN" --attempt "$ATTEMPT" --sha256 "$CONSOLE_SHA256"
```

## 完整性、判決與版本綁定

- **`ops.mjs` 逐組隔離執行**：七組操作（[journeys.mjs](../../apps/admin/tests/ux5/UX5-OPS/journeys.mjs)）各自使用獨立 browser context，遇錯即保存該組軌跡與失敗截圖並繼續執行後續各組。錯誤分為三類：
  - `product_failure`（`AssertionError`、`ProductViolationError`）：記為 `failed`，保存失敗截圖。
  - `journey_timeout`（瀏覽器仍連線且於 `exercise` 階段發生的操作等待 `TimeoutError`，例如 `page.waitForResponse`、`locator.waitFor`／`click`）：原因尚待定位，記為 `failed` 並保存失敗截圖，未命中登記項時仍回傳退出碼 `1`，不得直接混標為產品缺陷。
  - `tool_error`（建立 context／開頁／導覽 `page.goto`／截圖 `page.screenshot`／`evaluate`／`boundingBox` 等工具動作逾時、瀏覽器或連線中斷、未分類逾時與其他例外）：一律記為 `not_run`，回傳退出碼 `2`。
- **`run_ops.py` 完整性與產品判決分離**：
  - 退出碼 `0`：完整性通過（含核對收據內 `known_defects` 與校驗器 `KNOWN_DEFECTS` 完全一致），且七組皆 `passed` 或僅命中已附最小重現並嚴格限定範圍的登記缺陷（收據中仍保留 `status: "failed"` 與 `verdict: "failed"`，絕不改寫為通過；輸出包含 `registered_attributions` 標示歸因 `journey_script`／`product`）。
  - 退出碼 `1`：完整性通過，但存在未登記的產品失敗／操作等待逾時（或不符合登記範圍條件的失敗）。
  - 退出碼 `2`：完整性、防竄改或工具錯誤（含 `not_run`、`tool_error`、`known_defects` 缺失或不一致、缺組、缺圖、PNG 尺寸／CRC／scanline 錯誤、多餘未綁定截圖、摘要不符、混版、重複 JSON key、把 `failed` 改為 `passed` 等）。
- **`journeys.mjs` 版本核對**：`ops.mjs` 自工具 checkout 載入 `journeys.mjs`，`run_ops.py` 同時計算工具與產品兩份檔案的 SHA-256 寫入 `receipt.json` 的 `journeys` 區塊（`loaded_from`、`source_sha`、`tool_sha256`、`product_sha256`、`same_as_product`），不一致時不可宣稱同版。

## PR #769 預跑實證（2026-12-31，run `53029504058`）

本表紀錄修正 F1–F4 後的實機 Windows Edge 預跑原件（工具版 `1e42b060b7330411f064eb2fc85b3f25395a248f`）。先前 run `53009020499`（`c074bf57`）與 run `53009901473`（`36369fd9`）為初版預跑；最終 PR head 提交的同版執行紀錄、產物名稱與 `quick-checks` 狀態另記於 PR #769 與任務交接。

| 項目 | 實測值 |
| --- | --- |
| `product_sha` | `7f6a5ce403f11a540ae6f7ed5ec7c5f29bafea70`（已核對為 `origin/dev` 祖先） |
| `tool_sha` | `1e42b060b7330411f064eb2fc85b3f25395a248f` |
| `run` / `attempt` | `53029504058` / `1` |
| 產物名稱 | `ux5-ops-53029504058-1` |
| 收據 SHA-256（日誌） | `a78caa94d46d3667157bada21503e26a50c7e4cc3ab4da3c8b32ca8830c6c8f6` |
| 瀏覽器與視口 | `win32` Microsoft Edge `159.0.4402.55`，`1440×900`，`zh-TW`，`Asia/Taipei` |
| `journeys.mjs` 核對 | `same_as_product: true`（兩份 SHA-256 皆為 `1c98ad3ff1d32b607e00d6beb2a911e43ae7089071763753bffcc8a8aee9af2c`） |
| 總計 | `passed: 6`、`failed: 1`、`not_run: 0`、`tool_errors: []`、`registered: ['vendor']`、`registered_attributions: {'vendor': 'journey_script'}`、`unregistered: []` |

### 七組操作判決

| 操作組 | 狀態 | 截圖／原件 | 寫入動作與重點證據 |
| --- | --- | --- | --- |
| `denied` | `passed` | `denied-0.png`–`denied-2.png` | 0 筆寫入；依序保留恢復清單、資安事件清單、個資請求三張拒絕畫面 |
| `delivery` | `passed` | `delivery-0.png`–`delivery-2.png`、`provider.json` | `query_original`、`close`；`original_lookups: 1, sends: 0, reference: "synthetic-ops-original"` |
| `vendor` | `failed` | `vendor-0.png`–`vendor-1.png`、`vendor-failure.png` | `submit`、`approve`；`step_index: 2`、`blocked_reasons: []`、`failure.kind: "journey_timeout"`、`failure.name: "TimeoutError"`（`page.waitForResponse` 逾時；詳見下方定位，歸因 `journey_script`） |
| `incident` | `passed` | `incident-0.png`–`incident-1.png` | `assess`、`contain`、`preserve`；保留原圍堵與新範圍待補 |
| `privacy` | `passed` | `privacy-0.png`–`privacy-1.png` | `receive`、`refresh`；更正待評估 |
| `returned` | `passed` | `returned-0.png`–`returned-1.png` | `request`、`return`；退回補正 v2 |
| `drill` | `passed` | `drill-0.png`–`drill-8.png` | `request`、`approve`、`run`、`request`、`approve`、`run`、`verify`；保留失敗批次完整性不符、目標未核定與異人驗證通過 |

### `vendor` 失敗定位（`UX5-OPS-JOURNEYS-VENDOR-ELIGIBILITY`）

- **性質**：`apps/admin/tests/ux5/UX5-OPS/journeys.mjs:82` 的操作腳本遺漏（`attribution: "journey_script"`），**不是**產品缺陷。
- **依據**：`apps/admin/src/features/recovery/VendorGovernanceWorkbench.tsx:84,347-349` 規定 `approved` 狀態須先點擊「查核本版取用資格」使 `eligible === true`，才會顯示「啟動退出查證」按鈕（`tests/modules/recovery/ux5-governance-queues.test.mjs:175` 已涵蓋此步驟）。`journeys.mjs` 略過該點擊，導致 `waitForResponse` 在 30 秒後逾時；`vendor-failure.png` 確認畫面已正確渲染「已核定 · v2」與「取用資格尚未查核」。
- **處理**：`journeys.mjs` 不在 `UX5-OPS-DEV-30` 的六檔寫入範圍內，故不改動腳本、亦不在 `ops.mjs` 繞過。`run_ops.py` 的 `KNOWN_DEFECTS["vendor"]` 嚴格要求 `blocked_reasons == []`、`journeys_sha256`、`failure_kind="journey_timeout"`、`failure_name="TimeoutError"`、`step_index=2`、`step_labels=["待異人核定 · v1", "已核定 · v2"]`、`writes_actions=["submit", "approve"]` 與精確對應 `page.waitForResponse` 等待 `"response"` 逾時的 `message_pattern`，並核對收據內 `known_defects` 與校驗器完全一致；`verify` 輸出 `registered_attributions`（`journey_script`）。收據維持 `status: "failed"` 與 `verdict: "failed"`，任何條件不符的失敗仍會回傳退出碼 `1`。

## 接回 `UX5-OPS` 與限制

- **本次僅為預跑**：不登錄母卡 `UX5-OPS` 的 `operational_acceptance_sha` 或 `ux_v5_acceptance_report`。
- **正式手動派送前置項**：
  1. 待 `UX5-REFUND` 還原後換付款鍵重複退款缺陷修正並合併。
  2. 在 `apps/admin/tests/ux5/UX5-OPS/journeys.mjs:82` 的 `vendor` `begin_exit` 步驟前補點擊「查核本版取用資格」（`GET` 查核）。
  3. 兩項合併進 `dev` 後，再以同一共同版本手動派送 `workflow_dispatch` 進行正式收證。
- **仍待外部條件與限制**：角色、保存期限、備援目標與通報政策仍待具名核定（TBD）。人工仍須逐張確認 1440×900 畫面文字、遮蔽（`.identity`）、操作結果與裁切。這些截圖不證明 PostgreSQL 還原、實際出款或外部供應商整合成功。
