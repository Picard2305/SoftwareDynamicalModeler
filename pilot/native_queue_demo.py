"""Run a synthetic local queue app and evaluate it without live delivery."""

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from evaluator.scheduler import Scheduler
from evaluator.store import RunStore
from experiments.queueing_demo.app import QueueingApp
from pilot.native_queue import materialize, save_json


def submit(app, job_id):
    body = {'run_id': app.run_id, 'job_id': job_id, 'job_type': 'cpu',
            'submitted_at': datetime.now(UTC).isoformat()}
    request = Request(f'{app.base_url}/jobs', data=json.dumps(body).encode(),
                      headers={'Content-Type': 'application/json'})
    offered_ns, offered_monotonic_ns = time.time_ns(), time.monotonic_ns()
    with urlopen(request, timeout=5) as response:
        status = response.status
    observed_monotonic_ns, observed_ns = time.monotonic_ns(), time.time_ns()
    return {'job_id': job_id, 'attempt': 1, 'http_status': status, 'offered_ns': offered_ns,
            'observed_ns': observed_ns, 'offered_monotonic_ns': offered_monotonic_ns,
            'observed_monotonic_ns': observed_monotonic_ns}


def process(job):
    if job['job_id'] == 'worker-fault':
        raise RuntimeError('Expected synthetic worker fault')


def run(output):
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    app = QueueingApp(port=0, output_dir=output/'queue-app',
                      run_id=f'synthetic-native-{uuid4().hex}', processor=process)
    app.start()
    try:
        start = time.time_ns()
        attempts = [submit(app, job_id) for job_id in ('worker-success', 'worker-fault')]
    finally:
        app.stop()
    caller = output/'caller.json'
    save_json(caller, {'schema': 1, 'run_id': app.run_id, 'window_start_ns': start,
                      'window_ms': 5000, 'attempts': attempts})
    derived = output/'evaluation'
    capture = materialize(output/'queue-app', caller, derived, 3000, 3000, 5000)
    manifest = json.loads((derived/'manifest.json').read_text(encoding='utf-8'))
    for window in manifest['windows']:
        window['source'] = str(derived/window['source'])
    store = RunStore(derived/'runs.sqlite')
    [run_id] = store.register(manifest)
    scheduler = Scheduler(store, clock=lambda: capture['complete_through_ns'])
    scheduler.tick()
    measurements = scheduler.replay(run_id, 'final')['measurements']
    summary = {'run_id': run_id, 'paging_enabled': False, **measurements}
    save_json(output/'summary.json', summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    print(json.dumps(run(parser.parse_args().out), sort_keys=True))


if __name__ == '__main__':
    main()
