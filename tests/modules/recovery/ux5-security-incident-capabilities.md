# UX5-OPS-DEV-15｜S21.3 資安事件查案的逐項權限

接回 [UX5-OPS 工作包 W04](../../../project/ux-v5-workpackets/UX5-OPS.md)、[UC-21-D](../../../docs/ux-v5/text/UC_21.txt) 及 [S21.3 資安事件分頁](../../../docs/ux-v5/text/S21_3.txt)。只改本庫合成環境。母卡、母卡候選及外部驗收保留。Codex 首輪開發，尚無本卡獨審退修。

## 基線及呼叫路徑

- 指定隔離分支 `codex/ux5-ops-dev-15`。開工時已 fetch，HEAD 與 origin/dev 皆為 `48efab84a1150222bafcce0ac9623f37096e3ff4`（[DEV-14 #254](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/254)）。已核對本卡及母卡、進行中和審查中的任務範圍、其他工作樹、遠端分支及 open PR。母卡為 backlog，無本卡候選或同檔寫入者。未納入原有 `apps/admin/node_modules` 連結。
- 本輪接續已推送的 `579d20d40a1b3d15e44a2aaeb18846e5edc2ae9c`。任務板與 Supervisor 執行中的 owner 租約均含工作頁測試在內的五檔範圍。重新 fetch 後 dev 仍為上述基線，已包含在此分支。複查母卡、其他在辦任務、工作樹與開放 PR，未見同檔寫入者。
- [DEV-10 路由](../../../apps/api/src/modules/recovery/security_incident_http.py) 的 `GET /api/v1/operations/security-incidents/{incident_id}` 使用認證所得 Principal 及路徑 UUID 呼叫 [SecurityIncidents.view → _read](../../../apps/api/src/modules/recovery/security_incident.py)。一般回應在 [HTTP 提案](../../../database/proposals/ux-v5/ops/security-incident-http-contract.md) 九欄外新增 `allowed_actions` 字串陣列。既有 version、impact、contained、preserved、approval、deadline、repair、notification、complete、強 ETag 與 no-store 保留。受限調查、單筆核定通知及命令收據維持原格式。
- `_allowed` 與 `_authorize` 共用 [IncidentAccess.allowed](../../../apps/api/src/modules/recovery/security_incident_ports.py)，只認有效人員在目前租戶、原案與動作得到的明確 True。查核異常或非布林值不授權，也不外傳來源錯誤。view 失效整筆拒絕。一般查案只列出核定證明複查前後均有權的動作，再核對材料、版本與查閱權。單獨 view 得空陣列。投影不查通知回執，不執行命令。
- [getIncident 和 Permission](../../../apps/admin/src/features/recovery/security-incident-api.ts) 接受 investigation、notice 及六個命令 assess、contain、preserve、approve、verify、lookup。按字母排序，排除 view 及其他名稱。[SecurityIncidentWorkbench](../../../apps/admin/src/features/recovery/SecurityIncidentWorkbench.tsx) 的 available、canInvestigate、canReadNotice 和重播判斷依權限及當前狀態分別決定入口。既有權限可跨狀態保留，例如核定後仍可按原鍵查回先前的評估收據。命令的前置條件、異人核定與證明仍由伺服器檢查。
- [核心測試](test_ux5_security_incident.py) 與 [HTTP 測試](test_ux5_security_incident_http.py) 使用 Case、SyntheticAuthenticator、隔離 FastAPI TestClient、實際 CommandBus 和 [InMemoryAtomicStore](../../../apps/api/src/longhao_platform/store.py)。合成部分為身分、授權、材料、證明、通知回執及提案事件目錄。read_snapshot 比較全租戶業務資料、冪等收據、稽核、outbox、合成回執與查詢紀錄。沒有讀取收據的公用方法，因此測試在請求前後複製 store 內部資料比對。

## 修復與驗證

| 觸發條件或驗收 | 來源與修改位置 | 修前重現與修後結果 | 命令與版本 | 限制 |
|---|---|---|---|---|
| 有權者一般查案缺欄 | view、test_workbench_get_projects_current_grants_without_prefetch、getIncident | `c0029c64a02d8a983dff7e6c648c391e6f4dbb3f` 在原實作重現 KeyError。舊畫面 v5 在修復通過、通知未知時只供查閱。新工作頁經一般 GET 顯示受限調查、查原通知回執與記錄修復驗證，無預取 | A、I | jsdom 1440×900 |
| 逐人逐案隔離 | _allowed、test_view_only_projects_explicit_grants_for_this_actor_tenant_and_case | 八項逐一明授。同角色換人無授權得空清單，換案僅得該案權限。同人同 UUID 換租戶與來源不符回 404，切到所屬來源僅得該租戶授權 | C | 合成任職與授權 |
| 錯誤或受限內容外洩 | test_permission_errors_never_grant_or_expose_details、test_view_authority_failure_denies_entire_projection、test_restricted_reads_never_probe_other_permissions | 1、字串、帶敏感細節的拒絕及逾時均不授權。view 查核失敗回 403。一般查案不含調查或核定通知內容。受限端點各自授權，無其他權限探查 | C | 存取來源故障以合成 port 重現 |
| 撤權與查核期間變更 | _read、_check_material、test_change_during_permission_check、test_revoke_while_projecting_permissions、test_grant_withdrawn_during_approval_recheck_is_not_offered | 初版第二次查權時換材料誤回 200。修正後兩次查核插入材料換版或真實 assess，均回 412。其後補測發現最後讀核定證明才撤權仍列 lookup，已調整為讀完再複查，保留 verify。失去 view 回 403 | D、C | 交錯測試。跨系統一致快照仍待正式實作 |
| 最後一次查閱授權尚未回傳時有命令提交 | _read、test_version_change_during_final_view_authorization | 以同案 GET 定位最後一次 view 查核，期間以正式命令 assess 將 v0 推進到 v1。先前已讀完版號，仍回 200 和 ETag "0"。一般查案在權限投影結束後再比較版號，現回 412 STALE_AGGREGATE_VERSION，無 ETag 或權限欄。快照只增加插入的命令 | F、H、C | 合成授權來源，最後一次比對後的變更仍由各操作重驗 |
| 複查案件時撤權 | _read、_check_version、test_revocation_during_aggregate_recheck | F 把最後授權移至案件複查前，漏接讀取中撤權。第二次 aggregate 回傳前撤銷 view、investigation 或 notice，基線均回 403，fefbbf21 均回 200，受限回應含原材料或通知摘要。只撤 lookup 也仍列出該操作。修後先讀案件、再驗該端點授權，三個 GET 均回 403 且無內容或 ETag。一般查案再複核各項權限，單撤 lookup 只移除該項，其餘欄位不變。四案均零寫入 | H、C | 以真實 store 讀取包入撤權時點。一般查案多讀一次 aggregate 比對版號。授權來源與 store 沒有共用交易，最後一次授權決定之後的撤權由下一次請求重驗 |
| 唯讀零寫入 | Case.read_snapshot、Http.read、test_view_only_projects_explicit_grants_for_this_actor_tenant_and_case | 新案及既有案查閱前後快照一致，無命令、回執查詢或外部呼叫。版本競爭只有插入命令的寫入 | C | 記憶體交易 |
| 命令與重播再次授權 | execute、_preflight、_handle、test_projected_action_cannot_authorize_a_command_or_its_replay | 自附 allowed_actions 回 422，撤權後新送與重播均 403，只追加拒絕稽核。恢復授權可用原鍵取回收據，僅一次 lookup。同鍵異文 409，新鍵舊版 412 | C | 無實際發送、代核或停帳 |
| 有權者被舊斷言誤判為唯讀 | [工作頁測試](ux5-security-incident-workbench.test.mjs) 的 bridge、http、general GET enables 及 [CI DOM 指令](../../../.github/workflows/ci.yml) | 579d20d4 第 221 行失敗，其他案例預設用合成權限覆寫回應。移除覆寫與參數後，三個按鈕可用，核定通知摘要隱藏。同人同案僅保留 view 後重查 v5 立即唯讀，操作識別碼欄位消失。兩次均為 no-store 一般 GET，版本、事件、回執查詢及外部呼叫紀錄不變 | E、I | 實際建置的 App 與隔離 TestClient |
| 舊回應缺少權限或格式不符 | legacy GET missing、failure, invalid ETag、getIncident | 單獨反例從成功 GET 刪除權限欄，仍可見分軸狀態，但無按鈕、角色推定或預取。既有字串型別反例也維持唯讀 | I | 只在反例變造回應 |
| 同版獨審、必要 CI 及接回母卡 | PR head、handoff 與 GitHub bus | 以 PR 本文及本卡 CANDIDATE_SHA 記錄完整候選。待 Antigravity2 同版獨審、必要 CI 和合併後接回 UX5-OPS W04 | 依候選紀錄核對 | 未計入母卡驗收 |

## 同步 dev 後的重驗

交審前 dev 合入 [#255](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/255)，只涉及 UAT 及 CI。本卡當時尚無 PR、鎖定候選或在跑的遠端 CI。以一般 merge 將 `49000e3c64c9b51f8b5b97fe570ce78ef1f5b070` 合入 `1040cfeea671a0901d93b0ca04add0f1cf90031f`，重驗版本為 `93ab9d7e7da461b72f2801b3953a498758e5affb`。後續僅補本文，完整交審 SHA 見 PR 與 handoff。

- 依 I 重建並直接執行完整資安工作頁 32 過、核心及 HTTP 208 過、recovery 與 QA 569 過、recovery DOM 與返回焦點 126 過。各套件均 0 敗、0 略過、退出 0。包含關係同下表。舊補權路徑搜尋仍無命中。
- `git diff --exit-code 1040cfee HEAD -- apps/admin apps/api tests/modules/recovery qa` 在重驗版本退出 0。先前與 b7d6563a 比對整個 recovery 目錄時差異僅本文，排除本文後程式和測試一致。相對 dev 只變更本卡五檔，`git diff --check origin/dev...HEAD` 退出 0。
- 重跑下方契約、文件及公開庫檢查，均退出 0。契約與文件筆數相同，公開庫定向檢查涵蓋 1,687 檔。

## 本輪正式套件與呼叫端核對（I）

程式及測試版本 `b7d6563ac2a025d8adc520ca4f9dae0cc96b3ceb`。從 `579d20d4` 到此版只變更工作頁測試。下列 Node 指令均執行已落地檔案。前輪透過 stdin 改寫測試的探針只供定位，未計入本輪結果。在 579d20d4 建置並執行 E 重現失敗。前端未變，沿用同份建置於本輪程式及測試版本重跑。新 checkout 可由下列建置指令開始。

```bash
export PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: TZ=America/New_York
export PYTHONPATH=.:apps/api/src
T=tests/modules/recovery/ux5-security-incident-workbench.test.mjs
P=tests/modules/recovery/test_ux5_security_incident
npm --prefix apps/admin run build

git diff --exit-code 579d20d4 HEAD -- apps/admin apps/api/src/modules/recovery/security_incident.py ${P}{,_http}.py
node --test --test-reporter=spec --test-name-pattern='general GET enables|legacy GET missing' "$T"
node --test --test-reporter=spec "$T"
python3 -B -m pytest -q -p no:cacheprovider ${P}{,_http}.py -k 'revocation_during_aggregate_recheck or version_change_during_final_view_authorization or change_during_permission_check or revoke_while_projecting_permissions or projected_action_cannot_authorize or foreign_tenant_cannot_use or workbench_get or permission_errors or authority_failure or view_only_projects_explicit_grants or grant_withdrawn or restricted_reads_never' --tb=short
# C
python3 -B -m pytest -q -p no:cacheprovider ${P}{,_http}.py --tb=short
python3 -B -m pytest -q -p no:cacheprovider tests/modules/recovery qa/test_ux_v4_recovery.py --tb=short
node --test --test-concurrency=2 --test-reporter=spec apps/admin/tests/recovery-return-focus.mjs tests/modules/recovery/ux5-*.test.mjs
git grep -l -E 'SecurityIncidents|IncidentAccess|create_security_incident_router|security[_-]incident|SecurityIncidentWorkbench|getIncident\(' -- '*.py' '*.mjs' '*.ts' '*.tsx'
git grep -nE 'args\["grants"\]|data\["allowed_actions"\][[:space:]]*=|http\(request, grants|fixture\(\{ request, grants|http\(r, (false|true)\)|supplement GET' -- '*security*incident*.mjs' '*security*incident*.py'
test "$?" -eq 1
```

| 版本 | 套件 | 過 | 敗 | 略過 | 退出碼 |
|---|---|---:|---:|---:|---:|
| 579d20d4 | E 原檔，查案已顯示三項操作，唯讀斷言失敗 | 30 | 1 | 0 | 1 |
| b7d6563a | I 同版撤權及缺欄 | 2 | 0 | 0 | 0 |
| b7d6563a | I 資安工作頁，含上述兩例 | 32 | 0 | 0 | 0 |
| b7d6563a | I 核心及 HTTP 定向檢查，另有 188 項未選取 | 20 | 0 | 0 | 0 |
| b7d6563a | C 核心及 HTTP，含上述 20 項 | 208 | 0 | 0 | 0 |
| b7d6563a | C recovery 與 qa/test_ux_v4_recovery.py，含上述 208 項 | 569 | 0 | 0 | 0 |
| b7d6563a | I recovery 工作頁與返回焦點，含資安工作頁 32 項 | 126 | 0 | 0 | 0 |

建置與檔案比對退出 0。第一個搜尋找到九個檔案。後端為核心、port、HTTP 路由，前端為 [RecoveryWorkbench](../../../apps/admin/src/features/recovery/RecoveryWorkbench.tsx) 的 incident 分頁、SecurityIncidentWorkbench 與 security-incident-api，另有兩個 Python 測試與一個工作頁套件。第二個搜尋無命中（退出 1，結果檢查退出 0）。所有 http 呼叫均只傳 request。bridge 僅傳回 TestClient 的狀態、標頭與原 JSON。合成來源仍可設定或撤回權限，工作頁由 getIncident 解讀伺服器投影。

## 可重跑證據與歷次定位

首輪程式與 Python 測試為 `6d510edb620c55d7ced18b823e6b4c08737cd706`。續修從 `078c8f3eacff10a0fe49637fbb30ef4979452a6a` 接續，最後授權競爭的重現提交為 `f2f673a735032011d9bd735329abd416938200a6`，修正及回歸版本為 `b1a71041b0d2b9a8ab3ddf43952c9315b222aec0`。以下短版號對應此分支歷史，重現時可在獨立 checkout 執行。Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1、Node 22.23.5、jsdom 26.1.0。TestClient 提示 httpx 棄用，Vite 提示 bundle 超過 500 kB。

```bash
# A，舊工作頁名稱只適用於修正前的測試檔
python3 -B -m pytest -q -p no:cacheprovider "${P}_http.py::test_workbench_get_projects_current_grants_without_prefetch" --tb=short
node --test --test-name-pattern='unmodified DEV-10' "$T"

# D
python3 -B -m pytest -q -p no:cacheprovider "${P}_http.py" -k 'permission or workbench_get' --tb=short
python3 -B -m pytest -q -p no:cacheprovider "${P}.py" -k grant_withdrawn --tb=short
python3 -B -m pytest -q -p no:cacheprovider ${P}{,_http}.py -k 'grant_withdrawn or permission or workbench_get or material_drift or restricted_reads or withdrawal' --tb=short

# E
node --test --test-reporter=spec "$T"

# F
python3 -B -m pytest -q -p no:cacheprovider "${P}_http.py::test_version_change_during_final_view_authorization" --tb=short
python3 -B -m pytest -q -p no:cacheprovider ${P}{,_http}.py -k 'final_view_authorization or grant_withdrawn or permission or workbench_get or material_drift or restricted_reads or withdrawal or revoked or revocation or projected_action' --tb=short

# H，包含 lookup 與 F 的升版案例。
python3 -B -m pytest -q -p no:cacheprovider "${P}_http.py" -k 'revocation_during_aggregate_recheck or version_change_during_final_view_authorization' --tb=short
```

原始 [B、E 第二組、G、H 基線定位指令及輸出摘要](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/579d20d40a1b3d15e44a2aaeb18846e5edc2ae9c/tests/modules/recovery/ux5-security-incident-capabilities.md#L43-L174) 保留在接續版本。以下僅列檔案直接執行結果。

| 版本 | 命令與觀察 | 過 | 敗 | 略過 | 退出碼 |
|---|---|---:|---:|---:|---:|
| 48efab84 | C 第一個命令，原有測試 | 189 | 0 | 0 | 0 |
| 48efab84 | A 原工作頁唯讀斷言 | 1 | 0 | 0 | 0 |
| c0029c64 | A 新 HTTP 案例，原產品碼報 KeyError allowed_actions | 0 | 1 | 0 | 1 |
| 67420e8b | D 第一項，material-2 誤回 200 | 8 | 1 | 0 | 1 |
| db982d76 | D 最後一項，當時尚無 grant_withdrawn | 16 | 0 | 0 | 0 |
| c61d95a5 | D 第二項，讀核定證明時撤權仍顯示 lookup | 0 | 1 | 0 | 1 |
| 6d510edb | D 最後一項，包含兩個競爭反例 | 17 | 0 | 0 | 0 |
| 6d510edb | C 核心及 HTTP | 203 | 0 | 0 | 0 |
| 6d510edb | C recovery 和 UX4 QA，含上述 203 項 | 564 | 0 | 0 | 0 |
| b3d2b27d、6d510edb | E 原檔各次結果 | 30 | 1 | 0 | 1 |
| 078c8f3e、b1a71041 | E 原檔各次結果，第 221 行 | 30 | 1 | 0 | 1 |
| f2f673a7 | F 第一項，應回 412，實回 200 | 0 | 1 | 0 | 1 |
| b1a71041 | F 第一項 | 1 | 0 | 0 | 0 |
| b1a71041 | F 第二項，含第一項 | 26 | 0 | 0 | 0 |
| b1a71041 | C 核心及 HTTP | 204 | 0 | 0 | 0 |
| b1a71041 | C recovery 和 UX4 QA，含上述 204 項 | 565 | 0 | 0 | 0 |
| fefbbf21 | C 核心及 HTTP | 204 | 0 | 0 | 0 |
| fefbbf21 | C recovery 和 UX4 QA，含上述 204 項 | 565 | 0 | 0 | 0 |
| 080a4480 | H 四個撤權案例失敗，F 的升版案例通過 | 1 | 4 | 0 | 1 |
| a528d9d5 | H 同五項 | 5 | 0 | 0 | 0 |
| a528d9d5 | C 核心及 HTTP | 208 | 0 | 0 | 0 |
| a528d9d5 | C recovery 和 UX4 QA，含上述 208 項 | 569 | 0 | 0 | 0 |
| fefbbf21、a528d9d5 | E 原檔各次結果，第 221 行 | 30 | 1 | 0 | 1 |

H 為 Codex 接續核對時發現的回歸。接續點為 `fefbbf219713fde9c726c24ca487b62c9fcd2fb9`，重現提交為 `080a4480fcdaaf48d3d4819016e50408f9c094c1`，修正及回歸版本為 `a528d9d5efb1f2dab4f3e0d27176b49e8f7bdec4`。fefbbf21 建置退出 0。`git diff --exit-code fefbbf21 HEAD -- apps/admin "$T"` 在 a528d9d5 退出 0，沿用相同建置結果。

續修在 078c8f3e 建置退出 0。以 `git diff --exit-code 078c8f3e b1a71041 -- apps/admin tests/modules/recovery/ux5-security-incident-workbench.test.mjs` 核對前端及測試原檔均未變動，退出 0。當時原檔仍有 1 敗，本輪修正見 I。

基線和 6d510edb 的建置均退出 0。A 的舊斷言通過代表 UI 當時只供查閱。B 沿用建置後 App 與原 TestClient，停用補欄。E 的第二組是未寫檔的定位實驗，保留原斷言，只切換測試輸入，不能抵銷原套件失敗。開發中另有一次快照比對複製了 TimeoutError，造成 1 敗 2 過。合成通知回執為不可變值，改以字典淺複製保留錯誤物件身分。bfa9bb9d 以 `-k 'authority_failure or projected_action or original_timeout'` 重跑 HTTP 三項皆過。此為測試修正，未列為產品反例。

## 合約與文件檢查

`9d4d0915ffa121dbecd80c8e6607f725aa1551ef` 僅在程式與測試 head 後新增本文。下列命令各退出 0。契約驗證包含 240 項操作、407 個 schema、64 項事件、447 個正例及 475 個反例。文件檢查包含 14 個模組、224 項驗收與 182 筆追蹤。公開庫定向檢查涵蓋 1,685 個檔案。

```bash
git diff --check 48efab84 HEAD
git diff --exit-code 6d510edb HEAD -- apps/api/src/modules/recovery/security_incident.py tests/modules/recovery/test_ux5_security_incident{,_http}.py
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
```

續修分別以 `b1a71041`、`a528d9d5` 及本輪 `b7d6563a` 的程式與測試搭配本文重跑，契約、文件與公開庫檢查的筆數同上，以下各項退出 0。本輪比對也涵蓋前端與工作頁套件。

```bash
tested=b7d6563a
git diff --check 48efab84 HEAD
git diff --check
git diff --exit-code "$tested" -- apps/admin apps/api/src/modules/recovery/security_incident.py tests/modules/recovery/test_ux5_security_incident{,_http}.py "$T"
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
```

## 交付邊界

未修改共用契約、正式路由掛載、事件登錄、RBAC、migration、前端產品碼或外部專案。沒有啟動服務、真實通知、正式核定或瀏覽器驗收。正式的政策、證明及授權來源、持久化與 RLS、跨來源交易一致性、實機畫面和營運驗收保留給母卡。
