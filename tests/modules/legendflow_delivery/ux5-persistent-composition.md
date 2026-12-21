# UX5-DELIVERY-DEV-8 驗證紀錄

原卡 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 W02 逐會員狀態、W03 原筆查詢與拒送、W04 撤回與更正。資料表、交易、身分與部署前提見[提案契約](../../../database/proposals/ux-v5/delivery/persistence-contract.md)。本次未改母卡或其候選。

## 來源與重現

Codex 在 `codex/ux5-delivery-dev-8` 的原生租約 `codex-20261221T175144Z-812d2bab` 開工，核對時同卡 running worker 只有一位。基準 `origin/dev` 為 `74193271ac02e968a9fdd27d3146c83d98e98bd5`。DEV-7 [PR 357](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/357) 合併 `c85b65b700a344434b5a56d2d6726e8b5455c49d` 已在基準中。

保留 Claude 原分支 `claude/ux5-delivery-dev-8`。比對封存 `20261221T174538Z-claude-ux5-delivery-dev-8-1797875138937721190` 的 manifest、git-status、git-diff 與 files。repository、service、consumer、tasks 改動前後 blob 各自吻合，共 +80/−41。以整檔接回這四份和 postgres_repository、composition、persistence.sql、兩支測試，未重套 patch，未帶入 scratch 或 node_modules。原樣保存在 `c98afdc558876b846847da071fb5a5a8e496d9cd`。

在基準的乾淨工作樹執行以下命令。兩次 Python 獨立建立服務與記憶體 repository，首個程序實際 dispatch，下一個程序只讀。兩者退出碼均為 0，deliveries、jobs、outbox 從 1、1、1 變成 0、0、0。這是可重現的遺失行為。

```bash
M=tests/modules/legendflow_delivery
for action in write read; do
  PYTHONPATH="$M:apps/api/src:." python3 - "$action" <<'PY'
import os, sys, conftest as c
env = c.m09.__wrapped__()
if sys.argv[1] == "write":
    c.seed_publication(env)
    c.set_entitlement(env)
    print(c.dispatch(env))
s = env["repository"].snapshot()
print(os.getpid(), len(s.deliveries), len(s.jobs), len(s.outbox))
PY
done
```

## 平台接線待補

`apps/api/src/longhao_platform/app.py:125` 的 `PlatformRuntime.discover_modules` 匯入 `modules.legendflow_delivery.plugin` 後呼叫 `register(self)`。在原稿和本次工作範圍中，`apps/api/src/modules/legendflow_delivery/plugin.py:324–335` 無條件建立 InMemoryRepository 與 fake ports。以下實測為關閉 synthetic 且未提供受信 host 的反例。

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
from types import SimpleNamespace
from modules.legendflow_delivery.plugin import register
for mode in ("test", "production"):
    routers = []
    runtime = SimpleNamespace(config=SimpleNamespace(environment=mode, synthetic_providers=False),
                              include_router=routers.append)
    try:
        register(runtime)
        print(mode, len(routers))
    except RuntimeError as exc:
        print(mode, str(exc))
