# 龍好開發現況、缺項與驗收盤點｜2026-12-13

**目前定位：主要模組和跨模組合成流程已有實作與驗證；完整桌面操作、正式資料與外部接線、公司核定及營運交接仍需各自完成。** 本報告不提供缺乏分母的「完成百分比」。

## 文件入口

| 文件 | 用途 |
|---|---|
| 本文件 | 固定版本現況、14模組、21 UC／工程任務、測試證據、最新進展與剩餘邊界 |
| [gap-register.md](gap-register.md) | 15項缺口，逐項列證據、影響、承接角色、依賴、交付物與正常／例外／恢復完成條件 |
| [acceptance-plan.md](acceptance-plan.md) | 逐UC操作、三條服務鏈、業務與財會控制、十個跨流程、KPI與結案證據 |
| [gap-register.json](gap-register.json) | 可追蹤缺項ID、類型、狀態、優先序、關聯UC及來源；不自動派工 |
| [evidence-snapshot.json](evidence-snapshot.json) | 精確SHA、CI、測試數與已觀察限制；不包含密鑰、真實個資或內部原始附件 |

## 1. 盤點基準與方法

| 項目 | 本次固定值 |
|---|---|
| 日期／時區 | 2026-12-13，Asia/Taipei |
| 主查核分支 | dev |
| 主查核 commit | `b3ece949dc0351a977280453e26014789ffbc051` |
| 對應內容樹 | `a194db9d0184f99e17ea664baf14a50fcc1e7fe8` |
| 最後納入的產品PR | #90，台北21:25:34合併 |
| 觀察到的 main | `0931ca7e4a5a62f2fe278617810eb6d373ec976d` |
| 查核方式 | 讀GitHub PR、原始碼、工程及驗收文件、既有CI日誌；本次未執行產品測試、正式環境操作或外部供應商呼叫 |
| 覆蓋 | 14模組、21UC、21項UX4工程任務、三條服務鏈、業務／財會控制、10個跨流程、13KPI，以及正式依賴與核定 |

這是**固定版本的盤點快照**。後續dev前進不會自動更新此文件；若重新盤點，應新增日期或明確修訂版本。PR body保留的早期失敗不能直接當成最新狀態，必須和其後commit、合併紀錄及驗收報告一起讀。現況來源為[E01]–[E05]。

證據強度分為：GitHub狀態確認、原始碼確認、CI日誌確認、作者回報本機結果、尚待驗收、需公司核定。**已合併、CI通過、合成整合、真瀏覽器操作、正式供應商接線與營運核准是不同層次**。[E18]、[E26]、[E31]

本次只交付文件。沒有修改產品程式、改寫UAT結果、核准政策、派工或修改Pantheon／LegendFlow。分析師可下載後用自己的工具修改再上傳；不把內嵌AI協作當成必需功能。網站及會員介面仍屬LegendFlow，投資公司Pool與投顧／客戶資金分開。

## 2. 相對上一輪的真正進展

| 先前狀態 | 現在的證據 | 更新後判斷 |
|---|---|---|
| KPI #70仍在送審 | 台北18:56:38已合併；其merge版已有合成驗收留言。 | 不能再列「KPI未合併」；剩正式成本與分母、實機等項。 |
| 找不到完整UAT工作 | #87及#90已合併，qa/ux4-uat.md有21UC、畫面、跨流程與KPI矩陣。 | UAT已展開並記錄，但文件仍明列全量UAT未核定。 |
| 會員專屬研究鏈被阻斷 | #90從同一M02親帶綁定經決策、補研、覆核、簽署、自動發布到本人受理；撤權有回歸。 | 合成主鏈已補通，改追實機／正式接線及持久化證據。 |
| 一般CI沒有專屬全鏈E2E | tests/e2e/ux4_uat已納入CI，5項通過。 | 不沿用舊CI範圍結論。 |
| 最新整合版917 pytest通過 | 新CI內容樹合計949 pytest執行通過。 | 新舊SHA與計數分開，不把949當獨立需求數。 |

來源：[E04]、[E05]、[E06]、[E07]、[E09]、[E27]。上一輪以`1cf5a796`的917次測試、221筆登錄為歷史；本輪為224筆登錄與949次測試執行。

## 3. 21項工程任務與合併覆蓋

21項任務均可找到相應已合併PR，**包含UAT程式及報告的PR；不表示21項操作驗收全部完成**。以下是依工程manifest和PR交叉整理，不是VM supervisor的即時任務狀態。詳見[E02]、[E03]。

