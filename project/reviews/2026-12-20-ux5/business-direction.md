# 2026-12-20 商業方向與研究／報價接線核讀

固定程式基準：`8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`。本輪只讀碼與既有證據文件，沒有執行產品測試或改產品。

## 必須更新前次說法

- S06 年度回顧、共同研究閱讀權、SignScreen 首次確認與原稿直接採用的實缺仍存在。
- 固定報價已有領域、命令、SQLite 與 HTTP 元件；剩餘是正式組裝、權威資料、操作頁與 UC04 消費，不能仍寫成只有導航。
- PR #280 是紅色診斷的交付，不是簽署畫面修復；後端資格/CAS 仍存在，沒有證據可推論後端已被繞過。
- 本次沒有查核電子簽章法規的新結論；帳號責任紀錄與法定簽章效力的正式核定仍分開。

## BUS-20-01｜S06 仍被建立為續約商機；需改接契約履約

**狀態：** CONFIRMED_OPEN；**優先序：** P0；**原缺口：** UXG-08。

**接回原工作：** UX5-OPPORTUNITY-W02、UX5-SERVICE-W01、UX5-KPI-W02、UX5-KPI-W06。**畫面：** S11.1、S11.2、S14.1、S14.2。

**現有進展：** 已具版本化來源規則、來源收據、分派與 cohort 事實；應保留這些能力。_evaluate 已有聯絡/用途、原服務與既有方案判斷，不能描述成完全沒有規則。

