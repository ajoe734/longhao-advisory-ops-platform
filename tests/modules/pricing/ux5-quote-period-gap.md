# UX5-PRICING-DEV-17　取代或續期報價與原契約服務期重疊或留空窗時明確提示

修正 [DEV-15 缺口表](ux5-pricing-subflow-behavior.md)的 **G12**：取代（`replace`）或續期（`next_term`）報價起日早於或晚於原契約迄日時，系統現在會統一由可信來源計算並於內部讀取回傳 `period_conflict`（重疊／空窗／未知與受影響期間、`fee_impact: "pending_approval"`）。成果接回 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 W04／W05；原卡狀態、相依（`UX5-FOUNDATION`、`UX5-SUBSCRIPTION`）、S13.1 至 S13.3 畫面與兩項 `required_acceptance` 均保留不變。

## 基準與 G1–G16 盤點

- 基準：`origin/dev@a09d2b272a502c25292be47d94101ee0f60a0622`（含 DEV-16 合併提交 `b6e802fe55aaae57e93d9c9aae2c5d161d998947`）。
- 分支：`antigravity/ux5-pricing-dev-17`。
- 環境：本 VM，專案 `.venv/bin/python`（Python 3.12.3、pytest 9.2.0），Node 測試將 `.venv/bin` 置於 `PATH` 前端。全用合成資料與程序內 HTTP；未啟動伺服器、瀏覽器或 Docker Compose，未直連 PostgreSQL。
- 修正前重跑 `test_ux5_pricing_subflow_behavior.py --runxfail`：**17 failed / 17 passed**（G2 的 5 例已在 DEV-16 轉為通過）。

| 編號 | 案例（省略 `test_gap_`） | `origin/dev@a09d2b27` 重現結果 | 狀態／本卡選擇 |
| --- | --- | --- | --- |
| G1 | `a_n01_a_plan_can_be_drafted_submitted_and_approved` | 失敗：`assert []`（無方案 HTTP 入口） | 未選：需新增方案 HTTP 與 `api/openapi.yaml` |
| G2 | `a_n01_a_plan_that_was_never_approved_*`、`a_e03_*`、`d_e03_*`、`e_e01_*` | **已通過（5 例）** | **DEV-16（`b6e802fe`）已修** |
| G3 | `b_n01_the_same_service_cannot_be_sold_again_*` | 失敗：`201 pending_approval` | 未選：列為 G12 後的備選 |
| G4 | `b_n01_an_assessment_can_be_saved` | 失敗：`405` | 未選：需評估儲存 |
| G5 | `b_e01_the_owner_learns_*` | 失敗：與不存在同回 `404 ASSESSMENT_NOT_FOUND` | 未選：涉及資料治理遮蔽政策 |
| G6 | `c_n01_an_approved_quote_can_be_sent` | 失敗：只有 `''`, `/decisions`, `/receipts`, `/revisions` | 未選：需 `legendflow_delivery/` |
| G7 | `c_e01_a_revision_explains_*` | 失敗：`200 pending_approval`，無差異說明 | 未選 |
| G8 | `c_e02_consent_to_an_old_version_*` | 失敗：`409 QUOTE_DECISION_INVALID`，無稽核／澄清紀錄 | 未選：需動 `repository.py`／`postgres_repository.py` |
| G9 | `d_n01_an_accepted_quote_opens_*` | 失敗：`422 extra_forbidden` | 未選：需動 `subscriptions/` |
| G10 | `d_n01_a_quote_without_a_contract_*` | 失敗：`201 issued` | 未選：需動 `finance_control/` |
| G11 | `d_e01_*`、`e_e02_*` | 失敗：只有 `accepted: true`；撤回無契約欄位 | 未選：相依 G9 |
| **G12** | `d_e02_*`（`overlap`、`break`） | **失敗（2 例）**：兩者皆 `200 awaiting_customer` 且無提示 | **本卡選定**：pricing 範圍內可獨立修正且對齊 UX5-PRICING 首選 |
| G13 | `e_n01_an_expired_quote_reads_*` | 失敗：過期前後回應相同 | 未選：列為 G3 後的備選 |
| G14 | `e_n01_a_refusal_keeps_*` | 失敗：無客戶拒因欄位 | 未選 |
| G15 | `e_n01_the_original_opportunity_*` | 失敗：機會維持 `open` | 未選：需動 `crm/` 與消費者 |
| G16 | `e_e03_*` | 失敗：`201 pending_approval` | 未選：需動 `crm/` 聯絡限制 |

