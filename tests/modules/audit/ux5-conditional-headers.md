# UX5-AUDIT-DEV-9｜稽核命令的單一強版本

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的 UC-20-A 核定與抽樣、UC-20-B 底稿與證據包、UC-20-C 缺失與報告，以及 W05 的命令恢復驗證。保留母卡候選、畫面和最終驗收。

## 基準與範圍

- 專用分支 `codex/ux5-audit-dev-9`。執行 `git fetch origin` 時無同名遠端分支、PR、候選或 CI。從既有工作樹 `50723f8b4ab46fd30965cc73ad95668536546cf0` 執行 `git merge --ff-only origin/dev`，基準為 `2d305970c18a23a4fa2324019aa657b93ac8274e`。`git merge-base --is-ancestor 1dc45c5bb9ed7f5c6f1c1b26bf4689ed78a89498 HEAD` 退出 0，包含 DEV-8 (#233)。
- 透過 Supervisor 的 `ai-status.sh` 執行 `start`、`show` 與 `list --status in_progress`，比對本輪 worker 記錄並核對 Codex 的執行中工作、分支與逐檔租約。僅修改 [http.py](../../../apps/api/src/modules/audit/http.py)、[HTTP 專測](test_ux5_conditional_headers.py) 和本文件，與 MATCH 無重疊。
- [OpenAPI](../../../api/openapi.yaml) 的 `IfMatch` 要求單一強 ETag。[AuditApi.post](../../../apps/admin/src/features/audit/api.ts) 依原命令版本送出帶雙引號的版本。[http.py](../../../apps/api/src/modules/audit/http.py) 的 `mutate` 先執行 `actor` 與 [AuditService.check_access](../../../apps/api/src/modules/audit/service.py)，再由 `_expected_version` 逐行統計原始 If-Match 欄位，欄位名稱不分大小寫。僅一行時以相同的 1 至 18 位正整數格式完整匹配位元組。核定、取樣、封包、底稿、建立缺失、改善、複查及報告共用此入口。建立計畫沿用版本 0，不需 If-Match。
- 使用 [qa/test_ux_v4_audit.py](../../../qa/test_ux_v4_audit.py) 的 `platform`、`ExtendedSyntheticAuth`、`source_event` 和 `plan_body`，透過 `TestClient(create_app(runtime))` 建立版本 1 草稿。對 `POST /api/v1/audit/plans/{plan_id}/approval` 以名稱和值的配對清單送出標頭，確認送出的欄位仍分列。核定由指定異人執行。使用合成 M14 資料與 [InMemoryAtomicStore](../../../apps/api/src/longhao_platform/store.py)，未替換解析、授權、命令或回執邏輯。

## 逐項驗證

| 觸發情境 | 依據與檢查位置 | 舊版與修正後結果 | 證據與限制 |
| --- | --- | --- | --- |
| 不同值、同值、合併多值 | `_expected_version`、`test_ambiguous_if_match_never_selects_a_version` | 舊版分列 `"1"`、`"2"` 回 200，反序回 412，兩行 `"1"` 回 200。兩次 200 都將草稿升到版本 2，事件、回執與成功稽核各增一筆。修正後三案均回 422 `AUDIT_ETAG_INVALID`。單行逗號合併的正序、反序、同值三案前後均回 422 | A、B、C。舊版 HTTP 實測補足先前僅解析器探針的缺口 |
| 缺值、弱版本、錯版 | `test_single_or_missing_if_match_keeps_existing_errors`、`InMemoryAtomicStore.execute` | 缺欄位回 428 `AUDIT_IF_MATCH_REQUIRED`。空字串、弱標籤與萬用字元回 422。單一 `"2"` 仍進版本比對，回 412 `STALE_AGGREGATE_VERSION` | C、D、E。維持既有錯誤碼 |
| 認證、角色與資源隔離 | `test_access_precedes_ambiguous_if_match` | 重複標頭下未認證 401、缺稽核角色及服務身分 403、未指派內稽及跨租戶 404。與隨機不存在計畫的錯誤內容除關聯 ID 外相同，不回計畫 ID、標題、範圍摘要或覆核者 | C、D。錯誤回應為 no-store，無 ETag 和重播標頭 |
| 拒絕不寫入業務資料 | `business_state`、`assert_rejected`、`test_self_approval_still_records_only_the_denial` | 比對完整計畫聚合含版本、outbox 和回執副本。版本與前置權限拒絕均無變化，平台稽核也不變。計畫主責以合法版本自行核定則進入命令處理，403 `AUDIT_INDEPENDENT_REVIEW_REQUIRED` 只增加一筆與該請求關聯的 denied 稽核 | B、C、D。保留 `mutate` 在命令 403 呼叫 `record_denial` 的規則 |
| 單一正確版本與同鍵恢復 | `test_single_strong_version_commits_once_and_replays_only_with_valid_headers` | 拒絕後以原鍵與 `"1"` 核定得 200、ETag `"2"`、重播 false。狀態變為 fieldwork，新增一筆 `audit.plan_changed`、一筆回執與一筆成功稽核。已有回執時重複標頭仍回 422。原鍵、原版本與原內容再送回相同結果及重播 true，無重複寫入 | C、D、E、F。前端命令恢復另見 G |
| 候選獨審與 CI | 本卡 handoff、PR head 與 GitHub bus | 由 Antigravity2 唯讀獨審同一候選。審查、必要 CI、合併結果由原流程記錄 | 以下為 owner 實測，尚未取得獨審或 CI 結論 |

## 可重跑紀錄

使用 Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5。A–F 的命令共用前綴 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short`。每個 pytest 行程有一則 TestClient 的 httpx 棄用警告。

- A `44ddd61e62bce7f9b58dcad5cc18f0a172d7f76c` 僅加反例，產品碼與基準相同。
- B `d03557ad011411f26f308867645a3209e4bde922` 僅修改版本解析，同一組反例重跑。
- C–I 實測程式與測試 HEAD 為 `bc11ef29e674392498cd1457e8700ef46a0d0adf`。交接提交僅新增本文件。完整候選 SHA 由本卡 `CANDIDATE_SHA` 與 PR head 核對，與合併 SHA 分開記錄。

| 編號 | 命令或 pytest 參數 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- |
| A | `tests/modules/audit/test_ux5_conditional_headers.py` | 3／3／0 | 1 |
| B | 同 A | 6／0／0 | 0 |
| C | `tests/modules/audit/test_ux5_conditional_headers.py --durations=3` | 18／0／0 | 0 |
| D | `tests/modules/audit` | 126／0／0，包含 C | 0 |
| E | `qa/test_ux_v4_audit.py` | 6／0／0 | 0 |
| F | `tests/e2e/ux5_uat/test_audit.py::test_same_fixture_gap_recovery_and_stored_lock` | 1／0／0 | 0 |
| G | `set -o pipefail; node --test tests/modules/audit/*.test.mjs \| tail -18` | 179／0／0，取消 0 | 0 |
| H | `python3 scripts/validate_contracts.py` | 240 操作、407 schema、64 事件契約，正例 447、負例 475 | 0 |
| I | `set -o pipefail; PYTHONPATH=.:apps/api/src python3 -m longhao_platform.main --check \| head -50` | 合成模式載入 14 模組，缺少 0、損壞 0 | 0 |

E 的 `test_audit_uat_mapping_and_admin_entry` 執行登錄與 UAT 對照，工作樹沒有 `apps/admin/dist/index.html`，未進入已建置頁面的條件分支。F 僅驗離線資料缺口恢復與鎖樣，G 使用行程內測試。未啟動服務、瀏覽器或 Docker。無 UI、契約、事件、政策或 migration 變更，[internal_audit.plan.version](../../../database/proposals/ux-v4/audit/001_audit_plan.sql) 仍為提案。未驗 PG、真實反向代理或外部系統，S20.1–S20.3 畫面與最終驗收留在母卡。
