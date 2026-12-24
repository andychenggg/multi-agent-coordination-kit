#!/usr/bin/env python3
"""Dispatch Orca workers and track local quota and repair rounds."""
import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from time import sleep

import check_config
import pick_account
import quota

OUTCOMES = ('passed', 'returned', 'model_switch', 'quota', 'abandoned', 'regression')
ORCA_HOME = '~/Library/Application Support/Orca' if sys.platform == 'darwin' else '~/.config/orca'


def now_ms():
    return int(time.time() * 1000)


def root_task(task):
    return re.sub(r'(?:-\d+)+$', '', task)


def run(command, **kwargs):
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=90, check=True, **kwargs).stdout


def orca(*args):
    try:
        return json.loads(run([os.environ.get('ORCA_CLI_COMMAND', 'orca'), *args, '--json']))['result']
    except subprocess.CalledProcessError as error:
        details = '\n'.join(part.strip() for part in (error.stderr, error.stdout) if part.strip())
        raise ValueError(details or str(error)) from error
    except KeyError as error:
        raise ValueError('Orca returned no result') from error


def codex_accounts():
    return Path(os.environ.get('ORCA_USER_DATA_PATH', ORCA_HOME)).expanduser() / 'codex-accounts'


def default_codex_home():
    home = Path(os.environ.get('CODEX_HOME', '~/.codex')).expanduser()
    return Path.home() / '.codex' if home.is_relative_to(codex_accounts()) else home


def account_for(accounts, account_id):
    return next((a for a in accounts if quota.selection_id(a['id']) == account_id), None)


def reset_at(account, window):
    reading = account[window]
    return account['read_at'] + reading[1] if reading and reading[2] else None


def usage(before, after, window):
    if not before or not after or not before[window] or not after[window]:
        return None
    if (after['updated_at'] or 0) <= (before['updated_at'] or 0):
        return None
    old_reset, new_reset = reset_at(before, window), reset_at(after, window)
    used = before[window][0] - after[window][0]
    if old_reset and (not new_reset or after['read_at'] >= old_reset or
                      abs(new_reset - old_reset) > quota.RESET_TOLERANCE):
        return None
    if not old_reset and after['read_at'] - before['read_at'] >= before[window][1]:
        return None
    return used if used >= 0 else None


def cases(path):
    return {line.strip() for line in path.read_text().splitlines() if line.strip()} if path else set()


