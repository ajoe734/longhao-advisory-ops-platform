# UX5-AUDIT-DEV-13 稽核母體、選樣與鎖定版本

接回 [UX5-AUDIT W01、W04](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的 UC-20-A 步驟 3–4 與證據保全。本頁保留 DEV-13 在 PostgreSQL 16+ 的隔離測試紀錄。[DEV-17](ux5-audit-migration.md) 將計畫與鎖樣納入 [0007](../../../database/migrations/0007_audit.sql)。以下舊版數字只適用於各自標示的提交。

- 分支 `codex/ux5-audit-dev-13`。開工時 `git fetch origin` 後 HEAD 與 origin/dev 均為 `d9154e4e47fe3d465e3457a5e70848abe08d760b`。`git merge-base --is-ancestor d22129a49d86b6a9b81f206cabf93a50e726ac0b HEAD` 退出 0，已含 DEV-12。
- 回歸期間再次 fetch，origin/dev 前進到 `fb1f19634ba237fce4f33bbd133ea158e3d4c856`。增量只有 #312 的四份 AML 檔，稽核及資料基線無差異。遠端分支與本機同步，當時尚無 PR 或已鎖候選，保留開工基準。
- 實作及測試 head 為 `692e47dc7c945be7404eb1e6619d9a2ff5d522b5`。後續僅補本文件。最終候選完整 SHA 以本卡 handoff 的 `candidate_sha` 和 PR head 核對。CI checkout、獨審及 merge 各自留證。
- 當時交付的鎖樣結構已併入 0007。驗證入口包括 [test_ux5_population_schema.py](test_ux5_population_schema.py)、[verify_population_schema.py](verify_population_schema.py) 及本文件。未納入既有依賴連結或 Supervisor 工作區的訂閱草稿。

## 逐項對照

依 [母體與鎖樣契約](../../../database/proposals/ux-v5/audit/population-lock-contract.md)、[正式稽核表](../../../database/migrations/0007_audit.sql)、[資料基線](../../../database/README.md)。對照 [M14AuditEvidence.capture](../../../apps/api/src/modules/audit/evidence.py)、[verify_population、select、lock_selection](../../../apps/api/src/modules/audit/population.py) 及 [AuditService._approve、_sample、_seal](../../../apps/api/src/modules/audit/service.py)。合成測試以 CommandBus 和 InMemoryAtomicStore 產生計畫。持久化路徑見 [DEV-15](ux5-persistence-recovery.md)。

| 驗收項 | 保存與約束 | 實際驗證及邊界 |
| --- | --- | --- |
| 核定時點與來源宣告 | `population` 以租戶、計畫、selection_version 為鍵，外鍵接 UX4 plan、approval record 和 core.object_asset。來源回執依契約拆為 tenant_id、scope_sha256、as_of、source_version、complete、outcomes、population_count、manifest_sha256。保留核定順序的 UTF-8 scope_json、分布、母體摘要和清單物件引用。 | A、B。精確核對 reviewer、核定時間、期間、範圍摘要、internal 清單資產摘要。拒絕不同計畫、外租戶資產、缺成功或失敗、錯總數、空白版本及以舊樣本補證明。物件內容、來源簽驗和全狀態完整性仍由可信來源和服務核對。 |
| 選樣依據與唯一性 | 核定方法、seed 和 size 正規化存於同版 population，無政策預設值。selection 逐排名保存事件 ID、事件版本及原件摘要。複合外鍵固定大小，排名限 1 至 size，同版排名及來源各自唯一。 | B 的首筆交易一次保存全部排名與第一件。延遲約束拒絕漏排名或缺首件。單一 UX4 核定只允許一份依據，拒絕重選及跨計畫、跨版本或不同容量。排名來自核心，資料庫不重算排序。 |
| 原件與鎖樣 | `sample_capture` 只記擷取順序、命令版本、理由及連結。以同一事件 ID、摘要對應 selection 和 UX4 sample，後者新增複合唯一索引。sample_lock 以租戶、計畫、lock_version 為鍵，外鍵連到同版母體摘要與容量、末件、UX4 seal 和 core.actor。 | B。每版只收一件，允許中間有其他計畫命令。拒絕錯樣本、跳號、缺件、非主查、錯 seal 或錯封包摘要。所有位置循序且原件唯一，封包大小必須等於擷取和 UX4 樣本總數。鎖定後再加原件或重鎖均失敗。 |
| 版本可回讀 | 先依租戶、計畫、expected_version 更新 UX4 plan，沿用 core.touch_version 自增。寫入當下核對版本，歷史外鍵不指向會繼續遞增的 plan.version。 | B 的 `sealed_plan` 透過既有 [Plan](test_ux5_population_lock.py) 和合成 M14 來源產生正式 handler 結果。授權母體 3 件。事件 UUID 尾數排名 1、6，實收 6、1。選樣版 3、第二件版 4、鎖樣版 5 分交易提交。另以合成 SQL 推進計畫至 6，再由 `readback` 比對來源宣告、選樣政策、鎖樣全文、封包摘要、樣本順序、工時與理由。 |
| 租戶隔離與不可變證據 | 四張新增表均 ENABLE 及 FORCE RLS。USING 和 WITH CHECK 沿用 core.current_tenant_id()，UPDATE、DELETE、TRUNCATE 走 core.reject_evidence_mutation()。正式授權由 0007 建立。 | B 逐表驗跨租戶 FK、pg_class 兩個 RLS 旗標及三種突變拒絕。D 才驗證正常角色的資料列讀寫。現行測試以 longhao_m14 執行正式流程，七張歷史表的三種變更均須得到 42501。另在提交後切回叢集擁有者，以相同語句驗證不可變觸發器拒絕 23514。 |
| 獨審、CI 與母卡 | 本卡交 Antigravity 同候選獨審，必要 CI、合併由原流程記錄。 | 交接時仍待結果。母卡保留 operational_acceptance_sha、ux_v5_acceptance_report、全 UC-20、S20.1–S20.3 及合併後外部驗收。 |

## 寫入順序與保存界線

1. 可信任服務須先設交易租戶、驗 actor、授權及版本。核定紀錄的 recorded_at 對應 approval.at。首次擷取在 CAS 後依序寫 population、全部 selection、UX4 sample、sample_capture。未配置的 UX4 原件可獨立保存。既有資料不回填。
2. 後續擷取再驗全母體，CAS 後寫同版 UX4 sample 及 sample_capture。清單、快照資產的 sha256 分別對應 canonical manifest 與 snapshot。寫入前由服務核對真實 bytes、事件版本和全清單。SQL 驗證的是物件中繼資料、關聯與不可變性。
3. 封包經核心複核後，CAS 到 evidence_ready，同交易寫 seal 及 sample_lock。seal 文件為核心計算 pack.sha256 的完整摘要輸入，含 pack、依擷取順序的 sources 和 sample_lock。seal 的 recorded_at、actor_id 及 document_sha256 分別對應 ready_at、prepared_by 和該摘要。新 seal 不得單獨提交。
4. 依[儲存契約](../../../database/proposals/ux-v5/audit/runtime-storage-contract.md)將命令、冪等回執、稽核與 outbox 一併提交。既有物件 ACL、法定保留及調閱授權照舊。失敗的交易回滾，測試結束刪除整個合成叢集。沒有提供刪除既有證據的回退腳本。

## DEV-13 自測發現與重跑

本次為新提案，基準沒有這三張版本資料表和擷取關聯。以下都是 owner 自測，沒有上一輪獨審退修。

| 觸發情境 | 舊版實際結果 | 修正與重跑 |
| --- | --- | --- |
| 同一 plan.version 收兩件 | X 的 `two originals on one version` 被接受 | sample_capture 保存 handler 回傳的 capture_version，檢查與 plan.version 相符且同計畫不重複。Y、B 拒絕 23514 |
| 在 UX4 scope 追加未核定主體後擷取 | X 的 `scope extended after approval` 被接受 | guard_capture 比對原先核定的 scope_json 與原件主體。Y、B 拒絕 23514 |
| 只寫 UX4 seal 就提交 | X 的 `seal without matching lock` 被接受 | bound_seal 延遲核對同租戶、計畫與 seal 的 sample_lock。Y、B 拒絕 23514 |
| 獨立引擎如何判斷失敗 | 初跑啟用 exit_on_error 使預期 FK 例外變成 FATAL，移除後未打開 notice 只收到 0/65，兩次退出 1。後續擴充切換租戶時 SET LOCAL 的 UUID 轉型語法錯誤，退出 1 | 工具改查 stderr 的 ERROR、FATAL、PANIC 和逐案 notice 數。租戶 GUC 以字串設定，A、B 重跑。沒有拿上述工具失敗計入產品反例 |

X 在 `6996b0faf522b222646bff6e28f9c5b728ace683` 逐案隔離，沿用同一組正式 schema 和合成命令。每次引擎回報 ERROR unexpected success，驗證器均拋 RuntimeError。下列探針只接受對應的三個錯誤，退出 0 表示重現成功。Y 在 `df5188e74c193969ac52bfe1023075c032ec7388` 執行 B 的命令，68 項通過、0 失敗，退出 0。Y 與 B 均未執行正常伺服器 RLS。

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
from tests.modules.audit.test_ux5_population_schema import cases, binaries, execute
tests = cases(rls=False).splitlines()
labels = ["two originals on one version", "scope extended after approval", "seal without matching lock"]
for target in labels:
    script = "\n".join(line for line in tests if not any(other != target and other in line for other in labels))
    try:
        execute(binaries(), script, standalone=True)
    except RuntimeError as e:
        if "unexpected success: " + target not in str(e):
            raise
        print(str(e), flush=True)
    else:
        raise AssertionError(target)
PY
```

## DEV-13 歷史驗證

工作樹根目錄執行，Python 3.12.3、pytest 9.2.0、pglast 8.9、psycopg 3.3.9、pgserver 隨附 PostgreSQL 16.2。下表 A 至 C 及 E 的受測版為上述實作 head。子集、重跑和 SQL 內部檢查不相加。

| 編號 | 命令 | 結果 |
| --- | --- | --- |
| A | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/audit/test_ux5_population_schema.py` | 3 過、0 敗、1 略過，退出 0。解析提案 20 個頂層敘述、核對 UX4 目標與複合外鍵，解析含 RLS 的腳本，實跑 B。略過 D |
| B | `PYTHONPATH=.:apps/api/src python3 -m tests.modules.audit.verify_population_schema --standalone` | 77 項通過、0 失敗，退出 0。9 項正向或目錄檢查，68 項預期拒絕，分辨 23503、23505、23514。無網路監聽。即使 SET ROLE，單機模式仍略過 RLS |
| C | `python3 scripts/validate_sql.py`、`python3 scripts/validate_contracts.py` | 各退出 0。共用 SQL 7 檔 2600 敘述，範圍不含提案。14 模組、240 操作、407 schema、64 事件、447 正例、475 負例 |
| D | `PYTHONPATH=.:apps/api/src python3 -m tests.modules.audit.verify_population_schema --ephemeral` | 本 VM 未跑。既有 hosted 模組 pytest 以 test_hosted_forced_rls 執行相同入口。正常後端須先確認 row_security_active，再逐表驗別租戶讀取無列、寫入拒絕 42501、空租戶無列。共另 16 項待驗。缺 PG 16+ 時 pytest 明列 skip，直接執行工具退出非零 |
| E | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/audit/ qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned` | 160 過、0 敗、1 略過，退出 0，454.96 秒。含 A，唯一略過為 D。Starlette TestClient 使用 httpx 有一則棄用警告 |
| F | `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`、`git diff --check d9154e4e HEAD` | 文件、公開倉庫指定項及空白檢查各退出 0。當時亦以 git diff 核對交審版與 692e47dc 的 SQL 和測試一致 |

## DEV-17 現行驗證入口

兩種入口只接受新建的臨時 PGDATA，循 [numbered_migrations](../../../database/tools/verify_database.py) 的正式編號順序載入資料庫後寫入合成資料。結構測試解析同一清單，核對八張表和租戶複合外鍵。正常後端限定私有目錄 Unix socket，無 TCP 或外部 DSN。CI 的 database-runtime-and-isolation 核對 M14 八表 RLS 是否啟用。另依 [DEV-16](ux5-persistence-receipt.md) 核對 contracts-and-documentation 的 audit 模組逐案結果和實際 checkout。

DEV-13 沒有畫面改動，未跑瀏覽器或畫面驗收。PG repository、並行競爭和重啟回復的驗證狀態見 [DEV-17](ux5-audit-migration.md)。M14 正式母體宣告未接通，抽樣政策仍為 TBD。不得以本卡合成案例計入母卡外部驗收。
