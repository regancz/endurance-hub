# 恢复判断规则

判定由 `endurance_hub/service/recovery.py` 计算，输出 `level`（green / yellow / red / unknown）、
`guidance`、`signals`（依据）和 `missing`（缺失指标）。skill 只解读，不重算。

## 各信号

| 信号 | 数据源字段 | 基线 | 黄灯 | 红灯 |
|---|---|---|---|---|
| HRV | `hrv` | 前 30 天均值与标准差，至少 7 个样本 | z ≤ -1 | z ≤ -2 |
| 静息心率 | `restingHR` | 前 30 天均值，至少 7 个样本 | 高出基线 ≥ 5 bpm | 高出基线 ≥ 8 bpm |
| 睡眠 | `sleepSecs` | 前一晚时长 | 当晚 < 6.5 小时 | 连续两晚 < 6 小时 |
| 训练准备度 | `readiness`（Garmin 0-100） | 无 | < 60 | < 40 |
| 负荷比 | `atl / ctl`（Intervals.icu） | 无 | > 1.3 | > 1.5 |

## 合成规则

- 总体等级取所有**可用**信号里最差的一个。
- 一个信号都没有 → `unknown`，`guidance` 为"数据不足，先同步再判断"。
- 基线样本不足 7 个 → 该信号进 `missing`，不参与判定。
- HRV 基线标准差为 0（长期无波动）→ 低于基线记黄灯，否则绿灯。
- HRV 只看**偏低**；偏高不降级。

## 读 signals 的要点

每条 signal 含 `metric` / `value` / `source` / `fetched_at` / `baseline` / `rule` / `level`。
回答时至少引用 `value`、`rule`、`source` 和日期，让用户能自己复核。

## 明确不做的事

- 不用单日 HRV 下"你生病了"之类的结论。
- 不把 Garmin 准备度和 HRV 当成互相独立的证据重复计数——两者同源时按同一事实表述。
- 不给医疗、营养、补给处方。
