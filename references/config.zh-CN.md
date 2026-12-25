# config.toml 说明

[English](config.md)

`.coordination/config.toml` 归项目所有，`kit.py upgrade` 只会改其中的 `kit_version`，并删掉仍是旧默认值的两项额度估算。

每次修改后运行 `kit.py check`，派工前也会自动检查。填错的值会拦住派工，拼错的键只提醒。

## 不能改的

`[coordinator]` 只有一个，只有它对接开发者和合并代码。出现第二个协调者、给协调者写 `count`，或者把 `integrate` 交给 worker，`check` 都会报错。

协调者的 agent、型号和 effort 可以换。可选的 `fallback = { agent, model, effort }` 指定额度用完时由谁接替。它是接替，不是并存：先结束原会话，再开新会话。

## 步骤

`[[steps]]` 按文件里的顺序执行，可以随意增加、删除或调换。

| 键 | 取值 | 含义 |
|---|---|---|
| `id` | 不重复的名字 | 用在交接文件名里 |
| `does` | 文字 | 这一步做什么，会写进 worker 的任务书 |
| `run` | `coordinator`、`worker` | 由谁做 |
| `when` | `always`、`ui`、`risk` | `ui` 只在任务涉及界面时执行，`risk` 只在高风险任务里执行（权限、资金、数据迁移或删除、并发） |
| `models` | `{ agent, model, effort }` 列表 | 按优先级排列 |
| `count` | 1 到模型个数 | 同时用几个模型，不能超过两个 `limits` 里的上限 |
| `small_task_model` | `{ agent, model, effort }`，可省略 | 首选模型的账号整体偏紧、而这个模型的账号有余量时，普通小任务改用它 |

前 `count` 个模型同时开工，其余是后备，在额度耗尽、没有进展或超过 `max_fix_rounds` 时接手。想让两个模型做同一步再比较结果，就设 `count = 2`，额度消耗也会翻倍。

例如，加一步由另一个模型做的审查：

```toml
[[steps]]
id = "review"
does = "只读审查改动，列出问题、位置和复现条件"
run = "worker"
when = "always"
count = 1
models = [{ agent = "codex", model = "gpt-6.3-astra", effort = "high" }]
```

## 其他设置

| 键 | 含义 |
|---|---|
| `language` | `en` 或 `zh`：和开发者沟通、写跟踪表和 changelog 用的语言 |
| `dispatcher` | `orca`：通过 Orca 启动 worker。`manual`：协调者写好任务书，由开发者开会话 |
| `[project]` | 集成分支、跟踪表和交接文件的路径，以及 worktree 放在哪里。`worktree_root` 要在仓库和同步目录之外 |
| `limits.max_parallel_workers` | 所有步骤加起来，最多同时运行几个 worker |
| `limits.max_fix_rounds` | 同一个模型修同一个问题最多几轮 |
| `limits.max_models_per_step` | 同一任务的同一步，换过几个模型仍失败，协调者就停下来问开发者 |
| `limits.max_task_fix_rounds` | 整个任务最多修几轮，换步骤或拆子任务不重新计数。默认 6 |
| `limits.max_task_quota_ratio` | 一个任务各步骤的用量，平均超过同等大小任务平常用量的几倍时停下来问。默认 3.0 |
| `accounts.strategy` | `weekly_urgency`（仅 Orca）：每次派工都选号；`current`：始终用当前选中的账号。见 [accounts.zh-CN.md](accounts.zh-CN.md) |
| `accounts.switch_margin` | 紧迫度差距在这个比例以内视为相同 |
| `accounts.weekly_per_5h_window` | 用满一个 5h 窗口约耗多少 % 周额度。省略时自动学习，从 16 开始；写了数字就固定用它 |
| `accounts.use_system_account` | 仅 Orca。系统本身登录的账号，区别于 Orca 托管的账号。`last`：没有托管账号可用时才用；`any`：和其他账号同等对待；`never`：不用 |
| `accounts.task_5h_percent` | 小、中、大任务各需要多少 % 的 5h 额度。省略时自动学习，从 15、40、75 开始；写了的档位固定不变 |
| `accounts.ignore_5h` | `true` 时选号完全不看 5h 额度。默认 `false`；没有 5h 窗口的账号本来就只看周额度 |
| `accounts.wake_unused_at` | 最近一周用掉总额度的这个比例时，开机也唤醒周额度还没启动的账号。默认 0.80 |
| `accounts.warmup` | 每种 agent 开机时用的 `{ model, effort }`，选最便宜的。没写的 agent 不开机 |
