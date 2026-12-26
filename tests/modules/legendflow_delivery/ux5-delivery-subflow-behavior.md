# UX5-DELIVERY-DEV-15　UC-08 逐會員交付與更正撤回四條子流程逐案行為驗證

接回 [UX5-DELIVERY 工作包](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 第 4 節的 UC-08-A 至 UC-08-D（對應 W01–W04、S08.1／S08.2）。規格另據 [UC_08.txt](../../../docs/ux-v5/text/UC_08.txt)。原卡 `UX5-DELIVERY` 與 `UX5-RESEARCH` 的狀態、候選、整合、畫面（含 `research.tsx`）及正式外部驗收均未修改，仍待後續完成。

本卡**僅新增本文件與 [test_ux5_delivery_subflow_behavior.py](test_ux5_delivery_subflow_behavior.py)**，未修改任何產品程式、共用契約、OpenAPI、資料庫 migration、`research.tsx` 或既有測試斷言。**十三個案例（UC-08-A 至 UC-08-D 四條正常案與九條例外案）皆已對應實際測試識別碼或可重現缺口，但對照規格仍有九項產品缺口（`G1`–`G9`，共 11 個探針），因此不能將 UC-08 視為全部驗收通過。**

全部案例僅使用合成身分、資產、簽章供應商與通路替身，**未發送任何真實通知，未呼叫外部系統**。

## 版本與執行結果

- 分支：`antigravity2/ux5-delivery-dev-15`（原作者 Antigravity2；`d911e529ae6dc8fbae35c97e5a6fcd1d3f1f91a1` 起由 Claude 接續合併同步，原提交與測試檔保留不變；本次由 Antigravity2 在 `6dbed782cd29487ce9e8d583aa589459b389f76d` 補齊前景逐檔與全套重驗）
- 基底：以一般合併同步 `origin/dev@274c02c4d09fea657f6d9ec00fad07b272385f8f`，無衝突（`git merge-base --is-ancestor 9c91d3b2 HEAD` 與 `git merge-base --is-ancestor 9f242240 HEAD` 退出碼皆為 `0`，已包含 `9c91d3b20c61aac92dbfc41932413f2fa1c72809` 與 `9f242240df8eeb9b8d04905d643dabf1c0956235` #494）
- 測試實跑版（TESTED_SHA）：`6dbed782cd29487ce9e8d583aa589459b389f76d`（上述合併提交；T、L 逐檔、P、G、C 皆在此版實跑，G 的探針取自本文件末段唯一 python 區塊）
- 候選完整 SHA：本文件提交後之 `HEAD`（與未來推送之 PR #490 head / handoff `CANDIDATE_SHA` 一致；`2ccbcafb87e89b5b39e2ee590510ef09bd7211e6` 之失敗 CI 結果已作廢不得沿用）。可用以下指令核對候選版與 `TESTED_SHA` 之間僅修改本文件：

```bash
git diff --exit-code 6dbed782cd29487ce9e8d583aa589459b389f76d HEAD -- . ':!tests/modules/legendflow_delivery/ux5-delivery-subflow-behavior.md'
```

執行環境：本 VM Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 0.1.4（使用 `.venv/bin/python`）。未啟動開發伺服器、瀏覽器或 Docker Compose。`tests/modules/legendflow_delivery` 與 `tests/modules/publication` 各有獨立 `conftest.py`，依規定分開執行。

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
# T：本卡新增 13 案（14 個參數化執行例）
PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/legendflow_delivery/test_ux5_delivery_subflow_behavior.py
# L：Stage 4b M09 全套 13 檔（前景逐檔執行；T 已在同一 SHA 完成不重跑）
PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/legendflow_delivery/<test_file>.py
# P：M08 全套
PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/publication
# G：缺口重現（從本文件末段唯一 python 區塊抽出至 /tmp，不進 repo 測試集）
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/legendflow_delivery/ux5-delivery-subflow-behavior.md > /tmp/ux5_delivery_gaps.py
PYTHONPATH=.:apps/api/src "$PY" -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_delivery_gaps.py
# C：PG16 儲存測試清單覆蓋檢查（#494 修復）
PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -rs --tb=short -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
```

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | ---: | --- |
| T | 0 | 14 | 0 | 0 | 13 個測試函式（`A-E02` 參數化 2 例），201.18 秒，零略過；2 則套件棄用警告 |
| L | 0 | 340 | 0 | 0 | `tests/modules/legendflow_delivery` 全 13 檔逐檔前景執行合計（含 T 的 14 例，較基線 326 新增 14 例），累計 733.49 秒，零略過 |
| P | 0 | 107 | 0 | 0 | `tests/modules/publication` 全套，158.67 秒，零略過；2 則套件棄用警告 |
| G | 1 | 0 | 11 | 0 | `G1`–`G9` 共 11 探針全數失敗於末行規格斷言，136.09 秒，零略過；2 則套件棄用警告 |
| C | 0 | 1 | 0 | 0 | `tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage`（`45 deselected`），8.50 秒，零略過 |

### Stage 4b 逐檔前景執行結果（`TESTED_SHA=6dbed782cd29487ce9e8d583aa589459b389f76d`）

每檔皆以 `PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -rs --tb=short -p no:cacheprovider <檔案路徑>` 單檔循序前景執行：

| 測試檔 | 退出碼 | 通過 | 失敗 | 略過 | 耗時 | 警告 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `tests/modules/legendflow_delivery/test_contract_worker_http.py` | 0 | 30 | 0 | 0 | 2.37s | 0 |
| `tests/modules/legendflow_delivery/test_platform_integration.py` | 0 | 6 | 0 | 0 | 65.07s | 1 |
| `tests/modules/legendflow_delivery/test_security_automation.py` | 0 | 11 | 0 | 0 | 0.74s | 0 |
| `tests/modules/legendflow_delivery/test_uat.py` | 0 | 22 | 0 | 0 | 0.70s | 0 |
| `tests/modules/legendflow_delivery/test_ui_contract.py` | 0 | 4 | 0 | 0 | 0.08s | 0 |
| `tests/modules/legendflow_delivery/test_ux5_common_report_access.py` | 0 | 29 | 0 | 0 | 76.43s | 2 |
| `tests/modules/legendflow_delivery/test_ux5_delivery_subflow_behavior.py`（即 `T`，同 SHA 不重跑） | 0 | 14 | 0 | 0 | 201.18s | 2 |
| `tests/modules/legendflow_delivery/test_ux5_host_composition.py` | 0 | 68 | 0 | 0 | 48.69s | 2 |
| `tests/modules/legendflow_delivery/test_ux5_partial_recovery.py` | 0 | 10 | 0 | 0 | 1.81s | 2 |
| `tests/modules/legendflow_delivery/test_ux5_persistent_composition.py` | 0 | 72 | 0 | 0 | 179.76s | 2 |
| `tests/modules/legendflow_delivery/test_ux5_postgres_recovery.py` | 0 | 4 | 0 | 0 | 49.54s | 0 |
| `tests/modules/legendflow_delivery/test_ux5_postgres_repository.py` | 0 | 30 | 0 | 0 | 88.57s | 0 |
| `tests/modules/legendflow_delivery/test_ux5_report_eligibility.py` | 0 | 40 | 0 | 0 | 18.55s | 2 |
| **合計（13 檔）** | **0** | **340** | **0** | **0** | **733.49s** | — |

同步前後的數字比對（前一輪為 `6af18eb05e7a4e97ef7a11454dcdca7d542c5d3a` 同步 `origin/dev@e90f23f6` 的結果，本輪為 `6dbed782cd29487ce9e8d583aa589459b389f76d` 同步 `origin/dev@274c02c4` 的結果）：

| 命令 | 前輪 `6af18eb0` | 本輪 `6dbed782` | 差異 |
| --- | --- | --- | --- |
| T | 14 通過 | 14 通過 | 無 |
| L | 340 通過 | 340 通過（13 檔逐檔） | 無 |
| P | 107 通過 | 107 通過 | 無 |
| G | 11 失敗 | 11 失敗 | 無 |
| C | 未執行（`2ccbcafb` 未含 #494） | 1 通過 | 隨合併 `9f242240` (#494) 通過 |

`6dbed782` 同步帶入的變更為 #482（`catalog` 暫停模型恢復 UI）、#494（補登 PG16 儲存測試清單修復 `covers_all_storage`）與 #502（`profile` 子流程行為驗證測試），未觸及 M07、M08、M09，因此缺口 `G1`–`G9` 未消除。`2ccbcafb87e89b5b39e2ee590510ef09bd7211e6` 的失敗 CI 結果不得沿用；本文件提交產生之新候選 SHA 須推送遠端並重跑同版 CI，再交 Claude2 獨立審查。

新增案例零 `skip`、零 `xfail`、零反向斷言。同版 CI 與 Claude2 獨審結果由 candidate lifecycle 記錄，本文件不預填。

## 既有四檔盤點與重用對照

| 既有檔案 | 已覆蓋範圍與可引用識別碼 | 未涵蓋或與正式宿主差異 |
| --- | --- | --- |
| [test_ux5_common_report_access.py](test_ux5_common_report_access.py) | `test_two_members_without_model_subscription_read_same_body_but_no_signal`、`test_research_access_does_not_expand_the_original_delivery`、`test_broken_version_link_blocks_signal_before_provider_send`、`test_inconsistent_grant_blocks_even_the_original_recipient`、`test_return_for_reclassification_or_original_authority_repair`、`test_private_portfolio_and_supplement_only_for_current_owner`、`test_correction_keeps_exact_history_and_requires_its_own_grant` | 未測模型建議完整 `delivered`/`read` HMAC 回執鏈、未測送前終止契約／Profile 變更、未測已終止會員之更正不重開訂閱、未測撤回後重簽新版；且共讀案例須注入 `SyntheticCommonAuthority`（對應 `G1`） |
| [test_ux5_report_eligibility.py](test_ux5_report_eligibility.py) | `test_member_joining_after_publication_can_read_shared_report_without_delivery`、`test_another_signed_service_does_not_match_an_active_right`、`test_actor_tenant_and_customer_are_all_bound_to_the_request`、`test_a_delivery_never_promotes_private_or_unknown_material`、`test_inconsistent_live_evidence_vetoes_even_an_existing_delivery`、`test_unavailable_authority_has_no_delivery_fallback`、`test_report_store_must_match_before_signing`、`test_ticket_and_signer_share_the_earlier_entitlement_deadline`、`test_production_rejects_a_fake_eligibility_reader_even_if_other_ports_are_real` | 集中於 `GET /member/reports/{id}/access` 權限與拒讀稽核；未涵蓋 UC-08-A/B/C 的逐人交付、回執、部分恢復、更正撤回與終止會員證據保留 |
| [test_ux5_partial_recovery.py](test_ux5_partial_recovery.py) | `test_only_failed_member_is_sent_again_even_after_lost_response`、`test_competing_lookup_confirms_failure_on_the_same_delivery`、`test_failed_lookup_and_replay_query_only_the_unknown_original`、`test_recheck_before_enqueue_and_before_sending`、`test_approval_field_cannot_grant_authority_or_change_actor`、`test_server_rejects_redrive_even_if_a_hidden_job_is_submitted` | **未使用正式宿主組裝**，以自建 FastAPI app 並將 `supervisor.roles \| operator.roles` 合併後掛載（掩蓋了 `G3`：`delivery_supervisor` 在正式宿主無法呼叫 `GET /deliveries`）；未測已送達未讀（`B-E02`）與過期死信旁另發新建議（`B-E01`） |
| [tests/modules/publication/test_ux5_publication_host.py](../publication/test_ux5_publication_host.py) | `test_discovery_serves_m08_only_with_a_complete_host`、`test_a_configured_host_is_never_replaced_by_the_synthetic_world`、`test_every_step_survives_a_restart_and_resending_all_of_them_adds_nothing`、`test_background_publishing_uses_the_service_behind_the_routes`、`test_another_tenant_cannot_tell_an_existing_record_from_a_missing_one`、`test_a_member_without_a_binding_learns_nothing_and_reaches_no_storage` | 驗證 M08 正式宿主啟動、PG 持久化、跨程序重啟、跨租戶隔離；未串接 M09 交付、回執、部分恢復、更正連結與會員報告連結 |

## 十三案逐案對照表

測試函式均位於 [test_ux5_delivery_subflow_behavior.py](test_ux5_delivery_subflow_behavior.py)（省去檔名前綴），狀態欄明確區分 **已符合**、**需修改**、**缺口**：
- **已符合**：目前正式宿主行為已完全符合本案所列驗證點。
- **需修改**：核心安全邊界或流程已通過，但存在錯誤碼／欄位／動作清單／角色接線或未接線權威需修正。
- **缺口**：規格要求的核心能力或獨立通知／查核 API 尚未實作，以 `G1`–`G9` 探針重現。

| 案例 ID | 分類 | 本卡新增測試識別碼 | 引用既有測試識別碼 | 核對重點與實際結果（事件／回執／權限／稽核） | 關聯缺口 |
| --- | --- | --- | --- | --- | --- |
| `UX5-UC-08-A-N01` | **需修改** | `test_uc08_a_n01_tiered_model_and_common_research_delivery_and_receipts` | `test_two_members_without_model_subscription_read_same_body_but_no_signal`、`test_research_access_does_not_expand_the_original_delivery` | `publication.created` 計數 1、受眾僅限訂閱者 `member-a`、`delivered` HMAC 重放去重（`accepted` → `duplicate`）、`read` 獨立回執、`delivery.status_changed` >= 3、`member-a` 查 `/deliveries` 403；異等級未訂模型 `member-b` 須注入 `SyntheticCommonAuthority` 才可讀同 hash 共同報告且無訊號交付 | `G1`、`G2` |
| `UX5-UC-08-A-E01` | **需修改** | `test_uc08_a_e01_terminated_member_stopped_while_valid_member_delivered` | `test_uat_m09_004_dispatch_rechecks_entitlement_and_suppresses` | 終止契約後 `channel.send` 僅送 `member-b`（1 次），`member-a` 轉 `suppressed` 且無 `accepted_at`、feed 空、報表 403＋denied 稽核；重跑 `dispatch_publication` 略過既有 2 筆。但誤停的權益無正式恢復入口，被停交付也無恢復動作 | `G4a` |
| `UX5-UC-08-A-E02` | **需修改** | `test_uc08_a_e02_private_consent_or_profile_change_stops_private_only[consent_withdrawn]`、`[profile_changed]` | `test_private_portfolio_and_supplement_only_for_current_owner` | 用途撤回與 Profile 變更皆於送前攔截（`channel.send` 0 次、私人報告 403＋denied 稽核、原 M07 簽署版不變），無關共同研究權限維持 200；註：M09 透過 `synthetic_projections.py:407-417` 的 `permits()` 將兩者統一記錄為 `entitlement_revoked`，未細分用途撤回或 Profile 變更原因 | 原因碼混淆（附註） |
| `UX5-UC-08-B-N01` | **需修改** | `test_uc08_b_n01_partial_success_unknown_failed_reconcile_and_redrive_on_host` | `test_only_failed_member_is_sent_again_even_after_lost_response`、`test_competing_lookup_confirms_failure_on_the_same_delivery`、`test_failed_lookup_and_replay_query_only_the_unknown_original` | 正式宿主分離角色（主管不可 list/reconcile 403、營運不可 redrive 403）。`unknown` 先查原筆（`send` 維持 1、`lookup` 5→6→7），確認 `accepted` 後不重送；僅確定失敗 `member-c` 經主管冪等重驅（`Idempotency-Replayed: true`）成功，總 `send` `{A:1, B:1, C:6}`，原 ID／hash／稽核完整。但主管無 HTTP 清單查詢死信參數，且 `redrive` 命令層未驗 `report_readable` | `G3`、`G4c` |
| `UX5-UC-08-B-E01` | **需修改** | `test_uc08_b_e01_expired_failed_delivery_blocks_redrive_and_preserves_miss` | `test_uat_m09_009_expired_dead_letter_cannot_be_redriven`、`test_recheck_before_enqueue_and_before_sending` | 逾時死信重驅回 `409 content_expired_cannot_redrive`，`send` 維持 5、寫入 denied 稽核；原漏送保留於 `/deliveries` 旁與新建議並存。但 `_delivery_actions` 未排除過期項，仍列出 `redrive_delivery_event` | `G4b` |
| `UX5-UC-08-B-E02` | **已符合** | `test_uc08_b_e02_delivered_unread_is_not_failed_and_never_resent` | `test_uat_m09_006_unknown_read_state_is_not_fabricated_as_unread` | 已送達未讀不在 `?state=failed`、`allowed_actions == []`、`read_at is None`；強制送出重驅回 `409 job_not_dead_letter`，`send` 維持 1、留 denied 稽核 | 無 |
| `UX5-UC-08-C-N01` | **缺口** | `test_uc08_c_n01_withdrawal_stops_queued_and_correction_links_deliveries` | `test_uat_m08_009_withdrawal_preserves_published_evidence`、`test_uat_m08_010_correction_links_original_and_replacement`、`test_uat_m09_010_correction_preserves_original_content`、`test_correction_keeps_exact_history_and_requires_its_own_grant` | 撤回立即停止待送 `member-b`（`publication_withdrawn`）並保留已送達 `member-a`、權限檢查（`analyst` 403）、重放去重、outbox 各 1 筆；更正連結建立新版交付 `replaces_delivery_id` 指向原交付、feed 顯示 `corrected`。但**未建立獨立撤回／更正通知交付**，亦缺 `publication_id` 篩選與從發布件退回研究之命令 | `G5`、`G6` |
| `UX5-UC-08-C-E01` | **缺口** | `test_uc08_c_e01_unsigned_replacement_blocked_and_timestamps_not_backdated` | `test_uat_m08_002_unsigned_draft_never_appears_in_publications` | 未簽草稿不發布、關聯更正回 `422 replacement_not_found`、`publication.corrected` 0 筆；正式更正不倒改原 `published_at`／`signed_at`。但缺乏通知失敗之「未通知清單」與通知恢復機制 | `G5` |
| `UX5-UC-08-C-E02` | **已符合** | `test_uc08_c_e02_withdrawn_record_stays_immutable_and_requires_new_version` | `test_every_step_survives_a_restart_and_resending_all_of_them_adds_nothing` | 撤回後舊連結延遲事件前後皆立即回 `403`＋denied 稽核；再撤回回 `409 publication_terminal`、掛更正回 `409 publication_not_correctable`；重簽新版有獨立 ID 與簽章，原撤回紀錄完整保留於 `?state=withdrawn` | 無 |
| `UX5-UC-08-C-E03` | **缺口** | `test_uc08_c_e03_terminated_member_gets_no_new_signal_while_history_preserved` | — | 已終止會員權益未重開、更正新版受眾排除 `member-a`（`recipient_count == 1`、無新交易訊號、feed 空），原發布受眾 `2` 與原交付證據完整保留。但**未以合法必要通知目的建立撤回／更正通知交付給已終止會員** | `G7` |
| `UX5-UC-08-D-N01` | **缺口** | `test_uc08_d_n01_exact_version_link_repair_never_swaps_to_newer_version` | `test_broken_version_link_blocks_signal_before_provider_send`、`test_member_joining_after_publication_can_read_shared_report_without_delivery` | 跨價格等級（36,000／24,000）修復 `v1` 摘要後取回確切 `v1`（不替換成 `v2`）、`send` 0 次。但缺內部 S08.2 連結查核 API，且技術失效／權益不符／版本撤回在回應與稽核皆坍縮為同一錯誤碼 | `G1`、`G8` |
| `UX5-UC-08-D-E01` | **需修改** | `test_uc08_d_e01_terminated_member_access_denied_while_staff_retains_evidence` | `test_inconsistent_live_evidence_vetoes_even_an_existing_delivery` | 終止後會員取報告回 `403`＋denied 稽核、feed 空，客服仍可查原交付／回執／發布快照、分析師可查原報告版。但缺少核定之歷史交付保留取用政策回應（待決策登錄） | `G9` |
| `UX5-UC-08-D-E02` | **已符合** | `test_uc08_d_e02_private_portfolio_and_supplement_isolated_with_security_audit` | `test_private_portfolio_and_supplement_only_for_current_owner`、`test_actor_tenant_and_customer_are_all_bound_to_the_request`、`test_a_delivery_never_promotes_private_or_unknown_material` | `member-a` 查乙私人工作區 404、讀乙補研報告 403（即使注入矛盾 `CommonReportAuthority` 仍 403）且不洩漏 ID／URL、簽票 0 次、M09 寫入完整 denied 安全稽核；未指派 `analyst-2` 遭拒；一般發布／交付清單無私密持倉文字 | 無 |

小計（13 案）：**已符合 3 案**（`B-E02`、`C-E02`、`D-E02`）、**需修改 6 案**（`A-N01`、`A-E01`、`A-E02`、`B-N01`、`B-E01`、`D-E01`）、**缺口 4 案**（`C-N01`、`C-E01`、`C-E03`、`D-N01`）。

## §0.7 交付證據表

| 驗收項 | 原始碼依據與新增位置 | 結果 | 命令、退出碼與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 13 案各對應實際測試識別碼或可重現缺口紀錄 | [test_ux5_delivery_subflow_behavior.py](test_ux5_delivery_subflow_behavior.py)、本文「十三案逐案對照表」與 `G1`–`G9` | 13 案全數對應（14 個 pytest 例通過＋11 個缺口探針重現失敗） | T（退出 0）、G（退出 1，11 failed） | 缺口須由 Supervisor 依 `G1`–`G9` 續派產品修正 |
| 從正式發布或交付入口進入，不直接改寫儲存狀態 | `PlatformRuntime.bootstrap`＋`create_app`；所有變更經 `/api/v1`、HMAC webhook、consumer、`DispatchWorker` | 全部 14 例遵守；repository 僅作唯讀斷言 | T（退出 0） | 測試組態使用記憶體 repository 與合成替身；跨模組 PG 整合未在本次執行 |
| 有效會員跨等級且未訂原模型可讀共同研究 | `test_uc08_a_n01_...`、`test_uc08_d_n01_...` | 注入 `SyntheticCommonAuthority` 後通過；未注入時重現 `G1`（403） | T（退出 0）、G `test_g1_...`（退出 1） | M07 正式 `CommonReportAuthority` 待 `UX5-RESEARCH` 與 steward 接線 |
| 私人配置／持倉／補研逐人隔離與稽核 | `test_uc08_d_e02_...` | 404／403、不洩漏、簽票 0 次、寫入 denied 稽核 | T（退出 0） | 外部 LegendFlow 下載代理兌票驗證為 `NOT_CONNECTED` |
| 撤回後舊連結重新驗證權益且保留原撤回紀錄 | `test_uc08_c_e02_...`、`test_uc08_c_n01_...` | 延遲事件前後皆立即 403＋denied 稽核，原紀錄維持 `withdrawn` | T（退出 0） | 獨立撤回通知見 `G5`／`G7` |
| 部分失敗／未知先查原筆再恢復，成功不重送 | `test_uc08_b_n01_...` | `send` `{A:1, B:1, C:6}`、`lookup` `{B:7}`、原 ID 與 hash 保留 | T（退出 0） | `delivery-supervisor` 清單查詢缺口見 `G3`；`redrive` 命令層漏查見 `G4c` |
| 缺口以重現命令與實際輸出記錄，不以略過或反向斷言充通過 | 本文末段唯一 Python 區塊，與 `/tmp/ux5_delivery_gaps.py` 實跑輸出一致 | 11 探針全數失敗於規格斷言 | G（退出 1，0 passed／11 failed／0 skipped） | — |
| 新增案例零略過，M08／M09 全套與 `covers_all_storage` 通過 | T、L、P、C | T：14/0/0；L：340/0/0（13 檔逐檔）；P：107/0/0；C：1/0/0 | 見「版本與執行結果」及「Stage 4b 逐檔前景執行結果」表 | hosted CI 同版執行待推送新候選 SHA 後收錄 |
| 文件列出候選 SHA、命令、13 案對照與分類 | 本文件 | 完成；候選完整 SHA 以新提交之 `HEAD`／PR #490 head 與 handoff 為準 | `git diff --exit-code 6dbed782cd29487ce9e8d583aa589459b389f76d HEAD ...` | S08.1/S08.2 畫面、`research.tsx` 與外部驗收仍留給母卡 |

## 缺口清單（`G1`–`G9`）

以下皆已由末段程式實跑重現；每例斷言**規格預期**，因此目前全部失敗。單項重現命令見下方「逐項重現命令與實際輸出」。

| 編號 | 觸發／輸入 | 實際結果 | 規格預期 | 應修改位置（供續派產品修正） |
| --- | --- | --- | --- | --- |
| `G1`（A-N01、D-N01） | 未訂模型之異等級有效會員 `member-b` 讀取已簽模型報告，未注入 `SyntheticCommonAuthority` | `403 report_access_not_entitled` | 正式簽驗流程提供可驗證的共同研究授權，使有效會員可讀共同正文 | `apps/api/src/modules/report_signature/`（簽驗產出 `CommonReportAuthority`）、`apps/api/src/modules/legendflow_delivery/plugin.py` |
| `G2`（A-N01 步驟 5） | `sales` 呼叫 `GET /api/v1/deliveries?customer_id=...` | `403 actor is not authorized for this operation`；且 `Delivery.to_api` 無採納欄位 | 客服／業務可於客戶上下文查詢交付，並分開呈現受理、送達、已讀與會員自報採納 | `api/openapi.yaml`、`apps/api/src/modules/legendflow_delivery/service.py`（`list_deliveries`）、`domain.py`（`Delivery.to_api`） |
| `G3`（B-N01 步驟 1、3） | `delivery-supervisor` 呼叫 `GET /api/v1/deliveries` | `403 actor is not authorized for this operation` | 主管有正式核准的死信查詢入口以取得 `dead_letter` 參數（與 `database/proposals/M09/contract-changes.md` 一致） | `api/openapi.yaml`、`apps/api/src/modules/legendflow_delivery/service.py` |
| `G4a`（A-E01 恢復） | 會員權益誤停致交付 `suppressed` 後查詢 `/deliveries` | `allowed_actions == []`（`suppressed` 屬 `_HARD_FINAL` 且工作已 `cancelled`）。上游前提也缺：只有 `suspend_entitlement`，`_compute_target` 遇 `suspended` 一律維持，無正式入口可恢復誤停權益 | 若權益狀態誤判已修正，應提供重驗當前權益與建議時效之恢復途徑，不直接補過期訊號 | 先補 `apps/api/src/modules/contracts_entitlements/service.py`、`http.py` 與 `api/openapi.yaml` 的權益恢復入口，再改 `apps/api/src/modules/legendflow_delivery/domain.py`、`service.py` |
| `G4b`（B-E01） | 死信交付超過 `expires_at` 後呼叫 `_delivery_actions`（主管角色） | 回傳 `['redrive_delivery_event']` | 過期死信應隱藏／停用重送動作 | `apps/api/src/modules/legendflow_delivery/service.py`（`_delivery_actions`） |
| `G4c`（B-N01 步驟 3） | 報告摘要損毀（`report_readable=False`）但 `permits=True` 時呼叫 `redrive_delivery_event` | 回傳 `202 accepted`（待 worker 執行時才攔截） | 重驅命令當下重驗報告可讀性與時效並阻擋 | `apps/api/src/modules/legendflow_delivery/service.py`（`redrive_delivery_event`） |
| `G5`（C-N01 步驟 5、C-E01） | 已送達後 `withdraw_publication(notify_recipients=True)` 並執行 `world.tick()` | `GET /deliveries` 僅有原 1 筆訊號交付，無獨立撤回通知交付 | 建立與原訊號回執分開之撤回／更正通知交付、未通知清單與通知失敗恢復路徑 | `workers/tasks/legendflow_delivery/consumer.py`（`_apply` 的 `publication.withdrawn`/`publication.corrected`）、`service.py` |
| `G6`（C-N01 步驟 1、3） | 呼叫 `GET /api/v1/deliveries?publication_id={v1}` | 忽略篩選，回傳 `v1` 與 `v2` 兩筆 | 支援按原發布件查詢受影響交付範圍，並支援自發布件發起退回研究修訂 | `apps/api/src/modules/legendflow_delivery/http.py`、`service.py`、`apps/api/src/modules/publication/` |
| `G7`（C-E03） | 原受影響會員已終止契約後執行 `withdraw_publication(notify_recipients=True)` | `len(deliveries) == 1` 且終止會員 `/member/feed == []` | 依合法必要通知目的建立獨立通知交付並追蹤回執（不重開訂閱、不發新交易訊號） | `workers/tasks/legendflow_delivery/consumer.py`、`apps/api/src/modules/legendflow_delivery/service.py` |
| `G8`（D-N01 步驟 1、3、5） | 同時製造技術失效（摘要不符）、權益停用、版本撤回三種拒讀 | 三者回應錯誤碼皆為 `report_access_not_entitled` | 區分技術失效、權益不符、版本撤回／更正，並提供 S08.2 連結查核 API 及歷史標記關聯 | `apps/api/src/modules/legendflow_delivery/service.py`（`request_member_report_access`）、`http.py`、`api/openapi.yaml` |
| `G9`（D-E01） | 已終止會員請求先前已送達之研究報告連結 | `403 report_access_not_entitled` | 依核定之歷史交付保留政策回應（待決策登錄，不要求升等才能查原依據） | `docs/18-decision-register.md`、`apps/api/src/modules/legendflow_delivery/service.py` |

### 逐項重現命令與實際輸出

先依「版本與執行結果」設定 `PY` 並以 `awk` 抽出探針，再於 repo 根目錄設定共用命令：

```bash
export PYTHONPATH=.:apps/api/src
GAP=("$PY" -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_delivery_gaps.py)
```

每條命令已用 `--collect-only` 確認只選中一個探針。下表輸出取自 11 探針同次執行；`G4a` 另以單項命令實跑，結果相同。

| 編號 | 重現命令 | 實際輸出 |
| --- | --- | --- |
| `G1` | `"${GAP[@]}" -k test_g1_` | `(403, 'report_access_not_entitled')` |
| `G2` | `"${GAP[@]}" -k test_g2_` | 403，`actor is not authorized for this operation` |
| `G3` | `"${GAP[@]}" -k test_g3_` | 403，`actor is not authorized for this operation` |
| `G4a` | `"${GAP[@]}" -k test_g4a_` | `assert [] != []` |
| `G4b` | `"${GAP[@]}" -k test_g4b_` | `['redrive_delivery_event']` |
| `G4c` | `"${GAP[@]}" -k test_g4c_` | `assert 202 == 409` |
| `G5` | `"${GAP[@]}" -k test_g5_` | `expected separate withdrawal notice delivery, got 1` |
| `G6` | `"${GAP[@]}" -k test_g6_` | 回傳兩個不同的 `publication_id`，預期只有 `v1` |
| `G7` | `"${GAP[@]}" -k test_g7_` | `(1, [])` |
| `G8` | `"${GAP[@]}" -k test_g8_` | 三者皆為 `report_access_not_entitled` |
| `G9` | `"${GAP[@]}" -k test_g9_` | `(403, 'report_access_not_entitled')` |

兩個探針的界線：

- `G2` 停在 403 斷言，尚未執行到採納欄位斷言。缺採納欄位的依據是 `domain.py` 的 `Delivery.to_api` 沒有該欄位。
- `G4a` 只重現「誤停後無恢復動作」，沒有執行權益恢復，因為目前沒有正式入口，而本卡不得改寫儲存狀態。產品補上入口後，須先在探針中加入恢復步驟，再驗證重驗時效與恢復交付。

另註（未單列探針）：`UX5-UC-08-A-E02` 中，私人資料用途撤回與 Profile 變更在 `synthetic_projections.py:407-417` 的 `permits()` 皆回傳 `False`，導致 M09 記錄的 `last_error_code` 為 `entitlement_revoked`，建議隨 `G8` 一併區分原因碼。

## 保留給原卡

`UX5-DELIVERY` 與 `UX5-RESEARCH` 仍保留以下未完成項：S08.1／S08.2 畫面與 `research.tsx` 整合、跨模組 PostgreSQL 端到端驗證、真實 LegendFlow 下載代理與通知通路串接、以及原卡 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 正式驗收。

## 缺口重現程式

以下區塊為本文件唯一 `python` 程式碼區塊，可用上方 `G` 命令直接抽出並重現 `G1`–`G9`（11 探針）。

```python
from __future__ import annotations

from unittest.mock import patch
from uuid import uuid4

from longhao_platform.synthetic_seed import onboard_customer, publish_research
from longhao_platform.types import utc_now
from modules.compliance.gate import MODEL_SIGNAL_SUBSCRIPTION
from modules.legendflow_delivery.domain import ActorContext
from modules.legendflow_delivery.ports import SendOutcome
from qa.test_ux_v4_decision import CASES, action, event_from, identity, post_event
from qa.test_ux_v4_research import publish_decision
from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import (
    _MutableClock,
    _auth,
    _m07_version,
    _m09_deliveries_map,
    _m09_job_for_message,
    _onboard_member_b_dedicated_and_research,
    _pause_m09_dispatch,
    _publish_revised_research,
    _send_signed_receipt,
    _subscribe_member_a_to_model,
    _terminate_contract,
    delivery_host,  # noqa: F401
)
from workers.tasks.legendflow_delivery.tasks import DispatchWorker


def test_g1_model_common_report_readable_without_test_authority(delivery_host, monkeypatch):
    seed, _runtime, authority, config = delivery_host
    _subscribe_member_a_to_model(seed, authority, config, monkeypatch)
    _onboard_member_b_dedicated_and_research(seed, config, monkeypatch)
    model_event = post_event(seed.client, event_from(seed.client, "model"))
    case = seed.client.get(f"{CASES}/{model_event.json()['decision_case_id']}", headers=identity())
    assigned = action(
        seed.client, action(seed.client, action(seed.client, case, "take"), "supplement"),
        "assign_research", actor="research-supervisor", analyst_id=seed.actor("analyst"),
    )
    formal = publish_decision(seed.client, seed.world, assigned.json(), MODEL_SIGNAL_SUBSCRIPTION)
    version = _m07_version(seed, formal["id"])
    resp = seed.client.get(f"/api/v1/member/reports/{version.id}/access", headers=_auth("member-b"))
    assert resp.status_code == 200, (resp.status_code, resp.json().get("code"))


def test_g2_sales_can_query_customer_deliveries_with_adoption_field(delivery_host):
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    publish_research(seed)
    resp = seed.client.get(
        f"/api/v1/deliveries?customer_id={member_a['customer_id']}", headers=_auth("sales"),
    )
    assert resp.status_code == 200, resp.json()
    assert any("adoption" in k for k in resp.json()["items"][0])


def test_g3_supervisor_can_list_dead_letter_deliveries_over_http(delivery_host):
    seed, _runtime, _authority, config = delivery_host
    onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    publish_research(seed)
    resp = seed.client.get("/api/v1/deliveries", headers=_auth("delivery-supervisor"))
    assert resp.status_code == 200, resp.json()


def test_g4a_suppressed_delivery_has_resume_action(delivery_host):
    # No formal entitlement-resume route exists; add that step here once the product provides one.
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    with _pause_m09_dispatch(seed.world):
        publish_research(seed)
    ent, = seed.call("contract-operator", "GET", f"/customers/{member_a['customer_id']}/entitlements").body["items"]
    seed.call("contract-supervisor", "POST", f"/entitlements/{ent['id']}/suspension", {
        "reason_code": "synthetic_erroneous_hold", "evidence_ref": seed.asset("hold").asset_id,
    }, etag=f'"{ent["version"]}"')
    seed.world.tick()
    row, = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert row["state"] == "suppressed"
    assert row["allowed_actions"] != [], row["allowed_actions"]


def test_g4b_expired_dead_letter_omits_redrive_action(delivery_host):
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    with _pause_m09_dispatch(seed.world):
        publish_research(seed)
    svc = seed.service("M09", "service")
    clk = _MutableClock(utc_now())
    svc._clock = clk
    msg = _m09_deliveries_map(seed)[member_a["customer_id"]]
    seed.service("M09", "channel_send").queue(
        msg.provider_idempotency_key, *[SendOutcome("rejected", error_code="provider_rejected")] * 5,
    )
    worker = DispatchWorker(svc)
    for _ in range(5):
        worker.run_once("gap-g4b", seed.world.tenant_id)
        clk.advance(60)
    clk.advance(31 * 86400)
    supervisor = ActorContext(
        seed.world.tenant_id, seed.actor("delivery-supervisor"), frozenset({"delivery_supervisor"}),
    )
    actions = svc.repository.read(
        lambda state: svc._delivery_actions(state, state.deliveries[seed.world.tenant_id, msg.id], supervisor),
    )
    assert "redrive_delivery_event" not in actions, actions


def test_g4c_redrive_blocks_unreadable_report_at_command_time(delivery_host):
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    with _pause_m09_dispatch(seed.world):
        publish_research(seed)
    svc = seed.service("M09", "service")
    clk = _MutableClock(utc_now())
    svc._clock = clk
    msg = _m09_deliveries_map(seed)[member_a["customer_id"]]
    seed.service("M09", "channel_send").queue(
        msg.provider_idempotency_key, *[SendOutcome("rejected", error_code="provider_rejected")] * 5,
    )
    worker = DispatchWorker(svc)
    for _ in range(5):
        worker.run_once("gap-g4c", seed.world.tenant_id)
        clk.advance(60)
    job = _m09_job_for_message(seed, msg.id)
    store = seed.service("M09", "report_access")
    with patch.object(seed.world, "tick"), patch.object(store, "content_sha256", return_value="0" * 64):
        resp = seed.client.post(
            f"/api/v1/dead-letters/{job.id}/redrive",
            json={
                "reason_code": "retry_with_broken_link", "expected_event_id": job.dead_letter_event_id,
                "approved_by": seed.actor("delivery-supervisor"),
                "revalidate_entitlement": True, "revalidate_content_expiry": True,
            },
            headers={**_auth("delivery-supervisor"), "If-Match": f'"{job.version}"', "Idempotency-Key": "gap-g4c-key"},
        )
    assert resp.status_code == 409, (resp.status_code, resp.json())


def test_g5_withdrawal_creates_separate_notice_delivery(delivery_host):
    seed, _runtime, _authority, config = delivery_host
    onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    pub_info = publish_research(seed)
    row, = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    _send_signed_receipt(seed, row, provider_status="delivered")
    pub = seed.call("analyst", "GET", f"/publications/{pub_info['publication_id']}")
    seed.call("compliance-supervisor", "POST", f"/publications/{pub_info['publication_id']}/withdrawal", {
        "reason_code": "material_error", "evidence_asset_id": seed.asset("g5-ev").asset_id,
        "notify_recipients": True, "notice_template_version": "notice-v1",
    }, etag=pub.etag)
    seed.world.tick()
    items = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert len(items) > 1, f"expected separate withdrawal notice delivery, got {len(items)}"


def test_g6_deliveries_supports_publication_id_filter(delivery_host):
    seed, _runtime, _authority, config = delivery_host
    onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    v1 = publish_research(seed, title="研究 V1")
    _publish_revised_research(seed, "g6-v2", "研究 V2")
    items = seed.call("delivery-operator", "GET", f"/deliveries?publication_id={v1['publication_id']}").body["items"]
    assert {row["publication_id"] for row in items} == {v1["publication_id"]}, [r["publication_id"] for r in items]


def test_g7_terminated_member_receives_withdrawal_notice(delivery_host):
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    pub_info = publish_research(seed)
    row, = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    _send_signed_receipt(seed, row, provider_status="delivered")
    _terminate_contract(seed, member_a["contract_id"])
    seed.world.tick()
    pub = seed.call("analyst", "GET", f"/publications/{pub_info['publication_id']}")
    seed.call("compliance-supervisor", "POST", f"/publications/{pub_info['publication_id']}/withdrawal", {
        "reason_code": "material_error", "evidence_asset_id": seed.asset("g7-ev").asset_id,
        "notify_recipients": True, "notice_template_version": "notice-v1",
    }, etag=pub.etag)
    seed.world.tick()
    items = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
    feed = seed.call("member-a", "GET", "/member/feed").body["items"]
    assert len(items) > 1 or feed, (len(items), feed)


def test_g8_report_access_distinguishes_denial_reasons(delivery_host):
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    member_b = onboard_customer(seed, config, "member-b", "合成會員乙", "+886900008602")
    pub_info = publish_research(seed)
    vid = pub_info["report_version_id"]
    store = seed.service("M09", "report_access")
    with patch.object(store, "content_sha256", return_value="0" * 64):
        code_tech = seed.client.get(f"/api/v1/member/reports/{vid}/access", headers=_auth("member-a")).json()["code"]
    ent, = seed.call("contract-operator", "GET", f"/customers/{member_b['customer_id']}/entitlements").body["items"]
    seed.call("contract-supervisor", "POST", f"/entitlements/{ent['id']}/suspension", {
        "reason_code": "g8_hold", "evidence_ref": seed.asset("g8-hold").asset_id,
    }, etag=f'"{ent["version"]}"')
    code_ent = seed.client.get(f"/api/v1/member/reports/{vid}/access", headers=_auth("member-b")).json()["code"]
    pub = seed.call("analyst", "GET", f"/publications/{pub_info['publication_id']}")
    seed.call("compliance-supervisor", "POST", f"/publications/{pub_info['publication_id']}/withdrawal", {
        "reason_code": "g8_withdraw", "evidence_asset_id": seed.asset("g8-w").asset_id,
        "notify_recipients": False, "notice_template_version": "notice-v1",
    }, etag=pub.etag)
    code_withdrawn = seed.client.get(f"/api/v1/member/reports/{vid}/access", headers=_auth("member-a")).json()["code"]
    assert len({code_tech, code_ent, code_withdrawn}) == 3, (code_tech, code_ent, code_withdrawn)


def test_g9_terminated_member_has_historical_access_policy_response(delivery_host):
    seed, _runtime, _authority, config = delivery_host
    member_a = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    pub_info = publish_research(seed)
    _terminate_contract(seed, member_a["contract_id"])
    seed.world.tick()
    resp = seed.client.get(f"/api/v1/member/reports/{pub_info['report_version_id']}/access", headers=_auth("member-a"))
    assert resp.status_code == 200 or resp.json().get("code") != "report_access_not_entitled", (
        resp.status_code, resp.json().get("code"),
    )
```
