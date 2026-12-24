# UX5-FOUNDATION-DEV 返回按鈕、1600 寬度與 60×11 對照表

原卡是 [UX5-FOUNDATION](../../ux-v5-workpackets/UX5-FOUNDATION.md)，成果接回 W01、W02、W04。依據是原卡對 `1d44f8f9` 的獨立審查，本卡處理缺口 2、3、4。缺口 1（S00.1 的接手與轉派）由 UX5-FOUNDATION-DEV-2 處理。本卡不代登原卡驗收。

## 逐項結果

| 驗收項 | 修改位置 | 修前 → 修後 | 未驗項與限制 |
|---|---|---|---|
| 缺口 3：返回按鈕高 36px、圓角 6px、共用焦點框 | `apps/admin/src/styles.css` 把 `.return-worklist` 加入既有共用控制項規則，沒有新增色彩或尺寸，也沒有改 `workbench.tsx` | `foundation.test.mjs` 的 `shell return button uses the shared control and focus ring`：基準 CSS 失敗（最小高度預期 `36px`，實得空值），修正版通過。瀏覽器案例另量實際高度、圓角、底色與 Tab 焦點框 | 焦點框在修前已由全站規則涵蓋，會失敗的是高度與圓角斷言 |
| 缺口 2：60 個模式的 route、mode、入口 | [screen-modes.md](screen-modes.md)，資料在 [screen-modes.json](screen-modes.json) | 原本沒有對照表。現為已有 1（S00.1）、部分 54、missing 5 | 靜態核讀，沒有逐一操作 |
| 缺口 2：11 種狀態適用表 | 同上，660 格都有判定與理由 | 原本沒有 | 「適用」是設計上的需要，不代表已掛載 |
| 缺口 4：1600 寬度的清單故障恢復與原列消失後返回 | `workbench.e2e.mjs` 的寬度迴圈加入 1600，整組情境在三種寬度各跑一次 | 原本只跑 1280、1440。現在三種寬度都通過 | 只驗 Chrome，Edge 沿原卡另列 |
| 1280、1440 不刪減、不放寬並通過同版 CI | 既有斷言全部保留，只增加返回按鈕量測、錯誤面板消失與兩張截圖 | `workbench.e2e.mjs` 原本不在 CI。現在由 `foundation.test.mjs` 在 GitHub Actions 啟動，跟候選同一個 checkout | 截圖不在既有 artifact 路徑內，CI 只留 TAP 紀錄。開發 VM 不可開瀏覽器，本機顯示略過 |

## 判定方式

- **已有**：每個設計動作都有可到達的控制項，且核心目的能完成。目前只有 S00.1 達到。S01.2、S02.2、S04.2、S05.1、S06.1、S15.1、S18.1、S18.3、S19.3、S20.3 的動作都有對應控制項，但內容或角色仍有缺口，所以列為部分。
- **missing**：S13.1、S13.2、S13.3、S15.3、S16.3。其中 `features/pricing` 與 `features/payables` 的元件存在，但沒有掛到任何 route。
- 判定以 `screen-modes.json` 的 `code_sha` 為準。領域畫面更新後，由該領域任務更新該列與 `code_sha`，再執行 `render_screen_modes.py`。

`qa/test_ux_v5_foundation.py` 的五項測試核對：

1. 60 個編號、名稱、負責任務與設計動作都和 `screen-acceptance.json` 一致。
2. route 與 UI 編號存在於現行 registry，而且有掛載容器。missing 列不得填 route、mode、入口或控制項。
3. 每個模式都有 11 種狀態的判定，理由互不重複。
4. 引用的檔案、元件、標題與按鈕文字，在 `code_sha` 版本中確實存在，並能從該 route 的容器到達。
5. `screen-modes.md` 與 JSON 一致。

反例已試過：刪除 S13.2、把 S13.1 填成 CRM 導覽、填入不存在的 route、少一種狀態、引用未掛載的報價元件，各自都會讓對應測試失敗。

## 核讀時發現、須由領域任務處理

以下來自前後端程式對照，沒有在瀏覽器實際操作，也不在本卡修改範圍。S02.1、S02.2、S12.4、S14.3 與 S19.3 的後端回應另在行程內送出請求確認，見「行程內實測」。

