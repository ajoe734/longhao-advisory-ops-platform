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
