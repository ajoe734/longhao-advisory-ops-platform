# UX5-AUDIT｜UX4-AUDIT → UX5-AUDIT 差異表、G1–G12 關閉與驗收對照

接回 [UX5-AUDIT 工作包](../../../project/ux-v5-workpackets/UX5-AUDIT.md)，設計基準 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/`（`UC_20.txt`、`S20_1.txt`、`S20_2.txt`、`S20_3.txt`）。對照基準為已合併的 `UX4-AUDIT`（`#62`）與 `UX5-AUDIT-DEV` 至 `DEV-21`（含 [ux5-subflow-behavior.md](ux5-subflow-behavior.md) 列出的 G1–G12 產品缺口）。

## Codex2 接手 PR #603（2026-12-26）

### 再同步 PR #606 後的交審版本

`c7779eefb8cb9dcdbdda4a3e22e0a6a7def58f40` 推送時，dev 已前進至 `bbf3943ec4b0f4f7c337aa195a81c73bf6b945a2`，PR #603 再次衝突。正常合併兩親後用 `python3 api/build_contracts.py` 重建 api/openapi.yaml、api/schema-index.json。索引逐鍵聯集 536 schemas，288 operations、70 events、288 fixtures。稽核模組未改。此版的 SHA、重跑結果及 PG16 JUnit 以 PR #603 同版 run 與任務 handoff 為準。下表保留同步前的實跑紀錄，兩項合併後驗收仍待補。

### PR #606 合入前

本輪實測 `5f8d355bb6dc6f8ab51d4852e4f4920791ac7de4`，父提交依序為 dev `2e94ae10e62dfd48aa2bf3ff6a0bf4be040c53d3` 與原候選 `7e00e76dfa7506de698007a0ff9729284c32ec64`。接手分支 `codex2/ux5-audit` 與原 PR 分支 `antigravity/ux5-audit` 同步同一候選。實測後僅補本文件。以下 §1、§2 的差異及修復清單延續適用，稽核模組、前端及模組測試與原候選相同。G5a 歸檔復原提交 `742c77fdb0cdc4c518d04253c1bcda75318d4c86` 仍在歷史中。原始歸檔本輪未找到，未發現另一份未提交稽核修改。

| 項目 | 實測與重現方式 | 仍待驗證 |
| --- | --- | --- |
| PR #603 合併衝突 | 原版與 dev 執行 `git merge-tree --write-tree` 在 api/openapi.yaml、api/schema-index.json、qa/test-catalog.json 衝突。合併後執行 `python3 api/build_contracts.py`，按案例重新計數 230+14。逐鍵比對兩親聯集及內容，288 operations、535 schemas、70 events、288 fixtures、288 RBAC、244 cases，均無遺失或額外鍵。 | 僅本庫契約 |
| UC-20-A/B/C、G1–G12 | 依 §3 的 pytest 命令重跑，子流程 27 pass、其餘模組 290 pass / 6 skip、UX5+UX4 QA 10 pass、離線 audit UAT 35 pass、PG16 登錄 8 pass / 41 deselected、mock 與 runner 22 pass，全部 exit 0。使用 `PYTHONPATH=apps/api/src:.` 與 `python3 -m pytest`。 | 六項 hosted 案例見下 |
| S20.1–S20.3 | §3 Node 命令 272 pass，涵蓋權限撤回、未知結果、重新載入競態及復原。`npm run build --prefix apps/admin` 通過，Vite 有大檔警告。 | jsdom 不能驗收實機 |
| 契約與遷移 | §3 文件、契約（521 正向、532 負向）、產生器一致性、SQL（2819 statements）、main --check、git diff --check 皆 exit 0。公開庫檢查因預置絕對路徑 node_modules 連結 exit 1，暫移連結後重跑 exit 0，再還原連結。 | 未更動 migration，需新候選 PG16 |
| PostgreSQL 16 | 舊版 [run 51924033218 attempt 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51924033218/attempts/1) 六個 jobs 成功。下載 pg16-module-storage-51924033218-1 核對 version.txt 為 16.16，audit.xml 80 pass，含重裝拒絕、展延交易、展延 HTTP、重啟交易、底稿回覆 HTTP、強制 RLS。 | 新候選須另核對相同六案，見同 SHA handoff 與 CI artifact |
| operational_acceptance_sha | 尚無實際 merge SHA | 合併後重跑並核對原件 |
| ux_v5_acceptance_report | 尚無合併後實機報告 | 1440×900 繁中三畫面、負向權限、未知與復原均須瀏覽器原件。治理政策仍 TBD |

