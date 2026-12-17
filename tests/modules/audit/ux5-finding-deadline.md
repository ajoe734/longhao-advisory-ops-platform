# UX5-AUDIT-DEV-4 缺失原期限與獨立複查

合併後接回 [UX5-AUDIT 的 UC-20-C、S20.3](../../../project/ux-v5-execution.md#ux5-audit-稽核計畫抽樣查核底稿與缺失改善)。在 UI-32 `/audit/evidence` 展開「稽核計畫與改善」的缺失，或由責任人展開「我的缺失改善」，兩處都能看到原期限、目前狀態及歷史。原卡與其候選維持原狀。本卡初次交審，沒有前輪退修。

## 版本與範圍

- 分支 `codex/ux5-audit-dev-4`。開工 `git fetch origin` 後 HEAD、origin/dev 及指定基準均為 `be411aefd0caebd9e9190c992f819bed572ead8b`。狀態 CLI 的在辦範圍及已登記工作樹的四檔狀態均未見其他寫入者。未追蹤的管理端依賴連結未納入變更。
- 逐一執行 `git merge-base --is-ancestor <merge_sha> HEAD`，三次退出 0。核對的是合併提交，獨審候選另列如下。

| 前次增量 | 獨審候選 SHA | 已包含的合併 SHA |
| --- | --- | --- |
| [#139 讀取恢復](ux5-read-recovery.md) | `77cb64fbf796b92e55013382aa83c58475529c82` | `012205cb15a92459995740e787be8ac893ef917a` |
| [#152 證據隔離](ux5-evidence-isolation.md) | `fcf4c91d775b5cf0e5fa02215f6c0481909029a4` | `04d320747a56a1eeb82fc38d5c4c4c017d6692f5` |
| [#167 命令隔離](ux5-command-isolation.md) | `745c69d46e7d1ed0ea3af03ca45c53dea7182c8f` | `7c449ec1ecfb033e6c41e6a62f3547ffa99de4eb` |

| 階段 | 完整版本與結果 |
| --- | --- |
| 先重現 | `e5ee606c18fced0df191ff563e4a281446c469e0` 僅加測試，產品同基準。A 初版實跑 26，0 過、26 敗，退出 1 |
| 初修 | `6a715c08b5f17d52d9c2f8a416a66ade69014c28` 同組 A 26/26 過，`npm run typecheck --prefix apps/admin` 通過，退出 0 |
| 擴充負例 | 以最終 A 回放基準的 Plan.tsx，38 案均未滿足新斷言，退出 1。下方提供重跑命令 |
| 程式與測試 head | `156da2230f3a41c3a2a32a5d7ba52203800d6b49`，A–E 結果如下。其後僅加入本文件。含文件的候選完整 SHA 與複跑分母記在本卡 handoff 及 PR，合併 SHA 由候選流程另記 |

## 驗收與實際行為

[測試](ux5-finding-deadline.test.mjs) 以 Vite 建置正式 [AuditEvidenceWorkspace](../../../apps/admin/src/screens/audit.tsx)，React 在 jsdom 操作實際按鈕和 details。僅控制合成身分、HTTP 回應、時鐘和本機時區。以下編號使用單獨執行 A 的順序，1–19 是指定內稽，20–38 是責任人。

| 觸發與驗收項 | 基準重現 | 修正位置及驗證結果 |
| --- | --- | --- |
| 兩入口開啟已過期缺失，A 1、20 | UTC 2028-03-02 展開，僅見「待改善 · 改善期限 2028-02-29」 | [PlanDetail、FindingHistory](../../../apps/admin/src/features/audit/Plan.tsx) 與 [AssignmentPanel](../../../apps/admin/src/features/audit/Workbench.tsx) 共用同一個 [FindingDeadline](../../../apps/admin/src/features/audit/FindingDeadline.tsx)。兩處均顯示原日期一次、UTC、已逾期與待改善 |
| UTC 日界與本機時區，A 2–3、21–22 | 沒有期限狀態 | DeadlineStatus 依 UTC 日曆日比較。在 Asia/Taipei、America/Los_Angeles 從 02-28 23:59:59.999Z 跨入閏日，未到期轉為今日到期，持續到 02-29 最後一毫秒。03-01 00:00Z 才轉為已逾期。跨日共用一次計時更新，責任人草稿保留 |
| 提交、退回、再提交，A 4–6、23–25 | 已有狀態名稱及歷史，原期限是否已過無法判讀 | reviewStatus 保留原日期與逾期。02-28 提交仍待獨立複查，03-01 退回列原因且待責任人重新提交，再提交後保留前次退回並回到待複查。未將期限經過推定為提交遲延。各狀態核對兩種身分原有操作 |
| 結案，A 7、26 | 已有歷史，日期缺 UTC 及原期限標示 | closed 只顯示原期限與已結案，沒有現行逾期、待改善或表單。分別核對退回與結案的時間、人員、意見及對應提交 SHA-256 |
| 異常歷史或狀態，A 8–11、27–30 | 未揭示紀錄缺漏，未識別的決定原會落入退回分支 | 最新提交與最後複查用摘要比對。舊摘要、缺提交、缺複查、未知狀態或決定明示未知。已結案且無日期時仍保留結案事實 |
| 日期未知，A 12–19、31–38 | 空白或照印無效日期 | validDate 檢查完整日期及 UTC 轉回原值。缺值、null、空字串、非閏日、4 月 31 日、13 月、非定長字串、帶時間的值都顯示未知，無期限判定 |
| 唯讀、無展延與政策變更，A 全組、B–E | 既有命令及讀取流程可用 | 每案卸載後逐筆比對方法、路徑、次數，並將交給元件的完整資料與讀取前深拷貝比對。計畫入口僅 3 GET，責任人僅 1 GET，0 POST、0 資料異動。未增加展延或調整核定流程 |
| 候選交審與完整 CI | 本卡首次候選 | 交由 Claude 依正常佇列獨審，完整 hosted CI 與合併由既有流程按同一候選記錄。交接時仍待驗 |

## 資料及操作邊界

- [UI-32](../../../docs/10-ui-ux.md)、[元件契約](../../../design/component-contracts.md) 及 [tokens](../../../design/tokens.json) 沿用現有畫面與文字狀態，無新樣式或可編輯欄位。[AuditApi](../../../apps/admin/src/features/audit/api.ts) 依登入 fetcher 讀取。計畫入口依序讀取 `/api/v1/audit` 下的 `/events?limit=50`、`/workspace`、`/plans/{plan_id}`，責任人只讀取 `/workspace`。
- [OpenAPI](../../../api/openapi.yaml) 的 AuditPlanFinding、AuditAssignedFinding 共用 date 型別 due_on、state、submissions 和 reviews。[HTTP actor](../../../apps/api/src/modules/audit/http.py) 與 [AuditService](../../../apps/api/src/modules/audit/service.py) 依租戶、角色及 _assigned、_owns 限定資料，_owner_view 不提供底稿及建立者資料。_finding 以 UTC 當日為下限，_remediate 追加提交，_review 要求獨立人員及最新提交摘要。原期限不隨提交或退回改寫。
- 計畫仍依 allowed_actions 及 submitted 提供複查，責任人仍限 open、returned 提交。新增缺失原日期欄位、命令、授權、事件、儲存與 [SQL 提案](../../../database/proposals/ux-v4/audit/001_audit_plan.sql) 無變更。無 migration 或新增設定。回退只需還原本卡前端變更。

## 實跑命令與分母

工作樹根目錄，Node 22.23.5、npm 10.9.9、React 與 React DOM 19.3.1、jsdom 26.1.0、TypeScript 7.0.2、Vite 8.3.8、Python 3.12.3、pytest 9.2.0。B 與 D 合計 **107/107**，失敗、略過及取消皆 0。A 已含於 B，重跑與重現不重複計入。

| 代碼 | 命令 | 結果 |
| --- | --- | --- |
| A | `node --test tests/modules/audit/ux5-finding-deadline.test.mjs` | 38/38，退出 0。Node 提示 MockTimers 為實驗 API |
| B | `node --test tests/modules/audit/*.test.mjs` | 98/98，退出 0。讀取 15、證據 18、命令 27、期限 38 |
| C | `npm run build --prefix apps/admin` | tsc -b 及 Vite 成功，退出 0。主 JS 812.66 kB，超過 500 kB 警告 |
| D | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/audit/ qa/test_ux_v4_audit.py` | 9/9，退出 0。模組 4、QA 5，涵蓋權限、跨租戶、版本、冪等、獨立複查與 audit/outbox。Starlette TestClient 使用 httpx 的棄用警告 1 則 |
| E | `rg -n -e FindingHistory -e FindingDeadline -e due_on -e 改善期限 apps/admin/src/features/audit` 及 `git diff --check be411aefd0caebd9e9190c992f819bed572ead8b HEAD` | 均退出 0。兩個呼叫端、一處期限呈現，保留建立缺失的輸入與送出欄位 |

### 回放修正前的正式元件

以 git show 在 Vite 載入時替換原 Plan.tsx。其他產品檔同基準，舊元件沒有引用新增的 FindingDeadline。全程維持原工作樹。

```bash
(
  cd tests/modules/audit || exit 1
  export BASE=be411aefd0caebd9e9190c992f819bed572ead8b
  sed '/root, configFile: false/a\  plugins: [{ name: "audit-base", enforce: "pre", load(file) { if (file === join(root, "src/features/audit/Plan.tsx")) return require("node:child_process").execFileSync("git", ["show", process.env.BASE + ":apps/admin/src/features/audit/Plan.tsx"], { encoding: "utf8" }); } }],' ux5-finding-deadline.test.mjs | node --input-type=module
)
```

### 原卡接回與未驗項

D 使用行程內 TestClient、合成身分和測試儲存。未在 VM 啟動伺服器、瀏覽器或 Compose，未實跑 PostgreSQL、實機畫面或外部串接。完整母體與獨立抽樣、原證據缺口、展延核定、再發關聯、完整報告及 1440×900 繁中畫面仍由 UX5-AUDIT 接回，詳見[原差異表](ux5-read-recovery.md)。抽樣方法、改善期限等依核定計畫，維持 TBD。原卡的 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍需另取證據。
