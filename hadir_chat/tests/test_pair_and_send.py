# Part of Hadir Chat. See LICENSE file for full copyright and licensing details.
"""Pairing, sending, settings and unpairing through the module's own code paths.

Installing alone never calls the settings, API-key or messaging code, so an Odoo release that
removes an API the module uses (Odoo 20 removed ir.config_parameter.get_param/set_param) still
installs cleanly. These tests run those paths end to end; only Hadir Chat's HTTP API is replaced by
a stand-in, so nothing leaves the test server. Made-up data only.
"""
import json
from contextlib import contextmanager
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from ..params import icp_get, icp_set

PAIR_ANSWER = {'pairing_id': 'pair-test-0001', 'secret': 'secret-test-0001',
               'events_url': 'https://hadir.chat/api/v1/hadir/odoo/events', 'account': {'name': 'Test workspace'}}


class _Answer:
    def __init__(self, body):
        self._raw = json.dumps(body).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@tagged('post_install', '-at_install')
class TestPairAndSend(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin_env = cls.env(user=cls.env.ref('base.user_admin'))
        cls.params = cls.env['ir.config_parameter'].sudo()

    @contextmanager
    def hadir_api(self):
        """Hadir Chat's HTTP API, answered here and recorded."""
        calls = []

        def urlopen(req, timeout=None):
            body = json.loads(req.data.decode()) if req.data else None
            path = req.full_url.split('://', 1)[1].split('/', 1)[1]
            calls.append({'method': req.get_method(), 'path': '/' + path, 'body': body, 'headers': dict(req.header_items())})
            if path.endswith('hadir/odoo/pair') and req.get_method() == 'POST':
                return _Answer(PAIR_ANSWER)
            if path.endswith('hadir/odoo/members'):
                return _Answer({'members': []})
            if path.endswith('messaging/messages'):
                return _Answer({'id': 1, 'status': 'queued'})
            return _Answer({})

        with patch('urllib.request.urlopen', urlopen):
            yield calls

    def _pair(self):
        with self.hadir_api() as calls:
            account = self.admin_env['hadir.pairing']._action_pair('HOP-TEST-0001')
        return account, calls

    def test_pairing_stores_the_pairing_and_makes_both_keys(self):
        account, calls = self._pair()
        self.assertEqual(account.get('name'), 'Test workspace')
        self.assertEqual(icp_get(self.params, 'hadir_chat.pairing_id'), 'pair-test-0001')
        self.assertEqual(icp_get(self.params, 'hadir_chat.pairing_secret'), 'secret-test-0001')
        pair_call = next(c for c in calls if c['path'].endswith('/hadir/odoo/pair'))
        creds = pair_call['body']['credentials']
        self.assertTrue(creds['ai']['key'] and creds['automation']['key'], 'both API keys minted')
        self.assertEqual(pair_call['body']['code'], 'HOP-TEST-0001')
        keys = self.env['hadir.member.key'].sudo().search([])
        self.assertEqual(sorted(keys.mapped('role')), ['ai', 'automation'])
        ai = self.env['hadir.pairing']._ai_user()
        self.assertTrue(ai.has_group('hadir_chat.group_hadir_ai_read'))
        self.assertTrue(ai.share, 'the «حاضر AI» user has no internal user rights')
        # After pairing, member sync is signed with the pairing secret.
        members = [c for c in calls if c['path'].endswith('/hadir/odoo/members')]
        self.assertTrue(members and members[0]['headers'].get('X-hadir-pairing') == 'pair-test-0001')

    def test_unpairing_forgets_the_pairing_and_revokes_the_keys(self):
        self._pair()
        with self.hadir_api() as calls:
            self.admin_env['hadir.pairing']._action_unpair()
        self.assertTrue(any(c['method'] == 'DELETE' and c['path'].endswith('/hadir/odoo/pair') for c in calls))
        self.assertFalse(icp_get(self.params, 'hadir_chat.pairing_id'))
        apikey_ids = self.env['hadir.member.key'].sudo().search([]).mapped('apikey_id')
        self.assertFalse(self.env['res.users.apikeys'].sudo().browse(apikey_ids).exists())

    def test_settings_are_saved_and_read_back(self):
        settings = self.admin_env['res.config.settings'].create({
            'hadir_api_key': 'test-key', 'hadir_signing_secret': 'test-secret',
            'hadir_default_inbox_id': 7, 'hadir_sync_contacts': True,
        })
        settings.execute()
        self.assertEqual(icp_get(self.params, 'hadir_chat.api_key'), 'test-key')
        self.assertEqual(int(icp_get(self.params, 'hadir_chat.inbox_id') or 0), 7)
        again = self.admin_env['res.config.settings'].create({})
        self.assertEqual(again.hadir_default_inbox_id, 7)
        self.assertTrue(again.hadir_sync_contacts)

    def test_sending_a_whatsapp_message(self):
        icp_set(self.params, 'hadir_chat.api_key', 'test-key')
        icp_set(self.params, 'hadir_chat.signing_secret', 'test-secret')
        icp_set(self.params, 'hadir_chat.inbox_id', '7')
        group = self.env.ref('hadir_chat.group_hadir_send')
        field = 'user_ids' if 'user_ids' in group._fields else 'users'
        group.write({field: [(4, self.env.ref('base.user_admin').id)]})
        partner = self.env['res.partner'].create({'name': 'Test Customer (made up)', 'phone': '+966500000001'})
        order = self.env['sale.order'].create({'partner_id': partner.id})
        wizard = self.admin_env['hadir.send.message'].create({
            'partner_id': partner.id, 'mode': 'text', 'text': 'Your order is ready',
            'res_model': 'sale.order', 'res_id': order.id,
        })
        with self.hadir_api() as calls:
            wizard.action_send()
        sent = [c for c in calls if c['path'].endswith('/messaging/messages')]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]['body'], {'inbox_id': 7, 'to': '+966500000001', 'text': 'Your order is ready'})
        self.assertTrue(sent[0]['headers'].get('X-hadir-signature'), 'the message is signed')