**前輪版本資訊（歷史證據）**

- 分支：`antigravity/ux5-audit`，基底已正常 merge 同步 `origin/dev@bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`（前次同步基準 `78ecd95b1d504d820845e678e7fc4b9d40a0febf`，前次候選 `68271aff4b0c505dfd740c358b52327ba9e5aed4` 保留於正常 merge 歷史）。
- 實跑驗證程式版本（`TEST_SHA`）：`7599a59eb507a14116130a54194ceac97f361519`（merge commit）。其後僅更新本驗收文件。
- merge 衝突與逐鍵核對（對照 `68271aff4b0c505dfd740c358b52327ba9e5aed4` 與 `bf405c5ffa9b996b7b4e6fa66f24799bd566fd07`）：實際衝突檔為 `api/openapi.yaml`、`api/schema-index.json`、`qa/test-catalog.json`。自動合併的 `api/build_contracts.py`、`config/rbac-matrix.csv`、`apps/api/src/longhao_platform/synthetic_projections.py` 均確認保留雙方變更（M02 `application.revised` / `project_revision_to_m02` 與 M14 `SyntheticM14AuditSource.audit_population_manifest` / G1–G12），再以 `python3 api/build_contracts.py` 重建全部契約產物並完成逐鍵核對：`operation-catalog`（old=279 / dev=271 / merged=284）、`schema-index`（515 / 500 / 522）、`events-registry`（68 / 69 / 69）、`mocks-fixtures`（279 / 271 / 284）、`rbac-matrix`（279 / 271 / 284）、`openapi-ops`（279 / 271 / 284）、`openapi-schemas`（515 / 500 / 522），全部 `miss_old=[]`、`miss_dev=[]`、`extra=[]`。`qa/test-catalog.json` 保留雙方共 240 案（`module_case_count=226`、`end_to_end_case_count=14`，含 `UAT-UX5-SUBSCRIPTION-01..03` 與 `UAT-UX5-AUDIT-01..03`）。
- 政策邊界：抽樣方法參數、風險等級門檻、改善／展延上限與董事會申報時程均未核定，系統一律標示 `policy_status: "TBD"`，不以 UX 示例冒充正式標準。
- 模擬邊界：本 VM 測試使用記憶體儲存、合成身分與合成來源（必要時使用 `population_desk`、`synthetic_control_population`、`synthetic_event_population`、`multi_subject_population` 或 `extension_clock`），並未啟動 dev server、瀏覽器或 Docker Compose。真實 PostgreSQL 16（6 案）、hosted Chrome（S20.1 探測；S20.2／S20.3 目前僅有 jsdom 1440×900 驗證）與 Windows Edge 1440×900 實機瀏覽器驗收列於「未驗項與待執行」。
- `qa/test_ux_v4_audit.py` 單行異動揭露：因 G10a 強制「缺少 `evidence_asset_ids` 不得獨立結案」，既有 v4 回歸案例 `test_plan_sample_to_report_and_independent_recheck` 之補正提交補上 `"evidence_asset_ids": [internal_asset(client, OWNER)]`（`git diff origin/dev -- qa/test_ux_v4_audit.py` 僅此單行異動，未放寬任何斷言）。
- G5a 復原留存確認：`apps/api/src/modules/audit/workpaper_response.py`、`apps/admin/src/features/audit/WorkpaperResponses.tsx`、`tests/modules/audit/test_ux5_workpaper_response.py`、`tests/modules/audit/ux5-workpaper-response-ui.test.mjs` 均保留完整。

## 1. UX4-AUDIT → UX5-AUDIT 差異表

「UX4／DEV-21 前狀」為本卡補差前的狀態；「UX5 現況」為本候選（`TEST_SHA=7599a59eb507a14116130a54194ceac97f361519`）。

