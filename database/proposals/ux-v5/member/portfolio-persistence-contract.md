# UX5-MEMBER-DEV-9｜會員專屬投組 PostgreSQL 儲存契約

母卡為 [UX5-MEMBER](../../../../project/ux-v5-workpackets/UX5-MEMBER.md)。本提案把 UC-09、UC-10 的授權歷史、來源版本與採納回報存進 PostgreSQL。**SQL 尚未套用，正式組裝也尚未接線**，目前執行中的服務仍使用程序內儲存。

- SQL：[portfolio-persistence.sql](portfolio-persistence.sql)
- 實作：[postgres_repository.py](../../../../apps/api/src/modules/member_portfolio/postgres_repository.py)
- 驗證：[ux5-portfolio-persistence.md](../../../../tests/modules/member_portfolio/ux5-portfolio-persistence.md)

## 套用順序

`database/migrations/` 全部，接著 [001_member_portfolio.sql](../../ux-v4/member_portfolio/001_member_portfolio.sql)，最後是本提案。只能套用一次，重複套用會失敗並整筆回滾。三張歷史表新增的 `workspace_version` 沒有預設值，表內已有資料時會直接失敗，須先由資料 steward 核定回填來源。

本提案補上 001 缺少的四件事：

| 項目 | 原因 |
| --- | --- |
| 三張歷史表的 `workspace_version` | 001 只有時間欄位可排序來源與回報，時間相同時順序不定。每個成功命令只追加一列歷史，因此記下該命令產生的版本。 |
| 工作區專用的版本觸發器 | 001 掛的 `core.touch_version()` 會讀 `NEW.id`，但工作區沒有 `id` 欄位，任何更新都會失敗。新觸發器保留相同的遞增語義，並固定租戶、契約、客戶及投組參照。 |
| 外鍵索引 | 001 只有採納歷史一個索引。 |
| `longhao_m02` 權限 | `0004` 的授權不涵蓋之後建立的表。歷史表只給 SELECT、INSERT。工作區另可更新五個欄位，版本與時間只由資料庫產生。沒有 DELETE，也不開放給其他模組。 |

## 資料對應

| 服務狀態 | 儲存位置 |
| --- | --- |
| `authorizations[]` | `member_portfolio_authorization`，依 `authorization_version` 讀回 |
| `source_history[]` | `member_portfolio_source_revision.snapshot`，依 `workspace_version` 讀回 |
| `portfolio` | `member_portfolio_workspace.source_snapshot`，必須等於最後一筆來源歷史 |
| `adoption_reports[]` | `member_portfolio_adoption_report`，`authorization_version` 由授權表取得 |
| aggregate 版本 | `member_portfolio_workspace.version` |

`customer_id` 取自同租戶的 `contract.contract`。工作區的 `current_analysis_grant_id` 對應最新授權，撤回全部用途後為空值；其餘投影欄位對應目前來源。

讀取時會核對歷史版本是否從 1 連續到目前版本，以及目前來源是否為最後一筆。不符就回 503，不會把缺漏的資料當成現況。寫入後會在同一交易讀回比對，之後若服務新增了這四張表存不下的欄位，命令會回 500 並回滾，不會等到重啟才發現遺失。

## 交易與錯誤

稽核、事件與收據沿用 `core.audit_event`、`core.outbox`、`core.idempotency_record`。每次呼叫使用一條新連線與一筆交易：

1. 檢查登入不是超級使用者、不可繞過 RLS，且屬於 `longhao_m02`；切換角色、設定租戶，並確認八張表都強制套用 RLS。
2. 依序鎖定收據鍵與工作區。兩者都用 advisory lock，因為首次寫入時沒有列可鎖。
3. 查收據、比對版本，再呼叫原有 handler。本檔不含授權或來源的業務規則。
4. 寫入工作區、歷史、outbox、收據與稽核後一起提交。

| 情況 | 結果 |
| --- | --- |
| 同鍵同內容 | 回原結果與原事件 ID，`replayed` 為真 |
| 同鍵不同內容 | 409 `IDEMPOTENCY_PAYLOAD_CONFLICT` |
| 版本過期 | 412 `STALE_AGGREGATE_VERSION` |
| 版本為負、鍵格式不符、浮點數 | 422、428、422，代碼與 `store.py` 相同 |
| 連線、鎖定逾時或提交失敗 | 503 `MEMBER_PORTFOLIO_PERSISTENCE_UNAVAILABLE`，可重試。提交結果可能未知，只能用原鍵重送 |
| 約束、權限或資料不一致 | 同上代碼，但標示不可重試 |

指紋、事件序號、payload 摘要與稽核雜湊的算法都與 [store.py](../../../../apps/api/src/longhao_platform/store.py) 相同。有兩處因資料庫約束而不同：

