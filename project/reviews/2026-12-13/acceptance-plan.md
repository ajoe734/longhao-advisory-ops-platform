# 完整操作驗收與缺項關閉計畫｜2026-12-13

本計畫對應 `dev@b3ece949dc0351a977280453e26014789ffbc051` 的盤點。它定義後續如何證明完成，**不是已執行測試報告**。既有執行結果以[E04]及[E06]–[E09]為準。回到[完整盤點](README.md)與[缺項清單](gap-register.md)。

## 1. 驗收單位與必要紀錄

每筆驗收以「UC＋子流程＋角色＋資料情境＋候選SHA」為單位。入口、正常、例外、退回、恢復五態是基本視角，不代表每個UC只有五條分支，也不能把21×5張畫面算成已完成105條流程。若某流程無退回動作，記不適用理由和其取消／拒絕語義，不硬造一個退回按鈕。

| 必填欄 | 應記內容 |
|---|---|
| 識別 | 案例ID、UC／子流程、畫面／模式、模組、缺項ID |
| 版本 | base、candidate、實際checkout／merge SHA、tree、設定／政策／供應端版次 |
| 環境 | API／DOM／真瀏覽器／正式儲存／供應商測試環境，瀏覽器與尺寸 |
| 資料 | 合成租戶與客戶別名、原契約、研究／決策／交易ID、來源時點、使用授權 |
| 操作 | 觸發、入口、員工要做的事、前置條件、預期結果、實際結果、下一角色 |
| 例外 | 缺資料、無權、舊版本、退修、外部失敗／未知，恢復後保持哪些原件 |
| 證據 | 螢幕／鍵盤操作、回執、版次／雜湊、audit／outbox或適合的來源紀錄 |
| 結果 | PASS／FAIL／BLOCKED／NOT_RUN／PARTIAL／N/A及理由、驗收者與日期 |
| 成效 | 指標、分母、來源、期間、成本／收益意義；不可用頁面訪問數取代工作結果 |

公開repo只留合成資料與去識別證據；真實個資、付款資訊、受限AML與簽章私密資料依公司受控儲存規則管理。文件只記必要引用，不上傳原始內部附件。[E18]

## 2. 角色與資料準備

至少包含網站會員資料接收、業務、服務人員、分析師／研究覆核、簽署資格者、財會經辦／覆核、AML專責、法遵、人員管理、內稽與維運等實際角色。以既有RBAC及資格決定動作，不能在驗收中給所有人全權來讓流程通過。

同一合成世界至少準備：有共用研究資格但未訂指定模型的會員、已訂模型者、標準顧問服務者、親帶專屬者、多份並行契約者、待補件者、已終止但退款待決者，以及不同會員／租戶。資金Pool屬另一投資公司，會員採納與實際執行資料分開。沒有經授權的會員實績就維持未知。

## 3. 21 UC 的實際操作目標

下表是待完成／確認的操作驗收要求。既有API或合成案例可以重用為前置證據，不能取代實頁操作。每列正常、例外與恢復須有具體結果；不要為了打勾建立沒有工作目的的紀錄頁。