| 任務 | 對應已合併PR | 本次解讀 |
|---|---|---|
| UX4-GAP-SEED | [54](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/54) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-GAP-ADMIN | [56](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/56) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-SHELL | [55](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/55) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-CATALOG | [57](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/57) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-PROFILE | [60](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/60) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-MATCH | [83](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/83)、[85](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/85) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-SUBSCRIPTION | [71](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/71) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-DECISION | [64](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/64) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-RESEARCH | [82](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/82)、[87](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/87)、[90](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/90) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-MEMBER | [73](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/73)、[87](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/87)、[90](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/90) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-DELIVERY | [86](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/86)、[90](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/90) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-CRM | [76](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/76) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-SERVICE | [74](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/74) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-FINANCE | [75](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/75) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-AML | [58](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/58) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-COMPLIANCE | [81](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/81) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-PEOPLE | [78](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/78) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-AUDIT | [62](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/62)、[80](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/80) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-OPS | [77](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/77)、[84](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/84)、[89](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/89) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-KPI | [70](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/70) | 功能已合併；驗證範圍與剩餘項另列 |
| UX4-UAT | [87](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/87)、[90](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/90) | 合成驗收與修補已合併，全量操作／營運門檻仍待 |

## 4. 14模組覆蓋與責任邊界

模組數來自既有架構與CI載入結果，UC是工作流程，兩者不是一對一。新增catalog、matching、analytics、people等能力可與既有模組組裝，不因資料夾數增加就改稱更多已驗收模組。[E02]、[E07]

| 模組 | 工作範圍 | 關聯UC | 已有實作／責任 | 剩餘追蹤 |
|---|---|---|---|---|
| M01 | 客戶身分與申辦 | 01、04、09 | 註冊、同意、外部身分與客戶主檔 | G06 G10 |
| M02 | 契約與服務權益 | 04、09、13、16 | 承接、生效、付款條件、會員綁定與終止 | G02 G10 G13 |
| M03 | KYC 與適合度 | 01、03 | 原始資料、審查、有效評估與匹配依據 | G06 G10 G12 |
| M04 | AML/CFT | 17 | 受限案件與中性 clearance | G06 G10 G12 |
| M05 | Pantheon 決策與型錄 | 02、05、09、10 | 來源法人／Pool／Agent、決策及個別綁定 | G05 G10 |
| M06 | 研究交接與覆核 | 06、10 | 案件、資料、分析師指派與改版 | G06 G11 |
| M07 | 研究正式版與簽署 | 07、10、19 | 版本、資格、意圖、簽驗及撤權 | G06 G10 G12 |
| M08 | 自動發布 | 07、08 | 簽驗觸發、版次、受眾、修正撤回 | G01 G10 G11 |
| M09 | LegendFlow 交付 | 08、10 | 逐人權益、通知、報告連結及回執 | G01 G10 G11 |
| M10 | CRM 與轉換 | 11、12、13 | 來源、商機、成熟分母與轉換證據 | G02 G03 G05 |
| M11 | 維護歸屬與公司名單 | 12、19 | 付費服務聯集、離職移轉與歸屬歷史 | G12 G13 |
| M12 | 獎金與結算 | 12、15、16 | 財會認列、歸因、受領人與沖回 | G12 G13 |
| M13 | 服務履約與客服 | 14 | 觸發、資格交接、研究引用、工時與結果 | G03 G04 G06 |
| M14 | 財會及共用控制 | 15–21 | 帳務、退款、稽核與控制證據 | G04 G06 G11 G12 G13 G14 |

## 5. 21 UC：目前做到哪裡，還要驗什麼

本表以最新UAT矩陣及對應PR為主；沒有把所有列當作本次重新執行的測試。每列的詳細完成條件見[操作驗收計畫](acceptance-plan.md)與[缺項清單](gap-register.md)。[E04]

