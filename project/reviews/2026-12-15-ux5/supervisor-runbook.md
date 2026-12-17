# Supervisor／Auto Worker：UX v5 接回、派工與 E2E 驗收手冊

版本日期：2026-12-15（Asia/Taipei）。本手冊配合 [現況評估](README.md)、[派工參數包](dispatch-payloads.json)、[版本化任務清單](../../ux-v5-tasks.json) 與 [任務包目錄](../../ux-v5-workpackets/) 使用。

## 一、這次要接回的工作

保留既有 23 個 UX5 任務 ID、已合併工作與局部 DEV 卡；新增一個 `UX5-UAT-PREP`，合計 24 個版本化任務定義。新增卡負責先準備真實瀏覽器 runner、可重現的合成世界、證據格式與 CI 接線，不擁有 89 條業務子流程的實作責任。

`UX5-UAT-PREP.depends_on=[]`，可按已發布的介面準備測試，不等待全部功能完成。`UX5-UAT` 的最終驗收依賴保留原本 22 張功能卡，再加 PREP，必須是終局完成的依賴。不得把 PREP 的 runner 完成當成產品 E2E 全數通過。

本次提交是規劃與派工契約。**沒有匯入現場 task board、啟動 worker、變更既有 task 狀態或啟用新的 orchestrator release。** 現場狀態標記 `NOT_OBSERVED`；參數包標記 `NOT_IMPORTED`。Supervisor 在既有核定環境按本手冊接回後，才產生實際派工記錄。

## 二、先確認四個不同來源

| 來源 | 權威範圍 | 不可用來推定 |
|---|---|---|
| PR #123 的原始 UX v5 規格 | 原始工作流程、欄位、例外與恢復設計 | 產品已開發、測試已通過 |
| PR #121 的設計匯出與原 23 任務 | 已入庫的 UX v5 畫面與任務關係 | 現場已匯入或已完成 |
| 本次任務包、89-flow／60-screen ledger、7條整鏈 | 精確剩餘工作、驗收條件、工作歸屬 | 舊 PR 的部分成果被重寫或作廢 |
| 現場 `ai-status.json`、archive、精確 SHA 的 GitHub 證據 | 真正 owner/reviewer、生命週期、候選、CI、merge、acceptance | 未讀取的 Windows、外部 provider 或 production 狀態 |

`ai-status.json`、`.orchestrator/*` 和 runtime dashboard 檔案被 gitignore。GitHub 公開內容不能證明現場哪個 worker 正在運作。

PR #125 的 dependency-track 原始碼已合併；既有 Supervisor 可能仍使用較舊的 immutable release。核對 active source SHA、目前核定的 status CLI 與 canonical root，才使用其支援的命令。這份 UX 文件不授權更換 active release、重啟 Supervisor 或改 provider 設定。

## 三、一次接回，只新增真缺的任務

### 3.1 讀取與分類

Supervisor 使用現場已核定的 CLI，讓兩個 root 變數指向同一 canonical checkout：

```bash
ORCH_STATUS_ROOT="$UX5_CANONICAL_ROOT" AI_STATUS_ROOT="$UX5_CANONICAL_ROOT" \
  python3 "$UX5_APPROVED_STATUS_CLI" list --phase "UX v5"
ORCH_STATUS_ROOT="$UX5_CANONICAL_ROOT" AI_STATUS_ROOT="$UX5_CANONICAL_ROOT" \
  python3 "$UX5_APPROVED_STATUS_CLI" show UX5-PROFILE
```

逐一核對 24 個原定義及已存在的 DEV 卡。每張卡分類：

| 分類 | 條件 | 動作 |
|---|---|---|
| KEEP | in_progress、review、integrating、acceptance、done，或 archive 中已結案 | 保留角色、候選、審查、CI、merge、依賴、required_acceptance 及進度；新發現以任務包與既有 note 銜接 |
| ATTACH_PENDING_SPEC | backlog/todo、無 candidate、無 active/pending worker，且本次只是補文件引用 | 核對 live owner/reviewer 後，只附 task_spec_ref、planning_ref 與必要說明 |
| ADD_MISSING | live board 與 archive 都無此 ID | 使用完整參數包新增 |
| REVIEW_REQUIRED | 同名卡範圍不同、角色/依賴有衝突，或結果已宣告完成但缺證據 | 保留原狀，走既有 reviewer / Supervisor 釐清程序，不重置卡 |