| UC | 工作與入口目的 | 這次操作必須證明 | 成效／品質指標 | 關聯缺項 |
|---|---|---|---|---|
| 01 | 網站註冊接收與投資履歷 | 網站資料不足不得完成；後台收到的缺附件先查同步；有內容更正再回網站。 | 有效註冊查核工時、同步例外率 | G06 G07 G10 |
| 02 | 模型型錄與上架 | 以同筆快照走完退修、重核、上架與暫停；模型績效不可當會員績效。 | 快照完整率、上架審查工時 | G06 G10 G12 |
| 03 | 屬性與既有組合匹配 | 無適合組合不能強制成交；重大 Profile 變更後保留舊版並重評。 | 有效匹配率、推薦接受率 | G05 G06 G12 |
| 04 | 方案申辦與訂閱權益 | 同一客戶並行契約、補件、拒絕、撤回、同步未知及恢復都在實頁驗收。 | 有效開通率、申辦耗時、重複開通數 | G06 G10 G12 |
| 05 | 決策收件與研究交接 | 正式 Pantheon 來源／Agent 版本與個別用途有效期仍待供應端核對。 | 收件完整率、決策至簽署時間 | G05 G10 G11 |
| 06 | 研究下載、改版與覆核 | 分析師可採原稿；私人內容不能進共用研究或可自由下載的工作包；驗實際檔案操作。 | 研究處理工時、退修率、依據完整率 | G06 G07 G11 |
| 07 | 正式簽署與自動發布 | 真實簽署證據、授權撤回、舊版失效、未知結果查原筆及前端預覽。 | 簽驗成功率、重簽／重複發布數 | G06 G09 G10 G12 |
| 08 | 報告與訊號交付 | 共用閱讀與訊號受眾分離；報告可讀後才送相依訊號；原受影響會員到期後的必要更正另依核定通知政策驗收。 | 有效送達率、缺研究連結率 | G01 G06 G10 G11 G12 |
| 09 | 會員專屬投組與授權 | 真實 Agent 版次與授權權威來源、撤回後停止新建議及僅本人資料可見。 | 授權完整率、資料有效率 | G06 G10 G12 |
| 10 | 會員專屬研究與建議 | 保留本人隔離，補實機、真實外送與正式持久化；不得仍列作未實作。 | 專屬建議研究覆蓋率、本人交付率 | G06 G09 G10 G11 |
| 11 | 工作來源、商機及分派 | 逐來源驗真實觸發和結案；年度回顧與正常自動續約不得無條件變業務案。 | 合格名單率、有效聯絡率、來源轉換率 | G03 G05 G06 G07 |
| 12 | 同來源考核、歸屬與轉換 | 同來源同期間比較；未聯絡、拒絕、未轉換和退款均須有可追的結果。 | 同來源升級率、續約率、退費後貢獻 | G05 G06 G13 |
| 13 | 固定方案與顧問費提案 | 最新要求的內部價值評估、核准固定費提案、下一期接受與效果考核需另對齊。 | 固定費提案接受率、增額認列收入、貢獻 | G02 G04 G07 G12 |
| 14 | 顧問履約、客服與客訴 | 每個來源有履約義務／客戶請求／異常依據；工時連核定費率才可計成本。 | 履約完成率、單位服務成本、申訴時效 | G03 G04 G06 |
| 15 | 應收、收款、認列與對帳 | 正式帳源與憑證／會計政策、終止截止、跨期調整和關帳控制。 | 自動對帳率、認列正確率、收入貢獻 | G04 G10 G12 G13 |
| 16 | 終止、退款與獎金調整 | 在同一財務案例驗終止先於退費爭議處理、部分退款及原獎金調整。 | 退款完成時間、重複出款數、調整一致性 | G06 G10 G13 |
| 17 | AML 受限例外 | 供應商與正式風險／EDD政策、實頁遮罩、移交與補件；正常檢核不新增人工站。 | 例外處理時效、誤轉派率、受限資訊保護 | G06 G10 G12 |
| 18 | 素材及制度版本 | COMPLIANCE-01／02／03 真瀏覽器流程與制度核定證據。 | 核准版本使用率、退修週期 | G06 G12 |
| 19 | 人員資格、衝突與權限 | 正式身分供應、到離職時效、代理到期、交接不阻擋立即撤權。 | 撤權時效、逾期資格阻擋率 | G06 G10 G14 |
| 20 | 稽核、缺失與獨立複查 | 最新候選的角色交接、不可變證據及改善結案；不能沿用舊版3案為全系統驗收。 | 取證工時、缺失逾期率、獨立複查完成率 | G06 G08 G09 |
| 21 | 角色工作台、系統恢復與經營分析 | 全頁鍵盤與捲動、來源缺值原因、真實成本、正式環境恢復與驗收登錄。 | 未知結果解決時間、工作處理時效、服務貢獻 | G04 G05 G06 G08 G09 G11 G14 |

## 4. 五條跨模組驗收流程

### A. 模型訂閱及共用研究支持的訊號

由有效網站資料與Profile觸發，核對模型適配、方案、客簽、公司承接、付款與權益，再接實際決策、分析師覆核簽署、自動發布、逐會員訊號及報告連結。驗同一個訂閱／決策／研究／發布關係，不在每站換成無關示範ID。

**完成證據：**會員只收其符合資格的訊號、每筆訊號連確切研究版本、可取得完整報告，accepted／sent／delivered／read分開。多會員共用同研究，每人的異常互不拖累。G01另驗未訂該模型但具共用報告資格者的閱讀。