class Dispatch:
    def __init__(self, path, config):
        self.path, self.config = path, config
        self.zh = config.get('language') == 'zh'
        self.limits = config['limits']
        self.settings = quota.load_settings(path)
        self.state_path = path.with_name('workers.json')
        self.metrics_path = path.with_name('metrics.jsonl')
        self.state = (json.loads(self.state_path.read_text()) if self.state_path.exists() else
                      {'workers': {}, 'rounds': [], 'enabled': {}})
        self.workers, self.rounds = self.state['workers'], self.state['rounds']
        self.metrics = {row['dispatch']: row for row in map(json.loads, self.metrics_path.read_text().splitlines())} \
            if self.metrics_path.exists() else {}

    def say(self, en, zh):
        print(zh if self.zh else en)

    def save(self):
        with tempfile.NamedTemporaryFile(mode='w', dir=self.path.parent, suffix='.lock', delete=False) as out:
            temporary = Path(out.name)
            try:
                json.dump(self.state, out)
                out.close()
                temporary.replace(self.state_path)
            finally:
                temporary.unlink(missing_ok=True)

    def sample(self):
        result = quota.load_result()
        at = now_ms()
        for notice in quota.observe(result, at, language=self.config['language']):
            print(notice)
        self.settings = quota.load_settings(self.path)
        return result, at

    def accounts(self, agent, sample):
        result, at = sample
        active, accounts = quota.read_accounts(result, agent, at, self.settings)
        for account in accounts:
            account['read_at'] = at
        return quota.selection_id(active), accounts

    def pool(self, accounts):
        if self.settings['use_system_account'] == 'never':
            return [a for a in accounts if not quota.is_system(a['id'])]
        return accounts

    def read(self, agent, target=None):
        active, accounts = self.accounts(agent, self.sample())
        relevant = accounts if target is None else [account_for(accounts, target)]
        if not relevant or any(a is None or a['missing'] or a['stale'] for a in relevant):
            try:
                active, refreshed = self.accounts(agent, self.sample())
                accounts = pick_account._merge_accounts(accounts, refreshed)
            except (ValueError, OSError) as error:
                self.say(f'Quota refresh failed ({error})', f'重读额度失败（{error}）')
        missing = ', '.join(a['id'][:8] for a in accounts if a['missing'])
        if missing:
            self.say(f'Missing quota readings for {missing}', f'缺少额度读数的账号 {missing}')
        return active, accounts

    @contextmanager
    def selected(self, agent, target, previous):
        def select(account_id):
            orca('account', 'select', '--agent', agent, '--account', account_id)

        switch = agent != 'claude' and target != previous
        try:
            if switch:
                select(target)
            yield
        finally:
            if switch:
                select(previous)

    def warmup(self, agent, model, target, active):
        prompt = 'Reply with only: ok'
        args = [model['model'], '--effort', model['effort']]
        if agent == 'antigravity':
            with self.selected(agent, target, active):
                run(['agy', '--print', prompt, '--model', *args])
            return
        home = codex_accounts() / target / 'home'
        managed = not quota.is_system(target) and home.is_dir()
        previous = target if managed or quota.is_system(target) else active
        with tempfile.TemporaryDirectory() as cwd, self.selected(agent, target, previous):
            run(['codex', 'exec', '--skip-git-repo-check', '-s', 'read-only', '-m', *args, prompt],
                cwd=cwd, env={**os.environ, 'CODEX_HOME': str(home if managed else default_codex_home())})

    def boot(self, args):
        if not self.settings.get('warmup'):
            return 0
        pending = {}
        with dispatch_lock():
            sample = self.sample()
            for agent, model in self.settings['warmup'].items():
                if agent not in ('codex', 'antigravity'):
                    continue
                active, accounts = self.accounts(agent, sample)
                pool = self.pool(accounts)
                share = quota.weekly_usage_share(agent, pool, sample[1], self.settings)
                for a in pool:
                    target = quota.selection_id(a['id'])
                    if a['short'] and not a['short'][2] and pick_account.usable(
                            a, self.need(agent, a, 'small'), self.settings) and (
                            a['week'][2] or share is not None and share >= self.settings['wake_unused_at']):
                        pending[agent, target] = (model, active, a)
                        self.say(f'Warmup {agent} {target[:8]}', f'开机 {agent} {target[:8]}')
            if pending and not args.dry_run:
                self.warm_batch(pending)
        if not pending:
            self.say('No accounts need warmup', '没有账号需要开机')
        if args.dry_run or not pending:
            return 0
        total = len(pending)
        enabled = {}
        for attempt in range(2):
            sleep(120)
            with dispatch_lock():
                sample = self.sample()
                pools = {agent: self.accounts(agent, sample) for agent, _ in pending}
                for key, (model, _, original) in list(pending.items()):
                    agent, target = key
                    active, accounts = pools[agent]
                    reading = account_for(accounts, target)
                    if reading and reading['short'] and reading['short'][2] and (
                            (reading['updated_at'] or 0) > (original['updated_at'] or 0)):
                        del pending[key]
                        if not original['week'][2] and reading['week'] and reading['week'][2]:
                            enabled[agent] = sample[1]
                    else:
                        pending[key] = (model, active, original)
                if enabled:
                    state = Dispatch(self.path, self.config)
                    state.state['enabled'].update(enabled)
                    state.save()
                    enabled.clear()
                if not pending or attempt:
                    break
                self.warm_batch(pending)
        for agent, target in pending:
            self.say(f'Warmup failed for {agent} {target[:8]}', f'{agent} {target[:8]} 开机失败')
        self.say(f'Warmup confirmed for {total - len(pending)}/{total} accounts',
                 f'已确认 {total - len(pending)}/{total} 个账号开机成功')
        return 2 if pending else 0

    def warm_batch(self, pending):
        for index, ((agent, target), (model, active, _)) in enumerate(pending.items()):
            if index:
                sleep(15)
            try:
                self.warmup(agent, model, target, active)
            except (OSError, ValueError, subprocess.SubprocessError):
                self.say(f'Warmup command failed for {agent} {target[:8]}', f'{agent} {target[:8]} 开机命令失败')

    def need(self, agent, account, size):
        return quota.task_percentages(self.settings, agent, (account or {}).get('plan'))[size]

    def limit(self, task, override, extra=None):
        if override:
            return False
        root = root_task(task)
        rounds = sum(root_task(row['task']) == root for row in self.rounds)
        rows = [*self.metrics.values(), *([extra] if extra else [])]
        ratio = sum(row['quota_ratio'] or 0 for row in rows if root_task(row['task']) == root)
        if rounds >= self.limits.get('max_task_fix_rounds', 6) or ratio > self.limits.get('max_task_quota_ratio', 3):
            self.say(f'Task {root} reached its limit ({rounds} rounds, {ratio:.2f}× typical quota). Ask the developer.',
                     f'任务 {root} 达到上限（{rounds} 轮，平常用量的 {ratio:.2f} 倍）。请询问开发者。')
            return True
        return False

    def launch_model(self, args, step, previous):
        models = step['models']
        if args.next_model:
            tried = {(row['agent'], row['model']) for row in previous}
            if len(tried) >= self.limits['max_models_per_step'] and not args.over_limit:
                return None, None
            return next((m for m in (models if tried else models[1:])
                         if (m['agent'], m['model']) not in tried), None), None
        primary = models[0]
        small = step.get('small_task_model')
        if args.size == 'small' and not args.risk and small and small['agent'] != primary['agent']:
            first, alternative = (self.read(m['agent']) for m in (primary, small))
            if quota.pool_urgency(self.pool(first[1])) < 1 <= quota.pool_urgency(self.pool(alternative[1])):
                return small, alternative
            return primary, first
        return primary, None

    def start(self, args):
        if self.limit(args.task, args.over_limit):
            return 6
        step = next((s for s in self.config['steps'] if s['id'] == args.step and s['run'] == 'worker'), None)
        if step is None or (step.get('when') == 'risk' and not args.risk):
            self.say(f'Cannot dispatch worker step {args.step}', f'不能派发 worker 步骤 {args.step}')
            return 2
        busy = self.running()
        if len(busy) >= self.limits['max_parallel_workers']:
            self.say('Parallel worker limit reached', '已达到 worker 并行上限')
            return 3
        previous = [row for row in self.workers.values() if (row['task'], row['step']) == (args.task, args.step)]
        model, readings = self.launch_model(args, step, previous)
        if model is None:
            self.say('No next model available. Ask the developer.', '没有下一个可用模型。请询问开发者。')
            return 6 if previous else 3
        agent = model['agent']
        active, accounts = readings or self.read(agent)
        account = account_for(accounts, active)
        if agent != 'claude':
            exclude = {row['account'] for row in busy if row['agent'] == agent}
            current = pick_account._resolve_prefix(args.current or (previous[-1]['account'] if previous else None), accounts)
            pool = self.pool(accounts)
            enabled = self.state['enabled'].get(agent, max((reset_at(a, 'week') - quota.WEEK
                                                         for a in pool if reset_at(a, 'week')), default=0))
            allow_unused = bool(pool) and now_ms() - enabled >= quota.WEEK / len(pool)
            account = pick_account.pick(accounts, args.size, current, exclude, self.settings, allow_unused)
            if account is None:
                self.say(f'No {agent} account fits a {args.size} task', f'没有 {agent} 账号适合 {args.size} 任务')
                wait = pick_account._next_wait(accounts, args.size, exclude, self.settings)
                if wait is not None:
                    self.say(f'Next 5h reset in {wait / quota.HOUR:.1f}h', f'下次 5 小时重置还有 {wait / quota.HOUR:.1f} 小时')
                return 3
            pick_account._credit_notice(account, now_ms(), self.zh)
        target = quota.selection_id(account['id']) if account else active
        worktree = args.worktree or ('new-child' if args.name else 'current')
        flags = ['--name', args.name] if args.name else []
        flags += ['--effort', model['effort']] if model.get('effort') else []
        with self.selected(agent, target, active):
            receipt = orca('orchestration', 'worker-start', '--environment', 'local', '--spec-file', str(args.spec),
                           '--worktree', worktree, '--agent', agent, '--model', model['model'], *flags)
            selector = f'name:{args.name}' if args.name else worktree
            ctx = self.new_dispatch(receipt, account, dict(model, task=args.task, step=args.step, size=args.size,
                                                           account=target, worktree=selector))
            if agent != 'claude' and not account['week'][2]:
                self.state['enabled'][agent] = now_ms()
            self.save()
            print(ctx)
        return 0

    def new_dispatch(self, receipt, account, row):
        ctx = receipt.get('dispatchId')
        if not ctx:
            raise ValueError('Orca returned no dispatchId')
        workspace = receipt.get('workspace')
        selector = workspace if workspace and workspace.startswith(('id:', 'identity:', 'folder:')) else (
            f'id:{workspace}' if workspace else row['worktree'])
        self.workers[ctx] = dict(row, chain=row.get('chain', ctx), baseline=account, at=now_ms(), worktree=selector)
        for key in ('warning', 'next'):
            if receipt.get(key):
                print(receipt[key])
        return ctx

    def running(self):
        return [row for ctx, row in self.workers.items() if ctx not in self.metrics]

    def resume(self, args):
        row = self.workers.get(args.dispatch)
        if row is None:
            self.say('No worker record for that dispatch', '找不到该派工的 worker 记录')
            return 4
        ctx, row = next((k, v) for k, v in reversed(self.workers.items()) if v['chain'] == row['chain'])
        if self.limit(row['task'], args.over_limit):
            return 6
        if row.get('wrong_account'):
            self.say('The last continuation used the wrong account', '上次退回用了其他账号')
            return 4
        agent, target = row['agent'], row['account']
        hours = 1 if agent == 'claude' else 4
        if now_ms() - self.metrics.get(ctx, row)['at'] > hours * quota.HOUR:
            self.say(f'Worker has been idle for more than {hours}h', f'worker 已闲置超过 {hours} 小时')
            return 4
        busy = self.running()
        if ctx in self.metrics and (len(busy) >= self.limits['max_parallel_workers'] or
                                   any(r['agent'] == agent and r['account'] == target for r in busy if agent != 'claude')):
            self.say('The worker slot or original account is busy', 'worker 名额已满或原账号正在使用')
            return 4
        active, accounts = self.read(agent, target)
        account = account_for(accounts, target)
        if not account or not pick_account.usable(account, self.need(agent, account, 'small'), self.settings):
            self.say('Original account has insufficient or missing quota', '原账号额度不足或缺少读数')
            return 4
        prior = None if ctx in self.metrics else self.measure(ctx, row, account, 'returned', 0)
        if prior and self.limit(row['task'], args.over_limit, prior):
            return 6
        subject = args.subject or (f'继续 {row["task"]}' if self.zh else f'Continue {row["task"]}')
        with self.selected(agent, target, active):
            sent_at = now_ms()
            receipt = orca('orchestration', 'send', '--to', f'dispatch:{ctx}', '--subject', subject,
                           '--body-file', str(args.body))
            if ctx not in self.metrics and receipt.get('messageId') and not receipt.get('dispatchId'):
                receipt['dispatchId'] = ctx
            if receipt.get('dispatchId') == ctx and prior:
                row['at'] = sent_at
                new_ctx = ctx
            else:
                new_ctx = self.new_dispatch(receipt, account, row)
                if prior:
                    self.append(prior)
            self.save()
            print(new_ctx)
        if agent == 'codex':
            worker = self.workers[new_ctx]
            actual = self.verify(worker['worktree'], accounts, target, sent_at)
            if actual and actual != target:
                worker.update(wrong_account=True, account=actual,
                              baseline=account_for(accounts, actual) if new_ctx != ctx else None)
                self.save()
        return 0

    def verify(self, selector, accounts, target, sent_at):
        found = None
        try:
            result = orca('worktree', 'show', '--worktree', selector)
            cwd = Path(result.get('worktree', result)['path']).resolve()
            homes = [default_codex_home(), *codex_accounts().glob('*/home')]
            logs = {p.resolve() for home in homes for p in (home / 'sessions').rglob('rollout-*.jsonl')}
            resets = {reset for path in logs if path.stat().st_mtime * 1000 >= sent_at - 1000
                      for reset in log_resets(path, cwd, sent_at)}
            matches = {quota.selection_id(a['id']) for a in accounts if reset_at(a, 'week') and
                       any(abs(reset_at(a, 'week') - r) <= 1000 for r in resets)}
            if len(resets) == len(matches) == 1:
                found = matches.pop()
        except (KeyError, OSError, ValueError, subprocess.SubprocessError):
            pass
        if found is None:
            self.say('Could not verify the Codex account yet. Check the session log.', '暂时无法核对 Codex 账号，请查看会话日志。')
        elif found != target:
            self.say(f'Warning: Codex used the wrong account ({found[:8]}, expected {target[:8]})',
                     f'警告：Codex 用了其他账号（{found[:8]}，预期为 {target[:8]}）')
        else:
            self.say(f'Codex account verified ({target[:8]})', f'已核对 Codex 账号（{target[:8]}）')
        return found

    def round(self, args):
        failed, not_run = cases(args.failed), cases(args.not_run)
        history = [r for r in self.rounds if (r['task'], r['step']) == (args.task, args.step)]
        result = 'progress'
        if failed and history:
            previous = set(history[-1]['failed'])
            if any(failed == set(r['failed']) for r in history) or not previous - failed:
                result = 'no_progress'
            elif failed - previous - not_run:
                result = 'regression'
        worker = next((r for r in reversed(self.workers.values()) if (r['task'], r['step']) ==
                       (args.task, args.step)), {})
        model = [worker.get('agent'), worker.get('model')]
        self.rounds.append(dict(task=args.task, step=args.step, failed=sorted(failed), model=model))
        self.save()
        print(result)
        if not failed:
            self.say('All passed', '全部通过')
        elif result != 'progress' or sum(r['model'] == model for r in history) + 1 >= self.limits['max_fix_rounds']:
            self.say('Start the next model with the handoff', '用交接记录启动下一个模型')
        else:
            self.say('Return the failures to the same worker', '把失败用例退回给同一个 worker')
        return 0 if result == 'progress' else 5

    def measure(self, ctx, row, account, outcome, asked):
        before = row['baseline']
        used_5h, used_weekly = (usage(before, account, key) for key in ('short', 'week'))
        agent, size = row['agent'], row['size']
        plan = (account or before or {}).get('plan')
        estimate = used_5h
        if before and before['short'] is None and used_weekly is not None:
            coefficient = quota.weekly_coefficient(self.settings, agent, plan) or quota.DEFAULT_COEFFICIENT
            estimate = used_weekly * 100 / coefficient
        return {**{key: row.get(key) for key in ('task', 'step', 'size', 'agent', 'model', 'effort', 'chain')},
                'dispatch': ctx, 'at': now_ms(), 'account': row['account'][:8] if before else None,
                'outcome': outcome, 'asked': asked, 'used_5h': used_5h, 'used_weekly': used_weekly,
                'quota_ratio': estimate / self.need(agent, account or before, size) if estimate is not None else None}

    def append(self, row):
        with self.metrics_path.open('a', encoding='utf-8') as out:
            print(json.dumps(row, ensure_ascii=False), file=out)
        self.metrics[row['dispatch']] = row

    def finish(self, args):
        row = self.workers.get(args.dispatch)
        if row is None:
            self.say('No worker record for that dispatch', '找不到该派工的 worker 记录')
            return 4
        if args.dispatch in self.metrics:
            self.say('Dispatch already recorded', '该派工已记录')
            return 0
        try:
            _, accounts = self.read(row['agent'], row['account'])
        except (ValueError, OSError) as error:
            self.say(f'Could not read quota ({error})', f'无法读取额度（{error}）')
            accounts = []
        account = account_for(accounts, row['account'])
        count = len(self.completed())
        recorded = self.measure(args.dispatch, row, account, args.outcome, args.asked)
        self.append(recorded)
        if args.outcome == 'passed' and recorded['quota_ratio'] is not None:
            plan = (account or row['baseline'])['plan']
            quota.record_task(row['agent'], plan, row['size'],
                              recorded['quota_ratio'] * self.need(row['agent'], account or row['baseline'], row['size']),
                              self.settings['project'])
        self.say(f'5h used {recorded["used_5h"]}, weekly used {recorded["used_weekly"]}',
                 f'5 小时用量 {recorded["used_5h"]}，周用量 {recorded["used_weekly"]}')
        completed = len(self.completed())
        if completed > max(count, self.state.get('summary_at', 0)) and completed % 10 == 0:
            self.state['summary_at'] = completed
            self.save()
            self.say('Run dispatch.py summary', '请运行 dispatch.py summary')
        return 0

    def completed(self):
        tasks = {}
        for ctx, worker in self.workers.items():
            steps = tasks.setdefault(root_task(worker['task']), {})
            steps[worker['task'], worker['step']] = self.metrics.get(ctx)
        return [root for root, steps in tasks.items() if all(r and r['outcome'] == 'passed' for r in steps.values())]

    def summary(self, _args):
        recent = sorted(self.completed(), key=lambda root: max(r['at'] for r in self.metrics.values()
                        if root_task(r['task']) == root))[-10:]
        failed = {root_task(r['task']) for r in self.rounds if r['failed']}
        failed.update(root_task(r['task']) for r in self.metrics.values() if r['outcome'] != 'passed')
        first = len(set(recent) - failed)
        self.say(f'First-pass rate {first}/{len(recent)}', f'一次通过率 {first}/{len(recent)}')
        for root in recent:
            rows = [r for r in self.metrics.values() if root_task(r['task']) == root]
            values = [r['used_weekly'] for r in rows]
            weekly = f'{sum(values):g}%' if all(v is not None for v in values) else 'null'
            asked = sum(r['asked'] for r in rows)
            self.say(f'{root} weekly quota {weekly}, developer interruptions {asked}',
                     f'{root} 周额度 {weekly}，打扰开发者 {asked} 次')
        first_seen = {}
        for row in self.rounds:
            if (root := root_task(row['task'])) in recent:
                for case in row['failed']:
                    first_seen.setdefault((root, case), row['step'])
        for steps, en, zh in (({'risk_test', 'script_test', 'ui_test'}, 'Independent test issues', '独立测试发现问题'),
                              ({'integrate'}, 'Post-merge regression issues', '合并后回归发现问题')):
            found = sum(step in steps for step in first_seen.values())
            self.say(f'{en}: {found}', f'{zh} {found} 个')
        return 0


