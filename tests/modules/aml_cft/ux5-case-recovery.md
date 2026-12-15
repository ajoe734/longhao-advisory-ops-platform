# UX5-AML-DEV AML 正式案件入口的查原失敗與未知命令安全恢復

本卡接回 [UX5-AML](../../../project/ux-v5-execution.md#ux5-aml-aml-例外比對edd-與受限申報) 的 S17.1、S17.2 操作列。入口為 `#/aml/cases/:id`（UI-10），由 `apps/admin/src/screens/index.ts` 掛載正式 `AmlCaseScreen`。依據為 [UC_17](../../../docs/ux-v5/text/UC_17.txt)、[S17.1](../../../docs/ux-v5/text/S17_1.txt)、[S17.2](../../../docs/ux-v5/text/S17_2.txt)、[S17.3](../../../docs/ux-v5/text/S17_3.txt) 與 [States §2.2](../../../docs/ux-v5/text/States.txt) 的「外部處理中」「結果未知」「恢復完成」狀態。本卡只處理「原命令已提交但回應遺失」之後，查原重讀失敗或回舊版本時的安全恢復；**UC-17 全流程、EDD、申報、1440×900 繁中瀏覽器驗收及正式政策核定仍由母卡保留**。

## PR #159 獨審退修與本輪驗證

### 第九輪，撤權後查到舊版

Codex 獨審 PR #159 退回 `ea862cfcb4f5702a5f8ab5c27d9ec4e6bc1e9738`，generation `3a159ee2e4674c7998f2b28af3302e55`。分支 `codex2/ux5-aml-dev` 與 origin/dev 的 merge base 為 `4fa14736e32f7537b57f834c35e5d3409b93de8e`，含 `e30995121f12a34a587e9f1f2928d035939f2f3d`。本輪程式與測試 HEAD 為 `248c645c8a7cff42bcf88246fc35f0d79db5e9fa`。其後僅補本文件，最終候選完整 SHA 記於 handoff。

| 觸發與驗收 | 正式路徑與修正 | 重現及結果 |
| --- | --- | --- |
| 承辦移交、主管退回補正失聯，同身分新讀撤權，再手動查原或切案返回舊版。新讀含或省略 actions | `apps/admin/src/features/aml_cft/Screens.tsx` 的 checkedCase 保留 allowed_actions，AmlCaseScreen 的 layout effect 在同身分同案 CaseMemory 記錄授權及版號。缺明細只能收緊權限。按鈕和 submit 共用 replayAllowed，低版無法單獨放行。 | `tests/modules/aml_cft/ux5-case-recovery.test.mjs` 的 revoked before stale read 八例原本各多一筆 POST。修後保持一次上傳、一次 POST，待查可用，斷網亦無重送。完整同版重新授權後可重播，核對 URL、原鍵、本文與 If-Match。 |
| v3 失聯，GET 412 提示 v6，v5 撤權，再讀 v3 | 412 只提高版本下限。明細完整或缺 actions 的 v5 都可收緊 v3 權限，不能恢復權限。 | 首修後追加 authority between 兩例仍各多一次 POST。分開比對授權版號後皆阻擋，完整 v6 重授權後原鍵成功。 |

Node 22.23.5，Vite 記憶體打包 main.tsx → App → AmlCaseScreen，jsdom 操作正式畫面。HTTP 邊界模擬身分、上傳、回執及讀取順序。共用依賴缺 jsdom，首次載入 exit 1 不計重現。沿用 `export NODE_PATH=/tmp/ux5-89339593/node_modules`，foundation 執行時暫連 apps/node_modules 至同一位置。

- 測試提交 `7b88b020e6fd42dd77fea1dc906712c9921e6182` 先跑八例全敗。首修 `106b6d6fed91e6a3feb99db46304a5031885fff2` 窄測 18 過。補斷網後 `69222f3ae2c6a39f0168867b648bf2a0843648fb` 原 158 例過。新增 412 序列 `d20765eecbb46a5aafd036a03310b1394160bfa8` 兩例失敗。修後 `node --test --test-name-pattern='authority between|unknown GET floor|revoked before stale read' tests/modules/aml_cft/ux5-case-recovery.test.mjs` 15 過，exit 0。
- 用 `git archive ea862cfcb4f5702a5f8ab5c27d9ec4e6bc1e9738 apps/admin` 解至隔離目錄，連結相同依賴，放入修正版同路徑測試，執行 `node --test --test-name-pattern='revoked before stale read|authority between' tests/modules/aml_cft/ux5-case-recovery.test.mjs`，0 過、10 敗、0 跳過，均為案件 POST 次數 2 ≠ 1，exit 1。
- 修正版下列命令均 exit 0，三套測試零失敗、零跳過。`node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` 160 過，包含未撤權低版、結案原鍵、412 比較、跨案件及身分遲到隔離。`npm run build --prefix apps/admin && node --test apps/admin/tests/foundation.test.mjs` 建置成功、97 過，Vite 主檔 788.79 kB 警告。`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider --import-mode=importlib -o pythonpath=tests/modules/aml_cft tests/modules/aml_cft/ qa/test_ux_v4_aml.py` 59 過，含回執去重、雙人核決及中性摘要隔離，OpenTelemetry 與 Starlette 各一項棄用警告。`git diff --check 4fa14736e32f7537b57f834c35e5d3409b93de8e...HEAD` 通過。

本輪未改 API、事件、資料庫或視覺設計，無 migration。新 SHA 另交 Codex 獨審與 hosted CI。PG、實機、外部驗收未跑，合併後接回 UX5-AML 的 UI-10，母卡保留完整 UC、政策與外部驗收。

### 第十輪，HTTP 拒絕後切案返回舊版

Codex 獨審 PR #159 退回 `5dbe0ac49045ef5dfbedc2b397f3c4219e9336ea`，generation `285602dd8f5044eea72326337ef3a29a`。分支 `codex2/ux5-aml-dev` 與 origin/dev 的 merge base 為 `4fa14736e32f7537b57f834c35e5d3409b93de8e`，包含 `e30995121f12a34a587e9f1f2928d035939f2f3d`。修正版程式及測試 HEAD 為 `56e939ff58c1afd2081db61140869655d05b9490`。後續只補本文件，候選完整 SHA 見 handoff。

| 觸發與驗收 | 正式路徑與修正 | 修前 → 修後 |
| --- | --- | --- |
| 承辦移交 v3 或主管退回補正 v4 失聯，查原 v6 仍有權。手動 GET、重掛 GET 或重播 POST 收 403 或空本文 401、404，再 A→B→A 讀到原版 | App.tsx 依身分及位置重掛 UI-10。api.ts 的 read 與 viewState.ts 的 failedState 已辨認拒絕。原本 AmlCaseScreen 重用 CaseMemory.authority，舊版仍可通過 replayAllowed。改在 Screens.tsx 的 layout effect 收到 denied 時清除該案授權，保留 floor、待查命令及原鍵。 | GET 兩入口 12 例各送 2 次，POST 入口 6 例各送 3 次。修後各為 1、2 次，舊版無明細或重送按鈕。 |
| 再讀缺 actions 的 v6、舊版、離線，最後完整 v6 重授權 | checkedCase 與 canReplay 沿用第九輪判斷。部分資料只能收緊權限。 | 前三步都無重送。最後可取回原回執，逐筆核對 URL、本文、原鍵、If-Match 相同且只上傳一次。 |

Node 22.23.5 的 `tests/modules/aml_cft/ux5-case-recovery.test.mjs` 以 jsdom 實掛 main.tsx → App → AmlCaseScreen，HTTP 模擬身分、證據、遺失回應、拒絕、讀取順序與回執。測試提交 `3b775aeeb2b7fe26752794107e1c721abfd97eab` 沿用退回版產品碼。`export NODE_PATH=/tmp/ux5-89339593/node_modules` 後執行 `node --test --test-name-pattern='HTTP denial before stale read' tests/modules/aml_cft/ux5-case-recovery.test.mjs`，修前 18 敗 exit 1，修後 18 過 exit 0，均零跳過。

以 `git archive 56e939ff58c1afd2081db61140869655d05b9490` 建立隔離副本，apps/admin/node_modules 連至上述依賴。下列命令均 exit 0，測試零失敗、零跳過。

- `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` 178 過，含第九輪撤權、未撤權低版取回執、結案重播、412 比較及切案、身分切換與遲到結果隔離。
- `npm run build --prefix apps/admin && node --test apps/admin/tests/foundation.test.mjs` 建置通過，主檔 788.83 kB 警告，97 過。
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider --import-mode=importlib -o pythonpath=tests/modules/aml_cft tests/modules/aml_cft/ qa/test_ux_v4_aml.py` 59 過，含同鍵去重、雙人核決、業務中性摘要隔離，OpenTelemetry、Starlette 各一項棄用警告。
- `git diff --check 4fa14736e32f7537b57f834c35e5d3409b93de8e...HEAD` 通過。

本輪未改視覺、API、事件、資料庫或 migration。新 SHA 待 Codex 獨審與 hosted CI。PG、實機與外部未跑，合併後接回 UX5-AML 的 UI-10，母卡保留完整 UC、政策及外部驗收。

### 第八輪，同案回執與待查時的舊資料

Codex 獨審 PR #159 退回 `2433e251b0d709932db6347ad67914de3ed19744`，generation `b980b0d8ecb34540b9983ba1fa685c32`。分支 `codex2/ux5-aml-dev` 與 origin/dev 的 merge base 為 `4fa14736e32f7537b57f834c35e5d3409b93de8e`，包含 `e30995121f12a34a587e9f1f2928d035939f2f3d`。修正版程式及測試為 `047bf9c3a15d63f33bd56ae23e14200136e97e95`。其後只更新本文件，最終 SHA 見本節提交與 handoff。

| 觸發與驗收 | 正式路徑及修正邊界 | 退回版 → 修正版 |
| --- | --- | --- |
| 同案異命令首送或失聯後查到 v6 再重播 | `apps/admin/src/features/aml_cft/Screens.tsx` 的 act 固定原始命令預期，submit 在採計 ETag、清鍵之前呼叫 matchesReceipt。依 service.py add_aml_case_action 的 CAS，版本只加一且 restricted_evidence_ids 必含本次 note。移交為 escalated，EDD 為 under_review，記錄調查僅將 open 改為 under_review。主管核定解除、限制、退回必須分別回 approved、denied、pending。歷程可缺，clearance 版號不作案件版號。 | 六種命令各兩路共 12 例誤報成功 → 12 過。錯配保留待查並停用新送，錯誤 ETag 99 不提高下限。正確回執可恢復，逐筆比對 URL、body、鍵、If-Match 與一次上傳。校正原正例的裁決、狀態、版本及證據。 |
| v3 要求 EDD 或 v4 核定解除失聯，查到 v4 或 v5，先收到矛盾回執再收到原 412 | 同一 submit 保留原鍵，412 依原比較流程鎖定。 | 2 例誤報成功 → 2 過，重讀後比較原版與新版，確認前無新表單。 |
| 兩角色查到 v6 後再遇 503、網路例外或完整 v3／v4 | checkedCase、reread 以 unavailable 取代明細，顯示案號、已知版本與失敗或舊版提示。依 States 16–20、44–48，未保留舊明細或證據預覽，無舊資料須標載入時點。保留查原與可用的同鍵重播。 | 6 例缺少已知版本並顯示舊「目前階段」 → 6 過。完整 v6 恢復後仍鎖新送，收到正確回執才解鎖。跨案、切身分、撤權、遲到結果與前輪錯配防護納入完整回歸。 |
| 重播去重、雙人核決、摘要隔離 | `tests/modules/aml_cft/test_ux5_case_recovery.py` 新增 test_case_receipts_identify_the_original_transition_after_later_commands。TestClient 經正式路由與服務，合成身分及假證據，依序調查、EDD、移交、退回、調查、核准。 | OpenAPI 驗 AmlCase、BusinessClearance、Problem。兩筆舊版新鍵回 412。v7 重播六筆均為原 200、無 ETag，仍為六筆歷程。既有越權拒絕、業務摘要隔離併跑。矛盾回執僅在 UI 的 HTTP 邊界注入。 |

重現採 Node 22.23.5、jsdom 26.1.0，Vite 記憶體打包 main.tsx → App → UI-10 → AmlCaseScreen。共用安裝缺 jsdom，首試載入 exit 1 不計重現。使用 `NODE_PATH=/tmp/ux5-89339593/node_modules`，foundation 的 ESM 解析暫連 apps/node_modules 至同一位置。未改依賴清單或 lockfile。

- `98188425492ffa0d6c1c92ab22480be6bf6f6531` 初測 18 敗。回執修正 `a9cad8e94395fc42a55b5211df27d38efe6088d9` 窄測 12 過，舊讀修正 `442e999cb2e2deb9fc4b1e7fe318d8bff5642da4` 窄測 6 過。首次全跑 147 過 1 敗，跨路由 412 等不到案件標題，`d1e49a7bb5cd51ca1c1d21d9f6cd6d409977677c` 補回案號並加入 API 序列，窄測 1 過。再補兩筆 412。
- `git archive 2433e251b0d709932db6347ad67914de3ed19744 apps/admin` 解至隔離目錄，連結相同依賴，複製修正版同路徑測試。執行 `node --test --test-name-pattern='same case contradictory|unknown reread|contradictory receipt before actual' tests/modules/aml_cft/ux5-case-recovery.test.mjs`，0 過 20 敗 0 跳過，exit 1。
- 修正版完整回歸均 exit 0、零跳過。`node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` 150 過。`npm run build --prefix apps/admin && node --test apps/admin/tests/foundation.test.mjs` 建置成功、97 過，Vite 主檔 788.17 kB 警告。`PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider --import-mode=importlib -o pythonpath=tests/modules/aml_cft tests/modules/aml_cft/ qa/test_ux_v4_aml.py` 59 過，Python 3.12 的 OpenTelemetry、Starlette 各一項棄用警告。`git diff --check 4fa14736e32f7537b57f834c35e5d3409b93de8e...HEAD` 通過。

無共享 API、事件、資料型別或 migration 異動。PG、實機、外部驗收未跑。待同 SHA Codex 獨審與 hosted CI，合併後由 UX5-AML 接回 UI-10，保留完整 UC、政策及外部驗收。

### 第七輪，回執歸屬、已知版本與待查提示

Codex 獨審 PR #159，退回 `88e6935defea38ebc569d436d092436823301842`，generation `ed29b76488434caabc0a5cad330aba14`。原分支 `codex2/ux5-aml-dev` 的 merge base 為 `4fa14736e32f7537b57f834c35e5d3409b93de8e`，包含 `e30995121f12a34a587e9f1f2928d035939f2f3d`。實作與測試 HEAD 為 `623a47fe655a91bea9a31e31ef6ad9e194378226`。其後只提交本文件，最終候選完整 SHA 由該提交的 `git rev-parse HEAD` 及 handoff 記錄。未重寫歷史或同步無衝突的其他模組。

沿用 `ux5-case-recovery.test.mjs` 以 Vite 記憶體打包 main.tsx，jsdom 實掛 App → UI-10 → AmlCaseScreen，僅替換 HTTP。兩角色以合成承辦 v3 移交、主管 v4 退回為主，驗證 DOM、實際上傳數、POST、If-Match、同鍵及 body。修前測試錨點 `229f9dc0b275abee4f4b1da07ee63c75b9989b24` 的產品碼與退回 SHA 相同。首個測試錨點的調查回執引用區域外 snapshot，修正後才採計。下表修前與修後均跑完整 Node 命令。

| 觸發與原始碼 | 修前 | 修後 |
| --- | --- | --- |
| 失聯 → 查 A v6 → 原鍵收到 B 的 200。Screens.tsx 的 act 固定原案、租戶、申請及客戶。submit 共用 matchesReceipt 再處理 ETag、解除原鍵。依 api/openapi.yaml 的 AmlCase、BusinessClearance 與 service.py 的兩個 POST 結果 | 兩角色都能再送第三筆 POST | 錯配仍待查，沒有 B 內容、換鍵或第二次上傳。正確無 ETag 回執可恢復。調查可省明細，核決不用 clearance 版號。另測首送錯租戶、錯申請、錯客戶、缺 id 或 version 與不可信 ETag |
| 初讀 GET 412 v6、確認衝突 v6 後往返、原鍵成功讀 v6 後往返。checkedCase、noteVersion、remember 和 act | 兩角色各三條低版路徑都能新增上傳 | CaseMemory 依 App 身分與案件保留租戶及單調版號。清除 recovery 僅結束原命令或比較。低版無新上傳、POST 或確認，完整 v6 可送 If-Match 6。授權仍有效時保留原鍵重播。重試、重掛、手動及自動 GET 共用檢查，錯案、錯租戶、撤權、身分切換、遲到 412 和缺明細均有對照 |
| 首送及查原仍未知。Screens.tsx 的 submit、reread 及狀態列 | 四例帶「操作失敗」 | 待查以 status 呈現。讀取失敗以 alert 提示並保留待查。首送明確 422 仍交共用 ActionError。重播 422 不足以判斷原命令。未改共用元件 |
| Foundation 工作佇列精簡 GET 無歸屬欄位 | 中間版 fca9e2e 過度阻擋，建置後 94 過、3 敗 | 無受限明細的精簡資料保留唯讀標題及停用控制項，補齊前不可送出或上傳。新增兩角色測試。Foundation 97 過 |

| 命令與版本 | 實跑結果 |
| --- | --- |
| `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 229f9dc 共 118 例，106 過、12 敗、0 跳過，exit 1。新增 review matrix 32 過、12 敗。623a47f 共 130 過，含原 74、矩陣 44、首送 10、唯讀 2，0 敗、0 跳過，exit 0 |
| `npm run build --prefix apps/admin` 後 `node --test apps/admin/tests/foundation.test.mjs` | 623a47f 兩者 exit 0，97 過、0 敗、0 跳過。Vite 主檔 787.32 kB 警告。先前未建置就讀 dist/index.html 造成 96 個 ENOENT，已依序重跑 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/aml_cft/ qa/test_ux_v4_aml.py` | 預設收集將 qa/conftest.py 當作 AML 的 conftest，三個 import error，exit 2。append 模式路徑衝突 exit 4。fca9e2e 分開執行 54 和 4 過，交換兩路徑合跑 58 過，均 exit 0、0 跳過。623a47f 先 `export PYTEST_ADDOPTS='--import-mode=importlib -o pythonpath=tests/modules/aml_cft'` 再用表列原順序合跑 58 過、0 敗、0 跳過，exit 0。Starlette TestClient 棄用警告 |
| `git diff --check 4fa14736e32f7537b57f834c35e5d3409b93de8e...HEAD` 及 `git grep -nE 'matchesReceipt|作業已記錄|noteVersion|setError|memory.recovery' -- apps/admin/src/features/aml_cft/Screens.tsx` | exit 0。唯一成功訊息在回執核對之後。已移除只取 version 的回執型別、sessions 刪除及未知交 setError 的舊入口 |

本輪只改 Screens.tsx、tests/modules/aml_cft 下的本文件與 Node 測試。前輪 api.ts、viewState.ts、test_ux5_case_recovery.py 隨完整候選回歸。TestClient 涵蓋同鍵調查與核決去重、雙人核決、業務摘要隔離及新鍵重複風險。沒有共享契約、事件、migration 或正式設定變更。未跑 PG、瀏覽器實機或外部申報。母卡 UX5-AML 保留完整 UC-17、政策和外部驗收。Codex 獨審及 CI 待新候選，舊 run 49560203288 不採計。

### 2026-12-15 第六組觸發條件，GET 200 省略明細

Codex 獨審 PR #159 退回 `39f29a6f26d7098559117bd370f0be5785792b2a`，generation `fe7aca619b034632b6d57222a81a874b`。分支 `codex2/ux5-aml-dev`，merge base `4fa14736e32f7537b57f834c35e5d3409b93de8e` 含 e309951。修前只補測試至 `d4cfb747a1123ab0787ef4d0b9e18467f3b84acd`、`d967879391887e5d7d453aaa6e7f9185138643bc`。修正 `cd11880f5f4d2a3a281e1710f369e27f9f5741e3`，補初讀、重掛與首送對照至 `b631a44b4b398742e9c4a9089717e24e9c4a3f33`。工作佇列相容修正 `72ef67db5fb3fcec81afbc863c0318ddca467e13`，其後僅本文件，最終 SHA 與同版重跑結果見 handoff。

| 觸發與驗收 | 定位及修正邊界 | 修前 → 修後 |
| --- | --- | --- |
| 承辦 v3 移交或主管 v4 退回失聯，查原 v6 省略 actions、screenings、third_party_payments、evidence_previews 任一或只回必填欄 | OpenAPI AmlCase required 未含這四欄及 policy_status。service.py 的 _case_detail 通常提供明細。api.ts 的 FetchM04Api.getCase 改用 CaseSnapshot。Screens.tsx 的 checkedCase 在交給 AmlCaseDetail 前核對案號、原租戶及明細 | d4cfb74 共 10 例因 length、map、find 例外卸載 #main。修後保留查原，隱藏受限引用、舊預覽及表單，不假報空歷程。完整且有權才可原鍵原 body 重送，僅一次上傳。取回 200 後缺欄 v7 只重讀，完整 v6 仍鎖定，完整 v7 恢復 |
| POST 412 明示 v4 或 v5，手動重載或切案返回 v6 缺 actions，再讀完整 v4 或 v5 | 原 checkedCase 在 actions.length 拋錯，未記下 v6。App.tsx 依身分及路由重掛，AmlCaseScreen 的 useLayoutEffect 對有效 incomplete 狀態呼叫 noteVersion，保留原比較及較高版號 | d4cfb74 手動兩例等待逾時，調整測試等畫面更新後 d967879 四例均出現過期確認。修後低版無確認、輸入或追加上傳，完整 v6 才可比較重填，實送 If-Match 6。錯案、錯租戶及卸載後遲到 v6 的六例均不阻擋有效 v4 或 v5 |
| 初讀、待查重掛、首送成功、撤權、切案及身分隔離 | 同一讀取路徑只留租戶和版號作為初讀下限。現有 sessions 以身分、案件隔離。確認成功後無重送入口 | 兩角色初讀及首送成功缺欄後阻擋低版。待查重掛後完整但撤權仍無重送，重新授權可沿原鍵恢復。既有 GET 412、422、拒絕、遲到與 TestClient 同鍵去重回歸一併執行 |

Node 22.23.5、Python 3.12.3，以 git archive 隔離副本執行。共用 node_modules 缺 jsdom，初次載入及副本無 npm lock 的 npm ci 各 exit 1，皆不計重現。副本 `npm install --prefix apps/admin --offline --no-package-lock --no-audit --no-fund` exit 0。Vite 記憶體建置 main.tsx，由 jsdom 實掛 UI-10，HTTP、角色及證據均合成。UI 檔為 `tests/modules/aml_cft/ux5-case-recovery.test.mjs`。下列測試均零跳過。

| 命令 | SHA 與結果 | exit |
| --- | --- | --- |
| `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` | d4cfb74 通過 56、失敗 14，b631a44 通過 74 | 1 → 0 |
| `node --test --test-name-pattern='partial GET conflict' tests/modules/aml_cft/ux5-case-recovery.test.mjs` | d967879 通過 6、失敗 4 | 1 |
| `node --test --test-name-pattern='partial GET' tests/modules/aml_cft/ux5-case-recovery.test.mjs` | cd11880 通過 20，b631a44 通過 24 | 0 |
| `node --test apps/admin/tests/foundation.test.mjs` | b631a44 通過 94、失敗 3。工作佇列開案無受限引用，省略預覽與 policy_status。72ef67d 只在引用清單為空時允許無預覽，未提供政策狀態依唯一列舉值顯示待核定。加 `--test-name-pattern='AML decision filter'` 重跑三角色通過 3 | 1 → 0（窄測） |
| `PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider` 分別接 `tests/modules/aml_cft/`、`qa/test_ux_v4_aml.py` | b631a44 通過 54、4，各兩項依賴棄用警告 | 0 |
| `npm run build --prefix apps/admin` | b631a44、72ef67d 通過，後者 Vite 主檔 786.74 kB 警告 | 0 |

交審以文件提交後的完整 SHA 重跑 UI、foundation、兩組 Python、build 及 `git diff --check 4fa14736e32f7537b57f834c35e5d3409b93de8e...HEAD`，結果記於該 SHA 的 handoff。未改共用契約、事件、migration 或正式設定。PG、實機瀏覽器及外部驗收未跑，UX5-AML 母卡保留。Codex 獨審與 GitHub bus CI 待同候選收錄。

### 2026-12-15 第五組觸發條件

Codex 獨審 PR #159 退回 `f7b48e34062fed1649be782506c5b6d0897d8f07`，generation `a39a5036965440a6a9e6ffed6f18727c`。分支 `codex2/ux5-aml-dev`，merge base `4fa14736e32f7537b57f834c35e5d3409b93de8e` 含 e309951，origin/dev 為 dd11fe58。修前只加測試至 `3123d22477eaa8bb8471008299b5dc1fa6a80e30`。修後程式與測試為 `c47bfa0aa65aaf048525256923216b59a9e80415`，其後僅本文件。最終候選全 SHA 與重跑結果見 handoff。

| 觸發及驗收 | 依據與修正位置 | 修前 → 修後 |
| --- | --- | --- |
| 待查 GET 412 v6，原鍵 POST 412 省略版號或回 null，再讀 v4 | App.tsx 的身分及路由 key、Screens.tsx 的 AmlCaseScreen.reread 與掛載讀取均由 noteVersion 提高同案下限。api.ts 的 FetchM04Api.read 保留 HTTP 412。GET 不裁定原鍵，remember 阻擋卸載後更新 | 手動及 A→B→A，調查及核決共 4 例原能確認 v4。修後 4 例皆無確認及輸入，v6 才能比較，兩次 POST 同鍵同內容、一次上傳。遲到 v9 不阻擋有效 v4 |
| 同鍵取回 200 後自動 GET 過舊 | service.py 的 _run_command 重播無 ETag，decide_aml_case 回 BusinessClearance。Screens.tsx 的 submit 改存 confirmed，只保留租戶和版號。checkedCase 要求超過提交版且達已知案件版，含案件 ETag、調查回執及有效查原版號 | 查原 v3、v6 或 412 v6，兩種作業共 6 例原可再編輯。修後 6 例只可重試讀取，503 可重試，403 隔離，重掛有效新版才可操作。另測首送成功、重掛仍舊、後續 412 再提高下限及 clearance 高版號不影響案件 |
| 前輪與母卡接回 | main.tsx → App.tsx → UI-10 正式表單，Vite 記憶體建置及 jsdom，僅模擬 HTTP 時序與必要回應欄位。GET 412 為契約情境。Python TestClient 沿用本目錄合成平台及正式命令 | 失聯、查原故障及舊版、原鍵只記一筆調查或核決、422、拒絕、撤權、結案、切案切身分及遲到結果均通過。未改 API、事件、migration、正式設定或外部專案。PG、實機瀏覽器、外部驗收未跑，UX5-AML 保留原驗收 |

Node 22.23.5、Python 3.12。共用依賴缺 jsdom，UI 及 foundation 初次載入各 exit 1，不計重現。使用本機 jsdom 26.1.0，CommonJS 經 NODE_PATH，ESM 經工作樹 apps/node_modules 暫時連結，未改 lockfile。以下 UI 檔為 `tests/modules/aml_cft/ux5-case-recovery.test.mjs`，Python 命令前綴為 `PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider`，均零跳過。

| 命令 | 執行版本與結果 | exit |
| --- | --- | --- |
| `node --test --test-name-pattern='unknown GET floor\|receipt waits' tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 3123d22 失敗 10、通過 1，第二項修正後 c47bfa0 提交前通過 11 | 1 → 0 |
| `node --test --test-name-pattern='unknown GET floor\|GET 412 raises' tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 第一項修正 071bd28b9835f228f4c1958380c69d7a90792c2e 提交前通過 7 | 0 |
| `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs`、`node --test apps/admin/tests/foundation.test.mjs` | c47bfa0 分別通過 50、97 | 0 |
| Python 前綴分別執行 `tests/modules/aml_cft/`、`qa/test_ux_v4_aml.py` | c47bfa0 分別通過 54、4，各有兩項依賴棄用警告 | 0 |
| `npm run build --prefix apps/admin`、`git diff --check 4fa14736e32f7537b57f834c35e5d3409b93de8e...HEAD` | c47bfa0 通過，Vite 主檔 785.55 kB 警告 | 0 |

### 2026-12-15 第四組觸發條件

Codex 獨審 PR #159 退回 `26d39669e536934ee96ede6033f394f6e8ab7d3b`，generation `acc3288be0964a03a0227a3f36832a93`。分支 `codex2/ux5-aml-dev`，merge base `4fa14736e32f7537b57f834c35e5d3409b93de8e` 含 e309951，origin/dev 為 dd11fe58。修前只加測試至 `9c1819c5678085fbbbd070e84744d6a79cd8d4c5`。修後程式與測試為 `ac23e32174d47ff040f960348729556e6c0ff047`，其後僅本文件，完整候選 SHA 與同版重跑見 handoff。

| 退修觸發與驗收 | 正式路徑與修正邊界 | 修前 → 修後 |
| --- | --- | --- |
| 1 未結案撤權後查原與重送 | UI-10 main.tsx → App → Screens.tsx AmlCaseScreen。CaseCommand 留原 operation，依 AmlWorkbench 的 isAllowed 核對當次 allowed_actions。按鈕與 submit 均檢查。沿 service.py 的 _CASE_RESOLVED 保留已結案原鍵查回執，後端仍核權 | escalate 後無操作、request_information 後僅可調查、403 切案返回僅可核決，原均實發第二筆 POST → 撤權只可查原，新送鎖定。恢復原權或 cleared 無新操作時沿用原 URL、body、鍵與 If-Match，只上傳一次。607f6b57c03501015215ef1eaa2341d6a61a7383 窄測 receipt authority 4/4 |
| 2 衝突中 GET 412 提高版號 | OpenAPI GET Error412，FetchM04Api.read 已解析 current_version。AmlCaseScreen.reread 保留原比較，useLayoutEffect 僅從有效掛載的讀取結果提升門檻，checkedCase 擋舊版 | v3 POST 412 v4 → 手動重讀或切案返回 GET 412 v6 → GET v4 原均可確認。修後兩路 v4 均無確認與表單，續收缺版號 412 仍保留 v6，讀到 v6 才開放確認，只有首次上傳與 POST。卸載後遲到 200 或 412 v9 均未污染現案。ac23e32 窄測 GET 412、late conflict 4/4 |
| 原驗收與隔離 | 下節前輪各項保留。正式 UI 以 Vite 記憶體建置與 jsdom 操作，僅 HTTP 合成，GET 412 為契約情境。Python 沿既有合成平台驗證實際命令路徑 | 失聯、查原失敗、舊版、同鍵不重複調查或核決、切案、切身分與受限內容回歸均過。未改 API、事件、migration、正式設定或外部專案 |

Node 22.23.5。初次缺 jsdom，沿前輪 npm install 命令於隔離工作樹安裝 67 套件，未改 lockfile。初探手動重讀等待不足，改等錯誤畫面後以 9c1819c 重現。下列 Node 測試檔均為 `tests/modules/aml_cft/ux5-case-recovery.test.mjs`，零跳過。

| 命令 | 結果 |
| --- | --- |
| `node --test --test-name-pattern='receipt authority\|GET 412' tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 修前 1 過、5 敗，exit 1。分別以 `receipt authority`、`GET 412\|late conflict` 窄測修後各 exit 0 |
| `git diff --check 4fa14736e32f7537b57f834c35e5d3409b93de8e...HEAD`、`node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` | ac23e32 各 exit 0，37/37 |
| `PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider` 分別接 `tests/modules/aml_cft/`、`qa/test_ux_v4_aml.py` | ac23e32 各 exit 0，54/54、4/4，各兩則警告，零跳過 |
| `npm run build --prefix apps/admin` | ac23e32 exit 0，主檔 784.84 kB 大小警告 |

待 Codex 獨審與 GitHub bus 同候選 CI、合併。VM 未啟動服務，未跑 PG、實機瀏覽器或外部驗收。UX5-AML 原交付與驗收照首段保留。

### 2026-12-15 第三組觸發條件

Codex 獨審 PR #159 退回 `40d4f31f104961a6fa7c5eb9d86e218dc292c8e8`，generation `43089d2d1e9343979758517bbdb40210`。Codex2 在原分支 `codex2/ux5-aml-dev` 續修。merge base `4fa14736e32f7537b57f834c35e5d3409b93de8e` 含指定 e309951，fetch 後 origin/dev 為 `dd11fe58e77778240cc093e7c769a619aa285a19`，無六檔重疊。修前只補測試至 `7d9ce04531ef9d7feee70b76138de956fe9391fc`，修後程式與測試為 `92c12b66c47507604d7846ab5c2232eefac102f2`。其後只改本文件，完整候選 SHA 與同版重跑結果見本卡 handoff。

| 退修觸發與驗收 | 正式路徑與修正邊界 | 原版重現 → 修後結果 |
| --- | --- | --- |
| 1 受限預覽與重授權 | `service.py` 的 restricted_preview 由當次 GET 決定。`Screens.tsx` 的 CaseCommand、sessions 僅留比較用的租戶、版號、風險與紀錄筆數，待查另留原命令。衝突期間沿用工作台面板與重載控制，停止向 AmlCaseDetail 傳舊快照 | #21 原 v3 於 412 指明 v5 後讀取 403，切案返回仍 403，再返回 v4 無預覽卻出現舊文字 → 拒絕時隱藏，v4 無預覽、不可確認，v5 僅見新預覽且無權操作。84fa0affb34fb616f321e214c52442217741c545 窄測 3/3 |
| 2 412 缺省或 null | OpenAPI Error412 → Problem 的 current_version 可缺省或為 null。`api.ts` FetchM04Api.read 保留 HTTP 412，`viewState.ts` failedState 依狀態判斷，AmlCaseScreen.submit、checkedCase 要求高於原版本，有已知新版時亦須達到該版 | #22–27 原首送可再發第二筆、失聯重播後可再發第三筆，明示 v4 對照通過 → 未知版顯示待重讀，v3 不開放重播或新作業，單次上傳。v4 比較確認才可另填理由並以 If-Match 4 新送。ccbe46689445cb7765364e33561ab01253334dec 窄測 8/8 |
| 3 切案版本倒退與遲到隔離 | App.tsx 依身分與位置重掛 UI-10。Screens.tsx 在 useLayoutEffect 僅以本次掛載已驗同案同租戶的 ready、stale 提升待查或衝突的最高版號 | #28 先見 v6 未確認，再返回 v4 原可確認。#29 核決待查見 v6，切案回 v4 重播遇空本文 412 亦可確認舊版。#30 已卸載讀取遲到 v9 對照。以最終測試跑 ccbe466 程式為 1 過 2 敗 → 92c12b6 三例通過，前兩例阻擋 v4，第三例仍可比較有效 v4 |
| 原卡接回及前輪回歸 | UI-10 正式 main.tsx → App → AmlCaseScreen，Vite 記憶體建置及 jsdom，僅 HTTP 合成。Python 沿用 test_ux5_case_recovery.py 的合成平台與正式命令路徑 | #1–20 全過，含失聯重讀失敗、舊版、原鍵與證據、422、拒絕、身分切換、遲到結果。Python 調查與核決重播各只新增一筆。下節保留前輪逐項證據 |

Node 22.23.5、Python 3.12.3。隔離工作樹原共用 node_modules 連結缺 jsdom，沿用下節 npm install 命令本地安裝 67 套件，exit 0，未改 lockfile。首次修前斷言輸出整個 DOM 節點過大而中止，改比對文字並等待 POST 畫面更新後重跑，以 7d9ce04 為重現依據。

| 命令 | 結果 |
| --- | --- |
| `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 7d9ce04 原程式 22 過 6 敗，exit 1。92c12b6 加入核決與遲到對照後 30/30，exit 0 |
| 上述 node --test 在檔名前依序加入 `--test-name-pattern='conflict re-entry after\|first 412\|412 after'`、`--test-name-pattern='412'`、`--test-name-pattern='highest\|late conflict'` | 各修正點分別 3、8、3 過，exit 0。第三組修前 exit 1 |
| `PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider tests/modules/aml_cft/` | 92c12b6 54/54，exit 0 |
| `PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider qa/test_ux_v4_aml.py` | 92c12b6 4/4，exit 0。兩組各有 OpenTelemetry 與 TestClient 棄用警告 |
| `npm run build --prefix apps/admin`、`git diff --check 4fa14736e32f7537b57f834c35e5d3409b93de8e...HEAD` | 92c12b6 皆 exit 0，Vite 主檔 784.21 kB 警告 |

以上完整套件零跳過。此次只改前端三檔、本目錄 Node 測試及本文件。沿用既有 API、事件、資料型別及資料庫，無 migration 或新政策設定。未跑 PG、真實瀏覽器或外部驗收，VM 不啟服務。BIZ-AML-01 與母卡 UX5-AML 原驗收不變。新候選待 Codex 獨審、GitHub bus CI 及合併。

### 前輪退修 368bf9e

2026-12-15，Codex 獨審退回 `368bf9ed44fc3db1d10b4d5d93f17524126b4128`。Codex2 沿用 `codex2/ux5-aml-dev`，merge base 為 `4fa14736e32f7537b57f834c35e5d3409b93de8e`，含指定基準 e309951。fetch 時 origin/dev 為 `dd11fe58e77778240cc093e7c769a619aa285a19`，前進的提交未改本卡六檔，保留已發布歷史。修前測試點 `947f7ccc6d3c3caff22020b10b463687ef2413ac`，第一組修正 `1bd8adc2b1db731907e8e4efa107abd75637a994`，修後程式與測試 `1a0bfdb6da2cf57123b9487f926bbc578267985d`。其後僅本文件，含文件的完整候選 SHA 及重跑結果以 UX5-AML-DEV handoff 為準。下方舊輪的掛載限制及推送缺件已由本節取代。

| 退修與驗收 | 正式呼叫與修正邊界 | 退修版實測 → 修後實測 |
| --- | --- | --- |
| 1 未知後 422，調查及核決 | `apps/api/src/modules/aml_cft/service.py` 的 add_aml_case_action、decide_aml_case 先驗證證據才進 _run_command 查 tenant、actor、operation、key 回執。前端 `apps/admin/src/features/aml_cft/Screens.tsx` 的 AmlCaseScreen.submit 分辨首送與重播 | Node #10–12 原本兩種操作重播被拒都解鎖 → 保留待查，只接受人工重播，三次 POST 的 URL、版本、鍵、body 相同，只上傳一次。首次明確 422 仍可更正。Python 兩條路徑首送 200，僅在第二次令 FakeEvidenceStore.exists 回 False，得 422 evidence_not_found、retryable=false，恢復後同鍵 200 replayed=true，各自只新增一筆。另驗不同鍵確實可再新增、核決改內容 409、承辦核決 403、主管成功、業務只見中性摘要 |
| 2 已知版本後舊讀或讀取失敗 | Screens.tsx 的 checkedCase、reread、submit 及 AmlCaseDetail 的 conflict、stale 狀態。GET 須為同案同租戶且達已知版本，使用原畫面元件及文字，無新增樣式 | Node #8、19 原 v3 遇 412 指明 v4，重讀 v3 回到表單，另首送衝突後 GET 故障遺失比較 → 舊讀、503、網路故障、切案返回未達 v5 均不能送出。有效 v4 或 v6 顯示原版、新版、風險和歷程筆數，使用者確認才以空白表單開始新版作業，實驗第三筆 If-Match 為 4 |
| 3 失去存取權 | `api.ts` FetchM04Api.read 以 HTTP 狀態處理無本文的拒絕，`viewState.ts` failedState 統一 401/403/404。Screens.tsx 的 act 辨識 shell/runtime.ts attachSyntheticEvidence 的上傳錯誤，依 docs/09-api-events.md §4 與 longhao_platform/http.py 的受限資產授權分流 | Node #5、12–17 原先 GET 401、重播空本文 401、附件 401/403 留有舊案 → denied 無預覽、理由輸入、重播及新作業。GET 403/404 繼續通過。附件 503 可再試，未送案件 POST |
| 4 同身分往返與遲到結果 | App.tsx 的身分與位置 key 會卸載 UI-10。Screens.tsx 的 sessions 以 App 持有的身分物件（無開發身分時用本次 fetcher）及案號暫存待查或衝突。送 POST 前登記，卸載後不再更新共用狀態，返回須先 GET 授權 | Node #4、9、18、20 原 A→B→A 丟鍵，另離開後上傳才完成仍發 POST → B 與另身分不見 A 資料，晚到 GET 不污染畫面，晚到上傳零案件 POST，回 A 等授權後使用原鍵、v3、原 body、單次上傳。無跨登入或整頁刷新持久化 |
| 既有查原與新意圖 | Screens.tsx 的 reread 沿用原 GET，只有命令回執能證明成功 | Node #1–3、6–7 舊讀、失敗、他人相同動作與相同證據皆維持待查，核決風險更新不改原文。原本成功後仍填舊理由 → 重掛空白表單，另填理由才送第二個新意圖 |

### 命令與結果

在指定工作樹，Node 22.23.5。原 node_modules 連結缺 jsdom，以前輪同一 npm install 命令安裝 67 個套件，未改 lockfile。Node 以 Vite 記憶體建置正式 main.tsx 並在 jsdom 操作，僅 HTTP 用合成回應。Python 走本地合成平台與正式路由，測試檔為本目錄 `test_ux5_case_recovery.py` 和 `ux5-case-recovery.test.mjs`。

- `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` 於 947f7cc 通過 10、失敗 8，exit 1。1bd8adc 加 `--test-name-pattern='422|denial|revoked'` 窄驗 9/9，exit 0。中途 #3 仍等舊理由啟用按鈕，改驗空白表單與新意圖，並等重新載入後才讀歷程。1a0bfdb 全部 20/20，exit 0。
- 另以最終 20 例於測試目錄執行 `node --input-type=module`，在 Vite load 階段以 `git show 368bf9e:apps/admin/src/features/aml_cft/<檔名>` 載入舊版 Screens.tsx、api.ts、viewState.ts，其餘程式相同。9 通過、11 失敗（#3、8、10、11、13、15–20），exit 1。可在隔離的舊 SHA archive 套入 1a0bfdb 測試檔及 admin 相依後重跑上述 node --test。
- `PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider tests/modules/aml_cft/test_ux5_case_recovery.py` 於 947f7cc 通過 4/4。1a0bfdb 以同一命令分別替換路徑為 `tests/modules/aml_cft/`（含專項）及 `qa/test_ux_v4_aml.py`，54/54、4/4，均 exit 0，OpenTelemetry 與 Starlette 棄用警告。首次批次包裝誤將環境變數作為命令，exit 127，已用 env 分別重跑。以上測試零跳過。
- 1a0bfdb 執行 `npm run build --prefix apps/admin` 和 `git diff --check 4fa14736e32f7537b57f834c35e5d3409b93de8e...HEAD` 均 exit 0。Vite 主檔 783.14 kB，超過 500 kB 警告門檻。
- 異動僅表列三個前端檔、兩個測試及本文件。沿用既有 API、事件、授權與資料型別，無 migration。未跑 PG、瀏覽器或外部服務，未修改政策或正式權限。新 SHA 獨審、CI、合併由既有流程記錄，合併後依頁首接回母卡，外部驗收範圍不變。

## Codex2 前輪修正與驗證

依 UX5-AML-DEV 派工的兩項反例修正。2026-12-15 原生 worker 租約 `codex-20261215T124529Z-44074868`，owner Codex2，指定獨審 Codex。原卡 UX5-AML 與原分支未改動。

- 指定工作樹 `codex2/ux5-aml-dev` 從已 fetch 的 `origin/dev` **4fa14736e32f7537b57f834c35e5d3409b93de8e** 起步，含 `e30995121f12a34a587e9f1f2928d035939f2f3d`。以一般 merge 納入 `claude2/ux5-aml-dev` **42485e75fc620de62e733baada165b349b0be4ba**，保留雙親與原作者，合併點 `4f03eef5f3e3f482f247666aae3609c70eff7f35`。未發現原分支另掛工作樹或已鎖候選。
- 修前含反例 **8dfb7d0a3cf8183814e796050cf19061e5ce53f0**。修後程式與測試 **b4bc81bb53f8411b14dd0582d45c3fd559c166aa**。本文件另提交，含文件 HEAD 及重跑結果記於任務 progress。
- 相對 dev 異動為 `apps/admin/src/features/aml_cft/Screens.tsx` 與本目錄 `ux5-case-recovery.test.mjs`、`test_ux5_case_recovery.py`、本文件。核對六檔範圍，沿用 `api.ts` 的 FetchM04Api 及 `viewState.ts` 的 failedState，兩檔無差異。API、事件、資料庫及視覺設計未變，無 migration。

| 情境 | 正式依據與處理 | 修前 → 修後 |
| --- | --- | --- |
| 他人同動作同證據 | service.py 的 get_aml_case 只投影歷程，無命令鍵。AmlCaseScreen.queryOriginal 移除 expectedActionCode 與成功推論 | 他人紀錄使重送按鈕消失 → 同動作、理由、證據甚至相同承辦都無法證明命令身分。舊版、讀取失敗與相似歷程均保留待查，GET 不觸發 POST |
| 核決失聯後風險更新 | act 首次上傳後以閉包保存 URL 所用案件、操作、鍵、版本及完整 body。submit 呼叫同一 send。上傳失敗尚未送出案件命令 | 同鍵重送由 standard 漂移至 high → URL、方法、鍵、If-Match、body 全等，證據上傳一次。Python 驗證改值回 409，原命令回放 200 且 Idempotency-Replayed 為 true |
| 調查、核決與新操作 | service.py 的 _run_command 依原鍵與內容回放。取得原 POST 成功回執後 refresh | 各自重播只留一筆事實。承辦裁決 403，主管通過，業務摘要不含案號、證據或理由。確認後新意圖才另用新鍵 |
| 412 | failedState 使用 command.original，AmlCaseDetail 關閉操作 | 查到 v4 後重送 v3 遇衝突，原送出 v3 與目前 v4 可比較，重載無額外 POST |
| 撤權、換案與換身分 | App.tsx 以身分與位置重新掛載，403 進 denied | 晚到資料未覆蓋新案或新身分，原理由與重送入口不殘留。待查只存在當次掛載，未新增跨工作階段儲存 |

### 實跑命令

原工作樹的 node_modules 連結缺 jsdom，第一次載入失敗不計反例。暫移連結，在隔離工作樹執行 `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --no-package-lock --prefer-offline --fetch-retries=1` 安裝 67 套件，未寫入 lockfile。Node 22.23.5，Python 使用 /tmp/ux4d5-venv。

| 命令 | 結果與 exit code |
| --- | --- |
| `node --test --test-name-pattern='another officer\|review replay' tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 修前 2 例均因上述斷言失敗，exit 1。修後 2/2，exit 0 |
| `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 9/9，exit 0。中途曾有新操作測試先讀到前次成功訊息，改等第 3 次 POST 後重跑通過 |
| `PYTHONPATH=.:apps/api/src /tmp/ux4d5-venv/bin/python -m pytest -q -p no:cacheprovider tests/modules/aml_cft/test_ux5_case_recovery.py` | 4/4，exit 0 |
| 同上替換路徑為 `tests/modules/aml_cft/` 與 `qa/test_ux_v4_aml.py` 分別執行 | 54/54（含專項）與 4/4，各 exit 0。OpenTelemetry、Starlette 棄用警告 |
| `npm run build --prefix apps/admin` | tsc 及 Vite 207 模組通過，exit 0。主檔 781.42 kB 超過 500 kB 警告門檻 |

以上無跳過。Node 以 jsdom 掛載正式入口，HTTP 使用合成回應。Python 走本機合成平台路由。未執行 PG、實機、外部申報或變更正式權限。唯讀 ls-remote 查到上述 dev，未見兩個任務分支，GitHub bus 未見對應紀錄。前輪 HTTPS 推送缺件未解除，未讀取或補設憑證、未重試 push。待既有授權管道普通推送，核對同分支遠端與 PR HEAD 後交 Codex 獨審及同 SHA CI。合併後按頁首接回母卡。

<details>
<summary>Claude2 原輪歷史證據（歷程比對解鎖已由上方修正取代，以下結果僅適用舊版）</summary>

## 重現與定位

- 分支 `claude2/ux5-aml-dev`，分支點 `origin/dev` 為 `e30995121f12a34a587e9f1f2928d035939f2f3d`（task brief 指定的最小基準）。本輪重新喚醒後，以 `git merge origin/dev` 合併至 `origin/dev` 當時 HEAD `b0916bc4386994337d701b884f18cc14f3e58913`（merge commit `3806a85d6072f968a03d0d627a5379b543e6d909`），無檔案衝突；新納入 `d195250`（UX5-PEOPLE-DEV）、`884c89b`（UX5-OPS-DEV）、`3459564`／`2f09e20`（ORCH-LIVE-QUOTA-RECOVERY-1215）、`b0916bc`（UX5-UAT-DEV）等不相關任務，均未觸及 `apps/admin/src/features/aml_cft/` 或 `tests/modules/aml_cft/`。
- 缺口位於 `apps/admin/src/features/aml_cft/Screens.tsx` 的 `AmlCaseScreen`：原 `submit()` 在回應遺失（網路中斷或對方逾時）時設 `uncertain=true` 並保留 `retry.current`（含原 Idempotency-Key、版本、證據與理由）。但「重讀案件」按鈕原本直接呼叫 `refresh()`，不論查原 GET 成功、失敗、或回傳舊版本（版本未前進），都無條件先 `retry.current = null; setUncertain(false)` 再查詢——查原本身不能判斷原命令是否已生效，就先把鎖解掉，允許 `act()` 立刻用全新 Idempotency-Key 再送一次同一操作，對 `add_aml_case_action`／`decide_aml_case` 產生第二筆調查或裁決事實。
- 後端（`apps/api/src/modules/aml_cft/service.py` 的 `_run_command`）在比對版本（CAS）之前先查 idempotency receipt：同鍵重送一律回放原結果，不受目前版本影響；但不同鍵一律視為全新命令，各自落地一筆 `case_actions`。前端查原的判斷邊界因此完全落在 UI，後端無法替代。

## 修正

- [Screens.tsx](../../../apps/admin/src/features/aml_cft/Screens.tsx) 新增 `queryOriginal()`：查原時先讀案件，只有在 `目前版本 > 原送出版本` 且 `actions` 內找得到 `note_asset_id === 原證據` 且 `action === 預期代碼`（調查用原始 `action` 值；裁決用服務層的 `decision_${decision}` 代碼）同時成立，才視為已確認並解鎖；版本未前進（含查到舊版本）、GET 失敗、或版本前進但找不到相符紀錄（代表是他人異動，不是本命令），都維持 `uncertain` 與原 `retry.current`，只能用「重送原請求」沿原鍵、原版本、原證據安全重送（同鍵在伺服器一律回放，不會重複）。403／404 轉為 `denied`，不殘留先前案件內容。
- 「重讀案件」按鈕文案改為「查原案件」並改接 `queryOriginal`；確認已完成時的訊息與原錯誤訊息同步更新引用新按鈕名稱。未新增另一套恢復機制、未改 API、未改狀態清單，沿用既有 `ViewState`、`failedState`、`idempotencyKey`、`attachSyntheticEvidence`。

## 逐項驗證

路徑以 `apps/admin/src/features/aml_cft/` 與 `apps/api/src/modules/aml_cft/` 為起點。表中 Node 指同目錄 [建置後畫面測試](ux5-case-recovery.test.mjs)，Python 指 [平台路由測試](test_ux5_case_recovery.py)。

| 驗收情境 | 依據與修改位置 | 舊版重現與修正後結果 | 命令與結果 |
| --- | --- | --- | --- |
| 提交失聯後查原重讀失敗或回舊版本仍保留待查 | `Screens.tsx` 的 `queryOriginal` | 舊版 `refresh()`（「重讀案件」按鈕）不論查原結果為何，一律先清空 `retry.current`／`uncertain` 再重讀；測試改用新按鈕名稱「查原案件」後，舊版從未渲染該按鈕，`until(() => button("查原案件"))` 逾時失敗。新版：reread #1（回舊版本）、reread #2（讀取失敗）之後仍顯示「查原案件」「重送原請求」，`posts().length` 維持 1（未重送、未新增命令），reread #3 讀到吻合紀錄才顯示「已查明原請求完成」並解鎖。 | Node 第 1 例：`a lost investigation response survives a stale reread and a failed reread...`。 |
| 相同命令沿原鍵恢復，不重複新增調查或裁決事實 | `Screens.tsx` 的 `submit`／`retry.current`；後端 `service.py` 的 `_run_command` 先查 idempotency receipt 再比對 CAS | 「重送原請求」固定重用原 Idempotency-Key、原 If-Match 版本與原證據 asset，即使伺服器真實版本已前進，同鍵一律回放，不產生第二筆 `case_actions`。 | Node 第 2 例；Python `test_same_idempotency_key_replays_the_committed_action_even_against_a_stale_version`：同鍵重送回 `Idempotency-Replayed: true` 且本文與原回應一致，案件 `actions` 僅 1 筆。 |
| 查原確認後才允許換鍵送出全新意圖，不與原命令混淆 | `Screens.tsx` 的 `expectedActionCode`／`queryOriginal` 確認邏輯 | 查原比對到原證據與對應 `action` 代碼後解鎖；此後若承辦發起另一個不同的調查動作，才允許使用新 Idempotency-Key 與新證據，兩筆各自入歷程、互不覆蓋。 | Node 第 3 例；Python `test_a_different_key_for_the_same_intent_is_a_genuinely_new_command_not_a_replay`：兩個不同鍵各自產生一筆 `case_actions`，`note_asset_id` 分別對應。 |
| 412 保留必要比較並阻擋過期命令 | `Screens.tsx` 的 `failedState(failure, state.value)`；後端 `_cas`／`StaleVersionError` | 即時 412（非回應遺失）維持既有行為：`current_version` 隨 problem 回傳，畫面轉 `conflict` 並清空 `retry.current`，要求先「重載並檢視差異」再動作；此路徑未被本次改動觸及，列入回歸。 | Python `test_412_on_a_fresh_key_reports_the_current_version_for_comparison`：舊版 If-Match 得到 412、`code=stale_version`、`current_version` 等於伺服器實際版本。 |
| 切換案件不洩漏受限內容及遲到結果 | `App.tsx` 以 `` `${identity.key}:${location}` `` 作 `key`，換案件或身分即整頁重掛載，捨棄舊 `useState`／`useRef` | 案件 A 的查原 GET 故意掛起，切到案件 B 後新畫面不殘留 A 的「查原案件」鎖或任何 A 的內容；之後讓 A 的掛起回應解出（含可識別標記字串），B 的畫面文字仍不含該標記。 | Node 第 4 例：`switching to a different case drops a pending confirmation...`。 |
| 查原期間被撤權，顯示為拒絕而非可解鎖或可重試 | `Screens.tsx` 的 `queryOriginal` 403／404 分支 | 查原 GET 回 403 時轉 `denied`，不殘留原理由欄位或先前案件階段字樣，且不保留「查原案件」「重送原請求」按鈕。 | Node 第 5 例：`access revoked during a reread is shown as denied...`。 |
| 裁決（maker-checker）命令的查原同樣可核對 | `expectedActionCode` 對 `scope: "review"` 回傳 `decision_${kind}`，對應 `service.py` 的 `decision_approve`／`decision_deny`／`decision_request_information` | 裁決動作的查原比對使用服務層實際落地的 `action_code`，不是前端命令本身的 `decision` 值；同鍵重送同樣安全回放。 | Python `test_decision_actions_are_recorded_under_their_own_code_alongside_investigation_actions`：`decide_aml_case` 同鍵重送得到 `Idempotency-Replayed: true`，案件歷程中 `escalate` 與 `decision_approve` 各一筆、`note_asset_id` 分別對應。 |
| 同候選模組回歸與 admin build | 既有 `tests/modules/aml_cft/`、`qa/test_ux_v4_aml.py`、`apps/admin` | 新測試不取代既有案例；確認既有回歸與型別檢查不受影響。 | 見下方「本機命令與結果」。 |

## 查原依據與接回位置

- 查原比對只信「目前版本是否前進」加「案件自身 `actions` 歷程是否出現相符紀錄（`note_asset_id` 與送出時綁定的證據 asset 相同、`action` 與伺服器實際落地代碼相同）」，不是只看版本數字增加就推定成功——版本前進也可能是別人異動（例如另一位承辦的動作或主管裁決），兩者在本修正中明確分開：前者解鎖、後者維持待查。
- 同一個 `CaseCommand`（`retry.current`）在重讀與重送之間保留原 Idempotency-Key、If-Match 版本與證據 asset id；`command.evidence ??= ...` 確保重送不重新上傳證據，不產生第二份合成作業證據。
- 403／404 一律轉 `denied` 並清空待查狀態，不殘留先前案件內容；`App.tsx` 既有的「身分＋路由」組合鍵讓切換案件或身分時整頁重新掛載，舊畫面的掛起請求與本地狀態不會污染新畫面。
- 母卡仍須完成 UC-17 全流程與例外、S17.1–S17.3 完整欄位與操作列差異表、1440×900 繁中瀏覽器驗收、真實 AML provider 接線與法遵政策核定、合併後同 SHA 驗收。VM 未啟動開發、預覽、瀏覽器伺服器或 Compose；本卡不執行真實申報、不改現場權限。

## 本機命令與結果

工作樹根目錄執行，Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0（既有 `/tmp/ux4d5-venv`，套件版本與 `apps/api/pyproject.toml`／`requirements-dev.txt` 一致：fastapi 0.165.0、pytest 9.2.0、jsonschema 4.26.0）。`apps/admin` 無既存 `node_modules`，先行安裝。

| 指令 | 結果 | 退出碼 |
| --- | --- | --- |
| `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --no-package-lock --prefer-offline --fetch-retries=1` | 安裝 67 個套件 | 0 |
| `npx tsc -b`（`apps/admin`） | 無錯誤 | 0 |
| `npm run build --prefix apps/admin` | tsc 與 Vite 通過，207 個模組，主檔 760.90 kB 超過 500 kB 警告門檻 | 0 |
| `git stash push -- apps/admin/src/features/aml_cft/Screens.tsx && node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs`（暫時還原為修正前的 `Screens.tsx`，測試檔不變） | 5 例中 4 例失敗（逾時等不到「查原案件」按鈕，因舊版無條件解鎖、從未渲染該按鈕） | 1 |
| `git stash pop`（還原修正） | 修正重新套用 | 0 |
| `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs`（修正後） | 5 通過，0 跳過 | 0 |
| `node --test apps/admin/tests/foundation.test.mjs` | 95 通過，0 跳過 | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/aml_cft/test_ux5_case_recovery.py` | 4 通過 | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/aml_cft/` | 54 通過（含本輪新增 4 例） | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_aml.py` | 4 通過 | 0 |

兩組 pytest 均有既存的 Starlette TestClient／httpx 棄用警告，與本次改動無關。Node 測試以 Vite 在記憶體中打包正式 `src/main.tsx` 後交 jsdom 執行，僅替換 `/health`、`/internal/platform/dev-identities`、`/internal/platform/world/assets` 與 `/api/v1/aml/cases/*` 的 HTTP 邊界；表單、授權標頭、Idempotency-Key／If-Match 組裝與 `AmlCaseScreen`／`AmlCaseDetail`／`AmlWorkbench` 元件均為正式程式碼，未另造替身元件。版面、實際瀏覽器 1440×900、真實 AML provider 與外部服務結果另驗，本次 VM 未啟動瀏覽器或預覽伺服器。

### 合併 origin/dev 後重跑（HEAD `3806a85d6072f968a03d0d627a5379b543e6d909`）

程式碼本身不變，僅合併上述不相關任務後於乾淨 isolated worktree 重跑專項檢查，確認合併未影響本卡範圍。

| 指令 | 結果 | 退出碼 |
| --- | --- | --- |
| `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --no-package-lock --prefer-offline --fetch-retries=1` | 安裝 67 個套件 | 0 |
| `npx tsc -b`（`apps/admin`） | 無錯誤 | 0 |
| `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 5 通過，0 跳過 | 0 |
| `npm run build --prefix apps/admin` | tsc 與 Vite 通過，207 個模組 | 0 |
| `node --test apps/admin/tests/foundation.test.mjs` | 95 通過，0 跳過 | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/aml_cft/` | 54 通過（含本卡新增 4 例） | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_aml.py` | 4 通過 | 0 |

### 推送缺件（本輪未解除）

- `git push origin claude2/ux5-aml-dev`（含 dry-run）持續回 `fatal: could not read Username for 'https://github.com': No such device or address`；本 worker session 無 GitHub 推送憑證，與前兩輪喚醒的紀錄一致。
- 依 task brief 指示：不讀取、更換或補設憑證，不重複嘗試推送；本機已完成之改動（含合併與本輪驗證）維持於分支 `claude2/ux5-aml-dev` 本機提交，尚未可供 `handoff` 鎖定候選，待 Supervisor／平台提供推送管道後再行確認同一 SHA。

`python3 scripts/validate_contracts.py` 本次 `NOT_RUN`：本機 venv 缺 `openapi_spec_validator`（`requirements-dev.txt` 項目之一，未安裝）。本卡未改 `api/openapi.yaml`、`events/registry.json` 或任何 API 契約，純屬前端畫面行為修正，故未另行安裝依賴補跑；留待整合者在有該套件的環境核對。

</details>
