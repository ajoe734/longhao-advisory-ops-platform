# M13 實作追蹤

| REQ / UAT | operation / domain | 實際測試 |
|---|---|---|
| REQ-M13-001 / UAT-M13-001 | create_service_case, add_case_interaction, SLA timestamps unchanged | `test_uat_m13_001_cross_channel_case_keeps_single_sla_timeline` |
| REQ-M13-002 / UAT-M13-002 | add_case_interaction idempotency replay | `test_uat_m13_002_duplicate_provider_message_creates_one_interaction` |
| REQ-M13-003 / UAT-M13-003 | get_service_case unlinked-case field masking | `test_uat_m13_003_unverified_case_hides_contract_and_payment_links` |
| REQ-M13-004 / UAT-M13-004 | draft/get draft/approve/send/get response/receive receipt | `test_uat_m13_004_draft_requires_approval_before_send_and_tracks_real_status` |
| REQ-M13-005 / UAT-M13-005 | draft_service_response requires_human + escalate_service_case(analyst) | `test_uat_m13_005_investment_question_routes_to_analyst_not_adhoc_advice` |
| REQ-M13-006 / UAT-M13-006 | escalate_service_case(finance) + no approve/execute method | `test_uat_m13_006_refund_request_cannot_be_approved_or_executed_by_service_agent` |
| REQ-M13-007 / UAT-M13-007 | escalate_service_case(complaint) + SuppressionJobRunner | `test_uat_m13_007_major_complaint_suppresses_marketing_without_blocking_service` |
| REQ-M13-008 / UAT-M13-008 | escalate/assign preserve SLA due dates; clock advance | `test_uat_m13_008_waiting_internal_does_not_reset_sla_clock` |
| REQ-M13-009 / UAT-M13-009 | escalate_service_case(compliance) hides content; draft blocked | `test_uat_m13_009_aml_handoff_does_not_copy_content_into_timeline_or_llm` |
| REQ-M13-010 / UAT-M13-010 | resolve_service_case 422 then success + CaseResolution evidence | `test_uat_m13_010_resolution_requires_evidence_and_keeps_delivery_status_separate` |
| REQ-M13-011 / UAT-M13-011 | reopen_service_case preserves resolution + SLA dates | `test_uat_m13_011_reopen_preserves_original_resolution_history` |
| REQ-M13-012 / UAT-M13-012 | assign/resolve vs ownership.assignment_changed projection | `test_uat_m13_012_case_owner_change_does_not_move_maintenance_ownership` |

| GAP-M13-CASE-TIMELINE | `list_case_interactions` / `list_case_responses`: ordered cursor pages, internal draft/approval/dispatch visibility, customer-safe projections | `test_m13_case_timeline.py` |

## GAP-M13-CASE-TIMELINE 修復與驗證證據

