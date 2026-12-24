# UX5-KPI-DEV-12｜S21.4 成本分攤核對

接回 UX5-KPI 的 UI-21 與 UI-30 共用工作台。原卡、原候選、正式來源、政策核定和營運驗收維持原流程。Codex2 實作，交 Codex 同 SHA 獨審。

## 版本與範圍

- 指定基準 `836b57f3bcd03ebf3f521e8d222b61e2e1f938ec`。只加反例的 `7b55f6e1a46d015bdabd6b7aabeed0e5cd57b5ff` 保留修前 App。
- 首修 `fa4b4a2564d0a388b4a35f460e443b453cf382a5`，回歸修正 `3dade659542f0d65f69f1a6a1ec71d19ff6f6fe0`，實作及測試定稿 `04c45f6f0bbbfd52b35748f55e75e2278ed07682`。
- 同步 dev `8f285fc20206c17a30b2dbddb85ffe47ddc134f4` 至 `8019c308f2672b6b09746fa59ad86ea317b3727f`，只引入 #306 對帳驗收，之後僅加本文件。完整候選 SHA 由本文件所在提交、PR head 與 handoff 核對，使用 `git log -1 --format=%H -- tests/modules/analytics/ux5-cost-conservation.md`。
- `apps/admin/src/screens/operations.tsx` 與 `finance.tsx` 將 fetcher 傳入 `apps/admin/src/features/analytics/AnalyticsWorkbench.tsx`。沿用 `usePeriod` 的身分、can_view_economics 及快照範圍，沿用資料缺口、來源明細及套用。無新增樣式或操作權限。
- `api/openapi.yaml` 的 AnalyticsEconomics、AnalyticsChainEconomics、AnalyticsAllocation 與 `apps/api/src/modules/analytics/service.py` 的成本投影是核對依據。來源分攤先逐筆守恆，再以 BigInt 分累加。缺少分攤類別、缺欄值、數值矛盾各沿既有狀態處理。無分到某類的鏈可明列零，缺值不補零。只核對，不回填或推導貢獻。無 API、DB、migration、設定或外部系統變更。

## 重跑與結果

