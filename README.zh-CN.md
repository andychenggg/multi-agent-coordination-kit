# Multi-agent coordination kit：让 Claude Code 和 Codex 协作开发同一个项目

[English](README.md) | 简体中文

**multi-agent-coordination-kit 是给独立开发者的 skill，适合用 Claude Code、Codex、Gemini 等 AI 写代码的人。它在你的 git 仓库里建立一套协作流程：一个协调者会话负责规划、审核和合并，多个 worker 会话各自在独立的 git worktree 里写代码，并交回带测试结果的报告。**

如果你遇到过这些情况，它会有帮助：

- 两个 AI 会话改同一份代码，互相覆盖。
- 新开的会话不知道上一个会话做过什么决定、试过什么办法。
- AI 说「做完了」，后来才发现测试根本没跑。

它是一套规则加两个 Python 小脚本，不是应用，也不是服务。规则以普通文件的形式放在你的仓库里，不管用哪家的 agent，之后的会话都会照着做。

非商业用途免费。用它开发要盈利的产品算商业用途，同样免费，但要[先通知作者](COMMERCIAL.md)。

<!-- 演示 GIF 放这里：docs/assets/demo.gif -->

## 快速开始

需要 git、Python 3.11 或更新版本（用 `python3 --version` 查看），以及至少一个 AI 编程工具。macOS 自带的 Python 版本太旧，可以用 `brew install python` 安装新版。不支持 Windows。

**1. 安装 skill**，装给担任协调者的那个工具。

Claude Code：

```bash
git clone https://github.com/andychenggg/multi-agent-coordination-kit ~/.claude/skills/multi-agent-coordination-kit
```

Codex，以及其他读取 `~/.agents/skills` 的工具：

```bash
git clone https://github.com/andychenggg/multi-agent-coordination-kit ~/.agents/skills/multi-agent-coordination-kit
```

**2. 初始化项目。** 在你的项目里打开 agent，告诉它你有哪些订阅，例如：

> 用 multi-agent-coordination-kit 初始化这个项目。我有一个 Claude 订阅和一个 ChatGPT Plus 订阅，不用 Orca。

如果项目里已经有代码，agent 会先列出未合并分支、worktree、stash 和已有的规则文件，再和你一起完成交接清单。清单完成之前，新流程不会生效，已有文件也不会被改动。

**3. 提需求。** 协调者会写好任务书，告诉你该打开哪个 agent、粘贴哪句话。worker 做完后，回到协调者那里，由它审核、测试并合并。

## 一个任务的实际过程

下面是用 `solo` 预设真实跑过的一次：Claude 协调，Codex 写代码。

1. **你向协调者提需求：**「给 report 命令加 --month 选项，再加一个 export 命令，把开销写入 CSV 文件。」
2. **它写好[任务书](docs/example/R01-task.md)**，包括范围和验收命令，并给你一句话，让你粘贴到 Codex。
3. **Codex 在自己的 worktree 和分支里完成**，留下[报告](docs/example/R01-report.md)：9 个测试全部通过。
4. **协调者审核并合并**，在 `main` 上重新跑测试，更新[跟踪表](docs/example/TRACKER.md)，并告诉你 worker 多加了一项任务书里没有的保护。

[完整示例](docs/example/README.zh-CN.md)里有对话原文的译文、用时，以及这次运行不能说明什么。

## 谁来启动 worker

