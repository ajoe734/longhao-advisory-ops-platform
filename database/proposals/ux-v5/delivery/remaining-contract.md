# UX5-DELIVERY-DEV-17 契約交接

原卡 UX5-DELIVERY 的 W02、W04。此處只提交 steward 提案。從根目錄執行
`git apply --check database/proposals/ux-v5/delivery/remaining-contract.patch`。
共用維護者應在同次整合重產 OpenAPI、角色矩陣及型別，並核對
`GET /deliveries` 的 `publication_id`、`customer_id`、`check_delivery_id` 選填 UUID 與七個查詢欄位。
預設角色仍依已發布契約拒絕單獨的 delivery_supervisor。合併時同步核對
路由守門與 M09Host.history_authority。此埠未配置時不擴權。sales 必須由 CRM 證明
當下負責該租戶及該會員，並由會員投組提供本人回報的採用事實。不能以可見的會員 ID、
已讀或送達代替。未取得這兩項權威前不開放 sales 全租戶清單。

資料庫先套既有 persistence.sql，再套 patch 的 notice.sql。原唯一鍵擋住同一
recipient/channel 的第二筆通知。兩個部分唯一索引保留原服務及行銷的合併唯一性，
另按通知目的限制每一受眾只有一筆。回退程式前先停止通知寫入並保留已建立的
訊息及回執，已有通知時不得直接恢復舊唯一鍵。未套提案的 PG 無法儲存通知，
禁止單獨上線新版 consumer。notice 只送 LegendFlow 已驗證本人帳戶，外部 adapter
需以通知摘要解析必要通知文案，不得提供原報告內容或以通知取得下載權。
使用相同的 provider key 查詢須回傳原鍵或可比對的既有 reference。
派送、事件消費、回執與人工對帳程序必須共同使用可持久化、支援 SQLite 鎖的 XDG_STATE_HOME，與還原範圍隔離，
保留 longhao/delivery.sqlite3 直到所有可能重播的備份退役。缺少舊紀錄的資料移轉、
跨主機共用與真實通路契約均待 OPS／供應者驗證。

## 契約與畫面重跑

下列指令僅在暫存副本驗證提案。前端相依已裝，Node 22，工作目錄為 repo 根。
DOM 案例將視窗設為 1440×900，查原版連結、拒讀、重驗、撤回、通知失敗與未知，
從帶 publication 的網址進入，核對清單及查核皆傳 publication_id，並檢查所有請求只讀。
無篩選的一般清單沿用舊欄位。另以真實 CorrectionWorkspace 驗證不允許沿用原簽章。實際瀏覽器排版及焦點仍待 Windows Edge。

```bash
R=$(mktemp -d)
git archive HEAD api/build_contracts.py config/rbac-matrix.csv apps/admin tests/modules/publication apps/api/src/modules/legendflow_delivery/composition.py | tar -x -C "$R"
ln -s "$(realpath apps/admin/node_modules)" "$R/apps/admin/node_modules"
cp database/proposals/ux-v5/delivery/remaining-contract.patch "$R"
(cd "$R" && git apply remaining-contract.patch && mkdir -p events/{schemas,examples} mocks && "$PY" api/build_contracts.py)
(cd "$R" && node --test tests/modules/publication/ux5-correction-state.test.mjs)
(cd "$R/apps/admin" && npm run build && node --test tests/ux5-delivery-history.mjs)
```

## 可拋棄 PG 測試

下列程式用原 PG fixture、正式 migrations 和提案差異，不在現役 schema 套用。
用原角色派送，額外複製派送前的資料庫，從較早副本重建 host，沿用同一合成 provider。
`PY` 是已安裝專案依賴及 PG 工具的 Python。

```bash
F=database/proposals/ux-v5/delivery/remaining-contract.md
R=$(mktemp -d)
awk '/^```python$/{p=1;next}/^```$/{p=0}p' "$F" > "$R/test_proposal.py"
PYTHONDONTWRITEBYTECODE=1 XDG_STATE_HOME=$(mktemp -d) XDG_RUNTIME_DIR=$(mktemp -d) PYTHONPATH=.:apps/api/src:tests/modules/legendflow_delivery "$PY" -m pytest -q -p no:cacheprovider --rootdir=. --import-mode=importlib --tb=short "$R/test_proposal.py"
```

