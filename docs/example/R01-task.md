You are a worker. Read `.coordination/WORKER.md` before you start.

# R01 — report --month and CSV export

- Step: `implement`. Write the code and tests, and make them pass.
- Branch: `feat/r01-month-export`
- Worktree: `/tmp/demo-kit/worktrees/R01` (create it as WORKER.md describes)
- Base SHA: `db9c3e99abed38f0783d45b36eadbeab479ae21d` (`main`)
- Previous handoff: none

## Scope

Change only `expenses/` and `tests/`, plus your handoff file. Standard library only.
Do not edit the README or the tracker; propose README text in the handoff.

Read first: `expenses/__main__.py`, `expenses/report.py`, `expenses/store.py`,
`tests/test_expenses.py`.

## Behavior

1. `report --month YYYY-MM` totals only the expenses dated in that month.
   - Without `--month`, the output is unchanged.
   - A month with no expenses prints nothing and exits 0.
   - A value that is not exactly four digits, a hyphen and a month 01-12 (such as
     `2026-13`, `2026-1` or `january`) is an argparse usage error: message on stderr,
     exit code 2.
2. `export OUTPUT` writes all expenses to the CSV file at the required path `OUTPUT`.
   - Header `date,category,amount`, then one row per expense in stored order.
   - UTF-8, written with the `csv` module so commas, quotes and newlines in a category
     survive a round trip. Amounts are written as stored, without rounding.
   - An existing `OUTPUT` file is overwritten. With no expenses, only the header is written.
   - The JSON data file is not modified.

Not in scope: `--month` on `export`, CSV import, validating dates in `add`.

## Acceptance criteria

- `python3 -m unittest` passes, including the existing test unmodified.
- New tests cover every behavior listed above, including the same month number in two
  different years, the three invalid month examples, and a category containing a comma,
  a quote and a non-ASCII character.
- This runs from the worktree and prints the output below:

  ```sh
  d=$(mktemp -d)
  python3 -m expenses --file "$d/e.json" add 2026-01-05 food 12.5
  python3 -m expenses --file "$d/e.json" add 2026-02-01 "food, drink" 7.5
  python3 -m expenses --file "$d/e.json" report --month 2026-01
  python3 -m expenses --file "$d/e.json" export "$d/out.csv"
  cat "$d/out.csv"
  python3 -m expenses --file "$d/e.json" report --month 2026-13; echo "exit $?"
  ```

  ```
  food: 12.50
  date,category,amount
  2026-01-05,food,12.5
  2026-02-01,"food, drink",7.5
  (usage error on stderr)
  exit 2
  ```

## Finish

Follow "Finish" in WORKER.md. Handoff path: `docs/handoffs/R01-implement.md`, in your
worktree, committed on your branch.
