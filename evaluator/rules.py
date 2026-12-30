"""Stage rules and manage their effective window-time activation history."""

import json
import time

from pilot.evaluate import MS

from evaluator.inputs import digest, evaluate_snapshot, final_frontier, scenario_for, workload_for
from evaluator.operations import audit_entry
from evaluator.store import active_rule, checked_name, scope_key, store_definition


class Rollouts:
    def __init__(self, store):
        self.store = store

    def stage(self, rule, version, definition):
        entry = {'rule': rule, 'version': version, 'definition': definition}
        with self.store.transaction() as db:
            store_definition(db, entry)
            actor = self.store.actor
            if actor:
                audit_entry(db, actor, 'stage_rule', rule, 'committed', time.time_ns())

    def list(self, rule, scope):
        with self.store.transaction(write=False) as db:
            rows = db.execute('''
                SELECT version, effective_ns, recorded_ns, operator
                FROM activations
                WHERE rule=? AND scope=?
                ORDER BY effective_ns
            ''', (rule, scope_key(scope)))
            return [dict(row) for row in rows]

    def activate(self, rule, version, scope, effective, now, operator):
        rule_scope = rule, scope_key(scope)
        checked_name(operator)
        with self.store.transaction() as db:
            definition = self._load_staged_definition(db, rule, version)
            if self._check_existing_activation(db, rule_scope, effective, version):
                return
            if not now < effective < 2**63:
                raise ValueError('Activation requires an explicit future window boundary')
            _, current = active_rule(db, *rule_scope, effective)
            if workload_for(current) != workload_for(definition):
                raise ValueError('A rollout cannot change workload type')
            self._check_activation_windows(db, rule_scope, effective, version, definition)
            db.execute('INSERT INTO activations VALUES (?, ?, ?, ?, ?, ?)',
                       (*rule_scope, effective, version, now, operator))
            audit_entry(db, operator, 'activate_rule', rule, 'committed', now)

    def preview(self, scheduler, run_id, slot, version):
        """Evaluate a staged rule against a verified snapshot without publishing."""
        scheduler.replay(run_id, slot)
        claim = self.store.revision(run_id, slot)
        with self.store.transaction(write=False) as db:
            definition = self._load_staged_definition(db, claim['rule'], version)

        if workload_for(definition) != workload_for(claim['definition']):
            raise ValueError('Preview requires a compatible workload type')
        final_as_of_ns = self._validated_window_frontier(definition, claim)
        pinned_as_of_ns = claim['as_of_ns']
        preview_as_of_ns = final_as_of_ns if slot == 'final' else pinned_as_of_ns
        if preview_as_of_ns > pinned_as_of_ns:
            raise ValueError('Pinned snapshot does not reach the staged rule frontier')

        pinned_snapshot = claim['snapshot']
        preview_snapshot = {
            **pinned_snapshot,
            'as_of_ns': preview_as_of_ns,
            'records': [record for record in pinned_snapshot['records']
                        if record['received_ns'] <= preview_as_of_ns],
        }
        preview_claim = {
            **claim,
            'definition': definition,
            'rule_version': version,
            'rule_digest': digest(definition),
            'as_of_ns': preview_as_of_ns,
        }
        return evaluate_snapshot(preview_claim, preview_snapshot)

    @staticmethod
    def _check_existing_activation(db, rule_scope, effective, version):
        prior = db.execute('SELECT version FROM activations WHERE rule=? AND scope=? AND effective_ns=?',
                           (*rule_scope, effective)).fetchone()
        if prior is None:
            return False
        if prior['version'] != version:
            raise ValueError('An activation already exists at that boundary')
        return True

    def _check_activation_windows(self, db, rule_scope, effective, version, definition):
        windows = db.execute('SELECT * FROM runs WHERE rule=? AND scope=?', rule_scope).fetchall()
        matches_boundary = any(effective in (window['start_ns'], window['end_ns']) for window in windows)
        splits_window = any(window['start_ns'] < effective < window['end_ns'] for window in windows)
        if not matches_boundary or splits_window:
            raise ValueError('Activation must align with a registered window boundary')

        next_activation = db.execute('''SELECT MIN(effective_ns) FROM activations
            WHERE rule=? AND scope=? AND effective_ns>?''', (*rule_scope, effective)).fetchone()[0]
        for window in windows:
            start = window['start_ns']
            if start < effective or (next_activation is not None and start >= next_activation):
                continue
            pin = db.execute('SELECT rule_version FROM jobs WHERE run_id=? LIMIT 1',
                             (window['run_id'],)).fetchone()
            if pin is not None and pin['rule_version'] != version:
                raise ValueError('Activation would change a pinned window')
            self._validated_window_frontier(definition, window)

    @staticmethod
    def _load_staged_definition(db, rule, version):
        row = db.execute('SELECT definition FROM rules WHERE rule=? AND version=?', (rule, version)).fetchone()
        if row is None:
            raise ValueError('Unknown staged rule version')
        return json.loads(row['definition'])

    @staticmethod
    def _validated_window_frontier(definition, window):
        scenario = scenario_for(definition, window['scenario'])
        end_ns = window['end_ns']
        width_ns = end_ns - window['start_ns']
        if width_ns != definition['window_ms'] * MS:
            raise ValueError('Staged rule is incompatible with the scheduled window width')
        frontier_ns = final_frontier(definition, scenario, end_ns)
        if frontier_ns >= 2**63:
            raise ValueError('Evaluation frontier exceeds supported time range')
        return frontier_ns
