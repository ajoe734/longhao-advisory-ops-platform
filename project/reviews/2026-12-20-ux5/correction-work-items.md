# 具體修正工作與原任務接回表

基準`8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`。共21項本輪finding；ID只用於定位，不新增Supervisor卡。每項都有原task/W、正式程式、修改內容與正常/例外/退回/恢復驗收；完整原117 W仍以workpacket為準。

P0指應優先消除的方向或正確性缺陷，P1仍屬完整交付必要範圍；不是降低優先項目驗收。JSON的scope是協調提案，不能覆蓋現場active worker的write_scopes。

| Finding | 優先／目前狀態 | 接回原工作 | 詳細文件 |
|---|---|---|---|
| BUS-20-01 | P0 / CONFIRMED_OPEN | UX5-OPPORTUNITY-W02、UX5-SERVICE-W01、UX5-KPI-W02、UX5-KPI-W06 | [S06 仍被建立為續約商機；需改接契約履約](business-direction.md) |
| BUS-20-02 | P0 / PARTIAL_CONFIRMED_OPEN | UX5-DELIVERY-W01、UX5-DELIVERY-W03、UX5-DELIVERY-W04、UX5-RESEARCH-W05 | [已移除原 delivery 門檻，但共同研究閱讀仍受模型/服務碼限制](business-direction.md) |
| BUS-20-03 | P0 / CONFIRMED_OPEN_DIAGNOSTIC_EXISTS | UX5-RESEARCH-W03、UX5-RESEARCH-W04、UX5-RESEARCH-W05、UX5-PEOPLE-W01 | [SignScreen 真實資格投影與已閱版本綁定仍未修復](business-direction.md) |
| BUS-20-04 | P0 / CONFIRMED_OPEN | UX5-RESEARCH-W01、UX5-RESEARCH-W02、UX5-DECISION-W03 | [原研究不改直接採用仍缺首版正常操作入口](business-direction.md) |
| BUS-20-05 | P0 / MERGED_COMPONENTS_NOT_WIRED | UX5-PRICING-W04、UX5-PRICING-W05、UX5-SUBSCRIPTION-W04、UX5-SUBSCRIPTION-W05 | [固定報價已具領域、命令與 HTTP；正式組裝與 UC04 消費未接通](business-direction.md) |
| BUS-20-06 | P1 / PARTIAL_LOCAL_COMPONENT | UX5-PRICING-W01、UX5-PRICING-W02、UX5-PRICING-W03、UX5-OPPORTUNITY-W01、UX5-KPI-W02、UX5-KPI-W03、UX5-KPI-W04 | [內部價值評估已有計算元件；權威資料、S13 操作與實現成效鏈仍待完成](business-direction.md) |
| G20-01 | P1 / MERGED_PARTIAL | UX5-PROFILE-W01、UX5-PROFILE-W02、UX5-PROFILE-W03、UX5-PROFILE-W04 | [M01 收件清單已進正常 router，尚未形成可操作的工作清單](governance-finance-review.md) |
| G20-02 | P1 / MERGED_PARTIAL | UX5-AML-W03、UX5-AML-W04、UX5-AML-W05、UX5-OPS-W02、UX5-OPS-W05 | [M04 已有 PostgreSQL 持久化與原提交恢復，正式 DDL 與部署組裝仍有接續工作](governance-finance-review.md) |
| G20-03 | P1 / MERGED_PARTIAL | UX5-AML-W01、UX5-AML-W02、UX5-AML-W04、UX5-AML-W05 | [S17.3 已有原生 API／申報生命週期，正式外部申報仍維持核定門檻](governance-finance-review.md) |
| G20-04 | P0 / MERGED_PARTIAL | UX5-OPS-W01、UX5-OPS-W02、UX5-OPS-W04、UX5-OPS-W05 | [OPS 治理入口已合併，中央事件與非合成組裝仍阻塞可用閉環](governance-finance-review.md) |
| G20-05 | P1 / IMPLEMENTATION_GAP | UX5-LEDGER-W03、UX5-LEDGER-W05、UX5-KPI-W03、UX5-KPI-W04、UX5-SERVICE-W05 | [正式支出／應付與成本來源仍缺，服務成本證據及 KPI 顯示已有局部進展](governance-finance-review.md) |
| G20-06 | P1 / MERGED_PARTIAL | UX5-REFUND-W02、UX5-REFUND-W03、UX5-REFUND-W04、UX5-REFUND-W05、UX5-BONUS-W01、UX5-BONUS-W04、UX5-LEDGER-W04、UX5-OPS-W02 | [退款與獎金沖回有業務實作，剩正式持久化及同鏈金額驗收](governance-finance-review.md) |
| G20-07 | P0 / CONFIRMED_UNFIXED | UX5-REFUND-W01、UX5-REFUND-W03、UX5-OPS-W02 | [退款送核回應遺失後仍可換鍵重建申請，PR186 只有診斷](governance-finance-review.md) |
| G20-08 | P0 / CONFIRMED_UNFIXED | UX5-LEDGER-W01、UX5-LEDGER-W04、UX5-LEDGER-W05、UX5-BONUS-W01、UX5-KPI-W04 | [收入認列仍跨幣累加後取第一筆幣別，PR191 只有診斷](governance-finance-review.md) |
| G20-09 | P1 / CONFIRMED_UNFIXED | UX5-BONUS-W01、UX5-BONUS-W02、UX5-BONUS-W03、UX5-BONUS-W05 | [獎金政策 A/B 仍無共同基礎，遲到回應仍可覆寫新結果](governance-finance-review.md) |
| LOCAL20-01 | P1 / CONFIRMED_OPEN_STATIC_WITH_EXISTING_DIAGNOSTIC | UX5-SUBSCRIPTION-W01、UX5-SUBSCRIPTION-W03、UX5-FOUNDATION-W02 | [申辦初次載入失敗仍沒有可操作的重查入口](correction-work-items.md) |
| EVID20-01 | P1 / PARTIAL_VERIFIED | UX5-UAT-PREP-W01、UX5-UAT-PREP-W02、UX5-UAT-PREP-W03、UX5-UAT-PREP-W04、UX5-UAT-W01、UX5-UAT-W03 | [已有14個局部screen probe及候選綁定CI；不得再描述只有S00.1。無normal/exception/journey registered probe，receipt報告刻意維持coverage PARTIAL/acceptance NOT_RUN。](ci-evidence.md) |
| EVID20-02 | P1 / ACCEPTANCE_NOT_PROVEN | UX5-UAT-W01、UX5-UAT-W02、UX5-UAT-W04、UX5-UAT-W05 | [PR317/321同候選CI可證；不能當作整合dev SHA全流程驗收，PR318另有synthetic merge checkout。](ci-evidence.md) |
| EVID20-03 | P1 / CATALOG_IS_DEFINITION | UX5-UAT-W01、UX5-UAT-W03 | [qa/test-catalog.json實際224條均NOT_RUN，210module+14end_to_end；top-level module_case_count=186是過期數字。](ci-evidence.md) |
| EVID20-04 | P1 / NOT_OBSERVED | UX5-UAT-PREP-W05、UX5-UAT-W03、UX5-UAT-W05 | [本輪沒有下載artifact逐張目視截圖、沒有Windows Edge/外部provider/真營運驗收；原始log與格式校驗不替代這些證據。](ci-evidence.md) |
| EVID20-05 | P1 / RUNTIME_NOT_OBSERVED | UX5-UAT-W01、UX5-UAT-W04、UX5-UAT-W05 | [現場ai-status/active release未觀察，不能說未派工；GitHub review submission空也不證明沒有ReviewBus review。](ci-evidence.md) |

