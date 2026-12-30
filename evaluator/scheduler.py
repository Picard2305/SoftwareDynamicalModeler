"""Run bounded scheduling passes and replay committed revisions."""

import time

from google.protobuf.json_format import ParseError
from google.protobuf.message import DecodeError

from evaluator.inputs import digest, evaluate_snapshot, read_snapshot


class Scheduler:
    def __init__(self, store, *, clock=time.time_ns, reader=read_snapshot, before_publish=None):
        self.store = store
        self.clock = clock
        self.reader = reader
        self.before_publish = before_publish

    def tick(self, *, limit=32):
        if not 1 <= limit <= 1024:
            raise ValueError('Tick limit must be between 1 and 1024')
        stats = {'claimed': 0, 'published': 0, 'failed': 0}
        for _ in range(limit):
            claim = self.store.claim(self.clock(), lease_ns=30_000_000_000)
            if claim is None:
                break
            stats['claimed'] += 1
            category = 'query'
            try:
                snapshot = claim['snapshot']
                if snapshot is None:
                    snapshot = self.reader(claim)
                    if not self.store.pin(claim, self.clock(), snapshot):
                        continue
                category = 'rule'
                result = evaluate_snapshot(claim, snapshot)
            except (OSError, ValueError, KeyError, TypeError, IndexError, ParseError, DecodeError) as error:
                self.store.fail(claim, self.clock(), error, category=category)
                stats['failed'] += 1
                continue
            if self.before_publish:
                self.before_publish(claim)
            if self.store.publish(claim, self.clock(), result):
                stats['published'] += 1
        return stats

    def replay(self, run_id, slot):
        stored = self.store.inspect(run_id)['results'].get(slot)
        if stored is None:
            raise ValueError('No published result to replay')
        claim = self.store.revision(run_id, slot)
        snapshot = claim['snapshot']
        if digest(snapshot) != stored['snapshot_digest'] or digest(claim['definition']) != stored['rule_digest']:
            raise ValueError('Pinned input or rule digest does not match the published result')
        replayed = evaluate_snapshot(claim, snapshot)
        if replayed != stored:
            raise ValueError('Replay differs from the published result')
        return replayed
