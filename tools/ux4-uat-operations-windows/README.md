# UX4-UAT 代管 Windows Edge 操作收證（UC-01 至 UC-07）

任務 `UX4-UAT-DEV-7`，成果接回原卡 `UX4-UAT`。**完成本卡不代表原卡 `UX4-UAT` 驗收通過。** 原卡 `UX4-UAT` 的候選、獨審、合併紀錄與兩項正式驗收保持不變；合併後由 Supervisor 以同一操作程式續派其餘 124 項操作，再處理 231 項原型導覽。

## 固定版本與環境揭露

| 項目 | 值 |
| --- | --- |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 收據格式 | `UX4-UAT-Operations-Windows/1`（獨立格式，不冒充 `UX4-UAT-Edge/2` `--manual` 收據，也不將 `smoke_only` 改成驗收通過） |
| 執行環境 | GitHub 代管 `windows-latest`（Windows Server 虛擬機、有畫面 Microsoft Edge Stable `159.0.4402.55`、`1440x900`、`zh-TW`），僅用合成身分與 `127.0.0.1`。**不是實體桌面，沒有人員在場操作。** |
| Workflow 安全 | 權限僅 `contents: read`，限同庫 PR，所有 actions 固定完整 SHA，不使用 secrets |

## 執行紀錄（已核驗基準 Run）

| 項目 | 結果 |
| --- | --- |
| Run／attempt | [51772762574](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51772762574)／1（提交 `b36d8ea6f9e716104daa167524da05636c3efc23`） |
| 主控台 Operations Receipt SHA-256 | `979b869c77be390cb8d94d4a0dd266913e0d997ac722c501467ef098be4e9b65` |
| `records.json` SHA-256 | `13329023166fb64fd0f8c5ebc0118e85c0015fd0395fc5c0708662188f0ab5e5` |
| 產物 | `ux4-uat-operations-windows-51772762574-1`（ID `17844265894`，保留至 `2027-03-25T10:46:29Z`，壓縮檔 SHA-256 `34f9b37d131e927994561b2180d81d616f2f44a9c01046a76c804c68e2c54fff`，共 60 張 PNG） |
| 35 項結果統計 | **`passed: 27`、`failed: 3`、`not_run: 5`** |
| 離線核驗（代管與本機） | `--verify --allow-item-failures` 退出 `0`；`images_verified: 60`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `1`（因 3 項產品缺陷 `failed`，依規工作失敗但仍上傳全部原件並續跑不受影響項目） |

> 更新本 README 與 `UC-06.recovered` 的 `ProductDefectError` 分類後會觸發新一輪 workflow。最終候選 SHA 對應的 run、attempt、主控台收據 SHA-256 與產物 ID 記錄於 PR #582 本文與交接訊息，避免無限更新 README 循環（比照 `tools/ux4-uat-replay-windows/README.md`）。

## 35 項逐項結果（UC-01 至 UC-07）

執行順序採「先讀取與正向操作 → 再退回、撤回與失效 → `UC-07.exception`（X6 查原撤權）排最後」。

| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明／缺件／產品缺陷 |
| --- | --- | --- | --- | --- | --- |
| `UC-01.entry` | `passed` | `cms-operator` | `GET 200` | `UC-01.entry-before.png`, `UC-01.entry-after.png` | 查註冊事件 v2、問卷版本與雜湊、附件 `unreadable` |
| `UC-01.normal` | `passed` | `cms-operator` | `GET 200` | `UC-01.normal-before.png`, `UC-01.normal-after.png` | 客戶搜尋唯一歸戶（狀態 `prospect`），收件 ID 一致 |
| `UC-01.exception` | `passed` | `cms-operator` | `GET 200` | `UC-01.exception-before.png`, `UC-01.exception-after.png` | 重複聯絡未自動併戶，建立異人覆核且 `核准合併` 停用 |
| `UC-01.return` | `failed` | `cms-operator` | `GET 200, POST 202` | `UC-01.return-before.png`, `UC-01.return-after.png` | **產品缺陷（`UX4-PROFILE`）**：詳見下節 |
| `UC-01.recovered` | `not_run` | `cms-operator` | — | — | 管理端 F13 無 LegendFlow 註冊事件重送（webhook replay）操作介面；`POST /webhooks/legendflow/registrations` 為外部 `legendflow-adapter` 入口 |
| `UC-02.entry` | `passed` | `product-operator` | `GET 200` | `UC-02.entry-before.png`, `UC-02.entry-after.png` | 展開快照 v2 來源、風險、已驗證績效、揭露版次與來源引用 |
| `UC-02.normal` | `passed` | `product-operator, research-supervisor, compliance-reviewer` | `GET 200, POST 200` | `UC-02.normal-before.png`, `UC-02.normal-after.png` | 依序產品、研究、法遵三段核准，中間維持 `尚未上架`，終態 `已核准上架 v2` |
| `UC-02.exception` | `passed` | `product-operator` | `GET 200` | `UC-02.exception-before.png`, `UC-02.exception-after.png` | 快照 v1 為 `來源／績效隔離`、`performance_not_verified`、`尚未上架`、無操作鈕 |
| `UC-02.return` | `failed` | `compliance-reviewer` | `GET 200, POST 200` | `UC-02.return-before.png`, `UC-02.return-after.png` | **產品缺陷（`UX4-CATALOG`）**：詳見下節 |
| `UC-02.recovered` | `not_run` | `product-operator` | — | — | 同一合成環境僅預置 v1（隔離）與 v2（已退修），F02 無 Pantheon 新版 snapshot（v3）intake 入口，亦無前版已上架基準驗證暫停不回舊版 |
| `UC-03.entry` | `passed` | `suitability-reviewer` | `GET 200` | `UC-03.entry-before.png`, `UC-03.entry-after.png` | 評估為 `適合` 且與客戶評估 ID 相符 |
| `UC-03.normal` | `passed` | `suitability-reviewer, member-a` | `GET 200` | `UC-03.normal-before.png`, `UC-03.normal-after.png` | F03 兩筆合格模型無勾選框；F10 由 `member-a` 勾選兩筆合計 `2400.00 TWD` |
| `UC-03.exception` | `not_run` | `suitability-reviewer` | — | — | 同一合成環境只有單筆跨境排除模型，無 `suitability_denied` / `no_match` 全拒會員案；依規禁止把單筆排除當全拒 |
| `UC-03.return` | `passed` | `suitability-reviewer` | `GET 200, POST 200` | `UC-03.return-before.png`, `UC-03.return-after.png` | 請求釐清後顯示 `已登記釐清，補齊來源後可重新評估。` 且按鈕停用 |
| `UC-03.recovered` | `passed` | `suitability-reviewer` | `GET 200, POST 200` | `UC-03.recovered-before.png`, `UC-03.recovered-after.png` | 重新評估維持冪等，切回歷史評估保留原規則版與釐清紀錄 |
| `UC-04.entry` | `passed` | `member-a` | `GET 200` | `UC-04.entry-before.png`, `UC-04.entry-after.png` | 選擇兩項合資格模型合計 `2400.00 TWD` |
| `UC-04.normal` | `passed` | `member-a` | `GET 200` | `UC-04.normal-before.png`, `UC-04.normal-after.png` | 分查客簽已驗證、KYC/適合度/AML 通過、承接/生效/付款/權益分列 |
| `UC-04.exception` | `not_run` | `member-a` | — | — | 同一合成環境 `upgrade` 已同步完成（`acknowledged`），管理端無注入同步延遲控制入口 |
| `UC-04.return` | `passed` | `member-a, contract-operator` | `GET 200, POST 200, POST 201, POST 422` | `UC-04.return-before.png`, `UC-04.return-after.png` | 無效原契約 UUID 獲 422 提示保值；改正建草稿並撤回；原契約維持 `effective` |
| `UC-04.recovered` | `passed` | `member-a` | `GET 200` | `UC-04.recovered-before.png`, `UC-04.recovered-after.png` | 重新查詢確認 `synthetic-legendflow:<app_id>` 兩模型與原 `handoff` 一致 |
| `UC-05.entry` | `passed` | `analyst` | `GET 200` | `UC-05.entry-before.png`, `UC-05.entry-after.png` | 展開前後持倉快照，核對事件 ID 與 payload SHA-256 |
| `UC-05.normal` | `passed` | `analyst` | `GET 200` | `UC-05.normal-before.png`, `UC-05.normal-after.png` | 搜尋 `model.event` 唯一 1 列，`驗證收件` 時間線僅 1 筆 |
| `UC-05.exception` | `passed` | `analyst` | `GET 200` | `UC-05.exception-before.png`, `UC-05.exception-after.png` | `conflict.decision` 顯示 `異 hash 隔離中`、一般分析師無 `接手開案` 選項 |
| `UC-05.return` | `passed` | `analyst` | `GET 200, POST 200` | `UC-05.return-before.png`, `UC-05.return-after.png` | 待補證案退回來源後顯示 `已退回來源` 且時間線保留原因 |
| `UC-05.recovered` | `passed` | `research-supervisor` | `GET 200, POST 200` | `UC-05.recovered-before.png`, `UC-05.recovered-after.png` | 主管分別保留 `conflict.decision` 原文解隔離並重開 `return` 退件 |
| `UC-06.entry` | `passed` | `analyst` | `GET 200` | `UC-06.entry-before.png`, `UC-06.entry-after.png` | 從 `/reviews` 開啟受派稿並下載原檔，SHA-256 與來源一致 |
| `UC-06.normal` | `passed` | `analyst` | `GET 200, POST 201` | `UC-06.normal-before.png`, `UC-06.normal-after.png` | 上傳 UTF-8 v1 稿，新舊檔 SHA-256 不同且畫面可見摘要 |
| `UC-06.exception` | `passed` | `analyst-reviewer` | `GET 200, POST 412` | `UC-06.exception-before.png`, `UC-06.exception-after.png` | 雙分頁保留舊 ETag `"1"` 送審，實測 HTTP `412` 並顯示 `版次已更新，請重新核對後送出。` |
| `UC-06.return` | `passed` | `analyst-reviewer, analyst` | `GET 200, POST 201` | `UC-06.return-before.png`, `UC-06.return-after.png` | 退修 v1 保留原因，分析師另上傳修訂 v2 產生不同 SHA-256 |
| `UC-06.recovered` | `failed` | `analyst-reviewer, compliance-reviewer, analyst` | `GET 200, GET 403, POST 201, POST 422` | `UC-06.recovered-before.png`, `UC-06.recovered-after.png`（Run 51772762574 為 `-fail.png`） | **產品缺陷（`UX4-RESEARCH / M07`）**：詳見下節 |
| `UC-07.entry` | `passed` | `analyst` | `GET 200` | `UC-07.entry-before.png`, `UC-07.entry-after.png` | 預覽 `model.version` 精確雜湊與決策事件，已簽不可重簽 |
| `UC-07.normal` | `passed` | `service-agent, analyst-reviewer, delivery-operator` | `GET 200, GET 403` | `UC-07.normal-before.png`, `UC-07.normal-after.png` | 核對唯一發布、簽署與受眾快照、報告頁及對應逐會員交付 `已送達` |
| `UC-07.exception` | `passed` | `compliance-reviewer, analyst-reviewer` | `GET 200, GET 404, POST 404` | `UC-07.exception-before.png`, `UC-07.exception-after.png` | **最後執行**：X6 查詢原簽一次撤權回 `404` 無殘留、重讀版本 `404`，分析覆核員歷史仍在 |
| `UC-07.return` | `not_run` | `analyst-signer` | — | — | 本合成環境未預置未簽版之取消簽署／簽署失敗案件（依規不得推定通過） |
| `UC-07.recovered` | `passed` | `analyst-reviewer` | `GET 200` | `UC-07.recovered-before.png`, `UC-07.recovered-after.png` | 核對原筆 `signature_id`、`signed_file_sha256`、`bundle_manifest_sha256` 與版本狀態 `signed` |

