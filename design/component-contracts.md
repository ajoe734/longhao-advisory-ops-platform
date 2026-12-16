# 共用管理介面元件契約

所有feature使用相同AppShell、WorkQueue、CustomerSummary、StatusGate、EvidenceDrawer、Timeline、VersionDiff、DecisionForm、MoneyBreakdown、AsyncJobStatus及PermissionBoundary。

| 元件 | 必要props/資料 | 狀態/責任 |
|---|---|---|
| WorkQueue | rows、cursor、filters、as_of、owner、next_action、due_at | loading/empty/stale/error分開；可鍵盤選擇 |
| StatusGate | gate_code、status、reason、valid_until、allowed_actions | 多個gate不可合成已開通布林值 |
| EvidenceDrawer | object_ref/version/hash、classification、authorized download | 下載前授權；無權限不預載 |
| VersionDiff | base/current、changes、stale_reviews | 不自動套用過期approval |
| DecisionForm | aggregate_version、idempotency_key、decision、reason、step_up | 驗證/競爭/送出pending/去重結果 |
| MoneyBreakdown | currency、decimal amounts、policy_version、source refs | 展示gross/tax/net/fee/adjustments，計算在server |
| AsyncJobStatus | job_id、state、last_error_code、retry_at、provider_ref | unknown≠failed，禁止盲重送付款/訊息 |
| Timeline | occurred/recorded times、actor、source、correlation | 跨渠道同案、immutable事件、非完整PII |
| PermissionBoundary | server allowed_actions與resource_scope | UX提示，不替代API/DB授權 |

元件測試須含窄螢幕、keyboard、screenreader、200%縮放、長中文名稱/金額/多時區和權限撤銷。實際前端build由UI steward實作，這份文件不假稱已有可用prototype。

## UX5-FOUNDATION 差異與掛載契約

