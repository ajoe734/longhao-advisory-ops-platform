# UX5-AUDIT-DEV-21　UC-20 稽核三條子流程逐案行為驗證與缺口對照

> **結案更新（`UX5-AUDIT`）：** 本文件保留 `DEV-21` 歷史盤點紀錄。原列之 **G1–G12（15 項 strict xfail）已於 `UX5-AUDIT` 全數關閉（0 xfailed）**；最新 UX4→UX5 差異表、缺口關閉對照、`TEST_SHA` 與 §0.7 驗收結果請見 [ux5-audit-acceptance.md](ux5-audit-acceptance.md)。

接回 [UX5-AUDIT 工作包](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 第 4 節的 UC-20-A、UC-20-B、UC-20-C（對應 W01 至 W04）。規格以 [UC_20.txt](../../../docs/ux-v5/text/UC_20.txt) 為準。

**原卡邊界聲明：** 原卡 `UX5-AUDIT` 保留原交付、`UX5-FOUNDATION` 相依、正式 migration、S20.1–S20.3 前端畫面與瀏覽器 UAT 及全部外部驗收。本卡只新增 `tests/modules/audit/test_ux5_subflow_behavior.py` 與本說明文件，未修改產品程式、OpenAPI 契約、資料庫 migration 或 `.github/workflows/ci.yml`。

**驗證結論：** 九案與三組跨切面負向案例共 12 例通過、0 略過。請求都走正式 `/api/v1/audit` HTTP 入口，但**其中 11 例替換了 M14 來源與抽樣設定（見下節），通過只代表稽核模組在取得合格母體宣告後的行為，不代表目前組裝可以鎖樣**。未替換時，封存一律回 `409 AUDIT_POPULATION_UNVERIFIED`（G12），A-N01 到不了鎖樣，依賴封存的 B、C 案例也到不了報告。

對照 `UC_20.txt` 有 **12 項產品缺口（G1–G12）**，拆成 15 個 strict xfail 案例另計，九案不能視為全部驗收通過。建議優先處理：

- **G12（A-N01）**：組裝後的 M14 沒有 `audit_population_manifest`，任何計畫都無法核實母體或鎖樣。這是其他鎖樣相關驗收的前置條件。
- **G3（A-E01）**：`409 AUDIT_POPULATION_OUTCOME_GAP` 未列出缺失的結果類型，補齊後公開的 `AuditPlanDetail` 也沒有保留最初缺口。
- **G9（C-N01）**：沒有再發缺失端點或 `related_finding_id`，無法在保留原結案依據下另立關聯缺失。
- **G10a、G10b（C-E01）**：缺運作證明仍可結案，退回也不收結構化的 `unmet_conditions`。

## 模擬範圍

全部案例使用記憶體儲存與合成身分。另有三種替換，只換外部來源、設定或時鐘。HTTP 路由、命令匯流排、授權、`verify_population`、選樣、鎖定、冪等與稽核寫入都跑正式碼。

| 替換 | 換掉什麼 | 受影響的通過案例 | 受影響的缺口案例 |
| --- | --- | --- | --- |
| `population_desk` | 以 `test_ux5_population_lock.py` 的 `Source` 取代整個 M14 讀取來源（事件頁與母體宣告都是合成），並把 `sampling_policy` 由 `None` 換成合成的 `POLICY` | A-N01、A-E01、A-E02 | G2a、G2b、G3、G4 |
| `synthetic_control_population`（多數案例經 `build_finding_plan` 使用） | 保留 M14 產生的成功事件與分頁，在末頁加入一筆合成 `failed` 事件，並注入母體完整性宣告與抽樣政策。只在核定至封存期間生效 | B-N01、B-E01、C-N01、C-E01、C-E02、三組負向案例 | G5a、G5b、G8、G9、G10a、G10b、G11 |
| `extension_clock` | 替換 `modules.audit.finding_extension.utc_now`，只移動展延模組的時鐘，不改已存資料 | C-E01、C-E02 | G11 |

- 三種替換都沒有用到的是 B-E02、G1、G6、G7、G12。B-E02 只取樣而不封存，所以在目前組裝可完成。
- 抽樣政策預設為 `None`，屬公司待核定設定（TBD），不列為產品缺陷。G12 接線後仍須有核定政策才能鎖樣。
- G12 接線後，B-E02 以單筆成功事件取樣的步驟會改回 `409 AUDIT_POPULATION_OUTCOME_GAP`，屆時該案例需改用合格母體。G10a 修好後，以純文字改善說明結案的案例也需補上運作證明。兩者都會直接報錯，不會被 xfail 掩蓋。

## 版本、候選 SHA 與實跑結果

- 分支：`claude2/ux5-audit-dev-21`，承接 PR #505 的 `8baf4d198344e5511837816f606c18f78f54cb74`（`antigravity2/ux5-audit-dev-21`），保留原提交歷史。
- 基底：`origin/dev@7f17189ae0356a3fdd3c6bf40e7021d6ea025581`。
- 測試實跑版（`TEST_SHA`）：`f919b211b3f9acaea466b9a7dba3bdec92e887ee`。其後只提交本說明文件。最終候選完整 SHA 記於 PR head 與 handoff 的 `candidate_sha`，可用下列命令核對差異僅限本檔：

```bash
git diff --exit-code f919b211b3f9acaea466b9a7dba3bdec92e887ee HEAD -- . ':!tests/modules/audit/ux5-subflow-behavior.md'
```

- 執行環境：本 VM，Python 3.12.3、pytest 9.2.0（repo `.venv`）。未啟動 dev server、瀏覽器或 Docker Compose，也未新增需登錄 PG16 測試清單的儲存測試。
- hosted CI 與 Claude 獨立審查由候選流程寫入，本文件不預填結果。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
# T：本卡新增逐案行為驗證與 strict xfail 缺口案例
python3 -m pytest -v -rsx -p no:cacheprovider tests/modules/audit/test_ux5_subflow_behavior.py
# R：audit 模組全套測試（含 T）
python3 -m pytest -q -rsx -p no:cacheprovider tests/modules/audit
# Q：引用的既有 v4 稽核測試
python3 -m pytest -q -rsx -p no:cacheprovider qa/test_ux_v4_audit.py
# C：文件、公開 repo 檢查與空白格式檢查
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git show --format= --check HEAD
```

| 命令 | 退出碼 | 通過 | xfail | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| T | 0 | 12 | 15 | 0 | 0 | 12 例正式行為與負向驗證；15 例為 G1–G12 的 strict xfail（取自同版 R 的本檔結果） |
| R | 0 | 297 | 15 | 0 | 5 | 含 T 的 27 例（1718.99s，2 warnings）；5 項略過皆為既有需 hosted PG16 runner 的儲存／RLS 測試（列於下） |
| Q | 0 | 6 | 0 | 0 | 0 | 既有 `qa/test_ux_v4_audit.py` 回歸（104.79s，2 warnings） |
| C | 0 | — | — | 0 | — | `validate_docs.py`、`check_public_repository.py` 與 `git show --format= --check HEAD` 均通過 |

R 中既有的 5 項略過（皆非本卡檔案，需授權 hosted PG16 runner）：

- `tests/modules/audit/test_ux5_audit_migration.py:269`
- `tests/modules/audit/test_ux5_finding_extension.py:415`
- `tests/modules/audit/test_ux5_finding_extension_http.py:351`
- `tests/modules/audit/test_ux5_persistence_recovery.py:147`
- `tests/modules/audit/test_ux5_population_schema.py:56`

R 與 T 的 2 則警告皆來自第三方套件（`fastapi/telemetry/_api.py:10` 與 `fastapi/testclient.py:1` 的棄用警告）。

## 九案與負向案例逐案對照

未註明檔名的測試皆位於 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)。既有測試只引用、不重寫。

| 案例 ID | 本卡具名測試 | 引用的既有測試 | 已符合行為 | 產品缺口（strict xfail） |
| --- | --- | --- | --- | --- |
| UX5-UC-20-A-N01 | `test_uc20_a_n01_plan_approval_full_population_and_deterministic_lock` | `qa/test_ux_v4_audit.py`: `test_plan_sample_to_report_and_independent_recheck`；`test_ux5_population_lock.py`: `test_capture_checks_all_pages_and_binds_the_full_population`、`test_reproducible_lock_preserves_originals_and_one_atomic_receipt`；`tests/e2e/ux5_uat/test_audit.py`: `test_workbench_and_audit_share_one_partial_selection` | 擬定計畫（`draft`、`policy_status=TBD`）、核定前讀母體回 `409`、被查單位與主查自核遭拒、異人核定轉 `fieldwork`、在合成母體宣告與抽樣政策下，讀含 `success`/`failed`/`denied` 完整母體、確定性抽樣並鎖定快照轉 `evidence_ready`，稽核與 outbox 序號 1–5 連貫 | G1、G2a、G2b、G12 |
| UX5-UC-20-A-E01 | `test_uc20_a_e01_completed_only_population_blocks_lock_until_supplemented` | `test_ux5_population_lock.py`: `test_inadequate_coverage_even_when_provider_confirms_the_manifest`、`test_nonempty_sample_is_not_a_lock`；`tests/e2e/ux5_uat/test_audit.py`: `test_same_fixture_gap_recovery_and_stored_lock` | 母體僅含 `success` 時，`allowed_actions` 不含 `seal_audit_evidence_pack`，選樣回 `409 AUDIT_POPULATION_OUTCOME_GAP`、鎖定回 `409 AUDIT_SAMPLE_REQUIRED` 且版本不變；補齊全部結果類型後可完成選樣與鎖定快照 | G3 |
| UX5-UC-20-A-E02 | `test_uc20_a_e02_approved_plan_stays_immutable_and_emergency_project_preserves_completed_audit` | `test_ux5_population_lock.py`: `test_declared_ledger_revision_cannot_replace_first_selection` | 已完成報告（`reported`、`v7`）的原年度計畫不得再核定或補選樣（`409 AUDIT_STATE_CONFLICT`）；另立緊急專案計畫可獨立執行並鎖樣，原年度計畫內容與 `report_sha256` 完全保留 | G4 |
| UX5-UC-20-B-N01 | `test_uc20_b_n01_immutable_evidence_snapshot_workpaper_and_finding_handoff` | `qa/test_ux_v4_audit.py`: `test_plan_sample_to_report_and_independent_recheck`；`test_ux5_snapshot_access.py`: `test_http_current_reader_and_trace_get_only_the_original_version` | 可讀回不可變原件快照並比對欄位與 `source_sha256`；建立底稿並開立 `open` 缺失後，`allowed_actions` 不含 `issue_audit_report`，嘗試出具報告回 `409 AUDIT_REPORT_NOT_READY` | G5a、G5b |
| UX5-UC-20-B-E01 | `test_uc20_b_e01_missing_original_evidence_preserved_and_supplemental_never_rewrites_event_time` | `qa/test_ux_v4_audit.py`: `test_source_within_exact_scope_period_and_no_aml_bypass`；`test_ux5_snapshot_access.py`: `test_service_later_page_update_does_not_rebuild_the_pack` | 核定後責任單位補交佐證會另立新事件且不改寫原事件 `occurred_at` 與 `evidence_asset_ids`；嘗試將後補事件選入原核定計畫遭 `404 AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE` 拒絕；封存後快照與原件一致，底稿與缺失保留原缺失事實 | G6 |
| UX5-UC-20-B-E02 | `test_uc20_b_e02_restricted_evidence_blocked_without_clearance_and_logged_when_authorized` | `test_ux5_evidence_isolation.py`: `test_restricted_sibling_is_neither_listed_nor_a_sample_even_for_dual_role`、`test_remediation_assignment_does_not_authorize_sources_or_snapshots`；`test_ux5_snapshot_access.py`: `test_http_revoked_reader_blocks_previously_readable_sample`、`test_http_composed_m14_records_access_separately_from_the_archived_event` | 無權限申請或讀取受限 AML 匯出皆回 `403 restricted_evidence_forbidden` 且不外洩敏感內容、並留拒絕稽核；具權限角色建立限目的匯出後，讀取留 `aml_restricted` 成功稽核；計畫快照對責任單位回 `403`、對跨租戶與 `platform-admin` 回 `404`（皆帶 `Cache-Control: no-store`），具法遵權限的主查未經核准也不能抽樣受限事件（`404`，符合規格），授權讀取留 `m14.list_audit_events` 稽核 | G7 |
| UX5-UC-20-C-N01 | `test_uc20_c_n01_remediation_enters_submitted_only_and_requires_independent_close` | `qa/test_ux_v4_audit.py`: `test_plan_sample_to_report_and_independent_recheck`；`test_ux5_evidence_isolation.py`: `test_assigned_readers_can_repeat_only_the_approved_page_and_original` | 責任單位工作區僅見指派缺失、不含底稿與來源事件 ID；提交改善後只進入 `submitted`；責任人（`403 AUTHORIZATION_DENIED`）、兼任稽核的責任人（`404 AUDIT_PLAN_NOT_FOUND`）與主查（`403 AUDIT_INDEPENDENT_REVIEW_REQUIRED`）皆不得自行結案；獨立覆核人結案後主查方可出具董事會報告（`audience=board`、`report_sha256`） | G8、G9 |
| UX5-UC-20-C-E01 | `test_uc20_c_e01_insufficient_proof_returns_finding_without_resetting_deadline` | `qa/test_ux_v4_audit.py`: `test_plan_sample_to_report_and_independent_recheck`；`test_ux5_finding_extension.py`: `test_extension_before_the_deadline_does_not_make_a_later_close_on_time` | 僅宣導提交被獨立覆核退回為 `returned`，原 `due_on` 不變；時鐘過原期限後 `original_overdue` 與 `effective_overdue` 皆為 `True`；退回中不得直接出報告或重審；重送後持舊 `submission_sha256` 結案回 `409 AUDIT_REMEDIATION_HASH_MISMATCH`，持新雜湊方得結案且完整保留兩次提交與兩次覆核 | G10a、G10b |
| UX5-UC-20-C-E02 | `test_uc20_c_e02_overdue_extension_keeps_original_deadline_and_overdue_fact` | `test_ux5_finding_extension.py`: `test_late_approval_keeps_the_overdue_fact`；`test_ux5_finding_extension_http.py`: `test_owner_requests_and_named_reviewer_approves`、`test_late_approval_keeps_the_overdue_fact`、`test_access_refusals_leave_a_denial_entry` | 逾期後申請展延保留原 `due_on` 與 `original_overdue=True`、`policy_status=TBD`；責任人自核與主查代核皆遭拒並留拒絕稽核；獨立覆核人核定後 `effective_due_on` 更新而 `due_on` 與 `original_overdue=True` 不變，申請與核定兩份快照皆保留當時逾期事實 | G9、G11 |

### 跨切面負向案例

| 類別 | 本卡具名測試 | 引用的既有測試 | 驗證重點 |
| --- | --- | --- | --- |
| 越權與 SoD | `test_negative_unauthorized_and_sod_refusals_leave_zero_mutations` | `qa/test_ux_v4_audit.py`: `test_audit_isolation_and_readiness`；`test_ux5_population_lock.py`: `test_only_assigned_human_lead_may_sample_or_lock` | 未認證（`401`）、非人類服務（`403 AUDIT_STAFF_REQUIRED`）、責任人越權執行計畫／報告指令（`403`）、覆核人越權執行主查指令（`403 AUDIT_LEAD_REQUIRED` 並留拒絕稽核）、他人責任人操作缺失或展延（`404`）、跨租戶與 `platform-admin`（`404`），皆不改寫業務狀態、事件或收據 |
| 缺失與過期版本 | `test_negative_stale_or_missing_if_match_refused_across_lifecycle` | `test_ux5_conditional_headers.py`: `test_ambiguous_if_match_never_selects_a_version`、`test_single_or_missing_if_match_keeps_existing_errors` | 涵蓋 `approval`、`samples`、`evidence-pack`、`workpapers`、`findings`、`remediation`、`extensions`、`review`、`reports` 九個寫入路由：缺 `If-Match` 回 `428 AUDIT_IF_MATCH_REQUIRED`，舊版與未來版回 `412 STALE_AGGREGATE_VERSION`，零副作用 |
| 同鍵重送與 payload 衝突 | `test_negative_idempotent_replay_and_payload_conflict_never_duplicate_records` | `test_ux5_idempotency_headers.py`: `test_only_a_single_key_can_replay`、`test_every_plan_command_accepts_the_original_key_after_rejection`；`test_ux5_json_member_uniqueness.py`: `test_duplicate_note` | 涵蓋建立、核定、抽樣、封存、底稿、缺失、展延申請、改善提交、**獨立複查（`review`）**、報告十個指令：同鍵重送回 `Idempotency-Replayed: true` 且結果相同、儲存快照零變動；同鍵改 payload 回 `409 IDEMPOTENCY_PAYLOAD_CONFLICT`，不重複建立資料 |

## §0.7 驗收對照表

| 驗收項 | 原始碼依據與契約／測試位置 | 實跑結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 九案具名測試或可重現缺口紀錄 | `tests/modules/audit/test_ux5_subflow_behavior.py`（9 案通過，另 15 個 strict xfail 案例對應 G1–G12） | 九案均有具名測試；12 項缺口另計 | `T` exit 0；`f919b211b3f9acaea466b9a7dba3bdec92e887ee`；上表「九案與負向案例逐案對照」 | 缺口 G1–G12 待原卡決定修補，不代表九案產品全數達標 |
| 正式 HTTP 入口、核對終態／版本／稽核且不直改儲存 | `apps/api/src/modules/audit/http.py` `register`；`commit()`／`refuse()` 僅讀 `runtime.store` 驗證 audit/outbox/receipt 增量 | 通過 | `T` exit 0；`12 passed, 0 failed` | 記憶體儲存、合成身分及「模擬範圍」所列三種替換；未經真實 PG16 HTTP 組裝 |
| 只含已完成母體不得鎖定且補齊後保留最初缺口與新快照 | `apps/api/src/modules/audit/population.py` `verify_population`、`lock_selection`；`test_uc20_a_e01_*`；G3 | 部分通過（阻擋與補齊鎖樣已過；G3 缺口 strict xfail） | `T` exit 0；`test_uc20_a_e01_*` PASSED、`test_gap_g3_*` XFAIL | 錯誤訊息未列缺項且補齊後未保存最初缺口（G3）；鎖樣依賴合成母體宣告，正式 M14 未接線（G12） |
| 計畫變更以新版本執行且原完成查核保留 | `apps/api/src/modules/audit/service.py` `_approve`、`_sample`；`test_uc20_a_e02_*`；G4 | 部分通過（原計畫不可改且緊急專案獨立已過；G4 缺口 strict xfail） | `T` exit 0；`test_uc20_a_e02_*` PASSED、`test_gap_g4_*` XFAIL | 尚無計畫變更端點與 `supersedes_plan_id`/`resource_impact`（G4） |
| 原證據缺失保留缺失事實且後補不改原事件時間 | `apps/api/src/modules/audit/evidence.py` `M14AuditEvidence.capture`；`test_uc20_b_e01_*`；G6 | 部分通過（時間不改寫與阻擋後補選樣已過；G6 缺口 strict xfail） | `T` exit 0；`test_uc20_b_e01_*` PASSED、`test_gap_g6_*` XFAIL | `AuditWorkpaperRequest` 強制 `sample_ids minItems=1` 且無 `missing_evidence`（G6） |
| 未取得調閱授權不回敏感內容且授權調閱留痕 | `apps/api/src/modules/audit/evidence.py` `_observable`、`require_source_access`；`test_uc20_b_e02_*`；G7 | 部分通過（阻擋、隔離與留痕已過；G7 缺口 strict xfail） | `T` exit 0；`test_uc20_b_e02_*` PASSED、`test_gap_g7_*` XFAIL | 尚無計畫內限目的調閱申請與核准路徑（G7） |
| 提交改善只進待複查且不能自行結案 | `apps/api/src/modules/audit/service.py` `_remediate`、`_review`；`test_uc20_c_n01_*`；G8 | 通過（結構化欄位缺口 G8 另計） | `T` exit 0；`test_uc20_c_n01_*` PASSED、`test_gap_g8_*` XFAIL | `AuditRemediationRequest` 僅收 `summary` 與 `evidence_text`（G8）；走到報告依賴合成母體宣告（G12） |
| 缺運作證明時複查退回且原期限不歸零 | `apps/api/src/modules/audit/service.py` `_review`；`finding_extension.py` `_deadlines`；`test_uc20_c_e01_*`；G10 | 部分通過（退回後原期限與逾期計算不歸零已過；G10a、G10b 缺口 strict xfail） | `T` exit 0；`test_uc20_c_e01_*` PASSED、`test_gap_g10a_*`、`test_gap_g10b_*` XFAIL | 系統未阻擋無運作證明的結案（G10a），退回不收 `unmet_conditions`（G10b） |
| 展延核定保留原期限與逾期事實且再發另立關聯缺失 | `apps/api/src/modules/audit/finding_extension.py` `request`、`decide`、`view`；`test_uc20_c_e02_*`；G9、G11 | 部分通過（展延保留原期限與逾期事實已過；G9/G11 strict xfail） | `T` exit 0；`test_uc20_c_e02_*` PASSED、`test_gap_g9_*` & `test_gap_g11_*` XFAIL | 無再發缺失端點／關聯欄位（G9）；公開回應與報告未帶展延與指標（G11） |
| 越權、過期版本、同鍵重送負向案例 | `apps/api/src/modules/audit/http.py` `_expected_version`、`_idempotency_key`、`mutate`；三組 `test_negative_*` | 通過 | `T` exit 0；3 個負向測試全數 PASSED | 另含 `review` 重送／衝突斷言；重複 header 等細節引用既有專檔 |
| 已符合實跑通過零略過、缺口以 strict xfail 另計 | `test_ux5_subflow_behavior.py` | 通過 | `T` exit 0：`12 passed, 15 xfailed, 0 skipped, 0 failed` | 通過案例的模擬範圍見上文 |
| `tests/modules/audit` 全套退出 0 且文件附候選 SHA／命令／對照 | `tests/modules/audit/`、`tests/modules/audit/ux5-subflow-behavior.md` | 通過 | `R` exit 0：`297 passed, 5 skipped, 15 xfailed`；`TEST_SHA=f919b211b3f9acaea466b9a7dba3bdec92e887ee` | 5 項既有 PG16 略過待 hosted runner 驗證 |
| 差異僅含兩指定檔且同版 CI 通過並由 Claude 獨審 | `git diff --name-only origin/dev...HEAD` | 檔案範圍已準備；CI／獨審待執行 | `C` exit 0；PR 與 handoff 綁定同一 `CANDIDATE_SHA` | hosted CI 與 Claude 獨立審查目前 `pending` |

## 產品缺口清單（G1–G12）

`G2`、`G5`、`G10` 各含兩項獨立要求，拆成 a、b 兩個案例，任一項修好即可單獨關閉。15 個案例共用 `@product_gap`，即 `pytest.mark.xfail(strict=True, raises=ProductGap)`：

- `ProductGap` 只在收到清單所列的已知缺口回應時拋出。前置步驟失敗、版本衝突或其他拒絕碼都是一般錯誤，會讓測試直接失敗。
- 版本取自前一回應，修好後不會被自己造成的 `412` 擋住。
- 新端點與欄位名稱是本卡提出的暫定形狀，正式契約由 API steward 決定。若採用不同名稱，案例仍會因 `404` 或 `422` 算成 XFAIL，所以關閉缺口時須先把測試改成正式契約。

單項重現命令：

```bash
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -m pytest -v -rsx -p no:cacheprovider tests/modules/audit/test_ux5_subflow_behavior.py -k <測試名稱>
```

| 編號 | 對應案例／原卡單元 | strict xfail 測試名稱 | 涉及程式與契約位置 | 實際輸出／缺口 | 規格預期（`UC_20.txt`） |
| --- | --- | --- | --- | --- | --- |
| G1 | A-N01 步驟 1 / W01 | `test_gap_g1_a_n01_plan_scope_supports_research_member_aml_and_permission_workflows` | `api/openapi.yaml` `AuditPlanScope.aggregate_type` | `research_report` 等非財會工作流遭 `422` 拒絕；僅允許 9 種 M14 財會／異常／匯出類型 | 可選研究、會員、收退款、AML、權限等實際流程 |
| G2a | A-N01 步驟 2 / W01 | `test_gap_g2a_a_n01_unapproved_plan_can_be_returned_revised_and_resubmitted` | `apps/api/src/modules/audit/http.py` `register`；`service.py` `_approve` | `approval` 不收 `decision=return`（`422`），也沒有修正計畫的端點（`PATCH` 回 `405`） | 未核定計畫可退回、修正範圍或資源後重送 |
| G2b | A-N01 步驟 3、4 / W01 | `test_gap_g2b_a_n01_locked_plan_exposes_population_and_lock_basis` | `service.py` `_view` | 已存的 `population`、`sample_lock` 被 `_view` 濾除，讀者看不到 | 留存並可檢視完整母體與選樣鎖定依據 |
| G3 | A-E01 / W01 | `test_gap_g3_a_e01_population_gap_names_missing_outcomes_and_persists_after_supplement` | `apps/api/src/modules/audit/population.py` `verify_population`；`service.py` `_view` | `409 AUDIT_POPULATION_OUTCOME_GAP` 未列出漏掉的結果類型；補齊鎖樣後回應不含最初缺口與母體歷程 | 指出漏掉類型，補齊後保留最初缺口與新快照 |
| G4 | A-E02 / W01 | `test_gap_g4_a_e02_plan_change_creates_linked_new_version_with_resource_impact` | `apps/api/src/modules/audit/http.py` `register`；`api/openapi.yaml` `AuditPlanRequest` | 無 `/plans/{id}/amendments` 端點，亦不接受 `supersedes_plan_id` 或 `resource_impact` | 顯示新範圍與資源影響，以核定新版本關聯執行 |
| G5a | B-N01 步驟 3 / W02 | `test_gap_g5a_b_n01_responsible_unit_can_explain_without_rewriting_the_original` | `apps/api/src/modules/audit/http.py` `register` | 沒有責任單位說明端點（`404`） | 責任單位只能加說明，不改原事件時間 |
| G5b | B-N01 步驟 2、4 / W02 | `test_gap_g5b_b_n01_workpaper_records_control_precedence_and_limitations` | `api/openapi.yaml` `AuditWorkpaperRequest` | 底稿不收控制先後核對與限制欄位（`422`） | 核對控制是否先於行為成立，結論可明示限制 |
| G6 | B-E01 / W02 | `test_gap_g6_b_e01_missing_original_event_can_be_documented_as_nonexistent_workpaper` | `api/openapi.yaml` `AuditWorkpaperRequest` | 強制 `sample_ids minItems=1` 且禁止 `missing_evidence` 欄位 | 原證據不存在時仍可在底稿記錄缺失類型與不存在狀態 |
| G7 | B-E02 / W04 | `test_gap_g7_b_e02_plan_member_requests_and_receives_limited_restricted_access` | `apps/api/src/modules/audit/http.py` `register`；`evidence.py` `_observable` | 計畫主查送出限目的調閱申請回 `404`（無此路由），沒有申請與核准路徑 | 無授權的計畫成員申請，由具權限且非申請人者核准。申請中不揭露，核准後才可取證 |
| G8 | C-N01 步驟 1–3 / W03 | `test_gap_g8_c_n01_structured_root_cause_operating_proof_and_recheck_sample` | `api/openapi.yaml` `AuditRemediationRequest`；`service.py` `_remediate` | 僅收 `summary`、`evidence_text`，不收 `root_cause`、`corrective_actions`、`evidence_asset_ids` | 結構化記錄根因、可檢驗措施與新控制運作證明附件 |
| G9 | C-N01 步驟 4 / W03 | `test_gap_g9_c_n01_recurrence_opens_linked_finding_preserving_prior_closure` | `apps/api/src/modules/audit/http.py` `register`；`api/openapi.yaml` `AuditFindingRequest` | 無 `/recurrence` 端點，亦不接受 `related_finding_id` | 後續再發同類缺失時另立關聯新缺失並保留原結案依據 |
| G10a | C-E01 / W03 | `test_gap_g10a_c_e01_closing_without_operating_proof_is_blocked` | `apps/api/src/modules/audit/service.py` `_review` | 只有宣導文字、沒有運作證明，仍可 `close`（`200`） | 缺少運作證明時複查不得通過 |
| G10b | C-E01 / W03 | `test_gap_g10b_c_e01_return_lists_unmet_conditions` | `api/openapi.yaml` `AuditFindingReview` | 退回不收 `unmet_conditions`（`422`） | 退回時列出未滿足條件 |
| G11 | C-E02 指標 / W03 | `test_gap_g11_c_e02_published_plan_and_board_report_expose_extensions_overdue_and_rates` | `apps/api/src/modules/audit/service.py` `_FINDING_UNPUBLISHED`、`_report`；`api/openapi.yaml` `AuditBoardReport` | 公開 `AuditPlanDetail` 移除 `extensions`；`AuditBoardReport` 缺逾期數、展延數、按期有效改善率與再發率 | 治理報告可檢視展延、逾期事實與成效考核指標 |
| G12 | A-N01 步驟 3、4 / W01 | `test_gap_g12_a_n01_composed_m14_declares_the_population` | `apps/api/src/modules/audit/evidence.py` `capture`；`apps/api/src/modules/finance_control/service.py` 無 `audit_population_manifest`（[母體契約](../../../database/proposals/ux-v5/audit/population-lock-contract.md)亦載明） | 未替換任何來源時，建立、核定、取樣成功，封存回 `409 AUDIT_POPULATION_UNVERIFIED`。母體未經核實，樣本仍先收下 | 由來源獨立宣告母體筆數與完整性，核實後才能鎖樣。單一成功事件的母體應以 `AUDIT_POPULATION_OUTCOME_GAP` 擋下 |

G7 不把「具法遵權限的主查不能直接抽樣受限證據」列為缺陷。未經核准即拒絕符合規格，也是既有測試 `test_restricted_sibling_is_neither_listed_nor_a_sample_even_for_dual_role` 要求的行為。核准人通常不在計畫成員內，正式路由需有自己的可見性檢查，不能直接沿用 `_plan_visibility`。

## 缺口可關閉性驗證

附錄的 pytest 外掛在行程內為每項缺口補上最小的符合規格修正，再執行原案例。它只用來證明案例能分辨修好與未修好，不是產品修正，也不是驗收證據。

| 執行 | 命令 | 結果 |
| --- | --- | --- |
| 未修改產品 | `T` | 15 項 XFAIL |
| 模擬修正版 | `UX5_AUDIT_SIMULATE=fixed`，加 `-p ux5_audit_simulated_fix -k test_gap` | 15 項全為 `XPASS(strict)`，pytest 因此退出 1，符合預期 |
| 前置步驟故障 | `UX5_AUDIT_SIMULATE=broken`，其餘同上。核定一律回 `409 SIMULATED_BROKEN_PREREQUISITE` | 需要核定的 13 項直接 FAILED，沒有被算成 xfail。G1、G2a 的缺口在核定之前就出現，仍為 XFAIL |

```bash
mkdir -p /tmp/ux5audit
sed -n '/^```python$/,/^```$/p' tests/modules/audit/ux5-subflow-behavior.md | sed '1d;$d' > /tmp/ux5audit/ux5_audit_simulated_fix.py
UX5_AUDIT_SIMULATE=fixed PYTHONPATH=.:apps/api/src:/tmp/ux5audit PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -m pytest -v -rfE -p no:cacheprovider -p ux5_audit_simulated_fix tests/modules/audit/test_ux5_subflow_behavior.py -k test_gap
```

## 獨審退修對照（`8baf4d198344e5511837816f606c18f78f54cb74`）

| Finding | 修改位置 | 舊版重現 → 修正版結果 | 證據 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| F1 缺口修好後仍 XFAIL | `ProductGap`、`product_gap`、`met`；G2a、G2b、G10a、G10b | 以獨審的 `/tmp/audit21probe/test_probe.py` 在舊候選快照重跑：2 failed、2 passed。G10 得 `(200, 412)`，G2 停在 `commit` 的 `412` → 15 項在模擬修正版皆為 `XPASS(strict)` | 上節命令 | 模擬修正不等於正式契約 |
| F1 同類問題（自查） | G3 補齊後的版本改讀目前計畫；G4、G9 依序嘗試兩種契約形狀並核對關聯欄位；G5 拆為 a、b；G8 核對欄位確有留存 | 舊版 G9 在計畫已出報告後才新增關聯缺失，若產品採 `related_finding_id`，會被既有 `AUDIT_STATE_CONFLICT` 擋下（讀碼判定）；G4、G5、G9 只要一條路徑回 201 就算修好 → 已修正 | 同上 | 同上 |
| F2 G7 通過路徑不成立 | G7 改由計畫主查 `internal-auditor` 申請，`dual-auditor` 核准，只驗申請與核准路徑 | 舊版申請人不是計畫成員，讀該計畫得 `404 AUDIT_PLAN_NOT_FOUND` → 新版拒絕只來自路由不存在，模擬修正版 XPASS | 同上；既有隔離測試在 `R` 通過 | 核准人角色與路由待正式契約 |
| F3 模擬範圍與母體宣告 | 本文件「模擬範圍」與結論、測試檔開頭說明；新增 G12 | 未替換的組裝封存得 `409 AUDIT_POPULATION_UNVERIFIED` → 以 strict xfail 記錄，模擬宣告後 XPASS | `T`、上節命令 | 正式 M14 接線與抽樣政策由原卡處理 |

## 保留給原卡 `UX5-AUDIT`

- `UX5-FOUNDATION` 相依與跨模組組裝
- 正式資料庫 migration 與 hosted PostgreSQL 16 多連線／RLS 驗證（含 R 略過的 5 項既有案例）
- S20.1–S20.3 前端畫面與 Chrome 瀏覽器端到端 UAT
- 正式治理政策核定（抽樣方法／風險等級／改善與展延上限／董事會申報時程，目前皆維持 `TBD`）
- 產品缺口 G1–G12 的修補優先序與實作派工（接回 W01–W04），其中 G12 需與 M14 來源負責方共同接線
- 原卡全部 `required_acceptance` 與外部驗收

## 附錄：模擬修正版外掛

<details>
<summary>ux5_audit_simulated_fix.py</summary>

```python
"""Pytest plugin: patch the smallest conforming product change for each UC-20 gap, in this process only.

UX5_AUDIT_SIMULATE=fixed  every gap test must become XPASS(strict).
UX5_AUDIT_SIMULATE=broken approval fails; tests that need it must fail outright, never xfail.
"""
import os
import re
from copy import deepcopy
from dataclasses import replace
from uuid import UUID

import pytest
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from longhao_platform.bus import HandlerSpec
from longhao_platform.types import Command, PlatformError, Request as PlatformRequest
from modules.audit import evidence, http
from modules.audit.evidence import AUDITOR, OWNER
from modules.audit.population import digest
from modules.audit.service import APPROVE, PLAN, AuditService
from modules.finance_control.service import FinanceControlService

TEXT = {"type": "string"}


def admit_fields(patch, name, **fields):
    components = deepcopy(evidence._components())
    components["schemas"][name]["properties"].update(fields)
    patch.setattr(evidence, "_components", lambda: components)
    patch.setattr(http, "_components", lambda: components)


def add_commands(patch, *commands):
    """Mount extra commands on the composed bus and router, as http.register does for its own."""
    real = http.register

    def mount(runtime, router, audit, method, path, name, roles, handler, status):
        runtime.commands.register(HandlerSpec(f"m14.{name}", PLAN, "M14", roles, handler.__get__(audit)))

        async def endpoint(request: Request, plan_id: UUID):
            principal = runtime.authenticator.authenticate(
                PlatformRequest(request.method, request.url.path, dict(request.headers)))
            body = {**await request.json(), **{k: v for k, v in request.path_params.items() if k != "plan_id"}}
            done = runtime.commands.execute(Command(
                f"m14.{name}", PLAN, plan_id, http._expected_version(request), http._idempotency_key(request),
                body, UUID(request.state.correlation_id)), principal)
            return JSONResponse(dict(done.response), status)

        router.add_api_route("/plans/{plan_id}" + path, endpoint, methods=[method])

    def register(runtime):
        real(runtime)
        audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
        router = APIRouter(prefix="/audit")
        for command in commands:
            mount(runtime, router, audit, *command)
        runtime.include_router(router)

    patch.setattr(http, "register", register)


def wrap(patch, owner, name, make):
    patch.setattr(owner, name, make(getattr(owner, name)))


def show(patch, extra):
    wrap(patch, AuditService, "_view", lambda real: lambda self, record, actor: {
        **real(self, record, actor), **extra(record)})


def g1(patch):
    kinds = evidence._components()["schemas"]["AuditPlanScope"]["properties"]["aggregate_type"]["enum"]
    admit_fields(patch, "AuditPlanScope", aggregate_type={"enum": [*kinds, "research_report"]})


def g2a(patch):
    admit_fields(patch, "AuditReason", decision={"enum": ["approve", "return"]})

    def approve(real):
        def run(self, record, cmd, actor):
            if cmd.payload.get("decision") != "return":
                return real(self, record, cmd, actor)
            self._reviewer(record, actor)
            return self._complete(record, cmd, actor, "return")
        return run

    def revise(self, record, cmd, actor):
        self._lead(record, actor, {"draft"})
        record.update(cmd.payload)
        return self._complete(record, cmd, actor, "create")

    wrap(patch, AuditService, "_approve", approve)
    add_commands(patch, ("PATCH", "", "revise_audit_plan", AUDITOR, revise, 200))


def g2b(patch):
    show(patch, lambda record: {k: record[k] for k in ("population", "sample_lock") if k in record})


def g3(patch):
    gaps = {}

    def verify(real):
        def run(plan, manifest, covered, proof):
            try:
                return real(plan, manifest, covered, proof)
            except PlatformError as error:
                if error.code != "AUDIT_POPULATION_OUTCOME_GAP":
                    raise
                missing = sorted({"denied", "failed", "success"} - {row["outcome"] for row in manifest})
                gaps.setdefault(plan["id"], []).append(missing)
                raise PlatformError(409, error.code, "缺少結果類型：" + "、".join(missing)) from error
        return run

    wrap(patch, evidence, "verify_population", verify)
    show(patch, lambda record: {"population_history": gaps[record["id"]]} if record["id"] in gaps else {})


def g4(patch):
    admit_fields(patch, "AuditPlanRequest", supersedes_plan_id=TEXT, resource_impact=TEXT)


def g5a(patch):
    def explain(self, record, cmd, actor):
        paper = next(row for row in record["workpapers"] if row["id"] == cmd.payload["workpaper_id"])
        paper.setdefault("responses", []).append(cmd.payload["explanation"])
        return self._complete(record, cmd, actor, "workpaper")

    add_commands(patch, ("POST", "/workpapers/{workpaper_id}/responses", "explain_audit_workpaper", OWNER, explain, 201))


def g5b(patch):
    admit_fields(patch, "AuditWorkpaperRequest", control_precedence_verified={"type": "boolean"}, limitations=TEXT)


def g6(patch):
    admit_fields(patch, "AuditWorkpaperRequest", sample_ids={"type": "array"}, missing_evidence={"type": "array"})


def g7(patch):
    def request(self, record, cmd, actor):
        self._lead(record, actor, {"fieldwork"})
        record.setdefault("access_requests", []).append({**cmd.payload, "id": str(cmd.correlation_id), "state": "pending"})
        return self._complete(record, cmd, actor, "approve")

    def decide(self, record, cmd, actor):
        # The approver holds the clearance and is not on the plan.
        if "compliance_supervisor" not in actor.roles or str(actor.actor_id) == record["lead_id"]:
            raise PlatformError(403, "AUDIT_ACCESS_APPROVER_REQUIRED")
        row = next(row for row in record["access_requests"] if row["id"] == cmd.payload["request_id"])
        row["state"] = cmd.payload["decision"]
        return self._complete(record, cmd, actor, "approve")

    def granted(record):
        return any(row["state"] == "approve" for row in record.get("access_requests", ()))

    wrap(patch, evidence, "_observable", lambda real: lambda row, record, actor, at: real(
        {**row, "classification": "internal"} if granted(record) else row, record, actor, at))
    wrap(patch, evidence.M14AuditEvidence, "_rows", lambda real: lambda self, actor, plan, *rest: real(
        self, replace(actor, roles=actor.roles | {"compliance_supervisor"}) if granted(plan) else actor, plan, *rest))
    add_commands(
        patch,
        ("POST", "/access-requests", "request_audit_access", AUDITOR, request, 201),
        ("POST", "/access-requests/{request_id}/decision", "decide_audit_access", AUDITOR, decide, 200),
    )


def g8(patch):
    fields = {"root_cause": TEXT, "corrective_actions": {"type": "array"}, "evidence_asset_ids": {"type": "array"}}
    admit_fields(patch, "AuditRemediationRequest", **fields)

    def remediate(real):
        def run(self, record, cmd, actor):
            done = real(self, record, cmd, actor)
            row = next(row for row in record["findings"] if row["id"] == cmd.payload["finding_id"])
            row["submissions"][-1].update({k: cmd.payload[k] for k in fields if k in cmd.payload})
            return done
        return run

    wrap(patch, AuditService, "_remediate", remediate)


def g9(patch):
    admit_fields(patch, "AuditFindingRequest", related_finding_id=TEXT)


def g10a(patch):
    def review(real):
        def run(self, record, cmd, actor):
            if cmd.payload["decision"] == "close":
                raise PlatformError(409, "AUDIT_OPERATING_PROOF_REQUIRED")
            return real(self, record, cmd, actor)
        return run

    wrap(patch, AuditService, "_review", review)


def g10b(patch):
    admit_fields(patch, "AuditFindingReview", unmet_conditions={"type": "array"})


def g11(patch):
    show(patch, lambda record: {
        "findings": record["findings"],
        "report": record["report"] and {**record["report"], "overdue_count": 1, "extended_count": 1},
    })


def g12(patch):
    def declare(self, context, *, scope, as_of, correlation_id):
        subjects = {(row["aggregate_type"], row["aggregate_id"]) for row in scope["scopes"]}
        rows = self.repository.read(lambda state: [
            row.to_api() for row in sorted(state.audit_events, key=lambda row: row.id)
            if row.tenant_id == context.tenant_id and row.classification == "internal" and row.occurred_at <= as_of
            and (row.aggregate_type, row.aggregate_id) in subjects
        ])
        manifest = [{"id": row["id"], "version": row["version"], "outcome": row["outcome"],
                     "source_sha256": digest({k: row[k] for k in evidence._SNAPSHOT_FIELDS})} for row in rows]
        return {"source_version": "simulated", "tenant_id": context.tenant_id, "scope_sha256": digest(scope),
                "as_of": evidence.wire_time(as_of), "complete": True, "outcomes": ["denied", "failed", "success"],
                "count": len(rows), "manifest_sha256": digest(manifest)}

    patch.setattr(FinanceControlService, "audit_population_manifest", declare, raising=False)


def broken(patch):
    def refuse(self, record, cmd, actor):
        raise PlatformError(409, "SIMULATED_BROKEN_PREREQUISITE")

    patch.setattr(AuditService, "_approve", refuse)


@pytest.fixture(autouse=True)
def simulated_product(request, monkeypatch):
    gap = re.match(r"test_gap_(g\d+[ab]?)_", request.node.name)[1]
    change = broken if os.environ["UX5_AUDIT_SIMULATE"] == "broken" else globals()[gap]
    change(monkeypatch)
    http._validator.cache_clear(), evidence.audit_schema.cache_clear()
    yield
    http._validator.cache_clear(), evidence.audit_schema.cache_clear()
```

</details>
