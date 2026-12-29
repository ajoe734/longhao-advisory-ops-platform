# UX5-REFUND-DEV-5 隔離重建與 UC-16 差異

[母卡工作包](../../../project/ux-v5-workpackets/UX5-REFUND.md) · [DEV-4 原逐案紀錄](ux5-refund-subflow-behavior.md) · [付款資格與接回契約](../../../database/proposals/ux-v5/refund/payment-eligibility.md)

本分支只交付隔離提案及驗證工具。下表中的產品路徑位於重建的副本。不得直接把整份補丁套到已前進的共享工作樹。母卡保留原相依與兩項驗收欄位。

## 來源與再現

- 基準 `423b9079a68d6175e3a73fc34d47acb5d93732ae`，tree `1461d856180e6071b4fe34615fdc1ccf76a953fe`。DEV 的 [送核遺失反例](ux5-refund-intent-reproduction.md)、DEV-2 [原意圖](ux5-refund-original-intent.md) 與 `6a4818de`、DEV-3 [同步雙送及切案](../../diagnostics/ux5-refund-approval-inflight.md) #406、DEV-4 #527 的 G1–G22 均作為回歸來源。
- `ux5-support-20261227/UX5-REFUND.bundle` 經 git bundle verify，先決 `45780a121279f1521a0f1c13a322b7e811650ea7`，HEAD `04e79cfecbe00adf547b2728809f2224af2abb97`。對固定版的 service.py 差異為 +65/−30，QA +94。沿用拒付及未知保護，另補通路明確未送出證明。
- 06 的雙收款／儲存欄位、07 的 #636 介面與期限、08 的複核範圍、10–11 的合併差異與 13 的循環和宿主接線各自對照。13 的 `refund/changes.patch` SHA-256 `f51e871d9f0256dcca81e09da81acfd21eb146d0f33f5c9f2d0002697a8c1695` 與清單相符。整合底版 `0ea4d7a75c4c72fbb31a5a21448dc63d4ec1700e`、末版 `1f6aa1c8baa09d8af148394c6ce3b55c58557231` 依該包 README，底版物件未在本機主庫解析，未宣稱重新驗出其 tree。沒有匯入整包或覆寫 #589。
- 前輪錨點 `c78eb8ee0192df55dc6f56ba8871d6ccbc6ea707` 的隔離 tree `eed99bc44750c4d9a0d45a1c96a7d1d24ae43150`，41 個檔案，補丁 SHA-256 `953fe2d3d8330543c6b4916e247e2793660551e0fbff2aab771281437f37e181`。外層分支的交審 SHA 以 PR 和同版 handoff 為準。工具會從完整 git 物件庫複製至不存在的目錄，比對完整 binary diff、index 及工作檔，輸出實際 tree 和摘要。
- 合成身分、記憶體付款與假 PSP。HTTP 走組裝後的 TestClient，前端走實際 TSX。未建立對外監聽、未接觸真實客戶或金流。PG 使用專案既有一次性離線夾具。

在有固定版物件、虛擬環境、Node 22 與已安裝 admin 相依的 Linux checkout 執行。測試基準預期退出 1，須核對失敗原因。完整 PG 比對另需本庫 LEDGER 物件 `bb38a1a7ae7a2daffb0cc474a15d70a9fc4ba204`。

```bash
t=tests/modules/refund
out=$(mktemp -d)
python3 "$t/refund_candidate.py" --baseline --test >"$out/before.log" 2>&1
python3 "$t/refund_candidate.py" --output "$out/after" --test >"$out/after.log" 2>&1
python3 "$t/refund_candidate.py" --postgres >"$out/postgres.log" 2>&1
python3 -m pytest -q "$t/test_ux5_refund_candidate.py"
node --test "$t/ux5-refund-candidate.test.mjs"
ln -s "$PWD/apps/admin/node_modules" "$out/after/apps/admin/node_modules"
cd "$out/after"
export PYTHONPATH=.:apps/api/src
node --test tests/diagnostics/ux5-refund-approval-inflight.test.mjs tests/modules/refund/ux5-refund-original-intent.test.mjs
apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --tsBuildInfoFile "$out/admin.tsbuildinfo"
git diff --cached --check
git write-tree
```

## 正式入口前後

基準 `--runxfail tests/modules/refund/test_ux5_refund_subflow_behavior.py` 執行 36，15 pass、21 fail、0 skip、0 xfail。21 筆均為 SpecGap，G5 有兩個參數。舊 G1 和 G6 在此版已通過。下表按舊測試編號保存實際輸出重點，不把收集錯誤列為產品反例。

|流程與畫面|基準觀察|修補、檢查或接回位置|
|---|---|---|
|A-N01、A-E01 / S16.1 G1|未來日終止已保留服務|M02 登記、生效與停止分列。退款失敗或未知不回滾終止，另一契約不變。|
|A-N01 / S16.1 G2|pending，財務退款及對帳佇列均 0|保留嚴格 xfail。M02 的 refund_review job 尚未形成未結負債，由 UX5-SUBSCRIPTION 與 LEDGER 接回。|
|A-N01、A-E03 / S16.1 G3|200 approved，政策 TBD|未知版本可試算，覆核 409。出款前移除配置同樣阻擋。|
|A-N01 / S16.1 G4|無期間、日數或公式|按發票行列已履約與未履約天數、未履約沖還＋認列沖回＋稅額，保留原額檢查。|
|A-N01 / S16.2 G5|無證據或未顯示受款路徑仍 200|要求覆核證據，預設原路，拒絕指定第三人及未配置的替代受款，明確失敗修正另驗本人證據。|
|A-E02 / S16.1 G6|既有原申請時間斷言通過|M02 保留 requested_at，財務依租戶、客戶與契約取得最小時間欄位。|
|A-E02 / S16.2 G7|rejected，製單人看不到原因|詳情及 impact 顯示 returned_reason。|
|A-E02 / S16.1 G8|操作空陣列，新案沒有舊 ID|詳情修正帶前案 ID 與版本，後端核對同付款、製單人及唯一後繼。|
|B-N01 / S16.3 G9|較晚扣款退回，服務變 eligible|退較早及較晚款均核對另一筆有效收款及原服務。|
|B-N01 / S16.3 G10|認列 1 筆、例外 1 筆、餘額 0|retained_invoice_payment 保留有效收款的未稅收入。|
|B-N01 / S16.3 G11|已入帳後試算 409|只對兩筆以上完整收款且原行稅額一致的重複款分開檢查，不能沖正常已認列收入。|
|B-N01 / S16.3 G12|發票 paid，無差異項|第二筆收款新增 duplicate，從原付款追收款證據，銀行明細未到時保持空值。|
|B-E01 / S16.3 G13|唯一付款也可 201|同申辦、發票、客戶、幣別、金額、不同交易且保留款無占用才接受。另一契約走原對帳配對。|
|B-E02 / S16.3 G14|只回超額錯誤|409 顯示占用原案 ID，原鍵查詢保留原回條。|
|C-N01 / S16.2 G15|部分未知又建 201|同額申請和已核准同額兄弟案出款都阻擋。|
|C-N01 / S16.2 G16|三種角色無動作，重算 409|明確失敗可由原製單人修正，重核前不得出款，原收據及原鍵保留。|
|C-N01 / S16.3 G17|拒付後仍 202、出款 1 次|核准、執行、通路查詢後及保留鍵後重查，付款拒付不得送。|
|C-N01 / S16.3 G18|晚回執把 disputed 改成 paid，再試算 200|入帳一次且保留爭議；全退後隔離金流並建立可回覆的拒付工作項，不新增出款。|
|C-N01 / S16.3 G19|一般 paid、failed 皆隔離，無裁決入口|維持一般通知隔離，另以授權裁決區分 pending、won、lost。|
|C-E01 / S16.2 G20|查無回覆，503 且提交 2 次|無證明維持未知，僅查原鍵，復原工作台可交接查證。|
|C-E02 / S16.3 G21|reply_due_at 不支援，422|通知保存期限，測回讀、到期、無政策與角色拒絕。|
|C-E02 / S16.3 G22|無路由及工作項|同租戶清單、通知證據、回覆證據、結果歷程，依權限與期限顯示動作。|

