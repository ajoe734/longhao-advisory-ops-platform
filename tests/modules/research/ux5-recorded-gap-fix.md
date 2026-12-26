# UX5-RESEARCH-DEV-18｜G3 差異比較納入 `channel_texts`（對客訊號／方向／風險變更）

- 原卡與接回位置：接回 [UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md) 第 2 節 `UX5-RESEARCH-W02`（下載／外部編修／上傳／差異確認）；母卡保留原交付、`apps/admin/src/screens/research.tsx`、`UX5-DECISION` 相依及全部外部驗收。
- 工作分支與基準：`antigravity/ux5-research-dev-18`，基準為最新 `origin/dev@2e94ae10e62dfd48aa2bf3ff6a0bf4be040c53d3`（含 `UX5-RESEARCH-DEV-17` 合併提交 `ffdcb0d3cb1d97d3e789700f1109ea75505e6ef2`）。開工前已核對無既有 `ux5-research-dev-18` 遠端分支、PR 或其他未提交工作樹。
- 本次範圍：只修改核准範圍內檔案（`apps/api/src/modules/research/artifacts.py`、`apps/api/src/modules/research/service.py`、`tests/modules/research/test_ux5_recorded_gap_fix.py`、`tests/modules/research/ux5-recorded-gap-fix.md`、`tests/modules/research/test_ux5_review_subflow_behavior.py`、`tests/modules/research/ux5-review-subflow-behavior.md`），不改 `apps/admin`、`api/`、`events/`、`app.py`、`registry.json`、`rbac-matrix.csv`、資料庫提案與 `.github/workflows/ci.yml`。
- 合成測資限制：全部驗證使用合成身分、合成決策／來源與假簽署供應商，不連外部簽署或通知服務，不啟動開發伺服器、瀏覽器或 Docker Compose。

## UX5-RESEARCH-DEV-17 缺口紀錄原文引用

以下逐字引用自 [ux5-review-subflow-behavior.md](ux5-review-subflow-behavior.md)（`ffdcb0d3cb1d97d3e789700f1109ea75505e6ef2`）：