| UC | 功能／工作目標 | 已有內容 | 仍須完成或確認 | 缺項ID |
|---|---|---|---|---|
| 01 | 網站註冊接收與投資履歷 | 註冊及授權重放、原始答案保留、同步失敗與資料異常分辨。 | 網站資料不足不得完成；後台收到的缺附件先查同步；有內容更正再回網站。 | G06 G07 G10 |
| 02 | 模型型錄與上架 | 來源法人、Pool、Agent、Portfolio 與快照版次；核准及暫停。 | 以同筆快照走完退修、重核、上架與暫停；模型績效不可當會員績效。 | G06 G10 G12 |
| 03 | 屬性與既有組合匹配 | Eligible／Needs Review／Excluded／No Match；資格與上架狀態重查。 | 無適合組合不能強制成交；重大 Profile 變更後保留舊版並重評。 | G05 G06 G12 |
| 04 | 方案申辦與訂閱權益 | 客簽、檢核、承接、收款、契約與同步回執分段；失敗升級保留原服務。 | 同一客戶並行契約、補件、拒絕、撤回、同步未知及恢復都在實頁驗收。 | G06 G10 G12 |
| 05 | 決策收件與研究交接 | 來源驗證、事件去重、時點與持倉差異；M02 專屬綁定可交 M05。 | 正式 Pantheon 來源／Agent 版本與個別用途有效期仍待供應端核對。 | G05 G10 G11 |
| 06 | 研究下載、改版與覆核 | 外部編修後上傳、版本比較、退修與異人覆核；專屬受限入口已補。 | 分析師可採原稿；私人內容不能進共用研究或可自由下載的工作包；驗實際檔案操作。 | G06 G07 G11 |
| 07 | 正式簽署與自動發布 | 決策、報告、訊號、受眾與確切版本綁定；簽驗後自動發布一次。 | 真實簽署證據、授權撤回、舊版失效、未知結果查原筆及前端預覽。 | G06 G09 G10 G12 |
| 08 | 報告與訊號交付 | 一份正式發布、多會員獨立回執、現行權益重查、更正撤回與查原筆。 | 共用閱讀與訊號受眾分離；報告可讀後才送相依訊號；原受影響會員到期後的必要更正另依核定通知政策驗收。 | G01 G06 G10 G11 G12 |
| 09 | 會員專屬投組與授權 | 契約、用途、Profile、權益與綁定核對；採納回報不當作成交。 | 真實 Agent 版次與授權權威來源、撤回後停止新建議及僅本人資料可見。 | G06 G10 G12 |
| 10 | 會員專屬研究與建議 | 同一 M02 綁定經決策、補研、簽署、自動發布到本人受理已通過合成 E2E。 | 保留本人隔離，補實機、真實外送與正式持久化；不得仍列作未實作。 | G06 G09 G10 G11 |
| 11 | 工作來源、商機及分派 | S01–S07、條件版本、同意及排除、公平分派與去重。 | 逐來源驗真實觸發和結案；年度回顧與正常自動續約不得無條件變業務案。 | G03 G05 G06 G07 |
| 12 | 同來源考核、歸屬與轉換 | 成熟名單分母、規則歷史、核准轉換；來源／維護人／促成人／受領人分開。 | 同來源同期間比較；未聯絡、拒絕、未轉換和退款均須有可追的結果。 | G05 G06 G13 |
| 13 | 固定方案與顧問費提案 | 目前為固定目錄方案、固定條件與禁止任意改價；分析已有收入成本結構。 | 最新要求的內部價值評估、核准固定費提案、下一期接受與效果考核需另對齊。 | G02 G04 G07 G12 |
| 14 | 顧問履約、客服與客訴 | 專業履約與行政客服雙佇列；資格轉介、申訴獨立覆核、引用研究與實際工時。 | 每個來源有履約義務／客戶請求／異常依據；工時連核定費率才可計成本。 | G03 G04 G06 |
| 15 | 應收、收款、認列與對帳 | 應收、付款、手續費、預收與認列分開，對帳差異可下鑽。 | 正式帳源與憑證／會計政策、終止截止、跨期調整和關帳控制。 | G04 G10 G12 G13 |
| 16 | 終止、退款與獎金調整 | 契約終止先記錄並撤權，另建退費評估；退款未知查原筆，回調不重複出款或調整。 | 在同一財務案例驗終止先於退費爭議處理、部分退款及原獎金調整。 | G06 G10 G13 |
| 17 | AML 受限例外 | 正常檢核留痕；命中與第三人付款等進受限處理，一般角色只看中性狀態。 | 供應商與正式風險／EDD政策、實頁遮罩、移交與補件；正常檢核不新增人工站。 | G06 G10 G12 |
| 18 | 素材及制度版本 | 素材用途、版本、退修、使用證據及制度核准閘門。 | COMPLIANCE-01／02／03 真瀏覽器流程與制度核定證據。 | G06 G12 |
| 19 | 人員資格、衝突與權限 | 資格有效期、衝突迴避、改派與異人覆核；離職撤權及歷史留存。 | 正式身分供應、到離職時效、代理到期、交接不阻擋立即撤權。 | G06 G10 G14 |
| 20 | 稽核、缺失與獨立複查 | 計畫、抽樣、底稿、證據封包、缺失與獨立複查；較早版有3案 Chrome 證據。 | 最新候選的角色交接、不可變證據及改善結案；不能沿用舊版3案為全系統驗收。 | G06 G08 G09 |
| 21 | 角色工作台、系統恢復與經營分析 | 角色待辦、原筆異常查詢、焦點返回、台北時區、13 KPI與來源下鑽。 | 全頁鍵盤與捲動、來源缺值原因、真實成本、正式環境恢復與驗收登錄。 | G04 G05 G06 G08 G09 G11 G14 |

