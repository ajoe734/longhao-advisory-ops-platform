# UX5-AUDIT-DEV-12｜稽核命令的 JSON 欄位唯一性

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的 W01–W03 與 W05。影響 UI-32 `/audit/evidence` 的 S20.1 計畫與抽樣、S20.2 取證與底稿、S20.3 缺失與報告所用命令和重試。這是本卡首輪交審，保留母卡及其驗收。

## 基準與修正位置

- 專用分支 `codex/ux5-audit-dev-12`。開工時無同名遠端分支、PR、CI 或舊候選。`git fetch origin --quiet` 後以 `git merge --ff-only origin/dev` 從 `4fb3d73cf9ce9f8346fc91a9ec540b435ad024ec` 快轉至 `3989e54b3e15bd662c4d34503ac71448c3d51934`。`git merge-base --is-ancestor 3e5d142a60992aafcd57a9f8aa08c227be7c2116 HEAD` 退出 0，含 [DEV-11](ux5-idempotency-headers.md) 的 #273，當時 `git diff --exit-code 3e5d142a HEAD -- apps/api/src/modules/audit/http.py` 退出 0。
- [PlatformRuntime.bootstrap](../../../apps/api/src/longhao_platform/app.py) 註冊 [audit/http.py](../../../apps/api/src/modules/audit/http.py) 的九個 POST。唯一的 `mutate` 先驗證人員與角色，既有計畫再由 [AuditService.check_access](../../../apps/api/src/modules/audit/service.py) 核對租戶、計畫指派或缺失責任人，接著由 `_expected_version` 檢查強 ETag。沿用 `_idempotency_key` 的標頭檢查與建立時的計畫 ID 推導，然後才讀本文。
- 原 `request.json()` 會遺失較早的同名成員。`_request_body` 現在只用 `json.loads(await request.body(), object_pairs_hook=_unique_fields)`。每個物件各自累積已解碼的欄名，第二次出現就拋出 `ValueError`，沿用 400 `AUDIT_INVALID_JSON`，在 schema、[CommandBus.execute](../../../apps/api/src/longhao_platform/bus.py) 及回執查找之前停止。無舊解析備援。
- [OpenAPI](../../../api/openapi.yaml) 的 `AuditReason.note` 是必填字串，`AuditPlanRequest.scopes` 是 1–30 個 `AuditPlanScope`，各含列舉的 `aggregate_type` 與 UUID `aggregate_id`。保留 schema、空白、UUID 及重複引用檢查。[Plan.tsx](../../../apps/admin/src/features/audit/Plan.tsx) 允許多筆範圍，[AuditApi.post](../../../apps/admin/src/features/audit/api.ts) 依原鍵、本文與版本重試。[InMemoryAtomicStore.execute](../../../apps/api/src/longhao_platform/store.py) 按租戶、執行者、命令與鍵查回執，指紋比對先於聚合版本比對。

## 逐項實測

[新增專測](test_ux5_json_member_uniqueness.py) 沿用 [QA](../../../qa/test_ux_v4_audit.py) 的 `platform`、`source_event`、`plan_body`。以合成人員與 M14 來源，經 `TestClient(create_app(runtime))` 向 `/api/v1/audit/plans` 和 `/api/v1/audit/plans/{plan_id}/approval` 送原始本文。用 `wraps` 觀察正式派送，未替換解析、授權、交易或回執邏輯。基準版另以 `PYTHONPATH=.:apps/api/src python3 -` 在同一組裝下執行 `post` 建立、`client.post` 核定與 `get` 重讀，確認下表首項的最後值覆蓋行為，退出 0。以下增量依序為聚合筆數、outbox、稽核、回執。[snapshot](test_ux5_idempotency_headers.py) 另比對四者完整副本，包含既有聚合的狀態與版本。

| 觸發或驗收 | 原始碼與測試 | 修前觀察與修後結果 | 實跑與限制 |
| --- | --- | --- | --- |
| 頂層同值、異值、跳脫後同名 | `_unique_fields`、`test_duplicate_note` | 基準版以指定複查員對 v1 草稿送 `{"note":"first","note":"last"}`，回 200，GET 讀回 v2 且只剩 `last`。三案修前均派送一次，增量 0/1/1/1。修後連 `no\u0074e` 與 `note` 並列也回 400 | A–D |
| 巢狀同值、異值及不同物件同名 | `_request_body`、`test_member_names_are_local_to_each_scope` | 第二個 scope 內重複 `aggregate_id`，舊版均 201，增量 1/1/1/1。修後均 400。兩個不同來源各自使用同名欄位仍 201，GET 讀回完整範圍與 draft v1 | A–D |
| 拒絕不派送、不寫入 | `mutate`、`reject` | 修後在新鍵與已有回執時都回 400，派送 0 次，增量 0/0/0/0，完整副本相等。Problem 狀態、錯誤碼、關聯 ID 與 no-store 正確，無 ETag 或重播標頭 | B–E，九條命令另測 18 次 |
| 單一欄位與原鍵重播 | `reject_then_commit_and_replay`、`AuditService._complete` | 拒絕後原鍵送合法本文，建立回 201，核定回 200 且 GET 為 fieldwork v2。各有一筆 `audit.plan_changed`、成功稽核及回執，核對事件、關聯與回執內容。再拒絕重複欄位後，原鍵與原版本合法重播保持狀態碼、本文和 ETag，重播標記 false → true，四者不變 | B–F |
| 授權、標頭與錯誤契約 | `test_access_and_headers_precede_duplicate_members`、`test_json_and_schema_errors_stay_distinct` | 重複本文仍先回未登入 401、缺角色或服務身分 403、跨租戶或未指派 404。缺版本 428、錯誤版本格式 422、重複冪等鍵 428。截斷、無效編碼、重複欄位尾值 null 均 400，單一 null 仍為 422 `AUDIT_INVALID_REQUEST`，全空白仍為 422 `AUDIT_REQUIRED_TEXT` | C、D，既有條件與冪等標頭回歸包含於 D |
| 交付與接回 | 本卡 handoff、PR head、GitHub bus | Antigravity2 僅獨審新候選，必要 CI 及合併結果由原流程記錄。候選 SHA 與 merge SHA 分列 | 本機未計入獨審、CI 或合併通過 |

