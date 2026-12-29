#!/usr/bin/env bash
# End-to-end pairing test: a real Odoo (Docker) pairs with tools/fake_engine.py, which signs back
# into Odoo with the key it received before answering, like Hadir Chat's engine does.
#
#   ODOO=<container> DB=<database> FAKE_URL=https://fake-engine.test tools/e2e_pair.sh
#
# Needs: the module mounted in the container's addons path, and FAKE_URL an https name that the
# Odoo container trusts and that reaches port 9100 of that same container (a local reverse proxy
# with its own certificate authority, as in _status/integrations/odoo-test/). Prints OUT: lines only.
set -euo pipefail
: "${ODOO:?container name}" "${DB:?database}" "${FAKE_URL:?https address of the fake engine}"
here="$(cd "$(dirname "$0")" && pwd)"
docker cp "$here/fake_engine.py" "$ODOO:/tmp/fake_engine.py" >/dev/null
docker exec "$ODOO" sh -c 'rm -f /tmp/fake_engine.log; (python3 /tmp/fake_engine.py --port 9100 --log /tmp/fake_engine.log >/dev/null 2>&1 &)'
sleep 2
# A configuration file of its own, with the fake engine as the test address: the server that answers
# the fake engine's sign-in keeps running as it is, in its own process and transaction.
docker exec "$ODOO" sh -c "sed '/^hadir_chat_engine_url/d' /etc/odoo/odoo.conf > /tmp/e2e.conf && echo 'hadir_chat_engine_url = $FAKE_URL' >> /tmp/e2e.conf"
docker exec -i "$ODOO" odoo shell -c /tmp/e2e.conf -d "$DB" --no-http --shell-interface=python 2>/dev/null <<'PY' | grep '^OUT:'
from urllib.parse import urlsplit
from odoo.addons.hadir_chat.models.hadir_pairing import engine_url
print('OUT: host=' + urlsplit(engine_url()).netloc)
P = env['hadir.pairing'].with_user(env.ref('base.user_admin'))
keys = lambda: env['res.users.apikeys'].sudo().search_count([('name', '=like', 'Hadir Chat (%')])
P.sudo()._action_unpair() if P._is_paired() else None
env.cr.commit()
# 1. A refused pairing leaves no key behind.
before = keys()
try:
    P._action_pair('HOP-FAKEREFUSE')
    print('OUT: refused pairing=unexpectedly ok')
except Exception as e:
    print('OUT: refused pairing=refused (%s)' % type(e).__name__)
env.cr.rollback()
print('OUT: keys before=%s after refusal=%s (must be equal)' % (before, keys()))
# 2. Pairing succeeds: the stand-in engine signs in with the key before answering.
try:
    P._action_pair('HOP-FAKE0001')
    print('OUT: pairing=ok paired=%s' % P._is_paired())
except Exception as e:
    print('OUT: pairing=failed %s' % type(e).__name__)
env.cr.commit()
print('OUT: helper keys kept=%s members_pending=%s' % (keys(), P._param('members_pending')))
# 3. Employees follow from the heartbeat job (background), by login.
env['hadir.pairing'].sudo()._cron_heartbeat()
env.cr.commit()
print('OUT: after heartbeat members_pending=%s' % (P._param('members_pending') or 'cleared'))
PY
docker exec "$ODOO" sh -c 'cat /tmp/fake_engine.log 2>/dev/null' | sed 's/^/OUT: engine saw /'
docker exec "$ODOO" sh -c 'pkill -f /tmp/fake_engine.py || true; rm -f /tmp/fake_engine.py /tmp/fake_engine.log /tmp/e2e.conf'
