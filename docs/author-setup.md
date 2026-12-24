# The author's setup (`author` preset)

[简体中文](author-setup.zh-CN.md) | [Back to the README](../README.md)

This is how the author of multi-agent-coordination-kit runs it. It is an example of a setup with several providers and accounts, not a requirement. With one or two subscriptions, start from the `solo` preset.

## Subscriptions

Claude Pro ×1, GPT Plus ×14 (13 managed by Orca, plus 1 signed in on the machine itself), Google One Pro ×2.

## Steps and models

| Step | Model | Fallback |
|---|---|---|
| Coordinate, plan, merge | Opus 5.6 medium | Sonnet 5.6 medium |
| UI design (interface changes only) | GPT 6.3 Astra high | Gemini Neon high |
| Implementation | GPT 6.2 Sol high | Gemini Neon medium |
| Independent tests (high-risk tasks only) | Gemini Neon high | GPT 6.2 Sol high |
| UI tests (interface changes only) | Gemini Neon high | GPT 6.3 Astra high |

GPT has the most quota here, so it implements. Claude has the least, so it only coordinates and plans. One provider designs the interface and another tests it. When GPT quota is short overall and Gemini has some to spare, ordinary small tasks go to Gemini Neon medium.

## Picking an account

This part needs [Orca](https://github.com/stablyai/orca), which manages the accounts and reports their quota.

- Weekly quota decides which account to use. The 5h quota only decides whether it can be used right now.
- Accounts change only between tasks.
- The machine's own `system` account is used last. After a worker is started or continued, the account selected before is put back.
- Work begins with a boot, so that the 5h windows start early.
- The quota estimates are learned; nothing needs manual calibration.

The formula and an example are in [references/accounts.md](../references/accounts.md).

Before you use several accounts, check that your provider's terms allow it.