## 版本、命令與結果

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5、Vite 8.3.8。pytest 共用 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short`，專測為 `tests/modules/audit/test_ux5_json_member_uniqueness.py`。每次 pytest 有一則 Starlette TestClient 的 httpx 棄用警告。子集合不重複計數。

- A 反例版 `646d3652e941c8df77793118dd768b40222f67be`，HTTP 同基準。
- B 修正版 `1980590c7ff7f50b6f6073fafbcf5076fb8144c6`，沿用 A 的五案。
- C–J 受測 HEAD `14238db24ebe6c1909c0dd644e6beb0098357b34`，HTTP 同 B，補強交易斷言和兩項錯誤順序測試。交審提交只新增本文件。以 `git diff --exit-code 14238db2 HEAD -- apps/api/src/modules/audit/http.py tests/modules/audit/test_ux5_json_member_uniqueness.py` 核對。完整交審 SHA 由本卡 `CANDIDATE_SHA` 與 PR head 對照。

| 編號 | 命令或 pytest 參數 | 通過／失敗／略過或檢查結果 | 退出碼 |
| --- | --- | --- | --- |
| A | 專測 `--durations=3` | 0／5／0，五案均為錯誤放行 | 1 |
| B | 同 A | 5／0／0 | 0 |
| C | 同 A | 7／0／0 | 0 |
| D | `tests/modules/audit --durations=3` | 150／0／0，含 C | 0 |
| E | 下列九路由補充檢查 | 9 條路由各 2 次拒絕及合法提交與重播 | 0 |
| F | `qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py tests/e2e/ux5_uat/test_audit.py --durations=3`，先完成 G | 43／0／0，依序 6、1、1、35 | 0 |
| G | `(cd apps/admin && ./node_modules/.bin/vite build --configLoader runner)` | 226 模組，主 JS 973.74 kB，有超過 500 kB 提示 | 0 |
| H | `node --test --test-concurrency=2 tests/modules/audit/*.test.mjs` | 189／0／0，取消 0 | 0 |
| I | `python3 scripts/validate_contracts.py` | 240 操作、407 schema、64 事件，正例 447、負例 475 | 0 |
| J | `PYTHONPATH=.:apps/api/src python3 -m longhao_platform.main --check` | 合成模式 14/14 載入，缺少 0、損壞 0 | 0 |
| K | 交審版 `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`、`git diff --check 3989e54b HEAD` | 文件、公開倉庫及空白檢查通過 | 各 0 |

H、J 使用 `pipefail` 與 `tail -17`、`head -50` 摘錄。E 只在既有測試發送函式的單鍵請求前，加送同一物件每個成員重複一次的原始本文。原請求照常執行，依序經過建立、核定、抽樣、封包、底稿、缺失、改善、複查及報告。

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
import json
from unittest.mock import patch
from qa.test_ux_v4_audit import (PlatformRuntime, PlatformConfig, ExtendedSyntheticAuth,
                                TestClient, create_app, auth)
from modules.audit.http import _components
from tests.modules.audit import test_ux5_idempotency_headers as flow
from tests.modules.audit.test_ux5_json_member_uniqueness import reject

runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=ExtendedSyntheticAuth())
send = flow.send
paths = []
def probe(client, op, *fields):
    if len(fields) == 1:
        headers = {**auth(op.actor), **dict(fields), "Content-Type": "application/json"}
        if op.versions:
            headers["If-Match"], = op.versions
        raw = json.dumps(op.body)
        reject((client, runtime), op.path, headers, raw[:-1] + "," + raw[1:])
        paths.append(op.path)
    return send(client, op, *fields)

with TestClient(create_app(runtime)) as client, patch.object(flow, "send", probe):
    flow.test_every_plan_command_accepts_the_original_key_after_rejection((client, runtime), _components())
assert len(set(paths)) == 9 and paths[::2] == paths[1::2] and len(paths) == 18
print([path.split("/")[-1] for path in paths[::2]], len(paths))
PY
```

## 驗證邊界

- F 讀取已建置的管理端靜態入口與行程內合成流程，H 使用行程內 DOM。未啟動伺服器、瀏覽器或 Docker，未驗 PG、實際代理或外部服務。
- 只改本卡 HTTP、專測和本文件。無 UI、共用 API、事件、RBAC、設定或 migration 變更。[internal_audit.plan.version](../../../database/proposals/ux-v4/audit/001_audit_plan.sql) 仍為提案。回退只需還原 HTTP 修改，無資料轉換。
- 保留母卡 UX5-FOUNDATION 相依、完整 UC-20、S20.1–S20.3 實機及營運驗收。合併後仍須由母卡取得 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。
