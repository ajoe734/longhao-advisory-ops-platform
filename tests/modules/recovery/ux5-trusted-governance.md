# UX5-OPS-DEV-20｜G20-04 審查證據

分支 `codex2/ux5-ops-dev-20`。派工基底 `2418d977bd9a697f5e13ebbe690171310aa4c205` 已含 DEV-19 `f46b5a2c8f3ba18af4a8e94f76c9d75ed73d5148`。盤點版 `d0fbb4aeed51b87c3357f54eef3190107aad83c9`，依 PR323 `260042368d5d516d5e514089d90e923645e75b72` 的 G20-04、交接與 E2E-07。保留 [#317 的原證據](ux5-governance-composition.md)。測試版 `dd5cd04390e412e906dfd3c9a4d64cdf2ef8c90a`，其後僅加提案和證據，最終 SHA 以 PR head 與交審紀錄為準。開發期間 dev 的 #347 僅變更定價。

## 入口與範圍

- [組裝](../../../apps/api/src/modules/recovery/composition.py) 把 [來源](../../../apps/api/src/modules/recovery/sources.py) 綁到現有 GovernancePorts。[路由](../../../apps/api/src/modules/recovery/http.py) 沿用三組治理 HTTP adapter。原有合成 13 路徑與未掛載的 404 測試保留。
- [專項](test_ux5_trusted_governance.py) 使用非合成 provider 模式的 bootstrap、runtime.include_router、create_app 和程序內 TestClient。Issuer、現職與投影紀錄全為合成資料。未替換命令、狀態機、交易庫或事件驗證。新 runtime 的權威版本由保留的第一個記憶體庫提供，未模擬成正式持久化。
- [共享接線與三事件](../../../database/proposals/ux-v5/ops/trusted-governance-composition.md) 列出 owner 責任及拒絕邊界。無 shared app、UI、API、事件、RBAC、migration 或外部專案變更。移除接線即可停止掛載，無 DB 回退。不得直接啟用 production。

## 驗收對照

| 情境 | 原狀、處理與實測 | 限制 |
| --- | --- | --- |
| 無來源與隔離 | 原共享 app 在沒有 world 時未掛路由。直接把 None 傳給基底 create_router，已登入治理回 403，但合成 recovery 仍回 401。修後治理 403，未掛合成路由回 404。configure_governance 仍拒絕非合成設定，可信設定拒絕預設合成 issuer、舊 ports、重綁及 production。 | 自動接線留平台 steward。 |
| 失權與故障 | 初版測試 issuer 未拒絕 X-Tenant-Id，資安 assess 曾回 200。_GovernanceIssuer 限定驗證資料後回 400。自稱核准或權限回 422。身分故障 401、逐案權威故障或失權 403、原件來源故障或假型別 503、他租戶原件 404。無後端診斷或歷史結果。 | 要求可信 issuer 與即時職務投影。 |
| 正常與原件 | 重跑原三鏈。資安 reviewer 評估、圍堵、保全，supervisor 憑證核准，查同一通知由 unknown 到 delivered，未完成修復仍不能結案。個資 cms 承辦、reviewer 評估、supervisor 核准，錯案回執 409，正確查詢至 reply_ready，客服只見受限摘要。供應商 contract 承辦送審，主管核准，再以逐項資料及存取證明完成退出。 | 僅提案目錄成功。真實資安和供應商原件維持核心 SYNTHETIC_ONLY 拒絕。 |
| 退回 | 退出條款缺證，主管 approve 回 409 VENDOR_TERMS_INSUFFICIENT。補新 Terms 同案再送第 2 版，核准後保留首版評估。 | 沿用既有不足退回語義，無新增主管退回命令。 |
| 恢復 | _CaseAccess 重查完整人員、租戶、案件、動作及權威版本。三案重建 app 原鍵同文命中，變更版號同鍵 409。換人、撤權與讀原件途中撤權均拒絕。另建空庫 runtime 即使有權且原件仍在，版本不合時 GET 和重送均 403，只有拒絕稽核。 | 未驗持久化重啟後成功恢復、PG、RLS、跨程序 DR 或控制總額。 |
| 官方事件 | 官方三案均 500 EVENT_CONTRACT_NOT_REGISTERED，無狀態、audit、receipt、outbox。提案正例核對事件、actor、案號、版本及單次寫入。 | 仍需核定十條 API 與三事件，官方正向留母卡。 |

## 重現

在本工作樹使用下列命令。A 舊版為基底程式加 `f68071818be298ffa7cbfe477161a30882d84adc` 中的單例測試檔。B 於測試版執行。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
t=tests/modules/recovery
# A
python3 -m pytest -q -p no:cacheprovider --tb=short "$t/test_ux5_trusted_governance.py"
# B
python3 -m pytest -q -p no:cacheprovider --tb=short $t/test_ux5_{trusted_governance,governance_composition,security_incident*,privacy*,vendor*}.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
git diff --check 2418d977 HEAD
git diff --exit-code dd5cd043 HEAD -- apps/api/src/modules/recovery "$t/test_ux5_trusted_governance.py"
```

A 基底 1 失敗，退出 1。第一個組裝檢查點加原治理組裝共 14 通過，退出 0。擴充時曾因 Receipt 引用錯誤 7 失敗 1 通過，改由 ports 匯入。接著 X-Tenant-Id 回歸在 5 通過後失敗，修後 8 通過。另四項來源拒絕專項 4 通過。前兩次失敗退出 1，修後均退出 0。各輪重疊不加總。

母卡 UX5-OPS 保留 W01、W02、W04、W05、S21.2/S21.3 實機畫面、完整 E2E-07、真實提供者、政策、託管 CI、合併與外部驗收。本 VM 未啟動服務、瀏覽器或 Compose，無申報、通知、付款、退款或正式操作。候選由 Antigravity 同版獨審。

B 通過 669，失敗 0，略過 0，退出 0，190.39 秒。唯一警告是 Starlette TestClient 的 httpx 棄用提醒。契約檢查退出 0，14 模組、240 操作、407 schema、64 事件、447 正例與 475 反例。文件檢查退出 0，224 驗收案例和 182 追蹤列。公開庫定向檢查退出 0，1,893 個路徑，包含工作樹原有未提交的 apps/admin/node_modules 連結。兩項 git diff 檢查均退出 0。
