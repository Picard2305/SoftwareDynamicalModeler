"""Local commands and service entry point for scheduled pilot evaluations."""

import argparse
import json
import os
from pathlib import Path
from functools import partial
import threading
import time

from evaluator.operator import make_server
from evaluator.access import AccessPolicy, SourcePolicy
from evaluator.inputs import read_snapshot
from evaluator.lifecycle import Lifecycle
from evaluator.operations import Operations
from evaluator.notifications import KINDS, Notifications, TestInbox
from evaluator.rules import Rollouts
from evaluator.scheduler import Scheduler
from evaluator.scorecard import audit
from evaluator.store import RunStore


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument('--db', required=True, type=Path)
    root.add_argument('--access-policy', type=Path)
    commands = root.add_subparsers(dest='command', required=True)
    commands.add_parser('register').add_argument('manifest', type=Path)
    commands.add_parser('inspect').add_argument('run_id', nargs='?')
    commands.add_parser('profile-audit').add_argument('oracle', type=Path)
    status = commands.add_parser('status')
    status.add_argument('--now-ns', type=int)
    status.add_argument('--stale-after-ms', type=int, default=60_000)
    purge = commands.add_parser('purge')
    purge.add_argument('--before-ns', type=int, required=True)
    purge.add_argument('--operator', required=True)
    purge.add_argument('--dry-run', action='store_true')
    purge.add_argument('--managed-root', type=Path)
    purge.add_argument('--test-inbox', type=Path)
    maintain = commands.add_parser('maintain')
    maintain.add_argument('--operator', required=True)
    maintain.add_argument('--managed-root', type=Path)
    maintain.add_argument('--backup-root', type=Path)
    maintain.add_argument('--test-inbox', type=Path)
    backup = commands.add_parser('backup')
    backup.add_argument('destination', type=Path)
    backup.add_argument('--operator', required=True)
    restore = commands.add_parser('restore')
    restore.add_argument('source', type=Path)
    restore.add_argument('destination', type=Path)
    restore.add_argument('--operator', required=True)
    config = commands.add_parser('config')
    config.add_argument('action', choices=('activate', 'rollback', 'show'))
    config.add_argument('version', nargs='?')
    config.add_argument('--file', type=Path)
    config.add_argument('--operator')
    audit_history = commands.add_parser('audit-history')
    audit_history.add_argument('--after', type=int, default=0)
    audit_history.add_argument('--limit', type=int, default=100)
    for name in ('replay', 'retry'):
        command = commands.add_parser(name)
        command.add_argument('run_id')
        command.add_argument('slot', choices=('provisional', 'final'))
    tick = commands.add_parser('tick')
    tick.add_argument('--limit', type=int, default=32)
    for command in (tick, commands.choices['retry']):
        command.add_argument('--now-ns', type=int)
    stage = commands.add_parser('stage')
    stage.add_argument('rule')
    stage.add_argument('version')
    stage.add_argument('definition', type=Path)
    activation = commands.add_parser('activate')
    activation.add_argument('rule')
    activation.add_argument('version')
    activation.add_argument('scope', type=json.loads)
    activation.add_argument('effective_ns', type=int)
    activation.add_argument('--operator', required=True)
    activation.add_argument('--now-ns', type=int)
    listing = commands.add_parser('rollouts')
    listing.add_argument('rule')
    listing.add_argument('scope', type=json.loads)
    preview = commands.add_parser('preview')
    preview.add_argument('run_id')
    preview.add_argument('slot', choices=('provisional', 'final'))
    preview.add_argument('version')
    route = commands.add_parser('route')
    route.add_argument('rule')
    route.add_argument('scope', type=json.loads)
    route.add_argument('kind', choices=KINDS)
    for field in ('owner', 'group', 'destination'):
        route.add_argument(f'--{field}', required=True)
    route.add_argument('--suppress-from-ns', type=int)
    route.add_argument('--suppress-until-ns', type=int)
    alerts = commands.add_parser('alerts')
    alerts.add_argument('--after', type=int, default=0)
    alerts.add_argument('--limit', type=int, default=100)
    for name in ('dispatch', 'receipts'):
        commands.add_parser(name).add_argument('--inbox', type=Path, required=True)
    delivery = commands.choices['dispatch']
    delivery.add_argument('--now-ns', type=int)
    delivery.add_argument('--limit', type=int, default=32)
    retry_delivery = commands.add_parser('retry-delivery')
    retry_delivery.add_argument('transition_id')
    retry_delivery.add_argument('--now-ns', type=int)
    service = commands.add_parser('serve')
    service.add_argument('--port', type=int, default=8765)
    service.add_argument('--test-inbox', type=Path)
    return root


