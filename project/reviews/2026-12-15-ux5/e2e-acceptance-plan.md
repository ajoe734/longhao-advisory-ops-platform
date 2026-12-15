# UX v5 CI / E2E 現況與可執行驗收計畫

評估固定產品基準：`3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`。原始設計：PR #123 / `e6860703a5c3fa1743d0031928b95c8d03653df6`。觀察日期：2026-12-15（Asia/Taipei）。本盤點只讀取原始碼、PR 與實際 CI logs；沒有重新執行產品測試、啟動瀏覽器或操作真實客戶。

## 結論

目前已有大量可重用的正式 API / 領域 / DOM 測試，也有歷史真瀏覽器的局部證據；但沒有足以宣告「UX v5 的 89 條子流程、60 個畫面、7 條跨部門流程在同一產品版本全部驗收完成」的證據。保留既有 23 個 UX5 任務與實作，新增一個 UX5-UAT-PREP 準備任務（共24項）；業務缺口仍接回原任務。不要以設計件數、PR 已合併或 CI 綠燈計為 UIUX 完成百分比。

## 1. 實際 CI 證據與正確解讀

| 證據 | 直接確認的結果 | 不可推定的結果 |
|---|---|---|
| PR #125 / run 49429265317 | 8 mock + 40 Python E2E + 270 QA + 701 module = 1,019 次 pytest 頂層案例執行；77 subtests 分列。PG 16.16 的 migration/seed/52 invariant +12 RLS role assertions 通過；admin build 通過 | 不是1,019條不同使用者需求，也不是同一UI完整瀏覽器操作；不是最新dev精確SHA全量驗收 |
| PR #128 / run 49437445768 | 同類案例為8+40+270+704=1,022，新增research三案。候選17236ffc之PR合成merge d58b0ef9 | 不可把元件/JSDOM原生檔案模擬當Windows檔案選擇或真簽章驗收 |
| PR #121 / run 49302175173 | 歸檔候選836e09a的合成merge f392d663：8+40+245+701，證明當時文件與既有產品套件可驗 | 23任務、89流程覆蓋是規劃覆蓋，非實作完成 |
| 2026-12-12 audit browser run 48959342957 | 3個Chrome158.0.8127.88測試通過；tool a045f277、target1199ea2fe4b34999b5f16e5467e0e03d48d0850e | 只限歷史UI32 audit目標；非目前dev、全21UC或Edge通過 |
| 精確3bdc7986的GitHub workflow查詢 | `actions/runs?head_sha=3bdc...` total_count=0 | 不能把其他PR的head或合成merge綠燈改稱此SHA獨立運行成功 |

PR工作流預設checkout PR合成merge。報告須同時列candidate SHA與log中實際checkout SHA，不能只列PR head。上述1,019/1,022是執行計數，subtests不再加一次、重跑不當新增需求。

### 重要變更邊界

固定基準之後PR128已合併為54f75f01921f966ee456ba7eeed309c7aabb5312；另有新的decision分支CI。主報告最終須再查一次遠端，將進展寫為baseline之後的delta，不默默用不同版本拼出完成。

## 2. 可重用的測試與剩餘工作

現有`qa/test_ux_v4_*.py`走正式FastAPI/TestClient與服務邏輯，含角色/租戶/版本/冪等檢查。`tests/e2e/ux4_uat/test_bound_receipts.py::test_three_services_same_world`已把三種服務放入同一合成世界；`test_decision_receipts.py::test_decision_to_individual_receipts`驗模型/專屬逐人回執。這些應依實際assertion重新對到v5，不因檔名v4就判未實作，也不因存在就推定全部v5已通過。

現有`qa/ux4-uat.md`保留歷史報告，頂部是12/14重新整合：159項產品操作仍需同版同輪桌面重驗，231項Present為原型點驗，兩者都不能當89條v5產品流程已驗。該檔舊章節仍有過時失敗，應按最新章節/原始log解讀，不把已修的UC10再列現存失敗。

### 必補的8個驗收缺口

