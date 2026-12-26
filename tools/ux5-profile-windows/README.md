# UX5-PROFILE-DEV-14：代管 Windows Edge 收證工具（S00.2 / S01.1 / S01.2）

- 原卡：`UX5-PROFILE`（本工具只收證，不修改產品、不改原卡候選或合併紀錄；合併後由 `Claude` 獨審與 `Claude2` 核對收據是否對應 `8bc154624188388ec47adf48dc0da7a42c115e99` 再決定可登錄的驗收項目）。
- 受測產品固定版本：`8bc154624188388ec47adf48dc0da7a42c115e99`（獨立 checkout 至 `product/`，與工具版本 `tool/` 分開核對與記錄）。
- 收據格式：`UX5-Profile-Windows/1`（1440×900 視窗、僅限 `msedge`、僅用內建合成身分與 `127.0.0.1`）。
- 規格來源：`440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/text/` 之 `UC_01.txt`、`S00_2.txt`、`S01_1.txt`、`S01_2.txt` 與 PR #558 差異表及驗證紀錄。

## 斷言與截圖雙向綁定、逐項封存失敗與嚴格版本檢查

- **斷言—視窗—截圖關聯**：`captureRegion` 先將具體區塊／元素捲入 1440×900 視窗並截圖取得 `{ file, sha256 }`；每筆 DOM 斷言皆具唯一 `id`、非寬鬆 `target`（禁止 `main`/`body`/`html`/`document`）、`viewport_check_id` 與 `screenshot: { file, sha256 }`，且對應的 `viewport_check` 必須反向列出 `assertion_ids` 與 `screenshot_sha256`。跨屏內容各自收圖（`extra-*.png`）。JS 與 Python 驗證器同步驗證此雙向關聯及項目截圖歸屬。
- **逐項捕捉失敗且先寫完整 14 項收據**：`runItem` 會等待回應監聽完成並保存原始請求（含 `request_body`、`if_match`）與寫入或錯誤回應（`response_body`）。`finalizeItemRecord` 會把非預期 4xx/5xx 寫入、缺 `request_body`、缺 `If-Match`、缺版本或斷言關聯錯誤降級為該項 `failed` 並保留第一個失敗斷言與缺欄原件（不補假值）。`finalizeAndWriteBundle` 與 Python `build_and_write_receipt` 一律先寫出完整 14 項 `profile.json` 與 `receipt.json` 並印出 `Profile Receipt SHA-256`，再執行驗證並於有失敗時回傳非零退出碼。
- **移除版本預設補值**：新增 `extractStrictVersion` 與 `assignOriginalIdsWithVersion`，移除所有 `?? 1`、`?? 2` 補值；缺值或非正整數版本時不寫入假版本，照實記錄失敗並保留缺欄原件。
- **`本人驗證依據` 產品缺陷斷言**：在 `S01.2.identity_unresolved` 判定 `request_changes`（無人補件）後，嚴格斷言 `本人驗證依據` 欄位維持「尚未提供，目前只有聯絡資料相同的提示」，不得顯示聯絡線索證據 ID。固定舊產品 `8bc15462` 因 `MergeCase.contact_hint_only` 缺陷預期將此項記為 `failed`（`defect_classification: "product"`），保留失敗原件交 `UX5-PROFILE` 修正，本工具不放寬斷言、不改產品。

## 兩段式推行

- **Stage A（已完成）**：建立工具架構、收據驗證器、負例測試與 workflow；於代管 Windows Edge 執行 run `51838109325`（SHA `2997b1c8`，`scope=s01-1-reviewable`），定位 `submitQuestionnaire` 上傳 `consentAsset` 時 `customer_id: null` 之夾具問題。
- **Stage B（PR #590 退修強化）**：先經正式 `POST /api/v1/customers` 建立客戶再上傳含 `customer_id` 之同意證據，擴展至全部 14 項狀態（預設 `scope=full`），並依 `Claude` 退修意見補齊阻擋 1–3（斷言與截圖雙向綁定、逐項封存失敗與先寫 14 項收據、移除版本預設值）與 `本人驗證依據` 欄位斷言。不得沿用舊 7 項成功或舊 run `51842320402` 的 13 項 `passed` 宣稱驗收通過。

## 14 項狀態與正式觸發入口

