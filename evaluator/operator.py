"""Authenticated loopback HTTP reads against the evaluator store."""

import base64
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import time
from urllib.parse import parse_qsl, urlsplit

from evaluator import dashboard
from evaluator.notifications import Notifications
from evaluator.operator_queries import OperatorQueries
from evaluator.operations import Operations, audit_entry


RUN_ID = '[0-9a-f]{64}'


class OperatorHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        credential = self.headers.get('Authorization', '').encode('utf-8')
        policy = self.server.policy
        self.principal = policy.authenticate(credential) if policy is not None else None
        if ((policy is not None and self.principal is None)
                or (policy is None and not hmac.compare_digest(credential, self.server.credential))):
            self.respond(401, {'error': 'Operator authentication required'}, challenge=True)
            return
        try:
            url = urlsplit(self.path)
            params = dict(parse_qsl(url.query, max_num_fields=24, keep_blank_values=True))
            self.respond(200, self.route(url.path, params))
        except LookupError as error:
            self.respond(404, {'error': str(error)})
        except (ValueError, TypeError) as error:
            self.respond(400, {'error': str(error)})

    def route(self, path, params):
        principal = self.principal
        scopes = principal.scopes if principal else None
        evidence_allowed = principal is None or principal.allows('evidence')
        query = OperatorQueries(self.server.store, scopes=scopes, evidence_allowed=evidence_allowed)
        if path == '/api/status':
            if principal and (not principal.allows('operations') or scopes is not None):
                raise LookupError('Unknown operator endpoint')
            return Operations(self.server.store).status(time.time_ns(), stale_ns=60_000_000_000)
        if principal and not principal.allows('summary'):
            raise LookupError('Unknown operator endpoint')
        if path in ('/', '/api/runs'):
            listing = query.list_runs(params)
            return dashboard.history(params, listing) if path == '/' else listing
        if path == '/api/comparisons':
            return query.comparison(params)
        if path == '/comparisons':
            return dashboard.comparison(params, query.comparison(params) if params else None)
        if path in ('/alerts', '/api/alerts'):
            view = self.server.notifications.history(after=int(params.get('after', '0')),
                                                     limit=int(params.get('limit', '100')), scopes=scopes)
            for transition in view['transitions']:
                for attempt in transition['attempts']:
                    if attempt['error']:
                        attempt['error'] = 'Delivery attempt failed. See the local alerts command.'
            return dashboard.alerts(view) if path == '/alerts' else view
        if match := re.fullmatch(rf'/api/runs/({RUN_ID})/revisions/(final|provisional)(?:/evidence/(\d+))?', path):
            run_id, slot, index = match.groups()
            if index is not None:
                outcome = 'denied'
                try:
                    evidence = query.evidence(run_id, slot, int(index))
                    outcome = 'served'
                finally:
                    if principal:
                        with self.server.store.transaction() as db:
                            audit_entry(db, principal.name, 'evidence_read', run_id, outcome, time.time_ns())
                return dashboard.evidence_detail(evidence) if params.get('view') == 'html' else evidence
            return query.revision(run_id, slot, int(params.get('offset', '0')))
        if match := re.fullmatch(rf'(/api)?/runs/({RUN_ID})', path):
            api, run_id = match.groups()
            run = query.run(run_id)
            if api:
                return run
            revisions = {slot: query.revision(run_id, slot) for slot in run['results']}
            return dashboard.run_detail(run, revisions)
        raise LookupError('Unknown operator endpoint')

    def respond(self, status, payload, *, challenge=False):
        html = isinstance(payload, str)
        content = (payload if html else json.dumps(payload)).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', ('text/html' if html else 'application/json') + '; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        if challenge:
            self.send_header('WWW-Authenticate', 'Basic realm="Telemetry evaluator"')
        self.end_headers()
        self.wfile.write(content)


def make_server(store, password, *, port=8765, policy=None):
    if not password and policy is None:
        raise ValueError('A local operator password is required')
    http = ThreadingHTTPServer(('127.0.0.1', port), OperatorHandler)
    http.store = store
    http.policy = policy
    http.notifications = Notifications(store)
    http.credential = b'Basic ' + base64.b64encode(f'operator:{password}'.encode())
    return http
