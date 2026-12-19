# UX5-CATALOG-DEV-5｜服務影響預覽核心

母卡 [UX5-CATALOG](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 保留完整交付及外部驗收。本卡只交付 M05 服務層的唯讀查詢。Codex 實作，Antigravity2 獨審。

## 接回 S02.2

[畫面規格](../../../project/reviews/2026-12-15-ux5/screen-acceptance.json) 的 S02.2 右欄「影響對象與數量」接在選定版本後、提交決定前。現行 `/catalog` 經 `PortfolioCatalogScreen`、`CatalogWorkbench.reviewBinding` 開啟 `CatalogReviewConfirmation`，該面板目前仍提示另行評估。日後由母卡在此顯示查詢結果，再次確認時重新取證。現有 `FetchCatalogApi.list/get/review` 與 `CatalogController._dispatch` 均沒有此查詢。

| 原流程 | 本卡供應 | 母卡仍需處理 |
|---|---|---|
| UC-02-B 步驟 2，E01／E02 | 依外部模型 ID 和租戶分列既有服務、待簽申辦的引用及版本。變更分類與處理方式列為待判 | 前後差異、風險重大性、通知或同意方案、核定及 UC-03／04 交接。改名不會在此觸發重評 |
| UC-02-C 步驟 1–2，E01／E02 | 新售處理與既有服務分開。無效類別、過期或不完整來源不能證明影響件數 | 待交付投資建議、限制範圍、生效時間、還原前的權利及條件核對。沒有恢復、轉移或補發功能 |

## 查詢與資料邊界

- [service.py](../../../apps/api/src/modules/catalog/service.py) 的 `PortfolioCatalogService.preview_service_impact` 取可信 `ActorContext`、所選 `record_id`、`expected_version`、`expected_portfolio_ref`、`expected_source_snapshot_sha256`。依 `_require_staff` 先查既有員工角色，再要求精確的 `catalog:service_impact:read`。這是本機 port 的保守授權條件，尚未列入正式 RBAC。現有 `pantheon_intake/plugin.py` 的 `_pantheon_resolver` 未發此 scope，`register` 仍以原參數建構服務。未擴張任何現有角色。
- [service_impact.py](../../../apps/api/src/modules/catalog/service_impact.py) 的 `ServiceLinkPort.read` 每次都須依租戶、操作者、角色、範圍、用途與模型重查授權，拒絕時拋 `ForbiddenError`。回傳的 `ServiceLinkSnapshot` 必須對應原請求。每列核對租戶及模型，只接收有效服務或待簽申辦的物件 UUID、正整數版本。沒有會員姓名或聯絡資料，不按 pool、名稱或風險級距推測對象。
- 授權範圍內兩類資料都完整，且有正整數來源版、帶時區的觀測時間與有效期限，才可回傳 `known`。有效區間為 `observed_at <= now < valid_until`，由來源給期限。已證實的空集合有零件及空清單。未接線、來源失聯、過期、資料不全或混入異租戶／異模型時，首次讀取為 `unknown`，兩欄、關聯快照及預覽摘要均為 null，不展示部分結果。
- `CatalogRepository.read` 在 port 呼叫前後重查 `(tenant_id, record_id)`、同模型最新未隔離來源、審查版與公開上架版。查詢期間不持有型錄鎖。隔離紀錄拒絕預覽，歷史版仍可循原 history 查閱。已知結果的 `preview_sha256` 綁定授權上下文、型錄與來源摘要、關聯版本、時間窗及排序後的兩類明細。帶 `expected_preview_sha256` 重查時，結果變動或已不能證實會拋 `StaleVersionError`，須清除舊結果並重讀。摘要不能用來授權或核准。
- 保留 `PortfolioCatalogRecord.to_staff_api`、`list_staff/get_staff/history/list_public/review` 的契約。只增選用建構參數和服務查詢，未新增路由、事件、共用 schema 或 migration。[M05 SQL 提案](../../../database/proposals/M05/002_portfolio_catalog.sql) 的租戶、模型、快照版本唯一鍵及不可變來源只供核對，未執行 PG 或 RLS 測試。回退可移除此查詢及選用注入，無資料回填。

## 版本及重跑

分支 `codex/ux5-catalog-dev-5`，同步 `origin/dev` 的 base 為 `84561a0df8bc2d6a5db201770eaf2c070e7fd797`，包含 `ad7be504cec4d948ee419dec81061e519f4a34e4`。下列版本皆為同分支的檢查點。最後一筆只新增本文件，完整候選 head 以本卡 handoff 的 `candidate_sha` 與 PR head 核對，獨審、CI checkout 及 merge SHA 分開由原流程留存。

| 版本 | 實跑記錄 |
|---|---|
| A `d456aa804788f858a76b4ed66992ee982760dbe1` | 僅加最初三例。專項加 `--tb=short`，exit 1，3 fail、0 skip。基線缺預覽方法及注入參數，無從宣稱已有洩漏或錯誤零件數 |
| B `33b6e17380bf964c447f40092f755ca5b0e75b01` | 接通服務與 port，同三例 exit 0，3 pass、0 skip |
| C `65479638ce64f1e8760723107b49f7dafbf76d34` | 擴充測試。下列窄範圍 exit 1，2 fail、7 pass、40 deselected、0 skip。字串 scope 誤入 port，布林版號誤認整數 1 |
| D `7661aa938364b096802dbc51757d320a98e3258d` | 修正型別。窄範圍 exit 0，9 pass、40 deselected。專項 exit 0，49 pass。指定回歸 exit 0，56 pass、0 fail、0 skip，1 個既有 Starlette TestClient 使用 httpx 的棄用警告。diff 檢查 exit 0 |

```bash
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q -ra -p no:cacheprovider tests/modules/catalog/test_ux5_service_impact.py -k 'denied_or_revoked or wrong_revision_type or expire_while' --tb=short
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q -ra -p no:cacheprovider tests/modules/catalog/test_ux5_service_impact.py
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q -ra -p no:cacheprovider tests/modules/catalog qa/test_ux_v4_catalog.py
git merge-base --is-ancestor ad7be504cec4d948ee419dec81061e519f4a34e4 HEAD
git diff --check 84561a0df8bc2d6a5db201770eaf2c070e7fd797 HEAD
```

## 驗收逐項對照

[專項測試](test_ux5_service_impact.py) 用既有 `catalog_snapshot`、正式 `ingest_snapshot/review` 路徑和記憶體 `CatalogRepository`，僅注入合成關聯 port 與時鐘。下表列測試函式的關鍵字，可用 pytest 的 `-k` 選取。

| 驗收／觸發 | 依據及結果 | 證據及限制 |
|---|---|---|
| 1 受授權查詢與來源摘要 | `preview_service_impact` 綁定可信上下文與所選版本。D 通過 | `only_proven_services`、`wrong_source_digest`。HTTP 與正式畫面待接 |
| 2 唯讀且有版本的關聯 | `ServiceLinkPort.read` 只讀查詢，`_invalid_reason` 檢查來源版、時間窗、逐列身分與完整性。C → D 修正布林版號 | `wrong_revision_type`、`invalid_evidence`、`expire_while`。正式跨模組 provider 尚未提供 |
| 3 未知、跨租戶、撤權 | A → B 三例中的缺來源及同模型異租戶通過。C → D 修正 scope 判斷。拒絕時 `_deny` 只加一筆無物件 ID 的拒絕稽核，跨租戶查無紀錄不呼叫 port | `missing_source`、`same_model_in_another_tenant`、`mixed_or_duplicate`、`only_verified_empty`、`denied_or_revoked`、`provider_rechecks`、`outage`。真實撤權依授權來源 |
| 4 只預覽與列出待判 | `project_service_impact` 僅輸出有據引用、數量與待判事項。D 比對完整 store，型錄、歷史、回執及 outbox 業務增量均 0 | `only_proven_services`、`listing_review_version`、`assert_only_denial`。無核准、建約、改權益、重評工單或通知 |
| 5 舊版、異模型、摘要不符 | A → B 換版例通過。D 同紀錄審查、來源新增、前一公開版暫停、授權或關聯快照變更均不可沿用。原審查仍可重播 | `new_source_revision`、`version_race`、`specific_to_authorization`、`changed_association`、`wrong_source_digest`、`quarantine`。用真實命令交錯，未驗跨庫交易 |
| 6 同候選回歸、獨審及 CI | D 的 49 個專項與 7 個既有測試均通過。送審前核對提交作者、原生角色資格與容量 | `test_ux5_review_inflight.py`、`qa/test_ux_v4_catalog.py`。同候選 Antigravity2 獨審及 hosted CI 另待紀錄 |

母卡的核定處理方案、LegendFlow 等外部回執、正式畫面與實機驗收仍未完成。本次未啟動伺服器、瀏覽器或容器，未修改任何外部專案。合成 port 結果不抵母卡的 `operational_acceptance_sha` 或 `ux_v5_acceptance_report`。
