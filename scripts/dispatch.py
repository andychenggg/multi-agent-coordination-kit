#!/usr/bin/env python3
"""Dispatch Orca workers and track local quota and repair rounds."""
import argparse
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from time import sleep, time_ns

import check_config
import pick_account
import quota

OUTCOMES = ('passed', 'returned', 'model_switch', 'quota', 'abandoned', 'regression')
ORCA_HOME = '~/Library/Application Support/Orca' if sys.platform == 'darwin' else '~/.config/orca'


def now_ms():
    return time_ns() // 1_000_000


def root_task(task):
    return re.sub(r'(?<=\d)(?:-\d+)+$', '', task)


def run(command, *, timeout=90, **kwargs):
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout, check=True, **kwargs).stdout


def orca(*args, timeout=90, allow_failed=False):
    try:
        return json.loads(run([os.environ.get('ORCA_CLI_COMMAND', 'orca'), *args, '--json'], timeout=timeout))['result']
    except subprocess.CalledProcessError as error:
        if allow_failed:
            try:
                result = json.loads(error.stdout)['result']
                if result.get('state') == 'failed':
                    return result
            except (AttributeError, KeyError, TypeError, ValueError):
                pass
        details = '\n'.join(part.strip() for part in (error.stderr, error.stdout) if part.strip())
        raise ValueError(details or str(error)) from error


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


def cases(path):
    return {line.strip() for line in path.read_text().splitlines() if line.strip()} if path else set()


def worktree_selector(workspace):
    if isinstance(workspace, str) and workspace:
        return workspace if workspace.startswith(('id:', 'identity:', 'folder:')) else f'id:{workspace}'


