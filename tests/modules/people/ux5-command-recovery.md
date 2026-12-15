# UX5-PEOPLE-DEV 人員命令查原與版本隔離

本次開發接回 **UX5-PEOPLE**。由 `#/admin/access` 的 `screens/operations.tsx` → `AccessScreen` → `PeopleWorkbench` 進入。UC-19-A/B 與 UC-21-A/B 的異動、資格、訓練、職權及離職沿用 S19.1、S19.2、S21.1 的人員表單。UC-19-C 在 S19.3 的受限申報、核決及研究迴避／改派也走這個入口。此卡只處理已掛載命令的送出、查原、版本與身分隔離。母卡與原候選未動。

## 版本及檔案

- 分支 `codex/ux5-people-dev`。派工時及實際分支點 `origin/dev` 為 `1b83e503bc39a4fc10c958fd936747ad94381d8d`。後續 fetch 核對到 `50897a607ff2e60ae6b64144ca58a85c1c1bdfca`，差異僅為排程器，保留已推送歷史。
- 修前重現 `cf96f10e5053ba2d9b8a7a49ce8ee8225e609edf` 僅加入掛載測試。首輪修正 `3cc78c9e6bd103e521b82adb6cd6783b32631c06`。擴充測試 `5dc5bd8f3648035d9c6b919565e19b2185572e3f`。歸屬及撤權修正 `61d5efc579e3bfa3d50fac71d95980842d0f4222`。
- 產品及測試 head `ae9c34205764abdde602c8561f3b1b241ee8b34b`。後續僅增加本證據檔，完整候選 SHA 與同版本重跑結果見 PR 本文和本卡 handoff 的 `CANDIDATE_SHA`。以上各步是作者自測定位，無前輪退修。獨立審查交 Claude，完整 CI、合併與驗收依候選紀錄。
- 修改範圍為 `apps/admin/src/features/people/PeopleWorkbench.tsx`、`apps/admin/src/features/people/api.ts` 及同目錄證據組 [掛載測試](ux5-command-recovery.test.mjs)、[HTTP 測試](test_ux5_command_recovery.py)、本檔。未改 App、共用畫面、樣式、權限矩陣、API 產生器或伺服器。

## 逐項實測

下表的 Node 與 HTTP 指文末命令。Node 從建置後的 App 開啟原路由，在 jsdom 操作原生表單、按鈕、身分選單，只替換 fetch，控制提交後斷線、延遲與讀取結果。HTTP 用原 FastAPI TestClient、合成身分與證據、M07 報告及 SQLitePeopleRepository，查詢時不取用首個 POST 的本文。

| 觸發及驗收項 | 正式依據與修改 | 修前反例 → 修後結果 | 限制 |
| --- | --- | --- | --- |
| 人員異動或研究改派已受理，回應遺失後改理由、換版，或同一事件輪送兩次 | `StaffDetail.propose`、`ResearchWork` 下的 `WorkRow.submit`、`usePeopleCommand` | 修前 Node 6 例全敗，兩個入口的三種情境各實收 2 個 POST。首輪 6 例全過，各僅 1 個 POST。測試修正了多選框勾選方式，直接核對送出職務、時間、URL、授權、鍵與 If-Match。 | 同步鎖按人員或報告版本 ID 生效，不阻擋其他人員／報告。 |
| 原身分、資源、版本、本文、證據與鍵 | `peopleSession`、`target`、`Attempt`、`peopleRequest` | 舊版用 path/body 指紋換鍵，元件卸載即遺失。現於送出前保存精確 JSON、原欄位、證據、操作人、路徑、版次與鍵。Node 驗證切人再返回、同身分換頁及重掛仍鎖定。 | 只留當次 App 登入記憶體，不持久化命令、憑證或敏感草稿。重新登入或整頁重開無跨工作階段回執功能。 |
| 授權查原，排除他人同判定、無關新版及查詢失敗 | `matchesOriginal`、`matchesChange`、`matchesWork`、`CommandStatus` | 原本顯示可重送。現僅由授權 GET 查詢，503、舊版、無原筆、錯證據、他人同結果、錯承辦、錯異動及未核對的 2xx 都不顯示成功。核准與退回同輪亦只送一次。符合者才顯示「已查到相符的原筆紀錄」。 | GET 沒有命令鍵欄位，能比對的範圍見下。 |
| 412 保留草稿及明示套回 | `StatePanel` 的 changed、`useDraftForm`、`canDecide`、最新 allowed_changes、allowed_actions 及 eligible_assignees | 原版只提示重載。Node 驗證舊讀取、503 保持鎖定，新版比較後才能選擇套回或捨棄。套回不送命令，保留有效輸入，重新確認證據及決定，另行送出才建立新鍵並帶新版。422 無假成功。失去權限、承辦不合格或核決已完成不能套回。 | 核決比對異動版次，提案比對人員版次，改派比對待辦版次。 |
| 身分切換、撤權、資料歸屬 | `PeopleContent`、`usePeopleQuery`、`validView`、`restrict` | 在 5dc5bd8 加跑錯人、錯租戶、401 與異常 2xx 四例，前三例分別暴露錯認結果、顯示錯租戶、名錄殘留。61d5efc 的六例專測通過。Node 另驗 403、404、缺沿革、附件／POST／GET 遲到。 | App 依身分建立授權 fetcher。人員 GET 由伺服器隔離租戶，研究另核對當次登入讀到的 tenant_id。 |
| 同頁兩件研究，一件待查一件成功 | `CommandFeedback`、`WorkRow` | 61d5efc 專測發現成功提示在清單頂端，無法對應個別列。ae9c342 僅在已確認列顯示回執，原列保持待查。 | 另一份研究的成功無法解鎖本筆。 |
| 原鍵重播與正式回歸 | `apps/api/src/modules/people/{http,service,repository,inputs,policy}.py` 的正式 People 路徑 | HTTP 兩例檢查提案、核決、改派與迴避各只新增一筆不可變命令事件。重播回原結果和 ETag，後續核決／迴避未被覆蓋。改本文 409、另鍵舊版 412、越權 403。離職後原查詢與原鍵重播都拒絕。 | 重播僅在合成 HTTP 測試中操作，不提供 UI 重送。無 schema 或 migration 異動，未驗正式 PG、外部供應商。 |

