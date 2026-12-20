# UX5-AML-DEV-7 原生受限申報入口

接回 [UX5-AML W04、UC-17-C、S17.3](../../../project/ux-v5-workpackets/UX5-AML.md)。沿用 [DEV-4 HTTP](ux5-filing-http.md)、[DEV-5 工作台](ux5-filing-workbench.md) 與 [DEV-6 合成通路](ux5-filing-composition.md)。母卡、候選和外部驗收均保留。此次為首輪，無前次退修。

Codex2 於指定工作樹 `codex2/ux5-aml-dev-7` 執行 `git fetch origin`，起點與 origin/dev 均為 `499bd658389fab981535ce327860f20e2c9b5293`。DEV-4 至 DEV-6 已合入，原分支保留。起始無同名遠端分支、PR 或鎖定候選，worktree list 和 in_progress 清單僅本卡涉及 UX5-AML，start 准入成功。

## 修改與驗證

| 觸發情境 | 依據與修改 | 證據 |
| --- | --- | --- |
| 標準應用 GET、POST 均 404 | [M04 http.py](../../../apps/api/src/modules/aml_cft/http.py) 的 ROUTES 增加兩個操作，沿用 plugin.register → create_fastapi_router → runtime.include_router。plugin.py 更新說明。 | A 在基線兩項均 404，B 改後兩項均 200。測試不覆寫 ROUTES。 |
| 追蹤 ID 被共用 middleware 覆寫 | endpoint 優先傳遞 request.state.correlation_id，無此值保留 controller 原行為。 | B 的 [HTTP 測試](test_ux5_filing_http.py) 使用 plugin.register 注入既有計時與失敗情境的實體服務，驗證 Problem、稽核、outbox、no-store、401／403 與未授權租戶標頭。 |
| 失聯與補正 | [原生入口](test_ux5_filing_native_entry.py) 以 bootstrap 自動發現模組，透過 DEV-6 fixture 建立合成案件，申報操作全部走 create_app。 | C2 驗建稿、412、拒絕自核、異人核決、失聯 202、同鍵查原、補正保留原回執、重播、sales 403 與異租戶 404。核對 provider 僅一次提交、兩次查原。 |
| 既有環境防護 | [組裝測試](test_ux5_filing_composition.py) 移除未掛載預期，保留 production、staging、關閉合成、非 fake 通路拒絕。 | C2 包含組裝與服務回歸，D 獨立跑 UX4。 |
| 既有操作集合 | test_contract_worker_http.py:37 的 test_all_m04_openapi_operations_have_http_routes 固定十項。 | B 多出 get_aml_filing、command_aml_filing。此檔不在本卡初始 write_scopes，已請 Supervisor 核對擴權。 |

## 重跑

在工作樹根目錄執行，A 將第一筆 anchor 的原生測試套用於未改產品碼的基線。B 在 `cdfa78d2db329d0577cade258eccc8e34454488c`。C1、D 在 `4807aa7a10eea22c3a8ee1dcd4d159fccb9adb11`。

```bash
export PYTHONPATH=.:apps/api/src
p="$AI_STATUS_ROOT/.venv/bin/python"
d=tests/modules/aml_cft
"$p" -m pytest -q --tb=short "$d/test_ux5_filing_native_entry.py"  # A
"$p" -m pytest -q --tb=short "$d"/test_ux5_filing_{http,native_entry}.py "$d/test_contract_worker_http.py"  # B
"$p" -m pytest -q -rs --tb=short "$d"  # C1、C2
"$p" -m pytest -q -rs --tb=short qa/test_ux_v4_aml.py  # D
```

| 組別 | 通過 | 失敗 | 略過 | exit |
| --- | ---: | ---: | ---: | ---: |
| A | 0 | 2 | 0 | 1 |
| B | 34 | 1 | 0 | 1 |
| C1 | 115 | 2 | 0 | 1 |
| C2 | 116 | 1 | 0 | 1 |
| D | 4 | 0 | 0 | 0 |

C1 除既有十項清單外，新測試將 middleware 的 world.tick() 觸發的其他背景工作稽核一併計入，首筆建稿多算兩筆。於 `84d9c078cbabcfa34ed0b73368ac3d46ce5a4a37` 改按申報動作比對，不按 correlation ID 篩選。執行 `"$p" -m pytest -q -rs --tb=short "$d/test_ux5_filing_native_entry.py" -k recovery` 得 1 通過、2 未選、0 失敗、0 略過，exit 0。C2 於此版重跑完整模組。C2 僅剩 test_contract_worker_http.py:37 的清單差異，須經 Supervisor 擴權才可同步。各組不重複加總。兩項相依套件棄用警告來自 OpenTelemetry 與 Starlette TestClient。

