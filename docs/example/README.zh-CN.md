# 示例：一个真实任务的完整过程

[English](README.md) | [返回主 README](../../README.zh-CN.md)

记录于 2026-12-23，使用 `solo` 预设，没有用 Orca。Claude Opus 5.6（medium）担任协调者，Codex 用 GPT 6.2 Sol（high）写代码。项目是专门为这个示例写的 Python 小型记账工具。

这些会话由脚本启动，并关闭了权限确认。平时使用时你需要批准命令、查看过程，所以会更久。原话是英文，这里译成中文，「［…］」表示有省略。链接里的文件没有改动过。

## 1. 向协调者提需求

> 给 report 命令加一个 --month YYYY-MM 选项，再加一个 export 命令，把开销写入 CSV 文件。

两部分要改同一个文件，所以协调者把它们放在一个任务里，并写好了[任务书](R01-task.md)，包括范围、具体行为和验收命令。26 秒后它回复：

> **下一步：** 在 `/private/tmp/demo-kit/expenses` 打开一个 Codex 会话，模型 `gpt-6.2-sol`，effort `high`，然后粘贴：
>
> 你是任务 R01 的 worker。阅读 /private/tmp/demo-kit/expenses/docs/handoffs/R01-implement.spec.md 并执行。［…］

## 2. worker 写代码

Codex 建好自己的 worktree 和分支，写完代码和测试并提交，留下了[报告](R01-report.md)，用时 154 秒。

> **R01 可以合并了。** ［…］`python3 -m unittest` 的 9 个测试全部通过，命令行验收的 3 项检查全部通过。

## 3. 审核和合并

把 worker 的回复粘贴给协调者后，它读了改动，打了 checkpoint 标签，合并，在 `main` 上重新跑测试，并更新了[跟踪表](TRACKER.md)，用时 18 秒。它还主动指出了两件事：

> **worker 额外加的：** `export` 会拒绝覆盖你的 JSON 数据文件。任务书里没有这条，但它能防止数据丢失，所以我保留了。

> worker 的交接报告里，模型只写了「会话默认」，所以我无法确认它是否按配置用了 high effort 的 `gpt-6.2-sol`。

确认 Codex 会话已关闭后，它删除了 worktree 和已合并的分支。`main` 上的历史：

```text
* 8cbf6be Record R01 cleanup in the tracker
* 6a1ccf1 Record R01 integration and document the new commands
*   d3d7cbc Merge R01: monthly reports and CSV export
|\
| * 8f8fc21 Document R01 implementation handoff
| * 8a6d4ea Add monthly expense reports and CSV export
|/
* db9c3e9 Set up multi-agent coordination workflow
* 5bc3781 Expense tracker with add and report
```

## 这个示例没有展示什么

这只是一个小任务，只有一个 worker，中间也没有失败。它没有展示多个 worker 并行、修复失败、会话撞上额度限制，也不能说明这套流程比单个会话更好。这么小的改动，用一个会话大概就够了。