## 查原的契約限制

- 人員使用 `GET /api/v1/people/staff/{staff_id}`。提案的沿革沒有逐筆人員版次，只接受原版加一、既有 ID 都在且只多出一筆，並核對本人提出、對象、種類、生效時點、內容、理由及證據。後續多次異動無法唯一定位時維持待查。核決另核對原異動 ID、下一異動版、原提出人及證據、核決人、結果、核決時間有值與理由。
- 研究使用 `GET /api/v1/people/work-items`。同租戶及報告須有原版加一的唯一事件，操作人、動作、前後承辦、證據與理由都相符。即使後來另有改派，仍能對到先前的迴避。
- `people_command` 的冪等回執以租戶、操作者、操作及鍵區分。既有摘要含資源與本文，沒有 If-Match。UI 保存原版、不重送。公開 GET 無法證明相同身分在其他視窗以不同鍵送出完全相同內容的鍵歸屬。查原文案只陳述沿革相符，不推定外部撤權已完成或正式政策已生效。

## 可重現命令與結果

工作樹根目錄，Node 22.23.5、Python 3.12.3。修前可於上述 cf96f10 的獨立副本執行安裝、建置與 Node 專項，退出 1，6 失敗。其後的附加定位案例可在各列標示的產品版本套用對應後一版測試檔，以 `--test-name-pattern='wrong staff|wrong tenant|denied POST|unverified 2xx'` 或 `--test-name-pattern='confirmed second report'` 選取。

| 命令 | 本機結果 |
| --- | --- |
| `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false --prefer-offline` | 退出 0，67 個套件，未改 lockfile |
| `npm run build --prefix apps/admin` | 退出 0，TypeScript 與 Vite 建置成功，主 JS 超過 500 kB 警告 |
| `node --test --test-reporter=spec tests/modules/people/ux5-command-recovery.test.mjs` | 退出 0，28 通過 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs tests/modules/people/test_ux5_command_recovery.py` | 退出 0，2 通過 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v4_people.py` | 退出 0，12 通過 |
| `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` | 退出 0，95 通過 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v5_foundation.py::test_staff_home_and_authoritative_read_boundaries qa/test_ux_v4_shell.py::test_normal_empty_response_and_unauthorized_staff_boundary qa/test_synthetic_identities.py` | 退出 0，25 通過 |

上述通過案例均無跳過。pytest 有既存的 Starlette TestClient／httpx 棄用警告。VM 未啟動開發、預覽、瀏覽器測試伺服器或 Compose。母卡保留完整資格、代理、訓練補證與缺口、受限申報、到離職與實際撤權、1440×900 繁中瀏覽器及外部驗收，另需核定制度與正式環境設定。此處無現場權限、外部系統或真實人員異動。