def dispatch(args, store):
    policy = None
    source_policy = None
    if args.access_policy is not None:
        settings = json.loads(args.access_policy.read_text(encoding='utf-8'))
        policy = AccessPolicy(settings['actors'], secrets=os.environ)
        source_policy = SourcePolicy(settings['sources'])
        if args.command not in ('serve', 'tick'):
            credential = os.environ.get('EVALUATOR_MAINTENANCE_AUTHORIZATION', '').encode()
            actor = policy.authenticate(credential)
            if actor is None or not actor.allows('administrator') or actor.scopes is not None:
                raise ValueError('Explicit deployment maintenance authorization is required')
            if getattr(args, 'operator', None) not in (None, actor.name):
                raise ValueError('Operator must match the authenticated maintenance actor')
            store.actor = actor.name
    if args.command == 'register':
        manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
        for window in manifest['windows']:
            window['source'] = str(args.manifest.parent / window['source'])
            if source_policy:
                source_policy.resolve(window['source'], window['scope'])
        return store.register(manifest)
    if args.command == 'inspect':
        return store.inspect(args.run_id)
    if args.command == 'profile-audit':
        return audit(store, json.loads(args.oracle.read_text(encoding='utf-8'))['cases'])
    fixed_time = getattr(args, 'now_ns', None)
    clock = time.time_ns if fixed_time is None else lambda: fixed_time
    if not 0 < clock() < 2**63 - 120_000_000_000:
        raise ValueError('Clock is outside supported UTC nanoseconds range')
    scheduler = Scheduler(store, clock=clock, reader=partial(read_snapshot, source_policy=source_policy))
    lifecycle = Lifecycle(store, clock=clock)
    if args.command == 'status':
        return Operations(store).status(clock(), stale_ns=args.stale_after_ms * 1_000_000)
    if args.command == 'purge':
        return lifecycle.purge(args.before_ns, args.operator, dry_run=args.dry_run,
                               managed_root=args.managed_root, inbox=args.test_inbox)
    if args.command == 'maintain':
        return lifecycle.maintain(args.operator, managed_root=args.managed_root,
                                  backup_root=args.backup_root, inbox=args.test_inbox)
    if args.command == 'backup':
        return lifecycle.backup(args.destination, args.operator)
    if args.command == 'restore':
        return lifecycle.restore(args.source, args.destination, args.operator)
    if args.command == 'audit-history':
        return lifecycle.history(args.after, args.limit)
    if args.command == 'config':
        if args.action == 'show':
            return lifecycle.config()
        if not args.version or not args.operator or (args.action == 'activate') != bool(args.file):
            raise ValueError('Configuration update requires an operator, version and matching policy input')
        definition = json.loads(args.file.read_text(encoding='utf-8')) if args.file else None
        return lifecycle.activate(args.version, args.operator, definition)
    if args.command == 'tick':
        return scheduler.tick(limit=args.limit)
    if args.command == 'retry':
        store.retry(args.run_id, args.slot, clock())
        return {'retried': args.slot}
    if args.command == 'replay':
        return scheduler.replay(args.run_id, args.slot)
    rollouts = Rollouts(store)
    if args.command == 'stage':
        rollouts.stage(args.rule, args.version, json.loads(args.definition.read_text(encoding='utf-8')))
        return {'staged': args.version}
    if args.command == 'activate':
        rollouts.activate(args.rule, args.version, args.scope, args.effective_ns, clock(), args.operator)
        return {'activated': args.version, 'effective_ns': args.effective_ns}
    if args.command == 'rollouts':
        return rollouts.list(args.rule, args.scope)
    if args.command == 'preview':
        return rollouts.preview(scheduler, args.run_id, args.slot, args.version)
    notifications = Notifications(store, clock=clock)
    if args.command == 'serve':
        return serve(args, store, scheduler, notifications, policy=policy)
    return notification_command(args, notifications)


def local_inbox(store_path, inbox_path):
    if store_path.resolve() == inbox_path.resolve():
        raise ValueError('The test inbox requires a separate database')
    return TestInbox(inbox_path)


def notification_command(args, notifications):
    if args.command == 'route':
        notifications.route(args.rule, args.scope, args.kind, args.owner, args.group, args.destination,
                            args.suppress_from_ns, args.suppress_until_ns)
        return {'configured': args.kind}
    if args.command == 'alerts':
        return notifications.history(after=args.after, limit=args.limit)
    if args.command == 'retry-delivery':
        notifications.retry(args.transition_id)
        return {'retried': args.transition_id}
    inbox = local_inbox(args.db, args.inbox)
    if args.command == 'receipts':
        return inbox.receipts()
    current = Lifecycle(notifications.store).config()
    if current is not None and current['policy']['delivery'] != 'test':
        return {'disabled': True}
    return notifications.dispatch(inbox, limit=args.limit)


def serve(args, store, scheduler, notifications, *, policy=None):
    inbox = local_inbox(args.db, args.test_inbox) if args.test_inbox else None
    with make_server(store, os.environ.get('EVALUATOR_OPERATOR_PASSWORD'), port=args.port, policy=policy) as http:
        worker = threading.Thread(target=http.serve_forever, kwargs={'poll_interval': .1})
        worker.start()
        try:
            while True:
                scheduler.tick()
                current = Lifecycle(store).config() if inbox is not None else None
                if inbox is not None and (current is None or current['policy']['delivery'] == 'test'):
                    notifications.dispatch(inbox)
                time.sleep(.25)
        finally:
            http.shutdown()
            worker.join()


def main():
    root = parser()
    args = root.parse_args()
    try:
        result = dispatch(args, RunStore(args.db))
    except (OSError, ValueError, KeyError, TypeError) as error:
        root.exit(1, f'{error}\n')
    except KeyboardInterrupt:
        return
    print(json.dumps(result, sort_keys=True))
    if args.command == 'profile-audit' and not result['passes']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
