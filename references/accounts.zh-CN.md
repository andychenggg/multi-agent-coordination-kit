# 选号策略：`weekly_urgency`

[English](accounts.md)

**需要 [Orca](https://github.com/stablyai/orca)**，由它管理账号并提供额度数据。没有 Orca 时请用 `strategy = "current"`。

周额度决定用哪个账号，5h 额度只决定它现在能不能用，换号只发生在任务之间。

使用前请先确认服务商的条款允许这样使用多个账号。只有一个账号时，用 `strategy = "current"`。

## 1. 选号：谁的周额度最可能浪费

先排除 5h 余量不够做完当前任务的账号，再算：

    紧迫度 = 周额度剩余 % ÷ 本周期时间剩余 %

大于 1 说明用慢了，小于 1 说明用快了。优先用最高的。

| 账号 | 周额度剩余 | 距重置 | 紧迫度 | 顺序 |
|---|---|---|---|---|
| A | 40% | 1 天 | 2.8 | 先用 |
| B | 80% | 5 天 | 1.1 | 其次 |
| C | 30% | 4 天 | 0.5 | 省着用 |

别等到最后一天才清额度，因为 5h 限额会卡住消耗速度。假设用满一个 5h 窗口约耗 10% 周额度，A 的 40% 就要 4 个窗口。`pick_account.py` 会标出重置前已经用不完的账号。

和最高紧迫度的差距在 `switch_margin` 以内的账号，按下面的顺序选：

- 优先沿用做过上一个相关任务的账号（`--current`）。
- 大任务给 5h 余量最多的账号。
- 小任务给余量刚好够用的账号，用来消化零头。

## 2. 启动：首次使用才开始计时

这些是开发者和协调者的使用习惯，脚本不会自动执行。

- **周窗口：早启动，并错开。** 没启动的账号不会重置。3 个账号可以各隔 2 天左右启动，这样每隔两三天就有一个重置。
- **5h 窗口：开工前预热。** 比如 9 点到 14 点干活，6:30 先发一条小消息，11:30 就会重置，一个工作时段能用到两份 5h 额度。
- 多个账号的预热也要错开，避免同时用尽。

表格里的 `unused` 表示这个窗口还没启动。

## 3. 切换：按任务，不按消息

- 换号要重新加载上下文，本身就费额度，所以一个任务尽量用一个账号做完。
- 长任务让 worker 随时提交并更新交接文件。万一撞上限额，换个账号的新 worker 可以接着做。

## `system` 账号（仅 Orca）

Orca 里的 Codex 账号分两种：添加到 Orca 的托管账号，以及 `system`，也就是这台机器本身登录的账号。

- `system` 最后才用，只在没有托管账号可用时使用。可以用 `use_system_account` 修改。
- `orca account select` 会影响之后启动的所有 agent。所以每次启动 worker 后，都要把选择恢复成 `system`，否则你自己新开的会话会用到 worker 的账号。
- Antigravity 没有 `system` 账号，会恢复成原来选中的账号。

## 命令

```text
python3 .coordination/pick_account.py --agent codex --size medium
python3 .coordination/pick_account.py --agent codex --size small --current <id> --exclude <id>
python3 .coordination/pick_account.py --agent antigravity --list
```

脚本只通过 `orca account list` 读取额度，会打印 `select` 和 `restore` 命令，但不会执行。