- **E2E-G01 / UX5-UAT**：CI does not run Node UI tests or product-browser journey; only admin build and Python suites. Add reproducible Node and browser jobs for relevant changes, preserved artifacts and actual exit codes; no silent skip as pass. 來源：`.github/workflows/ci.yml`, `apps/admin/package.json`。
- **E2E-G02 / UX5-UAT**：Existing browser workflow tests fixed historical audit SHA and only triggers on its own workflow/testpaths. Create current-candidate and post-merge target-bound UX5 browser evidence; preserve old audit proof as history. 來源：`.github/workflows/ux-v4-audit-browser.yml`。
- **E2E-G03 / UX5-UAT**：No verified same-product-SHA result ledger for 89 subflows and 60 screen modes. Matrix links each original node/exception/screen to test ID and raw evidence, owner, result, block reason, reviewer. 來源：`project/ux-v5-tasks.json`, `docs/ux-v5/coverage.md`, `qa/ux4-uat.md`。
- **E2E-G04 / UX5-FOUNDATION**：test:workbench covers Chrome1280/1440 and limited worklist/statefixture, not WindowsEdge1600/all60modes. Verify all required widths, keyboard focus/error visibility, 11 states where applicable; use true browser flow for affected business actions. 來源：`apps/admin/tests/workbench.e2e.mjs`。
- **E2E-G05 / UX5-UAT**：Windows UAT tool proofs are pinned historical C/M and explicit smoke_only/pending, not transferable fullv5acceptance. New v5 manifest/version binding, independently reviewed fresh receipts; never edit old hashes or label old screenshots new. 來源：`tests/e2e/ux4_uat/windows/README.md`, `tools/ux4-f20-focus/README.md`。
- **E2E-G06 / UX5-KPI**：Historic same-world scenario explicitly lacks mature upgrade/renewalcohorts and full costinputs. Mature same-source cohort and approved synthetic costpolicy fixtures with independent ledger reconciliation; missing realpolicy remainsTBD. 來源：`qa/ux4-uat.md`, `qa/test_ux_v4_uat.py`。
- **E2E-G07 / UX5-OPS**：Some command recovery is only sameAppmemory; PROFILE lacks authoritative notification receipt and MATCH unchangedview cannot prove no commit. Persisted original-command recovery endpoint and browserreload/restart/crossrole tests, respecting currentauthorization. 來源：`apps/admin/src/features/matching/MatchingScreen.tsx`, `apps/admin/src/features/research/ResearchForms.tsx`。
- **E2E-G08 / UX5-UAT**：Mock/inmemory/TestClient and64PGassertions do not prove fullapplication durable DB restart/provider integration. Label persistence/provider mode; run targeted app+durable DB and restart/concurrency scenarios; provider sandbox separately pinned to externalversion. 來源：`.github/workflows/ci.yml`, `qa/ux4-uat.md`。

## 3. UX5-UAT 拆成可實作與可核對的工作

沿用`UX5-UAT`父任務及各功能任務ID，只新增`UX5-UAT-PREP`準備runner、fixtures、CI與coverage schema，不取得任何89條業務子流程的owner。這是23項既有任務之外唯一新增的準備卡。PREP的`depends_on=[]`，可以立即使用已發布契約與合成fixtures開工，不新增等待FOUNDATION的runtime相依。最終UX5-UAT仍嚴格等待原22個相依加PREP的完成證據（含FOUNDATION最終驗收）；不移除任何既有領域相依，不把早期可開發視為已驗收，也不讓PREP阻塞其他領域開工。

