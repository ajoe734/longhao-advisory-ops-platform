# UX5-DELIVERY-DEV-8 驗證紀錄

原卡 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 W02 逐會員狀態、W03 原筆查詢與拒送、W04 撤回與更正。資料表、交易、身分與部署前提見[提案契約](../../../database/proposals/ux-v5/delivery/persistence-contract.md)。本次未改母卡或其候選。

## 2026-12-22 原筆恢復與撤權競爭

本輪 Codex 租約 `codex-20261221T184038Z-f332a758`，同卡唯一 running worker。基準 `74193271ac02e968a9fdd27d3146c83d98e98bd5` 已含 DEV-7。開工分支與遠端同為 `6e68744adcee6b802a566c58ad4db03f19057974`。`origin/dev` 為 `aef7042f57fffab179fadfde22ffa5efb4d0a870`，多出稽核 0007 與定價測試，未同步或改寫歷史。下列為 owner 自驗，未交審。

| 觸發與母卡位置 | 正式路徑及舊版重現 | 修正版及驗證 |
| --- | --- | --- |
| W03、W04 逾時後撤回、撤權、到期 | `service.process_job/cancel_queued_deliveries`。6e68744a 上 `unknown_after_stop` 三敗，工作各自被取消、停止或標成過期，沒有查回原通路受理證據 | 1b9b4db6 保留查原鍵的工作。查回同一筆 accepted，原編號不變，沒有 send、後續工作或會員可見內容。尚未送出的撤回工作仍立即取消 |
| W03 通路拋出逾時、對帳在拒送查核期間先提交 | 6e68744a 上 `send_raises_timeout or reconciliation_wins` 二敗。TimeoutError 中斷 worker，另一例的 accepted 被覆寫成 suppressed 並多一筆 attempt | 1b9b4db6 將送出逾時記為 unknown，立即查詢，重啟後不重送。`mark_sending` 在拒送前也重讀工作及原筆，保留先提交的受理結果。以上兩列合跑 31 過 |
| W02、W03 已收到 M02 撤權但外部仍回有效 | 1b9b4db6 上 `durable_revocation or feed_rechecks` 四敗。另一連線於派送查核中提交撤權仍送出，重建後仍有 feed 和下載票證，另有外部查核中過期仍可讀。`revoked_supporting` 加驗 feed 一敗 | ee58cd70 的 `_Unit.load` 載入報告授權需要的權益投影。`_entitlement_denial` 可拒絕舊的肯定回覆，最新有效事件加即時權威可恢復讀取。feed 在提交時核期限與所有關聯報告撤銷。合跑 27 過 |
| W03 HTTP 重驅、通路已收件而提交失敗 | ee58cd70 上 `rebuilt_http_redrive` 及 `worker_crash` 各一敗。重驅成功仍顯示第一次排隊的決策，故障後的授權時間早了 10 秒 | 1f10ee64 的 `PendingSend`、`_Unit.load_jobs/save_jobs` 與提案檢查約束同時保存查核時點及決策。五次失敗後以 HTTP 重驅，權益途中過期回 409、同鍵仍拒絕，新鍵 202 可重播，只增加一次實際送出。另驗 deferred trigger 故障後撤回，再重建只查原鍵，取回原決策與時間。合跑 11 過 |

窄測在上表指定舊版加新案例先執行，各失敗組退出 1。修正後依序執行以下三組，皆退出 0、無略過。外部邊界用合成資料及測試 port。PostgreSQL、正式服務、路由與工作程序皆走實作。

```bash
export PYTHONPATH=.:apps/api/src
M=tests/modules/legendflow_delivery
P=$M/test_ux5_persistent_composition.py
# 1b9b4db6ead9e117cab7df1fd2c9ef042ac8a899
python3 -m pytest -q -p no:cacheprovider -rs --tb=short "$P" "$M/test_uat.py" "$M/test_contract_worker_http.py" "$M/test_ux5_partial_recovery.py" -k 'unknown_after_stop or reconciliation_wins or send_raises_timeout or unresolved or withdrawal or worker_crash or interrupted_timeout or unrelated_rejection or restart_refuses or partial_recovery or entitlement_dependency'
# ee58cd70f7a477056e3101565e08d98cf3ed185b
python3 -m pytest -q -p no:cacheprovider -rs --tb=short "$P" "$M/test_contract_worker_http.py" "$M/test_uat.py" "$M/test_ux5_partial_recovery.py" -k 'durable_revocation or feed_rechecks or revoked_supporting or contract_termination or provider_round_trips or partial_recovery or uat_m09_00'
# 1f10ee6428f95ee2b3904e0fcd59b7623bce38bf
python3 -m pytest -q -p no:cacheprovider -rs --tb=short "$P" "$M/test_ux5_postgres_recovery.py" -k 'rebuilt_http_redrive or worker_crash or after_restart or two_process or webhook_commit or configured_platform or interrupted_timeout or unknown_after_stop'
```

