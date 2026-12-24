# UX5-CATALOG-DEV-15　UC-02 模型目錄上架、變更與暫停恢復逐案行為驗證

接回 [UX5-CATALOG 工作包](../../../project/ux-v5-workpackets/UX5-CATALOG.md)第 4 節與第 5 節特別驗收，規格另據 [UC_02.txt](../../../docs/ux-v5/text/UC_02.txt)。原卡 `UX5-CATALOG` 的狀態、候選、S02.1／S02.2 畫面與 Windows 實機驗收、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均保留不變。

本卡只新增兩個指定檔案：
- `tests/modules/catalog/ux5-catalog-subflow-behavior.md`（本檔）
- `tests/modules/catalog/test_ux5_catalog_subflow_behavior.py`

不修改產品程式、OpenAPI／契約、`ci.yml`、`apps/admin/src/screens/catalog.tsx` 或其他既有測試。新增測試使用合成身分、記憶體 `CatalogRepository` 與合成 `ServiceLinkPort`，不匯入任何含 PostgreSQL 模式的既有測試檔，因此不需登錄 PG16 儲存測試清單。

## 版本與執行環境

- 分支：`antigravity2/ux5-catalog-dev-15`
- 工作樹：`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-ux5-catalog-dev-15`
- 基底 `origin/dev`：`63ac300aa2c0387ed3f526e508eccb0a99c2d361`（已確認包含 `756f85fe8504bfbd969621a65d7b43502b3f8430`，`git merge-base --is-ancestor` 退出 0）
- 測試實跑 SHA：待分段測試完成後填入
- 候選 HEAD SHA：以最終提交與回報為準（本環境無 GitHub 推送憑證，不執行推送）
- 執行環境：repo `.venv/bin/python`（Python 3.12、pytest 9.2.0），合成資料、記憶體儲存與 fake `ServiceLinkPort`；未啟動產品伺服器、瀏覽器或 Compose

| 命令 | 退出碼 | 通過 | strict xfail（缺口） | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 新檔（`test_ux5_catalog_subflow_behavior.py`） | 待實跑 | - | - | - | - | 預期已符合通過、G01–G13 strict xfail |
| 缺口重現（`--runxfail -k gap`） | 待實跑 | - | - | - | - | 預期全部停在缺口 `AssertionError` |
| PG16 登錄檢查（`database_job_pins`） | 待實跑 | - | - | - | - | 確認新檔無需登錄 PG16 清單 |
| `tests/modules/catalog` 全套 | 待實跑 | - | - | - | - | 含既有模組與 PG 案例 |
| `qa/test_ux_v4_catalog.py` | 待實跑 | - | - | - | - | 基線 6 案 |

## 既有 DEV 至 DEV-14 與 QA 測試盤點

