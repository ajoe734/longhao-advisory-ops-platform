# UX5-AML-DEV-2 AML 正式案件動作綁定明確受限證據並保留恢復本文

本卡是 [UX5-AML](../../../project/ux-v5-execution.md#ux5-aml-aml-例外比對edd-與受限申報) 的獨立可驗證開發分支，接回點為
`#/aml/cases/:id`（UI-10）正式 `AmlCaseScreen`／`AmlCaseDetail`。原卡 UX5-AML 與其候選未被本卡修改，
完整 UC-17、EDD、申報與母卡畫面驗收仍由原卡保留；本卡也不變更 [UX5-AML-DEV](ux5-case-recovery.md) 既有的查原／未知結果恢復機制，
只在其之上補上「明確受限證據選取」這一層契約。

## 重現（修前）

正式 `AmlCaseScreen` 的 `act()`（`apps/admin/src/features/aml_cft/Screens.tsx`）在使用者填完理由、按下
「送出調查作業」或任一核決按鈕後，無條件呼叫 `shell/runtime.ts` 的 `attachSyntheticEvidence(fetcher, "AML 合成作業證據", "aml_restricted")`，
對 `/internal/platform/world/assets` 發出一次 POST，取得一筆全新合成資產，再把該資產 id 分別放進
`add_aml_case_action` 的 `restricted_note_asset_id` 或 `decide_aml_case` 的 `restricted_evidence_ids`。
承辦或主管看不到、也不能選擇任何既有受限證據（既有 `screenings[].result_asset_id`、`evidence_previews`、
`actions[].note_asset_id`）——每次動作都會新造一筆與案件實際調查來源無關的證據，等同把「有無正式核決依據」
這個判斷完全交給前端自動生成，而非使用者明確核對來源、用途與當前授權後指定。

## 修正

- 新增 `apps/admin/src/features/aml_cft/EvidenceSelection.tsx`：`evidenceCandidates(item)` 由當次
  `AmlCaseInvestigation` 的 `screenings[].result_asset_id`、`actions[].note_asset_id`、`evidence_previews[].asset_id`
  去重組成候選清單（只讀，不發任何網路請求）；`EvidenceSelection` 元件以 radio（調查，單選對應
  `restricted_note_asset_id`）或 checkbox（核決，複選對應 `restricted_evidence_ids`）呈現每筆候選的來源
  （篩檢結果／先前處理紀錄／已引用受限證據）與明細，候選為空時顯示「目前沒有可引用的受限證據」且不渲染任何輸入控制項。
- `apps/admin/src/features/aml_cft/AmlWorkbench.tsx` 的 `AmlCaseDetail` 在調查表單與核決區塊各掛一個
  `EvidenceSelection`；`onInvestigate`／`onReview` 回呼新增 `noteAssetId`／`evidenceIds` 參數，未選取時對應的
  送出／核定／退回按鈕維持 `disabled`。
- `apps/admin/src/features/aml_cft/Screens.tsx` 移除 `attachSyntheticEvidence` 匯入、呼叫與其失敗處理分支（含
  `EVIDENCE_UPLOAD_FAILED_*` 判斷）。`act()` 改為接收呼叫端已選的證據，若調查缺 `noteAssetId`、或核決的
  `evidenceIds` 為空陣列，直接 `return`，不建立 `CaseCommand`、不送任何案件命令、也不新增合成資產。
  既有 `CaseCommand`、`matchesReceipt`、`canReplay`、待查命令保存（`memory.recovery`／`remember()`）與
  `AmlCaseScreen` 的 412 比較、撤權清除授權、跨案跨身分隔離機制完全不變：送出時的完整 `body`（含使用者當次
  選取的證據）被 `command.send` 閉包捕捉，之後「重送原請求」只會重播同一把鍵與同一份本文，不會因使用者在
  查原期間改動了目前表單的勾選而重新組出不同內容。

## 範圍邊界

- 未修改共用 `apps/admin/src/shell/runtime.ts`（`attachSyntheticEvidence` 仍供其他畫面合成上傳使用，不在本卡範圍）、
  `apps/admin/src/screens/`、`api/openapi.yaml` 或任何後端程式（`apps/api/**`）。後端既有的
  `self.evidence.exists(tenant_id, asset_id)` 租戶範圍檢查、`AmlActionRequest`／`AmlDecisionRequest` 必填欄位
  （`restricted_note_asset_id` 必填、`restricted_evidence_ids` 核決至少 1 筆）維持原樣，前端只是不再繞過使用者
  自行生成憑證。
- 既有受限證據讀取契約（`AmlCaseInvestigation.screenings`／`evidence_previews`／`actions`）已足以支撐本卡候選清單；
  未發現需要擴權或新增讀取端點的缺口。

## 逐項驗證

| 驗收項 | 正式路徑與修正位置 | 修前重現 → 修後結果 | 命令與結果 |
| --- | --- | --- | --- |
| 正式調查與核決由使用者明確指定可用受限證據 | `EvidenceSelection.tsx` 的 `evidenceCandidates`／`EvidenceSelection`；`AmlWorkbench.tsx` 的 `AmlCaseDetail` | 修前：按鈕可用即自動送出合成證據，使用者看不到任何候選。修後：候選以 radio／checkbox 呈現來源與明細，未勾選前送出／核定按鈕停用 | `ux5-evidence-selection.test.mjs`：「explicitly selecting one of several candidates…」「a decision can explicitly cite multiple…」通過 |
| 缺證據時不送案件命令且不自造合成作業證據 | `Screens.tsx` 的 `act()` 早期 `return`；已移除 `attachSyntheticEvidence` 呼叫 | 修前：零候選仍會造出一筆合成證據並送出命令。修後：零候選時按鈕停用，程式層另有 `!evidence`／`!evidence.length` 守門，點擊無效 | `ux5-evidence-selection.test.mjs`：「an investigation form with no restricted evidence candidate…」「a decision form with no restricted evidence candidate…」斷言 `posts().length===0` 且 `assetPosts().length===0`，通過 |
| 未知結果恢復保持原鍵與完整原本文 | `Screens.tsx` 既有 `CaseCommand`／`remember()`／`submit(retry)`，未改動 | 候選清單或表單勾選在查原期間可能改變，但重送僅重播原 `command.send` 閉包鎖住的本文與鍵 | `ux5-evidence-selection.test.mjs`：「a 503 after an investigation submit keeps the result unknown; retry resends the exact originally selected evidence」通過；`ux5-case-recovery.test.mjs` 全部 174 例（含既有未知結果恢復矩陣）通過 |
| 撤權及跨身分與跨租戶不能恢復舊證據或舊命令 | `Screens.tsx` 既有身分／位置重掛與 `memory.authority` 收緊；後端 `AmlCftService` 的 tenant 範圍 `evidence.exists` 檢查 | 身分切換後表單與選取狀態一律隨元件 remount 重置，不帶到另一身分的命令中；後端對不存在於本租戶證據庫的資產一律拒絕 | `ux5-evidence-selection.test.mjs`：「switching identity clears an unsent evidence selection…」通過；`test_ux5_evidence_selection.py`：`test_an_evidence_id_outside_this_tenants_store_is_rejected_and_nothing_is_recorded`、`test_decision_rejects_an_evidence_id_outside_this_tenants_store_even_with_valid_supervisor_authority`、`test_missing_required_evidence_fields_are_rejected_and_record_nothing` 通過 |
| 既有案件恢復回歸通過並完成同候選獨審與 CI | `tests/modules/aml_cft/ux5-case-recovery.test.mjs` 改為從 fixture（`baseCase` 預設一筆篩檢來源證據 `evidence-1`）提供候選，`mount()` 的 `fillReason` 內嵌 `selectEvidence()`；移除依賴 `attachSyntheticEvidence` HTTP 呼叫語意的三個既有測試（合成上傳失敗重試、`upload` 拒絕兩例、晚到上傳取消） | 修前（沿用舊產品碼對照）：174 例中 170 例因表單從未送出而失敗（零候選、零命令）。修後：174 例全過，含受限預覽、412 比較、重載、撤權、跨案跨身分隔離矩陣 | 見下方命令表 |

## 執行命令與結果

於本任務隔離 worktree `claude2/ux5-aml-dev-2`（base `origin/dev` 7c449ec，含 06571e8），Node 22、Python 3.12，
使用既有合成平台 venv（`/tmp/claude2-ux5-decision-dev-venv`）。全部零跳過。

| 命令 | 結果 | exit |
| --- | --- | --- |
| `cd apps/admin && npm run typecheck` | `tsc -b` 無輸出即通過 | 0 |
| `npm run build --prefix apps/admin` | 208 模組，`dist` 主檔 809.26 kB（超過 500 kB 警告門檻，既有警告，非本卡新增） | 0 |
| `node --test tests/modules/aml_cft/ux5-evidence-selection.test.mjs` | 7 過、0 敗 | 0 |
| `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 174 過、0 敗（含第一輪僅改production code、未改測試時的基準對照：170/178 敗，證明新守門生效） | 0 |
| `node --test apps/admin/tests/foundation.test.mjs` | 102 過、0 敗 | 0 |
| `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src /tmp/claude2-ux5-decision-dev-venv/bin/python -m pytest -q -p no:cacheprovider --import-mode=importlib -o pythonpath=tests/modules/aml_cft tests/modules/aml_cft/test_ux5_evidence_selection.py` | 5 過、0 敗 | 0 |
| 同前綴，路徑改為 `tests/modules/aml_cft/ qa/test_ux_v4_aml.py`（含新專項與既有 `test_ux5_case_recovery.py`） | 64 過、0 敗，一則 `starlette.testclient` 棄用警告（既有，非本卡新增） | 0 |

## 未驗項與限制

- PG、實機瀏覽器（1440×900 繁中）及外部申報驗收未跑；VM 依指示未啟動開發伺服器或瀏覽器測試。
- 本卡不含真實申報內容、不核定公司政策；完整 UC-17 流程與母卡 UI-10 畫面最終驗收仍由 UX5-AML 母卡保留。
- 未新增或變更任何讀取端點；若未來需要「候選不足」以外的受限證據瀏覽/搜尋能力，應回原卡或另立任務評估，
  本卡刻意不自行擴權。

新候選完整 SHA、已推送分支與 PR 參考見本卡 handoff；交 Codex 同 SHA 獨審與 GitHub bus CI。
