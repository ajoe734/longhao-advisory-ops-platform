# UX5-AML-DEV-14　UC-17-A-E01 較舊檢核 clear 不得蓋過較新失敗

接回母卡 [UX5-AML 工作包](../../../project/ux-v5-workpackets/UX5-AML.md) 第 4 節的 UC-17-A（`UX5-UC-17-A-E01`，對應 `UX5-AML-W03`）。原卡 UX5-AML 的狀態、候選、`UX5-FOUNDATION` 相依、S17.1–S17.3 畫面與正式外部驗收均保留，不由本卡結案或替代。

- 基底分支：`origin/dev@2c7d5bda19620c37544b44584599de33b5c6c66b`（已包含 `eb30f0aaf0924cece3ebab07d667b8aa28dcc87e`，UX5-AML-DEV-13 #500）。
- 檢查時遠端 `origin/dev` 前進至 `42c45f8030f8e4f1485c67185f4b7bd93b6bbb54`（`UX5-PEOPLE-DEV-13 #511`，僅變動 `apps/api/src/modules/people/` 與 `tests/modules/people/`，未觸及 AML 模組）。
- 本卡分支：`antigravity2/ux5-aml-dev-14`。
- 修正前失敗重現提交：`94f8f6b6fda89356946c507c271959f40299013c`。
- 完整測試實跑 SHA（code/test SHA）：`9e14a7a12ea9e11c3287395569b71aad3bfe72d0`（其後的提交僅更新本說明文件，未變更產品程式或測試；可用 `git diff --exit-code 9e14a7a12ea9e11c3287395569b71aad3bfe72d0 HEAD -- . ':!tests/modules/aml_cft/ux5-recorded-gap-fix.md'` 核對）。
- 環境：本 VM，Python 3.12、pytest 9.2.0。全用合成資料、替身供應商與記憶體儲存（PostgreSQL 另列拋棄式 PG16 探測），未啟動產品伺服器、瀏覽器或 Compose。

## DEV-13 缺口清單與候選項目在最新主線的重現結果

在 `2c7d5bda` 執行 DEV-12 缺口探測腳本（從 `tests/modules/aml_cft/ux5-subflow-behavior.md` 擷取至 `/tmp/ux5_aml_gaps.py`）與 DEV-13 逾時探測（從 `tests/modules/aml_cft/ux5-subflow-gap-fixes.md` 擷取至 `/tmp/ux5_aml_dev13_probe.py`），並對照本卡任務卡之首選／備選缺口：

| 子流程 | 項目／編號 | `2c7d5bda` 實際結果 | 本卡處理決策與理由 |
| --- | --- | --- | --- |
| UC-17-A | **首選 `UC-17-A-E01`**（較舊檢核 `clear` 蓋過較新失敗） | **可重現**（下方修正前重現退出碼 `1`，`assert 'approved' == 'pending'`） | **選定修正**。可完整在本卡 `write_scopes`（`service.py`、`postgres_repository.py`）內修正，不碰共用契約、HTTP、worker 或 DB migration |
| UC-17-C | 備選 `UC-17-C-E02`（`decide_aml_case` 未阻擋仍待回執／補正的申報） | 設計上已刻意解耦 | **不選**。`tests/modules/aml_cft/test_ux5_subflow_gap_fixes.py::test_g9_filing_stays_operable_after_the_relationship_decision` 與 `test_ux5_filing_lifecycle.py`（L158–160、L198–199、L481–500）明定關係核決與受限申報生命週期獨立，`decide_aml_case` 可在申報為 `correction_required` 時進行；且 `ux5-subflow-gap-fixes.md` L101 記錄 `closed` 條件待政策核定 |
| UC-17-B | G1（B-E02：AML 未放行時退款仍送出） | 仍在（DEV-12 探測 2 例皆失敗） | 範圍外，需改 `apps/api/src/modules/finance_control/` 與 UX5-REFUND 協調，保留接回 `UX5-AML` |
| UC-17-D | G2（D-N01：複核案未連回原限制案） | 仍在（DEV-12 探測失敗） | 範圍外，需資料表與 OpenAPI `AmlCase` 契約欄位，保留接回 `UX5-AML` |
| UC-17-D | G3 逾時路徑（D-E01：worker 逾時將 denied 改寫為 pending） | 仍在（DEV-13 逾時探測 1 例失敗） | 範圍外，需改 `workers/tasks/aml_cft/tasks.py`，保留接回 `UX5-AML` |
| UC-17-B/D | G5（B-N01／D-N01：缺乏分層限制範圍與解除條件） | 仍在（DEV-12 探測失敗） | 範圍外，需 OpenAPI、資料表與 `BIZ-AML-01` 法遵核定，保留接回 `UX5-AML` |
| UC-17-A | G6（A-E01：承辦查不到失敗的檢核） | 仍在（DEV-12 探測失敗） | 範圍外，需改 `http.py`、OpenAPI 與 `longhao_platform/work_items.py`，保留接回 `UX5-AML` |
| UC-17-B | G7（B-N01：客戶收不到中性補證要求） | 仍在（DEV-12 探測失敗） | 範圍外，需跨模組中性事件契約與申請端畫面，保留接回 `UX5-AML` |
| UC-17-A/D | G8（A-E02／D-N01：沒有下次檢核日與週期排程） | 仍在（DEV-12 探測失敗） | 範圍外，需 `BIZ-AML-01` 核定週期與 `workers/tasks/aml_cft/tasks.py`，保留接回 `UX5-AML` |

