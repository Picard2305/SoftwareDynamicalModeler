"""Generate a report from the local sales database without modifying it."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3


def report_body(path):
    source = Path(path).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(source, uri=True)) as database:
        return render_report(database)


def render_report(database):
    rows = database.execute(
        'SELECT region, SUM(cents) FROM sales GROUP BY region ORDER BY region'
    ).fetchall()
    report = {'regions': dict(rows), 'total_cents': sum(cents for _, cents in rows)}
    return json.dumps(report, separators=(',', ':'), sort_keys=True).encode('utf-8')
