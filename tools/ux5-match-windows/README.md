# UX5-MATCH-DEV-25｜UC-03 與 S03.1、S03.2 收證工具

原卡：`UX5-MATCH`（保留原交付、產品候選與外部驗收）。本卡僅調整本目錄五檔與 `.github/workflows/ux5-match-windows.yml`，不修改產品程式、API／事件契約、既有測試、`ci.yml` 或原卡狀態。兩項 `required_acceptance`（`operational_acceptance_sha`、`ux_v5_acceptance_report`）由原卡依本卡產出之同版原件自行登錄，本工具不代填。

## 固定版本與設計基線

- 受測產品（`PRODUCT_SHA`）：`ec5beb8e535639738e1f5df523523993758eb2ae`（PR #756 合併版）
- 停售接合產品（`CATALOG_SHA`）：`ec5beb8e535639738e1f5df523523993758eb2ae`（與產品同版）
- 設計基線：`440793a2` 之 `docs/ux-v5/text/UC_03.txt`、`S03_1.txt`、`S03_2.txt`
- 租戶 ID：`3e624789-e990-5c6b-bf39-82de2afce2c8`
- 瀏覽器工具版本（`TOOL_SHA`）：執行時之 PR head 完整 40 碼 SHA（與 `PRODUCT_SHA`、`CATALOG_SHA` 分開核對且不得相同）

## 與既有 S03.1 覆蓋範圍的對照

- `tests/e2e/ux5_uat/matching.mjs` 與 `.github/workflows/ux5-uat-edge-windows.yml`（皆不修改）涵蓋 S03.1 三寬查詢、重評條件及權限隔離。
- 本工具沿用 `tests/e2e/ux5_uat/run.py` 的合成環境啟動方式（`MatchingWorld`、`seeded_workbench`）與 `.github/workflows/ux5-audit-browser.yml` 的雙 checkout／console SHA-256 驗證模式，擴充涵蓋三條子流程（`UC-03-A`／`B`／`C`）正常與六個例外、八個專屬狀態（`S03.1` 四種、`S03.2` 四種）、權限撤銷與未知結果原鍵重播、Linux PG16 營運回歸，以及 `固定 M` 停售接合重驗。
- 每個 Windows 瀏覽器（`chrome`、`msedge`）各自在 `1440×900`、`zh-TW`、`Asia/Taipei`、`zh-Hant` 單輪收齊；不拼接不同輪次或不同瀏覽器之原圖。

## 收證清單（19 列，機器可讀）

下表為 `run_match.py:parse_manifest` 唯一讀取之清單。欄位依序為：列、階段、角色、入口與操作、終態、必要畫面斷言（以 `,` 分隔）。每列按實際拍攝順序逐張比對，重複的文字各需一張獨立編號的原圖。階段由第 1 階段起依序執行；會撤銷權限與注入回應遺失的 `phase_8_recovery_unknown` 排在最後。

