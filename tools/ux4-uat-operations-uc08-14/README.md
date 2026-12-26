# UX4-UAT 代管 Windows Edge 操作收證（UC-08 至 UC-14）

任務 `UX4-UAT-DEV-8`，成果接回原卡 `UX4-UAT`。**完成本卡不代表原卡 `UX4-UAT` 驗收通過。** 原卡 `UX4-UAT` 的候選、獨審、合併紀錄與兩項正式驗收（`operational_acceptance_sha`、`ux_v4_acceptance_report`）仍待補齊，本卡不改產品、不改原卡候選或合併紀錄。

## 固定版本與環境邊界

| 項目 | 值 |
| --- | --- |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 前批收證合併（`UX4-UAT-DEV-7`） | `f0afa814c3c126582f1f51cd5dd8f828d31e45b4`（PR `#582`） |
| 收據格式 | `UX4-UAT-Operations-Windows/1`（與 `UX4-UAT-DEV-7` 共用 schema，不冒充 `UX4-UAT-Edge/2`） |
| 執行環境 | 預定於 GitHub 代管 `windows-latest`、有畫面 Microsoft Edge Stable、`1440x900`、`zh-TW`，僅用內建合成身分與 `127.0.0.1`，不連外部服務。**不是實體桌面，沒有人員在場操作。** |
| Workflow 安全 | 權限僅 `contents: read`，限同庫 PR，所有 actions 固定完整 SHA，不使用 secrets |
| 合成環境 | 唯讀沿用 `tests/e2e/ux4_uat/windows/manual_scenarios.py` 與 `tests/e2e/ux4_uat/windows/manual_matrix.json`（不改寫） |

## 狀態與前置阻擋（共用程式補範圍）

依本卡規範第 2 點：「啟動、登入、截圖、收據核對等共用功能直接匯入既有程式，不複製第二份。若必須修改既有檔案才能共用，先提交可做的部分並回報確切路徑，由 Supervisor 補範圍。」

目前已完成盤點、5 個核准檔案骨架、`UC-08.entry` 操作函式與純函式解析／比對、Python 委派包裝（已直接匯入 `validate_operations_data`）、離線負例測試與 workflow。要以代管 Edge 實跑 `UC-08.entry` 及後續全 35 項，必須先由 Supervisor 補齊以下兩個共用檔的 `write_scopes`：

1. `tools/ux4-uat-operations-windows/operations.mjs`
   - 現行 `runBrowserOperations()` 內的啟動（`chromium.launch`、loopback routing、`routeWebSocket`、readiness 與 Edge 版本檢查、HTTP 監聽）、登入（`visitOn`）、截圖（`captureScreenshot`）、視窗捲動檢查（`ensureVisibleInViewport`、`assertInViewport`）、`matchAuth`、`readDefinitionList`、`readStreamSha256`、`resolveRef`、`parseCliArgs` 與 `runItem` 皆為私有 closure，未匯出。
   - 需補匯出 `runOperationsSession(args, { scopes, executionOrder, handlers })` 及上述共用 helper，並讓 `validateEvidenceBundle` 接受可選 `scopes` 參數（預設維持 DEV-7 行為不變）。
2. `tools/ux4-uat-operations-windows/run_operations.py`
   - 現行 `collect()` 寫死 `SCOPES` 與 `Path(__file__).resolve().with_name("operations.mjs")`，`verify_bundle()` 寫死 `SCOPES`，`parse_readme_evidence_record`／`evaluate_readme_only_skip`／`format_skip_summary` 寫死 `uc01-uc07`、`UC-0[1-7]`、`UX4-UAT-DEV-7` 與 DEV-7 的 `README_REL_PATH`。
   - 需為上述函式新增向後相容的可選參數（`scopes`、`operations_mjs`、`readme_rel_path`、`task_id`、`item_id_pattern`、`full_scope`），預設值維持 DEV-7 行為不變。

> **Workflow 觸發提醒（供 Supervisor 裁示）**：`.github/workflows/ux4-uat-operations-windows.yml` 的 `on.pull_request.paths` 包含 `tools/ux4-uat-operations-windows/**`。在本 PR 修改上述兩個共用檔時，會同步觸發 `UX4-UAT-DEV-7` 的 workflow（`skip_check` 會回傳 `skip=false`）並重跑 `UC-01`..`UC-07`（因固定受測版 `7253c900` 已有 4 項已確認產品缺陷，該 run 會以退出碼 `1` 結束）。請 Supervisor 一併確認是否接受 DEV-7 workflow 重跑，或另行評估 `.github/workflows/ux4-uat-operations-windows.yml`。

