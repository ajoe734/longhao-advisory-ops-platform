# UX5-SERVICE-DEV-14｜M13 年度回顧到期與同案恢復

[UX5-SERVICE](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 W01，對應 BUS-20-01、UC-14-A、UC-11-D。依 [PR #323 修正表](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/correction-plan.json) 接回。M13 可受理有權威來源的年度義務；M10 直接跑 S06 仍走銷售，雙順序診斷仍失敗。未改母卡、舊候選或其他模組。

## 版本及路徑

- 分支 `codex/ux5-service-dev-14`，開工 fetch 後 HEAD 與 origin/dev 均為 `d0fbb4aeed51b87c3357f54eef3190107aad83c9`，包含 DEV-13 #345 `8b1965e820192366c618eb5f68f71e8deee07ac9`。首次交審，開工無同名遠端分支、PR 或退修。後續 fetch 的 `2418d977bd9a697f5e13ebbe690171310aa4c205` 只改 analytics，核對遠端、候選、PR、CI 後保留已發布歷史。
- A 為基準加兩個反例 `756b210c5d46351640c7e4ee4b6a0ebf2fbc44a3`，B 為初修 `40296141829fdda37635a207e70d6e0ebe87692d`。事件與競爭測試 `cd58807bd2c81eed9413f3c54304556805fbea27`，排程與履約 `66ce89ea45688a51aad5bd5915f7863944b68354`。
- C 為更正與結案反例 `9adf7ecb1cf2bfc0f9d1f5d0a71a55cc056ddbeb`，D 為最終產品碼 `764df58fa472eba349c5bed503b52882f981a275`，E 為補齊歷史案、逾時及事件驗證的測試版 `6a9305e9c0188608a82161dda5f710e1cc042403`。E 後只補本文。完整交審 SHA 由本 PR head 及 Supervisor handoff 的 CANDIDATE_SHA 鎖定。獨審、CI、merge、合併後驗收分別取同一候選的 lifecycle 收據。
- [service.py](../../../apps/api/src/modules/service_cases/service.py) 共用 `_open_case`、`_run_command`，原案上實作到期、安排、未回、履約、可結案條件。[annual_review.py](../../../apps/api/src/modules/service_cases/annual_review.py) 定義權威快照、來源查核、容量介面及歷程。[domain.py](../../../apps/api/src/modules/service_cases/domain.py) 把歷程掛在 ServiceCase，[repository.py](../../../apps/api/src/modules/service_cases/repository.py) 加四鍵索引。[plugin.py](../../../apps/api/src/modules/service_cases/plugin.py) 接宿主注入，[http.py](../../../apps/api/src/modules/service_cases/http.py) 只加模組內部分派。另有[專測](test_ux5_annual_review.py)、本文與[接線及資料提案](../../../database/proposals/ux-v5/service/annual-review-contract.md)。
- 核對 `CaseIntake.tsx` 只送服務來源與契約，原 OpenAPI ServiceCaseCreate 沒有義務和週期。正式接線時手填 annual_review 不能建立到期案。未掛義務來源的 development/test fake 仍保留 UX4 手動合成對照，按契約服務列回原案，無義務映射，不納入履約分母。未經分類的舊案不自動認領。未新增公開 endpoint、事件、角色授權或 migration。

## 驗收逐項對照

表內函式在專測，名稱省略 test_。只用合成租戶及原件。資料庫為原 InMemoryRepository。沒有替換 M13 的驗證、交易、命令或計算。

| 觸發與對應 | 原件與正式入口 | 基準或反例 → 結果 | 限制 |
|---|---|---|---|
| 無年度義務，S14.1 無工作 | active_service_is_not_an_annual_obligation、legacy_manual_control…、unclassified_historical… | A 只有 active service，客服換鍵兩次 201，產生兩案、兩 SLA、兩 outbox。B 起有來源時拒絕手填，兩次 409、零案零開案事件。合成舊對照換鍵只一案；掛上來源後同線未分類舊案回 409，保留原件。 | 舊案歸屬與回填待 steward。 |
| 到期正常 UC-14-A-N01、UC-11-D-N01 | composed_m13_without_sales_inputs…，平台 discovery，合成 M02 生效契約與 active 權益，另登錄明確年度義務。M10 source_inputs 停用。 | 未登錄前 409，登錄後內部 receive_annual_review_due 回 201。service-agent 以公開 GET /service-cases?queue=advisory 看到一案，POST /escalations 交 analyst-signer，內部安排後原 /fulfillments 兩次同鍵只一筆。world.tick 後 M10 只有原案投影，商機、分派、轉換和 M10 outbox 不變，M12、M14 全狀態不變。M13 只有 opened、escalated、fulfilled 各一筆，三個 envelope 通過 v1 schema，通知及 job 均 0。 | TestClient 行程內，不開服務。年度原件、容量及服務 principal 合成注入。沒有 M10 自動分流或 M02 正式發布。 |
| 原件隔離、權限、並行重送 | event_identity…、concurrent_relays…、untrusted_or_missing… | 原鍵回原 HTTP 狀態、本文及 ETag，無新稽核、收據或事件。兩個服務身分、三個命令、兩個事件留 3 命令收據、2 inbox、1 案。8 次併發僅一次 201。改契約、週期、義務或租戶各自成案共 5 案。串客戶、串服務列、串權益及偽造欄位均拒絕。跨租戶查不到，撤權不可重播。 | 共用一個記憶體交易鎖，未驗 PG 多連線。 |
| 日期矛盾與退回 UC-11-D-E01 | clarify_dates…、authoritative_date_correction… | 期間矛盾、未到期、已失效或通知日期不符均不寫案或成功收據。M02 修正可續送。C 已安排後即使更正版有原因仍報 annual_obligation_changed。D 起新版且同歸屬才追加更正，保留初始日期及原約，錯版、換權益或無原因不得改。 | 同版舊事件仍讀原收據。正式更正事件與原因詞彙待 M02。 |
| 改期、未回、資格 UC-14-A-E01/E02，UC-11-D-E03 | unanswered_reschedule…、slot_authorization…，客服與主管安排、顧問履約 | 容量不足、資格過期、無改期原因、錯版、未到約定時間均拒絕。合成 LocalMessagingProvider 實跑 draft、核可、派送及匹配送達回執，未達合成觀察窗不能宣稱未回。C 未回仍顯示可結案。D 起移除該動作且直接結案被擋，舊邀約回條不能再當結案證據。改期留原時段、原因、初始到期及 SLA。 | 此例使用唯一合成通知，不發給真客戶。無核定催辦天數。 |
| 完成與成本 S14.2/S14.3 | 同一 unanswered_reschedule…，record_service_fulfillment、get_service_costs | 具資格的指派 analyst 完成 30 分鐘，原鍵重播仍一工時，換鍵不能重複完成。缺費率為 unknown；具 service_cost:read 的合成主管讀原工時與一份合成快照，人工 67.50 加分攤 10.01 得 TWD 77.51。原案與成本可循 fulfillment_id 核對。 | 未接正式費率、工時校正、分攤及沖銷。UC-14-A-E03 的新建議流程仍由母卡驗。 |
| 退回及恢復 | explicit_decline…、authority_timeout…、rollback_includes… | 核對客戶明確拒絕的入站原件和獨立證實的告知，原案結案後建立另一個服務實例共用原庫，兩種重送都不重開。明示重開再約，保留拒絕和原 resolution，無假工時。來源逾時 503 後原鍵可續辦。寫稽核後故障，全庫快照等於提交前，重試只開一案。 | 未證實程序重啟、PG 持久化、RLS、worker 失敗接管。 |
| BUS-20-01 剩餘 | [雙序診斷](../../diagnostics/ux5-opportunity-source-order.md)，M10 generate_source → _assign | 基準及 D 均為 8 POST、3 步失敗。S05 先到會擋 S06，反序由 S06 建 renewal 並擋 S05，兩序均無年度案。直接 M13 對照 4 POST、0 失敗。 | OPPORTUNITY-W02 負責同檔修銷售分流和舊 QA，KPI 回填分類與分母。S06 全修、獨審、CI 及母卡驗收均未宣告通過。 |

## 可重跑命令與退出碼

在倉庫根目錄用 Python 3.12.3、pytest 9.2.0、Node v22.23.5。下表 P 代表以下 pytest 命令，T 為專測檔。各列範圍有重疊，不加總。A 及 C 的紅燈在相應提交的內容上重現。首次補更正測試時因缺 correction_reason 欄位另有 1 次 TypeError，未計為反例，補齊型別後才錄 C 的兩個業務失敗。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: LONGHAO_M10_STATE_PATH=''
T=tests/modules/service_cases/test_ux5_annual_review.py
P=(python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider)
```

| 版本 | 命令 | 通過／失敗／略過 | 退出碼 |
|---|---|---|---|
| A | `"${P[@]}" "$T"` | 0／2／0，實際 [201,201]、2 案、2 outbox，舊手動對照 2 案、2 SLA、2 outbox | 1 |
| B | `"${P[@]}" "$T" tests/modules/service_cases/test_ux5_service_costs.py` | 48／0／0 | 0 |
| C | `"${P[@]}" "$T" -k 'authoritative_date_correction or unanswered_reschedule'` | 0／2／0，另 10 未選 | 1 |
| D | 同 C | 2／0／0，另 10 未選 | 0 |
| D | `"${P[@]}" tests/modules/service_cases qa/test_ux_v4_service.py` | 261／0／0，當次收集含 12 個年度回顧測試、原 M13 244 個及 UX4 5 個。耗時 492.17 秒。 | 0 |
| E | `"${P[@]}" "$T"` | 14／0／0，含新增兩例及三個真實輸出 envelope 驗證，耗時 60.54 秒。D 與 E 各一則 TestClient 棄用警告。 | 0 |
| D | `node --test --test-concurrency=1 tests/modules/service_cases/*.test.mjs` | 109／0／0，取消 0，含 DEV-13 分頁草稿，JSDOM 合成 fetch | 0 |
| 基準、D | `python3 -B tests/diagnostics/ux5-opportunity-source-order.py` | 各 8 POST、3 failed_steps、errors 為空 | 各 1 |
| D | `python3 -B tests/diagnostics/ux5-opportunity-source-order.py --control` | 4 POST、0 failed_steps、errors 為空 | 0 |
| D 產品與未變更的共用檔 | `python3 -B scripts/validate_contracts.py`、`python3 -B scripts/check_contract_generator_parity.py`、`python3 -B scripts/validate_sql.py` | 14 模組、240 操作、407 schema、64 事件、447 正例、475 反例。產生器語義一致。7 份 SQL 共 2600 個頂層敘述語法通過。 | 各 0 |

文件補齊後執行 `python3 -B scripts/check_public_repository.py`（1891 路徑）、`python3 -B scripts/validate_docs.py`（240 操作、224 案、182 追蹤列）及兩份文件相對連結檢查均退出 0。`git diff --exit-code d0fbb4a..HEAD -- api events database/migrations` 與 `git diff --exit-code 764df58f..6a9305e9 -- apps qa api events database/migrations` 各退出 0。

可用下列命令在暫存副本重現 A 與 C，兩次 pytest 預期各退出 1，不切換活動分支。

```bash
set -o pipefail
for rev in 756b210c5d46351640c7e4ee4b6a0ebf2fbc44a3 9adf7ecb1cf2bfc0f9d1f5d0a71a55cc056ddbeb
do
  tmp=$(mktemp -d)
  git archive "$rev" | tar -x -C "$tmp"
  args=()
  if [[ "$rev" == 9adf* ]]; then
    args=(-k 'authoritative_date_correction or unanswered_reschedule')
  fi
  (cd "$tmp" && "${P[@]}" "$T" "${args[@]}")
done
```

## 接回與待驗

本次沒有頁面或共用契約變更。原 `/support` 與 `/support/:id` 的 S14.1 待安排／空清單／未回／容量超限／同步失敗、S14.2 指派及同案、S14.3 退回／成本與重開仍需母卡 UI 及實機收據。JSDOM 不作瀏覽器或新日程畫面驗收。VM 限制下未啟伺服器、Playwright、Compose 或資料庫。未接正式 M02 義務、容量、權限與 M14 費率，未跑跨程序耐久恢復、E2E-03／04、外部供應商、實際通知或金流。保留母卡 W01–W05、operational_acceptance_sha、ux_v5_acceptance_report 與獨立驗收。交 Antigravity 以候選 SHA 審查，CI 與 merge 由 GitHub bus 回填。
