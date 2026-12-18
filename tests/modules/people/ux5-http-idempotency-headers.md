# UX5-PEOPLE-DEV-6｜三個 People 命令拒絕重複的 Idempotency-Key

本次補強 [UX5-PEOPLE 工作包](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 的兩段 HTTP 操作。UC-21-A（W03）涵蓋人資提案與異人核決，UC-21-B（W04）涵蓋研究待辦指派。母卡、候選與驗收條件均未修改。

## 版本與分工

- 指定起點 `f933a3ab2d97ceb957b0408f8d6d6ed900b18fab` 包含 DEV-5 的 [PR #243](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/243) 合併版 `20595accd0092857f75dd4f79c569cf16858168d`。隔離分支 `codex/ux5-people-dev-6` 在 `git fetch origin`、`git merge --ff-only origin/dev` 後的 base 為 `52fdd72379a9763a447964a3c9d41a42dfb3c9d3`。兩版之間無 People 程式或測試差異。
- 開工時無本卡遠端分支、PR、候選或退修。核對任務板、worktree、PR 及路由歷史後，未見等效交付或其他寫入者。#208 已含 DEV-5，寫入範圍為歸屬模組。#67 屬舊 UX4 工作，兩者仍以首值讀鍵。
- A `71aae75e2e7ec2b33df7d1df4e0aafd8c069a353` 只新增[專測](test_ux5_http_idempotency_headers.py)，保留 base 產品碼。B `22d754adbc2f0b6aa63209443a00a72a4bc411d9` 是修正與實測 head，只改 [People HTTP](../../../apps/api/src/modules/people/http.py)。其後只加入本證據文件。完整交審 head 另記於 PR 本文及本卡 `CANDIDATE_SHA`，合併 SHA 由 GitHub bus 另記。
- Codex 唯一作者。Antigravity2 負責同一候選的唯讀獨審。

## 入口、契約與儲存

[create_app](../../../apps/api/src/longhao_platform/http.py) 掛載 `people_router(runtime.people, current_principal)`。三個 POST 都先以 `Depends(auth)` 經 [PeopleAuthenticator](../../../apps/api/src/modules/people/integration.py) 取得目前身分與權限，身分解析仍可讀租戶投影。下表路徑均在 `/api/v1/people` 下。

| 路徑與合成操作者 | 服務方法與版本依據 | 單鍵首次提交的投影及命令增量 |
| --- | --- | --- |
| `/staff/{staff_id}/changes`，hr-operator | `request_change`，人員版本 | 201，版本 1 → 2，新增提案，`people.change_requested` 一筆 |
| `/changes/{change_id}/decision`，hr-supervisor | `decide_change`，提案版本 | 200，提案 1 → 2、人員 2 → 3，`people.change_approved` 一筆 |
| `/work-items/{report_version_id}/actions`，research-supervisor | `change_work`，待辦版本 | 200，版本 1 → 2，指派合格承辦人並保存歷史，`people.work_assign` 一筆 |

[peopleRequest](../../../apps/admin/src/features/people/api.ts) 用 `headers.set` 各送一個鍵及強版本。[OpenAPI](../../../api/openapi.yaml) 的 `IdempotencyKey` 要求 8 至 128 個英數或 `._:-` 字元。B 的 `inputs` 維持強 If-Match 檢查順序，按原始欄名忽略大小寫計數，多欄在 JSON 解析及服務呼叫前回 422。移除 `headers.get`，單欄沿用 Starlette 的 Latin-1 解碼，不裁切或拆分。缺欄仍傳空字串，由 [PeopleService._command](../../../apps/api/src/modules/people/service.py) 沿用 `IDEMPOTENCY_KEY.fullmatch`，保留原授權及格式錯誤順序。

[SQLitePeopleRepository.command](../../../apps/api/src/modules/people/repository.py) 依租戶、操作者、操作與鍵查回執。命中時比對摘要、略過 `apply`，服務再驗權限。新命令才進入 `apply` 的 CAS 與業務判斷，投影及不可改命令證據同一交易寫入。重複欄位在兩條路徑之前即被攔下。

## 驗收證據

沿用 [people fixture](../../../qa/test_ux_v4_people.py) 的 `TestClient(create_app(runtime))` 與 [command、snapshot](test_ux5_http_preconditions.py)。異人核決先由人資提案，研究指派先經 `frozen_report`、`signing_ready`。配對清單送出欄位，檢查 httpx 原始名稱與分列，TestClient 送進 ASGI 時會將欄名轉小寫。每次由 `repository.read` 讀回整個租戶投影，另依 `sequence` 比較 SQLite `people_command` 的鍵及事件清單，扣除各自前置資料。未替換服務、授權或 repository。

| 情境 | 原始碼及測試 | A → B 與證據 |
| --- | --- | --- |
| 首次分列同值、異值及混合大小寫 | `inputs`、`test_duplicate_fields_do_not_consume_the_first_key` | ① 的 3 入口 × 4 組全數誤寫，201／200／200、投影改變、各增一筆。② 全回 422 `PEOPLE_VALIDATION_FAILED`，投影與回執清單不變，無 ETag、無重播標頭。拒絕後以原鍵單欄提交均符合上表 |
| 缺欄、空值、非法長度、前後空白、逗號合併同值或異值 | `_command`、`test_missing_empty_combined_and_malformed_keys` | ①② 各入口保持 422，詳情為「Idempotency-Key 格式不符」，不增寫。未認證且重複欄位先回 401。8、128 字元的合法鍵均原樣寫入 |
| 已有回執後的歧義重播 | `test_only_one_field_can_replay_a_committed_receipt`、探針 R | A 原鍵在前，異值、同值或第二欄空值均誤回成功及重播 true，反序回 412。B 均回 422，未洩出回執，不改投影或命令。改回原單鍵，狀態、本文及 ETag 與首次一致，重播由 false 變 true，增量為零 |
| 查回執與執行前拒絕 | 共用 `inputs`、三個服務方法及 `SQLitePeopleRepository.command`，探針 T | B 每入口在首次與已有回執兩種狀態的重複鍵都未進入兩個觀測點。單鍵兩次都依序進入服務及 repository，只有首次增寫 |
| 版本、角色、租戶及異人核決 | [既有前置](test_ux5_http_preconditions.py)、[命令恢復](test_ux5_command_recovery.py)、People QA | ③④⑤⑥ 覆蓋缺版 428、歧義版本 422、舊版 412、同鍵異內容 409、越權和自核 403、異租戶核決 404、撤權後拒絕重播、重啟後合法重播 |
| 同候選獨審、CI 與接回 | PR、handoff、GitHub bus | 本輪為首次交審，獨審、必要 CI 與合併待同版流程記錄。接回 UC-21-A／UC-21-B 的範圍限上述命令。母卡保留 `operational_acceptance_sha`、`ux_v5_acceptance_report` |

## 執行紀錄

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、PyYAML 6.0.3、Node 22.23.5。下表 pytest 共用前綴 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short`。各組有重疊，勿累加。使用 TestClient 的行程有一則 Starlette 對 httpx 的棄用警告。

| 版本 | 指令或 pytest 參數 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- |
| ① A | `tests/modules/people/test_ux5_http_idempotency_headers.py --durations=3` | 3／15／0 | 1 |
| ② B | `tests/modules/people/test_ux5_http_idempotency_headers.py --durations=3` | 18／0／0 | 0 |
| ③ B | `tests/modules/people/test_ux5_http_preconditions.py tests/modules/people/test_ux5_command_recovery.py --durations=3` | 26／0／0 | 0 |
| ④ B | `tests/modules/people --durations=5` | 78／0／0，含②③ | 0 |
| ⑤ B | `qa/test_ux_v4_people.py --durations=3` | 12／0／0 | 0 |
| ⑥ B | `qa/test_ux_v4_recovery.py::test_signature_transfer_takes_effect_during_lookup qa/test_ux_v4_recovery.py::test_recovery_rechecks_original_permission_after_transfer qa/test_ux_v4_shell.py::test_normal_empty_response_and_unauthorized_staff_boundary qa/test_ux_v5_foundation.py::test_staff_home_and_authoritative_read_boundaries` | 6／0／0 | 0 |
| B | `tests/modules/recovery/test_ux5_people_restore_drill.py` | 24／0／0 | 0 |
| B | `(cd apps/admin && node_modules/.bin/vite build --configLoader runner)` | 建置成功，主 JS 超過 500 kB 警告 | 0 |
| B | `node --test --test-concurrency=1 tests/modules/people/*.test.mjs` | 61／0／0，取消 0 | 0 |
| B | `tests/e2e/ux5_uat/test_people.py::test_people_read_boundary tests/e2e/ux5_uat/test_people.py::test_mounted_people_app` | 2／0／0，離線讀取、切換、重載及拒讀 | 0 |
| B | `python3 scripts/validate_contracts.py` | 240 操作、407 schema、64 事件，正例 447、負例 475 | 0 |
| B | `PYTHONPATH=.:apps/api/src python3 -m longhao_platform.main --check` | 合成模式載入 14 模組，缺少 0、損壞 0 | 0 |

## 初始化等待及重跑方式

Supervisor 中止的探針無結果。另在 base 以 60 秒上限分段計時，10 秒時的堆疊落在 `PlatformRuntime.bootstrap → discover_modules → pantheon_intake.plugin.register → decision.synthetic.register → decision.http.create_router` 內的 [OpenAPI 解析](../../../apps/api/src/modules/decision/http.py#L61)。啟用 cProfile 時，bootstrap 用時 10.870 秒，其中 `yaml.safe_load` 8.344 秒。從行程開始計，12.216 秒建立 Seeder、12.217 秒完成首次 SQLite 讀取、12.658 秒完成指派讀回。HTTP 200、投影改變、命令 6 → 7。這次未觀察到 SQLite 卡鎖，無法反推先前中止的確切原因，也未對基準宣告全套通過。

<details>
<summary>初始化探針（base，退出碼 0）</summary>

```bash
PYTHONPATH=.:apps/api/src:tests/modules/people timeout 60s python3 -u - <<'PY'
import faulthandler, time, cProfile, pstats
faulthandler.dump_traceback_later(10,repeat=True)
start=time.perf_counter()
def mark(stage):
    print(stage, round(time.perf_counter()-start,3))
mark("start")
from qa.test_ux_v4_people import PlatformRuntime, OtherTenant, TestClient, create_app, Seeder, existing_world
from test_ux5_http_preconditions import command, snapshot
from types import SimpleNamespace
mark("imports")
profile=cProfile.Profile()
runtime=profile.runcall(PlatformRuntime.bootstrap, authenticator=OtherTenant())
mark("bootstrap")
pstats.Stats(profile).strip_dirs().sort_stats("cumtime").print_stats(14)
app=create_app(runtime)
mark("create_app")
client=TestClient(app)
mark("TestClient")
pair=runtime, Seeder(client, existing_world(runtime))
mark("Seeder")
print("initial receipts",len(snapshot(pair)[1]))
mark("read")
op=command.__wrapped__(pair,SimpleNamespace(param="change_work"))
mark("prepare work")
before=snapshot(pair)
result=op.post(pair[1],"people:synthetic:once",'"1"')
mark("post")
after=snapshot(pair)
print("status",result.status_code,"projection changed",after[0]!=before[0],"receipts",len(before[1]),len(after[1]))
mark("readback")
faulthandler.cancel_dump_traceback_later()
PY
```

</details>

<details>
<summary>R 先建立合法回執，再檢查歧義重播（A、B 各一次，退出碼皆為 0，輸出比較見驗收表）</summary>

```bash
PYTHONPATH=.:apps/api/src timeout 90s python3 -u - <<'PY'
from types import SimpleNamespace
from tests.modules.people.test_ux5_http_idempotency_headers import (
    HEADER, MIXED, KEY, OTHER, command, people, post, snapshot
)
for route in ("request_change", "decide_change", "change_work"):
    pair = people.__wrapped__()
    op = command.__wrapped__(pair, SimpleNamespace(param=route))
    for fields in (((HEADER,KEY),), ((HEADER,KEY),(MIXED,OTHER)), ((HEADER,KEY),(HEADER,KEY)),
                   ((HEADER,OTHER),(MIXED,KEY)), ((HEADER,KEY),(HEADER,"")), ((MIXED,KEY),)):
        projection, rows = snapshot(pair)
        reply = post(pair, op, *fields)
        after, actual = snapshot(pair)
        print(route, reply.status_code, reply.headers.get("Idempotency-Replayed"),
              reply.json().get("code"), after != projection, len(actual)-len(rows))
PY
```

</details>

<details>
<summary>T 在 TestClient 執行緒觀測實際 Python 呼叫（B，退出碼 0）</summary>

```bash
PYTHONPATH=.:apps/api/src timeout 120s python3 -u - <<'PY'
import threading
from types import SimpleNamespace
from tests.modules.people.test_ux5_http_idempotency_headers import (
    HEADER, MIXED, KEY, OTHER, command, people, post, snapshot
)
for route in ("request_change", "decide_change", "change_work"):
    pair = people.__wrapped__()
    op = command.__wrapped__(pair, SimpleNamespace(param=route))
    service = pair[0].people
    watched = {getattr(service, route).__code__: "service",
               service.repository.command.__code__: "receipt"}
    def observe(frame, event, arg):
        if event == "call" and frame.f_code in watched:
            calls.append(watched[frame.f_code])
    single, duplicate = ((HEADER, KEY),), ((HEADER, KEY), (MIXED, OTHER))
    for fields in (duplicate, single, duplicate, single):
        calls = []
        before, rows = snapshot(pair)
        threading.setprofile(observe)
        try:
            response = post(pair, op, *fields)
        finally:
            threading.setprofile(None)
        after, recorded = snapshot(pair)
        print(route, response.status_code, response.headers.get("Idempotency-Replayed"),
              calls, after != before, len(recorded)-len(rows))
        if fields == duplicate:
            assert response.status_code == 422 and not calls and (after, recorded) == (before, rows)
        else:
            assert response.status_code == op.status and calls == ["service", "receipt"]
PY
```

</details>

本卡沒有 UI、共享契約、政策、權限、事件或資料庫結構變更，無遷移。前端以 jsdom 及模擬 fetch 驗證，後端使用合成身分、合成證據和 SQLite。未啟動產品或瀏覽器伺服器、Compose。實機、代理傳輸、[正式 PostgreSQL 提案](../../../database/proposals/ux-v4/people/README.md)、IdP、外部撤權與事件分派，以及公司政策核定，均不在此次實測範圍。