Node v22.23.5。下列 A、B、C、D 依序為專測、快照、全套、建置。A 使用 Vite 記憶體打包正式 src/main.tsx 與 jsdom，僅替換 HTTP 邊界為合成 GET。B 與 A 均包含在 C。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
node --test tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
npm run build --prefix apps/admin
git diff --check origin/dev...HEAD
```

| 驗收或觸發情境 | 依據與修改位置 | 實際結果 | 命令與版本 | 限制 |
| --- | --- | --- | --- | --- |
| /crm/funnel、/finance/revenue 每類來源 10，鏈及總表各 999 | verifiedAllocation、checkCosts 取代正分攤存在性檢查 | 修前全體、線上均顯示 4,995，兩例失敗。修後成本為 —、貢獻不可計算，缺口指出全體共用研究，可查 10 元及版本 | A 修前 7b55f6e1 退出 1，定稿 12/12 退出 0 | 合成資料 |
| 單側類別、總計、跨鏈移額、正額顯示零、混合缺值 | checkCosts、summarizeEconomics | 拒算並標示首個矛盾欄位，收入仍顯示。超安全整數一分差也拒算 | A、C 定稿退出 0 | 不核定權重 |
| 多來源、明確零、缺欄、重讀、換身分 | ServiceEconomics、usePeriod | 有效數字保留，缺欄只阻擋相依貢獻。套用後恢復，換身分清除明細與缺口 | A、C 定稿退出 0 | 無真實帳號 |
| 財務 unavailable，獨立成本群組仍有效 | checkCosts、既有 costConflict | 首修把不可用總表的 0 當成群組拒算理由，B 74 過 1 敗。修後財務仍拒算，獨立指標保留，完整報表矛盾時遮蔽成本 KPI | B 首修退出 1，C 定稿退出 0 | 收入缺口不等同缺成本來源 |
| 全套與建置 | differs 接受索引缺值，沿用 isAmount | 3dade659 C 191 過，D 退出 1 TS2345。定稿 C 192 過、0 敗、0 略過，D 通過，Vite 提醒 chunk 超過 500 kB | 定稿 C、D 均退出 0 | 無瀏覽器或 PG 執行 |
| 候選審查及 CI | PR 與 candidate lifecycle | 交接後由 Codex 及 GitHub bus 核對同一 SHA | 以 handoff 為準 | 獨審、CI、合併及母卡外部驗收待辦 |

VM 未啟動服務、瀏覽器或 Compose。未使用擷取函式作驗收。正式成本來源、政策版本 TBD 與營運簽核仍由 UX5-KPI 跟進。

## PR #308 首輪退修與再驗

Codex 唯讀退修的候選為 `5cdc1fe5f69e32119dce96fd41c3d870358ab412`，本輪 dev 基底仍為 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。下表使用上方命令 A、C、同一 Node 與環境，兩入口都走正式 App、身分選擇及工作台，僅以合成 GET 代替 HTTP。A 的窄測在 `--test` 後加入 `--test-name-pattern='表列模式'`。

只補測試的 `6bb2fe34df9002edac66e901c0940bb489966ada` 執行 A 退出 1，18 過、8 敗、0 略過。每個反例在兩入口各失敗一次。另於修後發現整列省略的邊界，先以 `6aa159ac011c990cf1160628d038f768b53d6f86` 重現。最終程式與專測版本為 `a7b484f7d1b8bcb994196c0987f62eec2d5899b8`，其後僅提交本證據，交審 SHA 依 handoff 與 PR head。

| 情境與窄測模式 | 正式依據與修改 | 修前 → 修後 | 窄測結果 |
| --- | --- | --- | --- |
| ① `duplicate chain\|reordered` | AnalyticsEconomics.chains 允許最多三列。checkCosts 先以鏈 ID 建立 chainTotals，拒絕重複鍵。ServiceEconomics 以列序區隔重複欄位 | 全體 50，鏈列 50、50、0 → 成本全遮、貢獻不可計算，資料缺口指出線上訂閱鏈別重複。換序仍呈現 -50、0、0、-50 | c05a426efb6be5c73af7571b23e3e4621e0a7a93，4 過，退出 0 |
| ② `duplicate source\|distinct sources` | service.py 的 _source_key、period_costs 依 module/resource/id 辨識單據。checkCosts 累加前查 sourceKey | 同單重送顯示 60、-60 → 指出共用研究分攤來源重複，不補算 50。不同單據仍接受 60、-60 | c17b5d5c0ce5124bcaf30775a0ddb7474cb2c179，4 過，退出 0 |
| ③ `group numerator` | module_facts.py 的 _unit_cost 每鏈一筆觀測。usePeriod 將 checkCosts 已驗的分攤合計（單位為分）傳給 costConflict，沿用來源衝突狀態 | unavailable 且鏈列誤報 4995，或線上總額與貢獻為 null，兩者分攤均僅 50。原顯示 2,497.5 元 → 提示成本來源不一致，已驗收入 0 保留。僅缺收入仍可顯示 25 元 | b868f50e61b1b54b768ca73ca80620b45dbcf40e，6 過，退出 0。C 206 過 |
| ③ 延伸 `without finance rows` | chains 為空時仍比對已知鏈的單筆觀測。無對應財務列且為多筆觀測時，沿用既有獨立群組語義 | 6aa159ac 兩例仍顯示 2,497.5 元，退出 1 → 兩例均拒算，總表缺值維持 — | 最終 A 28 過、0 敗、0 略過，退出 0 |

最終 A 包括原 10/999、明確零、缺欄、換身分及重讀恢復。另從 tests/modules/analytics 以 `node --input-type=module --test-name-pattern='duplicate|distinct sources|reordered|group numerator|without finance rows'` 讀入專測，在記憶體攔取 Response.json 的 period 回應，逐行傳入 `python3 tests/modules/analytics/test_ux5_snapshot_consistency.py`。16 例通過，32 份 Overview/Economics 回應均回傳空錯誤陣列，退出 0。無契約或 migration 變動。

最終 C 208 過、0 敗、0 略過，退出 0。以下兩個 TypeScript 專案、Vite 8.3.8 記憶體建置與差異檢查均退出 0。

```sh
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --noEmit && node_modules/.bin/tsc -p tsconfig.node.json --noEmit && node --input-type=module -e 'import {build} from "vite"; await build({build:{write:false}})')
git diff --check origin/dev...HEAD
```

未啟動瀏覽器、伺服器或 PG，未操作外部系統。新候選獨審、必要 CI、合併由既有流程追蹤。UX5-KPI 外驗與正式成本政策 TBD 維持原卡。

## PR #308 第二輪退修（Codex）

dev `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`，相鄰候選 `5cdc1fe5f69e32119dce96fd41c3d870358ab412` → `69bd0ac58db52b6e312926badc70a9a790971220`。前輪單筆群組等案例保留。Node v22.23.5 正式 App/jsdom，僅合成 GET。修前 `node --test --test-name-pattern='omitted chain|aggregate gap' tests/modules/analytics/ux5-cost-conservation.test.mjs` 4 過、12 敗、0 略過，退出 1。

1. 兩入口省略 online_model，五類各 10，觀測 2 或 null。costConflict 依筆數跳過 checkCosts 已累加的分攤，4 例仍顯示 2,497.5 元。service.py 的 summarize 加總分子，economics 與 module_facts.py 的 _unit_cost 使用同一分攤。完整清冊應按已知鏈比對，保留 unavailable 收入缺口的獨立多筆觀測，不補列。
2. workbench_fixtures 的 otherVersion 總表改為 800.02，分攤 800.01。usePeriod 依 checked 跳過已有 chainTotals 的 costConflict，AnalyticsComparison.Source 仍允許開啟。兩入口、財務先到或後到，revised 分子 323.33 或 original 舊單據均顯示（8 敗），合法 313.33 與 labor-v7 均通過。應保留 mismatch 欄位並繼續核對明細，僅阻擋衝突成本，重讀可恢復。

### 修正與再驗

修前 App 重現提交 `967102ac61a66713adf270f304f792b8961f6495`。首次失敗時直接比較 DOM 節點造成大量輸出，中止後改比對文字，以上採完整重跑結果。

| 案例 | 修正位置與版本 | 驗證結果 |
| --- | --- | --- |
| 省略鏈列 | `f56c902cbd69e3740d5974f5dfc428b709d114a1`，AnalyticsWorkbench.tsx 的 costConflict 對 complete 清冊比對已知鏈分攤，不再依賴 observations | A 加 `--test-name-pattern='omitted chain'` 4 過、0 敗、0 略過，退出 0。遮蔽成本、貢獻，收入 0 保留。分子還原 50 後顯示 25 元，總表仍只有原三欄 |
| 總表及明細同時錯配 | `510508d584106a0296278cc8062d38e569ff6105`，usePeriod 以 checkCosts 回傳的 chainTotals 決定能否比對。未驗完分攤的提前返回仍無 chainTotals | 兩入口各 6 例通過。保留全體總服務成本缺口與收入 5,800，錯配隱藏下鑽，重新核對後可開啟 323.33 / 2。合法 313.33 / 2 明細可見 |
| 正式服務合成資料省略親帶列 | 同上，沿用 test_ux5_snapshot_consistency.py 的 workbench_fixtures。新增的兩例初次使用錯誤按鈕名稱（44 過、2 敗），改用正式「查看對帳自動匹配率來源」 | 兩入口均擋住 2,497.5 元，保留收入與非成本來源下鑽 |

上表 510508d5 為第二項修正的中間版本，完整 SHA 依上方 git log 命令及 PR #308 handoff 核對。沿用 A 的測試檔，以 `node --input-type=module -e` 動態 import，在 Response.json 收集含 period 的回應，按 metrics、records 或其餘分派 Overview、RecordResult、Economics，將 [名稱, 回應] 逐行送入 `PYTHONPATH=.:apps/api/src python3 tests/modules/analytics/test_ux5_snapshot_consistency.py`。46 過、0 敗、0 略過，175 份回應均無 OpenAPI 錯誤，退出 0。兩個 tsc 及 Vite write:false 同上，退出 0。

第一次 C 退出 1，225 過、1 敗、0 略過。ux5-snapshot-consistency 的 allocation basis: unbacked chain 將人工 170 全移到標準鏈。拒算正確，但衝突狀態蓋掉指標列的分攤說明。`fb93493b6b3e3dda015edddfe742aecbdb17b2a6` 將 economics.gap 加入顯示用成本指標的 gaps，保留衝突狀態與總表欄位，並補專測斷言。Results 的比較期間請求使用原始 analysis.result 快照，避免顯示用副本觸發重複請求。

最終實作及測試 `8e0a7b36e00a8947eefe97328e6bcbd9dcbc9fa1`。C 重跑 226 過、0 敗、0 略過，退出 0，涵蓋上述 46 例、unbacked chain、收入缺口獨立觀測、比較期間與前輪回歸。兩個 tsc、Vite 8.3.8 write:false、git diff --check origin/dev...HEAD 均退出 0。最後候選只補本段，SHA 以本文件最後提交和 PR #308 handoff 為準。未改 API、資料庫、migration、樣式或權限。未跑瀏覽器、PG 或外部驗收，未啟動服務。新 SHA 的 Codex 獨審、CI 及合併待候選流程，UX5-KPI 正式政策與外驗由原卡接回。

## PR #308 本輪退修（Codex 獨審）

dev 與 merge-base 為 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`，前兩候選依序為 `69bd0ac58db52b6e312926badc70a9a790971220`、`9df24e1b676a7dce77e6ea3ac365b15f352ed41a`。本輪先在後者加雙入口案例並保留修前 App，測試提交 `6dbb9bf42619970f3f25f9a53b0862f7e04c66f5`。Node v22.23.5，沿用 A 的正式 App、mount、finance 與合成 GET。下列三條命令依序對應修前、第一項修後、第二項修後，均無略過。

