# UX5-PEOPLE-DEV-3｜同分頁整頁重載後查核人員異動與工作交接

合併後接回 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 的 UC-19-A/B/C、UC-21-A/B，對應 S19.1–3、S21.1 的結果未知、交接與恢復。僅處理現有 `#/admin/access` 上的人員命令。原卡、原候選及外部驗收均保留。

## 版本與修前重現

- 工作分支 `codex/ux5-people-dev-3` 從指定的 `7c449ec1ecfb033e6c41e6a62f3547ffa99de4eb` 快轉到 `origin/dev` 的 `be411aefd0caebd9e9190c992f819bed572ead8b`。修前重現提交 `378de672f28e1c5f0e6cd9eaebed5010b1282ddf` 只新增 [掛載測試](ux5-document-reload-recovery.test.mjs)。
- 產品和測試 head 為 `c99814349534344d384fb695a751682a9b484f1a`。後續本證據文件的提交為交審候選，完整 SHA 記於 PR 本文與本卡 handoff 的 `CANDIDATE_SHA`。下列修正均為 owner 自測定位，本次尚無前輪獨審退修。
- 正式路徑為 `src/main.tsx` → `App.useDevIdentity`／`authorizedFetch` → `screens/operations.tsx` 的 `AccessScreen` → [PeopleWorkbench.tsx](../../../apps/admin/src/features/people/PeopleWorkbench.tsx) → [api.ts](../../../apps/admin/src/features/people/api.ts)。變更僅限這兩個 People 來源檔、掛載測試和本檔。沿用既有表單、按鈕及 `StatePanel`，無共用 App、screens、shell、視覺樣式變更。

在修前重現提交執行下表 A、B。A 退出 0，B 退出 1，3 例皆在 POST 計數得到 `2 !== 1`。以 jsdom 載入 Vite 建置的正式 App，透過原表單操作。合成 HTTP 收到 POST 後模擬回應中斷。看到「結果未知」後觸發 pagehide，僅帶出同分頁 sessionStorage 字串、關閉舊 window，以新 JSDOM 重新執行整個 bundle。新文件讀到舊快照，若仍可操作就再填同樣輸入並送出。以下為當次實收，兩次本文逐字相同，路徑均以 `/api/v1/people` 開頭。計數只代表前端請求，不推定伺服器執行次數。

| 操作及 POST 路徑 | If-Match | 第一把鍵 | 重載後第二把鍵 | 修前 → 修後 POST |
| --- | --- | --- | --- | --- |
| 提案 `/staff/00000000-0000-4000-8000-000000000003/changes` | `"3"` | `people:73bf2c68-358e-4d73-8aee-bea3a3a3a9d2` | `people:d7a9ea9e-cedd-4fa0-890d-57f3f9c4137c` | 2 → 1 |
| 異人核准 `/changes/00000000-0000-4000-8000-000000000004/decision` | `"1"` | `people:95c2c339-fcb6-4899-a071-f82217214ee4` | `people:f1670c64-745c-4fc4-a56b-1f4fc5c963cd` | 2 → 1 |
| 改派 `/work-items/00000000-0000-4000-8000-000000000008/actions` | `"1"` | `people:963067c3-fb7a-451b-9d0d-914d1dbff224` | `people:32925b62-55c0-44b1-b781-cd09813e4f15` | 2 → 1 |

依上表順序的三份原始 JSON 本文如下。

```jsonl
{"kind":"transfer","effective_at":"2026-12-15T00:00:00.000Z","details":{"roles":["analyst"]},"reason":"合成原理由","evidence_id":"00000000-0000-4000-8000-000000000009"}
{"decision":"approve","reason":"合成原理由"}
{"action":"assign","assignee_id":"00000000-0000-4000-8000-000000000003","reason":"合成原理由","evidence_id":"00000000-0000-4000-8000-000000000009"}
```

## 修復與驗收對照