基線為 UX4-SHELL 所在的 `7f55abe49da7a4e7d9dd9e32e6c6b44ddb27e4d9`。設計依據為 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2` 的 `docs/ux-v5/text/{Index,States,S00_1}.txt`、`source/ds/longhao/tokens.json` 與 `source/lh.css`。下表的狀態指修改前。

| 條件 | UX4 差異 | 本次落點與核對方式 |
|---|---|---|
| 主導覽與舊入口 | 需修改。已有 13 組，稽核與人員順序、兩個名稱和畫面編號有差異 | `WORKSPACE_NAVIGATION` 依索引列出 60 個模式。角色決定可見子集。純法遵角色走 /compliance。37 條既有路由保留，platform.workspaceById 串回主區。模式編號不代表各領域已完成。 |
| 色彩、字級、間距、焦點 | 需修改。原九色已符合，狀態底色、字級及小圓角缺漏，焦點原為 3px | 保留 colors 與 radius_px 相容欄位。palette 補齊淺底與強邊界，typography 依序為字級、行高、字重。內文 14/22，標題 20/28，間距 4、8、12、16、24、32，移除未使用的 48，圓角 4、6、8。焦點依 lh.css 為 2px 實線、外距 2px。qa/test_ui_registry.py 核對變數。 |
| 載入、空、故障、無權 | 需修改。原先能分辨，缺少舊資料時點、清除與共用恢復 | `shell/states.tsx` 的 StatePanel 分別接受 loading、empty、failed、denied。只有成功讀取可顯示空結果。故障保留同身分上次成功摘要並停用操作。拒絕時清除摘要，禁止預載受限內容。 |
| 必填／跨欄、版本衝突 | 需修改。已有局部錯誤，缺頁首定位、比較 | invalid 接收依欄位順序排列的 issues，呼叫端用 aria-describedby 關聯就地錯誤。changed 顯示雙版本，比較後才能選擇套回仍有效輸入，不能自動送命令。見 IdLookup 與型錄 412。 |
| 外部處理中、未知 | 需修改。已有未知提示，排隊時原筆缺漏 | pending 與 unknown 只接受查詢原筆。工作清單與退款分別顯示，無原始時間明示未提供。失敗與未知分開，不能用重載觸發重送。 |
| 補正、恢復、終態 | 缺共用介面 | returned 指明責任、解除與原覆核點，recovered 分開列出停止、恢復與兩個時點。terminal 顯示影響及生效時間，僅可引用開新案。契約已終止由 ContractScreen 掛載。補正及恢復所需事實由使用元件的領域提供，無資料時不得合成。 |
| 返回與草稿 | 篩選、焦點及捲動已符合。缺搜尋、排序、草稿 | 保留原 preserveWorkListContext 呼叫方式。排序隨工作清單保存，搜尋僅在相同身分記憶體中保存。useDraft 用物件及版本區分，站內換頁提示保留或捨棄，送出成功後清除。切換帳號與整頁離開不持久保存草稿。見共用查找、對帳差異及退款覆核。 |
| 操作條件、影響、複合狀態 | 需修改。已有分項呈現，缺通用確認與主要動作介面 | ActionBar 最多一個 primary。未授權時不傳 primary，condition 交代原因。confirmImpact 在命令及附件寫入前確認對象、版本、金額、有效日、後果。核對申請、核准、原付款、外部回執各欄，後端仍負責授權與版本檢查。 |
| Tab 與寬度 | 需修改。雙欄卡片未提供右欄 | DOM 依導覽、篩選、列表、工作、上下文、操作排列。1280 折疊右欄，表格容器可橫捲。1440 為列表、工作及上下文三欄。1600 多餘空間歸工作欄。 |
| S00.1 | 來源、原因、期限、承辦、下一步及重試已符合。缺接手與等待詳情 | 工作投影沿用已授權來源及租戶檢查，assigned_to_other 僅比較明確指派與登入 actor。無時限不以收件時間代替。檢查 qa/test_ux_v5_foundation.py 與 qa/test_ux_v4_shell.py。 |
| 雙寬度行為證據 | 缺 1280 與 11 狀態回歸 | apps/admin/tests/foundation.test.mjs 測建置後 App 與共用元件。workbench.e2e.mjs 在授權的 Windows 環境跑 1280、1440 × 900，截圖寫至 LONGHAO_ACCEPTANCE_EVIDENCE。DOM 測試無法驗證實際排版。 |

共用介面保留既有領域元件 API。未接入的領域表單仍由各自任務依正式欄位、權限與版本掛載。外部查詢時限、正式服務期限與退款政策均待核定（TBD）。此處沒有新增業務門檻或資料庫異動。

### PR #122 首輪退修後的共用契約

- 保留原始 registry 的五個欄位，由平台依畫面 ID 補工作區。導覽依來源讀取能力選擇落點。只有 AML 職務進入案件佇列，其他有素材讀權的職務前往法遵。系統管理職務不會自動取得全域入口。
- S00.1 的對帳工作以 `/finance/reconciliation?item=<id>` 指向原始證據，清單游標獨立。無參數仍可從清單選案。來源讀取失敗不得代選第一筆。
- 同頁切案、重查卸載表單與換頁均提示保留或捨棄。送出成功清除草稿，切換身分清空工作階段的草稿，新版本不套用舊欄位。
- 退款覆核使用原款、客戶、契約、金額和版本確認決定。核准生效與外部退款完成分列，退款日以 PSP 確認為準。人員核准不取得執行服務的權限。
- 型錄衝突比較後，只有同筆新版仍允許退修時可套回理由。操作者須再次選取退回補正並確認文字，送出使用新證據與新版條件。舊核准及核對結果均不沿用。

### PR #122 第四輪 S00.1 來源定位與角色狀態

- 未連商機且可開啟公司名單的工作保留 `open_path=/ownership/pool`，另附 `pool_customer_id`。卡片及操作列以 `?customer=<id>` 進入，僅顯示 M11 重新授權後同一 `as_of` 快照中該客戶可用或受限的紀錄。已認領紀錄略過，查無、拒絕及讀取失敗均不代選。無參數保留名單入口，行銷摘要維持唯讀。
- AML 已結案工作顯示完成。未結案工作依 M04 當次 `allowed_actions` 顯示下一步。有 `decide_aml_case` 才列入「待我決定」，僅有 `add_aml_case_action` 顯示調查，其餘可讀者顯示唯讀、等待人員。詳情依來源重新判斷操作權。

### PR #122 第五輪 S00.1 原工作與認領期限

- 未連商機且導向 CRM 工作清單的待辦，卡片與操作列從 `crm:<id>` 取工作 ID，開啟 `/crm/worklists?item=<id>`。依 M10 重新授權的清單及同一 `as_of` 續頁，只顯示該工作。同客戶的其他工作不得代選。查無提示返回，權限不足停止，讀取失敗可重試。無參數保留原清單，商機、公司名單與行銷摘要沿用原入口規則。
- 公司名單可認領時提示首次聯絡期限使用台北時間。將本地日期時間補齊秒數與 `+08:00` 後送出，不依瀏覽器所在時區偏移。沿用登入者、版本與冪等鍵，由 M11 重新核對本人、限制與占用狀態，成功後重讀名單。

### PR #122 第六輪 S00.1 研究覆核與候選決定

- J 沿用 M05 的 `research:<id>` 工作與 `open_path=/research/candidates/<id>`。對有覆核連結的 `accepted` 或 `rejected` 候選，用原登入者讀取 M06 分頁。租戶、候選與覆核 ID 雙向一致才附上進行中案件的 `review_case_id`，由 M06 的承辦人與當事人操作決定接手提示和處理狀態。未指派不推定本人，拒絕讀取或缺少來源時僅保留尚未終止的候選資訊，暫時故障顯示清單重試。已簽或已拒絕的覆核不列本人待辦。
- 研究工作由卡片及操作列進原覆核，上下文可回候選證據。候選待決時兩個入口對調。原案重新授權，只有來源允許指派且尚未指派時才顯示「指派給我」。
- K 收件與服務驗證本身均不構成人員核決權。M05 明示 `reject_research_candidate` 才將尚待人員處理的候選列入「待我決定」。同時具備本人進行中覆核時優先列「待我處理」。證據頁及佇列共用拒絕確認，使用畫面所示版本與冪等鍵，成功後重讀。未授權者仍可依讀取權查看證據。

### PR #122 第七輪 S00.1 接手與拒絕競爭

- L 自派沿用 M06 指派命令，僅限當前登入者、畫面未指派且有 `assign_review_case` 的案件。送出畫面版本，收到 412 即停止。重讀授權後顯示目前承辦人、兩個版本及階段差異。仍未指派且新版有權時才可在比較後重新操作。正式改派契約維持原狀。
- M 第八輪 M 延伸至同一 App 內的佇列與證據頁。依登入身分及候選 ID 共用送出狀態，切換入口仍鎖定該筆，保留其他列操作。完成後由目前的佇列或相同候選的證據頁依原權限重讀，撤權即停止顯示證據。其他身分不接收原請求結果。相同篩選可重新查詢，已失效的讀取不能覆蓋重查。412 後停用舊動作，重讀原件並比較版本、狀態、驗證旗標及拒絕權限。即使原列已離開篩選範圍，仍可核對該筆衝突。僅在新版允許時提供重新確認，禁止自動套用。
- N 授權證據頁依 M05 `rejected` 顯示已拒絕、版本、停止後續候選驗證，保留來源與證據引用。時間標示為來源最後更新時間 `updated_at`，不推定為獨立的拒絕事件時間。重開深連結依最新讀取權限及狀態呈現。第八輪 N 延伸確認 M05 只決定候選狀態。確認與終態均提醒分別核對既有報告簽署與發布，拒絕候選無法保證停止或撤回發布。兩入口不預載發布或代送撤回。

### PR #122 第九輪 S00.1 覆核與返回清單

- O（J、N）M05 拒絕後，若經上述雙向核對仍有可見且未結束的 M06 覆核，保留原覆核入口，並列「候選已拒絕」與覆核階段。承辦人、接手提示和操作仍依 M06 最新授權。不得恢復候選拒絕操作。只有候選連結、查無可見覆核或覆核已結束時移除該筆。
- P（M）送出拒絕後返回「我的工作」，同身分清單提示送出中，請求結束時重新讀取並保留搜尋、篩選與排序。舊讀取失效。412 提供「開啟原件比較」，重新讀取原件權限與版本，不自動重送。切換身分不接收其他身分的通知。

### PR #122 第十輪 S00.1 與共用狀態

- Q（J、O）候選重新驗證進入隔離，清單並列「候選已隔離」與可讀的覆核階段。沿用同租戶、雙向 ID 和 M06 當次授權決定承辦、接手提示及入口。首次隔離只有預留的覆核 ID，不能據此推定已有覆核。查無可見案件時仍可依 M05 權限查看候選或決定是否拒絕。
- R（M、N、P）拒絕請求失去回應、逾時或收到伺服器錯誤時，同一 App 登入身分按候選保留原鍵、版本與送出時間。清單可查詢原件，佇列與原件顯示「結果未知」。未取得可見新版時只查詢，不重送。重讀失敗、無權或列離開篩選都不能證明結果。取得新版已拒絕即解除未確認提示，無法推定執行人。取得仍開放的新版，舊版本不再能通過版本檢查，依新版權限先比較再確認。真正的 412 維持比較流程，明確拒絕請求的錯誤另行顯示。
- S（P）首次讀取顯示載入狀態。同身分刷新保留篩選欄位、文字選取及仍存在的列，更新期間提示並停用清單內操作。返回焦點只還原一次，重新讀取不移動使用者已選取的焦點。讀取失敗仍提供重試，撤權清除舊資料。

### PR #122 第十一輪 退修 T/U：他人已修改按鈕尺寸與焦點框層疊

- T（States §2.1/2.2，lh.css `.lh-btn`／`.lh-btn-primary`、`--control-height: 36px`、`--radius-md: 6px`）。`shell/states.tsx` 的 `Comparison` 先前只掛 `className="panel"`，未如其餘狀態經 `panel()` 一併掛上 `worklist-state`，使 `src/styles.css` 的 `.worklist-state button` 尺寸規則（高度、圓角、邊框、間距）不命中，兩顆按鈕退化為瀏覽器預設高度（約 23px），State 示範頁與正式 catalog／research 畫面的「他人已修改」皆受影響。已補上 `worklist-state` class，並依設計將「比較差異」標記為主要動作（新增共用 `.worklist-state button.primary` 規則，沿用 `--primary`／`--on-primary` tokens），「重新套入仍有效內容」維持次要（邊框）樣式；不改既有 props、API、授權或自動套回規則，仍需比較後才可選擇套回。
- U（component-contracts.md／lh.css `focus` token：2px 實線 `#145DAB`、外距 2px）。`features/legendflow_delivery/styles.css` 與 `features/publication/styles.css` 各自宣告 `input/button(/select/textarea):focus-visible`（specificity 0,1,1），蓋過 `src/styles.css` 原本不限範圍的通用 `:focus-visible`（0,1,0）。已在共用樣式新增 `.app-shell :focus-visible`（specificity 0,2,0）與原規則並列，覆蓋 `.app-shell` 內已載入的任何領域焦點樣式，維持 2px／`--focus-color`／外距 2px，不修改任一領域 CSS 檔案。未套 `.app-shell` 的獨立 States 示範頁（無領域 CSS 競爭）沿用原通用規則，行為不變。
- U 續修（PR #151 Codex 覆審兩項殘留觸發）。(1) `App.tsx:92-96` 的 `a.skip-link` 是 `.app-shell` 的前一個兄弟節點，不在 `.app-shell :focus-visible` 的匹配範圍內，只命中最外層通用 `:focus-visible`（0,1,0），被 `screens/research.tsx` 載入的 `legendflow_delivery/styles.css` 之 `a:focus-visible`（0,1,1）蓋過。已新增 `.skip-link:focus-visible`（0,2,0）直接命中跳轉連結本身，優先於該領域規則。(2) `features/crm/styles.css` 的 `.m10-stack button:focus-visible`（0,2,1）高於既有 `.app-shell :focus-visible`（0,2,0），sales 於業務機會中心可 Tab 到的來源分頁按鈕因而維持領域色彩。已將 `.app-shell :focus-visible` 以重複 `:focus-visible` 偽類提升為 `.app-shell :focus-visible:focus-visible`（0,3,0），不新增任何類別選擇器即可蓋過目前所有已知 0,2,x 層級的領域覆寫，且不修改任一領域 CSS 檔案。兩項修正皆維持 2px／`--focus-color`／外距 2px，鍵盤跳轉行為與 hash 不變；回歸見 `apps/admin/tests/foundation.test.mjs` 的「shared focus ring outranks domain overrides at the skip link」與「...at the CRM source tabs」。