```sh
node --test --test-reporter=spec --test-name-pattern='revenue gap omitted|duplicate .* gap with' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-name-pattern='revenue gap omitted' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-name-pattern='gap with' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

修前合計 8 過、28 敗，退出 1。兩項均覆蓋 /crm/funnel 和 /finance/revenue。

| 觸發與定位 | 修前行為 | 修後版本與結果 |
| --- | --- | --- |
| 收入缺口、省略財務鏈、observations 為 2 或 null。service.py 的 summarize、economics 與 module_facts.py 的 _unit_cost 使用同清冊非負分攤。AnalyticsWorkbench.tsx 的 costConflict 原本略過無列的非單筆群組 | 來源 50 搭配報表 50 或 4995 的 8 例、來源 800.01 且親帶分攤 313.33 的 4 例都顯示每戶 2,497.5 元 | `c7029e3208e6fb0fc74b4ac26ff3f201bdfd80a5` 只用 checkCosts 驗完五類的 chainTotals，以整數分限制分子上限。12 過、0 敗，退出 0。更正分子後可見 156.665 元、收入 2,400，總成本三欄維持缺值，不補鏈列 |
| 重複鏈或來源讓 checkCosts 提早返回，usePeriod 連帶略過成本下鑽核對。財務先到與晚到均測 | revised 金額 323.33 與 original 舊版來源均可見，16 敗。otherVersion 合法明細 8 過 | `c1c84d2e570641bd00b06659a0c613a6428ee91a` 依授權與就緒快照進入 costConflict，無驗畢合計仍核對觀測金額及同單版本。沿用 AnalyticsComparison.tsx 的 Source 衝突控制與 usePeriod 遮蔽。含 800.02 對照共 36 過、0 敗，退出 0。保留重複原因、收入 5,800 與合法 313.33 / 2，錯配後可重新核對並下鑽 323.33 / 2 |

首次 C 於 c1c84d2e（只加上述證據的 7d4aded6 同碼）261 過、1 敗、0 略過，退出 1。既有 allocation basis: blankVersion 在財務人工單據版本空白時誤判衝突，無法查看合法明細。最終實作 `5c3370f6ade610c356416da97910bdbdf1db821a` 在 costConflict 以 traceable 確認財務來源可識別才比版本，空白仍保留分攤缺口。執行 `node --test --test-name-pattern='allocation basis: blank|duplicate .* gap with' tests/modules/analytics/ux5-cost-conservation.test.mjs tests/modules/analytics/ux5-snapshot-consistency.test.mjs`，26 過、0 敗、0 略過，退出 0。

最終 C 262 過、0 敗、0 略過，退出 0。涵蓋原 10/999、零值與缺值、獨立多筆觀測、非成本下鑽、重讀及身分切換。沿用上輪 node --input-type=module -e 動態載入 A 的 Response.json 驗證方式，82 過、0 敗、0 略過，383 份回應逐行經 test_ux5_snapshot_consistency.py 通過 OpenAPI，退出 0。兩個 tsc --noEmit、Vite 8.3.8 write:false 與 git diff --check origin/dev...HEAD 均退出 0。候選最後只加本段，完整 SHA 依本文頂端 git log 指令及 PR #308 handoff 核對。

未改 API、migration、授權、樣式或設定。依 VM 限制未啟動服務、瀏覽器或 PG。Codex 同候選獨審、必要 CI 及合併待候選流程，UX5-KPI 的正式來源、政策與外部驗收仍由原卡接回。

## PR #308 Codex 退修，分鏈一分差額及清冊重複時的唯一鏈列

相鄰候選 9df24e1b676a7dce77e6ea3ac365b15f352ed41a → 3a76e49a48afa98dc6b104aacfd66411bd1851c4，dev 8f285fc20206c17a30b2dbddb85ffe47ddc134f4。先以同名專測 mount 正式 App，兩入口、合成 finance-operator GET。

1. finance.otherVersion 省略親帶認列及鏈列，三組完整時將親帶 313.33 加減一分，或再省略線上並由線上挪一分給親帶。module_facts.py、mock_facts.py 的 Sample 與 service.py 的 summarize、economics 共用按鏈分攤。AnalyticsWorkbench.tsx 的 usePeriod → costConflict 在 unavailable 缺列且 observations 為 2 或 null 時只限全體上界。應按已驗清冊比完整三組，保留單獨多筆觀測和缺列。
2. 重複非親帶鏈或來源，親帶摘要與明細同步換 revised，labor-v7 版本相同。checkCosts 提前返回令 costConflict 略過唯一的親帶 313.33，AnalyticsComparison.tsx Source 仍可開啟 323.33 / 2。只比同幣別唯一列，保留重複原因與重讀。

Node v22.23.5。舊版 App 與 3a76e49a 相同，在測試提交 `8b36f6caf70a1bcb7d79f1452ec256e3b9429d80` 跑第一行。第二、三行分別在兩次修正後跑。

```sh
node --test --test-reporter=spec --test-name-pattern='revenue gap omitted guided|matching revised' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-reporter=spec --test-name-pattern='revenue gap omitted guided' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-reporter=spec --test-name-pattern='duplicate .* gap with' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

| 情境 | 修前，合計 4 過、20 敗、0 略過，退出 1 | 修後與回歸 |
| --- | --- | --- |
| 兩入口收入缺口，完整三組 | 4995 對照 4 過。總額 800.02 或 800.00 共 8 敗，800.01 跨鏈相抵 4 敗，顯示 156.67 或 156.66 元 | `07bcb812aef4065ffcac237efabc6a18c52684a7` 16 過，退出 0。costConflict 逐鏈比已驗五類整數分，隱藏錯值並提示成本來源不一致。更正重讀可見 156.665 元，認列 2,400 或 1,800，未補列或總成本 |
| 兩入口重複非親帶鏈或重複來源，摘要與明細皆 323.33 | 財務先到仍可下鑽 4 敗，晚到保留已納入 323.33 / 2 共 4 敗 | `55c6f82f9828d10e82b32ca79f4fdb8921574e60` 的 costConflict 獨立核對同幣別唯一鏈列，保留版本比對。重複情境 44 過，退出 0。衝突關閉成本明細，保留重複原因與認列 5,800。合法 313.33 / 2 可查，重讀新版可查 323.33 / 2 |

首次額外親帶重複對照放了四列。55c6f82f 的專測 114 過，但 OpenAPI after hook 報 not ok，AnalyticsEconomics.chains 最多三列，雖 node -e 退出 0 仍判契約失敗。測試定稿 `12c96b993e3e4aab1bffe9789c4c355d07997301` 改用替換首列，保留兩個不同金額的親帶列，驗證不任選其一。

55c6f82f 及 12c96b99 的 C 均為 294 過、0 敗、0 略過，退出 0，含原 10/999、零與缺值、獨立多筆 153.33、非成本下鑽、來源版本與恢復。定稿依前段 node --input-type=module -e 方式攔截 A 的 Response.json，after 逐行送 test_ux5_snapshot_consistency.py，114 過、0 敗、0 略過，599 份回應均無 OpenAPI 錯誤，無 not ok，退出 0。上列雙 tsc --noEmit、Vite 8.3.8 write:false、git diff --check origin/dev...HEAD 均退出 0。

本輪僅修改 AnalyticsWorkbench.tsx 與本驗收文件、同名 .test.mjs。交審提交只補本段證據，完整 SHA 由本文最後提交與 PR #308 handoff 核對。dev 前進到 499bd658389fab981535ce327860f20e2c9b5293，僅 matching 變動，保留原共同基準。無 API、授權、樣式、migration 或正式設定變更。VM 未啟動服務、瀏覽器、PG，未接外部供應商。待 Codex 同 SHA 獨審、必要 CI 與合併，正式成本政策、來源及外驗仍由 UX5-KPI 接回。

## PR #308 Codex 退修，部分鏈超額與財務列重複

相鄰候選 3a76e49a48afa98dc6b104aacfd66411bd1851c4 → 27e402599b7cae5b72ede1574eddd6f6f4f7242b，共同 dev 8f285fc20206c17a30b2dbddb85ffe47ddc134f4。測試提交 ec90095a80d7739bd456c398c99d0acaf7c7da48 仍為舊 App。雙入口以同名專測 mount 正式 App，jsdom 僅替換 GET，finance-operator 同快照。

