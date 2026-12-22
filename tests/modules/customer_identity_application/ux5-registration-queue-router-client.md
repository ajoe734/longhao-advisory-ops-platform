# UX5-PROFILE-DEV-7｜M01 網站收件清單路由與前端

接回 [UX5-PROFILE W01](../../../project/ux-v5-workpackets/UX5-PROFILE.md) 的 UC-01-A／E02、S00.2 → S01.1。已驗證合成環境的標準平台入口與前端讀取。兩個舊斷言已更新，最新回歸見末段。 母卡候選、畫面與營運驗收維持原流程。

## 版本與重現

- 分支 `codex2/ux5-profile-dev-7`。兩次 `git fetch origin` 核對 base `723698e80e39266ba5c0df249bea68774b44b00f`。`git merge-base --is-ancestor 8cfff916 HEAD` 退出 0，包含 [DEV-6](ux5-registration-queue-http.md) #207 合入點 `8cfff916caca9a332b9e5ccb2a53ab4546bb99fe` 及 [DEV-5](ux5-registration-queue.md)。Supervisor state.workers 依本卡篩出唯一 running 記錄，run `codex-20261220T131259Z-08d6c49a`。
- 首筆測試 `98ee9f5843af180b6a75b2e000764fe649d12cb4`。下列 P、J 各退出 1，各 0 通過、1 失敗、0 略過。P 標準 GET 回 404，J 方法為 undefined。J 初次截短輸出觸發 EPIPE，完整重跑確認相同斷言。
- 實作 `c64ef20e2440363ea40291a13de9f99355ce4b57`。P、J 各退出 0，各 1 通過、0 失敗、0 略過。T 退出 0。
- 加入完整互通測試的實跑 head `adc2a2d73078ba3c592555f59e78cb4c1369ea57`。後續僅加入本文件，完整推送 SHA 由 `git log -1 --format=%H -- tests/modules/customer_identity_application/ux5-registration-queue-router-client.md` 與任務 progress 核對。未鎖候選。

## 驗收對照

| 情境 | 原始碼與實跑證據 | 結果及界線 |
|---|---|---|
| 一般 router 無清單 | [http.py](../../../apps/api/src/modules/customer_identity_application/http.py) ROUTES、create_fastapi_router → M01Controller._list_registrations → 原 service.list_legendflow_registrations。P、M | PlatformRuntime.bootstrap() 自動發現 plugin，create_app(runtime) 只加一次 /api/v1。GET /api/v1/legendflow/registrations 200，空頁及有資料都經正式 resolver。保留平台 dependency 和 no-store。 |
| 缺方法、分頁 | [api.ts](../../../apps/admin/src/features/customer_identity_application/api.ts) M01Api、FetchM01Api.listLegendFlowRegistrations 使用原 query/read。[types.ts](../../../apps/admin/src/features/customer_identity_application/types.ts) RegistrationQuery、RegistrationPage、LegendFlowRegistrationSummary。J、N、T | 保留 false，映射 customer_id 和 has_open_correction，續頁只送原篩選、cursor 和可變 limit。as_of 固定，末頁 next_cursor 為 null。 |
| 權限與錯誤 | [平台測試](test_ux5_registration_queue_router_client.py) test_normal_queue、exercise。M、J | 缺身分 401，冒用租戶 header 400，業務／會員／服務 403。主管無未結欄位，篩選該欄 403。跨租戶空頁，跨租戶游標與五種重複參數 422。同一 token 移除角色後首查及續頁 403。 |
| 換版及來源缺件 | [前端測試](ux5-registration-queue-client.test.mjs) J、N | 正式 webhook 寫入第 2 版，舊游標拋 M01ApiError 409 registration_list_changed。client 無頁面快取，測試呼叫端捨棄舊頁並省略游標重查，結果只含新首頁。移除最新版後 503 dependency_unavailable、retryable=true，無舊版或空頁替代。畫面清除仍待實作。 |
| 查閱稽核 | http.py 取 request.state.correlation_id。M、J | 偽造關聯值無效。成功含空頁各增一筆查閱稽核，與回應同 ID，錯誤 Problem 同標頭。扣除成功稽核後整份 StoreState 相同，無新增命令、outbox 或冪等紀錄。 |
| 既有回歸、獨審與 CI | M、F、N | 初跑 M 的兩項失敗已修復。Antigravity 同 SHA 獨審、必要 CI 與 merge 由候選流程記錄。 |