## 具體修改與完成條件

### BUS-20-01｜S06 仍被建立為續約商機；需改接契約履約

**接回：** UX5-OPPORTUNITY、UX5-SERVICE、UX5-KPI。**共享協調：** API/Event、M13 ownership、QA。

**修改位置：** `apps/api/src/modules/crm/`、`apps/api/src/modules/service_cases/`、`apps/admin/src/features/crm/`、`apps/admin/src/features/service/`、`qa/test_ux_v4_crm.py`。

**要改什麼：**

1. S06 從契約確有年度回顧義務與到期事件建立唯一 service obligation；以契約、義務與週期去重。不得因銷售 offer 不可用或無業務可分派而漏掉原契約履約。
2. 沿既有 M13 服務工作與同客戶上下文顯示到期、責任人、未回覆、改期、完成與實際成本；不另建第二份客服紀錄。
3. 有新的客戶需求或合格人工續約事件才另外建 S05/S07 等機會並連原服務案。年度回顧完成不自動造成續約、成交、佣金。
4. 修正原 QA 的錯誤預期；歷史 S06 產物須有可查的分類/回填方案，保留原始來源與財務事實，不靜默刪除既有交易。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 有效契約年度義務到期 → 唯一服務案 → 完成履約；商機、轉換、佣金計數均不因履約本身增加。 |
| 例外 | 無年度義務不產生工作；義務日期矛盾顯示待釐清；無銷售名單仍保留應履約工作。 |
| 退回 | 客戶未約成/改期回原服務案，保留初始到期日；契約資料由權威來源修正，不由業務代填。 |
| 恢復 | 同事件重送/重啟只恢復同義務，原案不重建；另有新需求只建立一個關聯商機。 |

**效益／品質：** 分開年度履約率與人工續約成熟有效指派轉換率，避免銷售分母污染及佣金誤算。

