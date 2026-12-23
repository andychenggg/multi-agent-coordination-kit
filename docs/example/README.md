# Example: one real task, start to finish

[简体中文](README.zh-CN.md) | [Back to the main README](../../README.md)

This run was recorded on 2026-12-23 with the `solo` preset, without Orca. Claude Opus 5.6 (medium) coordinated and Codex with GPT 6.2 Sol (high) wrote the code. The project was a small Python expense tracker made for this example.

The sessions were started from a script with permission prompts turned off. In normal use you approve commands and read along, so it takes longer. Quotes are shortened where you see "[…]". The linked files are unedited.

## 1. The request, to the coordinator

> Add a --month YYYY-MM option to the report command, and an export command that writes the expenses to a CSV file.

The coordinator kept both parts in one task, because they change the same file, and wrote [the task file](R01-task.md) with the scope, exact behavior and acceptance commands. It replied after 26 seconds:

> **Your next step:** open a Codex session in `/private/tmp/demo-kit/expenses` with model `gpt-6.2-sol` and effort `high`, then paste:
>
> You are a worker for task R01. Read /private/tmp/demo-kit/expenses/docs/handoffs/R01-implement.spec.md and carry it out. […]

## 2. The worker

Codex created its own worktree and branch, wrote the code and tests, committed, and left [its report](R01-report.md). This took 154 seconds.

> **R01 is ready to merge.** […] `python3 -m unittest` passed all 9 tests. The CLI acceptance sequence passed all 3 checks.

## 3. Review and merge

The worker's message was pasted back to the coordinator. It read the diff, tagged a checkpoint, merged, ran the tests again on `main` and updated [the tracker](TRACKER.md). This took 18 seconds. It also pointed out two things nobody had asked about:

> **Added by the worker:** `export` refuses to write over your JSON data file. That wasn't in the spec, but I kept it because it prevents losing your data.

> The worker's handoff gives its model only as "session defaults", so I can't confirm it ran on `gpt-6.2-sol` at high effort as configured.

After confirming that the Codex session was closed, it removed the worktree and the merged branch. The history on `main`:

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

## What this does not show

This is one small task with one worker and no failures. It does not show parallel workers, a failed fix, a session that hits its usage limit, or whether the workflow beats a single session. For a change this small, a single session would probably have been enough.
