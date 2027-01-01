# -*- coding: utf-8 -*-
"""A small signed client for the Hadir API v1 (messaging scope). Standard library only.

Every request carries:
  Authorization: Bearer <key>
  X-Hadir-Timestamp: <unix seconds>
  X-Hadir-Signature: sha256=hex(HMAC-SHA256(secret, "{timestamp}.{METHOD}.{path?query}.{body}"))
"""
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_BASE_URL = 'https://app.hadir.chat/api/v1/hadir'
USER_AGENT = 'hadir-odoo/0.2.0'
TIMEOUT = 20


ENGINE_URL = 'https://app.hadir.chat'
HINT_TIMEOUT = 5


def hadir_base(url, test_url=None, suffix=''):
    """Only Hadir's own https address: the one test address an administrator put in the Odoo
    server's configuration file (hadir_chat_engine_url) when there is one, else ENGINE_URL.
    Anything else, typed in a form or sent as an argument, is refused, so no key leaves for
    another host."""
    want = (url or (test_url.rstrip('/') if test_url else ENGINE_URL) + suffix).rstrip('/')
    allowed = {(ENGINE_URL + suffix).rstrip('/')}
    if test_url:
        allowed.add((test_url.rstrip('/') + suffix).rstrip('/'))
    if want not in allowed or not want.startswith('https://'):
        raise HadirError(0, 'address_refused', 'Hadir Chat runs only at its own https address.')
    return want


class HadirError(Exception):
    def __init__(self, status, code, message, details=None, body=None):
        super().__init__(message or code or f'HTTP {status}')
        self.status, self.code = status, code
        self.details = details if isinstance(details, dict) else {}
        # The whole error answer: contract v5 puts reason / reasons / reason_text next to the code.
        self.body = body if isinstance(body, dict) else {}

    def field(self, name):
        """A value of the error answer, from `details` or the answer itself."""
        return self.details.get(name, self.body.get(name))


def sign(secret, timestamp, method, path, body):
    mac = hmac.new(secret.encode(), f'{timestamp}.{method.upper()}.{path}.{body}'.encode(), hashlib.sha256).hexdigest()
    return f'sha256={mac}'