### PR #122 第十一輪退修 V/W：共用外框裁切焦點框與控制項離開容器失去尺寸

受驗 M＝`8c74b3067b5c540a00cef2fcd553ef8e6147e3b6`（PR #151 merge，T/U 當輪候選）。Codex 在 Windows 瀏覽器對 M 的覆審重驗（`ux5-foundation-8c74b3067b5c/report.md`）發現兩項新觸發，列為「交 reviewer 判斷」的新觀察，第十二輪退修要求續記 V、W 並修正；本輪前候選為 `04759ab4e1e0f3123577dc039e328b887766f641`。

- V（`src/styles.css:109,174-175` 的 `.screen`；focus token 2px 實線、外距 2px）。`App.tsx:201-208` 的 `<div className="screen">` 原本 `overflow-x: auto` 且無 padding，容器內距邊（scrollport）等於其 border 邊。任何第一個子節點緊貼該邊時（例如 `features/crm/SourceWorkbench.tsx:23-27` 的 `.m10-source-tabs` 第一個分頁按鈕），其 `outline-offset: 2px` + `outline: 2px` 共需向外 4px 的繪製空間，超出 scrollport 而被裁切；`getComputedStyle` 仍回報正確的 `2px solid #145DAB`，故既有以 computed style／CSSOM 比對的 U 回歸測不出此裁切，需實際瀏覽器截圖（`crm-tab-clip.json`、`*-crm-tab-zoom.png`）才能發現。修法是在 `.screen` 本身加上 `padding: var(--space-1)`（4px，恰等於 2px 寬度＋2px 外距），讓 scrollport 同時外擴此距離，四側對齊焦點框保留空間；不改 `overflow-x: auto`（表格仍可橫捲）、不改任一領域 CSS（CRM 分頁按鈕本身高度仍是 M10 範圍，未動）。回歸：`apps/admin/tests/foundation.test.mjs`「shared .screen frame reserves room for the focus ring」，沿用既有 `winningDeclaration`（原 `winningOutline` 泛化為任意屬性）比對 `.screen` 的 `padding` 宣告，解析 `:root` token 後需 ≥ `--focus-width` + 2px；DOM 測試看不到實際繪製像素，此為靜態 CSS 層級的等價證明。

