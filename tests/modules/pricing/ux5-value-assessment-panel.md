# UX5-PRICING-DEV-8｜S13.2 內部價值評估明細

首輪新增元件，基準沒有此面板，無相鄰退修或舊缺陷重現。接回 [UX5-PRICING W02，UC-13-B 步驟 1、3、4](../../../project/ux-v5-workpackets/UX5-PRICING.md)。原卡、原候選與外部驗收未變更。

## 版本與責任

- 在 Supervisor 原生隔離工作樹執行 start 後，以 show、list 讀回 in_progress、Codex2、Antigravity。核對執行租約 worker `codex-20261221T080150Z-5c78f9d4` 為 running、codex2、created_worktree，PID 3203196 的 cwd 與分支 `codex2/ux5-pricing-dev-8` 相符。Git 預設作者為 Claude2，本卡逐次以 git -c 指定 Codex2 作者和提交者。
- git fetch origin 後 HEAD 與 origin/dev 均為 `2730a11cf12bb520bf14ed604cb1e2854e2649f2`，git merge-base --is-ancestor 該基準 HEAD 退出 0。程式與測試 head `e26f5e7d3b70a1930a052aa40e55f3695abd2fbd`，其後只加本文。含本文的完整候選 SHA 由本卡 handoff 及 PR head 記錄。請 Antigravity 先核作者、原生獨立准入，再核同 SHA 差異與 CI。
- 僅新增 [ValueAssessmentPanel.tsx](../../../apps/admin/src/features/pricing/ValueAssessmentPanel.tsx)、[assessmentView.ts](../../../apps/admin/src/features/pricing/assessmentView.ts)、[掛載測試](ux5-value-assessment-panel.test.mjs) 和本文。沿用 StatePanel、panel、語義清單與長字串換行。無 API、事件、命令、儲存、migration 或回填，移除四檔可回退。未改 screens、registry、ProgressPanel、後端或外部專案。

## 宿主接回條件

WORKSPACE_NAVIGATION 的 crm → /crm/worklists（UI-19）列有 S13.2，目前沒有正式呼叫端。母卡從原機會提供 AssessmentHost，allowed 取自伺服器授權，caseId 綁案件，identityScope 綁租戶、主體、工作階段。變更權限、資料版本或需重新取件須更新 revision，撤權立即傳 false 或卸載。read 函式換參照不代表新授權。每次讀取由服務端重新授權並確認歸屬，401/403 或隱藏資源回 denied，無來源回 unknown，暫時失敗回 failed。authorized 須回傳相符三欄、來源版本及已授權結果。拒絕後無重試或舊快照。

結果沿用 [Assessment](../../../apps/api/src/modules/pricing/assessment.py) 的 asdict 欄位，Decimal 用 format(d, "f")，時點用含時區 ISO，來源版本由宿主另給。這是局部介面，未新增端點。參照 [成本定義](ux5-value-assessment.md) 與 [精度修正](ux5-assessment-precision.md)。Evidence 僅含來源、用途、時點，未提供客戶績效值。政策版本不證明核准。本頁僅處理未核定的 internal_simulation。真實需求、歷史費用、來源版本、用途治理和核定流程由母卡接入。

## 驗收與結果

| 情境 | 實作與正式行為 | 本機驗證 |
|---|---|---|
| 原案與提案 | Scenario 顯示同期半開區間、幣別、固定費、機率、假設、分攤依據、五類成本與來源 | A 的 read-only scenarios 驗 TWD、1000／1200、已加權 0.000000、下降及無表單或命令 |
| 精度 | assessmentView 僅驗字串與符號，不計算貢獻 | A 的 last decimal digit 比對 Python 原值、負 10⁻¹²⁶ 末位與零差額 |
| 缺值、來源與政策 | Details 分開呈現用途、來源品質、時點、版本、未知實績和未核定政策 | A 的 gaps 驗缺類、缺額、用途受限、投資池、無來源與空結果 |
| 失敗與拒絕 | Request 只重試讀取，範圍換鍵卸載並中止，晚到結果丟棄 | A 的 failure、case、identity、incompatible 驗載入、例外遮蔽、換案、換身分、撤權、拒絕後重繪、錯配回覆、期間幣別及非法數字 |
| 獨立審查與整合 | B、C 本機回歸通過 | 同候選原生准入、review、hosted CI、merge 尚待 lifecycle |

在上述程式 head 以 Node v22.23.5、Python 3.12.3、pytest 9.2.0、TypeScript 7.0.2 執行。A、B、C、git diff --check origin/dev...HEAD 皆退出 0。

~~~sh
export PYTHONPATH=.:apps/api/src
# A
node --test tests/modules/pricing/*.test.mjs
# B
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing
# C
(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null)
~~~

A 共 60 過、0 敗、0 略（新增 7，既有 53）。Python 子行程呼叫正式 assess，使用既有合成 fixture，Vite 記憶體建置、React/JSDOM 掛載正式 TSX，模擬宿主讀取。B 共 179 過、0 敗、32 略、1 警告。略過項需要 hosted disposable PostgreSQL 16+ 雙連線。測試環境有 Starlette TestClient 棄用提示。C 無診斷。

VM 未啟動伺服器、瀏覽器或資料庫。正式掛載、權威資料、窄版、200% 縮放、鍵盤與讀屏、瀏覽器及完整外部驗收留在母卡，合成測試不代表已接通。