| 模式 | 問題 | 任務 |
|---|---|---|
| S00.2 | `sales`、`service_agent` 能開客戶清單，但後端不允許讀 360 | UX5-PROFILE |
| S02.1、S02.2 | 「查詢服務影響」必得 403：`catalog/service.py:224` 要求 `catalog:service_impact:read`，`pantheon_intake/plugin.py:39` 的身分解析沒有供應 scope | UX5-CATALOG |
| S03.1、S03.2 | `suitability_reviewer` 沒有導覽入口，只能直接輸入網址 | UX5-MATCH |
| S04.2 | 讀申辦要 `cms_operator`，送出決定要 `company_acceptor`，沒有單一身分能走完 | UX5-SUBSCRIPTION |
| S04.3 | 暫停服務權益要 `contract_supervisor`，但契約只給 `contract_operator` 讀，沒有單一身分按得到 | UX5-SUBSCRIPTION |
| S06.1、S10.1 | `compliance_reviewer` 可覆核研究，但讀不到決策佇列與候選，只能直接輸入網址 | UX5-RESEARCH、UX5-MEMBER |
| S06.1 | 「開啟目前報告版本」依賴 `current_report_version_id`，後端找不到寫入處 | UX5-RESEARCH |
| S08.1 | 重試只給 `delivery_supervisor`，但清單只開放 `delivery_operator` 與 `service_agent` | UX5-DELIVERY |
| S08.2 | 能讀發布的角色都不能撤回或更正，沒有單一身分能走完 | UX5-DELIVERY |
| S12.4 | 「預演（dry_run）」必得 403：`ownership_pool/service.py:811` 只接受 `ownership_service` 服務身分 | UX5-ATTRIBUTION |
| S14.3 | 「查看成本明細」必定失敗，有兩層缺口，只補其中一層仍不能用。(1) 路由未掛載，目前得到 404：前端 `features/service_cases/api.ts:45` 呼叫 `GET /service-cases/{id}/costs`，但 `service_cases/http.py:285` 的 `ROUTES` 沒有 `get_service_costs`，只有 `http.py:163` 的內部分派。(2) 掛載後會是 403：`service_cases/service.py:783` 要求 `service_cost:read`，`service_cases/plugin.py:74` 的身分解析沒有供應 scope | UX5-SERVICE |
| S15.4、S15.5 | 核決人無法載入別人建立的批次或政策，核定按鈕走不到 | UX5-BONUS |
| S16.2 | 後端接受 `request_changes`，但 `approve_refund` 一律設為 `rejected`，不會退回製單 | UX5-REFUND |
| S17.1 | `internal_auditor` 可讀獲授權的受限案件，但導覽指向 `/compliance` | UX5-AML |
| S19.1、S19.2、S19.3、S21.1 | `compliance_supervisor` 可覆核人員異動，但沒有「人員與權限」導覽 | UX5-PEOPLE |
| S19.3 | 具法遵職務者可替自己提出「解除利益衝突」：`people/service.py:158` 只檢查法遵職務，沒有排除本人；只有核決會排除提出人與本人（`service.py:230`）。是否要在提出時就擋，由該任務判斷 | UX5-PEOPLE |

## 退修紀錄（`d8464343`）

獨立審查指出對照表敘述與程式不符。這次只改本目錄，樣式、測試、60 個編號、5 個 missing 與 11 種狀態的適用判定都沒有變動。審查各項均以 `code_sha` 版本的程式核對後改正：

| 審查項 | 改正的列 |
|---|---|
| (1) 服務影響查詢與開啟方式 | S02.1、S02.2，並列入上表 |
| (2) 角色遺漏 | S05.2、S06.1、S17.1、S18.1、S19.2、S21.1 |
| (3) 撤回會取消排隊交付 | S08.2 |
| (4) 同頁其他區塊 | S12.3、S21.4 |
| (5) 遺漏欄位與後端行為 | S00.2、S04.1、S11.3、S13.3、S16.2、S18.2 |

其餘各列的角色限制與「沒有／只有／限」敘述也逐列對過前後端程式，另改正 22 列：S01.1、S03.1、S04.2、S04.3、S05.1、S07.1、S08.1、S10.1、S12.1、S12.4、S14.1、S14.2、S14.3、S15.1、S15.4、S17.2、S18.3、S19.1、S19.3、S20.2、S20.3、S21.3。S16.2 也補上讀取角色。複查時新發現 S12.4 的必拒絕操作、S14.3 的必定失敗操作（當時誤記為 403，下一輪改正）、S04.3 的角色斷點，都已列入上表。

## 退修紀錄（`974e6da6`）

審查指出上一輪新寫的兩處敘述與程式不符，另查到該候選的 CI 有一個案例失敗。這次改 S14.3、S19.3 兩列、本文件，以及瀏覽器案例的一處等待；其他列、狀態判定、樣式與既有斷言都沒有變動：