1. finance.otherVersion 移除親帶認列與財務列，標準組缺席或 unavailable，親帶 observations 為 2 或 null。AnalyticsWorkbench.tsx 的 usePeriod 已拒重複群組，但 costConflict 只限單組上界。module_facts.py、mock_facts.py 的 Sample 與 service.py summarize、economics 共用非負分攤。551.67 + 248.35 超過 800.01 一分，應隱藏兩組金額並允許重讀，保留獨立多筆觀測。
2. 複製親帶列（金額相同或不同），或複製別鏈並清空親帶總額。摘要與明細同步取 revised，labor-v7 相同。checkCosts 在驗證 AnalyticsEconomics.allocations 前返回，usePeriod 與 AnalyticsComparison.tsx Source 放行 323.33 / 2。應保留重複提示，僅以完整同幣別五類唯一來源逐筆驗平後的分攤比對，不挑重複列。

Node v22.23.5，以下第一行修前退出 1，36 過、20 敗、0 略過。第一項 8 敗顯示 275.835 元。第二項財務先到仍可下鑽 6 敗，後到仍保留明細 6 敗。

```sh
node --test --test-reporter=spec --test-name-pattern='551.67|duplicate (equal guided|without total|guided) gap' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-reporter=spec --test-name-pattern='revenue gap omitted' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-reporter=spec --test-name-pattern='duplicate' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

第一項 281b84e1a368350339d50759154fff9b4135d4a3，第二行 32 過、0 敗、0 略過，退出 0。costConflict 以整數分累計不同已知鏈的完整分子，保留單組上限。重讀 313.33 / 2 恢復 156.665 元及認列 2,400，缺總成本仍為破折號。

第二項與定稿 b1a3dd004485e9663cb0fe87008c0c3dbca2d8c4，第三行 84 過、0 敗、0 略過，退出 0。checkCosts 保留重複原因，來源重送、未驗平、缺類均不傳分鏈合計。costConflict 只取唯一財務列的顯示額，另比已驗清冊。財務先到及開明細後到均阻擋錯值，保留認列 5,800、合法 313.33 / 2，重讀一致新版可見 323.33 / 2。兩項均沿用既有缺口及重新核對成本操作。

定稿執行下列命令，均退出 0。全套 338 過、0 敗、0 略過，包含修前 20 個失敗案例、原 10/999、明確零、缺值、153.33 獨立觀測、來源版本、身分切換及非成本下鑽。另跑專測 158 過、0 敗、0 略過，905 份回應均通過 OpenAPI，無 not ok。雙 tsc 與 Vite 8.3.8 記憶體建置通過。

```sh
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null && node_modules/.bin/tsc -p tsconfig.node.json --noEmit --tsBuildInfoFile /dev/null && node --input-type=module -e 'import {build,version} from "vite"; console.log(version); await build({build:{write:false}})')
git diff --check origin/dev...HEAD
node --input-type=module -e '
import {after} from "node:test";
import {execFileSync} from "node:child_process";
import assert from "node:assert/strict";
const rows=[],json=Response.json;
Response.json=function(body,...args){
 if(body?.period) rows.push(JSON.stringify([body.metrics?"Overview":body.records?"RecordResult":"Economics",body]));
 return json.call(this,body,...args);
};
after(()=>{
 const lines=execFileSync("python3",["tests/modules/analytics/test_ux5_snapshot_consistency.py"],{env:{...process.env,PYTHONPATH:".:apps/api/src"},input:rows.join("\n")+"\n",encoding:"utf8",maxBuffer:16777216}).trim().split("\n").slice(1);
 assert.equal(lines.length,rows.length);
 assert.ok(rows.length);
 lines.forEach((line,i)=>assert.deepEqual(JSON.parse(line),[],String(i)+" "+line));
 console.log("OpenAPI",lines.length);
});
await import("./tests/modules/analytics/ux5-cost-conservation.test.mjs");'
```

本輪限 AnalyticsWorkbench.tsx 與同名專測、驗收文件。origin/dev 499bd658389fab981535ce327860f20e2c9b5293 未動本輪 analytics 路徑，保留共同基準。最後提交只補證據，完整候選 SHA 依本文開頭 git log 指令與 PR #308 handoff 核對。無 API、授權、樣式、migration 或正式設定變動。VM 未啟動服務、瀏覽器、PG 或外部整合。待同 SHA 的 Codex 獨審、必要 CI 及合併。UX5-KPI 仍負責正式來源、政策與營運外驗。

## PR #308｜部分分層與無完整摘要的明細（Codex 獨審退修）

共同基準 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。相鄰候選 `27e402599b7cae5b72ede1574eddd6f6f4f7242b` → `5360f4017f8845868e6010fd923cca716bd55522`。後者的 App 配上本輪專測為 `6be29b1e15bd3276bb21ef0c9d03019ecbad3f64`。以下均用 Node v22.23.5 啟動正式 App 的 jsdom 測試，兩入口只攔截合成 GET。

```sh
node --test --test-name-pattern='incomplete summary|omitted guided' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-name-pattern='omitted guided' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

第一行修前 36 過、32 敗、0 略過，退出 1。定稿 `5c7b44f336be22da49d63654283fd8b6de34bb6f` 同命令 68 過、0 敗、0 略過，退出 0。

| 退修觸發與修前行為 | 核對依據、修正位置與修後行為 |
| --- | --- |
| 標準組缺席或 unavailable，缺親帶認列及財務列，觀測 2 或 null。親帶 313.34 或 323.33 未超全表，仍顯示 156.67 或 161.665 元，8 敗 | module_facts.py、mock_facts.py 的每鏈分子來自非負分攤。AnalyticsWorkbench.tsx 的 costConflict 以 checkCosts 已驗五類分鏈合計限制完整分子。親帶上限 313.33，其他鏈餘額不能挪用。第一步 `e1929ed5e25b79d158e9729094d9670a0772f659` 第二行 32 過、0 敗、0 略過，退出 0。重讀恢復 156.665 元、認列 2,400，缺總額維持破折號。 |
| AnalyticsComparison.tsx 的分層或整體來源按鈕在親帶不可用、缺組或整個指標不可用時仍可開啟。兩種到達順序均露出 323.33 / 2 或舊單版本，24 敗 | usePeriod、useDrill 原授權及快照檢查後，costConflict 對 AnalyticsRecordResult 內每筆 observed 單獨比對分鏈分攤、唯一同幣別鏈列、同 module/resource/id 的來源版本，有完整組再比摘要。分組頁及 AnalyticsService.records(group=None) 三鏈頁均遮蔽錯配明細、成本與貢獻，保留認列 5,800。重新核對及合法對照均見 313.33 / 2、labor-v7、800.01 與 4,999.99。 |

定稿沿用上節四項命令，均退出 0。analytics ux5 全套 382 過、0 敗、0 略過，涵蓋 10/999、零與缺值、獨立多筆 153.33、暫估、重複列、非成本下鑽與身分隔離。另跑專測 202 過、0 敗、0 略過，1,205 份回應經 test_ux5_snapshot_consistency.py 驗證均符合 OpenAPI。兩份 tsconfig 的 tsc 與 Vite 8.3.8 write:false、git diff --check 均通過。

origin/dev 499bd658389fab981535ce327860f20e2c9b5293 未改 analytics，沿用共同基準。最後提交僅補本文件，完整 SHA 依本文開頭指令及 handoff 核對。無契約、migration、權限、視覺或正式設定變更。依 VM 限制未跑服務、瀏覽器、PG 或外部驗收。待 Codex 同 SHA 獨審、必要 CI 與合併，正式資料與營運驗收仍由 UX5-KPI 接回。

