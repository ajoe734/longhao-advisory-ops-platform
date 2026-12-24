# UX5-AML-DEV-14　UC-17-A-E01 較舊檢核 clear 不得蓋過較新失敗

接回母卡 [UX5-AML 工作包](../../../project/ux-v5-workpackets/UX5-AML.md) 第 4 節的 UC-17-A（`UX5-UC-17-A-E01`，對應 `UX5-AML-W03`）。原卡 UX5-AML 的狀態、候選、`UX5-FOUNDATION` 相依、S17.1–S17.3 畫面與正式外部驗收均保留，不由本卡結案或替代。

- 基底分支：`origin/dev@2c7d5bda`（已包含 `eb30f0aaf0924cece3ebab07d667b8aa28dcc87e`，UX5-AML-DEV-13 #500）。
- 本卡分支：`antigravity2/ux5-aml-dev-14`。
- 環境：本 VM，Python 3.12、pytest 9.2.0。全用合成資料、替身供應商與記憶體儲存（PostgreSQL 另列獨立探測），未啟動產品伺服器、瀏覽器或 Compose。

## DEV-13 缺口清單與候選項目在最新主線的重現結果

在 `2c7d5bda` 執行 DEV-12 缺口探測腳本（從 `tests/modules/aml_cft/ux5-subflow-behavior.md` 擷取至 `/tmp/ux5_aml_gaps.py`）與 DEV-13 逾時探測（從 `tests/modules/aml_cft/ux5-subflow-gap-fixes.md` 擷取至 `/tmp/ux5_aml_dev13_probe.py`），並對照本卡任務卡之首選／備選缺口：

| 子流程 | 項目／編號 | `2c7d5bda` 實際結果 | 本卡處理決策與理由 |
| --- | --- | --- | --- |
| UC-17-A | **首選 `UC-17-A-E01`**（較舊檢核 `clear` 蓋過較新失敗） | **可重現**（下方修正前重現退出碼 `1`，`assert 'approved' == 'pending'`） | **選定修正**。可完整在本卡 `write_scopes`（`service.py`、`postgres_repository.py`）內修正，不碰共用契約、HTTP、worker 或 DB migration |
| UC-17-C | 備選 `UC-17-C-E02`（`decide_aml_case` 未阻擋仍待回執／補正的申報） | 設計上已刻意解耦 | **不選**。`tests/modules/aml_cft/test_ux5_subflow_gap_fixes.py::test_g9_filing_stays_operable_after_the_relationship_decision` 與 `test_ux5_filing_lifecycle.py`（L158–160、L198–199、L481–500）明定關係核決與受限申報生命週期獨立，`decide_aml_case` 可在申報為 `correction_required` 時進行；且 `ux5-subflow-gap-fixes.md` L101 記錄 `closed` 條件待政策核定 |
| UC-17-B | G1（B-E02：AML 未放行時退款仍送出） | 仍在（DEV-12 探測 2 例皆失敗） | 範圍外，需改 `apps/api/src/modules/finance_control/` 與 UX5-REFUND 協調，保留接回 `UX5-AML` |
| UC-17-D | G2（D-N01：複核案未連回原限制案） | 仍在（DEV-12 探測失敗） | 範圍外，需資料表與 OpenAPI `AmlCase` 契約欄位，保留接回 `UX5-AML` |
| UC-17-D | G3 逾時路徑（D-E01：worker 逾時將 denied 改寫為 pending） | 仍在（DEV-13 逾時探測 1 例失敗） | 範圍外，需改 `workers/tasks/aml_cft/tasks.py`，保留接回 `UX5-AML` |
| UC-17-B/D | G5（B-N01／D-N01：缺乏分層限制範圍與解除條件） | 仍在（DEV-12 探測失敗） | 範圍外，需 OpenAPI、資料表與 `BIZ-AML-01` 法遵核定，保留接回 `UX5-AML` |
| UC-17-A | G6（A-E01：承辦查不到失敗的檢核） | 仍在（DEV-12 探測失敗） | 範圍外，需改 `http.py`、OpenAPI 與 `longhao_platform/work_items.py`，保留接回 `UX5-AML` |
| UC-17-B | G7（B-N01：客戶收不到中性補證要求） | 仍在（DEV-12 探測失敗） | 範圍外，需跨模組中性事件契約與申請端畫面，保留接回 `UX5-AML` |
| UC-17-A/D | G8（A-E02／D-N01：沒有下次檢核日與週期排程） | 仍在（DEV-12 探測失敗） | 範圍外，需 `BIZ-AML-01` 核定週期與 `workers/tasks/aml_cft/tasks.py`，保留接回 `UX5-AML` |

DEV-12 與 DEV-13 探測實際輸出（在 `2c7d5bda` 執行）：

```text
=== DEV-12 GAP PROBE ===
FFF...FFFF                                                               [100%]
7 failed, 3 passed, 2 warnings in 119.68s (0:01:59)
DEV12_EXIT=1
=== DEV-13 TIMEOUT PROBE ===
F                                                                        [100%]
1 failed, 1 deselected, 2 warnings in 23.50s
DEV13_EXIT=1
```

其中 DEV-12 探測通過的 3 例為 DEV-13 已修正的 G3（`clear`、`error`）與 G4；其餘 7 例（G1 pending、G1 denied、G2、G5、G6、G7、G8）與 DEV-13 逾時探測皆仍失敗。

## 修正前失敗重現（UC-17-A-E01）

指令：

```bash
export PATH="/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin:$PATH" PYTHONPATH=.:apps/api/src
python -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_recorded_gap_fix.py
```

修正前結果（退出碼 `1`）：

```text
F                                                                        [100%]
=================================== FAILURES ===================================
____________ test_stale_clear_never_overrides_newer_screening_error ____________
tests/modules/aml_cft/test_ux5_recorded_gap_fix.py:36: in test_stale_clear_never_overrides_newer_screening_error
    assert clearance["decision"] == "pending"
E   AssertionError: assert 'approved' == 'pending'
E     
E     - pending
E     + approved
1 failed, 2 warnings in 19.36s
```
