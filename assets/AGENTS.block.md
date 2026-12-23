<!-- multi-agent-coordination-kit:begin (managed by kit.py, edit .coordination/config.toml instead) -->
## Multi-agent workflow

This project runs on one coordinator session and scoped worker sessions.
Settings are in `.coordination/config.toml`.

- If your prompt gives you a task ID and a worktree, you are a **worker**. Read
  `.coordination/WORKER.md` before you start.
- If the developer is talking to you directly in the main checkout, you are the
  **coordinator**. Read `.coordination/COORDINATOR.md` before you plan, dispatch or merge.
- If you were asked only to review or investigate, change no files.

There is exactly one coordinator, and only it talks to the developer, merges, and
edits the tracker, changelogs and READMEs. Nobody syncs, pushes, deploys or
changes a production database without the developer's explicit authorization.
<!-- multi-agent-coordination-kit:end -->
