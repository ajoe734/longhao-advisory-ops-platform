# UX5-OPS-DEV-9｜UC-21-D 資安事件影響、保全與分軸恢復

接回[母卡 UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) W04／UC-21-D／[S21.3 資安事件分頁](../../../docs/ux-v5/text/S21_3.txt)。合成核心由 Codex 實作，本卡首次交審，無前輪退修。Antigravity2 只讀獨審。母卡原交付、候選及 `operational_acceptance_sha`、`ux_v5_acceptance_report` 維持原範圍。

## 版本及既有路徑

- 隔離分支 `codex/ux5-ops-dev-9` 起點為指定查核基準 `ccd0aa59f31810341eae1f059304152399eeca21`。開工前查遠端分支、PR、單卡及並行寫入，未有同名候選、CI 或重疊寫入。現成的 `apps/admin/node_modules` 連結沒有加入版控。
- `git fetch origin`、`git merge --ff-only origin/dev` 後實作 base 為 `1259772d741dd79366f0741beefb912babf13069`。DEV-8 [#225](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/225) 的 head、review、CI 皆為 `cee7dda5583efb351089866ded2a9547addfcf2f`，合併物件即本卡 base。`git diff --exit-code cee7dda 1259772 -- $(git diff --name-only ccd0aa5 1259772)` 核對五檔一致。DEV 到 DEV-8 的合併物件 `884c89b 0bd333a 6915181 11ea5b3 25935ac 84561a0 3dbc951 1259772` 逐筆 `git merge-base --is-ancestor` 退出 0。
- 核對[固定原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-21_Design.md#L412)、[UC-21 原稿文字](../../../docs/ux-v5/text/UC_21.txt)、[kinds](../../../apps/admin/src/features/recovery/api.ts)、[readRoles](../../../apps/admin/src/features/recovery/RecoveryWorkbench.tsx) 和 [RecoveryWorkbench](../../../apps/api/src/modules/recovery/service.py)。原筆查證僅含簽署、交付、退款。[PrivacyRequests](../../../apps/api/src/modules/recovery/privacy.py) 處理個資請求，[VendorGovernance](../../../apps/api/src/modules/recovery/vendor.py) 處理供應商。原生 [RecoveryAccess](../../../apps/api/src/modules/people/policy.py)、OpenAPI、RBAC、migration 和事件目錄查無 UC-21-D 治理入口，沒有舊入口須替換。
- 基準用真實 [CommandBus.execute](../../../apps/api/src/longhao_platform/bus.py) 送 `m14.security_incident` 的 assess 得 404 COMMAND_NOT_REGISTERED，正式 [EventCatalog](../../../apps/api/src/longhao_platform/contracts.py) 查提案事件得 None。此為功能缺口，未當成行為反例失敗。先以 `24041d07d1dfed0e49fe20edb23cb1397befcf43` 固定三例，再實作 ports 與核心。

## 差異及驗收證據

五個新增檔案為[單一入口和處理器](../../../apps/api/src/modules/recovery/security_incident.py)、[唯讀來源及資料型別](../../../apps/api/src/modules/recovery/security_incident_ports.py)、[專項測試](test_ux5_security_incident.py)、[契約提案](../../../database/proposals/ux-v5/ops/security-incident-contract.md) 和本文。測試使用實際 [Principal、Command](../../../apps/api/src/longhao_platform/types.py)、bus、[InMemoryAtomicStore](../../../apps/api/src/longhao_platform/store.py) 及事件驗證器。授權、材料、核定、處置、通知原件及提案 schema 由合成 fixture 提供。Synthetic 記錄查原操作，其他 provider 方法會計數並使測試失敗。所有專項真實外部操作 0 次。

| 驗收情境 | 正式路徑與測試名稱片段 | 實測差異或結果 |
|---|---|---|
| N01 步驟 1、E01 影響未知卻結案 | Impact、_assess、_axes，unknown_impact、unknown_keeps_known | 已知人群與待查人群同時保存，未知時可先圍堵保全，拒核及拒絕 close。追加新版仍能還原第一版判斷及操作 |
| N01 步驟 2 受控措施 | _authorize、_evidence，controls_require_exact、cannot_skip、revoked_at_evidence_read | 逐項檢查現行授權、原案、命令前版本、摘要、操作者、時間及證明唯一性。錯置、同證重用、讀取時撤權均擋下，無停用、刪除或復原操作 |
| N01 步驟 3 異人核定、期限未知 | _ready、_live，maker_cannot、caller_cannot、no_default、explicit_no_notification | 同人兼權或自填核准無效。缺政策、方案、通知判斷或期限顯示待核定。明示免通知亦須核定並通過修復驗證 |
| 核定後範圍改變 | Impact.digest、_recheck，scope_change、approval_bound、reapproval、withdrawn_decision | 11 種材料變動逐項驗證。舊核定失效，舊成功狀態和通知內容不再可用，保留原收據。重核不得挪用舊操作 |
| N01 步驟 4、E02 修復通過但通知未知 | _observe、_axes，verified_repair、normal_flow、only_delivery、misplaced_or_unverified | 無回執、逾時或只寄出皆未完成。雙對象查原 6 次，修復失敗、退回及補驗全保留。v12 雙軸完成並有 12 筆成功 audit／outbox，後續驗證失敗又回到未完成 |
| 限制資料隔離 | view、investigation、approved_notice，restricted_information | 普通授權只有狀態欄位，無權取調查歷程。核准通知只回指定操作的安全內容摘要。回應、重播、稽核和事件皆無調查代碼、受眾或證據 ID |
| 租戶與撤權 | execute、_preflight、_read，same_actor、cannot_rebind、default_deny、replay_and_read | 同人、案號、鍵在兩租戶各 v1 和各 1 筆成功 audit／outbox。拒絕原案錯置、非合成、無物件權限、停用或非人員、撤權重播、直送 bus |
| CAS、同鍵去重 | execute、store.execute，racing_verifications、replay_conflict | 兩執行緒相同版本只提交一次。另一筆同鍵取原回執，異鍵回版本衝突。同鍵變更內容拒絕 |
| 同交易回滾 | _handle、EventCatalog.validate，event_contract_rollback、handler_failure、withdrawal_during | 正式目錄缺約、錯誤 schema、讀取例外、核定撤回及材料變更保留原狀態、audit 和 outbox。修正後原鍵能首次提交。命令 403 只追加拒絕 audit |
| owner 自查兩項時序缺陷 | _recheck、_observe，approval_recheck、same_instant | 下表 5 例先失敗再通過。最末核定查詢變更範圍時，先前核定、查回執、普通投影及通知查詢均未拒絕。補上核定前後材料比對。同時點矛盾回執先前可覆蓋失敗，現在拒絕並保留失敗 |
| 同版獨審和 CI | PR head、handoff、GitHub bus | Antigravity2 審查、必要 CI 及 merge 依各自紀錄判定。交接前未將其列為通過 |

## 可重現檢查

程式及測試 head 為 `37f69b53afa226ca25b12eec9efefcb467e5a96a`，之後只新增提案和驗證文件。最終候選完整 SHA 由 PR 本文及本卡 handoff 的 `CANDIDATE_SHA` 記錄。以下命令在對應提交執行，Python 3.12.3、pytest 9.2.0。回歸已含專項，勿重複計數。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=':memory:'
T=tests/modules/recovery/test_ux5_security_incident.py
git diff --exit-code 37f69b5 HEAD -- apps/api/src/modules/recovery "$T"
python3 -m pytest -q "$T" -k 'approval_recheck or same_instant' --tb=short
python3 -m pytest -q "$T" --tb=short
python3 -m pytest -q tests/modules/recovery qa/test_ux_v4_recovery.py --tb=short
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check 1259772 HEAD
```

| 執行版本與範圍 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| 3a6a810 三個最小反例 | 3 | 0 | 0 | 0 |
| 9aa0b9f 專項 | 82 | 0 | 0 | 0 |
| 2d4c30f 專項 | 119 | 0 | 0 | 0 |
| 08d1a7339660451d2bff2a6ede2d25ad56980200 時序反例，119 例未選取 | 0 | 5 | 0 | 1 |
| 37f69b5 相同時序反例，119 例未選取 | 5 | 0 | 0 | 0 |
| 37f69b5 專項 | 124 | 0 | 0 | 0 |
| 37f69b5 recovery 加既有 QA | 359 | 0 | 0 | 0 |

回歸耗時 139.28 秒，1 則既有 Starlette TestClient 使用 httpx 的棄用警告。契約檢查退出 0，涵蓋 240 operations、407 schemas、64 events、447 正例及 475 反例。`9bdf467` 文件檢查因提案引用尚未加入的本文退出 1，加入後重驗文件通過，14 模組、240 API、224 驗收案例、182 筆追蹤。公開庫定向檢查 1,618 檔通過。兩者退出 0。

## 接回及未驗

S21.3 應分列已知與待查、處置與保全、待核定及失效、修補再驗、已寄送／已送達／未知與分軸完成。未建立畫面、截圖或正式 API。沒有修改現行 API、事件目錄、權限、migration 或外部專案。正式授權來源、適用政策及期限、調查資料保全、原件驗簽、跨來源一致性、資料庫交易與 RLS、HTTP、事件登錄、畫面和真實外部驗收均由母卡保留。未啟動產品或瀏覽器伺服器、Docker Compose，未操作真實帳號、系統或通知。