| 檔案／來源 | 已驗證範圍（直接引用，不重複撰寫） |
| --- | --- |
| `qa/test_ux_v4_catalog.py` | 完整 HTTP 收件／三階段核准／歷史保留／暫停（`test_catalog_full_http_review_history_and_pause_flow`）、未驗證績效與缺來源隔離（`test_catalog_quarantines_unverified_or_unattributed_model_snapshots`）、停用不回退舊核准版（`test_active_listing_stop_never_restores_an_older_approval`）、簽章來源排序與 UTC 時間驗證、樣式入口 |
| `qa/test_ux_v5_foundation.py` | 產品核對後過期 `request_changes` 遭 412 阻擋且重取版後可執行（`test_catalog_stale_request_changes_is_still_permitted_after_product_review`） |
| `tests/modules/catalog/test_ux5_review_inflight.py` | DEV：同筆版本單一決定、412 過期與同鍵重送回放（`test_only_one_decision_applies_to_the_reviewed_version`） |
| `tests/modules/catalog/ux5-review-inflight.test.mjs` | DEV：UI 連點防重入與跨列獨立 |
| `tests/modules/catalog/ux5-source-revision-comparison.test.mjs` | DEV-2：同來源版本比較、純更名／文案變更分類、同名異源阻擋 |
| `tests/modules/catalog/ux5-source-details.test.mjs` | DEV-3：選中版本法人／來源／揭露版本詳情、未驗證績效警示、不推定展示授權 |
| `tests/modules/catalog/ux5-review-confirmation.test.mjs` | DEV-4：S02.2 審查版本綁定確認與失效恢復 |
| `tests/modules/catalog/test_ux5_service_impact.py` | DEV-5：唯讀服務影響預覽、僅投影已證實有效服務與待簽申辦、缺漏／過期／混雜回 `unknown`、授權重查 |
| `tests/modules/catalog/test_ux5_service_impact_http.py` | DEV-6：服務影響 HTTP 入口、來源摘要綁定、新快照使舊摘要失效、跨租戶隔離 |
| `tests/modules/catalog/ux5-service-impact-ui.test.mjs` | DEV-6：S02.2 影響預覽 UI 與版本確認 |
| `tests/modules/catalog/test_ux5_review_preconditions.py` | DEV-7／DEV-8：單一 ASCII 正整數強 ETag、428／422／412 區分、冪等重送與衝突、角色與租戶隔離 |
| `tests/modules/catalog/test_ux5_postgres_recovery.py` | DEV-9：PostgreSQL 持久化、來源列不可變與審查 append-only（`test_source_rows_are_immutable_and_reviews_append_only`） |
| `tests/modules/catalog/test_ux5_postgres_host.py` | DEV-10：PostgreSQL 經 M05 正式宿主的跨重啟讀回、競爭與原收據驗證 |
| `tests/modules/catalog/test_ux5_resume_readiness.py` | DEV-11：暫停後十項恢復條件唯讀查核、風險變更不因來源復原清除、暫停前審查無效、較新隔離修訂不被遲到舊版蓋掉、模型互不影響 |
| `tests/modules/catalog/test_ux5_resume_command.py` | DEV-12：條件式恢復命令、鎖外查詢與三重核對、模型 A／B 隔離、範圍驗證與排除名單、拒絕重播過時訊號、未核准版不對客公開 |
| `tests/modules/catalog/test_ux5_resume_http.py` | DEV-13：`GET /resume-readiness` 與 `POST /resumes` HTTP 入口、條件不齊拒絕、範圍外拒絕、嚴格 JSON／標頭／冪等驗證 |
| `tests/modules/catalog/ux5-resume-ui.test.mjs` | DEV-14：暫停模型恢復訂閱 UI 與結果未知查原筆 |

## 九案對照表

「本卡新增測試」省去 `test_` 前綴，均位於 [test_ux5_catalog_subflow_behavior.py](test_ux5_catalog_subflow_behavior.py)。

