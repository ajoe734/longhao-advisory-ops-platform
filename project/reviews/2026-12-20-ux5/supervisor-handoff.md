# Supervisor／Auto Worker 接回與實作交接

本文件版本日期2026-12-20，產品基準`8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`。它補充原[原生接回手冊](../2026-12-15-ux5/supervisor-runbook.md)，不增加任務資料庫或新CLI，也不改14模組平行交付。

## 1. 現場第一輪要做什麼

1. 核對本文件commit、目前dev與原卡live/archive。GitHub目前PR/CI請讀[evidence-snapshot.json](evidence-snapshot.json)及[CI證據](ci-evidence.md)的時間；舊快照不是永久狀態。
2. 以24原task ID及既有DEV卡對照[task-status.json](task-status.json)、[correction-plan.json](correction-plan.json)。保留owner、reviewer、write scopes、候選、review generation、CI、merge與歷史證據。
3. 依原流程KEEP／ATTACH_PENDING_SPEC／ADD_MISSING／REVIEW_REQUIRED處理。已開工或交審卡只附可追溯finding及文件引用，不能用assign覆寫候選。查live沒ID也先查archive。
4. 將本報告的發現正式記回既有ai-status/ReviewBus工作紀錄，讓worker brief能讀到原packet與本次補充。本文JSON是版本化規格/查核，不是runtime import完成證明；`latest_progress_review`亦只是索引。
5. 確認共享檔的steward協調與scope後，原owner逐項完成產品修復。接回已合併局部成果，不另造同功能首頁/恢復系統/任務系統。

本輪沒有可讀的現場ai-status、active release、archive或worker心跳；**NOT_OBSERVED**不等於未派工。manifest的NOT_IMPORTED是12/15歷史交付狀態。不要用新建空runtime來滿足紀錄要求，也不要啟用另一套Supervisor。

## 2. 共用面要協調的具體交付

| 共用面／責任 | 提供者與消費者 | 現有提案／要完成的事 | 可並行工作 |
|---|---|---|---|
| API/RBAC steward | PROFILE、AML、PRICING、OPS、PEOPLE | M01收件GET、AML申報2操作、M02quote操作/accepted證據、OPS治理10操作；同步generator/OpenAPI/catalog/RBAC/fixtures | domain及畫面沿已知介面補正向、退回、恢復 |
| Event steward | OPS、AML、PRICING、LEDGER/SERVICE/KPI | 先晉升OPS三個changed事件；其餘按原提案核schema/producer/consumer與原子outbox | 各模組保持proposal測試，但不可冒稱官方catalog接通 |
| Data steward | M04、AUDIT、M02、M14及其他仍memory模組 | 按提案編號晉升正式migration，保留RLS/回填/版本；repository+command/receipt/audit/outbox同交易 | 模組against既定ports完成業務與負向檢查 |
| Platform steward | M02quote、M04adapters、OPS非合成宿主 | 可信組裝與權威來源在bootstrap前注入；預設不可用保持明確，不能換成全允許fake | isolated元件與正向fixture繼續，正式掛載另給證據 |
| UI steward | PROFILE、RESEARCH、PRICING、各domain | 我的工作來源、現有screen/route、完整S13模式與簽署同頁狀態；保留深連結/返回 | 各feature內部先做，不並行覆寫共享screens/registry |
| QA/Build steward | 各domain + UAT-PREP/UAT | 應跑的已定位診斷進原驗收範圍；本版runner、UC/例外/journey及必要browser收據 | 正常域回歸與E2E測資可同步；不等全部完工才開始 |

每列是共享工作切面，不是新增全域串行前置任務。若共用檔不在目前live scope，由Supervisor協調同卡/既有協調卡更新，不能改別人正在review的候選。

## 3. 對診斷交付的處理

必讀原診斷及目前產品：#280研究、#189機會、#191認列、#192獎金、#186退款、#187申辦。它們保存問題證據；合併診斷沒有改變產品行為。worker按文中正式入口及最小範圍修復，沿原要求比較修正前後；版本、身分與副作用的正常功能必須保留。

不要以CI預設測試沒選到diagnostics就忽略缺陷，也不要為得到綠燈刪掉失敗判準。非預設套件可作該卡必要scoped check，最後由QA steward以適用方式納正常回歸，避免每次再靠人工記住。

## 4. 每個修復單元如何交付

| 項目 | Worker應提供 | Reviewer核對 |
|---|---|---|
| 範圍 | finding ID、原task/W、實際callers/symbol、必要共享變更 | 沒有重寫已合格成果，沒有遺漏正式入口 |
| 正常／例外／退回／恢復 | 對應原case ID、前置資料、操作、結果及副作用 | 測的是正式產品邏輯；外部mock邊界清楚 |
| 版本 | 基準、完整candidate、PR head、被測checkout、merge及實際acceptance SHA | 同版證據；candidate與GitHub測試merge不可混用 |
| 驗證 | 命令、exit code、pass/fail/skip、原始log/trace/畫面、provider/persistence模式 | 缺依賴/略過不能充PASS；局部不能代表全卡 |
| 復原 | 原command/key/receipt、重啟後原件、當下權限與唯一副作用 | 不換鍵重做、不把未知當失敗、不污染另一契約 |
| 交接 | 同卡未解finding、正式參數/外部接線未驗清單 | 原required_acceptance與父卡scope仍完整 |

沿原candidate lifecycle交審、同SHA獨立review、同SHA CI、合併、驗收。`operational_acceptance_sha`填**實際受驗的已合併產品SHA**；若驗的是後續整合dev，不能寫成早期單卡merge。`ux_v5_acceptance_report`指完整證據。本文不直接把任何母卡標done。

## 5. 可直接交給Supervisor的工作指令

> 讀取本次文件commit下的README、correction-plan.json、task-status.json及原24份workpacket。先在現場ai-status與archive逐卡核對既有DEV候選，將本日finding附回相應原W，保留owner/reviewer及現有候選證據；不無條件重播assign。同步安排API/Event/Data/Platform/UI/QA steward的具體相容變更。優先修已定位的研究、S06、認列、獎金、退款、申辦缺陷，並把M01、M02quote、M04、OPS已有元件接到正式入口。各domain完成原正常/例外/退回/恢復，UAT使用同一整合SHA完成89/199/60/7。每輪回報已消除、仍在修、待驗及具體blocker，不以局部CI綠燈關父卡。不得修改Pantheon/LegendFlow/Agora，不啟動真客戶通知、付款或退款。

本段是交付規格。實際接回/派工紀錄只能由現場既有Supervisor產生；此文件PR不表示已執行。
