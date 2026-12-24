"""Dispatch through disposable command-line doubles and quota readings."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_kit import DAY, HOUR, KIT, account, kit

FAKE = r'''
import copy, json, os, sys, time
from pathlib import Path

root = Path(os.environ['FIXTURE'])
name, *args = sys.argv
name = Path(name).name
state = root / 'state.json'
data = json.loads(state.read_text())
now = int((root / 'clock').read_text())
with (root / 'commands').open('a') as out:
    print(json.dumps([name, args, data['selected'], os.getenv('CODEX_HOME'), now]), file=out)

def reply(result):
    print(json.dumps({'ok': True, 'result': result}))

def save():
    state.write_text(json.dumps(data))

if name != 'orca':
    if name == 'codex':
        assert not list(Path.cwd().iterdir()) and sys.stdin.read() == ''
        home = Path(os.environ['CODEX_HOME'])
        selected = home.parent.name if home.parent.parent.name == 'codex-accounts' else 'system'
        if data['selected']['codex'] == 'fallback-target':
            selected = 'fallback-target'
    else:
        selected = data['selected']['antigravity']
    attempts = data.setdefault('attempts', {})
    attempts[selected] = attempts.get(selected, 0) + 1
    save()
    sys.exit(int(selected == data.get('bad_warmup')))

if args[:2] == ['account', 'list']:
    result = {'rateLimits': {}}
    data['reads'] = data.get('reads', 0) + 1
    for agent, entries in data['pool'].items():
        selected = data['selected'][agent]
        result[agent] = {'activeAccountId': selected, 'selectedAccountId': selected,
                         'accounts': [{'id': key} for key in entries],
                         'systemDefault': {'hasAuth': 'system' in entries}}
        rows = []
        for key, original in entries.items():
            if key == data.get('gap') and data['reads'] % 2 == 1:
                continue
            limits = copy.deepcopy(original)
            if not limits.pop('used_at_override', False):
                limits['updatedAt'] = now
            for window in ('session', 'weekly'):
                row = limits.get(window)
                if row and row['resetsAt'] == 'floating':
                    count = data.get('attempts', {}).get(key, 0)
                    if count >= data.get('wake_after', {}).get(key, 1) and key != data.get('bad_warmup'):
                        original[window]['resetsAt'] = now + (row['windowMinutes'] - 4) * 60_000
                        row['resetsAt'] = original[window]['resetsAt']
                    else:
                        row['resetsAt'] = now + row['windowMinutes'] * 60_000
            if data.get('attempts', {}).get(key) and key in data.get('missing_short_after_warmup', []):
                limits['session'] = None
            if key == selected:
                result['rateLimits'][agent] = limits
            else:
                rows.append({'accountId': key, 'rateLimits': limits})
        field = 'antigravityAccounts' if agent == 'antigravity' else f'inactive{agent.capitalize()}Accounts'
        result['rateLimits'][field] = rows
    save()
    reply(result)
elif args[:2] == ['account', 'select']:
    target = args[args.index('--account') + 1]
    if target == data.get('fail_select'):
        sys.exit('synthetic account selection failed')
    data['selected'][args[args.index('--agent') + 1]] = target
    save()
    reply({})
elif args[:2] in (['orchestration', 'worker-start'], ['orchestration', 'send']):
    if data.get('slow'):
        time.sleep(0.12)
        assert json.loads(state.read_text())['selected'] == data['selected']
    if data.get('fail'):
        sys.exit('synthetic dispatch failed')
    if failure := data.get('failed_receipts', {}).get(args[1]):
        print(json.dumps({'ok': False, 'result': failure}))
        sys.exit(data.get('failed_receipt_exit', 1))
    data['dispatches'] = data.get('dispatches', 0) + 1
    save()
    if data.get('bad_receipt') == args[1]:
        print('{partial receipt')
        sys.exit(0)
    reply({'dispatchId': f"ctx_{data['dispatches']}", 'workspace': 'fixture-workspace'})
elif args[:2] == ['worktree', 'show']:
    reply({'path': str(root)})
else:
    sys.exit(f'unexpected command: {args}')
'''


class Dispatch(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.local = self.root / '.coordination'
        self.local.mkdir()
        self.config = self.local / 'config.toml'
        self.config.write_text((KIT / 'presets/en/author.toml').read_text())
        self.spec = self.root / 'spec $().md'
        self.spec.write_text('Example $() `body`')
        self.clock = self.root / 'clock'
        self.now = int(time.time() * 1000)
        self.clock.write_text(str(self.now))
        self.state = self.root / 'state.json'
        self.orca_data = self.root / 'orca-data'
        self.system = self.root / 'default-codex'
        self.env = {**os.environ, 'PATH': f'{self.root}{os.pathsep}{os.environ["PATH"]}',
                    'ORCA_CLI_COMMAND': 'orca', 'ORCA_USER_DATA_PATH': str(self.orca_data),
                    'COORDINATION_KIT_HOME': str(self.root / 'learning'), 'FIXTURE': str(self.root),
                    'CODEX_HOME': str(self.system), 'HOME': str(self.root),
                    'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(KIT / 'scripts')}
        for name in ('orca', 'codex', 'agy'):
            exe = self.root / name
            exe.write_text(f'#!{sys.executable}\n' + FAKE)
            exe.chmod(0o755)
        self.write_state({'selected': {'codex': 'previous-account', 'antigravity': 'gemini-account',
                                       'claude': 'system'},
                          'pool': {'codex': {'target-account': self.quota(85, 2, 80),
                                             'previous-account': self.quota(25, 5, 10)},
                                   'antigravity': {'gemini-account': self.quota(90, 3, 85)},
                                   'claude': {'system': self.quota(90, 3, 85)}}})

    def quota(self, week, days, short):
        limits = account('fixture', week, days, short)['rateLimits']
        limits['updatedAt'] = self.now
        limits['session']['resetsAt'] = self.now + 3 * HOUR
        limits['weekly']['resetsAt'] = self.now + days * DAY
        return limits

    def read_state(self):
        return json.loads(self.state.read_text())

    def write_state(self, state):
        self.state.write_text(json.dumps(state))

    def configure(self, before, after):
        self.config.write_text(self.config.read_text().replace(before, after))

    def advance(self, milliseconds):
        self.clock.write_text(str(int(self.clock.read_text()) + milliseconds))

    def args(self, *args):
        preamble = ('import os, pathlib, sys, dispatch; '
                    'clock = pathlib.Path(os.environ["FIXTURE"]) / "clock"; '
                    'dispatch.now_ms = lambda: int(clock.read_text()); '
                    'dispatch.sleep = lambda seconds: clock.write_text(str(dispatch.now_ms() + int(seconds * 1000))); '
                    'sys.exit(dispatch.main())')
        return [sys.executable, '-c', preamble, *args]

    def cli(self, *args, code=0):
        result = subprocess.run(self.args(*args), cwd=self.root, env=self.env,
                                text=True, capture_output=True, timeout=12)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def commands(self):
        log = self.root / 'commands'
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def start_args(self, *args, task='R04', step='implement', size='small', default_tree=True):
        tree = ('--worktree', 'name:fixture') if default_tree and not {'--name', '--worktree'}.intersection(args) else ()
        return ('start', '--task', task, '--step', step, '--size', size, '--spec', str(self.spec), *tree, *args)

    def finish(self, dispatch='ctx_1', outcome='passed', *args):
        return self.cli('finish', '--dispatch', dispatch, '--outcome', outcome, *args)

    def metrics(self):
        return [json.loads(line) for line in (self.local / 'metrics.jsonl').read_text().splitlines()]

    def record_round(self, failed, *args, task='R04', step='implement', code=0):
        path = self.root / 'failed.txt'
        path.write_text('\n'.join(failed))
        return self.cli('round', '--task', task, '--step', step, '--failed', str(path), *args, code=code)

    def codex_log(self, reset, cwd=None, name='test'):
        self.codex_usage([(int(self.clock.read_text()) + 1000, 0, 0, 0)], reset, cwd, name)

    def codex_usage(self, readings, weekly_reset, cwd=None, name='test'):
        logs = self.system / 'sessions'
        logs.mkdir(parents=True, exist_ok=True)
        events = [{'type': 'session_meta', 'payload': {'cwd': str(cwd or self.root)}}]
        for at, short_used, week_used, cached in readings:
            stamp = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(at / 1000))
            short_reset, short_used = short_used if isinstance(short_used, tuple) else (self.now + HOUR, short_used)
            events.append({'timestamp': stamp, 'type': 'event_msg', 'payload': {'type': 'token_count',
                           'info': {'last_token_usage': {'input_tokens': 100, 'cached_input_tokens': cached}},
                           'rate_limits': {'primary': {'window_minutes': 300, 'used_percent': short_used,
                                                       'resets_at': short_reset // 1000},
                                           'secondary': {'window_minutes': 10080, 'used_percent': week_used,
                                                         'resets_at': weekly_reset // 1000}}}})
        log = logs / f'rollout-{name}.jsonl'
        log.write_text('\n'.join(map(json.dumps, events)))
        os.utime(log, (at / 1000, at / 1000))

    def test_start_requires_explicit_placement_and_reports_selector_with_base(self):
        self.assertIn('--name', self.cli(*self.start_args(default_tree=False), code=2))
        self.assertFalse(self.commands())
        self.configure('integration_branch = "main"', 'integration_branch = "integration"')
        for name, flags in [('fresh', ()), ('custom', ('--base', 'release'))]:
            output = self.cli(*self.start_args('--name', name, *flags))
            self.assertIn('\nid:fixture-workspace\n', output)
            self.finish(f'ctx_{1 if name == "fresh" else 2}')
        self.cli(*self.start_args('--worktree', 'id:fixture-workspace'))
        launches = [row[1] for row in self.commands() if row[1][:2] == ['orchestration', 'worker-start']]
        self.assertEqual([args[args.index('--base-branch') + 1] for args in launches[:2]], ['integration', 'release'])
        self.assertNotIn('--base-branch', launches[2])

    def test_failed_restore_explains_manual_recovery(self):
        self.write_state({**self.read_state(), 'fail_select': 'previous-account'})
        output = self.cli(*self.start_args(), code=2)
        self.assertIn('ctx_1', output)
        self.assertIn('orca account select --agent codex --account previous-account', output)

    def test_uncertain_start_and_send_receipts_prompt_inspection(self):
        self.write_state({**self.read_state(), 'bad_receipt': 'worker-start'})
        recovery = 'orca orchestration worker-list --environment local'
        self.assertIn(recovery, self.cli(*self.start_args(), code=2))
        self.assertEqual(self.read_state()['selected']['codex'], 'previous-account')
        self.write_state({**self.read_state(), 'bad_receipt': 'send'})
        self.cli(*self.start_args())
        self.finish('ctx_2', 'returned')
        self.assertIn(recovery, self.cli('return', '--dispatch', 'ctx_2', '--body', str(self.spec), code=2))
        self.assertEqual(self.read_state()['selected']['codex'], 'previous-account')

    def test_worker_command_timeout_is_180_and_prompts_inspection(self):
        import contextlib
        import io
        from unittest.mock import patch

        import dispatch
        from test_check_config import author

        with patch.dict(os.environ, self.env):
            runner = dispatch.Dispatch(self.config, author())
        for command in ('worker-start', 'send'):
            with self.subTest(command=command), patch('dispatch.run', side_effect=subprocess.TimeoutExpired(command, 180)) as run:
                output = io.StringIO()
                with contextlib.redirect_stdout(output), self.assertRaises(ValueError):
                    runner.launch('orchestration', command)
                self.assertEqual(run.call_args.kwargs['timeout'], 180)
                self.assertIn('orca orchestration worker-list --environment local', output.getvalue())

    def test_failed_start_restores_previous_selection(self):
        self.write_state({**self.read_state(), 'fail': True})
        self.assertIn('synthetic dispatch failed', self.cli(*self.start_args('--name', 'new lane'), code=2))
        switched = [row for row in self.commands() if row[1][:2] != ['account', 'list']]
        self.assertEqual([row[1][1] for row in switched], ['select', 'worker-start', 'select'])
        self.assertIn('target-account', switched[0][1])
        self.assertIn('previous-account', switched[2][1])
        start = switched[1][1]
        self.assertIn('--environment', start)
        self.assertIn('local', start)
        self.assertEqual(start[start.index('--timeout-ms') + 1], '180000')
        self.assertIn('new-child', start)
        self.assertIn(str(self.spec), start)

    def test_explicit_start_failure_reports_error_and_worktree_without_recording_worker(self):
        problem = 'The dispatch preamble was not delivered (providerRejected).'
        next_step = 'This start left a worker session open. Close it with: orca orchestration worker-release --dispatch ctx_x'
        failure = {'dispatchId': 'ctx_x', 'state': 'failed', 'failedStage': 'dispatch_input',
                   'lastError': problem, 'next': next_step, 'workspace': 'repo-id::/path/to/worktree'}
        self.write_state({**self.read_state(), 'failed_receipts': {'worker-start': failure}})
        output = self.cli(*self.start_args('--name', 'new lane'), code=2)
        self.assertIn('Dispatch start failed.', output)
        self.assertIn(problem, output)
        self.assertIn(f'\n{next_step}\n', output)
        self.assertIn('Retry start with --worktree id:repo-id::/path/to/worktree instead of --name.', output)
        self.assertNotIn('worker-list', output)
        self.assertFalse((self.local / 'workers.json').exists())
        self.assertEqual(self.read_state()['selected']['codex'], 'previous-account')

    def test_unknown_model_excludes_only_that_account_and_model_for_seven_days(self):
        data = self.read_state()
        data['pool']['antigravity']['gemini-spare'] = self.quota(75, 5, 80)
        data['failed_receipts'] = {'worker-start': {'state': 'failed', 'lastError': 'uNkNoWn MoDeL ID: gemini-4-neon.'}}
        self.write_state(data)
        path = self.local / 'workers.json'
        path.write_text(json.dumps({'workers': {}, 'rounds': [], 'enabled': {}}))
        args = ('--risk', '--current', 'gemini-account')
        self.assertIn('Dispatch start failed.', self.cli(*self.start_args(*args, step='risk_test'), code=2))
        workers = json.loads(path.read_text())
        self.assertEqual(workers['workers'], {})
        self.assertEqual(workers['unsupported_models'], {'antigravity': {'gemini-4-neon': {'gemini-account': self.now}}})

        data = self.read_state()
        del data['failed_receipts']
        self.write_state(data)
        self.configure('gemini-4-neon', 'gemini-other')
        self.cli(*self.start_args(*args, step='risk_test'))
        self.finish('ctx_1')
        self.configure('gemini-other', 'gemini-4-neon')
        self.advance(7 * DAY - 1)
        self.cli(*self.start_args(*args, step='risk_test'))
        self.finish('ctx_2')
        self.advance(1)
        self.cli(*self.start_args(*args, step='risk_test'))
        starts = [row[2]['antigravity'] for row in self.commands() if row[1][:2] == ['orchestration', 'worker-start']]
        self.assertEqual(starts, ['gemini-account', 'gemini-account', 'gemini-spare', 'gemini-account'])

    def test_invalid_config_stops_before_orca(self):
        self.configure('max_parallel_workers = 3', 'max_parallel_workers = 0')
        self.assertIn('max_parallel_workers', self.cli(*self.start_args(), code=2))
        self.assertEqual(self.commands(), [])

    def test_start_retries_missing_excludes_busy_and_limits_parallelism(self):
        data = self.read_state()
        data['pool']['codex']['spare-account'] = self.quota(75, 5, 50)
        data['gap'] = 'target-account'
        self.write_state(data)
        self.configure('max_parallel_workers = 3', 'max_parallel_workers = 2')
        self.assertIn('ctx_1', self.cli(*self.start_args('--worktree', 'name:one')))
        self.assertIn('ctx_2', self.cli(*self.start_args('--worktree', 'name:two', task='R05')))
        output = self.cli(*self.start_args(task='R06'), code=3)
        self.assertRegex(output, r'ctx_1.*ctx_2')
        self.assertIn('finish', output)
        starts = [row for row in self.commands() if row[1][:2] == ['orchestration', 'worker-start']]
        self.assertEqual([row[2]['codex'] for row in starts], ['target-account', 'spare-account'])
        self.assertEqual(self.read_state()['selected']['codex'], 'previous-account')

    def test_occupied_account_reports_outstanding_dispatch(self):
        self.cli(*self.start_args('--risk'))
        output = self.cli(*self.start_args('--risk', task='R05'), code=3)
        self.assertIn('finish', output)
        self.assertIn('ctx_1', output)

    def test_current_start_checks_selected_quota_and_allows_parallel_workers(self):
        self.configure('strategy = "weekly_urgency"', 'strategy = "current"')
        self.configure('max_parallel_workers = 3', 'max_parallel_workers = 2')
        args = ('--risk', '--current', 'target-account')
        output = self.cli(*self.start_args(*args), code=3)
        self.assertIn('No codex account fits a small task', output)
        self.assertIn('Next 5h reset in', output)

        data = self.read_state()
        reading = data['pool']['codex']['previous-account']
        del reading['weekly']
        self.write_state(data)
        self.assertIn('No codex account fits', self.cli(*self.start_args(*args), code=3))

        reading['session']['usedPercent'] = 50
        self.write_state(data)
        self.cli(*self.start_args(*args))
        self.cli(*self.start_args(*args, task='R05'))
        self.assertIn('Parallel worker limit reached', self.cli(*self.start_args(*args, task='R06'), code=3))
        operations = [row for row in self.commands() if row[1][:2] != ['account', 'list']]
        self.assertEqual([(row[1][1], row[2]['codex']) for row in operations],
                         [('worker-start', 'previous-account')] * 2)

    def test_current_start_skips_unsupported_model_on_selected_account(self):
        self.configure('strategy = "weekly_urgency"', 'strategy = "current"')
        data = self.read_state()
        data['pool']['antigravity']['gemini-spare'] = self.quota(75, 5, 80)
        data['failed_receipts'] = {'worker-start': {'state': 'failed', 'lastError': 'Unknown model'}}
        self.write_state(data)
        args = self.start_args('--risk', step='risk_test')
        self.cli(*args, code=2)
        data = self.read_state()
        del data['failed_receipts']
        self.write_state(data)
        self.assertIn('does not support the selected model', self.cli(*args, code=3))
        operations = [row[1][1] for row in self.commands() if row[1][:2] != ['account', 'list']]
        self.assertEqual(operations, ['worker-start'])

    def test_current_start_and_return_with_only_system_and_no_quota_readings(self):
        self.configure('strategy = "weekly_urgency"', 'strategy = "current"')
        data = self.read_state()
        data['selected'] = {'codex': 'system'}
        data['pool'] = {'codex': {'system': {}}}
        self.write_state(data)
        self.assertIn('ctx_1', self.cli(*self.start_args()))
        self.assertIn('5h used -, weekly used -', self.finish(outcome='returned'))
        self.assertIn('ctx_2', self.cli('return', '--dispatch', 'ctx_1', '--body', str(self.spec)))
        operations = [row for row in self.commands() if row[1][0] == 'orchestration' or row[1][:2] == ['account', 'select']]
        self.assertEqual([(row[1][1], row[2]['codex']) for row in operations],
                         [('worker-start', 'system'), ('send', 'system')])
        workers = json.loads((self.local / 'workers.json').read_text())['workers']
        self.assertEqual([row['account'] for row in workers.values()], ['system', 'system'])

    def test_concurrent_dispatches_share_the_selection_lock(self):
        data = self.read_state()
        data['pool']['codex']['spare-account'] = self.quota(75, 5, 50)
        self.write_state({**data, 'slow': True})
        runs = [subprocess.Popen(self.args(*self.start_args(task=task)), cwd=self.root,
                                 env=self.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                for task in ('R04', 'R05')]
        results = [(run, run.communicate(timeout=12)) for run in runs]
        for run, (stdout, stderr) in results:
            self.assertEqual(run.returncode, 0, stdout + stderr)
        operations = [row[1][1] for row in self.commands() if row[1][:2] != ['account', 'list']]
        self.assertEqual(operations, ['select', 'worker-start', 'select'] * 2)

    def test_model_choice_risk_fallback_and_claude_default(self):
        data = self.read_state()
        data['pool']['codex']['target-account'] = self.quota(25, 6, 80)
        self.write_state(data)
        self.cli(*self.start_args())
        self.cli(*self.start_args('--risk', task='R05'))
        self.finish('ctx_1', 'model_switch')
        self.cli(*self.start_args('--next-model', task='R05'))
        self.configure('agent = "codex", model = "gpt-6.2-sol"', 'agent = "claude", model = "claude-test"')
        self.finish('ctx_2')
        self.cli(*self.start_args('--risk', task='R06'))
        starts = [row[1] for row in self.commands() if row[1][:2] == ['orchestration', 'worker-start']]
        self.assertEqual([args[args.index('--agent') + 1] for args in starts],
                         ['antigravity', 'codex', 'antigravity', 'claude'])
        self.assertFalse(any(row[1][2:4] == ['--agent', 'claude'] for row in self.commands()
                             if row[1][:2] == ['account', 'select']))
        self.advance(HOUR + 1)
        self.assertIn('idle', self.cli('return', '--dispatch', 'ctx_4', '--body', str(self.spec), code=4))

    def test_current_small_task_model_uses_only_selected_accounts(self):
        self.configure('strategy = "weekly_urgency"', 'strategy = "current"')
        data = self.read_state()
        data['pool']['codex']['previous-account'] = self.quota(25, 5, 80)
        pool = data['pool']['antigravity']
        pool['gemini-account'] = self.quota(30, 4, 85)
        pool['gemini-spare'] = self.quota(90, 2, 85)
        self.write_state(data)
        self.cli(*self.start_args())

        data = self.read_state()
        data['pool']['antigravity']['gemini-account'] = self.quota(90, 4, 85)
        self.write_state(data)
        self.cli(*self.start_args(task='R05'))
        operations = [row for row in self.commands() if row[1][:2] != ['account', 'list']]
        self.assertEqual([row[1][:2] for row in operations], [['orchestration', 'worker-start']] * 2)
        self.assertEqual([args[args.index('--agent') + 1] for _, args, *_ in operations], ['codex', 'antigravity'])

    def test_unused_account_is_enabled_on_cadence(self):
        data = self.read_state()
        pool = data['pool']['codex']
        steady = pool['target-account'] = self.quota(80, 6.95, 80)
        steady['weekly']['resetsAt'] = int(steady['weekly']['resetsAt'])
        pool['unused-account'] = self.quota(100, 7, 100)
        pool['unused-account']['weekly']['resetsAt'] = 'floating'
        pool['unused-account']['rateLimitResetCredits'] = {'availableCount': 1}
        self.write_state(data)
        self.cli(*self.start_args('--risk'))
        self.finish()
        self.advance(3 * DAY)
        self.cli(*self.start_args('--risk', task='R05'))
        starts = [row[2]['codex'] for row in self.commands()
                  if row[1][:2] == ['orchestration', 'worker-start']]
        self.assertEqual(starts, ['target-account', 'unused-account'])

    def test_boot_dry_run_sends_nothing(self):
        data = self.read_state()
        pool = data['pool']['codex']
        pool['target-account']['session']['usedPercent'] = 0
        pool['target-account']['session']['resetsAt'] = 'floating'
        self.write_state(data)
        self.assertIn('target-a', self.cli('boot', '--dry-run'))
        self.assertTrue(all(row[:2] == ['orca', ['account', 'list', '--json']] for row in self.commands()))

    def test_current_boot_warms_only_selected_accounts(self):
        self.configure('strategy = "weekly_urgency"', 'strategy = "current"')
        data = self.read_state()
        data['pool']['antigravity']['gemini-spare'] = self.quota(90, 3, 100)
        for agent in ('codex', 'antigravity'):
            for account in data['pool'][agent].values():
                account['session'].update(usedPercent=0, resetsAt='floating')
        self.write_state(data)
        for name in data['pool']['codex']:
            (self.orca_data / 'codex-accounts' / name / 'home').mkdir(parents=True)
        self.assertIn('Warmup confirmed for 2/2 accounts', self.cli('boot'))
        self.assertEqual(self.read_state()['attempts'], {'previous-account': 1, 'gemini-account': 1})
        self.assertFalse(any(row[1][:2] == ['account', 'select'] for row in self.commands()))

    def test_boot_paths_spacing_confirmation_retry_and_isolated_failure(self):
        data = self.read_state()
        pool = data['pool']['codex']
        pool.update({name: self.quota(90, 4, 100) for name in ('system', 'fallback-target', 'broken-account')})
        data['selected']['antigravity'] = 'gemini-previous'
        data['pool']['antigravity']['gemini-previous'] = self.quota(25, 5, 10)
        pool['target-account']['session']['usedPercent'] = 0
        for entry in [*pool.values(), *data['pool']['antigravity'].values()]:
            if entry['session']['usedPercent'] in (0, 15):
                entry['session'].update(usedPercent=0, resetsAt='floating')
        pool['week-only'] = self.quota(90, 3, 90)
        del pool['week-only']['session']
        pool['unused-account'] = self.quota(100, 7, 100)
        pool['unused-account']['weekly']['resetsAt'] = 'floating'
        pool['unused-account']['session']['resetsAt'] = 'floating'
        data.update(wake_after={'target-account': 2}, bad_warmup='broken-account')
        self.write_state(data)
        for name in ('target-account', 'broken-account'):
            (self.orca_data / 'codex-accounts' / name / 'home').mkdir(parents=True)
        self.assertIn('failed', self.cli('boot', code=2))
        self.assertEqual(self.read_state()['selected'], data['selected'])
        self.assertEqual(self.read_state()['attempts'],
                         {'target-account': 2, 'fallback-target': 1, 'broken-account': 2,
                          'gemini-account': 1, 'system': 1})
        calls = [row for row in self.commands() if row[0] != 'orca']
        self.assertEqual([row[-1] for row in calls[:5]], [self.now] * 5)
        self.assertGreaterEqual(calls[5][-1] - calls[4][-1], 120_000)
        self.assertIn('--skip-git-repo-check', calls[0][1])
        agy = next(row for row in calls if row[0] == 'agy')
        self.assertEqual(agy[2]['antigravity'], 'gemini-account')
        self.assertEqual(agy[1], ['--print', 'Reply with only: ok', '--model', 'gemini-helium', '--effort', 'low'])

    def test_boot_missing_short_still_records_weekly_start_and_is_unconfirmed_in_chinese(self):
        data = self.read_state()
        account = data['pool']['antigravity']['gemini-account'] = self.quota(100, 7, 100)
        for window in ('session', 'weekly'):
            account[window]['resetsAt'] = 'floating'
        data['missing_short_after_warmup'] = ['gemini-account']
        self.write_state(data)
        self.configure('wake_unused_at = 0.80', 'wake_unused_at = 0.0')
        self.configure('language = "en"', 'language = "zh"')
        output = self.cli('boot')
        self.assertIn('antigravity gemini-a 已发送开机消息，但读不到 5h 额度，无法确认\n', output)
        self.assertIn('已确认 0/1 个账号开机成功，1 个无法确认', output)
        self.assertNotIn('开机失败', output)
        self.assertEqual(self.read_state()['attempts'], {'gemini-account': 1})
        workers = json.loads((self.local / 'workers.json').read_text())
        self.assertEqual(workers['enabled'], {'antigravity': self.now + 120_000})

    def test_boot_counts_unconfirmed_separately_and_retries_failed_command_even_with_missing_short(self):
        data = self.read_state()
        pool = data['pool']['antigravity']
        pool.update({name: self.quota(90, 3, 100) for name in ('broken-account', 'ready-account')})
        for account in pool.values():
            account['session'].update(usedPercent=0, resetsAt='floating')
        data.update(bad_warmup='broken-account', missing_short_after_warmup=['broken-account', 'gemini-account'])
        self.write_state(data)
        output = self.cli('boot', code=2)
        self.assertIn('Warmup message sent for antigravity gemini-a, but 5h quota is unavailable', output)
        self.assertIn('Warmup failed for antigravity broken-a', output)
        self.assertIn('Warmup confirmed for 1/3 accounts, 1 unconfirmed', output)
        self.assertEqual(self.read_state()['attempts'], {'gemini-account': 1, 'broken-account': 2, 'ready-account': 1})

    def test_boot_missing_short_without_updated_reading_retries_and_fails(self):
        data = self.read_state()
        account = data['pool']['antigravity']['gemini-account']
        account['session'].update(usedPercent=0, resetsAt='floating')
        account['used_at_override'] = True
        data['missing_short_after_warmup'] = ['gemini-account']
        self.write_state(data)
        output = self.cli('boot', code=2)
        self.assertIn('Warmup failed for antigravity gemini-a', output)
        self.assertIn('Warmup confirmed for 0/1 accounts', output)
        self.assertNotIn('unconfirmed', output)
        self.assertEqual(self.read_state()['attempts'], {'gemini-account': 2})

    def test_boot_respects_system_account_policy(self):
        data = self.read_state()
        data['pool']['codex']['system'] = self.quota(90, 3, 100)
        data['pool']['codex']['system']['session']['resetsAt'] = 'floating'
        self.write_state(data)
        self.configure('use_system_account = "last"', 'use_system_account = "never"')
        self.cli('boot')
        self.assertFalse(any(row[0] == 'codex' for row in self.commands()))

    def test_boot_rolling_share_wakes_unused_accounts(self):
        data = self.read_state()
        data['pool']['codex'] = {'unused-account': self.quota(100, 7, 100),
                                 'spent-account': self.quota(0, 4, 0)}
        data['selected']['codex'] = 'spent-account'
        for window in data['pool']['codex']['unused-account'].values():
            if isinstance(window, dict):
                window['resetsAt'] = 'floating'
        self.write_state(data)
        self.configure('wake_unused_at = 0.80', 'wake_unused_at = 0.50')
        (self.orca_data / 'codex-accounts' / 'unused-account' / 'home').mkdir(parents=True)
        self.cli('boot')
        self.assertEqual(self.read_state()['attempts'], {'unused-account': 1})

    def test_boot_spaces_unused_weekly_accounts(self):
        data = self.read_state()
        pool = data['pool']['codex']
        for name in ('new-account-one', 'new-account-two'):
            (self.orca_data / 'codex-accounts' / name / 'home').mkdir(parents=True)
            pool[name] = self.quota(100, 7, 100)
            for window in ('session', 'weekly'):
                pool[name][window]['resetsAt'] = 'floating'
        self.write_state(data)
        self.configure('wake_unused_at = 0.80', 'wake_unused_at = 0.0')
        self.cli('boot')
        self.assertEqual([row[-1] for row in self.commands() if row[0] == 'codex'], [self.now, self.now + 15_000])

    def test_return_keeps_chain_and_warns_about_reading(self):
        self.assertIn('record', self.cli('return', '--dispatch', 'ctx_missing', '--body', str(self.spec), code=4))
        self.cli(*self.start_args())
        self.advance(60_000)
        self.finish('ctx_1', 'returned')
        data = self.read_state()
        data.update(gap='target-account', reads=0)
        self.write_state(data)
        cmd = ('return', '--dispatch', 'ctx_1', '--body', str(self.spec))
        text = self.cli(*cmd)
        self.assertIn('ctx_2', text)
        self.assertIn('could not verify', text.lower())
        self.assertEqual(int(self.clock.read_text()), self.now + 100_000)
        self.assertEqual(self.read_state()['selected']['codex'], 'previous-account')
        self.advance(60_000)
        self.finish('ctx_2', 'returned')
        self.codex_log(data['pool']['codex']['previous-account']['weekly']['resetsAt'])
        self.assertIn('wrong account', self.cli(*cmd))
        sends = [row[1] for row in self.commands() if row[1][:2] == ['orchestration', 'send']]
        self.assertEqual([args[args.index('--to') + 1] for args in sends], ['dispatch:ctx_1', 'dispatch:ctx_2'])
        self.assertIn('wrong account', self.cli(*cmd, code=4))

    def test_explicit_return_failure_reports_error_and_leaves_chain_unchanged(self):
        self.cli(*self.start_args())
        path = self.local / 'workers.json'
        before = path.read_text()
        failure = {'state': 'failed', 'dispatchId': 'ctx_x', 'lastError': 'Provider rejected the continuation.',
                   'next': 'Inspect the original worker.'}
        for exit_code in (0, 1):
            with self.subTest(exit_code=exit_code):
                self.write_state({**self.read_state(), 'failed_receipts': {'send': failure}, 'failed_receipt_exit': exit_code})
                output = self.cli('return', '--dispatch', 'ctx_1', '--body', str(self.spec), code=2)
                self.assertIn('Dispatch send failed.', output)
                self.assertIn(failure['lastError'], output)
                self.assertIn(f"\n{failure['next']}\n", output)
                self.assertNotIn('worker-list', output)
                self.assertEqual(path.read_text(), before)
                self.assertFalse((self.local / 'metrics.jsonl').exists())
                self.assertEqual(self.read_state()['selected']['codex'], 'previous-account')

    def test_return_verifies_matching_worktree_and_rejects_idle_codex(self):
        self.cli(*self.start_args())
        self.advance(60_000)
        self.finish('ctx_1', 'returned')
        pool = self.read_state()['pool']['codex']
        self.codex_log(pool['target-account']['weekly']['resetsAt'] + 4000)
        self.codex_log(pool['previous-account']['weekly']['resetsAt'], self.root / 'other', 'unrelated')
        args = ('return', '--dispatch', 'ctx_1', '--body', str(self.spec))
        self.assertIn('account verified', self.cli(*args))
        self.assertEqual(int(self.clock.read_text()), self.now + 65_000)
        self.advance(4 * HOUR + 1)
        self.assertIn('idle', self.cli(*args, code=4))

    def test_return_rejects_insufficient_original_account(self):
        self.cli(*self.start_args())
        data = self.read_state()
        data['pool']['codex']['target-account']['session']['usedPercent'] = 99
        self.write_state(data)
        self.assertIn('quota', self.cli('return', '--dispatch', 'ctx_1', '--body', str(self.spec), code=4))
        self.assertFalse(any(row[1][:2] == ['orchestration', 'send'] for row in self.commands()))

    def test_current_return_restores_selection_even_when_original_account_is_busy(self):
        self.configure('strategy = "weekly_urgency"', 'strategy = "current"')
        data = self.read_state()
        data['pool']['codex']['previous-account'] = self.quota(35, 5, 80)
        self.write_state(data)
        self.cli(*self.start_args('--risk'))
        self.finish(outcome='returned')
        self.cli(*self.start_args('--risk', task='R05'))

        data = self.read_state()
        data['selected']['codex'] = 'target-account'
        original = data['pool']['codex']['previous-account']
        original['session']['usedPercent'] = 99
        self.write_state(data)
        args = ('return', '--dispatch', 'ctx_1', '--body', str(self.spec))
        self.assertIn('Original account has insufficient', self.cli(*args, code=4))

        original['session']['usedPercent'] = 20
        self.write_state(data)
        self.codex_log(original['weekly']['resetsAt'])
        self.assertIn('ctx_3', self.cli(*args))
        operations = [row for row in self.commands() if row[1][1] in ('select', 'send')]
        self.assertEqual([(row[1][1], row[2]['codex']) for row in operations],
                         [('select', 'target-account'), ('send', 'previous-account'), ('select', 'previous-account')])
        self.assertEqual(self.read_state()['selected']['codex'], 'target-account')

    def test_round_classification_and_root_limit(self):
        self.assertIn('progress', self.record_round(['a', 'b', 'd']))
        not_run = self.root / 'not-run.txt'
        not_run.write_text('c\n')
        self.assertIn('progress', self.record_round(['b', 'c'], '--not-run', str(not_run)))
        self.assertIn('next model', self.record_round(['b'], step='implement'))
        self.assertIn('no_progress', self.record_round(['b', 'c'], code=5))
        self.assertIn('progress', self.record_round(['a'], task='R04-2', step='risk_test'))
        self.assertIn('regression', self.record_round(['x'], task='R04-2', step='risk_test', code=5))
        self.assertIn('progress', self.record_round(['s1', 's2', 's3'], task='R04-2', step='script_test'))
        self.assertIn('progress', self.record_round(['s2', 's3'], task='R04-2', step='script_test'))
        self.assertIn('next model', self.record_round(['s3'], task='R04-2', step='script_test'))
        self.assertIn('6 rounds', self.cli(*self.start_args(task='R04-2'), code=6))
        self.cli(*self.start_args('--over-limit', task='R04-2'))
        self.cli('return', '--dispatch', 'ctx_1', '--body', str(self.spec), code=6)
        self.assertIn('all passed', self.record_round([], task='R04-2').lower())

    def test_fix_round_counting_across_two_models(self):
        self.cli(*self.start_args('--risk'))
        for failures in (['a', 'b', 'c', 'd', 'e'], ['b', 'c', 'd', 'e']):
            output = self.record_round(failures)
            self.assertIn('progress', output)
            self.assertIn('same worker', output)
        output = self.record_round(['c', 'd', 'e'])
        self.assertIn('progress', output)
        self.assertIn('next model', output)
        self.finish('ctx_1', 'model_switch')
        self.assertEqual(self.metrics()[0]['rounds'], 2)
        self.cli(*self.start_args('--risk', '--next-model'))
        output = self.record_round(['d', 'e'])
        self.assertIn('progress', output)
        self.assertIn('same worker', output)
        output = self.record_round(['e'])
        self.assertIn('progress', output)
        self.assertIn('next model', output)
        self.finish('ctx_2', 'model_switch')
        self.assertEqual(self.metrics()[1]['rounds'], 4)

    def test_task_fix_round_limit_skips_initial_deliveries_and_sums_subtasks(self):
        self.configure('max_task_fix_rounds = 6', 'max_task_fix_rounds = 2')
        self.record_round(['a', 'b'], task='R04', step='implement')
        self.record_round(['r1', 'r2'], task='R04', step='risk_test')
        self.record_round(['s1', 's2'], task='R04-1', step='implement')
        self.record_round(['t1'], task='R04-2', step='script_test')
        self.cli(*self.start_args('--risk', task='R04-3'))
        self.finish('ctx_1')
        self.assertEqual(self.metrics()[0]['rounds'], 0)
        self.record_round(['b'], task='R04', step='implement')
        self.cli(*self.start_args('--risk', task='R04-3', step='risk_test'))
        self.finish('ctx_2')
        self.record_round(['s2'], task='R04-1', step='implement')
        self.assertIn('2 rounds', self.cli(*self.start_args('--risk', task='R04-2'), code=6))

    def test_bug_identifiers_have_separate_round_limits(self):
        self.configure('max_task_fix_rounds = 6', 'max_task_fix_rounds = 1')
        self.record_round(['a', 'b'], task='BUG-12-2')
        self.record_round(['b'], task='BUG-12-2')
        self.cli(*self.start_args(task='BUG-12'), code=6)
        self.cli(*self.start_args(task='BUG-13'))

    def test_budget_averages_dispatched_steps_and_includes_the_prospective_step(self):
        self.configure('max_task_quota_ratio = 3.0', 'max_task_quota_ratio = 1.0')
        self.cli(*self.start_args('--risk'))
        self.advance(60_000)
        data = self.read_state()
        data['pool']['codex']['target-account']['session']['usedPercent'] += 24
        self.write_state(data)
        self.finish('ctx_1', 'returned')
        self.cli('return', '--dispatch', 'ctx_1', '--body', str(self.spec), code=6)
        self.cli(*self.start_args('--risk'), code=6)
        self.cli(*self.start_args(step='ui_design'))
        self.advance(60_000)
        self.finish('ctx_2')
        self.cli(*self.start_args('--risk', step='risk_test'))

    def test_codex_finish_prefers_scoped_logs_and_records_metadata(self):
        self.cli(*self.start_args('--risk'))
        self.record_round(['failure'])
        reset = self.now + 2 * DAY
        self.codex_usage([(self.now - 1000, 0, 0, 0), (self.now + 1000, 13, 8, 40),
                          (self.now + 2000, 32, 11, 75), (self.now + 2500, None, None, 75)], reset)
        self.codex_usage([(self.now + 1000, 0, 0, 0), (self.now + 2000, 80, 80, 0)], reset,
                         self.root / 'unrelated', 'wrong-tree')
        self.advance(3000)
        self.finish()
        row = self.metrics()[0]
        self.assertEqual((row['started'], row['ended']), (self.now, self.now + 3000))
        self.assertEqual((row['used_5h'], row['used_weekly'], row['cache_hit']), (19, 3, 0.75))
        self.assertEqual((row['reset_5h'], row['reset_weekly']), ((self.now + HOUR) // 1000 * 1000, reset // 1000 * 1000))
        self.assertEqual((row['risk'], row['rounds']), (True, 0))

    def test_crossing_codex_reset_stays_unknown_even_with_orca_data(self):
        self.cli(*self.start_args())
        self.codex_usage([(self.now + 1000, (self.now + 1500, 19), 8, 40),
                          (self.now + 2000, 32, 11, 75)], self.now + 2 * DAY)
        self.advance(3000)
        self.assertIn('5h used -', self.finish())
        self.assertIsNone(self.metrics()[0]['used_5h'])

    def test_finish_retries_codex_account_verification(self):
        self.cli(*self.start_args())
        self.finish('ctx_1', 'returned')
        self.assertIn('could not verify', self.cli('return', '--dispatch', 'ctx_1', '--body', str(self.spec)).lower())
        pool = self.read_state()['pool']['codex']
        self.codex_log(pool['previous-account']['weekly']['resetsAt'] + 4000)
        self.advance(2000)
        self.assertIn('wrong account', self.finish('ctx_2'))
        self.assertEqual(self.metrics()[1]['account'], 'previous')

    def test_non_codex_finish_rejects_a_reading_before_dispatch(self):
        data = self.read_state()
        data['pool']['antigravity']['gemini-account'].update(updatedAt=self.now - 20_000, used_at_override=True)
        self.write_state(data)
        self.cli(*self.start_args('--next-model'))
        data = self.read_state()
        reading = data['pool']['antigravity']['gemini-account']
        reading.update(updatedAt=self.now - 10_000, used_at_override=True)
        reading['weekly']['usedPercent'] += 3
        self.write_state(data)
        self.advance(60_000)
        self.assertIn('weekly used -', self.finish())
        self.assertIsNone(self.metrics()[0]['used_weekly'])

    def test_finish_learns_records_null_at_reset_and_enforces_weekly_ratio(self):
        self.configure('max_task_quota_ratio = 3.0', 'max_task_quota_ratio = 1.0')
        learning = self.root / 'learning' / 'quota.json'
        learning.parent.mkdir()
        learning.write_text(json.dumps({'readings': {}, 'deltas': {}, 'tasks': {},
                                        'coefficients': {'codex/unknown': 0}}))
        data = self.read_state()
        del data['pool']['codex']['target-account']['session']
        self.write_state(data)
        self.cli(*self.start_args())
        self.advance(60_000)
        data = self.read_state()
        data['pool']['codex']['target-account']['weekly']['usedPercent'] += 4
        self.write_state(data)
        self.finish('ctx_1', 'passed', '--asked', '2')
        row = self.metrics()[0]
        self.assertEqual((row['account'], row['used_weekly'], row['used_5h'], row['asked']),
                         ('target-a', 4, None, 2))
        learned = json.loads(learning.read_text())
        self.assertIn([25.0], learned['tasks']['codex/unknown'][str(self.root)].values())
        self.cli(*self.start_args(), code=6)
        self.cli(*self.start_args('--over-limit'))
        self.advance(3 * DAY)
        self.finish('ctx_2', 'abandoned')
        self.assertIsNone(self.metrics()[1]['used_weekly'])

    def test_finish_uses_observed_5h_and_unknowns_never_learn(self):
        self.configure('max_task_quota_ratio = 3.0', 'max_task_quota_ratio = 1.0')
        self.cli(*self.start_args())
        self.advance(60_000)
        data = self.read_state()
        quota = data['pool']['codex']['target-account']
        quota['session']['usedPercent'] += 16
        self.write_state(data)
        self.finish()
        self.assertEqual(self.metrics()[0]['used_5h'], 16)
        self.cli(*self.start_args(), code=6)
        self.cli(*self.start_args('--over-limit'))
        self.advance(3 * HOUR)
        data = self.read_state()
        quota = data['pool']['codex']['target-account']
        quota['session'].update(usedPercent=4, resetsAt=int(self.clock.read_text()) + 4 * HOUR)
        self.write_state(data)
        self.finish('ctx_2')
        self.assertIsNone(self.metrics()[1]['used_5h'])
        learned = json.loads((self.root / 'learning' / 'quota.json').read_text())
        self.assertEqual(learned['tasks']['codex/unknown'][str(self.root)]['small'], [16])

    def test_summary_reports_latest_ten_and_problem_counts(self):
        self.record_round(['known'], task='R01')
        self.record_round(['counterexample'], task='R01', step='risk_test')
        self.record_round(['post-merge-failure', 'counterexample', 'known'], task='R01', step='integrate')
        for number in range(1, 11):
            model = ('--next-model',) if number == 10 else ()
            self.cli(*self.start_args(*model, task=f'R{number:02}'))
            self.advance(60_000)
            output = self.finish(f'ctx_{number}', 'passed', '--asked', '1')
        self.assertIn('summary', output)
        summary = self.cli('summary')
        self.assertIn('9/10', summary)
        self.assertIn('Independent test issues: 1', summary)
        self.assertIn('Post-merge regression issues: 1', summary)
        self.assertIn('gpt-6.2-sol 8/9', summary)
        self.assertIn('gemini-4-neon 1/1', summary)
        self.assertIn('R01', summary)
        self.cli(*self.start_args(task='R11'))
        self.finish('ctx_11')
        summary = self.cli('summary')
        self.assertIn('10/10', summary)
        self.assertNotIn('R01', summary)

    def test_dispatch_is_managed(self):
        self.assertEqual(kit.MANAGED['scripts/dispatch.py'], '.coordination/dispatch.py')