class Dispatch:
    def __init__(self, path, config):
        self.path, self.config = path, config
        self.zh = config.get('language') == 'zh'
        self.limits = config['limits']
        self.settings = quota.load_settings(path)
        self.keep_current = self.settings.get('strategy') == 'current'
        self.state_path = path.with_name('workers.json')
        self.metrics_path = path.with_name('metrics.jsonl')
        self.state = (json.loads(self.state_path.read_text()) if self.state_path.exists() else
                      {'workers': {}, 'rounds': [], 'enabled': {}})
        self.workers, self.rounds = self.state['workers'], self.state['rounds']
        self.unsupported_models = self.state.setdefault('unsupported_models', {})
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

    def pool(self, active, accounts):
        if self.keep_current:
            return [a for a in accounts if quota.selection_id(a['id']) == active]
        return [a for a in accounts if self.settings['use_system_account'] != 'never' or not quota.is_system(a['id'])]

    def read(self, agent, target=None):
        active, accounts = self.accounts(agent, self.sample())
        if self.keep_current and target is None:
            target = active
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
        if agent == 'claude' or target == previous:
            yield
            return
        select = ('account', 'select', '--agent', agent, '--account')
        try:
            orca(*select, target)
            yield
        finally:
            try:
                orca(*select, previous)
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                command = shlex.join(['orca', *select, previous])
                self.say(f'Account restore failed. Run {command}', f'恢复账号失败，请手动运行 {command}')
                raise

    def launch(self, *args, current=None):
        try:
            receipt = orca(*args, timeout=180, allow_failed=True)
            if receipt.get('state') == 'failed':
                return receipt
            ctx = receipt.get('dispatchId') or (current if receipt.get('messageId') else None)
            if isinstance(ctx, str) and ctx and isinstance(receipt.get('workspace') or '', str):
                return dict(receipt, dispatchId=ctx)
            raise ValueError('Orca returned no dispatchId')
        except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError) as error:
            problem = str(error)
        command = 'orca orchestration worker-list --environment local'
        self.say(f'Dispatch may already have started. Check with {command} before retrying.',
                 f'派工可能已经启动。再次派工前请先运行 {command} 核对。')
        raise ValueError(problem)

    def launch_failed(self, receipt, agent, target, model, *, start=False):
        self.say('Dispatch start failed.' if start else 'Dispatch send failed.', '派工启动失败。' if start else '退回发送失败。')
        error = str(receipt.get('lastError') or '')
        for notice in filter(None, (error or receipt.get('failedStage'), receipt.get('next'))):
            print(notice)
        if start and (selector := worktree_selector(receipt.get('workspace'))):
            flag = f'--worktree {shlex.quote(selector)}'
            self.say(f'Retry start with {flag} instead of --name.', f'请用 {flag} 重新运行 start，无需再用 --name。')
        if 'unknown model' in error.lower():
            self.unsupported_models.setdefault(agent, {}).setdefault(model, {})[target] = now_ms()
            self.save()
        return 2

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
        if not (warmup := self.settings.get('warmup')):
            return 0
        pending = {}
        with dispatch_lock():
            sample = self.sample()
            for agent in ('codex', 'antigravity'):
                if not (model := warmup.get(agent)):
                    continue
                active, accounts = self.accounts(agent, sample)
                pool = self.pool(active, accounts)
                share = quota.weekly_usage_share(agent, pool, sample[1], self.settings)
                for a in pool:
                    target = quota.selection_id(a['id'])
                    if a['short'] and not a['short'][2] and pick_account.usable(
                            a, self.need(agent, a, 'small'), self.settings) and (
                            a['week'][2] or share is not None and share >= self.settings['wake_unused_at']):
                        pending[agent, target] = (model, active, a)
                        self.say(f'Warmup {agent} {target[:8]}', f'开机 {agent} {target[:8]}')
            if not pending or args.dry_run:
                return 0
            sent = self.warm_batch(pending)
        total, unconfirmed = len(pending), 0
        for attempt in range(2):
            enabled = {}
            sleep(120)
            with dispatch_lock():
                sample = self.sample()
                pools = {agent: self.accounts(agent, sample) for agent, _ in pending}
                for key, (model, _, original) in list(pending.items()):
                    agent, target = key
                    active, accounts = pools[agent]
                    reading = account_for(accounts, target)
                    updated = (reading['updated_at'] or 0) if reading else 0
                    fresh = updated > (original['updated_at'] or 0)
                    if fresh and not original['week'][2] and reading['week'] and reading['week'][2]:
                        enabled[agent] = sample[1]
                        original = dict(original, week=reading['week'])
                    if not (fresh and key in sent and updated >= sent[key] and
                            (reading['short'] is None or reading['short'][2])):
                        pending[key] = (model, active, original)
                        continue
                    del pending[key]
                    if reading['short'] is None:
                        unconfirmed += 1
                        self.say(f'Warmup message sent for {agent} {target[:8]}, but 5h quota is unavailable, so it could not be confirmed.',
                                 f'{agent} {target[:8]} 已发送开机消息，但读不到 5h 额度，无法确认')
                if enabled:
                    state = Dispatch(self.path, self.config)
                    state.state['enabled'].update(enabled)
                    state.save()
                if pending and not attempt:
                    sent = self.warm_batch(pending)
                else:
                    break
        for agent, target in pending:
            self.say(f'Warmup failed for {agent} {target[:8]}', f'{agent} {target[:8]} 开机失败')
        confirmed = total - len(pending) - unconfirmed
        self.say(f'Warmup confirmed for {confirmed}/{total} accounts' + (f', {unconfirmed} unconfirmed' if unconfirmed else ''),
                 f'已确认 {confirmed}/{total} 个账号开机成功' + (f'，{unconfirmed} 个无法确认' if unconfirmed else ''))
        return 2 if pending else 0

    def warm_batch(self, pending):
        next_unused, sent = 0, {}
        for (agent, target), (model, active, account) in pending.items():
            if self.keep_current and target != active:
                continue
            if not account['week'][2]:
                if (delay := next_unused - now_ms()) > 0:
                    sleep(delay / 1000)
                next_unused = now_ms() + 15_000
            try:
                started = now_ms()
                self.warmup(agent, model, target, active)
                sent[agent, target] = started
            except (OSError, ValueError, subprocess.SubprocessError):
                self.say(f'Warmup command failed for {agent} {target[:8]}', f'{agent} {target[:8]} 开机命令失败')
        return sent

    def need(self, agent, account, size):
        return quota.task_percentages(self.settings, agent, (account or {}).get('plan'))[size]

    def fits(self, agent, account, size):
        if account and account['week'] is not None:
            return pick_account.usable(account, self.need(agent, account, size), self.settings)
        if not self.keep_current:
            return False
        short = account['short'] if account else None
        return short is None or self.settings['ignore_5h'] or (
            short[0] > 0 and short[0] >= self.need(agent, account, size))

    def limit(self, task, step, override, extra=None):
        if override:
            return False
        root = root_task(task)
        rows = [row for row in self.rounds if root_task(row['task']) == root]
        rounds = len(rows) - len({(row['task'], row['step']) for row in rows})
        steps = {(r['task'], r['step']) for r in self.workers.values() if root_task(r['task']) == root}
        steps.add((task, step))
        ratio = sum(r['quota_ratio'] or 0 for r in [*self.metrics.values(), *([extra] if extra else [])]
                    if root_task(r['task']) == root) / len(steps)
        if rounds >= self.limits.get('max_task_fix_rounds', 6) or ratio > self.limits.get('max_task_quota_ratio', 3):
            self.say(f'Task {root} reached its limit ({rounds} rounds, mean quota ratio {ratio:.2f}×). Ask the developer.',
                     f'任务 {root} 达到上限（{rounds} 轮，平均用量是平常的 {ratio:.2f} 倍）。请询问开发者。')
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
            if quota.pool_urgency(self.pool(*first)) < 1 <= quota.pool_urgency(self.pool(*alternative)):
                return small, alternative
            return primary, first
        return primary, None

    def start(self, args):
        if self.limit(args.task, args.step, args.over_limit):
            return 6
        step = next((s for s in self.config['steps'] if s['id'] == args.step and s['run'] == 'worker'), None)
        if step is None or (step.get('when') == 'risk' and not args.risk):
            self.say(f'Cannot dispatch worker step {args.step}', f'不能派发 worker 步骤 {args.step}')
            return 2
        busy = self.running()
        if len(busy) >= self.limits['max_parallel_workers']:
            self.say('Parallel worker limit reached', '已达到 worker 并行上限')
            self.finish_notice(busy)
            return 3
        previous = [row for row in self.workers.values() if (row['task'], row['step']) == (args.task, args.step)]
        model, readings = self.launch_model(args, step, previous)
        if model is None:
            self.say('No next model available', '没有下一个可用模型')
            return 6 if previous else 3
        agent = model['agent']
        active, accounts = readings or self.read(agent)
        account = account_for(accounts, active)
        unsupported = self.unsupported_models.get(agent, {}).get(model['model'], {})
        exclude = {target for target, at in unsupported.items() if now_ms() - at < quota.WEEK}
        if active in exclude and (self.keep_current or agent == 'claude'):
            name = 'Claude' if agent == 'claude' else agent
            self.say(f'The {name} account does not support the selected model', f'{name} 账号不支持所选模型')
            return 3
        occupied = {}
        if not self.keep_current and agent != 'claude':
            occupied = {ctx: row['account'] for ctx, row in busy.items() if row['agent'] == agent}
            exclude.update(occupied.values())
            current = pick_account._resolve_prefix(args.current or (previous[-1]['account'] if previous else None), accounts)
            pool = self.pool(active, accounts)
            enabled = self.state['enabled'].get(agent, max((reset_at(a, 'week') - quota.WEEK
                                                         for a in pool if reset_at(a, 'week')), default=0))
            allow_unused = bool(pool) and now_ms() - enabled >= quota.WEEK / len(pool)
            account = pick_account.pick(accounts, args.size, current, exclude, self.settings, allow_unused)
        fits = self.fits(agent, account, args.size) if self.keep_current else agent == 'claude' or account is not None
        if not fits:
            self.say(f'No {agent} account fits a {args.size} task', f'没有 {agent} 账号适合 {args.size} 任务')
            if occupied:
                self.finish_notice(occupied)
            candidates = self.pool(active, accounts) if self.keep_current else accounts
            if (wait := pick_account._next_wait(candidates, args.size, exclude, self.settings)) is not None:
                self.say(f'Next 5h reset in {wait / quota.HOUR:.1f}h', f'下次 5 小时重置还有 {wait / quota.HOUR:.1f} 小时')
            return 3
        if account is not None and agent != 'claude':
            pick_account._credit_notice(account, now_ms(), self.zh)
        target = quota.selection_id(account['id']) if account else active
        worktree = args.worktree or 'new-child'
        flags = ['--name', args.name, '--base-branch', args.base or self.config['project']['integration_branch']] if args.name else []
        flags += ['--effort', model['effort']] if model.get('effort') else []
        with self.selected(agent, target, active):
            started = now_ms()
            receipt = self.launch('orchestration', 'worker-start', '--environment', 'local', '--timeout-ms', '180000',
                                  '--spec-file', str(args.spec),
                                  '--worktree', worktree, '--agent', agent, '--model', model['model'], *flags)
            if receipt.get('state') == 'failed':
                return self.launch_failed(receipt, agent, target, model['model'], start=True)
            selector = f'name:{args.name}' if args.name else worktree
            ctx = self.new_dispatch(receipt, account, dict(model, task=args.task, step=args.step, size=args.size,
                                                           account=target, worktree=selector, started=started, risk=args.risk))
            if agent != 'claude' and account and account['week'] and not account['week'][2]:
                self.state['enabled'][agent] = now_ms()
            self.save()
            print(ctx, self.workers[ctx]['worktree'], sep='\n')

    def new_dispatch(self, receipt, account, row):
        ctx = receipt['dispatchId']
        selector = worktree_selector(receipt.get('workspace')) or row['worktree']
        self.workers[ctx] = dict(row, chain=row.get('chain', ctx), baseline=account, at=now_ms(), worktree=selector)
        for notice in filter(None, (receipt.get('warning'), receipt.get('next'))):
            print(notice)
        return ctx

    def running(self):
        return {ctx: row for ctx, row in self.workers.items() if ctx not in self.metrics}

    def finish_notice(self, dispatches):
        ids = ', '.join(dispatches)
        self.say(f'Run finish for outstanding dispatches first ({ids})', f'请先对未收工的派工运行 finish（{ids}）')

    def resume(self, args):
        if (row := self.workers.get(args.dispatch)) is None:
            self.say('No worker record for that dispatch', '找不到该派工的 worker 记录')
            return 4
        ctx, row = next((k, v) for k, v in reversed(self.workers.items()) if v['chain'] == row['chain'])
        if self.limit(row['task'], row['step'], args.over_limit):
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
        blocked = busy if len(busy) >= self.limits['max_parallel_workers'] else [
            key for key, r in busy.items()
            if not self.keep_current and agent != 'claude' and (r['agent'], r['account']) == (agent, target)]
        if ctx in self.metrics and blocked:
            self.finish_notice(blocked)
            return 4
        active, accounts = self.read(agent, target)
        account = account_for(accounts, target)
        if not self.fits(agent, account, 'small'):
            self.say('Original account has insufficient or missing quota', '原账号额度不足或缺少读数')
            return 4
        prior = None if ctx in self.metrics else self.measure(ctx, row, account, 'returned', 0)
        if prior and self.limit(row['task'], row['step'], args.over_limit, prior):
            return 6
        subject = args.subject or (f'继续 {row["task"]}' if self.zh else f'Continue {row["task"]}')
        with self.selected(agent, target, active):
            sent_at = now_ms()
            receipt = self.launch('orchestration', 'send', '--to', f'dispatch:{ctx}', '--subject', subject,
                                  '--body-file', str(args.body), current=ctx if prior else None)
            if receipt.get('state') == 'failed':
                return self.launch_failed(receipt, agent, target, row['model'])
            new_ctx = receipt['dispatchId']
            if new_ctx == ctx and prior:
                row['at'] = sent_at
            else:
                self.new_dispatch(receipt, account, dict(row, started=sent_at))
                if prior:
                    self.append(prior)
            worker = self.workers[new_ctx]
            if agent == 'codex':
                worker.update(verify_from=sent_at, verify_resets=weekly_resets(accounts))
            self.save()
            print(new_ctx)
        if agent == 'codex':
            deadline = now_ms() + 40_000
            cwd = worktree_path(worker['worktree'])
            while not self.verify(worker, codex_records(cwd, sent_at), accounts):
                if (remaining := deadline - now_ms()) <= 0:
                    self.unverified()
                    break
                sleep(min(5, remaining / 1000))

    def unverified(self):
        self.say('Could not verify the Codex account from the session log yet.', '暂时无法从会话日志核对 Codex 账号。')

    def verify(self, row, records, accounts):
        reset = next((week['resets_at'] * 1000 for at, _, week, _ in records
                      if at >= row['verify_from'] and week.get('resets_at')), None)
        matches = {account for source in (row['verify_resets'], weekly_resets(accounts))
                   for account, expected in source.items() if reset and abs(expected - reset) <= 5000}
        if len(matches) != 1:
            return False
        found, target = matches.pop(), row['account']
        if found != target:
            self.say(f'Warning: Codex used the wrong account ({found[:8]}, expected {target[:8]})',
                     f'警告：Codex 用了其他账号（{found[:8]}，预期为 {target[:8]}）')
            row.update(wrong_account=True, account=found, baseline=None)
        else:
            self.say(f'Codex account verified ({target[:8]})', f'已核对 Codex 账号（{target[:8]}）')
        del row['verify_from'], row['verify_resets']
        self.save()
        return True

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
        # The first record per (task, step) is the initial delivery, not a fix round.
        model_rounds = sum(r['model'] == model for r in history[1:]) + bool(history)
        if not failed:
            self.say('All passed', '全部通过')
        elif result != 'progress' or model_rounds >= self.limits['max_fix_rounds']:
            self.say('Start the next model with the handoff', '用交接记录启动下一个模型')
        else:
            self.say('Return the failures to the same worker', '把失败用例退回给同一个 worker')
        return 0 if result == 'progress' else 5

    def measure(self, ctx, row, account, outcome, asked, records=()):
        before, started = row['baseline'], row.get('started', row['at'])
        if account and (account['updated_at'] or 0) < started:
            account = None
        (used_5h, short_reset), (used_weekly, week_reset) = (
            window_usage(records, index, before, account, key) for index, key in enumerate(('short', 'week'), 1))
        agent, size = row['agent'], row['size']
        plan = (account or before or {}).get('plan')
        estimate = used_5h
        if used_weekly is not None and not (short_reset or (before or {}).get('short')):
            coefficient = quota.weekly_coefficient(self.settings, agent, plan) or quota.DEFAULT_COEFFICIENT
            estimate = used_weekly * 100 / coefficient
        at = now_ms()
        rounds = max(0, sum((r['task'], r['step']) == (row['task'], row['step']) for r in self.rounds) - 1)
        return {**{key: row.get(key) for key in ('task', 'step', 'size', 'agent', 'model', 'effort', 'chain', 'risk')},
                'dispatch': ctx, 'at': at, 'started': started, 'ended': at, 'rounds': rounds,
                'account': row['account'][:8] if before or agent != 'claude' else None,
                'reset_5h': short_reset, 'reset_weekly': week_reset, 'cache_hit': records[-1][3] if records else None,
                'outcome': outcome, 'asked': asked, 'used_5h': used_5h, 'used_weekly': used_weekly,
                'quota_ratio': estimate / self.need(agent, account or before, size) if estimate is not None else None}

    def append(self, row):
        with self.metrics_path.open('a', encoding='utf-8') as out:
            print(json.dumps(row, ensure_ascii=False), file=out)
        self.metrics[row['dispatch']] = row

    def finish(self, args):
        if (row := self.workers.get(args.dispatch)) is None:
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
        records = (codex_records(worktree_path(row['worktree']), row.get('started', row['at']))
                   if row['agent'] == 'codex' else [])
        if 'verify_from' in row and not self.verify(row, records, accounts):
            self.unverified()
        account = account_for(accounts, row['account'])
        count = len(self.completed())
        recorded = self.measure(args.dispatch, row, account, args.outcome, args.asked, records)
        self.append(recorded)
        if args.outcome == 'passed' and recorded['quota_ratio'] is not None:
            plan = (account or row['baseline'] or {}).get('plan')
            quota.record_task(row['agent'], plan, row['size'],
                              recorded['quota_ratio'] * self.need(row['agent'], account or row['baseline'], row['size']),
                              self.settings['project'])
        short, week = ('-' if value is None else value for value in (recorded['used_5h'], recorded['used_weekly']))
        self.say(f'5h used {short}, weekly used {week}', f'5 小时用量 {short}，周用量 {week}')
        if (completed := len(self.completed())) > max(count, self.state.get('summary_at', 0)) and completed % 10 == 0:
            self.state['summary_at'] = completed
            self.save()
            self.say('Run dispatch.py summary', '请运行 dispatch.py summary')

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
            weekly = f'{sum(values):g}%' if None not in values else '-'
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
        implementations = [r for r in self.metrics.values() if r['step'] == 'implement' and root_task(r['task']) in recent]
        initial = {r['task']: r for r in reversed(implementations)}
        failed_implementation = {r['task'] for r in self.rounds if r['step'] == 'implement' and r['failed']}
        models = {}
        for task, r in initial.items():
            passed, total = models.get(r['model'], (0, 0))
            models[r['model']] = passed + (r['outcome'] == 'passed' and task not in failed_implementation), total + 1
        counts = ', '.join(f'{model} {passed}/{total}' for model, (passed, total) in sorted(models.items())) or '-'
        self.say(f'Implementation first-pass by model {counts}', f'实现步骤按模型统计一次通过 {counts}')


