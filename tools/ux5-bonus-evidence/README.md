# UX5-BONUS-DEV-9 隔離收證與交接

本工具供 [UX5-BONUS W01–W05](../../project/ux-v5-workpackets/UX5-BONUS.md) 對照
[DEV-8](../../database/proposals/ux-v5/bonus/complete-flow-verification.md)。開發分支起點
`eae02b94f4511613b7f58ab04f462a0bb86a3b3a`。本卡僅新增本目錄與
[工作流](../../.github/workflows/ux5-bonus-evidence.yml)，產品寫入由 DEV-FIX-2B0E7D8C6C906E9E 協調。
不改合約、正式 migration、測資、斷言、補丁、母卡或外部庫。

| 原件 | 固定值 |
|---|---|
| product | `8da16ff86ff1bacd72d298b10f28f764b8e021fe` |
| original tree | `130286aa452a0ac7d8615b8810678d6d1ad828d5` |
| complete-flow.patch SHA-256 | `0dfd4653839dbab3a1b6e1f6963587ab747042954c1ad0d460aae3491d6835dd` |
| patched tree | `89dc95330b3e7c40a50236d0abc975d1dc2f5d89` |
| tool | 工作流檢出的 PR head，見 artifact 名與每列 tool。與正式接回 SHA 分列 |

兩次獨立 Git index 匯出。original 的 applied 為 false，patch 欄僅識別比較對象。patched 只代表隔離提案。
完整歷史與固定物件必須可讀。Python 3.12、Node 22，安裝 requirements-dev.txt、apps/api、time-machine 2.16.0、Pillow 11.3.0 與 apps/admin 的 npm 依賴，詳見工作流。
Python 每個測試程序從 2026-12-04 08:00 UTC 起走，瀏覽器使用同一起點。12 月尚有 28 天，避開月末已認列不足 500 的測資漂移。
舊日期的失敗來源為 tests/modules/bonus/test_ux5_bonus_subflow_behavior.py 的 confirm_earned_refund 與
tests/diagnostics/test_ux5_bonus_refund_chain.py 的兩次退款。母卡 12/27 留存的 469 上限與 409 屬歷史紀錄，這輪不改退款上限或把舊失敗改判成功。

## 重現與驗證

在乾淨的工具提交從庫根執行。offline 跑行程內 TestClient、M12、退款及 jsdom，不啟動服務。每次用新的 OUT 與輪次。
只在同庫 hosted runner 使用 hosted。無需正式資料、DSN 或支付憑證。

```bash
D=tools/ux5-bonus-evidence
python3 -m pytest -q "$D/test_receipt.py"
node --test "$D/test_bonus.mjs"
TOOL=$(git rev-parse HEAD)
OUT=$(mktemp -d)/bonus
python3 "$D/run_bonus.py" offline "$OUT" --tool "$TOOL" --run 2026122903 --attempt 1
```

下載 bonus-TOOL-RUN-ATTEMPT 後，在同一工具 SHA 使用工作流日誌獨立保存的 receipt sha256 作為 DIGEST。
驗證不信任 artifact 自報的輪次。原件與收據一併替換時需要可信工作流日誌作比對，摘要本身不提供簽章。

```bash
python3 "$D/run_bonus.py" verify "$OUT" --tool "$TOOL" --run "$RUN" --attempt "$ATTEMPT" --digest "$DIGEST"
jq -r '.rows[] | [.variant,.group,.case,.status,.detail] | @tsv' "$OUT/diagnostic.json"
```

- receipt.json 逐列列出工具、基準、樹、補丁、輪次、瀏覽器、原件相對路徑與 SHA-256。先重建兩棵樹與完整清單，再核對原件和每個 JSON 的身分，最後重算 diagnostic.json。缺列、混輪、重複、錯 SHA、損毀與不符的報告均失敗。
- 每個 variant/group 有 raw.log、exit.json、逐案 JSON。HTTP 依請求先後保存 M12 路徑、方法、body、原鍵、If-Match、狀態、回應、ETag、重播及可用的庫存筆數。fixture 初始化期間尚無 snapshot。模組與 DOM 以套件記錄，細項見原始日誌。瀏覽器保存 setup、requests、實際 innerText、版本和同名 PNG。原始樹缺入口時保存當下畫面與錯誤，不補造提示。
- 一般執行時，0 表示逐列 passed，1 表示產品 failed 或 not_run，2 表示有 collector_error，3 表示核驗拒絕、參數錯誤或程序例外（含摘要不符、混輪、缺件）。子程序的原始退出碼另見各組 exit.json。
- 工作流使用 `--check-known-defects`。也可在上述 verify 指令後加此旗標。此模式先做同樣的完整性核驗，要求 94 個不同案例、無 collector_error，且所有非 passed 列的 variant、group、case、status、detail 與 run_bonus.py 的 known_defects 完全一致才退出 0。新增、消失、原因或狀態改變退出 4。2、3 仍失敗。HTTP 比完整 SpecGap，422 比完整問題內容，僅略過堆疊位置與隨機 correlation UUID，逾時比完整訊息與定位器。工作流摘要列出產品未通過及各類筆數，逐案以 diagnostic.json 為準。

