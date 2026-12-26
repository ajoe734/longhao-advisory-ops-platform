# UX5-RESEARCH-DEV-17｜UC-06 研究檢視與退修四條子流程逐案行為驗證與缺口對照

> 本檔記錄 DEV-17 當時的盤點。G1 至 G11 已由 UX5-RESEARCH 處理，現況與證據見 [ux5-research.md](ux5-research.md)。測試檔中的 `gap_g1` 至 `gap_g11` 沿用原編號，現在是一般測試，不再標示為預期失敗。

接回 [UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md) 第 4 節的 UC-06-A 至 UC-06-D（共十案）。UC-07 不在本卡範圍。規格另據 [UC_06.txt](../../../docs/ux-v5/text/UC_06.txt)、[S06_1.txt](../../../docs/ux-v5/text/S06_1.txt) 與 [S06_2.txt](../../../docs/ux-v5/text/S06_2.txt)。

母卡 `UX5-RESEARCH` 保留原交付、畫面（`apps/admin/src/screens/research.tsx`）、對 `UX5-FOUNDATION` 與 `UX5-DECISION` 的相依及全部外部驗收。本卡僅新增本檔與 [test_ux5_review_subflow_behavior.py](test_ux5_review_subflow_behavior.py)，未修改產品程式、共用契約產生檔、`events/registry.json` 或 `.github/workflows/ci.yml`。

**結果摘要：十案均已對應實際測試識別碼（直接引用既有測試並補齊缺項，原為 8 個新增通過案例、11 個 strict xfail、0 略過；`UX5-RESEARCH-DEV-18` 修正 `G3` 後，現行主線行為為 9 通過、10 strict xfail、0 略過）。對照規格另重現 10 項未解產品缺口（4 項需修改：`G6`、`G7`、`G9`、`G10`；6 項為缺：`G1`、`G2`、`G4`、`G5`、`G8`、`G11`；`G3` 已修正），以限定 `SpecGap(AssertionError)` 的 strict xfail 標示並另計，不算通過。**

## 版本與環境

- 分支：`antigravity2/ux5-research-dev-17`
- 基準：`origin/dev@b5437d063c807591f95df925000bb54d2dda9246`（已含 `UX5-RESEARCH-DEV-16` `4c109891752d83eaeb8863582cbfb30fe0306e1a`）
- 測試檔定版提交：
  - Commit 1（UC-06-C）：`a4f8e953b95eb834e1e145bb1b3e2ebd369f22cc`
  - Commit 2（UC-06-A-E01、UC-06-D）：`91d8122878cf53b3b1386141b1d43a5cd4def917`
  - Commit 3（UC-06-B，測試檔最終內容）：`ae69ebb6f7e5327a254efa402a5122250783c9e6`
- 最終候選 SHA：以本分支提交本檔後的 `git rev-parse HEAD` 為準（文件無法寫入自身 commit SHA），同步記於 `ai-status.sh progress` 與交接摘要。
- 環境：本機 VM，Python 3.12.3、pytest 9.2.0。全部使用合成身分、合成決策／來源輸入、假憑證與假簽署供應商，未直接連線 PostgreSQL，未啟動開發伺服器、瀏覽器或 Docker Compose。

## DEV 至 DEV-16 與既有測試盤點摘要