## 7b9e1792 獨審退修與重跑

PR #660 前版 `7b9e1792e3009fa6b817717ee70b0b05700f60b1`，隔離 tree `5579c407ca5bc86a0a7a0bd10c15796753d677e2`。獨審原件位於 `.artifacts/ux5-refund-dev-5-review-7b9e1792/{README.md,test_rev7b9_regression.py}`。退修源於 UC-16-B 保留原服務。前輪 S1 的重判條件缺少發票範圍，且原先只處理首期轉接。

修補錨點 `ac199c3e5ef109f6f5e1aebe4aee65d69f18ed8d`，從本文固定基準重建 46 檔，tree `b2fe594d490caaad284be11d4cd3a031b55b7631`，補丁 SHA-256 `d878a350e40e293154e3823fd3633b976b307c2f6ae3bcb09f7e4fdae8148920`。外層 PR 最終 SHA 依同版 handoff。變更只在 refund-lifecycle.patch、payment-eligibility.md 與本紀錄。

|觸發與位置|前版實際結果|修補與驗證|
|---|---|---|
|T1／G9，首期所繫付款 lost，退回同合約另張續期發票的款項|首期由 active 變 eligible，condition_ref 被清掉。有另一筆有效首期收款或退續期重複款也受影響。|finance.refund_confirmed → longhao_platform/synthetic_projections.py 的 project_confirmed_refund。首期及續期共用 needs_replacement，在同租戶 M14 快照核對 invoice_id 才重判。首期狀態和原綁定均不變。窄測 3 pass。|
|T2／G9，續期重複收款，退回所繫款或退回唯一有效款|退晚款後 period_ref 空白，到期仍 eligible。保留款有未決拒付也失去綁定。若所繫款已 lost，退另一筆後仍繫 lost。|同函式逐發票行查 period_ref，限既有綁定失效或累計全退才沿用 M14 retained_invoice_payment。contracts_entitlements/ports.py 的 FakePaymentDirectory.set_period 依租戶及服務 ID 轉接或清除，移除原唯一呼叫的整批 clear_periods。退早、晚款皆如期 active，未決保留，僅剩 lost 清除。窄測 8 pass。|

續期初次入帳仍走 project_payment_condition → renewed_periods_paid，核對 paid、合約與價格。維持服務不重新走新收款入口。首期仍核對 received_refs 和 matches_payment。單筆 lost、先退後 lost 政策不變。無新增 API、事件、核心遷移、畫面或正式宿主變更。

### b2fe594d 實測

沿用下方 682de1ca 的雙樹指令，改 checkout 本節前版完整 SHA、原件目錄尾碼 7b9e1792、檔名 test_rev7b9_regression.py。一般 pytest 及文末 CSafeLoader 加速方式在前版均為 8 fail、3 pass，exit 1。以合成身分經 TestClient 新增續約、開票、入帳、拒付、退款及推進時鐘，查 M02 權益和付款綁定。新版補丁納入全部 11 案，其中首期有另一筆有效款時另要求原綁定不變。窄測用加速方式執行同檔 `-k t1`、`-k t2`，各在對應修正後執行。

- 在同 tree 暫存副本覆蓋回未修改的獨審原檔，11 pass。正式重建樹用補丁內版本，重建檢查 1 pass。退款模組沿用下方 239c71e6 的分組方式，改用 `split -n r/5`。99 個不同 node ID，按 aa 到 ae 分別 20、20、20、19、19 pass，共 98 pass。ad 另有 1 strict xfail，為 G2 終止未結負債，仍由 UX5-SUBSCRIPTION／LEDGER 接回。含 F1–F7、R1–R4、S1–S2 和 T1–T2，不重複加總。未另跑獨審全排列矩陣。
- 依 refund_candidate.py 的 --test 參數分程序使用加速方式，M14 70 pass、M04 付款資格 53 pass、退款 QA 24 pass、3 deselected。依「來源與再現」命令執行 S16 DOM 3 pass、舊送核及原意圖 23 pass、admin tsc 通過。
- `python3 tests/modules/refund/refund_candidate.py --postgres` 透過既有隔離夾具執行，M04 8 pass、31 deselected，LEDGER `bb38a1a7ae7a2daffb0cc474a15d70a9fc4ba204` 1 pass。沿用 lifecycle.sql，核對舊資料、注入寫入例外後回滾、重啟回讀核准證據、雙程序假通路提交次數 [0, 1] 與原鍵待查狀態。
- 重建樹 `python3 scripts/validate_contracts.py` 通過 14 模組、321 操作、627 schemas、76 事件、584 正例、597 反例。`python3 api/build_contracts.py` 後 `git diff --exit-code` 無差異，`git diff --cached --check` 通過，`git write-tree` 與重建結果一致。
- 文末第一條跨模組命令使用加速方式，20 pass、179 deselected。以上新版各組 exit 0，0 fail、0 skip。原始暫存輸出在 `/tmp/ux5rev-7b9e1792-$/` 的 before、red、t1、t2、original.log、parta?.log、replay.log、fin.log、aml.log、qa.log、cross.log、pg.log、dom.log、node.log、tsc.log、contracts.log、build.log。長期重跑以版本庫與上述命令為準。
- 同版 CI、Claude 獨審及合併由候選流程記錄。此分支無獨立 quick-checks，依 candidate-lifecycle.md 本機驗證後交審。文末母卡驗收邊界仍適用，未驗正式宿主、實機瀏覽器或真實供應端。

## 808786de 獨審退修與重跑

PR #660 上輪候選 `808786dea94cea036677d14b3b72d1774c9a22af`，重建 tree `239c71e6edbcbee39d4cd04a26a57e0c9d900384`。來源為 `.artifacts/ux5-refund-dev-5-review-808786de/{README.md,test_rev808_regression.py}`。R1 上輪只驗了未綁定的收款 lost，前表「只剩 lost」結論限該順序。這次用 M02 的 condition_ref 確認實際綁定，再指定哪筆 lost。

