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
