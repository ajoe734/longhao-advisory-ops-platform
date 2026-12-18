# UX5-SERVICE-DEV-8｜M13 命令的唯一冪等標頭

[UX5-SERVICE 工作包](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 UC-14 在合併後接回這個命令入口，涵蓋 S14.1 履約、S14.2 建案與交接、S14.3 結案、重開與通知回執。這是本卡首次交審。母卡、原候選及外部驗收維持原狀。

## 基準與正式路徑

- 在指定工作樹使用 `codex/ux5-service-dev-8`。開工 `git fetch origin` 後 HEAD 與 dev 同為 `9df8aa97e64e7d64be086e1c957314281a0cb559`，`git merge-base --is-ancestor ee650b9dbf4e891dd0e520d10ee990c2a5d7547b origin/dev` 退出 0，包含 #272 的 JSON 驗證。當時無同名遠端分支、PR、候選或退修。核對活動卡寫入範圍、工作樹、開放 PR 與檔案歷史，無第二位寫入者。#66、#208 的 HTTP 檔分別與已合併的 #74、#252 同一 blob，#133 未涉及本卡三檔。
- 程式與測試 head 為 `5144612f9a27a686f74f8c81993159ede3bdb587`。其後只加本文，含本文的完整候選 SHA 由 PR head 及 `handoff` 記錄。再 fetch 時 dev 已至 `3e5d142a60992aafcd57a9f8aa08c227be7c2116`，#273 只改 audit 及其測試。已核對已推送分支、PR、候選與 CI，保留原基準與發布歷史。
- [OpenAPI 1.0.0](../../../api/openapi.yaml) 的 11 個 M13 POST 都要求 `IdempotencyKey`，其中九個另需 `IfMatch`。依 [API 規則 §4–5](../../../docs/09-api-events.md) 及 [ServiceCaseService](../../../apps/api/src/modules/service_cases/service.py) 的 `_run_command`、`receive_service_response_receipt`，單鍵交原 `_KEY_RE.fullmatch` 驗證，限 8–128 位英數或 `._:-`。不修剪、不拆逗號。沿用 M13 的缺鍵及格式錯誤 422 `validation_failed`，欄位為 `Idempotency-Key`。缺少必要版本的 428 保留。
- [plugin.register](../../../apps/api/src/modules/service_cases/plugin.py) 掛載原 [create_fastapi_router](../../../apps/api/src/modules/service_cases/http.py)。`_context_resolver` 只用 method、path 與身分標頭。router 提供小寫欄名、排除冪等鍵的認證用 Request，原 Request 保留完整標頭與唯一本文串流。身分、角色和租戶仍由平台認證取得。原路徑呼叫 `M13Controller.handle` 時傳入 Starlette Headers，`_request_headers` 逐欄掃描 `.items()`，按欄名忽略大小寫計數。只有一欄才採用原值。其餘沿用空鍵走現有驗證，保留各操作的授權和前提檢查順序，在交易及收據查找前停止。其他 HTTP 標頭沿用首值。沒有第二個 router、開關或命令入口。
- 核對 [FetchM13Api.command](../../../apps/admin/src/features/service_cases/api.ts)、[ServiceWorkspaceApi.recordFulfillment](../../../apps/admin/src/features/service/api.ts)、CaseIntake、ServiceFulfillmentWorkbench、CaseDetail、operations 及 [Seeder.call](../../../apps/api/src/longhao_platform/synthetic_seed.py)。各次命令原已送出一鍵。唯一正式 HTTP 呼叫端在本次 router 同步更新。直接 controller 呼叫仍可用字典。7 個 GET 不要求鍵，模組內成本讀取未新增路由。

## 實跑定位

在基準版用 FastAPI TestClient、合成客服及 `case_body()` 連續建案。在 resolver 讀 `request.headers.items()`，以 `patch.object(M13Controller, "handle", autospec=True, side_effect=M13Controller.handle)` 觀察實際參數並執行原方法。以下 A 至 F 代表不同的合法合成鍵。這些結果來自本卡程序內實跑。

| 送入欄位 | 舊 controller 收到 | 舊回應 | 累計案件／收據／稽核／outbox |
| --- | --- | --- | --- |
| A、A | A | 201，首次 | 1／1／1／1 |
| B、C | B | 201，首次 | 2／2／2／2 |
| A、D | A | 201，重播 | 2／2／2／2 |

舊 router 的 `dict(request.headers)` 取首值。直呼 controller 傳 E、F 兩個不同大小寫的欄名，舊小寫字典覆寫為 F 並建案。第一版修正後重跑探針，三組皆保留兩欄、回 422，四項累計皆為零，直呼也回 422。另用保留原始大小寫的 ASGI 傳輸重現認證映射的 KeyError，補正於原 router。

## 逐項驗證

[新增專測](test_ux5_idempotency_headers.py) 掛載正式 router 或平台 `create_app`。合成身分、時鐘、證據與本地通路沿用模組 fixture。[InMemoryRepository.snapshot](../../../apps/api/src/modules/service_cases/repository.py) 複製完整 StoreState。`assert_unchanged` 逐次比較冪等收據、通路回執、稽核、outbox 及整份快照，涵蓋版本、nonce、工作與所有業務資料。

| 觸發與驗收 | 來源與測試 | 舊版 → 修正版實測 | 證據與限制 |
| --- | --- | --- | --- |
| 同值、異值、順序、空欄、三欄與大小寫 | `_request_headers`、`test_create_requires_exactly_one_valid_key`、`test_controller_counts_case_variants_before_normalizing` | 原先可取首值或末值建案，修後全拒。缺鍵、空值、7／129 位、內部空白與逗號合併值維持 422。Problem 不回顯鍵，沒有 ETag 或重播標頭，快照不變 | A–C、F、G |
| 已有同鍵收據與合法界限 | `test_duplicate_cannot_create_or_replay_an_existing_receipt`、`test_single_mixed_case_header_preserves_key_and_get_ignores_duplicates` | 原先雙鍵能取得 201。修後原鍵在前、在後或重複，本文相同或改寫均 422，快照不變。單鍵建案 201，原鍵重播保留本文及 ETag 1，重播標記 false → true。案件、收據、稽核及事件各一筆。8／128 位原值依租戶、actor、操作及鍵保存，GET 仍 200 | F、G |
| 完整平台認證及欄名大小寫 | `test_platform_authentication_and_role_precede_key_error`、`test_platform_accepts_original_asgi_casing_without_losing_key_fields` | 一般 TestClient 會先小寫化欄名。僅還原 ASGI 欄名大小寫後，舊認證映射拋 `KeyError: Idempotency-Key`。修後匿名 401、偽造租戶 400、無建案角色 403、授權雙鍵 422。合法混合大小寫單鍵 201，雙鍵不能重播，正常欄名重播成功 | D–G，合成認證 |
| 九個版本命令 | `_dispatch`、`test_versioned_routes_reject_duplicates_before_transaction` | 舊版第一筆履約已進入交易後的資格檢查而回 403。修後以真實合成案件、草稿及目前版本逐條送雙鍵，履約、互動、指派、轉介、起草、核准、排送、結案、重開均回鍵欄位 422，逐次零增量 | F、G，未執行對客傳送 |
| 既有重開收據、物件隔離與 If-Match | `reopen_service_case.authorize`、`_cas`、`test_reopen_preconditions_and_object_access_survive_replay` | 舊雙鍵缺版本回 428。修後弱 ETag 先回 If-Match 422，雙鍵帶強版本或缺版本均走無效鍵 422，零增量。合法鍵過期版本 412，成功重開 200。跨租戶、非本人先回 404，撤權 403，缺版本 428，同鍵異文 409，各只新增一筆對應拒絕稽核。原鍵原文原版本重播 200，快照不變 | F、G |
| 通路回執及原文驗簽 | `receive_service_response_receipt`、`test_webhook_rejects_duplicates_without_consuming_nonce_or_changing_raw_body` | 舊雙鍵誤收 202。修後缺鍵或重複均 422，不耗 nonce。相同簽章去尾端換行回 403，原文 202 accepted，回執、nonce、稽核及 outbox 各加一，派送狀態 delivered。再送雙鍵 422，原 nonce 單鍵 409，兩者快照不變 | F、G，僅 LocalMessagingProvider |
| 同版獨審、CI 與合併 | PR、`handoff` 和 GitHub bus | Antigravity2 對推送的完整候選獨審，必要 CI、合併 SHA 另由既有流程記錄 | 待驗，未以本機測試代替 |

## 命令、版本與結果

使用 Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5。下表 pytest 皆使用 `python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider`，專測指 `tests/modules/service_cases/test_ux5_idempotency_headers.py`。每次 pytest 有一則 Starlette TestClient 使用 httpx 的棄用警告。各列範圍重疊，不加總。A、B、D、F 是預期失敗的重現。

| 編號 | 執行版本 | 測試參數或命令 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- | --- |
| A | `25bfd05821b588db1b8239255c3f3711c4b3c297`，只加專測 | 專測，舊成功回應無 Problem 的 status 欄位 | 7／9／0 | 1 |
| B | `de5f5f5bf6b2c9227687f418f7f403087e28c1e6`，先斷言實際 HTTP 狀態，增加原始欄名案例 | 專測，10 例均 201 而預期 422。A、B 的 `git diff --exit-code <base> HEAD -- apps` 皆退出 0 | 7／10／0 | 1 |
| C | `293c5d4153386acb02ea455330b8d62105bfbce3` | 專測加同目錄 `test_ux5_json_request_contract.py`、`test_m13_contract_worker_http.py` | 61／0／0 | 0 |
| C1 | `7f8933a267fa9872f4a188a58192885f625edaff` | 擴充專測、M13、QA/UAT、Node，命令同下方 G–I。以當版專測測 base 得 9／14／0，退出 1 | 23／0／0、243／0／0、17／0／0、48／0／0 | 各 0 |
| D | `2cfede6a0b5bf3bc9cdd1dcface1ed4290243479` | 專測 `-k original_asgi` | 0／1／0，另 23 未選 | 1 |
| E | 下列程式 head 的修正內容，提交前 | 專測 `-k 'original_asgi or platform_authentication or webhook'` | 3／0／0，另 21 未選 | 0 |
| F | 開工 base，僅匯入程式 head 的專測 | 下方暫存副本重跑 24 例 | 9／15／0 | 1 |
| G | `5144612f9a27a686f74f8c81993159ede3bdb587` | `tests/modules/service_cases`，含 24 例專測 | 244／0／0 | 0 |
| H | 同 G | `qa/test_ux_v4_service.py tests/modules/service_cases/test_m13_uat.py`，分別為 5、12 例 | 17／0／0 | 0 |
| I | 同 G | `node --test --test-reporter=spec tests/modules/service_cases/*.test.mjs` | 48／0／0，取消 0 | 0 |
| J | 同 G | 下方契約、公開倉庫與 Git 檢查 | 14 模組、240 操作、407 schema、64 事件、447 正例、475 反例，產生器比對一致，公開倉庫定向檢查通過 | 各 0 |

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
# F，獨立執行，預期退出 1
python3 -B - <<'PY'
import pathlib, subprocess, tempfile
base = "9df8aa97e64e7d64be086e1c957314281a0cb559"
tested = "5144612f9a27a686f74f8c81993159ede3bdb587"
test = "tests/modules/service_cases/test_ux5_idempotency_headers.py"
with tempfile.TemporaryDirectory() as scratch:
    archive = subprocess.check_output(["git", "archive", base])
    subprocess.run(["tar", "-x", "-C", scratch], input=archive, check=True)
    pathlib.Path(scratch, test).write_bytes(subprocess.check_output(["git", "show", f"{tested}:{test}"]))
    raise SystemExit(subprocess.call("python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider".split()+[test], cwd=scratch))
PY

# G–J，在程式與測試 head 執行
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/service_cases
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_service.py tests/modules/service_cases/test_m13_uat.py
node --test --test-reporter=spec tests/modules/service_cases/*.test.mjs
python3 -B scripts/validate_contracts.py
python3 -B scripts/check_public_repository.py
git diff --check 9df8aa97e64e7d64be086e1c957314281a0cb559...HEAD
git diff --exit-code 9df8aa97e64e7d64be086e1c957314281a0cb559 HEAD -- api events database config/rbac-matrix.csv apps/api/src/longhao_platform apps/api/src/modules/service_cases ':!apps/api/src/modules/service_cases/http.py'
python3 -B scripts/check_contract_generator_parity.py
```

## 交接限制

Node 用 Vite 編譯與 jsdom 實測工作、歷史分頁的衝突與重試、成本明細及互動提交。無畫面修改，未跑瀏覽器、PG、外部通路或真實認證。未啟動服務、傳送真實訊息或更動外部專案。沒有 API、事件、共享模組、RBAC、migration 或生產設定變動。UC-14-A 至 E 的完整畫面、E2E-03／04、外部及營運驗收仍由母卡保留，未填報 `operational_acceptance_sha` 或 `ux_v5_acceptance_report`。