修補錨點 `d11d1bc5b77521484f7873f1d60f4ddba50971c0`，沿用固定基準，重建 tree `5579c407ca5bc86a0a7a0bd10c15796753d677e2`，44 檔，補丁 SHA-256 `3352741f76e7f0b5dbf47e7065c86200d5519ce1c889e32549353112bb2c6499`。本輪改動限補丁、payment-eligibility.md 和本紀錄，外層候選 SHA 由 PR 與 handoff 記錄。

|觸發與原始碼依據|舊版 HTTP 重現|修補範圍與窄測結果|
|---|---|---|
|S1／G9–10，longhao_platform/synthetic_projections.py 的 project_confirmed_refund|綁定款 lost，另一筆一次或兩次全退後仍 active、預收 0。三筆時仍繫 lost。|累計全退才重判。依 M14 同一快照的 capture_rank、refunded_on_payment 判斷現有綁定，沿用 retained_invoice_payment 和 M02 received_refs、matches_payment。兩種順序皆 eligible、0，有第三筆則轉接 paid。未決保留原綁定。單筆 lost、先退後 lost 政策未動。8 pass。|
|S2／G11、G13，finance_control/traceability.py 的 retained_capture 與 service.py 的 _retained_capture、_verify_terms|保留款先退 100，另一筆重複款全退試算 409 refund_allocation_exceeds_source。原探針讀不到 preview_sha256，加試直接斷言試算狀態亦失敗。|尚未確認且 consumes_balance 才算占用。已確認金額仍累計，排除全退。兩種先後均 active、預收 1042.86。核准前或出款前另有待核申請、未決拒付、lost 各回 409，假通路提交 0 次。8 pass。|

重跑沿用下節 682de1ca 的雙樹腳本，將 checkout SHA 換為本節舊版完整 SHA，目錄尾碼改成 808786de，檔名換成 test_rev808_regression.py。原探針舊版一般 pytest 與加速方式均 4 fail、4 pass（pytest exit 1）。另在覆蓋前從新樹複製擴充版同名檔到舊樹，以 `-k 's2_a_duplicate and True'` 取得直接試算錯誤，1 fail、15 deselected，exit 1。新版使用補丁內擴充版跑全套，原探針另在獨立副本重跑。窄測按 `-k s1`、`-k s2` 各分四組。

### 5579c407 實測

- 未修改的審查探針 8 pass。上方「來源與再現」的候選命令分組執行，非 PG pytest 套件用下方「歷史版本與測試」的 CSafeLoader 加速方式。退款模組收集 88 項，依下節方法改用 `split -n r/5` 與 mapfile，五組 18、18、17、17、17 pass，共 87 pass、1 strict xfail（G2），含前輪 F1–F7、R1–R4 及本輪 16 案。未跑獨審另附的全排列矩陣。
- S16 DOM 3 pass、舊前端 23 pass、admin tsc 通過。重建樹 `python3 scripts/validate_contracts.py` 通過 14 模組、321 操作、627 schemas、76 事件、584 正例與 597 反例。`python3 api/build_contracts.py` 後 `git diff --exit-code` 無差異。本輪未改 API、畫面或遷移。
- 重建檢查 1 pass，完整差異與 index 核對成功。依 refund_candidate.py 的 --test 參數，finance_control 70 pass、M04 付款資格 53 pass、退款 QA 24 pass、3 deselected。`python3 tests/modules/refund/refund_candidate.py --postgres` 使用既有隔離夾具與前述 LEDGER 版本。M04 組 8 pass、31 deselected，LEDGER 1 pass，驗 lifecycle.sql 舊資料回讀、故障回滾、重啟與雙程序互斥，未接正式宿主。
- 下方第一條跨模組命令 20 pass、179 deselected。上述新版檢查均 exit 0、0 skip。原始暫存輸出在 `/tmp/orch-48cfc17dea/tmp.yHdjvIBiof/` 的 before、priorfast、preview、s1.part*.log、s2.part*.log、original.log、refund.part*.log、pg.log、replay.log、fin.log、aml.log、qa.log、cross.log、dom.log、node.log、tsc.log、contracts.log、build.log。長期重跑依上述版本及命令。
- 本輪沿用文末驗收邊界。工作流無獨立 quick-checks，按 candidate-lifecycle.md 以本機驗證交審。新 SHA 的 CI、獨審與合併由原流程記錄。G2、正式宿主、瀏覽器原件及母卡兩項驗收仍由原責任方接回。

## 682de1ca 獨審退修與重跑

PR #660 前一候選 `682de1ca39f3b18ca037c688369d8a81033f91ae`，獨審原件 `.artifacts/ux5-refund-dev-5-review-682de1ca/{README.md,test_rev682_regression.py}`。先在原樹 `081fa493` 重現 6 fail、1 pass，exit 1。F2／F3 連續退修定位到兩處對「全退」和「有效收款」的不同判斷。修補限於原付款累計、保留來源、通知保存與核准出款鎖，不改單筆拒付損失政策。

修補錨點 `6d4c54f60b67801d02b2fa1e64083c3addfd0a80`，固定基準同上。完整重建 tree `239c71e6edbcbee39d4cd04a26a57e0c9d900384`，43 檔，補丁 SHA-256 `d3b3c067faf8af014649b7c233731e6c4532bcd28a609329b4946e1dede21506`。後續說明文件不影響重建內容。外層候選 SHA 見同版 handoff。

|觸發與接回點|前版 HTTP 重現|本版斷言|
|---|---|---|
|R1／G9–10，M14 traceability.capture_rank、retained_capture，M02 matches_payment|A 已 lost，退 B 後仍 active、預收 1142.86。三筆時轉接到 lost|只剩 lost 時為 eligible、0。未決對照仍 active、1142.86。三筆先選 paid，排除 lost 並優先於 open，再退最後有效款後為 eligible、0。|
|R2／G9–11，M14 retained_invoice_payment、service._retained_capture|100＋1100 分退後兩種順序預收皆 0，退服務綁定款時變 eligible|早、晚款各測一般與 duplicate_charge 尾款。以最後確認時間及每行累計未稅與稅額核對。另一筆仍 paid、active、1142.86，認列總額不變且無例外。|
|R3／G17–19，receive_payment_webhook、record_dispute、_verify_terms|先拒付再 paid，拒付清單空、可出款|pending、authorized 各測一案，拒付當下可見原事件且不提前入帳。paid 後可製單，核准 409，假通路提交 0。|
|R4／G21–22，receive_payment_webhook|後續期限較晚，通知當成重複且證據消失|保留原期限，supplements 另存事件、證據及新期限。同一事件重送回 duplicate，工作項不變。|

重跑用上方「來源與再現」命令，另以以下方式核對原探針。只覆蓋暫存副本中的測試。新版補丁內同名檔擴充至 11 案，正常重建直接執行即可。

