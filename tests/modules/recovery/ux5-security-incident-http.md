# UX5-OPS-DEV-10｜UC-21-D 資安事件 HTTP 驗證

[UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) W04 接回 [S21.3](../../../docs/ux-v5/text/S21_3.txt) 資安事件分頁。Codex 首次交審，無前輪退修。Antigravity2 保留獨立審查。母卡候選、正式接線、營運與 UX 驗收均保留。

## 變更與版本

- 四項新增為[薄路由](../../../apps/api/src/modules/recovery/security_incident_http.py)、[專項](test_ux5_security_incident_http.py)、[契約提案](../../../database/proposals/ux-v5/ops/security-incident-http-contract.md) 與本文。提交前排除工作樹原有的 apps/admin/node_modules 連結。
- 隔離分支 `codex/ux5-ops-dev-10` 自 DEV-9 合併基準 `98a64a7676b30d3fe9a7259120842bde938b1b74` 起步。開工前核對單卡、並行任務、工作樹、遠端分支和 PR，無同名候選或重疊寫入。執行 `git fetch origin` 和 `git merge --ff-only origin/dev` 同步到實作 base `2315035d1fb08a8d95e3335b7362685ed96d67fc`，僅 pricing 前進。
- 對照[原稿第 412 行](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-21_Design.md#L412)、[UC-21-D](../../../docs/ux-v5/text/UC_21.txt)、[DEV-9](../../../database/proposals/ux-v5/ops/security-incident-contract.md) 和 [privacy_http.py](../../../apps/api/src/modules/recovery/privacy_http.py)。舊 [recovery/http.py](../../../apps/api/src/modules/recovery/http.py) 處理簽署、投遞和退款。搜尋 SecurityIncidents、approved_notice 和 security_incident，原呼叫端僅有 DEV-9 核心測試。既有 OpenAPI、權限矩陣、migration 及事件目錄亦無同等入口，無舊路由要移除。
- 程式及測試 head `4857d9c2fdb9e0f932aee3831ac5abb568704ef0` 後只增兩份文件。最終完整 head 由本卡 handoff 的 `CANDIDATE_SHA` 與 PR 本文記錄，可用下方命令核對。Git 作者和提交者沿用工作區預設 Claude2，各提交尾註均為 `LLM-Agent: codex`、本卡 ID、`Reviewer: Antigravity2`。Supervisor release 的 validate_task_eligibility 及 task_is_dispatch_eligible_for_agent 分別核對 owner、reviewer，均通過。

## 實際路徑與證據

專項用 FastAPI TestClient 和 [SyntheticAuthenticator](../../../apps/api/src/longhao_platform/app.py)，以實例限定合成人員。伺服器產生 correlation UUID，PlatformError 由隔離 app 的例外處理器回應。重用 [DEV-9 Case、Synthetic 和 catalog](test_ux5_security_incident.py)，真正執行 [SecurityIncidents](../../../apps/api/src/modules/recovery/security_incident.py)、CommandBus、[InMemoryAtomicStore](../../../apps/api/src/longhao_platform/store.py) 和 EventCatalog 驗證。只替代授權、材料、核定、證明、回執來源和本地提案事件 schema。每例結束確認 Synthetic.external_calls 為空，未接實際 provider。

| 驗收與觸發情境 | 路徑與專項測試名稱片段 | 基準缺口與隔離結果 |
|---|---|---|
| 唯一入口，N01 步驟 1–4，E01 範圍待查 | create_security_incident_router → execute，http_journey | 原 App 無路由。取得 v0 後以 HTTP 評估、圍堵、保全。保留已知人群和待查維度，拒核 409。材料換版重走控制，舊歷程完整，異人核定後獨立記錄修復與通知 |
| 認證、租戶、逐案授權 | principal、_facts，authentication_precedes、foreign_tenant、invalid_identifiers、grant_and_role、receipt_is_bound | 未認證 401，偽造租戶標頭 400。錯案、禁用、非人員、無角色 403。跨租戶有授權仍須原件相符，錯置 404。同案同人同鍵在兩租戶各自 v1，各 1 筆成功稽核和事件 |
| 一般、受限與核定投影 | view、investigation、approved_notice，investigation_not_disclosed、notice_and_lookup | 普通查閱僅 9 個欄位，查調查及通知須另有授權。只有 notice 權限仍可取得指定核定內容雜湊，無調查資料、受眾或正文。讀取不新增查回或寫入 |
| 嚴格輸入與防自核 | _headers、_payload、_ready，missing_precondition、invalid_preconditions、only_exact、json_is_bounded、duplicate_credentials、cannot_self_report | 缺一前提 428，格式錯誤、額外欄位、null、重複 JSON 鍵、超限或自報核定 422。缺核定證明 409，兼權製單人自核 403 |
| 撤權、材料變動和版本競爭 | _authorize、_recheck、store.execute，current_material、revocation_during、racing_http | 撤權後重播或讀取 403。查回途中撤權僅留拒絕稽核。政策變更 412、核定撤回 409，原完成值失效。兩執行緒競爭 v4，各組均只查原 1 次、提交至 v5 1 次，異鍵另一筆 412，同鍵另一筆取原收據 |
| E02 修復異常或原通知未知 | _observe、_axes，original_timeout、only_approved_original、http_journey、notice_and_lookup | 逾時留下 unknown。後續用新鍵查同一原筆後 v6 已送達，重播舊鍵回 v5 且不再查，同鍵異文或換版 409。錯誤操作在查回前拒絕，錯置回執不寫入。雙通知只查第二筆得 partial。完整流程保留 failed、passed、unknown、sent、delivered，最後才完成 |
| 原子性與副作用 | _handle、EventCatalog.require、store.execute，http_journey、absent_contract、Http.reject | 12 次成功對應同版本歷程、12 筆稽核、12 筆 outbox，逐筆核對人員、租戶、案號、關聯 UUID、最小事件。正式目錄缺約的首次與更新命令皆 500，狀態、稽核和 outbox 不變，恢復提案後原鍵首次成功。命令 403 僅追加拒絕稽核。發送、重送、停帳與系統異動皆 0 次 |
| 獨審及 CI | PR head、原生 handoff 和 GitHub bus | 只採計同候選的 Antigravity2 審查及必要 CI，合併 SHA 另記，提交本文時均未宣告通過 |

## 重現方式及實跑數

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1。第一個錨點先對平台 create_app 跑六例。全為路由缺失 404，無套件或 fixture 錯誤，不能據此推論曾有資料外洩。第二個錨點改在隔離 app 掛載提案路由，保留六例斷言。表中各版本可在對應提交的獨立 checkout 執行相同專項命令。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=':memory:'
T=tests/modules/recovery/test_ux5_security_incident_http.py
git rev-parse HEAD
git diff --exit-code 4857d9c2 HEAD -- apps/api/src/modules/recovery "$T"
python3 -m pytest -q "$T" --tb=short
python3 -m pytest -q tests/modules/recovery qa/test_ux_v4_recovery.py --tb=short
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check 2315035d1fb08a8d95e3335b7362685ed96d67fc HEAD
```

| 提交及範圍 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| 55114b2169ba4b7976a7ae107d1f5eeea12e27d4 原 App 六例 | 0 | 6 | 0 | 1 |
| 00378f5006622f8f72ca910b48bae1740d60f6d0 隔離六例 | 6 | 0 | 0 | 0 |
| 1049bea9 擴充流程、回滾和格式測試 | 56 | 0 | 0 | 0 |
| 4857d9c2 專項，fc26ac71 再跑相同結果 | 65 | 0 | 0 | 0 |
| 4857d9c2 recovery 加既有 QA，含專項 | 424 | 0 | 0 | 0 |

回歸耗時 174.65 秒，有 1 則既有 Starlette TestClient 使用 httpx 的棄用警告。契約檢查退出 0，涵蓋 14 模組、240 operations、407 schemas、64 events、447 正例和 475 反例。文件檢查通過，含 14 模組、240 API、224 驗收案例和 182 筆追蹤。公開庫定向檢查通過，共 1,628 檔。兩者退出 0。

## 留給母卡

本卡沒有共享 App 掛載、UI、瀏覽器截圖、migration、PG 或外部驗收。S21.3 需分列待查、圍堵、保全、核定失效、修復結果、通知未知／部分完成／已送達及最終完成。正式授權、原件驗證、期限政策、事件登錄、持久化交易和 RLS 仍待接回。共享中介層的 world.tick() 排除範圍見契約提案。未啟動產品、瀏覽器伺服器或 Compose，未改母卡、共享契約或外部專案。