## PR #308｜Codex 退修後的分子、下鑽與父值核對

共同 dev `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。相鄰候選 `5360f4017f8845868e6010fd923cca716bd55522` → `6ebdd87619d4e242e671ea93b8f689123220ec7a`。本輪測試提交 `8c6fdaff615228b1ea2661236a9b0349e5a58954` 保留後者的正式 App。Node v22.23.5，沿用 mount、finance.otherVersion 與 AnalyticsService.records 產生的 allCosts，在 jsdom 操作 /crm/funnel 與 /finance/revenue，僅模擬合成 GET。

```sh
node --test --test-name-pattern='omitted guided (313\.332|4995\.001|-100)|page bound|parent bound' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-name-pattern='omitted guided|parent bound' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

第一行修前 4 過、58 敗、0 略過，退出 1。摘要與父值提交 `eeb972fe56f8150efb7888e44328524bf2e5b96a` 跑第二行 58 過、0 敗、0 略過，退出 0。實作定稿 `11ab7481d6929e20e06ed00cbcd93629edf22a1a` 重跑第一行 62 過、0 敗、0 略過，退出 0。

| 退修項與修前 DOM | 正式依據與 AnalyticsWorkbench.tsx 的 costConflict 修後結果 |
| --- | --- |
| 1．缺親帶收入與財務列，標準組缺席或 unavailable，觀測 2 或 null。313.332、4995.001、-100 被 costCents 轉成 null 後略過上限，仍見 156.666、2,497.5005、-50 元，24 敗 | module_facts.py 的分鏈分攤及 service.py 的 summarize 使用非負整分。完整組有數字卻無法轉成非負整分時拒算。完整組小計亦受核實總額限制。重讀 313.33 / 2 恢復 156.665 元與認列 2,400，缺總額仍為破折號。 |
| 2．點查看每戶服務成本來源，財務先到或晚到。null 或 other 的 4995、323.33（頁計 810.01）、負值或非整分仍列已納入。複製親帶並改 id，三鏈頁與只列兩筆親帶的頁面均放行，32 敗 | OpenAPI AnalyticsRecord.group 可空，AnalyticsService.records 在分頁前按權限篩選。usePeriod 傳入當頁後只加總 observed，拒絕無效分子，已知鏈另核對累計。626.66 雖低於 800.01 仍超親帶 313.33。未知鏈不推定歸屬，分頁只驗上限。診斷列 4 例前後皆過。拒算時遮蔽明細、總成本與貢獻，保留認列 5,800。重讀三鏈恢復 labor-v7、800.01 與 4,999.99。 |
| 3．complete 且 groups 為空，AnalyticsComparison.tsx 的 MetricRows / Value 顯示 4995 / 5 的 999 元，2 敗 | 完整父值單獨檢查分子與核實總額，不與分組重複累加。拒算後重讀 800.01 / 5 可見 160.002 元與貢獻 4,999.99。segmented 父欄維持缺值語義。 |

定稿沿用本文第 155–174 行四項命令，皆退出 0。analytics ux5 全套 444 過、0 敗、0 略過，含 10/999、明確零、缺值、獨立 153.33、暫估、同單版本錯配、非成本下鑽與身分切換。另跑專測 264 過、0 敗、0 略過，1,637 份回應經 test_ux5_snapshot_consistency.py 驗證均符合 OpenAPI。兩份 tsconfig 的 tsc、Vite 8.3.8 write:false 與 git diff --check 通過。

origin/dev `499bd658389fab981535ce327860f20e2c9b5293` 僅新增配對相關變更，沿用共同基準。定稿後只更新本文件，候選 SHA 依本文開頭命令及 handoff 核對。無視覺、授權、契約、migration 或正式設定變更。依 VM 限制未啟動服務、瀏覽器、PG 或外部驗收。待 Codex 同 SHA 獨審、必要 CI 與合併，正式來源與營運驗收由 UX5-KPI 接回。

## PR #308 Codex 退修｜完整父分子與清冊缺口下的同鏈累計

共同 dev `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`，origin/dev `499bd658389fab981535ce327860f20e2c9b5293`。上兩次候選 `6ebdd87619d4e242e671ea93b8f689123220ec7a` → `c5810a74d6f5f70314815f15cb1ce414aeabd57b`。測試提交 `a5210d7e2783422186403339c6e9b6382dd293eb` 保留後者 App，在 ux5-cost-conservation.test.mjs 用 mount、finance.otherVersion 與 allCosts 重現。Node v22.23.5，正式 App/jsdom 的 /crm/funnel、/finance/revenue 僅攔截合成 GET。下鑽分財務先到及晚到。

```sh
node --test --test-name-pattern='parent subset|gap chain' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-name-pattern='parent subset' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

第一行修前 16 過、34 敗、0 略過，退出 1。父額修正 `38350770b5a5cd47e4d826f84f94449abd10391c` 跑第二行 18 過、0 敗、0 略過，退出 0。定稿 `3e4483a288c5744c155ef969f1531e80a46f1f50` 重跑第一行 50 過、0 敗、0 略過，退出 0。

| 情境與修前結果 | 依據、修改位置及修後畫面 |
| --- | --- |
| parent subset，10 敗。完整父額 800 小於三組 800.01，未下鑽即矛盾。無組時父額 800 或 0，當頁已納入 313.33、248.35、238.33 仍無重新核對 | api/openapi.yaml 的 AnalyticsMetric 允許此組合。apps/api/src/modules/analytics/service.py 的 summarize、records 對相同樣本彙總與分頁。AnalyticsWorkbench.tsx 的 costConflict 先驗父額，再以可用完整父額分別限制完整組小計及 observed 頁小計。兩個視圖同時存在與部分頁面均可查。重讀 800.01 / 5 恢復 160.002 元與貢獻 4,999.99。 |
| gap chain，24 敗。重複首筆分攤或移除 labor，親帶兩筆 313.33 / 2 仍同列已納入。各自移除可用財務鏈額或將群組改 unavailable，另一依據仍可證明 626.66 超額 | checkCosts 維持不採用未驗清冊。costConflict 依 AnalyticsRecord.state 只累加 observed，分別核對完整群組及唯一、同幣別財務列。usePeriod 保留來源重複或成本缺類。重讀單筆可查 labor-v7，diagnostic 不占額。兩項矛盾均隱藏明細、總成本及貢獻，保留認列收入 5,800 與重新核對操作。 |

定稿執行本文第 155–174 行四項命令，均退出 0。analytics ux5 全套 494 過、0 敗、0 略過，含 10/999、正常分攤、真零與缺值、segmented、獨立觀測、來源版本、非成本下鑽及權限切換。另跑專測 314 過、0 敗、0 略過，1,987 份回應通過 test_ux5_snapshot_consistency.py 的 OpenAPI 驗證。兩份 tsconfig 的 tsc、Vite 8.3.8 write:false 及 git diff --check 通過。

交審前再 fetch，origin/dev 前進至 `2bb295a138696cceedfc9bafd0a9d7270c44284f`，新增差異只在 tests/e2e/ux5_uat，PR 可合併，共同基準不變。定稿後僅補本文，候選 SHA 依本文開頭命令及 handoff 核對。無樣式、授權、契約、migration 或正式設定變更。未啟動服務、瀏覽器、PG 或外部整合。待 Codex 同 SHA 獨審、必要 CI 與合併，正式來源及營運驗收回接 UX5-KPI。

## PR #308 Codex 退修｜完整每戶服務成本的商數與缺證隔離

共同 dev `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。相鄰候選 `c5810a74d6f5f70314815f15cb1ce414aeabd57b` → `31f4fc22056f4336347a12e9d11b72e03cc0c647`。本次測試提交 `55140ec74b3eafb750268286ef6a0cf7050e2b93` 保留後者 App。Node v22.23.5，ux5-cost-conservation.test.mjs 的 mount 透過 jsdom 掛正式 App，在 /crm/funnel 與 /finance/revenue 僅模擬合成 GET。沿用 finance.otherVersion、statement、costMetric 與 missingRevenue。