本輪退修基線為 reviewer 退回的候選
`95af0fd9ac59a681cdd74b7bcc3e6795e8bf1a5c`；最終候選 SHA 以同一輪
`ai-status.sh handoff` 的 machine-truth 記錄為準，避免在 Git commit 內嵌
無法自我指涉的 commit SHA。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| UI-27 無法讀取互動／回覆時間軸；需 cursor 分頁與依時間排序 | `service.py`: `list_case_interactions`／`list_case_responses`；`http.py`: `ROUTES`／dispatch；`api/openapi.yaml`: 兩個 GET operation 與 page schema；`test_m13_case_timeline.py`: supervisor 的 response `cursor`／`limit`／固定 `as_of` 分頁 | `origin/dev` 靜態檢索沒有 `list_case_interactions`／`list_case_responses` operation；修正版以正式 `M13Controller.handle` 和 service query 驗證跨通路互動及 draft→approval→dispatch 時序、`limit`／`next_cursor`，且 supervisor 的三頁 response timeline 與 `as_of` 截止頁一致 | `python3 -m pytest tests/modules/service_cases/test_m13_case_timeline.py tests/modules/service_cases/test_m13_contract_worker_http.py -q` → exit 0，21 passed（Python 3.12.3）；完整 module 檢查見下 | 未啟動 UI／browser：本 task 只負責後端和契約，且 VM 禁止啟動 preview/browser server；管理介面由 PR #33 另行整合 |
| F1 security：未授權 non-customer 以存在／不存在 `case_id` 得到 403／404，可枚舉案件 | `service.py`: 兩個 timeline query 在 `_stored_case` 前呼叫 `_authorize_case_timeline_principal`；customer 保持 `_authorize_case_timeline_reader` → `_authorize_case_actor` 的 NotFound 歸屬檢查；`test_m13_case_timeline.py`: `test_timeline_reads_deny_unauthorized_noncustomers_before_case_lookup` | 基線 `95af0fd`：正式 `M13Controller.handle` 對存在 case 回 403、隨機 UUID 回 404（最小重現失敗：`AssertionError: assert 403 == 404`）。修正版：platform_admin、無權 staff、service principal 對兩種 ID 與兩個讀取 endpoint 皆為 403/`forbidden`；customer 與跨 tenant staff 維持 404 | `python3 -m pytest tests/modules/service_cases/test_m13_case_timeline.py -q` → exit 0，5 passed；`python3 -m pytest tests/modules/service_cases -q` → exit 0，50 passed（Python 3.12.3） | 外部 provider 仍為 fake adapter；此修復僅改本平台授權查詢邊界，不宣稱真實串接 |
| 客戶只能讀本人可公開內容；禁止 internal note、草稿／核准證據、跨 tenant／platform admin 越權 | `domain.py`: customer projection；`service.py`: `_authorize_case_timeline_principal`／`_authorize_case_timeline_reader`、customer response filter；`test_m13_case_timeline.py`: 401／403／NotFound 與欄位 deny-list | 舊契約無兩個讀取端點；新測試確認 customer 只能看 inbound/outbound 摘要及 provider `sent` 的精確文字，internal/queued/draft/approval/hash/provider metadata 不回傳；陌生 customer／跨 tenant 為 NotFound，platform_admin／其他無權 non-customer 為存在性無差異的 Forbidden | `python3 -m pytest tests/modules/service_cases -q` → exit 0，50 passed；`python3 scripts/validate_contracts.py` → exit 0，142 operations／203 schemas；`python3 scripts/validate_docs.py` → exit 0 | 外部訊息 provider 仍為 fake adapter；測試驗證 provider-confirmed dispatch state，不宣稱外部實際串接已通過 |

額外控制由 `test_m13_contract_worker_http.py` 驗 16 route、OpenAPI/event schema、consumer
hash/sequence-gap/tenant isolation、outbox 與 response-dispatch worker 的
lease/retry/unknown-result-lookup（含永不落入非合約列舉值 `retry`）、
webhook Idempotency-Key/timestamp/nonce/signature 驗證、router prefix 不重複、
production fake adapter gate；`test_m13_security_automation.py` 驗 tenant isolation、
customer 互動方向限制、錄音同意證據、automation 最小化輸入、AML 案件完全不呼叫
assistant、`contains_new_investment_judgment` 的硬性拒絕核定/送出、
`approved_low_risk_template` 僅限受控 policy service 且排除
complaint/refund/research_question/AML、allowed_actions 不重複對已結案案件
提供 resolve、不對草稿人提供 approve、本模組無退款 approve/execute 方法；
`test_m13_ui_contract.py` 驗三個畫面入口、八種 UI 狀態、未驗證案件隱藏契約/付款連結、
內部筆記分區與送達狀態不冒充已送達。

測試檔名加 `m13_` 前綴（例如 `test_m13_uat.py`）以避免與 M01 等其他模組在
pytest rootdir-relative 匯入模式下的 basename 衝突；跨模組共用的
`case_body`/`create_case`/`draft_body`/`receive_receipt` 等輔助函式改用
`from tests.modules.service_cases.conftest import ...` 完整路徑匯入，取代原本
會撞名的 `from conftest import ...`。