- W（`src/styles.css:154-163` 的共用控制項尺寸規則）。該規則原僅綁定 `.workbench :is(button, input, select)`、`.worklist-state button`、`.work-drawer summary` 三種容器範圍；任何語意上屬於同一套共用控制項、但因畫面結構而落在容器外的按鈕，一律拿不到 `min-height: 36px`／`border-radius: 6px`，退化為瀏覽器預設（約 23px）。兩種落點：
  - ①「比較差異」之外，緊接 `StatePanel kind="changed"` 的平行重載／退出比較按鈕，結構上是面板的手足節點而非子節點：`screens/catalog.tsx:65`「重新載入並核對新版」、`screens/research.tsx:59`（`CandidateConflict`）「重新載入候選」、`screens/research.tsx:253`（`ReviewWorkspaceScreen`）「重新載入案件」。覆審時另發現同檔 `research.tsx:175`（`CandidateEvidenceScreen` 的 `state.kind==="error"` 分支）同名「重新載入候選」按鈕屬於相同模式（容器外、純原生樣式），在 `M conflict recovery respects withdrawn permission, queue=false` 既有測試情境下會被實際觸發（`reject()` 412 後經 `CandidateDecisions.update` 的 `onComplete` 讀者回呼觸發主要 `reload()`，重讀落在 503 upstream 錯誤），一併納入修正範圍，避免同文字按鈕依路徑不同呈現不同尺寸。
  - ② `shell/states.tsx:69-73` 的 `ActionBar`，其 `<footer className="work-actions">` 同樣在 `.workbench`／`.worklist-state` 之外；`src/styles.css:173` 原僅設定 `.work-actions button` 的配色（主要動作），未涵蓋尺寸。影響所有 `ActionBar` 正式呼叫端：`features/customer_identity_application/LegendFlowRegistrationReceipt.tsx:73,97`、`features/customer_identity_application/MergeReview.tsx:69` 的送出按鈕，以及 States 示範頁 `tests/state-fixture.tsx:21-23` 的「撤回」。

  修法不新增任何共用元件或容器，只將既有共用尺寸選擇器（`src/styles.css:154`）同時掛上 `.work-actions button`（涵蓋 W②的所有 `ActionBar` 呼叫端）與新類別 `.worklist-reload`（逐一掛在 W①四個按鈕上，不影響其他領域按鈕；維持「比較為主要動作、重載為次要」——這些按鈕不加 `.primary`，沿用規則內既有的白底／`--border-strong` 次要樣式）。`cursor: pointer` 規則同步擴充相同選擇器清單。不改 `ActionBar`／`StatePanel` 既有 props、API、授權或自動套回規則。回歸：`apps/admin/tests/foundation.test.mjs` 新增 `assertSharedControlSized` 輔助函式（解析 built CSS 的 `:root` token，比對 `getComputedStyle` 的 `minHeight`／`borderRadius` 是否命中 `--control-height`／`--radius-md`，而非硬編 `36px`／`6px`），分別掛在 `catalogConflict`、`L self assignment uses viewed version, race=true`、`M conflict recovery respects withdrawn permission, queue=false` 三個既有 mount 測試，以及「shared recovery actions...」測試的 `ActionBar` 撤回按鈕斷言；舊候選上六個案例的 `minHeight`／`borderRadius` 均為空字串（規則未命中），新候選解析為 `36px`／`6px`。

### PR #156 合併後驗收退修 X：S00.1 返回時原列消失的焦點接續

受驗 C＝`f1f9103403b91a54d03cfdf17cae29010c8cd2d1`（PR #156 核准候選）／M＝`dd11fe58e77778240cc093e7c769a619aa285a19`（PR #156 merge）。Codex 合併後在授權 Windows 驗 X：確認拒絕後返回「我的工作」，若保存的原列已不在清單（已拒絕、篩選不再符合、或返回後才完成的延遲拒絕），鍵盤焦點落在 `<body>`，不是可見的工作清單或其可操作控制項。

