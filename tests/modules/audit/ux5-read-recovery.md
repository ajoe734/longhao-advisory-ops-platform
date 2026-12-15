# UX5-AUDIT-DEV 稽核工作區讀取與重試

本次處理 [Workbench.tsx](../../../apps/admin/src/features/audit/Workbench.tsx) 的工作區及計畫明細讀取，附 [實掛測試](ux5-read-recovery.test.mjs)、[HTTP 回歸](test_ux5_read_recovery.py) 與本表。合併後接回 `UX5-AUDIT` 的 UI-32「稽核計畫與改善」入口及 S20.1–S20.3 的載入、失敗和恢復狀態。原卡維持 backlog，原候選及外部驗收維持原狀。

## 版本與範圍

| 階段 | SHA 或查核位置 | 結果 |
| --- | --- | --- |
| 分支起點 | `codex/ux5-audit-dev`，`df9eb85f46c35799d7e7b60aa29a60c7dc42f403` | 隔離工作樹 HEAD、fetch 後的 origin/dev 與遠端 dev 相同。原生狀態已核對本卡 Codex owner、對應工作者 running 及實際程序啟動 |
| 交接前同步檢視 | `c4bad8932faa6cf531d0c5a56049847be085f443` | 遠端 dev 新增 #137，差異僅在 catalog。merge-base 仍為上述起點，已發布的工作分支保留原歷史 |
| 修前 | `af48cf0175028a2e7f38502c1db084d03a6a5c9f` | 只加測試。命令 A 初版 11 案，4 過、7 敗、0 略過，退出 1 |
| 取消與身分切換 | `a4e8b910596cd01c48a1b662c3f058f65e06f3d4` | `node --test --test-name-pattern='A still\|API\|unmount' tests/modules/audit/ux5-read-recovery.test.mjs` 選中 8 案全過，退出 0 |
| 換頁及局部重試重現 | `db2538fc9ef3cb0ebba9a3696c82775dc137f6dc` | 加入 2 案，命令 B 共 5 案，1 過、4 敗、0 略過，退出 1 |
| 讀取修正 | `2df9d24c134baa8be6780ed958e7d6d7cf34c820` | B 全過，A 當時 13 案全過，退出 0。完成 C–G |
| 程式與測試 head | `fec8bbb1318ca01938446d6f782bce893a1b89a0` | 多測同計畫 ID 換 API 後的成功與失敗。相同 15 案對基準回放 4 過、11 敗，修後 15 過 |
| 前次候選 | `92a2fae1b370e534f55174daaadb484989f481e9` | Claude 於 2026-12-15 核准此版並重現 H。[CI 逐模組步驟失敗](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49458692413/job/152250078275)，後續建置略過。此版的獨審及資料庫 job 不沿用 |
| 同步 PR #139 | `origin/dev` 為 `1b83e503bc39a4fc10c958fd936747ad94381d8d`，同步提交 `77b43910fda95a2a0e7a5508b7b217f54b414430` | 本機、遠端分支、PR head 同為前次候選，共同基準為分支起點。以 `git merge origin/dev` 保留兩側歷史，無衝突，新 merge-base 為該遠端 dev。同步後 H 仍退出 5 |
| H 修正及回歸 | `256901fdc2f7c7f32a6b4b30441fa1cd58e52337` | 增加 Python 行為測試。原元件和實掛測試未改。下表為此提交的本機結果 |
| 新候選及整合 | 其後只更新本表。最終完整 SHA 及同版複跑結果見 [PR #139](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/139) 與本卡 handoff 的 `CANDIDATE_SHA` | Claude 重新獨審、完整 CI 與合併結果由原生流程按新 SHA 記錄。合併 SHA 另記 |

依據為 `836e09a0a73a1905e7514714733ab2ebaa9c1b68:project/ux-v5-execution.md` 的 UX5-AUDIT 及 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/text/` 的 UC_20、S20_1、S20_2、S20_3、States。沿用 [元件契約](../../../design/component-contracts.md)、[tokens](../../../design/tokens.json) 及 [UI-32](../../../docs/10-ui-ux.md) 的既有原生按鈕、文字提示、status 與 alert，未加視覺參數。

- [App.tsx](../../../apps/admin/src/App.tsx) 依身分建立 authorizedFetch。/audit/evidence → UI-32 → [AuditEvidenceWorkspace、AuditPlanScreen](../../../apps/admin/src/screens/audit.tsx) → AuditWorkbench。fetcher 變更時建立新 [AuditApi](../../../apps/admin/src/features/audit/api.ts)。更換 api 會重建 AuditSession，避免新身分保留舊清單、游標、表單、訊息或選取項。
- 仍只由兩個 effect 經 AuditApi.get 讀取 `GET /api/v1/audit/workspace`（可帶 cursor）和 `GET /api/v1/audit/plans/{plan_id}`。兩者分別回傳 Workspace、Plan。清單含 plans、assignments、reviewers、owners、next_cursor。Plan 的 allowed_actions 決定 [PlanDetail](../../../apps/admin/src/features/audit/Plan.tsx) 可操作項。AssignmentPanel 僅在 open 或 returned 提供補正。重試不送 POST。
- [HTTP actor](../../../apps/api/src/modules/audit/http.py) 驗證人員與角色。[AuditService](../../../apps/api/src/modules/audit/service.py) 依 tenant、_assigned、_owns、_plan_visibility 限定本人工作區與指定內稽的明細。API、事件、RBAC、命令、資料型別及資料庫均無變動，無 migration。可單獨回退工作區修改。外部系統未改動。

## 缺陷與驗收對照

案號按命令 A 最終順序。舊版結果來自下方同組回放，早期子集另列於版本表。

| 觸發情境 | 修前觀察 | 修正與實測 | 證據及限制 |
| --- | --- | --- | --- |
| 甲未回即選乙，乙先成功 | 甲的成功覆蓋乙。遲到失敗原已忽略 | 明細 effect 兩條回應路徑都查本次 signal。乙仍被選取且顯示乙目的，無舊錯誤 | A 1、5 |
| 舊工作區在新 API 後完成 | 舊成功覆蓋清單。遲到失敗原已忽略 | 清單 effect 用自身 signal 判定。新清單與錯誤狀態不變 | A 2、6 |
| 換 API，含同 ID、第二頁、403 和清單失敗 | 保留前頁資料並以新 API 自動查前身分的計畫。3、7、10 在多發 GET 時即失敗 | AuditSession 重建後只查首頁，重新選取才查明細。相同 ID 的舊成功與失敗皆無效，拒絕訊息不跨身分，成功空清單才顯示無指派 | A 3、7、9、10，D、E 檢查伺服器邊界 |
| 卸載後才完成兩讀取 | 兩個 signal 已取消，成功仍呼叫 setter 兩次（14 → 16），失敗未寫入 | cleanup 取消，兩種結果都增加 0 次寫入 | A 4、8，觀測實際 setter 呼叫 |
| 工作區載入失敗、同頁重試 | 單獨重試既有可用。明細已成功但清單失敗時仍顯示載入計畫 | changePage 保留失敗游標，清除錯誤並只重查清單。取得清單後才顯示同次成功明細 | A 11、13，B |
| 換頁或重選 | 舊頁明細未取消，同筆重讀顯示舊內容 | 換頁取消舊選取，select 清除資料和錯誤。舊成功不能掩蓋新的拒絕 | A 12、15，B |
| 明細失敗後恢復 | 錯誤區沒有單獨重試按鈕 | 透過「重新載入計畫」重用 select，清單仍可用。等待時錯誤消失，成功顯示選定計畫 | A 14，B |
| H 逐模組 pytest 零收集 | 舊版只有 .mjs 與 .md，本機無案例退出 5，CI 迴圈退出 1 | 增加 `test_workspace_cursor_and_plan_access_after_identity_change`，實跑 1 案通過，退出 0 | H 見下方。未變更 workflow 或業務邏輯 |
| 稽核回歸、建置及整合 | 前次 CI 略過管理端建置 | H、A、C–G 本機通過 | 新候選仍須獨審、完整 CI 及正常合併，含逐模組、管理端建置和資料庫 job |

## 命令與結果

從隔離工作樹根目錄執行。Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0。以 `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --no-package-lock --prefer-offline` 安裝原有依賴，退出 0。先 `export PYTHONPATH=.:apps/api/src` 讓 Python 使用本工作樹的 API 與契約。先跑 H，再跑 A、C–G。B 是 A 的子集。A 從 admin/package.json 解析 React、React DOM、Vite 與 jsdom，只替換 HTTP 傳輸，以可控 Promise 模擬取消後仍完成。卸載案另包裝並轉呼真正的 React hook 和 setter 計次。

| 代碼 | 命令 | 本機結果 |
| --- | --- | --- |
| A | `node --test tests/modules/audit/ux5-read-recovery.test.mjs` | 15 過，退出 0 |
| B | `node --test --test-name-pattern='retry\|changing page\|reselecting' tests/modules/audit/ux5-read-recovery.test.mjs` | 修後 5 過，退出 0，已含在 A |
| C | `npm run build --prefix apps/admin` | tsc -b、Vite 通過，退出 0。主 JS 760.68 kB，超過 500 kB 警告 |
| D | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v4_audit.py` | 5 過，退出 0，建置後執行以涵蓋 /admin/ bundle。含自核拒絕、跨租戶、AML、版本衝突、冪等及 audit/outbox |
| E | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py qa/test_ux_v5_foundation.py::test_staff_home_and_authoritative_read_boundaries` | 3 過，退出 0，含封存、指派、取證工時及工作區權限 |
| F | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/finance_control/` | 41 過，退出 0，含受限稽核證據及獨立結案 |
| G | `node --test --test-name-pattern='single role landing pages\|shared recovery actions\|built App recovery' apps/admin/tests/foundation.test.mjs` | 選中 3 案全過，退出 0 |
| H | `python3 -m pytest -q -p no:cacheprovider tests/modules/audit/` | 前次 0 收集，退出 5。本輪收集 1、實跑 1、通過 1、失敗 0、略過 0，退出 0 |

| 本輪本機測試 | 實跑 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: |
| H、A、D、E、F、G 合計，篩選只計選中項 | 68 | 68 | 0 | 0 |
| B 另跑，已含於 A | 5 | 5 | 0 | 0 |
| 修前回放，另計 | 15 | 4 | 11 | 0 |

H、D、E 有 Starlette TestClient 的 httpx 棄用警告。[CI 的逐模組步驟](../../../.github/workflows/ci.yml#L30-L38) 對每個目錄分開執行 pytest，舊版在 `tests/modules/audit/` 記錄 `no tests ran`。本機 H 驗證該目錄，完整 CI 結果以新候選的 hosted run 為準。

### H 換身分時重查游標及明細

[沿用 UX4 的 platform、schemas 與 HTTP 輔助函式](../../../qa/test_ux_v4_audit.py)，透過 `PlatformRuntime.bootstrap`、`create_app` 及行程內 TestClient 呼叫正式路由。使用合成身分、M14 來源及記憶體儲存。以 OpenAPI 的 `AuditWorkspace`、`AuditPlanDetail` 驗回應，明細另驗 ETag，拒絕另驗錯誤碼及關聯 ID。

- 主辦人經 POST 建立年度、專案兩筆草案，各產生一筆 `audit.plan_changed`。以 `limit=1` 取得首頁與續頁游標。
- `AuditService.workspace` 依當前租戶和指派重算可見範圍。未受派的內稽角色、跨租戶人員、財會改善責任人使用舊游標均收到 422 `AUDIT_CURSOR_INVALID`。重新讀首頁均無計畫、改善指派或下一頁。前兩者查原明細收到 404 `AUDIT_PLAN_NOT_FOUND`，責任人收到 403 `AUTHORIZATION_DENIED`。
- 切回指定複查員及主辦人，重查同一草案。`AuditService._view` 回傳的 `allowed_actions` 分別為 `["approve_audit_plan"]` 及 `[]`。主辦人可沿原游標讀到另一筆草案且無第三頁。全部 GET 與拒絕前後的 `runtime.store.outbox()` 快照一致。

### 同組回放修前版本

先以 `git diff --name-only 1b83e503bc39a4fc10c958fd936747ad94381d8d HEAD -- apps/admin` 確認僅 Workbench.tsx 有差異。同步前後的基準在 `apps/admin/src/features/audit/` 無差異。以下在記憶體內讓 Vite 讀取該檔原版，其他來源與 15 個斷言沿用 A，不切換工作樹。實跑退出 1，通過 5、6、8、11，其餘 11 案失敗，略過 0。

```bash
(
  cd tests/modules/audit || exit 1
  export BASE=df9eb85f46c35799d7e7b60aa29a60c7dc42f403
  sed '/root, configFile: false/a\  plugins: [{ name: "audit-base", enforce: "pre", load(file) { if (file === join(root, "src/features/audit/Workbench.tsx")) return require("node:child_process").execFileSync("git", ["show", process.env.BASE + ":apps/admin/src/features/audit/Workbench.tsx"], { encoding: "utf8" }); } }],' ux5-read-recovery.test.mjs | node --input-type=module
)
```

## 接回 UX5-AUDIT 的差異與未驗項

下表以 [既有畫面](../../../apps/admin/src/features/audit/Plan.tsx)、[稽核服務](../../../apps/api/src/modules/audit/service.py)、[M14 讀取邊界](../../../apps/api/src/modules/audit/evidence.py) 與 [UX4 回歸](../../../qa/test_ux_v4_audit.py) 對照原卡。列出的既有能力只涵蓋合成情境。

| 原卡流程及專屬狀態 | 已有能力 | 原卡仍需補齊或驗證 |
| --- | --- | --- |
| UC-20-A 01–02，S20.1 計畫待核定 | NewPlan 有年度／專案、目的、期間、主體、指定複查，草案與異人核定分離 | 風險與控制目標、法人、排除理由、資源排程、治理核決及修正重送。例外 2 的緊急變更、版本影響與歷史 |
| A 03–04，母體不全、樣本已鎖 | 核定時點與範圍內的 M14 事件、理由、樣本快照及封存後禁加樣 | 全狀態跨流程母體總數與缺漏核對、方法和理由分列。例外 1 要能阻擋鎖樣、要求補足、保留缺口和新舊快照。另驗補樣版本與可重現性 |
| UC-20-B 01–02，S20.2 證據齊備、調閱權限不足 | SampleEvidence 唯讀來源、時間及雜湊。拒絕越界與受限 AML 事件 | 研究、簽署、發布、交付及付款時間線，控制先於行為、應有／實有版本。例外 2 的限目的調閱申請、授權後恢復與留痕 |
| B 03–04，原證據缺失 | 底稿關聯樣本、程序、結論及缺失 | 例外 1 要求原件／記錄不存在、標示後補並保留缺口，部門說明與內稽限制、結論分開。Plan.tsx 內來源及證據讀取另驗 |
| UC-20-C 01–03，S20.3 待改善／待複查、逾期／退回 | 責任人補正、指定內稽退回或結案、補正雜湊與歷次複查 | 根因、措施、新控制期間與獨立新樣本。例外 1 逐項退回及再驗。例外 2 記錄逾期、殘餘風險、暫時控制、展延核定和原期限 |
| C 04，已結案後再發 | 已封存且樣本有底稿、缺失均結案後留存報告並可追溯 | 再發關聯新缺失、原案不變、未解風險彙整、治理申報、送出與收件回執分離 |

本次未執行 1440×900 繁中實機、截圖、瀏覽器、PostgreSQL 或外部串接。VM 禁啟產品及瀏覽器測試服務、Compose。[UX4 瀏覽器流程](../../../.github/workflows/ux-v4-audit-browser.yml) 釘選舊版產品，不能驗證本候選。原卡仍保留共用狀態完整掛載、異動結果未知與恢復、實機負向權限、合併後同版驗收及報告。抽樣方法、風險等級、改善期限、申報日程均依公司核定計畫，維持 TBD。
