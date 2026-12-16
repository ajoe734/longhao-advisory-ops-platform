# UX5-AML-DEV-2　正式案件動作的受限證據與原命令恢復

[UX5-AML](../../../project/ux-v5-execution.md#ux5-aml-aml-例外比對edd-與受限申報) 合併後接回 UI-10 `#/aml/cases/:id` 的 S17.1／S17.2 操作區，涵蓋 REQ-M04-005 的明確引用與 [UX5-AML-DEV](ux5-case-recovery.md) 恢復回歸。母卡候選、政策、申報與其他 UC-17 驗收維持原狀。

## 交接與版本

- 起點為 Claude2 的 `f1743143ba612f8836b95780d97fdbc6db18b9af`，父提交 `7c449ec1ecfb033e6c41e6a62f3547ffa99de4eb`。原作者的實作、測試及當時的驗證紀錄可由該提交查閱。交接只見本次 Codex worker，舊分支未掛載，沒有舊工作樹或 stash 待救回，沒有已鎖候選、遠端任務頭或 PR。
- 指定隔離工作樹 `codex/ux5-aml-dev-2` 已在 `origin/dev` 的 `be411aefd0caebd9e9190c992f819bed572ead8b`，含 `06571e81779426472cdacbd6914db5b62f373e25`。正常合併原分支為 `c8a0ca92f907392c588816582aef70d8bba2329e`，再執行 `git merge origin/dev` 已同步。兩版在本卡八檔逐檔 `git diff --exit-code` 均相同。保留作者與兩側歷史，普通推送至原分支 `claude2/ux5-aml-dev-2`。
- 本輪產品與測試版本為 `9bede0fa0de2d73649698b2d3f9302ad738d3fbe`。後續只更新本文件，最終完整 SHA 以本卡 handoff、PR head 與遠端分支核對。獨審由 Claude 執行，完整 CI、合併與母卡驗收依各自記錄判定。

## 正式入口重現

Node 22.23.5，Vite 記憶體打包 `src/main.tsx`，jsdom 操作 App → AmlCaseScreen → AmlCaseDetail。只模擬 HTTP 邊界，所有資料為合成 fixture。先在上述 dev，再於合併版及本輪產品版對照。兩角色各掛載一次，輸入 `synthetic_probe`，零候選時按調查或解除。下表計數為每次掛載的 POST 次數。

| 入口 | dev 資產／案件 | 合併版及本輪資產／案件 | dev 實際案件本文 |
| --- | --- | --- | --- |
| 承辦送出調查作業 | 1／1 | 0／0 | `{"action":"record_investigation","reason_code":"synthetic_probe","restricted_note_asset_id":"synthetic-probe"}` |
| 主管核定解除 | 1／1 | 0／0 | `{"decision":"approve","risk_level":"standard","reason_code":"synthetic_probe","restricted_evidence_ids":["synthetic-probe"]}` |

兩次修前 `/internal/platform/world/assets` 本文均為 `{"label":"AML 合成作業證據","classification":"aml_restricted"}`，後接 `/api/v1/aml/cases/case-1/actions` 或 `/decision`。以下觀察命令在各版本根目錄執行，每版 2 次觀察、exit 0。修後零 POST 另有專項斷言。重跑舊版可用 `git archive <SHA> apps/admin tests/modules/aml_cft` 解至隔離目錄，沿用同一份 admin 依賴，從本分支取得原作者測試前段。

```bash
(git show f1743143ba612f8836b95780d97fdbc6db18b9af:tests/modules/aml_cft/ux5-evidence-selection.test.mjs | sed '/^test("/,$d'; cat <<'JS'
for (const as of ["officer", "supervisor"]) test(as, async t => {
 const item = baseCase("case-1",as==="officer" ? {} : {state:"escalated",allowed_actions:["decide_aml_case"]});
 const ui = await mount(t, req => req.method === "GET" ? Response.json(item) :
   req.url.endsWith("/world/assets") ? Response.json({asset_id:"synthetic-probe"}) : problem(422), {as});
 await until(() => ui.find("input"));
 ui.fillReason("synthetic_probe");
 await delay(20);
 const btn = ui.button(as==="officer" ? "送出調查作業" : "核定解除");
 btn.click();
 if (!btn.disabled) await until(()=>ui.posts().length);
 await delay(50);
 console.log(as, ui.assetPosts().length, ui.posts().length, ui.requests.filter(r=>r.method==="POST").map(r=>[r.url,r.body]));
});
JS
) | (cd tests/modules/aml_cft && node --input-type=module)
```

## 逐項修復與回歸

下表的路徑以 `apps/admin/src/features/aml_cft/` 及 `tests/modules/aml_cft/` 為根。除上述 dev 重現外，本輪發現來自 owner 的正式入口回歸，尚待獨立審查。命令及執行版本見下一節。

| 觸發情境與驗收 | 正式路徑和改動 | 對照結果與案例 |
| --- | --- | --- |
| 沒有證據、填了理由但沒有勾選 | `AmlWorkbench.tsx` 的表單與三個核決按鈕，`Screens.tsx` 的 `act` 二次檢查 | 原先自造資產，現有空狀態與停用控制。兩套 App 測試每次掛載均檢查零資產請求。變更調查用途清空原選取，直接提交表單也不能繞過。 |
| 多來源、重複、失效或孤立的引用 | `EvidenceSelection.tsx` 的 `availableEvidence`、`evidenceCandidates`、`canCite` 核對本案當次引用及非空受限預覽。顯示來源與 ID，調查單選，核決依勾選順序複選。`styles.css` 新規則使用共用 tokens | 原版混入 4 筆無法核對者且可勾第 51 筆。修後僅有篩檢、歷史筆記、引用各 1 筆，核決上限 50，取消一筆後才能再選。專項 `only cited`、`50-reference`、`explicitly`。 |
| 412 或相同版本的授權／預覽更新 | `AmlCaseDetail` 的 `useEvidenceSelection` 將選取綁定本次明細。`checkedCase` 比較版本，`authorityFor` 與 `canReplay` 核對整組引用 | 412 要求重讀、比較及確認後重選。原版撤掉預覽仍能引用，修後少一筆就不能重播，後續離線也無法回復權限。撤權、完整重新授權與舊版回讀由 `same-version`、`revoked before stale read` 等覆蓋。 |
| 503、回執失聯、切案返回 | `Screens.tsx` 的 `submit`、`reread`、`CaseCommand` 及 `memory.recovery` | 原先首送失聯就能重送。現先查原，切案重掛也先 GET。鎖住新送，查原不自動發 POST。原鍵、URL、If-Match、身分及逐字本文相同，包括多選次序、原風險和理由。保留既有未撤權時查原失敗或讀到舊版的原鍵回執查詢與版本下限。 |
| 首送或重送回 422 `evidence_not_found` | `submit` 的 `missingEvidence`，`ux5-case-recovery.test.mjs` 的兩角色 422 案例 | 原重送仍可再送。修後移除表單及原授權。首送明確拒絕後須重讀重選，重送拒絕時保留待查原鍵，待完整資料及證據重新可用才可重送。 |
| 撤權、跨身分／租戶、遲到結果 | `checkedCase` 核對案件、租戶、申請與客戶。`reread` 及 `submit` 拒用卸載後回應。App 既有身分及路徑重掛隔離 | 原同案號換申請或客戶會呈現異案證據，現拒絕並隱藏重送。跨租戶同案、主管切承辦後舊查詢晚到均無舊表單或原命令。TestClient 以真實已登記的 fixture 證據和原鍵跨角色 403、切租戶 422，變更多選順序 409，同身分原本文回執重播成功且只寫一次。 |
| 既有恢復回歸、獨審及 CI | `ux5-case-recovery.test.mjs` 的 `baseCase` 提供同案引用、預覽及篩檢，DOM 明確選取。移除僅適用舊上傳流程的 4 例，保留 174 例並驗零上傳 | 全數通過。獨審及完整 CI 由同一正式候選另行記錄，未計入本機通過數。 |

## 可重跑命令與實測結果

- `747693a8333af2f3893d4eee370db4777897b282` 沿用原作者產品碼，執行下表選取專項加 `--test-reporter=spec`，9 過、6 敗、0 略過，exit 1。失敗為首送未查原、來源、50 筆上限、撤預覽、換申請與換客戶。選取修正版 `878c9da7e9d7ae78447e318f29151777d2195600` 用 `--test-name-pattern='only cited|50-reference|no restricted|explicitly|confirming a newer'` 跑 7 過。恢復修正版 `7e95eb03551a19b01289d20316e8917b9a1c452d` 通過選取 15 與恢復 174 例。初次型別檢查偵測可能缺少索引值，改成逐筆核對原引用後通過。
- `7d934c19d1792ae50838667403554a7c988543c1` 在選取專項用 `--test-name-pattern='new investigation purpose|route remount|evidence rejection'`，2 過、1 敗、0 略過，exit 1。重送收到 422 後仍顯示重送按鈕。本輪產品版再跑兩套 App 測試，用同一 pattern 加 `|422 before receipt`，5 過、0 敗、0 略過，exit 0。
- Python 3.12.3、pytest 9.2.0，使用共用 venv。Python 整套開始於 `70aa18d7c10ae57c7193a1e9daa3c8970e18969c`，至本輪產品版 Python 檔無變更。專項 7 例已包含在 66 例內。兩次各有 OpenTelemetry 和 Starlette TestClient 棄用警告。

| 命令 | 通過／失敗／略過或建置結果 | exit |
| --- | --- | --- |
| `node --test tests/modules/aml_cft/ux5-evidence-selection.test.mjs` | 18／0／0 | 0 |
| `node --test tests/modules/aml_cft/ux5-case-recovery.test.mjs` | 174／0／0 | 0 |
| `npm run typecheck --prefix apps/admin` | tsc -b 通過 | 0 |
| `npm run build --prefix apps/admin` | 208 模組，主檔 814.35 kB，Vite 超過 500 kB 警告 | 0 |
| `node --test apps/admin/tests/foundation.test.mjs` | 102／0／0 | 0 |
| `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src "$AI_STATUS_ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider --import-mode=importlib -o pythonpath=tests/modules/aml_cft tests/modules/aml_cft/test_ux5_evidence_selection.py` | 7／0／0 | 0 |
| `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src "$AI_STATUS_ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider --import-mode=importlib -o pythonpath=tests/modules/aml_cft tests/modules/aml_cft/ qa/test_ux_v4_aml.py` | 66／0／0 | 0 |
| `git diff --check origin/dev...HEAD` | 通過 | 0 |

`git grep -n -E 'attachSyntheticEvidence|EVIDENCE_UPLOAD_FAILED|AML 合成作業證據|world/assets' HEAD -- apps/admin/src/features/aml_cft` 無符合項，exit 1。搜尋 `AmlCaseDetail|addCaseAction\(|decideCase\(`，正式呼叫端僅 `Screens.tsx`，經 `FetchM04Api` 原路徑送出。

## 契約及未驗項

- OpenAPI 3.1.0、API 1.0.0 的 `AmlActionRequest.restricted_note_asset_id` 與 `AmlDecisionRequest.restricted_evidence_ids`（1–50）沿用既有欄位。未改共用 shell、screens、權限、API、`aml.case_changed` 1.0.0、DB 或 `aml.case_action`，無 migration。
- `AmlCftService._case_detail` 從本案引用取得受限預覽，合成 M04 plugin 僅對 `aml_restricted` 提供內容。前端以此為可用依據，無預覽的歷史 ID 僅供查閱。現行 GET 沒有逐筆用途許可或資產搜尋，POST 的 `evidence.exists` 核對租戶內存在性，無法單靠此確認個別資產的核決用途。實際用途由授權人核對，缺口留給母卡和契約負責人，沒有自行擴權。
- 待查命令只在同一 App 工作階段的記憶體中保留，涵蓋查原、重讀及站內切案重掛。整頁關閉或硬重新整理後沒有跨文件持久保存。沒有把受限本文寫入瀏覽器儲存。
- TestClient 走正式 API 與 service，使用合成身分、provider 和記憶體 repository。PG、實機 1440×900、完整 UC-17、外部申報與 BIZ-AML-01 政策核定未驗。未啟動服務、瀏覽器或 Compose，未修改外部專案。
