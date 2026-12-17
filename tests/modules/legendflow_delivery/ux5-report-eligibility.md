# UX5-DELIVERY-DEV-3｜共用正式研究取用

接回原卡 `UX5-DELIVERY` 的 **W01**（UC-08-A、UC-08-D，UXG-06，S08.1／S08.2）。本卡驗證平台端 `GET /api/v1/member/reports/{report_version_id}/access`。保留原卡、其候選及外部驗收。

## 基準與最小反例

- 指定工作樹的 `codex/ux5-delivery-dev-3` 及同步時的 `origin/dev` 基準均為 `c80cd53d85c7afd5c504877590446c9b415e410b`。只加反例的提交為 `e37feaf2d2256b8f7c1cf31979397e7ee23b455a`。可在隔離工作樹分別對該提交和修正版執行 A。
- 修前依正式流程讓甲取得有效契約，經 M07 覆核、簽章驗證及 M08 自動發布，之後乙才取得同服務的有效權益。只有甲有 delivery。乙查詢私人 feed 為空，查確切版本卻收到 `403 report_access_not_entitled`。A 退出 1，1 failed。失敗斷言為 `403 == 200`，前置的發布、權益、交付和 feed 斷言均通過。
- 首次修後在 `50f04bfa04bbb039860bdac51b6f2098e116c4ca` 以原始案例執行 A，1 passed，退出 0。最後程式及測試 head 為 `67bc44e933caf6a4e7f6bba9cacaba9adcd2a604`，B–H 使用該版。含本文件的候選完整 SHA 見同一分支的 PR head 與本卡 handoff 的 `CANDIDATE_SHA`。合併提交另記。
- 修正版加驗不同報價（合成年費 36,000 與 24,000）仍取同一內容摘要，乙沒有新增私人訊號。有效的其他服務無法讀取不匹配的已簽版本。

## 依據、變更與驗收

修改僅限 `apps/api/src/modules/legendflow_delivery/{service,ports,plugin}.py`、`tests/modules/legendflow_delivery/{test_uat.py,test_ux5_report_eligibility.py,ux5-report-eligibility.md}`。核對 M09 任務包、`project/ux-v5-workpackets/UX5-DELIVERY.md`、`docs/ux-v5/text/UC_08.txt`、OpenAPI 及 `config/rbac-matrix.csv`。本卡首輪交審，沒有前輪退修。

| 驗收與觸發 | 正式依據與修正處 | 修前與修後證據 | 檢查與限制 |
|---|---|---|---|
| 已發布後新加入，沒有私人交付 | `plugin.register`、`http.create_fastapi_router` → `M09Controller` → `request_member_report_access`。以 `PublicationPort.report_eligibility` 取代掃描 delivery，私人 feed 不變 | 上述反例從 403 變為 200，乙有票證，feed 仍空 | A、B 的 `test_member_joining_after_publication_can_read_shared_report_without_delivery`。TestClient 走實際 plugin |
| 版本與授權可追溯 | `SyntheticReportEligibility._signed_report/_scope/_published` 讀 M05 來源、M07 簽署版本與原始 manifest、M08 verified_reports 及 published 記錄。核對簽章、內容、時窗、政策及受眾快照摘要 | 先前交付含報告 ID 就可能入選。現在僅核對確切版本。成功的 `audit_access_id` 直指稽核列，含版本、發布、簽章、政策摘要、權益 ID／版號和決策 ID，不存下載網址 | B 的 `test_inconsistent_live_evidence_vetoes_even_an_existing_delivery`、`test_report_store_must_match_before_signing`。不以建議引用或新版替代原版 |
| 同會員有其他權益、已過期或撤權 | `resolve` 用 M07 已簽 `audience_policy.service_codes` 匹配 M02 `feature_code`，取有效契約、服務期間、當前 active 權益、限制與決策。沿用 M08 `availability` 及適用的公司服務核准 | 其他服務、eligible、過期、尚未生效、限制或撤權均拒絕。短票取 120 秒及各有效期限的最早者。簽發器收到同一摘要和期限 | B 的不同服務及到期案例，E 的跨模組回歸。未變更定價或歷史保留政策 |
| 私密資料、錯本人與跨租戶 | `context_resolver`、可信連結、M01 客戶、檔案擁有者與分類均須相符。一般研究不得含私密報告或私密佐證。專屬 member 與受限 model 不能借用共用資格，須通過 M08 `resolve_signed_audience` 的當前本人綁定或訂閱核對 | 原本依私人交付判斷。修後已有交付也不能讀私密混入、未知分類或他人資料。保留既有經核准本人專屬取用 | B 的 `test_actor_tenant_and_customer_are_all_bound_to_the_request`、`test_a_delivery_never_promotes_private_or_unknown_material`，E 的專屬本人及他戶對照 |
| 撤銷、來源失效與拒絕稽核 | 核對 M07 revocations、M08 核驗與撤銷、M09 撤銷事件。失敗在原交易回滾後獨立寫入稽核 | 延遲合成事件轉送，透過正式命令停乙權益、撤銷簽章，分別立即拒絕，事件抵達後仍拒絕。來源失聯及不一致均不簽發取用票證 | B 的 `_denied` 逐次核對 403、不含內容或網址、簽發次數 0、唯一相同 correlation 的 denied 事件及租戶、actor、版本 |
| 接線、呼叫端及既有交付 | `ReportEligibilityPort` 是既有唯讀發布 port 的必要成員。測試用 `FakePublicationPort` 預設空來源，未明示授權即拒絕。更新 plugin、UAT 與下載簽發唯一呼叫端 | 檢索所有 `LegendflowDeliveryService` 建構點，原 `conftest.py` 和 `test_security_automation.py` 依舊透過發布 port 注入，無需新增參數。production 也單獨拒絕假資格來源 | B、C、D、E。沒有舊資格備援或新增共享投影 |
| 同版獨審與必要 CI | Claude 與既有 GitHub bus | 交接時待審及待驗，未代簽 | 由 candidate lifecycle 核對同一 SHA，保留合併與母卡外部驗收 |

