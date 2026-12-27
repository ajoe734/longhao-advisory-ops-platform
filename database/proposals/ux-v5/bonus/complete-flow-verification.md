# UX5-BONUS-DEV-8 獎金結算與政策試算驗證

## 交付邊界及版本

本卡交付一份可重現的同庫修補，供 [UX5-BONUS](../../../../project/ux-v5-workpackets/UX5-BONUS.md) W01–W05 接回。工作分支 `codex2/ux5-bonus-dev-8` 起點 `a4067f57fa163117ccca4e13b54d7f279c756455`。完整修補與入口的提交為 `057bd1f535cee3390ed08a16fc2864a1e9309dcd`，後續證據提交的 SHA 以同一 PR head 和原生 handoff 為準。

| 校驗項 | 記錄 |
|---|---|
| 套用基準 | `8da16ff86ff1bacd72d298b10f28f764b8e021fe`，原正式分支 `claude/ux5-bonus-dev-8` 同版 |
| [完整修補](complete-flow.patch) | SHA-256 `0dfd4653839dbab3a1b6e1f6963587ab747042954c1ad0d460aae3491d6835dd`，45 檔，+9282 / −4491 |
| 套用後 Git tree | `89dc95330b3e7c40a50236d0abc975d1dc2f5d89`。以獨立 index 執行 `git read-tree`、`git apply --cached --whitespace=error`、`git write-tree`。與隔離副本的 45 個修補路徑逐檔比對無差異 |
| dev 相容性 | 另對 `fdf453d0aaa6e8f1ef8df690ddaa90c6aa851c3c` 獨立 index 執行 `git apply --cached --check` 退出 0。新版 2aa55ba7 的五檔衝突及接回對帳見下節。行為實跑依上列固定基準 |
| 隔離入口 | [test_ux5_bonus_complete_flow.py](../../../../tests/diagnostics/test_ux5_bonus_complete_flow.py) 使用 git archive 後套用、反向檢查、分程序跑測試。僅需本庫完整基準、Python 開發環境、Node 22 和已安裝的 admin 依賴 |

```bash
python -m pytest -q tests/diagnostics/test_ux5_bonus_complete_flow.py
python tests/diagnostics/test_ux5_bonus_complete_flow.py
git apply --stat database/proposals/ux-v5/bonus/complete-flow.patch
```

第一行是入口及四項正式行為的快速檢查。第二行可重跑完整離線組合。實跑使用同一基準分程序執行下列命令，未啟動服務或使用真實資料。第三行列出接回的全部檔案。不能再疊加舊 UI、拆分或 DEV-5 補丁。

## 原稿保全與來源

原生派工及 progress 指向 Codex2。接手時 `/tmp/ux5b8/work` 的 HEAD 為 `a16bec458b578537da80991f0236bd574e55bb70`，父版 `293340f4e6b65f7b8eef6b16cb58e4a0bd293549`。先以 `cp -a` 保全含 Git 的副本至同機 `/tmp/b8.rLxG/save`，`diff -qr` 無差異，另從保全副本接續開發。原庫 `git diff --binary` 前後雜湊均為 `b880a1d99775e1e7ff857a59a3f2bf29dab17c62cb0fca2f37c2e7ad713ea759`。原生封存位於 `/tmp/orchestrator-cee8d164daae97ce22281425637b6d55ffc498a4-worktree-archive/20261227T014044Z-claude-ux5-bonus-dev-8-1798335644796955470`，git-status.txt 只列未追蹤的 apps/admin/node_modules。暫存路徑供本機追溯，重跑不依賴它們。

原稿未提交共 15 檔，+5988 / −3822。

- `api/build_contracts.py`
- `api/openapi.yaml`
- `api/operation-catalog.json`
- `api/schema-index.json`
- `apps/api/src/longhao_platform/synthetic_projections.py`
- `apps/api/src/longhao_platform/synthetic_seed.py`
- `apps/api/src/modules/crm/domain.py`
- `apps/api/src/modules/crm/service.py`
- `config/rbac-matrix.csv`
- `mocks/fixtures.json`
- `qa/test-catalog.json`
- `tests/modules/bonus/test_ux5_bonus_subflow_behavior.py`
- `tests/modules/commissions/conftest.py`
- `tests/modules/commissions/test_ledger_split_controls.py`
- `tests/modules/commissions/test_rounding_conservation.py`

