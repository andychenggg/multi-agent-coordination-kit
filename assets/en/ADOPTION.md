# Moving to the multi-agent workflow: handover checklist

The new workflow starts when every box is ticked and `kit.py activate` has run. Until then
the project keeps working the way it did. Do not delete, reset, stash or merge anything
just to clear this list.

## 1. Current state (scanned automatically, {{DATE}})

Integration branch: `{{BRANCH}}`

{{INVENTORY}}

## 2. Work in progress

Give every unmerged branch, extra worktree, stash and uncommitted change above a task ID
and a tracker row, or write down why it is dropped.

- [ ] All work in progress is in the tracker or explicitly closed
- [ ] Sessions still running have committed and written a handoff, or the developer confirmed they stopped

## 3. Existing rules

Go through the rule files listed above. Where they conflict with this workflow, the
developer decides which rule stays, and the original file is edited to match.

- [ ] Existing rule files are reviewed and conflicts are settled

## 4. New setup

- [ ] The developer confirmed the steps, models and account strategy in `.coordination/config.toml`
- [ ] Setup, test and build commands are in AGENTS.md or the README, where workers find them
- [ ] The developer agrees to use the new workflow from now on