## 母卡逐項對照

依 [UC-15](../../docs/ux-v5/text/UC_15.txt)、[S15.4](../../docs/ux-v5/text/S15_4.txt)、[S15.5](../../docs/ux-v5/text/S15_5.txt)。
下表的 G 編號對應 http/test_uc15_*_gap_gN_*.json。測試名稱保留原缺陷描述，判斷以斷言與狀態為準。

| 驗收與實作 | 原始樹觀察 | 補丁版核對位置及限制 |
|---|---|---|
| D 正常與 E01，W01–03 | G5–7 缺品質阻擋、爭議仍可核准、裁定後未重算 | full_http、undisputed、G5–7 查實際促成、契約、品質、未爭議列、獨立核准及客戶隔離 |
| D E02，W03–04 | G1 未知 422、G2 追調缺原批 | unknown_payout、G1 的錯識別、同鍵重播、已付回查及單批次，G2 的 released 兩態、late_refund 與 refund-chain 核對原受領及重播 |
| D E03，W03–04 | G3 拒付列 exported、G4 重編 409 | missing_policy、G3–4 檢查全拒與部分拒付的重編集合及重核 |
| G 正常與 E01，W05 | G8 未決參數可核、G9 退回 422 | ab_comparison、unresolved、G8–9 及 returned 的補正新版本與異人核定，commission 測試另查同源漂移與待財務阻擋 |
| G E02–03，W04–05 | G10 同認列六筆、G11 未生效可建批、G12 可回溯 | G10–12、new_policy_version、兩次部分退款，檢查政策快照、原收入與歷史金額 |
| S15.4 | preview、dispute、refund、unknown | Chrome 與 Edge 各以正式 App /admin/#/commissions 操作，查品質、爭議理由、原批與負額、禁止重發、原識別與查回結果 |
| S15.5 | draft、comparison、returned、effective | 查未核定率、非零同源差額、補正缺項、核定附件與期間。兩畫面另有 denied 及 DOM 的遲到回應、版本衝突、換身分、重試 |
| PG | 無 recognition_claim 時並行占用列 not_run | postgres/migration 依序執行 0001–0010、M12/001、commission-persistence 與補丁版 complete-flow。constraint、isolation、authorization、concurrent 核實草案 live 拒絕、重複、跨租戶、稽核唯讀、雙連線鎖等待與唯一勝者 |

正式 App 的網路由 Playwright 封閉轉送給同樹 FastAPI TestClient，僅供合成身分與假提供者。zh-TW、1440×900。政策核定附件與外部支付識別在 DEV-8 的 PolicyResult、PayoutPanel 未見顯示，保留畫面失敗條件。瀏覽器狀態不能推論其他欄位、正式導覽或全部共用互動都已符合。
PG 使用一次性 Unix socket 與資料目錄，跑實際 schema 的 SQL 探針。M12 現有 repository.py 只有 InMemoryRepository，沒有正式 PG repository 可串接。SQL 實跑、HTTP 合成驗證及正式資料庫接回分列，尚待正式資料回填、最小權限與還原演練。

正式接回後由 UX5-BONUS 再走 FOUNDATION、ATTRIBUTION、LEDGER 與 E2E-03、E2E-05，逐畫面及逐版本審核。
operational_acceptance_sha 與 ux_v5_acceptance_report 保留 null。使用者已決定拆分超額時由業務減一最小單位，餘額歸公司。
具名財務確認、BIZ-COM-01、正式生效日期、品質與年三規則、退款餘額、逾期離職及追溯授權仍待核定，禁止據此啟用付款。

## 本卡開發驗證

`83f52c4fe56b95f66885a7998a1cbff4f55cfa60` 的 offline 與 verify 同為退出 1。run 2026122903、attempt 1，receipt SHA-256
`50eda0b79ed6658f099378f215e6fab50de7480101aa6f36941df3dd65aad873`。
暫存原件在工作機 `/tmp/orch-30d1704182/bonus-83f52c4f/`，非正式驗收原件。
原樹 11 passed、12 failed、23 not_run，套用後 25 passed、23 not_run，兩樹 collector_error 均為零。
套件內部原樹 HTTP 8 過 12 敗、M12 36 過、退款 2 過、DOM 1 過。套用後 HTTP 22、M12 63、退款 2、DOM 13 全過。
套用後 admin 建置退出 0，有大於 500 kB 的 chunk 警告。另以橋接器查詢未知批次及原回執均 200，兩列轉 paid。

