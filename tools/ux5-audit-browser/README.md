# UX5-AUDIT-DEV-22 收證

母卡 UX5-AUDIT 在 #617 的合併版 230d4d6cb833e9ed94761f77fda6626f56f34b09 只有 Chrome S20.1 通過，另十一列未執行。依 440793a2 的 UC_20、S20_1 至 S20_3 及 tests/modules/audit/ux5-audit-acceptance.md 重收。下表也是機器清單，依序為列、角色、稽核計畫與改善內的操作、終態、必要畫面文字。

|列|角色|入口|終態|畫面斷言|
|---|---|---|---|---|
|UC-20-A-N01|主查、複查員|新增年度計畫、核定、選樣、封存|三種結果鎖樣且原件唯讀|S20.1：樣本已鎖|
|UC-20-A-E01|主查|只有成功事件時選樣、重新載入、要求補足母體並查詢依據|409 後版本 2 無樣本或封存，版本 3 登記缺口，補足後版本 7 封存保留歷程|母體缺少結果類型：failed,S20.1：母體不全,缺漏結果：失敗 · 請補足失敗及拒絕事件,鎖定樣本：鎖樣版本 7|
|UC-20-A-E02|主查、複查員|建立變更版、重新核定與選樣|新版獨立取樣且舊版保留|資源影響：增派一組查核人員,計畫版本 5 ·|
|UC-20-B-N01|主查|查看原件、新增底稿|依原件形成結論| · success, · failed, · denied,S20.2：證據齊備,三筆原件已比對，需強化覆核|
|UC-20-B-E01|主查、責任單位|新增缺件底稿、重送原請求、回覆|未知結果恢復且原缺口保留|送出結果未知,已核對原請求回執,S20.2：原證據缺失|
|UC-20-B-E02|主查、主管|申請調閱、授權、取證|未授權不載入，授權後可查|此頁沒有尚未選取的事件。,S20.2：調閱權限不足,m14.synthetic_limited|
|UC-20-C-N01|責任單位、複查員、主查|提交運作證明、獨立複查、正式報告送收件|結案並保存回執|S20.3：缺失皆已結案,報告 SHA-256,已送件 · SYN-,已收件 · SYN-|
|UC-20-C-E01|責任單位、複查員|僅宣導、退回補正|保留未滿足條件|待獨立複查,待補運作證明,獨立複查不得結案,補交新控制期間與附件|
|UC-20-C-E02|責任單位、核決者|申請展延、核准|新舊期限及理由留存|申請時原期限,申請新期限,展延理由：待外部查核確認,核准展延|
|S20.1|主查、複查員|送核、缺件選樣、補足封存|草案、阻擋、唯讀|S20.1：計畫待核定,S20.1：母體不全,S20.1：樣本已鎖|
|S20.2|主查|原件、缺件底稿、調閱申請|三種取證狀態|S20.2：證據齊備,S20.2：原證據缺失,S20.2：調閱權限不足|
|S20.3|責任單位、複查員、主查|提交、退回、結案後關聯再發|原案不變另立缺失|S20.3：待改善／待複查,S20.3：逾期／退回,S20.3：已結案後再發,再發關聯前次缺失|

每個瀏覽器各用單一 AuditWorld 跑 1280、1440、1600 × 900。合併後由 UX5-AUDIT 核對兩份原件、SHA、各張截圖及失敗或未執行原因，再決定 ux_v5_acceptance_report。此工具不登錄驗收，不修改產品、契約或資料庫。

## 首列驗證紀錄

基底為 2aa55ba752d3b5556ba1d18e12085ed6202bbf41。PR #647 首輪 a7c75ab9909522d14a002756c61e67c1860e22ab 的 [run 52044428363](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52044428363) 僅試跑兩筆母體。該輪兩瀏覽器各三寬均回 AUDIT_POPULATION_INSUFFICIENT，不能認列 A-E01。

|觸發情境|固定版依據與修正|重現及驗證|待驗|
|---|---|---|---|
|抽樣筆數不足掩蓋缺失類型|apps/api/src/modules/audit/population.py 的 verify_population 先於 select 檢查 failed。bd19e643 的 SuccessOnlyWorld 只改上游可見事件，沿用 run.serve，透過 Plan.tsx 的「要求補足母體」與 PopulationBasisPanel 讀回缺口|f3bcfa4f 的 test_cross_run_and_command_mutations 拒絕以 AUDIT_POPULATION_INSUFFICIENT 替代 OUTCOME_GAP、刪除缺失類型或改動缺口 ID|三寬度各需 alert、狀態及歷程原圖，後續補足再封存仍須核對歷程|
|換掉計畫或核定內容仍通過|746fc6ae 的 Receipt.setUp 後替換 checks[1].plan_id 與 writes[1].body，verify 仍接受。00d0ca03 起核對 audit-world.json、來源、操作者與實際請求|7e48eb18 起 test_cross_run_and_command_mutations 對兩項分別驗證拒絕，另查跨輪與版本|仍需代管原件與獨審，離線測試使用合成收據|