|列|階段|角色|入口與操作|終態|必要畫面斷言|
|---|---|---|---|---|---|
|S03.1-eligible|phase_1_eligible|適合度審查員|客戶 360「開啟適合度評估」及申請「查看評估」分別自動帶入，改查乙、帶回甲後重查，再按「重新評估」|顯示有合資格組合與比較表|`開啟適合度評估,原案客戶,客戶 ID 與原案不符。,查看評估,原案客戶,客戶 ID 與原案不符。,符合資格,模型組合比較,尚無新資料、新規則或核定重評事件，暫不需重新評估。`|
|UC-03-A-N01|phase_1_eligible|適合度審查員、業務|按「查看可申辦服務」、開抽屜核對依據、切 `sales` 至客戶 360 查可申辦服務|篩出合資格組合；抽屜列原因與版本；業務唯讀且無原因|`僅列出符合資格且目前可訂閱的組合。最終選擇由會員在網站決定，選擇時會再次驗證。,符合資格 · 符合該次評估規則,適合度釐清與重大變動處理,有可申辦的既有組合,最終選擇由會員在網站決定，業務不能解除限制。`|
|AUTH-DENIED|phase_1_eligible|業務|在評估頁切至 `sales`|回 403 且清除原客戶資料與匹配操作|`此評估不存在或不在你的授權範圍。`|
|S03.1-stale|phase_5_impact|適合度審查員|提高 model-b 風險，重讀前零寫入，重讀後啟用重評|顯示結果已過期且不可供新申辦|`結果已過期,此結果不可供新申辦，請先核對目前評估。`|
|UC-03-A-E01|phase_1_eligible|適合度審查員|只停新售後重查、篩選、核對歷史並開抽屜核對 `model-a` 與 `model-b`，驗證舊選配失效與會員重選 model-b|`model-a` 仍合資格但不可訂閱且 stale=false，`model-b` 畫面與 API 皆保留合資格；舊選配 `handoff_id` 失效（結帳 409 `match_handoff_unavailable`、重選 409 `matching_selection_ineligible`）|`目前不可訂閱,平衡模型,model-b,符合資格 · 符合該次評估規則`|
|S03.2-clarifiable|phase_2_missing_data|適合度審查員|評估缺投資期限／流動需求後開 S03.2 抽屜|顯示「可釐清」且並列模型要求與客戶未答|`可釐清,投資期限：要求 至少 12 個月／客戶 尚未回答`|
|UC-03-A-E02|phase_2_missing_data|適合度審查員|開抽屜核對缺件後按「請求釐清」，補件後重整舊案受阻，從 360 選新版按「重新評估」|先標待釐清與已登記釐清，取得資料後重評為符合資格|`需釐清 · 客戶尚未提供投資期限,已登記釐清。,目前匹配結果與原案評估不符，無法送出。,開啟適合度評估,原案客戶,符合資格`|
|S03.1-no_match|phase_3_no_match|適合度審查員|3 個月期限不符 12 個月要求，查詢評估與統計|顯示無匹配標題與無匹配原因分布|`目前無可提供的合適組合,無匹配原因 投資期限短於模型要求 1 人`|
|S03.2-rule_conflict|phase_3_no_match|適合度審查員|S03.2 送出 `explain` 判斷後重讀|硬性限制未解除，顯示「判斷與規則衝突」|`判斷與規則衝突`|
|UC-03-B-E01|phase_3_no_match|適合度審查員|S03.2 送出 `propose_rule_review` 判斷|保存規則檢討需求，規則結論不變|`已保存：提出產品或規則檢討。規則結果與契約不變。`|
|S03.2-waiting_customer|phase_3_no_match|適合度審查員|上游開啟 `answers_version` 網站更正案後重開抽屜|顯示「等待客戶」及更正項目與未回覆|`等待客戶,項目 answers_version · 客戶尚未回覆`|
|UC-03-B-N01|phase_3_no_match|適合度審查員|客戶回覆後重開抽屜確認「已回覆待重評」，舊案重整受阻，從 360 選新版重評仍短後送出 `confirm_no_match`|先標已回覆待重評，重評仍無匹配後確認無可提供方案|`已回覆待重評,目前匹配結果與原案評估不符，無法送出。,開啟適合度評估,原案客戶,目前無可提供的合適組合,已確認無可提供方案`|
|UC-03-B-E02|phase_4_source_failure|適合度審查員|空型錄誤成 No Match 後 S03.2 送出 `report_source_failure`，再還原目錄重評|先移出統計分母（0／0），還原重評後計為 100%（1／1）|`暫時無法評估 · 型錄或固定方案來源暫不可用,0／0,100%（1／1）`|
|S03.1-source_unavailable|phase_4_source_failure|適合度審查員|暫停來源（HTTP 503）後按「重新整理」|顯示「暫時無法評估」並保留過期前次結論|`暫時無法評估,此區資料無法取得,舊結果已過期，不可供新申辦`|
|S03.2-existing_service_pending|phase_5_impact|適合度審查員|提高既有有效契約 `model-b` 風險，重讀後按「重新評估」並查受影響契約|顯示「既有服務待決」與受影響契約 1 件|`既有服務待決,受影響契約 1 件`|
|UC-03-C-N01|phase_5_impact|適合度審查員|於契約影響表單送出 `propose_service_handling`（`continue`）、查看歷史評估，切 `contract-operator` 開「我的工作」並比對前後契約與權益|建議送至契約作業員「我的工作」（其他角色不可見）且前後契約與權益不變；舊評估唯讀保留|`已保存：既有服務處理建議。規則結果與契約不變。,歷史評估 · 唯讀,契約處理建議・續行原服務,合成續行原服務建議`|
|UC-03-C-E02|phase_6_upgrade_denied|適合度審查員|升級申辦評估 `not_suitable` 後開抽屜核對否決服務，再按「查詢受影響契約」核對升級申辦與原有效服務另列|升級評估顯示無匹配與不合適的服務（`leveraged_fx`），契約影響標示升級申辦不符合並將原有效 `RESEARCH_ACCESS` 契約另列，權益維持 `active`|`無匹配 · 適合度未通過，停止推薦,不合適的服務,leveraged_fx,升級申辦不符合，原契約另行判斷,未使用模型的契約 1 件，依原契約條件另行判斷。,生效中 · RESEARCH_ACCESS`|
|UC-03-C-E01|phase_7_overdue|適合度審查員|時鐘跨過有效期限後觸發背景重評與合成逾期通知（核對通知紀錄與舊選配失效），補新評估後舊案受阻，從 360 選新版重評並核對不恢復舊選配|顯示到期原因與逾期未重評 1；查詢端點與世界快照確認合成逾期通知（`state=sent`、`policy_status=TBD`）、舊選配失效且原服務維持 `active`；補新資料重評恢復符合資格且不恢復舊選配|`需釐清 · 投資屬性已到期或資料不足,逾期未重評 1,目前匹配結果與原案評估不符，無法送出。,開啟適合度評估,原案客戶,符合資格`|
|RECOVERY-UNKNOWN|phase_8_recovery_unknown|適合度審查員|同客戶兩版評估分別送出 `confirm_no_match` 並中斷回應，兩次查詢原筆。撤權擋重播（403），復權後分別重載新版與舊版、核對及原鍵重播|查詢原筆回 200 並顯示重播提示；撤銷期間 GET 403、0 筆 POST 且隱藏原案摘要、客戶欄、原鍵、判斷理由、歷史及重播操作；恢復後以原鍵／原 `If-Match`／原內容重播回 200 `Idempotency-Replayed: true`|`結果未知,目前資料無法確認原請求結果。若原請求未送達，重播將執行原操作。,結果未知,目前資料無法確認原請求結果。若原請求未送達，重播將執行原操作。,無權限或找不到評估,參考代碼：,已保存：確認無可提供方案。規則結果與契約不變。,以送出時的版本核對收據，不會套用到新評估。,已核對原命令收據（確認無可提供方案），未再次執行。`|

