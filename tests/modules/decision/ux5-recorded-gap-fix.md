# UX5-DECISION-DEV-11　已記錄子流程缺口修正（G6 缺證識別）

接回母卡 `UX5-DECISION`（[UX5-DECISION 工作包](../../../project/ux-v5-workpackets/UX5-DECISION.md)），接回位置為第 4 節 **UC-05-C 步驟 1（來源缺證、過期或撤銷）**／W04。母卡 `UX5-DECISION` 的狀態、候選、相依（`UX5-FOUNDATION`）與正式外部驗收均保留不變。

本報告只使用合成測資；未修改 `research` 模組、`apps/admin`、共用契約產生檔、`api/openapi.yaml`、`registry.json` 或 `.github/workflows/ci.yml`。

## 基底與前置確認

- 分支：`antigravity2/ux5-decision-dev-11`
- 基底 SHA（`origin/dev`）：`4c109891752d83eaeb8863582cbfb30fe0306e1a`
- 含 DEV-10 確認：`git merge-base --is-ancestor c3cb2dff8b680fa9101b3ccb78324819f8a9c9e2 HEAD` → `ANCESTOR_OK`
- `c3cb2dff` 之後的提交檢查：`4c109891` 僅包含 `#510`（`UX5-RESEARCH-DEV-16`，涉及 `apps/admin/src/features/report_signature/**`、`apps/admin/src/screens/research.tsx` 及簽署畫面測試），未觸及 `apps/api/src/modules/decision` 或 `apps/api/src/modules/pantheon_intake`。
- 因此無任何後續交付修掉 DEV-10 的 G1 至 G11。

## G1 至 G11 在最新主線 `4c109891` 的重現結果與選題理由

