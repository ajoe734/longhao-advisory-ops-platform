# UX5-LEDGER-DEV-4｜M14 應付版本證據與隔離交易

> 本文保留 DEV-4 歷史結果。DEV-8 起只套用[編號 migration](../../../database/migrations/0009_payables.sql)，測試不再追加提案或表權限。刪除的提案 SQL 與現行命令見[DEV-8 驗證紀錄](ux5-payables-migration.md)。

[原卡 UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) W03、W05 · UC-15-C 步驟 1–2 · [DEV-3 合約](../../../database/proposals/ux-v5/ledger/payables-contract.md) · [DEV-3 驗證](ux5-payables.md)

本次只新增當時的法遵提案 SQL（已移至正式 [0009](../../../database/migrations/0009_payables.sql)）、[PostgreSQL 測試](test_postgres_proposal.py) 及本紀錄。分支 `codex/ux5-ledger-dev-4`，同步起點 `origin/dev@f057fb8a8a52718c4e8947019f12f8a698b13c82`，已執行 `git fetch origin` 和 `git merge-base --is-ancestor 8d21e252eaef885c203a5396abc2aa7c4114d7c8 origin/dev`，均退出 0。實作與測試 head 為 `c6b6f32d7fae2e9128dd4fdb9bb60827153a7f6a`。含本紀錄的完整候選、PR head、同版 hosted run 和實際 checkout 以本卡 handoff 與 PR 本文為準。基線無應付表，無既有儲存實作可回歸。

## 資料責任與逐欄對照

[Payables.execute、_handle、_transition](../../../apps/api/src/modules/payables/service.py) 仍是唯一應付命令入口。[ports.py](../../../apps/api/src/modules/payables/ports.py) 與 [domain.py](../../../apps/api/src/modules/payables/domain.py) 定義來源和比對規則。測試用 DEV-3 的 Case、合成 Source 與暫存事件目錄取得六個命令結果，再分開對提案執行測試 SQL。沒有接上 store、adapter、雙寫或正式事件。記憶體命令的持久化、收據重播及核心交易整合仍待驗證。

| 依據 | 提案的保存與檢核 |
| --- | --- |
| payable_id、Claim、_handle | finance.payable 以 tenant_id、id 為主鍵。應用程式依租戶與原件算 UUIDv5，資料庫另以 tenant_id、voucher_id 唯一，換 ID 或版本不能重建。supplier_id、created_by、purpose 固定，simulation_only 只能為 true，payment_status 僅 not_initiated。 |
| Voucher | 每版 voucher 保存 tenant_id、voucher_id、version、supplier_id、supplier_version、gross.amount/currency、untaxed_amount、tax_amount、tax_code、period_start/end、expense_category、cost_center、cost_driver、allocation_version、budget_cleared、account_verified。原始十進位字串保留尾零，gross_amount、untaxed_amount、tax_amount 產生欄為 numeric(20,6)。檢核六位小數上限、總額勾稽與期間，缺成本動因或分攤版保留 null。 |
| Acceptance、check_acceptance | draft 沒有驗收。其他版逐欄比對 tenant_id、acceptance_id、version、voucher_id、voucher_version、supplier_id 與 accepted=true。補件不可更換原件或供應商，不得沿用同版異文或倒退版本。來源端仍須保證同一快照與原件別名歸一。 |
| TrialPolicy、check_policy | 送核及核准才有 policy。保存 tenant_id、approval_version、ceiling.amount/currency、tax_version、tax_code、tax_rate。核對同幣、上限、預算、帳戶與精確稅額。核准時比對整份送核政策，包括原始金額字串。僅沿用試算條件，[BIZ-FIN-01](../../../docs/18-decision-register.md) 等業務核定仍待處理。 |
| _participant、_transition、previous_reviews | finance.payable_history 以 tenant_id、payable_id、version 追加 status、原件、驗收、政策、submitted_by、approved_by 及 recorded_at。送核人等於建立人，核准人須異人。補件撤銷送核並清空政策。依版本取每次 verified 的直接前版，投影 version、status、voucher、acceptance、policy、submitted_by，比對命令的 previous_reviews。核准後不再轉態。 |

## 資料 steward 接回

- 在空白隔離庫依序套用 [中央 migration](../../../database/migrations/) 0001–0005，再用受控 migration 身分一次套用提案。兩張新表沒有舊資料回填，不沿用應收 finance.invoice。晉升前須核定編號、更新 catalog 與字典、評估 FK 鎖與歷史保留。套用失敗整筆回滾，已有證據時先停寫、保全並採前向修正。
- 沿用 [0001](../../../database/migrations/0001_domains.sql) 的 core.touch_version、reject_evidence_mutation、[0003](../../../database/migrations/0003_business_guards.sql) 的 guard_fixed_record、require_enabled_human 與 [0004](../../../database/migrations/0004_database_roles.sql) 的 longhao_m14。兩表強制 RLS。可信服務在同一交易設定 app.tenant_id，依有效人員身分提供 actor，資料庫檢查同戶 FK、啟用、人員類型、role_codes 與分權。登入授權、即時資格、來源鎖及身分驗證仍由正式服務負責。
- 建單插入主表，後續以 tenant_id、id、預期 version 做 CAS，僅可更新 updated_at，由觸發器遞增版本。零列須停止。新歷史須與當前版、原件及前版吻合。延遲外鍵 payable_current_revision 在提交時拒絕缺版。只有 longhao_m14 有業務寫入權，歷史僅可查詢與新增。
- 正式 adapter 須在同交易接 core.idempotency_record、audit_event、outbox，處理收據的 actor/operation/key 與 producer 事件鍵範圍差異。待 steward 晉升後由既有 M14 finance_control/plugin.py 的 register 單次組裝。W03 接正式來源、分攤沖銷與 S15.3，W05 接待核及缺成本阻塞和月結控制總額。支付批次、異人放行、查原出款、銀行對帳、會計、災難復原與母卡外部驗收另驗。

