"""Server-rendered operator views."""

from datetime import datetime, timezone
from html import escape
import json
from urllib.parse import urlencode


STYLE = '''
:root { color-scheme: light; font: 16px system-ui; color:#152a35; background:#f2f5f3 }
* { box-sizing:border-box } body { margin:0 } header { background:#15393b; color:white;
padding:1rem max(1.25rem,calc((100% - 72rem)/2)); display:flex; gap:1.5rem; align-items:center }
header strong { margin-right:auto } header a { color:#dbf3e9; white-space:nowrap }
main { max-width:74rem; margin:auto; padding:2rem 1.25rem 4rem } h1 { font-size:2rem; margin:.1rem 0 1.5rem }
a { color:#075b60 } label { display:grid; gap:.3rem; font-size:.9rem } input,button { font:inherit;
padding:.45rem .6rem; border:1px solid #a2b6b2; border-radius:.35rem } button { color:white;
background:#235d5b; cursor:pointer } form { display:flex; gap:.8rem; align-items:end; flex-wrap:wrap;
margin-bottom:1.5rem } .panel { overflow:auto; background:#fff; border:1px solid #c9d7d2;
border-radius:.65rem; margin-bottom:1rem; padding:1rem } table { width:100%; border-collapse:collapse }
tbody tr:nth-child(even) { background:#f6f9f7 } td,th { text-align:left; padding:.7rem;
border-bottom:1px solid #dbe5e0; vertical-align:top } th { color:#365953; font-size:.87rem }
.pill { display:inline-block; border-radius:.35rem; background:#e8f0ed; padding:.15rem .45rem }
.fail,.insufficient { background:#f9e6d8 } .pass,.verified { background:#dbf0e3 }
.columns { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,18rem),1fr)); gap:1rem }
dt { font-weight:600 } dd { margin:0 0 .65rem } code { overflow-wrap:anywhere }
a:focus-visible,input:focus-visible,button:focus-visible { outline:3px solid #745ab1; outline-offset:2px }
'''


def text(value):
    return escape('Unknown' if value is None else str(value))


def label(value):
    return text(value.replace('_', ' ').capitalize()) if value else 'Pending'


def timestamp(ns):
    seconds, fraction = divmod(ns, 1_000_000_000)
    try:
        return datetime.fromtimestamp(seconds, timezone.utc).strftime('%Y-%m-%d %H:%M:%S') + f'.{fraction:09d} UTC'
    except (ValueError, OSError, OverflowError):
        return f'{ns} Unix ns'