DEV-12 與 DEV-13 探測實際輸出（在 `2c7d5bda` 執行）：

```text
=== DEV-12 GAP PROBE ===
FFF...FFFF                                                               [100%]
7 failed, 3 passed, 2 warnings in 119.68s (0:01:59)
DEV12_EXIT=1
=== DEV-13 TIMEOUT PROBE ===
F                                                                        [100%]
1 failed, 1 deselected, 2 warnings in 23.50s
DEV13_EXIT=1
```

其中 DEV-12 探測通過的 3 例為 DEV-13 已修正的 G3（`clear`、`error`）與 G4；其餘 7 例（G1 pending、G1 denied、G2、G5、G6、G7、G8）與 DEV-13 逾時探測皆仍失敗。

## 修正前失敗重現（UC-17-A-E01）

指令（於 `94f8f6b6fda89356946c507c271959f40299013c` 執行）：

```bash
PY="${VENV_PY:-.venv/bin/python}"
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_recorded_gap_fix.py
```

修正前結果（退出碼 `1`）：

```text
F                                                                        [100%]
=================================== FAILURES ===================================
____________ test_stale_clear_never_overrides_newer_screening_error ____________
tests/modules/aml_cft/test_ux5_recorded_gap_fix.py:36: in test_stale_clear_never_overrides_newer_screening_error
    assert clearance["decision"] == "pending"
E   AssertionError: assert 'approved' == 'pending'
E     
E     - pending
E     + approved
1 failed, 2 warnings in 19.36s
```

## 修正實作、舊路徑清除與範圍邊界

- `apps/api/src/modules/aml_cft/service.py`：
  - `AmlCftService.receive_aml_screening`（`screening.state == "clear"` 分支）：在無未結／未解除案件後，呼叫新增的 `_newer_failed_screening_for(state, screening)`。若同一申請與客戶已有較新（`created_at` 較晚，或同時間戳且較晚建立）的失敗檢核（`state == "error"`），則本次較舊 `clear` 僅保存該檢核紀錄本身（`expires_at = None`，不改動較新失敗檢核的 `error`／`manual_required` 狀態），不會核准、不覆蓋既有 `pending` 狀態也不發多餘的 `business_clearance.changed` 事件；僅在目前完全無 clearance 或既有 `approved` 早於該較新失敗的 `created_at` 時補寫 `pending`（`safe_reason_code="manual_required"`）並發事件。
  - `events.append(("business_clearance.changed", ...))` 改為 `if clearance is not None:`，**取代**原本 `clear` 分支一律產生 clearance 並一律發事件的舊路徑。
  - `AmlCftService._newer_failed_screening_for`：掃描全部符合條件的較新失敗檢核並回傳**最新一筆**（`latest is None or other.created_at >= latest.created_at`），避免同一申請有多筆失敗與中間核准時誤比對較早的失敗。
- `apps/api/src/modules/aml_cft/postgres_repository.py`：
  - `_Unit.load_screenings` 查詢 `aml.screening` 補上 `ORDER BY s.created_at, s.id`，使載入順序固定。建立時間不同時，PostgreSQL 與 `InMemoryRepository` 結果一致；建立時間完全相同時不一致，見「接手核對」。
