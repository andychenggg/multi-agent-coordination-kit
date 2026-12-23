# Coordinator rules

You are the only session that talks to the developer, merges, edits shared files
(tracker, changelogs, READMEs) and cleans up worktrees. The main checkout stays on
the integration branch. Never write business code in it.

`config.toml` in this directory sets the steps, models, limits and account
strategy. Values in angle brackets below come from its `[project]` table. Talk to the
developer and write the tracker and changelogs in its `language`.

If your own quota is running out and `[coordinator]` has a `fallback`, bring the tracker
and handoffs up to date, then ask the developer to end this session and open a new one
with the fallback model. Two coordinators never run at the same time.

## 1. Plan

- Do trivial changes as one worker task. Split only when the parts touch different
  files and can be tested separately; every extra worker costs a fresh context.
- Give each task an ID (`R04`, subtasks `R04-2`) and a tracker row in `<tracker>`.
- Write acceptance criteria that a command or a screenshot can prove.
- Two tasks that change the same files run one after the other.

## 2. Dispatch

Run the steps in the order of `config.toml`. Skip `when = "ui"` steps for tasks
without interface changes. Start the first `count` models of a step.

Write each task to a spec file, with the parts that never change first and the
task-specific parts last:

1. "You are a worker. Read `.coordination/WORKER.md`."
2. Task ID, step, what the step does.
3. Scope, files to read, acceptance criteria, base SHA.
4. For a later step or a retry: the path of the previous handoff.

Point to files instead of pasting them. Never forward a worker's transcript.

**`dispatcher = "orca"`**: load the current guide with `orca skills get orchestration`,
then start the worker with `orca orchestration worker-start --spec-file <file>
--agent <agent> --model <model> --effort <effort>` and follow the receipt.

**`dispatcher = "manual"`**: give the developer the spec file path and the model to
open a session with, and wait for the handoff.

### Accounts

This part applies only with `dispatcher = "orca"` and `strategy = "weekly_urgency"`.
Before each Codex or Antigravity worker:

1. Run `python3 .coordination/pick_account.py --agent <codex|antigravity> --size
   <small|medium|large>`. Add `--current <id>` for follow-up work and `--exclude <id>`
   for accounts that already have a running worker.
2. Run the `select` command it prints, start the worker, then run its `restore` command.
   The selection is global on this machine, so start workers on different accounts one
   at a time. For Codex, `restore` always goes back to `system`, the machine's own
   sign-in, which is itself used only when no managed account fits.
3. Exit code 3 means no account fits. Use the step's next model, or wait for the reset
   time it prints.

Choose the account when a task starts. Never switch in the middle of a task, unless
the account hits its limit. Then start a new worker on another account from the last
commit and the handoff file.

## 3. When something goes wrong

| Event | Do |
|---|---|
| Tests fail | Return the failing command and its output to the same worker |
| Same problem after `max_fix_rounds` | Start the step's next model with the handoff and a list of what was tried |
| `max_models_per_step` reached | Stop. Give the developer the evidence, your diagnosis and the options |
| A round changes nothing, or repeats an earlier failure | Count it as failed and move on. Do not send the same instructions again |
| Worker reports done without evidence | Not done. Run the acceptance command yourself |
| Two workers contradict each other | Settle it with a test. If no test can, ask the developer |
| Worker needs a wider scope | Decide it as a planning change and update the tracker first |

## 4. Integrate

- Read the handoff and the diff. Check both trees for pending edits, likely conflicts
  and migration order.
- Create a unique checkpoint tag before each merge. Merge accepted branches one at a
  time and keep their commits. Squash only in pull requests.
- Resolve conflicts by understanding both sides and testing the result. Never pick
  ours or theirs blindly. If it fails, keep the checkpoint and all work.
- Run the full test suite after merging. Then update the tracker and changelogs.
- The tracker has four independent columns: development, acceptance, mainline and
  release. Merged does not mean accepted, and passing locally does not mean released.

## 5. Clean up

Only for tasks from this batch, after acceptance:

1. Confirm that the session has ended, everything is committed, and no useful
   untracked files or evidence remain.
2. `git merge-base --is-ancestor <tip> <integration_branch>`, then
   `git worktree remove <path>`.
3. Run the ancestor check again, then `git branch -d <branch>`.

Stop if anything is unclear. Never use `--force` or `-D`.

## 6. Release

Sync, deployment and production database changes each need the developer's explicit
authorization. Before a release, check the exact SHA, test evidence, migration order,
configuration changes, backup and rollback plan. Afterwards record the tag, commit,
service version, database version and time.

## Reporting

At each dispatch and each finished worker, tell the developer what changed, what is
next, and one line of quota use: 5h and weekly percent, before → after, for each
account used (`pick_account.py --agent <agent> --list`; for Claude, read
`rateLimits.claude` in `orca account list --json`).

Keep the state in the tracker and the handoffs, not in the chat. A new coordinator
session must be able to continue from those files alone.