| 工作包 | 實作輸出 | 完成條件 |
|---|---|---|
| UX5-UAT-PREP：資料與覆蓋基礎 | 同一run/tenant的合成案例工廠、89流程/60畫面結果清單、原始節點與例外映射、角色表 | 每條流程只有一個既有功能owner；每條例外有精確test ID或具體缺口；不可用空test或設計存在充PASS |
| UX5-UAT-PREP：CI與瀏覽器runner | 自動Node/DOM與Playwright實際UI測試；Windows Edge操作入口；指定產品/工具SHA；artifact保留 | 受影響功能PR會執行；失敗/略過保留真實exit code與原因；新的UX5runner不改歷史工具固定SHA冒充新版 |
| 功能任務內驗收 | 各owner完成自己的UI動作、前後狀態、錯誤、退回、恢復及角色限制 | UI與API原件一致；模組合併不直接關原卡，交同SHAreview與實際merged版本補驗 |
| 7條跨部門鏈 | 下節逐條journey，配正常、反例、回退與恢復，跨角色操作完整同一原件鏈 | browser證據、API讀回、副作用與帳務control totals一致；真provider與fake分列 |
| 版面/鍵盤/權限 | 60mode×1280/1440/1600的有效入口；11狀態適用矩陣；正式角色拒絕 | N/A須有原設計理由；按鍵、焦點、錯誤可見、表格捲動與返回狀態實測，不能CSS數字/截圖代替互動 |
| 交付驗收 | 完整結果ledger、去識別raw artifacts、獨立審圖及政策/供應商缺口清單 | `operational_acceptance_sha`是實際受驗mergeSHA，`ux_v5_acceptance_report`指報告；不因未知/待外部而填PASS |

每條結果明列PASS/FAIL/BLOCKED/NOT_RUN/NOT_APPLICABLE_WITH_REASON，並記錄provider_mode及persistence_mode。對產品範圍的未跑/受阻不得宣稱完成；真provider待接線可另外保留release gate，產品自動化使用明標fake繼續開發。

## 4. 七條端到端流程：操作、反例及驗證

### E2E-01 註冊到可用服務

**責任任務：** UX5-AML, UX5-CATALOG, UX5-LEDGER, UX5-MATCH, UX5-OPS, UX5-PROFILE, UX5-SUBSCRIPTION。

**同輪測資：** 同一 synthetic tenant 的網站完成事件、Profile v1/v2、兩個匹配方案、獨立 application/contract/payment/entitlement；另一有效契約作保護對照。網站僅模擬正式邊界事件，不開發會員前台。

**正常操作：**

1. 從我的工作開網站收件，核對完整來源、時間、版次、問卷與附件；正常完整資料不製造補件。
2. 在 S03.1 查可選、排除及待釐清組合，按有權角色核對適配；無匹配即停止本次承接。
3. 沿 S04.1/S04.2 核對客簽、必要審查、公司承接、契約生效、收款與權益各獨立狀態，跟到同一申辦。
4. 核對有效權益與 LegendFlow 同步回執；財會從同一原收款查對帳，客戶360與原工作回跳一致。

**例外、退回與權限：**

- 網站已完整但後台缺檔：重取原同步事件，不顯示後台代上傳。
- 真內容錯誤：送網站更正要求、客戶回傳新版、人員比較再核對；原審查不能自套。
- 權限不足/跨戶/跨租戶：無資料洩漏且直接API拒絕。
- 無匹配、AML限制、付款未知、同步延遲分別阻擋必要條件；另一有效契約不受損。
- 付款回應未知及重放回調：查原筆，最多一次收款、一次權益啟用。

**恢復：** 原同步/付款/權益回執恢復後沿原申辦繼續；舊版草稿保參考值，412重讀與人員比較，不覆寫新版。

**驗收斷言：**

- 原事件一個Profile、一個申辦鏈；更新有v1/v2來源且無後台偽造客戶資料。
- 本測資的核定方案以確認付款為權益啟用條件，未確認不得開啟；實際契約依其核定條件判斷，不能把付款一律當法定生效要件。公司承接、契約、權益各自保留。
- 失敗升級原契約與其有效權益不變；不得為全客戶一次關閉。

**可重用測試：** `qa/test_ux_v4_profile.py`, `qa/test_ux_v4_matching.py`, `qa/test_ux_v4_subscriptions.py`, `tests/e2e/ux4_uat/test_bound_receipts.py`。

**仍需補齊：** 受控瀏覽器從收件到開通同一鏈；最新原件收據、逐題差異/結案命令等依 PROFILE 契約缺口補齊後測；外部 provider 另列。

### E2E-02 Pantheon 決策到會員研究依據及私密建議