def page(title, content):
    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>{text(title)} · Evaluator</title>
    <style>{STYLE}</style><header><strong>Telemetry evaluator</strong><a href="/">Run history</a>
    <a href="/comparisons">Deployments</a><a href="/alerts">Alerts</a></header>
    <main><h1>{text(title)}</h1>{content}</main></html>'''


def form(params, fields, action='/', caption='Filter'):
    inputs = ''.join(f'<label>{text(title)}<input name="{name}" value="{text(params.get(name, ""))}"></label>'
                     for name, title in fields)
    return f'<form action="{action}">{inputs}<button>{caption}</button></form>'


def history(params, listing):
    rows = []
    for row in listing['items']:
        revision = row['latest'] or {}
        quality = revision.get('quality', {})
        run_id = text(row['run_id'])
        rows.append(f'''<tr><td><a href="/runs/{run_id}">{text(row['rule'])} · {text(row['scenario'])}</a>
            <br>{text(' · '.join(f'{k}={v}' for k, v in row['scope'].items()))}</td>
            <td>{timestamp(row['start_ns'])}<br>{timestamp(row['end_ns'])}</td>
            <td><span class="pill {text(revision.get('verdict',''))}">{label(revision.get('verdict'))}</span></td>
            <td>{label(quality.get('status'))}</td><td>{label(revision.get('finality'))}</td>
            <td>{label(row['final_state'])}</td></tr>''')
    table = '''<table><thead><tr><th>Rule and scope</th><th>Event-time window</th><th>Verdict</th>
        <th>Telemetry</th><th>Finality</th><th>Final execution</th></tr></thead><tbody>'''
    filters = form(params, (('rule', 'Rule'), ('scope', 'Scope JSON'), ('verdict', 'Verdict'),
                            ('finality', 'Finality'), ('start_ns', 'From Unix ns'), ('end_ns', 'To Unix ns')))
    next_page = ''
    if listing['next']:
        next_page = f'<a href="/?{text(urlencode({**params, "after": listing["next"]}))}">Next page</a>'
    body = table + ''.join(rows) + '</tbody></table>' if rows else '<p>No runs match these filters.</p>'
    return page('Run history', filters + f'<section class="panel">{body}</section>' + next_page)


def definition_list(rows):
    return '<dl>' + ''.join(f'<dt>{text(key)}</dt><dd>{text(value)}</dd>' for key, value in rows) + '</dl>'


def run_detail(run, revisions):
    sections = []
    for slot in ('provisional', 'final'):
        result = revisions.get(slot)
        job = run['jobs'].get(slot, {})
        fields = [('Execution', label(job.get('state'))), ('Attempts', len(job.get('attempts', [])))]
        evidence = ''
        if result:
            fields += [('Verdict', label(result['verdict'])), ('Telemetry quality', label(result['quality']['status'])),
                       ('Quality reasons', ' · '.join(result['quality']['reasons']) or 'None'),
                       ('Rule version', result['rule_version']), ('Evaluator build', result['evaluator_build']),
                       ('Evidence cutoff', timestamp(result['cutoff_ns'])),
                       ('Eligible', result['eligible']), ('Observed', result['observed']),
                       ('Covered', result['covered']),
                       ('Coverage (%)', result['coverage_percent'])]
            fields.extend((label(name), value) for name, value in result['measurements'].items())
            links = ''.join(f'<li><a href="{text(ref["href"])}?view=html">{text(ref["kind"])} {ref["index"]}</a>'
                            f' <span class="pill">{text(ref["role"])}</span></li>' for ref in result['evidence'])
            evidence = f'<h3>Supporting evidence</h3><ul>{links}</ul>' if links else '<p>No usable evidence links.</p>'
            if result['next_evidence']:
                evidence += f'<a href="{text(result["next_evidence"])}">More evidence</a>'
        sections.append(f'<section class="panel"><h2>{slot.capitalize()}</h2>{definition_list(fields)}{evidence}</section>')
    return page(f'{run["rule"]} · {run["scenario"]}',
                f'<p><code>{text(run["run_id"])}</code></p><p>{timestamp(run["start_ns"])} to '
                f'{timestamp(run["end_ns"])}</p><div class="columns">{"".join(sections)}</div>')


def comparison(params, result=None):
    fields = (('baseline', 'Baseline deployment'), ('baseline_start_ns', 'Baseline from Unix ns'),
              ('baseline_end_ns', 'Baseline to Unix ns'), ('candidate', 'Candidate deployment'),
              ('candidate_start_ns', 'Candidate from Unix ns'), ('candidate_end_ns', 'Candidate to Unix ns'), ('rule', 'Rule'))
    populated = {f'{side}_{bound}_ns': params.get(f'{side}_{bound}_ns') or params.get(f'{bound}_ns', '')
                 for side in ('baseline', 'candidate') for bound in ('start', 'end')}
    content = form({**params, **populated}, fields, '/comparisons', 'Compare')
    if result:
        issues = ''.join(f'<li>{text(issue.capitalize())}</li>' for issue in result['issues'])
        panels = []
        for kind in ('baseline', 'candidate'):
            group = result[kind]
            columns = [('Selection start', timestamp(group['start_ns'])), ('Selection end', timestamp(group['end_ns'])),
                       ('Window-seconds', group['window_seconds']), ('Intersecting windows', group['windows']),
                       ('Window-seconds without final results', group['missing_window_seconds']),
                       ('Eligible', group['eligible']), ('Observed', group['observed']), ('Covered', group['covered']),
                       ('Coverage (%)', group['coverage_percent']),
                       ('Windows with unknown eligible counts', group['unknown_eligible_windows']),
                       ('Expected eligible with missing inventory', group['expected_eligible_with_missing_inventory']),
                       ('Rules', ', '.join(group['rules']) or 'Unknown')]
            traffic = []
            for name, item in group['traffic_mix'].items():
                share = f'{item["share"]:.1%}' if item['share'] is not None else 'Unknown share'
                traffic.append(f'<li>{text(name)} · {item["eligible"]} eligible · {share}</li>')
            panels.append(f'<section class="panel"><h2>{kind.capitalize()} · {text(group["deployment"])}</h2>'
                          f'{definition_list(columns)}<h3>Traffic mix</h3><ul>{"".join(traffic)}</ul></section>')
        content += (f'<ul>{issues}</ul>' if issues else '') + f'<div class="columns">{"".join(panels)}</div>'
    return page('Deployment comparison', content)


def evidence_detail(evidence):
    return page('Evidence', f'<section class="panel"><pre>{text(json.dumps(evidence, indent=2))}</pre></section>')


def alerts(history):
    rows = []
    for transition in history['transitions']:
        rows.append(f'''<tr><td><a href="/runs/{text(transition['run_id'])}">{text(transition['rule'])}</a></td>
            <td>{label(transition['kind'])}</td><td>{label(transition['state'])}</td>
            <td>{text(transition.get('owner'))} · {text(transition.get('group'))}</td>
            <td>{label(transition['delivery_state'])}</td><td>{len(transition['attempts'])}</td></tr>''')
    table = '''<table><thead><tr><th>Rule</th><th>Alert kind</th><th>State</th><th>Owner and group</th>
        <th>Delivery</th><th>Attempts</th></tr></thead><tbody>'''
    next_page = f'<a href="/alerts?after={history["next"]}">Next page</a>' if history['next'] else ''
    blocked = ''.join(f'<li><a href="/runs/{text(item["run_id"])}">{text(item["rule"])}</a> · '
                      f'{label(item["state"])}</li>' for item in history['blocked'])
    pending = f'<section class="panel"><h2>Awaiting earlier final results</h2><ul>{blocked}</ul></section>' if blocked else ''
    content = table + ''.join(rows) + '</tbody></table>' if rows else '<p>No alert transitions recorded.</p>'
    return page('Alert transitions', f'<section class="panel">{content}</section>{next_page}{pending}')