## 已知限制（不得列為 passed）

以下項目依 `tests/modules/matching/ux5-match-acceptance.md` 與原卡盤點照實列於 `receipt.json` 的 `known_limitations`（固定狀態為 `known_limitation_not_passed`）：

1. `policy_pending_approval`：門檻、重評週期與人工覆核範圍待具名業務核定。
2. `product_restrictions_no_source`：產品限制目前沒有資料來源（僅列出市場限制）。
3. `clarification_no_attachments`：釐清說明僅能填寫文字，不能附證據檔。
4. `overdue_notice_channel_unconnected`：逾期通知僅有合成紀錄與查詢端點，正式外部通知通道、對客範本與期限為 TBD 未接通。

## 畫面核對

- **抽屜狀態檢查說明**：`S03.2-clarifiable`、`S03.2-rule_conflict`、`S03.2-waiting_customer`（及 `UC-03-*` 內的抽屜斷言）由程式固定要求 `drawer_open=true` 與 `root_inert=true`；`S03.2-existing_service_pending` 依 `ClarificationDrawer.tsx` 指引顯示在主畫面 `ContractImpactPanel`，故為 `drawer_open=false`。

## 其他卡片與外部條件

- 由其他卡處理：S04.1 適合度欄與承接判斷一致（`UX5-SUBSCRIPTION`）。
- 待外部條件：正式門檻、重評週期、通知範本與通道（缺具名業務／法遵核定與外部通道）。

