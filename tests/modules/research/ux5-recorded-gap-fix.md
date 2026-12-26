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

## 修正內容（單一 `compare` 路徑）

- `apps/api/src/modules/research/artifacts.py`：
  - 新增私有輔助函式 `_channel_lines` 與 `_diff_section`，擴充 `compare(..., before_channel_texts=(), after_channel_texts=())` 同時比對對客訊號（`channel_texts`）與報告本文。
  - 對客訊號行以 `[對客訊號 {channel}/{locale}] ` 標記呈現，並於 `NUMBER.findall` 與表格偵測時只評估原始本文（不受前綴影響）。
  - 訊號差異優先輸出於報告本文差異之前，避免超過 `MAX_CHANGES`（200）截斷時遺失對客變更；訊號行號自 `len(old_body)+1`／`len(new_body)+1` 起算，確保與本文 1-based 行號嚴格互斥且 `(before_line, after_line)` 鍵值唯一，完全符合既有 OpenAPI `ResearchComparison` 與 `ResearchDiffLine`（`additionalProperties: false`）及 `ResearchWorkbench.tsx` 渲染契約。
- `apps/api/src/modules/research/service.py`：
  - 新增 `_draft_channel_texts` 與 `_base_version`（支援 `adopt-source`、`set_publication_scope` 等共用同一 `report_asset_id` 情境，正確取得比較基準版本的 `channel_texts`）。
  - `_view` 呼叫單一 `compare` 並傳入 `before_channel_texts`／`after_channel_texts`。
  - 移除 `upload()` 內被取代的舊判斷 `v.report_content_sha256 == content_hash and v.channel_texts[0]["body"] == body["signal_text"]`，改以同一 `compare` 路徑判定 `409 RESEARCH_UNCHANGED`。
  - `_create_version()` 改用 `_draft_channel_texts`，避免重複定義草稿訊號結構。
- `tests/modules/research/test_ux5_review_subflow_behavior.py` 與 `tests/modules/research/ux5-review-subflow-behavior.md`：
  - 僅移除 `test_uc06_b_n01_gap_g3_comparison_surfaces_signal_and_direction_risk_changes` 之 `@product_gap("G3", ...)` 裝飾器並加註修正來源，保留函式名稱與全部斷言未放寬；同步更新 DEV-17 說明文件摘要、十案表與 `G3` 列（保留歷史 `--runxfail` 輸出）。
- `tests/modules/research/test_ux5_recorded_gap_fix.py`：
  - 保留原修正前失敗反例全部斷言並擴充終態／版本／稽核／副作用次數／`409 RESEARCH_UNCHANGED` 驗證；另新增多行 CSV 截斷優先序與 `publication-scope` 比較、越權／過期／冪等重播與衝突、簽署後僅改訊號另存不變動原稿／舊版／簽署證據與發布紀錄共 4 項測試。

## 修正後驗證命令與結果

全部於前景執行完成（環境 Python 3.12.3；未連線 PostgreSQL、未啟動開發伺服器／瀏覽器／Docker Compose）：

| 命令 | 退出碼 | 結果 | 略過項目 | 耗時 |
| --- | ---: | --- | --- | ---: |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs tests/modules/research/test_ux5_recorded_gap_fix.py` | 0 | `4 passed, 1 warning` | 0 | 79.42s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs tests/modules/research/test_ux5_review_subflow_behavior.py` | 0 | `9 passed, 10 xfailed, 1 warning` | 0 | 403.27s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs tests/modules/research` | 0 | `20 passed, 10 xfailed, 1 warning` | 0 | 513.67s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs tests/modules/agora_review` | 0 | `155 passed, 1 warning` | 0 | 390.21s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs tests/modules/report_signature` | 0 | `127 passed, 1 warning` | 0 | 300.23s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs qa/test_ux_v4_research.py qa/test_ux_v4_member_research.py` | 0 | `10 passed, 1 warning` | 0 | 229.95s |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | `1 passed, 48 deselected` | 0 | 56.19s |

靜態單一路徑與範圍核對：

- `grep -rn "channel_texts\|compare(" apps/api/src/modules/research/`：確認已無 `channel_texts[0]["body"] ==` 舊判斷，`_view` 與 `upload` 共用 `artifacts.compare`。
- `git diff --name-only 2e94ae10`：僅含以下 6 個核准檔案：
  - `apps/api/src/modules/research/artifacts.py`
  - `apps/api/src/modules/research/service.py`
  - `tests/modules/research/test_ux5_recorded_gap_fix.py`
  - `tests/modules/research/test_ux5_review_subflow_behavior.py`
  - `tests/modules/research/ux5-recorded-gap-fix.md`
  - `tests/modules/research/ux5-review-subflow-behavior.md`

註：各 pytest 執行僅出現 1 筆既有環境棄用警告（`StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated`）；`research`、`agora_review`、`report_signature` 三模組全套皆為 0 skipped（無既有略過項目）。