- 主線已有 DEV 至 DEV-7，依序為 `dfcfe92c`、`5231007c`、`99e319ce`、`7fa6fd08`、`1e18ee78`、`62d4b0df`、`bd7d1ab3`。沿用比較快照、退款鏈、批次綁定、持久化提案及 [DEV-7 缺口](../../../../tests/modules/bonus/ux5-bonus-subflow-behavior.md)。
- 原庫可讀 `316ef426bc766fa562e91a6dc8197962b41f75bb`，與 UX5-BONUS.bundle HEAD 相符。相對 293340f4 的 M12 差異在 README、automation、calculation、service。依序讀取 589-230d-merge、joint、bonus-ui 三個 bundle 取得 `30400df75e71d2a24fa91d153b9bd9f035d352be`，比對 293340f4 的前端差異只有 PayoutPanel。
- 未取到 `4069c9ba` 原提交物件。以 `.artifacts/ux5-verification-1227-07` 的 SHA256SUMS 核對 bonus/ 四檔，均 OK。將 combined-589.patch 套到 `70687df249b8922415ba3be91dfcc75a88c1a921` 獨立 index，重建 `91b3610e022f8daca03e2fd190d0b664b0098c26`，符合 trees.json 的整份及分段記錄。和 293340f4 的 M12 後端無差異，模組測試只差 UI 測試 ux5-rounding-guard.test.mjs。兩份歷史說明留在原庫，不匯入產品補丁。
- 前任 20 例 374 秒只有原生進度摘要，沒有當作本次通過證據。原始 8da16ff8 另跑 `python -m pytest -q --runxfail --tb=line -k _gap_ tests/modules/bonus`，退出 1，12 個 SpecGap、8 未選，330.98 秒。無 xfail 計入通過。

## 修前反例與接回對照

以下 M12 指 `apps/api/src/modules/commissions`，工作台指 `apps/admin/src/features/commissions`。HTTP 驗證由 FastAPI TestClient 走正式路由、角色和 worker，僅用合成身分、記憶體 repository 及假外部提供者。測試名稱沿用舊缺陷描述，判準依實際斷言。

| 項目 | 8da16ff8 反例 | 修補位置與斷言 |
|---|---|---|
| G1、D-E02 | unknown 回 422、無查原筆 | service.lookup_commission_payout、ports.PayrollStatusPort、PayoutPanel。兩列 unknown，錯誤外部識別不呼叫提供者，重建回 409，只有拒絕稽核，批次、列、job、outbox、冪等資料不變。同鍵查詢只讀外部一次，後續成功及再查維持一批兩回執 |
| G2、W04 | 追調遺失原批號 | get_refund_commission_trace、create_commission_adjustment、AdjustmentPanel 帶回原批、認列、政策、受領人與調整。核對兩次部分退款、未付抵銷及已付人工追收 |
| G3–G4、D-E03 | 拒付列誤列 exported，重編回 409 | create_commission_payout_batch 在受理時占用。組裝後只有拒付 entry，原批號、總額、待獨立核准及總批數 2 均核對，成功及結果未知列不能再入批 |
| G5、W01 | 無品質條件 | calculation.BasisLine、quality_hold_rule。合成 hold_until_cleared 缺裁定時預覽標記且整批拒核，外部 clear 才可重算成功 |
| G6–G7、D-E01 | 爭議批零例外仍核准，裁定後業務仍為零 | CRM decision、synthetic_projections、return_commission_attribution、RunPanel。爭議列保留，核定另一列後由主管裁定，僅新認列重算三分錄，已結算列比對不變 |
| G8–G9、G-E01 | 未決年期仍 approved，退補回 422 | submit_commission_policy、approve_commission_policy、PolicyPanel。完整參數、明確送核、異人、原摘要及 CAS。缺率可退補，補正以 revises_policy_id 建新版 |
| G10、G-E02 | 同認列兩批六分錄 | _settling_runs 排除已占用認列，原三分錄不重建。排隊後新增外幣收入不進入既有名單，原名單輸入漂移則拒算 |
| G11–G12、G-E03 | 未來政策回 202，追溯重疊回 200 | _require_applicable、_policy_impact、_guard_retroactive。期間按起含迄不含，讀原批差額，無授權拒送核，政策、原分錄、付款、outbox 不變 |
| UC-15-G、S15.5 | 舊畫面無退補查回，新歸因型別使舊 probe 回 409 | PreviewPanel、PolicyPanel、viewState、ux5-bonus-policy-basis.py。單一狀態型別取代布林呼叫，兩版共用快照，查回顯示漂移。錯誤、過期回應、切換身分、退補及讀取差額後核定均走工作台 |
| UC-15-D、S15.4 | 舊批次無未知與重編操作 | BatchBrowser、RunPanel、EntriesView、AdjustmentPanel、PayoutPanel。查詢及核定綁版本，逾時提示查原批，拒付帶回對映更正。jsdom 驅動真實 React 與 FetchM12Api，攔截 fetch 核對路徑、內容、版本與鍵。A/B 樣本由行程內 HTTP 產生 |
| USER-11、W05 | 84.45 可被拆為 25.34 與 59.12 | compute_split 由試算與 worker 共用，超額一個最小單位由業務負擔。合成 563 × 15% 得 25.34、59.11、0。48,000 組守恆檢查。BIZ-COM-05 待財務確認，例外批只准退回。正式 finance_confirmations 預設空，依租戶與政策摘要限制核定、組批及付款核准 |
| 退款守恆 | 原稿進行已付追調後把 1028.57 讀成 1013.57 | _payable_entry_amount 對已付列保留回執。33.33、33.33、33.34 三筆全退尚餘 0.01，BIZ-COM-06 保留未決，拒絕組批且不得自行重扣。未另定費率或套用 USER-11 |

