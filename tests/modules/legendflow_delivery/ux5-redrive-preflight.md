# UX5-DELIVERY-DEV-16 交付死信重驅

接回 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) W02、S08.1 的 UC-08-B-N01、B-E01。
本卡處理 [DEV-15 診斷](ux5-delivery-subflow-behavior.md) 的 G4b 與 G4c。
DEV-15 由 Antigravity 獨審 [#490](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/490) 的
`d267a2433d00ad11dd212ecf60364a1d469e2840`，合併版為 `92b8ae8e5ceec42a04e2058570e1983a789cb34d`。
本分支 `codex/ux5-delivery-dev-16` 開工基底為含該合併版的 `origin/dev@a09d2b272a502c25292be47d94101ee0f60a0622`。

## 原探針與重現命令

開工基底執行 G，exit 1，2 failed、9 deselected、0 skipped，94.20 秒。
從 DEV-15 文件原樣抽出探針，兩例皆用 `delivery_host` 的正式 `create_app`、合成身分、發布流程與五次通路拒絕形成死信。

- G4b（`test_g4b_expired_dead_letter_omits_redrive_action` 第 104 行）在正式宿主取得 M09 服務後以主管身分呼叫 `_delivery_actions`，過期仍得到 `['redrive_delivery_event']`。
- G4c（`test_g4c_redrive_blocks_unreadable_report_at_command_time` 第 135 行）將原報告物件摘要換為 64 個零，主管 POST 回 `202`、`status=accepted`，預期 `409`。此時尚未執行下一輪派送。

```bash
export PYTHONPATH=.:apps/api/src
PY="$ORCH_STATUS_ROOT/.venv/bin/python"  # 或已安裝本庫測試相依的 Python 3.12
T=tests/modules/legendflow_delivery
OUT=$(mktemp -d)
awk '/^```python$/{p=1;next}/^```$/{p=0}p' "$T/ux5-delivery-subflow-behavior.md" > "$OUT/ux5_delivery_gaps.py"
# G
"$PY" -m pytest -q -rs --tb=short -p no:cacheprovider --rootdir=. "$OUT/ux5_delivery_gaps.py" -k 'test_g4b or test_g4c'
```