- `core.outbox` 的鍵在同租戶同 producer 內唯一，而呼叫端的鍵只屬於單一操作人與操作。因此事件的 `idempotency_key` 改用操作人、操作與原鍵的摘要，再加序號。
- `core.audit_event.actor_id` 必須是已登記身分。未登記者遭拒時仍會留下稽核，但 `actor_id` 為空，並加註 `ACTOR_NOT_REGISTERED`。

## 接線位置與前置條件

後續接線在 [contracts_entitlements/plugin.py](../../../../apps/api/src/modules/contracts_entitlements/plugin.py) 的 `register`，也就是目前建立 `MemberPortfolioService(runtime, ...)` 的地方。不可直接替換 `runtime.store`，其他模組仍在使用它。做法是給會員服務專用的儲存與命令匯流排：

```python
store = PostgresRepository(runtime.catalog, PostgresConfig(dsn=dsn, chain=audit_chain))
host = SimpleNamespace(store=store, commands=CommandBus(store))
service = MemberPortfolioService(host, eligibility, inputs)
runtime.include_router(create_member_portfolio_router(runtime, service))
```

接線前仍缺以下項目，均不在本卡範圍：

- **資格與來源介面**：現有的 `MemberEligibilityPort`、`MemberInputPort` 只有合成實作，且只在合成環境掛載。
- **稽核鏈**：`longhao_m02` 不能讀 `core.audit_event`，須由平台提供 [AuditChain](../../../../apps/api/src/modules/audit/repository.py)。實作必須在同一條連線上鎖定並回傳前一筆雜湊。目前只有測試替身。
- **身分登記**：會員、主管與顧問都須先存在於 `core.actor`。該表的類型只有 `human` 與 `service`，會員客戶如何登記待身分 steward 決定。未登記者的命令會失敗。
- **契約資料**：`contract.contract` 須已有該契約，因此 M02 契約本身也要先持久化。
- **事件派送**：`EventDispatcher` 只讀 `runtime.store`，不會取用這裡的 outbox，須由正式 publisher 處理。

程序內的既有資料不會搬移。本提案不做雙寫，也沒有備援讀取。

## 待決事項

- 正式 migration 編號，以及上述四張表納入資料目錄。
- 保存期限與刪除政策。收據目前設為不過期，清理須先協調。
- `longhao_audit` 是否需要讀取這四張表。本提案沒有授予。
- 工作區清單每個契約各讀一次資料庫。契約量大時應改成批次讀取，這需要修改 `service.py`。

## UX5-MEMBER-DEV-13 擴充（尚未套用）

- `contract.member_portfolio_authorization` 的 `scopes` CHECK 擴充允許 `'internal_business_analysis'`（G16）。
- `contract.member_portfolio_workspace` 新增可空 `source_conflict jsonb` 欄位並授予 `longhao_m02` INSERT/UPDATE（G8）。
- 新增 `contract.member_portfolio_agent_claim`（`PRIMARY KEY (tenant_id, agent_ref)`），在資料庫交易層阻止跨會員並行共用同一專屬 `agent_ref`（G2）。
- 新增三張僅追加（append-only）歷史表，皆啟用強制 RLS 與不可變觸發器並計入 `workspace_version` 連續性核對：`contract.member_portfolio_reference_request`（G21）、`contract.member_portfolio_data_request`（G6）、`contract.member_portfolio_discrepancy`（G18）。
- `PostgresRepository._connection` 檢查的強制 RLS 表數由 8 增為 12。

### DEV-13 第四輪增補

最終提案覆蓋 15 張強制 RLS 表。除上述表外，會員刪除請求進入 `member_portfolio_privacy_request`，契約側待辦進入 `member_portfolio_remaining_review`，契約角色核定的結果進入 `member_portfolio_review_resolution`。最後一張表按租戶及 review_id 唯一，引用原待辦，與工作區版本、稽核、outbox、冪等回執同一交易。核定不會刪除原評估或代替隱私案件的審核。

- 服務暫停或終止各依事件 ID 產生獨立交接。重放相同事件沿用原交接。既存交接不重編。
- 工作區 `source_conflict.history` 保存較早的核定與來源 ID。只向畫面傳目前矛盾。差異案 payload 的私有欄位保存來源快照及當時讀者可驗的對帳版次和摘要，HTTP 投影排除私有欄位。未知基準不得直接核成更正版。
- 未知建立回執及錯配均阻止重新建立，查詢仍待定不寫入新版本。既有錯配資料應先核對原建立請求，勿重發。
- 僅用於從既有 migration 起建的隔離測試庫。已部署舊提案的庫需要 steward 另行核對升級與歷史回填，不能重跑整份提案。