## PR #646 首輪退修與重驗

Antigravity 首輪鎖定 `44e25f35a4762a0639b61675a6eac31a27234aba`，舊 patch SHA-256 為 `e6236d43f334c06af7a15f4b7afcc379c54194091f9754a39a37eb33ece025a5`，舊樹 `96629adbd2593f6f1a83e30c2c5a7a24c68e10fb`。先匯出同一基準套用舊版，加入本輪測例重現，再改正式函式。本輪修補提交見頁首，紀錄位於同機 `/tmp/b8fix.ibFf/`。重跑舊版時只將新樹的 tests/modules/{bonus,commissions} 測例帶入舊樹。

| 退修項與接回位置 | 舊版重現 | 修後結果與證據 |
|---|---|---|
| F1 · viewState.matchesComparison、test_ux5_policy_comparison.http_sample | 真實 HTTP 爭議列保留轉換 ID、未核准且業務為空，畫面報共同基礎無法核對 | 依核准布林值驗證業務是否為空。jsdom 顯示「無已核定促成」，接著仍能顯示核准列及成本差額。old-ui → new-ui |
| F2 · service.approve_commission_payout_batch、G2/G4 | b1 部分拒付後，b2 送出前退回，b3 原批清單為空。首次組批即退回仍把批號寫入退款和追調 | 釋放時清除首次占用或回復該租戶、分錄的原拒付列。b3 僅一列，批及列皆指 b1。未送出兩處均為 null，已付兩處皆保留原批。初次測例將內部 reversed 當成 HTTP 狀態，改用實際 failed 後重現 2 敗 1 過。old-f2 → new-http |
| F3 · service.lookup_commission_payout、G1、test_unknown_lookup_control | 兩次 409 稽核由 16 增至 17。unknown 配零摘要回 200 | 前置查核和提供者 DomainError 寫拒絕稽核，交易內沿用 _run_command。兩次拒絕增 2 筆。錯摘要回 422、批及冪等記錄不變，正確摘要回 200 且仍待對帳。old-http → new-http |
| F4 · PolicyPanel.read、decide、submitDraft、RunPanel.sendBack | 412、503 清空上次結果，新草案未等影響查詢便可送核，退回晚到清空新批 | 同 ID 保留唯讀舊值，顯示版本 5 或過期提示。新草案先查 impact，顯示 prior 差額 12 TWD 且回溯證據必填。退回依請求序號忽略舊回應。old-ui → new-ui |
| F5 · complete-flow.sql | 舊提案 20 條，缺兩表稽核授權，沿用 M12/001 的兩個函式未涵蓋新增條件 | GRANT SELECT 給 longhao_audit。guard_live_run 補品質、週年、追回三項未決阻擋，guard_policy_version_terms 禁止 returned 改狀態。pglast.parse_sql 解析 23 條，parse_plpgsql 逐一解析三個函式，退出 0。未執行 PG |

窄範圍 HTTP 使用下節的安全 C loader 與 `pytest -q --tb=short tests/modules/bonus -k 'gap_g1_unknown or gap_g2_ or gap_g4_ or unknown_lookup_control'`，舊版退出 1，修後退出 0，5 passed、17 deselected。畫面使用 `node --test tests/modules/commissions/*.test.mjs`，舊版退出 1，5 敗 8 過，修後退出 0，13 passed、0 skipped。F5 修前依既有函式及提案差異核對，僅為靜態證據。

