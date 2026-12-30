"""Explicit HTTPS transport for the versioned evidence protocol."""

from dataclasses import asdict
from http.client import HTTPException
import json
import math
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .models import ProtocolError, SyncError
from .protocol import MAX_BATCH, MAX_BYTES, parse_response


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpSyncTransport:
    """Send evidence to an explicit endpoint using optional injected authorization."""

    def __init__(self, endpoint: str, *, authorization: str | None = None,
                 timeout: float = 10.0, allow_loopback_http: bool = False):
        if not isinstance(endpoint, str) or any(character.isspace() for character in endpoint):
            raise ValueError('Invalid sync endpoint')
        url = urlsplit(endpoint)
        loopback = url.hostname in {'127.0.0.1', '::1'}
        scheme_ok = url.scheme == 'https' or (url.scheme == 'http' and loopback and allow_loopback_http)
        if not (scheme_ok and url.hostname and url.username is None and not url.query and not url.fragment):
            raise ValueError('Use HTTPS or explicitly allow an HTTP loopback address')
        if url.port is not None and not 0 < url.port <= 65535:
            raise ValueError('Invalid sync endpoint port')
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('Timeout must be positive and finite')
        if authorization is not None and (
            not isinstance(authorization, str)
            or not 0 < len(authorization) <= 4096
            or not all(32 <= ord(character) <= 126 for character in authorization)
        ):
            raise ValueError('Invalid authorization header')
        self._endpoint = endpoint
        self._timeout = timeout
        self._headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if authorization is not None:
            self._headers['Authorization'] = authorization
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def send(self, operations):
        if not 1 <= len(operations) <= MAX_BATCH:
            raise ValueError('Invalid sync batch size')
        body = json.dumps({'version': 1, 'operations': [asdict(item) for item in operations]}).encode()
        if len(body) > MAX_BYTES:
            raise ValueError('Sync request exceeds the size limit')
        request = Request(self._endpoint, data=body, headers=self._headers, method='POST')
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                if response.status != 200 or response.headers.get_content_type() != 'application/json':
                    raise ProtocolError('Receiver must return a JSON response with HTTP 200')
                payload = response.read(MAX_BYTES + 1)
        except HTTPError as error:
            error.close()
            raise SyncError('The sync endpoint did not confirm delivery') from None
        except (OSError, HTTPException):
            raise SyncError('The sync endpoint did not confirm delivery') from None
        if len(payload) > MAX_BYTES:
            raise ProtocolError('Sync response exceeds the size limit')
        try:
            data = json.loads(payload)
        except (ValueError, RecursionError):
            raise ProtocolError('Sync response is invalid JSON') from None
        return parse_response(data)
