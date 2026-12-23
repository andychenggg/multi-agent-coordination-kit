# Task tracker

Only the coordinator edits this file. The four columns are independent: merged code still
needs testing after integration, and passing locally does not mean released.

- Development: to do / in progress / paused / done (for paused, state what resumes it)
- Acceptance: to test / passed
- Mainline: to merge / merged
- Release: to release / released / not applicable
- Use "—" for a stage that has not been reached

| ID and scope | Development | Acceptance | Mainline | Release | Updated | Evidence and next step |
|---|---|---|---|---|---|---|
| R01: `report --month YYYY-MM` and `export` to CSV | done | passed | merged | to release | 2026-12-23 | Handoff: `docs/handoffs/R01-implement.md`. Merge d3d7cbc; 9/9 tests and the CLI acceptance sequence pass on `main`. Worktree and branch removed. Next: release when the developer authorizes it |

## Integration log

For each batch: checkpoint tag, merge order and SHAs, migrations, full test result, open problems.

- 2026-12-23, R01: checkpoint `checkpoint/r01-pre-merge` (db9c3e9); merged `feat/r01-month-export` (8f8fc21) as d3d7cbc; no migrations; 9/9 tests passed; no open problems.

## Release log

For each release: tag, commit, service version, database version, time, production check.