```sh
node --test --test-name-pattern='unit cost' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-name-pattern='unit cost (group|parent)' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

第一行修前 8 過、26 敗，退出 1。商數首修 `12d6cae95a185311b313b8f1f74a9b0c5810fd55` 跑第二行 18 過，退出 0。補缺證隔離及平手取偶對照後，`f7dc1a8ebfec507dec7db92cc639b98bb5cd4422` 跑第一行 26 過、12 敗，退出 1。分組已隱藏錯值並說明分子戶數不符，但未列「成本來源不一致」。補明確提示、零戶及非整戶對照後，實作定稿 `e38567341a02285be3a469d139d92482a865cfa4` 重跑第一行 42 過、0 敗，退出 0。各輪皆 0 略過。

| 退修觸發與舊版畫面 | 正式依據與 AnalyticsWorkbench.tsx 修後畫面 |
| --- | --- |
| 1．12 敗。親帶 313.33 / 2 只改 value 成 2497.5、0、156.66，或 / 3 報 104.443334，父層 800.01 / 5 報 999，MetricRows 的 Value 仍顯示。財務晚到時先開親帶明細仍未擋住 | apps/api/src/modules/analytics/service.py 的 summarize 與 domain.py 的 decimal_wire 對應 unitCostIssue。以整分及正整數戶數用 BigInt 核對六位小數、平手取偶，只顯示原始值。costConflict 拒算，缺口指出每戶成本與分子戶數不符，遮蔽成本、貢獻及明細，保留認列 5,800。重讀 156.665 可再開 313.33 / 2。104.443333 與 9.791562 通過，9.791563 被擋。 |
| 2a．4 敗。總來源 50，父值或收入缺口省略鏈的分組缺分子，仍顯示 2,497.5 元 | api/openapi.yaml 的 AnalyticsMetric 與分組允許空值。usePeriod 給 MetricRows、AnalyticsComparison 與 AnalyticsDataGaps 的 costDisplay 將缺證列標為不可計算，保留來源與缺口。50 與 -50 仍可核對，未提供的金額不填零。 |
| 2b．10 敗。缺分子或同時缺親帶鏈額抹去全表，真零亦受影響。缺分母仍列數字，缺 value 在金額處列完整 | costConflict 只用可用分子核對鏈額與 observed 明細，保留分子、頁小計與來源版本限制。下鑽仍見獨立證據，總額 800.01、另兩鏈 248.35、238.33、貢獻 4,999.99 可見。缺鏈額保留破折號，已核實零額仍列 0。零戶及 0.5 戶不列每戶成本。 |

定稿沿用本文第 155–174 行命令，全部退出 0。analytics ux5 全套 536 過、0 敗、0 略過，涵蓋 10/999、正常與零分攤、收入缺口下獨立 153.33、暫估、明細與版本矛盾、重讀及權限切換。另跑專測 356 過、0 敗、0 略過，2,189 份回應經 test_ux5_snapshot_consistency.py 檢查符合 OpenAPI。兩份 tsconfig 的 tsc、Vite 8.3.8 write:false 與 git diff --check 通過。

交審前 origin/dev `2bb295a138696cceedfc9bafd0a9d7270c44284f` 相對共同基準只動 matching 與 tests/e2e/ux5_uat，PR 可合併。實作定稿後只補本文件，完整候選 SHA 依本文開頭命令及 handoff 核對。無樣式、授權、契約、migration 或正式設定變動。依 VM 限制未啟動服務、瀏覽器、PG 或外部整合。待 Codex 同 SHA 獨審、必要 CI 與合併，兩入口回接 UX5-KPI 正式來源及營運外驗。

## PR #308 Codex 退修｜每戶服務成本的有效戶數

共同基準 dev `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。相鄰候選 `31f4fc22056f4336347a12e9d11b72e03cc0c647` → `4b1008093f0366be7bc301e35dffaaf5bd646481`。後者已通過單列商數核對。這次在同份快照保留正確商數，只改摘要或來源戶數。測試提交 `4a167c66afa8d5cb7c02590d662ee331a8880e85` 保留受退 App。Node v22.23.5，兩入口 /crm/funnel、/finance/revenue 用 mount 載入正式 App 與 jsdom，僅替換合成 GET。

```sh
node --test --test-name-pattern='customer counts' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

修前 24 過、18 敗、0 略過，退出 1。首修 `92dbbe9be7aa9747cf614f353688b3e48bad8d95` 同命令 42 過、0 敗、0 略過，退出 0。首輪 tsc 報 TS2345，split 取首元素可能為 undefined。定稿 `ba6e783d9894d2c5b7780f585aeaf8177359c9b1` 在 customerCount 驗證後沿用去除小數尾零的寫法。

依據為 api/openapi.yaml 的 AnalyticsMetric、AnalyticsRecord 與 apps/api/src/modules/analytics/service.py 的 summarize、overview、records。分子與戶數來自相同樣本，明細依角色及頁面篩選。module_facts.py 與 mock_facts.py 都按鏈產生一筆成本樣本。AnalyticsWorkbench.tsx 的 usePeriod 仍以可讀財務的相同快照呼叫 costConflict，與 unitCostIssue 共用正整數戶數判讀。

| 觸發與舊版缺陷 | 修改邊界與雙入口回歸 |
| --- | --- |
| 分組與來源 12 敗。親帶摘要 313.33 / 1 對唯一明細 313.33 / 2，或摘要 313.33 / 2 對分組及整體頁 313.33 / 3，財務先到或晚到皆無重新核對 | 單一觀測的完整分組與同組 observed 比較有效戶數。2.000000 等於 2，兩側同為 3 時保留 104.443333 元。分組缺分母時隱藏該商數，保留獨立成本與明細。 |
| 父層 6 敗。800.01 / 1 與完整三組 2、2、1 戶直接並列，移除分組後仍可與當頁 5 戶並列 | 完整父層的有效戶數分別限制完整分組合計與當頁 observed 合計。兩視圖不相加，部分頁毋須等於全表，diagnostic 不計入。800.01 / 5 保留 160.002 元。 |
| 共同拒算與恢復 | 沿用「成本來源不一致」，隱藏錯值與錯配明細，總成本顯示破折號，貢獻不可計算，保留已認列收入 5,800。點「重新核對成本」後重開來源，恢復正確商數、總成本 800.01 與貢獻 4,999.99。 |

本輪驗證於 `d0c0087724f441c4c288ea25bdb36a517376c8ab`，與定稿僅差本文件。戶數專測重跑 42 過，退出 0。依本文第 155–174 行命令，analytics UX5 全套 578 過，另跑成本專測 398 過，2,451 份合成回應通過 OpenAPI 驗證。兩份 TAP 均 0 敗、0 取消、0 略過，並行 shell 退出 0，未單獨保存這兩個程序的退出碼。涵蓋雙入口 10/999、單側矛盾、明確零、缺值、重讀與身分切換。兩份 tsconfig 的 tsc、Vite 8.3.8 記憶體建置（230 模組）與 git diff --check 均退出 0。

交審前 origin/dev `f799236bb96951b6e6c0c30e7d64d753aa8140dc` 相對共同基準未改本卡路徑，PR #308 可合併。驗證後僅補本文，候選完整 SHA 依本文開頭命令與 handoff 核對。無 API、migration、樣式或正式設定變動。VM 未執行瀏覽器、PG 或外部整合。待 Codex 同 SHA 獨審、必要 CI 與合併，UX5-KPI 保留正式來源、政策及營運驗收。

## PR #308 Codex 退修｜同組當頁已納入戶數上限

共同 dev 基準 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。相鄰候選 `4b1008093f0366be7bc301e35dffaaf5bd646481` → `b48b948bc78bf244ee8dc457d36d8215017e77e4`。在後者的 App 上先提交反例 `b4c488ee21fdf1698973bf0ec0ab9884e734f32f`，再於 `0102c1755d499a9b72ae885f4481b4c47649fe9c` 修正。Node v22.23.5，沿用本專測 mount，在 jsdom 掛正式 App，僅模擬合成 GET。每例涵蓋 /crm/funnel 與 /finance/revenue，財務先到及開明細後到。

```sh
node --test --test-name-pattern='group count limit' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

