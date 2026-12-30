"""A small stand-in for Hadir Chat's engine, for the end-to-end pairing test (tools/e2e_pair.sh).

    python3 tools/fake_engine.py --port 9100 --log /tmp/fake_engine.log

It answers the module's calls like the engine does, and on POST /api/v1/hadir/odoo/pair it signs
back into Odoo with the automation key it received, on its own connection, BEFORE answering, which
is exactly what the real engine does. A module that has not committed its helper users and keys yet
fails here with «could not sign in», as it did against the real engine. Standard library only, no
data leaves the machine, and the keys it receives are never written anywhere.
"""
import argparse
import json
import secrets
import urllib.error
import urllib.request
import xmlrpc.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = None


def log(line):
    with open(LOG, 'a', encoding='utf-8') as fh:
        fh.write(line + '\n')


def sign_in(base_url, database, login, key, version):
    """Odoo 19+ through /json/2 with a bearer key, older versions through XML-RPC. Returns the uid."""
    base = base_url.rstrip('/')
    if int(str(version).split('.')[0].replace('saas~', '')) >= 19:
        req = urllib.request.Request(f'{base}/json/2/res.users/context_get', data=b'{}', method='POST', headers={
            'Authorization': f'bearer {key}', 'X-Odoo-Database': database, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=15) as res:
            json.loads(res.read() or b'{}')
        return True
    uid = xmlrpc.client.ServerProxy(f'{base}/xmlrpc/2/common').authenticate(database, login, key, {})
    return bool(uid)


SECRETS = {}
DEMO_THREADS = {'threads': [{'conversation_id': 12, 'inbox': {'id': 3, 'name': 'واتساب المتجر', 'channel': 'whatsapp'},
                             'status': 'open', 'last_message_at': '2026-12-29T18:40:00+03:00', 'unread': 2, 'url': 'https://example.invalid/c/12'},
                            {'conversation_id': 9, 'inbox': {'id': 5, 'name': 'دردشة الموقع', 'channel': 'web'},
                             'status': 'resolved', 'last_message_at': '2026-12-20T10:00:00+03:00', 'unread': 0, 'url': 'https://example.invalid/c/9'}]}
DEMO_MESSAGES = {'messages': [
    {'id': 3, 'direction': 'in', 'sender': {'type': 'contact', 'name': 'العميل التجريبي'}, 'content': 'السلام عليكم، وين طلبي رقم S00045؟', 'attachments': [], 'created_at': '2026-12-29 18:38'},
    {'id': 2, 'direction': 'out', 'sender': {'type': 'user', 'name': 'فريق المتجر'}, 'content': 'أهلًا بك! طلبك خرج للشحن اليوم وسيصلك خلال يومين.', 'attachments': [], 'created_at': '2026-12-29 18:39'},
    {'id': 1, 'direction': 'note', 'sender': {'type': 'user', 'name': 'فريق المتجر'}, 'content': 'ملاحظة داخلية: العميل يفضّل التوصيل مساءً.', 'attachments': [], 'created_at': '2026-12-29 18:40'}], 'more': False}


class Engine(BaseHTTPRequestHandler):
    def _answer(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):  # quiet: the test reads its own log lines
        return

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        path = self.path.split('?', 1)[0]
        if path.endswith('/hadir/odoo/pair'):
            if str(body.get('code', '')).endswith('REFUSE'):
                log('pair refused on purpose')
                return self._answer(404, {'error_code': 'code_invalid'})
            creds = (body.get('credentials') or {}).get('automation') or {}
            try:
                ok = sign_in(body.get('base_url', ''), body.get('database', ''), creds.get('login', ''), creds.get('key', ''),
                             body.get('version', '0'))
            except (urllib.error.URLError, OSError, ValueError, xmlrpc.client.Error) as e:
                ok = False
                log(f'pair sign_in error {type(e).__name__}')
            log(f'pair sign_in {"ok" if ok else "refused"} version={body.get("version")}')
            if not ok:
                return self._answer(422, {'error_code': 'credentials_refused'})
            SECRETS['secret'] = 'hos_fake_' + secrets.token_hex(16)
            return self._answer(200, {'pairing_id': 'hop_fake_' + secrets.token_hex(6), 'secret': SECRETS['secret'],
                                      'events_url': '', 'account': {'id': 47, 'name': 'Fake engine'}})
        log(f'POST {path}')
        if path.endswith('/reply') or path.endswith('/messages') or path.endswith('/template'):
            return self._answer(200, {'message_id': 99, 'conversation_id': 12, 'status': 'sent'})
        if path.endswith('/accept_link') or path.endswith('/payment_link'):
            return self._answer(200, {'url': 'https://pay.example.invalid/l/demo', 'expires_at': '2027-01-05T23:59:00+03:00',
                                      'amount_minor': 98350, 'currency': 'USD'})
        return self._answer(200, {})

    def do_GET(self):
        path = self.path.split('?', 1)[0]
        log(f'GET {path}')
        if path.endswith('/threads'):
            return self._answer(200, DEMO_THREADS)
        if '/threads/' in path and path.endswith('/messages'):
            return self._answer(200, DEMO_MESSAGES)
        if path.endswith('/inboxes'):
            return self._answer(200, {'inboxes': [{'id': 3, 'name': 'واتساب المتجر', 'channel': 'whatsapp'}]})
        if path.endswith('/templates'):
            return self._answer(200, {'templates': [{'id': 'order_update', 'name': 'تحديث الطلب', 'language': 'ar', 'category': 'UTILITY',
                                                     'inbox_id': 3, 'params': [{'index': 1, 'example': 'S00045'}]}]})
        if path.endswith('/website_config'):
            import hashlib, hmac
            body = json.dumps({'ttl': 300, 'base_url': 'https://app.hadir.chat', 'sdk_path': '/packs/js/sdk.js',
                               'channels': [{'inbox_id': 5, 'name': 'دردشة الموقع'}],
                               'widget': {'inbox_id': 5, 'website_token': 'demo_web_token', 'identity_secret': 'demo_identity_secret'} if 'inbox_id=' in self.path else None,
                               'sales_cards': {'enabled': True, 'key': None, 'sources': ['online'], 'feed_url': None},
                               'plan': {'widget': True, 'sales_cards': True}}).encode()
            sig = 'sha256=' + hmac.new(SECRETS.get('secret', '').encode(), body, hashlib.sha256).hexdigest()
            self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('X-Hadir-Signature', sig)
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body); return
        return self._answer(200, {})

    def do_PUT(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        path = self.path.split('?', 1)[0]
        rows = body.get('members') or []
        log(f'PUT {path} signed={bool(self.headers.get("X-Hadir-Pairing"))} members={len(rows)} '
            f'match_by={sorted({r.get("match_by") for r in rows} - {None}) or "-"} has_email_key={any("email" in r for r in rows)}')
        if path.endswith('/hadir/odoo/members'):
            return self._answer(200, {'members': [{'external_user_id': m.get('external_user_id'), 'status': 'linked'}
                                                  for m in body.get('members') or []]})
        return self._answer(200, {'status': 'stored'})

    def do_DELETE(self):
        log(f'DELETE {self.path}')
        return self._answer(200, {})


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=9100)
    ap.add_argument('--log', default='/tmp/fake_engine.log')
    a = ap.parse_args()
    LOG = a.log
    ThreadingHTTPServer(('0.0.0.0', a.port), Engine).serve_forever()
