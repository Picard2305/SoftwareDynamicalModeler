from hashlib import sha256
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def cli(*args, check=True):
    result = subprocess.run(
        [sys.executable, '-B', '-m', *map(str, args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if check:
        assert result.returncode == 0, result.stdout + result.stderr
    return result


def evaluator(db, *args):
    return json.loads(cli('evaluator', '--db', db, *args).stdout)


def test_both_project_clis_and_evaluator_demo_run_from_repository_root(tmp_path):
    assert '--input-csv' in cli('sdmodeler', 'run', '--help').stdout
    assert 'profile-audit' in cli('evaluator', '--help').stdout
    output = tmp_path / 'evaluator run'
    cli('pilot.profile_demo', '--out', output)
    summary = json.loads((output / 'summary.json').read_text(encoding='utf-8'))
    db = output / 'runs.sqlite'
    audit = evaluator(db, 'profile-audit', output / 'oracle.json')
    assert audit['count'] == audit['agreement'] == 18
    assert audit['false_passes'] == 0 and summary['paging_enabled'] is False
    run_id = audit['cases'][0]['run_id']
    final = evaluator(db, 'inspect', run_id)['results']['final']
    assert evaluator(db, 'replay', run_id, 'final') == final


def test_git_preserves_frozen_evaluator_artifact_bytes():
    provenance = ROOT / 'docs/evaluator/import-provenance.json'
    fingerprints = json.loads(provenance.read_text(encoding='utf-8'))['source_sha256_by_destination_path']
    evidence = {path: fingerprint for path, fingerprint in fingerprints.items()
                if path.startswith(('captures/', 'docs/evaluator/evidence/'))}
    assert evidence
    for path, fingerprint in evidence.items():
        tracked = subprocess.check_output(['git', 'cat-file', 'blob', f':{path}'], cwd=ROOT)
        assert sha256(tracked).hexdigest() == fingerprint, path
        assert sha256((ROOT/path).read_bytes()).hexdigest() == fingerprint, path