修前 32 過、28 敗，退出 1。修後 60 過、0 敗，退出 0。兩次均 0 取消、0 略過。

| Codex 退修及修前實測 | 修後畫面與重讀 |
| --- | --- |
| record 8 敗、whole 8 敗。親帶完整 2 戶，分組觀測 2、父層 4 或兩者 null，分組頁和整體頁均可列 313.33 / 3，未提供重新核對。 | 16 例均顯示成本來源不一致，隱藏明細，四欄總成本為破折號、貢獻不可計算，保留認列 5,800。改回 2 戶，點重新核對成本並重開來源，恢復 313.33 / 2、每戶 156.665 元、總成本 800.01、貢獻 4,999.99。 |
| zero duplicate 12 敗。觀測 1、2 或 null，完整 2 戶卻列兩筆已納入 0 / 2，金額小計仍是零，未提供重新核對。 | 12 例同樣遮蔽並保留認列 0。移除 extra 並回復 total 後重新核對及開來源，恢復單筆 0 / 2、每戶 0 元、總成本 50、貢獻 -50。 |
| 合法對照修前修後均過 | 單筆零成本及 extra 為 diagnostic 共 24 例維持原值，另 8 例部分頁 313.33 / 1 未超過 2 戶，維持完整組商數，均無重核。 |

依據 api/openapi.yaml 的 AnalyticsMetric、AnalyticsRecord 及 apps/api/src/modules/analytics/service.py 的 summarize、overview、records。完整組加總同批樣本，segmented 父層無分母，明細受角色及分頁限制。AnalyticsWorkbench.tsx 的 usePeriod → costConflict 原僅按鏈累計金額，按頁核對父層戶數。新增 countsByChain 只累計同組當頁 observed 的有效正整數戶數，超過完整組可用分母即拒算，不依賴觀測筆數或金額。保留單一觀測等值、父層兩個獨立上限、缺值隔離與非成本路徑。

在上述修正提交依本文第 155–174 行命令執行。UX5 全套 638 過，另跑成本專測 458 過，兩者皆退出 0、0 敗、0 取消、0 略過。專測 2,835 份合成回應經 test_ux5_snapshot_consistency.py 驗證符合 OpenAPI。雙入口 10/999、正常分攤、真零、缺值、單一觀測及父層獨立上限均通過。兩份 tsconfig 的 tsc、Vite 8.3.8 write:false（230 模組）與 git diff --check 均退出 0。

交審前 origin/dev `f799236bb96951b6e6c0c30e7d64d753aa8140dc` 相對共同基準未動本卡三個路徑。修正後僅補本文，候選 SHA 依本文開頭命令與 handoff 核對。無 API、migration、樣式、權限或正式設定變動。VM 未跑瀏覽器、PG 或外部整合。待 Codex 同 SHA 獨審、必要 CI 及合併。正式來源、政策及營運驗收仍由 UX5-KPI 接回兩入口。

## PR #308 Codex 退修｜親帶分攤拆成多筆後誤拒

共同 dev 基準 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。相鄰候選 `b48b948bc78bf244ee8dc457d36d8215017e77e4` → `caae8b02665b3913a3bb6033d1f5acca80efc1b6`。在後者只加反例的提交為 `f90f10f29b45ebbe2ae0d9d2498605d3ce5ab5f8`，修正為 `ccf92661a7cbcfbf5cf4c8b27320381fa063e67b`，之後僅補本文。完整交審 SHA 依本文開頭命令、PR head 與 handoff 核對。

依據 api/openapi.yaml 的 AnalyticsGroup、AnalyticsMetric、AnalyticsRecord 及 apps/api/src/modules/analytics/service.py 的 summarize、view、records。每組 observations 先計算，明細才按角色與頁碼篩選。原 AnalyticsWorkbench.tsx 的 usePeriod → costConflict 把每列當整組和整鏈。現按鏈加總當頁 observed 分、有效戶數與筆數。可見筆數符合組觀測數時核對合計，少於時只核上限，超過時拒算。摘要 unavailable 仍讀組筆數。若無組筆數，沿用單列金額等值，多列只核上限。來源版本仍逐列核對，診斷列不計入。

Node v22.23.5。splitCosts 只在 MockFacts.metric 拆合成親帶樣本，沿用正式 AnalyticsService、finance-operator、QUERY、相同截止時間與原清冊。負例只改明細分子。mount 在 jsdom 掛正式 App，以合成 GET 測 /crm/funnel、/finance/revenue，交叉分層或整體來源、財務先到或開明細後到。

```sh
node --test --test-name-pattern='split costs' tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test --test-name-pattern='split costs|group count limit|incomplete summary' tests/modules/analytics/ux5-cost-conservation.test.mjs
```

修前第一行 16 過、40 敗，退出 1。修後第二行 152 過、0 敗，退出 0，含同一批 56 例。兩輪均無取消或略過。

| 觸發與修前 | 修後與重讀 |
| --- | --- |
| full 8 敗。165 / 1 與 148.33 / 1 一開即誤拒 | 兩列均可讀，親帶 313.33 / 2，每戶 156.665 元，總成本 800.01、貢獻 4,999.99 |
| subset 8 敗。第二筆限 service_supervisor | 僅列 165 / 1，保留完整組商數與財務 |
| gap 8 敗。成本摘要 unavailable | 保留「同期有效服務戶待核對」、兩筆來源與獨立財務 |
| over、under 各 8 敗。165.01 或 164.99 加 148.33 已拒算，改回 165 重讀再開仍誤拒 | 差一分皆顯示成本來源不一致，隱藏明細、總成本為破折號、貢獻不可計算，保留已認列收入 5,800。回復後點重新核對成本並再開，恢復 full |
| single over、single under 各 8 過 | 313.34 或 313.32 仍拒算，改回 313.33 重讀再開恢復單筆與財務 |

修正提交執行本文第 155–157 行，UX5 全套 694 過、兩份 tsc、Vite 8.3.8 write:false（230 模組）及 git diff --check 均退出 0。涵蓋雙入口 10/999、真零、缺值、超戶、零成本重複戶數、版本不符與非成本明細。第 158–174 行額外收集回應的專測與全套同跑時因 VM 記憶體壓力中止專測（143），單跑預設堆積上限於第 513 例後 OOM，中止傾印（137）。以以下命令單獨重跑成功，514 過、3,211 份回應通過 OpenAPI，退出 0。成功兩套均 0 敗、0 取消、0 略過。