### 診斷掛載與契約接回

- 修補中間版 `b4b5f5876de36a085c78a9a5b6bfb9c8e607290f` 已含 F1–F5。原診斷 `python tests/diagnostics/ux5-bonus-policy-basis.py --control` 及 `--compare` 均退出 4（control.log、compare.log）。實測合成平台冷啟動到首次就緒 GET 花 80,973 ms，超過舊診斷的 30 秒 DOM 等待。只先經同一行程內橋接器等候 /health/ready，便能從 #/work 點「財會與獎金」進 #/commissions，單版試算退出 0（timing.log）。UI-24 的 FinanceCommissionsScreen 會載入 CommissionsScreen。
- 最終版在掛載前等候就緒，保留單版核對。原診斷用兩次單版查詢推測是否共用基礎，現由正式 A/B 按鈕送一次 CommissionPreviewRequest，按 CommissionPreviewResult 驗證雙版、歸因、收入、摘要、延遲回應、失敗復原和零正式副作用。第一次測試錯把同客戶同截止時間的兩筆收入當成兩次 cohort 讀取（abtest，退出 4），改按 service._freeze_basis 的客戶與時間快取核對，仍逐列核對轉換。重跑退出 0（abtest2）。
- 最新核對的 `origin/dev` 為 `2aa55ba752d3b5556ba1d18e12085ed6202bbf41`。直接 `git apply --cached --check` 退出 1，受 #575 影響的五檔為 api/build_contracts.py、api/openapi.yaml、api/schema-index.json、config/rbac-matrix.csv、qa/test-catalog.json。母卡 steward 接回時，在此版匯出樹先排除這五檔套修補，以 8da16ff8 為共同祖先，對產生器、RBAC 和 QA 執行 `git merge-file`。QA 無衝突，前兩項保留新增 M12 lookup_commission_payout，緊接 dev 版 M13 get_service_response_draft 與其擴充角色。兩項衍生 schema 由產生器重建。
- 隔離接回副本 `compat/` 依上述程序實跑 `python api/build_contracts.py`、`python scripts/check_contract_generator_parity.py`、`python scripts/validate_contracts.py` 皆退出 0，328 operations、638 schemas、75 events、593 正例與 600 反例（generate、cparity、ccontracts）。此對帳用中間版，最終版只增加診斷調整，契約相同。未移動母卡、修改 dev 或宣稱接回副本通過產品套件。

## 退修後隔離回歸（057bd1f5，證據續補）

同機原件位於 `/tmp/b8fix.ibFf/`。兩次直接執行隔離入口均未留下完整退出碼。`full` 首行對應中間版 b4b5f587，止於 finance，不計入最終結果。`final` 首行符合上列基準及修補 SHA-256，止於 Node TAP 開頭。以下依入口中各子程序的 `check=True` 及實際輸出分段核對，未宣稱單次全程退出 0。

| 命令與原件 | 結果 |
|---|---|
| `python tests/diagnostics/test_ux5_bonus_complete_flow.py` 的 Python 套件（final） | 分別退出 0。commissions 63、crm 77、bonus 22、refund_chain 2、finance 6，共 170 passed。使用 --runxfail，G1–G12 逐案 PASSED，無跳過 |
| 同入口 validate_contracts、check_contract_generator_parity、pglast、tsc -b（final） | 各退出 0。315 operations、611 schemas、75 events，571 正例、582 反例，生成器一致，SQL 23 條僅解析，admin 型別檢查通過 |
| 上列 pytest 快速檢查（resume-smoke） | 退出 0，1 passed。獨立 index 重建 tree 與上表相符 |
| `node --test tests/modules/commissions/ux5-policy-comparison.test.mjs tests/modules/commissions/ux5-rounding-guard.test.mjs`（resume-dom） | 退出 0，13 passed、0 skipped，含未知禁重送、部分拒付限失敗列、跨版本與延遲回應、補正及回溯影響 |
| `python tests/diagnostics/ux5-bonus-policy-basis.py --control` 及 `--compare`（resume-control、resume-compare） | 各退出 0，掛載 App 的單版及雙版均 PASS，含歸因變更、恢復、新增收入後兩列 |

末兩列在新匯出目錄 `/tmp/b8resume.5TLO` 依同一入口的 git archive、套用前檢查、套用與反向檢查、admin 依賴連結及 PYTHONPATH 設定續跑。Python 3.12、Node 22.23.5，使用行程內 TestClient 和 jsdom。Starlette 棄用警告仍存在。