## Reopen 修復證據（候選 `62d914bddbba43d1eab5b565c9e584828e13791c` → 本候選）

Reviewer `Antigravity` 的完整 review report：
`/home/hsinping_hung_cctech_support_com/.gemini/antigravity-cli/brain/729bc1e2-ca0a-4ce4-b561-8d86176caf37/m13-review-62d914b.md`。

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| F1 Critical：`dispatch.status="retry"` 違反 OpenAPI/CHECK | `workers/tasks/service_cases/tasks.py` `ResponseDispatchSender._fail`（新增 `retry_status` 參數）、`_lease`（篩選改 `{"queued","unknown"}`）；`domain.py` `DISPATCH_STATES` 本已正確，問題只在 tasks.py 寫入值 | 舊：`get_service_response()` 回 `"retry"`，Draft202012 驗證失敗。新：timeout 非終態轉 `queued`、unresolved unknown 轉 `unknown`，兩者皆在 `ServiceResponse.state` enum 內 | 新增 `test_response_dispatch_never_persists_an_invalid_retry_state`；`python3 -m pytest tests/modules/service_cases -q` exit 0（44 passed，含既有 `test_response_dispatch_worker_lease_bounded_retry_and_queries_unknown_before_resend` 不變） | 未新增獨立的 `unknown`→人工覆核 reconciliation 流程；`unknown` 仍在同一 lease 迴圈內，下次 lease 前才查 `provider.lookup`，與現有 worker 測試行為一致 |
| F2 Critical：`approved_low_risk_template` 繞過 maker-checker | `apps/api/src/modules/service_cases/service.py` `approve_service_response_draft`（新增 `_LOW_RISK_TEMPLATE_APPROVERS`/`_LOW_RISK_TEMPLATE_BLOCKED_CATEGORIES` 限制、`publication_reference_ids` 加 `require_uuid`） | 舊：drafter 以 `approval_mode="approved_low_risk_template"` 自核任意 case（含 complaint）成功 201。新：僅 `service_response_service` 角色可用，且 complaint/refund/research_question 與 `escalated_queue=="compliance"` 一律 Forbidden | 新增 `test_approved_low_risk_template_requires_policy_service_and_blocks_sensitive_categories`；同上 pytest 結果 | 無 |
| F3 Critical：缺 `longhao_platform` 整合、`/api/v1` 雙重 prefix | `apps/api/src/modules/service_cases/http.py` `create_fastapi_router`（移除 `APIRouter(prefix="/api/v1")`） | 舊：若掛載會變 `/api/v1/api/v1/...`。新：`router.prefix==""`，由 `longhao_platform/http.py:90` 的 `include_router(..., prefix="/api/v1")` 統一加一次 | 新增 `test_webhook_router_prefix_is_not_doubled`；`PYTHONPATH=apps/api/src python3 -m longhao_platform.main --check` exit 0，M13 仍為 `missing`/`MODULE_NOT_INTEGRATED`（與全部 14 模組一致） | **未新增 `plugin.py`**：`qa/test_platform_runtime.py::test_manifest_discovery_reports_missing_modules_without_breaking_startup` 斷言全部 14 模組狀態須為 `{"missing"}`；commit `3bac838`（M10 reopen）已明確以相同理由移除 M10 自己的 `plugin.py`，確認目前 repo 慣例是全模組一起延後整合，非 M13 單獨缺漏。已跑 `python3 -m pytest qa/test_platform_runtime.py -q` exit 0（11 passed）確認未破壞此斷言 |
| F4 High：`pytest tests/` collection 衝突 | `tests/modules/service_cases/` 四個檔案 `git mv` 成 `test_m13_*.py`；`from conftest import ...` 改 `from tests.modules.service_cases.conftest import ...`（含函式內 inline import） | 舊：`python3 -m pytest tests/ -q` exit 2（4 個 import file mismatch）。新：exit 0 | `python3 -m pytest tests/ -q` exit 0（73 passed，含 M01 等其他模組不受影響） | 未新增 `tests/__init__.py`／`tests/modules/__init__.py`（超出 M13 write_scope，且非必要：qualified import 已用 PEP 420 namespace package 解析） |
| F5 High：consumer 缺 `support.case_opened`、`new_id()` 重複呼叫、assignment state 誤寫 | `workers/tasks/service_cases/consumer.py` `_CONTRACTS` 加 `support.case_opened`；`_apply` 的 `publication.withdrawn` 分支改單次 `new_id()`；`ownership.assignment_changed` 分支依 state 清空/忽略/寫入 | 舊：consume 自家 `support.case_opened` 丟 `ValidationError`；`publication.withdrawn` 寫入的 dict key 與 `SlaEvent.id` 不同；`released`/`superseded` 都被當 `active` 覆寫。新：三者皆修正 | 新增 `test_consumer_accepts_its_own_self_produced_case_opened_event`、`test_consumer_assignment_state_clears_or_ignores_instead_of_blind_overwrite`、`test_consumer_publication_withdrawn_sla_event_id_matches_dict_key`；同一 pytest 結果 | 無 |
| F6 High：`_case_actions`/`_draft_actions` 與 UI 送出按鈕不可達 | `service.py` `_case_actions`（加 `send_service_response`；`resolve_service_case` 排除條件加 `resolved`）、`_draft_actions`（排除 drafter 自己，除非持有 `service_response_service` 角色）；`AppealRefundPanel.tsx` 送出按鈕移出 `{model.response && ...}` 區塊 | 舊：`_case_actions` 永不含 `send_service_response`；`resolved` 案件仍顯示 `resolve_service_case`；`_draft_actions` 對 drafter 顯示 `approve`；UI 首次送出按鈕不可見。新：四者皆修正 | 新增 `test_case_allowed_actions_offer_send_and_never_offer_resolve_twice`、`test_draft_allowed_actions_never_offer_approve_to_the_drafter`；`test_ui_contract.py` 既有字串斷言不變；同一 pytest 結果 | TSX 變更未跑 `tsc -b`／browser 互動測試：`apps/admin/node_modules` 在本 worktree 不存在、且 VM 限制禁止啟動 dev server／Playwright；需仰賴 hosted CI 的 `contracts-and-documentation`/`database-runtime-and-isolation` job 驗證 build |
| F7(a) Medium：`requires_human` 草稿違反 baseline CHECK | `service.py` `draft_service_response`：requires_human 分支改存 placeholder evidence asset 並填 `content_asset_id`/`content_sha256` | 舊：`ResponseDraft(status="requires_human", content_asset_id=None)` 違反 `0001_domains.sql` CHECK。新：`content_asset_id` 必填 | 於既有 `test_uat_m13_005_investment_question_routes_to_analyst_not_adhoc_advice` 加入 `stored_draft.content_asset_id is not None` 斷言；同一 pytest 結果 | 未跑正式 PG CHECK（非 superuser RLS 執行期）；已用 standalone PostgreSQL 16 套用 `database/proposals/M13/001_service_cases.sql` 確認 DDL/CHECK 語法相容（見下） |
| F7(b) Medium：webhook Idempotency-Key/Timestamp/Nonce/signature 未驗證 | `service.py` `receive_service_response_receipt` 加 `_KEY_RE`/`_WEBHOOK_TS_RE`/`_WEBHOOK_NONCE_RE`/±300s skew/`integration_keys.secret`/HMAC-SHA256 比對/nonce 重放拒絕；`ports.py` 新增 `IntegrationKeyPort`/`FakeIntegrationKeys`；`repository.py` `StoreState.webhook_nonces`；`http.py` 透傳 `raw_body` 並修正 `headers.get("integration-key-id")`→`"x-integration-key-id"`（原碼未加 `X-` 前綴，HTTP 層永遠讀不到此 header）；`database/proposals/M13/001_service_cases.sql` 新增 `support.webhook_nonce` 表 | 舊：僅檢查 `Integration-Key-Id` 非空字串，完全未驗證格式/時效/重放/簽章。新：六項缺失逐一修正並有獨立負向測試 | 新增 `test_receive_service_response_receipt_rejects_bad_webhook_headers`（bad key / bad timestamp / stale timestamp / bad nonce / bad signature / unknown integration key / nonce replay 七個子案例）；同一 pytest 結果；新表已用 standalone PostgreSQL 16 套用成功（`PASS database/proposals/M13/001_service_cases.sql`） | 未接 production HSM/KMS 金鑰管理；`FakeIntegrationKeys` 僅供測試，production 環境會被 `ServiceCaseService.__init__` 的 fake-adapter 守門擋下 |
| F7(c) Medium：`contract-changes.md` 誤稱 `request_refund` 不存在 | `database/proposals/M13/contract-changes.md` 改寫為 M14 cross-module port 邊界說明 | 舊：文件主張 `request_refund` 不存在於 `api/openapi.yaml`，建議 QA 刪除該 operationId。新：確認其存在於 M14（`POST /finance/refunds`，`x-allowed-roles` 含 `service_agent`），說明屬於 `NOT_CONNECTED` 的跨模組 port 邊界，不建議刪除 | `python3 -c "import yaml; ..."` 確認 `request_refund` 於 `api/openapi.yaml` 存在且 `x-module: M14`（見本次對話證據，非自動化測試） | 未修改 `qa/test-catalog.json`（超出 M13 write_scope，交 QA/integration steward 依文件建議調整） |