全數執行方式：自 [ux5-subflow-behavior.md](ux5-subflow-behavior.md) 末段取出 `test_g1`～`test_g11`，於本機 `.venv` Python 3.12.3 執行：

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/decision/ux5-subflow-behavior.md > /tmp/ux5_decision_gaps_dev11.py
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_decision_gaps_dev11.py
```

結果：**退出碼 1，`11 failed, 2 warnings in 170.84s (0:02:50)`**，G1 至 G11 全部仍可重現。

依派工優先序：**UC-05-B 相同編號內容衝突 → UC-05-C 來源過期或撤銷／缺證 → UC-05-A 收件責任 → 其他（UC-05-D）**，逐項核對可否在核准範圍（`decision/{http,intake,repository,service,source_authority}.py`、`pantheon_intake/{http,repository,service}.py`）內完整修正且不破壞契約與 DEV-10 既有通過斷言：

| 編號 | 子流程 / 優先序 | `4c109891` 重現結果 | 實際失敗輸出摘要 | 處置 | 不能選用／選用理由 |
| --- | --- | --- | --- | --- | --- |
| G3 | UC-05-B / 1 | 仍可重現（FAIL） | `AssertionError: ['retain_original']` / `assert (1, 1) == (2, 2)` | 略過 | 需在封閉的 `api/openapi.yaml` 新增 `DecisionActionCode`、`DecisionTimelineEntry.action` 及 `DecisionCase` 版本保留欄位（`additionalProperties: false`），違反規則 4（不得改共用契約）。 |
| G4 | UC-05-B / 1 | 仍可重現（FAIL） | `422 DECISION_SCHEMA_INVALID`（`action`） | 略過 | 需在 `api/openapi.yaml` 新增 `query_source` 操作列舉值與時間軸列舉值，且維運角色對應尚未核定，違反規則 4。 |
| G11 | UC-05-B / 1 | 仍可重現（FAIL） | `repeated["received_at"] == accepted["received_at"]` 且案件快照不變 | 略過 | `DecisionIntakeReceipt` 與 `DecisionCase` 為封閉 schema（`additionalProperties: false`），`postgres_repository.py` 不在 `write_scopes`，且既有通過測試（`qa/test_ux_v4_decision.py`、`test_ux5_source_recovery.py`、`test_ux5_subflow_behavior.py` 的 `a_e01`/`b_n01`/`c_n01`）嚴格斷言 `repeated.json() == {**accepted.json(), "status": "duplicate"}` 與案件不變；改動會違反規則 4 與驗收第 6 項。 |
| G1 | UC-05-C / 2 | 仍可重現（FAIL） | `delivered=[('suppressed', None)]`, `case['state']='handed_off'`, `published=[('published', 1)]` | 略過 | 模型決策交接後的簽署與發布經由 `apps/api/src/modules/research/http.py`（`SyntheticDecisionReadPort.get_case_for_review`）與 `apps/api/src/modules/publication/audience.py`（`resolve_signed_audience`），兩者均未對模型決策呼叫 `decision/intake.py`；規則 4 禁止修改 `research` 模組，且 `publication` 不在 `write_scopes`。 |
| G2 | UC-05-C / 2 | 仍可重現（FAIL） | `assert publication.id in closed.text` 失敗 | 略過 | 需在封閉的 `api/openapi.yaml` `DecisionCase` 新增受影響發布件／受眾欄位、修改 `decision/research.py` 與 `decision/composition.py`（均不在 `write_scopes`）及 `apps/admin`，違反規則 4。 |
| G7 | UC-05-C / 2 | 仍可重現（FAIL） | `vague=200`, `precise=422 DECISION_SCHEMA_INVALID` | 略過 | 需在封閉的 `api/openapi.yaml` `DecisionInboxAction` 新增 `items`／`due_at`、改動 `apps/admin`，且期限規則待核定，違反規則 4。 |
| **G6** | **UC-05-C / 2** | **仍可重現（FAIL）** | `AssertionError: ('證據重複、不存在、雜湊不符或超出 Portfolio 範圍。', 1, 'received')` | **選定修正** | 可在 `apps/api/src/modules/decision/intake.py`（`DecisionIntake.verify_evidence`）與 `apps/api/src/modules/decision/service.py`（`DecisionInbox.act` 傳入 `decision_case_id`）內完整修正，不需改動 `api/openapi.yaml`、`research`、`publication`、`apps/admin`、`registry.json` 或 `ci.yml`，並保持與 DEV-10 既有通過案例完全相容。 |
| G5 | UC-05-A / 3 | 仍可重現（FAIL） | `AssertionError: no audit, no quarantine` | 略過 | `DECISION_SOURCE_SCOPE` 不在 `api/openapi.yaml` 的 `DecisionSourceQuarantine.reason_code` 列舉內；且新增稽核紀錄會破壞 DEV-10 已通過的 `test_a_e01_a_refused_source_creates_no_work_and_the_same_event_returns_once`（`model_*` 斷言 `isolated = {}`）。 |
| G10 | UC-05-A / 3 | 仍可重現（FAIL） | `{'owner_actor_id', 'due_at'}` 缺漏 | 略過 | 需在封閉的 `api/openapi.yaml` `DecisionCaseSummary` 新增欄位，且自動分派與 SLA 期限規則待核定，違反規則 4。 |
| G8 | UC-05-D / 4 | 仍可重現（FAIL） | 缺 `{'assumptions', 'direction', 'risks', 'valid_until'}` | 略過 | 需改動封閉的 `api/openapi.yaml` `DecisionFormalResearch` 與 `apps/api/src/modules/decision/research.py`（不在 `write_scopes`）。 |
| G9 | UC-05-D / 4 | 仍可重現（FAIL） | `formal_research=[]` 且拒絕訊息通用 | 略過 | 需改動封閉的 `api/openapi.yaml`、`apps/api/src/modules/decision/research.py`（不在 `write_scopes`）及 `apps/admin`。 |

## 選定缺口：G6 的契約邊界說明

- `UC-05-C 步驟 1` 規格要求：「顯示缺少哪份資料、來源時間及引用決策」。
- `api/openapi.yaml` 中 `DecisionSourceBlock.reason_code` 未包含 `DECISION_EVIDENCE_INVALID`，且 DEV-10 已通過的 `test_c_n01_the_source_supplements_and_the_same_case_reaches_research` 明確斷言缺證時 `take` 以 `refuse(..., "take", 422, "DECISION_EVIDENCE_INVALID")` 拒絕（零寫入、`source_block` 維持為 `None`）。
- 因此本修正保留 `422 DECISION_EVIDENCE_INVALID` 與零寫入語意（不擅自修改封閉的 OpenAPI schema 或破壞 `c_n01`），在單一權威入口 `DecisionIntake.verify_evidence` 產生具體錯誤明細（指出缺少／重複／無效的 `asset_id` 清單、來源時間 `data_at`／`decided_at`，以及引用決策 `decision_case_id`、`event_id`、`event_version`、`portfolio_ref`），並由 `DecisionInbox.act` 傳入 `decision_case_id=case.id`。若未來須把缺證持久化為案件上的 `source_block` 狀態，應另開含 `api/openapi.yaml` 與 `apps/admin` 範圍的契約變更卡協調。

## 修正前最小重現（正式 HTTP 入口）

命令：

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/decision/ux5-subflow-behavior.md > /tmp/ux5_decision_gaps_dev11.py
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_decision_gaps_dev11.py -k test_g6
```

退出碼：`1`

輸出：

