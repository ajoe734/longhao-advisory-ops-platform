# UX5-AML-DEV AML 正式案件入口的查原失敗與未知命令安全恢復

本卡接回 [UX5-AML](../../../project/ux-v5-execution.md#ux5-aml-aml-例外比對edd-與受限申報) 的 S17.1、S17.2 操作列。入口為 `#/aml/cases/:id`（UI-10），由 `apps/admin/src/screens/index.ts` 掛載正式 `AmlCaseScreen`。依據為 [UC_17](../../../docs/ux-v5/text/UC_17.txt)、[S17.1](../../../docs/ux-v5/text/S17_1.txt)、[S17.2](../../../docs/ux-v5/text/S17_2.txt)、[S17.3](../../../docs/ux-v5/text/S17_3.txt) 與 [States §2.2](../../../docs/ux-v5/text/States.txt) 的「外部處理中」「結果未知」「恢復完成」狀態。本卡只處理「原命令已提交但回應遺失」之後，查原重讀失敗或回舊版本時的安全恢復；**UC-17 全流程、EDD、申報、1440×900 繁中瀏覽器驗收及正式政策核定仍由母卡保留**。

## Codex2 接續修正與驗證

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