## 本機離線檢查（不開瀏覽器、不起伺服器）

```bash
node --check tools/ux5-match-windows/match.mjs
node --test tools/ux5-match-windows/test_match.mjs
python3 -X utf8 -B -m py_compile tools/ux5-match-windows/run_match.py tools/ux5-match-windows/test_receipt.py
python3 -X utf8 -B -m unittest discover -s tools/ux5-match-windows -p 'test_receipt.py' -v
```

## 離線核對代管收據

```bash
# Windows Chrome/Edge 收據（<DIGEST> 取自 Collect 主控台 Receipt SHA256）
python3 -X utf8 -B tools/ux5-match-windows/run_match.py verify \
  --output evidence --channel msedge --product-sha ec5beb8e535639738e1f5df523523993758eb2ae \
  --tool-sha <TOOL_SHA> --run-id <RUN_ID> --attempt <ATTEMPT> --sha256 <DIGEST>

# Linux 營運回歸與 PG16 收據
python3 -X utf8 -B tools/ux5-match-windows/run_match.py verify-operational \
  --output operational-evidence --product-sha ec5beb8e535639738e1f5df523523993758eb2ae \
  --tool-sha <TOOL_SHA> --run-id <RUN_ID> --attempt <ATTEMPT> --sha256 <DIGEST>

# 固定 M 停售接合收據
python3 -X utf8 -B tools/ux5-match-windows/run_match.py verify-catalog-junction \
  --output catalog-evidence --product-sha ec5beb8e535639738e1f5df523523993758eb2ae \
  --catalog-sha ec5beb8e535639738e1f5df523523993758eb2ae \
  --tool-sha <TOOL_SHA> --run-id <RUN_ID> --attempt <ATTEMPT> --sha256 <DIGEST>
```

## DEV-24 接回 UX5-MATCH

> 本節與其子節為歷史紀錄。當時的 M 為 PR #727 合併版 `562b9208c53ce31f21b87e36b9c8174ebcdab7f2`，舊輪結果只適用該版。

沿用已發布的工作分支，父版為 `287bdc8b1a5fb90ffef316f8f27e7a5f00068a04`，與 M 的差異僅為 #730 另三個 UAT 檔。產品與型錄均從 M 獨立簽出。保留 DEV-23（合併 `d30d1504fb1dc787b39dd29b310b938be71aae35`）[舊收據及原審結果](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/726) 與 [#727 步驟、欄位及簽核歷史](../../tests/modules/matching/ux5-match-acceptance.md#子流程差異表)。下表描述固定 M 的產品差異，實跑結果只取本次 PR 同輪原件。表內「已符合」限原差異表所列合成範圍，未取得原件時實測均為缺。

|步驟|固定 M 對照|本輪證據入口|
|---|---|---|
|A-1 硬條件、A-2 偏好、A-3 釐清|已符合，先判資格再排序|matching 的 short_horizon、eligible_models，A-N01、A-E02 與抽屜捲動圖|
|A-4 會員選擇、A-5 業務唯讀|已符合，接 UC-04 申辦連結仍缺|S03.1-eligible 的兩入口及改查、A-N01、AUTH-DENIED、qa_matching_related|
|A-E01 停售、A-E02 缺資料|已符合|A-E01 的 pause、兩個 409、會員重選 200、catalog_sales 與 matching_a_e01，A-E02 釐清後重評|
|B-1 原因、B-2 更正、B-3 確認、B-4 重評|已符合，第二次更正仍受 M01 限制|B-N01、waiting_customer、matching 更正案例|
|B-E01 推銷衝突、B-E02 同步失敗|已符合|B-E01 規則檢討、B-E02 分母及 503 恢復|
|C-1 受影響範圍、C-2 比較、C-3 建議|C-1、C-3 需修改，無法歸屬的否決與 UC-04 結案待接，C-2 已符合|C-N01 的 before_refresh、契約及權益快照與工作項目|
|C-4 歷史、C-5 恢復|已符合，正式資料庫套用仍缺|C-N01 的 history、contracts_entitlements_core、matching_pg16_zero_skip|
|C-E01 逾期、C-E02 升級否決|已符合，正式通知缺|C-E01 通知與續評、C-E02 保留原有效權益|
|S03.1 合資格、無匹配、來源失敗、過期|四態已符合，產品限制來源與首次服務影響缺|eligible、no_match、source_unavailable、stale|
|S03.2 可釐清、等待、衝突、待決|四態已符合，附件、對客範本及一鍵重評缺|clarifiable、waiting_customer、rule_conflict、existing_service_pending|
|共用狀態與恢復|同客戶兩評估，各查原筆、重載及重播|phase_8_recovery_unknown 的 requests、writes 及重播比對，撤權期間零 POST|