在 live board 查無任務，仍須核對 `archived_task_ids` 和 `ai-task-archive.jsonl`。正常程式把某些缺席依賴當作已封存；派工前必須確認它真有完成記錄，不能讓拼錯 ID 或漏匯入的卡因此被跳過。

### 3.2 新建卡使用既有 CLI

既有 `config/seed_tasks.py` 只讀 `tools/development-orchestrator/config/project-tasks.json`，不會讀本次 v5 manifest；也沒傳完整 required_acceptance。**不要將它當成本次匯入器。**

本次 `dispatch-payloads.json` 是既有 CLI 的 argv/env 參數資料，Supervisor 讀取後以 structured argv/env 呼叫，不是聲稱另有 `--import-file` 命令。

每筆 ADD_MISSING 的原生格式：

```json
{
  "task_id": "UX5-PROFILE",
  "argv": ["assign", "UX5-PROFILE", "Codex", "Claude2", "網站資料核對、更正與客戶 360"],
  "env": {
    "AI_NAME": "Supervisor",
    "TASK_PHASE": "UX v5",
    "TASK_DEPENDS_ON": "UX5-FOUNDATION",
    "TASK_REQUIRED_ACCEPTANCE": "operational_acceptance_sha,ux_v5_acceptance_report",
    "TASK_CLASS": "implementation",
    "TASK_MUTATES_CANONICAL": "true",
    "TASK_METADATA_JSON": "{\"task_spec_ref\":\"project/ux-v5-workpackets/UX5-PROFILE.md\",\"planning_ref\":\"project/reviews/2026-12-15-ux5/README.md\",\"write_scopes\":[],\"acceptance\":[]}"
  },
  "apply_condition": "ADD_MISSING_ONLY",
  "execution_status": "NOT_IMPORTED"
}
```

上例為格式示意，空 scope/acceptance 必須由正式清單的完整內容替換；不能用空值建立實際工作。正式參數包的 `env` 每個值都是字串，尤其 `TASK_METADATA_JSON` 必須是一個 JSON **字串**。其內的 acceptance、write_scopes 則保留 JSON 陣列。

呼叫形式是：

```text
argv = ["python3", approved_status_cli_path] + payload.argv
env = approved_supervisor_environment
      + payload.env
      + {ORCH_STATUS_ROOT: canonical_root, AI_STATUS_ROOT: canonical_root}
```

不能把 `JSON.stringify(...)` 結果直接當作 shell escaping。不可把 payload 批次無條件重播到現有卡；`assign` 對既有 ID 會覆寫 owner、reviewer 與指定 metadata。

### 3.3 既有未開工卡只附文件

ATTACH_PENDING_SPEC 使用**現場** owner/reviewer，不用 manifest 的預排角色覆蓋。呼叫 `assign ID LIVE_OWNER LIVE_REVIEWER` 時，只傳：

```json
{
  "task_spec_ref": "project/ux-v5-workpackets/UX5-PROFILE.md",
  "planning_ref": "project/reviews/2026-12-15-ux5/README.md"
}
```

不帶 status、candidate、reviewed SHA、CI、merge、acceptance evidence、worker outcomes；不順便改 depends_on 或 required_acceptance。若需要把新 PREP 加到仍未開工的 UX5-UAT 依賴，單獨核對此明確變更並記錄前後差異；若 UAT 已在工作/驗收中，先由原 reviewer 接回新要求，不能用 assign 偷換其 contract。

原生 assign 沒有 create-only 或 expected-version 參數；它的單筆交易鎖不等於整個 read-check-assign 批次具有 CAS。接回操作由單一 Supervisor 協調，逐筆重讀後執行；第二次執行應全數 KEEP，新增數為零。現況有漂移則停止該筆，不覆寫另一個 worker 的成果。