## 固定受測版（`7253c900`）產品缺陷回報

本卡未修改任何產品碼，亦未放寬任何斷言。三項 `failed` 如下：

1. **`UC-01.return` — `UX4-PROFILE`**
   - 檔案：`apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx`
   - 失敗斷言：`POST /api/v1/legendflow/registrations/{id}/correction-requests` 回傳 `202`（含 `correction_request_id`）且原答案未覆寫，但畫面捨棄 `202` 回應，未顯示更正回執或 ID。
   - 後續 `dev` 修正提交：`2dadb61e`（`UX5-PROFILE-DEV`）／`b2431440`（`UX5-PROFILE-DEV-2`）。固定受測版仍記 `failed`。
2. **`UC-02.return` — `UX4-CATALOG`**
   - 檔案：`apps/admin/src/features/catalog/CatalogWorkbench.tsx`
   - 失敗斷言：`POST /api/v1/catalog/portfolios/{id}/reviews` 回傳 `200`（`listing_state=changes_requested`、`reason_code=source_or_description_correction`）且揭露版次保留，但畫面未顯示 `reviews` 紀錄或退修理由。
   - 後續 `dev` 修正提交：`8908fc66`（`UX5-CATALOG-DEV-3`）。固定受測版仍記 `failed`。
3. **`UC-06.recovered` — `UX4-RESEARCH / M07`**
   - 檔案：`apps/admin/src/screens/research.tsx`（`ReportVersionsScreen.freeze`）與 `apps/api/src/modules/report_signature/service.py`（`freeze_report_version` line 437 / 497）
   - 失敗斷言：`v3` 已獲專業與法遵雙覆核核准且「凍結此版本」按鈕已啟用，但點擊後送出 `required_review_ids: current.value.required_review_ids`（凍結前必為 `[]`），後端要求 `1–10` 筆而回傳 `HTTP 422`。
   - 後續 `dev` 修正狀態：**尚未修正**（截至 `dev` `0f73cebd`，`research.tsx:287-295` 與 `domain.py:186` 仍相同）。請 Supervisor 分派產品修復。