在本目錄執行 `node --check audit.mjs`、`node --test test_audit.mjs`、`python3 -B -m unittest -v test_receipt`。從代管原件根目錄執行 `python3 -B /path/to/tool/tools/ux5-audit-browser/run_audit.py --verify CHANNEL RUN_ID-ATTEMPT TOOL_SHA RECEIPT_SHA256`。CHANNEL 為 chrome 或 msedge，完整工具 SHA 和收據摘要分別取自同輪 checkout 與 Collect 日誌。完整矩陣尚待代管執行及獨審。

## 十二列開發與回歸紀錄

首輪 attempt 1 的 Chrome 原件 17952066608 與 Edge 原件 17951523431 下載後核對產品、工具、三寬度及 console.txt。兩份 receipt.json 的 SHA256 依序為 `209f48e49604d577cebfcdff1cce60ae25664a8fa6c689ea071468983ba3235d` 和 `1b73537070d9956849cf779736668c68ca36d744d4f8d3192579b9bcb9ad9890`。以下新增行為均未由該輪驗證。

|項目|固定版依據及工具位置|本機驗證與仍需核對事項|
|---|---|---|
|A 與 S20.1|Plan.tsx 的 PopulationBasisPanel 及 amendments 表單。audit.mjs 的 audit 先重讀 409 後的計畫，補足來源並封存，再從版本 7 建立獨立變更版|bfa902bf 的 verify_gap 檢查補足後的原缺口 ID、版本、三種來源與鎖樣。變更版與舊版均需實機核對|
|B 與 S20.2|SourceSelection、Workbench 及 CommandAttempts。fieldwork 限制來源、主管授權後再讀，底稿實際提交後只丟棄回應，以原鍵、版本和內容重送。closeCase 另以三件原件建立有結論底稿|test_replay 對 URL、鍵、版本與請求內容逐一換值，test_audit.mjs 保留失敗請求。需核對授權前無事件、授權後的選取項目及回執畫面|
|C 與 S20.3|service._review、_delivery、_finding 及 FindingExtension。fieldwork 檢查缺運作證明拒絕結案、退回及展延。closeCase 使用合成內部附件、提交後產生的同主體事件、正式報告、董事會送收件與再發|947b2ec0 起核對 409 和具體畫面文字。verify_scenario 比對同輪儲存的計畫、複查人、報告、不同附件及再發關聯。只登錄合成回執，沒有對外傳送|
|收據與失敗|run_audit.py 的 results 將每寬度四條操作流程對應到 rows 十二筆。每筆 evidence 引用同輪原圖，checks 保留分步結果與實際寫入。assertion 指斷言不符，tool 指工具例外，均須人工定位|5f96f2f7 的 test_matrix 拒絕缺列、重複列及刪除斷言，並區分前列成功、當列失敗及下游缺資料。test_invalid 拒絕換 SHA、改摘要及超出畫面。代管工作失敗時仍須從原件回看第一個失敗與失敗截圖|

在 5f96f2f7da83ba5480fb1644012154c4f86a3094 上述本機語法檢查、Node 2 項、Python 7 項與 `git diff --check 2aa55ba7 HEAD` 均退出 0。離線測試使用合成收據，未跑產品伺服器、瀏覽器或 PG。公開庫檢查在原工作樹因既有未追蹤 apps/admin/node_modules 絕對連結退出 1。無產品 API、資料庫結構或正式設定變更。最終工具 SHA、代管結果及逐張獨審需以後續同版紀錄為準。

## PR #647 十二列首輪與驗證器修正

從 a7c75ab9909522d14a002756c61e67c1860e22ab 普通推送至 31b360a9cd087c9994fc857892f523f4867dd53b，遠端與 PR head 一致。[十二列收證 52052785987](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52052785987) 與 [CI 52052785963](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52052785963) 只對應該工具版。產品仍固定為 230d4d6cb833e9ed94761f77fda6626f56f34b09。

|觸發情境|定位與修正|離線回歸與限制|
|---|---|---|
|C-E01 退回後重讀被錯判|audit.mjs 的 fieldwork 以 audit-reviewer 送獨立複查並重讀，之後才切責任單位。31b360a9 的 verify_scenario.read 對所有 GET 固定要求主查。b917e142 的 verify_read 按動作核對原角色|test_return_readback_actor 接受複查員 returned 和主查 reload，對調即拒絕。實機仍須比對同輪 steps|
|S20.3 再發截圖來自退回計畫仍通過|31b360a9 的 results 混用 field 與 normal 兩計畫。將 1600 寬的已結案後再發移到 field 並重算 rows，原 test_matrix 增補此例後退出 1。b917e142 分別綁定 S20.2、S20.3 各狀態的計畫|在工具目錄執行 python3 -B -m unittest -v test_receipt，8 項通過，退出 0。仍須獨審原圖確認文字及所在畫面|
|紀錄表 S20.3 開頭的備註被誤當清單|e17f5d97 的 manifest 讀所有同前綴行，造成 IndexError。049a126f 的 parse_manifest 僅讀指定表頭下的清單並核對順序與欄數|test_manifest_table 拒絕缺列與重複列，允許表外紀錄。Python 9 項通過|
|圓角徽章誤判遮擋|兩瀏覽器三寬度皆有 target obscured。audit.css 的 999px 圓角使外框角落命中背景。a4a97291 的 inspectTarget 對徽章以 Range 逐行檢查文字，仍檢查整個元素入鏡|test_audit.mjs 的 rounded status badges 在舊 inspectTarget 重現，修正後 Node 3 項通過，遮住左中右仍拒絕|
|Chrome 中文缺字|Chrome 的 UC-20-A-E01-1280-failure.png 顯示方框，無法核對文字。沿用 ci.yml 的 fonts-noto-cjk 及 fc-list 檢查|須以新版原件重驗，舊版畫面不得認列|

