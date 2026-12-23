# config.toml 说明

[English](config.md)

`.coordination/config.toml` 归项目所有，`kit.py upgrade` 只会改其中的 `kit_version`。每次修改后运行 `kit.py check`。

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
| `when` | `always`、`ui` | `ui` 只在任务涉及界面时执行 |
| `models` | `{ agent, model, effort }` 列表 | 按优先级排列 |
| `count` | 1 到模型个数 | 同时用几个模型 |

前 `count` 个模型同时开工，其余是后备，在额度耗尽或超过 `max_fix_rounds` 时接手。想让两个模型做同一步再比较结果，就设 `count = 2`，额度消耗也会翻倍。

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
| `limits.max_models_per_step` | 换过几个模型仍失败，协调者就停下来问开发者 |
| `accounts.strategy` | `weekly_urgency`（仅 Orca）或 `current`，见 [accounts.zh-CN.md](accounts.zh-CN.md) |
| `accounts.switch_margin` | 紧迫度差距在这个比例以内视为相同 |
| `accounts.weekly_per_5h_window` | 用满一个 5h 窗口约耗多少 % 周额度。这是估算，请按汇报里的用量修正 |
| `accounts.use_system_account` | 仅 Orca。系统本身登录的账号，区别于 Orca 托管的账号。`last`：没有托管账号可用时才用；`any`：和其他账号同等对待；`never`：不用 |
| `accounts.task_5h_percent` | 小、中、大任务各需要多少 % 的 5h 额度，同样是估算 |