> | 編號 | 案例 | 測試函式 | 判定 | 實際輸出（`--runxfail`） | 程式位置與 symbol | 建議修正範圍 |
> | --- | --- | --- | --- | --- | --- | --- |
> | `G1` | UC-06-A-E01 | `test_uc06_a_e01_gap_g1_analyst_can_return_unadopted_source_to_source_from_s061` | 缺 | `SpecGap: return_to_source.status=404 revision_without_conv.status=422` | `apps/api/src/modules/research/http.py`、`apps/api/src/modules/agora_review/service.py` `request_servant_revision` | 新增不經 Servant 對話的原稿退回來源命令，並協調 `UX5-DECISION` 狀態同步。**C** |
> | `G2` | UC-06-B-N01 | `test_uc06_b_n01_gap_g2_download_records_audit_and_exposes_downloadable_scope` | 缺 | `SpecGap: download audit_recorded=False (m06 3->3, m07 0->0) scope_exposed=False keys=[...]` | `apps/api/src/modules/research/service.py:421-444, 506-513` `_view`、`download` | `download` 記錄下載版本／人員／時間稽核事件；`_view` 揭露各附件可下載範圍分類（避免受限來源外帶）。**C** |
> | `G3` | UC-06-B-N01 | `test_uc06_b_n01_gap_g3_comparison_surfaces_signal_and_direction_risk_changes` | 需修改 | `SpecGap: signal-only revision comparison={'before_sha256': 'a57c...d7c', 'after_sha256': 'a57c...d7c', 'change_count': 0, 'truncated': False, 'lines': []}` | `apps/api/src/modules/research/artifacts.py:71-96` `compare`、`service.py:431` `_view` | 擴充差異結果納入 `signal_text`／方向／風險與結論變更，而非僅比對檔案本文 |
> | `G4` | UC-06-B-E01 | `test_uc06_b_e01_gap_g4_shared_upload_blocks_unredacted_customer_pii` | 缺 | `SpecGap: shared upload with synthetic PII accepted: status=201` | `apps/api/src/modules/research/artifacts.py:21-36` `check_file`、`service.py:565-580` `upload` | 共用研究庫上傳前加入去識別／客戶個資偵測，阻擋並回傳問題清單，保留原稿 |
> | `G5` | UC-06-C-N01 | `test_uc06_c_n01_gap_g5_return_requires_structured_issues_and_owner` | 缺 | `SpecGap: structured return issues rejected: status=422 code=RESEARCH_INPUT_INVALID` | `apps/api/src/modules/research/http.py:64-68` `Review`（`extra="forbid"`） | 支援結構化退修問題清單（問題類別、具體說明、負責對象）與保存。**C** |
> | `G6` | UC-06-C-E01 | `test_uc06_c_e01_gap_g6_unrelated_upload_keeps_unresolved_issue_open` | 需修改 | `SpecGap: v2 state=draft reviews=[] keys=[...] without carried-over unresolved issues` | `apps/api/src/modules/research/service.py:446-504` `_version`、`_scope_ready_for_publication` | 跨版本延續未解退修問題清單，並支援逐項回覆與核銷後才可放行。**C** |
> | `G7` | UC-06-C-E02 | `test_uc06_c_e02_gap_g7_reject_is_terminal_and_blocks_further_edits_or_approvals` | 需修改 | `SpecGap: version.state=changes_requested case.state=assigned allowed_upload=True reviewer_allowed_reviews=['professional']` | `apps/api/src/modules/report_signature/service.py:414`、`apps/api/src/modules/research/service.py` | 區分 `reject` 與 `request_changes`，讓不採用成為終態並停用續傳與覆核；新事實須另建引用新案 |
> | `G8` | UC-06-C-E02 | `test_uc06_c_e02_gap_g8_analyst_not_adopt_closes_case_and_stops_decision` | 缺 | `SpecGap: not_adopt.status=404 decision.state=handed_off` | `apps/api/src/modules/research/http.py`、`apps/api/src/modules/decision/service.py` | 提供分析師主動不採用命令，並同步通知／停止關聯決策案與衍生建議（須與 `UX5-DECISION` 協調）。**C** |
> | `G9` | UC-06-D-N01 | `test_uc06_d_n01_gap_g9_superseded_source_lists_changes_and_recovers_on_same_case` | 需修改 | `SpecGap: stale workbench keys=[...] source_needs_attention=True without replacement/diff details` | `workers/tasks/agora_review/consumer.py:140-156`、`apps/api/src/modules/research/service.py:421-444` | 保留取代來源的新候選編號與變更摘要，提供同案重新確認／接續新版操作。**C** |
> | `G10` | UC-06-D-N01 | `test_uc06_d_n01_gap_g10_workbench_surfaces_qualification_conflict_and_clears_prior_confirmation_on_takeover` | 需修改 | `SpecGap: conflict_surfaced=False (signer source_needs_attention=False, qualification_status=None) takeover_allowed_publication_scope=True` | `apps/api/src/modules/research/service.py:421-444, 478-504` `_view`、`_scope_ready_for_publication` | 工作區讀取本人資格／衝突阻擋狀態；改派接手時要求新負責人明確重新確認，不沿用前手範圍確認權。**C** |
> | `G11` | UC-06-D-E01 | `test_uc06_d_e01_gap_g11_assignment_rejects_conflicted_staff_and_exposes_pending_qualified_state` | 缺 | `SpecGap: conflicted analyst assignment accepted: status=200 state=assigned` | `apps/api/src/modules/agora_review/service.py:100-134` `assign_review_case`、`domain.py:179-187` | 指派時查核資格與利益衝突，無適任者時提供待合格人員／停止交付狀態並分離人員等待時間。**C** |

## 最新主線（`2e94ae10e62dfd48aa2bf3ff6a0bf4be040c53d3`）逐項重現結果

執行命令（修正前）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q --runxfail --tb=line \
  tests/modules/research/test_ux5_review_subflow_behavior.py -k gap_