52052785987 attempt 1 兩工作均失敗。以 read_bound、screenshot 和 results 核對產品、工具、同輪世界、十二列、三寬度和所有已產生 PNG 的摘要與尺寸。

- Chrome 17955015192，收據 SHA256 a91acea5f842771c6e1b2cb2ce2173e6116170e714501089e9685618e8f41197。3 張斷言圖及 9 張失敗圖。A-N01、A-E01、B-E02、S20.1、S20.2 失敗，其他七列未執行。A-E01 停在計畫待核定。
- Windows Edge 17953673043，收據 SHA256 521f1d5168a99f514ba42d72b70026c33ca088c9b8bf2d91b50007872447b61a。21 張斷言圖及 9 張失敗圖。B-E02 收據通過，A-N01、A-E01、B-E01、S20.1、S20.2 失敗，其他六列未執行。三寬均回 AUDIT_POPULATION_OUTCOME_GAP，1280 原圖 UC-20-A-E01-1280-1.png 顯示缺 failed，失敗圖顯示母體不全。尚未補足封存，不能認列 A-E01。

## 草案截圖定位

[52056664876 attempt 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52056664876) 的工具為 900914861bea91d5ebab08c01ee5e9f82fb0a54c。下載後逐一核對收據、步驟、三寬斷言圖及失敗圖摘要。

- Edge 17955408518，收據 SHA256 603cde2957c53d1d97adfe4b4771b28051964bf40769dc5231ff31f6f0555707。十二列通過，三寬各 36 張。A-E01 均為缺 failed，補足後封存版本 7。
- Chrome 17956415237，收據 SHA256 df810fbb1991152ee33fd636c940e3a2edd36256d730c8656d48b2491392b012。九列通過，A-E01 及 S20.1 失敗，A-E02 未執行。各寬 28 張斷言圖及 1 張失敗圖。1280 的中文已可辨識，計畫待核定標籤在截圖期間從 y=435.5 移至 452.5。三寬均由 capture 的前後一致性斷言攔下。
- 固定版 Workbench.tsx 的 createdPlan 先保存明細，之後才由 /workspace 重新載入上方清單。audit.mjs 的 audit 改為等同名計畫按鈕呈選取狀態後再量測草案。仍要求截圖前後嚴格一致，不採用移位的圖片。兩瀏覽器均須在新版重收，禁止拼接。

## Windows 收證服務關閉失敗

[52060477511 attempt 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52060477511) 使用工具 a4a2432582ce8b4f4835155d11d463cbdec27041 與產品 230d4d6cb833e9ed94761f77fda6626f56f34b09。

- Chrome 工作 160972107888 原件 17958680182。以 console.txt 的 0bd5809a990a65a32db1c24614a66197672d1cbce6e04463c163add055233ebe 執行 `run_audit.py --verify chrome 52060477511-1 <工具完整 SHA> <摘要>` 退出 0。十二列通過，1280、1440、1600 各 36 張，包含前輪移位的草案。
- Windows Edge 工作 160972107616 原件 17957888793。console.txt 先記錄 Proactor 的 WinError 10054，再於 fixture 關閉時退出 1。原始 receipt.json 的本機 SHA256 為 00ab958ffc7151b2f421848e099158d5074bccf42582ebb55077297e30e118d6。用 results 重算十二列沒有畫面斷言失敗，screenshot 核對 108 張尺寸、摘要和斷言範圍。缺 audit-world.json、正式 rows 及 console 摘要，不能認列，亦無失敗畫面可歸因於產品。
- 固定版 tests/e2e/ux5_uat/run.py 的 serve 在 server.run 返回後才寫入世界快照。Uvicorn 0.54.0 在 Windows 單程序直接選 Proactor。26b7778e62547a5f2e92fbcb4bd870b43eab23ee 的 run_audit.py 在 Windows 合成服務期間指定 SelectorEventLoop，區分逾時及非零退出，兩者仍判失敗。這是針對連線重設的修正假設，舊紀錄無法判斷是否逾時。
- 工具目錄下 `node --check audit.mjs`、`node --test test_audit.mjs` 三項、`python3 -B -m unittest -v test_receipt` 十項及根目錄 `git diff --check origin/dev...HEAD` 均退出 0。FixtureLoop 僅測切換、例外還原與 Linux 不變，未在 VM 啟動服務。新版兩個瀏覽器仍須同輪重收、離線驗證及獨審。