### 5.1 研究、簽署與交付的實際進展

目前已做決策與確切報告版、對客訊號及受眾的連結；具資格的分析師覆核簽署後，核驗事件觸發自動發布。個別建議至少連結支撐報告版次。正式改版重新覆核，未知簽署或交付查原件，避免以重新發起掩蓋未知結果。[E22]、[E23]、[E28]

#90新增的合成E2E從M02同一親帶綁定一路到本人受理，保留其他會員不可見及撤權檢查。這補上舊版UC10阻斷；但是真實外部Agent版次、供應商授權、正式儲存和桌面操作仍各有門檻。[E04]、[E05]、[E24]

**共用研究閱讀仍需對齊。** 現有下載入口依既有交付與權益判定，沒有證明閱讀權已獨立於特定模型訂閱或訊號。需要G01確認：具共用研究資格的會員，即使沒收該模型訊號仍可讀共用報告；會員私人資料與個別分析維持本人範圍。這不等於要在本repo另做會員網站。[E11]、[E12]

### 5.2 業務、固定費與成本效益

CRM已有S01–S07來源規則、排除、版本、成熟群組及轉換歸因。KPI已讀六個上游，升級聚焦S03/S04，續約有到期母體，缺資料維持不可計算。[E10]、[E14]

目前固定目錄方案已做；最新需求的內部價值評估至核准下一期固定顧問費提案，需要G02形成正式需求差異與實作／驗收對照。資料必須具有授權與可信來源，實際費用與服務需清楚告知並接受；不以模型損益當會員實績，不按投資獲利比例收費。此處不公開價格底線、實際客戶資訊或內部評分參數。[E13]、[E26]

S06 annual_review_due目前確實經指派流程建立並保存renewal類型商機。G03需對齊契約回顧先算履約的要求，並驗是否重複派工或影響轉換分母；建立商機不等於已成交或已發佣，不能據此直接宣稱獎金計算有錯。[E14]、[E35]、[E33]

### 5.3 財會、終止及獎金

終止與退款付款成功已有分離：契約終止記生效時間、撤權及事件，需要退費時另建評估；財會接收終止事件並限制之後的收入認列。不得再寫成「退款未完成就不能終止」。[E15]、[E16]

G13追的是同一案例從應收、實收、預收、已賺得收入、終止、退款爭議／出款到原獎金調整的可核對操作證據。收現不是收入；退款若已反映在可計獎收入，不能再重複扣減。重複扣款的退費也不應自動終止仍有效的服務。[E16]、[E32]、[E04]

## 6. 測試證據與不可擴張的解讀

### 6.1 版本關係

| 證據位置 | SHA／tree |
|---|---|
| PR90 candidate / run API head | `b5d24b18200f1dfd52b1c4ea837ffd910f933fe0` |
| CI日誌實際checkout | `6c896d86d476de2fd908fc39dce019ed2818aeff`，GitHub PR測試合併 |
| 本次dev merge | `b3ece949dc0351a977280453e26014789ffbc051` |
| 三者相同的內容樹 | `a194db9d0184f99e17ea664baf14a50fcc1e7fe8` |

本次直接讀CI日誌並核對Git metadata，確認**dev與成功CI的內容樹一致**。run 49113931248是pull_request事件，不能寫成直接以dev merge SHA啟動的合併後run。查核時直接查b3ece949的Actions為0筆；相同tree的成功證據仍有效，G09要求補足版本及操作驗收登錄，不宣稱「完全沒測」。[E06]、[E07]

### 6.2 實際CI結果