Python 3.12.3、Node 22.23.5，根目錄執行。平台使用原合成 IdP、People、InMemoryRepository 和程序內 TestClient。僅改當次合成 issuer 的租戶／角色及注入缺件。Node 每次啟動 Python 取得實際授權回應，取代網路傳輸，逐次核對前端 URL、參數、方法，交原 client 解析狀態、標頭和本文。未啟動服務。

```bash
export PYTHONPATH=.:apps/api/src
D=tests/modules/customer_identity_application
python3 -m pytest -q --tb=short "$D/test_ux5_registration_queue_router_client.py" # P
node --test "$D/ux5-registration-queue-client.test.mjs" # J
(cd apps/admin && node_modules/.bin/tsc -b) # T
python3 -m pytest -q -rs --tb=short "$D" # M
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_profile.py # F
node --test "$D"/ux5-*.test.mjs # N
python3 scripts/validate_contracts.py # C
```

實跑 head 的 M 退出 1，128 通過、2 失敗、0 略過，含 P 的 2 項通過。F 退出 0，13 通過。J 退出 0，4 通過。N 退出 0，49 通過含 J。F、J、N 各 0 失敗、0 略過。pytest 有 Starlette TestClient 棄用警告，Node 有 stripTypeScriptTypes 實驗性提示。C 退出 0，中央既有 240 operations、407 schemas、64 events、447 正例、475 反例，未含新 GET。

## 擴圍前的兩個斷言（歷史）

依協作指南 §0.7 請 Supervisor 核對平行衝突並擴充本卡 write_scopes。兩檔均在本目錄，未改寫或跳過。

1. [test_contract_worker_http.py](test_contract_worker_http.py) 第 40 行限定 18 項，實際多 list_legendflow_registrations。應明列 18 項已發布和 1 項待核定路由，保留完整集合檢查。
2. [test_ux5_registration_queue_http.py](test_ux5_registration_queue_http.py) 第 47 行要求未掛載 404，現為 200。改驗一般掛載清單與單筆並存，保留詳情成功及原隔離測試。更新後重跑 M、F、N 再交審。

## 母卡待接回

- 依[契約提案](../../../database/proposals/ux-v5/profile/registration-queue-http-contract.md)由維護者在 api/build_contracts.py 加入 staff GET、五項 query、六角色、稽核 action、錯誤碼及兩個嚴格摘要 schema。停用自動分頁，無 AsOf、total_estimate、ETag、CAS、事件或冪等鍵。同步 OpenAPI、operation catalog、schema index、mock 正反例、RBAC、UAT 和產生的 typed client，核對角色條件欄位。
- 我的工作 work_items.py 待加入 M01 來源，以相同 principal 綁定租戶，僅傳原篩選及游標，核對 as_of、循環與上限，409 重查，撤權清頁，確認分流、負責人和期限。
- Customer360Screen 尚由人員輸入 ID。待帶入 customer_id、id、version，重讀詳情核對歸屬與版本。顯示載入、空頁、拒絕、503 待查、409 清頁重載、新版差異及草稿保留，換帳清頁。validated 不代表人工核對。更正沿用 S01.2。
- 無 migration。正式 PostgreSQL／RLS、併發與跨程序續頁、正式身分和游標金鑰待驗。LegendFlow 為 NOT_CONNECTED。未做瀏覽器、E2E、營運驗收或外部操作，保留原卡 operational_acceptance_sha、ux_v5_acceptance_report。

## 同步 dev 後復驗

本輪 run `codex-20261220T132208Z-e32543b5`。本機與遠端原 head 均為 `a4cbd22b493c67a4013d707444ee98c60912eb31`，未有 PR、候選或分支 CI。合併 base `dac24ebf229b048770623fa69f708bcbf0e7cbbb` 後，實跑及推送 head `bfc340731f20f5eb43494bafd16ed78c0fc9c5f1`。相對 base 僅本卡六檔，`git diff --check origin/dev HEAD` 通過。