```bash
out=$(mktemp -d)
git clone --shared --quiet --no-checkout . "$out/prior"
git -C "$out/prior" checkout --quiet --detach 682de1ca39f3b18ca037c688369d8a81033f91ae
t=tests/modules/refund
python3 "$out/prior/$t/refund_candidate.py" --output "$out/old"
python3 "$t/refund_candidate.py" --output "$out/new"
R="$(git rev-parse --path-format=absolute --git-common-dir)/../.artifacts/ux5-refund-dev-5-review-682de1ca"
for tree in old new; do
  cp "$R/test_rev682_regression.py" "$out/$tree/$t/"
  (cd "$out/$tree" && PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short "$t/test_rev682_regression.py")
done
```

### 239c71e6 實測

- 原探針 7 pass。舊版同時用一般 pytest 及下述加速方式重現，新版用加速方式。重建檢查 1 pass，`git diff --cached --check`、`git diff --exit-code`、`git write-tree` 核對成功。
- 非 PG 長測沿用下節的 CSafeLoader 及停用外掛自動載入。退款模組 `pytest --collect-only -q tests/modules/refund` 收集 72 個不同 node ID，以 `split -n r/4` 輪分後分程序執行。第一輪一組的「payment route」因空格拆詞未收集，exit 4。改用 `mapfile -t ids < "$file"` 及 `pytest -q --tb=short "${ids[@]}"` 重跑該組。四組依次 18、17、18、18 pass，共 71 pass、1 strict xfail（G2），含 F1–F7 及本輪 11 案。M14 70 pass、M04 付款資格 53 pass。
- `refund_candidate.py --postgres` 於隔離資料庫重跑 M04 8 pass、31 deselected，LEDGER 實驗 1 pass，驗證上述正式 repository 的故障回滾、重啟、兩程序互斥。沿用 lifecycle.sql 與 dispute JSON，未新增遷移。S16 DOM 3 pass、舊前端 23 pass、admin tsc 通過。重建樹 `python3 scripts/validate_contracts.py` 通過 14 模組、321 操作、627 schemas、76 事件、584 正例與 597 反例。`python3 api/build_contracts.py` 重建後無差異。
- 依 `refund_candidate.py --test` 的 QA 參數與下節第一條跨模組命令，退款 QA 24 pass、3 deselected，跨模組 20 pass、179 deselected。上述成功組別均 exit 0、0 skip。舊版反例與拆詞錯誤另列。原始輸出位於暫存目錄 `/tmp/orch-d3d4482582/tmp.3fJ0hoFPfW` 的 before、original.log、parta{a,c,d}.log、rerunab.log、fin.log、aml.log、qa.log、cross.log、pg.log、dom.log、node.log、tsc.log、contracts.log、build.log、replay.log。以本頁版本與命令為可重建證據。
- 本輪未改 UI、共用 API 或核心遷移。下方驗收邊界仍適用。分支工作流未設獨立 quick-checks，依 candidate-lifecycle.md 以本機檢查交審，完整 CI 仍須對應新 SHA。

## 261c5338 獨審退修與重跑

來源為 PR #660 的 `261c5338996ef716b95de27edd7eb099a75fc73c`、`.artifacts/ux5-refund-dev-5-review-261c5338/README.md`、同目錄三份 test_rev 探針。該版退款模組實測 43 pass、1 strict xfail，42 是更早版本。修補錨點 `b253a3dfa59956bb8bcba98565c9d06c363cdfce`，42 檔，重建 tree `081fa4935a9405f134f721c61c4670060ca501f1`，補丁 SHA-256 `436ddb70343f7840d8b9ff12a47f655de643c4e851bb5ef2ef0dcd832c723827`。S16.3 DOM 斷言在 `efe7fca79cfcddb68916633feff0e9c6995c06c7`。兩者後續文件提交不變更重建內容。

以下測試在重建樹 `tests/modules/refund/test_ux5_refund_subflow_behavior.py`，用組裝的 HTTP 入口，假通路只提供結果。舊版對照退出 1，13 fail、4 pass、40 deselected。第一輪草稿誤將送核中視作已扣款，且未區分試算和送件，已按單收款對照與正式送件入口修正後重跑。F5 的未核定 pending 留證斷言於對照後追加，舊版仍以政策核定後 can_reply 為失敗點。

|獨審與測試篩選|261c5338 正式入口|修補位置與要求|
|---|---|---|
|F1 notice_blocks|部分金額、錯交易均出款 202，整額正確拒絕|M14 receive_payment_webhook 先保存通知及鎖款。三案出款 409，通路 0 次，差異項標記待核對。|
|F2 balance_after|雙收款的保留款送件後預收為 0，單收款 1142.86|traceability.retained_invoice_payment 依已退金額判斷。兩組送核中 1142.86，確認後 1042.86，下次試算 200。會計預收與可用餘額分列，test_ux5_retained_payment 另驗全額待查可用仍為 0。|
|F3 service_after_return|拒付、部分送件或第三筆一般全退後變 eligible，第三筆重複退款送件 409|_retained_capture 及 project_confirmed_refund 續接 M02 matches_payment，原服務 active。三筆可逐筆退兩筆，最後一筆重複退回拒絕。部分送件沿用探針直接 POST，未主張未知時可再通過全額度試算。|
|F4 reference_ownership|同步、原鍵查詢都以同一回執再入帳，兩組不同回執正確|_execute_refund_once.finalize 與 receive_refund_webhook 共用 _available_receipt。衝突維持 reconciliation_required，0 分錄、0 確認事件。正常各入一次。|
|F5 policy_rebind|初始空設定、舊政策換版均不能回覆|list_disputes 依現行配置顯示，record_dispute 以授權、版本及證據重綁。保留 policy_history，驗 reply、pending、won、lost。|
|F6 supplement_deadline|新事件補期限仍不能回覆|保留首則通知和補件證據、更新版本及期限，回覆成功。|
|F7 post_refund|已全退通知隔離後 0 工作項|隔離金流，拒付清單列回執，回覆及裁決後仍 refunded，通路和帳務各一次。DisputeQueue 顯示差異、補件及退款回執。|

以下命令從兩個獨立目錄重跑，僅將測試移入舊樹。測試中未核定政策下的 pending 在舊版即遭拒絕，如要重現核定後的失敗點，可先略過該筆 pending 斷言。

```bash
out=$(mktemp -d)
git clone --shared --quiet --no-checkout . "$out/prior"
git -C "$out/prior" checkout --quiet --detach 261c5338996ef716b95de27edd7eb099a75fc73c
python3 "$out/prior/tests/modules/refund/refund_candidate.py" --output "$out/old"
python3 tests/modules/refund/refund_candidate.py --output "$out/new"
f=tests/modules/refund/test_ux5_refund_subflow_behavior.py
cp "$out/new/$f" "$out/old/$f"
for tree in old new; do
  (cd "$out/$tree" && PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short "$f" -k 'notice_blocks or balance_after or service_after_return or reference_ownership or policy_rebind or supplement_deadline or post_refund')
done
```

### 081fa493 重建樹實測