### 1.1 UC-20-A｜核定計畫、完整母體與獨立抽樣（S20.1）

| 項目 | UX4／DEV-21 前狀 | UX5 現況 | 差異與補齊實作位置 | 對應測試／證據 |
| --- | --- | --- | --- | --- |
| 步驟 1 依風險及控制範圍擬計畫 | 需修改（G1） | 已符合 | `api/build_contracts.py` / `api/openapi.yaml` `AuditPlanScope.aggregate_type` 擴充支援 `research_report`、`publication_batch`、`member_portfolio`、`customer_profile`、`subscription_contract`、`aml_case`、`access_role`、`compliance_rule` 等實際流程 | `qa/test_ux_v5_audit.py::test_ux5_uc20_a_full_lifecycle_g1_to_g4_and_g12`；`test_ux5_subflow_behavior.py::test_gap_g1_*` |
| 步驟 2 核決機關核定適用年度計畫與資源（可退回修正） | 需修改（G2a） | 已符合 | `POST /plans/{id}/approval` 支援 `decision=return`（保留 `approval_returns`），新增 `PATCH /plans/{id}`（`revise_audit_plan`）由主辦修正草案並重算 `scope_sha256` | `test_ux5_uc20_a_full_lifecycle_g1_to_g4_and_g12`；`test_gap_g2a_*` |
| 步驟 3 讀取含成功與失敗的完整母體 | 缺（G12、G2b） | 已符合 | `apps/api/src/longhao_platform/synthetic_projections.py` 新增 `SyntheticM14AuditSource.audit_population_manifest`；新增 `GET /plans/{id}/population`（`AuditPopulationBasis`）公開完整母體、鎖樣依據與缺口歷程 | `test_ux5_uc20_a_g12_unmodified_assembly_declares_population`；`test_gap_g12_*`；`test_gap_g2b_*` |
| 步驟 4 鎖定抽樣依據與樣本 | 需修改（G2b） | 已符合 | 保留 `population.py` 確定性 `sha256-rank-v1` 鎖樣邏輯，`AuditPlanDetail` 維持精簡並由 `GET /plans/{id}/population` 提供鎖定依據與 `population_gaps` | `test_ux5_population_lock.py`；`tests/e2e/ux5_uat/test_audit.py`（35 passed） |
| 例外 `UX5-UC-20-A-E01` 母體只含已完成案件 | 需修改（G3） | 已符合 | `verify_population` 之 `409 AUDIT_POPULATION_OUTCOME_GAP` 明確列出缺少結果類型；新增 `POST /plans/{id}/population-gaps`（`record_audit_population_gap`）留存最初缺口於 `population_gaps` 並在補齊鎖樣後持續可查 | `test_uc20_a_e01_*`；`test_gap_g3_*`；`test_ux5_uc20_a_full_lifecycle_g1_to_g4_and_g12` |
| 例外 `UX5-UC-20-A-E02` 計畫變更／緊急專案 | 需修改（G4） | 已符合 | 新增 `POST /plans/{id}/amendments`（`amend_audit_plan`）與 `supersedes_plan_id` / `resource_impact`，建立關聯新草案版本且原完成查核不變；UI `Workbench.tsx` / `Plan.tsx` 建新版本後自動切換至新草案，並對獨立複查者隱藏主查限定按鈕 | `test_uc20_a_e02_*`；`test_gap_g4_*`；`apps/admin/tests/audit-ux5.test.mjs` |

### 1.2 UC-20-B｜原證據取用、缺口與查核結論（S20.2）

