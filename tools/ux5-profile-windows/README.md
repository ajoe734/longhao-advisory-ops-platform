# UX5-PROFILE-DEV-14：代管 Windows Edge 收證工具（S00.2 / S01.1 / S01.2）

- 原卡：`UX5-PROFILE`（本工具只收證，不修改產品、不改原卡候選或合併紀錄；合併後由 `Claude2` 核對收據是否對應 `8bc154624188388ec47adf48dc0da7a42c115e99` 再決定可登錄的驗收項目）。
- 受測產品固定版本：`8bc154624188388ec47adf48dc0da7a42c115e99`（獨立 checkout 至 `product/`，與工具版本 `tool/` 分開核對與記錄）。
- 收據格式：`UX5-Profile-Windows/1`（1440×900 視窗、僅限 `msedge`、僅用內建合成身分與 `127.0.0.1`）。
- 規格來源：`440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/text/` 之 `UC_01.txt`、`S00_2.txt`、`S01_1.txt`、`S01_2.txt` 與 PR #558 差異表及驗證紀錄。

## 兩段式推行

- **Stage A（已完成）**：建立工具架構、收據驗證器、負例測試與 workflow；於代管 Windows Edge 執行 run `51838109325`（SHA `2997b1c8`，`scope=s01-1-reviewable`），確認雙 checkout、`Microsoft Edge 159.0.4402.55` 1440×900 收據與失敗仍上傳原件運作正常，並定位 `submitQuestionnaire` 上傳 `consentAsset` 時 `customer_id: null` 導致 `consent_evidence_unverified` 之夾具問題。
- **Stage B（本輪）**：修正夾具先經正式 `POST /api/v1/customers` 建立客戶再上傳含 `customer_id` 之同意證據，並擴展至全部 14 項狀態，預設 `scope=full`，完成同輪單一合成環境收證。

## 14 項狀態與正式觸發入口

| ID | 畫面與專屬狀態 | 角色 | 正式觸發入口與資料來源 |
| --- | --- | --- | --- |
| `S00.2.multi_contract` | S00.2 多契約並行 | `cms-operator`, `contract-operator` | 由正式 HTTP seed 建立兩份 effective 契約，開啟 `#/customers/{id}` 核對兩筆獨立契約 ID，並切換契約作業員開啟原契約 |
| `S00.2.restricted_processing` | S00.2 限制處理中 | `cms-operator` | `POST /api/v1/customers` 建立合成客戶後開啟 `#/customers/{id}`；repo 無正式 API／事件將 `customer.status` 設為 `restricted`/`blocked`，預計標記 `not_run` 並記錄實際畫面與缺件 |
| `S00.2.stale_data` | S00.2 資料過期 | `cms-operator` | 既有通過 KYC 之客戶經正式 webhook 入口送入未核對網站收件，開啟 `#/customers/{id}` 核對 `資料過期` 與投資 Profile 摘要 |
| `S00.2.suspected_duplicate` | S00.2 身份疑似重複 | `cms-supervisor` | 兩組不同 subject 但共用合成電話之 proof 經正式 webhook 送入，開啟 `#/customers/{id}` 核對提示與覆核案按鈕（不自動合併） |
| `S01.1.reviewable` | S01.1 可核對 | `cms-operator` | 正式 webhook 送入完整問卷、可讀附件與授權，從 `#/customers/{id}?registrations` 開啟收件 → 按「開始核對」→ 核對後按「完成本次核對」(`POST .../reviews` 201) |
| `S01.1.no_pending` | S01.1 無待核對項目 | `cms-operator` | 前一項核對完成後於 `#/customers/{id}?registrations` 切換篩選 `awaiting_review` 與 `checked` |
| `S01.1.unreadable_document` | S01.1 文件不可讀 | `cms-operator` | 正式 webhook 送入引用不存在附件 UUID 之收件，確認阻擋索件並按「轉同步調查」(`POST .../sync-investigations`) |
| `S01.1.insufficient_permission` | S01.1 權限不足 | `finance-operator`, `cms-supervisor` | 無權角色手動查詢收件（`GET` 回 `403` 拒讀且不洩漏原始答案）；唯讀覆核角色 `cms-supervisor` 開啟工作區時四項操作全停用且無意見輸入欄（註：內建 `platform-admin` 同時具備 `internal_auditor`，依 `_ANSWER_READERS` 可讀答案） |
| `S01.1.version_updated` | S01.1 資料版本已更新 | `cms-operator` | 核對 v1 填寫意見草稿後，經正式 webhook 送入 v2，送出舊版結論取得預期 `412`，重載比較差異並確認草稿保留 |
| `S01.2.pending_submit` | S01.2 待送出 | `cms-operator` | 勾選題目後按「帶入更正要求」開啟抽屜，分填對客原因與內部註記並確認預覽／確認視窗不含內部註記，再實際送出 (`POST .../correction-requests` 202) |
| `S01.2.open_request_exists` | S01.2 已有未結要求 | `cms-operator` | 承接上一項未結要求，驗證「帶入更正要求」停用並實際送出「補充原更正要求」(`POST .../correction-requests` 202，含 `supplements_request_id`) |
| `S01.2.customer_returned_new_version` | S01.2 客戶回傳新版 | `cms-operator` | 經正式 webhook 送入 v2 更正版，比較新舊差異後完成核對並確認 2 筆更正要求結案 |
| `S01.2.identity_unresolved` | S01.2 身分仍無法確定 | `cms-supervisor`, `cms-operator` | 開啟疑似重複覆核案，確認核准合併停用，實際送出 `request_changes` (`POST /customer-merges/{id}/decision` 200)，確認雙主檔皆未合併 |
| `S01.2.notification_pending` | S01.2 通知結果待查 | `cms-operator` | **排最後**：切換外部合成 provider `LocalLegendFlowCorrectionAdapter.failure_mode = "timeout"`（不寄出通知、不改寫 M01 StoreState），實際送出更正要求並確認畫面顯示 `通知結果待查` 與禁止補充 |

## 合成環境與邊界

- 註冊、改版與客戶回傳新版一律經正式 HTTP 收件入口（`POST /api/v1/webhooks/legendflow/registrations`，身分 `legendflow-adapter`）送入。
- 工具不直接修改 M01 `StoreState` 或資料庫。`provider-control` 僅允許切換 `LocalLegendFlowCorrectionAdapter` 之 `failure_mode`（`None` / `"timeout"` / `"unknown"`），且會核對 `tenant_id` 與 `is_fake is True`。
- 預期值來自測試自身送入的獨立合成資料與契約常數，不拿回應比對由它畫出的畫面。
- 截圖與收據僅上傳為 GitHub Actions workflow artifact，不提交至 Git。

## 本機檢查（不在 VM 啟動瀏覽器或伺服器）

```bash
node --check tools/ux5-profile-windows/profile.mjs
python3 -B -m py_compile tools/ux5-profile-windows/run_profile.py
node --test tools/ux5-profile-windows/test_profile.mjs
python3 -B -c "import yaml; yaml.safe_load(open('.github/workflows/ux5-profile-windows.yml', encoding='utf-8'))"
git diff --check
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