### 3.4 接回結果必須可查

Supervisor 保存本次接回記錄：文件 commit SHA、執行時間、核定 CLI release SHA、canonical root 識別、24 張卡的 KEEP/ADD/ATTACH/REVIEW 分類與理由、新建卡的實際 ID、前後不變欄位檢查、無法接回的原因。此記錄不得含憑證、金鑰、私人路徑內容或原始客戶資料。

派工前檢查每個依賴存在、圖無循環、owner≠reviewer、packet 可讀、所有工作只限本 repo。輸入完成後由正常 ready dispatcher 處理；`supervisor_runtime.py --once` 不是 dry-run，不在本次文件審查時執行。

## 四、Supervisor 真正讀得到哪些欄位

| 欄位 | 放入位置 | 用途 |
|---|---|---|
| id / owner / reviewer / title | assign positional argv | 任務身分與異人審查 |
| phase | TASK_PHASE | 新建卡的階段 |
| depends_on | TASK_DEPENDS_ON | 保留原來的終局依賴語意 |
| artifacts | TASK_ARTIFACTS | 交付檔案與證據入口 |
| summary_zh | TASK_SUMMARY_ZH | 簡述本次剩餘工作與 partial PR |
| task_spec_ref | TASK_METADATA_JSON | worker 必讀的具體任務包 |
| planning_ref | TASK_METADATA_JSON | 這次進度評估與整合計畫 |
| write_scopes | TASK_METADATA_JSON | 允許改動的檔案範圍 |
| acceptance | TASK_METADATA_JSON 陣列 | 不經逗號切割的完整驗收條件 |
| task_class | TASK_CLASS=implementation | 實作卡顯式類別，PR125 使用時不可缺 |
| mutates_canonical | TASK_MUTATES_CANONICAL=true | 保留分支、候選、PR 與 merge 門檻 |
| required_acceptance | TASK_REQUIRED_ACCEPTANCE | 原有最終驗收證據鍵 |

`task_spec_ref`、`planning_ref`、`write_scopes`、`required_acceptance` 會進 generated task brief。flow/screen/gap/E2E 細節寫在 packet 及 ledger，再從上述引用引導 worker 讀取；不能假設 Supervisor 會自動理解新造的排程欄位。

## 五、已整合介面可先開發，完整驗收仍保留

PR #125 提供的實際命令是：

```bash
AI_NAME=Supervisor ORCH_STATUS_ROOT="$UX5_CANONICAL_ROOT" AI_STATUS_ROOT="$UX5_CANONICAL_ROOT" \
  python3 "$UX5_APPROVED_STATUS_CLI" dependency-track \
  "$UX5_TASK_ID" "$UX5_UPSTREAM_ID" development "$UX5_UPSTREAM_MERGE_SHA" \
  "工作包明定可依已整合介面開發，完整驗收仍等待上游結案"
```

只對工作包明確允許的**既有 dependency edge** 使用，且原生檢查必須全部通過：

1. 下游為 backlog/todo，無 candidate，`task_class=implementation`，有 required_acceptance，未被 waiting_for、human/manual/operator hold、external gate 等擋住。
2. 上游在 acceptance，candidate、generation、handoff、異人 reviewer approval receipt 同版；`candidate_sha=reviewed_sha=ci_sha`，CI success。
3. PR 與 CI URL 屬於同一 repo；merge 可從整合分支到達；`operational_acceptance_sha` 與上游 merge_sha 完全一致。
4. 綁定保留 source receipt，來源重開、候選或審查 generation 改變會使捷徑失效。
5. 下游只能先實作與審查；到 final acceptance 仍等待上游 done。無法取得真實證據就保持原依賴，不填假收據。
6. 必須由實際 Supervisor 在非 dispatched-worker 身分執行；worker 不得清除 ORCH_RUN_ID 或冒用 Supervisor。
7. 不可把 `dependency_tracks` 直接塞入 TASK_METADATA_JSON；原生程式會拒絕。不存在 `development_depends_on` 這個生效欄位。
8. `UX5-UAT`、release 與最後 E2E closure 依賴一律 terminal，禁止此捷徑。`UX5-UAT-PREP` 本來沒有依賴，不需造 edge 或套捷徑。