| 項目 | UX4／DEV-21 前狀 | UX5 現況 | 差異與補齊實作位置 | 對應測試／證據 |
| --- | --- | --- | --- | --- |
| 步驟 1 開樣本並查看當時文件與事件時間線 | 已符合 | 已符合 | 沿用 `GET /plans/{id}/samples/{sample_id}/evidence` 不可變原件快照與撤權重驗（DEV-8 / DEV-10） | `test_ux5_snapshot_access.py`；`test_uc20_b_n01_*` |
| 步驟 2 檢查必要控制是否在行為之前成立 | 缺（G5b） | 已符合 | `AuditWorkpaperRequest` 新增 `control_precedence_verified` 與 `limitations`，記錄後補或時序缺口 | `test_gap_g5b_*`；`test_ux5_uc20_b_evidence_responses_limitations_and_restricted_access` |
| 步驟 3 責任單位依缺口提供原紀錄或明示不存在 | 缺（G5a） | 已符合 | 復原並整合 `workpaper_response.py`、`GET/POST /plans/{id}/workpapers/{workpaper_id}/responses`、`WorkpaperResponses.tsx`；僅附加說明與 `evidence_status`，不改原事件時間、快照或底稿結論 | `test_ux5_workpaper_response.py`；`ux5-workpaper-response-ui.test.mjs`；`test_gap_g5a_*`；`test_postgres_http_workpaper_response`（已遷入 `test_ux5_persistence_recovery.py`） |
| 步驟 4 形成有證據或明示限制的結論 | 需修改（G5b） | 已符合 | `AuditWorkpaperRequest` 保存 `limitations`；需改善者移交 S20.3，未結案或無底稿時阻擋出具報告 | `test_uc20_b_n01_*`；`test_gap_g5b_*` |
| 例外 `UX5-UC-20-B-E01` 原研究／簽署／交付證據缺失 | 需修改（G6） | 已符合 | `AuditWorkpaperRequest` 允許 `sample_ids: []` 搭配非空 `missing_evidence`（拒絕兩者皆空 `422`），保留原證據不存在事實 | `test_uc20_b_e01_*`；`test_gap_g6_*` |
| 例外 `UX5-UC-20-B-E02` 敏感證據尚無調閱授權 | 需修改（G7） | 已符合 | 新增 `access_request.py` 與 `GET/POST /plans/{id}/access-requests`、`POST .../decision`（限定非申請人且非主查的 `compliance_supervisor` 核定，申請中隔離不外洩；本次補上 `plan["state"] != "fieldwork"` 回 `409 AUDIT_STATE_CONFLICT` 狀態防呆） | `test_uc20_b_e02_*`；`test_gap_g7_*`；`test_ux5_uc20_b_evidence_responses_limitations_and_restricted_access`（含封存後／報告後拒核回歸） |

### 1.3 UC-20-C｜改善提交、獨立複查、展延與再發（S20.3）

| 項目 | UX4／DEV-21 前狀 | UX5 現況 | 差異與補齊實作位置 | 對應測試／證據 |
| --- | --- | --- | --- | --- |
| 步驟 1 填根因與可檢驗措施 | 缺（G8） | 已符合 | `AuditRemediationRequest` 新增 `root_cause`、`corrective_actions`、`evidence_asset_ids`、`control_period_start`、`control_period_end`；`Workbench.tsx` `AssignmentPanel` 補齊 `control_period_start`／`control_period_end` 輸入並送出完整結構化欄位 | `test_gap_g8_*`；`apps/admin/tests/audit-ux5.test.mjs` |
| 步驟 2 提交改善及新控制運作證據（不自關） | 已符合（結構欄位補 G8） | 已符合 | 提交後狀態只轉 `submitted`，責任人／兼任稽核責任人／主查皆不可自行結案 | `test_uc20_c_n01_*`；`test_ux5_uc20_c_*` |
| 步驟 3 內稽用新樣本獨立驗證，有效才結案 | 需修改（G10a） | 已符合 | `_review` 於 `decision=close` 強制要求最新提交含 `evidence_asset_ids`，否則回 `409 AUDIT_OPERATING_PROOF_REQUIRED` | `test_gap_g10a_*`；`qa/test_ux_v4_audit.py`（已依 G10a 補 `evidence_asset_ids`） |
| 步驟 4 彙整董事會／適用申報及回執與再發 | 缺（G9、G11） | 已符合 | 新增 `POST /plans/{id}/findings/{finding_id}/recurrence` 與 `related_finding_id` 保留原結案歷史；`AuditBoardReport` 新增 `overdue_count`、`extended_count`、`on_time_closed_count`、`on_time_rate`、`recurrence_count`、`recurrence_rate`、`residual_high_risk_count`（比例採十進位字串、`policy_status: "TBD"`） | `test_gap_g9_*`；`test_gap_g11_*`；`test_ux5_uc20_c_*` |
| 例外 `UX5-UC-20-C-E01` 措施只是宣導、缺少運作證明 | 缺（G10a、G10b） | 已符合 | 欠缺運作證明擋下結案（`409 AUDIT_OPERATING_PROOF_REQUIRED`）；`AuditFindingReview` 新增 `unmet_conditions` 退回清單且原期限不歸零 | `test_uc20_c_e01_*`；`test_gap_g10a_*`；`test_gap_g10b_*` |
| 例外 `UX5-UC-20-C-E02` 改善逾期需展延 | 已符合（報告指標補 G11） | 已符合 | 沿用 `finding_extension.py`（DEV-18–20）；修復結案後 `original_overdue` 保留曾經逾期紀錄，公開 `AuditPlanDetail.findings` 與報告顯示 `extensions`、`effective_due_on` 及逾期／展延統計 | `test_uc20_c_e02_*`；`test_ux5_finding_extension_http.py`；`test_gap_g11_*` |