**責任任務：** UX5-CATALOG, UX5-DECISION, UX5-DELIVERY, UX5-KPI, UX5-MATCH, UX5-MEMBER, UX5-OPS, UX5-PEOPLE, UX5-RESEARCH。

**同輪測資：** 模型 agent pool 屬另一投資公司；兩種付費等級會員均有共用研究權益，其中一戶另有專屬綁定；合成分析師、覆核員與簽署人及有效資格；每次決策綁定具體報告版本。

**正常操作：**

1. S05.1 收件驗來源及去重，S05.2 查決策與持倉差異，連到原研究工作。
2. S06.1 全文檢視後可直接採原稿，另分支 S06.2 下載→外部編修檔→上傳→完整新舊版比較；分析師自行決定採用。
3. S07.1 核對精確正文、建議、通路、受眾政策及本人意圖，具資格人員簽署；簽驗成功自動發布。
4. S08.1/2 檢查報告可讀後再逐會員交付；兩級會員各可讀同一共用報告，私密建議只本人可讀。
5. 會員若要全文，以建議上的 exact-report-version 連結讀報；此為 adapter/read-policy 測試，不做會員前台。
6. S10.2 查看實際採納/成交/投資結果之可靠來源或未知；分析師及研究成本指標回溯同一決策鏈。

**例外、退回與權限：**

- 同事件同hash不重複；異hash隔離並由維運／來源責任人核驗原件；只有符合現行handler／RBAC的授權分析師可採用經核驗版本，維運不能代作內容採用決定。
- 過時報告/不足以支持本次建議，退原工作補充，不倒填簽署或交易時點。
- 檔案非UTF8、無實質變化、基底412、上傳成功回應遺失分別處理；未核對不得簽。
- 本人資格到期/迴避/受眾變更/來源授權撤回：凍結舊範圍或重新審核，禁止借用舊簽。
- 簽署未知、報告發布不可讀、交付未知：查原筆不再次簽署或發送。
- 更正與撤回保留舊版/通知歷史；只影響指定版本及受眾；一戶撤權不影響另一戶。

**恢復：** 按原簽署或發布識別查詢，核驗後才補回成功；更正形成新版本且重新簽署。報告恢復可讀後才能恢復符合當下權益的原交付。

**驗收斷言：**

- 只有一次授權簽署、一次自動發布；沒有額外人工發布站。
- 共用研究可讀性不以是否收到某則個別建議或會員價格分級；私密持倉/專屬資料仍隔離。
- 模型pool績效不得入會員實際獲利欄；每則建議必有可查核的有效報告版本。

**可重用測試：** `qa/test_ux_v4_decision.py`, `qa/test_ux_v4_research.py`, `qa/test_ux_v4_member_research.py`, `qa/test_ux_v4_delivery.py`, `qa/test_ux_v4_people.py`, `tests/e2e/ux4_uat/test_decision_receipts.py`, `tests/e2e/ux4_uat/test_bound_receipts.py`。

**仍需補齊：** 完整原生下載選檔、簽署預覽與更正撤回 browser journey；共用研究獨立於個別交付權益的檢查不可用既有雙訂閱測試推定通過；PR128只補UC06B部分。

### E2E-03 商業機會到實現貢獻與獎金

**責任任務：** UX5-ATTRIBUTION, UX5-BONUS, UX5-KPI, UX5-LEDGER, UX5-MEMBER, UX5-OPPORTUNITY, UX5-PRICING, UX5-SERVICE, UX5-SUBSCRIPTION。

**同輪測資：** 版本化升級規則與來源名單，同一成熟cohort含符合、排除、未聯絡、拒絕、成交、失敗、退款；合理資料授權與容量；核定固定方案/下一期價格；合成認列及成本憑證。

**正常操作：**

