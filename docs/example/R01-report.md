# R01 — Monthly reports and CSV export

- Step: `implement` · Date: 2026-12-23 · Model and effort: session defaults
- Branch: `feat/r01-month-export` · Worktree: `/tmp/demo-kit/worktrees/R01`
- Base SHA: `db9c3e99abed38f0783d45b36eadbeab479ae21d` · Last work commit before this report: `8a6d4ea323f69ac76b755145771282a7eca7ea4f`
- Migrations: none
- Configuration / env vars: none
- Merge readiness: ready

## Result

`report --month YYYY-MM` validates the requested month with argparse and totals expenses in that year and month. `report` continues to show all totals when the option is omitted.

`export OUTPUT` writes UTF-8 CSV in stored order and preserves the original text of amounts. If the destination points to the JSON data file, the command returns a usage error before writing.

## Changed files

- `expenses/__main__.py` defines the month option and the export command.
- `expenses/report.py` applies the optional month filter before totaling records.
- `expenses/store.py` reads numeric amounts as text for export and writes the CSV.
- `tests/test_report_and_export.py` covers the new CLI behavior, CSV round trips, and preservation of the source file.

## Verification

| Command | Result |
|---|---|
| `python3 -m unittest` | 9/9 passed, including the original test |
| R01 CLI acceptance sequence using `python3 -m expenses` | 3/3 checks passed for the monthly total, CSV contents, and invalid month exit code |
| `git diff --cached --check` | Passed |

## Tried and rejected

Zsh reserves `status`. The CLI smoke check captured the exit code in `expense_exit`.

## Risks and open issues

The report filter uses the `YYYY-MM-` prefix of stored date strings, consistent with the CLI's expected `YYYY-MM-DD` input. No open issues for that format.

## Proposed changelog entries

- Add calendar-month filtering to expense reports and UTF-8 CSV export for all expenses.

## Proposed README text

- `python3 -m expenses report --month 2026-01` shows January 2026 totals by category. Run `python3 -m expenses report` for totals across all dates.
- `python3 -m expenses export expenses.csv` writes all expenses to a UTF-8 CSV file, replacing an existing file at that path. The file contains the `date`, `category`, and `amount` columns in that order.
