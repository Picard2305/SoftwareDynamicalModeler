"""Explicit local identity, scope and managed-source grants."""

import base64
from dataclasses import dataclass
import hmac
from pathlib import Path

from evaluator.store import checked_name, scope_key


PERMISSIONS = {'summary', 'evidence', 'operations', 'administrator'}


@dataclass(frozen=True)
class Principal:
    name: str
    permissions: frozenset
    scopes: tuple | None

    def allows(self, permission):
        return permission in self.permissions


class AccessPolicy:
    def __init__(self, actors, *, secrets):
        self.actors = []
        credentials = set()
        for actor, definition in actors.items():
            checked_name(actor)
            if ':' in actor:
                raise ValueError('Invalid local actor')
            permissions = frozenset(definition['permissions'])
            if not permissions or permissions - PERMISSIONS:
                raise ValueError('Unsupported access permission')
            password = secrets.get(definition['secret_env'])
            if not password or definition['secret_env'] in credentials:
                raise ValueError('Each actor requires a separately configured secret')
            credentials.add(definition['secret_env'])
            scopes = definition['scopes']
            if scopes == '*':
                grants = None
            elif isinstance(scopes, list):
                grants = tuple(sorted({scope_key(scope) for scope in scopes}))
            else:
                raise ValueError('An explicit scope grant is required')
            credential = b'Basic ' + base64.b64encode(f'{actor}:{password}'.encode())
            self.actors.append((credential, Principal(actor, permissions, grants)))

    def authenticate(self, credential):
        for expected, principal in self.actors:
            if hmac.compare_digest(credential, expected):
                return principal
        return None


def scope_filter(column, scopes):
    if scopes is None:
        return '1', ()
    if not scopes:
        return '0', ()
    return f'{column} IN ({",".join("?" for _ in scopes)})', scopes


class SourcePolicy:
    def __init__(self, bindings):
        self.bindings = [(Path(binding['root']).resolve(strict=True), scope_key(binding['scope']))
                         for binding in bindings]

    def resolve(self, path, scope):
        resolved = Path(path).resolve()
        key = scope_key(scope)
        if not any(grant == key and resolved.is_relative_to(root) for root, grant in self.bindings):
            raise ValueError('Capture path is outside an approved source root for its scope')
        return resolved