```python
from pathlib import Path
from uuid import uuid4
from unittest.mock import Mock
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg import sql
from test_ux5_persistent_composition import cluster, pg, _host, _created
from test_ux5_remaining_delivery_flows import decision
from conftest import TENANT, OPERATOR, NOW, send_receipt, operator, member_a, isolated_journal
import pytest
from modules.legendflow_delivery.domain import ActorContext, wire_time


def test_proposal(pg, cluster):
    patch = Path("database/proposals/ux-v5/delivery/remaining-contract.patch").read_text()
    migration = patch.split("+++ b/database/proposals/ux-v5/delivery/notice.sql\n")[1]
    pg.db.execute("\n".join(line[1:] for line in migration.splitlines() if line.startswith("+")))
    host = _host(pg.dsn)
    port = host.channel_send
    port.send, port.lookup = Mock(wraps=port.send), Mock(wraps=port.lookup)
    assert host.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"
    source = pg.db.info.dbname
    pg.db.close()
    uri, _ = cluster
    with psycopg.connect(uri, dbname="template1", autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE backup TEMPLATE {}").format(sql.Identifier(source)))
    assert host.dispatch_worker(environment="test").run_once("first", TENANT).accepted == 1
    restored = _host(make_conninfo(pg.dsn, dbname="backup"), channel_send=port)
    worker = restored.dispatch_worker(environment="test")
    assert worker.run_once("restored", TENANT).accepted == 1
    assert (port.lookup.call_count, port.send.call_count) == (1, 1)
    actor = ActorContext(TENANT, OPERATOR, frozenset({"delivery_operator"}))
    service = restored.service(environment="test")
    def confirm(row):
        send_receipt({"service": service, "clock": restored.clock}, {
            "delivery_id": row["id"], "provider_message_ref": row["provider_message_ref"],
            "event_id": str(uuid4()), "provider_status": "delivered", "provider_occurred_at": wire_time(NOW),
            "provider_receipt_asset_id": "71000000-0000-0000-0000-000000000001",
        }, idempotency_key=str(uuid4()), nonce=str(uuid4()))
    original, = service.list_deliveries(actor).data["items"]
    confirm(original)
    event = decision("withdrawn")
    event.update(sequence_no=2, aggregate_version=2, event_id=str(uuid4()))
    assert restored.consumer(tenant_id=TENANT, environment="test").consume(event).status == "applied"
    assert worker.run_once("notice", TENANT).accepted == 1
    notice, before = service.list_deliveries(actor).data["items"]
    assert notice["replaces_delivery_id"] == before["id"] == original["id"]
    confirm(notice)
    rows = restored.service(environment="test").list_deliveries(actor).data["items"]
    assert {row["state"] for row in rows} == {"delivered"}
    assert len({row["receipts"][0]["id"] for row in rows}) == 2


@pytest.mark.parametrize("restore", ["blank", "rebuild", "both"])
def test_pg_consumer_restore_per_channel(pg, cluster, member_a, operator, monkeypatch, tmp_path, restore):
    from types import SimpleNamespace
    from test_ux5_postgres_repository import BIND, KEYS, _instance

    host = _instance(pg)
    host.service(environment="test").bind_member_channel(member_a, BIND, idempotency_key="bind-line-0001")
    event = _created()

    def enqueue(target):
        consumer = target.consumer(tenant_id=TENANT, environment="test")
        assert consumer.consume(event).status == "applied"
        assert consumer.consume(event).status == "duplicate"

    def ids(target):
        return {item["id"] for item in target.service(environment="test").list_deliveries(operator).data["items"]}

    if restore == "blank":
        enqueue(host)
    source = pg.db.info.dbname
    pg.db.close()
    backup = "backup_" + uuid4().hex
    with psycopg.connect(cluster[0], dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(backup), sql.Identifier(source)))
    if restore != "blank":
        enqueue(host)
    original = ids(host)
    assert host.dispatch_worker(environment="test").run_once("initial", TENANT).accepted == 3
    if restore != "rebuild":
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "replacement"))
    if restore == "both":
        monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    restored = _instance(SimpleNamespace(dsn=make_conninfo(pg.dsn, dbname=backup)), like=host)
    if restore != "blank":
        enqueue(restored)
        assert ids(restored).isdisjoint(original)
    else:
        assert ids(restored) == original
    assert restored.dispatch_worker(environment="test").run_once("restart", TENANT).accepted == 3
    assert sorted(host.channel_send.sent) == sorted(host.channel_send.looked_up) == sorted(KEYS)
```

## DEV-18 接回順序

1. G2／G3 的歷史查詢保留現行拒絕預設。steward 同步採用提案的 M09Host、角色、OpenAPI 與路由後，由 CRM、會員投組及主管授權來源實作 HistoryAuthority.resolve。每頁重取，拒絕回 None。sales 須附客戶並逐筆提供發布、版本與回報狀態，未回報為 unknown。主管授權指定發布及版本時同樣限縮，空清單預設回零筆。僅主管可由權威明確回 all_publications=True 且 publications=() 表示本次查詢全範圍，混用清單或業務要求全範圍均拒絕。任何明細權限仍由服務端判斷。
2. shell/workbench.tsx 提案補主管工作台入口。sales 由 S00.2 本人負責的客戶連到 /deliveries?customer_id=…，不可開放無指定會員的全域入口。research.tsx 傳入 customer_id 與 publication_id，對話框核對原版。S00.2 來源及正式權威仍缺接線。G8／G9 保留會員 403；只允許客服與營運執行 check_delivery_id，不以主管清單授權代發會員票券。
3. G5 至 G7 由唯一寫入者接入 notice.sql 及索引。上方可拋棄 PG 測試第一案才套通知提案。其餘三案直接使用 production repository、原 migration 與 persistence.sql，複製排隊前或排隊後資料庫，以 M09Host.consumer 重播及 dispatch_worker 驗證。每案兩位合成會員的 legendflow 及其中一位的 line 共三個原鍵，三送三查。未修改 CI 的 PG 檔清單，請 steward 整合時把這三案移入現有 test_ux5_postgres_recovery.py。
4. G18 依 [操作證據](../../../../tests/modules/legendflow_delivery/ux5-journal-recovery.md) 先隔離。外部 provider 由租戶帳戶隔離，現有 send／lookup 埠不傳 tenant，正式組裝必須逐租戶綁定帳戶，不能以共用 fake 的結果替代外部隔離證明。