| 固定版本證據 | symbol／區段 | 本輪核實內容 |
|---|---|---|
| [apps/api/src/modules/crm/source_policy.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/crm/source_policy.py#L15) | SOURCE_CONDITIONS；15-22 | S06 = annual_review_due / renewal / service_review。 |
| [apps/api/src/modules/crm/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/crm/http.py#L145) | generate_crm_source；145-160 | 正式 HTTP 呼叫 source_service.generate_source。 |
| [apps/api/src/modules/crm/ux_sources.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/crm/ux_sources.py#L148) | generate_source；148-202 | eligible 決策進 _assign，產生 SourceAssignment 並計 assigned_count。 |
| [apps/api/src/modules/crm/ux_sources.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/crm/ux_sources.py#L536) | _assign；536-548 | 依 SOURCE_CONDITIONS 建 Opportunity，寫入 opportunities 並發 opportunity_changed。 |
| [qa/test_ux_v4_crm.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/qa/test_ux_v4_crm.py#L354) | test_standard_upgrade_renewal_and_annual_review_apply_separate_source_rules；354-381 | 舊測試仍要求 S06 與續約商機去重，不能當成正確業務規格。 |

### 修正內容

1. S06 從契約確有年度回顧義務與到期事件建立唯一 service obligation；以契約、義務與週期去重。不得因銷售 offer 不可用或無業務可分派而漏掉原契約履約。
2. 沿既有 M13 服務工作與同客戶上下文顯示到期、責任人、未回覆、改期、完成與實際成本；不另建第二份客服紀錄。
3. 有新的客戶需求或合格人工續約事件才另外建 S05/S07 等機會並連原服務案。年度回顧完成不自動造成續約、成交、佣金。
4. 修正原 QA 的錯誤預期；歷史 S06 產物須有可查的分類/回填方案，保留原始來源與財務事實，不靜默刪除既有交易。

### 必要操作驗收

| 路徑 | 必須觀察的終態 |
|---|---|
| 正常 | 有效契約年度義務到期 → 唯一服務案 → 完成履約；商機、轉換、佣金計數均不因履約本身增加。 |
| 例外 | 無年度義務不產生工作；義務日期矛盾顯示待釐清；無銷售名單仍保留應履約工作。 |
| 退回 | 客戶未約成/改期回原服務案，保留初始到期日；契約資料由權威來源修正，不由業務代填。 |
| 恢復 | 同事件重送/重啟只恢復同義務，原案不重建；另有新需求只建立一個關聯商機。 |

**要達成的效果：** 分開年度履約率與人工續約成熟有效指派轉換率，避免銷售分母污染及佣金誤算。

## BUS-20-02｜已移除原 delivery 門檻，但共同研究閱讀仍受模型/服務碼限制

**狀態：** PARTIAL_CONFIRMED_OPEN；**優先序：** P0；**原缺口：** UXG-06。

**接回原工作：** UX5-DELIVERY-W01、UX5-DELIVERY-W03、UX5-DELIVERY-W04、UX5-RESEARCH-W05。**畫面：** S08.1、S08.2。

**現有進展：** 原 delivery-row 先決條件已移除；不是完全沒有共同研究入口。但目前資格投影仍不符合「各級合資格會員可讀共同正式研究」的完整要求。

| 固定版本證據 | symbol／區段 | 本輪核實內容 |
|---|---|---|
| [apps/api/src/modules/legendflow_delivery/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/legendflow_delivery/plugin.py#L125) | SyntheticReportEligibility._scope；125-157 | 已辨識 research/model/member 來源與資產分類，私人資產仍受限。 |
| [apps/api/src/modules/legendflow_delivery/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/legendflow_delivery/plugin.py#L180) | SyntheticReportEligibility.resolve；180-227 | 有 decision_scope 時仍要求 resolve_signed_audience 的當前 subscription/member binding，且 entitlement.feature_code 須落在 report.audience_policy.service_codes。 |
| [apps/api/src/modules/legendflow_delivery/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/legendflow_delivery/service.py#L271) | _report_eligibility；271-307 | 消費端仍要求 feature_code in service_codes，不能只改 plugin 單一處。 |

### 修正內容

1. 建立共同正式研究的閱讀資格與私人建議的交付資格兩個明確政策面；共同研究以有效會員資格、授權、發布有效性及分類判斷，不以是否訂閱原模型或是否收到原訊號判斷。
2. 沿用原正式 report/version URL 與簽署/發布證據；私人配置、持倉、會員補充內容保持個別授權。共享正文與私人附件必須明確分類，不能一律放寬全部文件。
3. Pantheon 決策支持報告如可供全會員閱讀，應明確產生適合共用的正式閱讀範圍；私人補充報告不必一律複製一份共同版，只有確有共同用途才另行製作覆核。
4. 同時協調 M07 內容範圍、M08 發布資格、M09 閱讀 API 及 LegendFlow adapter 契約；本庫不開發會員網站。

### 必要操作驗收

| 路徑 | 必須觀察的終態 |
|---|---|
| 正常 | 不同服務級別且未訂原模型的兩個有效會員，均可讀同一共同正式研究；個別建議只給各自合資格受眾。 |
| 例外 | 失效/撤回報告與不合資格會員不能讀；缺少共同閱讀授權仍為待處理，不能默認公開。 |
| 退回 | 報告內容包含私人資料時退回分類或製作適合共用版本；不得用移除本人隔離來解決閱讀問題。 |
| 恢復 | 原 URL 查回確切歷史版本、顯示更正/撤回提示；修復閱讀後按原交付查詢，未知結果不重送全部受眾。 |

**要達成的效果：** 每一投資建議有可查的確切正式研究支持；共同研究降低合規取證成本，訂閱差異仍是客製建議配置。

## BUS-20-03｜SignScreen 真實資格投影與已閱版本綁定仍未修復

**狀態：** CONFIRMED_OPEN_DIAGNOSTIC_EXISTS；**優先序：** P0；**原缺口：** UXG-03, UXG-13。

**接回原工作：** UX5-RESEARCH-W03、UX5-RESEARCH-W04、UX5-RESEARCH-W05、UX5-PEOPLE-W01。**畫面：** S07.1、S07.2。

**現有進展：** 已有後端資格控制、原請求恢復與衝突元件基礎；PR #280 提供可否證診斷，後續瀏覽器 probe 不等於產品修復。

| 固定版本證據 | symbol／區段 | 本輪核實內容 |
|---|---|---|
| [apps/admin/src/screens/research.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/screens/research.tsx#L312) | SignScreen；312-345 | 非空 credentialId 即 qualified；sign() 在首次 POST 前重新 GET 並取最新 ETag、正文、整包與必要覆核。 |
| [tests/diagnostics/ux5-sign-screen-preview.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-sign-screen-preview.md#L1) | PR #280 diagnostic report；1-7 | 文件明載 15 例：9 過、6 敗，退出 1；只交診斷，兩個產品缺陷仍在。此為既有作者紀錄，本輪未重跑。 |
| [apps/api/src/modules/report_signature/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/report_signature/service.py#L514) | request_analyst_signature；514-600 | 後端另有 CAS、版本/覆核及 _signing_denial、_verify_qualification；不是後端資格已被繞過的結論。 |

### 修正內容

1. 由伺服器即時權威結果顯示資格、期限、服務範圍與不可簽原因；手輸或有值的憑證識別碼不能自行決定 qualified。
2. 首次預覽固定本人所閱 report/advice/channel/audience 與必要覆核版本；送出使用此確認快照，發現變更先呈現差異、重讀及本人重新確認。
3. 在原 SignScreen 接通版本衝突、重新載入、取消及確認模式，不能只更新錯誤文字或把最新資料默默代換。
4. 保留後端當下重驗資格與版本；簽署方法/證據強度的正式核定仍依 BIZ-SIG-01，不把帳號勾選自行宣稱已具所有法定效力。
5. 未知結果查原請求；簽驗成功自動發布及確認可讀，失敗進原件修復，不加人工發布站。

### 必要操作驗收

| 路徑 | 必須觀察的終態 |
|---|---|
| 正常 | 權威資格有效、本人閱覽的內容與送出一致時，按一次確認形成唯一請求，簽驗成功自動發布。 |
| 例外 | 資格未知/失效/權限不符顯示真實原因；預覽後內容、受眾或覆核改版時不能送出未閱新版本。 |
| 退回 | 版本變化進差異與重新確認；取消不產生新簽署請求，退修回原研究版本鏈。 |
| 恢復 | 未知按原請求查證並讀回收據；重新載入/換登入/撤權均依當下權限處理；保留原 DEV-2/DEV-3 合法恢復回歸。 |

**要達成的效果：** 確認的是具資格本人看過的確切內容；診斷合併、CI 綠燈及資格 API 存在均不能獨立充當端到端完成。

## BUS-20-04｜原研究不改直接採用仍缺首版正常操作入口

**狀態：** CONFIRMED_OPEN；**優先序：** P0；**原缺口：** UXG-04。

**接回原工作：** UX5-RESEARCH-W01、UX5-RESEARCH-W02、UX5-DECISION-W03。**畫面：** S06.1、S06.2。

**現有進展：** 已具來源預覽、下載後固定基底、上傳比較、覆核與範圍設定；保留外部自行 LLM 修訂的選用方式。

| 固定版本證據 | symbol／區段 | 本輪核實內容 |
|---|---|---|
| [apps/admin/src/features/research/ResearchWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/research/ResearchWorkbench.tsx#L75) | ResearchWorkbench；75-125 | 有原研究預覽/下載、UploadForm；ReviewForm 要求 selected 正式版；沒有 adopt original 動作。 |
| [apps/api/src/modules/research/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/research/http.py#L173) | research workbench routes；173-214 | 首版寫入為 upload_research_version；其他寫入為 review 與 publication-scope。 |
| [apps/api/src/modules/research/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/research/service.py#L437) | upload/_create_version；437-530 | 首版需上傳內容、標題/標的/訊號等資料後建立 report/version；現有底層 create_report_version 不等於已具工作台的原稿採用流程。 |

### 修正內容

1. 在同一研究工作台增加「採用此來源版本」正常動作，使用權威來源全文/附件/時點與授權形成可覆核首版；分析師仍需確認建議、風險、受眾與來源有效性。
2. 若必要資料不足，明示缺什麼並退回來源或補研究；不得為達成免修改而杜撰正文、標的或來源。
3. 沿原 M07 report/version 命令與既有來源鏈，不另造草稿資料庫；與上傳修訂共用版本比較、退修及簽署路徑。
4. 採用原稿、可選下載自行 LLM 編修再上傳兩條入口並列，後者不是首版前置條件。

### 必要操作驗收

| 路徑 | 必須觀察的終態 |
|---|---|
| 正常 | 僅有 Pantheon 候選/全文、尚無 M07 版本時，分析師不下載不修改即可採用並進必要覆核與簽署。 |
| 例外 | 來源變更、過期、撤銷、授權不足、必要內容缺漏顯示明確阻擋。 |
| 退回 | 不採用有終態；需修改可下載固定版本後自用工具處理並上傳，保留來源與差異。 |
| 恢復 | 採用結果未知先查原命令；重送不產生第二份首版；來源新版回到差異/確認，不改既有已簽歷史。 |

**要達成的效果：** 降低「為了合規而產報告」的人工成本，仍保留分析師實質覆核責任。

## BUS-20-05｜固定報價已具領域、命令與 HTTP；正式組裝與 UC04 消費未接通

**狀態：** MERGED_COMPONENTS_NOT_WIRED；**優先序：** P0；**原缺口：** UXG-07。

**接回原工作：** UX5-PRICING-W04、UX5-PRICING-W05、UX5-SUBSCRIPTION-W04、UX5-SUBSCRIPTION-W05。**畫面：** S13.3、S04.1。

**現有進展：** 全 apps/api/src/apps/admin/src 搜尋 create_quote_router、QuoteCommands、accepted_for_application，除 pricing 自身外未見正式呼叫；測試有 include_router。已有版本、核准/退回/撤回、接受/拒絕/未知與矛盾回執、CAS/冪等及 SQLite 交易證據，不能再寫成僅導航標籤。

| 固定版本證據 | symbol／區段 | 本輪核實內容 |
|---|---|---|
| [apps/api/src/modules/pricing/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/http.py#L94) | create_quote_router；94-172 | 已有四種寫入及讀取/預覽/接受證據 HTTP 邊界，標籤 M02。 |
| [apps/api/src/modules/pricing/commands.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/commands.py#L29) | QuoteAuthority；29-52 | 有 scope、fixed_terms、current_policy、verified_review、verified_receipt 等 server-only 權威讀取介面。 |
| [apps/api/src/modules/pricing/commands.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/commands.py#L222) | accepted_for_application；222-230 | 明載 UC04 必須在消耗交易重新檢查；目前只回證據。 |
| [apps/api/src/modules/pricing/quotes.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/quotes.py#L175) | AcceptedQuote；175-181 | 型別明載 never a contract。 |
| [apps/api/src/longhao_platform/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/longhao_platform/http.py#L162) | create_app；162-190 | 正式組裝掛模組、recovery、research、subscriptions；未掛 quote router。 |
| [apps/api/src/modules/subscriptions/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/subscriptions/http.py#L19) | SubscriptionCreate；19-23 | 只收 plan_id/handoff_id/preceding_contract_id，沒有接受報價引用。 |
| [tests/modules/pricing/ux5-quote-http.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/pricing/ux5-quote-http.md#L8) | integration evidence boundary；8-30 | 作者明載兩處 include_router 都只在測試中執行，正式共享掛載、PG、UC04 仍待接線。 |

### 修正內容

1. 在原 M02 範圍完成 trusted composition 與 canonical API/事件/角色契約；不得為 pricing 新增第十五模組。正式 repository/權威 ports 與 schema promotion 由既有 steward 協調。
2. 串起 S13.3 客戶條件預覽及同版接受證據 → UC04 建立/承接申辦；消耗時重驗 quote version、客戶、文件、當下核准/期限與原契約關係。
3. 接受報價僅是申辦證據，客戶簽署、必要審查、公司承接、契約生效、付款、權益依既有條件個別成立。
4. 相同接受證據重送只接回原申辦；拒絕/到期/撤回/矛盾回執維持原有效契約及既有權益，不提前停用。

### 必要操作驗收

| 路徑 | 必須觀察的終態 |
|---|---|
| 正常 | 正式 create_app 路由及 S13.3 操作完成固定條件核准、客戶接受、UC04 同版申辦連結；核對 accepted_quote/effective_contract/earned_revenue 三階段分開。 |
| 例外 | 過期/撤回/錯版/錯對象/矛盾回執不能成為有效申辦證據；缺權威資料顯示待接通/待查而非假成功。 |
| 退回 | 核決退回後保留原報價歷史，修訂形成新條件版並重新核決；原拒絕不被覆寫。 |
| 恢復 | 接受回執未知查原件；服務重啟後取回唯一原申辦及 quote 版本；不重複建約或收款。 |

**要達成的效果：** 把已有 isolated component 推進可操作交易鏈；實際費用按固定服務條件而非客戶獲利比例。

## BUS-20-06｜內部價值評估已有計算元件；權威資料、S13 操作與實現成效鏈仍待完成

**狀態：** PARTIAL_LOCAL_COMPONENT；**優先序：** P1；**原缺口：** UXG-07, UXG-09, UXG-10。

**接回原工作：** UX5-PRICING-W01、UX5-PRICING-W02、UX5-PRICING-W03、UX5-OPPORTUNITY-W01、UX5-KPI-W02、UX5-KPI-W03、UX5-KPI-W04。**畫面：** S13.1、S13.2、S13.3、S21.4。

**現有進展：** 元件已能在缺費用/成本/留存輸入時返回未知，避免把缺值當零；有計算不代表已接上正式財會成本、容量、客戶授權結果或營運 UI。

| 固定版本證據 | symbol／區段 | 本輪核實內容 |
|---|---|---|
| [apps/api/src/modules/pricing/assessment.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/assessment.py#L33) | Cost/Scenario/Evidence/Assessment；33-113 | 已有成本分類、來源用途與缺值處理；mode 固定 internal_simulation，customer_evidence_status 依用途/來源分類。 |
| [apps/api/src/modules/pricing/assessment.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/assessment.py#L116) | _forecast/assess；116-183 | 已有固定費與留存情境的預期貢獻；來源 metadata 不是已接到客戶真實績效資料。 |
| [apps/api/src/modules/pricing/quotes.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/quotes.py#L290) | customer_preview；290-305 | 對客欄位列服務內容、固定價、期間及條件，不包括內部底價/意願推估。 |

### 修正內容

1. 補 S13.1 方案條件/版本/容量與核定、S13.2 合格觸發/內部情境/來源完整度、S13.3 同版報價的實際操作入口，重用既有 pricing 模組而非重寫規則。
2. 正式資料提供來源、時點、用途與可信度；客戶自述、模型/pool 績效不能冒充已驗證客戶收益。缺成本/未核定留存假設分開呈現，不宣稱已實現貢獻。
3. 無新增服務需要時結束本次升級並維持原服務；僅另有合格下期報價/續約事件才能形成固定費評估。內部評估不進客戶預覽，實際費用與服務條件仍需明示並同意。
4. KPI 分開內部預期值與財會確認實現值；個人業務採同來源/規則/方案的成熟有效已指派 cohort，未接/拒絕/失敗留在分母；未指派及排除另屬規則品質。

### 必要操作驗收

| 路徑 | 必須觀察的終態 |
|---|---|
| 正常 | 合格事件與有效來源進評估 → 核定固定條件 → 客戶決定 → 原申辦 → 已認列未稅收入/可歸屬成本 → 成熟 cohort 追蹤。 |
| 例外 | 僅有收益/支付潛力而無合格事件不派案；來源用途不足不可讀入；缺成本顯示不可計算。 |
| 退回 | 條件/容量/價格未核定留 draft/TBD；客戶拒絕維持原服務；返修保留來源與情境版。 |
| 恢復 | 來源更版重讀同案並顯示差異，歷史 cohort 仍按原規則/方案版本；退款/沖回讀財會原事實不重複扣。 |

**要達成的效果：** 衡量業務是否帶來經確認的固定費收入與淨貢獻，兼看退費/留存/服務品質，避免把熱度、文件數或客戶模型收益當營收。

## 交接限制

- 以上 BUS 編號只識別本次發現，不是新增 Supervisor task。接回原 UX5 母卡及已存在 DEV 卡，先讀 live 卡／候選／write_scopes。
- 共享 UI、API、事件、migration 由既有 steward 協調；14 模組平行工作，不能把整個業務鏈全部改成串行等待。
- 上述驗收是待完成條件，不是本輪 PASS。既有診斷數字只引用作者紀錄；候選同 SHA CI、獨審、merge 後驗收各自留證。
- 報告只提本庫 adapter/合約與內部操作，不修改 Pantheon／LegendFlow／Agora，也不在本庫重做會員前台。