```text
F                                                                        [100%]
=================================== FAILURES ===================================
_______________ test_g6_the_case_shows_which_evidence_is_missing _______________
/tmp/ux5_decision_gaps_dev11.py:88: in test_g6_the_case_shows_which_evidence_is_missing
    assert asset_id in refused.text or after["source_block"], (refused.json()["detail"], after["version"], after["state"])
E   AssertionError: ('證據重複、不存在、雜湊不符或超出 Portfolio 範圍。', 1, 'received')
E   assert ('8f7125fc-bc7b-5f2c-a8d8-f4e891a4c462' in '{"type":"https://example.invalid/problems/decision_evidence_invalid","title":"DECISION_EVIDENCE_INVALID","status":422...","detail":"證據重複、不存在、雜湊不符或超出 Portfolio 範圍。","correlation_id":"80ee8926-eeb1-46d9-9941-7bc04708a515","retryable":false}' or None)
E    +  where '{"type":"https://example.invalid/problems/decision_evidence_invalid","title":"DECISION_EVIDENCE_INVALID","status":422...","detail":"證據重複、不存在、雜湊不符或超出 Portfolio 範圍。","correlation_id":"80ee8926-eeb1-46d9-9941-7bc04708a515","retryable":false}' = <Response [422 Unprocessable Entity]>.text
1 failed, 10 deselected, 2 warnings in 32.16s
```

## 修正實作與舊路徑清除

- `apps/api/src/modules/decision/intake.py`：
  - 新增 `_evidence_error_detail`（遵守 `api/openapi.yaml` `Problem.detail` `maxLength: 2000` 上限；超長時僅截斷 `asset_id` 清單並保留 ` ...（共 N 筆）`、`來源時間` 與 `引用決策`）。
  - 改寫 `DecisionIntake.verify_evidence(self, source, event, *, decision_case_id=None)`，同時**刪除兩處舊的通用錯誤字串** `證據重複、不存在、雜湊不符或超出 Portfolio 範圍。`：
    - 空證據清單明確回報 `422 DECISION_EVIDENCE_INVALID`（`（未提供證據）`）並附 `data_at`、`decided_at` 與引用決策。
    - 重複 `asset_id` 於呼叫 `_evidence_exists` 前即回報重複的 `asset_id` 清單。
    - 查核全部證據項目並回報所有缺失／雜湊不符／超出範圍的 `asset_id`（不列有效項目），維持 `_evidence_exists` 例外即丟出可重試 `503 DECISION_SOURCE_QUERY_UNKNOWN`。
  - `DecisionIntake.authorize_research` 新增相容的選填關鍵字參數 `decision_case_id: str | None = None` 並轉傳至 `verify_evidence`，未更動 `apps/api/src/modules/research/http.py` 呼叫端。
- `apps/api/src/modules/decision/service.py`：
  - `DecisionInbox.act` 呼叫 `self.intake.verify_evidence(case.source, case.event, decision_case_id=case.id)`。
- 殘留檢查：`git grep -n "證據重複、不存在、雜湊不符或超出 Portfolio 範圍" apps/` → **無任何命中（`ZERO_OLD_STRING_IN_APPS`）**，模組內沒有新舊兩套路徑。

## 修正後最小重現（正式 HTTP 入口）

命令：

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/decision/ux5-subflow-behavior.md > /tmp/ux5_decision_gaps_dev11.py
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_decision_gaps_dev11.py -k test_g6
rc=$?
rm -f /tmp/ux5_decision_gaps_dev11.py
exit $rc
```

退出碼：`0`

輸出：

```text
.                                                                        [100%]
1 passed, 10 deselected, 2 warnings in 35.75s
```

## 測試結果（本機 `.venv` Python 3.12.3，全數合成測資）

> 註：`tests/modules/decision` 總收集數 `--collect-only -q` 為 **`167 tests collected in 10.50s`**；下列各分段加總 `7 + 13 + 37 + 43 + 29 + 38 = 167`，完整覆蓋整個目錄且零略過。

| 命令／分段 | 退出碼 | 通過 | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | ---: | --- |
| `test_g6`（由 `ux5-subflow-behavior.md` 取出） | 0 | 1 | 0 | 0 | 另有 10 例未選取（2 warnings） |
| `tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 | 0 | 0 | 另有 45 例未選取；確認新增測試檔未引入 PG 相依破壞登錄 |
| `tests/modules/decision/test_ux5_recorded_gap_fix.py` | 0 | 7 | 0 | 0 | 新增回歸與負向測試（2 warnings，117.78s） |
| `tests/modules/decision/test_ux5_subflow_behavior.py` | 0 | 13 | 0 | 0 | DEV-10 既有案例，未改動任何斷言（228.51s） |
| `test_ux5_source_recovery.py`、`test_ux5_source_authority.py`、`test_ux5_snapshot_consistency.py` | 0 | 37 | 0 | 0 | 504.36s |
| `test_ux5_shared_research_support.py` | 0 | 43 | 0 | 0 | 951.53s |
| `test_ux5_host_registration.py`、`test_ux5_persistent_composition.py` | 0 | 29 | 0 | 0 | 289.36s |
| `test_ux5_postgres_recovery.py`、`test_ux5_postgres_composition.py` | 0 | 38 | 0 | 0 | 含 20 例 PostgreSQL 160002（588.02s） |
| **`tests/modules/decision` 合計** | **全 0** | **167** | **0** | **0** | 與 `--collect-only` 收集數 167 完全相符 |
| `tests/modules/pantheon_intake` | 0 | 110 | 0 | 0 | 含 15 例 PostgreSQL 160002（270.52s） |
| `qa/test_ux_v4_decision.py` | 0 | 21 | 0 | 0 | 391.57s |