## 交付證據對照表（依 `AI_COLLABORATION_GUIDE.md` §0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 引用 DEV-17 缺口原文、主線重現結果與選定理由 | `tests/modules/research/ux5-review-subflow-behavior.md`（`ffdcb0d3`）；本檔前節 | `2e94ae10` 上 11 項 `SpecGap` 全數重現 → 選定唯一核准範圍內可完整修正且無未核定政策衝突之 `G3` | `pytest --runxfail -k gap_`（exit 1：`11 failed, 8 deselected`）；見本檔〈最新主線逐項重現結果〉與〈選定理由〉 | 其餘 `G1/G2/G4-G11` 保留於 `UX5-RESEARCH` 追蹤 |
| 選定缺口修正前自正式 HTTP 入口重現失敗 | `apps/api/src/modules/research/http.py`、`service.py` `_view`/`upload`、`artifacts.py` `compare` | `63ca0929`：`change_count=0, lines=[]` 失敗 → 修正後同測試通過 | 修正前 `pytest test_ux5_recorded_gap_fix.py`（exit 1，`1 failed`）；見本檔〈修正前最小反例〉 | 僅合成環境，不連外部服務 |
| 修正後同案通過並核對終態／版本／稽核／副作用 | `artifacts.py` `compare`/`_channel_lines`/`_diff_section`、`service.py` `_view`/`_base_version`/`upload`/`_draft_channel_texts` | `63ca0929` 失敗 → 候選版 `v2` 為 `draft`、`[2, 1]`、M07 稽核含 `create_report` 與兩筆 `create_report_version`、0 簽署請求、0 outbox、0 M08 發布、M06 稽核不變、`409 RESEARCH_UNCHANGED` | `pytest tests/modules/research/test_ux5_recorded_gap_fix.py`（exit 0，`4 passed, 0 skipped`） | hosted CI 待 PR 觸發 |
| 越權與過期版本遭拒、同命令重送不重複建資料 | `test_g3_negative_guards_unauthorized_stale_and_idempotency`（`service.py` `upload`/`_replay`） | `analyst-2` 404、`analyst-reviewer`/`platform-admin` 403、不外洩訊號文字；舊 `If-Match` 412、舊 `base_version_id` 409；同鍵重播 `201 Idempotency-Replayed: true` 零增量；異本文同鍵 409 | 同上（exit 0，`4 passed, 0 skipped`） | 無 |
| 原稿、舊版本及既有簽署證據保持不變 | `test_g3_signal_only_revision_preserves_source_prior_versions_and_signed_evidence` | 簽署發布 `v1` 後僅改訊號另存 `v2`：原稿與 `v1` 位元組、`v1` `channel_texts`/`status`/`signed_at`/`signed_file_sha256`/`bundle_manifest_sha256`、`signature_requests`、`publications` 與發布讀取 API 皆不變 | 同上（exit 0，`4 passed, 0 skipped`） | 使用假簽署供應商，非外部憑證 |
| 尚未核定政策標待核定且不自訂門檻 | `docs/18-decision-register.md`；本檔〈待核定治理政策〉 | 維持 `BIZ-SIG-01` 與 `BIZ-RES-01` 待核定，未新增任何自訂簽署方法／時效／覆核門檻 | 文件內容核對（不適用動態測試） | 待業務正式核定 |
| 移除被取代判斷與呼叫端，無新舊雙路徑 | `service.py` `upload()` 移除 `v.report_content_sha256 == content_hash and v.channel_texts[0]["body"] == body["signal_text"]`；`_create_version()` 共用 `_draft_channel_texts` | 舊判斷已移除，統一由 `artifacts.compare` 執行 | `grep -rn "channel_texts\|compare(" apps/api/src/modules/research/`（已核對無舊判斷） | `set_publication_scope` 內為正式樣板版號 `channel_texts` 建構，不屬比較判斷 |
| 三模組 Python 測試全套退出 0、新增零略過、另列既有略過 | `tests/modules/research`、`tests/modules/agora_review`、`tests/modules/report_signature` | `research`：`20 passed, 10 xfailed`；`agora_review`：`155 passed`；`report_signature`：`127 passed`；另 `qa/test_ux_v4_research.py` + `qa/test_ux_v4_member_research.py`：`10 passed`；`covers_all_storage`：`1 passed` | 全數退出 0，略過數皆為 0（無既有略過項目） | PostgreSQL 實機與瀏覽器不在本 VM 執行範圍 |
| 未放寬既有斷言且缺口標示與主線一致 | `tests/modules/research/test_ux5_review_subflow_behavior.py`、`ux5-review-subflow-behavior.md` | DEV-17 G3 測試僅移除 `@product_gap("G3", ...)` 並保留全部斷言；`9 passed, 10 xfailed`（無 xpass） | `pytest test_ux5_review_subflow_behavior.py`（exit 0，`9 passed, 10 xfailed, 0 skipped`） | 無 |
| 差異僅含核准範圍、同版 CI 與獨立審查 | 6 個核准檔案，未改 `apps/admin`、`api/`、`events/`、`app.py`、`registry.json`、`rbac-matrix.csv`、DB 提案與 `ci.yml` | 本地 `git diff --name-only 2e94ae10` 僅 6 檔 | PR 建立後由 GitHub CI 執行同版檢查，並交 `Antigravity2` 獨審 | hosted CI 與獨立審查待 PR 觸發後完成 |

## 接回母卡 `UX5-RESEARCH` 之剩餘缺口

本次僅修正 `G3`（接回 `UX5-RESEARCH` 第 2 節 `UX5-RESEARCH-W02`）。下列 10 項仍未解，維持 strict xfail 並交回 `UX5-RESEARCH` 後續排程與契約協調：

- `G1`（W01，需 OpenAPI 與 `UX5-DECISION` 協調）、`G2`（W02，需 OpenAPI `downloadable_scope`）、`G4`（W02，待去識別／個資合規政策核定）
- `G5`、`G6`（W06，需 OpenAPI 結構化退修問題清單）、`G7`（W06，受限 `ReportVersion.state` enum 與既有 `qa/test_ux_v4_research.py`）、`G8`（W06，需 `UX5-DECISION` 協調）
- `G9`、`G10`、`G11`（W03／W04／W06，需 `consumer.py` 與 OpenAPI／人員指派契約協調）

`apps/admin/src/screens/research.tsx`（S06／S07 畫面）、`UX5-DECISION` 相依與全部外部驗收均保留在母卡 `UX5-RESEARCH`。