| 案例 | 既有測試（直接引用） | 本卡新增測試 | 已符合 | 需修改 | 缺 |
| --- | --- | --- | --- | --- | --- |
| UX5-UC-02-A-N01 | `qa/test_ux_v4_catalog.py::test_catalog_full_http_review_history_and_pause_flow`；`test_ux5_review_preconditions.py::test_valid_review_commits_once_and_only_valid_requests_replay`；`test_ux5_review_inflight.py::test_only_one_decision_applies_to_the_reviewed_version`；`ux5-source-details.test.mjs`（`selected row shows...`）；`test_ux5_postgres_recovery.py::test_source_rows_are_immutable_and_reviews_append_only` | `uc02_a_n01_staff_approval_preserves_frozen_source_and_audit_trail` | 三階段核對（產品／研究／法遵）、凍結來源摘要與說明／揭露版本、稽核與 outbox 事件、對客 API 移除內部欄位、收件重送冪等 | G01（審查期間有較新來源快照時舊版仍可核准上架） | G02（核定與對外同步狀態分離）、G03（`effective_at` 生效時間與展示權利欄位） |
| UX5-UC-02-A-E01 | `qa/test_ux_v4_catalog.py::test_catalog_quarantines_unverified_or_unattributed_model_snapshots`；`ux5-source-details.test.mjs`（`missing sources and unverified performance are flagged...`） | `uc02_a_e01_unverified_performance_is_quarantined_and_corrected_revision_approves_while_preserving_original` | `verified=False` 進入 `quarantined`、`allowed_actions == []`、禁止送審（409）、補送新版核准後 `history` 保留原問題版本與雜湊 | 無 | G04（`verified=True` 但缺費用口徑與交易證據仍未攔截） |
| UX5-UC-02-A-E02 | `qa/test_ux_v4_catalog.py::test_active_listing_stop_never_restores_an_older_approval`；`qa/test_ux_v5_foundation.py::test_catalog_stale_request_changes_is_still_permitted_after_product_review`；`ux5-source-revision-comparison.test.mjs` | `uc02_a_e02_returned_description_keeps_original_record_and_resubmitted_revision_reapproves` | 退回修正後進入 `changes_requested`、保留原理由與備註、禁止對退修版繼續審查、新版核准後 `history` 保留原版與同一 `pool_ref` | 無 | G05（來源版本不變時無法只修訂對客說明草稿） |
| UX5-UC-02-B-N01 | `qa/test_ux_v4_catalog.py::test_catalog_full_http_review_history_and_pause_flow`；`test_ux5_service_impact.py::test_only_proven_services_and_pending_signatures_are_projected`；`test_ux5_service_impact_http.py::test_controller_reads_bound_source_and_rechecks_digest`、`test_new_catalog_snapshot_invalidates_old_binding_and_digest`；`ux5-source-revision-comparison.test.mjs` | `uc02_b_n01_risk_change_preview_scopes_only_affected_model_and_approval_switches_published_version` | 風險變更預覽只列受影響模型之有效服務與待簽申辦（不混入模型 B）、待審期間維持舊公開版、核准後切換新版並保留歷史 | 另見 G01（審查期間快照更新） | G06（重大風險變更核准後未發出受影響會員重評交接事件）、G07（一般指標更新快照仍進入完整審查流程） |
| UX5-UC-02-B-E01 | `qa/test_ux_v4_catalog.py::test_catalog_full_http_review_history_and_pause_flow`；`ux5-source-revision-comparison.test.mjs`（`a renamed model still matches...`、`authorized list supports a copy-only comparison...`） | `uc02_b_e01_copy_only_rename_updates_listing_without_creating_member_reevaluation` | 純更名與對客說明修訂核准後不產生會員重評／重簽事件，僅發 4 筆目錄生命週期事件 | 無 | G08（後端目錄回應缺少 `change_classification` 變更分類） |
| UX5-UC-02-B-E02 | `test_ux5_service_impact.py::test_only_proven_services_and_pending_signatures_are_projected`；`test_ux5_resume_command.py::test_approved_listing_cannot_be_published_with_new_subscriptions_kept_paused` | `uc02_b_e02_risk_increase_can_be_paused_while_pending_preserving_prior_approved_snapshot` | 風險升高新版待審時可預覽受影響服務並先暫停舊核准版、停止對客公開、保留前版與審查歷史、不自動轉移客戶 | G09（風險升高且無處理方案時仍允許直接核准上架） | G09（處理方案核定欄位／僅暫停新推薦控制） |
| UX5-UC-02-C-N01 | `test_ux5_resume_command.py::test_approved_listing_confirm_risk_then_resume_restores_public_state`、`test_resuming_model_a_does_not_affect_model_b`；`test_ux5_resume_http.py::test_resume_restores_only_the_selected_model_and_scope`；`test_ux5_resume_readiness.py::test_reading_changes_nothing_and_models_are_independent`；`ux5-resume-ui.test.mjs` | `uc02_c_n01_pause_model_a_keeps_model_b_live_and_conditional_resume_restores_only_valid_scope` | 暫停模型 A 不影響模型 B、條件式恢復只恢復驗證過的有效範圍且禁止重播過時訊號、稽核與 outbox 完整 | 無 | G10（暫停動作無法分離新訂閱／既有服務範圍且影響預覽缺待交付項目）、G11（`confirm_resume_risk` 缺 HTTP 路由） |
| UX5-UC-02-C-E01 | `test_ux5_resume_readiness.py::test_recovered_source_does_not_clear_a_changed_risk`、`test_same_risk_still_needs_research_after_the_pause`；`test_ux5_resume_command.py::test_unmet_readiness_conditions_keep_listing_paused_with_no_event`；`test_ux5_resume_http.py::test_unmet_condition_is_named_and_changes_nothing` | `uc02_c_e01_source_recovered_without_research_risk_clearance_stays_paused_until_authorized_clearance` | 來源恢復但未經研究主管確認風險前維持 `paused`、非研究角色遭拒且留拒絕稽核、風險改變時標示技術已復原但風險未滿足 | 無 | G12（較新已恢復快照送達後無法以範圍恢復流程結案） |
| UX5-UC-02-C-E02 | `test_ux5_resume_command.py::test_service_scope_validation_and_empty_service_set`；`test_ux5_resume_http.py::test_resume_restores_only_the_selected_model_and_scope`、`test_scope_outside_the_verified_services_changes_nothing` | `uc02_c_e02_terminated_and_unsubscribed_services_cannot_be_resumed_and_stay_excluded` | 已終止契約與已退訂服務列入恢復清單遭 409 阻擋、排除後標示 `resumable=False` 並寫入 outbox、重送冪等 | 無 | G13（`service-impact` 尚未支援投影契約終止／退訂為不可恢復項目） |