**例外與恢復：**無匹配、方案暫停、資料重大變動、付款未知、權益同步失敗、簽署未知、報告未可讀、單人失權與交付未知。未知先查原筆，恢復後不重複開通／簽署／發布／交付。原建議的受影響會員即使訂閱已到期或終止，必要更正／撤回通知仍依公司核定政策處理，限於更正原內容，不附促銷或新投資建議；保存原發布、原收件人、通知依據與回執，不以重新開通訂閱繞過。這是待驗分支，不代表已確認現行程式錯誤。

### B. 標準會員的專業履約

由契約明定義務、年度回顧到期或真實客戶需求進件，行政問題由客服處理，投資問題交有資格人員。服務引用正式研究，內部筆記與對客摘要分開，回覆、回執、後續事項、實際工時與結果可追。

**完成證據：**本次服務能對回契約和客戶需求；成本能由工時及核定費率、共用成本分攤取得。S06先算履約，有額外需求才連新商機；不能為每次接觸強造成交。

**例外與恢復：**資格失效、研究退回、申訴需獨立人員、重複跨通路案件、服務改期或取消。轉派保留脈絡，客訴不由原責任人自行結案。

### C. 高階會員專屬投組與建議

由有效親帶服務、Profile、授權用途與會員綁定開始，取得決策、選擇共用研究或個別補充研究、分析師覆核、簽署、自動發布並僅交付本人。會員是否採納與實際成交另外取具授權的回報，不由送達推定。

**已有證據：**PR90的同一M02綁定合成鏈及5項E2E已通過CI。此處後續要驗實頁、正式Agent版次／授權來源、實際檔案與正式儲存，不能仍要求重做已修的主鏈。[E04]、[E24]

**例外與恢復：**授權撤回、Profile變動、綁定失效、分析師改派、私人文件更新或外部未知。共用報告可共享，私人資產及個別建議仍限本人，不能為通過測試把私人資料改成公共。

### D. 業務升級、固定費提案與考核

用規則版本與合格來源產生工作，記錄誰被分派、為何聯絡、是否允許聯絡、既有服務及重複案排除。完成聯絡、需求／固定方案建議、必要核准、客戶接受、契約與收款、認列、轉換歸因及獎金。G02的下一期固定費提案依核定規則補上。

**完成證據：**同來源同規則版本及相同成熟期間的分母完整；沒聯絡、拒絕、無升級、維持原價或退款都可見。只認領名單不成交、不領獎金；維護歸屬、實際促成人和受領人分開。成功升級後的歸屬及獎金有明確依據，獎金以財會與核定政策為準。

**例外與恢復：**需求不符、容量不足、客戶拒絕、升級失敗、已撤銷聯絡同意、業務離職及多人爭議。升級失敗保留原合約；履約義務不因商機關閉消失；歷史分母不隨規則改版重寫。

### E. 收入、終止退款、獎金與控制

同一案例核對應收、收現、手續費、預收、按期認列、成本、獎金、終止與退款。抽取該案例做稽核樣本，受限AML只在有真實觸發時交專責，不為了流程圖建立人人必過的人工站。

**完成證據：**服務終止按有效日期處理，退款金額爭議與出款進度獨立；其他有效契約保留。原付款、原憑證、原認列和原獎金批次能相互核對。稽核發現由被查單位改善，獨立內稽確認。

**例外與恢復：**第三人付款、金額差異、重複扣款、退款未知、跨期部分退款、晚到事件、相同回執重播。不得把核准當付款成功或把收現當收入。同一退費可同時引起收入沖減與按核定政策調整原佣金；禁止的是在已含收入沖減的計獎基礎E再扣同筆退款，或將同一筆佣金沖回重複入帳。

## 5. 十個既有跨流程案例的剩餘驗收

以下沿用既有X1–X10名稱；合成結果已有證據，這裡列實機及正式接線的剩餘範圍，不另造一套平行編號。[E04]

