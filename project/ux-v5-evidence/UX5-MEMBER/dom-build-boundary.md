# UX5-MEMBER-DEV-3 會員 DOM 測試的 React DOM 建置邊界

接回 [UX5-MEMBER](../../ux-v5-execution.md#ux5-member-會員專屬組合授權與執行結果) 的 UC-09-C 撤回授權及 UC-10-B 本人回報回歸。沿用 [#163](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/163) 的[會員測試](../../../tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs)。本次沒有改動 DEV-2 [#179](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/179) 的 outcomes、產品程式、API、資料庫、相依套件或 CI。

## 觸發條件與修正

`test.before` 以 Vite 建置兩個 ES 模組入口。前 38 例能載入會員畫面，從第 39 例 `PR131 late list resend denial clears remounted detail and retains report` 起，47 例都在 `mountApp` 第 1667 行匯入 `app.js` 時拋出 `Calling require for "react"`。錯誤發生在渲染前。

`App.tsx` 靜態載入 `SCREENS`，經 `suitabilityMatching.tsx` 和 `MatchingScreen.tsx` 載入 [ClarificationDrawer.tsx](../../../apps/admin/src/features/matching/ClarificationDrawer.tsx#L2) 的 `createPortal`。原建置將 CommonJS 的 `react-dom` 打進 ES 模組，內部仍要用 `require("react")` 載入外部的 React。第 201 行只在 `rolldownOptions.external` 的 `react`、`react/jsx-runtime` 之後加上 `react-dom`，讓 Node 從 admin 的相依套件解析它。測試原有的 `createRequire` 與 `react-dom/client` 保持不變。

## 版本與實跑證據

- 修前為開工時的 `origin/dev` 和本地 HEAD `1a76a03465e084ac821163e8a2211bd7ff3fa3ee`，測試 blob `db44608aa861952a15963f5130fc7495d239dfeb`。
- 修後程式提交 `2e176b67434754ad6d55277df21f759d022e6199`，測試 blob `64bd04ad48b013e3cebb50b2c5034c4d82865178`。後續只加本文件，完整候選 SHA 依本卡 handoff 及 PR head 核對。
- 兩版均用 Node 22.23.5、npm 10.9.9、React 與 React DOM 19.3.1、jsdom 26.1.0、Vite 8.3.8、Rolldown 1.2.19。沿用工作樹預置的 `apps/admin/node_modules`。jsdom 掛載實際元件，身分與 HTTP 回應為合成資料。

| 驗收項 | 位置與檢查 | 修前 | 修後 | 限制 |
| --- | --- | --- | --- | --- |
| 原版匯入失敗 | 會員檔原命令，`mountApp` | 85 例，38 通過、47 失敗、0 略過，退出 1 | 同一第 39 例及後續案例全過 | 47 筆錯誤均指向相同載入路徑 |
| 建置與斷言 | `test.before`，比對兩版測試 diff 與 TAP 的 `# Subtest:` 行 | 只外置兩個 React 入口 | 只變更一行，85 個案例名稱與順序相同，比對退出 0 | 未更換 runner、過濾案例或修改斷言 |
| 會員完整回歸 | `EntitlementsScreen`、`WorkspaceDetail`、`WithdrawalPanel` | 如上 | 85 通過、0 失敗、0 略過、0 待辦，退出 0 | 含本人撤回、切換身分、401/403/404 拒讀、412 鎖版及原請求重送 |
| admin 建置與 [ux5-uat.dom](../../../.github/workflows/ci.yml#L117) | 下列 build、完整 Node 命令及三項 TAP 檢查 | 本地修前只跑會員檔 | 建置退出 0，DOM 1,005 通過、0 失敗、0 略過、0 待辦，檢查均退出 0 | Vite 提示壓縮後有 JS 區塊超過 500 kB |
| 獨審與必要 CI | 原生 handoff 的候選 SHA 與 generation | 本卡首次送審 | 交由 Antigravity2 先核對獨立資格，再按同一 SHA 審查 | 以正式審查及 GitHub bus 回執為準，未在 VM 執行瀏覽器或資料庫驗收 |
| 合併後接回 | 以下分支同步步驟 | 舊 head 均含修前測試 blob | 待本卡合入 dev 後按各分支新 SHA 補驗 | 不移轉本卡的通過結果，母卡保留原外部驗收 |

在儲存庫根目錄執行。修前、修後各跑第一個 Node 命令，修後再跑建置與工作流程的完整 DOM 命令。

```bash
set -euo pipefail
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs
npm run build --prefix apps/admin
RUNNER_TEMP=$(mktemp -d)
node --test --test-concurrency=2 --test-reporter=tap \
  apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs \
  tests/modules/*/ux5-*.test.mjs | tee "$RUNNER_TEMP/ux5.tap"
grep -Exq '# tests [1-9][0-9]*' "$RUNNER_TEMP/ux5.tap"
grep -Fxq '# skipped 0' "$RUNNER_TEMP/ux5.tap"
grep -Fxq '# todo 0' "$RUNNER_TEMP/ux5.tap"
```

## 合併後交接

請 Supervisor 在本卡 merge SHA 可從 `origin/dev` 取得後通知原 owner。開工時下列四張受阻卡的 PR head 均仍使用原測試。

| 原交付線 | PR | 保留的 head |
| --- | --- | --- |
| UX5-SERVICE-DEV-3 | #204 | `04b3c7f53f5372292d52788198bd9898ac3ad0b2` |
| UX5-OPS-DEV-5 | #205 | `6d9866bc6128c5bcbbc1647e472809cc07a0d061` |
| UX5-PROFILE-DEV-6 | #207 | `f65d3eec92ff3e83690854f59699833ce4602819` |
| UX5-ATTRIBUTION-DEV-4 | #208 | `31946e4f46cc772387823a6c4c07f85e3466cd3d` |

另有 CATALOG #203 與 COMPLIANCE #214 回報同一錯誤，若仍受阻可沿用相同步驟。`ux5-uat` 取 PR head，單獨重跑舊 SHA 不會帶入修正。各 owner 待原候選依流程可更新後，在原工作樹 `git fetch origin`、核對遠端分支和 PR，再 `git merge origin/dev`。補跑原卡驗收和上述命令，更新各自證據、普通推送，以新 SHA 重新送獨審及必要 CI。原分支與母卡狀態由各自流程記錄。