負向綜合驗證（越權遭拒、過期版本遭拒、同鍵重送不重複建資料與異內容 409 衝突）：
- 既有：`test_ux5_review_preconditions.py`、`test_ux5_review_inflight.py`、`test_ux5_resume_http.py`
- 本卡新增：`negative_unauthorized_stale_version_and_idempotent_replay_across_catalog_lifecycle`

## 缺口表（G01–G13）

所有缺口皆以 `@pytest.mark.xfail(strict=True, raises=AssertionError, reason=...)` 標示；前置步驟使用 `_ensure(...)` 拋出 `RuntimeError`，確保只有最後的缺口斷言觸發 `AssertionError`。

| 編號 | 所屬案例 | 分類 | 測試名稱 | 實際輸出（待實跑填入） | 規格預期 | 程式位置 |
| --- | --- | --- | --- | --- | --- | --- |
| G01 | UX5-UC-02-A-N01（亦影響 B-N01） | 需修改 | `uc02_a_n01_gap_g01_newer_source_snapshot_during_review_invalidates_stale_decision` | 待實跑填入 | 審查期間有較新來源快照時舊決定失效（409／412）且保留原理由 | `apps/api/src/modules/catalog/service.py` `review`（僅在 `compliance_approved` 檢查已核准版） |
| G02 | UX5-UC-02-A-N01 | 缺 | `uc02_a_n01_gap_g02_approval_and_external_sync_are_separated_from_customer_visibility` | 待實跑填入 | 核定與對外目錄同步結果分開；待同步不顯示為客戶可見 | `apps/api/src/modules/catalog/domain.py` `PortfolioCatalogRecord.to_staff_api`、`service.py` `list_public` |
| G03 | UX5-UC-02-A-N01 | 缺 | `uc02_a_n01_gap_g03_approval_and_intake_support_effective_at_and_display_rights` | 待實跑填入 | 支援核定生效時間 `effective_at` 與展示權利證據欄位 | `apps/api/src/modules/catalog/service.py` `review`（不允許額外欄位）與 `_normalise_snapshot` |
| G04 | UX5-UC-02-A-E01 | 缺 | `uc02_a_e01_gap_g04_performance_intake_validates_fee_basis_and_trade_evidence` | 待實跑填入 | 績效來源須驗證費用口徑與交易證據，否則標記未驗證並隔離 | `apps/api/src/modules/catalog/service.py` `_integrity_codes`（僅檢查 `verified` 布林值） |
| G05 | UX5-UC-02-A-E02 | 缺 | `uc02_a_e02_gap_g05_returned_description_allows_draft_revision_without_rebuilding_source` | 待實跑填入 | 來源未變時只打開說明草稿修訂，不重建來源快照版本 | `apps/api/src/modules/catalog/service.py` `ingest_snapshot`（同 `snapshot_version` 回 409 `catalog_source_version_replayed`） |
| G06 | UX5-UC-02-B-N01 | 缺 | `uc02_b_n01_gap_g06_material_risk_change_approval_emits_affected_member_reevaluation_handoff` | 待實跑填入 | 重大風險變更核准後發出受影響會員重評交接事件（對接 UC-03） | `apps/api/src/modules/catalog/service.py` `review`（`portfolio.catalog_approved` 未區分風險變更或帶受影響對象） |
| G07 | UX5-UC-02-B-N01 | 缺 | `uc02_b_n01_gap_g07_routine_snapshot_update_skips_full_reapproval_workflow` | 待實跑填入 | 一般每日持倉／指標快照更新只留存快照，不重走完整上架審核 | `apps/api/src/modules/catalog/service.py` `ingest_snapshot`（所有有效快照皆進入 `pending_product`） |
| G08 | UX5-UC-02-B-E01 | 缺 | `uc02_b_e01_gap_g08_copy_only_revision_records_backend_change_classification` | 待實跑填入 | 後端記錄並回傳 `change_classification`（說明修正／風險變更） | `apps/api/src/modules/catalog/domain.py` `to_staff_api`、`service.py` `review` |
| G09 | UX5-UC-02-B-E02 | 需修改／缺 | `uc02_b_e02_gap_g09_risk_increase_without_treatment_plan_blocks_approval_and_allows_new_sub_only_pause` | 待實跑填入 | 風險升高且受影響處理方案未決前阻擋核准上架，並可僅暫停新推薦 | `apps/api/src/modules/catalog/service.py` `_transition`、`review` |
| G10 | UX5-UC-02-C-N01 | 缺 | `uc02_c_n01_gap_g10_pause_separates_new_sub_and_existing_service_scope_and_projects_pending_deliveries` | 待實跑填入 | 暫停可分離新訂閱與既有服務範圍，影響預覽含待交付項目 | `apps/api/src/modules/catalog/service.py` `review`、`service_impact.py` `project_service_impact` |
| G11 | UX5-UC-02-C-N01 | 缺 | `uc02_c_n01_gap_g11_confirm_resume_risk_has_registered_http_route` | 待實跑填入 | `confirm_resume_risk` 具備正式 HTTP 路由 | `apps/api/src/modules/catalog/http.py` `ROUTES` |
| G12 | UX5-UC-02-C-E01 | 缺 | `uc02_c_e01_gap_g12_recovered_newer_snapshot_supports_scoped_resume_workflow` | 待實跑填入 | 來源恢復且產生較新快照後，可銜接具範圍控制與排除名單的恢復流程 | `apps/api/src/modules/catalog/service.py` `resume`、`_select_paused_holder`、`review` |
| G13 | UX5-UC-02-C-E02 | 缺 | `uc02_c_e02_gap_g13_service_impact_projects_terminated_or_unsubscribed_as_non_resumable` | 待實跑填入 | `service-impact` 可投影契約終止／退訂為 `non_resumable_services` 而非整包 `unknown` | `apps/api/src/modules/catalog/service_impact.py` `_invalid_reason`、`project_service_impact` |

## 保留給原卡 `UX5-CATALOG`

- S02.1／S02.2 完整畫面整合與 Windows 實機／瀏覽器驗收。
- 真實 Pantheon、LegendFlow 對外目錄同步與契約模組跨模組來源介接。
- PostgreSQL 端 `confirm_resume_risk`／`resume` 持久化支援與正式身分核發 `catalog:service_impact:read` scope。
- 本檔 G01–G13 產品修正決策與排程、`operational_acceptance_sha`、`ux_v5_acceptance_report`。
