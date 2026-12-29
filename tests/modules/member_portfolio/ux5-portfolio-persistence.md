# UX5-MEMBER-DEV-9｜會員專屬投組持久化驗證

原卡 [UX5-MEMBER](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的交付、S09／S10 整合、FOUNDATION 與 RESEARCH 相依及全部外部驗收不變。本卡完成的是可獨立驗證的 PostgreSQL 儲存，**正式組裝尚未接線**。接回位置、欄位對應與錯誤碼見[儲存契約](../../../database/proposals/ux-v5/member/portfolio-persistence-contract.md#接線位置與前置條件)。

## 版本與範圍

- 基準為 `origin/dev@9e32f42a`。開工時查過該版的 `member_portfolio`、`ux-v5/member` 與 git 歷史，沒有同範圍的 PostgreSQL 實作。
- 候選完整 SHA 以 PR head 與 handoff 為準。Claude 為 owner，Claude2 獨審。
- 只新增五個檔案：[repository](../../../apps/api/src/modules/member_portfolio/postgres_repository.py)、[SQL 提案](../../../database/proposals/ux-v5/member/portfolio-persistence.sql)、儲存契約、[測試](test_ux5_member_postgres_store.py)與本文。沒有修改任何既有檔案。

## 開工時發現的缺陷

ux-v4 提案的工作區無法更新。它掛的 `core.touch_version()` 會讀 `NEW.id`，但工作區沒有 `id` 欄位，第二個命令起必定失敗。`test_ux_v4_version_trigger_could_not_update_a_workspace` 是最小重現。本卡在 ux-v5 提案內換成專用觸發器，舊提案未改。

## 逐項驗收

案例均在上述測試檔，都經由未修改的 `MemberPortfolioService` 與 `CommandBus` 執行。

| 驗收項 | 案例 | 實測結果 |
| --- | --- | --- |
| 重現遺失，改用 PostgreSQL 後可完整讀回 | `test_replacing_the_in_memory_store_*`、`test_another_process_*`、`test_reader_never_*` | 更換 `InMemoryAtomicStore` 後，授權與來源歷史都是空的，binding 為 None。改由另一個程序寫入 PostgreSQL 並結束後，本程序讀回兩版授權、兩版來源與目前來源。再加兩筆採納回報並重建服務，會員看到的內容完全相同（合成的權益到期時間除外）。 |
| 同一交易提交，任一步失敗全部不留 | `test_any_failed_write_*`（8 案）、`test_first_command_failure_*`、`test_state_the_tables_*` | 分別在七張表的寫入及提交時注入失敗，並以不回滾的 sequence 證明已觸發。各表筆數與狀態都不變，移除故障後原鍵可成功執行。 |
| 重送、409、412 | `test_replay_after_restart_*`、`test_receipt_lookup_*`、`test_existing_http_routes_*` | 重啟後重送回傳原版本、原回應與原事件 ID，各表筆數不變。同鍵異文為 409，舊版本為 412。現有 HTTP 路由的 ETag 與重播標頭也相符。 |
| 版本、錯誤碼、事件序號與指紋和 `store.py` 一致 | `test_versions_errors_events_*` | 同一組 18 個命令分別跑兩種儲存。結果、12 種錯誤碼、事件、稽核與指紋全部相同。稽核雜湊鏈可只用資料庫內的資料重算。 |
| 兩個連線只有一筆成功 | `test_two_connections_*`（3 案） | 首次建立與既有工作區各測一次，都是一筆成功、一筆 412。同鍵同時送出時 handler 只執行一次，另一筆為重播。 |
| 撤回後重啟，歷史保留且不可改 | `test_withdrawal_survives_*`、`test_missing_history_*` | `lookup_binding` 回傳 None，先前的授權、來源與回報不變。模組角色更新或刪除歷史因無權限被拒，超級使用者則被觸發器拒絕。歷史缺列時回 503。 |
| 跨租戶與錯誤角色 | `test_other_tenants_*`、`test_denials_are_kept_*` | 測試登入為非超級使用者且不可繞過 RLS。跨租戶讀不到也寫不進，其他模組對四張表沒有讀寫權限。超級使用者、可繞過 RLS、錯誤模組與不存在的登入都被 repository 拒絕。 |
| 拋棄式 PostgreSQL 16 以上實跑 | `cluster` fixture | PostgreSQL 16.2 實跑 26 案全數通過，沒有略過。缺少可用的伺服器時直接失敗，不會略過。 |
| 既有測試全數通過，斷言未放寬 | 見下節 | 既有測試檔沒有任何修改。 |

## 破壞測試

在獨立副本逐一移除保護後重跑本檔，確認案例會失敗：

| 破壞 | 失敗案例數 |
| --- | ---: |
| 沿用 ux-v4 的版本觸發器 | 18 |
| 移除版本比對 | 5 |
| 移除指紋比對 | 3 |
| 移除 advisory lock | 2 |
| outbox 直接用呼叫端的鍵 | 2 |
| 移除提交前的讀回比對 | 1 |
| 移除歷史連續性檢查 | 1 |
| 讀取改為 READ COMMITTED | 1 |
| 未登記者的拒絕仍連到 `core.actor` | 1 |
| 移除登入角色檢查 | 1 |
| 移除強制 RLS 檢查 | 1 |
| 歷史表多給 UPDATE、DELETE | 1 |
| 四張表開放其他模組讀取 | 1 |

## 重跑與結果

環境為 Python 3.12、psycopg 3.3.9 與 pgserver 的暫存 Unix socket 叢集。依序套用全部正式 migrations、ux-v4 提案與本提案，每個案例使用獨立測試庫，沒有讀取外部 DSN。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -ra tests/modules/member_portfolio qa/test_ux_v4_member_portfolio.py
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/check_public_repository.py
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 開工前 `tests/modules/member_portfolio` 與 `qa/test_ux_v4_member_portfolio.py` | 71 | 0 | 0 |
| 本版相同範圍 | 97 | 0 | 0 |
| 其中新增的 PostgreSQL 案例 | 26 | 0 | 0 |

四支檢查程式均退出 0。`validate_sql.py` 不含提案目錄，本提案由上述叢集實際套用。

另外確認本提案可與 M02 的 [pricing](../../../database/proposals/ux-v5/pricing/quote-lifecycle.sql)、[subscriptions](../../../database/proposals/ux-v5/subscriptions/subscription-persistence.sql) 提案在同一資料庫套用，沒有名稱衝突。

## 未驗項目

- 同版託管 CI、獨審與 merge 由原流程收錄。
- 資格、來源、決策、身分與稽核鏈都是合成替身。沒有連正式資料庫，也沒有測容量、備份還原或正式 migration。
- 正式組裝、事件派送、S09／S10 畫面與母卡驗收不在本卡範圍。前置條件列在儲存契約。

---

## UX5-MEMBER-DEV-13 擴充驗證

- 基準：`origin/dev@5be3f5a444ff74f5df0a9fc0d9a275f8443db629`，分支 `antigravity2/ux5-member-dev-13`。
- 提案 [`portfolio-persistence.sql`](../../../database/proposals/ux-v5/member/portfolio-persistence.sql) 新增：`internal_business_analysis` scope CHECK（G16）、`source_conflict jsonb` 欄（G8）、`contract.member_portfolio_agent_claim` 跨會員並行唯一鎖表（G2），以及三張強制 RLS append-only 歷史表：`member_portfolio_reference_request`（G21）、`member_portfolio_data_request`（G6）、`member_portfolio_discrepancy`（G18）。強制 RLS 檢查表數由 8 增至 12。
- 新增案例 `test_dev13_agent_claim_enforces_concurrent_cross_member_uniqueness_and_new_tables`，驗證跨會員並行搶占同一專屬 `agent_ref`（恰一成功、一筆 `409 MEMBER_AGENT_REF_CONFLICT`）、來源衝突與資料更新請求重啟保留，以及 G21 `pending_unknown` 重啟後僅查詢原請求收斂為 `reference_confirmed`（並抓出且修復 `service.py` `_latest_reference_requests` 需依 `request_id` 收斂最新狀態的缺陷）。
- 實跑：`test_ux5_member_postgres_store.py`（`pgserver` PostgreSQL 16.2）**27 passed, 0 failed**（49.95s）。
- 仍未套用至主 `database/migrations/`，正式接線與保存政策待 steward 與母卡核定。