def weekly_resets(accounts):
    return {quota.selection_id(a['id']): reset for a in accounts if (reset := reset_at(a, 'week'))}


def window_usage(records, index, before, account, key):
    current = reset = reset_at(account, key) if account else None
    readings = [(r[0], r[index]) for r in records if isinstance(r[index].get('used_percent'), (int, float))]
    if readings:
        (_, first), (at, last) = readings[0], readings[-1]
        old, new = first.get('resets_at'), last.get('resets_at')
        reset = new * 1000 if new else reset
        if len(readings) > 1 and old and new:
            used = last['used_percent'] - first['used_percent']
            return (used if old == new and at < old * 1000 and used >= 0 else None), reset
    if not before or not account or not before[key] or not account[key] or (
            (account['updated_at'] or 0) <= (before['updated_at'] or 0)):
        return None, reset
    if (previous := reset_at(before, key)) and (
            not current or account['read_at'] >= previous or abs(current - previous) > quota.RESET_TOLERANCE):
        return None, reset
    if not previous and account['read_at'] - before['read_at'] >= before[key][1]:
        return None, reset
    used = before[key][0] - account[key][0]
    return (used if used >= 0 else None), reset


def worktree_path(selector):
    try:
        result = orca('worktree', 'show', '--worktree', selector, timeout=5)
        return Path(result.get('worktree', result)['path']).resolve()
    except (AttributeError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
        return None


def codex_records(cwd, started):
    if cwd is None:
        return []
    try:
        homes = [default_codex_home(), *codex_accounts().glob('*/home')]
        logs = {p.resolve() for home in homes for p in (home / 'sessions').rglob('rollout-*.jsonl')}
        sessions = [rows for p in logs if p.stat().st_mtime * 1000 >= started
                    if (rows := list(log_entries(p, cwd, started, now_ms())))]
        return sessions[0] if len(sessions) == 1 else []
    except OSError:
        return []


def log_entries(path, cwd, started, ended):
    log_cwd = None
    with path.open(encoding='utf-8', errors='replace') as log:
        for line in log:
            try:
                row = json.loads(line)
                payload = row.get('payload', {})
                if row.get('type') in ('session_meta', 'turn_context') and payload.get('cwd'):
                    log_cwd = Path(payload['cwd']).resolve()
                if log_cwd == cwd and row.get('type') == 'event_msg' and payload.get('type') == 'token_count':
                    at = round(datetime.fromisoformat(row['timestamp']).timestamp() * 1000)
                    if started <= at <= ended:
                        rate = payload.get('rate_limits') or {}
                        tokens = (payload.get('info') or {}).get('last_token_usage') or {}
                        cached, total = tokens.get('cached_input_tokens'), tokens.get('input_tokens')
                        cache_hit = cached / total if type(cached) is type(total) is int and 0 <= cached <= total and total else None
                        windows = {w.get('window_minutes', minutes): w for key, minutes in (('primary', 300), ('secondary', 10080))
                                   if (w := rate.get(key)) and isinstance(w.get('resets_at'), (int, float))}
                        yield at, windows.get(300, {}), windows.get(10080, {}), cache_hit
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
        for flag in ('--task', '--step'):
            command.add_argument(flag, required=True)
    for command in (resume, finish):
        command.add_argument('--dispatch', required=True)
    for command in (start, resume):
        command.add_argument('--over-limit', action='store_true')
    start.add_argument('--size', choices=quota.DEFAULT_TASK_PERCENT, required=True)
    start.add_argument('--spec', type=Path, required=True)
    for flag in ('--risk', '--next-model'):
        start.add_argument(flag, action='store_true')
    for flag in ('--current', '--base'):
        start.add_argument(flag)
    worktree = start.add_mutually_exclusive_group(required=True)
    for flag in ('--name', '--worktree'):
        worktree.add_argument(flag)
    resume.add_argument('--body', type=Path, required=True)
    resume.add_argument('--subject')
    compare.add_argument('--failed', type=Path, required=True)
    compare.add_argument('--not-run', type=Path)
    finish.add_argument('--outcome', choices=OUTCOMES, required=True)
    finish.add_argument('--asked', type=int, default=0, choices=range(0, sys.maxsize), metavar='N')
    return parser.parse_args()


def main():
    args = parse_args()
    adjacent = Path(__file__).resolve().with_name('config.toml')
    path = adjacent if adjacent.exists() else Path.cwd() / '.coordination/config.toml'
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
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        prefix = '派工出错' if config.get('language') == 'zh' else 'Dispatch error'
        print(f'{prefix}: {error}', file=sys.stderr)
        return 2

if __name__ == '__main__':
    sys.exit(main())