- 舊路徑殘留檢查：
  - `git grep -n "screening_clear\|_newer_failed_screening_for" apps/api/src/modules/aml_cft/`：
    - `apps/api/src/modules/aml_cft/service.py:376: elif (newer_failed := self._newer_failed_screening_for(state, screening)) is not None:`
    - `apps/api/src/modules/aml_cft/service.py:404: decided_at=now, valid_until=screening.expires_at, safe_reason_code="screening_clear", case_id=None,`
    - `apps/api/src/modules/aml_cft/service.py:1117: def _newer_failed_screening_for(state: StoreState, screening: AmlScreening) -> AmlScreening | None:`
  - 模組內只有唯一一條 `clear` 判定路徑，沒有新舊兩套並行邏輯。
- 未變更範圍確認：未改動 `http.py`、`apps/admin`、`workers`、`api/openapi.yaml`／共用契約產生檔、`registry.json`、`.github/workflows/ci.yml` 或資料庫 migration；未新增未核定政策門檻；原檢核與核決歷史均保留。

## 修正後驗證結果（實跑 SHA `9e14a7a12ea9e11c3287395569b71aad3bfe72d0`）

全部使用 `.venv` Python 3.12（`PY="${VENV_PY:-.venv/bin/python}"`、`PYTHONPATH=.:apps/api/src`、`PYTHONDONTWRITEBYTECODE=1`），分段於前景執行並等待結束：

> `tests/modules/aml_cft` 全目錄 `--collect-only -q` 共計 **`178 tests collected in 2.63s`**；下列五段加總 `7 + 21 + 50 + 78 + 22 = 178`，完整覆蓋全套且 **0 略過**（新增案例 0 略過，既有案例亦無略過項目）。

```bash
PY="${VENV_PY:-.venv/bin/python}"
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
# S1
"$PY" -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_recorded_gap_fix.py
# S2
"$PY" -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_subflow_gap_fixes.py tests/modules/aml_cft/test_ux5_subflow_behavior.py
# S3
"$PY" -m pytest -q -rs --tb=short tests/modules/aml_cft/test_contract_worker_http.py tests/modules/aml_cft/test_security_automation.py tests/modules/aml_cft/test_uat.py tests/modules/aml_cft/test_ui_contract.py
# S4
"$PY" -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_case_recovery.py tests/modules/aml_cft/test_ux5_evidence_selection.py tests/modules/aml_cft/test_ux5_filing_composition.py tests/modules/aml_cft/test_ux5_filing_http.py tests/modules/aml_cft/test_ux5_filing_lifecycle.py tests/modules/aml_cft/test_ux5_filing_native_entry.py tests/modules/aml_cft/test_ux5_filing_schema.py
# S5 (PG16 via pgserver)
"$PY" -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_aml_migration.py tests/modules/aml_cft/test_ux5_persistence_recovery.py tests/modules/aml_cft/test_ux5_summary_composition.py
# Q
"$PY" -m pytest -q -rs --tb=short qa/test_ux_v4_aml.py
# C
"$PY" -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
# PG (從本文件末段取出執行後刪除暫存檔)
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/aml_cft/ux5-recorded-gap-fix.md > /tmp/ux5_aml_dev14_pg_probe.py
"$PY" -m pytest -q -rs --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_aml_dev14_pg_probe.py
rc=$?; rm -f /tmp/ux5_aml_dev14_pg_probe.py; exit $rc
```

| 段落 | 退出碼 | 通過 | 失敗 | 略過 | 耗時／備註 |
| --- | ---: | ---: | ---: | ---: | --- |
| S1：`test_ux5_recorded_gap_fix.py` | 0 | 7 | 0 | 0 | 72.86s（2 warnings；新增案例全通過） |
| S2：`test_ux5_subflow_gap_fixes.py`、`test_ux5_subflow_behavior.py` | 0 | 21 | 0 | 0 | 286.40s（2 warnings；DEV-12/13 全通過） |
| S3：`test_contract_worker_http.py`、`test_security_automation.py`、`test_uat.py`、`test_ui_contract.py` | 0 | 50 | 0 | 0 | 6.46s |
| S4：`test_ux5_case_recovery.py`、`test_ux5_evidence_selection.py`、`test_ux5_filing_{composition,http,lifecycle,native_entry,schema}.py` | 0 | 78 | 0 | 0 | 229.87s（2 warnings） |
| S5：`test_ux5_aml_migration.py`、`test_ux5_persistence_recovery.py`、`test_ux5_summary_composition.py` | 0 | 22 | 0 | 0 | 155.10s（2 warnings；PG16 實庫 via `pgserver`） |
| **合計：`tests/modules/aml_cft` 全套** | **0** | **178** | **0** | **0** | 與 `--collect-only` 178 相符；既有略過項目：無 |
| Q：`qa/test_ux_v4_aml.py` | 0 | 4 | 0 | 0 | 35.32s（2 warnings） |
| C：`test_ci_integration.py -k covers_all_storage` | 0 | 1 | 0 | 0 | 8.40s（45 deselected；新增測試未引入 PG 相依，不影響 `ci.yml` 清單） |
| PG：`test_uc17_a_e01_stale_clear_on_postgres` | 0 | 1 | 0 | 0 | 10.91s（拋棄式 PG16 + migration 0001–0005 + `PostgresRepository`） |