| ID | 案例 | 已有證據 | 還需驗 |
|---|---|---|---|
| X1 | 共用決策逐人交付 | 同世界付費模型收件及雙會員替身獨立受理 | 實際頁面、報告可讀先後、真實送達；G01另驗共用閱讀 |
| X2 | 專屬研究僅本人 | 同M02綁定至簽發與本人受理，撤權回歸 | 正式來源、實頁與儲存；不再列未修功能阻斷 |
| X3 | 無匹配不成交 | 無候選或未上架阻擋選擇 | 畫面理由、返回與資料更新後重新評估 |
| X4 | 升級失敗 | 原合約與權益保留 | 取消／拒絕／付款差異後的同筆客戶360 |
| X5 | 分析師退回 | 退回、拒絕、修訂、舊版衝突與零發布 | 真實文件、差異預覽、重新覆核及簽署 |
| X6 | 簽署未知 | 查原簽並等待驗證，不重簽 | 真供應端查詢、回執與實頁可恢復 |
| X7 | 單人失權 | 甲不可讀、乙仍可讀，受眾排除失權者 | 正式權益同步及共同研究／私人建議各自政策 |
| X8 | 退款未知 | 原鍵查詢、轉交、重播僅一次提交與入帳 | 真付款provider及同筆會計／原獎金調整 |
| X9 | 受限AML | 一般角色與跨租戶受阻 | 實頁搜尋／匯出／附件遮罩與專責交接 |
| X10 | 規則變更保留歷史 | 舊案v1及各版分母保留 | 主管下鑽到完整成熟名單，缺樣本提示及回跳 |

## 6. 13 KPI的可計算性驗收

以下為最新UAT報告的**T合成情境**輸出，並非本次重新執行，也不是正式公司營收。新C鏈與T資料集分開，不能用其中一者的成功或缺值取代另一者。[E04]、[E10]

| 指標 | T狀態／筆數 | 下一個可驗結果 |
|---|---|---|
| eligible_match_rate | complete / 1 | 分母、有效Profile、候選與規則版本可下鑽 |
| recommendation_acceptance_rate | segmented / 3 | 不同方案／來源分母分開，不擅自混成單一率 |
| signal_processing_time | unavailable / 2 | 補同決策的完整收件、簽驗與發布時點 |
| research_basis_completeness | unavailable / 0 | T的正式研究綁Inbox並核對精確版次；保留缺依據案例 |
| valid_delivery_rate | partial / 1 | 已受理不算已送達；真回執增加成功分子且重播不重算 |
| same_source_upgrade_rate | unavailable / 0 | 同來源S03/S04成熟群組含未聯絡／拒絕／未轉換 |
| rule_conversion_rate | unavailable / 1 | 規則版本、成熟分母、轉換事件及排除理由可對帳 |
| renewal_rate | unavailable / 0 | 以應到期服務形成母體，正常自動續約和未指派不漏算 |
| automatic_reconciliation_rate | complete / 1 | 原結算批號與應對筆數、已匹配筆數一致 |
| refund_completion_time | complete / 1 | 請求／核准／送出／實際成功時點分開 |
| unknown_resolution_time | complete / 1 | 查詢不是成功；依原件已確認結果結束等待 |
| service_cost_per_customer | unavailable / 3 | 工時費率及有效成本清冊齊備；缺值不補零 |
| audit_evidence_time | complete / 1 | 同一計畫、範圍及封包版本的起訖可追 |

驗收需同時包含有資料可計算與合理不可計算兩類。晚到事件不得污染較早as_of；重播不得重複計入；僅摘要角色不得下鑽受限來源。固定費提案接受、實際增額認列和貢獻若新增為指標，先完成G02的正式定義，不假裝已包含在現有13項內。

## 7. 正式依賴的逐項證據

| 依賴 | 需要的完成證據 | 不可用什麼替代 |
|---|---|---|
| LegendFlow註冊與身分 | 固定介面版次、註冊完整性、同意與附件來源、同步回執 | 後台代填或自行補客戶原件 |
| LegendFlow研究及建議 | 共用報告可讀、私人建議限本人、精確版次連結、通知及回執 | 只有內部published、合成accepted或頁面預覽 |
| Pantheon | 法人／Pool／Agent／Portfolio與事件版次、來源時點及資料內容對照 | 用合成Agent版本1當正式權威 |
| 電子簽署 | 核定方法、身分／資格／意圖／內容版本／時間／核驗證據 | 只有姓名欄、callback或簽圖 |
| 金流與銀行 | 原付款與退款查詢、核對回執、清算差異與冪等恢復 | 核准退款即宣稱已出款 |
| AML | 供應商資料、版本、專責流程與核定策略 | 假名單通過即正式clearance |
| 身分與正式儲存 | 個人帳號、資格／撤權、持久audit與outbox、重啟與必要併發 | 測試身分、memory repository、僅migration通過 |
| Agora/Servant | 若本期採用才驗正式協作介面；未採用記N/A | 把個人LLM下載編修硬改成必需內嵌AI |

