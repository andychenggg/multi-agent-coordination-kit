# Multi-agent coordination kit

[English](README.md) | 简体中文

一个 skill，让项目按「一个协调者 + 多个 worker」的方式开发。协调者直接对接你，负责拆任务、派工、审核和合并；worker 各自在独立的 git worktree 里完成任务，并交回测试证据。

规则会写进项目自己的 `.coordination/` 和 `AGENTS.md`，所以初始化一次之后，后续会话都会按这套流程走，其他人克隆项目后也一样。

## 安装

需要 Python 3.11+ 和 git。多账号派工另外需要 [Orca](https://github.com/stablyai/orca)，单账号不需要。

```bash
# Claude Code
git clone https://github.com/andychenggg/multi-agent-coordination-kit ~/.claude/skills/multi-agent-coordination-kit
# Codex 等读取 ~/.agents/skills 的工具
git clone https://github.com/andychenggg/multi-agent-coordination-kit ~/.agents/skills/multi-agent-coordination-kit
```

## 使用

**新项目**：在项目里对 agent 说「用 multi-agent-coordination-kit 初始化这个项目」。流程立即生效。

**已有项目**：说「把这个项目接入 multi-agent-coordination-kit」。agent 会先列出未合并分支、worktree、stash 和旧规则，和你一起完成交接清单 `docs/ADOPTION.md`。清单全部勾选之前，新流程不会生效，已有文件也不会被改动。

之后直接对协调者提需求就行，例如「登录页加上记住我」。只读审查、发布和部署要单独说明，worker 不会自己做。

也可以手动运行脚本：

```bash
python3 <skill 目录>/scripts/kit.py init --preset solo --lang zh    # 新项目
python3 <skill 目录>/scripts/kit.py adopt --preset solo --lang zh   # 已有项目，开始交接
python3 <skill 目录>/scripts/kit.py activate                        # 交接完成，正式生效
python3 <skill 目录>/scripts/kit.py check                           # 检查配置
python3 <skill 目录>/scripts/kit.py upgrade                         # 更新规则，保留配置
```

`--lang` 可选 `zh` 或 `en`，决定跟踪表、交接清单和配置注释的语言，以及协调者和你沟通的语言。

## 预设

| 预设 | 适合 | 需要 Orca |
|---|---|---|
| `solo` | 只有一个订阅，先把流程跑起来 | 否 |
| `author` | 作者自己的配置，多家模型、多个账号 | 是 |

### 作者的默认策略

作者的订阅：Claude Pro ×1、GPT Plus ×14（13 个由 Orca 托管，另有 1 个是系统本身登录的）、Google One Pro ×2。

| 步骤 | 模型 | 后备 |
|---|---|---|
| 协调、规划、合并 | Opus 5.6 medium | Sonnet 5.6 medium |
| UI 设计（涉及界面时） | GPT 6.3 Astra high | Gemini Neon high |
| 实现 | GPT 6.2 Sol high | Gemini Neon medium |
| 脚本测试 | Gemini Neon medium | 无 |
| UI 测试（涉及界面时） | Gemini Neon high | GPT 6.3 Astra high |

选账号时，周额度决定用哪个，5h 额度只决定它现在能不能用，换号只发生在任务之间。在 Orca 环境下，系统本身登录的 `system` 账号最后才用，每次启动 worker 后把选择恢复成 `system`。算法见 [references/accounts.zh-CN.md](references/accounts.zh-CN.md)。

这份配置只适合作者的订阅组合，请改成你自己的。使用多个账号之前，先确认服务商的条款允许这样做。

## 可以改什么

都在项目的 `.coordination/config.toml` 里，说明见 [references/config.zh-CN.md](references/config.zh-CN.md)：

- 有几个步骤、顺序如何、每步做什么
- 每步用哪些模型、同时用几个
- 选账号的策略
- 并行数、修复轮数、最多换几个模型

不能改的只有一条：协调者只有一个，由它直接对接开发者。

## 许可

源码公开，采用 [PolyForm Noncommercial 1.0.0](LICENSE)。非商业用途可自由使用、修改和分发。商业用途需要先通知作者，方法见 [COMMERCIAL.md](COMMERCIAL.md)。你自己项目的代码不受影响。
