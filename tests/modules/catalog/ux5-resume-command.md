# UX5-CATALOG-DEV-12｜模型目錄暫停後的有條件恢復命令

- 母卡：[UX5-CATALOG](../../../project/ux-v5-workpackets/UX5-CATALOG.md)（原交付、差異表、畫面證據及兩項驗收鍵全部保留）
- 接回位置：`PortfolioCatalogService.confirm_resume_risk`、`PortfolioCatalogService.resume`（[service.py](../../../apps/api/src/modules/catalog/service.py)）與 `evaluate_resume_command`、`restored_state_for_paused`（[resume_readiness.py](../../../apps/api/src/modules/catalog/resume_readiness.py)）；待 `UX5-FOUNDATION-DEV-2` 釋出 screens 後由母卡接回 S02.1 與 S02.2。
- 契約提案：[resume-command-contract.md](../../../database/proposals/ux-v5/catalog/resume-command-contract.md)
- Owner / Reviewer：`Claude`（自 `Antigravity2` 接手）/ `Claude2`
- 分支：`claude/ux5-catalog-dev-12`，自 `antigravity2/ux5-catalog-dev-12` 的 `8e844fc791020147203083a9a20a9089ffbbda6a` 快轉續作，原四筆提交未改寫（基準 `origin/dev@15bf3d69547b0d04b290e814fb66cfdfb431e126`，已確認包含 `15bf3d69`）

## 一、缺口核對與可重現失敗案例

開工時核對 `apps/api/src/modules/catalog/service.py`、`resume_readiness.py` 與 `tests/modules/catalog/test_ux5_resume_readiness.py`，確認 `15bf3d69` 只有唯讀 `check_resume_readiness`：`_transition` 無離開 `paused` 的路徑，`_allowed_actions` 對暫停紀錄回 `[]`，亦無 `resume` 命令。

先於 `02917b9297198487ee3594a66a4745513eb0a698` 提交可重現的失敗案例 `test_paused_listing_has_no_resume_command_gap`（僅新增測試檔，產品碼與基準 `15bf3d69` 相同）：

```bash
VENV_PY="${VENV_PY:-.venv/bin/python}"
PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q tests/modules/catalog/test_ux5_resume_command.py
```

結果（exit 1）：

```text
E       AttributeError: 'PortfolioCatalogService' object has no attribute 'resume'
tests/modules/catalog/test_ux5_resume_command.py:111: AttributeError
1 failed, 1 warning in 0.84s
```

（確認 `detail["listing_state"] == "paused"`、`detail["allowed_actions"] == []`，以及 `service.review(..., action="resume")` 被 `ValidationError` 拒絕，並無 fixture 或 import 錯誤。）