### 本次完整回歸

實作、提案及測試版 `1f10ee6428f95ee2b3904e0fcd59b7623bce38bf`，後續僅更新本文件及提案契約。Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、隔離 PostgreSQL 16.2。重跑下方「本輪整體回歸」命令及同一份 0007 抽驗腳本，各退出 0。

- M09 206 過，0 敗、0 error、0 略過，191.88 秒。JUnit 分檔為既有 152、組裝 51、跨程序 3。組裝只有空 DSN 一例未連資料庫，PostgreSQL 以 0001–0006 加提案實跑 53 過、0 敗、0 略過，含跨程序恢復、提交故障回滾、並行同鍵、版本競爭、異戶隔離、斷線拒絕及本輪新案例。另套用 0007 後明示掛載、HTTP 原筆恢復通過，未重複計數。
- S08.1 合成 82 過，0 敗、0 error、0 略過，38.04 秒。兩套各有一則 Starlette TestClient/httpx 棄用警告。沒有啟動產品或瀏覽器服務。沒有修改前端、共用 migration、契約或外部專案。
- SQL 語法 10 檔、2728 陳述式。契約 14 模組、240 operations、407 schemas、64 events、正例 447、反例 475。公開倉庫定向檢查 2075 檔及 diff 空白檢查通過。未鎖候選，Antigravity 同版獨審、必要 CI、合併、正式 migration、母卡 W02/W03/W04 與 Windows 驗收均待辦。LegendFlow、通路、權益、身分、報告與 broker 仍為 NOT_CONNECTED。

### 平台自動探索仍未通過

在 `1f10ee6428f95ee2b3904e0fcd59b7623bce38bf` 用正式 manifest 及 `PlatformRuntime.discover_modules` 探測，退出 1。13 組中 4 過、9 敗、0 略過，獨立於 pytest 總數。test、development 的純 synthetic 與 production 的缺件拒絕符合預期。test、development 的 configured 查詢都是 200 零筆，直接再次呼叫 register 後有兩份 M09 路由，缺 host、缺 resolver、混用 synthetic 也都被載入。production 即使提供兩件仍為 broken 與 404。下方腳本在同一資料庫先建立一筆。每次重新 bootstrap，沒有呼叫明示掛載或替換註冊函式。

```bash
PYTHONPATH=tests/modules/legendflow_delivery:.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 - <<'PY'
from contextlib import contextmanager
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.legendflow_delivery.composition import M09ContextResolver
from modules.legendflow_delivery.plugin import register
import test_ux5_persistent_composition as t

failures = []
with contextmanager(t.cluster.__wrapped__)() as cluster, contextmanager(t.pg.__wrapped__)(cluster) as pg:
    first = t._host(pg.dsn)
    assert first.consumer(tenant_id=t.TENANT, environment="test").consume(t._created()).status == "applied"
    print("PG", pg.db.info.server_version)
    for mode in ("test", "development", "production"):
        for case in ("configured", "no-host", "no-resolver", "mixed", "synthetic"):
            synthetic = case in {"mixed", "synthetic"}
            if synthetic and mode == "production":
                continue
            config = PlatformConfig(environment=mode, synthetic_providers=synthetic, allow_missing_modules=False)
            ports = t._HostContract()
            runtime = PlatformRuntime.bootstrap(config, authenticator=ports, discover_modules=False)
            if case not in {"no-host", "synthetic"}:
                runtime.m09_host = t._configured_host(pg, ports)
            if case not in {"no-resolver", "synthetic"}:
                runtime.m09_context_resolver = M09ContextResolver(ports, ports)
            runtime.discover_modules()
            status, = [m.status for m in runtime.module_statuses if m.module_id == "M09"]
            def mounts():
                return sum("M09" in getattr(r, "tags", ()) for r in runtime.routers)
            ok = case in {"configured", "synthetic"}
            expected = ("loaded", 1) if ok else ("broken", 0)
            observed = (status, mounts())
            if case == "configured":
                with TestClient(create_app(runtime)) as client:
                    response = client.get("/api/v1/deliveries", headers={"authorization": "Bearer synthetic-host"})
                    count = len(response.json()["items"]) if response.status_code == 200 else None
                try:
                    register(runtime)
                except RuntimeError:
                    pass
                observed += (existing_world(runtime) is None, response.status_code, count, mounts())
                expected += (True, 200, 1, 1)
            print(mode, case, observed, observed == expected)
            if observed != expected:
                failures.append((mode, case))
assert not failures, failures
PY
```

