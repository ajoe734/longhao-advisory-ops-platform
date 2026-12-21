# UX5-LEDGER-DEV-5｜S15.3 既有應付案件核對與異人覆核

[原卡 UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) 的 UC-15-C 步驟 1、2，接回 W03、W05。分支 `codex/ux5-ledger-dev-5`。本卡交付可獨立掛載的既有案件元件，保留原卡候選和外部驗收。

- `git fetch origin` 後起點 `origin/dev@2730a11cf12bb520bf14ed604cb1e2854e2649f2`。對 DEV-3 `8d21e252eaef885c203a5396abc2aa7c4114d7c8` 及 DEV-4 `1660f05b34c68665ce82644360c230beddfaf3d0` 分別執行 `git merge-base --is-ancestor <SHA> HEAD`，均退出 0。起點沒有 payables 前端，無前輪獨審退修。
- 程式及測試 head `32f9dcd0a502bfed49757d74e1a630aedbbf56f1`。其後只加本紀錄。含本紀錄的完整候選 SHA、PR、同版 CI 與獨審依 PR 本文及本卡 handoff 核對。merge SHA 另記。原生隔離工作樹的 Git 預設名稱為 Claude2，本分支提交逐次指定 Codex 作者與提交者，未改共享設定。用 `git log --format='%H %an %cn %B' origin/dev..HEAD` 核對全段作者及 LLM-Agent、Task-ID、Reviewer。
- 異動為 [api.ts](../../../apps/admin/src/features/payables/api.ts)、[PayableWorkbench.tsx](../../../apps/admin/src/features/payables/PayableWorkbench.tsx)、[聯測](ux5-payable-workbench.test.mjs) 和本頁。未動共享 screens、正式組裝、核心 store、事件目錄、中央 migration、退款、外部專案或現役設定。

## 接入與權威

S15.3 已列於財會工作區。此處沿用共用 workbench、work-item、worklist-controls、ActionBar、confirmImpact 與 StatePanel，依 [tokens](../../../design/tokens.json)、[元件契約](../../../design/component-contracts.md)、[UI 狀態](../../../docs/10-ui-ux.md)。正式宿主尚未接入。宿主須提供既有 payableId、App 期間穩定的 session 物件、同一已驗身分的 fetcher 及 identity，包括可信 tenant_id、actor_id、actor_type、roles、enabled。現有 shell 的 DevIdentity 本身未提供 tenant_id、enabled，不能從畫面、案件或 URL 推定。切換身分或角色後重新授權，以 session、租戶、人員、案件隔離送出狀態。未決鍵只在 App 記憶體中保留，整頁重啟或跨裝置恢復須接正式收據查詢。

[DEV-3 契約](../../../database/proposals/ux-v5/ledger/payables-contract.md) 與 [http.create_router](../../../apps/api/src/modules/payables/http.py) 是欄位依據。讀取 `/api/v1/finance/payables/{payable_id}`，三個 POST 只走其下的 verification、submission、approval。核對只送 voucher_version、acceptance_id、acceptance_version。後兩者均送空物件。purpose 只讀，現有三個命令均無理由欄。金額按原始十進位字串顯示。來源版本超出 JS 安全整數則停止，避免以失真數字送核，完整 bigint 支援仍須無損傳輸。

[Payables.execute / _transition](../../../apps/api/src/modules/payables/service.py) 核對人員、製單與異人限制、原件、驗收及政策。GET 的 policy 為送核鎖定快照，verified 尚未提供政策，不代表缺政策。明確的 PAYABLE_SOURCE_UNAVAILABLE 為來源失聯，其餘未確認的伺服器錯誤或回覆遺失只查原筆。GET 不會向來源偷換憑證或政策。版本相同仍未知，讀到新版須比較再確認，不能由新版推定誰成功。

## 可重跑檢查

在工作樹根目錄執行。Node 22.23.5、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0。R1、R2 為自查重現，A–D 在上列程式及測試 head 均退出 0。

```bash
# R1
node --test --test-name-pattern='same-turn|lost rejection|lost reply' tests/modules/payables/ux5-payable-workbench.test.mjs
# R2
node --test --test-name-pattern='restored access|failed refresh|all invalid' tests/modules/payables/ux5-payable-workbench.test.mjs
# A
node --test tests/modules/payables/ux5-payable-workbench.test.mjs
# B
(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null)
# C
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q -p no:cacheprovider tests/modules/payables/test_commands.py tests/modules/payables/test_http.py --tb=short
# D
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q -p no:cacheprovider tests/modules/payables/test_postgres_proposal.py -k offline --tb=short
```