```

退出碼：`1`（`11 failed, 8 deselected, 1 warning in 165.42s`；全部 11 項皆停在 `SpecGap`）：

| 編號 | 實際輸出（`2e94ae10`） | 能否在核准範圍內完整修正 |
| --- | --- | --- |
| `G1` | `SpecGap: return_to_source.status=404 revision_without_conv.status=422` | 否：需新增不經 Servant 對話的退回來源 HTTP 契約（`api/openapi.yaml`）並同步 `UX5-DECISION` |
| `G2` | `SpecGap: download audit_recorded=False (m06 3->3, m07 0->0) scope_exposed=False keys=[...]` | 否：`_view` 揭露 `downloadable_scope`／`download_scope` 需修改共用 OpenAPI 契約（`ResearchWorkbench` 為 `additionalProperties: false`） |
| `G3` | `SpecGap: signal-only revision comparison={'before_sha256': 'a57c70fe4963d491e04fe079a778639729294f68723e5a6de9521789c9531d7c', 'after_sha256': 'a57c70fe4963d491e04fe079a778639729294f68723e5a6de9521789c9531d7c', 'change_count': 0, 'truncated': False, 'lines': []}` | **是（選定）**：完全在 `research/artifacts.py`、`research/service.py` 內完成，不需動 OpenAPI 或其他模組 |
| `G4` | `SpecGap: shared upload with synthetic PII accepted: status=201` | 否：涉及個資偵測規則政策（未核定）與問題清單錯誤契約格式，不應以自訂正則門檻冒充正式合規政策 |
| `G5` | `SpecGap: structured return issues rejected: status=422 code=RESEARCH_INPUT_INVALID` | 否：需擴充 `ResearchWorkbenchReview` OpenAPI 契約 |
| `G6` | `SpecGap: v2 state=draft reviews=[] keys=[...] without carried-over unresolved issues` | 否：依賴 `G5` 結構化問題清單及 OpenAPI `ResearchWorkbenchVersion` 欄位 |
| `G7` | `SpecGap: version.state=changes_requested case.state=assigned allowed_upload=True reviewer_allowed_reviews=['professional']` | 否：`ReportVersion.state` OpenAPI enum 不含 `rejected`；且既有 `qa/test_ux_v4_research.py:299-307` 明文驗證 `reject` 後仍可另傳 `v2`，單改產品會違反既有契約與斷言 |
| `G8` | `SpecGap: not_adopt.status=404 decision.state=handed_off` | 否：需新增不採用路由並跨 `apps/api/src/modules/decision/service.py` 與 `UX5-DECISION` 協調 |
| `G9` | `SpecGap: stale workbench keys=[...] source_needs_attention=True without replacement/diff details` | 否：涉及 `workers/tasks/agora_review/consumer.py` 與 `ResearchWorkbench` OpenAPI 契約 |
| `G10` | `SpecGap: conflict_surfaced=False (signer source_needs_attention=False, qualification_status=None) takeover_allowed_publication_scope=True` | 否：工作區揭露 `qualification_status` 需修改 `ResearchWorkbench` OpenAPI 契約 |
| `G11` | `SpecGap: conflicted analyst assignment accepted: status=200 state=assigned` | 否：需跨人員資格／衝突狀態與指派契約協調 |

## 選定理由（`G3`）

對照 `docs/ux-v5/text/UC_06.txt`（`UC-06-B` 步驟 4：價格、方向、來源、風險及結論變更優先列出）、`docs/ux-v5/text/UC_07.txt`（`UC-07-A` 例外 1：簽署前內容版本改變須顯示哪些內容失效）與 `project/ux-v5-workpackets/UX5-RESEARCH.md`（`W02`），並依本卡優先順序核對：

1. 前順位缺口中：`G7` 受限於 `ReportVersion.state` OpenAPI enum 與既有 `qa/test_ux_v4_research.py:299-307` 行為；`G1`、`G2`、`G5`、`G6`、`G8`、`G9`、`G10`、`G11` 皆需變更共用 OpenAPI 契約（`api/openapi.yaml`、`additionalProperties: false`）或跨模組／worker；`G4` 涉及尚未核定的去識別與個資偵測政策。
2. `G3` 可在既核准的 `apps/api/src/modules/research/artifacts.py` 與 `apps/api/src/modules/research/service.py` 內完整修正，完全符合既有 OpenAPI `ResearchComparison` 與 `ResearchDiffLine` schema（無額外欄位、保留 `before_sha256`／`after_sha256` 檔案摘要語義）。
3. 同時可用同一 `compare` 路徑取代 `service.py` `upload()` 內原有的 `channel_texts[0]["body"] == body["signal_text"]` 判斷，消除雙路徑。

## 修正前最小反例（正式 HTTP 入口）

命令：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q --tb=short \
  tests/modules/research/test_ux5_recorded_gap_fix.py
```

退出碼：`1`

實際輸出：

```text
F                                                                        [100%]
=================================== FAILURES ===================================
____ test_g3_signal_only_revision_comparison_surfaces_channel_text_changes _____
tests/modules/research/test_ux5_recorded_gap_fix.py:41: in test_g3_signal_only_revision_comparison_surfaces_channel_text_changes
    assert comparison["change_count"] > 0, f"expected signal diff, got comparison={comparison}"
E   AssertionError: expected signal diff, got comparison={'before_sha256': 'a57c70fe4963d491e04fe079a778639729294f68723e5a6de9521789c9531d7c', 'after_sha256': 'a57c70fe4963d491e04fe079a778639729294f68723e5a6de9521789c9531d7c', 'change_count': 0, 'truncated': False, 'lines': []}
E   assert 0 > 0
1 failed, 1 warning in 34.03s
```

## 待核定治理政策（不自訂門檻）

依 `docs/18-decision-register.md`，下列事項維持**待核定**，本次修正不自訂正式值或門檻：

- `BIZ-SIG-01`：客戶／分析師正式簽署方法、憑證／電子簽章強度與供應商。
- `BIZ-RES-01`：各類報告必要覆核條件（含第二覆核適用條件）、報告有效期限、退修／調度 SLA 與 Persona pool 衝突政策。