## §0.7 驗收對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| G1–G11 在最新主線重現與選題理由 | 本文件〈G1 至 G11 在最新主線 `4c109891` 的重現結果與選題理由〉 | `4c109891` 上 11 項皆 FAIL；依優先序與核准範圍選定 **G6** | `ux5-subflow-behavior.md` 抽出重現（exit 1，`11 failed`）；見上表 | `origin/dev` 另有 `2cf11015`（`UX5-PRICING-DEV-15`），未觸及 decision／pantheon_intake |
| 修正前正式 HTTP 入口重現失敗 | `DecisionIntake.verify_evidence`、`DecisionInbox.act` | `4c109891`：`422` detail 為通用字串，無 `asset_id`（exit 1）→ 修正後 `test_g6` exit 0 | 命令與完整輸出見〈修正前最小重現〉與〈修正後最小重現〉 | 僅回傳於 `422` detail，未持久化為 `source_block`（受限於封閉 `api/openapi.yaml`） |
| 修正後終態、版本、稽核與副作用核對 | `intake.py` `_evidence_error_detail`／`verify_evidence`、`service.py` `act` | 拒收時零寫入（`version=1`、`state=received`、`source_block=None`）；補回後 `version=2`、`state=opened`、`audits/events/receipts` 各 +1；`supplement` 交接同理（`candidates/reviews` 各 +1） | `test_ux5_recorded_gap_fix.py`（7 passed, exit 0） | 合成環境；不含真實外部 Pantheon 權威 |
| 負向案例：越權、過期版本、命令重送冪等 | `service.py` `act` 權限與 `If-Match` 與收據重播檢查在 `verify_evidence` 之前 | `sales`/`analyst-reviewer` 403、`analyst-2` 403、`assign_research` 非主管 403、舊版 `If-Match: "1"` 412 皆零寫入且不洩漏 `asset_id`；`take`/`supplement`/intake 同鍵重送皆回重播且零重複建資料；暫時查詢失敗維持 503 `retryable=true` | `test_ux5_recorded_gap_fix.py`（7 passed, exit 0） | 無 |
| 被取代判斷已刪除、無雙軌路徑 | `apps/api/src/modules/decision/intake.py` | 已刪除兩處舊通用字串 | `git grep -n "證據重複、不存在、雜湊不符或超出 Portfolio 範圍" apps/` 無命中 | 無 |
| DEV-10 已符合案例維持通過且未放寬斷言 | `tests/modules/decision/test_ux5_subflow_behavior.py` 未變更 | 13 passed, 0 failed, 0 skipped | exit 0（228.51s） | 無 |
| 模組全套與 `qa/test_ux_v4_decision.py` 退出 0 且新增零略過 | `tests/modules/decision`、`tests/modules/pantheon_intake`、`qa/test_ux_v4_decision.py` | `167 passed` / `110 passed` / `21 passed`，全 0 失敗 0 略過 | 見〈測試結果〉表；`covers_all_storage` 1 passed | 無 |
| 核准範圍、同版 CI 與獨立審查 | 本分支僅變更 4 檔（`intake.py`、`service.py`、`test_ux5_recorded_gap_fix.py`、`ux5-recorded-gap-fix.md`） | 本地已提交，未改共用契約／`research`／`apps/admin`／`ci.yml` | 本機無 GitHub 推送憑證；未執行 `git push` | 待 Supervisor 安排 Claude2 接續同分支推送、開 PR、跑 hosted CI 並由未參與實作／推送者獨立審查 |

## 接續與外部項目說明

- 本工作環境無 GitHub 推送憑證，依派工規則 7 僅於本卡分支 `antigravity2/ux5-decision-dev-11` 完成本地提交，保持工作樹乾淨，不反覆嘗試推送。
- 接回位置：`UX5-DECISION`（UC-05-C 步驟 1／W04）。待 Claude2 推送同分支開立 PR，完成 hosted CI 與非實作／非推送者獨立審查。