- 定位。`shell/workbench.tsx:243-249`（原返回還原效果）只對 `document.getElementById(initialContext.focusId)` 做 `?.focus()` 的 optional call，找不到元素時什麼都不做，還無條件呼叫 `window.scrollTo` 捲回舊座標（即使內容已不同）。同檔 `:314` 的 `visible.find(...) ?? visible[0]` 只決定 `WorkDetails` 顯示哪一筆，不處理清單列本身卸載後的鍵盤焦點接續；兩處都沒有任何機制在原列消失時把焦點交給還可見的東西。
- 修法。新增 `trackedRowId` ref，種子值為 `initialContext.focusId`；一個全域 `focusin` 監聽器持續把它更新為目前聚焦的 `.work-item` 列 id，聚焦移到列以外（搜尋、主導覽…）時清成 `null`——這確保使用者已主動把焦點移走時，之後的重新整理／資料變化永遠不會把焦點搶回來。另一個 `useLayoutEffect`（無 deps，每次 commit 後都跑）只在 `state.kind==="ready" && !refreshing` 且 `document.activeElement===document.body` 且 `trackedRowId.current` 指到的元素確實已經不在 DOM 中時才動作：清單仍有列就 focus 一列（選法見下一點）並把 `trackedRowId` 改指向它，使後續再消失時可以連鎖接續；清單已真正清空就 focus `StatePanel kind="empty"` 的「清除篩選」按鈕。原本「找到就 focus＋捲回舊座標」維持不變，只是把 `window.scrollTo` 收斂成只在真的找到原列時才呼叫（找不到時捲回舊座標沒有意義，內容本就不同）。不改任何 API、授權、`WorkDetails`／`ActionBar`／`StatePanel` 既有 props 或自動重送規則；返回時仍保留搜尋、篩選、排序與（原列仍在時的）捲動位置。
- 合併前 Windows 試跑追加發現並已修正：Supervisor 在本候選（未推送前）於授權 Windows 11 Chrome 158／Edge 159 對 31 列長清單重跑，發現清單仍有其他列時原本直接取 `document.querySelector(".workbench .work-item")`（DOM 第一列）會把焦點丟到畫面外——原列若在第 21 列（scrollY≈8000）消失，fallback 卻跳回頂端第 1 列，畫面未捲動，焦點框落在可視區上方約 7,700px，下一次 Tab 直接把整頁彈回最上方，兩瀏覽器兩寬度 4/4 重現。改為 `[...document.querySelectorAll(".workbench .work-item")].find(item => item.getBoundingClientRect().top >= 0) ?? rows.at(-1)`：取目前捲動位置以下（含消失列原本位置往後遞補上來的那一列）的第一個可見列，清單中沒有更後面的列才退到最後一列（涵蓋「消失的剛好是最後一列」）。Windows 重跑：長清單四情境（含最後一列）× 兩寬度 × 兩瀏覽器 16/16 焦點在畫面內、捲動位置不變；原退修 X 九情境仍 Chrome 18/18、Edge 18/18；`tsc`／`foundation.test.mjs` 104 過／`workbench-return-focus.mjs` 5 過均未退步。
- 回歸。`apps/admin/tests/foundation.test.mjs`：(1) 既有 `P worklist return during rejection success row` 原本在 `focus==="row" && outcome==="success"`（拒絕完成後清單真正清空）時略過返回後的焦點斷言，已改為正面斷言焦點落在 `[data-state="empty"] button`；(2) 新增 `X worklist return redirects focus to the remaining row when the focused one is excluded by a refresh`，驗證清單還有其他列（`research:c2`）時焦點接到該列、而非清空整個清單；(3) 新增 `X worklist return focuses the first visible row when the saved row no longer matches the filter`，涵蓋「沒有送出任何命令，只是返回時原列已不符篩選」（他人或背景流程改變了候選狀態）這類最初還原就找不到元素的情況。三案在未修前的候選上验证會失敗（焦點停在 `document.body`），修正後通過；未涉及任何後端投影或授權變更。jsdom 無版面座標，無法在這三案內驗證「捲動位置以下第一列」這條規則本身，因此另在 `apps/admin/tests/workbench.e2e.mjs`（需 Windows 授權環境執行的 Playwright `test:workbench`）新增一段：以 `page.route` 覆寫 `/api/v1/work-items`、`/api/v1/research-candidates/c1`、`/api/v1/research-candidates/c1/rejection` 產生 31 列合成清單（`research:c1` 在第 21 列）、送出拒絕、返回、待拒絕完成後斷言新聚焦列的 `getBoundingClientRect()` 落在視窗內且 `scrollY` 與返回當下相差 < 300px；此段本 VM 不可執行（禁啟瀏覽器／伺服器），僅完成語法檢查（`node --check`），需待下一輪 Windows 驗收實跑。

### PR #166 退修 Y1/Y2/Z：返回時的捲動復原、取消接續與測試身分

受驗 C＝`cdda38639ff1f8a3cce413d6f3ccdd4ae4ecc142`（PR #166，前候選 dd11fe5 系列的 X 修正已過）。Codex 唯讀覆審在 X 修正本身之上發現三項本輪變更引入的問題，列為 Y1、Y2、Z。