| 審查項 | 改正 |
|---|---|
| (1) S14.3 成本明細誤記為 403 | 改成兩層缺口：路由未掛載，目前 404；掛載後還缺 `service_cost:read`，才會是 403。領域問題表同步改正 |
| (2) S19.3 誤記申報人不能替自己提出解除 | 改成一般申報人沒有此權限，具法遵職務者可替自己提出，只有核決排除提出人與本人。「可自提解除」列入領域問題表，交 UX5-PEOPLE 判斷 |
| CI [51305064719](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51305064719) 的 `ux5-uat` 失敗，不在審查意見內 | `workbench.e2e.mjs` 按 Tab 移到返回按鈕時，焦點不在該按鈕上。這是本卡新增的步驟：網址先變，React 之後才換成案件頁，太快按 Tab 會落在舊的工作清單。改成先等返回按鈕出現再移動焦點，斷言沒有放寬 |

瀏覽器案例的失敗是時序造成的：`d8464343` 與 `974e6da6` 的 `apps`、`qa` 相同，前者通過、後者失敗。以 jsdom 掛載正式建置的畫面探測，按下「開啟工作」後網址已是案件頁，返回按鈕還不存在，舊清單的搜尋框仍在。本機不可開瀏覽器，修正後的結果以候選 CI 為準。

## 行程內實測

用 `TestClient` 對 `create_app(PlatformRuntime.bootstrap())` 送出請求，使用合成身分與合成資料，沒有啟動伺服器。S19.3 沿用 `qa/test_ux_v4_people.py` 的 `people` fixture。

| 模式 | 請求與身分 | 結果 |
|---|---|---|
| S14.3 | `service-supervisor` 查 `GET /service-cases/{id}/costs` | 404 `{"detail":"Not Found"}`，是框架的無此路由回應，沒有進到授權檢查。本文沒有 `status`，依 `ServiceCostEvidence.tsx` 會顯示預設訊息「無法取得原案成本，請重新查詢」 |
| S02.1、S02.2 | 四種型錄角色各查一次 `GET /catalog/portfolios/{id}/service-impact` | 都是 403；同四種角色讀型錄清單都是 200 |
| S12.4 | `sales-supervisor` 送 `POST /ownership/pool-evaluations`，`dry_run` 為 true | 403 |
| S19.3 | `compliance-reviewer` 申報利益衝突並核准後，替自己提出解除 | 201，由 `compliance-supervisor` 核准後為 `approved` |
| S19.3 | `compliance-supervisor` 替自己提出解除，再自己核決 | 提出 201，核決 403 `PEOPLE_MAKER_CHECKER` |
| S19.3 | `analyst-signer` 替自己提出解除 | 403 `PEOPLE_CHANGE_DENIED` |

S14.3 掛載路由後的 403 仍以讀程式為準；既有測試 `test_ux5_cost_composition.py` 驗證正式組裝的客服主管沒有 `service_cost:read`。

## 執行紀錄

| 命令或執行 | 版本 | 結果 |
|---|---|---|
| Actions [51245572112](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51245572112)，`workflow_dispatch` | `8f189ac0b6c0666fce905ed34d300c542c3ca05c`，含樣式與瀏覽器案例，尚無對照表 | 三個 job 都成功。Node 3157 通過、0 失敗、0 略過，其中 `Workbench verified 1280, 1440, 1600` |
| 候選 PR CI [51258723879](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51258723879) | `d8464343`，退修前候選 | `ux5-uat`、`contracts-and-documentation`、`database-runtime-and-isolation` 都成功 |
| 候選 PR CI [51305064719](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51305064719) | `974e6da6`，第二次退修前候選 | `database-runtime-and-isolation` 成功；`ux5-uat` 失敗，Node 3156 通過、1 失敗，失敗的是瀏覽器案例，原因見上 |
| `node --test apps/admin/tests/foundation.test.mjs` | 第二次退修工作樹，先建置 `apps/admin/dist` | 108 通過、0 失敗、1 略過（瀏覽器案例） |
| `python -m pytest -q qa/test_ux_v5_foundation.py qa/test_ui_registry.py` | 第二次退修工作樹 | 38 通過、0 失敗 |
| `python -m pytest -q`：`test_ux5_cost_composition.py`、`test_ux5_service_impact_http.py`、`ownership_pool/test_authorization.py` | 第一次退修工作樹 | 51 通過、0 失敗 |
| `python -m pytest -q`：`test_ux5_cost_composition.py` | 第二次退修工作樹 | 14 通過、0 失敗 |
| `scripts/validate_docs.py`、`scripts/check_public_repository.py` | 第二次退修工作樹 | 通過 |

候選 SHA 的完整 CI 以該 PR 的執行結果為準，沒有用上表代替。