| 觸發情境或驗收項 | 正式依據及修正 | 修前 → 修後實測 | 證據與邊界 |
| --- | --- | --- | --- |
| 全頁重載、異動與核決互斥、改派與迴避互斥 | `StaffDetail.propose/review`、`WorkRow.submit` 一律進 `usePeopleCommand.submit`，先同步鎖定、寫入 `envelope`，再呼叫 `peopleRequest`。按租戶、actor、人員或報告版本 ID 隔離 | 上述 3 例修前全敗，`715cfcd2d537b18f635cde9138d2a7b840e76752` 重跑 3/3 通過。新文件顯示同一鍵與版次，分頁內本文逐字相符。退回保留空白，迴避不變成改派 | B、C。寫入失敗 0 POST，損壞記錄不能另送。只保存送出時間、鍵、本文、身分與核對所需的目標及版本欄位。表單草稿、顯示名稱、角色、授權字串、完整沿革、回應與錯誤文字不寫入 |
| 身分切換、撤權、雙向過期名冊 | `peopleSession`、`usePeopleQuery`、`verifyIdentity` 在每次成功讀取後重查不快取的合成身分名冊。授權標記、human actor、選項、角色須唯一且相符，並核對租戶 | `715cfcd2` 的 C 為 27 過、1 敗，已按送出卻在立即切人時因額外非同步等待得到 0 POST。`838babb6c0d1b226282064959785ab7638480ab3` 讓已授權表單同步保存及派送，B+C 的 `--test-name-pattern='switch identity|same-turn|new document'` 退出 0，8 過 | B、C、E、F。403、延遲、選單同名不同 actor、同 actor 不同租戶、兩方向的授權標記或角色錯配、重複對應均不消耗原命令。重新登入同人換憑證可重新查原 |
| 舊快照、同人多筆相似異動、他人歷史 | `restore`、`matchesOriginal`、`matchesChange`、`sameChange`、`matchesWork`。同文件及重載共用授權 GET，版本、關係及本文不一致時維持鎖定 | `30e43e0228c9a6de9d3e7d50775f3b45080c20d2` 所含 B 前 15 例通過。補測退回、迴避、名錄與明細版次雙向偏差，最終 B 全過 | B、C。查詢不產生 POST。成功只表示已核對相符沿革，無法歸屬時沒有以新版重送或捨棄未知命令的按鈕 |
| 文件卸載與原目標不可見 | `pagehide`、查詢的 AbortController、命令生命週期、`pendingResources`、`PeopleContent`、`QueryFailure`、`ResearchWork` | `762fe9a87971a233bb72378b863923b9480f1f5b` 的 B 以 `--test-name-pattern='pagehide|destroying|missing report|missing decision'` 退出 1，4 過 2 敗。缺工作誤示空清單，缺核決原件仍顯示舊鍵。另選 `staff selection` 退出 1，1 敗，缺人員未提示。`1822f8b99facdb6d1fd23c1edf2121028b0b454a` 以 B+C 選 `missing|staff selection|decision requires|switching staff|pagehide|destroying|ambiguous|recusal` 退出 0，15 過 | B、C。新文件缺原件只提示仍待查，其他人員獨立操作。名錄重排仍能回到原對象。遲到 POST、明細、名冊不能清除原命令 |
| 工作同版承辦與沿革矛盾 | `matchesWork` 在事件版次同時核對當前承辦。後續有改派時，仍依原事件版次查早先的迴避 | `1822f8b9` 產品套用 `c9981434` 測試，以 B 選 `mismatched current|credential reassignment|return and recusal|stale directory` 退出 1，3 過 1 敗，錯承辦誤解鎖。修後 B+C 加選 `recusal|ambiguous history` 退出 0，8 過 | B、C、E。後續版次本身不構成先前操作的證據 |
| 同候選獨審、CI 與合併 | 由本卡 PR 與 candidate lifecycle 核對完整 SHA | 交 Claude 獨立審查，GitHub bus 記錄同候選 CI 與合併 | 交接時待驗，合併 SHA 另記。原卡的實機與外部驗收不變 |

## 契約與可證明範圍