- 上方命令與下節的 pytest 加速方式。固定基準 36 項，15 pass、21 SpecGap fail，exit 1。第一次修正後，保留款 17 pass、F2/F3 共 4 pass、2 fail。追到 M02 的已付判斷及探針使用無試算的送件入口後，F3 四種情境重跑通過。F4 含既有 webhook 測試 5 pass，F1/F5/F6/F7 七項通過。最終 F5 補未設政策的結果留存，移回舊樹再跑兩案均失敗，一案沒有 results，另一案 can_reply 仍為 false。
- 重建檢查 1 pass，M14 70 pass，M04 付款資格 53 pass，S16 DOM 3 pass，舊送核及原意圖 23 pass，admin tsc、git diff --cached --check、python3 scripts/validate_contracts.py、python3 api/build_contracts.py 與 git diff --exit-code 通過，exit 0。契約計數 14 模組、321 操作、627 schemas、76 事件、584 正例及 597 反例。此輪僅補拒付 JSON 與清單顯示，沿用 lifecycle.sql，未改共享遷移。
- `--postgres` exit 0，M04 8 pass、31 deselected，M14 1 pass，0 skip。沿下節 LEDGER 版驗證故障回滾、重啟後原鍵與核准沿革、雙程序提交次數 [0, 1]。另以審查探針 ledger_dispute_probe.py 的暫存副本加測，在已全退原款關閉政策接通知、補期限、按 d1 記錄回覆，各步重連讀取，付款仍 refunded、回覆 answered、回執 rr1、舊版空值和新版本 d1 皆保存，1 pass。這次額外探測使用同一 LEDGER 實驗環境，未列入標準 --postgres 計數。

- 同樹退款模組 61 項，60 pass、1 strict xfail（G2），新增 17 項全過。退款 QA 24 pass、3 deselected，跨模組 20 pass、179 deselected，三組 exit 0、0 fail、0 skip。使用下方跨模組第一條命令及 refund_candidate.py 的 --test 各組參數，分程序執行。原始暫存輸出在本機 `/tmp/ref5-261c-882/` 的 base.log、old、oldpolicy、refund、fin、aml、qa、cross、pg、extra、dom、node、tsc、contracts、build、replay。重建與重跑以版本庫命令為準。

## 歷史版本與測試

各次回歸範圍有重疊，不加總為通過數。實測用 Python 3.12 及專案 .venv。較長的非 PG 測試使用 `yaml.SafeLoader=yaml.CSafeLoader` 後呼叫 `pytest.main(["--tb=short", "-q", *args])`，最後一輪設 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`。上方 CLI 以一般 pytest 啟動，各模組分程序避免 conftest 名稱衝突。

- `47297d7784e9623e95962ec0c582f0bfae58cfda` 重建後，退款模組 42 pass、1 strict xfail（G2），退款 QA 24 pass、3 deselected，finance_control 70 pass。舊送核、原意圖兩組 Node 共 23 pass，admin tsc exit 0。
- 同版以下跨模組命令 16 pass、4 fail、179 deselected。三案各自的全額退款仍顯示 paid，原因為測試共用同一 synthetic-original，第二張退款單的回覆依規則被隔離。修正合成提供者，收據附原案 ID。另一案在查詢中收到簽驗失敗通知，實際 failed，舊測試要求 reconciliation_required。現明訂晚到的未知結果不得重開失敗案，仍檢查無第二次提交、舊版 412、重讀回覆與交接。
- `b9292f7344aa4d7e29e4bd11ebc8b49159ecb875` 與最終補丁僅差上述競態測試。兩組復原測試篩選 refund 共 4 pass、65 deselected。退款增量 6 pass、38 deselected，涵蓋錯案收據、重複收款及對帳來源、失敗後本人替代方式與權限。finance_control 70 pass。付款資格 53 pass。重建樹 `python3 scripts/validate_contracts.py` 通過 14 模組、321 操作、627 schemas、76 事件契約、584 正例及 597 反例。提案新增路由仍需共用契約管理者審查。
- `b9292f73` 的 `--postgres` exit 0。M04 共 8 pass、31 deselected，含一筆記憶體對照，涵蓋父子關聯重啟、舊資料不推測、RLS、缺權限拒絕與寫入故障回滾。另在上記 #589 版本以實際 M14 repository 及 PostgreSQL 16 跑 ledger_probe.py，1 pass。舊案套用 lifecycle.sql 後切換兩個資料類別，資格提供者回傳合成已核准，交易在寫完收據後注入例外，回讀仍為舊版。重試可成功且冪等，強制重啟後核准版本和證據保留。兩個 fork 程序同版送出，假提供者提交次數排序為 [0, 1]。再重啟可讀原鍵及 reconciliation_required。這兩個實驗分別驗 M04 與 M14，未啟動跨服務正式宿主。
- `c78eb8ee` 重建測試 1 pass、S16 三項 3 pass、復原競態與未知重查 2 pass、11 deselected。四筆舊失敗均已分組重跑通過，沒有再跑全部 20 筆。上述成功命令 exit 0，基準及四筆失敗那一輪 pytest exit 1。Python 警告為遙測及 TestClient 相依棄用提示。
- 外層原工作區 `scripts/check_public_repository.py` 因既有未追蹤 apps/admin/node_modules 絕對連結拒絕。保留該連結，不納入交付。以乾淨的 git clone 核對交審內容。

重建樹中跨模組及增量命令如下。

```bash
python3 -m pytest -q tests/modules/recovery/test_ux5_{command_recovery,ops_subflow_behavior,resolution,remaining_gap_fix}.py qa/test_ux_v4_{analytics,recovery}.py tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k 'refund or a_new_result_of_the_original'
python3 -m pytest -q tests/modules/recovery/test_ux5_{resolution,ops_subflow_behavior}.py -k refund
python3 -m pytest -q tests/modules/recovery/test_ux5_remaining_gap_fix.py -k 'signed_failure_wins or unresolved_retry'
python3 -m pytest -q tests/modules/refund -k 'receipt_of_another or settled_invoice_is_flagged or verified_return or failed_refund_has or refusal_names or second_charge or the_same_amount_waits'
```

## 驗收邊界

S16.1 操作員選取收據、覆核者不能製單。S16.2 畫面綁定版本與證據且只送一次，未知結果唯讀，另由復原入口查證。S16.3 回覆綁定通知與版本，無權者沒有回覆動作。前端以 Vite 與 JSDOM 執行，合成 HTTP 回應。VM 禁止啟動產品、瀏覽器預覽服務或 Playwright。尚無 Chrome、Edge 實機畫面、鍵盤、視覺版面及對真實後端的瀏覽器紀錄。需於授權環境將同版重建樹接入 S16.1–3 驗收流程，執行原卡瀏覽器矩陣，直接跑未套用補丁的分支不會驗到候選。

同版 CI、Claude 獨立審查、合併與正式宿主接回由既有流程記錄。未知金額政策、外部提供者驗證、拒付損失與會計政策詳見付款資格提案。保留 UX5-REFUND 的 operational_acceptance_sha 和 ux_v5_acceptance_report 給母卡驗收。

## PR #660 同步後重驗（2026-12-28）

舊候選 `2f89d0abf6ec647911f2e63e6151fd9151ff2f9f`、generation `23589e9f9b7947229ebb8f43808c9720` 的 Claude 通過紀錄保留於主庫 `.artifacts/ux5-refund-dev-5-review-2f89d0ab/README.md`。同首期多發票及保留款後續 lost 仍依該紀錄交母卡與 LEDGER 釐清。舊 [CI 失敗收據](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52099435958/job/161096647432) 的 analytics 單例在合併後以 `PYTHONPATH=.:apps/api/src PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest -q tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering` 重跑 1 pass。正常合併 dev `2a3368bcf5ddd06321de397378f39c1f663351a5`（含 `a3738cf1d39b7f32742c4e476238ffb0b3c0000b`）產生 `98ec366428998be44e49fc4f7b81ca3f7dfc31c4`，未另改 analytics 或退款補丁。

合併版跑上方 S16 Node 命令在載入畫面前 exit 1。#619 的 OpportunityScreen、OpportunityRoute 及 SalesFunnel 與退款共用 operations.tsx，原輸出 c2ca98db 與整合後 905fb8a7 不同。以空目錄重播相反順序核對兩個輸出，從工作樹根執行：

```bash
f=apps/admin/src/screens/operations.tsx
d=$(mktemp -d)
p="$PWD/database/proposals/ux-v5/refund/refund-lifecycle.patch"
git archive 423b9079 "$f" | tar -x -C "$d"
git diff 423b9079 98ec3664 -- "$f" > "$d/crm.diff"
(cd "$d" && git apply --include="$f" "$p" && git hash-object "$f" &&
 git apply crm.diff && git hash-object "$f")