## Reopen 修復證據（候選 `600623a6a8b198c5c262803dbf25f1b8f09a3756` → 本候選）

Reviewer `Antigravity` 的完整 review report：
`/home/hsinping_hung_cctech_support_com/.gemini/antigravity-cli/brain/709e102c-4926-4680-adc0-e80685dcdccc/m13-review-600623a.md`。

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| F8 High：re-lease `status="unknown"` 時未先 `lookup()` 就直接 `send()`，重複發送客戶訊息 | `workers/tasks/service_cases/tasks.py` `ResponseDispatchSender.run_once`：在 `try: self.provider.send(...)` 之前加入 `dispatch.status == "unknown"` 分支，新增 `_latest_unknown_provider_ref()` 查出該 `(tenant_id, dispatch_id)` 最新 `outcome="unknown"` 的 `ResponseAttempt.provider_request_id`，呼叫 `provider.lookup()`；`"accepted"` 則直接 `_complete()` 並 `continue`（跳過 `send()`），僅 `"not_found"` 才進入既有 `send()` 路徑 | 舊：Run 1 `send()` 丟 `UnknownExternalResult(ref1)` → `lookup(ref1)=="not_found"` → `status="unknown"`；provider 之後非同步 accept `ref1`；Run 2 對 `status="unknown"` 的 dispatch 直接再呼叫一次 `send()`（`sends=2, lookups=1`），重複送出客戶訊息。新：Run 2 改為先 `lookup(ref1)`，發現 `"accepted"` 後直接 `_complete()`，全程 `sends=1, lookups=2`，不重送 | 新增 `test_response_dispatch_worker_does_not_resend_after_delayed_provider_acceptance`（monkeypatch `provider.send`/`provider.lookup` 計數，手動把 `provider.sent[pending_ref]` 設為已 accept 模擬非同步到達）；對修復前程式碼人工移除新增分支重跑該測試確認 `FAILED`（`assert 2 == 1`，重現 F8），還原分支後重跑確認 `PASSED`；`python3 -m pytest tests/modules/service_cases -q` exit 0（45 passed）；`python3 -m pytest tests/ -q` exit 0（74 passed，整個 repo） | 無。(Non-blocking nit 已處理：`database/proposals/M13/001_service_cases.sql:134-135` 註解 `five`/`nine` 已修正為 `six`/`ten`，與實際 6 個 evidentiary 表、10 個 support.* RLS 表一致，純文件註解無需額外測試) |