## 未驗項

[HTTP 契約提案](../../../database/proposals/ux-v5/aml/filing-http-contract.md) 的請求與回應 schema 未改，對應 apps/admin/src/features/aml_cft/api.ts 的 getFiling、commandFiling。中央 OpenAPI、RBAC、catalog、產生器與 fixtures 待 steward。未變動共用 App、UI、migration。僅記憶體與合成通路，未驗 PG、RLS、重啟恢復、瀏覽器 S17.3、真實申報、BIZ-AML-01 或完整母卡。Antigravity 獨審與同版 CI 待候選流程。

## 續驗回執與補正後的隔離

從已發布的 `04d512c32be6942fea2bc420ac5ef03a893d6f29` 接續。`origin/dev` 前進至 `2bb295a138696cceedfc9bafd0a9d7270c44284f`，差異只在 tests/e2e/ux5_uat，本次保留原基線。查無既有 PR 或鎖定候選。

| 觸發情境 | 依據與修正 | 實跑與限制 |
| --- | --- | --- |
| 原生隔離斷言原只在 pending 時執行 | test_native_recovery_and_correction 的 assert_isolated 在失聯及保存回執、建立補正後各執行一次。sales／異租戶 GET 與同鍵 POST 分別拒絕為 403／404，案件版本為空，無提交 ID、核決雜湊、回執 ID 或補正文。原承辦重播仍取得原回執，提交總數維持一次。 | 測試覆蓋補強，未發現舊版產品洩漏。沿用上方環境，A 命令於提交前同份測試碼 3 過、0 敗、0 略過，exit 0。合成身分及 provider。 |
| 模組操作清單仍少兩項 | 於 `1b69ac8fc0b5995d6bf0c6b444111fcc9cfe0a44` 重跑 D 與 C2 命令。 | D 4 過、0 敗、0 略過，exit 0。C2 116 過、1 敗、0 略過，exit 1。唯一失敗仍為 [test_contract_worker_http.py:37](test_contract_worker_http.py#L37)。 |

最小重現為 `"$p" -m pytest -q "$d/test_contract_worker_http.py::test_all_m04_openapi_operations_have_http_routes"`。此測試直接匯入 M04 ROUTES，比對固定集合。當時待 Supervisor 將該檔加入 write_scopes，再由 Codex2 保留集合等值斷言，明列模組已掛載、中央尚未登錄的兩個申報操作。當時未交審，無同版 CI 結論。

## 擴權後重現與修正（2026-12-20）

Codex2 接手原分支與遠端同版 `c38f7a80262c0039869184958c387a116773b45f`。Supervisor 唯一 UX5-AML worker 為 `codex-20261220T100244Z-9c85f546`，本卡已准入操作集合測試。保留既有未追蹤的 apps/admin/node_modules。查無 PR、候選或分支 CI，正常合併 origin/dev `2bb295a138696cceedfc9bafd0a9d7270c44284f`。

沿用上方環境，E 執行 `"$p" -m pytest -q -rs --tb=short "$d/test_contract_worker_http.py::test_all_m04_openapi_operations_have_http_routes"`。合併後 `825a64b73cebf80cafc12bd902f33c36760d0e7e` 的 E 僅多出 M04 http.py:176–177 已掛載的兩項操作。於 [集合測試](test_contract_worker_http.py#L37) 補入 `get_aml_filing` 與 `command_aml_filing`，保留完整集合相等檢查。原生測試未覆寫 ROUTES，正式路由不變。

| 版本與命令 | 通過 | 失敗 | 略過 | exit |
| --- | ---: | ---: | ---: | ---: |
| 合併後修正前 E | 0 | 1 | 0 | 1 |
| 修正後 E | 1 | 0 | 0 | 0 |
| 修正後 C2 完整 AML（含 E） | 117 | 0 | 0 | 0 |
| 修正後 D UX4 | 4 | 0 | 0 | 0 |

修正後實跑版 `65043bd4ce3a31516a0472d29d2302af66c5ffb7`，其後僅更新本紀錄。C2 覆蓋上表原生入口、追蹤與禁止快取、獨立核決、查原與補正、隔離及環境防護。C2 與 D 各有上述兩項棄用警告。候選完整 SHA 以 PR head 及 handoff 為準。Antigravity 獨審及同版 CI 待回報。中央契約登錄、PG/RLS、重啟恢復、瀏覽器與真實申報仍依「未驗項」分列，未變動母卡。
