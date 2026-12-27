# UX5-MEMBER-DEV-13 完整接合與跨模組驗證紀錄

本文件記錄 [UX5-MEMBER](../../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的獨立開發分支 `antigravity2/ux5-member-dev-13` 交付內容、共用接合包 [`complete-flow.patch`](complete-flow.patch) 清單、隔離重建驗證結果，以及保留予 steward 與母卡的限制事項。

> [!IMPORTANT]
> **`complete-flow.patch` 為待 steward 接入之共用接合包，不代表正式整合已完成或供應商契約通過。** 本交付未直接修改 `write_scopes` 以外之共用檔、API 產物、`synthetic_projections.py`、`screens/`、其他領域模組或主 migration；母卡 `UX5-MEMBER` 對 `UX5-RESEARCH` 之相依及 `operational_acceptance_sha`、`ux_v5_acceptance_report` 義務維持保留。

## 1. 版本與基準核對

| 項目 | 值 |
| --- | --- |
| Task ID | `UX5-MEMBER-DEV-13` |
| Owner / Reviewer | `Antigravity2` / `Codex` |
| 任務基準（Base SHA） | `origin/dev@5be3f5a444ff74f5df0a9fc0d9a275f8443db629` |
| 工作分支 | `antigravity2/ux5-member-dev-13` |
| 期間 `origin/dev` 前進（未併入，基準保持鎖定） | `a301d025`（UX5-SERVICE #652）、`d24e683b`（scratch PG cleanup #648）、`423b9079`（orchestrator CI source check #650） |
| `complete-flow.patch` 檔案數 | 15 檔（與 44 檔 `write_scopes` **零重疊**） |
| `complete-flow.patch` SHA-256 | `0aca2fb3dd7a7c48c376986031fb927e0e60cff63e43d6c7d1cf0664d08219ab` |
| `git apply --check`（裸 `origin/dev@5be3f5a4`） | **OK**（exit 0） |
| 隔離重建套用後樹雜湊（`git write-tree`） | `809f9bae42d9ef2e97ab5622132ed02fd5f3fe29`（含最後 worker/consumer 撤回零讀取修正） |
| 最終候選 HEAD SHA / PR | 依 PR head 與 Supervisor handoff 記錄（`git rev-parse HEAD` == 遠端分支 == PR head） |

## 2. `complete-flow.patch` 共用接合清單（15 檔，待 steward 接入）

| 檔案 | 對應缺口 | 角色／正式呼叫端與契約差異 |
| --- | --- | --- |
| `api/build_contracts.py` | G1, G6, G8, G13, G16, G18, G21 | 擴大 `member_workspace_roles` 納入 `contract_operator`/`contract_supervisor`；擴充 `MEMBER_PURPOSES`（`internal_business_analysis`，`maxItems=3`）；新增工作區狀態 `mapping_pending`/`reference_confirmed`/`source_conflict` 與 `allowed_actions` 四項；`MemberPortfolioDecision` 新增可選送達欄位（`delivery_id`/`delivery_state`/`accepted_at`/`delivered_at`/`read_at`） |
| `api/openapi.yaml` | 同上 | 由 `api/build_contracts.py` 重新產生，`check_contract_generator_parity.py` 通過 |
| `api/operation-catalog.json` | G1 | 由 `api/build_contracts.py` 重新產生，`list`/`get_member_portfolio_workspace` 角色同步 |
| `apps/admin/src/screens/onboarding.tsx` | G1 | `EntitlementsScreen` 允許 `contract_operator`/`contract_supervisor` 進入 `MemberPortfolioScreen`（僅見遮罩啟用狀態） |
| `apps/api/src/longhao_platform/synthetic_projections.py` | G9, G10, G12 | 於 `EARLY_PROJECTIONS["publication.created"]` 新增 `project_publication_to_member_portfolio`；於 `PROJECTIONS["member_portfolio.changed"]` 新增 `project_member_portfolio_changed` |
| `apps/api/src/modules/analytics/domain.py` | G20 | 新增 `dedicated_activation_time`、`dedicated_data_coverage_rate`、`consent_withdrawal_enforcement_time` 三項指標定義（待核定口徑，單一來源） |
| `apps/api/src/modules/analytics/module_facts.py` | G20 | 新增 `_dedicated_member_metric`，唯讀 M02 `member_portfolio_service`，禁止建立第二套分析來源 |
| `apps/api/src/modules/compliance/entrypoints.py` | G6, G18, G21 | `_DISPLAY` 納入 `list_member_external_reference_requests`、`list_member_data_requests`、`list_member_execution_discrepancies` |
| `apps/api/src/modules/contracts_entitlements/plugin.py` | G9, G10, G12, G13, G15, G21 | 注入 `SyntheticExecutionEvidenceAdapter`、`SyntheticExternalReferenceAdapter`、`SyntheticDeliveryStageAdapter`；掛載 `MemberPortfolioEventConsumer`（`publication.created` / `member_portfolio.changed`）、`M02.member_portfolio_outbox` 排空作業、`M02.member_reference_reconcile`、`M02.member_source_freshness`；註冊 `/member-portfolio-remaining-reviews` 與 `WorkItemSource("member_portfolio_remaining_service")`（`FastAPIRequest` 置於模組頂層）；M02 撤回交接以決定性 UUID5 註冊至 M14 `privacy.originals.register_member_request` |
| `apps/api/src/modules/decision/member_portfolio.py` | G23 | `MemberPortfolioBinding` 新增 `source_as_of`；`versions()` 輸出 `source_snapshot_id` 與 `source_as_of` |
| `apps/api/src/modules/decision/repository.py` | G7, G11, G12, G13, G15, G23 | `_binding_to_json` / `_binding_from_json` 正確序列化／反序列化 `source_as_of` |
| `apps/api/src/modules/decision/service.py` | G7, G11 | `_view()` 讀取當下來源狀態標示 `source_block`（不須先操作案件）、凍結移交動作；當 `explain_exclusions` 可用時輸出 `excluded_research` |
| `apps/api/src/modules/decision/synthetic.py` | G23 | `SyntheticMemberPortfolioLookup` 透傳 `source_as_of` |
| `apps/api/src/modules/recovery/synthetic.py` | G10 | `SyntheticGovernance.register_member_request(uid, kind="delete")` 顯式登記 M02 撤回／刪除交接案件（不放寬 `Duties.allowed`） |
| `apps/api/src/modules/service_cases/service.py` | G14 | `_authorize_case_create` 允許 `member_portfolio_advisor` 建立明確專業問題之服務後續案件 |

**Migration 提案差異**：本卡直接修改 `database/proposals/ux-v5/member/portfolio-persistence.sql`（未修改 `database/migrations/` 主遷移），擴充 `scopes` CHECK、新增 `source_conflict jsonb`、`contract.member_portfolio_agent_claim`（`PRIMARY KEY (tenant_id, agent_ref)` 跨會員並行唯一性）與三張強制 RLS append-only 歷史表（`member_portfolio_reference_request`、`member_portfolio_data_request`、`member_portfolio_discrepancy`）。PostgreSQL 16.2 實測 **27 passed, 0 failed**。

## 3. 跨工作流對照與草稿回收

1. **G20 與 `UX5-KPI-DEV-26` 對照**：唯讀比對 `antigravity2/ux5-kpi-dev-26` 分支對 `apps/api/src/modules/analytics/` 之修改（3,788 行新增，含 `domain.py`、`module_facts.py` 等）。本卡未直接修改 `analytics/`，僅於 `complete-flow.patch` 定義由 M02 `member_portfolio_service` 單一權威來源推導的三項指標，待 KPI steward 併入時統一收納至同一條分析來源，不另造第二套分析來源。
2. **G11／G23 與 `UX5-RESEARCH` 對照**：唯讀比對 `antigravity/ux5-research` 分支，`git diff --stat 5be3f5a4..antigravity/ux5-research -- apps/api/src/modules/decision/` 輸出為空，無直接衝突；本卡 `decision/` 變更全數集中於 `complete-flow.patch`。
3. **`.artifacts/ux5-handoff-1227-13/member/` 草稿核對與保留**：基準 `5be3f5a4` 尚未含 `member.patch` 之 `_visible_record` 讀後重查修補。本卡於 `apps/api/src/modules/member_portfolio/service.py` 採納 `_visible_record` 讀中重查邏輯並補齊 6 筆回歸測試（見 `test_ux5_recorded_gap_fix.py`），原始草稿目錄 `.artifacts/ux5-handoff-1227-13/member/` 全數保留未動。

## 4. `AI_COLLABORATION_GUIDE.md` §0.7 交付品質檢核表

| 檢核項 | 狀態 | 證據與說明 |
| --- | --- | --- |
| 以正式入口重現並修復（不寫死假資料或繞過權限） | 已驗證 | 基準 `5be3f5a4` 實跑重現 G1–G3、G6–G23 全數停於 `SpecGap`；修復後經正式 HTTP、worker、consumer、PG store 與 React UI 驗證 |
| 授權、版本、冪等與 audit/outbox 原子性 | 已驗證 | 新命令全數經 `CommandBus`、`If-Match`、`Idempotency-Key` 與 audit/outbox；`test_ux5_member_postgres_store.py` 27/27（含跨會員並行 `agent_claim` 唯一性與三張新表重啟保留） |
| 撤回／首次拒絕／部分撤回零回溯 | 已驗證 | `test_uc09_a_e01`、`test_uc09_c_n01`、`test_partial_withdrawal_regrant_and_suspension_do_not_reenable_old_source`、`qa/test_ux_v4_member_portfolio.py::test_owner_can_discover_and_withdraw_without_service_reads` |
| 用途隔離（`service` vs `internal_business_analysis`） | 已驗證 | `service.py` fail-closed 檢查工作區 `COMMERCIAL` 授權與 provider 雙重許可；`_analysis_authorized_at` 僅在連續持有同一 `analysis_grant_id` 與 `ANALYSIS`／`REPORTING` 時保留起始時點；撤回 `REPORTING` 立即重置 |
| 外部參照未知恢復（只查原請求、防重複、錯戶拒絕） | 已驗證 | `SyntheticExternalReferenceAdapter` 驗證回執遺失 → `mapping_pending` → 擋二次建立（409）→ 僅查原請求 → `reference_confirmed`（`create_calls=1, query_calls=1`） |
| 無雙讀／無備用實作 | 已驗證 | `_status`／`_latest_reference_requests`／`_visible_record` 均為單一判斷路徑；撤回零資格讀取由 `consumer.py` 與 `tasks.py` 直接消除 |
| OpenAPI v4 相容性 | 已驗證 | Branch HEAD 上可選 UX5 欄位為空時省略，保持未修改 `api/openapi.yaml` 嚴格相容；隔離副本套用更新契約後 `check_contract_generator_parity.py` 與 `validate_contracts.py` 皆 PASS |
| 隔離重建驗證（42/42 subflow + QA v4 + contracts + tsc + node） | 已驗證 | 詳見第 5 節；`complete-flow.patch` 乾淨套用於 `origin/dev@5be3f5a4` |
| 公開倉庫衛生與差異檢查 | 待本提交執行紀錄 | `git diff --check` PASS；`scripts/check_public_repository.py` 於乾淨 `git archive HEAD` 匯出驗證（排除環境預置 `apps/admin/node_modules`） |

## 5. 隔離重建副本實跑摘要

重建步驟：`git clone --shared` 切至 `5be3f5a4` → `git apply --check complete-flow.patch` → 疊加本卡修改與 `workers/tasks/member_portfolio/` → 套用 `complete-flow.patch` → 記錄 `CLEAN_ROOM_TREE=809f9bae42d9ef2e97ab5622132ed02fd5f3fe29`。

- 跨模組缺口 10 項（11 例）＋ G21（`--runxfail`，含 G7×2、G9、G10、G11、G12、G13、G14、G15、G21、G23）：**11 passed, 0 failed**（59.62s）
- 其餘 31 例（含 G20 與 `uc10_c_e02`；`uc10_c_e02` 修正 `_analysis_authorized_at` 後單獨重跑 **1 passed, 4.09s**）：**31 passed, 0 failed**（合計 **42/42**）
- 修正 worker/consumer 撤回零讀取後重驗（tree `809f9bae42d9ef2e97ab5622132ed02fd5f3fe29`）：
  - `qa/test_ux_v4_member_portfolio.py qa/test_ux_v4_member_research.py`：**10 passed, 0 failed, 0 errors**（43.51s）
  - G9／G10／G21 回歸（`--runxfail`）：**3 passed, 0 failed**（12.69s）
  - `scripts/check_contract_generator_parity.py`：**PASS**
  - `scripts/validate_contracts.py`：**PASS**（14 模組、321 operations、627 schemas、76 events、584 positive、597 negative）
  - `tsc --project apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null`：**PASS**
- 暫存驗證目錄 `/tmp/ux5-member-patch-*` 與 `/tmp/ux5-member-verify-*` 已全部清理。

## 6. 治理限制、VM 限制與母卡保留事項

1. **未核定政策維持 `TBD`**：資料新鮮度門檻、來源矛盾核定角色、報酬率計算方法（`return_method_status="TBD"`）、商業分析用途政策文字與適用範圍、專屬 KPI 分母與正式啟用條件均缺具名業務／治理核定，本交付僅提供可配置策略與正反測試，不得宣稱已核准上線。
2. **外部系統與 LLM 邊界**：未修改 Pantheon、LegendFlow 或 Agora/Servant；所有外部 provider（對帳單、外部參照、交付回執、身分）均為合成 adapter，mock 通過不等於真實供應商通過。LLM 不簽署研究、不行使發布權限。
3. **VM 瀏覽器限制**：本 VM 規範禁止啟動 `pnpm dev`、`pnpm exec playwright`、`playwright test` 或 `docker compose`。S09.1、S09.2、S10.1、S10.2 之 **1440×900 繁體中文實機瀏覽器截圖與視覺驗收**列為環境限制，保留予母卡 `UX5-MEMBER`；本卡已以真實 `App` + JSDOM（1440×900 viewport、繁體中文文案、正負向互動與 `styles.css` `design/tokens.json` CSS 變數靜態稽核）完成離線驗證（`139 passed, 0 failed, 0 skipped`）。
4. **母卡義務保留**：`UX5-MEMBER` 既有對 `UX5-RESEARCH` 之相依、`operational_acceptance_sha`（合併後同版實測與原生登錄）與 `ux_v5_acceptance_report`（正式整合後獨立驗收）完整保留，本開發卡不代填或代行關閉。