| ID | 畫面與專屬狀態 | 角色 | 正式觸發入口與資料來源 |
| --- | --- | --- | --- |
| `S00.2.multi_contract` | S00.2 多契約並行 | `cms-operator`, `contract-operator` | 由正式 HTTP seed 建立兩份 effective 契約，開啟 `#/customers/{id}` 核對兩筆獨立契約 ID，並切換契約作業員開啟原契約（`customer.version` 取自實際 API 回應） |
| `S00.2.restricted_processing` | S00.2 限制處理中 | `cms-operator` | `POST /api/v1/customers` 建立合成客戶後開啟 `#/customers/{id}`；repo 無正式 API／事件將 `customer.status` 設為 `restricted`/`blocked`，標記 `not_run` 並記錄實際畫面與缺件 |
| `S00.2.stale_data` | S00.2 資料過期 | `cms-operator` | 既有通過 KYC 之客戶經正式 webhook 入口送入未核對網站收件，開啟 `#/customers/{id}` 核對 `資料過期` 與投資 Profile 摘要 |
| `S00.2.suspected_duplicate` | S00.2 身份疑似重複 | `cms-supervisor` | 兩組不同 subject 但共用合成電話之 proof 經正式 webhook 送入，開啟 `#/customers/{id}` 核對提示與覆核案按鈕（不自動合併） |
| `S01.1.reviewable` | S01.1 可核對 | `cms-operator` | 正式 webhook 送入完整問卷、可讀附件與授權，從 `#/customers/{id}?registrations` 開啟收件 → 按「開始核對」→ 逐區塊截圖核對後按「完成本次核對」(`POST .../reviews` 201) |
| `S01.1.no_pending` | S01.1 無待核對項目 | `cms-operator` | 前一項核對完成後於 `#/customers/{id}?registrations` 切換篩選 `awaiting_review` 與 `checked`（`version` 取自實際列表 API 回應） |
| `S01.1.unreadable_document` | S01.1 文件不可讀 | `cms-operator` | 正式 webhook 送入引用不存在附件 UUID 之收件，確認阻擋索件並按「轉同步調查」(`POST .../sync-investigations`) |
| `S01.1.insufficient_permission` | S01.1 權限不足 | `finance-operator`, `cms-supervisor` | 無權角色手動查詢收件（`GET` 回 `403` 拒讀且不洩漏原始答案）；唯讀覆核角色 `cms-supervisor` 開啟工作區時四項操作全停用且無意見輸入欄 |
| `S01.1.version_updated` | S01.1 資料版本已更新 | `cms-operator` | 核對 v1 填寫意見草稿後，經正式 webhook 送入 v2，送出舊版結論取得預期 `412`，重載比較差異並確認草稿保留 |
| `S01.2.pending_submit` | S01.2 待送出 | `cms-operator` | 勾選題目後按「帶入更正要求」開啟抽屜，逐區塊收圖分填對客原因與內部註記並確認預覽／確認視窗不含內部註記，再實際送出 (`POST .../correction-requests` 202) |
| `S01.2.open_request_exists` | S01.2 已有未結要求 | `cms-operator` | 承接上一項未結要求，驗證「帶入更正要求」停用並實際送出「補充原更正要求」(`POST .../correction-requests` 202，含 `supplements_request_id`) |
| `S01.2.customer_returned_new_version` | S01.2 客戶回傳新版 | `cms-operator` | 經正式 webhook 送入 v2 更正版，比較新舊差異後完成核對並確認 2 筆更正要求結案 |
| `S01.2.identity_unresolved` | S01.2 身分仍無法確定 | `cms-supervisor`, `cms-operator` | 開啟疑似重複覆核案，確認核准合併停用與判定前 `本人驗證依據` 為空，實際送出 `request_changes` (`POST /customer-merges/{id}/decision` 200)，確認雙主檔未合併並嚴格斷言判定後 `本人驗證依據` 不得顯示聯絡線索證據 ID（固定舊產品 `8bc15462` 預期 `failed`） |
| `S01.2.notification_pending` | S01.2 通知結果待查 | `cms-operator` | **排最後**：切換外部合成 provider `LocalLegendFlowCorrectionAdapter.failure_mode = "timeout"`（不寄出通知、不改寫 M01 StoreState），實際送出更正要求並確認畫面顯示 `通知結果待查` 與更正要求區禁止補充 |

## 負例測試覆蓋

`node --test tools/ux5-profile-windows/test_profile.mjs` 涵蓋：
- 既有負例：缺項、重複項、非預期項、純 API `passed`、錯 SHA、損毀 PNG、錯誤尺寸 PNG、多餘未引用 PNG、跨輪拼接、`--allow-item-failures` 與 `apply_correction_adapter_mode`。
- 新增五組對照負例（證明 JS 與 Python 皆拒絕 `passed`，且 `finalizeAndWriteBundle` + `build_and_write_receipt` 仍產出完整 14 項 `profile.json` 與 `receipt.json`、保留缺欄原件、嚴格 `--verify` 失敗）：
  1. 刪除必要 viewport check（即使仍有其他 viewport check 留存）
  2. 斷言與截圖錯配（截圖檔名／摘要錯配、`assertion_ids` 未列、跨項目截圖引用）
  3. 額外寫入 422
  4. 缺 `If-Match`（保留缺欄原件於 `failed` 項）
  5. 缺版本（禁止 `?? 1`/`?? 2` 補值，保留缺欄原件於 `failed` 項）
- 寬鬆目標（`target: "main"`）拒絕測試。

## 合成環境與邊界

- 註冊、改版與客戶回傳新版一律經正式 HTTP 收件入口（`POST /api/v1/webhooks/legendflow/registrations`，身分 `legendflow-adapter`）送入。
- 工具不直接修改 M01 `StoreState` 或資料庫。`provider-control` 僅允許切換 `LocalLegendFlowCorrectionAdapter` 之 `failure_mode`（`None` / `"timeout"` / `"unknown"`），且會核對 `tenant_id` 與 `is_fake is True`。
- 截圖與收據僅上傳為 GitHub Actions workflow artifact，不提交至 Git。

## 本機檢查（不在 VM 啟動瀏覽器或伺服器）

```bash
node --check tools/ux5-profile-windows/profile.mjs
python3 -B -m py_compile tools/ux5-profile-windows/run_profile.py
node --test tools/ux5-profile-windows/test_profile.mjs
python3 -B -c "import yaml; yaml.safe_load(open('.github/workflows/ux5-profile-windows.yml', encoding='utf-8'))"
git diff --check origin/dev...HEAD
python3 -B scripts/check_public_repository.py
```

## 離線收據核對

```bash
python3 -B tools/ux5-profile-windows/run_profile.py \
  --verify \
  --output <artifact-evidence-dir> \
  --product-sha 8bc154624188388ec47adf48dc0da7a42c115e99 \
  --tool-sha <tool-full-sha> \
  --scope <s01-1-reviewable|full> \
  --sha256 <console-receipt-sha256>
```

若要只驗證收據完整性而允許內含 `failed` 項目（保留產品缺陷證據），可加上 `--allow-item-failures`。