## 首輪送審前執行紀錄（44e25f35）

Python 3.12，Node 22.23.5。套用後 Python 工作目錄為匯出的根，`PYTHONPATH=.:apps/api/src`。下表的模組及 QA 套件各自用獨立程序，與入口相同的 pytest 參數，實跑另選用 PyYAML 的安全 C loader。

```bash
python -c 'import yaml,pytest,sys; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -q --runxfail --tb=short -rA "$suite"
```

| 命令或 suite | 結果 | 本機原件 |
|---|---|---|
| `tests/modules/commissions` | 退出 0，63 passed | v-commissions |
| `tests/modules/crm` | 退出 0，77 passed | v-crm |
| `tests/diagnostics/test_ux5_bonus_refund_chain.py` | 退出 0，2 passed | v-test_ux5_bonus_refund_chain.py |
| `qa/test_ux_v4_finance.py` | 退出 0，6 passed | v-test_ux_v4_finance.py |
| `python scripts/validate_contracts.py` | 退出 0，315 operations、611 schemas、75 events、571 正例、582 反例。契約檔與最後套用版相同 | final-contracts |
| `python -m pytest -q tests/diagnostics/test_ux5_bonus_complete_flow.py` | 退出 0，1 passed，含子程序 smoke，未重複加總 | lastsmoke |
| `pglast.parse_sql` 讀完整 complete-flow.sql | 退出 0，20 statements。僅解析提案 | 見隔離入口 |
| `tests/modules/bonus` | 退出 0，20 passed，含 G1–G12，314.11 秒 | v-bonus |
| admin 下 `node_modules/.bin/tsc -b` | 退出 0 | v-ts |
| `node --test tests/modules/commissions/*.test.mjs` | 退出 0，9 passed，0 skipped | lastdom |
| `git diff --check a4067f57`、`python scripts/check_public_repository.py` | 差異檢查退出 0。工作樹檢查退出 1，唯一原因為預先存在的未追蹤絕對連結 apps/admin/node_modules。乾淨副本重驗退出 0，2541 檔 | public、clean |

上述原件保留在同機 `/tmp/b8.rLxG/`，可透過入口另產生新結果。通過列無 skip、xfail 或 xpass。HTTP 有 Starlette TestClient 及 OpenTelemetry 既有棄用警告。修前反例見同目錄 old。曾把 QA 和 M12 在單一 pytest 程序收集，因同名 conftest 匯入失敗，後改為分開執行。初次 M12 59 過 2 敗，已改為對照正式 catalog 及驗證固定成員與漂移。初次 HTTP 19 過 1 敗，拒絕後多一筆合規稽核，現明確斷言稽核數和業務資料不變。已付追調修前退款 1 過 1 敗。首次畫面 6 過 2 敗，已修正舊型別和欄位選擇。後來合跑 7 過 2 敗，已改等 React 真正顯示結果，保留原驗收斷言。

## 接回、遷移與審查

1. 原卡保持 FOUNDATION、ATTRIBUTION、LEDGER 相依和 E2E-03、E2E-05。由 steward 同步 M10 裁定、M14 財會投影、合成組合、M12、worker、admin、API 生成器及衍生檔、RBAC 和 fixtures。此 PR 只包含三件交付，不直接修改任何現役模組或外部庫。
2. SQL 在正式 migrations、M12/001_commissions.sql 和 DEV-6 commission-persistence.sql 之後提案。涵蓋跨租戶複合鍵、不可變證據、認列占用、原批回執、未知及拒付重編、部分唯一索引。需於授權 PostgreSQL 核實約束名稱、歷史資料回填、並行占用、強制 RLS、最小權限和回復。部署前應先保存資料庫快照，暫停寫入再驗證。已產生拒付重編資料後不得直接恢復舊單列唯一鍵。本機沒有執行 migration、PG repository 或災復演練。
3. 未核定項包括具名財務確認、BIZ-COM-01 費率、生效日、品質、年三自訂規則、追溯授權與退款餘額處理。僅以假提供者驗證，未接真實薪資、PSP 或客戶。VM 未啟動伺服器，未執行實體瀏覽器、Playwright 或 Compose。
4. 指定 Antigravity 由原生流程進行來源、帳號資格與同 SHA 獨審，首輪請列全同類發現。未代行審查。正式接回、CI、merge、合併後 operational_acceptance_sha 和 ux_v5_acceptance_report 由母卡及候選流程追蹤，本卡不填外部驗收。