```sh
sed -n '158,174p' tests/modules/analytics/ux5-cost-conservation.md | NODE_OPTIONS=--max-old-space-size=4096 bash
```

origin/dev `d9154e4e47fe3d465e3457a5e70848abe08d760b` 相對共同基準未改本卡三個路徑。無 API、migration、樣式、權限或正式設定變動。VM 未執行瀏覽器、PG 或外部整合。待 Codex 同 SHA 獨審、必要 CI 與合併。UX5-KPI 仍由 UI-21、UI-30 接回正式來源、政策與營運驗收。

## PR #308 Codex 退修｜組筆數未知時誤拒授權子集

共同基準 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。相鄰候選 `caae8b02665b3913a3bb6033d1f5acca80efc1b6` → `dace785dabdb8857e4681a12b28998743e81e5f7`。只加測試 `c56f6444b368d210cbbf6e74489ad91c0037e0e8`，修正 `12fefc59749369c3e97b7bbe9eb0d4ce2b68c1d8`，之後僅補本文。完整候選依本文開頭 git log、PR head 與 handoff 核對。

api/openapi.yaml 的 AnalyticsGroup.observations 允許 null。apps/api/src/modules/analytics/service.py 的 summarize、view 在 records 按角色和頁碼過濾前計數。splitCosts 沿用正式 AnalyticsService 與 finance-operator，第二筆限 service_supervisor。最小重現只在合成 GET 把 guided_member.observations 從 2 改為 null，父筆數 4、整組 313.33 / 2 和財務不動。App/jsdom 的 /crm/funnel、/finance/revenue 各測財務先到與晚到，分層及整體皆測，省略組時僅測整體。

AnalyticsWorkbench.tsx 的 usePeriod → costConflict 原在組筆數未知時以單列推定完整。本輪取代上一節該規則，僅當當頁同組 observed 列數等於已知組筆數才核對等值。無組或筆數未知仍查金額、戶數上限與逐列來源版本，診斷列仍排除。無補值或權限變動。

| split costs 觸發 | 修前 → 修後 |
| --- | --- |
| 僅組筆數 null、父組皆 null、父組皆 null 且 gap、無親帶組 | 8 + 8 + 8 + 4 例誤拒 → 全過。僅見 165 / 1，未顯示 148.33 / 1，總成本 800.01、貢獻 4,999.99。有缺口保留「同期有效服務戶待核對」。 |
| 組筆數 null 或無親帶組，改為 313.34 | 8 + 4 例皆攔下超額，修前改回 165 重讀仍誤拒 → 修後超額仍報成本來源不一致，明細隱藏、成本為破折號、貢獻不可計算，重新核對並開來源恢復授權子集。 |
| 前輪 56 例 | 前後全過，含已知單筆及完整兩筆差正負一分拒算、已知子集、缺口和重讀。 |

Node v22.23.5，依序執行，首項測試於修前及修後各跑一次。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: NODE_OPTIONS=--max-old-space-size=4096
node --test --test-name-pattern='split costs' tests/modules/analytics/ux5-cost-conservation.test.mjs
sed -n '156,157p' tests/modules/analytics/ux5-cost-conservation.md | bash -e
sed -n '155p' tests/modules/analytics/ux5-cost-conservation.md | bash
sed -n '158,174p' tests/modules/analytics/ux5-cost-conservation.md | bash
```

修前 56 過、40 敗（valid detail was rejected），退出 1。修後 96 過。兩份 tsc、Vite 8.3.8 write:false（230 模組）、git diff --check 通過。UX5 全套 734 過，含原 10/999、明確零、缺值、戶數、版本與身分切換。單跑專測 554 過，3,447 份回應通過 OpenAPI。修後各命令退出 0、0 敗，各輪皆無取消或略過。

origin/dev `d9154e4e47fe3d465e3457a5e70848abe08d760b` 相對共同基準未改本卡三個路徑。沒有 API、migration、樣式或正式設定變更。VM 未啟動服務或執行瀏覽器、PG、外部驗收。待 Codex 同 SHA 獨審、必要 CI 及合併。正式來源、政策與營運驗收由 UX5-KPI 在 UI-21、UI-30 接回。

## PR #308 Codex 退修｜整體來源涵蓋全部觀測，親帶少一分仍列完整成本

dev 共同基準 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。相鄰候選 `dace785dabdb8857e4681a12b28998743e81e5f7` → `87d1fa5850a0ae9c87adf570e80ccdc7cfaa0056`。新增反例 `78553defc23997cc8b7a24bbb82ca5fac3a4a890` 保留修前 App，修正 `f56ed5806cb28d17e5789ed8bc3e0721c8dfaa44`，此後只補本文。本輪候選 SHA 依本文開頭 git log、PR head 和 handoff 核對。

正式 AnalyticsService.summarize、view 計數後，records 再按角色及分頁取值。OpenAPI AnalyticsMetric 與 AnalyticsGroup 的 observations 各自可為 null。AnalyticsWorkbench.tsx 的 useDrill 先驗快照與來源版本，usePeriod → costConflict 原只看組筆數。這次補上另一個充分條件。當頁 observed 筆數等於父層已知筆數、ID 非空且互異、每筆可歸入已知鏈時，各鏈加總沿用完整組的等值核對。診斷列不計入。授權 total、末頁和單列均不作完整證據。

正式 App/jsdom 在 /crm/funnel、/finance/revenue 點「查看每戶服務成本來源」，各測財務先到與晚到。合成 GET 沿用正式服務資料，將親帶組筆數置 null 或移除親帶組。

| split costs 觸發 | 修前 → 修後 |
| --- | --- |
| single unknown under、single absent under，父層三筆且可見三筆，313.32 + 248.35 + 238.33 | 8 例仍顯示錯配明細，沒有重新核對按鈕 → 8 例拒算，改回 313.33 後重新核對並再開可見 313.33 / 2 |
| unknown under、absent under，父層四筆且可見四筆，164.99 + 148.33 | 8 例同樣漏擋 → 8 例拒算，改回 165 重讀再開可見 165 / 1、148.33 / 1 |
| 前輪 96 例，含父層四筆僅授權三筆 | 前後全過。子集保留 165 / 1，不顯示 148.33 / 1，超額仍拒算 |

16 例拒算均顯示成本來源不一致、隱藏明細，四欄總服務成本為破折號、貢獻不可計算，保留已認列收入 5,800。重讀恢復總成本 800.01、貢獻 4,999.99。

Node v22.23.5，重跑上一節命令區塊。split costs 修前 96 過、16 敗，退出 1，修後 112 過。兩份 tsc、Vite 8.3.8 write:false（230 模組）、git diff --check 通過。UX5 全套 750 過，涵蓋 10/999、明確零、缺值、獨立觀測、部分頁、診斷、戶數、版本及身分切換。單跑專測 570 過，3,575 份回應通過 OpenAPI。各輪皆 0 略過、0 取消，修後各命令退出 0。

origin/dev `fb1f19634ba237fce4f33bbd133ea158e3d4c856` 相對共同基準未改本卡路徑。無 API、migration、權限、樣式或正式設定變更。VM 未執行瀏覽器、PG 或外部驗收。待 Codex 同 SHA 獨審、必要 CI 及合併。UX5-KPI 在 UI-21、UI-30 接回正式來源、政策和營運驗收。