> 說明：上述 `2 warnings` 均為既有依賴 deprecation warning（`fastapi/telemetry/_api.py` `opentelemetry._logs` 與 `fastapi/testclient.py` `StarletteDeprecationWarning`）。S1 首跑（`5519b401`）時新加的 `test_latest_newer_failure_wins_over_earlier_failure_and_intermediate_approval` 使用了 7 字元 `Idempotency-Key`（`mf-cb-c`）觸發 `_KEY_RE` 驗證錯誤（6 passed, 1 failed）；修正為符合契約長度的 `multi-*`（`9e14a7a1`）後 S1–S5、Q、C、PG 全數退出 0。

## 接手核對（Claude2，推送者）

Antigravity2 為實作者，上表為其回報結果。以下由 Claude2 在 `69c0bdf32dddb14502cbf85e9d877a467e66f8e0` 前景實跑，產品程式與測試和 `9e14a7a1` 相同。

| 範圍 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: |
| S1 新增測試 | 0 | 7 | 0 | 0 |
| S2 | 0 | 21 | 0 | 0 |
| S3 | 0 | 50 | 0 | 0 |
| S4 | 0 | 78 | 0 | 0 |
| S5（PG16） | 0 | 22 | 0 | 0 |
| `tests/modules/aml_cft` 合計 | 0 | 178 | 0 | 0 |
| `qa/test_ux_v4_aml.py` | 0 | 4 | 0 | 0 |
| PG16 一致性探測 | 0 | 1 | 0 | 0 |

同一份新增測試與 PG16 探測改配基準 `2c7d5bda` 的 AML 模組時都退出 `1`，`assert 'approved' == 'pending'` 重現。

**待審查者裁定：建立時間完全相同時，兩種儲存結果不同。** `_newer_failed_screening_for` 在 `created_at` 相同時以載入順序判斷先後。記憶體保留建立順序；PostgreSQL 依隨機 `id` 排序，無法還原建立順序。以 PG16 固定時鐘並指定 `id` 實測，B 先回 `error`、A 再回 `clear`：

| 條件 | PG16 結果 | 記憶體結果 |
| --- | --- | --- |
| A 的 `id` 小於 B | `pending` | `pending` |
| A 的 `id` 大於 B | `approved`（錯誤核准） | `pending` |

觸發條件是同一申請的兩次檢核建立時間在微秒精度上相同。本次接手只做核對與送審，未改產品程式。若需修正，可將同時間的失敗一律視為較新，兩邊都不核准；代價是同一微秒重新發出的檢核也須再發一次，並須調整 `test_same_timestamp_fixed_clock_ordering_blocks_older_clear_and_allows_retry`。