| 項目 | 通過數／結果 | 證據界線 |
|---|---:|---|
| Mock pytest | 8 | 替身契約，不是真供應商 |
| UX4 UAT E2E pytest | 5 | 合成世界跨模組，已進一般CI |
| QA pytest | 235 | 各API與組裝／業務回歸 |
| 模組pytest | 701 | 14組命令加總 |
| pytest執行合計 | **949** | 不是949項獨立商業需求，也不是全部桌面UC |
| 模組載入 | 14/14 | 不能只靠載入成功宣布全部功能可營運 |
| 管理介面建置 | 成功 | 不代表每個表單實際可操作 |
| 契約檢查 | 240 operations / 406 schemas / 64 events | 447正例、475反例；只證所列契約 |
| PostgreSQL 16.16 | 4份migration與seed成功 | 真DB執行，不僅SQL語法 |
| DB業務／RLS角色斷言 | 52+12 = **64** | 未涵蓋全部應用併發與UX4正式repository |
| persisted outbox schema/hash | 通過 | 不能代替全部事件災復演練 |

以上是本次直接讀[E07]、[E08]所得。PR作者本機額外測試另依其報告記錄，不能再和949無條件加總以湊更大數字。Starlette棄用及約691kB前端chunk警告屬維護觀察，並無證據據此判定業務流程失敗。

### 6.3 實機與驗收登錄

- 稽核舊版有3案真Chrome成功，target為`1199ea2f…`，不是本次dev全部21UC。[E20]
- 最新矩陣明列桌面、Edge、鍵盤、焦點、捲動、表單、角色交接及法遵三案待驗。[E04]、[E21]
- test-catalog實際224筆（210模組、14E2E），仍全NOT_RUN，header仍186+14。這是**登錄尚未和執行證據對帳**，不能推論全部功能沒測。[E19]
- 本次未進VM supervisor或正式環境，不把GitHub未呈現的狀態當不存在；亦不把文件或fixture核准當公司核定。

## 7. KPI目前可算與缺資料的區別

完整13項及可觀察結果見[驗收計畫](acceptance-plan.md)。同世界T資料集目前為 **5 complete、1 segmented、1 partial、6 unavailable**。[E04]、[E10]

| unavailable指標 | 目前資料限制 | 正確後續 |
|---|---|---|
| signal_processing_time | 缺完整決策時間鏈 | G05補同筆收件、研究、簽驗、發布時點 |
| research_basis_completeness | T的研究未綁Inbox；另有特定回歸 | 補同資料集連結；不能因此說新C的專屬鏈未修 |
| same_source_upgrade_rate | 無成熟升級群組 | 加成熟與未成熟、有／無轉換的完整母體 |
| rule_conversion_rate | 缺成熟分母 | 依來源、版本、觀察期限對帳 |
| renewal_rate | 無到期cohort | 補應續約服務母體含未分派、拒絕與正常自動續約 |
| service_cost_per_customer | 缺核定成本 | G04接正式成本與費率，不能補零 |

valid_delivery_rate為partial：原件已受理、尚待送達，成功分子為0。缺資料的正確結果就是缺資料；另一組固定MOCK的完整值不能補進此結果。現有成本計算已有演算法及合成核算，正式單據、費率和分攤政策仍待接，不宜稱每戶真實貢獻已可使用。

## 8. 缺項如何分工及收斂

完整15項見[缺項清單](gap-register.md)。建議按結果分組，並行進行，而非等所有政策都定案才做任何工作。

| 工作組 | 缺項 | 交付結果 |
|---|---|---|
| 需求與商業流程 | G01、G02、G03、G07 | 共用報告、固定費提案、履約與商機、最新需求追溯明確且可驗 |
| 資料與經營成效 | G04、G05、G13 | 收入／成本／成熟分母／退款獎金可對帳，無資料不造值 |
| 實際操作與證據 | G06、G08、G09 | 同版21UC實頁、角色交接與例外恢復，案例狀態有證據 |
| 正式服務與營運 | G10、G11、G12、G14 | 真供應商、正式儲存、公司策略與維運交接各自完成 |
| 專案治理 | G15 | 入口清楚，舊PR與歷史報告不冒充當前狀態，發布依既有權責 |

## 9. 什麼情況才可結案

1. 需求差異有決策，沒有以舊Frame完成取代最新工作流程。
2. 每個UC及必要分支在固定版本完成正常、例外、退回、恢復及角色交接；未適用者有理由。
3. 商業與財務結果能對回合約、研究、回執、成熟名單、認列、成本與獎金，不靠手工假總數。
4. 合成、真瀏覽器、正式儲存與供應商接線的證據分開標示；公司策略未核定時不假裝已核定。
5. 工程驗收與正式營運核准分開。dev到main依既有流程由人員決定，本次文件PR不進行發布。[E25]、[E31]

此報告的完成表示**現況與缺項已形成可審查文件**，不表示文件列出的工程或驗收工作已自動完成。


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