## 命令與證據

本機 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 隨附 PostgreSQL 16.2。在工作樹根目錄執行。A 僅啟動離線單使用者引擎，未啟動一般後端、產品服務、瀏覽器或 Compose。

```bash
export PYTHONPATH=.:apps/api/src
# A
python3 -B -m pytest -q -p no:cacheprovider tests/modules/payables/test_postgres_proposal.py -k offline --tb=short
# B
python3 -B -m pytest -q -p no:cacheprovider tests/modules/payables/test_commands.py tests/modules/payables/test_http.py --tb=short
# C
python3 -B -m pytest -q -p no:cacheprovider tests/modules/finance_control --tb=short
# D
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/check_public_repository.py
git diff --check f057fb8a8a52718c4e8947019f12f8a698b13c82...HEAD
git diff --name-only f057fb8a8a52718c4e8947019f12f8a698b13c82...HEAD
```

A 退出 0，1 通過、42 未選。B、C 各退出 0，50、53 通過，無跳過，各有一次既有 Starlette TestClient 棄用警告。D 均退出 0，中央 SQL 9 檔 2712 陳述，契約 14 模組、240 操作、407 schemas、64 事件，正例 447、負例 475，公開庫定向檢查 1960 檔。中央語法檢查不含提案。另用單使用者引擎對 test_reject_inconsistent_snapshot 的 26 組參數逐筆以 PL/pgSQL 子交易捕捉 check_violation，26 組皆拒絕，僅作離線定位。

H 由既有 [ci.yml](../../../.github/workflows/ci.yml) 的 contracts-and-documentation → Module test suites 執行 `python -m pytest -q -p no:cacheprovider tests/modules/payables/`。以 `gh run list --commit "$CANDIDATE_SHA" --event pull_request` 及 `gh run view "$RUN_ID" --job "$JOB_ID" --log` 核對 PR head、checkout 與 payables 分組。預期 50 既有、1 離線、42 一般 PG，共 93 例。一般後端需未提權使用者及 PostgreSQL 16+，缺件直接失敗。沿用 binaries() 尋找執行檔，每次 initdb 新目錄、私有 Unix socket、無 TCP、清除 libpq 環境，僅管理連線套用 schema、建合成人員及登入。database-runtime-and-isolation 僅驗中央基線。

| 驗收或自查 | 測試、舊版與修正結果 | 未驗範圍及同版證據位置 |
| --- | --- | --- |
| 自查，首筆歷史插入失敗 | A 在 `7448bba5aaaf13a4e19bcb02f881ac0c01597c02` 退出 1，guard_payable_revision 的 actor 與 core.actor 同名。改用 acting_id 後 `1693cdaf90fc9ba8b95b163c792985bec7bad570` 退出 0，六版寫入成功。更早 fixture 的短鍵回 428，改用 correct-proof，不計入 PG 重現。 | 無前輪獨立退修。A 在實作 head 重跑通過。 |
| 1 原件唯一、版本與異人核准 | A 驗六版。H 的 reject_inconsistent_snapshot、controls_block_submission、checker_must_be_distinct、correction_cannot_swap、no_missing_revision 驗原件、驗收、金額、政策、跳步及雙角色自核。 | 一般後端結果見 PR 的 H 分組。未認定正式核決資格。 |
| 2 非擁有者隔離與越權 | H 的 session 逐連線查 NOSUPERUSER、NOBYPASSRLS、非表主及 row_security_active。same_original_per_tenant、m14_cannot_rewrite 驗空租戶、不同租戶及 M12 讀寫拒絕、歷史與支付欄封鎖。 | A 無法驗 RLS，須核 H。 |
| 3 雙連線、CAS、故障 | H 的 two_creators、two_checkers 同步兩個不同後端 PID，分別檢查唯一鍵衝突與過期 CAS 零列。rollback_before_and_after_evidence 在主表後、歷史後注入除零，另驗缺版提交失敗及原版重試。 | H 僅涵蓋提案兩表。 |
| 4 重連與原版本 | H 的 reconnect_original_correction_and_approval 每版各自提交後重連，逐欄比對全部六版與 previous_reviews。same_original_per_tenant 比對兩戶同原件獨立存在。 | 未驗正式 repository 重啟或還原。 |
| 5 改動界線 | B、C、D 通過。完整差異僅本頁首列三檔。未動中央 migration、共用 store、退款、正式組裝、支付或外部專案。 | 無畫面變更，S15.3 未驗。 |
| 6 獨審與 CI | 本紀錄寫入時 H 尚未執行。交審時由 PR 本文附最終 SHA、實跑連結及結果，Antigravity 獨審、GitHub bus 的同版 CI 與 merge 分別核對。 | 本卡不代填 UX5-LEDGER 原卡驗收。 |
