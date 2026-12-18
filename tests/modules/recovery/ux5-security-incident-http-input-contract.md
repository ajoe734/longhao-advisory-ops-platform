# UX5-OPS-DEV-17｜資安事件 HTTP 輸入驗證

接回 [UX5-OPS W04](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 [UC-21-D](../../../docs/ux-v5/text/UC_21.txt#L176) 與 [S21.3 資安事件分頁](../../../docs/ux-v5/text/S21_3.txt)。Codex 首輪交付，無前輪退修。Antigravity2 唯讀獨審。母卡與其候選未改動。

## 版本與範圍

- 指定隔離分支 `codex/ux5-ops-dev-17` 從 `5e8ae9e194081ef5611cfbf66610d3d22df4d9b5` 核對，`git fetch origin` 和 `git merge --ff-only origin/dev` 後 base 為 `f933a3ab2d97ceb957b0408f8d6d6ed900b18fab`，含 [DEV-16 #267](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/267)。單卡、在辦及審查中任務、工作樹、遠端分支、歷史和 open PR 均未發現重疊寫入或等效候選。母卡為 backlog。工作樹預置的 `apps/admin/node_modules` 連結未提交。
- 四個路徑為 [DEV-10 原 router](../../../apps/api/src/modules/recovery/security_incident_http.py)、[本地契約提案](../../../database/proposals/ux-v5/ops/security-incident-http-contract.md)、[輸入專項](test_ux5_security_incident_http_input_contract.py) 與本文。程式及測試 head `00ff8a364de7c7a9704b1c95915b8b75449a6be1`，其後僅文件。完整候選 SHA 由 PR 本文與同代 handoff 的 `CANDIDATE_SHA` 記錄。下方差異命令可核對是否沿用此程式與測試。
- [工作頁呼叫端](../../../apps/admin/src/features/recovery/security-incident-api.ts) 的 getIncident、investigate、getNotice 及 sendIncident 均無查詢參數。sendIncident 已送單一 `application/json`、版號、原鍵和原本文。保留 DEV-15 的一般 GET 授權投影、其餘回應、UUID 和六種動作的欄位規則。GET 不要求媒體標頭。未掛載共享 App。
- [DEV-10 Http](test_ux5_security_incident_http.py) 使用隔離 FastAPI TestClient、SyntheticAuthenticator 與 [DEV-9 Case](test_ux5_security_incident.py)。真實執行 [SecurityIncidents](../../../apps/api/src/modules/recovery/security_incident.py)、CommandBus、[InMemoryAtomicStore](../../../apps/api/src/longhao_platform/store.py) 和事件驗證。身分、逐案授權、影響材料、證明、原通知回執及測試事件定義為合成資料。租戶、人員和角色只來自已認證的 Principal。

## 基準與逐項證據

先在 base 逐案建立已核定的 v4（`Case.approve()`，另授 owner 通知查閱權）。用三條 GET 及 POST `/actions` 查核定的原通知，包裝實例方法計次。下表每列為單次請求，另以專項 A、B 重跑。來源依序為 [allowed、impact、evidence、lookup](../../../apps/api/src/modules/recovery/security_incident_ports.py)。增量依序為版本、命令收據、audit、outbox、合成原通知查回。所有案例的外部動作均為 0。

| 觸發條件 | base HTTP／核心次數／來源次數 | base 增量 | 修正後 HTTP／核心次數／來源次數 | 修正後增量 |
|---|---|---|---|---|
| 一般 GET 帶查詢 | 200／view 1／25,4,2,0 | 0,0,0,0,0 | 422／0／0,0,0,0 | 0,0,0,0,0 |
| 調查、通知 GET 各帶查詢 | 200／各自入口 1／8,3,2,0 | 0,0,0,0,0 | 422／0／0,0,0,0 | 0,0,0,0,0 |
| POST 帶查詢、缺媒體、雙重 JSON 標頭、text/plain 或宣告 UTF-16 | 200／execute 1／11,4,2,1 | 1,1,1,1,1 | 422／0／0,0,0,0 | 0,0,0,0,0 |
| 合法 JSON 或補空白到 1,024 bytes | 200／execute 1／11,4,2,1 | 1,1,1,1,1 | 200／execute 1／11,4,2,1 | 1,1,1,1,1 |
| 補空白到 1,025 bytes | 422／0／0,0,0,0 | 0,0,0,0,0 | 422／0／0,0,0,0 | 0,0,0,0,0 |

| 驗收與情境 | 位置及案例名稱片段 | 實測結果 | 命令 | 限制 |
|---|---|---|---|---|
| 四路徑不接受查詢 | 契約路徑表、`context`、`no_query_on_any_route` | 16 例原為 200，現在認證後檢查原始非空 query，含重複、空值、編碼名稱及僅分隔符的輸入皆 422。移除舊 principal 入口和各處重複的案號解析 | A、B、C | 僅隔離 router |
| 標頭語意與拒絕時機 | `_headers`、`JSON_TYPE`、`invalid_media`、`reject_before_body_read` | 18 種不符媒體契約的請求由 200 改為 422。沿用 DEV-16 的單一 application/json 與可選 UTF-8 charset 規則。認證、租戶、前提、媒體及查詢拒絕均未讀本文。保留 401、400、428、422 的前置判斷 | A、B、C | 不變更共用 OpenAPI |
| UTF-8、本文及容量 | `_payload`、`explicit_json`、`exact_limit`、`overflow_stops` | 原 DEV-10 部分反例沒有媒體標頭，故另送合法標頭覆蓋無效 UTF-8、UTF-16 本文、重名含跳脫鍵、null 和多餘資料。維持單次串流及 JSON 解碼。四種合法標頭在最後一段第 1,024 byte 收到右大括號，僅提交一次。單段及累積超限均不讀尾段，原鍵可首次成功 | B、C | 分段僅替換 ASGI 輸入訊息 |
| HTTP 拒絕不留業務效果 | `no_dispatch`、`Case.read_snapshot` | wraps 監看核心四入口及四個來源方法。拒絕時皆 0 次，所有租戶的 aggregate、命令收據、audit、outbox、合成回執和查回紀錄逐項不變。合法提交另核對原鍵、事件 ID、版本和關聯 ID | B、C | 記憶體 store 無公開收據讀口，測試比對內部收據 |
| 權限與異人核決 | `query_free_reads`、`only_valid_independent`、既有 `http_journey` | 三讀各自允許後撤權回 403，讀取零寫入。兼權製單人自核 403 僅新增 denied audit。異人用錯誤媒體原本可核准，現在 422。正確請求核准到 v4，累計 4 筆收據、4 筆 outbox、4 成功及 1 拒絕稽核 | B、C、D | 合成逐案授權及核定來源 |
| 通知未知與原鍵重播 | `invalid_retry`、`original_timeout_replay`、`racing_http` | 逾時保留 unknown v5，新鍵查同一原件得 delivered v6。帶查詢、缺少或重複媒體的重播均 422。合法重播再入核心一次取回 v5 原收據，ETag 為 "5"，現況仍 v6，查回總計 2 次，無新增寫入 | B、C、D | 無實際通知 |
| 同版獨審、CI、合併與母卡 | PR head、Supervisor handoff、GitHub bus | 待 Antigravity2 唯讀審查及同候選必要 CI。合併 SHA 和母卡驗收分開記錄 | 候選流程 | 本地不代填 |

## 重現命令與結果

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5、npm 10.9.9。A 在下表各提交執行，B 將相同測試封存到臨時目錄，只替換 adapter。C 為程式與測試 head。D 使用 B 還原後的副本與複製的相依套件，未寫共享連結。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=':memory:' PYTHONDONTWRITEBYTECODE=1
base=f933a3ab2d97ceb957b0408f8d6d6ed900b18fab
tested=00ff8a364de7c7a9704b1c95915b8b75449a6be1
adapter=apps/api/src/modules/recovery/security_incident_http.py
suite=tests/modules/recovery
testfile=$suite/test_ux5_security_incident_http_input_contract.py
# A、C
python3 -m pytest -q --tb=short "$testfile"
# B
tmp=$(mktemp -d)
git archive "$tested" | tar -x -C "$tmp"
git show "$base:$adapter" > "$tmp/$adapter"
(cd "$tmp" && python3 -m pytest -q --tb=no "$testfile")  # 舊版預期退出 1
git archive "$tested" "$adapter" | tar -x -C "$tmp"
(cd "$tmp" && python3 -m pytest -q --tb=short "$testfile")
# C
python3 -m pytest -q --tb=short "$suite"/test_ux5_security_incident{,_http}.py
python3 -m pytest -q --tb=short "$suite" qa/test_ux_v4_recovery.py
# D
cp -a "$(realpath apps/admin/node_modules)" "$tmp/apps/admin/node_modules"
(cd "$tmp" && export TZ=America/New_York && npm --prefix apps/admin run build &&
  node --test --test-reporter=spec "$suite/ux5-security-incident-workbench.test.mjs")
```

| 版本與範圍 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| A `2671073c2f023e7373961871336e1a3415877824` 舊路由 | 0 | 34 | 0 | 1 |
| A `32eace7e2a9445d7244bdde182f38174544d171e` 相同反例 | 34 | 0 | 0 | 0 |
| A `5b75f95405623a432c81274d95a7dfa078e8dff9` 加串流與本文 | 58 | 0 | 0 | 0 |
| B 最終專項配 base adapter | 22 | 39 | 0 | 1 |
| B 還原 tested adapter | 61 | 0 | 0 | 0 |
| C 輸入專項 | 61 | 0 | 0 | 0 |
| C 既有資安事件核心與 HTTP | 208 | 0 | 0 | 0 |
| C recovery 與 UX4 QA，含前兩組，135.82 秒 | 703 | 0 | 0 | 0 |
| D S21.3 工作頁，0 取消、0 待辦 | 32 | 0 | 0 | 0 |

B 的 39 個舊版失敗涵蓋原 34 例、3 個本文讀取前的拒絕情境、異人核決及已有收據的重播。C 三組不加總，各有一則 Starlette TestClient 的 httpx 棄用警告。D 建置退出 0，Vite 提示壓縮後 JS 超過 500 kB。既有 [jsdom 與 TestClient 工作頁測試](ux5-security-incident-workbench.test.mjs) 涵蓋同版撤權轉唯讀、待查、修復失敗與再驗、通知未知／部分完成／寄送／送達及回應遺失。無 UI 修改、瀏覽器或新截圖。

## 契約與差異

在 `2aeef1a91f33891569ea7e1bebb5c030464bfc5e` 執行下列檢查。契約檢查涵蓋 14 模組、240 操作、407 schema、64 事件、447 正例及 475 反例。文件檢查含 224 驗收案例及 182 追蹤列。公開庫定向檢查 1,704 檔。三項均退出 0。另核對提案及本文的 23 個本地連結均有對應檔案。相對 base 只改上述四檔，程式與測試對照、共享範圍對照及空白差異檢查均退出 0。舊入口與替代解析搜尋無命中（grep 退出 1），四條路徑共用 context，POST 僅一次 stream 和 json.loads。

```bash
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
git rev-parse HEAD
git diff --check "$base" HEAD
git diff --exit-code "$tested" HEAD -- "$adapter" "$testfile"
git diff --exit-code "$base" HEAD -- apps/admin api events config database/migrations apps/api/src/longhao_platform apps/api/src/modules/recovery/security_incident{,_ports}.py
git grep -nE 'principal\(request|request\.(json|body|query_params)|raw\.decode\(\)' -- "$adapter"
test "$?" -eq 1
```

## 保留事項

本地沒有啟動服務、Compose、外部整合或實際通知。未改正式權限、事件登錄、共享 App、資料結構或 migration，沒有 PG 或實際供應商驗收。正式中介層、可信原件與核定來源、期限政策、事件契約、持久化與 RLS、營運及 UX 驗收仍由 UX5-OPS 接回。保留母卡的 `operational_acceptance_sha` 和 `ux_v5_acceptance_report`。