### 1.4 畫面與 UX5-FOUNDATION 共用狀態（S20.1、S20.2、S20.3）

| 畫面／共用層 | UX4／DEV-21 前狀 | UX5 現況 | 實作位置與驗證 |
| --- | --- | --- | --- |
| S20.1 專屬狀態：`計畫待核定`、`母體不全`、`樣本已鎖` | 需修改 | 已符合 | `Plan.tsx` 模式分頁與 `audit-badges` 呈現三狀態；`PopulationBasisPanel` 查核母體與缺口；`audit-ux5.test.mjs` 1440×900 驗證 |
| S20.2 專屬狀態：`證據齊備`、`原證據缺失`、`調閱權限不足` | 需修改 | 已符合 | `Plan.tsx` `AccessRequestsPanel` 與底稿缺失提示呈現三狀態；`WorkpaperResponsesPanel` 獨立讀取責任單位說明 |
| S20.3 專屬狀態：`待改善／待複查`、`逾期／退回`、`已結案後再發` | 需修改 | 已符合 | `Plan.tsx` `PlanFindingItem` 與 `Workbench.tsx` `AssignmentPanel`（含新控制運作起迄日、根因、措施與附件）呈現三狀態與治理指標 |
| 共用狀態：載入、空清單、失敗／重試、必填驗證、權限不足、版本衝突、結果未知與恢復、遲到回應隔離 | 已符合／部分 | 已符合 | `forms.tsx` `UnknownCommands`、`CommandAttempts.ts`、`api.ts`（含 `PATCH` 與新端點回執驗證）；`audit-ux5.test.mjs` 與 `tests/modules/audit/*.test.mjs`（259 passed） |
| 1440×900 繁中實機瀏覽器截圖與焦點／返回驗收 | 未執行 | 待執行（環境限制） | 本 VM 禁跑 browser/server；jsdom 1440×900 邏輯與 DOM 驗證已通過，Chrome S20.1 與 Windows Edge 實機驗收待 hosted CI / Windows 補跑 |

## 2. G1–G12 缺口關閉總表（15 案 strict xfail → 0）