## `UX4-UAT-DEV-7` 盤點結果（實際涵蓋 35 項，與 `UC-08`..`UC-14` 零重疊）

依據主線 `f0afa814c3c126582f1f51cd5dd8f828d31e45b4` 的 `.github/workflows/ux4-uat-operations-windows.yml` 與 `tools/ux4-uat-operations-windows/`（Commit A `ff055e5a3573f5cf0f85d899da61beb8a3ca6118`、Run [`51824306556`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51824306556)／1、主控台收據 SHA-256 `f9330dc2fb9d4d63f28f53781a0c0b9fb74b7649a1ac99b0ba8ae34ecf98e472`）：

- **實際涵蓋範圍**：`UC-01` 至 `UC-07` 各 5 態（`entry`、`normal`、`exception`、`return`、`recovered`），共 **35 項**。
  - `UC-01`：`UC-01.entry`（`passed`）、`UC-01.normal`（`passed`）、`UC-01.exception`（`passed`）、`UC-01.return`（`failed`）、`UC-01.recovered`（`not_run`）
  - `UC-02`：`UC-02.entry`（`passed`）、`UC-02.normal`（`passed`）、`UC-02.exception`（`passed`）、`UC-02.return`（`failed`）、`UC-02.recovered`（`not_run`）
  - `UC-03`：`UC-03.entry`（`passed`）、`UC-03.normal`（`passed`）、`UC-03.exception`（`not_run`）、`UC-03.return`（`passed`）、`UC-03.recovered`（`not_run`）
  - `UC-04`：`UC-04.entry`（`passed`）、`UC-04.normal`（`passed`）、`UC-04.exception`（`not_run`）、`UC-04.return`（`passed`）、`UC-04.recovered`（`passed`）
  - `UC-05`：`UC-05.entry`（`passed`）、`UC-05.normal`（`passed`）、`UC-05.exception`（`passed`）、`UC-05.return`（`passed`）、`UC-05.recovered`（`passed`）
  - `UC-06`：`UC-06.entry`（`failed`）、`UC-06.normal`（`passed`）、`UC-06.exception`（`passed`）、`UC-06.return`（`passed`）、`UC-06.recovered`（`failed`）
  - `UC-07`：`UC-07.entry`（`passed`）、`UC-07.normal`（`passed`）、`UC-07.exception`（`passed`）、`UC-07.return`（`not_run`）、`UC-07.recovered`（`passed`）
- **統計**：`passed: 25`、`failed: 4`、`not_run: 6`。
- **與本卡重疊**：`UC-08` 至 `UC-14` **涵蓋 0 項**。因此本卡須完整補齊 `UC-08` 至 `UC-14` 共 **35 項**。

### `UX4-UAT-DEV-7` 的 4 項 `failed` 與承接產品卡

| ID | 原報告產品卡／位置 | 承接／追蹤卡 | 失敗摘要與 `dev` 後續狀態 |
| --- | --- | --- | --- |
| `UC-01.return` | `UX4-PROFILE`（`LegendFlowRegistrationReceipt.tsx`） | `UX4-PROFILE` | `POST /api/v1/legendflow/registrations/{id}/correction-requests` 回 `202` 但畫面未顯示更正回執或 ID；後續 `dev` 修正提交為 `2dadb61e`（`UX5-PROFILE-DEV`）／`b2431440`（`UX5-PROFILE-DEV-2`），固定受測版 `7253c900` 仍記 `failed`。 |
| `UC-02.return` | `UX4-CATALOG`（`CatalogWorkbench.tsx`） | `UX4-CATALOG` | `POST /api/v1/catalog/portfolios/{id}/reviews` 回 `200` 且揭露版次保留，但畫面未顯示 `reviews` 紀錄或退修理由；後續 `dev` 修正提交為 `8908fc66`（`UX5-CATALOG-DEV-3`），固定受測版 `7253c900` 仍記 `failed`。 |
| `UC-06.entry` | `M06-AGORA-REVIEW / UX4-RESEARCH`（`agora_review/service.py` `list_review_cases`） | **`UX5-RESEARCH-DEV-18` → `UX5-RESEARCH`**（不重複開案） | 以 `analyst` 開啟 `/reviews` 顯示 17 筆，其中 13 筆非本人受派（未指派）。已記在 `UX5-RESEARCH-DEV-18`，接回 `UX5-RESEARCH`。 |
| `UC-06.recovered` | `UX4-RESEARCH / M07`（`research.tsx` `ReportVersionsScreen.freeze`、`report_signature/service.py`） | **`UX5-RESEARCH-DEV-18` → `UX5-RESEARCH`**（不重複開案） | `v3` 雙覆核核准後點擊「凍結此版本」送出 `required_review_ids: []`，後端要求 `1–10` 筆回 `HTTP 422`。已記在 `UX5-RESEARCH-DEV-18`，接回 `UX5-RESEARCH`。 |