```

`714772ea6bfbca2f594ccb134f30a9bea9280ae4` 的 Node 測試只對該檔、指定補丁輸出及指定 HEAD 來源核對整合結果。一般與 `git clone --depth=1 --no-local` 副本（連結 admin 相依）各 3 pass。只在暫存淺副本把補丁 c2ca98db…ff9 末碼改成 8，原命令如期在該檔 exit 1。S16.1–3 角色限制、送出契約與未知唯讀為 DOM 結果，未取得隔離樹 1440×900 瀏覽器原件。

上方來源與再現命令分組執行，非 PG 業務套件沿用「歷史版本與測試」的 CSafeLoader 與停用外掛方式。合併版及測試修正版重建同一 tree `b2fe594d490caaad284be11d4cd3a031b55b7631`，補丁 SHA-256 `d878a350e40e293154e3823fd3633b976b307c2f6ae3bcb09f7e4fdae8148920`。本機原始輸出在 `/tmp/refund660-0DUiE5/`，以下成功組 exit 0，無 skip。

- before.log 固定基準 15 pass、21 SpecGap fail，exit 1。rebuild.log 1 pass。refund.log 整套 98 pass、1 strict xfail（G2），涵蓋前表 UC-16-A/B/C、未知防重、拒付互斥、收入與服務保留及歷輪退修。finance.log 70 pass，aml.log 53 pass（含跨付款及送出重查），qa.log 24 pass、3 deselected，cross.log 依歷史版本第一條跨模組命令 20 pass、179 deselected。
- pg.log 以原 --postgres 命令跑 M04 8 pass、31 deselected，LEDGER 1 pass。PG16 核對遷移前後原案、寫入例外回滾、強制重啟回讀核准版本與證據、兩程序送出次數 [0,1]、再次重啟保留未知狀態及原鍵。隔離實驗使用假通路，LEDGER 探針注入資格結果。
- node.log 舊前端 23 pass，tsc.log 通過。contracts.log 與 build.log 依 b2fe594d 實測命令通過 14 模組、321 操作、627 schemas、76 事件、584 正例、597 反例，重新產生無差異，git diff --cached --check 及 write-tree 通過。其餘收據為 analytics、dom、domfixed、shallow、tampered 各 .log。
- 新候選完整 SHA 以本節文件提交後的 PR head 與 handoff 為準。舊審查及舊 CI 不沿用。此版 ci.yml 無獨立 quick-checks，新獨審、CI、合併與母卡驗收仍分開記錄。

## PR #660 獨審 d43ce0a8 退修（U1–U3）

來源為 `.artifacts/ux5-refund-dev-5-review-d43ce0a8/README.md`，舊版 `d43ce0a81c1d957dec34825b53fbbb5f7c640e93`、代次 `90dd389309cc481f818c57c89fe9553b`。沿用固定基準 `423b9079a68d6175e3a73fc34d47acb5d93732ae`。修補錨點 `52ddb75562a1011980635dc68f8a23a73985af88` 與 `2a23bede21962ef08bdb1917f4125980faa96871`，交審 SHA 見同版 handoff。重建 46 檔，tree `b603dde7536d012b7cd3062b2321af9fe836a6f1`，補丁 SHA-256 `5ec5e3269009bf1fb2d5023bca74ad5f26589151e5865c0a51ca4587a120b61c`。下列收據在 worker 的 `/tmp/ux5d5-d43c/`，重跑用本文「來源與再現」命令。

| 項目 | 正式入口與修改 | 舊版 → 修正版與證據 |
| --- | --- | --- |
| U1 在途雙送、草稿與確認 | `finance.tsx` 的 RefundDetails 移除重複的 FinanceCommandForm。RefundApproval 依案號及版本用 shell 的 useDraft，換人由 shell 換 store。三種決定共用 confirmImpact、同步鎖與單一 POST，確認取消不進 busy。 | `probe-before` exit 1，2 個 form。`full` exit 0，單一表單及證據欄、證據必填、核准後未知唯讀、If-Match、冪等鍵與三種決定 payload。`legacy` exit 0，17 項在途及切案測試加 6 項原意圖測試。隔離診斷只同步按鈕文字並注入同意確認，取消與重試由未修改的 foundation 正式畫面測試覆蓋。 |
| U2 共享 operations.tsx 漂移 | `ux5-refund-candidate.test.mjs` 先核對整份補丁摘要。該輪曾允許淺複製改套 HEAD，已由下節 DEV-FIX 取代。舊 RefundScreen 移除斷言保留。 | `shbefore` exit 1，無關註解造成 blob 不符。新測試 `full`、`shafter`、`shfinal` 各 5 pass，exit 0。淺副本補丁末尾加 `# tamper` 後 `tamper` exit 1，命中 refund proposal integrity。 |
| U3 拒付升版 | DisputeQueue 的表單 key 含付款及版本，draftKey 另含通知 ID。 | `probe-before` 舊欄位仍有 proof-for-dispute-1。新版 S16.3 重查等新證據出現，v3→v4 欄位清空，再輸入後以 v4 回覆。無權限者無按鈕。 |

淺複製重現於舊版與新錨點各執行一次，從已裝相依的 checkout 執行下列命令。最後一步預期失敗。