## 可重跑檢查

工作樹根目錄，Python 3.12.3、pytest 9.2.0、Node v22.23.5。B–H 退出 0，B–E 無失敗或跳過。Python 測試有 Starlette TestClient 使用 httpx 的棄用警告。通過數各自列示，未重複加計窄範圍測試。

| 編號 | 命令 | 結果 |
|---|---|---|
| A | `PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/modules/legendflow_delivery/test_ux5_report_eligibility.py` | 舊版退出 1，新版退出 0，詳上方兩個提交 |
| B | `PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/modules/legendflow_delivery` | 123 passed，含 40 項本卡測試 |
| C | `node --test tests/modules/legendflow_delivery/ux5-partial-recovery.test.mjs` | 17 passed |
| D | `node --test tests/modules/legendflow_delivery/ux5-document-reload-recovery.test.mjs` | 10 passed |
| E | `PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/e2e/ux4_uat/test_decision_receipts.py tests/e2e/ux4_uat/test_bound_receipts.py qa/test_ux_v4_delivery.py qa/test_synthetic_world.py qa/test_ux_v4_member_research.py tests/modules/publication/test_uat.py tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_research_access_and_return --tb=short` | 46 passed |
| F | `python3 scripts/validate_contracts.py` | 14 模組、240 operations、406 schemas、64 event contracts，正例 447、反例 475 |
| G | `python3 scripts/check_public_repository.py` | 指定公開倉庫檢查通過 |
| H | `git diff --check origin/dev...HEAD` | 無空白錯誤 |

## 邊界與接回

- HTTP 仍使用 customerBearer、member／self 與原 `AccessTicket`。無外部 API、事件、資料庫、migration 或 UI 變更。內部下載 port 新增唯讀摘要核對，簽發時須綁定同一摘要和到期時間。回退採版本回退，無資料轉換。
- 合成身分、資產、簽章供應商、付款及下載代理，僅在記憶體組合。異常讀值由合成 provider 的副本或失聯回應注入，沒有直接寫其他模組資料。原授權與拒絕流程實跑。C、D 用 Vite 記憶體 bundle 和 JSDOM、模擬 HTTP。E 的 Windows 情境只建離線 fixture，沒有監聽埠。
- 真實 LegendFlow 與下載來源為 NOT_CONNECTED，production 尚須實際授權資料來源、儲存與稽核持久化、短票簽發及下載時重新授權。未在 VM 跑 PostgreSQL、瀏覽器、開發伺服器或 Compose。畫面、歷史版深連結與完整外部驗收由母卡保留。未修改 Pantheon、LegendFlow 或 Agora／Servant。
