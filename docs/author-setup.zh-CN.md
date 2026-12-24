# 作者的配置（`author` 预设）

[English](author-setup.md) | [返回 README](../README.zh-CN.md)

这是 multi-agent-coordination-kit 作者自己的用法，用来示范多家模型、多个账号怎么配，不是使用门槛。只有一两个订阅时，请从 `solo` 预设开始。

## 订阅

Claude Pro ×1、GPT Plus ×14（13 个由 Orca 托管，另有 1 个是系统本身登录的）、Google One Pro ×2。

## 步骤和模型

| 步骤 | 模型 | 后备 |
|---|---|---|
| 协调、规划、合并 | Opus 5.6 medium | Sonnet 5.6 medium |
| UI 设计（涉及界面时） | GPT 6.3 Astra high | Gemini Neon high |
| 实现 | GPT 6.2 Sol high | Gemini Neon medium |
| 独立测试（仅高风险任务） | Gemini Neon high | GPT 6.2 Sol high |
| UI 测试（涉及界面时） | Gemini Neon high | GPT 6.3 Astra high |

这里 GPT 额度最多，所以负责实现；Claude 额度最少，只做协调和规划；界面由一家模型设计、另一家测试。GPT 额度整体偏紧、Gemini 有余量时，普通小任务改由 Gemini Neon medium 实现。

## 选账号

这部分需要 [Orca](https://github.com/stablyai/orca)，由它管理账号并提供额度数据。

- 周额度决定用哪个账号，5h 额度只决定它现在能不能用。
- 换号只发生在任务之间。
- 系统本身登录的 `system` 账号最后才用。每次启动或续用 worker 后，恢复成之前选中的账号。
- 开工时先开机，让各账号的 5h 窗口提前计时。
- 额度估算自动学习，不用手工校准。

公式和例子见 [references/accounts.zh-CN.md](../references/accounts.zh-CN.md)。

使用多个账号之前，先确认服务商的条款允许这样做。