PY
```

反例退出 0，test 掛一個記憶體路由，production 拒絕 fake。欲接通既有平台，只需 Supervisor 核對並在本卡增列 `apps/api/src/modules/legendflow_delivery/plugin.py`。建議明示 synthetic 且非 production 才進原合成世界。configured 模式從受信啟動端取得 M09Host 與身分解析器，缺件拒絕，在 `runtime.include_router` 掛一次路由。可用 `bootstrap(discover_modules=False)` 注入後呼叫現有 discovery，使用本卡測試檔驗缺件、已組裝、租戶與身分隔離。尚無此檔寫入範圍，未改入口或用 monkeypatch 替換 discovery。

## 逐項定位與驗證

下列版本是 owner 開發與回歸紀錄，未經獨審。首輪實跑以原稿為準。表內的窄測使用同一列所指測試函式搭配 `python3 -m pytest -q --tb=short`，舊版為將對應新案例放到指定程式版本重現。初次輸入錯誤另列，不計入缺陷重現。

| 觸發情境與母卡位置 | 程式與驗證位置 | 舊版觀察及本輪結果 | 尚待驗證 |
| --- | --- | --- | --- |
| W02 既有路由逐會員分流 | `composition.M09Host`、`service.list_deliveries/get_member_feed`、`test_routed_two_members_recover_original_without_resend` | 基準重建遺失狀態。實際掛載既有 FastAPI router，兩位會員分別 accepted 與 unknown，staff 查原筆 202，同鍵重播、異內容 409、會員查 staff 403、失權會員偽造 customer_id 仍無資料。outbox 轉送五個事件，再次執行零個 | 平台 plugin 缺口如上，實際外部 host 未驗 |
| W02/W03 獨立程序重建 | `postgres_repository._Unit.load/flush`、`test_ux5_postgres_recovery.py` | 原稿第一次 PG 套件 2 敗。補 webhook 服務 actor，舊 nonce 驗 401，合法重播另簽新 nonce。第二次重派觸發 core.touch_version，原有兩張投影缺 id。修正後 3 過，spawn 且每個程序僅一個任務。讀回 delivery、attempt、receipt、job、索引與狀態。成功交付無新工作 | 供應商結果使用 fake |
| W03 原子性 | `consumer.consume`、`service.prepare_dispatch/_run_command`、`_Unit.save_inbox/save_idempotency/save_audit/save_outbox` | 72c8a968 的 `-k commit_failure` 兩敗，inbox 提交失敗仍留 message、job、projection、outbox，命令另留一筆失敗稽核。fb29aab5 兩例修復，合併既有命令與 UAT 共 63 過。另驗 webhook 提交故障，nonce、receipt、狀態、稽核及 outbox 一起回滾，同請求可重跑 | 使用測試限定 deferred constraint trigger 及不回滾的序號證明實際進入 commit |
| W03 同鍵、異內容與版本 | `PostgresRepository._run`、`service.reconcile_delivery`、`test_concurrent_same_idempotency_key_single_effect`、`test_version_race_with_distinct_keys_rejects_one_writer` | 兩個獨立 repository 同鍵只提交一個 attempt 和一筆冪等收據。一個回放，異內容拒絕。不同 key 同版同時查 provider 後回 202、412。inbox 另測 version 7 與 sequence 1 並拒絕同 ID 改版本 | 外部 lookup 可以多次 |
| W03 原筆恢復、W04 停止派送 | `service.lease_jobs/process_job`、`test_restart_refuses_stale_authority`、`test_worker_crash_after_send_recovers_lease_by_lookup_only` | c3ada18a 換報告版本及合約終止後仍送出、供應商收件後本機 commit 故障無法接手。該組 3 敗 3 過，修正於 4ffc7c74 後連同既有 UAT、HTTP 與 partial recovery 共 82 過。撤回、失權、不可讀均拒送。接手僅 lookup，保留 provider ref | 首輪兩個時間值格式不符事件規格，改採 UTC Z 再重現 |
| W03 timeout 已有編號 | `service._remember_reference`、`test_timeout_reference_survives_empty_lookup_and_refuses_replacement` | a98c4a46 的 timeout 接 unknown 將編號變成空值，1 敗。修後 1 過，保留原號並拒絕不一致識別 | 不替 provider 保證跨網路恰好一次 |
| 同意、拒絕與審閱持久化 | `automation.py`、`_Unit.save_consents/load_command`、`-k 'rejected_redrive or automation_review or replayed_consent or security_automation'` | 4ffc7c74 三個新增案例均失敗，拒絕收據未保存、automation 缺 scope、撤回同意後讀回原 grant。11cc1b28 修後連相關權限共 14 過 | 只允許合成助手建立待審草稿 |
| 外部查核交易邊界 | `service.get_member_feed/request_member_report_access/redrive_delivery_event`、`test_provider_round_trips_do_not_hold_a_postgres_transaction` | 11cc1b28 的 feed 呼叫 current 時 pg_stat_activity 顯示一個交易。226b05bc 修正後連 UAT 及部分恢復共 33 過。查核和簽發移至交易外，授權稽核 ID 可對回且不存下載 URL | 外部身分與報告服務未接通 |
| 租戶、連線與角色 | `_check_role_access`、`test_cross_tenant_isolation_with_nonprivileged_role`、`test_host_rejects_implicit_fakes_and_fails_closed_after_disconnect` | 非特權角色可讀本戶，異戶讀不到、更新零筆、插入被拒。拒絕無關角色與 superuser。停用測試資料庫新連線後 HTTP 503，worker 失敗，無 fallback。226b05bc 在啟動後失去 FORCE RLS 仍查詢成功，a98c4a46 改成逐連線檢查後四項窄測通過 | 首次在當前資料庫停用連線遭 PG 拒絕，改由隔離叢集的 template1 執行 |
| W04 既有畫面與合併驗收 | `test_uat.py`、`test_ux5_partial_recovery.py`、`tests/e2e/ux5_uat/test_delivery.py` | 合成 S08.1 涵蓋發布、逐人交付、回執、拒絕、失敗與重試。保留訂正原文與撤回測試 | 無 UI 變更，未跑 browser、Windows、實際渠道或母卡 acceptance |

## 重跑命令與版本

```bash
M=tests/modules/legendflow_delivery
python3 -m pytest -q -rs --tb=short "$M" --ignore="$M/test_ux5_postgres_recovery.py" --ignore="$M/test_ux5_persistent_composition.py"
python3 -m pytest -q -rs --tb=short "$M"/test_ux5_{postgres_recovery,persistent_composition}.py
python3 -m pytest -q -p no:cacheprovider -rs --tb=short "$M" --junitxml="$R/full-final.xml"
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_delivery.py
python3 scripts/validate_sql.py
python3 scripts/validate_contracts.py
python3 scripts/check_public_repository.py
git diff --check origin/dev...HEAD
```

`R` 指可寫的本機暫存目錄。Python 3.12.3、pytest 9.2.0、隔離 pgserver PostgreSQL 16.2。兩支新增測試使用正式 0001–0006 migration 加本卡提案。由 fixture 管理員僅對合成的 M08 publication 與 recipient 建檔暫停上游觸發器，隨即復原。M09 路徑使用非特權登入、完整 FK、觸發器與 RLS。業務資料為合成身分，通路與權威使用 fake。未啟動產品、預覽或瀏覽器伺服器，未用 Docker Compose。

- 原稿 c98afdc5 重跑前兩條，原有模組 152 過、0 略過、退出 0。兩支新增檔案 10 過、2 敗、0 略過、退出 1，其中 PostgreSQL 11 實跑含 9 過 2 敗，另 1 項空 DSN 不連線。沒有引用交接前的通過數。
- a98c4a468714b5e8ceed2b2309c19d73162fc968 模組 182 過，S08.1 合成 82 過，均退出 0。其後追加 timeout 已取號但 lookup 仍未知的反例。
- 實作與測試 HEAD `81654f6a69c723c4296e29a496bb245a0395efee`。完整模組 183 過、0 敗、0 error、0 略過，退出 0，215.75 秒。JUnit 逐案核對為既有 152，新增 composition 28（27 PG 加 1 空 DSN），跨程序 3 PG。合計 PostgreSQL 16.2 實跑 30 過、0 敗、0 略過。S08.1 合成 82 過、0 略過，退出 0，49.47 秒。兩套各有一則 Starlette TestClient/httpx 棄用警告。
- 同版 SQL 語法檢查 10 檔、2728 個頂層陳述式。契約檢查 14 模組、240 operations、407 schemas、64 events、正例 447、反例 475。公開倉庫定向檢查 2075 檔。三個腳本與 diff 空白檢查均退出 0。提案實跑證據來自上述 PG suite。後續提交只補本驗證紀錄，完整遠端分支 SHA 另記於原任務。
- 尚待 Supervisor 最小擴權與 plugin 實修，未鎖候選。Antigravity 的新容量證據、同 SHA 獨審、必要 hosted CI、正常合併及母卡外部驗收均仍待處理。沒有代行 reviewer 或解除暫停。