**選定理由**：G2 已於 DEV-16 修正；G12 為任務指定首選，且在 `origin/dev@a09d2b27` 兩組案例（`overlap`、`break`）均穩定重現，只需修改核准範圍內的 `pricing/` 檔案即可完整修復報價端，不需動到 `subscriptions/`、`crm/`、`finance_control/`、`api/openapi.yaml`、`apps/admin/` 或資料庫 migration。契約端靜默改寫起日仍留於 UC-04 G9 接回原卡處理。

## 修正前正式 HTTP 重現

命令：

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: \
  "$PY" -m pytest -v --runxfail --tb=short -p no:cacheprovider \
  tests/modules/pricing/test_ux5_pricing_subflow_behavior.py \
  -k test_gap_d_e02_a_start_date_that_conflicts_with_the_contract_is_shown
```

輸出（exit 1，`2 failed, 32 deselected`）：

```text
_ test_gap_d_e02_a_start_date_that_conflicts_with_the_contract_is_shown[overlap] _
tests/modules/pricing/test_ux5_pricing_subflow_behavior.py:571: in test_gap_d_e02_a_start_date_that_conflicts_with_the_contract_is_shown
    assert not approved.is_success or tells(case.read(), "overlap", "break", "conflict", "impact"), (
E   AssertionError: ('2027-12-26', -10, 'awaiting_customer')
_ test_gap_d_e02_a_start_date_that_conflicts_with_the_contract_is_shown[break] _
tests/modules/pricing/test_ux5_pricing_subflow_behavior.py:571: in test_gap_d_e02_a_start_date_that_conflicts_with_the_contract_is_shown
    assert not approved.is_success or tells(case.read(), "overlap", "break", "conflict", "impact"), (
E   AssertionError: ('2027-12-26', 10, 'awaiting_customer')
```

## 修正設計

| 位置 | 變更 |
| --- | --- |
| [quotes.py](../../../apps/api/src/modules/pricing/quotes.py) | 新增 `_service_date`、`PeriodConflict`（含 `from_record`、`to_api` 與嚴格不變量驗證）及單一判斷入口 `assess_period_conflict(terms, preceding_service_end)`。`Quote` 新增 `period_conflict: PeriodConflict | None = None`（不放入 `QuoteVersion`，不改變 `digest`），於 `__post_init__` 兼容 JSON `dict` 還原並核對與 `terms` 一致。 |
| [commands.py](../../../apps/api/src/modules/pricing/commands.py) | `QuoteScope` 新增選填 `preceding_service_end: date | datetime | None = None`（預設 `None` 保持既有 5 參數呼叫相容；具時區 `datetime` 依平台慣例轉 UTC 日曆日，拒絕 naive `datetime` 與非日期型別）。`_apply` 在建立、修訂、核准時統一呼叫 `assess_period_conflict` 存入快照；`get` 僅在舊資料缺少 `period_conflict` 且非 `parallel` 時以同一函式評估，避免兩套邏輯或把未知當無衝突。 |
| [http.py](../../../apps/api/src/modules/pricing/http.py) | `GET /api/v1/pricing/quotes/{quote_id}`（`read_quote`）於 `period_conflict` 存在且 `status != "aligned"` 時輸出 `period_conflict` 物件；`parallel` 與 `aligned` 省略此欄以避免誤報。`POST` 回應鍵集、對客 `/preview` 與 `/acceptance` 均保持不變。 |
| [test_ux5_pricing_subflow_behavior.py](test_ux5_pricing_subflow_behavior.py) | 新增 `preceding_service_end(host, contract_id)` 從可信 M02 有效契約讀取 `service_windows` 最晚 `ends_at` 並注入 `QuoteScope`；只移除 G12 一個 `@gap` 標記，其餘斷言與 15 個其他 `@gap` 標記完全未動。 |
| [test_ux5_quote_period_gap.py](test_ux5_quote_period_gap.py) | 新增 61 個回歸案例：重疊／空窗（`replace`、`next_term`、短取代期）、正確銜接與 `parallel` 零誤報、來源不可得顯示 `unknown`、舊資料還原、UTC／`Asia/Taipei`／負時區／DST fold／閏日邊界、拒絕呼叫端偽造欄位、修訂保留歷史、核准重查即時 `scope`、零非預期副作用、越權／跨租戶／過期版本／冪等重送、不變量負例及 SQLite／StandIn PostgreSQL 一致性。 |
| [quote-http-contract.md](../../../database/proposals/ux-v5/pricing/quote-http-contract.md) | 補記 `read_quote` 的選填 `period_conflict` 欄位與 `QuoteScope.preceding_service_end` 可信來源契約。 |

- **不新增硬性核准禁令**：公司尚未核定遇到期間衝突時是否禁止核准，因此建立／核准／預覽／接受流程維持可執行，並將 `fee_impact` 固定標為 `"pending_approval"`，不自訂金額、折扣或天數門檻。
- **日期與時區定義**：依 `contracts_entitlements` 半開區間 `[starts_at, ends_at)` 的 UTC 慣例，將可信 `preceding_service_end` 正規化為 UTC 日曆日後與報價 `service_start`（`date`）比對。`service_start == end` 為 `aligned`；`< end` 為 `overlap`（受影響區間 `[service_start, min(service_end, end))`）；`> end` 為 `break`（受影響區間 `[end, service_start)`）；`end is None` 為 `unknown`。
- **對客隔離**：`period_conflict` 只出現在內部 `read_quote`，不混入 `GET /preview` 或 `GET /acceptance`，也不含 `contract`／`effective`／`paid`／`revenue`／`entitlement` 字樣，避免誤示契約已生效。
- **範圍控制**：未修改 `composition.py`、`repository.py`、`postgres_repository.py`、`subscriptions/`、`crm/`、`finance_control/`、`apps/admin/`、`api/openapi.yaml` 或資料庫結構；`QuoteScope` 的預設值與 `Quote.__post_init__` 兼容確保既有測試檔零改動通過。

## 驗證結果與驗收對照

實跑環境為本機工作樹 `.venv/bin/python`（含 `.venv/bin` 於 `PATH`），全部指令均待結束後讀取完整輸出：

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
export PATH="/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin:$PATH"
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:

"$PY" -m pytest -q -rs -p no:cacheprovider tests/modules/pricing
node --test tests/modules/pricing/*.test.mjs
"$PY" -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_subscriptions.py
"$PY" -m pytest -q -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
"$PY" -m pytest -q --runxfail --tb=line -p no:cacheprovider tests/modules/pricing/test_ux5_pricing_subflow_behavior.py
"$PY" scripts/validate_docs.py
```

| 命令 | 退出碼 | 通過 | 失敗 | xfail | 略過 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `tests/modules/pricing`（含新增 61 例） | 0 | 488 | 0 | 15 | 92 |
| `tests/modules/pricing/*.test.mjs` | 0 | 85 | 0 | 不適用 | 0 |
| `qa/test_ux_v4_subscriptions.py` | 0 | 5 | 0 | 0 | 0 |
| `test_ci_integration.py -k covers_all_storage` | 0 | 1 | 0 | 0 | 0 |
| `test_ux5_pricing_subflow_behavior.py --runxfail` | 1 | 19 | 15 | 不適用 | 0 |

既有略過項目（共 92 例，新增案例零略過）：
- `tests/modules/pricing/test_ux5_plan_persistence.py`：**60 例**（`requires hosted disposable PostgreSQL 16+ with two connections`）
- `tests/modules/pricing/test_ux5_quote_persistence.py`：**32 例**（`requires hosted disposable PostgreSQL 16+ with two connections`）

上述 92 例須以同一候選 SHA 的 hosted CI `pg16-module-storage` 結果為準。

### §0.7 驗收逐項對照

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| G1–G16 盤點與 DEV-16／選定項標明 | 本文與 [ux5-pricing-subflow-behavior.md](ux5-pricing-subflow-behavior.md) | 基準 `a09d2b27`：`17 failed / 17 passed` → 修正後：`15 failed / 19 passed` | `--runxfail` 退出 1（19 pass / 15 fail）；見上表 | 剩餘 14 缺口／15 案例留原卡 |
| G12 正式 HTTP 重現與輸出保留 | `test_ux5_pricing_subflow_behavior.py::test_gap_d_e02_*` | `overlap`／`break` 皆 `awaiting_customer` 無提示 → 通過並回 `period_conflict` | 見「修正前正式 HTTP 重現」段落與修正後 pytest | 無 |
| 重疊／空窗及受影響期間顯示 | `quotes.py::PeriodConflict`、`assess_period_conflict`、`http.py::read` | 缺欄位 → 回 `status`、`preceding_service_end`、`service_start`、`affected_start`、`affected_end`、`affected_days`、`fee_impact` | `test_overlap_and_break_are_reported_*`、`test_short_replacement_*`（全套 exit 0） | 契約端靜默改寫仍為 UC-04 G9 |
| 正確銜接零誤報且照原流程核准 | `commands.py::_apply`、`http.py::read` | 不適用（新增提示） → `aligned` 與 `parallel` 省略 `period_conflict` 且照常核准／預覽／接受 | `test_aligned_start_date_*`、`test_parallel_quote_*`（全套 exit 0） | 無 |
| 可信來源與來源不可得明示未知 | `commands.py::QuoteScope.preceding_service_end`、`assess_period_conflict` | 不適用 → 從 M02 有效契約讀取；`None` 時明示 `status: "unknown"` 且 `fee_impact: "pending_approval"` | `test_missing_preceding_contract_end_*`、`test_missing_contract_id_*`、`test_legacy_stored_row_*`、`test_caller_supplied_period_fields_*` | 正式宿主接線尚未完成 |
| 未核定費用標待核定、不新增核准禁令 | `quotes.py::PeriodConflict`（`fee_impact: "pending_approval"`） | 原本無提示 → 保持可建立／核准，不自訂金額或門檻 | `test_overlap_and_break_are_reported_*` | 公司政策核定後另案設定 |
| 原契約／權益／應收／既有版本不變 | `untouched(host)`、`Quote` 保留歷史版本 | 不適用 → M01/M02/M10/M12/M14 快照與事件零變動；修訂與重查不改寫舊版 | `test_overlap_and_break_*`、`test_revision_to_aligned_*`、`test_approval_rechecks_*` | 無 |
| 越權、過期版本與冪等重送 | `commands.py::execute`、`http.py` | 既有防線維持 → 403／404／409／412 零寫入，同鍵重送回原結果 | `test_authz_stale_version_and_idempotency_on_conflicting_quote` | 無 |
| 只移除已修 strict xfail 且未放寬斷言 | `test_ux5_pricing_subflow_behavior.py` | 17 xfail → 15 xfail（僅移 G12） | `--runxfail` 19 pass / 15 fail | 無 |
| pricing Python 與 Node 全套通過且新案零略過 | `tests/modules/pricing` | 見上表 | Python 488 pass / 92 skip / 15 xfail；Node 85 pass / 0 skip；exit 0 | 92 例 PG16 測試待 hosted CI |
| 範圍、同版 CI 與獨立審查 | `git diff --name-only origin/dev`、PR 與 `ai-status.sh handoff` | 9 檔內（實際修改 8 檔） | PR head 與 CI 連結記於 handoff 摘要 | 實機瀏覽器與外部整合不在本卡 |

## 接回 UX5-PRICING 的項目

- **宿主接線**：正式 `QuoteAuthority.scope` 實作須自 M02 有效契約讀取 `preceding_service_end` 並填入 `QuoteScope`，不得由請求端傳入。
- **契約端衝突防護**：UC-04 G9（`contracts_entitlements/service.py:575` 靜默改寫起日）不在本卡範圍，仍須於原卡／`UX5-SUBSCRIPTION` 協調處理。
- **畫面顯示**：`apps/admin` S13.3 固定報價工作台尚未渲染 `period_conflict`（重疊／空窗／未知與「待核定」費用影響），須於原卡前端接回。
- **其餘缺口**：G1、G3–G11、G13–G16（共 14 缺口／15 案例）維持原 strict xfail，與 `UX5-PRICING` 兩項 `required_acceptance`、桌面驗收及外部整合一併保留。