## 二、逐項修復與驗證矩陣（AI_COLLABORATION_GUIDE §0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 基準失敗案例：paused 模型沒有恢復命令 | [service.py](../../../apps/api/src/modules/catalog/service.py) 新增 `resume` / `confirm_resume_risk`；[resume_readiness.py](../../../apps/api/src/modules/catalog/resume_readiness.py) 新增 `evaluate_resume_command` / `restored_state_for_paused` | `02917b92`：`AttributeError`（1 failed）→ 實作後 `test_ux5_resume_command.py` 54 passed, 0 skipped | 見第三節（本機 venv Python 3.12） | 未含 HTTP 路由與畫面 |
| 同一原子交易內重核 DEV-11 恢復條件，風險未釐清／來源過期／關聯不完整／查詢失敗維持 paused 且不產事件 | `evaluate_resume_command` 直接消費 `project_resume_readiness(...)`；`resume` 在 Check 1（鎖前）、Check 2（鎖後）、Check 3（`atomic` 內）三重核對 | `test_unmet_readiness_conditions_*`（9 案）、`test_service_link_failures_*`（7 案）、`test_unwired_service_link_port_*`、`test_service_link_valid_until_expiring_before_commit_*`、`test_freshness_window_expiring_before_commit_*`、`test_newer_*`（3 案）全數通過 | 同上；零 outbox 成功事件、維持 `paused`、不洩漏供應端私有訊息 | 服務關聯為合成 fake port；正式政策 TTL 與展示權利核定待決（`docs/18-decision-register.md`） |
| 要求有效角色、`If-Match` 版本與 `Idempotency-Key`；缺版／過期／無權拒絕；同鍵同內容重送回原收據、同鍵異內容回衝突 | `_require_resume`、`_require_expected_version`、`_require_idempotency_key`、`_replay`（在 Check 1/2/3 均優先檢查） | `test_resume_unauthorized_*`（7 案）、`test_confirm_resume_risk_unauthorized_*`（5 案）、`test_resume_provider_denial_*`、`test_cross_tenant_resume_*`、`test_resume_preconditions_*`、`test_resume_idempotency_replay_and_payload_mismatch` 全數通過 | 同上；無權者留拒絕稽核且不呼叫關聯來源 | 正式身分解析目前不核發 `catalog:service_impact:read` scope，須由平台整合核定 |
| 鎖外查詢與競態保護，且未曾核准版本不公開、已有較新核准版不讓舊版重新上架 | `resume` 於鎖外呼叫 `_read_service_links`；`restored_state_for_paused` 狀態機重放決定恢復狀態 | `test_service_link_lookup_does_not_hold_catalog_lock`、`test_change_during_service_link_lookup_*`（3 案）、`test_change_between_check2_and_check3_atomic_*`、`test_never_approved_revision_*`（3 案）、`test_multi_cycle_pause_confirm_resume_*`、`test_newer_approved_version_*` 全數通過 | 同上；`acquired == [True]` 證明鎖未被持有 | 僅在 `CatalogRepository` 記憶體鎖驗證；PG 整合待 steward 更新 `002` 與 `postgres_repository.py` |
| 只恢復指定模型與已核對服務範圍，模型 B 不受影響，終止／退訂列為不可恢復，不補發過時訊號 | `_resolve_resume_scope` 驗證有效服務集合、排除名單與 `replay_stale_signals=False`；事件 payload 不含會員 PII | `test_resuming_model_a_does_not_affect_model_b`、`test_service_scope_validation_and_empty_service_set`、`test_approved_listing_confirm_risk_then_resume_restores_public_state` 全數通過 | 同上；`non_resumable_services` 標示 `resumable=False`、`replay_stale_signals=False` | 契約終止／會員退訂狀態由外部／契約模組確認，目前由測試替身與請求名單表達 |
| 狀態、審查、稽核與 outbox 同筆提交，中途失敗全部回滾，原暫停原因與歷史審查保留 | `PortfolioCatalogService.resume` 與 `confirm_resume_risk` 全程在 `self.repository.atomic` 內寫入 | `test_mid_transaction_failure_rolls_back_resume_completely`、`test_mid_transaction_failure_rolls_back_confirm_resume_risk_completely` 通過；`reviews[3] == pause_review` | 同上；`snapshot() == before` 完整回滾 | PostgreSQL 端 `action='resume'` 須先更新 `M05/002` CHECK 約束與 `postgres_repository.py` 前綴 |
| `tests/modules/catalog` 與 `qa/test_ux_v4_catalog.py` 全部通過、新增案例零略過 | 未破壞 DEV-11 的 44 案與 `qa/test_ux_v4_catalog.py`（`allowed_actions` 對 `paused` 仍維持 `[]`） | 基準（`15bf3d69`）：168 passed, 0 failed, 0 skipped → 本版（`c03dff60`）：222 passed, 0 failed, 0 skipped | 本機 venv + 4 支 validate scripts 全退出 0 | 同版託管 CI 與 `Claude2` 獨審待 handoff 後收錄 |

## 三、執行指令與實際結果

環境：repo `.venv`（Python 3.12），pgserver PostgreSQL 16.2（既有 PG 案例），全部使用合成資料與 fake provider。

```bash
VENV_PY="${VENV_PY:-.venv/bin/python}"

# 基準回歸（15bf3d69）
PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q tests/modules/catalog qa/test_ux_v4_catalog.py
# -> 168 passed, 2 warnings in 275.21s (exit 0)

# 本子卡失敗重現（02917b92）
PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q tests/modules/catalog/test_ux5_resume_command.py
# -> 1 failed, 1 warning in 0.84s (exit 1; AttributeError on resume)

# 本子卡專測（實作完成後）
PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q tests/modules/catalog/test_ux5_resume_command.py
# -> 54 passed, 1 warning in 2.28s (exit 0; 0 skipped)
# 最終全量回歸（c03dff60）
PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q tests/modules/catalog qa/test_ux_v4_catalog.py
# -> 222 passed, 2 warnings in 208.09s (0:03:28) (exit 0; 0 failed, 0 skipped; 含 DEV-9 PG 10+27+2 案、DEV-10 PG 10 案與本子卡新增 54 案)

# Repository 驗證腳本（均 exit 0）
"$VENV_PY" scripts/validate_docs.py
# -> PASS documentation: 14 parallel modules, 240 API operations traced, 224 acceptance cases, 182 trace rows
"$VENV_PY" scripts/validate_contracts.py
# -> {"status": "passed", "modules": 14, "operations": 240, "schemas": 407, "event_contracts": 64, "positive_schema_cases": 447, "negative_schema_cases": 475}
"$VENV_PY" scripts/validate_sql.py
# -> PASS SQL syntax: 14 files, 2819 top-level statements; runtime/RLS not implied
"$VENV_PY" scripts/check_public_repository.py
# -> PASS targeted public-repository checks: 2191 files; no claim of comprehensive secret/PII scanning
```

> 註：開發過程中首次執行 54 案時有 11 案因測試替身 `SyntheticLinks` 每次呼叫都以推進後的 `clock.now` 重算 `observed_at`／`valid_until`，導致 `preview_sha256` 與查詢時不一致而拋出 `StaleVersionError`（證明 `service_impact_sha256` 確實偵測到關聯窗口變動）；將替身改為固定快照窗口後 54 案全通。