| 範圍 | 既有覆蓋內容 | 對本卡十案之意義 |
| --- | --- | --- |
| `UX5-RESEARCH-DEV`（`54f75f01`）、`tests/modules/research/test_ux5_upload_recovery.py` | 外部編修固定基底、無實質變更、UTF-8 錯誤、遺失回應原筆回執恢復、重授權與差異比較截斷 | 直接引用為 UC-06-B 起點；本卡不重複寫，只補控制字元／超量、基底衝突後比較合併及 `G2`–`G4` |
| `UX5-RESEARCH-DEV-6`（`42aa7dbc`）、`tests/modules/research/test_ux5_adopt_source.py` | 原稿不修改直接採用（不下載不重傳）、缺件與過期阻擋、回執重授權、雙覆核與簽署前隔離 | 直接引用為 UC-06-A-N01 依據；本卡不重複撰寫 |
| `UX5-RESEARCH-DEV-2`～`5`、`7`～`10`、`16`（`4c109891`） | 屬 UC-07 簽署確認、衝突阻擋、簽前唯讀查詢（`signing-preview`）與 `SignScreen` 本人資格顯示 | UC-07 不在本卡；僅在 UC-06-D 驗證中呼叫既有 `POST /report-versions/{id}/signing-preview` 核對資格／衝突即時反映 |
| `UX5-RESEARCH-DEV-11`～`15`（`eba4e8e8`） | M06 `agora_review` 與 M07 `report_signature` PostgreSQL 儲存、inbox／outbox 冪等與跨程序復原 | 屬持久化與宿主裝配層，依本卡限制不直接連 PostgreSQL |
| `tests/modules/agora_review/test_*.py` | M06 指派、Servant 協作、webhook 驗簽、stale 標記、權限與重試 | 本卡於平台層串接 M05 webhook -> `world.tick()` -> M06/M07 並檢查端到端狀態與缺口 |
| `tests/modules/report_signature/test_*.py` | M07 凍結、覆核歷史未解拒絕、簽署資格、防篡改與 `signing-preview` | 直接引用為底層保護；本卡於研究工作頁正式路由補齊 UC-06-C 與 UC-06-D 跨模組行為 |
| `qa/test_ux_v4_research.py`、`qa/test_ux_v4_member_research.py` | 決策交接讀取、上傳下載比較、雙覆核、發布範圍重建、自我覆核攔截、簽後改版保留原簽與會員授權隔離 | 直接引用並保留回歸，本卡驗證 `qa/test_ux_v4_research.py` 退出 0 |

註：未核定的治理制度在本卡不自訂正式值。例如第二覆核適用條件目前在 `apps/api/src/modules/report_signature/domain.py:179` 固定 `requires_compliance_review: bool = True` 且 `apps/api/src/modules/research/service.py:490` 硬性要求 `{"professional", "compliance"}` 雙覆核（相對於 M06 `ReviewCase.compliance_review_required` 預設 `False`）；退修與調度期限（SLA）亦未核定，測試不自訂正式數值。

## 十案對照表（UC-06-A 至 UC-06-D）

測試名稱省去 `test_` 前綴。未註明檔案者位於 [test_ux5_review_subflow_behavior.py](test_ux5_review_subflow_behavior.py)。