後續限定畫面至目標面板並驗證原契約與促成者、繁中語系、PNG 摘要，補 PG 證據不可變與無關聯占用拒絕。新增 preview 最小反例在 83f52c4f 的核驗函式下 1 敗，修後 Node 4 過。
最終工具版以同 SHA 的 PR 快檢和 hosted 產物為準。開發機未跑實體瀏覽器、PG、Compose、支付或外部整合。請 Claude2 首輪一次列全問題，核准後由候選流程跑同 SHA 完整 CI。

### 首輪 hosted 退回定位

[run 52438676268](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52438676268) 對應
`d505addb96108bd4c6100415e21868a773fb7f1b`。original/chrome/refund.json 等失敗列把 product SHA 覆蓋成 true，核驗以 mixed evidence refund 拒絕，整輪不採計。
patched/chrome/unknown.json 顯示「查詢」同時命中退款與發放。修正後 recordFailure 只寫 productFailure 及 error，橋接資料按欄接收，所有按鈕限定功能面板。保留失敗原件，不跨輪拼接。

[run 52439776958](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52439776958) 對應
`71484ee397e675321ac62b50c8df89c97fee16c5`，收據重驗 94 列一致，36 張 PNG。PG 16.16 補丁版五列通過，未知查詢已可操作。
patched/chrome/refund.json 與 msedge 同列只有 GET，-15、-35 仍是建議值，未建立前要求「已追調」是收證流程錯誤。
後續用畫面逐筆帶入原分錄、填證據及理由、建立、回查，保留「已追調」要求，核對五個請求、不同原鍵、原受領人、歷史批次與不自動扣薪。

### PR #720 Claude2 首輪 F1–F3

[舊候選 06a701e04de01a7dad084dc6a34df2ab0c57e660](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52440767526) 的原件以 verify 重驗，原樹 19 passed、26 failed、1 not_run，補丁樹 42 passed、6 failed。新候選完整 SHA、run、receipt digest 與重驗結果隨同一張卡的 handoff 記錄。

| 觸發 | 舊版重現與修正 | 驗證 |
|---|---|---|
| F1 已知產品失敗阻塞完整 CI | 舊收據 verify 退出 1，工作流也失敗。改由 verdict 嚴格核對版本控管的完整清單 | test_gate 覆蓋符合、增減、狀態及原因改變、缺列與收證器錯誤 |
| F2 摘要拒絕與產品失敗混碼 | 舊 verify 加 `--digest bad` 也退出 1。CLI main 將核驗例外分流 | test_cli_rejection 對錯摘要及缺件均要求 3，test_gate 對收證器錯誤要求 2 |
| F3 結果被蓋住仍通過 | 舊 bonus.mjs verify 對 patched/chrome/{draft,returned}.json 均回空陣列。capture 在截圖前用 Range.getClientRects 保存各文字節點的 layout，check 重算視窗邊界與文字相交，政策限結果欄 | test_bonus.mjs 含相鄰、重疊、超窗、缺量測及表單提示冒充結果。量測針對文字範圍，未檢查非文字圖層遮擋 |

交 DEV-FIX-2B0E7D8C6C906E9E 核對兩瀏覽器的 patched 原圖與 JSON。
apps/admin/src/features/commissions/styles.css 第 6–8 行兩樹相同。
PolicyResult 的 draft、returned 中 policy_sha256 蓋住「未核定」，期間壓到「衰減與品質」，returned 補正項 base_pool_rate 另壓到 state。
effective 的費率欄名與值被摘要蓋住。PayoutPanel 的 unknown 有 reconciliation_required 與 total 重疊。
保留上述產品缺陷及 preview 原契約與促成者、unknown 原支付識別、effective 核定附件缺漏，未變更產品或 DEV-8 補丁。

量測檢查點 `cdad5acf4ce611ab1138b284d3b58cc1da8b1320` 的 [run 52453489689](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52453489689) 捕捉到上述重疊。
另查 PreviewPanel.tsx 的共同快照，Chromium 對收合 details 的隱藏摘要也回傳座標，與「分拆差額」同在 (275,464)。
收證時排除收合內容，保留可見 summary。兩樹 comparison 仍須通過，未列入已知缺陷。
預期原樹 19 passed、26 failed、1 not_run，補丁樹 38 passed、10 failed。兩樹共 94 列、36 張 PNG。