1. S11.1/2 展示規則、條件、來源及排除原因，產生唯一工作；正常自動續約不製造業務任務。
2. S12.1 依容量與可聯絡條件分派，業務聯絡記錄實際需求、結果與下一步；拒絕照樣保留分母。
3. S13.1/2 用可靠的客戶實績及服務成本做內部評估；S13.3 只以核准固定費、服務、期間及條件向客戶報價。
4. 客戶接受後沿原機會→報價→申辦→生效→收入認列，核對實際促成人與維護歸屬。
5. 財會確認 earned untaxed E 與可歸屬調整，獎金政策版試算、異人覆核及結算；KPI按成熟名單下鑽至原證據。

**例外、退回與權限：**

- 無資料、授權用途不符、價格/容量未核定：只顯示未知/草案，不可假設高獲利或自動漲價。
- 客戶不接受報價：原價續留或不續，原有效契約不能立即改價。
- 重複來源/不同業務搶派/離職：CAS與原歸屬歷史，認領本身不產生成交或獎金。
- 年度回顧僅履約；只有新需求符合規則才另連商機。
- 退款/拒付後追調一次，保持同來源、同成熟期分母，不以刪除失敗戶美化成果。

**恢復：** 未成立申辦恢復原服務；待查付款查原；歸因爭議異人裁定；錯期認列/退款按原金額引用修正且不改原歷史。

**驗收斷言：**

- 升級率分子為合格有效轉換、分母為同來源／規則版的成熟有效指派，未聯絡/拒絕/失敗仍在適用分母。
- 收入是固定契約費，非依客戶獲利抽成；實際費用已明確同意。
- 業務成效同時有實現貢獻、服務成本、退款與品質，無重複歸因/重複獎金。

**可重用測試：** `qa/test_ux_v4_crm.py`, `qa/test_ux_v4_subscriptions.py`, `qa/test_ux_v4_finance.py`, `qa/test_ux_v4_analytics.py`, `qa/test_ux_v4_uat.py`, `tests/modules/commissions/test_uat.py`。

**仍需補齊：** 現存三服務鏈測試沒有完整成熟升級cohort，報表 unavailable 不能算0或通過。需把一套同源fixture貫穿S11→S12→S13→S04→S15→S21.4，核對全部分母與金融調整。

個人業務升級率以同來源／規則版的成熟有效指派為分母，未聯絡、拒絕、失敗及退款仍保留；全候選轉換率另衡量來源／規則成效，未指派容量原因獨立呈現，不直接拿來排名個人業務。

### E2E-04 顧問履約與客服同案處理及成本

**責任任務：** UX5-DELIVERY, UX5-KPI, UX5-LEDGER, UX5-OPPORTUNITY, UX5-REFUND, UX5-RESEARCH, UX5-SERVICE。

**同輪測資：** 契約到期義務/年度回顧與客戶來訊兩來源；同一問題跨通路重放；專業與行政子任務；核定工時計費來源與未核定來源各一。

**正常操作：**

1. 從義務到期或網站來訊建立有明確目的之工作，契約義務在S14.1安排，客戶來訊在S14.2分類並接回原問題。
2. 需要研究解說交具資格顧問；行政/帳務交財會或客服子任務，原案持續可追。
3. 形成新個別建議才走UC06/07；既有研究說明引用有效研究，不增無意義審核。
4. 對客摘要走核對與交付；內部筆記不外送。
5. 確認實際解決才結案；必要工時與服務義務相連，成本與會員貢獻可查。

**例外、退回與權限：**

- 同問題跨通路不重複案件，轉派不能把原案完成或重置總等待。
- 投訴原承辦不能自行結案；草稿作者不能自核對客內容。
- 不合資格人員不可提供新專業建議；受限AML原件不進一般客服頁。
- 未核定工時單價只能保留工時與unknown成本，不能填造金額。

**恢復：** 退回同一草稿並顯示理由及修正項；同問題重開沿原案時間線；對客送達未知查原回執，恢復後原等待與成本保留。

**驗收斷言：**

- 解決率/首次有效回覆/總等待與必要成本取原問題全生命週期。
- 年度履約完成不自動算升級/成交/獎金。
- 一筆工時對應可追契約服務與成本依據，不重複分攤。