| 案例 | 實際測試識別碼（直接引用與本卡新增） | 已符合 | 需修改 | 缺 | 未驗與相依 |
| --- | --- | --- | --- | --- | --- |
| `UX5-UC-06-A-N01` | 直接引用 [test_ux5_adopt_source.py](test_ux5_adopt_source.py)：`adoption`、`stale_or_missing_material_requires_fresh_confirmation`、`receipt_reauthorizes_before_returning_text`、`adopted_source_still_needs_exact_reviews_and_signing_authority`；[qa/test_ux_v4_research.py](../../../qa/test_ux_v4_research.py)：`frame05_reads_the_actual_decision_handoff`、`research_scope_rebuilds_a_formal_signed_and_auto_published_bundle` | 原稿未修改可直採建立唯一 `draft`，不要求下載或重新上傳；附件／快照／時點核驗；雙覆核與發布範圍確認前阻擋凍結與簽署；重送回傳原收據 | 無 | 無 | 第二覆核制度條件未核定（見上註）；實機瀏覽器畫面待 `UX5-RESEARCH` |
| `UX5-UC-06-A-E01` | 本卡新增：`uc06_a_e01_insufficient_evidence_return_voids_prior_approval_until_fresh_version`、`uc06_a_e01_gap_g1_analyst_can_return_unadopted_source_to_source_from_s061` | 採用後因依據不足退回時，既有法遵核可不能解鎖 `publication-scope` 或 `freeze`；補入新版後 `reviews` 清空，舊版覆核回 412，需重新覆核 | 無 | `G1` | 退回同步至真實決策案須等 `UX5-DECISION` 與正式來源端點；不以替身結果列通過 |
| `UX5-UC-06-B-N01` | 直接引用 [test_ux5_upload_recovery.py](test_ux5_upload_recovery.py)：`lost_response_recovers_original_receipt_and_complete_comparison`、`recovery_reauthorizes_actor_and_all_compared_files`；`qa/test_ux_v4_research.py`：`frame05_download_edit_compare_and_independent_reviews`、`revising_existing_signed_version_keeps_original_signature_and_publication`；本卡補測：`uc06_b_n01_gap_g2_download_records_audit_and_exposes_downloadable_scope`、`uc06_b_n01_gap_g3_comparison_surfaces_signal_and_direction_risk_changes` | 下載原稿、上傳修訂稿與摘要、產生新草稿版、保留舊版與比較數值變更、遺失回應原筆回執恢復、簽後另存新版不動原簽；`G3`（僅變更對客訊號亦納入比較，已於 `UX5-RESEARCH-DEV-18` 修正） | 無 | `G2` | 外部個人 LLM 使用範圍與實機下載體驗屬管理規範與瀏覽器驗收 |
| `UX5-UC-06-B-E01` | 直接引用 `test_ux5_upload_recovery.py`：`invalid_unchanged_and_stale_do_not_create_versions`（UTF-8 損壞）；本卡新增：`uc06_b_e01_control_char_and_oversized_upload_blocked_then_recovered`、`uc06_b_e01_gap_g4_shared_upload_blocks_unredacted_customer_pii` | 損壞 UTF-8、控制字元（NUL）、超過 64 KiB 皆回 422 阻擋且零新增版本／稽核，原稿仍可讀下載；修正重傳成功建立 v2 並支援冪等重播 | 無 | `G4` | 無 |
| `UX5-UC-06-B-E02` | 直接引用 `test_ux5_upload_recovery.py`：`invalid_unchanged_and_stale_do_not_create_versions`；本卡新增：`uc06_b_e02_stale_base_conflict_compare_then_merge_creates_fresh_unreviewed_version` | 舊 ETag 回 412 `RESEARCH_VERSION_STALE`、新 ETag 配舊 `base_version_id` 回 409 `RESEARCH_BASE_MISMATCH`，不覆蓋他人新版與覆核；先比較再合併上傳 v3，`reviews` 清空且三版完整保留 | 無 | 無 | 無 |
| `UX5-UC-06-C-N01` | 本卡新增：`uc06_c_n01_return_supplement_rereview_and_negative_guards`、`uc06_c_n01_gap_g5_return_requires_structured_issues_and_owner` | 退回補證（`changes_requested`）版本 +1 與稽核；同案補版保留前版與退修說明；重新雙覆核後確認發布範圍並凍結至 `ready_to_sign`；含越權 403/404、自我覆核 403、過期版 412、冪等重送與衝突 409 | 無 | `G5` | 退修 SLA 期限未核定，本卡不自訂正式值 |
| `UX5-UC-06-C-E01` | 本卡新增：`uc06_c_e01_unrelated_supplement_stays_blocked_across_rounds`、`uc06_c_e01_gap_g6_unrelated_upload_keeps_unresolved_issue_open` | 補回無關內容後覆核人再次退修，不建立平行報告／案件，`publication-scope` 與 `freeze` 持續 409 阻擋；第三版實質補正後通過且各回合紀錄完整保留 | `G6` | 無 | 無 |
| `UX5-UC-06-C-E02` | 本卡新增：`uc06_c_e02_reject_blocks_scope_freeze_and_preserves_evidence`、`uc06_c_e02_gap_g7_reject_is_terminal_and_blocks_further_edits_or_approvals`、`uc06_c_e02_gap_g8_analyst_not_adopt_closes_case_and_stops_decision` | 作者不可自提 `reject`（403）；覆核人 `reject` 寫入 M07 決定／稽核與 checklist，重送冪等；即使法遵核可仍阻擋範圍與凍結（409），零簽署請求與零 M08 發布，原稿與各回合可下載 | `G7` | `G8` | 同步決策案停止與新事實另建新案之契約須等 `UX5-DECISION` 協調 |
| `UX5-UC-06-D-N01` | 本卡新增：`uc06_d_n01_superseded_source_and_reassignment_and_people_conflict_block_stale_confirmation`、`uc06_d_n01_gap_g9_superseded_source_lists_changes_and_recovers_on_same_case`、`uc06_d_n01_gap_g10_workbench_surfaces_qualification_conflict_and_clears_prior_confirmation_on_takeover` | M05 新版取代 webhook 經 `world.tick()` 後 M06 標 `stale`、M07 標 superseded，阻擋上傳（409）與覆核（409）；主管改派含越權 403、過期 412、冪等重播，原分析師撤權 404、接手者同案續做；People 利益衝突立即使 `signing-preview` 轉 `invalid` 並阻擋簽署（403 `PEOPLE_INSTRUMENT_CONFLICT`） | `G9`、`G10` | 無 | UC-19 衝突處置與實機提醒 UI 待跨模組整合與瀏覽器驗收 |
| `UX5-UC-06-D-E01` | 本卡新增：`uc06_d_e01_no_qualified_signer_blocks_signing_until_recovery_without_backdating`、`uc06_d_e01_gap_g11_assignment_rejects_conflicted_staff_and_exposes_pending_qualified_state` | 無合格簽署人時 `signing-preview` 回 403 `forbidden`（People 收回角色）且 `POST /signature` 回 403 `PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING`；補齊 People 核定資格後於原版恢復；回溯 `signed_at`（早於 `frozen_at`）遭隔離（`signed_at_out_of_window`）且零發布，重送有效時間後完成發布且 `signed_at >= frozen_at` | 無 | `G11` | 無合格人時暫停建議並轉調度的 UI 與通知機制待 `UX5-RESEARCH` 實作 |