- `apps/api/src/longhao_platform/http.py::dev_identities` 只在非正式合成環境提供頂層 `tenant_id`。App 只傳選中項，因此以同一 fetcher 重新取得名冊。缺租戶時，僅有研究讀權且授權取得非空、單一租戶的 `/people/work-items` 可補證。人員名錄與選單鍵無法單獨證明身分。人資單一角色在正常名冊下不讀研究工作。App 與核對名冊不一致時停止恢復。
- `apps/api/src/modules/people/{http,service,policy,repository}.py` 的 `get_staff`、`list_work` 由伺服器按目前 principal 授權。`GET /api/v1/people/staff/{staff_id}` 的提案沿革沒有逐筆人員版次，故保存既有異動 ID，要求人員版次恰加一、既有 ID 全在且只增加唯一新 ID，並核對本人、異動種類、生效時間、內容、理由及證據。核決檢查原異動 ID、人員、提出人、種類、證據、異動下一版、人員版次已推進、核決者、決定、時間與理由。工作清單則核對租戶、報告、原版加一的唯一事件、操作者、動作、前後承辦、證據與理由。
- 公開 GET 沒有命令鍵，無法區分其他視窗同人、同版、同目標且所有欄位完全相同的不同鍵。畫面只報「已查到相符的原筆紀錄」。提案已連續變更、缺原件、查不到或不能唯一歸屬時保留待查。此處無跨分頁鎖，清除分頁儲存或關閉分頁後不保證恢復。本文包括使用者送出的理由和必要的證據或資格參照 ID，分頁儲存不作為授權來源。
- `PeopleService._command` 和 `SQLitePeopleRepository.command` 依租戶、actor、操作與鍵查回執，摘要包含目標及本文，未納入 If-Match。未命中時 POST 可首度執行，故 UI 不重播。E 既有 HTTP 測試透過 FastAPI TestClient、合成身分與正式 SQLite repository 驗證原鍵回執、不同本文 409、另鍵舊版 412、撤權 403。既有 412 比較後由人決定套回或捨棄，未將已明確拒絕的草稿跨文件持久化。
- `api/openapi.yaml` 的 People 路徑、If-Match、Idempotency-Key、JSON 契約、事件與伺服器邏輯未改。無 schema／migration、資料回填或外部 adapter 變更。合成環境不驗正式 PG、IdP、實際撤權同步、實機 1440×900、公司資格／訓練／授權政策或供應商，仍由原卡追蹤。未啟動瀏覽器測試伺服器、開發伺服器或 Compose。

## 可重跑檢查

在工作樹根目錄，Node v22.23.5、Python 3.12.3。先執行 A 再執行 Node 測試。舊版定位可在對應提交的獨立副本執行，同一列的窄測使用 `node --test --test-reporter=spec --test-name-pattern='…'` 加對應測試路徑。下表不重複計入窄測及修前失敗數。

| 編號 | 命令 | 結果 |
| --- | --- | --- |
| A | `npm run build --prefix apps/admin` | 退出 0，TypeScript 及 Vite 成功，主 JS 超過 500 kB 警告 |
| B | `node --test --test-reporter=spec tests/modules/people/ux5-document-reload-recovery.test.mjs` | 退出 0，26 過 |
| C | `node --test --test-reporter=spec tests/modules/people/ux5-command-recovery.test.mjs` | 退出 0，28 過 |
| D | `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` | 退出 0，102 過 |
| E | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs tests/modules/people qa/test_ux_v4_people.py` | 退出 0，40 過 |
| F | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v5_foundation.py qa/test_ux_v4_shell.py qa/test_synthetic_identities.py` | 退出 0，56 過 |
| G | `PYTHONPATH=.:apps/api/src python3 scripts/validate_contracts.py` | 退出 0，14 模組、240 操作、406 schemas、64 事件、447 正例與 475 反例 |

B–F 合計 Node 156 過、Python 96 過，0 失敗、0 跳過。兩組 pytest 各有 1 個既有 Starlette TestClient／httpx 棄用警告。A–D 使用上述產品及測試 head 的檔案，E 在 `1822f8b9` 啟動，執行期間至 `c9981434` 只修改前端與 Node 案例，Python 與契約輸入相同。含本文件的候選檢查結果見 PR 及交接紀錄。