**可重用測試：** `qa/test_ux_v4_service.py`, `qa/test_ux_v4_uat.py`, `qa/test_ux_v4_analytics.py`, `tests/e2e/ux4_uat/windows/test_manual_scenarios.py`。

**仍需補齊：** 同輪browser角色交接、退回、重開、對客預覽及成本下鑽；未核定費率獨立阻塞生產設定，不阻止以明標synthetic政策驗流程。

### E2E-05 終止、退款、拒付與收入獎金追調

**責任任務：** UX5-BONUS, UX5-KPI, UX5-LEDGER, UX5-OPS, UX5-REFUND, UX5-SUBSCRIPTION。

**同輪測資：** 同客戶兩有效契約、原正常款與重複款、未賺取預收與已賺取收入、先前獎金批次；退款審批兩角色與fake支付查原。

**正常操作：**

1. S16.1選原契約與原款項，區分終止退款、重複款、拒付。
2. 終止按有效日停相應權益，退款狀態獨立呈現；重複款退款維持原有效服務。
3. S16.1依履約、已認列及核定政策試算，逐項追原發票/認列，再交S16.2異人核准。
4. 出款失聯保留同筆原鍵，S16.2/恢復工作台查原；成功回調再對帳。
5. 財會將調整連原期間和原憑證，獎金連原基礎與批次追調，會計/現金/權益均對帳。

**例外、退回與權限：**

- 已終止但退款未知是有效狀態，不能為等退款延後終止。
- 同客戶其他契約與重複款所對應正常服務不可被一起停用。
- Maker=Checker拒絕；超限/錯原發票/無權/跨租戶拒絕。
- 已認列負向收入進E後，不另以同一退款再次扣E；獎金沖回本身仍可存在。
- 付款/退款逾時不得更換鍵重新執行，雙回調/重播只一次入帳及一次追調。

**恢復：** 原退款的確定回執補回狀態與journal；拒付爭議保留終止軸；若確定未成立才依當下權限與政策恢復相同工作。

**驗收斷言：**

- 退款現金=原退款回執；應收/預收/收入/稅/費/獎金各依正式會計資料對帳。
- 認列與獎金基礎精度、時區、跨日/跨月及排他期間一致可追。
- 每項金融副作用只發生一次；不以cash代替earned revenue。

**可重用測試：** `qa/test_ux_v4_finance.py`, `qa/test_ux_v4_recovery.py`, `qa/test_ux_v4_analytics.py`, `qa/test_ux_v4_uat.py`, `tests/modules/finance_control/test_m14_uat.py`, `tests/modules/commissions/test_uat.py`。

**仍需補齊：** 全退款/部分退款/重複款/拒付同輪UI與ledger斷言；跨月會計口徑核定與真金流另列；最新dev的PG與應用持久層鏈未由歷史64SQLassertions單獨證明。

### E2E-06 具體例外、限制、恢復與獨立查核

**責任任務：** UX5-AML, UX5-ATTRIBUTION, UX5-AUDIT, UX5-COMPLIANCE, UX5-OPS, UX5-PEOPLE, UX5-PROFILE, UX5-RESEARCH。

**同輪測資：** 正常AML結果、疑似命中/來源故障/財務轉介各一；人員資格到期/利衝/離職；素材與制度新版；抽查計畫、受限證據與改善負責人。

**正常操作：**

1. 正常檢核留結果不造多餘待辦；具體例外送專責，普通業務僅見必要中性限制。
2. 專責補充、調查、退回與覆核，標明影響服務/報告/人員範圍和解除條件。
3. 員工離職於生效時點撤權，交接另行完成；資格/利衝影響實際簽署授權。
4. 素材按核定版使用，政策未核定不能開新正式服務。
5. 獨立稽核按範圍抽樣、封包證據、提出缺失；改善單位回件後稽核獨立複查。

**例外、退回與權限：**

- 一般角色、跨租戶、失效授權直接URL/API不得讀AML調查或申報原件。
- AML名單來源故障不是無風險；金融轉介不等於確認名單命中。
- 改善提出者不可自關缺失，素材未核版不可替換已用版。
- 權限撤回發生在查原中途，返回UI也不能保留舊敏感詳情。
- 不能因工作交接未完延遲離職撤權；共用帳號不能代簽。