## 驗收條件核對位置

| 驗收條件 | 對應測試與斷言 |
| --- | --- |
| 正式 HTTP／服務入口，不直接改寫儲存 | 全部新增測試僅呼叫 FastAPI `TestClient` 路由與 `world.tick()`；`world.modules[...].repository.snapshot()` 僅唯讀斷言 |
| 終態、版本與稽核紀錄 | C-N01 核對 `version` +1、`m07.record_report_review`、`m07.freeze_report_version` 與 `report.version_frozen` outbox；C-E02 核對 `decision == "reject"`、`reason_code == "research_reject"` 與稽核；D-N01 核對 `m06.consume.research.candidate_superseded`、`m07.consume.research.candidate_superseded`、`m06.assign_review_case`；B-E01／B-E02 核對 `m07.create_report_version` |
| 原稿未修改直採不要求下載重傳 | `test_ux5_adopt_source.py::test_adoption`、`test_uc06_a_e01_insufficient_evidence_return_voids_prior_approval_until_fresh_version` |
| 越權遭拒（負向） | C-N01（`analyst-2` 404、`platform-admin` 403、作者自審 403、錯職務 403）；C-E02（作者自提 `reject` 403）；D-N01（分析師改派 403、被改派前手讀寫 404、衝突簽署 403） |
| 過期版本遭拒（負向） | C-N01（舊版本覆核 412）；A-E01（舊 v1 覆核 412）；B-E02（舊 ETag 412、舊基底 409）；D-N01（改派舊 ETag 412） |
| 同一命令重送不重複建立資料（負向） | C-N01（重送 201 `idempotency-replayed=true`、異本文 409）；C-E02（重送不增第二筆 review）；D-N01（改派重送不增第二筆稽核）；B-E01（上傳重送不增第三版） |
| 來源或資格改變後舊確認不沿用 | A-E01（退回使舊法遵核可失效）；D-N01（來源取代阻擋覆核與上傳、People 衝突立即阻擋簽署）；D-E01（無資格阻擋簽署、回溯簽署時間遭隔離） |
| 儲存測試登錄檢查 | `covers_all_storage` 通過，本卡測試檔不含直接 PostgreSQL 連線或 import |

## 缺口明細（`G1` 至 `G11`）

重現單項缺口命令：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q --runxfail --tb=line \
  tests/modules/research/test_ux5_review_subflow_behavior.py -k <測試函式名稱>