## 四、接手複核（Claude）

第一至三節是原作者在 `c03dff60` 的紀錄。接手後逐檔複核，在 `8e844fc7` 的產品碼上重現四項缺陷，失敗案例提交於 `51649153f1406712746198b3b9c6c7b3395037b2`，修正提交於 `72dd2d4b14e61bcf6b5b5f4cd9e319bafc1d11ad`。

| 缺陷 | 舊版結果 | 修正 | 案例 |
| --- | --- | --- | --- |
| `confirm_resume_risk` 對已登錄的 `portfolio.catalog_research_verified` 1.0.0 多送 `pause_review_id`，違反封閉的 payload 結構 | `Additional properties are not allowed` | 移除該欄位，事件符合登錄結構 | `test_confirm_resume_risk_event_matches_the_registered_schema` |
| 已核准版本選擇 `new_subscriptions="keep_paused"` 仍恢復為 `approved` 並重新對客公開 | 未拒絕 | 以 `catalog_resume_scope_unsupported` 拒絕，維持 `paused` | `test_approved_listing_cannot_be_published_with_new_subscriptions_kept_paused` |
| `resume_scope` 欄位為陣列或物件時拋出 `TypeError` | 4 案失敗 | 回 `ValidationError` | `test_malformed_resume_scope_is_a_validation_error`（8 案） |
| 已列入排除名單的待簽申辦同時出現在 `deferred_application_refs`，且標為不在關聯內 | `False is True` | 只列一次，並標為在關聯內 | `test_excluded_pending_application_is_not_also_deferred` |

`confirm_resume_risk` 原本複製了一份 DEV-11 的隔離與新修訂判讀，現改為直接讀 `project_resume_readiness` 的結果，行為不變。

另補原本缺少的驗證：`confirm_resume_risk` 的版本、冪等重送與異內容衝突；兩個命令在稽核、事件、回應各步驟寫入後才失敗的回滾（6 案）；恢復成立時仍未滿足的 DEV-11 條件清單；PostgreSQL 現況。

PostgreSQL 現況以正式 migration、提案 schema 與 `PostgresCatalogRepository` 執行：`confirm_resume_risk` 以 `catalog_state_not_storable` 拒絕，`resume` 以 `catalog_persistence_rejected` 拒絕，六張表的列數都不變。**因此兩個命令目前在 PostgreSQL 上不能成功**，須先套用契約第六節。另以未提交的探測，在拋棄式資料庫放寬 CHECK 並放寬收據讀取條件，確認、恢復與兩者的重送全程可行。探測只供整合參考，不是驗收證據。

| 命令（`PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q ...`） | 版本 | 結果 |
| --- | --- | --- |
| `tests/modules/catalog/test_ux5_resume_command.py` | `51649153`（舊產品碼） | 7 failed, 67 passed, 0 skipped |
| 同上 | `72dd2d4b` | 74 passed, 0 failed, 0 skipped |
| `tests/modules/catalog qa/test_ux_v4_catalog.py` | `72dd2d4b` | 242 passed, 0 failed, 0 skipped，exit 0 |
| 四支驗證腳本（同第三節） | `72dd2d4b` 加契約文件修改 | 全部 exit 0 |

第一節的原始失敗案例未由接手者重跑，只核對 `02917b92` 的 `apps/` 與基準相同，且 `service.py` 沒有這兩個命令。

請獨審與母卡判定：DEV-11 的 `product_review` 在本命令不阻擋恢復，原因與替代做法見契約第三節的十項條件表。來源恢復、新鮮度與展示權利只檢查有引用值，不驗證引用內容。

## 五、未驗項目與外部限制

- **寫入範圍界線**：本子卡未改 `http.py`、OpenAPI、事件登錄、`postgres_repository.py`、SQL migration、`config/rbac-matrix.csv` 或 `apps/admin/` screens/tests；差異需求集中於 [resume-command-contract.md](../../../database/proposals/ux-v5/catalog/resume-command-contract.md)。
- **模擬範圍**：所有資料、身分、快照與 `ServiceLinkPort` 皆為合成替身；不代表外部 Pantheon 或正式契約模組驗收通過。
- **PostgreSQL 持久化**：目前行為見第四節；新 `action="resume"` 與 `confirm_resume_risk:`／`resume_portfolio_catalog:` 收據前綴待 steward 更新 `database/proposals/M05/002_portfolio_catalog.sql` 與 `postgres_repository.py`。
- **母卡保留項目**：`UX5-CATALOG` 的差異表、S02.1／S02.2 畫面證據、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均保留待母卡整合（並待 `UX5-FOUNDATION-DEV-2` 釋出 screens）。
- **待審／待 CI**：本候選交 `Claude2` 獨審與同版 hosted CI。