依協作規範 §0.7 已請 Supervisor 核對衝突，將 `apps/api/src/modules/legendflow_delivery/plugin.py` 增列原卡。修改邊界為 `register` 在建立記憶體和 fake 前先選擇組裝。configured 交給既有 `register_configured(runtime)`。只有明示 synthetic 的 test 或 development 且未混用 host、resolver 才可選合成服務。接通後須將上述探測納入回歸，透過 discovery 重驗原筆對帳、每次身分核對及拒絕情境，再提交同版獨審及 CI。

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

### 提供相同主機和身分的對照實測

本輪 Codex 租約 `codex-20261221T182102Z-4a3a8726`，開工時同卡僅此一位 running worker。承接分支及遠端 `a7764eadaa805c2e439610b8da390178b0a6224c`，基準仍為 `74193271ac02e968a9fdd27d3146c83d98e98bd5`。以下在實作 `aa89491987a50749f0f298a1cdf3067a4888f770` 執行，退出 0。合成 M08 事件先透過受信訂閱寫入一筆，固定相同資料庫、平台驗證器、會員對應及 M09Host，切換掛載入口。

| 平台環境 | `discover_modules()` 自動探索 | `register_configured(runtime)` 明示掛載 |
| --- | --- | --- |
| test，synthetic 關閉 | M09 loaded，GET 200，0 筆 | GET 200，1 筆 |
| production，synthetic 關閉 | M09 broken，GET 404 | GET 200，1 筆 |

四次檢查均未建立 SyntheticWorld。前兩欄的差異來自 `plugin.register` 仍自行建立記憶體與 fake。明示掛載以 `create_app` 實跑平台路由，不填寫 discovery 或 readiness 狀態。production 是隔離測試中的設定值，驗證器與通路實作為測試限定的 `_HostContract`，沒有對外連線。自動探索仍未通過。待 Supervisor 在原卡增列上述一檔後，configured 分支應交給 `composition.register_configured`，合成分支只允許明示開啟且無混用主機的 test/development。交審前須再跑缺件、混用、逐次授權、原筆恢復與重複掛載。

```bash
PYTHONPATH=tests/modules/legendflow_delivery:.:apps/api/src python3 - <<'PY'
from contextlib import contextmanager
from dataclasses import replace
from fastapi.testclient import TestClient
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.legendflow_delivery.composition import register_configured
import test_ux5_persistent_composition as t

with contextmanager(t.cluster.__wrapped__)() as cluster, contextmanager(t.pg.__wrapped__)(cluster) as pg:
    t._host(pg.dsn).consumer(tenant_id=t.TENANT, environment="test").consume(t._created())
    for mode in ("test", "production"):
        for entry in ("discovery", "explicit"):
            runtime = t._runtime(pg)
            runtime.config = replace(runtime.config, environment=mode)
            if entry == "discovery":
                runtime.discover_modules()
                status = next(m.status for m in runtime.module_statuses if m.module_id == "M09")
            else:
                register_configured(runtime)
                status = "manual"
            with TestClient(create_app(runtime)) as client:
                response = client.get("/api/v1/deliveries", headers={"authorization": "Bearer synthetic-host"})
            count = len(response.json()["items"]) if response.status_code == 200 else None
            print(mode, entry, status, bool(existing_world(runtime)), response.status_code, count)
PY
```

## 本輪逐項修復

