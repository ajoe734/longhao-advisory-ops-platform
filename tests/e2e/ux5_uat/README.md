# UX5 瀏覽器探測、逐案收據與候選 CI

`UX5-UAT-DEV` 接回 [UX5-UAT-PREP W01、W02、W04、W05](../../../project/ux-v5-workpackets/UX5-UAT-PREP.md)，`UX5-UAT-DEV-2` 接回同一工作包 **W03**。母卡 [UX5-UAT](../../../project/ux-v5-workpackets/UX5-UAT.md) 保留完整驗收。`UX5-UAT-DEV-3` 接回 UX5-UAT W01、W03 與 [UX5-AUDIT W01、W05](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的 UC-20-A 步驟 3–4。`UX5-UAT-DEV-4` 接回 UX5-UAT W01、W03、PREP W01–W03 及 [UX5-KPI W01、W04](../../../project/ux-v5-workpackets/UX5-KPI.md) 的成本缺口、分層下鑽及授權檢查。

`UX5-UAT-DEV-5` 接回 UX5-UAT W01、W03 與 [UX5-MATCH W02、W05](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 UC-03-A 匹配依據、重載和角色隔離。`receipt.PROBES` 登錄 S00.1 客服清單篩選、S00.2 客戶 360 註冊收件、S02.1 目錄來源、S03.1 適合度匹配、S07.1 簽署前資格、S08.1 發布與逐會員回執、S09.1 會員專屬工作區、S14.2 同案查閱、S15.1 收款對帳來源、S15.2 收入認列批次、S16.2 退款未知查原筆、S17.3 受限申報查閱、S18.3 制度版本查閱、S19.1 人員資格與權限、S20.1 母體與鎖樣、S21.2 恢復佇列原筆、S21.4 經營分析等局部探測。此版本一律標示 `coverage=PARTIAL`、`acceptance=NOT_RUN`，不會簽出整體 PASS。

本文的「候選 CI」指[完整檢查](../../../docs/ops/ci-quick-full-split.md)的 `ux5-uat` 等工作。PR 推送只執行 `quick-checks`，不含這些探測、收據與本目錄的測試。獨立審查核准後，才以 workflow_dispatch 對同一個 SHA 執行完整檢查。下方標有 PR 編號的驗證紀錄早於這項切換，當時的 PR 推送會直接跑完整檢查。

## UX5-UAT-DEV-29 跨部門原件

接回 [UX5-UAT W02](../../../project/ux-v5-workpackets/UX5-UAT.md)。選案以 [七鏈設計](../../../docs/ux-v5/text/E2E.txt) 和 [正式驗收計畫](../../../project/reviews/2026-12-15-ux5/e2e-acceptance-plan.md) 為準。產品和工具必須是同一提交。單選一條會帶入該鏈的必要節點，多選共用同一個合成租戶、客戶和依序產生的原件。工具在 `run.py` 的既有工作台上執行 API 命令，再由 `journeys.mjs` 讀取已掛載的管理頁面。單選畫面不會取得跨部門信用。

僅在允許工作台及瀏覽器的隔離主機執行下例。每輪使用新目錄和 run ID。Edge 另用 Windows 可見桌面、`--channel msedge` 和新 run ID。即使收到非零狀態也重驗已寫出的收據。

```bash
suite=tests/e2e/ux5_uat
sha=$(git rev-parse HEAD)
out=$(mktemp -d)/journeys
args=("$out" --product-sha "$sha" --tool-sha "$sha" --run-id "journeys-$(date +%s)" --channel chrome)
for n in 01 02 03 04 05 06 07; do args+=(--case "E2E-$n"); done
capture=0
python3 "$suite/run.py" "${args[@]}" || capture=$?
pin=$(sha256sum "$out/receipt.json" | cut -d' ' -f1)
verify=0
python3 "$suite/receipt.py" "${args[@]}" --receipt-sha256 "$pin" || verify=$?
printf 'run=%s verify=%s receipt=%s\n' "$capture" "$verify" "$pin"
test "$capture" -eq 0 && test "$verify" -eq 0
```

保留原始輸出目錄及執行時另存的 SHA256。下載後用同一版 checkout、同一組選案及原摘要重驗。不要從待驗的下載檔重新產生信任值。

- `journeys-world.json` 保存各節點的前後計數、原始 HTTP JSON、業務鍵、版本、授權角色、事件、關聯識別及供應商執行紀錄。下載檔以雜湊及長度記錄，移除下載 URL，不儲存授權標頭。原始回應遺失測試會在合成端完成命令後丟棄呼叫端回應，先取權威狀態，再用原鍵重放，核對兩次讀回及無新增副作用。
- `journeys.json` 及 `E2E-0*-{1280,1440,1600}-{navigate,reload}.png` 記錄各鏈對應畫面、身分、品牌版本、鍵盤焦點、首次載入與重載。每次 GET 必須對上同輪 ASGI 觀測及資源欄位。另由工作台以相同角色跨租戶讀取同一客戶、契約、付款和受限案件。對照本戶回應，異戶必須收到不含原件識別的 404。只涵蓋指定原件頁的讀回，完整操作及 60 畫面鍵盤矩陣仍由母卡驗收。
- `receipt.json` 由正式 `receipt.py` 重建所有 355 列。先看 `journeys`，再看該列的 `nodes`、`reason`、`blockers` 及原件。產品行為或瀏覽器操作失敗為 FAIL，缺條件為 BLOCKED，未選為 NOT_RUN。未選的 UC 不因共用步驟取得通過。全域仍為 `coverage=PARTIAL`、`acceptance=NOT_RUN`，`--require-full` 不會給整體通過。

### 同輪核驗與回交位置

| 鏈 | 同一案例的核驗重點 | 限制及接回 |
| --- | --- | --- |
| E2E-01 | 原 event 的附件缺失、調查與重取，原問卷退回後 v2 再審。無可用組合時保留原權益，重新匹配後原鍵重送。客簽、KYC、適合度、AML、公司承接、付款、契約與兩約權益分開核對 | UX5-PROFILE、MATCH、SUBSCRIPTION 核對合成目錄與網站回執 |
| E2E-02 | 來源去重、異雜湊隔離與授權採用，原檔下載、退修逐題結案、獨立覆核、簽驗未知查回、自動發布、交付查回。兩種權益讀同版而只有指定戶收到訊號。更正重新簽署，撤回新版後保留原交付 | UX5-RESEARCH、DELIVERY、MEMBER 接回。共同閱讀使用既有合成 `SyntheticCommonAuthority`，正式 M07 投影待外部收證 |
| E2E-03 | 原商機和拒絕戶、實際促成與歸屬、收入、異人覆核、獎金、退款沖回。S01 於成熟前 6 筆待觀察，成熟後 1/6。每筆下鑽對回來源、版本及原轉換 | **BLOCKED**。工作台 GET `/pricing/workspaces/{opportunity_id}` 回 404。UX5-PRICING 接回報價與內部評估，CRM 的核准方案不能抵用報價原件 |
| E2E-04 | 同一客服案件跨通路、技術交接、未解拒結、原問題重開、雙人覆核與回執。顧問案自新建議阻擋接回正式發布及成本。年度履約與申訴分別核對不生銷售、不得自行結案 | UX5-SERVICE 接回。以合成年度條款、行事曆、資格與費率測試，未核定成本保留未知 |
| E2E-05 | 兩個契約、兩張發票與原款，終止和退款各自獨立。錯契約、超額、未證實重複款、拒付、退回重審、未知出款、回調重播、分錄平衡與獎金追調 | **BLOCKED**。第二次建款先後回 409 `invoice_payment_unresolved` 和 `invoice_not_payable`，單筆不能充作重複款。UX5-REFUND、LEDGER 接回可由正常入口提供的歷史雙收原件 |
| E2E-06 | AML 新查詢失敗時舊 clear 不得解鎖，恢復後業務僅見中性狀態。交易轉介、補件、解除、素材退回與核版、離職撤權、遲到簽章隔離、稽核獨立複查 | UX5-AML、COMPLIANCE、PEOPLE、AUDIT 接回。抽樣母體和公司授權為合成來源 |
| E2E-07 | 同一請求識別、403、412、重新讀取、提交後回應遺失與同鍵重送。涵蓋研究上傳、匹配、簽署、付款、權益、交付與退款的原始回應及副作用。退款另驗 503 後查無結果、換鍵被拒、供應商確認未受理、同鍵恢復及重放，僅一次入帳 | **BLOCKED**。記憶體宿主無法證明跨程序恢復。UX5-OPS、PROFILE 接回可持久重查的網站通知及重啟證據 |

**CI 接回**。現有 `ux5-browser-evidence` 的 refund 選案仍指定 E2E-05，故遇到上述缺條件會以 2 退出。現有流程上傳清單缺少 `journeys.json`、`journeys-world.json` 和 `E2E-*.png`，且 runner 非零時工作流會在執行獨立 CLI 前停止。請由 CI 維護者保留完整原件及失敗輪次。這張卡沒有修改工作流，沒有把失敗退出改成成功。

### DEV-29 驗證紀錄

本輪核讀基準 `03d20c8ddc84436aaf635a02cdd80fb3a394fdb8`。普通合併 `origin/dev` 的 `a862e8e7b8a7feaef4324c571fd0a33d3119e39c`，納入 DEV-19 原有研究收證工具。這張卡只改本目錄的 `run.py`、`receipt.py`、`journeys.mjs`、`test_journeys.py`、`test_runner.py`、`test_receipt.py` 與本文。API、事件、資料庫遷移、產品程式和對外契約都沒有變更。

| 觸發條件 | 重現與修復 | 重驗 |
| --- | --- | --- |
| 兩個退款畫面加局部結算即可取得 E2E-05 信用 | `3aae1bdc` 用 `python3 -m pytest -q tests/e2e/ux5_uat/test_runner.py::test_refund_chain` 重現錯誤 PASS。 `88b559c1` 將局部收據限於兩個 UC ID | 同一反例 1 過。單選 E2E-05 須獨立的跨部門原件 |
| 研究退修問題仍開啟 | `0cafe452` 重現 409 `RESEARCH_SUBSTANTIVE_REVIEW_REQUIRED`。 `b5adcfaa` 以上傳逐題回覆與原處理角色複核結案 | 新舊檔雜湊、來源修訂、退回及簽署範圍必須同案 |
| 核對完整七鏈時，拒付後的畫面與早期成交讀回相異 | `9d0a8e26` 重現錯誤讀回比對。 `138f5fa6` 分別檢查 KPI 原時點和拒付後的同一交易 | 拒付前成立的原轉換留存，拒付後付款及生效條件顯示變化 |
| 缺節點、錯關聯、錯版、混輪、跳過或重複效果 | `663a95d7b085d8f23c33d794c9442e953e908a70` 執行 `python3 -m pytest -q tests/e2e/ux5_uat/test_journeys.py -x --tb=short` | 40 過。測試中禁用 socket bind。使用真實合成 HTTP，格式測試自行產生的瀏覽器外殼及 PNG 不得當作瀏覽器證據 |
| 同鍵恢復、跨租戶隔離及頁面原件 | `d2b2607e5ccf48f7c8d36add122583cebf27c7e3` 完整離線套件 1,391 過後，追加 `JourneyWorld.isolation`、`non_submission`、受限案件異租戶 GET 及 `journeys.mjs` 的指定列文字核對 | 合成宿主 27 節點、578 筆 HTTP。測試中每條鏈均比對本戶 200 與異戶 404。以最新 PR head 的實際測試輸出為準，實機尚待授權環境 |

同輪回查已交付的 UX5-UAT-DEV-22／25／26／27／28 及 UX5-OPS-DEV-25。另核對 UX5-ATTRIBUTION-DEV-18、UX5-KPI-DEV-31、UX5-RESEARCH-DEV-19、UX5-MEMBER-DEV-15 和 UX5-SUBSCRIPTION-DEV-10 的既有分工。沒有更動上述工具、在途候選或母卡。真供應商、正式授權及政策、候選 CI、獨立審查與最終驗收仍須另取證。母卡的 89 流程、60 畫面、三寬度、鍵盤、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 要求不變。

### DEV-29 首輪退修核驗（Claude，PR [#802](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/802)）

退修版 `c3ad7d99394b7d7521078f4fa16e6b0df7b961b8`，合併基準 `a862e8e7b8a7feaef4324c571fd0a33d3119e39c`。本輪程式與測試版 `ebfc13d72871c2d7ed9ffeb7e1d2e225a8b6c32e`。中途提交只供重現。最終交審版以任務板的完整 SHA 為準。

| 退修與驗收 | 正式依據與修改 | 舊版重現及本輪結果 | 限制 |
| --- | --- | --- | --- |
| F1，驗收 6 | `.github/workflows/ci.yml` 的 `ux5-browser-evidence`、`config/ci-check-policy.json`、`test_runner.py` | 必要的 Chrome、Edge refund 選案均含 E2E-05。即使畫面外殼全過，`dispute` 的 409 `duplicate_payment_unverified` 仍使 `apply_journeys` 列 BLOCKED、退出 2。下方分組 CLI 及現役矩陣離線檢查共 7 過 | **待 Supervisor 協調 CI**。本卡無工作流寫權，未變更必要檢查或以成功碼掩蓋阻擋 |
| F2，驗收 1、5 | `registry.json` UI-17、`shell/runtime.ts:routeParam`、`screens/research.tsx:PublicationScreen`、`PublicationMonitor.tsx`、`journey_views`、`journeys.mjs:journeyTarget` | `05d61c67` 保留退修路由，掛載 App 在詳情頁找不到清單。測試 `abc4837c` 的裸路徑則沒發出授權 GET。兩次退出 1。`80f50846` 沿用 S08.1 的 `#/publications/synthetic-id`，從 `GET /api/v1/publications?limit=50` 選原發布 ID、展開簽署快照並讀到原報告版本。七畫面及中斷案例 3 過 | jsdom 使用正式 App 和 TestClient。缺少先決條件為 BLOCKED，已開始操作後逾時或互動失敗為 FAIL。仍待實機鍵盤、版面和截圖 |
| F3，驗收 2、3、4 | `run.py:JourneyWorld.counters`、`observe_channel_send`、`receipt.py:NODE_EFFECTS`、`JourneyEvidence.delta` | 退修版同步後續樣本並重算摘要後，11 種多餘業務效果仍通過。核對十四模組稽核、outbox、M09 交付與傳送、M12 批次與追調、M14 發票與認列。依 producer 與事件類型核次數，同類事件不可重複同一原件版本。`bd5b05ab` 逐節點逐欄位加一 27 × 58 項、11 個重封反例、4 個等量替換及正例共 1,582 過 | 僅驗此合成案例。共跑包含 revenue 時已核准 M11 公司池政策，common_access 多出兩筆歸屬事件，單跑按無政策核對 |
| F4，驗收 3、4 | `JourneyWorld.observe`、`HTTP_PLAN`、`JourneyEvidence.check_http` | 退修版逐列換成 418 或未知角色，分別漏收 354、408 筆。現在 578 筆逐列核對方法和角色。一般要求 2xx，60 筆預期拒絕核對狀態與問題碼，另驗 1 筆未掛載的 GET。業務身分由主管讀回兩案的 owner_id 決定。`ec72cf72` 逐列替換為 418、錯誤角色或錯誤拒絕碼，驗證器全部拒收 | 未掛載報價路由只有 FastAPI 404 的 `{"detail":"Not Found"}`，單獨核對並保留 BLOCKED。未冒用成功報價 |
| 驗收 7 | UX5-UAT W02 接回本節及上方七鏈對照表 | 本輪只改本目錄的 runner、驗證器、畫面讀回、測試和本文件。未變更 API、事件契約、產品、遷移、母卡、外部專案或政策 | 無 DB 遷移。真供應商、持久化、Windows、母卡全量驗收與全部原相依照舊 |

#### 重驗指令及範圍

使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5 和專案 admin 開發依賴。在各提交的乾淨 checkout 依下方指令執行，工具檔案須與該提交相符。所列通過組別均退出 0。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
U=tests/e2e/ux5_uat
python3 -m pytest -q "$U/test_journeys.py" -k 'shared_journeys or browser_interrupted' --tb=short
python3 -m pytest -q "$U/test_journeys.py" -k 'shared_journeys or each_extra or resealed_extra or event_replacement or adjustment_cannot' --tb=short -x
python3 -m pytest -q "$U/test_runner.py" -k 'candidate_matrix_missing_runtime or separate_capture_and_verify' --tb=short
python3 -m pytest -q "$U" tests/test_verify_ci_same_base.py --tb=short
python3 -m pytest -q qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py --tb=short
for f in "$U"/*.mjs; do node --check "$f" || exit 1; done
```

程式版 `ebfc13d7` 的完整離線套件與同基準檢查共 **3,222 過，0 敗、0 錯誤、0 略過**，其中 `test_journeys.py` 1,709 過、`test_runner.py` 39 過、`test_receipt.py` 51 過、`test_verify_ci_same_base.py` 158 過。前輪 6 個 PG16 工作流模擬逾時未重現。Foundation 與 UX4 原件另 33 過、0 敗、0 錯誤、0 略過。兩輪均有 OpenTelemetry 與 Starlette TestClient 棄用警告各一則。19 個 mjs 語法檢查通過。

同一版另依序單選 E2E-01 至 E2E-07，透過 `receipt.arguments`、`run.build_worlds`、`JourneyWorld.evidence` 及 `receipt.journey_checks` 在禁止 socket bind 下重驗。每條鏈以 TestClient 讀取 `journey_views` 指定角色與原件，經 `journey_subject` 核對。HTTP 筆數依序為 158、261、200、292、227、286、281，事件為 50、66、51、66、55、61、62。全部無事件轉送錯誤、無節點違規，命令退出 0。

七鏈同跑共 27 節點、578 筆 HTTP、135 個事件。離線收據以實際掛載的 DOM 文字、模擬的瀏覽器資訊與 PNG 測格式，結果為 4 PASS、3 BLOCKED、348 NOT_RUN，退出 2。這些數字只供重驗工具行為。未執行實機瀏覽器、持久化重啟、真實供應商或完整 hosted CI，未取得新候選獨立核准及母卡驗收。

F1 的兩組預定選案已用 `test_separate_capture_and_verify_without_runtime` 分開驗證。只讓 Git 出現在 PATH，分別執行 `run.py`、擷取輸出的收據摘要並獨立執行 `receipt.py`。Chrome 與 Edge 的兩組選案均為 2／2，均無 PASS。`test_candidate_matrix_missing_runtime` 仍核對目前工作流的實際選案。工作流接回時須同步改成 `receipt.REFUND_CHAIN` 四項，另以七條 `receipt.JOURNEYS` 收證。即使執行失敗仍需獨立重驗已落盤的收據，分別記錄兩個退出碼，保留命令紀錄、原摘要、`receipt.json`、`journeys.json`、`journeys-world.json` 及 `E2E-*.png`。不可將七鏈的 BLOCKED 改為 PASS。

重現 F3、F4 使用退修版 `test_shared_journeys` 產生的合成 `journeys-world.json`。F3 在目標節點增加紀錄後，同步後續 before、after、恢復樣本與事件位置，重算各節點摘要再呼叫 `journey_checks`。複製事件時給予新的 event_id，舊版沒有 M12.outbox 時僅同步已存在的計數。F4 在通過摘要檢查後逐列替換 status 或 actor，分別呼叫正式 `JourneyEvidence.check` 後還原。修正版分別由 `test_resealed_extra_commit`、`test_each_extra_effect`、`test_event_replacement_at_constant_total`、`test_one_adjustment_cannot_replace_another` 與 `test_each_http_original` 回歸。

#### DEV-29 續查 F1 的重複款原件（驗收 1 至 6）

基準 `a862e8e7b8a7feaef4324c571fd0a33d3119e39c`。前次推送 `2585587d3de0b2c0eb9a38bc6606157f12fd60c8`，本節程式及測試版 `70557736345ad8044845ceaec69a6b8da67973c8`。這是針對 Claude 首輪 F1 及來源關聯的補驗，尚未再次交審。

| 觸發與依據 | 舊版重現 | 修正與證據 |
| --- | --- | --- |
| E2E-05 缺歷史雙收。M14 的 `traceability.has_retained_payment` 先核對全額、發票行、未稅額和稅額，部分金額也會被拒 | `2585587d` 的 `JourneyWorld.dispute` 只申請 1 元，無法區分這兩種拒絕原因 | 在 `subscription` 後、`revenue` 前加 `duplicate_charge`。從付款 trace 讀到原款 36,000 TWD，按發票未稅 34,285.71 及稅 1,714.29 試算，HTTP 200。帶回試算摘要申請時為 409 `duplicate_payment_unverified`。覆核人重讀付款與契約人員重讀權益均為 200，原付款及權益不變，只增加 M14 三筆與 M02 一筆稽核，無退款、分錄、事件或出款。保留後續 1 元拒絕及拒付重播。全額節點和該鏈都為 BLOCKED |
| 預覽與送件一起換成其他付款、契約、客戶、發票行、金額或稅額，或改掉送件的試算摘要 | 在 `2585587d` 跑 `test_shared_journeys` 保留 `originals0`。以本版 `test_duplicate_rejects_wrong_source` 對舊版 `dispute` 逐項改動，連同試算及節點摘要重算後送舊版 `journey_checks`，七項仍回空，拒收斷言退出 1 | `JourneyEvidence.check_duplicate_request` 從同輪已收款交易及發票重建分配，核對原件、試算摘要和送件。正式 `verify` 拒收兩個節點各七種換件。單選 E2E-05 另依上方 TestClient 方法核對，10 節點、231 筆 HTTP、55 個事件、退款畫面原件 GET 200、無節點違規，退出 0 |
| 必要 CI 的選案和失敗原件 | 實跑 `test_candidate_matrix_missing_runtime` 的工作流步驟，Chrome 和 Edge refund 均選五項。僅提供 Git 時皆停在 `run.py exit 2`，紀錄缺少獨立重驗 | **F1 仍待 CI 配套**。本卡不改工作流。由 Supervisor 協調上述四項與七鏈分開收證，並同步 `test_runner.py`。現有 `test_ci_integration.py::test_the_merge_gate_lists_exactly_the_full_check_jobs` 會核對每個矩陣名稱，七鏈若新增在同一矩陣，也會成為必要檢查，須另行收證。保留兩個真實退出碼及各輪原件 |

沿用上方環境設定，測試全程未開埠。窄範圍 `python3 -m pytest -q "$U/test_journeys.py" -k 'duplicate or shared_journeys or browser_interrupted' --tb=short -x` 為 80 過，退出 0。七鏈合成宿主加 jsdom 共 28 節點、582 筆 HTTP、135 個事件，無節點違規。以同輪 `test_duplicate_requires_full_invoice_and_preserves_service` 產生的格式樣本和原摘要獨立執行 `receipt.py`（`--channel chrome --run-id offline`，依序指定七鏈，工具與產品皆為本節程式版），4 PASS、0 FAIL、3 BLOCKED、348 NOT_RUN，退出 2。E2E-03、05、07 的限制與模組回交如上。

依上方指令執行 `python3 -m pytest -q "$U" tests/test_verify_ci_same_base.py --tb=short`，JUnit 共 3,298 過、0 敗、0 錯誤、0 略過，退出 0。含 `test_journeys.py` 1,785 過、`test_runner.py` 39 過、`test_receipt.py` 51 過、`test_ci_integration.py` 50 過、同基準 158 過。Foundation 與 UX4 另 33 過，19 個 mjs 語法檢查通過，均退出 0。兩輪 pytest 各有一則 Starlette TestClient 棄用警告。

瀏覽器資訊和 PNG 為離線樣本，完整 hosted CI、Windows 實機、外部依賴、獨審與母卡驗收均未取得。

#### DEV-29 事件與原始命令核對（驗收 1 至 7）

接回 UX5-UAT W02。沿用 Claude 首輪 F3、F4 的查核方法，另檢查事件筆數及類型相同但來源錯綁的情況。基準 `a862e8e7b8a7feaef4324c571fd0a33d3119e39c`。修正前為 `1f8cb1f48fbdce1e530ab62a06b9a626cb8257fb`，第一組反例 `fcfafdf3762cf4567bd19328bbb9db61f3020f68`，第一組修正 `d74ba33103f4b821969c21eb8984f453ab8e49c5`，第二組修正及下列回歸版 `023c135f0479026264ac94d7c13f9d5b4f29b3b9`。

| 觸發及正式來源 | 修正前的實際結果 | 修正與重驗 |
| --- | --- | --- |
| 只換事件主體、內容摘要或序號。依 `docs/09-api-events.md` §7、`events/registry.json`、各模組 `OutboxEvent.envelope` 與 `SyntheticWorld.relay` | `1f8cb1f4` 逐筆送 `journey_checks`，135 筆中 134 筆換主體仍通過，換摘要或序號各 135 筆仍通過 | `JourneyWorld.execute` 用各模組的唯讀介面從十四模組各自的 outbox 取事件 ID 與摘要。`JourneyEvidence.check_events` 對照同版 registry、原始轉送內容、每個 producer 的主體、序號和 HTTP 當下的事件位置。`test_each_event_source` 逐事件同步重算 outbox 摘要，三組替換都拒收。`test_relay_must_match_committed_envelope` 另驗同筆付款事件換 ID |
| 改發布事件的上游為客戶建立事件，或換綁簽章、受眾、交付、獎金與退款等原件 | `1f8cb1f4` 重算收據後，正式 `verify` 仍判 E2E-02 PASS。第一組 23 案均錯收，拒收斷言退出 1 | `event_origin`、`publication_origin`、`refund_effects` 核對原鍵、簽章與發布因果、交付回調、權威退款快照與版本。`d74ba331` 的 46 項窄測全過，退出 0 |
| 清空已送達回執，或改客服案、CRM 客戶、成交契約、研究來源、認列服務與分錄 | `d74ba331` 同步重算內容、outbox 及收據摘要，另 9 案均錯收，拒收斷言退出 1 | `023c135f` 同一批 9 案均拒收，退出 0。`research` 對照 M05 來源檔和審查案。`revenue` 依 M10 `_emit_conversion_decided`，用成交所指的服務 ID 對照 M14 的 `contract_service_id`，另查所屬契約與核准分錄。客服與建議送達均須有原回執 |
| F1、母卡及外部邊界 | `origin/dev` 的 `10ef84add0cadbf3ca23d3c4bbd629c80aec5bef` 已含 #797、#800，`ci.yml` 仍選 E2E-05 且在非零時中止 | 仍待上節 CI 配套。保留 409 及退出 2。未修改產品、API、事件契約、遷移、工作流、母卡或其他專案 |

重現使用上方環境。先在舊版跑 `test_shared_journeys` 保留 `originals0`，以 `test_event_source_at_constant_total` 的變更逐筆改原件，若舊版沒有 outbox 則只重算其既有摘要，再由該版 `receipt.verify` 重驗。第一組窄測指令如下。

```bash
python3 -m pytest -q "$U/test_journeys.py" -k 'event_source or relay_must or shared_journeys or resealed_extra or event_replacement or one_adjustment or browser_interrupted or product_failure' --tb=short -x
```

依前述 TestClient 方法單選 E2E-01 至 07，節點數依序 6、10、8、12、10、12、11，HTTP 筆數 158、261、200、292、231、286、281。每鏈事件及 outbox 筆數相等，依序 50、66、51、66、55、61、62，指定角色查原皆為 200。無節點違規或轉送錯誤，退出 0。

`023c135f` 執行 `python3 -m pytest -q "$U" tests/test_verify_ci_same_base.py --tb=short` 加 JUnit 輸出，**3,334 過，0 敗、0 錯誤、0 略過**。其中 `test_journeys.py` 1,821 過，含 `test_event_source_at_constant_total` 全 32 種錯綁。`test_runner.py` 39 過，`test_receipt.py` 51 過，`test_ci_integration.py` 50 過，同基準 158 過。另依上方指令重跑現役矩陣及分組測試 7 過、Foundation 與 UX4 共 33 過、19 個 mjs 語法通過，均退出 0。完整離線測試及 Foundation 與 UX4 各有一則 Starlette TestClient 棄用警告。

同輪七鏈 28 節點、582 筆 HTTP、135 筆轉送事件與 135 筆 outbox 相符。禁用 socket bind，jsdom 掛載正式 App。以 `originals0` 產生離線格式收據後，沿用 `--run-id offline --channel chrome`、七鏈原選案及產生時的摘要獨立執行 `receipt.py`，4 PASS、0 FAIL、3 BLOCKED、348 NOT_RUN，退出 2。把發布上游換成客戶建立事件並同步重算所有摘要，獨立 CLI 以 `journey validation differs from capture` 拒收，退出 2，節點違規為 `signature: wrong publication origin`。畫面外殼與 PNG 為格式樣本。未執行實機瀏覽器、完整 hosted CI、持久化重啟或外部驗收，未重交獨審。

## 離線檢查

在 repo 根目錄使用 Python 3.12、requirements-dev.txt、apps/api 的依賴、Node 22.23.5 及 apps/admin 的開發相依（含 Vite、React、jsdom）。CI 接線回歸使用 Linux、Bash 和 Git。下列測試無須瀏覽器或開埠。兩個 UAT 目錄有同名測試檔，分開執行。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q tests/e2e/ux5_uat --tb=short
python3 -m pytest -q qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py --tb=short
for module in tests/e2e/ux5_uat/*.mjs; do node --check "$module" || exit 1; done
```

[選案資料](../../../project/reviews/2026-12-15-ux5/) 由工具 SHA 固定。`receipt.ledger` 讀取 `flow-acceptance.json` 的 89 個 normal_case 和 199 個 exception_cases、`screen-acceptance.json` 的 60 個 screen_id，並用 `e2e-acceptance-plan.md` 標題與責任任務核對 `e2e-task-map.json` 的 7 組 journeys。每份收據保留全部 355 列。流程 ID 會展開正常與全部例外。重複、未知、空選案與來源漂移均拒絕。

下例只選尚未接線的案例，無須啟動服務。應得到退出碼 2，所選列為 BLOCKED，未選列為 NOT_RUN。使用不同的新目錄和唯一 run ID，避免覆蓋舊證據。

```bash
U=tests/e2e/ux5_uat
TOOL=$(git rev-parse HEAD)
PRODUCT="$TOOL"
python3 "$U/run.py" artifacts/ux5-gaps --product-sha "$PRODUCT" --tool-sha "$TOOL" \
  --run-id gaps-01 --case UC-01-A --case UX5-UC-11-C-E01
```

## 授權環境的真瀏覽器正負例

**限可啟動工作台服務的隔離環境**。Supervisor VM 不可執行本節。以該輪受驗版本的乾淨 checkout 設定上方兩個 SHA。使用該版 Python 依賴、npm 與已安裝的 Google Chrome。工具在暫存目錄執行 git archive、npm install、build 及 Playwright 版本檢查。安裝沿用產品 package.json 並關閉安裝腳本及 lockfile 寫入。只信任經審查的本 repo 版本。

```bash
python3 "$U/test_runner.py" artifacts/ux5-pair --product-sha "$PRODUCT" --tool-sha "$TOOL" --run-id pair-01
```

Windows 桌面另以可見的 Microsoft Edge stable 執行。PowerShell 範例如下。

```powershell
$Tool = git rev-parse HEAD
$Product = $Tool
python tests/e2e/ux5_uat/test_runner.py artifacts/ux5-edge --product-sha $Product --tool-sha $Tool --run-id edge-01 --channel msedge
```

- 桌面執行 `test_runner.py` 會呼叫兩次 `run.py`。候選 CI 設定 `UX5_SHA` 時，雙例通過後另執行下述 S21.2 單案。S00.1 正負例各自建立獨立合成世界，分別寫入 `positive/`、`negative/`，run ID 各加 `-positive`、`-negative`。不得跨輪拼接。直接執行 `run.py` 預設選 S00.1，可加 `--negative` 只跑故意失敗的斷言。`--negative` 只允許單選 S00.1。`--all` 依同一份登錄表將每個探測各執行一次。S00.2、S07.1、S17.3、S18.3 各自建立隔離資料，其餘共用原工作台。整輪使用同一份選案、SHA 與收據。受阻數依登錄表和實際結果計算。即使已登錄探測全數成功，仍有未對應的案例時就會退出 2。有任一探測斷言失敗時退出 1。
- `run.fixture` 除 S00.2、S07.1、S17.3 與 S18.3 外載入產品版 UX4 `build_fixture("smoke")` 與 `apps/admin/tests/serve-workbench.py`。服務只監聽本輪的 127.0.0.1 動態埠。核對 test、synthetic、14 個模組、`/internal/platform/dev-identities`、`/internal/platform/world` 與 `synthetic_identities.SYNTHETIC_TENANT_ID`。合成 tenant 固定，每輪以 run ID 和程序隔離。無自訂產品 URL。
- 以 `/admin/?as=service-agent#/work` 進入 `App.tsx` 的 Workbench。在 1280、1440、1600 × 900、zh-TW、Asia/Taipei 選「近期完成」並搜尋合成案件。比對畫面與客服身分 `GET /api/v1/work-items` 讀到的 12 個 support 原件。平台管理員只讀事件轉送數與 outbox 筆數，核對前後一致及頁面寫請求為零。未驗任何業務命令、真 provider 呼叫或持久化。
- 正例必須退出 0 且三個寬度一致。負例在首個寬度取得同樣 12 筆後故意期待 13，必須退出 1、留下 FAIL 與 `completed-count`。雙例程式核對兩次收據、校驗器及 runner 退出碼，其他失敗原因均不能通過。缺瀏覽器或依賴會中止，沒有 DOM 替代。

### S02.1 模型目錄詳情與來源核對

`UX5-UAT-DEV-7` 接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 與 [UX5-CATALOG W01](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 的[來源核對](../../../docs/ux-v5/text/S02_1.txt)。僅在可啟動合成工作台的隔離環境執行。兩個 SHA 均使用受驗 checkout 的完整 40 碼，使用新目錄和唯一 run ID。

```bash
args=(artifacts/ux5-catalog --case S02.1 --channel chrome --product-sha "$TOOL" --tool-sha "$TOOL" --run-id catalog-01)
python3 "$U/run.py" "${args[@]}"
# RECEIPT_SHA256 請取自該輪執行紀錄
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

[CatalogWorld](run.py) 在選到 S02.1 時才保留 M05 註冊使用的記憶體 repository，以 [catalog_snapshot、ingest](../../../qa/test_ux_v4_catalog.py) 簽章送兩個合成模型至正式 intake。兩筆均待產品核對，紀錄版次 1、來源版次 7／4、對客說明版次 17／14。準備階段至此結束。拒讀角色依 [RBAC](../../../config/rbac-matrix.csv) 的 `list_portfolio_catalog`、`get_portfolio_catalog` 及 [M05 的 _require_staff](../../../apps/api/src/modules/catalog/service.py) 選定。業務員 `sales` 是已登入員工，沒有四種允許角色。

| 每寬操作 | [catalog.mjs](catalog.mjs) 與 [catalog_evidence](receipt.py) 保留與核對的證據 |
|---|---|
| `/admin/?as=product-operator#/catalog` | App → UX4-02・M05 → PortfolioCatalogScreen → FetchCatalogApi.list → CatalogWorkbench。觀察授權 GET 清單，核對兩列名稱、代號、策略、市場、快照與上架版次及未選中狀態 |
| 依次聚焦兩列「核對詳情」並按 Enter | PortfolioSourceDetails 使用同一份清單的選中列。探測另以相同身分 GET 該筆 ID 核對整筆內容與強 ETag。比對可見模型、法人、Pool、Agent、策略、風險、來源摘要、六組來源引用及版次、對客說明與揭露版本。一次只選中一列 |
| 按「重新載入」後重選第二列，整頁重載後重選第一列 | 各自等待新清單，確認舊詳情與按鈕選取已清空，再選取及讀回。核對每輪清單時間、HTTP 追蹤碼及來源原件 |
| 同頁切換至 `sales` | 清單及同筆詳情各 403、`forbidden`，拒讀畫面對應當輪 problem 的追蹤碼，無殘留清單、詳情、操作或來源資料。M05 每寬只新增兩筆對應的拒讀稽核 |
| 查閱副作用 | 瀏覽器只放行同源 GET，封鎖 WebSocket 和 service worker。驗寫入及外站請求均為 0，平台事件轉送、outbox、資產、待重試數不變。核對 M05 整庫前後差異，保留兩筆收件，審查與新增業務命令均為 0 |

候選 CI 的 `catalog` 步驟使用 `ci-<run_id>-<run_attempt>-catalog`。同輪保留 `catalog.exit`、`catalog.log` 和 `catalog/` 下的 `receipt.json`、`catalog.json`、`catalog-world.json`、`catalog-{list,initial,switch,refresh,reload,denied}-<width>.png`。每寬 1280、1440、1600 × 900 各有 17 筆觀察和 6 張遮住身分選單的畫面。失敗時保留階段和可取得的 `failure` 截圖。收據重算來源 SHA-256、原件和圖檔摘要，拒絕缺漏或跨輪混用。禁止保存憑證及原始授權標頭。

**接回 UX5-CATALOG**　保留資金持有法人說明、績效口徑、展示權利、說明改版、上架審查及服務影響等完整驗收。本探測只讀取所選來源，未執行 S02.2 或核准發布。未變更產品、權限、共用契約、migration 或正式設定。未連接 Pantheon、LegendFlow 或 Agora/Servant。Windows Edge 實機、89 子流程、199 例外、60 畫面、7 條 E2E 與外部驗收仍由母卡處理。

### S03.1 投資屬性與模型匹配結果

限上述授權環境。從同一份乾淨 checkout 取得完整產品和工具 SHA，使用新的目錄與 run ID。先執行第一個 Python 命令，再以該次輸出中的 `receipt SHA256` 設定 `RECEIPT_SHA256` 重驗。

```bash
args=(artifacts/ux5-matching --case S03.1 --channel chrome --product-sha "$TOOL" --tool-sha "$TOOL" --run-id matching-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

[run.MatchingWorld](run.py) 使用同輪工作台的第一位合成客戶、[M03 測試輸入](../../../qa/test_ux_v4_matching.py)及公司授權替身。限定美國市場、提供固定目錄與測試方案。產品路由、評估命令、規則與 HTTP 回應均沿用正式實作。[matching.mjs](matching.mjs) 在 1280、1440、1600 × 900 各開新瀏覽器上下文，沿用同一個合成世界。

| 操作 | 必要證據 |
|---|---|
| 審查員由 `/admin/?as=suitability-reviewer#/suitability/assessments/:id` 進入 | `App` 的 UI-08 掛載 [SuitabilityMatchingScreen](../../../apps/admin/src/screens/suitabilityMatching.tsx)。授權讀取原案後自動帶入客戶 ID 並查詢，測試不填欄位。核對評估引用、問卷與規則版本。首寬先見過期結果 |
| 只在首寬按「重新評估」，三寬都開啟「檢視需釐清事項」 | 核對 `POST /api/v1/customers/{id}/portfolio-matching/evaluations` 的 `evaluate`、If-Match、回應版本、重播旗標、冪等鍵摘要與關聯 ID。比對第 2 次評估、匹配版本 3、Profile 和規則版本。每寬在有效評次及重載時都核對「重新評估」已停用及無新資料的原因。低風險及平衡符合資格，待確認缺固定方案，跨境受市場限制，已暫停未開放。比對畫面和原件的次序、版本與原因 |
| 有效評次與重載後各操作一次「查看可申辦服務」 | 實際讀回低風險及平衡模型，按「顯示全部組合」恢復原五列與次序。分別核對頁面和釐清抽屜的「重新評估」停用狀態與按鈕關聯的說明。整份轉送紀錄只可出現一次該命令的匹配事件 |
| 整頁重載後重新查詢，再切換為業務 | 重載後再次由評估帶入同一客戶，重查結果與原回應一致。業務讀評估與另查匹配都得到 403，畫面移除資料和操作，不自動發匹配查詢。重載與拒絕均無額外寫入 |
| 對照 `matching-world.json` 和 `matching.json` | 1280 首次重評新增一筆收據、稽核與 outbox，總評估次數從 1 增至 2。僅該次轉送容許一筆匹配事件與獨立關聯的 M09 交付重試。1440 及 1600 只查詢，寫入和轉送皆為零。HTTP 合資格列另核對即時 sale_status，原收據保留當時結論。沒有交接、釐清或外站請求。只保留合成紀錄與必要摘要 |

候選 CI 的 `ux5-uat` 在字型檢查成功後獨立執行 `matching`，run ID 為 `ci-<run_id>-<run_attempt>-matching`。下載同輪的 `matching.exit`、`matching.log`、`matching/receipt.json`、兩份原件及 `matching-{result,reasons,reload,denied}-<width>.png`。失敗時保留階段與可取得的失敗截圖。以 Actions 的 SHA、run ID 和收據摘要重驗。各 CI 探測分開選案，不能拼成一次 `--all`。

完整 S03.1 的無合適組合、來源不可得、未決命令跨程序恢復、會員選擇及重大變更仍由 UX5-MATCH 與母卡驗收。此處只驗成功命令後的重載。合成公司授權與記憶體原件不涵蓋正式政策、資料庫持久化或外部網站。

### S07.1 簽署前資格判定

**目前正式 App 的離線診斷為 FAIL。** [SignScreen](../../../apps/admin/src/screens/research.tsx) 把非空的 `credentialId` 視為合格。[SignatureConfirmation](../../../apps/admin/src/features/report_signature/SignatureConfirmation.tsx) 因此顯示「資格有效」並啟用確認簽署。產品修正接回 [UX5-RESEARCH W03](../../../project/ux-v5-workpackets/UX5-RESEARCH.md)。`UX5-UAT-DEV-13` 只把 [S07.1](../../../docs/ux-v5/text/S07_1.txt) 的這項檢查接到 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md)，保留 [UC-07](../../../docs/ux-v5/text/UC_07.txt)、S07.2 和完整業務驗收。

限上述授權環境，使用新的輸出目錄和 run ID。兩個命令分別執行，從第一個命令的輸出取得 `RECEIPT_SHA256`。退出 1 仍要保存原件並以相同參數重驗。不得使用 S00.1 的 `--negative`。Windows 桌面改用 `--channel msedge`。

```bash
args=(artifacts/ux5-research --case S07.1 --channel chrome --product-sha "$TOOL" --tool-sha "$TOOL" --run-id research-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

- [ResearchWorld](run.py) 使用正式 `PlatformRuntime.bootstrap`、`create_app` 和獨立合成 repository，完全不跑會簽署發布的工作台種子。預載 M05、M06 共用研究來源、M07 凍結預覽與 People 私有暫存投影。人員投影含另一張資格、訓練、複核，讓正式 `PeopleAuthenticator` 保留 `analyst` 和 `analyst_signer`。本次輸入的隨機 UUID 不在人員投影或 M07 資格目錄。預覽中的必要覆核 ID 僅是合成引用，沒有執行覆核或建立審查決定。這些資料不能證明正式簽署前置條件已成立。
- [research.mjs](research.mjs) 經 `/admin/?as=analyst-signer#/report-versions/:id/sign` 載入 App 的 UI-16。每寬只讀一次 `GET /api/v1/report-versions/{id}`，核對 `ready_to_sign`、`allowed_actions`、報告 v3、資源版本 4、ETag `"4"`、內容和整包摘要。讀取空值，再於「資格憑證 ID」輸入未核實的 UUID。兩次都須顯示「資格未確認」、停用按鈕並連結阻擋原因。角色可見的送簽動作不能證明特定憑證有效。探測不點擊、不送出。瀏覽器擋下寫入、外站與 WebSocket，ASGI 另拒絕非 GET。
- [research_evidence](receipt.py) 逐寬核對 `research.json`、`research-world.json`、`research-{empty,unverified}-{1280,1440,1600}.png`。以 ASGI 本文摘要、追蹤碼及時間對回瀏覽器 GET，並核對三筆 M07 讀取稽核。比對 M07 除讀取稽核外的全部狀態、M08 快照、簽署服務工作階段、命令帳、outbox 和平台計數。簽署請求、簽章、發布與新增命令必須為零。兩階段的資格、按鈕和原因均由校驗器重新判定。即使判為 FAIL，仍要求同版、同輪、全部樣本與六張圖。缺證時退出 2，不給執行信用。只保留合成欄位，禁止輸出授權標頭。
- 本卡未改 CI。候選工作會執行離線 pytest 與既有瀏覽器步驟。S07.1 的 Chrome 和 Windows Edge 原件須由授權環境另跑上方命令取得。修復後用同版重跑，人工核對畫面與操作。完整整包預覽、本人再驗證、送簽、核驗、自動發布及正式供應商均另驗。

### S08.1 發布清單、逐會員交付與原始回執

`UX5-UAT-DEV-10` 接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 和 [UX5-DELIVERY W02](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的[部分查閱步驟](../../../docs/ux-v5/text/S08_1.txt)。`delivery.mjs::delivery` 的範圍為 `publication_member_receipt_read`。在授權環境以同一提交和新 run ID 收證，保留執行紀錄印出的 SHA256 供重驗。

```bash
U=tests/e2e/ux5_uat
SHA=$(git rev-parse HEAD)
args=(artifacts/ux5-delivery --case S08.1 --channel chrome --product-sha "$SHA" --tool-sha "$SHA" --run-id delivery-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

- [run.build_worlds](run.py) 只在選取 S08.1 時，於既有工作台播種期間使用 `FakeChannelSendPort.send`。沿用 [UX4 delivered_receipt](../ux4_uat/windows/manual_scenarios.py) 經正式 M09 webhook 處理合成回呼及重播。開始查閱前已有一筆已套用回執。用 M07 已簽通道文字雜湊、M08 簽章、受眾與權益版本、M09 交付與回呼紀錄交叉核對。沒有外部傳送。
- [App](../../../apps/admin/src/App.tsx) 從 `/admin/?as=service-agent#/publications/synthetic-id` 進入 UI-17。正式 `routeParam` 將此路由佔位值解為清單。[PublicationScreen 和 DeliveriesScreen](../../../apps/admin/src/screens/research.tsx) 以合成人員 `human`、`service_agent` 讀取。查閱時保留 actor ID 及角色，不保存授權標頭。清單的「追蹤逐會員交付」會導向 `#/deliveries?publication=<id>`。M09 讀取清單後按發布 ID 篩選，選列才另讀 M08 原件。
- [delivery.mjs](delivery.mjs) 在 1280、1440、1600 × 900 各觀察下列六步，遮住身分選單並保存 `delivery-<步驟>-<寬度>.png`。鍵盤記錄來自取得焦點的控制項收到的可信 keydown。每寬限時 60 秒，失敗會留下失敗階段及可取得的畫面。

| 步驟 | 操作與對應的 GET（省略 `/api/v1`） | 必核對的畫面或結果 |
|---|---|---|
| publication | `/publications?limit=50`，Enter 展開簽署與受眾快照 | 發布 v1、報告版本、簽章、受眾快照與雜湊。撤回與更正停用 |
| deliveries | Tab 到追蹤按鈕，Enter 讀 `/deliveries?limit=50` | 遮罩會員、交付 v3、渠道、供應商識別碼。分列受理 1、送出 0、送達 1、已讀 0 |
| receipt | Enter 查看原始回執，讀 `/publications/<id>` | 清單與原件一致，ETag 為 `"1"`。會員、報告、權益 v2、內容 SHA256、回執、事件、時點、資產與回呼雜湊相符。對帳停用 |
| denied | 換 `sales` 讀同一交付清單，正式 403 | 不殘留會員、交付明細或回執。畫面顯示 M09 問題本文參考碼，平台回應標頭的關聯 ID 另記 |
| failed | 換回客服，在瀏覽器中斷一次交付 GET | 顯示「交付清單載入失敗」及重新載入。無舊明細，無 ASGI 回應 |
| retry | Enter 重新載入，讀同一交付清單並鍵入會員 ID 前八碼 | 回到同一交付版本，不自動選取原明細 |

[delivery_evidence](receipt.py) 核對每寬六個 API 請求、五筆 ASGI HTTP 原件、M08 和 M09 各兩筆成功讀取稽核。比對回應與伺服器紀錄的順序、時間、雜湊、身分、路徑、狀態、版本及關聯 ID，再從資料重建畫面。全選時本探測在其他命令後執行，從第一筆發布或交付 GET 起核對完整 M08/M09 儲存狀態（僅容許新增指定讀取稽核）、命令、outbox、資產、重試及事件計數。外站及業務寫請求均須為零。禁止重用同寬截圖或跨版本、選案、瀏覽器與 run ID 拼接。

[CI](../../../.github/workflows/ci.yml) 的 `ux5-uat` 使用相同 checkout 執行 `delivery` 及收據重驗。run ID 為 `ci-<run_id>-<run_attempt>-delivery`。保留 `delivery.exit`、`delivery.log`、`delivery/{delivery.json,delivery-world.json,receipt.json}` 和截圖。Chrome 原件由同候選的 hosted job 收集。Windows Edge 須另在授權 Windows 桌面使用 `--channel msedge`、新目錄和新 run ID。合併後由母卡按整合 SHA 重新收證。實際簽署、權益政策、多會員私密隔離、查詢供應商、重送、更正撤回、外部串接和整條 UC-08、E2E-02／07 均未由本案驗收。

### S09.1 會員專屬組合工作頁

`UX5-UAT-DEV-6` 接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 及 [UX5-MEMBER W01](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的 UC-09-A。只驗已具備有效契約、分析用途及合成來源的本人工作區。限可啟動合成工作台的授權環境，兩個 SHA 均取當輪完整 checkout，輸出至全新目錄。

```bash
args=(artifacts/ux5-member --case S09.1 --channel chrome --product-sha "$TOOL" --tool-sha "$TOOL" --run-id member-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

`run.seeded_workbench` 只在選到會員時讓合成乙走完專屬契約開戶，沿用 UX4 的 `DedicatedSeeder`、測試公司能力及 `source_for`。甲保留原方案。M02 命令依強 ETag 從初始 1 到本人授權 2，再由主管綁定來源到 3。只授權專屬投組分析。這兩筆是準備資料，沒有代替畫面提交命令或改寫 HTTP 回應。共選 S03.1 時在兩戶評估前載入目錄，最後才更新甲的 Profile，避免匹配查詢時另觸發乙的自動重評。

| 每個寬度的操作 | [member.mjs](member.mjs) 與 [receipt.py](receipt.py) 核對內容 |
|---|---|
| 本人 `/admin/?as=member-b#/entitlements` | App 的 UI-06 → EntitlementsScreen → MemberPortfolioScreen。讀本人契約和可撤回授權清單，聚焦契約按 Enter。核對狀態、版本 3、ETag、權益效期、用途、授權第 1 版、Profile 版本、政策、來源時點和 Portfolio 引用。本人回報未勾選 |
| 重新載入 | 詳情由元件狀態控制。整頁重載回清單，重讀兩份清單並用鍵盤重開同一契約。核對詳情全文、授權與來源、畫面欄位和版本 |
| 切換至合成甲 | 兩份清單皆空，畫面移除乙的資料及操作，沒有自動再讀乙的詳情。用甲身分直接 GET 乙的契約須回 404、`MEMBER_WORKSPACE_NOT_FOUND` 且不帶乙的資料 |
| 讀取零寫入 | 僅放行同源 GET。每寬寫入、外站請求均為 0，outbox、轉送、資產、待重試計數不變。會員 aggregate、M02 有效綁定、兩份命令收據與各自的稽核和事件前後一致 |

CI 的 `member` 步驟用 `ci-<run_id>-<run_attempt>-member`。下載同輪 `member.exit`、`member.log` 與 `member/` 下的 `receipt.json`、`member.json`、`member-world.json`、`member-{list,initial,reload,denied}-<width>.png`。從執行紀錄取 SHA256 重驗。每寬 1280、1440、1600 × 900 都要完成 13 筆觀察，失敗記錄階段並嘗試保存 `failure` 截圖。原件只含合成資料，不輸出授權標頭與冪等鍵。

**接回 UX5-MEMBER**　目前入口以契約按鈕進入詳情，重載需重選。原稿的啟用條件抽屜、請求資料更新、細分用途限制及資料品質門檻仍須由會員工作包核對。本探測不授予 S09.2、UC-09 全流程、UC-10 或真實研究與交付驗收。保留 UX5-FOUNDATION、UX5-RESEARCH、Windows Edge 實機、89 子流程、199 例外、60 畫面、7 條 E2E 及全部母卡外部驗收。正式政策待核定，外部供應商未接線。

### S14.2 同案服務查閱

`UX5-UAT-DEV-8` 接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 及 [UX5-SERVICE W01、W03](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的[同案工作頁](../../../docs/ux-v5/text/S14_2.txt)。僅在允許啟動合成工作台的隔離環境執行下列命令。產品與工具使用同一受驗 checkout 的完整 SHA，指定新目錄與唯一 run ID。Windows 桌面另用可見的 `--channel msedge`。

```bash
args=(artifacts/ux5-service --case S14.2 --channel chrome --product-sha "$PRODUCT" --tool-sha "$TOOL" --run-id service-01)
python3 "$U/run.py" "${args[@]}"
# 使用這次 runner 印出的 receipt SHA256
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

[ServiceWorld](run.py) 保留 [Seeder](../../../apps/api/src/longhao_platform/synthetic_seed.py) 已有的合成回覆案，再用 [qa.open_case 與 qa.detail](../../../qa/test_ux_v4_service.py) 為同一客戶開立另一筆帳務案、附上契約及一筆內部筆記。兩筆案件共用客戶，案件 ID、版次與時間軸不同。準備完成後，M13 共 15 案、13 筆互動、12 次結案、1 筆合成發送與 1 次嘗試、28 筆 outbox。這些寫入只計入 fixture。

| 每寬操作 | [service.mjs](service.mjs) 觀察與 [service_evidence](receipt.py) 重驗 |
|---|---|
| `/admin/?as=service-agent#/support` | 正式 App → UI-26 → ServiceWorkspaceQueueScreen → ServiceCaseQueue。對照授權 GET 的 support 清單及可見主旨、通路、遮罩客戶、分類、優先、期限與承辦。以 Enter 開啟目標列 |
| UI-27 `/support/:id` | ServiceWorkspaceCaseScreen 的「處理與履約」先核對標題、承辦、期限、契約與版次。點「案件歷程」進 SupportCaseScreen → CaseDetail。兩分頁經 FetchM13Api 讀回同案，逐次核對路由、ID、強 ETag、版本、結案限制、關聯引用與兩條時間軸。結案、重開均停用 |
| 返回佇列換案、整頁重載 | 先驗 v2 新案的契約及內部筆記，換至 v3 已指派案，驗草稿、核定及合成通路接受。核對舊案引用已清除。`accepted` 保持未確認送達。重載保留 v3 路由，從預設工作分頁再進案件歷程，要求新 HTTP 原件 |
| 同頁切換 `sales` | [RBAC](../../../config/rbac-matrix.csv) 與 [M13 授權](../../../apps/api/src/modules/service_cases/service.py) 的讀取角色不含 sales。兩個分頁與返回佇列共 8 次 GET 均須 403 `forbidden`，驗拒讀訊息、清除案情與表單。M13 problem ID 和外層 middleware 的 HTTP 追蹤碼分別核對 |
| 副作用 | 瀏覽器只放行同源 GET，封鎖 WebSocket、service worker。寫請求與外站請求均須 0。平台事件、outbox、資產、待重試數不變。由第一次直接查案開始比對 M13 repository 快照，僅允許每寬 23 筆對應的成功讀取稽核。S00.1 的 work-items 內部查詢另計 |

- 每寬 1280、1440、1600 × 900 有 11 個步驟、31 筆 HTTP 及 5 張遮蔽身分的截圖。ASGI 旁錄只比對正式回應，保留時間、HTTP 追蹤碼和白名單欄位的 SHA-256。瀏覽器記錄合成回應本文、角色、路徑與相關標頭值，排除授權標頭。逐步交叉核對兩側原件，同一步內並行請求可亂序完成。收據綁定三寬觀察、選案、入口、圖片雜湊、雙 SHA 與 run ID。
- [候選 CI](../../../.github/workflows/ci.yml) 的 `ux5-uat` 以 `ci-<run_id>-<run_attempt>-service` 執行，runner、重驗任一失敗即失敗。保存 `service.exit`、`service.log`、`service/receipt.json`、`service/service.json`、`service/service-world.json` 和 `service/service-{queue,initial,switch,reload,denied}-<width>.png`。失敗另記階段及可取得的 `service-failure-<width>.png`。共用的 admin 依賴安裝移至 offline 與 dom 之前。
- **回報 UX5-SERVICE**。現有入口分為工作與歷程兩頁，整頁重載回工作分頁。原稿「儲存處理、轉交權責人、送專業覆核、預覽對客回覆」與完整來源、交接、恢復仍須由產品卡逐項核對。本探測沒有執行互動、退款、通知、結案或成本命令。S14.1、S14.3、UC-14、E2E-04 及其他未選案不取得通過證據。

### S15.1 收款對帳清單與來源查閱

`UX5-UAT-DEV-14` 接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 和 [UX5-LEDGER W01、W02](../../../project/ux-v5-workpackets/UX5-LEDGER.md) 的 UC-15-A 步驟 2、3 查閱部分。對照 [S15.1 原稿](../../../docs/ux-v5/source/S15_1.dc.html)，本案只驗合成工作台已有的未配對清算差異。原付款為空，不能據此認定已收款、完成配對或啟用權益。

**實機限授權環境。** 從同一乾淨 checkout 執行 [run.py](run.py)，每輪用新目錄和 run ID。Windows 可見桌面另用 `--channel msedge`。用當次紀錄中的 `receipt SHA256` 設定 `RECEIPT_SHA256` 後重驗。

```bash
U=tests/e2e/ux5_uat
SHA=$(git rev-parse HEAD)
args=(artifacts/ux5-reconciliation --case S15.1 --channel chrome --product-sha "$SHA" --tool-sha "$SHA" --run-id reconciliation-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

[reconciliation.mjs](reconciliation.mjs) 走 [App](../../../apps/admin/src/App.tsx) 的 UI-28 [FinanceReconciliationScreen](../../../apps/admin/src/screens/finance.tsx)。[RBAC](../../../config/rbac-matrix.csv) 對清單與來源均授權 `finance_operator`。覆核命令屬於 `finance_checker`，探測不使用該權限。

| 階段 | 同一寬度必須觀察的行為 |
|---|---|
| `list` | 從 `/admin/?as=finance-operator#/finance/reconciliation` 進入。比對 `GET /api/v1/finance/reconciliation-items?limit=30` 所有列、欄位、幣別、狀態與可操作按鈕。合成頁只有一列 `unmatched_settlement`，應收 0、實收 1200 TWD，沒有下一頁。清單無 ETag |
| `source` | 在「重新整理」按 Tab 至「查看來源」，以 Enter 啟動查閱，核對焦點和兩次可信鍵盤事件。比對 `GET /api/v1/finance/reconciliation-items/{id}/source` 的完整 item、版本 1、強 ETag `"1"` 與 [StatementDetails](../../../apps/admin/src/features/finance/TraceDetails.tsx) 的 PSP、批次、原交易、結算日、銀行入帳行、總額 1200、費用 24、淨額 1176 TWD、附件 ID 和 SHA-256 |
| `linked`、`reload` | 按鈕只改 React 選取狀態。另以已選 ID 進入正式 `#/finance/reconciliation?item={id}`，再整頁重載並確認瀏覽器導覽類型為 `reload`。兩次都須有新清單及同版來源。未聲稱按鈕自動更新網址 |
| `denied` | 保留同一深連結切換為 `sales`。兩項 GET 都須 403，錯誤文字各自對應當次 problem 追蹤碼，清單、原始證據、金額及附件均須消失。另用 [TwoTenantAuthenticator](../../../qa/test_ux_v4_finance.py) 核對另一租戶的財會人員讀同一來源為 404 |

[ReconciliationWorld](run.py) 重用 [finance_operations](../../../apps/api/src/longhao_platform/synthetic_seed.py) 的清算匯入與原始附件。瀏覽器阻擋非 GET、外站、WebSocket 和 service worker，API 只放行清單及該筆來源。查閱前後比對 M14 整庫快照、命令、付款、退款、分錄、清算、outbox、平台稽核與假 provider 提交和查詢次數。單選不建立 S16.2 的逾時退款。合選時先完成 S16.2，用首筆對帳請求前的快照切開兩案稽核，先前的一次合成提交必須維持一次。

[reconciliation_evidence](receipt.py) 綁定選案、雙 SHA、同輪 ASGI 摘要、時間、追蹤碼、畫面和計數。1280、1440、1600 × 900 各需 8 筆 GET、6 筆唯一 M14 成功查閱稽核、2 筆 HTTP 拒讀。M14 先拒絕無權角色，403 不會產生業務命令稽核。保存 `reconciliation.json`、`reconciliation-world.json`、每寬五張遮蔽身分的 `reconciliation-<階段>-<寬度>.png` 及 `receipt.json`。同一步並發的清單與來源可亂序完成。資料完整但畫面錯誤時保留 `FAIL`，缺證或錯版不給執行信用。候選 CI 跑離線測試，沒有新增瀏覽器工作流程。

### S15.2 收入認列批次查閱

`UX5-UAT-DEV-19` 接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 與 [UX5-LEDGER W01、W04](../../../project/ux-v5-workpackets/UX5-LEDGER.md) 的 UC-15-B 批次查閱部分。[設計原稿](../../../docs/ux-v5/text/S15_2.txt) 中的提交、覆核、入帳、關帳、更正及外部回執仍由原工作包驗收。這裡只選 `S15.2`，不給 UC-15-B、UC-15-F 或 E2E 通過信用。

[RevenueWorld](run.py) 單獨啟動 test、memory、synthetic App，合選時也與其他探測隔離。沿 [Seeder](../../../apps/api/src/longhao_platform/synthetic_seed.py) 的 `seed_configuration`、`onboard_customer` 建立一筆合成收款，再經 [M14 正式服務](../../../apps/api/src/modules/finance_control/service.py) 建立前期試算與本期認列。試算政策字串含該輪 binding 的 SHA-256。本期由另一個合成覆核身分帶原計算摘要與 ETag 核准。以上皆為準備資料，政策、稅額與金額只作合成對照，正式政策待核定。

[revenue.mjs](revenue.mjs) 從 `/admin/?as=finance-operator#/finance/revenue` 進入 [UI-30 FinanceRevenueScreen](../../../apps/admin/src/screens/finance.tsx)。[receipt.py](receipt.py) 的 `revenue_evidence` 要求下列每寬 8 筆業務 GET，路徑以 `/api/v1` 為前綴。配對依 HTTP 追蹤碼與 ASGI 原件摘要，同階段的清單和分析請求允許並行。

| 每寬階段 | 必要讀取與畫面判定 |
|---|---|
| `list` | `finance/revenue-runs?limit=30` 兩列，核對順序、期間、狀態、未稅金額。[AnalyticsWorkbench](../../../apps/admin/src/features/analytics/AnalyticsWorkbench.tsx) 同時查 `analytics/metrics`，以台北當月、`mode=module_data` 再查 `analytics/service-economics`，必須帶首筆摘要的 `as_of`。核對分析版本及當期已認列來源。 |
| `calculated`、`posted` | 從「重新整理」依實際列序按 Tab、Enter，各讀 `finance/revenue-runs/{id}` 一次，強 ETag 分別為 `"1"`、`"2"`。清單原件與詳情逐欄相等。前期為零，沒有分錄。本期依 `service_period_straight_line_v1` 顯示未稅 34285.71 TWD、預收餘額 1714.29 TWD、1 筆。直接比十進位字串與幣別，重算兩份計算摘要，核對總帳索引和借貸兩行。 |
| `denied` | 同頁切換至 `sales`，清單及 `analytics/metrics` 各回 403。清單、選取、輸入、明細與分析資料清空，檢查含隱藏文字的拒讀畫面。不得繼續讀成本或自動讀舊批次。 |
| `denied_detail` | 在空白查詢欄重新輸入本期 ID，按 Enter 讀原明細須回 403，僅保留自行輸入的值與拒讀訊息。另在準備期以 [TwoTenantAuthenticator](../../../qa/test_ux_v4_finance.py) 核對跨租戶財會查同一批次為 404。 |

瀏覽器封鎖外站、WebSocket、service worker 與非 GET。App 外層 `ReadOnlyWorld` 拒絕寫入並旁錄全部 API，額外或遺漏請求均不通過。查閱前後 M14 整庫僅可增加每寬 3 筆對應的成功讀取稽核。比對認列、journal、收款、退款、命令、outbox、M12 整庫及其應付獎金、調整、付款批次與明細。現有模組尚無完整供應商應付子帳，S15.3 仍由 UX5-LEDGER W03 驗收。無 API、事件、migration 或產品變更，未連真實金流。

#### 授權環境重跑

從同版乾淨 checkout 執行。每輪用新目錄和唯一 run ID，保存 runner 印出的 `receipt SHA256` 供重驗。Windows 桌面改用 `--channel msedge`，另取一輪識別和目錄。

```bash
U=tests/e2e/ux5_uat
SHA=$(git rev-parse HEAD)
args=(artifacts/ux5-revenue-01 --case S15.2 --channel chrome --product-sha "$SHA" --tool-sha "$SHA" --run-id revenue-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

Windows PowerShell 另一次可見 Edge 驗證使用下列命令。兩種環境的 `RECEIPT_SHA256` 都要取自當輪輸出。

```powershell
$sha = git rev-parse HEAD
$probeArgs = @("artifacts/ux5-revenue-edge-01", "--case", "S15.2", "--channel", "msedge",
               "--product-sha", $sha, "--tool-sha", $sha, "--run-id", "revenue-edge-01")
python tests/e2e/ux5_uat/run.py @probeArgs
$receiptDigest = Read-Host "當輪 receipt SHA256"
python tests/e2e/ux5_uat/receipt.py @probeArgs --receipt-sha256 $receiptDigest
```

保留 `revenue.json`、`revenue-world.json`、`receipt.json`、`revenue-<階段>-<寬度>.png` 共 15 張遮蔽身分的實圖。三寬為 1280、1440、1600 × 900。完整觀察與顯示不符時記錄 `FAIL`，缺證、混版或混輪拒收。CI 的 `ux5-uat` 在 offline 步驟收集 [test_revenue.py](test_revenue.py)，瀏覽器入口限授權環境。VM 未啟動伺服器或瀏覽器。三寬實圖、可信鍵盤事件、Windows Edge 實機與母卡外部驗收均為 `NOT_RUN`。

### S16.2 退款結果未知與查原筆

`UX5-UAT-DEV-11` 接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 與 [UX5-REFUND W03](../../../project/ux-v5-workpackets/UX5-REFUND.md)。[refund.mjs](refund.mjs) 的 `refund_unknown_read` 只驗 [UC-16-C](../../../project/reviews/2026-12-15-ux5/flow-acceptance.json) 第一步的原案查閱及防重送。對照 [S16.2 原稿](../../../docs/ux-v5/text/S16_2.txt)，目前「查詢原筆」重讀 M14，另有「前往作業與事件查原單」連結。此處未查外部 PSP 或銀行，未處理明確失敗、拒付、恢復與帳務結清。

只在授權環境以乾淨 checkout、新目錄和本輪唯一 run ID 執行。Windows 可見桌面另選 `msedge`。重驗時沿用當輪保存的收據雜湊。

```bash
U=tests/e2e/ux5_uat
SHA=$(git rev-parse HEAD)
args=(artifacts/ux5-refund --case S16.2 --channel chrome --product-sha "$SHA" --tool-sha "$SHA" --run-id refund-01)
python3 "$U/run.py" "${args[@]}"
# RECEIPT_SHA256 取自這次 runner 的輸出
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

| 階段 | 原始碼與必要觀測 |
|---|---|
| 準備合成案件 | [RefundWorld](run.py) 取 member-a 原付款和收入認列，以 [refund_body、approve_and_send](../../../qa/test_ux_v4_finance.py) 試算、申請 500 TWD、異人核決，由退款服務執行。限 test、synthetic 與同一 FakeRefundProvider。timeout 後第二次執行命令依原鍵查詢，提交維持一次。核對 repository 與原付款、版本 6、`reconciliation_required`，沒有確認回執或調帳。這些命令屬資料準備。 |
| 初次進入、鍵盤查原筆、整頁重載 | 以 `/admin/?as=finance-operator#/finance/refunds/:id` 開 [UI-29 的 RefundDetails](../../../apps/admin/src/screens/finance.tsx)。從「重查進度」按 Tab 至「查詢原筆」，Enter 後與整頁 reload 各讀原案。以瀏覽器導覽類型 `navigate`、`reload` 區分新進入與整頁重載。三次 GET `/api/v1/finance/refunds/{id}/impact` 都對回原退款、付款、強 ETag、核准額與未確定提示。檢查原單連結、兩個唯讀按鈕及無執行表單。 |
| 身分隔離 | 同頁切換 sales，正式 GET 原退款回 403，清除舊明細。另以 TestClient 驗 sales 讀 impact 403，沿用 TwoTenantAuthenticator 讓同財會角色在其他租戶讀退款及 impact 均 404。核對伺服器解析的身分及完整錯誤本文。 |
| 收據 | [refund_evidence](receipt.py) 對照 `refund.json`、`refund-world.json` 及三寬各四張 `refund-{initial,lookup,reload,denied}-<width>.png`。檢查同版、選案、身分、原始回應雜湊、關聯 ID、順序與時間。每寬四筆已驗證身分的 GET，允許開頁時先收到原路徑的匿名 401。三寬共九筆成功讀取稽核。M14 全庫快照只允許追加指定讀取稽核，原鍵與全部 `submit_calls` 均須 1 → 1，寫入和外站請求均須為零。 |

只選 S16.2 時，UC-16-C 的 N01、E01、E02 仍為 `NOT_RUN`。另選 UC-16-C 可執行 N01、E01 局部探測，E02 仍為 `BLOCKED`。另選 E2E-05、E2E-07 會進入獨立的跨部門驗證，兩個畫面或局部帳務收據都不能替代。缺瀏覽器、錯版或證據不全不給畫面信用。母卡保留完整流程、原相依及外部驗收。

[候選 CI](../../../.github/workflows/ci.yml) 的 `ux5-uat` 使用 `ci-<run_id>-<run_attempt>-refund`，把同一 checkout 的 `UX5_SHA` 傳給產品與工具。runner 成功後以當輪印出的 SHA256 重驗收據，任一步失敗都保留非零退出碼。從 `ux5-uat-<run_id>-<run_attempt>` 取回 `revisions.txt`、`refund.exit`、`refund.log` 與 `refund/` 下的 `receipt.json`、`refund.json`、`refund-world.json` 和 `refund-*.png`。失敗時僅保存實際產出的檔案。

### S19.1 人員資格與權限查閱

`UX5-UAT-DEV-9` 接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 的同版入口與角色觀察，對應 [S19.1 原稿](../../../docs/ux-v5/source/S19_1.dc.html) 及 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 的部分資格查閱。僅在允許啟動合成工作台與瀏覽器的隔離環境執行。兩個 SHA 都指定本次受驗 checkout 的完整提交，使用新目錄及唯一 run ID。

```bash
args=(artifacts/ux5-people --case S19.1 --channel chrome --product-sha "$PRODUCT" --tool-sha "$TOOL" --run-id people-01)
python3 "$U/run.py" "${args[@]}"
# RECEIPT_SHA256 取自此輪 runner 輸出
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

由 `/admin/?as=hr-supervisor#/admin/access` 掛載 [App](../../../apps/admin/src/App.tsx) → UI-33 → [AccessScreen](../../../apps/admin/src/screens/operations.tsx) → [PeopleWorkbench](../../../apps/admin/src/features/people/PeopleWorkbench.tsx)。[people.mjs](people.mjs) 監看 [usePeopleQuery](../../../apps/admin/src/features/people/api.ts) 實際發出的 GET。身分使用本輪合成名冊。既有 [provision_signer_eligibility](../../../apps/api/src/longhao_platform/synthetic_seed.py) 已由人資作業員提出、另一位主管核決三筆異動。

| 每寬畫面 | 觀察與 [people_evidence](receipt.py) 核對項目 |
|---|---|
| `initial` | 對照 `GET /api/v1/people/staff` 全部選項、身分 ID 與任職狀態。首列客戶作業員詳情為第 1 版，強 ETag 為 `"1"`，無異動沿革 |
| `switch` | 下拉選單換至簽章分析師。以鍵盤展開資格登錄，對照實際 `GET /api/v1/people/staff/{staff_id}`、清單、職務、版本 7、強 ETag、資格、憑證、期限、訓練與複核摘要，逐筆核對提出人、證據與核決人 |
| `reload` | 整頁重載，確認新文件的導覽類型與新一輪清單、首列詳情和版本。現行選取狀態在元件內，重載會回首列。展開待公司核定項目，規則維持 synthetic／TBD |
| `reselect` | 重新選同一簽章分析師，核對新 GET 與先前第 7 版一致。鍵盤展開職權定期複核，對照台北時間、原始期限及核決依據。待核定項目仍展開 |
| `denied` | 同頁改選 `member-a`，App 的清單 GET 及探測另發的同一分析師詳情 GET 都須為 403 `PEOPLE_STAFF_REQUIRED`。拒讀畫面參考碼與清單回應相符，舊資料、選項與表單清除。一般員工如 sales 依 [PeopleService](../../../apps/api/src/modules/people/service.py) 仍可查本人 |

[PeopleWorld](run.py) 在正式 ASGI 邊界保存每筆回應的時間、追蹤碼與摘要。每寬 8 筆 GET 都須對應同輪原始回應。兩次合法拒讀按操作與追蹤碼分列於 `denied_reads`。此 GET 路徑不進命令匯流排，平台新增命令稽核 `audits` 應為空。從首次 People 讀取起，比對 [SQLitePeopleRepository](../../../apps/api/src/modules/people/repository.py) 的 6 筆既有命令計數、完整投影摘要、共用命令收據及 outbox 數。其他探測先前的寫入留在各自範圍內。頁面僅放行同源 GET，封鎖 WebSocket 與 service worker，寫請求、外站請求及業務命令增量均須為 0。事件轉送、資產、待重試數不變。

[候選 CI](../../../.github/workflows/ci.yml) 的 `ux5-uat` 使用 `ci-<run_id>-<run_attempt>-people`。保留 `revisions.txt`、`people.exit`、`people.log`，以及 `people/` 的 `receipt.json`、`people.json`（原始合成回應與畫面觀察）、`people-world.json` 和 `people-{initial,switch,reload,reselect,denied}-<width>.png`。1280、1440、1600 × 900 各五張，遮住身分選單。失敗時另記階段並嘗試截取 `people-failure-<width>.png`。不保存授權標頭或命令鍵。runner 或重驗非零都會使必要檢查失敗。

**範圍**　現有清單為下拉選單，查閱既有核決結果。未送出異動、補證、指派代理、交接、撤權或簽署。資格過期、未生效、核驗來源故障等狀態和完整 UC-19、UC-21、公司政策、IdP、Windows Edge 實機及最終整合版驗收均由原工作包保留。

### S20.1 年度稽核計畫與抽樣

限上述授權環境。單獨執行時用新的輸出目錄，同一完整提交為產品與工具版本。Windows 可見 Edge 留在原授權環境，另給唯一 run ID 和 `--channel msedge`。

```bash
python3 "$U/run.py" artifacts/ux5-audit --case S20.1 --channel chrome \
  --product-sha "$TOOL" --tool-sha "$TOOL" --run-id audit-01
```

1. `run.AuditWorld` 沿用同輪工作台、`qa.test_ux_v4_audit.source_event` 建立的 M14 內控例外、合成 tenant 與授權讀頁。在測試實例替換上游來源，提供凍結的失敗與拒絕事件、來源證明和草案規則 `sha256-rank-v1`（種子 `synthetic-ux5`，取 3 筆）。只有可讀來源從 2 筆增到 3 筆。這是測試設定，正式 M14 證明介面和公司抽樣政策仍待接回。
2. `audit.mjs::audit` 在 1280、1440、1600 × 900 各建立一份計畫，使用同一組來源。從 `/admin/?as=internal-auditor#/audit/evidence` 進「稽核計畫與改善」，主辦建立、`audit-reviewer` 核定、主辦選樣。核對 `POST /api/v1/audit/plans/{id}/samples` 的 409、`AUDIT_POPULATION_INSUFFICIENT`、可見補正提示與重讀版本 2 無樣本／封包。來源補齊後按「重新載入」，依序選成功、失敗、拒絕事件，核對版本 3–5，封存至版本 6。重讀計畫及每筆唯讀證據。所有計畫命令都由正式表單送出。
3. `audit.json` 留存身分、步驟、HTTP 結果與原件讀回。`AuditService._view` 刻意隱藏鎖樣細節，結束時由同一測試程序從記憶體取出已提交的 `population`、`sample_lock`、樣本與封包，和獨立來源證明一起寫入 `audit-world.json`。不新增產品端點。`receipt.audit_plan` 逐寬核對範圍、核定時點、來源 v1／v2、清單雜湊、排名、快照、鎖樣版本及封包摘要。保留 `audit-gap-<width>.png`、`audit-locked-<width>.png`。操作失敗記錄階段並嘗試截取 `audit-failure-<width>.png`，繼續其餘寬度。缺證據、版本不符或未完成必要斷言均無法通過。
4. 同 repo 的候選 CI 在 `ux5-uat` 使用同一 checkout，字型步驟成功後，即使 `pair` 失敗也會獨立執行 `audit`。run ID 為 `ci-<run_id>-<run_attempt>-audit`。執行器退出 0 後再以印出的雜湊執行校驗器。任一步非零都傳回 job。下方同一 Actions artifact 另收 `audit.exit`、`audit.log` 與 `audit/` 中已有的 JSON 和截圖。缺服務或啟動失敗可無截圖。下載後以 Actions 中的 SHA、run ID、收據雜湊及實際目錄重驗。

```bash
python3 "$U/receipt.py" artifacts/ux5-audit --case S20.1 --channel chrome \
  --product-sha "$TOOL" --tool-sha "$TOOL" --run-id audit-01 --receipt-sha256 "$RECEIPT_SHA256"
```

### S21.2 恢復佇列與未知退款原筆

`UX5-UAT-DEV-15` 接回 [UX5-UAT W01、W02、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 和 [UX5-OPS W01、W02](../../../project/ux-v5-workpackets/UX5-OPS.md) 的查閱部分。依 [UC-21-C](../../../docs/ux-v5/text/UC_21.txt)、[S21.2](../../../docs/ux-v5/text/S21_2.txt) 和 [States](../../../docs/ux-v5/text/States.txt)，驗證未知時保留原操作與等待狀態。只選 S21.2，UC-21-C 的完整流程、例外與 E2E-07 均未取得整案通過。

以下命令限可啟動合成工作台的授權環境。先在受驗 checkout 執行第一條 Python 命令，保存該輪印出的 `receipt SHA256` 作為 `RECEIPT_SHA256`，再以相同選案重驗。下載 CI 原件後只需用當輪目錄、版本、run ID 及摘要執行第二條命令。

```bash
U=tests/e2e/ux5_uat
SHA=$(git rev-parse HEAD)
args=(artifacts/ux5-recovery --case S21.2 --channel chrome --product-sha "$SHA" --tool-sha "$SHA" --run-id recovery-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

[run.build_worlds](run.py) 只在準備階段由 `UnknownRefund` 使用 [approve_and_send](../../../qa/test_ux_v4_finance.py) 建立一次合成退款。M14 兩筆執行稽核包含逾時後按原鍵查證，fake provider 只收到一次提交。S16.2 與 S21.2 共選時使用同一份退款與付款資料。[正式 router](../../../apps/api/src/modules/recovery/http.py) 與 [RecoverySources](../../../apps/api/src/modules/recovery/sources.py) 讀取同一工作台，沒有替換 handler、授權或回應。

| 每寬操作 | [recovery.mjs](recovery.mjs) 與 [recovery_evidence](receipt.py) 核對內容 |
|---|---|
| 財務作業員進入 `/admin/?as=finance-operator#/operations/jobs` | UI-34 → [RecoveryWorkbench](../../../apps/admin/src/features/recovery/RecoveryWorkbench.tsx)。從正式清單定位唯一未知退款。依序選退款、已失敗（空清單）、結果未知，以原執行的 Correlation ID 按 Enter 搜尋 |
| 從「重新載入」按 Tab、Enter，進入原列詳情 | 核對清單、詳情的原退款與付款 ID、查詢鍵指紋、原請求與最後處理紀錄。退款原件為 `reconciliation_required` v6。恢復紀錄為 `unknown` v1，詳情強 ETag 為 `"1"`，尚無查詢、交接與歷史。兩種版本分開核對 |
| 從詳情標題按 Tab、Enter 返回 | 焦點回到同一列，保留篩選且詳情收合。Shift+Tab、Enter 重載佇列並重開原列。整頁重載後核對新清單，再從清單重選同一原筆 |
| 詳情開啟時切換至 `sales` | 佇列 403，顯示「此身分沒有原業務的恢復權限。」無殘留列、原件、隱藏識別或詳情。另以同一身分直接 GET 原筆詳情，兩次均核對完整中性 problem 與追蹤碼 |
| 前後核對 | 每寬 12 筆業務 GET，其中 10 筆 200、2 筆 403。瀏覽器只放行同源 GET。核對 ASGI 觀察、原件、命令收據、事件、稽核及 M07／M09／M14 記憶體快照。查閱期間簽署、出款、交付與 provider 查詢增量均須為零。不得按「查詢原始結果」或交接，也不送 `/actions` |

[候選 CI](../../../.github/workflows/ci.yml) 沿用 `ux5-uat` 的字型檢查、`UX5_SHA` 與 `pair` 入口。S00.1 正負例成功後，[browser_pair](test_runner.py) 執行獨立單選 `ci-<run_id>-<run_attempt>-recovery`。正常重驗須退出 0，故意改用 `-positive` 的 run ID 必須由正式校驗器因混輪退出 2。任一步不符就使 CI 失敗。從同輪 `ux5-uat-<run_id>-<run_attempt>` 取回 `revisions.txt`、`pair.exit`、`pair.log` 以及 `pair/recovery/` 下列原件。

- `receipt.json`、`effects-recovery.json`（瀏覽器 GET 與畫面觀察）、`effects-recovery-world.json`（原件、ASGI 摘要與計數）。檔名沿用現有上傳清單，不保存授權標頭或明文冪等鍵。
- `work-recovery-{queue,empty,detail,return,refresh,denied}-<width>.png`。1280、1440、1600 × 900 各六張，載入繁中字型、將目標置於畫面內、遮住身分選單。失敗時保留階段及可取得的 `failure` 截圖。收據驗尺寸與摘要，中文可讀性與焦點外觀仍需目視核對。

**驗收邊界**　供應商治理、資安與個資的獨立 router 未由這條產品路徑證明接線。S21.2 其餘視圖、權限或版本變動後的修復、復原演練、持久化、真供應商、Windows Edge、完整 89 流程／199 例外／60 畫面／7 條 E2E 及外部驗收留母卡。合併後以實際 merge SHA 接回 UX5-UAT，重新驗證整合版。

### S21.4 經營分析與來源下鑽

限上述授權環境。以同一完整 SHA 執行工具及產品。使用新目錄，保留該輪印出的 receipt SHA256 再獨立重驗。

```bash
args=(artifacts/ux5-analytics --case S21.4 --channel chrome --product-sha "$TOOL" --tool-sha "$TOOL" --run-id analytics-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

[analytics.mjs](analytics.mjs) 由 `run.capture` 派送。在三種寬度各用新的瀏覽器上下文，從 `/admin/?as=finance-operator#/crm/funnel` 進入 `FunnelScreen` 的 [AnalyticsWorkbench](../../../apps/admin/src/features/analytics/AnalyticsWorkbench.tsx)。逐次核對所選身分、GET 參數和 HTTP 結果。成功回應來自同輪原始合成工作台，沒有替換產品資料、時間或回應。

| 操作 | 必須取得的證據 |
|---|---|
| 財會作業員輸入 2026-11-02 起、12-01 前，鍵盤套用 `module_data` | `service_cost_per_customer` 來源 `m13-fulfillment-v1` 缺成本清冊，有缺口文字、空值及「不可計算」。財務表四欄貢獻均不可計算 |
| 改為 `mock_reconciliation`，2026-12-01 起、2027-01-01 前 | 顯示固定測試資料提示。兩模式分別比對台北期間、畫面快照、`ux4-kpi-v2`、摘要與財務表。子查詢綁定完整 `as_of`。合成已關帳的總成本為 800.01，貢獻為 4,999.99 |
| 點 `online_model` 的「查看分層來源」 | 明細回傳同一指標、期間、模式、快照與 `mock-three-service-chains-2026-12-v1`。核對分子 248.35、分母 2、每戶 124.175 元、兩個服務戶和四份分攤來源。逐筆核對頁面與原件的識別、時點及版本 |
| 同頁切換 `service-agent` 再套用合成期間 | 成本分層彙總可見，沒有下鑽按鈕、舊明細、財務表或頁面自行發出的明細請求。另以同一客服身分對該快照直接 GET 明細及財務表，兩者均須 403、`ANALYTICS_ACCESS_DENIED` |
| 同頁切換 `sales` 再查合成期間 | 工作頁 GET 摘要收到 403，顯示「目前身分無權查看此資料。」且沒有分析表格或明細請求。以同一身分及參數另 GET 核對 403 與拒絕碼 |

- 瀏覽器只放行同源 GET，封鎖 WebSocket 與 service worker。核對寫請求、外站請求均為 0，核對平台管理員讀取的 outbox、已轉送事件、資產及待重試數前後一致。合成環境的讀取證據不涵蓋真實供應商。
- `analytics.json` 只保留必要欄位、原始合成下鑽記錄及畫面斷言，不寫憑證或 headers。`receipt.analytics_evidence` 及 `analytics_steps` 重建每寬十次查詢與拒絕觀察，核對 `analytics-{gap,summary,drill,restricted,denied}-<width>.png` 的尺寸和 SHA256，拒絕同寬重用畫面。截圖遮住身分選單。每寬操作限時 60 秒。失敗保留階段與可取得的 `analytics-failure-<width>.png`，繼續其他寬度。
- 候選 CI 的 `ux5-uat` 在字型檢查成功後獨立執行 `analytics`，即使先前探測失敗仍收證。run ID 為 `ci-<run_id>-<run_attempt>-analytics`。runner 和重驗任一非零均使工作失敗。同一 Actions artifact 收錄 `analytics.exit`、`analytics.log`、`analytics/receipt.json`、`analytics/analytics.json` 與上述截圖。以實際 checkout、run ID 和列印的收據雜湊重驗。
- **回報 UX5-KPI，完整 UC-21-H 仍 BLOCKED。** 現有表單僅能選期間與模式，未提供設計中的同口徑群組比較、建立改善工作與派送缺口給資料責任人。完整成熟分母、個案到契約與交易追溯、改善後觀察期、客戶實績與正式成本來源均留給產品及母卡驗收。未選的正常與例外案例維持 NOT_RUN。Windows Edge 須另在授權桌面執行。

## 離線驗收據

使用獨立保存的工具、產品、選案、run ID 與執行時印出的 receipt SHA256。以下以正例為例，`RECEIPT_SHA256` 應來自受信任的執行紀錄。負例請改用對應路徑、ID、雜湊並加 `--negative`。Edge 加 `--channel msedge`，可跨平台離線核對。

```bash
python3 "$U/receipt.py" artifacts/ux5-pair/positive --product-sha "$PRODUCT" --tool-sha "$TOOL" \
  --run-id pair-01-positive --receipt-sha256 "$RECEIPT_SHA256"
```

| 退出碼 | 意義 |
|---|---|
| 0 | 僅選定的局部探測成功，結果 PARTIAL。加 `--require-full` 會拒絕局部結果並退出 2 |
| 1 | 瀏覽器已實跑且斷言或操作失敗，結果 FAIL |
| 2 | 有 BLOCKED、缺依賴、無效證據或參數錯誤。無可信版本、選案或可用輸出目錄時直接拒絕，不寫收據 |

`receipt.json` 保存來源與 fixture 雜湊、命令退出碼、逐列 SHA、run/tenant、test ID、入口、實跑與略過數、結果、原因與證據 SHA256。未接線列保留空 test ID 與入口。每個 test 跨寬度只算一次。`browser.json` 是去識別的操作與斷言紀錄，`work-<width>.png` 和 `effects-<width>.json` 是對應的截圖與副作用核對。保留整個輸出目錄和獨立的收據雜湊。校驗器重建每列並比對，不信任傳入總數。雜湊無法證明操作者或業務正確性，須獨審畫面。不得上傳含 headers 或憑證的原始網路紀錄。

## UX5-UAT-DEV-19 驗證紀錄

工作樹從 `6f257a06e0b0ba25e59b1c59543700344f019de1` 經 `git fetch origin`、`git merge --ff-only origin/dev` 同步到 `0f046e42cfcf984c9f27c15c65347b083e8b8933`。在 `docs/ux-v5/source` 執行 `sha256sum --quiet -c ../SHA256SUMS` 退出 0。基準 `--case S15.2 --run-id before-revenue` 退出 2，未登錄，1 BLOCKED、354 NOT_RUN，執行 0、略過 0。收據 SHA256 為 `d966b756a60a3efe9dbb550ee2f372dfe02962ac209d238338263c9b3cfea8e8`。

| 觸發情境 | 驗證與修正 |
|---|---|
| 切換成 sales 的畫面比對 | 首輪 `53cd20f4fb8457467e772a111854798a48aea085` 加工作中測試（隨後保存於 `fa3b55d8af1cd8516681870ab3570a8a06c41521`），跑下方單檔，1 過、1 setup 錯誤、0 略過，退出 1。正式 App 顯示「基準迄日（不含）」，探測器少記「（不含）」。`3571a9b455c795fa576081343a23c53654ae7ff0` 修正兩側預期，同兩案 2 過、0 略過，退出 0。 |
| 清單、換批、拒讀、額外寫入 | [test_revenue.py](test_revenue.py) 以 TestClient 取得 24 筆 GET 與 9 筆成功稽核。Vite 建置正式 App，jsdom 只替換 fetch，實際點選清單、切換身分與送出查詢表單。另送寫請求遭 405，額外 GET 使驗證失敗。 |
| 混輪、錯版、竄改、略過 | 重算 HTTP 雜湊後仍拒絕異批、錯 ETag、錯政策、微小金額差、缺少或多餘的分析讀取、拒讀洩漏。空樣本、漏步驟、缺圖、灰階測試圖與離線標記均不能簽出瀏覽器通過。 |
| 無瀏覽器的正式 CLI | 隔離 PATH 只放 git，以 Python 絕對路徑跑上節兩個 CLI，run ID `no-node-revenue`。各退出 2，S15.2 已登錄，因缺 Node 受阻，1 BLOCKED、354 NOT_RUN，執行 0、略過 0。收據 SHA256 為 `0dec4f57c0197158632ccccc939370ee56541b2cff2df212e2d79bc5104f903e`。改 run ID 重驗或改產品 SHA 為基準版也均拒絕，退出 2。 |

程式與測試版 `8af426d068c92bfc59f7827eebeb768970702fe4`，之後只補本文。Python 3.12.3、pytest 9.2.0、Node 22.23.5。下列 JUnit 僅供離線核對，保留結果於本節。候選 SHA、獨立審查與 hosted CI 由同一 PR 和 handoff 追蹤。

```bash
U=tests/e2e/ux5_uat
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
out=$(mktemp -d)
python3 -m pytest -q -rs --tb=short "$U/test_revenue.py" --junitxml="$out/s152.xml"
python3 -m pytest -q -rs --tb=short "$U" --junitxml="$out/ux5.xml"
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_finance.py qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py --junitxml="$out/adjacent.xml"
for module in "$U"/*.mjs; do node --check "$module" || exit 1; done
git diff --check 0f046e42...HEAD
python3 scripts/check_public_repository.py
```

| 檢查 | 實跑結果 |
|---|---|
| 新增 S15.2 | 退出 0，92 過、0 敗、0 錯誤、0 略過。 |
| 完整 ux5_uat | 退出 0，1164 過、0 敗、0 錯誤、0 略過。JUnit 確認 19 個測試檔全部收集，其中含上述 92 項、runner 27、收據 49、CI 接線 39。 |
| 財會、工作台、UX4 收據 | 退出 0，分別 6、24、4，共 34 過、0 敗、0 錯誤、0 略過。三輪 pytest 均有一則 Starlette TestClient 的 httpx 棄用警告。 |
| 語法與檔案 | 18 個 mjs 語法、差異空白和公開儲存庫檢查均退出 0。 |

回歸期間 `origin/dev` 更新至 `41c725d3706d841fdb08538a49b6f7a9c8e71ad6`（#335 匹配畫面與其測試）。本次保留上述實測基準。待 Antigravity 同版獨審與必要 CI，合併後由 UX5-UAT 補真實環境證據。

## UX5-UAT-DEV-15 驗證紀錄

首次交付，無前輪退修。隔離分支 `codex/ux5-uat-dev-15` 的基準為 [DEV-14 合併](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/306) `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`。下表首版程式為 `3adf50b63a99d622c6cf7e6548486f9ea26d6c0f`，只補文件後的首輪 PR head 為 `76e7e2901f7cb6ccdcc57ac53ef24b38d789de40`。候選完整 SHA、同版 CI、Antigravity 獨審及合併 SHA 分別見本卡 handoff、PR 與 GitHub bus。

| 驗收與觸發方式 | 實作與實跑結果 | 界線 |
|---|---|---|
| 登錄與錯版選案 | 基準以單案指令、run ID `pre-recovery`，runner 與重驗均退出 2，0 執行，收據 SHA256 `1e7e65b025cb124d4c08d1296e622168079ef9f0fb5da1184f7e1d6e2478f823`。[test_receipt.py](test_receipt.py) 新增 `-k recovery` 時，錯版未拒絕，1 敗、退出 1。加入 `PROBES` 後 1 過、退出 0 | 不連帶選入 UC-21-C/F/G、S21.3 或 E2E-07 |
| 原件、拒讀與零重送 | [test_read_boundary](test_recovery.py) 禁止 socket bind，以 TestClient 實際 GET 36 次，30 筆 200、6 筆 403。退款提交 1 → 1，恢復命令、案件、事件各 0 → 0，簽署與通路呼叫無增量。共選回歸另核同一筆退款與付款資料，置換來源即拒絕 | 合成付款、簽署與交付，記憶體 repository。未修改產品、API、權限、事件、migration 或正式設定 |
| 篩選、鍵盤與圖證 | [test_mounted_recovery_app](test_recovery.py) 在記憶體建置 App，只在 fetch 邊界回放上述原件，驗實際欄位、按鈕、原列返回焦點、重新掛載及切換身分清除。只查閱，未啟動業務命令 | jsdom 不驗瀏覽器 Tab 順序、真正整頁重載或繁中截圖。VM 實機執行 0 次，候選 Chrome 由授權 CI 另驗 |
| 缺證、混輪與失敗傳遞 | [test_recovery.py](test_recovery.py) 竄改版本、ETag、追蹤碼、拒讀內容、HTTP、副作用、原圖、步驟及執行數，再計算外層摘要，正式校驗器拒絕。CLI 驗局部成功、互動失敗及缺證退出 0、1、2。PATH 僅提供 Git、以絕對路徑執行 Python，run ID `offline-no-node` 的兩個 CLI 均退出 2，收據 SHA256 `6a116dba78fb0d0e662dc893bf49cd287225b635dc62ec5b25191c5d8c43eca0` | 離線 PNG 與瀏覽器資料為格式測資，沒有實機驗收效力 |
| 同候選回歸與接回 | [test_runner.py](test_runner.py) 的全選回放有 13 個局部樣本通過、342 個 BLOCKED，總退出 2。互動失敗優先，退出 1。[test_ci_integration.py](test_ci_integration.py) 驗 CI 入口、混輪拒絕、缺圖非零與原件上傳清單 | 皆保留 `coverage=PARTIAL`、`acceptance=NOT_RUN`。獨審核對作者、版本、Chrome 原件及必要 CI，合併後接回 UX5-UAT。原卡及其候選未變動 |

離線環境使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5，`export PYTHONPATH=.:apps/api/src:tests/e2e/ux5_uat LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1`、`U=tests/e2e/ux5_uat`、`out=$(mktemp -d)`。

| 程式版命令 | 結果 |
|---|---|
| `python3 -m pytest -q -rs --tb=short "$U" --junitxml="$out/ux5.xml"` 與 `grep -q ' skipped="0"' "$out/ux5.xml"` | 928 過、0 敗、0 錯誤、0 略過，退出 0。含 S21.2 的 81 項。有 Starlette TestClient 的 httpx 棄用提示 |
| `for mod in "$U"/*.mjs; do node --check "$mod" || exit 1; done`、`node --test --test-reporter=tap "$U/audit-reload-races.test.mjs"` | 14 支語法通過，13 項重載回歸通過，0 敗、0 略過、0 待辦，皆退出 0 |
| `python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/check_public_repository.py` | 240 個操作、407 個 schema、64 份事件契約，7 份 SQL 語法，1,790 個檔案的指定公開檢查，皆退出 0。未執行資料庫或 RLS |

### 首輪 CI 的拒讀詳情逾時

[PR #309](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/309) 首輪 `76e7e2901f7cb6ccdcc57ac53ef24b38d789de40` 本機重跑 928 過、0 略過，退出 0。[Chrome 工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50602845719/job/156141466201) 的 S00.1 正負例符合預期，S21.2 三寬均在 `denied_detail` 逾時。[原件 17355934858](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50602845719/artifacts/17355934858) ZIP 摘要核對相符。以原版及 `ci-50602845719-1-recovery` 重驗 `85a251a2df8ed021a89ff9e3af8487ae086ad3a1b853df0e914c0dfc2dde745d`，結果 FAIL、退出 1。

- `effects-recovery-world.json` 已記錄 36 筆 GET、6 筆拒讀及 0 寫入。`effects-recovery.json` 每寬完成至切換身分的拒讀佇列，缺最後一筆詳情回應。原 `page.evaluate` 等到 fetch 回傳標頭後即結束，頁面未消耗本文。以 Node 22.23.5 對原回呼傳入 403 JSON Response，`assert.ok(response.bodyUsed)` 失敗，退出 1。
- 修正僅及探測器的直接拒讀 GET。[readDeniedDetail](recovery.mjs) 在頁面內讀完並回傳 JSON，保留對實際請求、身分、狀態、ETag、追蹤碼與 ASGI 摘要的核對。相同 Node 重現改用新回呼，本文已讀且拒絕碼正確，退出 0。[test_denied_detail_reads_body_in_page](test_recovery.py) 使用同輪 TestClient 原件回歸。未放寬超時、必查欄位或零重送斷言。修後實機結論須以新 head 的 run 與原件為準。

## UX5-UAT-DEV-14 驗證紀錄

首次交付，無前輪退修。隔離分支 `codex/ux5-uat-dev-14`，基準 `origin/dev` 為 `1d1b502e7cd1652322dca321f47746d250980bb8`。下表的程式版為 `b7dccc4b8be3a43e7243f0a2a6a485f7b22afec3`。收尾只更新本文件，最終完整 head 以本卡 PR 與 handoff 的同一 SHA 為準。測試環境為 Python 3.12.3、pytest 9.2.0、Node 22.23.5。

| 驗收與觸發條件 | 實際檢查與結果 | 界線 |
|---|---|---|
| 未登錄、產品與工具不同版 | 基準用上方單案參數、run ID `pre-reconciliation`，退出 2，1 BLOCKED、354 NOT_RUN、0 執行、0 略過。收據 SHA256 `b402ef7da3f987399a314469f799793b01c2d80b7c4c9b5c95bd5b0f49f8bb48`。只加入 [test_receipt.py](test_receipt.py) 新反例時 `-k reconciliation` 為 1 敗，退出 1。登錄 `PROBES` 後 1 過，退出 0 | 只登錄 S15.1，UC-15-A 與 E2E-03 不連帶通過 |
| 清單、來源、角色及副作用 | [test_read_boundary](test_reconciliation.py) 禁止 socket bind，TestClient 共 24 筆正式 GET，18 筆 200、6 筆 403。M14 新增 18 筆成功讀取稽核，另核 6 筆拒讀及準備期跨租戶 404。整庫除讀取稽核外一致，0 業務寫入、0 退款提交、0 provider 查詢 | 合成記憶體工作台。沿用 M14 的 `list_reconciliation_items` 與 `get_reconciliation_source`，沒有 API、事件、migration、權限或政策變更 |
| 操作、重載及清除 | [test_mounted_reconciliation_app](test_reconciliation.py) 於記憶體建置正式 App，僅在 fetch 邊界回放同輪原件。實際聚焦並啟動「查看來源」、變更 hash、以深連結重新掛載、切換業務身分。逐步核對 DOM，含兩個錯誤與舊資料清除 | jsdom 無原生 Tab 走訪及整頁導覽。鍵盤事件、實機重載、版面與截圖待授權入口 |
| 缺證、變造與實際失敗 | [test_reconciliation_cli、test_required_observations、test_reject_even_rehashed_exchange](test_reconciliation.py) 核對缺圖、重用圖、零樣本、跳步、錯版、錯人、錯批次、重播、額外稽核及寫入。清單與來源同時讀取可亂序完成。金額混用淨額或拒讀後仍殘留資料的格式反例，在 runner 及重驗均保留 FAIL，退出 1 | PNG、按鍵、導覽和瀏覽器版本均為格式樣本，不能作 UAT 通過證明 |
| 缺環境 | PATH 僅供 git，以 Python 絕對路徑跑上述兩個 CLI，run ID `offline-no-node`。兩者退出 2，1 BLOCKED、354 NOT_RUN、0 執行、0 略過，收據 SHA256 `d2676d2880aca1c998a921b7a28929deaa2d041ff979a9befc3ee63124e37a95` | 未啟動服務、瀏覽器或外部供應商 |
| 同候選獨審、CI、合併與外部驗收 | [test_runner.py](test_runner.py) 核對共用工作台、全選收據及失敗優先。[test_ci_integration.py](test_ci_integration.py) 保留其他探測的 CI 接線檢查。本卡由 Antigravity 獨審，CI、merge SHA 由候選流程另記 | Chrome 與 Windows Edge 各 0 次，均為 NOT_RUN。原卡保留 UC-15 全流程、差異覆核、實際款項、關帳、實機與完整 UAT |

離線回歸使用 `export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1`、`U=tests/e2e/ux5_uat`、`out=$(mktemp -d)`。pytest 有 Starlette TestClient 的 httpx 棄用提示。各列有重疊，分列不累加。

| 程式版命令 | 實跑結果 |
|---|---|
| `python3 -m pytest -q -rs --tb=short "$U/test_reconciliation.py" "$U/test_receipt.py" --junitxml="$out/s151.xml"` | S15.1 105、收據 44，共 149 過、0 敗、0 略過，退出 0 |
| `python3 -m pytest -q -rs --tb=short "$U" --junitxml="$out/ux5.xml"` | 843 過、0 敗、0 錯誤、0 略過，退出 0 |
| `node --test --test-reporter=tap "$U/audit-reload-races.test.mjs"` | 13 過、0 敗、0 略過、0 待辦，退出 0 |
| `set -e; for mod in "$U"/*.mjs; do node --check "$mod"; done` | 13 支語法通過，退出 0 |

## UX5-UAT-DEV-13 驗證紀錄

首次交付，無前輪退修。隔離分支 `codex/ux5-uat-dev-13`。開工時 `git fetch origin`、`git merge --ff-only origin/dev` 均退出 0，基準為 `e9dc3ee762be0d3509bbc578daaa632c4ebd1680`。`git log --first-parent -- tests/e2e/ux5_uat` 核對 #149 至 [#288](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/288) 十二份交付。DEV-12 合併 `a00350476a9df01d964e9d8ed63df8db29396e64` 為基準祖先，至基準的工具目錄無差異。

**畫面實測仍失敗。** 在 repo 根目錄執行以下離線診斷。Vite 只在記憶體內建置正式 App。jsdom 走正式路由，fetch 邊界回放 TestClient 身分、readiness 與同一份 GET 原件。只替換身分標記，沒有傳入自造的資格判定。程式直接傳回探測器的退出碼，不產生瀏覽器收據。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
U=tests/e2e/ux5_uat
python3 "$U/test_research.py"
```

程式版本 `ecabfc59517a2eade467280cce1387b8d69ecdf9` 實跑 1 案，0 過、1 敗、0 略過，退出 1。版本 ID `ca931bd3-b187-4151-ac50-3e8735693bc1`，報告 v3、ETag `"4"`，HTTP 200，追蹤碼 `9482558d-11b0-4fed-b312-a81f75cd3757`。報告與整包摘要前後相同。每次重跑會分配新的合成 UUID。

| 實際輸入 | 資格欄與按鈕 | 累計版本 GET／寫請求 |
|---|---|---|
| 空值 | 「資格未確認」、停用，有 `sign-blocked` 說明 | 1／0 |
| 未登錄的合成 UUID | 「資格有效」、啟用，阻擋原因及關聯移除。判決 `unverified-qualification`、`unverified-enabled`、`unverified-reason` | 1／0 |

前後原件摘要均為 `5a41606be9ff8f782f6d32b4fdb5d0ec0b8d8c202de5b73484abae7b8b6e7c4b`。僅一筆 `m07.get_report_version` 成功讀取稽核。M07 簽署請求、服務工作階段、簽章、覆核決定，M08 核驗報告、發布與工作，People、M07、M08、平台命令及各 outbox 均為 0。未按確認簽署，沒有測試送出後行為。

### 工具回歸與交接

Python 3.12.3、pytest 9.2.0、Node 22.23.5。pytest 使用上述環境和 `python3 -m pytest -q -p no:cacheprovider -rs --tb=short`。下列測試有重疊，分列不累加。格式測試使用合成 UI 與暫存 PNG，不給畫面驗收信用。

| 驗收與觸發條件 | 實作與結果 |
|---|---|
| 同版登錄與批次 | 基準 `receipt.probes(["S07.1"])` 回空。登錄後 `2fd792dec8850e56b48336be04dfd34836f732fb` 的 `test_one_candidate_job_without_path_routing` 和 `test_registered_worlds_share_the_capture_contract` 共 2 敗，退出 1。舊測試把登錄數等同獨立 CI 步驟數，並固定最後一個探測。改以登錄順序分隔資料，核對既有九個 Chrome 單案與 S00.1 雙例。`3fec0286b3956a98098710784f5a6d397ecfd579` 兩例與 `test_receipt.py` 共 45 過、0 略過，退出 0 |
| 拒絕錯證及保留失敗 | [test_research.py](test_research.py) 以正式 M07 GET 與 repository 取證。測試錯 SHA、報告版號、CAS、ETag、換身分、HTTP 重播、零樣本、略過、缺圖、資格文字與啟用各自錯誤、非零命令或發布紀錄。安全樣本、資格誤判與缺圖的 runner 及校驗器分別退出 0、1、2。FAIL 保留兩份 JSON 與六圖的摘要 |
| 缺依賴 | `eae310ffe767ecd4a71d0f4ec347a916a227d330` 在 PATH 僅供 git，以 Python 絕對路徑執行上述 S07.1 單案命令及重驗，run ID `offline-no-node`。兩者退出 2，1 BLOCKED、354 NOT_RUN，0 執行、0 略過，收據 SHA256 `146d70ac173763824d6752c12d9012d3b739fb68fa48f154ffdf3cd1989f0911` |
| 原探測 | `eae310ff` 離線 pytest `"$U"` 共 736 過、0 敗、0 略過。`node --test --test-reporter=tap "$U/audit-reload-races.test.mjs"` 共 13 過、0 敗、0 略過。12 個 mjs 的 `node --check`、11 個登錄腳本的 `node <script> --preflight` 均退出 0。預載依賴缺 Playwright，另在暫存目錄依同版 package.json 用 npm 離線快取安裝 1.59.1，未啟動瀏覽器 |
| 最後程式回歸 | `ecabfc59517a2eade467280cce1387b8d69ecdf9` 加強跨輪拒絕及全選失敗判決後重跑 pytest `"$U"`，736 過、0 敗、0 略過，退出 0，Starlette TestClient 有 httpx 棄用提示。[全選回放](test_runner.py) 中 11 份合格格式樣本仍有 344 BLOCKED，退出 2。換入 S07.1 的資格誤判樣本則 10 PASS、1 FAIL、344 BLOCKED，保留 FAIL 原件並退出 1。兩種皆為 PARTIAL，驗收 NOT_RUN。其後只更新本說明 |
| 契約與資料庫 | `python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/check_public_repository.py`、`git diff --check` 皆退出 0。沿用 [get_report_version](../../../api/openapi.yaml#L4539) 和 [版號與資源版本分列](../../../database/migrations/0001_domains.sql#L1423)。無產品、HTTP／事件契約、權限、migration、工作流或外部專案變更。未跑 PG 或外部服務 |

最終候選 SHA、PR head、Antigravity 獨審、同版 CI 與 merge SHA 由本卡 handoff、PR 和 GitHub bus 分列。VM 的 Chrome 與 Windows Edge 實跑各 0，均為 NOT_RUN。保留 UX5-RESEARCH 的資格修正、正式人員與簽章政策、UX5-UAT 的整合版實機及業務驗收、`operational_acceptance_sha` 和 `ux_v5_acceptance_report`。

## UX5-UAT-DEV-11 驗證紀錄

首次交付，無前輪退修。隔離分支 `codex/ux5-uat-dev-11`，`git fetch origin` 和 `git merge --ff-only origin/dev` 核對基準 `3989e54b3e15bd662c4d34503ac71448c3d51934`（#282）。初次離線驗證使用 `e62a94cdb308b6d78e02a869c74dcc9bf378ace6`。本卡變更 [ci.yml](../../../.github/workflows/ci.yml) 與此目錄的 `refund.mjs`、`test_refund.py`、`run.py`、`receipt.py`、`test_runner.py`、`test_receipt.py`、`README.md`。沿用原有 HTTP、事件及授權契約。未動產品、資料庫、migration、核准政策或外部設定。

| 驗收項 | 重現與修正結果 | 未驗邊界 |
|---|---|---|
| 選案與錯版 | `test_receipt.py -k refund` 在基準加反例時，`validate_selection` 未拒絕不同產品和工具 SHA，1 失敗、退出 1。登錄同版探測後 1 通過、退出 0。保留 S00.1 專用負例與 355 列來源 | S16.2 只登錄上述切面 |
| 原付款、退款、版本、零重送與拒讀 | [test_unknown_refund_and_isolation](test_refund.py) 禁止 socket bind。測得一筆合成提交，讀取後仍為一筆。三寬回放九筆原案 GET 200、三筆 403，另測匿名 401、sales 403、跨租戶兩筆 404。九筆 M14 成功讀取稽核，無其他狀態變動 | 使用記憶體儲存與假供應商 |
| 工作頁 | [test_mounted_refund_app](test_refund.py) 在記憶體建置正式 App，以 TestClient 原回應回放。舊測試同步回覆時 React 可重用 DOM 節點，出現 `missing lookup`。改為先等載入狀態才回覆，核對按鈕點擊、新文件掛載、錯版拒絕與換角色清空 | jsdom 無真鍵盤、網路時序、排版及像素信用。Chrome、Windows Edge 實跑各 0 次，均 `NOT_RUN` |
| 收據缺證與變造 | [test_refund_authority_required、test_refund_rejects_even_rehashed_exchange](test_refund.py) 拒絕缺狀態、缺前後提交數、同時虛增、布林冒充數字、換原件、錯版與 ETag、重播、漏拒讀、重送按鈕、缺圖與重用。CLI 格式測試驗退出碼 0、1、2 | 格式樣本僅保存在測試暫存目錄 |
| 未執行與整體驗收 | 在 PATH 僅提供 git、python3，以上方單案命令改用新暫存目錄與 `--run-id offline-no-node`，runner 和重驗均退出 2。收據雜湊 `ba84689e6b22a29ebf6afe9ff3156e1add88df0fdb0380cc14624a29b849fe9a`。S16.2 受阻，0 執行、0 略過、0 證據，354 列 NOT_RUN | [全選測試](test_runner.py) 共用同一合成工作台，格式樣本 10 個局部 PASS、345 BLOCKED、退出 2。整體始終 PARTIAL、驗收 NOT_RUN |

Python 3.12.3、pytest 9.2.0、Node 22.23.5。使用 `out=$(mktemp -d)`、`export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1`。下表 pytest 命令前綴均為 `python3 -m pytest -q -rs --tb=short -p no:cacheprovider`。TestClient 有 Starlette/httpx 棄用警告。各組有重疊，不合計。

| 命令 | 結果 |
|---|---|
| `tests/e2e/ux5_uat/test_refund.py tests/e2e/ux5_uat/test_receipt.py --junitxml="$out/refund.xml"` | 99 通過，0 失敗、0 略過，退出 0 |
| `qa/test_ux_v4_finance.py qa/test_ux_v4_recovery.py tests/modules/finance_control/test_m14_uat.py --junitxml="$out/finance.xml"` | 6、16、16 共 38 通過，0 失敗、0 略過，退出 0 |
| `tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_original_refund tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_pending_checker_and_service --junitxml="$out/manual.xml"` | 2 通過，0 失敗、0 略過，退出 0，僅離線 fixture |
| `for module in "$PWD/tests/e2e/ux5_uat"/*.mjs; do node --check "$module"; (cd "$out/preflight" && node "$module" --preflight); done` | 十支語法、十支套件預檢通過，退出 0。預載環境缺 Playwright，首次 refund 預檢退出 2。複製原 package.json 至暫存 preflight/apps/admin，在該處以 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install --offline --ignore-scripts --no-audit --no-fund --no-package-lock --no-save playwright@1.59.1` 安裝後重驗，未下載瀏覽器 |

**接線前的失敗紀錄**　`tests/e2e/ux5_uat --junitxml="$out/ux5.xml"` 在上述實作版執行 633 項，628 通過、5 失敗、0 錯誤、0 略過，退出 1。退款 57、收據 42、runner 12 項全數通過。失敗均在 [test_ci_integration.py](test_ci_integration.py)。第 20 行從 `receipt.PROBES` 導出每個單案。第 39 行要求九組，工作流只有八組。第 122 行的 checkout 和第 265 行的三組退出碼及檔案清單檢查，在第 59 行找不到 `STEPS["refund"]`。

### 補驗整頁重載與失敗收據

本輪從已推送的 `4d1c927711c86cab5e9bb3cefe0e756c7abb8dc0` 重現。修正版 `2b329fd38546edbb4bf63dcde08e985fea922c94` 只動 `refund.mjs`、`receipt.py` 與 `test_refund.py`。下列命令沿用上方環境與 pytest 前綴。各次均 0 錯誤、0 略過。

| 情境與呼叫路徑 | 實測與界線 |
|---|---|
| 只有第三次 GET，缺整頁重載證據 | 舊版 `tests/e2e/ux5_uat/test_refund.py -k refund_cli` 增加四個反例後 4 通過、4 失敗，退出 1。移除重載導覽資訊時 runner 仍退出 0。現在 `refund.mjs` 讀取瀏覽器 Navigation Timing，`refund_evidence` 要求初次為 `navigate`、重載為 `reload`。缺欄或以一般導覽冒充重載均拒絕 |
| 操作失敗同時缺原狀態、缺提交次數或退款版本不符 | 舊版三例都退出 1 並計為已執行。`refund_evidence` 改為先用 `refund_originals` 核對權威快照，再接受失敗紀錄。三例與上述缺欄均改為退出 2、0 執行、0 證據。有完整快照的互動失敗仍退出 1。修正版 `tests/e2e/ux5_uat/test_refund.py -k 'refund_cli or navigation'` 共 9 通過、53 未選，退出 0，僅驗收據格式 |
| 無 Node 的單案 CLI | 以上方 `offline-no-node` 方式重跑，runner 與重驗均退出 2。收據 SHA256 `e8abd378877f64d185a35c0bd5b895b95f77f362c53603aace7cd0494791b648`。S16.2 受阻、0 執行、0 畫面證據，其餘 354 列及整體驗收 `NOT_RUN` |
| 本輪離線回歸 | 上述財會／恢復／M14 38 通過，另兩項退款情境 2 通過，十支 Node 語法與套件預檢均通過。另跑 `python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/check_public_repository.py`，均退出 0。未啟動服務、瀏覽器或資料庫 |
| 接線前回歸 | 舊版 `tests/e2e/ux5_uat/test_ci_integration.py` 32 通過、5 失敗。修正版 `tests/e2e/ux5_uat --junitxml="$out/ux5.xml"` 共 638 項，633 通過、5 失敗。兩次均退出 1，同上五項失敗。退款 62、收據 42、runner 12 全數通過。 |

### S16.2 同版 CI 與離線回歸

在 `88ae75469f3d44dc8ba0fa1a7355d79344816a8a` 重跑完整 [test_ci_integration.py](test_ci_integration.py)，得到 32 通過、5 失敗、0 略過，退出 1。`receipt.PROBES` 已要求九個單案，工作流只執行八個。缺少 `STEPS["refund"]` 也阻斷 checkout 測試與三組退出碼及產物檢查。

`7f4be14360a39082bffbd9f47a57352f8cc2d8e7` 只在 [ci.yml](../../../.github/workflows/ci.yml) 的 `ux5-uat` 補上 `refund` 步驟與上傳清單。沿用上述環境與 pytest 前綴，各組 pytest 均退出 0，0 失敗、0 錯誤、0 略過。完整套件已包含前兩組。

| 命令或驗收項 | 實際結果與範圍 |
|---|---|
| `tests/e2e/ux5_uat/test_ci_integration.py --junitxml="$out/ci.xml"` | 37 通過。執行工作流原 Bash，檢查工具、產品及混合提交的選案與雙 SHA。以替身程序驗 runner 失敗退出 1、重驗失敗退出 2、兩者成功退出 0。只收錄指定檔案，排除網路紀錄及標頭 |
| `tests/e2e/ux5_uat/test_refund.py tests/e2e/ux5_uat/test_receipt.py --junitxml="$out/refund.xml"` | 退款 62、收據 42，共 104 通過。含正式 App 回放、原案識別、跨租戶拒讀、提交維持一次及缺證反例 |
| `tests/e2e/ux5_uat --junitxml="$out/ux5.xml"` | 638 通過，含 12 項 runner 測試。全選與收據格式測試未執行瀏覽器 |
| 上表 `finance.xml` 與 `manual.xml` 的兩組命令 | UX4 財會 6、恢復 16、M14 16，共 38 通過。另兩項 UX4 退款情境皆通過，只用離線 fixture |
| 上表 Node 語法與離線套件預檢、逐支執行 `python3 scripts/<名稱>.py` | 十支語法與十支套件預檢通過。`validate_contracts`、`validate_sql`、`validate_docs`、`check_public_repository` 均退出 0，未執行資料庫 |
| `offline-no-node` 缺執行環境反例 | runner 和收據重驗各退出 2（預期）。收據 SHA256 `87373d0af897330cb2f6cd45eace7d0bdd91e5a990e68a49360add8d42e4b20d`。S16.2 `BLOCKED`，0 執行、0 略過、0 畫面證據，其餘 354 列 `NOT_RUN` |

本機未啟動服務或瀏覽器。S16.2 實機、UC-16-C 與整體 UAT 均為 `NOT_RUN`。候選完整 SHA、Antigravity2 獨審、同版 Actions 原件與合併結果由本卡 PR 和候選流程記錄。合併後由 UX5-UAT W01、W03 在整合 SHA 重驗，保留 Windows Edge、完整流程及外部驗收。

## UX5-UAT-DEV-10 驗證紀錄

首次交付，無前輪退修。分支 `codex/ux5-uat-dev-10`，指定核讀點 `00ceb9c2c1ba86427341765908fdf24a1b7baf34` 已含 [DEV-9 #266](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/266) 的 `5e8ae9e194081ef5611cfbf66610d3d22df4d9b5`。確認尚無遠端任務分支、PR 或候選後以 `git fetch origin`、`git merge --ff-only origin/dev` 同步到本次 base `3137bf86fe9c2a0fbc70dc7673d7ee287bad00d6`。下表對應程式與測試提交 `f62ac1f5f151f90ca5c21e6936d566f52c8bdb23`。補入本紀錄後的完整候選 SHA 以 PR head 與同次 handoff 核對。後續 dev 的 #281 僅改履約頁與該頁測試和說明，與這九檔無交集。

| 觸發與驗收 | 證據與結果 | 邊界 |
|---|---|---|
| 缺正式入口 | base 用上方單案參數，兩個 SHA 均為 base，目錄 `"$out/pre"`、run ID `pre-delivery`。退出 2，0 執行、0 略過、1 BLOCKED、354 NOT_RUN，收據 SHA256 `57051e53575fae56ba2694e94b3d222e3d58ca2745784c3c1c036dd53c24097b`。新增 [PROBES](receipt.py) 及 [test_delivery_dispatch_and_cli](test_delivery.py) 後，正式 runner 回放局部成功、互動失敗、缺原件分別退出 0、1、2 | 回放替代安裝、監聽與瀏覽器程序。`--require-full` 拒絕局部結果 |
| 身分或交付欄位不完整 | 既有 `apps/admin/tests/delivery.mjs` 的身分僅含 roles，交付缺 tenant_id 及 content_sha256。依 [deliveryClient、validTarget](../../../apps/admin/src/features/legendflow_delivery/api.ts) 核讀。新案使用 `/internal/platform/dev-identities` 的人員身分、正式回應與獨立 repository 原件 | 舊樣本的隔離失敗為派工提供的定位資訊，本輪未改、未重跑該樣本。未變更產品、API、事件、RBAC、migration 或正式設定 |
| 原件、無權、載入失敗、錯配 | [test_delivery_read_boundary 和 test_mounted_delivery_app](test_delivery.py) 用 TestClient 回放三寬共 15 筆 HTTP（含 3 筆 403），M08、M09 各 6 筆成功查閱稽核，查閱期間業務寫入 0。Vite 記憶體建置的 App 在 jsdom 用真回應逐步比對，另注入網路中斷後重讀、錯發布無資料、跨租戶不顯示報告版本、錯版原件被斷言拒絕 | jsdom 以點擊操作，未量測實際鍵盤、排版、瀏覽器網路或像素 |
| 同版、三寬、鍵盤、缺證 | `test_required_delivery_observations` 逐一移除六步與對應 PNG。`test_reject_mixed_or_incomplete_delivery` 涵蓋版本、空樣本、略過、冒用角色、回應重放、換交付、漏鍵盤操作、額外讀寫與重用圖片。重算 HTTP 雜湊後的錯誤內容仍遭拒絕 | 離線圖片只測格式。實機須逐寬六張，共 18 張，連同 HTTP、合成服務紀錄及收據獨立審閱 |
| 八支既有探測與新增案 | [test_runner.py](test_runner.py) 同一次 `--all` 共用合成工作台，格式樣本 9 局部 PASS、346 BLOCKED，退出 2。注入個別互動失敗則退出 1。[test_ci_integration.py](test_ci_integration.py) 跑實際 Bash 與替身程序，核對同版、退出碼、檔案清單 | 單選成功只計 1 次、0 略過，354 NOT_RUN。整體 `coverage=PARTIAL`、`acceptance=NOT_RUN` |
| 同候選審查與 CI | Antigravity2 唯讀獨審，Chrome 在 `ux5-uat / delivery` 收證。兩項結果以候選流程紀錄為準 | 本機 Chrome 0 次，Windows Edge 0 次。Windows 可見桌面、合併版全流程、政策及真外部驗收均留原 UX5-UAT |

Linux、Python 3.12.3、pytest 9.2.0、Node 22.23.5。使用 `out=$(mktemp -d)` 暫存輸出，`export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:`。以下均退出 0，pytest 各有一則 Starlette TestClient／httpx 棄用警告。未啟動開發或瀏覽器伺服器、瀏覽器、Compose 或 PG。

| 命令 | 結果 |
|---|---|
| `python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat --junitxml="$out/ux5.xml"` | 571 通過、0 失敗、0 錯誤、0 略過。含交付 82、runner 11、收據 41、CI 接線 34 與其他既有探測 |
| `for m in publication legendflow_delivery; do python3 -m pytest -q -rs --tb=short "tests/modules/$m" --junitxml="$out/$m.xml"; done` | M08 49、M09 123 通過，0 失敗、0 略過 |
| `python3 -m pytest -q -rs --tb=short qa/test_ux_v4_delivery.py qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py --junitxml="$out/qa.xml"` | 30 通過，0 失敗、0 略過 |
| `node --test --test-concurrency=2 --test-reporter=tap tests/modules/{publication,legendflow_delivery}/ux5-*.test.mjs > "$out/delivery.tap"` | 48 通過，0 失敗、0 略過、0 待辦 |
| `for module in "$PWD/tests/e2e/ux5_uat"/*.mjs; do node --check "$module"; (cd "$out/preflight" && node "$module" --preflight); done` | 九支語法及九支套件預檢通過，未啟動 Chrome |

預載套件缺少 Playwright。在暫存 `$out/preflight/apps/admin` 複製同版 `package.json` 後執行 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install --offline --ignore-scripts --no-audit --no-fund --no-package-lock playwright@1.59.1`，npm 把暫存版本改為 `^1.59.1`，首次預檢因版本範圍不符而拒絕（退出 2）。重新複製原本精確版本的 `package.json` 後通過。搭配模組與 QA 回歸期間只有探測工具在開發，產品與測試模組內容均與 base 相同。未提交暫存檔或憑證。

## UX5-UAT-DEV-9 驗證紀錄

首次交付，無前輪退修。隔離分支 `codex/ux5-uat-dev-9` 的基準為 `3331a4536be6f721cbaf0cbb8c0fe409636a2dd4`，已 fetch 核對 [DEV-8 #264](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/264) 的合併提交及原候選 `2c643ab7db983907039b78b6bc2110029798962c` 共用 tree `3da1b827a2b97a50d1eeca4a58e3f6f691d0b567`。保留原卡、候選與外部驗收。

已核對 [#145 命令查原](../../modules/people/ux5-command-recovery.md)、[#155 職權生效](../../modules/people/ux5-effective-authority.md)、[#169 整頁重載](../../modules/people/ux5-document-reload-recovery.md)，以及 [#174 政策範圍](../../modules/people/test_ux5_scoped_access.py) 與 [#243 命令版本](../../modules/people/ux5-http-preconditions.md)。五筆合併均為基準祖先。沿用既有合成名冊、People 投影與 GET 契約，未改產品、權限、事件、資料庫、migration 或正式設定，未連線外部服務。

| 驗收與觸發 | 實際檢查與結果 | 限制與接回 |
|---|---|---|
| S19.1 缺入口 | 基準用上方單案命令，雙 SHA 皆為基準，run ID `pre-people`。退出 2，`no registered browser test`、0 執行、0 略過、1 BLOCKED、354 NOT_RUN，收據 SHA256 `536ac2c143c41991e446d28809a814dab7ef05dde134f9417aae50f1fa52596c`。接入 [PROBES](receipt.py) 後 [test_people_dispatch_and_cli](test_people.py) 經正式 runner 和校驗器回放，局部成功、操作失敗、缺原件分別退出 0、1、2 | 回放只替代安裝、監聽與瀏覽器程序。三寬 15 張畫面原件待同版 hosted Chrome |
| 換列、重載、重選 | [test_mounted_people_app](test_people.py) 以 Vite 建置入口，在兩份 jsdom 文件回放實際 HTTP 回應。探測最初預期重選時會收合待核定清單，實際保留五項，退出 1。重現測試見 `c5f26058663980119005c4be568f9ea7898b6c29`。修正 `people_view`，於 `9c725bf7579835e8aeb7939cf4193d8392afba0f` 連同全選、收據、CI 接線共 76 通過，退出 0 | 核對同一份 DOM 擷取與斷言、首列 v1、分析師 v7。可見性、鍵盤及真重載另由 Chrome 驗 |
| 角色及寫入隔離 | [exercise 與 test_people_read_boundary](test_people.py) 以 TestClient 回放三寬共 24 筆正式 GET，含 6 筆 403。清單與詳情各有拒讀紀錄，平台新增命令稽核 0。人員命令 6 → 6，投影未變，其他命令、outbox、寫請求增量皆 0 | 只觀察合成工作台與 SQLite，正式身分及撤權留給人員工作包 |
| 錯版、缺證與負例 | `test_each_people_observation_required` 逐一移除五種觀察或對應 PNG。`test_people_reject_mixed_or_incomplete_evidence` 驗混輪、雙 SHA、版本、身分、沿革、時序、拒讀、寫入、重用圖與錯誤退出碼。CLI 另驗 `--require-full` 拒絕局部收據 | 測試 PNG 為格式樣本，不列入實機證據 |
| 全選及失敗傳遞 | [test_runner.py](test_runner.py) 依登錄順序驗每支只派一次。在一次 `--all` 選案下以同一 TestClient 重播，離線樣本 8 PASS、347 BLOCKED、退出 2。各自注入 S14.2、S19.1 操作失敗，均退出 1。[test_ci_integration.py](test_ci_integration.py) 實跑 CI Bash，以程序替身驗 runner、校驗器非零傳遞及上傳清單 | [test_analytics.py](test_analytics.py) 與其他查閱案例共用呼叫方式，維持無專用 fixture。各 CI 單案不得合併推定全選通過 |
| 交接與未驗項 | Codex 獨立實作。前六筆已發布錨點的 Git 作者欄沿用共用設定 `Claude2`，各筆提交本文均有 `LLM-Agent: codex`。未改寫歷史。完整候選以 PR head 和 handoff 的 `CANDIDATE_SHA` 核對 | Antigravity2 保留唯讀獨審。同 SHA CI、實機原件、審查及合併由候選流程記錄。母卡 W01／W03 保留 89 流程、199 例外、60 畫面、7 條 E2E 與 Windows Edge。此處 `coverage=PARTIAL`、`acceptance=NOT_RUN` |

程式與測試提交 `5848d9fe49e3af1de4784378ccf7086a9fee32b1`。Linux、Python 3.12.3、pytest 9.2.0、Node 22.23.5，採用上方離線環境與暫存輸出目錄。Supervisor VM 未啟動服務、瀏覽器、Compose 或 PostgreSQL。

| 命令 | 結果 |
|---|---|
| `python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_people.py -x` | 68 通過，0 略過，退出 0。下列整套結果已含這 68 項 |
| `python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat --junitxml="$out/ux5.xml"` | 486 通過，0 失敗、0 錯誤、0 略過，退出 0。含 CI 接線 31、runner 11、收據 41、人員 68 和六組既有領域探測 |
| `python3 -m pytest -q -rs --tb=short tests/modules/people qa/test_ux_v4_people.py qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py --junitxml="$out/people.xml"` | 100 通過，0 失敗、0 錯誤、0 略過，退出 0。每組 pytest 各一則 Starlette TestClient／httpx 棄用警告 |
| `(cd apps/admin && node_modules/.bin/vite build)` 及 `node --test --test-concurrency=2 --test-reporter=tap tests/modules/people/ux5-*.test.mjs` | 建置成功，既有主檔超過 500 kB 警告。61 通過，0 失敗、0 略過、0 待辦，退出 0 |
| 八支 `.mjs` 各跑 `node --check`，另跑 `node "$module" --preflight` | 語法、People 腳本與套件版本檢查退出 0。預載套件缺 Playwright，在暫存目錄複製同版 apps/admin/package.json，以 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install --ignore-scripts --no-audit --no-fund --no-package-lock playwright@1.59.1` 安裝。`module` 指本版 people.mjs，未下載瀏覽器 |

## UX5-UAT-DEV-8 驗證紀錄

首次交付，無前輪退修。指定隔離分支 `codex/ux5-uat-dev-8`，核對派工時只有本卡寫入 worker，九檔範圍與任務一致。取得最新 dev 後從 `7d81cee8` 快轉至 `c69bdddf3abb3951a5cb7c5c11dbe7c049398f80`。DEV-7 [#263](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/263) 合併 SHA 對 origin/dev 的祖先檢查退出 0，原候選 `15b49f822c30804d344e5d7c474e4b66ba1be49d` 退出 1。兩者整樹 `f9fee590d12fa9f8b3dca63a4343baebede9af50` 相同。

核對 SERVICE 六次交付均在基準歷史內。沿用 [#194 同案與通知](../../modules/service_cases/traceability.md) 的結案限制和重讀入口。保留 [#199 成本](../../modules/service_cases/ux5-service-costs.md)、[#204 交易](../../modules/service_cases/ux5-cost-transactions.md)、[#250 合成來源](../../modules/service_cases/ux5-cost-composition.md)、[#252 查詢](../../modules/service_cases/ux5-cost-http.md)、[#258 成本頁](../../modules/service_cases/ux5-cost-workbench.md) 的 S14.3 邊界。未納入其他工作區草稿。未變更產品、RBAC、API、事件、資料庫或 migration。

| 驗收項與重現 | 正式路徑、版本及結果 |
|---|---|
| 選案、同客戶換案及重載 | 基準用上方單案命令、雙 SHA 均為基準、run ID `pre-service`，退出 2，0 執行、1 BLOCKED，收據 SHA256 `1aac35e6ac20daccd61d3b98957a583e203b87b49e5596a1b51677bcacb9692e`。新增 [PROBES](receipt.py) 與 [build_worlds](run.py) 後，`test_service_dispatch_and_cli` 驗正式 CLI 和原件重驗，局部、斷言失敗、缺原件分別退出 0、1、2 |
| 角色、HTTP 與副作用 | [test_service.py](test_service.py) 的 `test_seed_and_authenticated_reads`、`exercise`、`test_service_originals_and_browser_assertions` 禁止 socket bind，經 TestClient 取得 93 筆 GET，含 24 筆 sales 403。69 筆成功稽核與案件／版本相符，查閱沒有新業務命令、通知嘗試、結案或 outbox |
| 畫面文字與原件 | `python3 -m pytest -q tests/e2e/ux5_uat/test_service.py -k mounted --tb=short`。在 `d2e96792ea5887e1eba9f55baee5afe0146ea104` 由正式 App 的 CaseDetail 重現，退出 1。探測預期多了「核定」前綴。改用實際顯示的 `approve · human_reviewed` 後同例通過。Vite＋jsdom 沿正式元件操作，以當輪 ASGI 原件回放 fetch，重新掛載模擬重讀。實際重載和可視性留給 Chrome |
| 三寬、版本、缺證拒絕 | `test_missing_service_step` 逐一拿掉 11 步。`test_reject_service_evidence` 驗混案、錯版、混輪、錯身分、偽送達、漏原件、重用或缺圖、漏寬、寫入、稽核異動。另以 `--require-full` 拒絕 PARTIAL。空白 PNG、畫面樣本只供離線格式驗證 |
| 登錄、全選與必要檢查 | `c37b6b573933134fc94edcc09b8d3aa518ad97f2` 的 CI 參數誤指 S02.1。[CI 接線](test_ci_integration.py) 與收據測試 5 失敗、64 通過，退出 1。改為 S14.2 後 `57fa0d33acf6fd26f24408cf2f1c315430f8bb0d` 的 CI、收據及 [runner](test_runner.py) 80 通過。正式 capture 派送每支腳本一次，全選合成原件範例 7 PASS、348 BLOCKED 退出 2。注入 S14.2 斷言失敗退出 1。實跑 CI Bash，替換瀏覽器程序驗非零傳遞和上傳清單 |
| 同版審查與外部驗收 | 送審完整 SHA 見 PR head 和 handoff 的 `CANDIDATE_SHA`。Antigravity2 獨審、同 SHA 必要 CI、Chrome 原件和合併 SHA 須由候選流程另記。VM 未啟服務或瀏覽器。Windows Edge、合併後整合版、完整 355 案、真實外部提供者與上線條件留給母卡，`coverage=PARTIAL`、`acceptance=NOT_RUN` |

程式與測試版本 `0e361f55c54765e987115803b1e705ed18ed3a7b`，之後僅補本文。Linux、Python 3.12.3、pytest 9.2.0、Node 22.23.5，使用上方離線環境與暫存結果目錄。下列命令皆退出 0，兩組 pytest 各有一則 Starlette TestClient 相依套件棄用警告。

| 命令 | 結果 |
|---|---|
| `python3 -m pytest -q -rs tests/e2e/ux5_uat --tb=short --junitxml="$out/ux5.xml"` | 415 通過，含服務 65、CI 接線 28、runner 11、收據 41。JUnit 0 失敗、0 錯誤、0 略過 |
| `python3 -m pytest -q -rs --tb=short tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py --junitxml="$out/m13.xml"` | 225 通過，0 略過 |
| `node --test --test-concurrency=2 --test-reporter=tap tests/modules/service_cases/ux5-*.test.mjs` | 48 通過，0 略過、0 待辦 |
| `node --check` 逐支檢查七個 mjs，`node "$module" --preflight` | 語法及套件版本通過。共用 node_modules 缺 Playwright，在暫存目錄複製同版 apps/admin/package.json，以 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install --ignore-scripts --no-audit --no-fund --no-package-lock playwright@1.59.1` 安裝指定版本。`module` 指向本版 service.mjs，未下載瀏覽器 |

## UX5-UAT-DEV-7 驗證紀錄

分支 `codex/ux5-uat-dev-7`。起始工作樹為 `5a5aae3d32c4c87e1b01957b1d33c0cb9eb5a917`，正常 fetch 後以 `git merge --ff-only origin/dev` 採用 [DEV-6 #260](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/260) 的 `7d81cee87a658070d787ef7479bbbbff3f90f0ec`，`git merge-base --is-ancestor 7d81cee87a658070d787ef7479bbbbff3f90f0ec HEAD` 退出 0。Supervisor 派工的 Codex owner、隔離工作樹及唯一執行中的同卡 worker 已比對，首輪沒有待修審查。Antigravity2 僅任獨審。完整候選 SHA 以本卡 handoff 與 PR head 為準。

已核對 Catalog 七次交付的邊界。沿用 [#137 同筆互斥](../../modules/catalog/ux5-review-inflight.md)、[#170 同來源比較](../../modules/catalog/ux5-source-revision-comparison.md) 與 [#216 詳情](../../modules/catalog/ux5-source-details.md) 的列身分及失效規則。未觸發 [#219 審查確認](../../modules/catalog/ux5-review-confirmation.md)、[#223 影響預覽](../../modules/catalog/ux5-service-impact.md)、[#226 影響查詢](../../../database/proposals/ux-v5/catalog/service-impact-http-contract.md) 或 [#247 審查前提](../../modules/catalog/ux5-review-preconditions.md)。僅沿用 #247 測試的 repository 觀察方式。沒有替換正式請求、授權、回應或資料寫入方法。

| 驗收項與觸發情境 | 版本、定位與結果 |
|---|---|
| S02.1 登錄與入口 | 基準的 `test_workbench_fixture_without_listener` 1 通過。對 `receipt.probes(receipt.select(receipt.ledger(receipt.sources()), ["S02.1"]))` 斷言長度 1，實得空、退出 1。修後 `test_registry_and_negative_mode`、`test_catalog_dispatch_and_cli` 驗正式入口、同版選案、退出 0／1／2，S02.2 和 UC-02 流程無連帶通過 |
| 來源與版次 | `4fefa066a8da48d3eaaef7c584fc536d6ad78d53` 首次跑 `test_catalog_real_http_and_browser_comparison` 時，校驗器比對收件欄位漏列 source，合法原件被拒，退出 1。`3f4f4c2d717d2963ddd8c33aa0a24f18c5d196c8` 補入原件後，原樣本重驗及新測試世界重跑成功。Node 以 TestClient 原件呼叫 `assertCatalog`，錯誤來源版次、說明版次均拒絕 |
| 換列、重查、拒讀與零業務寫入 | `test_catalog.exercise` 驗三輪清單、四次單筆與清單及單筆拒讀，前後比對真實記憶體狀態。每寬的 17 步逐一刪除、改欄位、重播、換版、少稽核、增命令／事件、缺原件或缺圖均有反例。離線顯示樣本與 PNG 只測格式 |
| 共選與 CI | `3f4f4c2d` 新登錄後，舊 `test_registered_worlds_share_the_capture_contract` 與 `test_one_candidate_job_without_path_routing` 各失敗 1 項，退出 1。修後兩項通過。`test_runner.py` 核對登錄順序、每項只派一次，並在同一 TestClient 用正式 `--all` 回放。分析單選檢查無任何多餘的世界綁定 |
| 三寬畫面、同版原件、獨審及 CI | [ci.yml](../../../.github/workflows/ci.yml) 在同一候選 checkout 執行原五項及 S02.1。原件、SHA-256、退出碼與失敗訊息由 Actions 保存。實際 Chrome、同 SHA 獨審、CI 與後續整合狀態見本卡 PR 和 candidate lifecycle。VM 未啟動服務、瀏覽器或資料庫 |

程式及接線受驗版為 `ec22d35f908eb3e368d71bb88af0cb4dbcc1397b`。以下命令在 repo 根目錄執行，Python 測試使用 `PYTHONPATH=.:apps/api/src`、`LONGHAO_DECISION_SQLITE_PATH=:memory:`。所有列均退出 0、失敗及略過皆 0。Starlette TestClient 有一則 httpx 棄用警告。

| 命令 | 實際結果 |
|---|---|
| `python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_catalog.py` | 75 通過，含真實 HTTP 和 Node 斷言。全目錄另重跑同一檔 |
| `python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat --junitxml="$out/ux5.xml"` | 347 通過。全選樣本 6 PASS、349 BLOCKED，收據退出 2，維持 PARTIAL／NOT_RUN |
| `python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_ci_integration.py` | 25 通過，包含命令失敗、缺依賴、驗證失敗和上傳路徑限制 |
| `python3 -m pytest -q -rs --tb=short qa/test_ux_v4_catalog.py tests/modules/catalog` | 87 通過 |
| `node --test --test-concurrency=1 tests/modules/catalog/*.test.mjs` | 72 通過，含正式 App 的 DOM 案例 |
| 逐檔 `node --check`、`python3 scripts/validate_contracts.py`、`git diff --check 7d81cee8..HEAD` | 六份腳本、240 operations、407 schemas、64 事件及差異檢查通過 |

VM 共用套件目錄缺 Playwright，`node tests/e2e/ux5_uat/catalog.mjs --preflight` 首次退出 2。在暫存根目錄放同版 `apps/admin/package.json`，以 `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install --ignore-scripts --no-audit --no-fund --no-package-lock playwright@1.59.1` 安裝指定套件，從該目錄執行同一腳本絕對路徑加 `--preflight` 退出 0。這項檢查只驗套件載入。

## UX5-UAT-DEV-6 驗證紀錄

[PR #260](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/260) 的起始基準是 `49000e3c64c9b51f8b5b97fe570ce78ef1f5b070`。本卡首輪，未收到獨審退修。下表以 A 表示 `272e029891ca96d46ca0e6b68b7e787dbb2f3328`，B 表示 `64417a6915fb688f26b88c3c50cac486a0232ad0`。A 的 hosted 結果只對應該提交。

| 既有交付 | 證據邊界及本次接回 |
|---|---|
| UX4 [會員 HTTP](../../../qa/test_ux_v4_member_portfolio.py)、[合成共用世界](../../../qa/test_ux_v4_uat.py) 與 [原件](../ux4_uat/test_bound_receipts.py) | `scenario`、`bind_dedicated` 已核本人資料與跨戶隔離、發布及撤回。本次沿用測試輸入與正式 M02 路徑，不預建決策或採納回報 |
| 會員 DEV [#163](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/163) | 撤回與重播後的授權核對、讀取拒絕及清除。新增瀏覽器本人詳情 → 身分切換 → 空清單及另查原件 |
| [DEV-2 #179](../../modules/member_portfolio/ux5-execution-outcomes.md) | 實績用途和發布版本已由內部消費端檢查。本案只含分析用途，不推論實績、商業用途或發布 |
| [DEV-3 #215](../../../project/ux-v5-evidence/UX5-MEMBER/dom-build-boundary.md) | 解決 React DOM 測試載入。沿用既有 DOM 回歸，另由 CI 載入正式 App 與 HTTP |
| [DEV-4 #253](../../modules/member_portfolio/ux5-http-preconditions.md) | 已包含 `4b5a476106931d635e0b57d1465a1c74c2c69733`。沿用 HTTP 單一強 ETag，驗明線上版本等於 aggregate 版號加一 |

以下離線命令在根目錄執行，Python 3.12、Node 22.23.5。pytest 有 Starlette TestClient 棄用警告。各次執行的計數分列，不重複相加。TestClient 的回應與 store 均由正式服務產生，離線畫面欄位和空白 PNG 樣本只測收據格式。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_member.py
python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_ci_integration.py
python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_runner.py::test_all_selected_share_member_fixture tests/e2e/ux5_uat/test_matching.py
python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_member_portfolio.py tests/modules/member_portfolio/test_ux5_http_preconditions.py
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs apps/admin/tests/member-portfolio-client.test.mjs
python3 scripts/validate_contracts.py
git diff --check 49000e3c HEAD
```

| 驗收項或觸發情境 | 結果與修正邊界 |
|---|---|
| 選案、入口及本人版本 | 基準 `receipt.probes(receipt.select(receipt.ledger(receipt.sources()), ["S09.1"]))` 為空，斷言失敗退出 1。登錄後 `test_member_dispatch_and_cli` 驗入口、正式選案、完整雙 SHA 和退出 0／1／2。首筆工作台離線測試在基準 1 通過、0 略過 |
| 初讀、重開、拒讀、零寫入及反例 | `10906a7e6bfc83cd3d283ca7accfe41f1c5cf553` 的 [會員測試](test_member.py) 55 通過、0 失敗、0 略過，退出 0。逐一漏掉 13 步、改用途、身分、版本、HTTP 或原件、缺圖、重用圖、換輪、增加事件或寫入均拒絕。實際 Node 斷言讀正確版本退出 0，故意改為 2 退出 1 |
| CI 接線 | 接線前只跑 `-k 'one_candidate or (probe_exit and member)'` 為 4 失敗，退出 1。A 的 [CI 接線測試](test_ci_integration.py) 全檔 22 通過、0 失敗、0 略過，退出 0。沿用既有四項並增加獨立 `member` 步驟，runner 和重驗的失敗都傳給 job |
| A 的 [Chrome job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50245412263/job/154967736990) 與 [原件](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50245412263/artifacts/17203517317) | 五個 Chrome 步驟均退出 0。下載後在 A 重驗 `ci-50245412263-1-member`，摘要 `0722fe2149f2a184da945f3398c25be1c0c61fc9e87a24837043a038cf41cadc`。Chrome 159.0.8154.58，3 寬各 13 筆觀察、初讀與重載 ETag 均為 3、跨戶 404、寫入及外站 0。核對 12 張圖及兩份 JSON 雜湊，抽查清單、詳情、來源、拒讀畫面。S09.1 實跑 1、略過 0，354 NOT_RUN。重驗退出 0，加 `--require-full` 退出 2。Node/DOM 1197 通過、0 略過 |
| 共用工作台 | A 組合兩戶時，先完成評估再載目錄會令 M03 在首次匹配多出另一戶的刷新，`test_matching.exercise` 的關聯事件數斷言失敗。B 只調整共選的合成輸入時序及查核時間，維持每次唯一事件。[共用工作台](test_runner.py) 加匹配回歸 52 通過、0 失敗、0 略過，退出 0。全選收據樣本 5 PASS、350 BLOCKED、退出 2 |
| 舊全選呼叫端 | A 的 hosted 離線檢查 268 通過、1 失敗。B 的本機全目錄 269 通過、1 失敗。均 0 略過、退出 1。唯一失敗是舊案例全選卻只交四項探測。下節記錄重現、合併測試及回歸結果 |
| 既有會員回歸 | B 的 UX4 會員與 DEV-4 HTTP 8 通過、Node/DOM 88 通過，均 0 失敗、0 略過。5 份腳本 `node --check`、契約檢查與差異檢查均退出 0。契約涵蓋 240 operations、407 schemas、64 事件。VM 預裝目錄缺 Playwright，先以暫存目錄照 CI 安裝套件，`member.mjs --preflight` 退出 0。VM 未啟動服務、瀏覽器或資料庫 |
| 相容性與驗收 | 無產品、API、事件、RBAC、相依套件或 migration 變更。保留 `coverage=PARTIAL`、`acceptance=NOT_RUN`。Antigravity2 獨審、同 SHA 必要 CI、合併與完整驗收由既有流程記錄 |

### 全選案例整合與回歸

修前 `fbae8d4739dde0ebb9b30e5a4db9fbf0dc7e3627` 的 [Actions 50246762778](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50246762778/job/154972153390) 五個 Chrome 步驟成功，離線 269 通過、1 失敗、0 略過。[舊測試](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/fbae8d4739dde0ebb9b30e5a4db9fbf0dc7e3627/tests/e2e/ux5_uat/test_analytics.py#L339-L373) 分別建立工作台、匹配、稽核和分析資料，再改寫選案，漏了會員命令。下列第一個命令只在該舊版執行，1 失敗、0 略過，退出 1。`receipt.report` 在第 784 行正確拒絕 `missing or failed command`。

合併 `origin/dev` 的 `5a5aae3d32c4c87e1b01957b1d33c0cb9eb5a917` 後，修正提交 `67d935ac92cac81ebe4bdfe2b3e111f9e39128e3` 移除舊全選測試與專用匯入。[共用案例](test_runner.py#L194) 改走 `receipt.arguments` 的 `--all`，沿用 `run.build_worlds`、同一個 TestClient 和五項探測的觀察。未變更收據校驗。以下修後命令沿用上方環境，`RUNNER_TEMP` 為當輪暫存目錄。

```bash
# 修前
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat/test_analytics.py::test_all_probes_still_block_full_acceptance --tb=short
# 修後
python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_runner.py::test_all_selected_share_member_fixture tests/e2e/ux5_uat/test_analytics.py
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat --tb=short --junitxml="$RUNNER_TEMP/ux5.xml"
grep -q ' skipped="0"' "$RUNNER_TEMP/ux5.xml"
```

| 修後檢查 | 實跑結果 |
|---|---|
| 共用案例與 S21.4 | 55 通過、0 失敗、0 略過，退出 0。355 列中 S00.1、S03.1、S09.1、S20.1、S21.4 的離線樣本通過，其餘 350 列受阻。`receipt.verify` 回傳 BLOCKED、退出碼 2，維持 PARTIAL／NOT_RUN |
| 同輪原件 | 在同一案例依次移除每個準備及探測命令，均拒絕。分別竄改 `matching-world.json` 的產品 SHA、工具 SHA、run ID，均拒絕混輪。還原後換入單選的 `analytics.json` 也被拒絕 |
| [ci.yml](../../../.github/workflows/ci.yml) 的 offline 原命令 | 全目錄 269 通過、0 失敗、0 錯誤、0 略過，退出 0。JUnit 含會員 55、分析 54、匹配 51、收據 41、稽核 35、CI 接線 22、runner 11。上列 55 已包含在內 |
| 相容性 | 上方會員 Python 8 項與 Node／DOM 88 項全過，各 0 失敗、0 略過。五個 `node --check`、文件、契約、SQL 語法、公開倉庫與 `git diff --check origin/dev...HEAD` 均退出 0 |

候選 checkout、五項 Chrome 執行及下載重驗結果見 [PR #260](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/260) 的同版紀錄。各次 CI 單選收據分開保存。Windows Edge、研究相依、89 子流程、199 例外、60 畫面、七條 E2E 與外部驗收仍由 UX5-UAT 接回。

## UX5-UAT-DEV-5 驗證紀錄

[PR #255](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/255) 的基準為 `48efab84a1150222bafcce0ac9623f37096e3ff4`。已確認包含 DEV-4 合併 `9706a1e6ac300397512a05b7b155590e4ce4aa40` 與 UX5-MATCH-DEV 至 DEV-6（#129、#173、#183、#238、#244、#246）。舊提交 A 為 `e762c1c270b91af76a74b4fc926fcac2bfd8f870`，修復提交 B 為 `0ca07cacee9b533e3449d7acab1da9e88a377627`。本輪修復來自全選回歸與 CI，尚無獨審退修。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat/test_analytics.py::test_all_probes_still_block_full_acceptance --tb=short
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat --tb=short
```

| 驗收項與觸發方式 | 實際結果與依據 | 限制及接回位置 |
|---|---|---|
| S03.1 登錄與派送 | 基準使用上方單案命令，雙 SHA 均為基準，run ID `dev5-s031-baseline`，runner 與重驗退出 2，入口空、執行 0，收據 SHA256 `e0885b666f706693a0620701a9bae531e77c54c1ebbb31a2391ab006eba300d9`。B 的 `test_matching_dispatch_and_cli` 經 `receipt.PROBES` 選到 UI-08，驗局部成功、失敗與缺原件退出 0、1、2 | CLI 測試替換建置、監聽與瀏覽器。真畫面須核對當輪 Chrome |
| 全選缺匹配命令 | A 跑第一行退出 1，`receipt.report` 拒絕 `missing or failed command`。[舊 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50235296380/job/154934752384) 同一案失敗。B 的 [test_analytics.py](test_analytics.py) 接回 `test_matching.matching_observations` 及 `artifacts`，同命令 1 通過、0 略過，退出 0。四個指定畫面各 PASS，351 BLOCKED，收據退出 2，PARTIAL、NOT_RUN | 四組離線樣本僅驗收據。逐一刪除 5 個準備命令及 4 個探測命令、換輪、換選案或錯置任一 SHA 均拒絕 |
| 正式命令、版本、理由、權限與副作用 | B 跑第二行 211 通過、0 失敗、0 略過，退出 0。Python 3.12.3、pytest 9.2.0，有 Starlette 棄用警告。[test_matching.py](test_matching.py) 以禁綁埠的 TestClient 驗 `evaluate_matching`、`_command`、`_record` 與 403。實際 Node 斷言正例退出 0、故意改理由退出 1。錯圖、漏步驟、漏原件、混用版本、重複事件與略過都拒絕 | DOM 及 PNG 離線樣本無瀏覽器驗收效力。無產品、API、事件、權限或 migration 變更 |
| Chrome 三寬與必要 CI | B 的 [test_ci_integration.py](test_ci_integration.py) 驗四個探測的工作流選案、錯誤傳遞與上傳清單。上方四個 `node --check` 以 Node 22.23.5 執行均退出 0 | 最終雙 SHA、CI run、收據摘要、原件與重驗結果記於 PR #255 與同卡 handoff。僅採同候選結果，合併 SHA 另計 |
| 獨審及母卡 | Antigravity2 依交接的完整 SHA 獨審。核對同版畫面、收據與 CI 後由既有流程記錄結論 | 不授予完整畫面或 UAT 驗收。UX5-UAT 保留原相依、Windows Edge 實機、89 子流程、199 例外、60 畫面、7 條 E2E 與外部驗收 |

## UX5-UAT-DEV-4 驗證紀錄

開發基準 A 為 `aca12d3889ba69d48453782b4911bcf1af4f9fd4`，B 為 `90ea6f21dbb6c7c4e643464fd405202297ecefa9`，C 為 `0ef4c16c7e337d00d6630324b4b2ca983c375a04`。首次交付，無前輪退修。Python 3.12.3、pytest 9.2.0、Node 22.23.5。下列 pytest 用上方環境及 `python3 -m pytest -q -rs -p no:cacheprovider --tb=short`，有 Starlette TestClient 棄用提示。

| 驗收或缺陷 | 依據、命令與實跑結果 | 仍需核對 |
|---|---|---|
| 選案、版本與入口 | 派工收據雙 SHA `5632b5f60b37695d8c99fd7fdc1728d921b5273d`、SHA256 `190f01e44182aa1f53e875483187769f327fd12703aff0f173490d5295619db2` 已核對。A 用上方 S21.4 命令、run ID `supervisor-s214-gap`，退出 2，無探測，執行 0，SHA256 `a1d9f358d9206b4e410af3d93f92ac12b02f2a08e655c64aca7898ecb98c79c2`。C 用絕對 Python 路徑、PATH 僅 Git，同案已解析正式入口與 `analytics.mjs::analytics`，缺 Node 時 runner 和重驗均退出 2，SHA256 `613181c66189353e1cfe32a7c137a88890782476862f54f06cd34f3588be7fbf` | 均僅證明派送與阻擋，瀏覽器執行 0 |
| 模式、來源原件、不可計算、無權與唯讀 | C 的 [test_analytics.py](test_analytics.py) 54 項通過。禁 bind 的 TestClient 以 `run.build_fixture` 和 `analytics_router` 每寬實際 GET 九次，查到 6 份來源、3 次 403，稽核與世界計數不變。用格式樣本檢查 CLI 退出 0／1／2、錯版、缺圖、重複圖、空原件、漏斷言、寫入、換身分後多取明細與略過 | UI 欄位與 PNG 是離線格式測資，真瀏覽器另驗 |
| S00.1、S20.1、S21.4 與全量 | C 的 `test_all_probes_still_block_full_acceptance` 在三探測格式樣本完整時仍有 352 BLOCKED，退出 2，刪除命令或混輪均被拒。C 跑 `tests/e2e/ux5_uat` 共 154 通過、1 失敗、0 略過，退出 1 | `test_audit.py:269–283` 的舊全選案例只提交兩個命令，`receipt.report` 拒絕。已請 Supervisor 協調範圍以更新此呼叫端 |
| CI 三寬與失敗傳遞 | B 的 [test_ci_integration.py](test_ci_integration.py) 16 通過，退出 0。接線前選 `-k 'one_candidate or probe_exit'` 有 4 失敗，接線後 7 通過。實跑 YAML Bash，驗缺 Node、runner／verifier 失敗與上傳清單。三個 .mjs 的 `node --check` 與 `--preflight` 通過。預載依賴缺 Playwright，隔離目錄使用 npm 離線快取 1.59.1 | 由同版 Actions 核對實際 Chrome、截圖、收據和 checkout |
| 正式產品相容 | B 跑 `tests/modules/analytics qa/test_ux_v4_analytics.py qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py` 共 64 通過。隔離匯出首次複製展開了 .bin 連結，建置失敗。保留連結後 `npm run build --prefix apps/admin` 通過，有大檔提示。`node --test --test-concurrency=2 --test-reporter=tap tests/modules/analytics/*.test.mjs` 共 75 通過。無略過。文件、契約、SQL 語法及公開倉庫檢查通過 | 未修改產品、API、事件、權限、資料表、migration 或外部專案。無 PG 或真供應商實測 |
| 獨審與母卡 | 最終候選、PR head、Antigravity2 獨審、必要 CI 與 merge SHA 由同卡交接及 GitHub bus 分別追蹤 | 合併後接回 UX5-UAT。Windows Edge、UC-21-H、正式成本與政策、全平台及外部驗收保留 |

### 首輪授權 Chrome 實跑

[草稿 PR #248](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/248) 的 [50189384166](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50189384166/job/154782456608) 實際 checkout `ee0a83c5fb848d0ac11776fef4e69e3e7b36d17c`。下載 [17179687945](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50189384166/artifacts/17179687945)，以 Actions 印出的 SHA256 重驗。S00.1 正例退出 0，故意負例退出 1，S20.1 退出 0。S21.4 收據 `4c5e1d867783a45ad55a6ec8e5838a88782d9b1ee6b5c5a1b418e37e732d25ac` 退出 2。1280 有缺口、摘要、下鑽及受限四圖，人工核對可讀。後續拒絕流程未完成，Node 300 秒逾時，0 案可計，1440／1600 未執行。離線步驟同 C，154 通過、1 失敗。Node／DOM 1,152 通過、0 略過。資料庫及契約工作成功。

`AnalyticsWorkbench.useAnalytics` 收到 403 立即顯示拒絕，不讀回應本文。第一輪無法從圖檔判定確切卡點。後續探測分開驗瀏覽器請求、403 與畫面，以及獨立 GET 的錯誤碼。每寬單獨限時並於關閉上下文前保存觀察，避免整輪逾時丟失證據。結果須以新 SHA 確認。

### 第二輪失敗與選案回歸

[第二輪 Actions 50191895339](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50191895339/job/154791076592) 的 checkout 為 `185d788b24503fe1641ddad39f340af6b7b86760`。三項 Chrome 探測通過，離線套件 155 通過、1 失敗、0 略過，故必要檢查失敗。該版以 `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat/test_audit.py::test_all_requires_both_probes_bound_to_same_selection --tb=short` 重現，退出 1。舊測試全選 355 案卻只提供工作台與稽核命令。登錄 S21.4 後，`receipt.report` 正確拒絕缺少 analytics 命令的收據（`missing or failed command`）。

修正僅限 [test_audit.py](test_audit.py) 的選案與斷言。以下兩例實跑 2 通過、0 略過，退出 0。最終候選 SHA、完整回歸及該版 Chrome 原件見 [PR #248 驗證紀錄](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/248)，舊版畫面不計入候選。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q \
  tests/e2e/ux5_uat/test_audit.py::test_workbench_and_audit_share_one_partial_selection \
  tests/e2e/ux5_uat/test_analytics.py::test_all_probes_still_block_full_acceptance --tb=short -s
```

| 選案 | 收據與拒絕條件 |
|---|---|
| 明選 S00.1、S20.1 | 2 PASS、353 NOT_RUN。正式 `receipt.py` 退出 0，加 `--require-full` 退出 2。換回單選的稽核原件即拒絕 `mixed browser run` |
| 全選 355 案 | 三探測齊備仍為 3 PASS、352 BLOCKED，退出 2。任一探測命令缺失或混用另一選案的原件均拒絕。兩例均保持 PARTIAL、驗收 NOT_RUN |

## UX5-UAT-DEV-3 驗證紀錄

首次交付。開工基準 `84561a0df8bc2d6a5db201770eaf2c070e7fd797` 已用 `git merge-base --is-ancestor` 確認包含 #202 `1a76a03465e084ac821163e8a2211bd7ff3fa3ee` 及 #181 `d61a77fa3b96dbd8454e89f43dcf4987b7b55501`，均退出 0。下表 A 為 `ca452370ce2a0dafd1cdea1927492ea4477a7ee3` 啟動的產品相容性檢查，B 為 `432e0eacb98515210bcab3b2d4385e1bb17186f6` 工具檢查。Python 3.12.3、pytest 9.2.0、Node 22.23.5。pytest 均用上方環境、`python3 -m pytest -q -rs -p no:cacheprovider --tb=short`。各組零略過，有 Starlette TestClient 棄用提示。

| 觸發情境／驗收 | 正式入口及實跑證據 | 結果與界線 |
|---|---|---|
| S20.1 選案 | 上方單案命令以基準為雙 SHA，run ID `supervisor-audit-map` | 修前重跑退出 2，`test_id=null`、0 執行，收據 SHA256 `996cf75382cfd960bc5c78eb8503b182d9d44f7fcc3b5336c0738751e159ad01`。B 限制 PATH 只供 Git，以 Python 絕對路徑重跑，已解析 `audit.mjs::audit` 和正式路由，因缺 Node 受阻，執行與驗證均退出 2，收據 SHA256 `ba827c64162aeb1e1c067125031b6520d28dee9dbde94bfde63b2d8e902e96c4` |
| 母體拒絕、補來源與原件 | B `tests/e2e/ux5_uat`，含 [test_audit.py](test_audit.py) 的 `exercise`、`test_same_fixture_gap_recovery_and_stored_lock` | 98 passed，退出 0。禁 bind 的 TestClient 經正式 HTTP 命令驗 409、原版本未變、核定範圍及三筆原件封存。合成 UI 紀錄與 PNG 僅驗格式 |
| 三寬、選案、略過與缺證 | B 同組 `test_refuse_invalid_audit_evidence`、`test_audit_cli_dispatch_and_recheck`、`test_all_requires_both_probes_bound_to_same_selection` | 跨 SHA、來源換版、混輪、缺斷言、錯樣、缺圖、跳過都拒絕。局部、失敗、受阻各退出 0、1、2。兩探測均成功的格式案例仍有 353 BLOCKED，全量拒絕 |
| CI 與工作台相容 | B 同組 [test_ci_integration.py](test_ci_integration.py) 讀正式 YAML，執行 Bash、正負例驅動及缺 Node 的實際 CLI。上方兩個 Node 語法檢查 | 非零退出碼及上傳清單回歸通過，排除 headers 和網路原檔。JS 語法均退出 0。實機、實際上傳和截圖可讀性另由當輪 Actions 與獨審核對 |
| 領域及共用回歸 | A `npm run build --prefix apps/admin`、`node --test --test-concurrency=2 --test-reporter=tap tests/modules/audit/*.test.mjs`、pytest `tests/modules/audit qa/test_ux_v4_audit.py` 和上方 FOUNDATION／UX4 組 | 建置退出 0，有大檔提示。DOM 179、Python 89、28 passed，各退出 0。B `python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/check_public_repository.py`、`git diff --check origin/dev...HEAD` 各退出 0 |
| 原卡與獨審 | 本卡 handoff、PR head、同版 Actions 與 GitHub bus 保留候選 SHA、Antigravity2 獨審與實際 merge SHA | VM 未啟服務、Chrome、Edge、PG 或外部 provider。無產品、API、事件、權限或 migration 變更。合併後兩張母卡仍須在整合 SHA 重驗全部範圍，含完整 S20.1、UC-20、Windows Edge 與外部驗收 |

## UX5-UAT-DEV-2 · W03 候選 CI

[ci.yml](../../../.github/workflows/ci.yml) 的 `ux5-uat` 只在 push main 和 workflow_dispatch 執行，使用事件 SHA。每次完整檢查只排一次，不依修改路徑分流。PR 事件只執行 `quick-checks`，checkout 使用 `pull_request.head.sha`，並在此之前拒絕外部 fork。原契約與資料庫工作保留既有 checkout 語義，在手動執行時檢查所選分支的 head。合併後另驗時，須核對該次實際 checkout 與指定 merge SHA。

1. `revision` 寫出預期值與實際 HEAD，不符即停止。Linux runner 安裝並確認繁體中文字型後，`pair` 用同一完整 SHA 呼叫上方雙例程式，run ID 為 `ci-<run_id>-<run_attempt>`。工具內的 `receipt.binding` 另核對來源檔與產品 fixture。S00.1 正例通過且負例確實因 `completed-count` 失敗後，DEV-15 另要求 S21.2 單案及其混輪拒絕檢查通過。
2. Python 依賴安裝完成後，即使雙例失敗仍執行 `offline` 與 `dom`。兩步分別檢查 pytest JUnit 與 Node TAP 的略過數，非零退出碼會保留。原逐模組 pytest 前先安裝 admin 依賴並確認 jsdom，防止 M01 互動案例被略過。DOM 僅驗元件行為，Chrome 雙例獨立執行。
3. 在 Actions 下載 `ux5-uat-<run_id>-<run_attempt>`，保留 14 天。`always()` 收集 `revisions.txt`、已執行步驟的 `*.exit`、探測標準輸出 `pair.log` 與 `pair/{positive,negative,recovery}/` 下已有的收據、操作紀錄、截圖和副作用檔。逐例退出碼見收據的 `exit_code`，子命令見 `commands`。用該輪 Actions 紀錄印出的雜湊和 ID 依上節重驗。正例受阻會停止雙例，啟動前失敗可能沒有收據或截圖。保留實際產物，不補造空白證據或上傳原始網路紀錄。

在已安裝相依套件的乾淨 Linux checkout，以下為 `dom` 的建置與測試命令。涵蓋 admin 的 Node 測試、工作清單與恢復焦點、研究換檔和各模組 UX5 測試。須保留整份 checkout，analytics 會呼叫 Python 的 OpenAPI 校驗。

```bash
npm run build --prefix apps/admin
node --test --test-concurrency=2 --test-reporter=tap \
  apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs \
  tests/modules/*/ux5-*.test.mjs
```

### W03 驗證紀錄

基準 `c80cd53d85c7afd5c504877590446c9b415e410b` 與 [#149](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/149) 的六個工具檔一致。首次開發，無歷次退修。Node 套件驗於 `e1a761b9ae5c73f7bc3f38bb9b85bd884ffe9b79`，安裝順序與逐模組回歸驗於 `ecc03236ec718ada1c75788495cb922b491589c1`，完整 UX5 離線回歸驗於 `7c1ff5be409f1e87c0e6b25c23f98e7a403921bf`。Linux、Python 3.12.3、pytest 9.2.0、Node 22.23.5。

| 情境 | 正式入口與可重跑證據 | 結果與界線 |
|---|---|---|
| 純工具、純產品、混合提交 | [test_ci_integration.py](test_ci_integration.py) 的 `test_one_candidate_job_without_path_routing` 和 `test_checkout_and_pair_across_tool_product_and_mixed_commits` 讀取正式 YAML，對暫存 Git 提交執行 `revision`、`pair` | 將新測試放入基準副本，pytest 加 `-k 'one_candidate or dependencies_precede'`，缺 job 及 jsdom 檢查共 2 failed，退出 1。新版接線測試 10 passed，退出 0。三輪收據的雙 SHA 均等於各自 HEAD，錯版拒絕。測試從 PATH 移除 Node 和 npm，正例退出 2、雙例非零，仍保留 BLOCKED 收據、退出碼與紀錄 |
| 正負例及部分覆蓋 | `test_real_pair_requires_the_deliberate_failure` 執行 `browser_pair`、`run.main` 與實際收據 CLI。隔離子程序呼叫及 `run.capture`，沿用 `test_receipt.sample` 合成檔案 | 正例失敗、負例互動錯誤或啟動錯誤均拒絕。核對上傳樣式包含已有截圖及 JSON，排除 headers 和網路檔。`--require-full` 拒絕部分結果，退出 2。實機及上傳須在 Actions 驗證 |
| 離線與故障傳遞 | 上方 UX5 pytest，含 `test_offline_commands_propagate_failures_and_reject_skips` 用小型樣本執行工作流原 Bash，僅替換 npm 安裝與建置 | 59 passed、0 skipped，退出 0。測試涵蓋兩套報告的失敗和略過。上方 FOUNDATION 與 UX4 合跑 27 passed、0 skipped，`node --check` 通過。pytest 有 Starlette 棄用警告 |
| Node/DOM | 上方建置及 Node 命令，使用 VM 預載相依套件的隔離副本。另跑 `python3 -m pytest -q tests/modules/customer_identity_application/test_ui_contract.py` | 建置退出 0，有大檔提示。6 個 admin 檔及 23 個模組檔共 822 passed、0 skipped，退出 0。M01 在未裝依賴時 3 passed、17 skipped，安裝後 20 passed。VM 離線重新安裝缺 tldts 快取，退出 1，已驗 `dom.exit` 保留 1 |
| 逐模組及相容性 | 依 `ci.yml` 原迴圈對 `tests/modules/*/` 分別執行 `python -m pytest -q -p no:cacheprovider "$suite"`。VM 用 Python 3.12.3 提供 `python`，設定上方 PYTHONPATH 與記憶體測試庫 | 23 個目錄合計 854 passed、0 skipped，退出 0，含前述 M01 案例。文件、契約、SQL 語法、公開檔案及 `longhao_platform.main --check` 均退出 0。未在 VM 啟動 PostgreSQL 或服務 |
| 獨審與完整 CI | 本卡 handoff、PR head、Actions run 及 GitHub bus 分別記錄候選、實測、獨審與合併 SHA | Claude 同候選獨審、全新安裝、Chrome、下載檔與完整 CI 以實際結果為準。無產品、API、事件、DB、migration、權限或外部服務變更 |
| 繁中截圖可讀性 | [首輪 Chrome 工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49782452479/job/153368895819) 驗 `762434a24c23bb50eba7178e60734eb51a2a94cd`。下載 [16992532664](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49782452479/artifacts/16992532664)，校驗 ZIP 與兩份收據，正例、負例、要求全量分別退出 0、1、2 | Chrome 158 三寬度正例都讀到 12 筆，負例命中 `completed-count`，但 1280、1600 截圖中文均呈方框。加入 `fonts-noto-cjk` 與 `fc-list` 檢查，保留 `fonts.exit`。新候選須重新下載並目視核對中文標籤與案件名稱 |

額外核對舊版混合桌面套件。建置完成後執行 `env -u LONGHAO_EDGE_EVIDENCE node --test apps/admin/tests/delivery-monitor-layout.mjs apps/admin/tests/recovery-time.mjs`，1 passed、1 failed、4 個 Windows Edge 案例 skipped，退出 1。`delivery-monitor-layout.mjs:76` 的合成列缺少現行 `validTarget` 所需的 `tenant_id` 和 `content_sha256`，未顯示 `#m09-reason`。已回報 Supervisor 協調該檔。兩檔未納入本次 Linux UX5 套件。正式交付模組的兩個 `ux5-*.test.mjs` 已納入。89 子流程、199 例外、60 畫面、7 條 E2E 及 Windows Edge 完整實測仍由母卡承接。

## UX5-UAT-DEV 初始驗證紀錄

初始 d195250229c5bb19ce0239b116cdea733fce9624 快轉至開發基準 `884c89bba3253272053f1151df6a1022c8eda8ac`。該基準無此工具。本輪新增功能，無舊退修。下表為程式 checkpoint `01302937d23960718119be35e2374b43b8bc3d46` 的本機紀錄。最終 candidate、重跑、PR 的實際 CI checkout、獨審與 merge SHA 依同卡 handoff、PR 和 GitHub bus 分開追蹤。

| 驗收項 | 實作與可重跑證據 | 已知限制 |
|---|---|---|
| 工作台入口、同輪合成 tenant | `run.prepare` 對開發基準匯出、安裝、build、Playwright 載入各退出 0。`test_workbench_fixture_without_listener` 禁止 bind，行程內驗到相同租戶、12 筆原件及穩定的計數 | 未啟動網路服務 |
| 正式識別、SHA、空樣本、skip 與缺證 | 上方 UX5 pytest 退出 0，49 passed、0 skipped。含 Chrome／Edge 合成檔案、失敗退出碼、不同輪與副作用反例。上方缺案命令實跑與校驗均退出 2，5 BLOCKED、350 NOT_RUN、0 PASS | 格式測試不給實機信用 |
| 正負例辨識 | `test_browser_count_assertion_only` 直接執行 JS 斷言，12 與故意要求 13 分別退出 0、1。`node --check` 退出 0 | VM 禁啟服務，真瀏覽器雙例與 Windows Edge 尚待授權環境執行 |
| 相容性 | 上方 FOUNDATION 與 UX4 pytest 退出 0，27 passed、0 skipped。兩組 pytest 各有 Starlette TestClient 棄用警告。無 API、事件、DB、migration、權限或產品頁面變更 | 不含全量回歸、外部整合或上線核准 |
| UX5-UAT-PREP W03、同版獨審 | 初始提交當時 ci.yml 執行 UX4 測試與 admin build，ux-v4-audit-browser.yml 固定歷史產品 | UX5 候選工作及證據保存接回上方 W03。歷史 UX4 工作維持原用途 |

母卡仍保留全部相依、`operational_acceptance_sha` 與 `ux_v5_acceptance_report`。各 owner 後續按原始 case_id 登錄正式入口、具體斷言與原件讀回，擴充 `receipt.report` 對應的證據校驗。合併後在同一產品 SHA 補全流程、例外、畫面、E2E、鍵盤與 11 狀態，另核帳務、audit/outbox、真供應商與政策缺口。

### UX5-UAT-DEV-16｜S17.3 受限申報查閱與隔離

合併後接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 的 [S17.3](../../../docs/ux-v5/text/S17_3.txt) 查閱部分。基準 `fb1f19634ba237fce4f33bbd133ea158e3d4c856` 已含 DEV-15 `2bb295a138696cceedfc9bafd0a9d7270c44284f` 與 AML #311 `d9154e4e47fe3d465e3457a5e70848abe08d760b`，當時 `receipt.probes(["S17.3"])` 回空。UX4-UAT 處於 acceptance，無執行中的寫入者。本卡只修改此目錄，沿用 [M04 原生路由](../../modules/aml_cft/test_ux5_filing_native_entry.py)，未修改產品、HTTP 或事件契約、DB migration、CI 工作流及外部專案。

限授權的隔離桌面環境，以同版乾淨 checkout、全新目錄和 run ID 執行。保留退出碼與原件，將第一個命令印出的 SHA256 另交驗證者執行第二個命令。

```bash
U=tests/e2e/ux5_uat
TOOL=$(git rev-parse HEAD)
args=(artifacts/ux5-aml --case S17.3 --channel chrome --product-sha "$TOOL" --tool-sha "$TOOL" --run-id aml-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

| 核對項 | 正式入口及證據 |
|---|---|
| 初始狀態 | [AmlWorld](run.py) 單獨啟動合成世界，依 M04 測試建立一案與兩版待核決稿，案件版本 3。操作前鎖定 repository，含 4 筆冪等紀錄與 4 筆 outbox。無核准、提交、補正或查原命令。 |
| 查閱 | [aml.mjs](aml.mjs) 由 App UI-10 案件明細開啟「受限申報」，檢查最新稿與第一版，重讀申報紀錄，聚焦返回按鈕按 Enter，整頁重載後再進入。切換業務身分，核對畫面清除及案件、申報各自的原生 403。網路防護只放行本機讀取，不供應替代回應。 |
| 原件 | [aml_evidence](receipt.py) 核對 aml.json、aml-world.json 及 1280、1440、1600 各寬的 latest、history、return、denied 圖。每寬 9 筆 GET 各對應一筆讀取稽核，核對同輪時間、correlation、身分、本文摘要、ETag、版本清單、建稿人、全文與附件摘要。repository 只容許讀取稽核追加，平台與模組 outbox、命令數不變，假供應商提交及查原均為零。 |
| 離線限制 | [test_aml.py](test_aml.py) 的格式樣本用空白 PNG，DOM 透過管線連到 TestClient，聚焦後用 click 啟動返回，重載以重新掛載 App 模擬。實體 Enter、畫面尺寸與實圖須由上述入口取得。離線測試與 CI 接線不給實機驗收分數。 |

Chrome、Windows 可見 Edge、PG 與外部供應商本機執行各 0。完整 UC-17、實際核決／申報、補正、未知結果恢復、留存與法遵政策、整合版圖證及業務驗收留給 UX5-UAT。獨審與 CI 須對應 handoff 的完整候選 SHA，合併 SHA 另由 GitHub bus 記錄。

#### 本次修正與離線驗證

Python 3.12.3、pytest 9.2.0、Node 22.23.5，使用本頁離線檢查環境。下列測試皆未啟動監聽器、瀏覽器或容器。除明列的重現與負例外都退出 0，略過 0。

| 觸發情境 | 證據與修正 |
|---|---|
| 拒絕回應 | `d2733b9760caac6650efc7c565eff0b9f07bc6a9` 初版用申報拒絕訊息核對案件，正例退出 1。兩者均 403，案件拒絕稽核含案件 ID，申報拒絕不含。分開比對後 `7f1a4386be3084db1d0ba7ead4984d5d00b38eb3` 的 `python3 -m pytest -q "$U/test_aml.py" "$U/test_receipt.py"` 76 過。 |
| 正式 App 摘要 | 初次 DOM 掛載缺 TextEncoder 及 Web Crypto，申報明細未呈現，退出 1。接入 Node 原生實作，保留正式 verifyRevision。`12f571ef3ea2de5ac9639185330be5787b067a49` 的 UX5 pytest 962 過，另跑 `python3 -m pytest -q 'tests/modules/aml_cft/test_ux5_filing_native_entry.py::test_native_filing_entry[GET]'` 1 過。 |
| 隔離與錯證 | 同版單獨建立 AmlWorld，前後 sys.path 比較退出 1。M04 conftest 也會插入路徑，改為完整還原。`49f547662d1dda7b29bd633d265e58e5f691f015` 的 `python3 -m pytest -q "$U/test_aml.py"` 32 過，含匯入隔離、隱藏欄位殘留、空附件、缺圖、跳步、混輪、重算摘要仍錯版或拒絕洩漏、供應商計數與稽核異動。 |
| 缺 Node | 同版 PATH 只提供 git，以 Python 絕對路徑執行上述兩個 CLI，run ID `aml-offline-no-node`。各退出 2，1 BLOCKED、354 NOT_RUN、0 執行、0 略過。收據 SHA256 `f114dce42257f006de2536283b7b433bfd74e55cc00cf1981b9a8f07540f45f8`。 |
| 相容性 | 同版 `python3 -m pytest -q tests/e2e/ux4_uat/test_bound_receipts.py` 4 過，`node --test --test-reporter=tap "$U/audit-reload-races.test.mjs"` 13 過，15 個 mjs 各跑 `node --check` 及 `git diff --check origin/dev` 通過。 |
| 最後程式回歸 | `49f547662d1dda7b29bd633d265e58e5f691f015` 執行 `PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest -q --tb=short tests/e2e/ux5_uat -r s --junitxml=/tmp/ux5-aml-R4x3At.xml`。971 過、0 敗、0 錯誤、0 略過，OpenTelemetry 與 Starlette TestClient 各有一則棄用提示。全選格式回放 14 PASS、341 BLOCKED，換入 S17.3 失敗樣本保留 FAIL，退出 1。其後只更新本紀錄，最終 SHA 見同卡 handoff 與 PR。 |

### UX5-UAT-DEV-17｜S00.2 客戶 360 註冊收件與身分隔離

合併後接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 的 [S00.2](../../../docs/ux-v5/text/S00_2.txt) 查閱部分。起點 `8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036` 已含 DEV-16 #314，`receipt.probes(["S00.2"])` 回空。核對進行中任務未見同範圍寫入。同步 `origin/dev` 至 `bf2961901e99f545950107a31eb0cac729142e9d` 已含 [PROFILE-DEV-8 #322](../../modules/customer_identity_application/ux5-registration-queue-view.md)。仍走 [Customer360Screen、RegistrationLookup](../../../apps/admin/src/screens/onboarding.tsx)，本卡沒有接線清單或變更產品、契約、migration、CI 工作流及外部專案。

| 步驟 | 正式行為與驗證方式 |
|---|---|
| 建立來源 | [ProfileWorld](run.py) 以測試模式啟動記憶體組合，沿用 [M01 收件服務](../../modules/customer_identity_application/test_ux5_registration_queue.py) 和合成身分與資產。甲乙各收未提交第 1 版，甲再收已提交第 2 版。只提供合成問卷及附件摘要，未讀取外部網站或驗證 PDF 內容。 |
| 查閱及重讀 | [profile.mjs](profile.mjs) 使用 cms-operator 開啟甲的 360，輸入收件 ID 按「開啟收件」，按「查來源證據」。核對客戶、收件、事件 ID、來源版次 2、問卷 Q-2 和附件第 3 版的可讀狀態、類型及兩份 SHA-256。GET 走 authorizedFetch、FetchM01Api 和正式 M01 router。 |
| 返回及切換 | 同頁切至乙的 360，瀏覽器返回甲，兩次都須清掉甲的收件與輸入值。重開甲的收件後切至 finance-operator，360 仍可讀，須再次清空。重新輸入同一 ID 後，核對原始 403、畫面參考代碼及隱藏欄位，僅允許查詢框保有剛輸入的 ID。 |
| 只讀核對 | [profile_observations](receipt.py) 核對每寬 8 筆 GET 的時間、身分、路徑、狀態、ETag、本文和 ASGI 摘要。每寬只允許追加 4 筆 m01.get_customer_360 和 3 筆 m01.get_legendflow_registration 成功稽核，拒讀無追加。其餘 M01 快照全等，2 客戶、3 收件版本、3 命令、4 outbox，平台命令和 outbox 各 0。頁面寫入與跨站請求須為 0。 |
| 證據及界線 | 同輪完整產品與工具 SHA 必須相同。保留 profile.json、profile-world.json、receipt.json 及 1280、1440、1600 各寬的 latest、other、return、denied 共 12 張圖。校驗比對原件與摘要，實圖內容由獨立審查核對。空白格式樣本、略步、混輪、缺圖、錯版和拒讀殘留均無通過信用。 |

僅限獲授權的隔離環境，從同版乾淨 checkout 使用全新目錄及 run ID。另存第一個命令輸出的收據摘要供獨立重驗。Windows 可見 Edge 使用 `--channel msedge`，另開一輪。

```bash
U=tests/e2e/ux5_uat
TOOL=$(git rev-parse HEAD)
args=(artifacts/ux5-profile --case S00.2 --channel chrome --product-sha "$TOOL" --tool-sha "$TOOL" --run-id profile-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

#### 本輪離線證據

使用頁首離線環境，Python 3.12.3、Node 22.23.5。`U=tests/e2e/ux5_uat`，`T=tests/modules/customer_identity_application`。表中通過的測試命令皆退出 0、失敗 0、略過 0，重跑不累加。

| 驗收項與版本 | 指令、重現及結果 |
|---|---|
| 正式 App 與拒讀 | 初版 `69a75ac3b67ab2ce98af61398f82ec9867e053c0` 加入離線案例首跑 `python3 -m pytest -q -rs --tb=short "$U/test_profile.py" -x`，1 敗退出 1。平台 middleware 覆寫標頭，M01 另產生問題及稽核 ID。改由 [ProfileWorld.observe](run.py) 對每次請求擷取稽核差額，畫面參考代碼對應問題本文。修正後 `acf76115d5d4af6daf9bd34b81142ef7ffcc1964` 同檔 44 過。jsdom 掛載正式 App，以管線把 GET 送入 TestClient，未替換成功回應。 |
| 既有收證流程 | 同版 `python3 -m pytest -q -rs --tb=short "$U"/{test_runner,test_receipt,test_ci_integration,test_aml}.py` 143 過。全選派送核對獨立 fixture，無瀏覽器的全選收據保持 BLOCKED。舊格式回放排除 S00.2，該列 NOT_RUN。 |
| M01 相容性 | 同步後 `190ecfb59bb288de472ae08fedac65623328a1e7` 的 M01，`python3 -m pytest -q -rs --tb=short "$T"` 130 過，`node --test --test-reporter=tap "$T"/*.test.mjs` 57 過。 |
| 未實跑 | `d5ebc3ff513ea581fabeb7145dd57999c2043509` 將 PATH 隔離至只有 git，以 Python 絕對路徑執行上方兩個 CLI，run ID `profile-offline-no-node`，各退出 2。1 BLOCKED、354 NOT_RUN、執行 0、略過 0。收據 SHA256 `197befea2a0155fa2aafd5517d47b621c51ab37c4af08a230aa9b5efe4d51510`。16 個 mjs 各跑 `node --check` 及 `git diff --check origin/dev` 通過。 |
| 整套回歸 | 同版 `PYTHONPATH=.:apps/api/src:tests/e2e/ux5_uat LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat --junitxml=/tmp/ux5-dev17-d5ebc3ff.xml` 1026 過，內含 [S00.2](test_profile.py) 53 過，0 敗、0 錯誤、0 略過。Starlette TestClient 提示 httpx 相依將棄用。回歸後僅修改本頁，最終 SHA 以本卡 handoff 及 PR head 為準。 |

本機真瀏覽器執行 0、三寬實圖 0、Windows Edge 0、PG 及外部整合 0。VM 禁止啟動服務與瀏覽器。既有 CI 僅涵蓋本案離線測試。Antigravity 獨審和必要 CI 待同版候選，merge SHA 另記。完整 89 子流程、199 例外、60 畫面、7 條 E2E、鍵盤和共用狀態，以及授權桌面實測仍由母卡驗收。

### UX5-UAT-DEV-18｜S18.3 制度版本查閱

接回 [UX5-UAT W01、W03](../../../project/ux-v5-workpackets/UX5-UAT.md) 與 [S18.3 原稿](../../../docs/ux-v5/text/S18_3.txt) 的待核定查閱。起點 `89d46c40dea600acb0bdb24fa63a42416a16aff4`，同步 #329 至 `712b7d251ca6dbff7ea5884c060b5f4c53dd0946`。兩版均未登錄 S18.3。本卡只選此畫面，UC-18-C 全流程、其他文件與版次、生效後更正和外部驗收仍由母卡追蹤。未變更產品、契約、migration、工作流或公司設定。

| 驗收項 | 入口、原件與判定 |
|---|---|
| 正式查閱 | [compliance.mjs](compliance.mjs) 由 `/admin/?as=compliance-reviewer#/compliance` 進入 [ComplianceScreen](../../../apps/admin/src/screens/compliance.tsx)，切換「制度版本」，展開 [Policies.DocumentLine](../../../apps/admin/src/features/compliance/Policies.tsx) 的模型組合訊號訂閱／服務契約。核對待覆核 v1、尚無核准版本、未生效、提案人與時間、版次摘要、修訂內容、適用判斷、系統影響、文件與訓練證據、送件判斷與回執。兩項服務公司核定皆 TBD，對客顯示和啟用均關閉。 |
| 隔離合成資料 | [ComplianceWorld](run.py) 以 test、memory、synthetic 建立獨立 App。沿用 [適用性測試](../../modules/compliance/test_ux5_policy_applicability.py) 的提案契約和合成資產，修訂內容帶 run ID。只建立一筆提案，無覆核、簽署、核准或發布。 |
| 角色及副作用 | 每寬依序查 materials、policies，切 sales 後重查兩項。前兩筆 200，後兩筆 403，兩次拒讀均檢查隱藏內容與表單值。查閱只允許這四筆業務 GET，另讀靜態資源、就緒狀態、身分及平台計數。前後命令、聚合、outbox、提案稽核各 1，資產 5（預載 2、提案 3），轉送與重試 0。M14 成功查閱與拒讀均不追加稽核，四筆各允許 0。快照逐項全等。 |
| 同輪校驗 | [compliance_observations](receipt.py) 對照瀏覽器本文、ASGI 摘要、提案回應、ETag、身分、路徑、關聯 ID、時序，重算證據與版次 SHA-256。[test_compliance.py](test_compliance.py) 以無監聽 TestClient 實跑 API，在 jsdom 用四筆原件重播正式 App，另驗竄改、混輪、錯版、漏圖、缺樣本、角色殘留、額外讀寫及略過。離線樣本不能換取瀏覽器信用。 |
| 三寬待證 | 授權環境保留 `compliance.json`、`compliance-world.json`、`receipt.json` 與 1280、1440、1600 × 900 各寬的 scope、revision、evidence、denied 共 12 張 PNG。驗證尺寸與摘要後由 Antigravity 獨立核對內容。同候選 CI、合併與母卡驗收另記。 |

僅在獲授權環境執行下列命令。使用全新目錄、唯一 run ID 和同版產品與工具，從第一個命令另存收據摘要供重驗。

```bash
U=tests/e2e/ux5_uat
TOOL=$(git rev-parse HEAD)
args=(artifacts/ux5-compliance --case S18.3 --channel chrome --product-sha "$TOOL" --tool-sha "$TOOL" --run-id policy-01)
python3 "$U/run.py" "${args[@]}"
python3 "$U/receipt.py" "${args[@]}" --receipt-sha256 "$RECEIPT_SHA256"
```

#### 離線驗證紀錄

Python 3.12.3、Node 22.23.5，`U=tests/e2e/ux5_uat`，`PYTHONPATH=apps/api/src:.:$U`。使用 Python 虛擬環境，未啟服務或瀏覽器。

| 版本與命令 | 實際結果 |
|---|---|
| `ce74870f9cc186df37641dfa81bf7c5ae44cc9ac`，下列三檔初驗 | 73 過、2 敗、0 略過。平台另有兩份預載資產，修正總數為五份。合併重播時 S00.2 與 S18.3 皆無瀏覽器樣本，修正失敗分支的 NOT_RUN 為 2。 |
| `702aac3cc465131ca310b00024a7f66f6372bb50`，`python -m pytest -q "$U"/{test_compliance,test_runner,test_receipt}.py -rs --tb=short` | 退出 0，108 過（含新增檔 34 項）、0 敗、0 略過。`node --check "$U/compliance.mjs"` 退出 0。 |
| 同版 `python -m pytest -q "$U/test_ci_integration.py" -rs --tb=short` | 退出 1，38 過、1 敗、0 略過。`test_one_candidate_job_without_path_routing` 第 41 行明列 CLI 專用畫面，差集多出 S18.3。需同步此測試的預期清單，已請 Supervisor 擴充本卡七檔範圍。 |

#### S18.3 CLI 清單修正與候選回歸

保留原 anchor `946258343ffbb01b276755983a3d83f0a635be99`，合併基準 `61b863bc9db24d84da4e044c35e699dfe911f7fd` 後，在 `d5cfa749d0af31fbb26027e4012adf954b66894c` 執行下方單案，1 敗、退出 1。差集唯一多出的畫面為 [receipt.PROBES](receipt.py) 已登錄的 S18.3。擴權後僅在 [test_one_candidate_job_without_path_routing](test_ci_integration.py) 的預期集合與註解加入該畫面，保留候選綁定、失敗傳遞和拒絕略過的檢查。

程式候選 `29e9aeebf052a76b7dd0e24e2234bc0c049b2834`，其後僅補本文。最終候選由 `codex2/ux5-uat-dev-18` 的 PR head 與本卡 handoff 同一 SHA 識別。Python 3.12.3、pytest 9.2.0、Node 22.23.5，在倉庫根目錄用 Bash 執行。

```bash
U=tests/e2e/ux5_uat
export PYTHONPATH=.:apps/api/src:$U LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q -rs --tb=short -p no:cacheprovider "$U/test_ci_integration.py::test_one_candidate_job_without_path_routing"
node --check "$U/compliance.mjs"
git diff --check origin/dev...HEAD
git diff --check
out=$(mktemp -d)
echo "$out"
python3 -m pytest -q -rs --tb=short -p no:cacheprovider "$U"/{test_compliance,test_runner,test_receipt,test_ci_integration}.py --junitxml="$out/s183.xml"
python3 -c 'import collections, sys, xml.etree.ElementTree as ET
s = ET.parse(sys.argv[1]).find("testsuite")
print(s.attrib, collections.Counter(t.get("classname").split(".")[-1] for t in s.findall("testcase")))
assert s.get("tests") == "147" and all(s.get(k) == "0" for k in ("errors", "failures", "skipped"))' "$out/s183.xml"
```

修正版各命令退出 0。單案 1 過，已包含於四檔合跑的 147 過（制度 34、runner 26、收據 48、CI 接線 39），JUnit 0 敗、0 錯誤、0 略過。Starlette TestClient 有一則 httpx 棄用提示。包含正式 App 離線角色切換、錯版與缺圖等拒絕案例。未啟服務或瀏覽器，維持 PARTIAL／NOT_RUN。三寬授權實測、Antigravity 同候選獨審、必要 CI、合併及 UX5-UAT W01／W03 全部驗收仍待證。

#### PR #332｜Antigravity 退修 F1、F2

基準 `61b863bc9db24d84da4e044c35e699dfe911f7fd`，退修候選 `c475bc084975ea1f8b9a571f2320ccd4892fc8bb`。在 [test_viewport_observe_and_route](test_compliance.py) 用 TestClient 合成回應重播四筆查閱。替身提供頁面、請求、畫面樣本及副作用計數，實際執行 [viewport、observe、context.route 回呼](compliance.mjs)。首次未提交時收據拒絕 modified compliance.mjs，兩個 setup error 不列為重現。提交測試與匯出 viewport 後，原邏輯未改。

| 觸發情境 | 重現與修正 |
|---|---|
| F1 首筆 materials GET | `9cf6efd1b958cb4846585ed64720a013fad6f1e4` 兩案皆敗，退出 1。無圖示請求時停在 compliance-reviewer-materials，check.http 為 undefined。`6ad21c8ffa439201c72525583ffc7ab6258a939f` 在每寬初始化獨立陣列後，逐筆對照兩筆 200、兩筆 403 與畫面步驟通過。 |
| F2 同源 GET /favicon.ico | 上述 F1 修正版一過一敗，退出 1。圖示遭 abort，探測在 effects 失敗。`197dcf3e49efd2c3d9719074817420289c286be0` 允許無查詢參數的同源圖示，不計入四筆業務讀取。另驗拒絕帶參數圖示、POST、跨源、額外 API、帶參數政策查詢及內部 world 讀取。 |

沿用上節版本、U 與環境變數。前兩版跑下列第一行（各取消選取 40 案），修正版跑後三行。

```bash
python3 -m pytest -q -rs --tb=short -p no:cacheprovider "$U/test_compliance.py" -k 'viewport and (None or GET-/favicon.ico-True)'
node --check "$U/compliance.mjs"
git diff --check origin/dev...HEAD
python3 -m pytest -q -rs --tb=short -p no:cacheprovider "$U"/{test_compliance,test_runner,test_receipt,test_ci_integration}.py --junitxml=/tmp/ux5dev18.xml
```

修正版三項檢查均退出 0。JUnit 共 155 過（制度 42、runner 26、收據 48、CI 接線 39），0 敗、0 錯誤、0 略過，Starlette TestClient 提示 httpx 棄用一次。其後僅補本文，完整交審 SHA 由本卡 handoff 與 PR #332 head 對照。本輪未改契約、migration 或公司設定。VM 無開埠或瀏覽器實跑，替身不證明瀏覽器會送出圖示請求或畫面正確。上表三寬截圖、同版獨審、必要 CI、合併與母卡驗收待證，維持 PARTIAL／NOT_RUN。

### UX5-UAT-DEV-21｜CI 以 PostgreSQL 16 實跑各模組儲存案例並拒絕略過

接回原卡 [UX5-UAT](../../../project/ux-v5-workpackets/UX5-UAT.md)（保留原交付與外部驗收；本交付**不代表** `UX5-UAT` 整體驗收）。開工基線 `origin/dev` 為 `441ac1e89c5c6bd491bb5473fcada1aebfda6647`。已核實該版 [ci.yml](../../../.github/workflows/ci.yml) 的 `database-runtime-and-isolation`（原第 305–330 行）僅執行 `python database/tools/verify_database.py --dsn-env LONGHAO_TEST_DATABASE_URL`，尚未執行任何模組儲存測試案例。

本卡先由 Antigravity2 在 `0b11ade724cf03ce15a87990a4bef5173c0aef13` 完成主體，因無法推送而由 Claude2 接手。候選以合併提交 `4327b8ff` 接回原提交（祖先關係保留），並同步至 `origin/dev` `66d522ca89edc8b5c0649b8a9c4c34b106a91537`。同步後該工作在 dev 上仍只跑 `verify_database.py`。其後 #473 與 #470 合併，再以 `9afef61b` 同步至 `origin/dev` `ce2f4448`，並補入兩檔；`ce2f4448` 的 `.github` 與 `66d522ca` 相同。#471 與 #476 合併後，第三次同步至 `origin/dev` `0e4a77bb`，再補入兩檔。候選 `8e43a39f` 獨審期間 #472、#477、#478 合併，獨審因 #472 的新檔漏收退修；`de6fdcee` 第四次同步至 `origin/dev` `d1566094`，補入該檔。等待 `5d488a08` 的 CI 時 #479 合併，`1bf1e7a4` 第五次同步至 `origin/dev` `9c91d3b2`，再補入一檔。接手時原工作樹已不存在，無法核對其中是否有未提交內容；可確認的既有成果只有 `0b11ade7`。

#### PR #358 重疊邊界

- 開工核實 `UX5-UAT-PREP` 狀態為 `blocked`（分支 `codex2/ux5-uat-prep`，SHA `421aa65540c4be08ed55833350c298583f86804d`，最後更新 `2026-12-21T03:09:09Z`），並未恢復寫入 `.github/workflows/ci.yml`。
- PR #358 於 `.github/workflows/ci.yml` 第 305 行 `database-runtime-and-isolation:` 之前插入 `ux5-browser-evidence`（107 行，`@@ -304,0 +305,107 @@`）。
- 本次僅修改 `database-runtime-and-isolation` 工作（`@@ -306 +306,2 @@`、`@@ -328 +329 @@`、`@@ -329,0 +331 @@`、`@@ -330,0 +333,238 @@`），未觸碰 `contracts-and-documentation`、`ux5-uat` 或任何瀏覽器工作。
- 以 `git merge-tree` 試合併 `421aa655`：`ci.yml` 可自動合併；本 README 因兩邊都在檔尾新增段落而衝突，`UX5-UAT-PREP` 日後同步時兩段都保留即可。

#### 一次性 PostgreSQL 測試檔盤點（共 56 檔納入 PG 16、3 檔依設計限環境、5 檔非實連）

1. **接受 `LONGHAO_TEST_DATABASE_URL`（2 檔，未設定時回退自建私有叢集）**
   - `tests/modules/ownership_pool/test_ux5_postgres_composition.py`
   - `tests/modules/pantheon_intake/test_ux5_postgres_repository.py`（同步後新增）
2. **自行尋找 `/usr/lib/postgresql/*/bin/initdb`（或 `tests/modules/audit/verify_population_schema.py::binaries()`）或透過模組內匯入共用一次性 PG 叢集 fixture（54 檔；全部 56 檔依 19 個模組目錄分開執行 pytest）**
   - `agora_review`（3）：`test_ux5_agora_review_host.py`（DEV-22 補登）、`test_ux5_postgres_recovery.py`、`test_ux5_review_postgres_store.py`（第二次同步後新增）
   - `aml_cft`（3）：`test_ux5_aml_migration.py`、`test_ux5_persistence_recovery.py`、`test_ux5_summary_composition.py`
   - `audit`（5）：`test_ux5_audit_migration.py`、`test_ux5_finding_extension.py`、`test_ux5_finding_extension_http.py`（同步後新增）、`test_ux5_persistence_recovery.py`、`test_ux5_population_schema.py`
   - `catalog`（5）：`test_ux5_postgres_host.py`、`test_ux5_postgres_recovery.py`、`test_ux5_resume_command.py`、`test_ux5_resume_http.py`（第三次同步後新增）、`test_ux5_resume_readiness.py`
   - `compliance`（6）：`test_ux5_compliance_migration.py`、`test_ux5_postgres_recovery.py`、`test_ux5_subflow_behavior.py`（DEV-22 補登）、`test_ux5_usage_review.py`、`test_ux5_usage_review_http.py`（第四次同步後新增）、`test_ux5_usage_review_postgres.py`
   - `customer_identity_application`（2）：`test_ux5_persistent_composition.py`、`test_ux5_postgres_repository.py`
   - `decision`（4）：`test_ux5_host_registration.py`、`test_ux5_persistent_composition.py`、`test_ux5_postgres_composition.py`、`test_ux5_postgres_recovery.py`
   - `legendflow_delivery`（4）：`test_ux5_host_composition.py`、`test_ux5_persistent_composition.py`、`test_ux5_postgres_recovery.py`、`test_ux5_postgres_repository.py`
   - `matching`（4）：`test_ux5_contract_impact.py`、`test_ux5_contract_impact_http.py`、`test_ux5_matching_migration.py`、`test_ux5_postgres_recovery.py`
   - `member_portfolio`（1）：`test_ux5_member_postgres_store.py`（同步後新增）
   - `ownership_pool`（1，另 1 檔見上）：`test_ux5_postgres_recovery.py`
   - `pantheon_intake`（1，另 1 檔見上）：`test_ux5_postgres_recovery.py`
   - `payables`（4）：`test_payables_migration.py`、`test_persistent_composition.py`、`test_postgres_proposal.py`、`test_postgres_recovery.py`
   - `people`（2）：`test_ux5_postgres_composition.py`、`test_ux5_postgres_recovery.py`
   - `pricing`（2）：`test_ux5_plan_persistence.py`（第三次同步後新增）、`test_ux5_quote_persistence.py`
   - `publication`（4）：`test_ux5_postgres_composition.py`、`test_ux5_postgres_recovery.py`、`test_ux5_publication_host.py`（第五次同步後新增）、`test_ux5_publication_postgres_store.py`（第二次同步後新增）
   - `recovery`（1，另 3 檔限定環境見下）：`test_ux5_ops_subflow_behavior.py`（UX5-OPS-DEV-25 補登）
   - `report_signature`（1）：`test_ux5_postgres_recovery.py`
   - `service_cases`（1）：`test_ux5_persistence_recovery.py`
3. **依設計限定環境而未納入 PG 16 目標清單（3 檔，不得宣稱 PG 16 零略過）**
   - `tests/modules/recovery/test_ux5_governance_persistence.py`：`cluster` fixture（第 211 行）斷言 `GITHUB_JOB == "contracts-and-documentation"`，涵蓋 6 個多連線測試函式（`test_postgres_restart_and_authority`、`test_tenant_isolation_and_database_role`、`test_force_rls_and_tenant_policy_required`、`test_competing_connections`、`test_failure_at_each_write_and_commit`、`test_unregistered_events_rollback`）。
   - `tests/modules/recovery/test_ux5_governance_migration.py`：`test_hosted_permissions_immutability_and_repeat_install` 匯入上述 `cluster` fixture。
   - `tests/modules/recovery/test_ux5_governance_restore_drill.py`：`hosted` fixture 呼叫 [recovery_governance_drill.py](../../../scripts/recovery_governance_drill.py) 的 `hosted()`（第 43–46 行），斷言 `GITHUB_JOB == "contracts-and-documentation"`，涵蓋 2 個 hosted 還原演練函式（`test_hosted_cli_backup_restore_rebuild_and_replay`、`test_hosted_rejected_images_leave_source_intact`）。
   - 本工作流未偽造 `GITHUB_JOB`；上述 3 檔續由 `contracts-and-documentation` 執行。
4. **提及 Postgres／psycopg 但不啟用資料庫（5 檔）**
   - `tests/modules/aml_cft/test_ux5_filing_schema.py`（`pglast` 語法檢查）
   - `tests/modules/audit/test_ux5_persistence_receipt.py`（離線收據格式測試）
   - `tests/modules/matching/test_ux5_persistent_composition.py`（組合／序列化離線檢查）
   - `tests/modules/pricing/test_ux5_pricing_composition.py`（列入 `NON_PG_IMPORTERS`：僅匯入 `SyntheticChain` 並 mock `psycopg.connect`，未啟動或連線 PostgreSQL）
   - `tests/modules/service_cases/test_m13_uat.py`（記憶體 UAT 測試）

#### PostgreSQL 16 hosted 實跑結果

[run 51411259162](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51411259162) 的 `database-runtime-and-isolation`（job 158855737439，版本 `5d488a086ec6aa3ffb76ffd48d51c8c704304060`）成功。服務庫與 initdb 叢集都回報 `server_version_num=160016`（PostgreSQL 16.16）。共 52 檔、實跑 1409 筆，0 略過、0 失敗、0 錯誤。JUnit 與 `version.txt` 存於 artifact `pg16-module-storage-51411259162-1`（保留 14 天）。

此輪早於第五次同步，不含 `publication/test_ux5_publication_host.py`。該檔的 PG 16 實跑數以最終候選的同版 CI 為準，記於交接摘要。

實跑數是各檔的全部案例，其中包含同檔內不連資料庫的案例，不等於資料庫連線案例數。例如 `test_ux5_resume_http.py` 使用記憶體 repository，因匯入 `test_ux5_resume_command.py` 而被盤點到；仍列入目標清單，日後該檔若加入 PG 案例也會受零略過約束。

| 模組 | 各檔實跑數（略過、失敗、錯誤皆為 0） |
| --- | --- |
| `agora_review` | `test_ux5_postgres_recovery.py` 58、`test_ux5_review_postgres_store.py` 10 |
| `aml_cft` | `test_ux5_aml_migration.py` 5、`test_ux5_persistence_recovery.py` 10、`test_ux5_summary_composition.py` 7 |
| `audit` | `test_ux5_audit_migration.py` 15、`test_ux5_finding_extension.py` 43、`test_ux5_finding_extension_http.py` 15、`test_ux5_persistence_recovery.py` 2、`test_ux5_population_schema.py` 4 |
| `catalog` | `test_ux5_postgres_host.py` 10、`test_ux5_postgres_recovery.py` 27、`test_ux5_resume_command.py` 74、`test_ux5_resume_http.py` 97、`test_ux5_resume_readiness.py` 44 |
| `compliance` | `test_ux5_compliance_migration.py` 3、`test_ux5_postgres_recovery.py` 9、`test_ux5_usage_review.py` 23、`test_ux5_usage_review_http.py` 25、`test_ux5_usage_review_postgres.py` 6 |
| `customer_identity_application` | `test_ux5_persistent_composition.py` 11、`test_ux5_postgres_repository.py` 11 |
| `decision` | `test_ux5_host_registration.py` 23、`test_ux5_persistent_composition.py` 6、`test_ux5_postgres_composition.py` 20、`test_ux5_postgres_recovery.py` 18 |
| `legendflow_delivery` | `test_ux5_host_composition.py` 68、`test_ux5_persistent_composition.py` 72、`test_ux5_postgres_recovery.py` 4、`test_ux5_postgres_repository.py` 30 |
| `matching` | `test_ux5_contract_impact.py` 59、`test_ux5_contract_impact_http.py` 117、`test_ux5_matching_migration.py` 6、`test_ux5_postgres_recovery.py` 8 |
| `member_portfolio` | `test_ux5_member_postgres_store.py` 26 |
| `ownership_pool` | `test_ux5_postgres_composition.py` 26、`test_ux5_postgres_recovery.py` 16 |
| `pantheon_intake` | `test_ux5_postgres_recovery.py` 61、`test_ux5_postgres_repository.py` 15 |
| `payables` | `test_payables_migration.py` 4、`test_persistent_composition.py` 19、`test_postgres_proposal.py` 43、`test_postgres_recovery.py` 3 |
| `people` | `test_ux5_postgres_composition.py` 7、`test_ux5_postgres_recovery.py` 39 |
| `pricing` | `test_ux5_plan_persistence.py` 61、`test_ux5_quote_persistence.py` 34 |
| `publication` | `test_ux5_postgres_composition.py` 24、`test_ux5_postgres_recovery.py` 23、`test_ux5_publication_postgres_store.py` 2 |
| `report_signature` | `test_ux5_postgres_recovery.py` 56 |
| `service_cases` | `test_ux5_persistence_recovery.py` 10 |

#### §0.7 驗證證據表

本機環境：Linux VM 沒有 `/usr/lib/postgresql`，使用 repo `.venv`（Python 3.12、pytest 9.2.0），並設 `PATH=$VENV/bin:$PATH`、`PYTHONPATH=.:apps/api/src:tests/e2e/ux5_uat:$VENV/lib/python3.12/site-packages`、`LONGHAO_DECISION_SQLITE_PATH=:memory:`。少了 `PATH` 這一項，4 個會呼叫 `python3` 子程序的既有案例會因系統 Python 沒有 pytest 而失敗。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 開工核實 PG 16 工作未跑模組儲存案例 | `ci.yml` 的 `database-runtime-and-isolation` | `441ac1e8` 與 `66d522ca` 都只跑 `verify_database.py` | `git diff 441ac1e8 66d522ca -- .github` 無差異 | 無 |
| 基準版失敗、修正版通過 | `test_ci_integration.py` 新增的 7 項案例 | `66d522ca` 只換入新測試：6 failed、1 passed（通過的一項只測盤點函式）→ 候選 7 passed | `python3 -m pytest -q -rs -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k "database_job_pins_pg16 or unregistered_postgres_storage or pg16_module_storage_step"`；基準 rc=1，`addc1653` rc=0 | 無 |
| 新增儲存測試檔漏收會被指出 | `discover_module_postgres_test_files` 與 `TARGETS` 比對 | `4327b8ff` 同步後未補清單：失敗並列出 3 個新檔 → `addc1653` 補入後通過。`9afef61b` 與 `0e4a77bb` 兩次同步後同樣失敗，各列出 2 個新檔 → 補入後通過。`de6fdcee`（同步 `d1566094`，即獨審退修 F1）失敗並只列出 `test_ux5_usage_review_http.py` → 補入後通過。`1bf1e7a4`（同步 `9c91d3b2`）失敗並只列出 `test_ux5_publication_host.py` → 補入後通過 | 同上案例 | 盤點依檔案內容與模組內匯入判斷；完全不含已知關鍵字的新寫法仍需人工留意 |
| 略過、失敗、空檔或缺檔使工作失敗 | `pg16-module-storage` 逐檔判讀 JUnit | 以替身測試檔執行實際步驟腳本：skip、fail、empty、missing 皆非 0，pass 為 0 | `test_pg16_module_storage_step_enforces_junit_counts_and_zero_skips` 5 項通過 | 替身只證明門檻；實跑見上表 |
| runner 取不到 PostgreSQL 16 | `ci.yml` 的 `runs-on` 與對應斷言 | `addc1653` 在 `ubuntu-latest`（26.04）失敗：`Unable to locate package postgresql-16` → `483f765b` 固定 `ubuntu-24.04` 後成功 | 失敗 run 51352537546（job 158651605814）；成功 run 51357563828、51365134201 | 此工作不再跟隨 `ubuntu-latest`，日後 24.04 停止供應時需另選來源 |
| 既有離線測試全部通過 | `tests/e2e/ux5_uat/` | `483f765b` 與 `5d488a08` 本機、`de0d87dc` 的 `ux5-uat` 工作都是 1171 passed；第三次至第五次補登後 `test_ci_integration.py` 都是 46 passed，0 略過 | `python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/e2e/ux5_uat`，rc=0；三次補登只跑該檔，rc=0 | 最終候選的全套結果記於交接摘要 |
| 靜態與逐筆提交檢查 | `scripts/validate_{docs,contracts,sql}.py`、`scripts/check_public_repository.py`、`git show --check` | 全部 rc=0 | 本機執行 | 不代表 runtime 通過 |
| 保留 PG 18 模組測試、`verify_database.py` 與必要檢查名稱 | `contracts-and-documentation` 未修改；三個工作名稱不變 | 回歸斷言通過 | 同版 CI 由本 PR 最終 head 執行 | 最終 head 的 CI 結果以交接 SHA 為準 |

#### 與進行中 PR 的互動

#470、#471、#472、#473、#476、#479 已合併並補入。本卡合併前若再有儲存測試檔併入 dev，由本卡同步補入；本卡合併後則由新增檔案的 PR 同步 dev 並補登。`ux5-uat` 以分支自身的 head 執行，未同步的分支不會在自己的 CI 看到漏收，合併後才會在 dev 的後續 PR 失敗。

#### 合併後通知清單

合併後請通知下列模組儲存交付以本版 PostgreSQL 16 CI 結果補驗：`DECISION`、`DELIVERY`、`RESEARCH`、`MEMBER`、`PRICING`。本交付僅補齊 CI PostgreSQL 16 驗證門檻，不代表 `UX5-UAT` 整體或外部驗收完成。

### UX5-UAT-DEV-22｜補登 #484、#485 新增的 PostgreSQL 16 儲存測試檔

接回原卡 [UX5-UAT](../../../project/ux-v5-workpackets/UX5-UAT.md) 的 `ux5-uat` 離線檢查（保留原交付與外部驗收；本交付**不代表** `UX5-UAT` 整體驗收）。首次交付，無前輪退修。基準為 `origin/dev` `756f85fe8504bfbd969621a65d7b43502b3f8430`，清單修正版為 `bb0c5004b67cb9d2c4ccef561ad64840b1f1c4d3`，其後只補本節。最終候選 SHA 與同版 CI 見 [PR #494](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/494) head 與交接摘要。

#484、#485 各新增一個儲存測試檔，合併時未登錄於 `pg16-module-storage` 的 `TARGETS`，使 dev 的盤點案例失敗。本卡只補登這兩檔，`TARGETS` 由 53 檔增為 55 檔，上方盤點已同步更新。

| 驗收項 | 基準 `756f85fe` → 修正版 `bb0c5004` | 證據 | 限制 |
| --- | --- | --- | --- |
| 盤點案例修正前失敗、修正後通過 | 失敗，`unregistered` 恰為下列兩檔、`stale` 為空 → 通過，兩者皆空 | 下方單案命令 | 無 |
| 兩檔在 PostgreSQL 16 實跑且零略過 | 未登錄 → `agora_review/test_ux5_agora_review_host.py` 35 筆、`compliance/test_ux5_subflow_behavior.py` 17 筆，0 略過、0 失敗、0 錯誤 | [run 51461233450](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51461233450) 的 `database-runtime-and-isolation`（job 159026825805），artifact `pg16-module-storage-51461233450-1`（保留 14 天） | 筆數為各檔全部案例，不等於資料庫連線案例數 |
| 全部目標檔 | 53 檔 → 55 檔、1470 筆，0 略過、0 失敗、0 錯誤；服務庫與 initdb 叢集都是 `server_version_num=160016` | 同上 | 無 |
| `tests/e2e/ux5_uat` 全套 | 盤點案例失敗 → 1171 passed，0 略過 | 同一 run 的 `ux5-uat`（job 159026825482） | 合成與離線案例，不是瀏覽器驗收 |
| 既有保護未放寬 | `TARGETS` 移除 0 檔、新增 2 檔；`test_ci_integration.py` 與三個必要檢查名稱無差異 | `git diff 756f85fe bb0c5004` 只含 `ci.yml` 與本檔 | 無 |

在 repo 根目錄重現，環境需求同本文件開頭：

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py -k database_job_pins
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/e2e/ux5_uat
```

合併後，`UX5-SERVICE-DEV-20` 由 Claude2 在原分支 `claude2/ux5-service-dev-20` 合併 `origin/dev`，再以新 SHA 重驗。

## UX5-UAT-PREP 同輪退款與獎金追調

僅於允許啟動工作台的環境執行。用新目錄，同一乾淨 checkout、同一產品與工具 SHA。Windows PowerShell 使用 `python`、`--channel msedge` 和有桌面的 Windows 工作階段。保留 1280、1440、1600 × 900 的畫面、鍵盤步驟、去除授權資訊的 HTTP 與原件摘要。瀏覽器缺件或非 Windows 的 Edge 一律失敗。

```bash
set -euo pipefail
sha=$(git rev-parse HEAD)
out=$(mktemp -d)/chain
args=("$out" --product-sha "$sha" --tool-sha "$sha" --run-id "refund-$(date +%s)"
      --channel chrome --case S16.2 --case S21.2 --case UX5-UC-16-C-N01 --case UX5-UC-16-C-E01)
python3 tests/e2e/ux5_uat/run.py "${args[@]}"
pin=$(sha256sum "$out/receipt.json" | cut -d' ' -f1)
python3 tests/e2e/ux5_uat/receipt.py "${args[@]}" --receipt-sha256 "$pin"
```

上述兩個 UC 業務 ID 任選一個會帶入兩個畫面，僅回填所選 ID 的局部探測。兩畫面單獨執行仍維持唯讀。先封存兩份 world，再用同一個合成 app 的 TestClient 收確認回調、重播、核帳、讀權益與追調。另製一張 1 TWD 錯額草案測退回。這些 API 步驟沒有操作 S16.3 畫面。收據保留 355 列，`partial_*` 的 PASS 僅指探測斷言，`--require-full` 仍應退出 2。

原有 `ux5-browser-evidence` 矩陣仍額外指定 E2E-05，接回需求見上方 DEV-29。原矩陣按候選原始 SHA 執行 Chrome 與 Edge 同輪退款。另一個 Chrome job 補 S00.2、S07.1、S15.1、S15.2、S17.3、S18.3 的獨立診斷。各隔離世界的證據只供該畫面使用。下載 `ux5-<suite>-<channel>-<run>-<attempt>` 核對 commands.log、receipt.json、兩組 JSON trace、PNG 與 settlement.json。另保留既有 ux5-uat 正負例與離線回歸。詳見[實作與證據邊界](../../../project/ux-v5-evidence/UX5-UAT-PREP/README.md)。

## CI-MODULE-TESTS-PARALLEL-20261225 模組測試平行與舊檢查取消

[run_module_tests.py](../../../scripts/run_module_tests.py) 列出 `tests/modules/` 的全部目錄，每個目錄各用一個 pytest 程序，同時數等於核心數，耗時長的先跑。`qa` 在同一步驟一起跑。`pg16-module-storage` 用同一個 `run_groups` 平行跑 19 組，`TARGETS`、逐檔 JUnit 核對與零略過規則不變。各組輸出先存檔，全部結束後逐組印出，最後列出每組筆數與全部失敗的組。

### 共用資源的結論

| 資源 | 查證 | 結論 |
| --- | --- | --- |
| `apps/admin/dist` | 模組測試只有 [test_ui_contract.py](../../modules/customer_identity_application/test_ui_contract.py) 會建置並讀取它。shell 的 Node 測試建到自己的 `mkdtemp` 目錄，aml_cft 的 `vite build` 設 `write: false`。`qa` 的稽核與合規兩案在 `dist/index.html` 存在時會多檢查 | `customer_identity_application` 等 `qa` 結束才開始，所以 `qa` 與先前一樣看不到 `dist`。其他模組建立 App 時可能剛好遇到建置，但工作開始時沒有 `dist`，這次建置只新增檔案，也沒有模組測試讀取 `/admin` |
| `longhao_*` 群組角色 | 在拋棄式 PostgreSQL 16.2 同時執行全部遷移。角色不存在時，兩個連線同時跑到 `0004` 會有一個因 `pg_authid_rolname_index` 重複而失敗。角色已存在時，兩個同時共 12 回合都成功 | 有衝突條件。只有 `ownership_pool` 與 `pantheon_intake` 使用服務容器，`after` 讓兩組輪流。其餘各組各自建立只開 Unix socket 的叢集 |

[test_run_module_tests.py](../../test_run_module_tests.py) 與 [test_ci_integration.py](test_ci_integration.py) 會在出現第二個 `dist` 使用者或第三個服務容器使用者時失敗，須先重新判斷先後順序。

### 失敗仍會擋下

[test_run_module_tests.py](../../test_run_module_tests.py) 以真的 pytest 程序驗證：斷言失敗、fixture 錯誤、匯入錯誤、程序被終止、退出 0 但沒有結果、沒有測試，六種都使步驟失敗並列出該組，其他組仍跑完。後加的目錄不必登記就會執行。`test_pg16_module_storage_step_enforces_junit_counts_and_zero_skips` 另加程序被終止與沒有結果兩案。

### 取消舊檢查

`concurrency` 對 PR 以編號分組並取消舊版。push main 與 workflow_dispatch 以 `run_id` 分組，每次各自一組，不會取消或排隊等候別次。[先快後完整](../../../docs/ops/ci-quick-full-split.md)切換後，PR 事件只有 `quick-checks`，所以新推送只會取消同一 PR 的舊快檢，不會取消核准後以 workflow_dispatch 執行的完整檢查。

### 修正前後的 GitHub 執行紀錄

基準 [51785752648](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51785752648) 實際 checkout 的 merge tree 是 `a5499b31`，與 dev `8bc15462` 相同。後三次都是同一個 dev 加上本卡的改動，依序執行、都是第一次嘗試就成功。工作時間從開始執行算起，不含排隊。

| 執行 | 候選 | 模組測試＋qa（秒） | contracts-and-documentation（分） | PG16 19 組（秒） | database-runtime-and-isolation（分） | 整次執行分鐘數 |
| --- | --- | --- | --- | --- | --- | --- |
| 51785752648（修正前） | `afe4604a` | 3984＋685 | 80.0 | 680 | 12.0 | 112.3 |
| [51813806895](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51813806895)（qa 仍單獨跑） | `b246f44e` | 1647＋733 | 42.1 | 359 | 6.5 | 63.8 |
| [51822038508](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51822038508) | `5299d5d0` | 1381 | 24.7 | 510 | 9.1 | 48.4 |
| [51828446318](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51828446318) | `027b2383` | 1283 | 23.3 | 546 | 9.7 | 49.2 |

- 執行機有 4 顆核心、約 16 GB 記憶體，同時跑 4 組。qa 併入後，同一步驟由 2380 秒降為 1381 與 1283 秒，所以保留。
- 逐組比對 job log 的 pytest 結尾：32 個模組加 qa 共 33 組，passed、xfailed 與 skipped 三次都和基準相同，skipped 為 0。PG16 的 56 行逐檔 JUnit 與總計（1502 例）三次都和基準逐字相同，19 組全部執行。
- 筆數以外只有 warning 數不同：基準的 recovery 與後兩次的 PG16 compliance 各多一則 pydantic `UnsupportedFieldAttributeWarning`。修正前就會不定時出現。
- 每次分到的執行機快慢不同，單次秒數不能直接換算成倍率。

### 沒達成或沒量測

- PG16 步驟只縮短 20% 到 47%，沒有接近 4 倍。各組同時跑時會互相拖慢，後兩次最長的 compliance 就要 337 與 358 秒。
- 沒有記錄記憶體峰值，只有開始前的 `free -m`。三次都沒有程序被終止。
- 基準那次沒有印核心數。
- push main 的分組只以運算式與 `test_only_a_newer_push_to_the_same_pull_request_cancels_a_run` 核對，沒有為此推送 main。

### 驗收對照

| 驗收項 | 修改位置 | 舊版 → 修正版 | 證據 | 限制 |
| --- | --- | --- | --- | --- |
| 兩個工作的總時間與執行分鐘數下降、連續三次成功 | `ci.yml` 兩個測試步驟、`run_module_tests.py` | 80.0＋12.0 分 → 33.0 至 48.6 分 | 上方三次執行，皆 pass | PG16 縮短較少 |
| 逐組筆數相同，沒有新增略過或重試 | `run_groups`、`counts` | 33 組與 19 組筆數全部相同 | 同上三次的 job log | warning 數不固定 |
| 失敗、當掉或沒有結果都會擋下並列名 | `main`、`pg16-module-storage` | 不適用（新增） | `test_a_bad_group_fails_the_run_and_is_named` 六種、`test_pg16_module_storage_step_enforces_junit_counts_and_zero_skips` 七種，hosted pass | 以小型合成測試驗證 |
| 新目錄自動納入 | `main` | shell 迴圈 → `iterdir` | `test_every_directory_runs_and_counts_are_reported`，hosted pass | `SECONDS` 只影響先後 |
| PG16 逐檔 JUnit 與零略過不變 | `pg16-module-storage` | 56 檔、1502 例、19 組 → 相同 | 同上三次的 job log | 無 |
| 同一 PR 取消舊檢查，派工器不誤判 | `ci.yml` 的 `concurrency` | 舊檢查跑到底 → 取消 | 執行編號與派工器判定記在 [PR #586](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/586) 說明 | push main 未實跑 |
| `dist` 與共用角色的競爭 | `AFTER`、`after` | 依序跑無競爭 → 平行但排先後 | 上方「共用資源的結論」 | 無 |
| 同一 SHA 經審查與 CI 後合併 | 不適用 | 不適用 | 交審後由候選流程記錄 | 待審 |
