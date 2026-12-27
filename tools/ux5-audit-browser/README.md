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

基底為 2aa55ba752d3b5556ba1d18e12085ed6202bbf41。PR #647 首輪 a7c75ab9909522d14a002756c61e67c1860e22ab 的 [run 52044428363](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52044428363) 僅試跑兩筆母體。即使該輪成功也不能認列完整 A-E01。

|觸發情境|固定版依據與修正|重現及驗證|待驗|
|---|---|---|---|
|抽樣筆數不足掩蓋缺失類型|apps/api/src/modules/audit/population.py 的 verify_population 先於 select 檢查 failed。bd19e643 的 SuccessOnlyWorld 只改上游可見事件，沿用 run.serve，透過 Plan.tsx 的「要求補足母體」與 PopulationBasisPanel 讀回缺口|f3bcfa4f 的 test_cross_run_and_command_mutations 拒絕以 AUDIT_POPULATION_INSUFFICIENT 替代 OUTCOME_GAP、刪除缺失類型或改動缺口 ID|三寬度各需 alert、狀態及歷程原圖，後續補足再封存仍須核對歷程|
|換掉計畫或核定內容仍通過|746fc6ae 的 Receipt.setUp 後替換 checks[1].plan_id 與 writes[1].body，verify 仍接受。00d0ca03 起核對 audit-world.json、來源、操作者與實際請求|7e48eb18 起 test_cross_run_and_command_mutations 對兩項分別驗證拒絕，另查跨輪與版本|仍需代管原件與獨審，離線測試使用合成收據|

在本目錄執行 `node --check audit.mjs`、`node --test test_audit.mjs`、`python3 -B -m unittest -v test_receipt`。從代管原件根目錄執行 `python3 -B /path/to/tool/tools/ux5-audit-browser/run_audit.py --verify CHANNEL RUN_ID-ATTEMPT TOOL_SHA RECEIPT_SHA256`。CHANNEL 為 chrome 或 msedge，完整工具 SHA 和收據摘要分別取自同輪 checkout 與 Collect 日誌。此階段僅驗首列，尚未交審。