不得為完成本平台驗收而修改外部repository、執行正式支付或外送給真客戶；是否啟用正式環境依既有明確授權與公司核定，不由本計畫自動授權。[E18]

## 8. 結案與重驗原則

- 按缺項ID逐項連證據，不以PR合併、測試總數、首頁截圖或畫面數量結案。
- 本次CI已證同內容樹，應保留這份證據。後續只為實際變更、具體風險或既定門檻補必要重驗；不為數字好看反覆跑無關測試。
- 最新操作驗收須綁實際候選／merge SHA，明列同tree重用證據及尚待環境，不混用候選自述和直接CI紀錄。
- UAT登錄、實機報告、正式外部readiness及公司政策各自有狀態。未執行或未核定的項目保持原狀。
- 當五條流程的輸入、員工工作、結果、效益及例外恢復均可追，才由相應責任人確認各層級完成。main推進與正式發布依人員決定。[E25]、[E31]


## 證據連結

[E01]: https://github.com/ajoe734/longhao-advisory-ops-platform/tree/b3ece949dc0351a977280453e26014789ffbc051 "盤點版本"
[E02]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/project/ux-v4-tasks.json "工程任務清單"
[E03]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/project/ux-v4-execution.md "工程驗收要求"
[E04]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/qa/ux4-uat.md "最新 UAT 矩陣與歷史修補"
[E05]: https://github.com/ajoe734/longhao-advisory-ops-platform/pull/90 "PR 90"
[E06]: https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49113931248 "最新成功 CI"
[E07]: https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49113931248/job/151079785944 "測試與建置 job"
[E08]: https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49113931248/job/151079786277 "PostgreSQL job"
[E09]: https://github.com/ajoe734/longhao-advisory-ops-platform/pull/70#issuecomment-7671045432 "KPI 合併後合成驗收"
[E10]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/analytics/README.md "分析來源、分母及成本限制"
[E11]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/legendflow_delivery/service.py "會員報告閱讀判定"
[E12]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/api/operation-catalog.json "API 操作清單"
[E13]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/subscriptions/service.py "固定方案與訂閱"
[E14]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/crm/source_policy.py "CRM 來源條件與固定方案"
[E15]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/contracts_entitlements/service.py "契約終止與權益"
[E16]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/finance_control/service.py "財會、認列與退款"
[E17]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/docs/18-decision-register.md "公司決策與待核定參數"
[E18]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/AGENTS.md "正式整合邊界"
[E19]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/qa/test-catalog.json "驗收案例登錄"
[E20]: https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/48959342957 "稽核局部真瀏覽器紀錄"
[E21]: https://github.com/ajoe734/longhao-advisory-ops-platform/pull/89 "OPS 時區與桌面待驗"
[E22]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/publication/service.py "正式發布與版次核對"
[E23]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/research/service.py "研究工作台與專屬授權"
[E24]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/tests/e2e/ux4_uat/test_bound_receipts.py "同租戶三鏈 E2E"
[E25]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/docs/ops/branch-strategy.md "分支與合併規則"
[E26]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/docs/19-document-control.md "文件及需求變更控制"
[E27]: https://github.com/ajoe734/longhao-advisory-ops-platform/pull/87#issuecomment-7672526595 "UAT 87 合併後合成驗收"
[E28]: https://github.com/ajoe734/longhao-advisory-ops-platform/pull/86#issuecomment-7669307814 "交付 86 合併後驗收"
[E29]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/docs/15-deployment-runbooks.md "部署與維運要求"
[E30]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/docs/14-nfr-observability.md "非功能與服務目標"
[E31]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/docs/20-release-handoff.md "整體交付門檻"
[E32]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/commissions/service.py "獎金的財會與轉換輸入"
[E33]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/service_cases/UX4-SERVICE.md "服務履約及客服實作說明"
[E34]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/.github/workflows/ci.yml "目前 CI 定義"
[E35]: https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b3ece949dc0351a977280453e26014789ffbc051/apps/api/src/modules/crm/ux_sources.py "CRM 實際來源指派與商機建立"