```bash
copy=$(mktemp -d)
git clone --depth=1 --no-local . "$copy"
ln -s "$(realpath apps/admin/node_modules)" "$copy/apps/admin/node_modules"
cd "$copy"
echo '// unrelated' >>apps/admin/src/screens/operations.tsx
git commit -am unrelated
node --test tests/modules/refund/ux5-refund-candidate.test.mjs
echo '# tamper' >>database/proposals/ux-v5/refund/refund-lifecycle.patch
node --test tests/modules/refund/ux5-refund-candidate.test.mjs
```

Node 22.23.5 在新舊重建根目錄跑 `npm run build --prefix apps/admin && node --test apps/admin/tests/foundation.test.mjs`，`before` 107 pass、2 fail（第 5、6 案）、1 skip，exit 1。新版 `fbuild`、`fafter` exit 0，109 pass、0 fail、1 skip。VM 禁啟 Chrome 與測試伺服器，未驗重建樹實機版面或截圖。`python3 -m pytest -q tests/modules/refund/test_ux5_refund_candidate.py`（專案 .venv）1 pass，`py` exit 0。重建樹 `git diff --cached --check` 通過。

與前輪 tree `b2fe594d490caaad284be11d4cd3a031b55b7631` 比對，隔離差異僅 RefundApproval.tsx、finance.tsx、ux5-refund-approval-inflight.test.mjs。API、事件、SQL、後端與 PG 夾具無變更，本輪未重跑整套後端或 PG16，歷史結果見前節。G2、正式宿主、政策、母卡 UX5-REFUND 的 operational_acceptance_sha 與 ux_v5_acceptance_report 保留原接回位置與驗收責任。新候選獨審與 CI 由同版 lifecycle 記錄。

## DEV-FIX-8EEC1887D0A0D0D6 釘選畫面重建

接回 UX4-UAT-DEV-9 的 `.github/workflows/ci.yml:125–128,299–305`。ux5-uat 預設淺取且不保留憑證，DOM 命令收錄本測試。原卡候選與外部驗收不變。以下為 Node 22.23.5、Git 2.43.0 的本機結果，舊版 `04403c090d633c0a865cdd1f23fa7d3928461351`，實作錨點 `ac55dd9e22067f01b23bc18227fddddacdf4bb20`。最終候選依 PR head 與 handoff，Claude 獨審和必要 CI 另由同版 lifecycle 記錄。

舊版深度 1 缺少基準，`hasBase` 選用已漂移的 HEAD，且七檔核對受條件限制。修正前 TAP 節錄（exit 1）如下。

```text
# error: patch failed: apps/admin/src/screens/finance.tsx:9
# error: apps/admin/src/screens/finance.tsx: patch does not apply
# Error: Command failed: git apply --include=apps/admin/** --whitespace=error
# fail 1
# skipped 0
```

| 驗收情境 | ux5-refund-candidate.test.mjs 實際路徑 | 結果與證據 |
| --- | --- | --- |
| 完整／深度 1 | cat-file 只選來源（本庫或 origin）。暫存庫 fetch 指定 SHA，驗 FETCH_HEAD 與上列 tree，固定 archive 上列 base | full.tap、shallow.tap 各 exit 0，5 pass、0 fail、0 skip、0 todo。另以舊淺副本換新測試、origin 指向本專案公開 GitHub HTTPS、GIT_CONFIG_GLOBAL=/dev/null，5 pass、0 skip |
| 補丁與七檔 | 先驗 SHA-256 `5ec5e3269009bf1fb2d5023bca74ad5f26589151e5865c0a51ca4587a120b61c`，套用後無條件對照補丁 index 的 blob | 兩份 trace 各 7 次 hash-object，RefundDraft、TraceDetails、finance/api、RefundApproval、finance_control/types、finance、operations 全符 |
| 來源不可用／補丁追加文字 | fetch 失敗／摘要不符（先於 fetch） | missing.tap、tamper.tap 各 exit 1、1 fail、0 skip，分別為 cannot fetch pinned refund baseline 與 refund proposal integrity |
| 原庫隔離 | git init、fetch、apply 與 hash-object 在 tmp，移除繼承的庫與索引路徑 | 來源工作樹與兩副本 pre/post diff 均 exit 0。HEAD、index 摘要、淺層旗標、shallow 摘要與物件統計不變，兩副本分別維持完整與淺層 |
| 範圍 | 僅本文件與同名 Node 測試 | 原五案與 RefundScreen 斷言保留。未改產品、補丁、CI、契約或 migration。未跑瀏覽器、PG 或外部驗收。缺本地基準時需 origin 可供應該 SHA |

從具完整歷史及 admin 相依的候選執行 Bash，輸出在 `$d`。負例只動一次性副本。

```bash
set -eu
d=$(mktemp -d)
f=tests/modules/refund/ux5-refund-candidate.test.mjs
old=04403c090d633c0a865cdd1f23fa7d3928461351
git init -q "$d/old"
git -C "$d/old" fetch -q --depth=1 "$PWD" "$old"
git -C "$d/old" checkout -q --detach FETCH_HEAD
ln -s "$(realpath apps/admin/node_modules)" "$d/old/apps/admin/node_modules"
negative() {
  if node --test "$f" > "$d/$1.tap" 2>&1; then return 1; else test "$?" = 1; fi
  grep -F "$2" "$d/$1.tap"
  grep -Fx '# skipped 0' "$d/$1.tap"
}
(cd "$d/old" && negative before 'patch failed: apps/admin/src/screens/finance.tsx:9')
snap() {
  git rev-parse HEAD --is-shallow-repository
  sha256sum "$(git rev-parse --git-path index)"
  shallow=$(git rev-parse --git-path shallow)
  if test -f "$shallow"; then sha256sum "$shallow"; fi
  git count-objects -v
}
snap > "$d/source.pre"
for mode in full shallow; do
  opt=()
  if test "$mode" = shallow; then opt=(--depth=1); fi
  git clone -q --no-local "${opt[@]}" . "$d/$mode"
  ln -s "$(realpath apps/admin/node_modules)" "$d/$mode/apps/admin/node_modules"
  (
    cd "$d/$mode"
    snap > "$d/$mode.pre"
    GIT_TRACE="$d/$mode.trace" node --test "$f" > "$d/$mode.tap" 2>&1
    tail -9 "$d/$mode.tap"
    test "$(grep -c 'built-in: git hash-object' "$d/$mode.trace")" = 7
    snap | diff "$d/$mode.pre" -
  )
done
(
  cd "$d/shallow"
  git remote set-url origin "$d/missing"
  negative missing 'cannot fetch pinned refund baseline 423b9079a68d6175e3a73fc34d47acb5d93732ae'
  echo '# tamper' >> database/proposals/ux-v5/refund/refund-lifecycle.patch
  negative tamper 'refund proposal integrity'
  snap | diff "$d/shallow.pre" -
)
snap | diff "$d/source.pre" -
```

### ux5-uat 的 Node 測試盤點

在 #696 的合併版 `df717454337b25874f9256b0a460cfa8ff92fc21` 按 CI 第 299–302 行展開 143 個入口。以下 Bash 列出每檔命中或未命中，供同步 dev 後重查。這是靜態盤點，未執行整套 UAT。