**恢復：** 新證據或資格恢復按明確條件重審，保留原風險與限制歷史；稽核退回後在原改善案件再交與獨立關閉。

**驗收斷言：**

- 責任、依據、限制範圍、解除決定、審批人與稽核來源完整可查。
- 以授權/用途/租戶同時檢查讀與寫、下載與匯出；UI無殘存受限內容。
- 正常檢核與例外工時分開，合規成本可追且不製造無效站點。

**可重用測試：** `qa/test_ux_v4_aml.py`, `qa/test_ux_v4_compliance.py`, `qa/test_ux_v4_people.py`, `qa/test_ux_v4_audit.py`, `qa/test_ux_v4_recovery.py`。

**仍需補齊：** 多角色同輪browser與受限資料匯出核對、法遵政策/資格真實設定另列；舊UI32三個Chrome測試只支援audit局部，不能推定本鏈通過。

### E2E-07 未知結果查原、退回修復與安全恢復

**責任任務：** UX5-AML, UX5-AUDIT, UX5-COMPLIANCE, UX5-DECISION, UX5-DELIVERY, UX5-KPI, UX5-MATCH, UX5-MEMBER, UX5-OPS, UX5-PEOPLE, UX5-PROFILE, UX5-REFUND, UX5-RESEARCH, UX5-SUBSCRIPTION。

**同輪測資：** 為每種有外部或跨程序副作用的動作獨立建立 sent→unknown→queried_unknown/success/definitive_failure 原件：簽署、付款、退款、交付、權益同步、網站通知；匹配/研究上傳另驗已提交回應遺失。

**正常操作：**

1. 透過正式按鈕送出後丟失回應，畫面保留原件、版本、時間、request/idempotency識別與查原入口。
2. 返回清單、切頁再回、交接給有權角色、重新載入，均可找到同筆未決工作。
3. 查原仍不明維持阻擋；確定成功驗證再補回；確定未成立才開允許的修正/恢復。
4. 結果影響原工作台、KPI等待時間與成本；不抹除失敗歷史。
5. 在1280/1440/1600及實機Edge檢查清單篩選/原列/焦點/內外捲動和錯誤提示。

**例外、退回與權限：**

- Timeout/408/5xx/無法解析成功回覆不能自動當失敗或更換鍵重做。
- 查無收據不推定未執行；來源視圖未變不證明命令未提交。
- 412新版本須比較，保留可用輸入但不自送；403/404撤權後清除資料。
- 跨頁雙按/雙視窗/重啟/雙回調按原件驗一次副作用，不能只在component state鎖住。
- 使用者在載入期間主動移焦，完成後不得搶回；原列消失移至可見合理焦點，不掉BODY。

**恢復：** 以同一request與當前授權核對恢復；若本地記憶體無法持久回收原件，記明契約/持久層缺口，不假裝刷新已恢復。

**驗收斷言：**

- 對每個副作用記before/after/provider_call_count、receipt/audit/outbox/ledger/entitlement變化；結果未知重查不得新增執行。
- 未知episode只一個，仍保留累積等待時間與修復成本；轉派不重置。
- 服務重啟後受控API能依原件查回待決狀態，Browser與API原件一致。

**可重用測試：** `qa/test_ux_v4_recovery.py`, `qa/test_ux_v5_foundation.py`, `apps/admin/tests/workbench-return-focus.mjs`, `apps/admin/tests/recovery-return-focus.mjs`, `tests/e2e/ux4_uat/windows/test_receipt.py`。

**仍需補齊：** 既有未知恢復聚焦signature/delivery/refund，PROFILE通知、MATCH不變結果與刷新、RESEARCH跨程序回執仍有已披露缺口；PR127/129與128DEV不可代替完整UX5原卡驗收。

## 5. 可直接使用的既有命令與新增工作界線

