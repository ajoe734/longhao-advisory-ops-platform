# UX5-PEOPLE-DEV-5｜People HTTP 命令只接受一個強版本

接回 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 的 UC-21-A 人員異動與異人核決（W03），以及 UC-19-C／UC-21-B 研究待辦改派（W02、W04）。本卡只驗證這些命令的 HTTP 版本條件。母卡及其候選未動，完整流程、實機與外部驗收仍由母卡負責。

## 版本與入口

- 分支 `codex/ux5-people-dev-5`。起點及 `git fetch origin`、`git merge --ff-only origin/dev` 後的基準均為 `9a1f97955799fc0d82d568ff1028f6b349586565`。開工時無同名遠端分支、PR、候選或退修。
- Supervisor 的 `ai-status.sh start`、`show`、`list` 與 worker 租約讀回確認，僅本卡寫入 [http.py](../../../apps/api/src/modules/people/http.py)、[HTTP 專測](test_ux5_http_preconditions.py) 和本文件。首筆提交 A 已核對遠端分支與本機 SHA。
- A `a3313cfa11eb9ed614bd3a78557cf79b3154f3c2` 只加專測，產品碼與基準相同。B `7f39d3f7bc6997d13da15cc053aff4abe3d515fb` 只改 HTTP 版本解析，是實跑程式和測試的 head。後續只加入本文件，完整交審 SHA 由 PR 本文、PR head 和本卡 `CANDIDATE_SHA` 記錄。
- [create_app](../../../apps/api/src/longhao_platform/http.py) 掛載 `people_router(runtime.people, current_principal)`。三個 POST 共用 `inputs`，依序為 `/api/v1/people/staff/{staff_id}/changes`、`/api/v1/people/changes/{change_id}/decision`、`/api/v1/people/work-items/{report_version_id}/actions`。對應人資提案、主管核決、研究主管指派，檢查的版本各屬於人員、異動及待辦。
- [OpenAPI](../../../api/openapi.yaml) 的 `IfMatch` 要求帶雙引號的正整數強 ETag。[peopleRequest](../../../apps/admin/src/features/people/api.ts) 透過 `headers.set` 送一個版本。B 不分大小寫統計原始欄位，僅一欄時對完整值匹配，沿用 People 的 1 至 9 位數上限。共享格式沒有該長度上限，本卡未修改產生器或擴大接受範圍。
- [PeopleAuthenticator](../../../apps/api/src/modules/people/integration.py) 與 `Depends(auth)` 仍先認證。[PeopleService](../../../apps/api/src/modules/people/service.py) 保留授權、`cas` 與重播再授權。[SQLitePeopleRepository.command](../../../apps/api/src/modules/people/repository.py) 命中相同回執時略過 `apply`，因此 B 在 HTTP 解析階段即拒絕缺欄位，沿用 `cas` 的 428 和錯誤碼。缺欄位也會先於 JSON 及服務層業務檢查回應。合法版本的冪等摘要、回執、事件及政策投影不變。

## 逐項結果

[既有 people fixture](../../../qa/test_ux_v4_people.py) 使用合成身分、證據與測試租戶，經 `TestClient(create_app(runtime))` 操作。核決先走 `propose`，指派先走 `frozen_report`、`signing_ready`。測試以配對清單傳送標頭並核實分列，拒絕前後用 `repository.read` 比對整個租戶投影，再從同一 SQLite 依序讀回不可改的 `people_command` 鍵與事件種類。沒有替換路由、授權、版本判斷或儲存邏輯。