若開工前需恢復原 edge，用相同 merge SHA 與理由將 `development` 改為 `terminal`。不得透過移除原 depends_on 繞過 gate。

## 六、接回局部 DEV 卡，保持原卡的完整範圍

| 已知交付 | 接回原卡 | 接回重點 |
|---|---|---|
| PR #122 / UX5-FOUNDATION | UX5-FOUNDATION | 13項導覽、共用狀態、工作入口已merge；單卡瀏覽器及合併後驗收另讀真實收據 |
| PR #127 / UX5-PROFILE-DEV | UX5-PROFILE | 只承認已交付的核對摘要/版本比較/失聯保守處理；核對結論、持久化未結更正、通知receipt、技術子工作與完整UC仍需補 |
| PR #128 / UX5-RESEARCH-DEV | UX5-RESEARCH | 主要是UC06-B步驟3–5；UC07簽署、自動發布、跨程序恢復與Windows實測仍屬原卡 |
| PR #129 / UX5-MATCH-DEV | UX5-MATCH | 查詢原筆、版本衝突與避免重複命令是局部候選；權威receipt查詢、跨重整恢復、完整UC03仍保留 |

實際 merged/open、head與merge SHA 以派工當時 GitHub fresh read 為準。來源 PR 的自述測試與真實執行 logs 分開列。DEV 卡的完成不得自動關閉原 UX5 卡；不要新建另一份同功能卡、改名原卡或改造 helper_parent 來製造已完成依賴。

如果原卡已 acceptance/done，卻被實際 E2E 找到新缺失：依 candidate-lifecycle 的 request-acceptance-review 交原 reviewer 裁定；需要 source repair 才由 reviewer reopen，不由 owner 的 start/progress 偷重開。

## 七、平行工作的檔案責任

原 21 張領域卡都含 20 個相同共享 scopes；不能把這些列成每張卡各自獨占的檔案。worker 依 packet 的 owned paths 實作；共享變更交 steward 收斂相容 patch，其他工作繼續用已發布契約與合成 provider。

| 共享範圍 | 協調責任 | 必要交付 |
|---|---|---|
| OpenAPI、operation/schema catalog、事件與adapter ports | 契約 steward | request/response變更、相容性、fixtures、產生器 parity、受影響task |
| app/http、RBAC、identity、共用projection | 平台/後端 steward | 授權與tenant、命令版本與idempotency、回執查詢、真實資料owner |
| App、screens/registry、shell/tokens/共用元件 | UI steward / FOUNDATION | 精確入口與舊深連結相容、共用state介面、焦點/尺寸驗證 |
| migrations、跨域FK | Data steward | proposal與既有編號協調、遷移及回退證據 |
| Playwright/runner、same-world fixture、CI與跨域E2E | UX5-UAT-PREP及QA/build steward | 可啟動環境、合成provider、結果收據、禁用silent skip、整合測試入口 |
| ledger與最終整合驗收 | UX5-UAT | 檢查89flows/60screens的證據，不替功能owner代補全部產品 |

一份共享檔同時有多個 patch 時，anchor commit 宣告改哪個 slice、與哪個 PR 相容。保留已推送歷史；不可reset、force-push、rebase或覆蓋另一worker分支。

## 八、每個 Auto Worker 的固定交付順序