| | `solo` 预设 | `author` 预设 |
|---|---|---|
| 适合 | 一两个订阅 | 多家模型、多个账号 |
| 启动 worker | **你自己开会话**，粘贴协调者给的那句话 | 协调者通过 [Orca](https://github.com/stablyai/orca) 启动 |
| 默认模型 | 全部用 Claude。初始化时可以指定别的模型，也可以之后改配置 | 见[作者的配置](docs/author-setup.zh-CN.md) |
| 是否跑过真实任务 | 是，见上面的例子 | 还没有完整跑过，只测试过脚本 |

## 会往项目里加什么

| 文件 | 用途 |
|---|---|
| `.coordination/config.toml` | 步骤、模型和各种上限。[全部设置](references/config.zh-CN.md) |
| `.coordination/COORDINATOR.md`、`WORKER.md` | 两种角色各自的规则 |
| `.coordination/dispatch.py`、`pick_account.py`、`quota.py` | 派工和退回、选账号、学习额度用量（仅 Orca） |
| `.coordination/usage.py`、`check_config.py`、`build-lock.sh`、`NOTICE` | 提示 worker 何时交接；检查配置；让重型构建逐个执行；许可声明 |
| `AGENTS.md`、`CLAUDE.md` | 加一小段，让每个会话都能找到规则。你原有的内容会保留 |
| `docs/TRACKER.md`、`docs/handoffs/` | 任务状态和 worker 的报告 |

步骤的数量和内容、每步用哪些模型、同时跑几个、重试几次后停下来，都可以改。不能改的只有一条：协调者只有一个，也只有它和你沟通。

**哪些有强制检查，哪些没有。** `kit.py check` 会拒绝无效配置，例如出现第二个协调者；交接清单没完成时，`kit.py activate` 会拒绝执行。其他规则，例如不改出范围、不擅自推送，都只是给 AI 的指令，它们仍可能出错。所以请保留平时的权限设置，合并的内容也要自己看一眼。

## 和同类工具的区别

以下内容于 2026-12-23 对照各项目的文档核实。

| | 是什么 | 什么时候选它 |
|---|---|---|
| **本项目** | 放在仓库里的规则和脚本，任何读取 `AGENTS.md` 的 agent 都能用 | 想让 Claude Code、Codex 等遵守同一套写下来的流程，也不介意自己开 worker 会话 |
| Claude Code 的[子代理](https://code.claude.com/docs/en/sub-agents)和 [agent teams](https://code.claude.com/docs/en/agent-teams) | Claude Code 自带。agent teams 仍是实验功能，默认关闭 | 只用 Claude，想让它自己分工 |
| [Orca](https://github.com/stablyai/orca) | 桌面应用，能在并行的 worktree 里运行多个 agent，也能替你启动 worker | 想要可视化的工作台。本项目可以通过它启动 worker |
| [oh-my-claudecode](https://github.com/Yeachan-Heo/oh-my-claudecode) | Claude Code 插件，带团队模式，也能在 tmux 里启动 Codex 和 Gemini worker | 主要用 Claude Code，想要开箱即用的自动化 |
| [ultraswarm](https://github.com/fubak/ultraswarm) | Node 程序，自动拆任务、在 worktree 里运行多个编程 CLI、审核并合并 | 想全程自动化，并且至少登录了两个 worker CLI |

**不适合的情况**：想让 AI 无人值守地运行；大部分改动小到一个会话就能做完；项目没有用 git；在 Windows 上开发。

## 常见问题

**怎么让 Claude Code 和 Codex 同时开发一个项目，又不互相覆盖？**
给它们各自独立的 git worktree 和分支，只让一个会话负责合并。本项目把这些写成两边都会读的规则：worker 只在自己的分支上提交，只有协调者能合并。

**只有一个订阅能用吗？**
能，用 `solo` 预设。协调者和 worker 可以是同一个工具的两个会话，照样有独立的 worktree、任务书和报告，但两个会话用的是同一份额度。

**它会自动启动别的 AI 吗？**
`solo` 不会，每个 worker 会话要你自己开。`author` 由协调者通过 Orca 启动。

**做到一半额度用完了怎么办？**
规则要求 worker 每完成一部分就提交，并随时更新报告。换一个会话、工具或账号，都可以从最后一次提交和报告接着做，不依赖聊天记录。

**会比只开一个会话更费 token 吗？**
通常会，因为每个新会话都要重新读规则和代码。小改动用一个会话更省。规则也要求协调者：各部分不能分开测试时，就不要拆任务。

**我自己写一份 AGENTS.md 不行吗？**
可以，只用一个 agent 时往往就够了。本项目多出来的是：分角色的规则、任务跟踪表、报告模板、已有项目的交接清单和配置检查。

**这是开源项目吗？**
源码公开，但许可证限制商业用途，不符合[开源定义](https://opensource.org/osd)，准确的说法是「源码公开」（source-available）。

## 更新和移除

先更新 skill，再刷新每个项目。`config.toml` 里的设置会保留：

```bash
KIT=~/.claude/skills/multi-agent-coordination-kit
git -C $KIT pull
python3 $KIT/scripts/kit.py upgrade    # 在你的项目里运行
```

从项目中移除：

1. 删除 `.coordination/` 文件夹。
2. 在 `AGENTS.md` 里删除两条 `multi-agent-coordination-kit` 注释之间的内容，注释本身也删掉。
3. 如果 `CLAUDE.md` 里的 `@AGENTS.md` 不是你原来就有的，删除这一行。
4. `docs/TRACKER.md`、`docs/handoffs/` 和 `docs/ADOPTION.md` 是你项目的记录，留不留都行。

不通过 agent，也可以自己运行脚本：

```bash
KIT=~/.claude/skills/multi-agent-coordination-kit
python3 $KIT/scripts/kit.py init --preset solo --lang zh     # 新项目
python3 $KIT/scripts/kit.py adopt --preset solo --lang zh    # 已有项目：开始交接
python3 $KIT/scripts/kit.py activate                         # 交接完成：正式生效
python3 $KIT/scripts/kit.py check                            # 检查配置
```

`--lang` 可选 `zh` 或 `en`，决定跟踪表、交接清单和配置注释的语言，以及协调者和你沟通的语言。

## 反馈和许可

有问题或发现 bug，欢迎提 [Issue](https://github.com/andychenggg/multi-agent-coordination-kit/issues)，中英文都可以。版本变化见 [CHANGELOG](CHANGELOG.md)。

采用 [PolyForm Noncommercial 1.0.0](LICENSE) 许可，并[允许通知作者后商用](COMMERCIAL.md)。许可只约束本项目自己的文件，不影响你的项目代码。