### 本輪整體回歸（F8 修復後）

- `python3 -m pytest tests/modules/service_cases -q`：exit 0，45 passed（44 既有 + 1 新增）。
- `python3 -m pytest tests/ -q`：exit 0，74 passed（整個 repo，含 M01）。
- `python3 scripts/validate_contracts.py`：`status: passed`，142 ops / 190 schemas / 47 events（worker-only 修復，未變更契約）。
- `python3 scripts/validate_docs.py` / `python3 scripts/validate_sql.py` / `python3 scripts/check_public_repository.py`：全部 PASS。
- `git diff --check HEAD`：無空白字元錯誤。
- `python3 -m pytest qa/test_platform_runtime.py -q`：exit 0，11 passed。
- **NOT_RUN**：`apps/admin` 的 `tsc -b`/`vite build`（本 worktree 無 `node_modules`，VM 限制禁止安裝/啟動開發伺服器驗證 UI）；standalone PostgreSQL DDL 重新套用（本輪僅改一行 SQL 註解，無結構變更，沿用前輪已驗證結果）；PostgreSQL 非 superuser RLS 執行期測試；browser/Playwright 互動驗證。三者皆仰賴既有授權的 hosted CI workflow 對本候選 SHA 重新執行。

## UX5-SERVICE-DEV：Codex 第三輪 reopen 6 項 P1 逐項修復（候選 `57478e1` → 本候選）