| 驗收情境 | 原始碼與專測 | 修前 A → 修後 B | 證據與界線 |
| --- | --- | --- | --- |
| 重複欄位及多值 | `inputs`、`test_ambiguous_if_match_never_commits` | 分列 `"1"` 再接 `"2"`、`"1"` 或 `W/"1"`，A 在提案、核決、指派依序回 201／200／200，投影改變且每次多一筆命令。先 `"2"` 再 `"1"` 則回 412。B 一律回 422 `PEOPLE_VALIDATION_FAILED`。單欄逗號分隔的同值和異值在 A、B 均回 422 | ①②③。B 每次拒絕都無 ETag、無重播標頭，投影與命令紀錄不變 |
| 缺版本、格式、競爭與角色 | `inputs`、[cas](../../../apps/api/src/modules/people/inputs.py)、`test_missing_malformed_and_stale_versions` | 新鍵缺版本維持 428 `PEOPLE_VERSION_REQUIRED`。空值、萬用字元、裸數字、弱標籤、零、前導零及十位數均回 422。九位數錯版回 412 `PEOPLE_VERSION_STALE`。無權限的 `sales` 持合法版本仍回各命令的 403 | ①②③④。三入口均未增寫 |
| 合法單值、同鍵重播與拒絕後復用原鍵 | `test_single_version_commits_once_and_only_valid_requests_replay`、`_command` | A 首次歧義提交即誤寫。B 拒絕後以原鍵、單一 `"1"` 成功，重播標頭為 false，各只新增一筆 `people.change_requested`、`people.change_approved` 或 `people.work_assign`。原鍵原內容重送狀態、本文與 ETag 相同，重播為 true，無重複寫入 | ①②③。既有 [命令恢復測試](test_ux5_command_recovery.py) 亦驗不同內容 409、另鍵舊版 412 及重播權限 |
| 已有回執再送缺值或重複欄位 | `inputs` 在回執查找前驗證 | 探針 P 確認 A 兩者都回成功且重播為 true。B 缺值回 428、重複回 422。兩版對合併多值都回 422。各次讀回投影與回執不變 | P、②③。合法重播仍成功 |
| 同候選獨審與必要 CI | 本卡 handoff、PR 及 GitHub bus | 初次交審。Supervisor release 的 `validate_state`、`validate_task_eligibility` 和 `task_is_dispatch_eligible_for_agent` 核對 Codex 與 Antigravity2，並逐筆核對 Git 作者、提交者及任務標記 | Codex 唯一實作，Antigravity2 唯讀獨審。獨審、必要 CI 和合併待原流程記錄，合併 SHA 另列 |

## 實跑命令

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5。①至④共用前綴 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short`。各 pytest 行程有一則 Starlette TestClient 使用 httpx 的棄用警告。

| 項目及版本 | 命令或 pytest 參數 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- |
| ① A | `tests/modules/people/test_ux5_http_preconditions.py` | 9／15／0 | 1 |
| ② B | `tests/modules/people/test_ux5_http_preconditions.py --durations=3` | 24／0／0 | 0 |
| ③ B | `tests/modules/people --durations=5` | 60／0／0，含② | 0 |
| ④ B | `qa/test_ux_v4_people.py` | 12／0／0 | 0 |
| ⑤ B | `(cd apps/admin && node_modules/.bin/vite build --configLoader runner)` | 靜態建置成功，主 JS 超過 500 kB 警告 | 0 |
| ⑥ B | `set -o pipefail; node --test --test-concurrency=1 tests/modules/people/*.test.mjs \| tail -22` | 61／0／0，取消 0。jsdom 使用模擬 fetch | 0 |
| ⑦ B | `python3 scripts/validate_contracts.py` | 240 操作、407 schema、64 事件契約，正例 447、負例 475 | 0 |
| ⑧ B | `set -o pipefail; PYTHONPATH=.:apps/api/src python3 -m longhao_platform.main --check \| head -25` | 合成模式載入 14 模組，缺少 0、損壞 0 | 0 |

P 在 A、B 各執行一次，退出碼均為 0。先建立合法回執，單獨觀察重播行為，避免 A 首次誤寫就中斷專測。依序送缺值、重複、合併多值與合法單值。

```bash
PYTHONPATH=.:apps/api/src:tests/modules/people python3 -c '
from types import SimpleNamespace
from uuid import uuid4
from test_ux5_http_preconditions import command, people, snapshot
for route in ("request_change", "decide_change", "change_work"):
    pair = people.__wrapped__()
    _, seed = pair
    op = command.__wrapped__(pair, SimpleNamespace(param=route))
    key = str(uuid4())
    valid = op.post(seed, key, "\"1\"")
    assert valid.status_code == op.status
    before = snapshot(pair)
    for versions in ((), ("\"1\"", "\"1\""), ("\"1\", \"2\"",), ("\"1\"",)):
        result = op.post(seed, key, *versions)
        print(route, versions, result.status_code, result.headers.get("Idempotency-Replayed"), "unchanged", snapshot(pair) == before, flush=True)
'
```

未變更畫面、事件、共享契約或資料庫，無遷移。合成 SQLite 之外的 [PostgreSQL 提案](../../../database/proposals/ux-v4/people/README.md)、真實代理傳輸、IdP、外部事件分派與公司政策未驗。未啟動伺服器、瀏覽器或 Compose。母卡保留 `operational_acceptance_sha`、`ux_v5_acceptance_report` 及完整跨模組驗收。