### 逐項驗證與界線

|驗收項|正式依據與修改位置|舊版重現與修正版核對|未驗與接回|
|---|---|---|---|
|產品與工具版本、原件|工作流各自簽出，`checkBinding`、`verify_run`、`verify_round`|DEV-23 只適用其舊產品。拒收錯版、短 SHA、混輪、缺組、缺圖、缺 XML 或日誌。|同輪 run、attempt、工具全 SHA 及原件編號記在本卡 PR。|
|兩入口及換客戶|Customer360.Original 與 CaseDrawer → SuitabilityHistory。收證用 `enter`、`checkSwitch`，讀取用 `verify_entries`|客戶 360 按指定 ID 所在列。申請以原清單的 ID 反查列序。自動載入後核對網址、評估詳情與 ETag、客戶欄、匹配引用及評次。改甲為乙，查詢停用、舊操作消失。帶回甲仍須重查，乙零請求。|兩入口各自截來源、原案標題及阻擋。|
|A-E02、B-N01、C-E01|MatchingScreen.load、EvaluationFacts，`replaceAndEvaluate`|按舊案重新整理，確認錯案阻擋且零寫入。循「回客戶 360 核對評估」選新版，依匹配版本重評，核對評次加一與結論。行程內 TestClient 得 eligible、no_match、eligible。|合成上游建立新評估，後台不代改答案。|
|A-E01、C-N01、C-E02|MatchingService._command、ContractImpactPanel，`verify_world_for_phase`|停售僅模擬 M05 的 blocked_for_sale。歷史不變，舊選配與停售重選皆 409，另選可售組合 200。C 保留契約、權益及歷史快照。|正式 M05 停售、建單、送簽與有效權益由同版 Linux 產品測試另驗。|
|W01、W05、403|MatchingScreen.attemptScope、readOriginal 與 MatchingService._command，`recoverBoth`、`verify_recovery`|兩次不同評估的確認無方案皆已送達，攔掉回應。撤權預查 403、隱藏原鍵且零 POST。復權重載新版，再回舊版重載，比對歷史、路徑、鍵、If-Match、內容及原收據。以每次寫入前後快照分開計算背景重評與判斷。行程內版本 4、7 反向重播只取回 8、5，兩筆判斷各一份收據、稽核及事件。|限同分頁 sessionStorage。未送達 412 的產品測試觀察仍見母卡。|
|營運、逐圖與兩項驗收|PG16 多連線與復原、停售及兩瀏覽器，各自核對同一 run 與 attempt|前述離線命令與退出碼見 PR。同版核對 `REQUIRED_CASES`，必要案例缺漏或略過、PG16 專組任何略過均拒收。|Claude 依原 PNG 及請求逐圖審查。母卡核定兩鍵。無 API、事件、RBAC、migration 或產品程式變更。|

重現舊讀取器可在已發布的 `b57f47842aaf477e1a4e1b1afa9cf072fca7076f` 獨立工作樹執行上列 unittest 命令加 `-k dev24`。該版只換了產品常數，缺兩入口及錯評估兩反例均未拋錯，退出 1。修正版 `5ad34895` 同兩反例退出 0。前述 TestClient 探測使用合成記憶體儲存，禁止 socket，未驗實機排版或正式對外接線。