- Y1（`shell/workbench.tsx` 原 248–259）。還原效果在 `document.getElementById(initialContext.focusId)` 找不到原列時整段略過，連 `window.scrollTo` 都不呼叫；31 列長清單裡原列先被處理完才返回（候選已 `rejected`，第一次 GET 就不含它）時，其餘 30 列順序與座標都還有效，使用者卻被丟回頂端第一列，閱讀位置全失。修法：`window.scrollTo({ top: initialContext.scrollY })` 一律呼叫，不再被 `if (row)` 卡住——瀏覽器對捲動目標本來就會限制在實際可捲範圍內，不需要額外手算 `scrollHeight`（jsdom 的 `document.documentElement.scrollHeight` 恆為 0，手算夾限在單元測試環境裡反而會把有效座標誤夾成 0）；找到原列才額外 `focus`，找不到則保留目前的 `document.body` 讓下一步的重新導向效果依「目前捲動位置」挑可見列接手，而不是固定回到第 0 筆。
- Y2（同檔原 262–309）。載入或刷新期間使用者按 PageDown／滾輪／實際捲動，原本只會讓「是否執行初始還原」的 `restoreConsumed` 變 `true`，但決定「原列消失時要不要把焦點從 `<body>` 轉給目前可見列」的獨立 `useLayoutEffect`（無 deps、每次 commit 都跑）完全不看這個取消信號，資料一到就照樣把焦點搶回某一列，等於使用者明確取消也攔不住這次候補聚焦。修法：新增 `suppressFocusRedirect` ref，搭配一個依 `isLoadingOrRefreshing =（state.kind==="loading"）||（state.kind==="ready" && state.refreshing）` 掛載的 `useLayoutEffect`——每次新的載入／刷新週期開始都重置為 `false`，週期中若觸發同一組取消事件（`scroll`／`keydown` 導覽鍵／`wheel`／`touchmove`，偵測邏輯與原本的 `restoreConsumed` 取消完全對稱）才設為 `true`；重新導向效果在真的要接手焦點前先檢查這個旗標，若為 `true` 則只清空 `trackedRowId`、保持焦點原地（通常仍是 `<body>`），不搶。這個機制同時涵蓋 Y1 的初次載入週期與任何之後的背景刷新週期（例如候選狀態在使用者返回後才改成 `waiting_person` 而被目前篩選排除，觸發的是刷新而非初次載入），因為兩者共用同一個 `isLoadingOrRefreshing` 判斷。`document.activeElement !== document.body` 的既有檢查本來就會在使用者已明確把焦點移到別處（例如主導覽）時略過，不需要額外處理。
- Z（`apps/admin/tests/workbench.e2e.mjs:289`）。測試用 `?as=analyst_reviewer`（底線）當身分 key，但 `synthetic_identities.py:101` 的身分 key 其實是 `analyst-reviewer`（連字號），底線的是其角色代碼（`roles` 裡的 `analyst_reviewer`）。`App.tsx:41` 的 `identities?.find(row => row.key === selectedKey) ?? identities?.find(row => row.key === "platform-admin")` 在 key 找不到時悄悄退回 `platform-admin`，而這段測試接下來三個 route 對任何呼叫者都無條件放行，掩蓋了「實際選中的其實是管理員、不是研究覆核員」這件事。只改測試字串為 `?as=analyst-reviewer`，不動任何產品授權邏輯或角色判斷；其餘同檔的 `service-agent`／`delivery-operator`／`member-a` 身分 key 本來就已經用連字號，與這處修正後一致。

回歸與驗證。`apps/admin/tests/workbench-return-focus.mjs` 新增第二組五情境（`ordinary`／`sidebar`／`scroll`／`PageDown`／`wheel`）：保存的 `focusId` 設為一個回應中不存在的 id（`support:removed`），回應只含另一列（`support:case`）。先以修正前（本輪候選的直接前一版）跑過一次確認會失敗——`scroll`／`PageDown`／`wheel` 三案斷言失敗（`document.activeElement` 不是預期的 `document.body`，焦點被搶走），`ordinary`／`sidebar` 本就通過；修正後 10/10 全過。`apps/admin/tests/foundation.test.mjs:1491` 的既有 `X worklist return focuses the first visible row when the saved row no longer matches the filter` 原本在 `excluded` 為真時直接讓伺服端回應省略 `c1`（`items: excluded ? [other] : [c1, other]`），沒有真正走過「`c1` 仍在清單裡、只是狀態變成 `waiting_person` 而被目前篩選排除」這條路徑；已改為兩種情況都回傳 `[c1, other]`，只讓 `c1.status` 隨 `excluded` 切換，交由前端 `matching()` 篩掉。驗證指令：`node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null`（TypeScript 7.0.2）退出 0；`TZ=America/New_York node --test tests/workbench-return-focus.mjs`（Node 22 系列，jsdom 26.1.0，`npm run build` 先產生 `dist/`）10 過；`TZ=America/New_York node --test tests/foundation.test.mjs` 104 過；`node --check` 三支改動的 `.mjs` 與 `git diff --check` 均退出 0；`PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q qa/test_ux_v5_foundation.py qa/test_ui_registry.py` 33 過（本輪未改動任何 Python 或 API 檔案，僅作回歸確認）。`apps/admin/tests/workbench.e2e.mjs` 的語法以 `node --check` 確認通過，但其 Playwright 執行（含 Z 的身分修正、Y1 長清單捲動座標）需要啟動本機伺服器與瀏覽器，VM 禁止啟動服務，待下一輪 Windows 授權環境執行 `npm run test:workbench` 補驗。

### PR #166 退修 1/2：Y1/Y2 修正本身留下的「未聚焦列被誤接續、已聚焦列反而接續不到」

受驗 C＝`ba099f43c07f8932c80eff9a5d37a2d52608d8ba`（PR #166，上一輪 Y1/Y2/Z 已過）。Codex 唯讀覆審在 Y1/Y2 修正本身之上發現兩項本輪變更引入的問題（這輪重新編號為 1、2，非延續 Y1/Y2 編號）。