def log_resets(path, cwd, sent_at):
    log_cwd = None
    with path.open(encoding='utf-8') as log:
        for line in log:
            try:
                row = json.loads(line)
                payload = row.get('payload', {})
                if row.get('type') in ('session_meta', 'turn_context') and payload.get('cwd'):
                    log_cwd = Path(payload['cwd']).resolve()
                if log_cwd == cwd and payload.get('type') == 'token_count' and (
                        datetime.fromisoformat(row['timestamp']).timestamp() * 1000 >= sent_at):
                    reset = ((payload.get('rate_limits') or {}).get('secondary') or {}).get('resets_at')
                    if isinstance(reset, (int, float)):
                        yield reset * 1000
            except (AttributeError, KeyError, TypeError, ValueError):
                continue


@contextmanager
def dispatch_lock():
    home = Path(os.environ.get('COORDINATION_KIT_HOME', '~/.multi-agent-coordination-kit')).expanduser()
    home.mkdir(parents=True, exist_ok=True)
    with (home / 'dispatch.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    boot, start, resume, compare, finish, _ = [sub.add_parser(s)
                                               for s in ('boot', 'start', 'return', 'round', 'finish', 'summary')]
    boot.add_argument('--dry-run', action='store_true')
    for command in (start, compare):
        command.add_argument('--task', required=True)
        command.add_argument('--step', required=True)
    for command in (resume, finish):
        command.add_argument('--dispatch', required=True)
    for command in (start, resume):
        command.add_argument('--over-limit', action='store_true')
    start.add_argument('--size', choices=quota.DEFAULT_TASK_PERCENT, required=True)
    start.add_argument('--spec', type=Path, required=True)
    start.add_argument('--risk', action='store_true')
    start.add_argument('--next-model', action='store_true')
    start.add_argument('--current')
    worktree = start.add_mutually_exclusive_group()
    worktree.add_argument('--name')
    worktree.add_argument('--worktree')
    resume.add_argument('--body', type=Path, required=True)
    resume.add_argument('--subject')
    compare.add_argument('--failed', type=Path, required=True)
    compare.add_argument('--not-run', type=Path)
    finish.add_argument('--outcome', choices=OUTCOMES, required=True)
    finish.add_argument('--asked', type=int, default=0, choices=range(0, sys.maxsize), metavar='N')
    return parser.parse_args()


def main():
    args = parse_args()
    path = Path(__file__).resolve().with_name('config.toml')
    if not path.exists():
        path = Path.cwd() / '.coordination/config.toml'
    config = {}
    try:
        config = tomllib.loads(path.read_text(encoding='utf-8'))
        zh = config.get('language') == 'zh'
        if args.command in ('start', 'boot'):
            errors, warnings = check_config.check(config, root=path.parent.parent)
            check_config.print_diagnostics(config, errors, warnings)
            if errors:
                return 2
        if config.get('dispatcher') != 'orca':
            print('需要 dispatcher = "orca"' if zh else 'Requires dispatcher = "orca"')
            return 2
        if args.command == 'boot':
            return Dispatch(path, config).boot(args)
        with dispatch_lock():
            dispatch = Dispatch(path, config)
            return getattr(dispatch, 'resume' if args.command == 'return' else args.command)(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        prefix = '派工出错' if config.get('language') == 'zh' else 'Dispatch error'
        print(f'{prefix}: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