| 缺口 | 測試名稱（`test_ux5_subflow_behavior.py`） | 狀態 | 關鍵修正 |
| --- | --- | --- | --- |
| G1 | `test_gap_g1_a_n01_plan_scope_supports_research_member_aml_and_permission_workflows` | 已關閉（PASS） | 契約擴充非財會受查流程類型 |
| G2a | `test_gap_g2a_a_n01_unapproved_plan_can_be_returned_revised_and_resubmitted` | 已關閉（PASS） | `approval` 支援 `return` + `PATCH /plans/{id}` |
| G2b | `test_gap_g2b_a_n01_locked_plan_exposes_population_and_lock_basis` | 已關閉（PASS） | `GET /plans/{id}/population` |
| G3 | `test_gap_g3_a_e01_population_gap_names_missing_outcomes_and_persists_after_supplement` | 已關閉（PASS） | 409 明列缺失類型 + `POST /plans/{id}/population-gaps` |
| G4 | `test_gap_g4_a_e02_plan_change_creates_linked_new_version_with_resource_impact` | 已關閉（PASS） | `POST /plans/{id}/amendments` + UI 建後切至新草案 |
| G5a | `test_gap_g5a_b_n01_responsible_unit_can_explain_without_rewriting_the_original` | 已關閉（PASS） | `workpaper_response.py` + `GET/POST .../responses` + UI |
| G5b | `test_gap_g5b_b_n01_workpaper_records_control_precedence_and_limitations` | 已關閉（PASS） | `control_precedence_verified` + `limitations` |
| G6 | `test_gap_g6_b_e01_missing_original_event_can_be_documented_as_nonexistent_workpaper` | 已關閉（PASS） | 允許 `sample_ids: []` + `missing_evidence` |
| G7 | `test_gap_g7_b_e02_plan_member_requests_and_receives_limited_restricted_access` | 已關閉（PASS） | `access_request.py` + `fieldwork` 狀態防呆 |
| G8 | `test_gap_g8_c_n01_structured_root_cause_operating_proof_and_recheck_sample` | 已關閉（PASS） | 結構化改善欄位 + `AssignmentPanel` 新控制運作期間 |
| G9 | `test_gap_g9_c_n01_recurrence_opens_linked_finding_preserving_prior_closure` | 已關閉（PASS） | `POST .../recurrence` + `related_finding_id` |
| G10a | `test_gap_g10a_c_e01_closing_without_operating_proof_is_blocked` | 已關閉（PASS） | `409 AUDIT_OPERATING_PROOF_REQUIRED` |
| G10b | `test_gap_g10b_c_e01_return_lists_unmet_conditions` | 已關閉（PASS） | `AuditFindingReview.unmet_conditions` |
| G11 | `test_gap_g11_c_e02_published_plan_and_board_report_expose_extensions_overdue_and_rates` | 已關閉（PASS） | 公開 `findings` 展延資訊與報告十進位字串指標 |
| G12 | `test_gap_g12_a_n01_composed_m14_declares_the_population` | 已關閉（PASS） | `SyntheticM14AuditSource.audit_population_manifest` |

## 3. §0.7 交付驗收對照表

下列命令皆於 `TEST_SHA=7599a59eb507a14116130a54194ceac97f361519`（同步 `origin/dev@bf405c5ffa9b996b7b4e6fa66f24799bd566fd07` 後的 merge commit）上實跑完成，退出碼全數為 0：