第一輪工具 `b828aba9` 的 [run 52578868930](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52578868930) 中，兩瀏覽器的 phase 8 requests[20] 收到撤權 403 並顯示參考代碼，隨後記錄 `net::ERR_ABORTED`。讀取器誤拒，該輪保留作失敗證據。以 unittest 加 `-k revoked_abort` 重現。修正後只在指定撤權 GET 有 403、畫面代碼等於回應的 X-Correlation-ID 時容許該中止。缺狀態、其他失敗、錯代碼或成功查詢中止皆拒收。

**交回 UX5-MATCH 判讀的畫面界線。** 同一分頁由 360 開啟新版評估，送出判斷並中斷回應，查詢原筆後停用合成審查員，按「以原鍵重播」。上述首輪兩包的 `evidence/phase_8_recovery_unknown-RECOVERY-UNKNOWN-4.png` 顯示匹配預查 403，未決原鍵及理由消失，已載入的原案客戶 ID、評估 ID 與外層適合度摘要仍可見。M 的 `MatchingScreen.tsx` 會在 `denied` 以外繪製原案標題與查詢欄。這裡只驗匹配操作隔離與零寫入，不據此認定已清除整頁客戶資料。切換至業務角色的整頁拒絕另見 AUTH-DENIED。

### 同輪原件

PR 自動跑 full。以 `gh run download <RUN_NUMBER> --dir <ROOT>` 保留四個 `ux5-match-{chrome,msedge,operational,catalog}-{RUN_NUMBER}-{ATTEMPT}` 子目錄。下列命令分別讀取各包 console 中唯一的 SHA256、原收據和檔案，並要求同一工具版本。分包命令的 RUN_ID 亦填 `ci-{RUN_NUMBER}-{ATTEMPT}`，輸出路徑指向各包的 `evidence/`。

```bash
python3 -X utf8 -B tools/ux5-match-windows/run_match.py verify-round \
  --output <ROOT> --tool-sha <TOOL_SHA> --run-id ci-<RUN_NUMBER>-<ATTEMPT> --attempt <ATTEMPT>
```

每包保留原始 console、收據、驗證輸出及摘要。Windows 另存 match-world.json、逐階段請求及原圖。Linux 另存各組 JUnit、日誌及略過清單。失敗仍上傳已有原件，須核對 job 結論。pilot 與允許失敗的診斷模式均不得列為通過。舊版觀察中的停售破折號、最後成功載入的 UTC 時間、同步失敗後歷史標籤由母卡判讀，收證工具不更改顯示或代簽治理。

### 12/30 同輪摘要與驗證結果複核

Claude 已核對工具 `9cda85cf4d984c42a63332b3b3b1926bc9f08480` 的 [四包原件](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52588264762)及 148 張原圖。該版[完整 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52601196021/job/162767261052) 的 QA 為 629 過、1 敗，`qa/test_ux_v4_crm.py:261` 的第二批分派跨臺北月份。共用測試由 [UX5-UAT-DEV-27](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/735) 處理。後續工具版本須重新取得同版快檢、獨審、完整 CI 與四包原件。

原 `verify_round` 只檢查摘要與 `verify.txt` 是否存在。修正 `9be81ea4a33365fa9c1a53d4b67d7c3830b99140` 的 `verify_reports` 以通過驗證的收據重建整份摘要，比對內容並要求各包對應的成功訊息，接受 Windows 換行。收據格式、產品版本及測試案例清單不變。

|原件副本上每次只改一項|9cda85cf 合讀退出碼|9be81ea4 合讀退出碼|
|---|---|---|
|四包原件或逐項還原後|0|0|
|Chrome 的 `evidence/summary.md` 換成 Edge 摘要|0，誤收|1，拒收|
|Chrome 的 `verify.txt` 換成 `Diagnostic only`|0，誤收|1，拒收|
|營運 `evidence/operational-summary.md` 的 `ci-52588264762-1` 改為 `ci-52588264762-2`|0，誤收|1，拒收|
|清空停售 `verify.txt`|0，誤收|1，拒收|