沿用上列命令。M 退出 1，128 通過、2 失敗、0 略過。仍只有上列第 40 行多出清單操作及第 47 行預期 404 實得 200。F、N 各退出 0，分別 13、49 通過，均 0 失敗、0 略過。T、C 各退出 0，中央契約數量不變。兩個舊測試仍在 write_scopes 外，待 Supervisor 協調後更新及重跑。未交審。

## 清單與單筆詳情並存復驗

Base `dac24ebf229b048770623fa69f708bcbf0e7cbbb`。在 `c19ef29e66a53502a9b26418710edeea77952b95` 重跑 M 退出 1，128 通過、2 失敗。F、N 各退出 0，分別 13、49 通過，皆 0 略過。T、C 退出 0。另用 Python 讀取 api/openapi.yaml 的 paths，依 x-module=M01 取出 (大寫 HTTP 方法、路徑、operationId) 與 ROUTES 做雙向差集，退出 0。已發布 18 項全部保留，19 條路由中唯一新增項為 GET /legendflow/registrations。

`293cb3cf3d1646200f7df809a1246b2c4c3cdddf` 僅擴充 test_ux5_registration_queue_router_client.py 的 exercise。由標準入口清單首筆 id 查詳情，核對 customer_id、version、event_id、state 與 ETag。換版後舊頁 409，同筆詳情 200、ETag 為 "2" 且事件已更換。P 於提交前同內容退出 0，2 通過。提交後 N 退出 0，49 通過。M 退出 1，128 通過，仍僅上列兩個舊斷言失敗。均 0 略過。未更動產品碼及範圍外測試。

最小重現（沿用上方 PYTHONPATH 和 D）可從 M 單取失敗節點。

```bash
python3 -m pytest -q --tb=short \
  "$D/test_contract_worker_http.py::test_all_18_openapi_operations_have_http_routes" \
  "$D/test_ux5_registration_queue_http.py::test_normal_router_does_not_mount_proposed_get"
```

## 八檔授權後的修復與回歸

本輪唯一 running worker `codex-20261220T142715Z-2ddf8f3c`。本地與遠端原 head `0344b9a6df474fe1628d00576a6eb6d9e0770fd1`，無既有 PR 或候選。正常合併 origin/dev `41d531f62959ae2294787298037381fa9c215176`（含 DEV-6），在 `eb712578ac434d360cc2697802f153f4c1867004` 執行上方最小重現，退出 1，0 通過、2 失敗、0 略過。

| 觸發情境 | 修正及結果 |
|---|---|
| 清單掛載後比原集合多一項 | test_contract_worker_http.py 的 test_all_18_openapi_operations_have_http_routes 保留 18 個名稱，讀取 OpenAPI 的 M01 方法、路徑與 operationId，唯一額外項明列 GET /legendflow/registrations。比對完整集合與 19 筆總數，防止少列、多列或重複。 |
| 一般 router 首查實得 200，原預期 404 | test_ux5_registration_queue_http.py 第二節點改名 test_normal_router_serves_registration_queue_and_detail。驗 200、空 items、null 游標與 as_of，再收件並用清單 id 查單筆，比對三方 event_id。保留隔離 fixture、換版及撤權測試。 |

上方最小命令替換第二節點名稱後在首筆修改提交前同內容退出 0，2 通過、0 失敗、0 略過。首筆修改 `fff5bb56d1f088d887a7ebd964ecd1ef2e161a74` 僅兩測試。此 SHA 依上列命令順序 P、M、F、N、T、C 實跑，全數退出 0。P 2、M 130（含 P）、F 13、N 49（含 J）通過，各 0 失敗、0 略過。pytest 有 Starlette 棄用警告。T 建置成功，C 原有 240 operations、407 schemas、64 events、447 正例及 475 反例通過，仍未納入新 GET。

相對上述 base 的 git diff --check 通過，路徑與八檔 write_scopes 雙向比對一致。後續僅更新本文，交審 SHA 以 handoff 及 PR head 核對。獨審和 hosted CI 待候選流程確認。母卡待接回項目及環境限制如上。