以下是 owner 自查，不計作獨立 review。窄測均以當時程式配新增測試先重現，未改動發佈歷史。以 `M=tests/modules/legendflow_delivery`、`P=$M/test_ux5_persistent_composition.py` 執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider -rs --tb=short "$P" -k '<下列條件>'`，其他檔案如表內所列。失敗組退出 1，修正後退出 0，各組均無略過。

| 觸發與驗收 | 正式路徑、舊版觀察 | 變更、驗證與限制 |
| --- | --- | --- |
| W03 有編號的 timeout 後查詢中斷，或查詢回覆另一筆拒絕 | `service.process_job/reconcile_delivery`。a7764ead 的 `interrupted_timeout or unrelated_rejection` 三敗。重建後為 queued、無編號、零次嘗試。worker 與人工對帳都接受異筆拒絕 | 4504904a77a67cd8469fe93e3037dc2728f4c76d 先提交未知結果再 lookup，兩條路徑都比對編號。加跑 `test_ux5_postgres_recovery.py`、`test_ux5_partial_recovery.py`，條件加 `or timeout or unknown or routed_two_members or competing_lookup`，8 過。查回原筆不再送出。通路為 fake |
| W03/W04 重建後關聯報告、建議版本、核定文案變動或查核途中失權 | `service._publication_snapshot/prepare_dispatch/process_job`。4504904a 的 `restart_refuses_stale_authority` 5 過 4 敗，四例皆呼叫 send 一次 | f074492a64c8076bc2fc7312cd44b00b19ac0b8b 比對完整發布快照，記錄送出意圖前重驗時效。加跑 `test_uat.py`、`test_ux5_partial_recovery.py`，條件加 `or routed_two_members or uat or partial_recovery`，42 過。另跑 `revoked_supporting` 1 過，舊快照不可改，已撤銷的關聯報告阻止派送 |
| 租戶隔離與 inbox | `M09Host.consumer/M09EventConsumer`。f074492a 的 `requires_a_tenant` 1 敗，持久化訂閱未指定租戶仍可建構 | c700f2f846464e26c5963381dc0a177c05e23a2d 由排程端綁定訂閱，直建 consumer 也檢查。跨戶不呼叫 publication port，業務與 inbox 無新增，同戶可套用。加跑 `test_contract_worker_http.py`，條件 `consumer or inbox or consume_commit_failure`，11 過。實際 broker 仍待驗 |
| W02/W03 受信組裝至平台 HTTP | `composition.M09ContextResolver/M09Host.router/register_configured`。c700f2f8 的 `unverified_identity` 1 敗，任意 callback 能以正式設定建立路由 | aa89491987a50749f0f298a1cdf3067a4888f770 的 `unverified_identity or configured_mount or configured_platform` 3 過。未登入 401、停用與錯誤角色 403、會員無對應 403、同 actor 異租戶讀不到原筆及冪等回覆，改會員對應立即重驗。對帳 202、同鍵重放僅 lookup 一次。平台自動探索的失敗另列於上表 |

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

### 本輪整體回歸

實作及測試版 `aa89491987a50749f0f298a1cdf3067a4888f770`，Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、隔離 PostgreSQL 16.2。下列命令皆退出 0。僅有兩套各一則 Starlette TestClient/httpx 棄用警告。

```bash
export PYTHONPATH=.:apps/api/src
M=tests/modules/legendflow_delivery
R=$(mktemp -d)
python3 -m pytest -q -p no:cacheprovider -rs --tb=short "$M" --junitxml="$R/full.xml"
python3 -m pytest -q -p no:cacheprovider -rs --tb=short tests/e2e/ux5_uat/test_delivery.py --junitxml="$R/e2e.xml"
python3 scripts/validate_sql.py
python3 scripts/validate_contracts.py
python3 scripts/check_public_repository.py
git diff --check origin/dev...HEAD
```

- M09 完整 196 過，0 敗、0 error、0 略過，203.66 秒。JUnit 逐檔核對為既有 152、組裝 41、跨程序 3。組裝中只有空 DSN 1 項不連資料庫。PostgreSQL 實跑 40 + 3 = 43 過，0 敗、0 略過。範圍為 0001–0006 加提案。S08.1 合成回歸 82 過，0 敗、0 error、0 略過，60.83 秒。
- SQL 語法 10 檔、2728 陳述式。契約 14 模組、240 operations、407 schemas、64 events、447 正例、475 反例。公開倉庫定向檢查 2075 檔。未修改共用 migration、契約、前端或外部專案。
- 開工後 `origin/dev` 前進到 `2d306238a288d1205f9ba73dde90157732c6de44`，新增獨立稽核 migration，不涉及 M09 路由或服務。未改寫已推歷史。另以下列命令取出該版 0007，套用於 0001–0006 後及 M09 提案前，實跑一次平台明示掛載、HTTP 原筆對帳及身分隔離，輸出 `PG 160002 0001-0007 + M09 HTTP recovery PASS`，退出 0。這項相容性抽驗不重複加計套件數。

```bash
PYTHONPATH=tests/modules/legendflow_delivery:.:apps/api/src python3 - <<'PY'
import subprocess
from types import SimpleNamespace
import test_ux5_persistent_composition as t
sha = '2d306238a288d1205f9ba73dde90157732c6de44'
extra = subprocess.check_output(['git', 'show', sha + ':database/migrations/0007_audit.sql'], text=True)
with t._cluster() as uri, t.psycopg.connect(uri, autocommit=True, row_factory=t.dict_row) as db:
    for path in t.SCHEMA[:-1]:
        db.execute(path.read_text())
    db.execute(extra)
    db.execute(t.SCHEMA[-1].read_text())
    with db.transaction():
        db.execute("CREATE ROLE fixture_m09 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m09")
        t._seed_upstream(db)
    pg = SimpleNamespace(db=db, dsn=t.make_conninfo(uri,user='fixture_m09'))
    t.test_configured_platform_http_reauthenticates_and_recovers_the_original_record(pg)
    print("PG", db.info.server_version, "0001-0007 + M09 HTTP recovery PASS")
PY
```

後續提交僅更新本紀錄和提案契約。獨審、同候選 CI、合併與母卡驗收仍未完成。未啟動任何產品或瀏覽器伺服器。外部 LegendFlow、正式通路、會員身分、權益、報告及 broker 仍為 NOT_CONNECTED。