在空目錄下載 `gh run download 52588264762 --dir <ROOT>`，於副本依上表逐項重跑前述 `verify-round`，指定原件的工具完整 SHA `9cda85cf4d984c42a63332b3b3b1926bc9f08480`、輪次 `ci-52588264762-1` 和 attempt `1`。兩版均使用同一組輸入。離線 unittest 加 `-k round_reports -k OperationalAndCatalog` 共 4 過，退出 0。這些反例只驗證讀取器，舊原件不計入新候選的實機驗收。

### 12/30 雙入口與兩筆原鍵重播的逐圖核對

以工具 `456249f5eee037373b0569709a3060cd23e56ab8` 的 [52618189944 第 1 輪](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52618189944) Chrome 包 18185284778 離線重現。原版 `checkShots` 與 `compute_rows` 按文字找任一張圖，部分重複文字只在整個階段計數。兩個入口開同案，圖 1、4 的內容可能相同，圖 2、5 也一樣。`fcacb22929a52d0283c2d84a97f563eaf85a6148` 按 `capture` 的階段、列與連續編號取圖，再按每列的拍攝順序核對文字及抽屜狀態。允許兩張原圖有相同摘要。原件的 19 列、74 圖及收據格式均不變。

|每次從原件重建副本，圖號從 0 起|456249f5 的 JS／Python|fcacb229 的 JS／Python|
|---|---|---|
|不變更原件|接受／接受|接受／接受|
|階段 1 移除申請入口的圖 5|誤收／拒收|拒收／拒收|
|階段 1 對調 360 與申請入口圖 0、3|誤收／誤收|拒收／拒收|
|階段 1 把圖 5 改列 UC-03-A-N01|誤收／誤收|拒收／拒收|
|階段 5 圖 2 的 drawer_open 與 root_inert 都改為 true|誤收／誤收|拒收／拒收|
|階段 8 對調新舊命令的結果圖 6、8|誤收／誤收|拒收／拒收|
|階段 8 對調兩組未知及查詢圖 0、1 與 2、3|誤收／誤收|拒收／拒收|

用 `gh run download 52618189944 --name ux5-match-chrome-52618189944-1 --dir <ROOT>` 取回原件。JS 對副本的 `receipt.json` 各階段呼叫 `checkShots(manifest, phase, "full", read)`，其中清單來自 Python 的 `manifest()`，read 從 evidence 讀圖。Python 改列時連檔名一起更改，每例先以 `compute_rows` 重算列，再計算副本收據 SHA256 並按上方 `verify` 核對。兩版的例外分別記為拒收。舊輪四包 `verify-round` 複驗退出 0，僅用作相容性檢查。