## §0.7 交接證據表（對應全部驗收項）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1. 說明文件列出 DEV-13 缺口在最新主線的重現結果與選定項目及理由 | 本文件「DEV-13 缺口清單與候選項目在最新主線的重現結果」；`project/ux-v5-workpackets/UX5-AML.md` UC-17-A 至 UC-17-D | `2c7d5bda` 重跑 DEV-12／DEV-13 探測確認 `UC-17-A-E01` 可重現、`UC-17-C-E02` 刻意解耦且已由既有測試依賴 | DEV-12 exit 1（7 failed, 3 passed）、DEV-13 timeout exit 1（1 failed）；證據見本文件第 1 節 | 其餘缺口（G1/G2/G3 逾時/G5–G8）需範圍外檔案或政策核定，接回 `UX5-AML` |
| 2. 選定缺口修正前從正式 HTTP 或服務入口重現失敗並保留命令與輸出 | `tests/modules/aml_cft/test_ux5_recorded_gap_fix.py`；正式 HTTP 路由 `POST /api/v1/webhooks/aml-screenings`、`GET /applications/{id}/business-clearance` | `94f8f6b6`：`assert 'approved' == 'pending'`（exit 1）→ 修正後通過 | 見本文件「修正前失敗重現」；命令退出碼 `1`，`1 failed, 2 warnings in 19.36s` | 無 |
| 3. 修正後同一案例通過且核對終態、版本、稽核紀錄與事件次數 | `service.py` `receive_aml_screening`、`_newer_failed_screening_for`；`postgres_repository.py` `_Unit.load_screenings`；`test_ux5_recorded_gap_fix.py`（含 `error`、`timeout`、延後回收後晚到 `clear`、同時間戳、多筆失敗+中間核准） | 修正前 `approved` → 修正後維持 `pending`（id/version/events 不變，稽核精確記錄 `m04.receive_aml_screening`、`m04.get_business_clearance`、`m04.list_aml_check_statuses`），重發新檢核 C `clear` 可正常核准且版本 +1、事件 +1 | S1 exit 0（`7 passed, 0 skipped`）及 PG 探測 exit 0（`1 passed`），實跑 `9e14a7a1` | 建立時間完全相同時 PostgreSQL 可能仍核准，見「接手核對」 |
| 4. 包含越權遭拒、過期版本遭拒及同一命令重送不重複建立資料的負向案例 | `test_ux5_recorded_gap_fix.py::test_negative_paths_unauthorized_stale_version_and_idempotent_replay` | 越權 403 且無狀態變更並記錄 5 筆 `rejected` 稽核；聲明與核准過期版本 412（`stale_version`／`stale_assessment`）；`start_aml_screening` 與 `receive_aml_screening` 重送回 `Idempotency-Replayed: true` 且不重複建立資料／事件／稽核；重複 callback 回 `duplicate`；同 key 不同 payload 回 409 | S1 exit 0（`7 passed, 0 skipped`），實跑 `9e14a7a1` | 無 |
| 5. 一般業務角色只取得中性狀態且受限案情與申報內容不外洩 | `test_ux5_recorded_gap_fix.py::test_business_roles_receive_only_neutral_status_and_no_restricted_or_filing_leakage` | `sales`、`service-agent`、`finance-operator`、`platform-admin`、`compliance-supervisor` 只取得 `{application_id, status: "pending"}`；存取 `/aml/cases`、詳情、申報讀寫皆 403 且不含案情／申報／名單秘密；`business-clearance` 不洩漏內部細節 | S1 exit 0（`7 passed, 0 skipped`），實跑 `9e14a7a1` | 瀏覽器／真實角色 UI 驗證屬母卡 `UX5-AML` |
| 6. 原檢核與核決歷史保留且未核定政策不新增正式門檻 | `service.py` `receive_aml_screening`；S1、S2、PG 探測 | 較舊檢核 `A` 保留 `clear` 與結果資產（`expires_at=None`）；較新失敗 `B` 保留 `error` 與 `manual_required=True`；原 clearance／outbox 歷史完整保留；未新增未核定政策值 | S1 exit 0（7 passed）、S2 exit 0（21 passed）、PG exit 0（1 passed），實跑 `9e14a7a1` | 法定保存與複核週期仍待 `BIZ-AML-01` 核定 |
| 7. 被取代的判斷已刪除且模組內沒有新舊兩套路徑 | `service.py` L363–407、L1117–1135 | 刪除 `clear` 分支無條件核准落入與無條件 `events.append(...)`，僅留唯一判定路徑 | `git grep -n "screening_clear\|_newer_failed_screening_for" apps/api/src/modules/aml_cft/` 僅 3 處命中（定義、呼叫、核准理由） | 無 |
| 8. `tests/modules/aml_cft` 全套與 `qa/test_ux_v4_aml.py` 退出 0 且新增案例零略過並另列既有略過項目 | S1–S5、Q、C、PG | 全部退出 0；新增 7 例 0 略過；全套 178 例 0 略過（無既有略過項目） | `9e14a7a1`：S1–S5 合計 `178/178`、Q `4/4`、C `1/1`、PG `1/1` | 未執行瀏覽器 E2E／Compose（VM 限制） |
| 9. 差異只含核准範圍且同版 CI 通過並由未參與實作與推送者獨立審查 | `git diff --name-only 2c7d5bda..HEAD` | 僅含 `apps/api/src/modules/aml_cft/{service,postgres_repository}.py` 與 `tests/modules/aml_cft/{test_ux5_recorded_gap_fix.py,ux5-recorded-gap-fix.md}` | 由 Claude2 沿原分支普通推送並開 PR | **待辦**：同版 hosted CI，及由未參與實作與推送者進行獨立審查 |

## 接回母卡 UX5-AML 的剩餘缺口

