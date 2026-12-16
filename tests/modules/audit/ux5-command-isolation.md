# UX5-AUDIT-DEV-3 稽核命令回應與工作上下文

合併後接回 [UX5-AUDIT](../../../project/ux-v5-execution.md#ux5-audit-稽核計畫抽樣查核底稿與缺失改善) 的 UI-32 `/audit/evidence` →「稽核計畫與改善」，涵蓋 S20.1 計畫與選樣、S20.2 底稿、S20.3 改善與報告的既有命令入口。原卡、原候選與外部驗收未變更。本卡首次交審，無前輪退修。

## 版本與實跑

- 分支 `codex/ux5-audit-dev-3`。開工 fetch 後 HEAD 與 origin/dev 均為 `83d22cd81be1013c218af01b257b07d2c4ac71a1`。`git merge-base --is-ancestor` 分別核對 `012205cb15a92459995740e787be8ac893ef917a`、`04d320747a56a1eeb82fc38d5c4c4c017d6692f5`，均退出 0。
- 交接前 fetch 見 dev 前進至 `06571e81779426472cdacbd6914db5b62f373e25`，新增 #159 僅涉及 AML。當時遠端工作分支與本機一致，尚無 PR、候選或 CI，保留已推送歷史及上述共同基準。
- [測試](ux5-command-isolation.test.mjs) 由 Vite 建置正式 AuditWorkbench 與 AuditApi，再以 React 在 jsdom 操作。只控制合成 HTTP 回應的 Promise。卸載案例另包裝、轉呼真正的 React setter 和表單 reset 計次。以下各輪皆 0 略過、0 取消。

| 階段 | 完整 SHA | 命令和結果 |
| --- | --- | --- |
| 先加核定重現，產品同基準 | `7a9a133d17b464d22eab331e83e2bb2e1cf953c2` | A 實跑 13，7 過、6 敗，退出 1 |
| 補新增、選樣、改善及通知，產品同基準 | `acbdb7242d49144d1cf36291ddfb39d466cc4c30` | A 實跑 25，11 過、14 敗，退出 1 |
| 統一檢查回應 | `49f3328481d1c699fee67c329eadad72608520cd` | 同組 A 25/25 過，B 58/58 過，C 建置通過，D 9/9 過，均退出 0 |
| 最終 27 案回放修前 | `83d22cd81be1013c218af01b257b07d2c4ac71a1` | 下方回放命令，11 過、16 敗，退出 1。失敗為 1–3、5、10、13–19、24–27 |
| 程式與測試 head | `9ca8715dcd3a86a8d964b312847317f626419f93` | A–E 如下。其後只加本表，候選完整 SHA 及其複跑分母見 PR 與本卡 handoff 的 `CANDIDATE_SHA`，合併 SHA 另計 |

## 觸發情境與驗收

案號依 A 執行順序。案例 1 先讀甲，再從「核定期間與主體」送出甲的 POST，保留回應。選乙，完成乙的 GET，填入「目前草稿」，確認選取、標題、查核目的和草稿後才放行甲。案例 6 同步驟改為傳輸失敗。兩者都允許伺服器已經核定，回甲後以原 GET 讀到核定依據。

| 觸發情境 | 基準實測 | 修正與結果 | 證據 |
| --- | --- | --- | --- |
| 甲未回就選乙、換工作區頁、乙再回甲 | 成功把乙改選為甲，第二頁失去選取，重返甲後新草稿消失。失敗原已無可見影響 | Action 只接受原表單及該次上下文，保留目前選取、草稿與通知，不觸發額外請求。乙先完成自己的核定時也保留乙的成功通知 | A 1–3、6–8、25 |
| 換 API 後選同 ID、卸載 | 新身分畫面原已隔離。卸載後成功仍寫 8 次、reset 1 次，失敗仍寫 2 次 | 沿用 AuditSession 身分鍵，表單 ref 卸載即失效。兩種結果寫入與 reset 皆 0 次，新身分無舊資料或請求 | A 4、5、9、10 |
| 新增表單仍掛載時選乙、核定中開啟新增、開關後再回同一表單、關閉後重建 | 舊成功搶選或清除草稿，失敗顯示舊錯誤 | CommandView 與版本變更時更新表單序號。舊回應不能改成新操作的結果。仍掛載的原表單在 POST 結束前維持鎖定，結束只解除自身等待。重新載入可 GET 核對 | A 14、15、18、19、26、27 |
| 改善換頁、選樣換來源頁 | 舊成功誤報已改善，或把新選樣理由重設為空。失敗原已無可見影響 | AssignmentPanel 和 SourceSelection 都經同一 Action 檢查。新頁缺失、來源、輸入及通知不變 | A 16、17、20、21 |
| 回傳其他計畫或缺失 | 誤選另一計畫、清空原改善說明 | PlanDetail.saveMatchingPlan 比對計畫 ID，AssignmentPanel 比對回執的 plan_id、缺失 ID。錯配保留輸入、顯示 alert，不發成功通知或重查 | A 13、24 |
| 原上下文成功、失敗與明確重試 | 原有成功、待決去重、保留冪等鍵可用 | 核定連續觸發只送一筆，成功更新原物件。僅新增成功選取新計畫並關閉新增表單。改善成功僅刷新清單。傳輸失敗保留草稿，手動重試沿用同鍵，412 提示重讀 | A 11、12、22、23 |
| 稽核回歸與交付 | 前兩張開發卡保留讀取與取證測試 | 本機 B–E 通過。Claude2 同 SHA 獨審、完整 hosted CI 與正常合併由候選流程記錄 | 交接時待驗，不沿用其他 SHA 的結果 |

## 呼叫鏈與契約

[App](../../../apps/admin/src/App.tsx) 依身分建立 authorizedFetch，[AuditPlanScreen](../../../apps/admin/src/screens/audit.tsx) 依 fetcher 建立 [AuditApi](../../../apps/admin/src/features/audit/api.ts)。[Workbench.tsx](../../../apps/admin/src/features/audit/Workbench.tsx) 的 select 在選取、切頁、重載時更新 detailTick。CommandView 同時傳遞新增表單的開關狀態。[forms.tsx](../../../apps/admin/src/features/audit/forms.tsx) 的 Action.run 保留 busy、版本和欄位指紋，等 submit 回應後才核對原表單與序號，再通知 onSaved、重設欄位或顯示錯誤。離開畫面不取消 POST，也不推定交易失敗。

E 搜尋確認 9 個 Action 入口。[Plan.tsx](../../../apps/admin/src/features/audit/Plan.tsx) 的新增、選樣及 PlanDetail 的核定、封存、底稿、缺失、複查、報告，加上 AssignmentPanel 改善，submit 均只回傳命令 Promise。既有計畫經 saveMatchingPlan 轉呼 savedPlan，只有使用者選取與有效的 createdPlan 呼叫 setSelected。沒有第二條命令路徑。

A 比對每批請求的完整方法、路徑、筆數及 POST JSON。前綴 `/api/v1/audit`，核定 `/plans/{plan_id}/approval`、選樣 `/plans/{plan_id}/samples`、改善 `/plans/{plan_id}/findings/{finding_id}/remediation` 各帶有雙引號的 If-Match 版本 1、2、6。新增 `/plans` 不傳 If-Match。四種命令均核對 `uc20:<UUID v4>` 的 Idempotency-Key。封存、底稿、缺失、複查、報告另由 D 跑正式 HTTP 流程，未逐一做延遲 UI 模擬。

[HTTP actor、mutate](../../../apps/api/src/modules/audit/http.py) 和 [AuditService](../../../apps/api/src/modules/audit/service.py) 依租戶、角色、_assigned、_owns、check_access 和 expected_version 決定存取及命令，前端仍依 allowed_actions 或 open／returned 指派顯示。沿用 [OpenAPI](../../../api/openapi.yaml) 的 AuditPlanDetail、AuditFindingReceipt，未修改授權、事件、API、儲存或 [資料表提案](../../../database/proposals/ux-v4/audit/001_audit_plan.sql)。無 migration 或新增設定，回退只需還原本卡前端變更，已提交命令仍須查原紀錄。

## 命令與分母

隔離工作樹使用既有管理端依賴連結，Node 22.23.5、npm 10.9.9、React／React DOM 19.3.1、jsdom 26.1.0、Vite 8.3.8、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。從工作樹根目錄執行，C 在 D 之前以涵蓋已建置的管理端入口。

| 代碼 | 命令 | 程式與測試 head 結果 |
| --- | --- | --- |
| A | `node --test tests/modules/audit/ux5-command-isolation.test.mjs` | 27/27 過，退出 0，已含於 B |
| B | `node --test tests/modules/audit/*.test.mjs` | 60/60 過，退出 0。命令 27、取證 18、讀取 15 |
| C | `npm run build --prefix apps/admin` | tsc -b、Vite 通過，退出 0。主 JS 799.72 kB，超過 500 kB 警告 |
| D | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/audit/ qa/test_ux_v4_audit.py` | 9/9 過，退出 0。模組 4、QA 5，含越權、跨租戶、冪等、版本衝突與 audit/outbox。Starlette TestClient 使用 httpx 的棄用警告 1 則 |
| E | 下方回呼搜尋及差異檢查 | 均退出 0，結果見呼叫鏈 |

B、D 合計 69/69 過，0 失敗、0 略過。A、修前回放及複跑均不重複計數。

```bash
rg -n 'savedPlan|saveMatchingPlan|onSave|onSaved|submit|setSelected\(|element\.reset\(' apps/admin/src/features/audit/{Workbench,Plan,forms}.tsx
git diff --check 83d22cd81be1013c218af01b257b07d2c4ac71a1 HEAD
```

### 同組回放修前版

只在 Vite 載入時以 git show 讀取基準的三個元件，測試和 API 保持不動。修後執行 A。

```bash
(
  cd tests/modules/audit || exit 1
  export REV=83d22cd81be1013c218af01b257b07d2c4ac71a1
  sed '/root, configFile: false/a\  plugins: [{ name: "audit-replay", enforce: "pre", load(file) { for (const name of ["Workbench", "Plan", "forms"]) { const path = "src/features/audit/" + name + ".tsx"; if (file === join(root, path)) return require("node:child_process").execFileSync("git", ["show", process.env.REV + ":apps/admin/" + path], { encoding: "utf8" }); } } }],' ux5-command-isolation.test.mjs | node --input-type=module
)
```

## 驗收界線

沿用 [UI-32](../../../docs/10-ui-ux.md)、[元件契約](../../../design/component-contracts.md) 和 [tokens](../../../design/tokens.json)，沒有新增畫面或樣式。jsdom 無法核驗實機排版。D 使用行程內 TestClient、合成身分與測試儲存。本機未啟服務、瀏覽器、PostgreSQL 或外部串接，未變更外部專案。完整母體、獨立抽樣與補樣、展延、再發、結果未知與恢復及 1440×900 繁中實機驗收仍由 UX5-AUDIT 接回，相關差異見[原讀取驗收表](ux5-read-recovery.md)及[取證驗收表](ux5-evidence-isolation.md)。政策與期限依公司核定，維持 TBD。