class HadirClient:
    def __init__(self, key, secret, base_url=None):
        if not key or not secret:
            raise HadirError(0, 'not_configured', 'Hadir Chat is not connected: add the API key and signing secret in Settings.')
        self.key, self.secret = key, secret
        self.base = (base_url or DEFAULT_BASE_URL).rstrip('/')

    def request(self, method, path, body=None, query=None):
        url = f'{self.base}/{path.lstrip("/")}'
        if query:
            url += '?' + urllib.parse.urlencode({k: v for k, v in query.items() if v not in (None, '')})
        raw = '' if body is None else json.dumps(body, ensure_ascii=False, separators=(',', ':'))
        ts = str(int(time.time()))
        signed_path = urllib.parse.urlsplit(url).path + (('?' + urllib.parse.urlsplit(url).query) if urllib.parse.urlsplit(url).query else '')
        headers = {
            'Authorization': f'Bearer {self.key}', 'Content-Type': 'application/json', 'Accept': 'application/json',
            'User-Agent': USER_AGENT, 'X-Hadir-Timestamp': ts,
            'X-Hadir-Signature': sign(self.secret, ts, method, signed_path, raw),
        }
        if method.upper() in ('POST', 'PUT', 'PATCH'):
            headers['Idempotency-Key'] = f'odoo-{uuid.uuid4()}'
        req = urllib.request.Request(url, data=raw.encode() if raw else None, method=method.upper(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
                text = res.read().decode()
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors='replace')
            try:
                err = json.loads(text).get('error', {})
            except ValueError:
                err = {}
            raise HadirError(e.code, err.get('code'), err.get('message')) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise HadirError(0, 'unreachable', f'Hadir Chat could not be reached: {e.__class__.__name__}') from None

    def ping(self):
        return self.request('POST', '/messaging/ping')

    def send_message(self, *, inbox_id=None, to=None, conversation_id=None, text=None, template=None):
        body = {k: v for k, v in {'inbox_id': inbox_id, 'to': to, 'conversation_id': conversation_id, 'text': text, 'template': template}.items() if v}
        return self.request('POST', '/messaging/messages', body)

    def upsert_contact(self, *, name=None, phone=None, email=None, identifier=None):
        body = {k: v for k, v in {'name': name, 'phone': phone, 'email': email, 'identifier': identifier}.items() if v}
        return self.request('POST', '/messaging/contacts', body)

    def inboxes(self):
        return self.request('GET', '/messaging/inboxes')


class PairedClient:
    """Module → engine calls after pairing: signed with the
    pairing secret, X-Hadir-Pairing names the pairing. Engine base URL, not the public API base."""

    def __init__(self, engine_url, pairing_id, secret):
        if not (engine_url and pairing_id and secret):
            raise HadirError(0, 'not_paired', 'This Odoo is not paired with Hadir Chat.')
        self.base, self.pairing_id, self.secret = engine_url.rstrip('/'), pairing_id, secret

    def request(self, method, path, body=None, transport=None, timeout=TIMEOUT):
        url = f'{self.base}/{path.lstrip("/")}'
        raw = '' if body is None else json.dumps(body, ensure_ascii=False, separators=(',', ':'))
        parts = urllib.parse.urlsplit(url)
        signed_path = parts.path + (('?' + parts.query) if parts.query else '')
        ts = str(int(time.time()))
        headers = {
            'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': USER_AGENT,
            'X-Hadir-Pairing': self.pairing_id, 'X-Hadir-Timestamp': ts,
            'X-Hadir-Signature': sign(self.secret, ts, method, signed_path, raw),
        }
        return _send(method, url, headers, raw, transport, timeout)

    def get_signed_answer(self, path, opener=None, timeout=TIMEOUT):
        """A GET whose ANSWER Hadir signs (contract R9: website_config): `X-Hadir-Signature: sha256=<hex HMAC-SHA256(pairing
        secret, raw body)>`. The answer is returned only when that signature is valid; anything else is a HadirError."""
        url = f'{self.base}/{path.lstrip("/")}'
        parts = urllib.parse.urlsplit(url)
        signed_path = parts.path + (('?' + parts.query) if parts.query else '')
        ts = str(int(time.time()))
        headers = {'Accept': 'application/json', 'User-Agent': USER_AGENT, 'X-Hadir-Pairing': self.pairing_id,
                   'X-Hadir-Timestamp': ts, 'X-Hadir-Signature': sign(self.secret, ts, 'GET', signed_path, '')}
        if opener is None:
            def opener(u, h, t):
                req = urllib.request.Request(u, method='GET', headers=h)
                try:
                    with urllib.request.urlopen(req, timeout=t) as res:
                        return res.status, res.read(), res.headers.get('X-Hadir-Signature', '')
                except urllib.error.HTTPError as e:
                    return e.code, e.read(), ''
        try:
            status, raw, signature = opener(url, headers, timeout)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise HadirError(0, 'unreachable', f'Hadir Chat could not be reached: {e.__class__.__name__}') from None
        if status != 200:
            try:
                data = json.loads(raw or b'{}')
            except ValueError:
                data = {}
            raise HadirError(status, data.get('error_code'), data.get('error_code'))
        expected = 'sha256=' + hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()
        if not (signature and hmac.compare_digest(signature, expected)):
            raise HadirError(status, 'answer_unsigned', 'The answer from Hadir Chat was not signed with this pairing.')
        return json.loads(raw)


def pair(engine_url, payload, transport=None):
    """The one unsigned call: the pairing code is the credential."""
    url = f'{engine_url.rstrip("/")}/api/v1/hadir/odoo/pair'
    raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': USER_AGENT}
    return _send('POST', url, headers, raw, transport)


def verify(secret, timestamp, signature, method, path, raw_body, now=None):
    """An engine → module call, signed the same way; ±5 minutes."""
    now = int(time.time()) if now is None else now
    if not (secret and timestamp and signature) or not str(timestamp).isdigit() or abs(now - int(timestamp)) > 300:
        return False
    return hmac.compare_digest(sign(secret, str(timestamp), method, path, raw_body), signature)


def _send(method, url, headers, raw, transport=None, timeout=TIMEOUT):
    if transport is not None:
        return transport(method, url, headers, raw)
    req = urllib.request.Request(url, data=raw.encode() if raw else None, method=method.upper(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            text = res.read().decode()
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors='replace')
        try:
            data = json.loads(text)
        except ValueError:
            data = {}
        err = data.get('error') if isinstance(data.get('error'), dict) else {}
        raise HadirError(e.code, data.get('error_code') or err.get('code'), err.get('message') or data.get('error_code'),
                         data.get('details'), body={**data, **err}) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise HadirError(0, 'unreachable', f'Hadir Chat could not be reached: {e.__class__.__name__}') from None