## 未執行範圍

| 項目 | 數量 | 狀態 |
| --- | ---: | --- |
| 其餘人工產品矩陣（非原型，159 − 35） | 124 | `not_run` |
| 原型導覽（`prototype: true`） | 231 | `not_run` |
| 合計未執行 | 355 | `not_run` |

## 本機檢查與離線核驗

```sh
node --check tools/ux4-uat-operations-windows/operations.mjs
node --test tools/ux4-uat-operations-windows/test_operations.mjs
python3 -B -c "import py_compile; py_compile.compile('tools/ux4-uat-operations-windows/run_operations.py', doraise=True)"
python3 -B -c "import yaml; yaml.safe_load(open('.github/workflows/ux4-uat-operations-windows.yml', encoding='utf-8'))"
git diff --check
python3 -B scripts/check_public_repository.py
```

> 備註：工作樹預存未追蹤軟連結 `apps/admin/node_modules`（指向 canonical worktree 絕對路徑），非本卡變更；本卡 5 個核准檔案皆單獨通過 `check_public_repository.py` 規則檢查。

獨立審查者 `Claude2` 核驗下載原件：

```sh
python3 -B tools/ux4-uat-operations-windows/run_operations.py \
  --verify <下載目錄>/evidence \
  --sha256 <主控台 Operations Receipt SHA-256> \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --uat-pr 120 \
  --scope uc01-uc07 \
  --allow-item-failures
```