- 定位。上一輪引入的 `suppressFocusRedirect` ref 依 `isLoadingOrRefreshing` 掛載，每個新的載入／刷新週期開始都無條件重置為 `false`（`shell/workbench.tsx` 原 300 行）。問題 1：使用者在「返回」後的第一次讀取（`trackedRowId` 仍是種子值、從未真正聚焦過）期間按 PageDown 取消，當下正確留在 `<body>`；但緊接著的下一次背景刷新（拒絕完成觸發 `reload()`）一開始就把旗標重置回 `false`，等於把上一輪的取消訊號洗掉，原列消失時又把焦點搶給候補列——兩輪取消只對「這一次」週期有效，對「種子值從未被真正聚焦過」這件事沒有任何記憶。問題 2：同一個 `onKey` 清單把 `Tab` 也當成取消鍵，但 Tab 本身就是會把焦點移進某個元素的鍵；使用者在刷新期間按 Tab 真的進到原列的按鈕（或滾輪後仍選擇聚焦該列）時，取消旗標已經設為 `true`，等到原列真的消失，重新導向效果看到旗標為真就直接放棄，連「這個列剛剛真的被聚焦過」都不認帳。
- 修法。改用 Supervisor 在合併前 Windows 試跑中驗證過的參考修法（`.orchestrator/evidence/ux5-foundation-pr166-ba099f43c07f/suggested-fix.patch`，當時已過 `return-refresh` 12/12、`return-position` 16/16、退修 X 九情境 18/18，兩瀏覽器皆同，Node 既有 104＋10 案全過，但該輪未補對應回歸測試，本輪補齊）：`trackedRowId` 初始值改為 `null`（不再用 `initialContext.focusId` 當種子），只有真的收到 `focusin` 落在某個 `.work-item` 時才會被設成非空；還原效果找到原列就直接 `focus`，找不到就呼叫新抽出的 `focusNearestRow()`（原本重新導向效果裡「挑可視範圍內第一列、否則退到最後一列、清單真空時聚焦『清除篩選』按鈕」那段邏輯，原樣抽成共用函式）。整段刪除 `suppressFocusRedirect` 與其掛載的 `useLayoutEffect`（含 `isLoadingOrRefreshing` 的 `keydown`／`wheel`／`touchmove`／`scroll` 監聽），淨減約 20 行。因為 `trackedRowId` 現在只會在「真的被聚焦過」時非空，被取消的返回從一開始就沒有東西可以被誤接續；真的被聚焦過的列在任何時候消失（不論刷新期間有沒有按過 Tab／滾輪）都還是會被重新導向效果接到——不需要額外的旗標去分辨「這次刷新算不算被取消」。不改任何 API、授權、`WorkDetails`／`ActionBar`／`StatePanel` 既有 props 或自動重送規則；返回時仍保留搜尋、篩選、排序與（原列仍在時的）捲動位置。
- 回歸。`apps/admin/tests/foundation.test.mjs` 新增三案，均沿用既有 `mount` 輔助與 `received`／`rejected`／`researchItem` fixture，身分改用 `mount(t, ["analyst-reviewer"], "/work", respond, ["analyst_reviewer"])`（key 與角色代碼分開傳，呼應 Z 的教訓）：(1)「worklist refresh never chases a row nobody actually focused after an explicit cancel」——返回後的第一次讀取保持未決（`Promise.withResolvers`），讀取仍在途時對 `document.body` 送出冒泡 `PageDown`，放行該次讀取後 `document.activeElement` 須仍是 `document.body`；再放行拒絕的 POST 觸發下一次背景刷新移除 `c1`，焦點仍須停在 `document.body`（舊版在這一步會被接續到 `research:c2`）。(2)（`for (const trigger of ["Tab", "wheel"])`）「a row genuinely focused via Tab still redirects once a later refresh removes it」——先讓返回的還原正常落地（`document.activeElement?.id === "research:c1"`），放行拒絕的 POST 後暫扣觸發的刷新讀取，於 `.work-layout[aria-busy="true"]` 期間對 `document.activeElement` 送出冒泡 `keydown Tab` 或 `wheel`，再手動對 `#research\:c1 h3 button` 呼叫 `.focus()`（模擬 Tab 真正落點，或滾輪後使用者仍選擇聚焦該列），確認已進入該按鈕後才放行刷新；期望接續到 `research:c2`（舊版兩個 trigger 都會落到 `document.body`）。三案在 `ba099f4` 上會失敗、在本次修正後通過。
- `apps/admin/tests/workbench.e2e.mjs`（Playwright，需 Windows 授權環境執行 `npm run test:workbench`，本 VM 禁止啟動瀏覽器／伺服器，僅完成 `node --check` 語法檢查，待下一輪實跑）：既有的 31 列返回案（`long-list-return-focus`）補上——離開前（點擊「開啟工作」之後、`preserveWorkListContext` 同步寫入的同一瞬間）與返回後的 `scrollY` 直接比較（容許誤差 2px，而非原本只斷言「大於 1000」）；返回後再按一次 `Tab` 確認焦點仍留在 `.workbench` 內（驗證接續到的列真的可互動，不是技術上符合 id 但其實已不在可互動路徑上）；三個合成 route 記錄並核對 `Authorization`（恆為 `analyst-reviewer`）、拒絕 POST 恰好一次、`If-Match "1"` 與 `Idempotency-Key` 非空。另外新增 `for (const scenario of ["never-focused-cancel", "genuinely-focused-survives-tab"])` 迴圈，在瀏覽器層重現上述兩個 jsdom 案：暫扣「返回」觸發的那一次讀取，`never-focused-cancel` 在暫扣期間按真實鍵盤 `PageDown`，放行後期望停在 `<body>`，之後拒絕完成觸發的刷新移除原列仍須停在 `<body>`；`genuinely-focused-survives-tab` 讓返回正常聚焦原列後，才在下一次刷新 `aria-busy="true"` 期間按真實 `Tab`，期望原列消失後接續到可見列。
- 更正。上一份報告（`.orchestrator/evidence/ux5-foundation-pr166-cdda38639ff1/report.md`）與本檔前一節引用的「長清單四情境（含最後一列）×兩寬度×兩瀏覽器 16/16 焦點在畫面內、捲動位置不變」一句，其「捲動位置不變」半句不正確：當時 `long-list.mjs` 只檢查焦點是否落在可視範圍內，沒有比較離開前後的 `scrollY`；「先完成拒絕再返回」等四個情境實際上是從約 8000 跳回 0（即跳回清單頂端）才被接續，卻被計為通過。本節與 PR #166 說明中任何複述這句「16/16 捲動不變」的地方以此為準更正；改用 `tools/return-position.mjs`（比較離開前後 `scrollY`）才是本輪與下一輪驗收應依據的判準，`ux5-foundation-pr166-ba099f43c07f/report.md` 記錄的「長清單返回 `return-position.mjs` Chrome 16/16、Edge 16/16」已是比較過前後座標的結果，可信。
- 驗證指令。`node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null`（TypeScript 7.0.2）退出 0；`TZ=America/New_York node_modules/.bin/vite build`（Vite 8.3.8）退出 0；`TZ=America/New_York node --test tests/foundation.test.mjs`（Node 22.23.5）107 過；`TZ=America/New_York node --test tests/workbench-return-focus.mjs` 10 過；`node --check` 三支改動的 `.mjs` 與 `git diff --check` 均退出 0；`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q -p no:cacheprovider qa/test_ux_v5_foundation.py qa/test_ui_registry.py qa/test_ux_v4_shell.py` 42 過、1 則既有 `TestClient` 棄用警告（本輪未改動任何 Python 或 API 檔案，僅作回歸確認）。`apps/admin/tests/workbench.e2e.mjs` 的 Playwright 執行（含本輪新增的瀏覽器層重現、31 列返回的捲動前後比較與下一個 Tab）需要啟動本機伺服器與瀏覽器，VM 禁止啟動服務，待下一輪 Windows 授權環境執行 `npm run test:workbench` 補驗並更新本節判準。