**證據：** [apps/api/src/modules/crm/source_policy.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/crm/source_policy.py#L15)；[apps/api/src/modules/crm/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/crm/http.py#L145)；[apps/api/src/modules/crm/ux_sources.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/crm/ux_sources.py#L148)；[apps/api/src/modules/crm/ux_sources.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/crm/ux_sources.py#L536)；[qa/test_ux_v4_crm.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/qa/test_ux_v4_crm.py#L354)。

### BUS-20-02｜已移除原 delivery 門檻，但共同研究閱讀仍受模型/服務碼限制

**接回：** UX5-DELIVERY、UX5-RESEARCH。**共享協調：** API/Event、M07/M08/M09 readership policy。

**修改位置：** `apps/api/src/modules/legendflow_delivery/`、`apps/api/src/modules/publication/`、`apps/api/src/modules/report_signature/`。

**要改什麼：**

1. 建立共同正式研究的閱讀資格與私人建議的交付資格兩個明確政策面；共同研究以有效會員資格、授權、發布有效性及分類判斷，不以是否訂閱原模型或是否收到原訊號判斷。
2. 沿用原正式 report/version URL 與簽署/發布證據；私人配置、持倉、會員補充內容保持個別授權。共享正文與私人附件必須明確分類，不能一律放寬全部文件。
3. Pantheon 決策支持報告如可供全會員閱讀，應明確產生適合共用的正式閱讀範圍；私人補充報告不必一律複製一份共同版，只有確有共同用途才另行製作覆核。
4. 同時協調 M07 內容範圍、M08 發布資格、M09 閱讀 API 及 LegendFlow adapter 契約；本庫不開發會員網站。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 不同服務級別且未訂原模型的兩個有效會員，均可讀同一共同正式研究；個別建議只給各自合資格受眾。 |
| 例外 | 失效/撤回報告與不合資格會員不能讀；缺少共同閱讀授權仍為待處理，不能默認公開。 |
| 退回 | 報告內容包含私人資料時退回分類或製作適合共用版本；不得用移除本人隔離來解決閱讀問題。 |
| 恢復 | 原 URL 查回確切歷史版本、顯示更正/撤回提示；修復閱讀後按原交付查詢，未知結果不重送全部受眾。 |

**效益／品質：** 每一投資建議有可查的確切正式研究支持；共同研究降低合規取證成本，訂閱差異仍是客製建議配置。

**證據：** [apps/api/src/modules/legendflow_delivery/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/legendflow_delivery/plugin.py#L125)；[apps/api/src/modules/legendflow_delivery/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/legendflow_delivery/plugin.py#L180)；[apps/api/src/modules/legendflow_delivery/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/legendflow_delivery/service.py#L271)。

### BUS-20-03｜SignScreen 真實資格投影與已閱版本綁定仍未修復

**接回：** UX5-RESEARCH、UX5-PEOPLE。**共享協調：** shared screens/UI、API qualification projection、M07/People。

**修改位置：** `apps/admin/src/screens/research.tsx`、`apps/admin/src/features/report_signature/`、`apps/api/src/modules/report_signature/`、`apps/api/src/modules/people/`。

**要改什麼：**

1. 由伺服器即時權威結果顯示資格、期限、服務範圍與不可簽原因；手輸或有值的憑證識別碼不能自行決定 qualified。
2. 首次預覽固定本人所閱 report/advice/channel/audience 與必要覆核版本；送出使用此確認快照，發現變更先呈現差異、重讀及本人重新確認。
3. 在原 SignScreen 接通版本衝突、重新載入、取消及確認模式，不能只更新錯誤文字或把最新資料默默代換。
4. 保留後端當下重驗資格與版本；簽署方法/證據強度的正式核定仍依 BIZ-SIG-01，不把帳號勾選自行宣稱已具所有法定效力。
5. 未知結果查原請求；簽驗成功自動發布及確認可讀，失敗進原件修復，不加人工發布站。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 權威資格有效、本人閱覽的內容與送出一致時，按一次確認形成唯一請求，簽驗成功自動發布。 |
| 例外 | 資格未知/失效/權限不符顯示真實原因；預覽後內容、受眾或覆核改版時不能送出未閱新版本。 |
| 退回 | 版本變化進差異與重新確認；取消不產生新簽署請求，退修回原研究版本鏈。 |
| 恢復 | 未知按原請求查證並讀回收據；重新載入/換登入/撤權均依當下權限處理；保留原 DEV-2/DEV-3 合法恢復回歸。 |

**效益／品質：** 確認的是具資格本人看過的確切內容；診斷合併、CI 綠燈及資格 API 存在均不能獨立充當端到端完成。

**證據：** [apps/admin/src/screens/research.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/screens/research.tsx#L312)；[tests/diagnostics/ux5-sign-screen-preview.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-sign-screen-preview.md#L1)；[apps/api/src/modules/report_signature/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/report_signature/service.py#L514)。

### BUS-20-04｜原研究不改直接採用仍缺首版正常操作入口

**接回：** UX5-RESEARCH、UX5-DECISION。**共享協調：** API/Event、M05/M07 source ownership。

**修改位置：** `apps/admin/src/features/research/`、`apps/api/src/modules/research/`、`apps/api/src/modules/report_signature/`。

**要改什麼：**

1. 在同一研究工作台增加「採用此來源版本」正常動作，使用權威來源全文/附件/時點與授權形成可覆核首版；分析師仍需確認建議、風險、受眾與來源有效性。
2. 若必要資料不足，明示缺什麼並退回來源或補研究；不得為達成免修改而杜撰正文、標的或來源。
3. 沿原 M07 report/version 命令與既有來源鏈，不另造草稿資料庫；與上傳修訂共用版本比較、退修及簽署路徑。
4. 採用原稿、可選下載自行 LLM 編修再上傳兩條入口並列，後者不是首版前置條件。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 僅有 Pantheon 候選/全文、尚無 M07 版本時，分析師不下載不修改即可採用並進必要覆核與簽署。 |
| 例外 | 來源變更、過期、撤銷、授權不足、必要內容缺漏顯示明確阻擋。 |
| 退回 | 不採用有終態；需修改可下載固定版本後自用工具處理並上傳，保留來源與差異。 |
| 恢復 | 採用結果未知先查原命令；重送不產生第二份首版；來源新版回到差異/確認，不改既有已簽歷史。 |

**效益／品質：** 降低「為了合規而產報告」的人工成本，仍保留分析師實質覆核責任。

**證據：** [apps/admin/src/features/research/ResearchWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/research/ResearchWorkbench.tsx#L75)；[apps/api/src/modules/research/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/research/http.py#L173)；[apps/api/src/modules/research/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/research/service.py#L437)。

### BUS-20-05｜固定報價已具領域、命令與 HTTP；正式組裝與 UC04 消費未接通

**接回：** UX5-PRICING、UX5-SUBSCRIPTION。**共享協調：** M02 aggregate、API/Event/RBAC、Data、Platform、UI。

**修改位置：** `apps/api/src/modules/pricing/`、`apps/api/src/modules/subscriptions/`、`apps/api/src/modules/contracts_entitlements/`、`apps/admin/src/features/subscriptions/`。

**要改什麼：**

1. 在原 M02 範圍完成 trusted composition 與 canonical API/事件/角色契約；不得為 pricing 新增第十五模組。正式 repository/權威 ports 與 schema promotion 由既有 steward 協調。
2. 串起 S13.3 客戶條件預覽及同版接受證據 → UC04 建立/承接申辦；消耗時重驗 quote version、客戶、文件、當下核准/期限與原契約關係。
3. 接受報價僅是申辦證據，客戶簽署、必要審查、公司承接、契約生效、付款、權益依既有條件個別成立。
4. 相同接受證據重送只接回原申辦；拒絕/到期/撤回/矛盾回執維持原有效契約及既有權益，不提前停用。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 正式 create_app 路由及 S13.3 操作完成固定條件核准、客戶接受、UC04 同版申辦連結；核對 accepted_quote/effective_contract/earned_revenue 三階段分開。 |
| 例外 | 過期/撤回/錯版/錯對象/矛盾回執不能成為有效申辦證據；缺權威資料顯示待接通/待查而非假成功。 |
| 退回 | 核決退回後保留原報價歷史，修訂形成新條件版並重新核決；原拒絕不被覆寫。 |
| 恢復 | 接受回執未知查原件；服務重啟後取回唯一原申辦及 quote 版本；不重複建約或收款。 |

**效益／品質：** 把已有 isolated component 推進可操作交易鏈；實際費用按固定服務條件而非客戶獲利比例。

**證據：** [apps/api/src/modules/pricing/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/http.py#L94)；[apps/api/src/modules/pricing/commands.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/commands.py#L29)；[apps/api/src/modules/pricing/commands.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/commands.py#L222)；[apps/api/src/modules/pricing/quotes.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/quotes.py#L175)；[apps/api/src/longhao_platform/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/longhao_platform/http.py#L162)；[apps/api/src/modules/subscriptions/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/subscriptions/http.py#L19)；[tests/modules/pricing/ux5-quote-http.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/pricing/ux5-quote-http.md#L8)。

### BUS-20-06｜內部價值評估已有計算元件；權威資料、S13 操作與實現成效鏈仍待完成

**接回：** UX5-PRICING、UX5-OPPORTUNITY、UX5-KPI。**共享協調：** M02/M14 data ports、UI、policy versions。

**修改位置：** `apps/api/src/modules/pricing/`、`apps/admin/src/features/subscriptions/`、`apps/api/src/modules/analytics/`、`apps/api/src/modules/crm/`。

**要改什麼：**

1. 補 S13.1 方案條件/版本/容量與核定、S13.2 合格觸發/內部情境/來源完整度、S13.3 同版報價的實際操作入口，重用既有 pricing 模組而非重寫規則。
2. 正式資料提供來源、時點、用途與可信度；客戶自述、模型/pool 績效不能冒充已驗證客戶收益。缺成本/未核定留存假設分開呈現，不宣稱已實現貢獻。
3. 無新增服務需要時結束本次升級並維持原服務；僅另有合格下期報價/續約事件才能形成固定費評估。內部評估不進客戶預覽，實際費用與服務條件仍需明示並同意。
4. KPI 分開內部預期值與財會確認實現值；個人業務採同來源/規則/方案的成熟有效已指派 cohort，未接/拒絕/失敗留在分母；未指派及排除另屬規則品質。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 合格事件與有效來源進評估 → 核定固定條件 → 客戶決定 → 原申辦 → 已認列未稅收入/可歸屬成本 → 成熟 cohort 追蹤。 |
| 例外 | 僅有收益/支付潛力而無合格事件不派案；來源用途不足不可讀入；缺成本顯示不可計算。 |
| 退回 | 條件/容量/價格未核定留 draft/TBD；客戶拒絕維持原服務；返修保留來源與情境版。 |
| 恢復 | 來源更版重讀同案並顯示差異，歷史 cohort 仍按原規則/方案版本；退款/沖回讀財會原事實不重複扣。 |

**效益／品質：** 衡量業務是否帶來經確認的固定費收入與淨貢獻，兼看退費/留存/服務品質，避免把熱度、文件數或客戶模型收益當營收。

**證據：** [apps/api/src/modules/pricing/assessment.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/assessment.py#L33)；[apps/api/src/modules/pricing/assessment.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/assessment.py#L116)；[apps/api/src/modules/pricing/quotes.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/pricing/quotes.py#L290)。

### G20-01｜M01 收件清單已進正常 router，尚未形成可操作的工作清單

**接回：** UX5-PROFILE。**共享協調：** FOUNDATION／共享steward協調（不另指派母卡）、 API/RBAC/generator、work_items source、shared onboarding screen。

**修改位置：** `apps/api/src/modules/customer_identity_application/`、`apps/admin/src/features/customer_identity_application/`、`apps/admin/src/screens/onboarding.tsx`、`apps/api/src/longhao_platform/work_items.py`。

**要改什麼：**

1. 由 API/RBAC steward 晉升既有 registration-queue-http-contract，更新產生器、OpenAPI、operation catalog、strict response schema、RBAC 及正反 fixture；沿用六角色與條件欄位，不把角色條件抹平。
2. 沿既有 work-item source extension 接收件佇列；清單選取帶 customer_id、registration id、version 進同一 Customer360，進詳情重讀並核對歸屬及版次，取代日常工作必須手輸 UUID 的入口。
3. UI 遇 409 registration_list_changed 丟棄舊頁／游標後重讀；403 換權限清資料、503 保持待查；變更版本使舊待送核對結論失效，草稿可參照但不可默默套新版。
4. 人工核對綁固定 profile 版；更正要求／通知查原筆並回網站補正，不代客上傳，不重做會員註冊前台。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 合成網站註冊完成事件 → 待核對清單 → 點選進同一客戶原件及逐題答案 → 核對固定版本 → 下游 UC03/04 讀取正式結果；正常入口不要求貼 UUID。 |
| 例外 | 缺原件 503、錯身分 403、清單換版 409 都清除過期選取；不得用空清單或舊件冒充目前資料。 |
| 退回 | 列具體錯誤回網站更正；客戶提交新版本後與原件並排比較，不覆寫原始答案。 |
| 恢復 | 退出後重進可取原更正要求、原通知回執及新資料；通知 unknown 只查原筆不再送，重播事件不重複派核對。 |

**效益／品質：** 有效待核對事件漏接數、由清單至完成核對工時、錯版核對及重複更正率；不是後台建檔數。

**證據：** [apps/api/src/modules/customer_identity_application/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/customer_identity_application/http.py#L15-L17)；[apps/api/src/modules/customer_identity_application/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/customer_identity_application/http.py#L100-L111)；[apps/admin/src/features/customer_identity_application/api.ts](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/customer_identity_application/api.ts#L243-L250)；[apps/admin/src/screens/onboarding.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/screens/onboarding.tsx#L34-L98)；[apps/api/src/longhao_platform/work_items.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/longhao_platform/work_items.py#L325-L332)；[database/proposals/ux-v5/profile/registration-queue-http-contract.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/database/proposals/ux-v5/profile/registration-queue-http-contract.md)；[tests/modules/customer_identity_application/ux5-registration-queue-router-client.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/customer_identity_application/ux5-registration-queue-router-client.md#L46-L51)。

### G20-02｜M04 已有 PostgreSQL 持久化與原提交恢復，正式 DDL 與部署組裝仍有接續工作

**接回：** UX5-AML、UX5-OPS。**共享協調：** FOUNDATION／共享steward協調（不另指派母卡）、 Data migration、Platform bootstrap、Build dependency。

**修改位置：** `apps/api/src/modules/aml_cft/`、`workers/tasks/aml_cft/`、`database/proposals/M04/`、`database/proposals/ux-v5/aml/`。

**要改什麼：**

1. Data steward 把 M04/001、002 與 filing-lifecycle.sql 審核晉升編號 migration；沿既有表與受限角色，不讓 worker 另造測試專用正式 schema。逐項處理原文件列出的 screening 欄位、application 歷史關聯、clearance expired CHECK、automation_runs、跨事件稽核鏈與歷史無原件情況。
2. Platform/Build steward 提供受信 API/worker 組裝點及 psycopg 正式依賴；先注入有效 archive/screening/evidence/applications/original_payments，再 discover M04。沿用現有 plugin，不再新增旁路。
3. 正式保存、身分職權、受限物件供應端與歷史回填要有可重跑演練；DB rollback 後的未引用物件由對帳處理，不虛造歷史內容。
4. 新 repository 的同租戶序列化及清單載入量需容量驗收；不能以十項持久化測試通過推定整體吞吐量。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 在晉升後正式 schema 的隔離測試環境由標準宿主掛載，核決特定版本→原提交意圖→原回執→受限結案，逐筆原件可讀且可追。 |
| 例外 | 缺 DB/角色/原件/必要 ports 即不可用；不得自動換 memory 或把 missing 說成查無命中。 |
| 退回 | 申報退補形成新版本、原申報及核准鏈保留；歷史缺原件標缺口且禁止冒充已復原。 |
| 恢復 | 跨 API/worker 程序退出後以原意圖查回，提交與回執不得重複；故障交易的業務、稽核、outbox、收據一致回滾，重新讀取仍隔離。 |

**效益／品質：** 申報可追原件完整率、待查時間、跨程序恢復後重複提交數、失敗回滾一致率；不以申報件數多寡考核。

**證據：** [apps/api/src/modules/aml_cft/postgres_repository.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/postgres_repository.py#L52-L131)；[apps/api/src/modules/aml_cft/repository.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/repository.py#L98-L107)；[apps/api/src/modules/aml_cft/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/plugin.py#L56-L106)；[apps/api/src/longhao_platform/app.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/longhao_platform/app.py#L89-L114)；[workers/tasks/aml_cft/__init__.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/workers/tasks/aml_cft/__init__.py#L27-L34)；[tests/modules/aml_cft/ux5-persistence-recovery.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/aml_cft/ux5-persistence-recovery.md)；[database/proposals/ux-v5/aml/filing-lifecycle.sql](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/database/proposals/ux-v5/aml/filing-lifecycle.sql)。

### G20-03｜S17.3 已有原生 API／申報生命週期，正式外部申報仍維持核定門檻

**接回：** UX5-AML。**共享協調：** FOUNDATION／共享steward協調（不另指派母卡）、 API/Event/RBAC、approved provider readiness。

**修改位置：** `apps/api/src/modules/aml_cft/`、`apps/admin/src/features/aml_cft/`、`database/proposals/ux-v5/aml/`。

**要改什麼：**

1. 依現有 filing API 提案由 steward 同步中央契約、RBAC、產生型別與相容 fixture，保留受限詳情和中性對外摘要分界。
2. 對真 provider／人工申報受控回存做明確 readiness 清單；核定方式及正式申報通路未定時保持關閉，先完成本庫可交付的 adapter 與測試。
3. UC17-D 解除限制確認 downstream 已生效；「專責已核決」和「客戶權益已更新」分開顯示，不因技術恢復自動全部解除。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 正常檢核自動留存；只有命中、補查或需核決才進專責工作台；核准精確申報版本與受控回執可追。 |
| 例外 | 無回應為 unknown；一般業務、客服、搜尋、匯出只見必要中性服務狀態。 |
| 退回 | 補證與補正分開，每次指定缺漏並保持適用期限來源；新版本重新核准。 |
| 恢復 | 查原申報與原解除事件，重送原核決後核對指定範圍生效；不可解除其他契約限制。 |

**效益／品質：** 人工例外占比及原因、到期核查完成率、中性狀態同步時間；不得用少申報或少命中當績效。

**證據：** [apps/api/src/modules/aml_cft/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/http.py#L168-L177)；[apps/api/src/modules/aml_cft/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/service.py#L114-L142)；[apps/api/src/modules/aml_cft/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/service.py#L481-L580)；[database/proposals/ux-v5/aml/filing-http-contract.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/database/proposals/ux-v5/aml/filing-http-contract.md)；[tests/modules/aml_cft/ux5-filing-native-entry.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/aml_cft/ux5-filing-native-entry.md)。

### G20-04｜OPS 治理入口已合併，中央事件與非合成組裝仍阻塞可用閉環

**接回：** UX5-OPS。**共享協調：** FOUNDATION／共享steward協調（不另指派母卡）、 API/Event/RBAC、Platform/Data。

**修改位置：** `apps/api/src/modules/recovery/`、`apps/admin/src/features/recovery/`。

**要改什麼：**

1. Integration steward 晉升既有十條治理 API、RBAC 與 operations.security_incident_changed、operations.privacy_request_changed、operations.vendor_governance_changed 三事件，保留 action/status/aggregate 的原契約及兼容性。
2. 以官方 catalog 經正常平台入口完成正向命令，逐筆核對 aggregate、audit、receipt、outbox；不得以測試 proposal registry 或直接呼叫 handler 宣告正式接通。
3. 補本庫非合成 runtime 的正式 ports/持久化組裝，逐案職權、原件、核准與原回執由可信來源提供；UI 維持同一工作台。沒有來源保持拒絕，不能為了 demo 預設允許。
4. 保留已合併的同 runtime 重建與 router 實作；追加跨程序及登入恢復，不重做13路由。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 正式 catalog＋隔離可信 fixture，從實際 UI 依次受理、調查、核准、處置及查原回執；資安、個資、供應商三鏈均有正向且無重複副作用。 |
| 例外 | 缺來源或職權回拒絕且清敏感資料；未核定通知、保全或退出證明不可標完成；官方 catalog 不再因缺這三事件而失敗。 |
| 退回 | 主管退回缺證項，承辦在原案新版本補齊再送，不覆寫前版核准。 |
| 恢復 | 換登入、應用程序重啟後找回原 command/receipt；unknown 只查原筆；逾時或撤權不追加通知／處置；不同客戶及服務範圍不受影響。 |

**效益／品質：** 需要處置案件到結案時間、原回執完整率、重複通知/重複處置數、錯誤範圍影響數。

**證據：** [apps/api/src/longhao_platform/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/longhao_platform/http.py#L173-L184)；[apps/api/src/modules/recovery/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/recovery/http.py#L55-L66)；[apps/api/src/modules/recovery/composition.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/recovery/composition.py#L23-L32)；[apps/api/src/modules/recovery/composition.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/recovery/composition.py#L73-L119)；[tests/modules/recovery/test_ux5_governance_composition.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/recovery/test_ux5_governance_composition.py#L180-L187)；[tests/modules/recovery/ux5-governance-composition.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/recovery/ux5-governance-composition.md)。

### G20-05｜正式支出／應付與成本來源仍缺，服務成本證據及 KPI 顯示已有局部進展

**接回：** UX5-LEDGER、UX5-SERVICE、UX5-KPI。**共享協調：** M14 cost authority、API/Event/Data、M13/KPI consumer。

**修改位置：** `apps/api/src/modules/finance_control/`、`apps/admin/src/features/finance/`、`apps/api/src/modules/service_cases/`、`apps/api/src/modules/analytics/`。

**要改什麼：**

1. 接回原 UX5-LEDGER W03：在既有財會工作台補支出/應付原件、期間、幣別、稅、費用類別、成本動因及分攤版本；供應商/AI/資料/人工/履約等由正式來源接入，未知保留未知。
2. 由契約/data steward 定義同一來源識別、版次、金額、有效期與最小披露的成本 read port；M13 履約和 KPI 讀財會確認同一來源，不能各自手填成本或複製帳。
3. 正式 repository/UoW、成本認列/沖銷、來源回查、月結完整性由本庫實作，外部帳單/provider 連接另標未連；不能全部歸類外部等待。
4. 保留 existing cost evidence/parsing/conservation；同一來源跨服務分攤總和守恆、稅與未稅口徑一致、來源未完整時貢獻不可計算。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 核定支出/應付原件→期間成本→分攤→服務案件與三鏈 KPI 同來源下鑽，摘要與明細在同 as_of/version 守恆。 |
| 例外 | 缺成本、來源晚到、部分授權明細或不同口徑顯示各自狀態，不補0、不把合法授權子集誤判帳錯。 |
| 退回 | 退回帳單/分攤依據並保留前版；已關帳更正走核准追調，不回改歷史結算。 |
| 恢復 | 同事件重播、分攤重跑或來源重送不重複費用；跨頁/重登/重啟後同期間總額及已核定版本一致。 |

**效益／品質：** 財會確認未稅認列收入減可歸屬費用/佣金的淨貢獻；成本可追溯率、缺件數、關帳阻塞及錯誤分攤重工。

**證據：** [apps/api/src/modules/finance_control/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/plugin.py#L65-L91)；[apps/api/src/modules/service_cases/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/service_cases/plugin.py#L82-L112)；[apps/api/src/modules/service_cases/costs.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/service_cases/costs.py#L218)；[apps/api/src/modules/analytics/module_facts.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/analytics/module_facts.py#L490-L511)；[apps/api/src/modules/analytics/module_facts.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/analytics/module_facts.py#L592-L613)；[api/operation-catalog.json](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/api/operation-catalog.json)；[project/ux-v5-workpackets/UX5-LEDGER.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/project/ux-v5-workpackets/UX5-LEDGER.md#L45-L49)。

### G20-06｜退款與獎金沖回有業務實作，剩正式持久化及同鏈金額驗收

**接回：** UX5-REFUND、UX5-BONUS、UX5-LEDGER、UX5-OPS。**共享協調：** Data、M14/M12 event consumers。

**修改位置：** `apps/api/src/modules/finance_control/`、`apps/api/src/modules/commissions/`、`apps/api/src/modules/recovery/`。

**要改什麼：**

1. 沿原 M14/M12 repository ports 補正式持久化與核定 provider 回執投影；原退款命令、provider key、核准版本、分攤 snapshot 與原獎金 entry 全鏈可查。
2. 把 UC16退款、UC15認列/獎金及UC21恢復用同一已合併版本串驗：實際成功才調帳/追調；unknown 不標付清、不新建第二退款，確認失敗走核准的原意圖恢復。
3. 財會確認 E 取已賺取未稅收入，既有收入已含的退款沖銷不可再扣一次；佣金追回是另一目的的負調整，重播同事件仍只一次。
4. 退款原因區分重複扣款退還與終止指定服務；終止生效與現金完成分開，另一契約保持正常。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 已生效契約、分期履約認列及獎金→部分退款→原認列/預收/稅分拆→原受領人追調；每個金額及來源識別一致。 |
| 例外 | unknown 僅讀原退款/回執，未獲權威結果不得新鍵重送或付清；未核定政策只能試算。 |
| 退回 | 歸屬爭議回原歸因、政策或金額缺漏退原責任人；補正版本仍連原款與原批次。 |
| 恢復 | 在兩段持久化邊界重啟，原回執查回及重複 webhook/inbox 不多退款、不重扣 E、不重沖獎；另一契約權益不變。 |

**效益／品質：** 未解 unknown 金額及天數、重複退款/沖回筆數、原款至財會分錄/獎金調整可追溯率。

**證據：** [apps/api/src/modules/finance_control/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/service.py#L1267-L1374)；[apps/api/src/modules/finance_control/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/service.py#L1392-L1490)；[apps/api/src/modules/finance_control/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/plugin.py#L65-L74)；[apps/api/src/modules/commissions/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/commissions/service.py#L427-L475)；[apps/api/src/modules/commissions/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/commissions/service.py#L479-L573)；[apps/api/src/modules/commissions/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/commissions/plugin.py#L65-L89)。

### G20-07｜退款送核回應遺失後仍可換鍵重建申請，PR186 只有診斷

**接回：** UX5-REFUND、UX5-OPS。**共享協調：** FOUNDATION／共享steward協調（不另指派母卡）、 M14 receipt API、UI recovery。

**修改位置：** `apps/admin/src/features/finance/RefundDraft.tsx`、`apps/api/src/modules/finance_control/`、`apps/api/src/modules/recovery/`。

**要改什麼：**

1. 把原送核意圖獨立於可編輯試算結果保存，綁操作身分、租戶、原付款、原鍵、精確本文與版次；開始送出即進 pending/unknown，未知結果時不能重新試算後當新案送出。
2. 由 M14 與契約 steward 補受權原意圖查詢，返回可核對原本文/金額/歸屬的原申請識別與狀態；不可依同額、時間或清單排序猜原案。
3. 重算、改欄位、回到付款及整頁重掛都先找回待決意圖；已受理開原案，僅權威確認可重試才按原鍵原文恢復。跟核准後的退款 provider 恢復分開。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 原退款試算→送交獨立覆核→同一申請詳情，只有一個待覆核案；尚未核准無出款/分錄。 |
| 例外 | 送核回應遺失顯示待查並保留原意圖；變更表單或重算不允許另建案，不把 unknown 當明確失敗。 |
| 退回 | 正式退回後以原案流程補正並重核，原版理由及金額仍可追；不是用新案覆蓋前案。 |
| 恢復 | 原樣重算、編輯重算、整頁重掛三種正常使用者恢復均查回同一申請；換帳不見前帳資料；原鍵原文可重播，改文同鍵拒絕，不增加出款。 |

**效益／品質：** 送核結果不明待查時間、同意圖重複待核案數；出款數另列，不能混稱重複退款已發生。

**證據：** [apps/admin/src/features/finance/RefundDraft.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/finance/RefundDraft.tsx#L21-L81)；[apps/admin/src/features/finance/RefundDraft.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/finance/RefundDraft.tsx#L91-L136)；[apps/api/src/modules/finance_control/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/service.py#L1157-L1191)；[apps/api/src/modules/recovery/sources.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/recovery/sources.py)；[tests/modules/refund/ux5-refund-intent-reproduction.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/refund/ux5-refund-intent-reproduction.md)。

### G20-08｜收入認列仍跨幣累加後取第一筆幣別，PR191 只有診斷

**接回：** UX5-LEDGER、UX5-BONUS、UX5-KPI。**共享協調：** M14 accounting currency、QA。

**修改位置：** `apps/api/src/modules/finance_control/service.py`、`tests/modules/finance_control/`、`tests/diagnostics/ux5-ledger-mixed-currency.py`。

**要改什麼：**

1. 沿原 W04 在建立認列批次前驗入選排程幣別；現有單幣契約下異幣集合應原子拒絕，包含 dry-run，回可理解的幣別問題。不得擅自換匯或取首筆幣別。
2. 保留同幣多筆、零值、退款保留額、同鍵重試、覆核及過帳正常路徑；拒絕不建立批次、金額、冪等成功結果或 outbox，只留規定拒絕稽核。
3. 若未來業務要跨幣，另經明確報表/換匯政策及契約設計；本修正不引入未核定匯率。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | TWD 多筆與 USD 多筆各能獨立認列，金額、幣別、排程及未稅基礎一致。 |
| 例外 | 混幣不論輸入順序或 dry-run 都在建批次前拒絕，除拒絕稽核外無業務寫入。 |
| 退回 | 操作者依幣別拆開選案後再試算/送核，原被拒紀錄可追，不造一個看似成功的空批次。 |
| 恢復 | 同鍵/同文恢復與批次覆核重讀保持同一幣別和入選集合；晚到資料或退款保留額異動須重新比較，不能混入舊批次。 |

**效益／品質：** 混幣錯誤認列批次為零、來源排程與金額可追溯率；不以批次數代表財會產能。

**證據：** [apps/api/src/modules/finance_control/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/service.py#L772-L858)；[tests/diagnostics/ux5-ledger-mixed-currency.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-ledger-mixed-currency.md)；[tests/diagnostics/ux5-ledger-mixed-currency.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-ledger-mixed-currency.py)。

### G20-09｜獎金政策 A/B 仍無共同基礎，遲到回應仍可覆寫新結果

**接回：** UX5-BONUS。**共享協調：** FOUNDATION／共享steward協調（不另指派母卡）、 API snapshot contract、UI、M14/M10 basis。

**修改位置：** `apps/admin/src/features/commissions/PreviewPanel.tsx`、`apps/api/src/modules/commissions/`、`tests/modules/commissions/`。

**要改什麼：**

1. 新增既定 S15.5 正式比較動作，一次固定兩個政策版與共同收入集合/金額、期間/截止、年期、連續性、實際促成及歸因證據；由契約 steward 支援同基礎憑證，而非前端同時呼叫兩次單政策 API 就算完成。
2. 在既有 CommissionWorkbench/PreviewPanel 顯示並排分拆與差額；只有兩側皆完成且共同基礎核對成功才可比較，未知與失敗各自可辨。
3. UI 以請求識別和當前身分/篩選隔離遲到成功及錯誤；不讓舊回應覆寫新一輪政策欄與金額。
4. 所有試算保持 live_payable=false；政策核定與實際批次核定仍各自完成，報表中的率只採核定值或明確假設。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 由正式工作台選 A/B 版本一次比較；收入、促成人及年期共同基礎一致，拆分總和與差額可解釋。 |
| 例外 | 收入或歸因來源改版/缺漏、單側失敗時不顯示完整可比較結論；沒有收入不算有效政策比較。 |
| 退回 | 政策缺參數退制度權責人，新版重跑同案例，舊比較保留，不替公司自行填率。 |
| 恢復 | A/B 回應雙向亂序、舊成功/舊錯誤晚到、重試及換身分後只接受當次結果；共同基礎失效重新建立，正式應付/付款增量始終為零。 |

**效益／品質：** 同基礎可解釋的政策比較比例、資料漂移阻擋數、政策改版成本差異；不把試算次數當效益。

**證據：** [apps/admin/src/features/commissions/PreviewPanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/commissions/PreviewPanel.tsx#L16-L52)；[apps/api/src/modules/commissions/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/commissions/service.py#L244-L266)；[tests/diagnostics/ux5-bonus-policy-basis.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-bonus-policy-basis.md)；[tests/diagnostics/ux5-bonus-policy-basis.mjs](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-bonus-policy-basis.mjs)；[tests/diagnostics/ux5-bonus-policy-basis.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-bonus-policy-basis.py)。

### LOCAL20-01｜申辦初次載入失敗仍沒有可操作的重查入口

**接回：** UX5-SUBSCRIPTION、UX5-FOUNDATION。**共享協調：** shared UI state。

**修改位置：** `apps/admin/src/features/subscriptions/ProgressPanel.tsx`、`tests/diagnostics/ux5-subscription-load-recovery.mjs`。

**要改什麼：**

1. 讓初載/失敗/重查/成功共用查詢生命週期；初次失敗在原申辦內提供明確唯讀重查。
2. 沒有可信進度時不顯示可用交易命令或猜待簽/未付款；已有成功資料則依原設計保留最後成功時間與過期提示。
3. 保留請求失效、切案/切身分及404分流；恢復不新建application、payment或customer-signature，也不在本庫開發新會員前台。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 正式內部申辦入口第一次成功與重查成功都顯示同案條件及來源版。 |
| 例外 | 第一次503/權威不可得仍有可操作重查；403或換身分清除前一人的資料。 |
| 退回 | 失敗時能回清單/原案；前一申辦晚回不蓋新案，重查不保留未經核實的交易按鈕。 |
| 恢復 | 同一申辦從503恢復為200，只新增GET；POST、契約、付款與權益副作用均不增加。 |

**效益／品質：** 降低單次資料失聯造成的案件卡住與人工重開；核對重查成功率和誤重建數。

**證據：** [apps/admin/src/features/subscriptions/ProgressPanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/subscriptions/ProgressPanel.tsx#L21)；[apps/admin/src/features/subscriptions/ProgressPanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/subscriptions/ProgressPanel.tsx#L60)；[tests/diagnostics/ux5-subscription-load-recovery.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-subscription-load-recovery.md#L1)。

### EVID20-01｜已有14個局部screen probe及候選綁定CI；不得再描述只有S00.1。無normal/exception/journey registered probe，receipt報告刻意維持coverage PARTIAL/acceptance NOT_RUN。

**接回：** UX5-UAT-PREP、UX5-UAT。**共享協調：** QA/Build、existing Supervisor/ReviewBus。

**修改位置：** `tests/e2e/ux5_uat/`、`qa/`、`project/ux-v5-evidence/`。

**要改什麼：**

1. 各領域將具體操作及權威副作用斷言接回原89流程199例外；PREP擴充receipt validator並維持未執行/失敗/缺證分類，不以檔名或PASS數換算完成。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 相應原case在固定整合SHA有真實正式入口及權威結果證據；只回填實際覆蓋範圍。 |
| 例外 | FAIL/BLOCKED/NOT_RUN/skip及缺證據保持真實，不由局部綠燈自動變PASS。 |
| 退回 | 審查退回缺證項附原候選/原case，修正或補驗後再交同版審查。 |
| 恢復 | 新候選重驗受影響範圍並保留歷史收據；現場接回不覆寫active owner/reviewer或candidate。 |

**效益／品質：** 降低重複開發及假完成判斷；每個未完事項有原卡、來源與可核對的完成條件。

**證據：** [tests/e2e/ux5_uat/receipt.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/e2e/ux5_uat/receipt.py)。

### EVID20-02｜PR317/321同候選CI可證；不能當作整合dev SHA全流程驗收，PR318另有synthetic merge checkout。

**接回：** UX5-UAT。**共享協調：** QA/Build、existing Supervisor/ReviewBus。

**修改位置：** `tests/e2e/ux5_uat/`、`qa/`、`project/ux-v5-evidence/`。

**要改什麼：**

1. 保留candidate/review/CI實際checkout/merge/operational acceptance六個引用；在固定整合SHA跑7條跨域鏈與DB/恢復/金額驗證，不以局部DEV完成關父卡。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 相應原case在固定整合SHA有真實正式入口及權威結果證據；只回填實際覆蓋範圍。 |
| 例外 | FAIL/BLOCKED/NOT_RUN/skip及缺證據保持真實，不由局部綠燈自動變PASS。 |
| 退回 | 審查退回缺證項附原候選/原case，修正或補驗後再交同版審查。 |
| 恢復 | 新候選重驗受影響範圍並保留歷史收據；現場接回不覆寫active owner/reviewer或candidate。 |

**效益／品質：** 降低重複開發及假完成判斷；每個未完事項有原卡、來源與可核對的完成條件。

**證據：** [CI及派工查核](ci-evidence.md)。

### EVID20-03｜qa/test-catalog.json實際224條均NOT_RUN，210module+14end_to_end；top-level module_case_count=186是過期數字。

**接回：** UX5-UAT。**共享協調：** QA/Build、existing Supervisor/ReviewBus。

**修改位置：** `tests/e2e/ux5_uat/`、`qa/`、`project/ux-v5-evidence/`。

**要改什麼：**

1. QA steward由實際tests陣列核對統計欄位；完整acceptance只按相同SHA的逐條證據記錄，不能把現有部分screen/Node通過批次寫成224 PASS。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 相應原case在固定整合SHA有真實正式入口及權威結果證據；只回填實際覆蓋範圍。 |
| 例外 | FAIL/BLOCKED/NOT_RUN/skip及缺證據保持真實，不由局部綠燈自動變PASS。 |
| 退回 | 審查退回缺證項附原候選/原case，修正或補驗後再交同版審查。 |
| 恢復 | 新候選重驗受影響範圍並保留歷史收據；現場接回不覆寫active owner/reviewer或candidate。 |

**效益／品質：** 降低重複開發及假完成判斷；每個未完事項有原卡、來源與可核對的完成條件。

**證據：** [qa/test-catalog.json](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/qa/test-catalog.json)。

### EVID20-04｜本輪沒有下載artifact逐張目視截圖、沒有Windows Edge/外部provider/真營運驗收；原始log與格式校驗不替代這些證據。

**接回：** UX5-UAT-PREP、UX5-UAT。**共享協調：** QA/Build、existing Supervisor/ReviewBus。

**修改位置：** `tests/e2e/ux5_uat/`、`qa/`、`project/ux-v5-evidence/`。

**要改什麼：**

1. 依既有runner入口在允許的環境補同版Windows/三寬/鍵盤與正反流程，外部與政策待核定分開。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 相應原case在固定整合SHA有真實正式入口及權威結果證據；只回填實際覆蓋範圍。 |
| 例外 | FAIL/BLOCKED/NOT_RUN/skip及缺證據保持真實，不由局部綠燈自動變PASS。 |
| 退回 | 審查退回缺證項附原候選/原case，修正或補驗後再交同版審查。 |
| 恢復 | 新候選重驗受影響範圍並保留歷史收據；現場接回不覆寫active owner/reviewer或candidate。 |

**效益／品質：** 降低重複開發及假完成判斷；每個未完事項有原卡、來源與可核對的完成條件。

**證據：** [CI及派工查核](ci-evidence.md)。

### EVID20-05｜現場ai-status/active release未觀察，不能說未派工；GitHub review submission空也不證明沒有ReviewBus review。

**接回：** UX5-UAT。**共享協調：** QA/Build、existing Supervisor/ReviewBus。

**修改位置：** `tests/e2e/ux5_uat/`、`qa/`、`project/ux-v5-evidence/`。

**要改什麼：**

1. Supervisor沿既有runbook讀live+archive，KEEP/ATTACH_PENDING_SPEC/ADD_MISSING/REVIEW_REQUIRED，保留角色/候選/required_acceptance；不建立另一個任務DB，不無條件重播assign。

| 驗收路徑 | 完成時必須看到 |
|---|---|
| 正常 | 相應原case在固定整合SHA有真實正式入口及權威結果證據；只回填實際覆蓋範圍。 |
| 例外 | FAIL/BLOCKED/NOT_RUN/skip及缺證據保持真實，不由局部綠燈自動變PASS。 |
| 退回 | 審查退回缺證項附原候選/原case，修正或補驗後再交同版審查。 |
| 恢復 | 新候選重驗受影響範圍並保留歷史收據；現場接回不覆寫active owner/reviewer或candidate。 |

**效益／品質：** 降低重複開發及假完成判斷；每個未完事項有原卡、來源與可核對的完成條件。

**證據：** [AI_COLLABORATION_GUIDE.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/AI_COLLABORATION_GUIDE.md)。

## 其他原工作不刪除

本輪finding是定點核實的優先差異，不是把未列出的工作視為完成。型錄影響/重大變更、匹配澄清、會員結果、歸屬交接、同案服務、素材實用證據、人員離職撤權、稽核底稿複驗、全模式UI，仍依[24任務盤點](task-status.md)及原packet完整交付。這些領域已有成果，先對目前正式行為與原驗收逐條比對，已有證據者接回，缺者由原owner補，禁止從標題推斷全缺再重寫。

全部修正沿[supervisor-handoff.md](supervisor-handoff.md)交接，再依[e2e-acceptance.md](e2e-acceptance.md)收斂同一整合SHA。