A 為 24 通過、0 失敗、0 略過。B 無診斷。C 為 50 通過、0 略過。A、C 各有既有的 Starlette TestClient 棄用警告。D 當時為 1 通過、42 未選，使用單使用者離線引擎驗證中央 0001–0005 與 DEV-4 SQL 提案（已由 DEV-8 移至正式 [0009](../../../database/migrations/0009_payables.sql)）六版歷程。一般 PG 後端、雙連線及 RLS 由既有 CI 執行，見 [DEV-4 證據界線](payables-postgres-proposal.md) 及[DEV-8 遷移紀錄](ux5-payables-migration.md)。

A 以 Vite 記憶體編譯正式 TSX，React 掛載至 jsdom。測試宿主以標準輸入輸出連接 Python 行程內 TestClient。沿用 test_commands.Case、Source、proposal、test_http.write 和合成 issuer。每案明示 compose_payables，事件只在 TemporaryDirectory 擴充。測試操控來源、登入者及回覆交付時序，實跑 FastAPI、驗身、命令、事件驗證和記憶體交易。checked 逐次比對 GET／POST、強 ETag、狀態、收據、稽核、outbox 與 correlation。無網路服務、真實客戶、銀行或外部 provider。

| 驗收或自查 | 行為、修改位置與測試 | 實跑證據及限制 |
| --- | --- | --- |
| 1 原件與歷史 | readPayable、Details、Evidence 讀原憑證、供應商、驗收、成本、核決與稅版。reverify the revised original 以 v8／v3 補件，撤銷第 3 版送核並保留舊政策。 | A 第 6 版核准後仍可核對 trial-1、trial-2。previous_reviews 僅含每次核對的直接前版。 |
| 2 三個既有命令 | confirmDecision 及 decidePayable 沿畫面版本送單，existing draft 驗 3 個不同鍵及原 ETag 1、2、3。 | A 5 GET、3 POST。連同建單 1 案、4 收據、4 成功稽核、4 outbox。C 驗既有收據重播。 |
| 3 授權和來源阻擋 | Decisions、OpenCase、consistent。A 的 self、revoke、tenant、stale aggregate、missing、noPolicy、offline、policy2、acceptance3、voucher8 及預算／帳戶案例。 | 越權及自核 POST 403 各僅多 1 筆拒絕稽核。GET 403／404 清空，409／412／來源 503 無交易增量。兼職製單人無自核按鈕。 |
| 4 連點、切案與未知 | R1 的 lost reply、lost rejection、same-turn。修前 `0f2b34f56fe9b2f3292e1d79174202fa4e202162` 退出 1，確認兩次、換連線失鎖、同步刷新多一次 GET。 | OpenCase 在確認和刷新前比對當次畫面，鎖定範圍改按 session 分案。修後 `5db2058479a3070c4e5e0063567718b1916f111c` R1 退出 0，3 通過。A 再驗無盲重送。 |
| 5 核准邊界 | existing draft 與 wrong ETag 驗明示僅合成試算、尚未支付、核准後只可查原筆。拒絕非合成、已支付或錯戶回應。 | A、B 通過，無出款、過帳或建單入口。 |
| 6 正式元件與既有 HTTP | A 的 trace、checked 逐筆檢查。C 驗證事件未登錄會回滾。 | A–D 通過，無正式 repository 原子提交證據。 |
| 恢復與可及性自查 | R2 的 restored access、failed refresh、all invalid。修前 `b3b2c12447e2db4e5faec8a480ab8750811bfc62` 退出 1，復權後無法重讀、失敗未標舊摘要、兩錯只報一項。 | OpenCase 重新掛載重驗、短暫失聯保留帶時間的唯讀摘要，Verification 列出全部欄位錯誤。修後程式 head R2 退出 0，3 通過。 |
| 7 同版審查及 CI | 以本卡候選核對 Antigravity 原生獨立性、全段作者、PR head、CI checkout。既有 ci.yml 的 ux5-uat 包含 A，contracts-and-documentation 的 Module test suites 包含完整 payables。 | 本頁寫入時待獨審及 CI。VM 未跑瀏覽器，Windows Chrome／Edge、雙寬、鍵盤、讀屏與縮放需另驗。 |

## 原卡接回

W03 尚需正式宿主、財會來源與建單、權限及政策核定、分攤沖銷、預算／資產／保證金。依 DEV-3 由 finance_control/plugin.py 單點組裝，晉升 API、事件及 migration。DEV-4 提案仍須接來源鎖、CAS、收據、稽核與 outbox 同筆 PG 交易，補重啟與復原。W05 仍需應付待核、缺成本阻塞、控制總額及月結。付款批次、異人放行、原指令查詢、銀行結果與支付未知處理未接，核准不產生付款、過帳或成本認列。完整 S15.3 及原卡外部驗收保持待驗。