```

標記 **C** 者建議修正會動到共用契約（`api/build_contracts.py`／`openapi.yaml`），須依契約管理者流程協調。

| 編號 | 案例 | 測試函式 | 判定 | 實際輸出（`--runxfail`） | 程式位置與 symbol | 建議修正範圍 |
| --- | --- | --- | --- | --- | --- | --- |
| `G1` | UC-06-A-E01 | `test_uc06_a_e01_gap_g1_analyst_can_return_unadopted_source_to_source_from_s061` | 缺 | `SpecGap: return_to_source.status=404 revision_without_conv.status=422` | `apps/api/src/modules/research/http.py`、`apps/api/src/modules/agora_review/service.py` `request_servant_revision` | 新增不經 Servant 對話的原稿退回來源命令，並協調 `UX5-DECISION` 狀態同步。**C** |
| `G2` | UC-06-B-N01 | `test_uc06_b_n01_gap_g2_download_records_audit_and_exposes_downloadable_scope` | 缺 | `SpecGap: download audit_recorded=False (m06 3->3, m07 0->0) scope_exposed=False keys=[...]` | `apps/api/src/modules/research/service.py:421-444, 506-513` `_view`、`download` | `download` 記錄下載版本／人員／時間稽核事件；`_view` 揭露各附件可下載範圍分類（避免受限來源外帶）。**C** |
| `G3` | UC-06-B-N01 | `test_uc06_b_n01_gap_g3_comparison_surfaces_signal_and_direction_risk_changes` | 已修正（`UX5-RESEARCH-DEV-18`） | 歷史（DEV-17 `--runxfail`）：`SpecGap: signal-only revision comparison={'before_sha256': 'a57c...d7c', 'after_sha256': 'a57c...d7c', 'change_count': 0, 'truncated': False, 'lines': []}`；修正證據見 [ux5-recorded-gap-fix.md](ux5-recorded-gap-fix.md) | `apps/api/src/modules/research/artifacts.py` `compare`、`service.py` `_view`/`upload` | 已以單一 `compare` 路徑納入 `channel_texts` 並移除舊比較判斷 |
| `G4` | UC-06-B-E01 | `test_uc06_b_e01_gap_g4_shared_upload_blocks_unredacted_customer_pii` | 缺 | `SpecGap: shared upload with synthetic PII accepted: status=201` | `apps/api/src/modules/research/artifacts.py:21-36` `check_file`、`service.py:565-580` `upload` | 共用研究庫上傳前加入去識別／客戶個資偵測，阻擋並回傳問題清單，保留原稿 |
| `G5` | UC-06-C-N01 | `test_uc06_c_n01_gap_g5_return_requires_structured_issues_and_owner` | 缺 | `SpecGap: structured return issues rejected: status=422 code=RESEARCH_INPUT_INVALID` | `apps/api/src/modules/research/http.py:64-68` `Review`（`extra="forbid"`） | 支援結構化退修問題清單（問題類別、具體說明、負責對象）與保存。**C** |
| `G6` | UC-06-C-E01 | `test_uc06_c_e01_gap_g6_unrelated_upload_keeps_unresolved_issue_open` | 需修改 | `SpecGap: v2 state=draft reviews=[] keys=[...] without carried-over unresolved issues` | `apps/api/src/modules/research/service.py:446-504` `_version`、`_scope_ready_for_publication` | 跨版本延續未解退修問題清單，並支援逐項回覆與核銷後才可放行。**C** |
| `G7` | UC-06-C-E02 | `test_uc06_c_e02_gap_g7_reject_is_terminal_and_blocks_further_edits_or_approvals` | 需修改 | `SpecGap: version.state=changes_requested case.state=assigned allowed_upload=True reviewer_allowed_reviews=['professional']` | `apps/api/src/modules/report_signature/service.py:414`、`apps/api/src/modules/research/service.py` | 區分 `reject` 與 `request_changes`，讓不採用成為終態並停用續傳與覆核；新事實須另建引用新案 |
| `G8` | UC-06-C-E02 | `test_uc06_c_e02_gap_g8_analyst_not_adopt_closes_case_and_stops_decision` | 缺 | `SpecGap: not_adopt.status=404 decision.state=handed_off` | `apps/api/src/modules/research/http.py`、`apps/api/src/modules/decision/service.py` | 提供分析師主動不採用命令，並同步通知／停止關聯決策案與衍生建議（須與 `UX5-DECISION` 協調）。**C** |
| `G9` | UC-06-D-N01 | `test_uc06_d_n01_gap_g9_superseded_source_lists_changes_and_recovers_on_same_case` | 需修改 | `SpecGap: stale workbench keys=[...] source_needs_attention=True without replacement/diff details` | `workers/tasks/agora_review/consumer.py:140-156`、`apps/api/src/modules/research/service.py:421-444` | 保留取代來源的新候選編號與變更摘要，提供同案重新確認／接續新版操作。**C** |
| `G10` | UC-06-D-N01 | `test_uc06_d_n01_gap_g10_workbench_surfaces_qualification_conflict_and_clears_prior_confirmation_on_takeover` | 需修改 | `SpecGap: conflict_surfaced=False (signer source_needs_attention=False, qualification_status=None) takeover_allowed_publication_scope=True` | `apps/api/src/modules/research/service.py:421-444, 478-504` `_view`、`_scope_ready_for_publication` | 工作區讀取本人資格／衝突阻擋狀態；改派接手時要求新負責人明確重新確認，不沿用前手範圍確認權。**C** |
| `G11` | UC-06-D-E01 | `test_uc06_d_e01_gap_g11_assignment_rejects_conflicted_staff_and_exposes_pending_qualified_state` | 缺 | `SpecGap: conflicted analyst assignment accepted: status=200 state=assigned` | `apps/api/src/modules/agora_review/service.py:100-134` `assign_review_case`、`domain.py:179-187` | 指派時查核資格與利益衝突，無適任者時提供待合格人員／停止交付狀態並分離人員等待時間。**C** |

## 實跑命令與結果

全部於測試檔定版提交 `ae69ebb6f7e5327a254efa402a5122250783c9e6` 在前景分段執行（環境 Python 3.12.3、pytest 9.2.0，使用版本庫 `.venv/bin/python3`）：

| 命令 | 退出碼 | 結果 | 耗時 |
| --- | ---: | --- | ---: |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs tests/modules/research/test_ux5_review_subflow_behavior.py` | 0 | `8 passed, 11 xfailed`（0 skipped） | 250.98s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q --runxfail --tb=line tests/modules/research/test_ux5_review_subflow_behavior.py -k gap_` | 1 | `11 failed, 8 deselected`（11 項全數停在 `SpecGap`） | 87.67s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs tests/modules/research` | 0 | `15 passed, 11 xfailed`（0 skipped；含既有 7 過與本卡 8 過／11 xfail） | 207.51s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs qa/test_ux_v4_research.py` | 0 | `5 passed`（0 skipped） | 40.64s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | `1 passed, 45 deselected`（未登錄清單不含本卡檔案） | 10.37s |

註：各 pytest 執行均僅出現 2 筆既有環境棄用警告（`opentelemetry._logs`、`starlette.testclient` httpx 警告），無錯誤與略過。

## 接回與後續交接

- 缺口接回 [UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md) 第 2 節：
  - `G1` → W01（原稿檢視／退回來源）
  - `G2`、`G3`、`G4` → W02（下載範圍、差異比較與私密資料防護）
  - `G5`、`G6`、`G7`、`G8` → W06（退修解除條件與不採用終態）
  - `G9`、`G10`、`G11` → W03／W04／W06（來源變更、資格衝突揭露、改派接手與待合格人員狀態）
  - `G1`、`G8` 涉及決策端狀態同步，須與 `UX5-DECISION` 協調。
- 推送與獨審：依任務說明第 9 點，本環境無 GitHub 推送憑證，未重複嘗試推送；已完成本地分支 `antigravity2/ux5-research-dev-17` 提交並保持工作樹乾淨，待 Supervisor 安排 `Claude2` 沿同分支推送並將獨立審查改派予未參與實作與推送的合格者。