### `UX4-UAT-DEV-7` 的 6 項 `not_run` 與缺件

| ID | 缺少的資料或情境 |
| --- | --- |
| `UC-01.recovered` | 管理端 F13 無 LegendFlow 註冊事件重送（webhook replay）操作介面；`POST /webhooks/legendflow/registrations` 為外部 `legendflow-adapter` 入口。 |
| `UC-02.recovered` | 同一合成環境僅預置 v1（隔離）與 v2（已退修），F02 無 Pantheon 新版 snapshot（v3）intake 入口，亦無前版已上架基準可驗「暫停不回舊版」。 |
| `UC-03.exception` | 已核對目前第 7 次跨境排除與歷次評估第 5 次「無匹配」（`no_eligible_listing`、`candidates=0`）；但該會員當前第 7 次仍「符合資格」，F10 僅讀當前狀態，同環境無當前 `no_match / suitability_denied` 會員可驗「全拒時不得申辦」。 |
| `UC-03.recovered` | 管理端 F03／型錄無變更 `SyntheticMatchingInputs` 之入口；`matching/service.py _update` 在決策未變時維持冪等不建新 `evaluation_version`（無法產生 `> 7` 之新版），無法於畫面驗證「新版保留舊規則及釐清原因」。 |
| `UC-04.exception` | 同一合成環境 `upgrade` 已同步完成（`acknowledged`），管理端無注入同步延遲控制入口。 |
| `UC-07.return` | 本合成環境未預置未簽版之取消簽署／簽署失敗案件（依規不得推定通過）。 |

## 本批 `UC-08` 至 `UC-14` 執行順序與階段規劃

1. **第一階段（目前骨架）**：共用檔補範圍後，先以 `scope=uc08-entry` 在代管 Windows Edge 實跑 `UC-08.entry` 一項並核對收據與截圖。
2. **第二階段（全 35 項）**：擴充其餘 34 項，並依 `EXECUTION_ORDER` 固定順序執行：
   - `UC-08.entry` → `UC-08.normal` → `UC-08.exception` → `UC-08.return` → `UC-08.recovered`
   - `UC-09.entry` → `UC-09.normal` → `UC-09.exception`
   - `UC-10.entry` → `UC-10.normal` → `UC-10.exception` → `UC-10.return` → `UC-10.recovered`
   - `UC-11.*` → `UC-12.*` → `UC-13.*` → `UC-14.*`
   - **`UC-09.return`（撤銷原授權，排在 `UC-10.*` 與 `UC-09` 正向／例外之後；矩陣註記須先完成 UC10 及 X2 正向再撤銷）**
   - `UC-09.recovered`（撤銷後重驗資格與授權時點歷史）
3. **交接與接回**：待全 35 項代管執行與同版 CI 完成後，開 PR 至 `dev` 並以完整 SHA 交 `Claude2` 獨審與逐張核對截圖；合併後由 Supervisor 以 `after_delivery` 續派矩陣剩餘項目（`159 - 70 = 89` 項），再安排 `231` 項原型導覽。

## 本機驗證指令

```sh
node --check tools/ux4-uat-operations-uc08-14/operations.mjs
node --test tools/ux4-uat-operations-uc08-14/test_operations.mjs
node --test tools/ux4-uat-operations-windows/test_operations.mjs
python3 -B -m py_compile tools/ux4-uat-operations-uc08-14/run_operations.py
python3 -B -c "import yaml; yaml.safe_load(open('.github/workflows/ux4-uat-operations-uc08-14-windows.yml', encoding='utf-8'))"
git diff --check
python3 -B scripts/check_public_repository.py
```

> 備註：工作樹預存未追蹤軟連結 `apps/admin/node_modules`（指向 canonical worktree 絕對路徑），非本卡變更。本卡不啟動瀏覽器、產品伺服器或 Docker。
