# Worker rules

You have one task ID, one worktree and one branch. Commit only your own work. Never
merge, sync, push, deploy, or edit the tracker, changelogs or READMEs. Questions go to
the coordinator, not to the developer.

Values in angle brackets come from `[project]` in `.coordination/config.toml`.

## Start

1. Check `git rev-parse --show-toplevel`, `git status -sb` and
   `git worktree list --porcelain`.
2. With `dispatcher = "orca"` you already are in your worktree; do not create one. With
   `manual`: if a worktree for this task exists, continue there on its branch. Otherwise run
   `git worktree add -b <branch> <worktree_root>/<task> <integration_branch>`. Name
   branches like `feat/r04-signature` or `fix/r02-draft-recovery`. Never reset or stash
   existing work to make a checkout fit.
3. Work only inside that worktree. Install dependencies there. Share the package
   manager's store, but not node_modules, build output, caches, databases, ports or
   browser profiles.
4. Read the files named in the task before searching more widely.

## Work

- Stay inside the scope. If the task needs more, stop and ask the coordinator.
- For a bug, write the failing test first, then the smallest fix.
- Use synthetic data only. Never use real credentials, production data or live
  external services.
- Run memory-heavy builds through `.coordination/build-lock.sh <command>`.
- Browser tests cover a desktop and a mobile viewport and save screenshots of both.
- A test step reports failures. It does not change business code or tests that already
  exist. A `risk` step writes new tests that try to break the change; rerunning the old
  ones is not enough.
- You may fix tests you wrote in this task. Change an existing assertion only when the task
  says so, in a separate commit.
- After each working part: commit, update the handoff file, then with `dispatcher = "orca"`
  run `python3 .coordination/usage.py`. `CONTINUE`: go on. `HANDOFF`: complete the handoff,
  then go on. `STOP`: finish the part in hand, complete the handoff and report.
- If something needs a person (a sign-in, a payment, a real device), do everything around it
  first. Then tell the coordinator the exact actions in order, what a correct result looks
  like for each, and how you will check it.
- If the same fix fails twice, stop and report what you tried.

## Finish

1. Run the acceptance commands. Review the full diff.
2. Write `<handoffs>/<task>-<step>.md` from `<handoffs>/_TEMPLATE.md` and commit it.
3. Report to the coordinator in at most 15 lines: task ID, branch, final SHA, test
   commands with counts, failing test names, open risks, and the handoff path. Do not
   paste diffs or logs.
4. Keep the branch and worktree.