```bash
files=(apps/admin/tests/*.test.mjs apps/admin/tests/{workbench-return-focus,recovery-return-focus,research-revision-validation}.mjs tests/modules/*/ux5-*.test.mjs)
pattern='\bgit\b|\bHEAD\b|\barchive\b|cat-file|is-shallow-repository'
grep -El "$pattern" "${files[@]}"
grep -EL "$pattern" "${files[@]}"
```

| 命中檔案 | 用途與淺層 checkout 判斷 |
| --- | --- |
| `apps/admin/tests/catalog-layout.test.mjs:32` | HEAD 標記診斷與截圖路徑，不讀歷史。 |
| `apps/admin/tests/compliance-usage.test.mjs:736` | HEAD 標記視窗量測與截圖，不讀歷史。 |
| `apps/admin/tests/opportunity-layout.test.mjs:20` | 有 UX5_SHA 時比對當前 HEAD，不讀歷史。 |
| `tests/modules/aml_cft/ux5-filing-workbench.test.mjs:581` | 證據輸出前核對 HEAD 與 UX5_SHA，不讀歷史。 |
| `tests/modules/analytics/ux5-period-comparison.test.mjs:508` | 證據輸出前核對 HEAD 與 UX5_SHA，不讀歷史。 |
| `tests/modules/report_signature/ux5-sign-screen-host.test.mjs:24–54` | 複製隨庫的 sign-screen-host.before.tsx 至暫存副本再 git apply，無須舊提交。 |
| `tests/modules/refund/ux5-refund-candidate.test.mjs` | 唯一須取歷史提交的入口。舊行 22、27–40 的 HEAD 退路已移除，缺件時按上表取得固定版或失敗。 |

其餘 136 檔未命中。另以 `git grep -nE 'archive|cat-file|is-shallow-repository|checkout|HEAD' -- tests apps/admin/tests tools` 擴查。下列檔案在上述 Node 清單之外，未修改。

- `tests/diagnostics/ux5-acceptance-host-patch.test.mjs:26`、`tests/diagnostics/ux5-sales-row-host-patch.test.mjs:17`、`tests/diagnostics/test_ux5_bonus_complete_flow.py:22`、`tests/diagnostics/test_ux5_governance_events_patch.py:65` 直接 archive 固定版。
- `tests/diagnostics/test_ux5_payables_contracts_patch.py:63–65`、`tests/modules/refund/refund_candidate.py:26–27,53–54` 在副本 checkout 指定提交。`tools/ux4-uat-operations-windows/run_operations.py:1054–1056` 淺層時拒絕略過檢查，未替換重建基準。

### #696 同步 #692 後的逐項複驗

從 `f8b97abcba7bae21aa2c34558159f4f5ac1f529b` 普通合併 dev `640649903569935fa3451967f363dddb0c3f2010`，得到 `df717454337b25874f9256b0a460cfa8ff92fc21`。以 `git merge-base --is-ancestor` 核對 dev（exit 0）。`git rev-parse HEAD:tests/modules/refund/ux5-refund-candidate.test.mjs origin/dev:tests/modules/refund/ux5-refund-candidate.test.mjs` 兩者均為 `f63017c820089142751616409ccd9adbaace5c5e`，與 #692 最終 head 相同。相對 dev 僅本文件有差異。

- #692 舊版 `483c93246d73a1cf0aeacc69bf93283753849e60` 的 [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52318781277/job/161807866281) 曾在 finance.tsx:9 失敗。最終 head `639bb8a5ec6aa7efaab7a5d53ebc6682585a5134` 的 [完整檢查 52358703905](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52358703905) 成功，6 個 job 成功、0 失敗、quick-checks 略過。[ux5-uat 161944796219](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52358703905/job/161944796219) 成功，DOM TAP 3750 pass、0 fail、0 skip、0 todo。查核命令為 `gh run view 52358703905 --json headSha,conclusion,jobs` 及 `gh run view 52358703905 --job 161944796219 --log`。
- 在合併版執行上方 Bash（本機 origin，整段 exit 0）。舊淺副本重現上列 finance.tsx:9 錯誤。基準不可得、補丁末尾追加文字分別命中上表錯誤。三次各 0 pass、1 fail、0 skip、exit 1。完整與 depth=1 各 5 pass、0 fail、0 skip、exit 0，涵蓋 S16.1 收據選取與角色限制、S16.2 單次送出與未知狀態唯讀、補件確認、拒絕確認、S16.3 通知版本與回覆權限。兩份 trace 各 7 次 hash-object，補丁摘要及固定 tree 斷言均通過。來源、完整、淺層三處 snap 比對均 exit 0，淺層旗標依序維持 false、false、true。
- `python3 -m pytest -q tests/modules/refund/test_ux5_refund_candidate.py` 為 1 pass、0 fail、0 skip、exit 0。#696 新候選的獨審與完整 CI 結果尚未知，依同 SHA 記錄。合入後由 UX4-UAT-DEV-9 接回 ux5-uat 及原外部驗收。

### 歷史提交依賴擴查

合併版以 `git ls-files '*.mjs' '*.test.js' '*.test.ts'` 列出 209 檔，再用 `git grep -lE '\bgit\b' -- '*.mjs' '*.test.js' '*.test.ts'` 命中 15 檔。上表 7 檔中僅退款直接讀歷史。其餘 8 檔逐檔核對如下。

| 入口 | Git 用途及缺少歷史時的影響 |
| --- | --- |
| `tests/diagnostics/ux5-acceptance-host-patch.test.mjs:26` | archive `593d15abe76e1d1dad681184af57789ed136bd7f` 的 admin 與原測試。缺物件即失敗，沒有補取。 |
| `tests/diagnostics/ux5-sales-row-host-patch.test.mjs:17` | archive 同一固定提交的 admin 原始碼、套件清單與原測試。缺物件即失敗，沒有補取。 |
| `tests/diagnostics/ux5-catalog-screen-host-patch.test.mjs:26` | 在副本 git apply，無歷史依賴。 |
| `tests/diagnostics/ux5-payout-batch-host-patch.test.mjs:33,51` | hash-object 核對檔案後 git apply，固定值是 blob，無須舊提交。 |
| `tests/diagnostics/ux5-subscription-load-recovery.mjs:226` | 只記錄 HEAD。 |
| `tools/ux4-uat-operations-uc08-14/test_operations.mjs:617–650` | 暫存庫自行建立 A、B 等提交，不依賴來源庫歷史。 |
| `tools/ux4-uat-operations-windows/test_operations.mjs:490–561` | 在測試庫建提交及 checkout 自建版本，不依賴來源庫歷史。 |
| `tools/ux5-foundation-windows/acceptance.mjs:908` | 記錄 HEAD 與工作樹狀態。 |

兩個直接 archive 的診斷檔均未列入上述 ux5-uat 指令，其他執行環境的歷史深度未知。此處只做靜態盤點，未改動或執行這些診斷。