1. 讀自己的 generated task brief、packet、精確 flow/screen ledger 及被引用的 PR123/PR121 設計，核對最新 dev 和既有 partial PR。
2. 交差異表：已符合且有證據／需修改／缺／外部待對接。已符合者沿用；不因 v5 名稱重寫 v4 已完成功能。
3. 於 task branch 建 anchor；領域 UI 走正常產品入口，後端做真正授權、版本、冪等與稽核；不以隱藏按鈕、fixture或硬編碼假成功代替。
4. 同時完成正常、例外、退回、恢復；未知結果查原筆，412需重讀比較再判斷，權限撤回清敏感資料，離開與重整的未結狀態依packet測試。
5. 跑 packet 的 scoped 測試與瀏覽器情境。記錄角色、尺寸、fixture世界、provider類型、request/aggregate版本與副作用數量；不得用JSDOM/API PASS冒充真瀏覽器PASS。
6. 推送 final candidate；用原生 handoff鎖 CANDIDATE_SHA/BRANCH；交異人 reviewer 同 SHA。候選改動必須重新審查與 CI。
7. GitHub bus 記錄 matching PR head的CI與merge；worker不得自己merge或手寫成功狀態。
8. 在該任務的 merge SHA 完成 operational acceptance，補必需證據；整合SHA的全域驗收由UX5-UAT另列。
9. 只有所有 required_acceptance 齊備並且相依條件完成，原生流程才推導 done。遇外部/政策阻擋明確記錄，其他可做部分繼續。

## 九、怎樣記錄驗收才可結案

生命週期保持：

`backlog/todo → in_progress → review → integrating → acceptance → done`

既有必要鍵 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 不刪除。前者必須與該卡 merge_sha完全相同；後者必須指向可讀、不可變且涵蓋 packet 的實際報告。來源程式只檢查鍵非空與指定SHA一致，不會替 reviewer 解讀89flow是否通過。

每份報告至少列：

- task/packet/design版本與base/candidate/review/merge SHA；
- 每條flow和screen的正常、例外、退回、恢復／角色隔離／尺寸／鍵盤結果；
- 觸發→UI操作→API命令→後端狀態→回執/稽核/交付/金額的實際對應；
- 同一fixture世界、資料/授權來源、版本、時點、受測provider是真或fake；
- 命令、退出碼、測試引擎與瀏覽器版本、環境、trace/截圖/log/hash；
- 實際副作用與預期數量、未知結果重查不重複、拒絕與恢復後一致性；
- PASS、FAIL、BLOCKED、NOT_RUN 分列；缺口與責任task；不把缺證據標PASS。

原生紀錄方式：

```text
actual owner/reviewer/Supervisor identity
ACCEPTANCE_EVIDENCE_JSON = {
  "operational_acceptance_sha": "<this task's verified merge SHA>",
  "ux_v5_acceptance_report": "<immutable report reference>"
}
ai_status.py record-acceptance <TASK-ID> <verified evidence summary>
```

只有真的通過才填完整報告鍵。中間報告有FAIL/BLOCKED時保留卡在acceptance，不以「已有報告URL」結案。

### 最終 E2E gate

UX5-UAT以同一可重現世界及同一整合SHA驗證7條跨域鏈，並回收89flow、60screen的逐條證據。PREP完成、單個模組測試、PR合併、部分Windows截圖都不足以取代此gate。

本庫fake-provider E2E、真DB/重啟/跨程序恢復、外部sandbox provider contract、正式營運readiness分別報告。外部NOT_CONNECTED不抹成PASS；也不要求worker修改Pantheon、LegendFlow或Agora/Servant。這次規劃不把任何待核定公司參數、正式金流、真客戶通知或production啟用列為已授權自動操作。

## 十、原生實作依據

以下原始碼在查核基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a` 可核對：

- [seed_tasks.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tools/development-orchestrator/config/seed_tasks.py)：固定seed來源與metadata傳法。
- [ai_status.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tools/development-orchestrator/bin/ai_status.py)：assign、show、dependency-track、handoff與record-acceptance的原生協議。
- [dispatch_policy.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tools/development-orchestrator/control_plane/domain/dispatch_policy.py)：development receipt、readiness與最終邊界。
- [common.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tools/development-orchestrator/common.py)：canonical root與worker brief欄位。
- [candidate lifecycle](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tools/development-orchestrator/skills/candidate-lifecycle.md)：精確候選、審查、接受與重開。
- [PR #125](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/125)：可先實作的依賴與完整驗收隔離。
- [orchestrator README](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tools/development-orchestrator/README.md)：immutable release啟用界線。