以下是現有命令，應在任務鎖定版本的隔離工作樹執行，結果以實際運行為準。不要把本文命令存在視為已執行。

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pip install -e apps/api
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q tests/e2e/ux4_uat --tb=short
python3 -m pytest -q qa
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 -m longhao_platform.main --check
npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund
npm run build --prefix apps/admin
npm run test:workbench --prefix apps/admin
```

`test:workbench`會啟動合成本地服務與headless Chrome，需該驗收環境允許且具相應瀏覽器；目前只測1280/1440。Windows可見Edge沿用原工具作歷史重驗時務必遵守其固定C/M，不得直接給最新dev。新增v5runner與CI接線屬UX5-UAT-PREP，完整跨流程結果與最終驗收屬UX5-UAT；不宣稱已存在新命令。

模組pytest應維持CI逐目錄執行，避免重名test_uat.py import衝突；每個exit code需聚合，單純shell最後一個成功不可隱藏前面失敗。Postgres命令`python3 database/tools/verify_database.py --dsn-env LONGHAO_TEST_DATABASE_URL`只連測試資料庫；它證明64資料庫assertions，尚須受影響應用持久層/重啟/競爭鏈測試，不能替代。

Node既有套件在apps/admin下可直接執行`node --test tests/foundation.test.mjs tests/workbench-return-focus.mjs tests/recovery-return-focus.mjs tests/research-revision-validation.mjs tests/delivery-monitor-layout.mjs tests/aml-status-export.test.mjs tests/member-portfolio-client.test.mjs`。Windows限定skip必列出，非0不得吞。新增的research/matching/profile各模組Node檔需納CI或獨立job；現在主CI不會自動執行它們。

## 6. 證據資料契約

每輪記錄design原稿SHA、exportSHA、candidate/reviewed/merge/tested產品SHA、工具SHA與fixture版本；工具可以不同版，但必須明確綁到受驗產品，不能以同名分支推定。每個case有UC/子流程/原設計節點/畫面、角色與purpose、合成原件ID、原命令識別摘要、版本、前後狀態、provider副作用計數及audit/outbox/ledger核對。

瀏覽器證據包含OS、browser版本、viewport、locale/時區、steps、assertions、trace/screenshot與SHA256；命令有原exit code、result與skip/block原因。獨立覆核要確認畫面確實對同一原件、角色與時點，receipt hash只能保護一致性，不能證明操作者身分或業務正確。只保存合成資料，移除headers/憑證/真AML/真PII。

本次 `flow-acceptance.json` 的 `flows` 陣列含89個設計來源列、唯一實作owner、逐步動作、結果與成效口徑，以及199段具體例外／退回／恢復案例。`screen-acceptance.json` 的 `screens` 陣列保存60模式完整欄位與動作。尚未附上本次受驗產品SHA的結果統一標 `NOT_RUN_AT_ACCEPTANCE_SHA`；這不否認既有測試。`ci-evidence.json` 的既有測試清單僅供重用候選，不能自動標某流程已覆蓋；owner需選精確nodeid、確認assertion、補缺項並提交實際證據。

## 7. 原始證據入口

- [GitHub Actions 49302175173](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49302175173)：實際CI logs已讀取。
- [GitHub Actions 49429265317](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49429265317)：實際CI logs已讀取。
- [GitHub Actions 49437445768](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49437445768)：實際CI logs已讀取。
- [GitHub Actions 48959342957](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/48959342957)：historical UI32 audit only。
- [.github/workflows/ci.yml](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/.github/workflows/ci.yml)。
- [.github/workflows/ux-v4-audit-browser.yml](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/.github/workflows/ux-v4-audit-browser.yml)。
- [apps/admin/tests/workbench.e2e.mjs](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/tests/workbench.e2e.mjs)。
- [qa/ux4-uat.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/ux4-uat.md)。
- [tests/e2e/ux4_uat/windows/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tests/e2e/ux4_uat/windows/README.md)。
- [tools/ux4-f20-focus/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tools/ux4-f20-focus/README.md)。
- [docs/ux-v5/text/E2E.txt](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/docs/ux-v5/text/E2E.txt)。
- [project/ux-v5-tasks.json](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/project/ux-v5-tasks.json)。