### PR #156（V/W 候選）與 dev 兩輪同步

候選鏈：T/U 的核准候選 C=`9ea01ef032c742636043051740ea08a6900997f7`（PR #151 merge M=`8c74b3067b5c540a00cef2fcd553ef8e6147e3b6`）→ V/W 實作候選 `5e891e0b47c4002e1a1e6c015f5389d38df1a799`（PR #156，前候選即上列 C，非 `04759ab4e1e0f3123577dc039e328b887766f641`——該 SHA 是 T/U 當輪、而非 V/W 當輪的前候選，PR 說明曾誤植，已更正）。`c8c81e2dc443bb4c306c8ce28fb2239b53918231` 為第一次與 `origin/dev`（當時頭為 `0bd333a797af16e0d19bd1d9b5d450f64a239d4f`）的一般 merge，五個受驗檔（`apps/admin/src/screens/{catalog,research}.tsx`、`src/styles.css`、`tests/foundation.test.mjs`、本檔）與 dev 無重疊，merge 乾淨。Codex 覆審該 SHA 時 `origin/dev` 已前進到 `ff4ebf14543d1a4a47b88b1948778c2066dab16b`（新增 UX5-PEOPLE-DEV-2，僅觸及 `modules/people`、`modules/recovery`），導致 PR 當時回報 `mergeable=false`；本輪以 `git merge origin/dev` 再同步一次得 `5b908ab8ba6d0d6031a0e28837d2c2d4c5365464`，一樣零衝突（UX5-PEOPLE-DEV-2 不觸及此任務五檔）。`features/customer_identity_application/MergeReview.tsx:69` 的路徑引用已於上列 W② 更正（原誤植為 `features/agora_review/MergeReview.tsx`，實際檔案不在該目錄）。

W①的既有回歸（`catalogConflict`、`L self assignment`、`M conflict recovery respects withdrawn permission`）都經由上游 503 或既有 412→比較流程間接命中各自的重載鍵，其中 `M conflict recovery` 的 `queue=false` 分支實際斷言的是 `CandidateEvidenceScreen` 頂層 `state.kind==="error"` 分支（`research.tsx:175`，503 觸發）的「重新載入候選」，並非 `CandidateConflict`（`research.tsx:59`）本身、位於 `[data-state="changed"]` 旁的同名按鈕——兩者文字相同、選擇器與 React 元素都不同，前者是 503 upstream 錯誤的產物，後者才是 W①真正要修的「比較面板手足節點」。已在 `foundation.test.mjs` 新增永久回歸 `CandidateConflict changed-panel reload stays secondary, sized and GET-only`（queue×有權／撤權四組），全程保持上游 GET 皆 200，使 412 後直接進入 `CandidateConflict` 自身的比較畫面（不經 503），斷言：(1) 重載鍵是 `[data-state="changed"]` 的 `nextElementSibling`、不帶 `.primary`、`minHeight`／`borderRadius` 命中 `--control-height`／`--radius-md`；(2) 點擊重載只增加一次 GET、不新增 POST；(3) 全流程拒絕命令（POST）僅送出一次；(4) 比較後「拒絕」按鈕依重讀候選當次 `allowed_actions` 顯示或隱藏（有權／撤權）。已驗證此測試能偵測迴歸（暫時移除 `.worklist-reload` 選擇器重跑 4 個案例皆失敗，恢復後全數通過）。