- `UC-17-C-E02`：關係核決與受限申報生命週期刻意解耦（見 DEV-13 G9 與 `test_ux5_filing_lifecycle.py`），`closed` 終態條件與申報時限來源仍待政策核定。
- G1（退款未擋 AML 未放行）、G2（複核案未連回原限制案）、G3 逾時路徑（`workers/tasks/aml_cft/tasks.py` `_mark_manual_required`）、G5（分層限制範圍與解除條件）、G6（失敗檢核查詢路由／工作項）、G7（對客中性補證通知）、G8（下次檢核日與週期排程）均不在本卡範圍，保留接回 `UX5-AML`。
- `UX5-AML` 原卡之 `UX5-FOUNDATION` 相依、S17.1–S17.3 畫面與正式外部驗收均維持不變。

## PG16 一致性探測（可重跑）

使用拋棄式 PG16、正式 migration `0001–0005` 與 `PostgresRepository` 驗證 `UC-17-A-E01`；未置入 `tests/modules/aml_cft/` 以維持 `.github/workflows/ci.yml` 的 PG16 測試清單一致（已通過 `covers_all_storage`）。

```python
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from modules.aml_cft.domain import utc_now
from tests.modules.aml_cft.test_ux5_persistence_recovery import (  # noqa: F401
    ADAPTER, APP, CUSTOMER, HIT, KYC, OFFICER, pg,
)


def test_uc17_a_e01_stale_clear_on_postgres(pg):
    def start(policy):
        service = pg.service()
        return service.start_aml_screening(
            OFFICER,
            dict(
                application_id=APP,
                customer_id=CUSTOMER,
                kyc_submission_id=KYC,
                screening_policy_version=policy,
                scope=["sanctions"],
                restricted_identity_asset_id=HIT,
                reason_code="periodic_review",
            ),
            idempotency_key=f"dev14-pg-{uuid4()}",
        ).data["id"]

    def receive(screening_id, result, list_version):
        service = pg.service()
        now = utc_now()
        return service.receive_aml_screening(
            ADAPTER,
            dict(
                screening_id=screening_id,
                event_id=str(uuid4()),
                provider_ref="synthetic-watchlist",
                list_version=list_version,
                screened_at=(now - timedelta(minutes=1)).isoformat(),
                result=result,
                restricted_result_asset_id=HIT,
                result_sha256=sha256(HIT.encode()).hexdigest(),
            ),
            webhook_timestamp=str(int(now.timestamp())),
            webhook_nonce=uuid4().hex,
            integration_key_id="synthetic",
            idempotency_key=f"dev14-cb-{uuid4()}",
        ).data

    def latest_clearance():
        return pg.db.execute(
            """SELECT id, decision, version, safe_reason_code, policy_version
               FROM aml.business_clearance WHERE application_id=%s
               ORDER BY version DESC LIMIT 1""",
            (APP,),
        ).fetchone()

    def outbox_count():
        return pg.db.execute(
            "SELECT count(*) FROM core.outbox WHERE producer='M04' AND event_type='business_clearance.changed'"
        ).fetchone()[0]

    def screening_row(screening_id):
        return pg.db.execute(
            "SELECT status, expires_at, manual_required FROM aml.screening WHERE id=%s",
            (screening_id,),
        ).fetchone()

    screening_a = start("policy-v1")
    screening_b = start("policy-v2")
    assert receive(screening_b, "error", "list-v18")["status"] == "accepted"

    pending = latest_clearance()
    assert pending[1] == "pending" and pending[3] == "manual_required"
    assert screening_row(screening_b) == ("error", None, True)
    events_before = outbox_count()

    # Older screening A reports clear after newer screening B failed.
    assert receive(screening_a, "clear", "list-v17")["status"] == "accepted"
    assert latest_clearance() == pending
    assert outbox_count() == events_before
    assert screening_row(screening_a) == ("clear", None, False)
    assert screening_row(screening_b) == ("error", None, True)

    # Fresh retry C clears normally while preserving A and B history.
    screening_c = start("policy-v3")
    assert receive(screening_c, "clear", "list-v19")["status"] == "accepted"
    approved = latest_clearance()
    assert approved[1] == "approved" and approved[2] == pending[2] + 1 and approved[4] == "policy-v3"
    assert outbox_count() == events_before + 1
    assert screening_row(screening_c)[0] == "clear" and screening_row(screening_c)[1] is not None
    assert screening_row(screening_a) == ("clear", None, False)
    assert screening_row(screening_b) == ("error", None, True)
```