| 檢查／驗收項 | 命令 | 退出碼 | 結果（pass / fail / skip / xfail） | 未驗項與具體限制 |
| --- | --- | ---: | --- | --- |
| 雙親契約逐鍵核對 | Python 比對 `68271aff`、`bf405c5f` 與重建後工作樹 | 0 | 284 ops / 522 schemas / 69 events / 284 fixtures / 284 RBAC rows（`miss_old=[]`, `miss_dev=[]`, `extra=[]`） | 僅證明無鍵值遺失 |
| Admin TypeScript 型別檢查與建置 | `(cd apps/admin && npx tsc --noEmit)`、`npm run build --prefix apps/admin` | 0 / 0 | 通過（`tsc` 與 Vite 260 modules build 皆成功） | 驗證完已移除暫存 `apps/admin/node_modules` symlink 與 `dist/` |
| Admin S20.1–S20.3、audit 模組與 reload races Node DOM／API 測試 | `node --test apps/admin/tests/audit-ux5.test.mjs tests/modules/audit/*.test.mjs tests/e2e/ux5_uat/audit-reload-races.test.mjs` | 0 | 272 / 0 / 0 / 0（todo 0） | jsdom 1440×900，非真實瀏覽器截圖 |
| 文件、契約、Parity、SQL 與宿主啟動檢查 | `scripts/validate_docs.py`、`validate_contracts.py`、`check_contract_generator_parity.py`、`validate_sql.py`、`python3 -m longhao_platform.main --check` | 全為 0 | 14 modules、284 ops、522 schemas（515 pos / 528 neg）、69 events、240 acceptance cases、2819 SQL statements | 契約驗證不代表外部供應商或正式部署就緒 |
| Mock server 與 module runner 回歸 | `pytest -q mocks/test_server.py tests/test_run_module_tests.py` | 0 | 22 / 0 / 0 / 0 | 合成 mock |
| CI PG16 測試檔登錄閘門 | `pytest -q -rsx -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k "pg16"` | 0 | 8 / 0 / 0 / 0（41 deselected） | `test_postgres_http_workpaper_response` 位於已登錄之 `test_ux5_persistence_recovery.py` |
| UX5 UAT 稽核離線回執與鎖樣回歸 | `pytest -q -rsx -p no:cacheprovider tests/e2e/ux5_uat/test_audit.py` | 0 | 35 / 0 / 0 / 0 | 離線回執，無瀏覽器啟動 |
| UC-20 逐案子流程行為與 G1–G12 | `pytest -q -rsx -p no:cacheprovider tests/modules/audit/test_ux5_subflow_behavior.py` | 0 | 27 / 0 / 0 / 0 | 記憶體儲存與合成來源（詳見模擬邊界） |
| QA UX5 / UX4 端到端稽核套件 | `pytest -q -rsx -p no:cacheprovider qa/test_ux_v5_audit.py qa/test_ux_v4_audit.py` | 0 | 10 / 0 / 0 / 0 | 含封存後／報告後 G7 拒核回歸；`qa/test_ux_v4_audit.py` 單行 G10a 更新 |
| 合併進來之 `origin/dev` 訂閱回歸檢查 | `pytest -q -p no:cacheprovider qa/test_ux_v5_subscriptions.py` | 0 | 3 / 0 / 0 / 0 | 確認合併 `bf405c5f` 後訂閱流程與重建契約相容 |
| 其餘 `tests/modules/audit` 測試 | `pytest -q -rsx -p no:cacheprovider tests/modules/audit --ignore=tests/modules/audit/test_ux5_subflow_behavior.py` | 0 | 290 / 0 / 6 / 0 | 6 項 PG16 skip 需新候選 hosted runner 實跑，不可沿用本機 skip |
| 公開庫衛生、worktree 計畫與空白格式檢查 | `scripts/check_public_repository.py`、`scripts/prepare_worktrees.py --base HEAD`、`git show --format= --check HEAD` | 於最終 commit 核對 | 詳見 PR #603 與 handoff | — |

**6 項本機略過的 hosted PostgreSQL 16 案例（須由新候選 hosted `database-runtime-and-isolation` 取得實跑結果，不能沿用本機 skip）：**

- `tests/modules/audit/test_ux5_audit_migration.py:269`
- `tests/modules/audit/test_ux5_finding_extension.py:423`
- `tests/modules/audit/test_ux5_finding_extension_http.py:359`
- `tests/modules/audit/test_ux5_persistence_recovery.py:148`
- `tests/modules/audit/test_ux5_persistence_recovery.py:217`（自 `test_ux5_workpaper_response.py` 遷入）
- `tests/modules/audit/test_ux5_population_schema.py:56`

**尚待候選流程與外部環境完成：**

- GitHub hosted CI（新候選 `CANDIDATE_SHA` 的 `contracts-and-documentation`、`ux5-uat` 含 Chrome S20.1、`database-runtime-and-isolation` 含上述 6 項 PG16 案例；`68271aff` 因 merge conflict 無 CI run）。
- Hosted Chrome／Windows Edge 實機 1440×900 繁中畫面驗收：目前既有 `ux5-uat`／`ux5-uat-edge-windows.yml` 僅覆蓋 `S20.1` 探測，`S20.2` 與 `S20.3` 目前具備 `apps/admin/tests/audit-ux5.test.mjs` jsdom 1440×900 證據；因 `tests/e2e/ux5_uat/` 與 `.github/workflows/` 不在 `UX5-AUDIT` `write_scopes` 內，後續如需補 hosted 瀏覽器探測須透過 steward 協調範圍。
- `Claude2` 同 SHA 獨立審查。
- 公司正式治理政策核定（抽樣政策、風險等級、改善期限、展延上限、申報時程；目前維持 `TBD`）。
- 合併後由實際 merge SHA 重跑驗收並回填 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`（兩項 `required_acceptance` 均保留，未獲實證不填通過）。