本卡原卡為 UX5-SERVICE；本輪只做可獨立驗證的開發，不代行外部操作、不改原卡候選。Codex 三輪
retry 完整文字見 `ai-status.json` 的 `UX5-SERVICE-DEV.worker_outcomes` 對應條目（machine truth，
不複製到本檔）。通知證據（第 1 項）已連續 3 輪未消除；依 AI_COLLABORATION_GUIDE.md §0.7，本輪
先核對 Codex 給出的候選 SHA／重現步驟／實際呼叫路徑，再修正。

| Finding（Codex 第三輪 reopen 編號） | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| #1 通知證據（連 3 輪）：UI 對每次結案一律自造 `/interactions`，對只有 `resolve_service_case`（無 `add_case_interaction`）的專責角色（如 compliance_reviewer）會 403，阻擋合法結案 | `apps/admin/src/screens/operations.tsx` `resolve()` 新增 `canLogNotice`（`isAllowed(..., "add_case_interaction")`）分流：可記錄則維持原流程；不可記錄則改引用 `handoff_context_asset_id`（specialist 視角既有欄位）；兩者皆無則明確錯誤訊息並不送出任何請求。後端 `_notice_evidence_block`／`_case_notice_candidates`（`service.py:1662-1713`）維持既有「有候選才比對」設計 —— `qa/test_ux_v4_service.py::test_complaint_opener_cannot_assign_self_or_close_before_independent_review` 與 `tests/modules/service_cases/test_m13_uat.py` 多筆既有案例皆依賴此行為（REVIEWER 在零歷程下引用一般證據結案），不在本卡 write_scope 內的 `qa/test_ux_v4_service.py` 不得破壞，故此為行為邊界而非本輪缺陷 | 舊：`ux5-closure-evidence.test.mjs` 固定 `allowed_actions` 不含 `add_case_interaction` 的情境下 click 結案會打 `/interactions` 導致 403（未覆蓋於舊測試，為本輪新增重現）。新：`add_case_interaction` 可用時維持原行為；不可用但有 `handoff_context_asset_id` 時改引用該證據且不打 `/interactions`；兩者皆無時阻擋並顯示「無法記錄客戶聯繫證據」 | `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` → exit 0，14 passed（新增 2：`resolve cites the case's own handoff evidence...`／`resolve is blocked with a clear message...`，置換原 Node:301-318 周邊正例）；`node --test apps/admin/tests/*.test.mjs` → exit 0，99 passed 無回歸；`npm run build`／`tsc -b` 通過 | dispatch 本身的 `content_asset_id` 仍未經契約暴露（同前輪已知限制），故 service_agent 分支維持既有「記錄真實 outbound interaction」設計；未重新設計結案與通知的原子性（記錄與結案仍是兩次獨立呼叫，失敗時前者副作用不回滾，與前兩輪已接受設計一致） |
| #2 必要義務：`_pending_refund_block`／`_unknown_technical_result_block` 只認案件本身 `category`，未看實際轉交的佇列，且未限制處理結果須晚於本次轉交 | `service.py` `_pending_refund_block`（加 `case.escalated_queue == "finance"`）、`_unknown_technical_result_block`（加 `case.escalated_queue == "technical"`，新增 `_case_queue_escalated_at` 以該佇列最近一次 `escalated` SLA 事件時間為界，只認轉交之後的 dispatch） | 舊：`access` 轉 `technical`／`billing` 轉 `finance` 皆可在無結果下直接結案；技術案若轉交前已有處理過的 dispatch，轉交後不送新回覆也能結案。新：兩類皆正確擋下 `technical_result_pending`／`refund_outcome_pending`；轉交後有新處理結果即恢復正例 | `test_resolve_blocked_for_access_case_escalated_to_technical_with_no_dispatch`、`test_resolve_blocked_for_billing_case_escalated_to_finance_with_no_refund_linked`、`test_resolve_blocked_when_the_only_processed_dispatch_predates_the_technical_escalation`、`test_resolve_allowed_for_access_case_once_a_response_is_processed_after_the_escalation`；`python3 -B -m pytest tests/modules/service_cases qa/test_ux_v4_service.py -q` → exit 0，90 passed | 無 |
| #3 退款歸屬：`workers/tasks/service_cases/consumer.py` 的 `finance.refund_confirmed` 只用共用 `contract_id` 比對，同契約下另一案件的確認退款會覆寫前案已連結退款 | `consumer.py` `_apply` 的 `finance.refund_confirmed` 分支改同時比對 `case.payment_id == payload["original_payment_id"]`，且只在 `case.linked_refund_id` 為 `None` 或等於本次 `refund_id` 時才寫入（不可置換，呼應 `_pending_refund_block` 同一原則） | 舊：同契約兩案件（不同 `payment_id`）皆被同一事件覆寫為同一 `refund_id`。新：各自依自己的 `payment_id` 正確歸屬，互不覆寫 | `test_consumer_refund_confirmation_matches_by_originating_payment_not_just_shared_contract`；同上 pytest 結果 | 未新增 `qa/test_ux_v4_service.py` 層級的端對端事件匯入回歸（該檔不在 write_scope）；`test_m13_contract_worker_http.py` 既有 `test_consumer_deduplicates_checks_hash_and_recovers_sequence_gap` 因測試案件未設 `payment_id` 本就不受影響，已跑過確認無回歸 |
| #4 原筆恢復：webhook 回執從未清除 `last_error_code`，即使回執確實對應到該筆被 dead-letter 的 attempt，`unknown` 阻擋永久卡住 | `service.py` `receive_service_response_receipt.mutate`：套用回執後，比對 `provider_message_ref` 是否等於該 dispatch 任一筆 `response_attempts.provider_request_id`，是則清除 `dispatch.last_error_code`；無關回執（不比對到任何既有 attempt）不清除 | 舊：`ResponseDispatchSender` dead-letter 後，即使 webhook 送達回執對應同一 attempt，`last_error_code` 仍為 `provider_unknown`，`resolve` 永遠 409。新：對應到位後清除，`resolve` 恢復；不相關回執仍擋 | `test_resolve_allowed_after_a_delayed_receipt_matches_the_dead_lettered_attempt`、`test_resolve_stays_blocked_when_the_receipt_does_not_match_the_dead_lettered_attempt`；同上 pytest 結果 | 無 |
| #5 結案類型與重開：(a) `customer_no_response` 用 `>` 比對送達與回覆時間，同一時間戳回覆視為「未回覆」；(b) 送達/回覆未限定本輪（重開後沿用前輪送達結果）；(c) `customer_rejected` 完全未驗證；(d) `reopen_service_case` 驗證 `note`／`evidence_asset_ids` 後即丟棄，只留 `reason_code` | `service.py` `_resolution_claim_block`：送達列表加 `row.created_at >= round_start`、回覆比對改 `>=`、新增 `customer_rejected` 分支（要求本輪至少一筆 inbound interaction，否則 `customer_rejected_unsupported`）；`reopen_service_case` 將驗證後的 `note`／`evidence_ids` 寫入新建的 `SlaEvent`；`domain.py` `SlaEvent` 新增 `note`／`evidence_asset_ids` 欄位（純內部 dataclass，無對應 migration 契約異動） | 舊：同時間戳回覆、前輪送達皆可誤配 `customer_no_response`；`customer_rejected` 零驗證即可存；重開證據驗證後消失。新：四者皆修正，皆有正反例 | `test_resolve_rejects_customer_no_response_when_the_reply_has_the_same_timestamp_as_delivery`、`test_resolve_rejects_customer_no_response_when_the_delivered_response_predates_the_reopen`、`test_resolve_rejects_customer_rejected_without_any_logged_customer_response`、`test_resolve_allowed_for_customer_rejected_once_the_customer_actually_responded`、`test_reopen_persists_note_and_evidence_asset_ids_for_the_reopen_reason`；同上 pytest 結果 | `note`／`evidence_asset_ids` 目前只存於 in-memory `SlaEvent`，未透過任何既有 API 回傳給前端查詢（`reopen_service_case` 回應仍是案件本身，`SlaEvent` 無對外 `to_api`），需要曝露查詢需擴充契約，超出本卡 write_scope，交 Supervisor 核定後續範圍 |
| #6 畫面狀態：412 衝突時結案／重開按鈕仍可送出；重載後沿用舊表單內容；成功後表單未清空；仍待退款／技術結果的提示一律依 `category` 猜測，未區分實際為 `response_outcome_unknown` | `CaseDetail.tsx`：`isConflicted = state.kind === "conflict"` 納入 `resolveAllowed`/`reopenAllowed` 計算；`useEffect` 依案件 `version` 變動重置四個表單欄位（涵蓋成功後與衝突重載後）；`resolveBlockedReason` 新增先檢查 `model.responses.items` 是否有 `state === "unknown"`，有則回報實際原因而非猜測退款/技術 | 舊：412 時按鈕仍啟用；重開成功後舊結案類型殘留且按鈕仍啟用；`unknown` 回覆結果仍顯示「仍待退款結果」。新：三者皆修正 | `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` 14 passed；`node --test apps/admin/tests/*.test.mjs` 99 passed；`tsc -b`/`npm run build` 通過 | 未新增 jsdom 回歸專測「412 重載後表單清空」與「unknown 回覆訊息文案」（既有 14 個 mjs 案例皆通過、無回歸，但本輪未逐條新增對應正向斷言；如需逐項驗證請 Supervisor 核定後續範圍） |

### 本輪整體回歸

- `python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py -q`：exit 0，90 passed（78 既有 + 12 新增）。
- `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs`：exit 0，14 passed（12 既有 + 2 新增；本 worktree 首次 `npm install` 以執行此檔，見下）。
- `node --test apps/admin/tests/*.test.mjs`：exit 0，99 passed，無回歸。
- `cd apps/admin && npm run build`（內含 `tsc -b`）：通過（僅既有 chunk-size 警告）。
- 未變更 `api/openapi.yaml`、`events/schemas/*`、`database/migrations/*`；`domain.py` 新增欄位僅限 in-memory dataclass。
- 未跑 PG、真實 finance_control/messaging provider、完整瀏覽器驗收；外部接線、成本與日程仍由 UX5-SERVICE 原卡續接。
- 本 worktree 先前無 `node_modules`（全新 isolated worktree），本輪執行 `cd apps/admin && npm install` 後才能跑 JS 測試與 build；未違反 VM 限制（僅安裝依賴，未啟動 dev server/browser）。