正式畫面依據為 `MatchingScreen.tsx` 的原案提示、換客戶警示及原鍵重播，以及 `ContractImpactPanel.tsx` 主畫面的「既有服務待決」。本次 Node 離線 10 過，Python unittest 加 `-k misfiled -k positive_full -k pilot -k failed_phase` 共 4 過，皆退出 0。完整離線、快檢、四包的提交與結果見 [#733](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/733)。獨審仍須核對實際圖像與請求。

### 12/30 補件後未送達的釐清與 412 比較

Claude 已核對 `e2dc67ef2d182c4b6743072f4d9417936274130d` 的 [148 張原圖與四包](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52667756426)。該版[完整 CI 的 DOM 組](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52680032895/job/163031636322) 3,779 過、1 敗、0 略過。`matching-context.test.mjs:631–632` 在重播後搜尋整個面板的「412」。`shell/runtime.ts` 產生的原鍵若含這三字，`MatchingScreen` 尚在顯示未知結果時就會符合，測試隨即點選尚未出現的「重新整理」。

沿用 [#673](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/673) 的回歸探針。Node 22.23.5、正式 App 與 JSDOM，僅固定合成 UUID 前綴及模擬 HTTP。以下指令在舊版重現同一行 `undefined.click`，退出 1。正常合入 `dev@52625bea487c6f1760f3245864fd912f9da55f18` 後，`004052be5bf303145295209fdb62aeaf399a6c49` 的 `versionConflict` 在兩處均等到明確衝突警示和可用按鈕。同一指令 1 過，移除名稱篩選後 21 過、0 略過，均退出 0。原案比較與兩筆原鍵斷言保留。固定產品與型錄 M 不變，新工具的快檢、四包及獨審須依 [#733](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/733) 新候選核對。

```sh
node --import="data:text/javascript,import c from 'node:crypto';let n=0;c.randomUUID=()=>'41200000-0000-4000-8000-'+String(++n).padStart(12,'0')" --test --test-name-pattern='缺 Profile 的釐清未送達' apps/admin/tests/matching-context.test.mjs
```

## DEV-25 接回 UX5-MATCH

本輪 M 見[固定版本與設計基線](#固定版本與設計基線)。[PR #756 的 UC-03 差異表](../../tests/modules/matching/ux5-match-acceptance.md)沿用母卡原件。以下記錄從 #727 至 #756 對上方 19 列的影響。

|涉及列|正式畫面與請求依據|收證處理|
|---|---|---|
|雙入口、所有進案與換版重評|客戶 360 的 `Original`、申請的 `CaseDrawer` 與 `SuitabilityHistory` 保留「開啟適合度評估」「處理公司承接決定」「查看評估」。`readAssessment` 以 `no-store` 讀評估，`MatchingScreen.load` 核對匹配後才顯示原案。|沿用 `enter`，先等來源清單、評估與匹配 GET，再核對客戶欄、ETag、評估引用與評次。換版仍須舊案受阻且零寫入。|
|AUTH-DENIED、RECOVERY-UNKNOWN|切業務時評估 GET 403，`SuitabilityDetail` 顯示原拒絕文案。撤權重播時匹配預查 GET 403，`MatchingScreen.concealed` 與宿主 `renderDetail` 撤下詳情與原案欄位。名冊複核失敗另有提示，不能替代這兩個 403。|保留原圖與請求順序。`recordDenial` 加驗兩處 DOM，收據的 `denial` 必須有 `detail`、`case_controls`、`case_data` 且全為 false。復權後仍重載兩版，以各自原鍵、版本及內容重播。|
|釐清、判斷及契約建議|匹配命令核對送出評次，請求釐清另核對評估引用與釐清狀態。匹配 API、成功文案與八個專屬狀態未變。|保留三流程、六例外和兩筆原收據比對。每瀏覽器 19 列、74 張圖。|
|A-E01、C-N01、C-E01、C-E02|型錄 `can_restrict` 依最新核准版判斷停售權。訂閱進度、開通重試、承接與續訂有改動，未改本清單使用的會員選配、結帳與影響查詢。|保留停售兩個 409、另選 200 及既有契約權益快照。真實產品程式的停售建單、送簽、既有加購及次期重查由同版 Linux 專組驗證，外部網站為合成替身。|

### 重現與交接

- 基底 `132eebcc6e3500fcffbb3bcc6a40b5c05a5e31a3` 的 `checkBinding` 和 Python `verify` 都拒收 #756。改綁後，以[舊輪 52689609398](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52689609398)的四包執行上方 `verify-round`，工具參數為 `6df17b865d2ae883569bea3c919f7315fe7ebca4`、attempt 1。基底退出 0，改綁版因舊產品退出 1。
- 離線 unittest 加 `-k ProductBinding` 逐處替換工作流、工具與測試、現行 README 及命令的版本。另以 `-k denial_requires_concealed` 驗證缺證或仍有原案的十個反例。將該測試套用至只改綁版本的 `1236c4a50b1795ff574d361a8c069f0a336ac558` 會誤收，修正後全部拒收。
- 用本卡 PR head 作為工具 SHA，按[同輪原件](#同輪原件)下載該 PR 的 full 四包並合讀。核對 PG16 專組必要案例與零略過、停售案例、每列原圖及請求。完整 SHA、run、attempt、原件編號、摘要、各項退出碼及未驗項記在本卡 PR，供 Claude2 逐圖獨審。只有同一候選的原件可接回。
- Supervisor 核對後由 UX5-MATCH 恢復驗收，母卡自行登錄兩項驗收鍵。門檻、重評週期、人工覆核範圍、通知範本與外部通道待業務與法遵核定或接通，連同上列已知限制維持 `known_limitation_not_passed`。
