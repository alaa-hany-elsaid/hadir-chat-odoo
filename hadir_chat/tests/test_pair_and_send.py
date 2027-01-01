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

from odoo.exceptions import UserError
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
        # Start every test unpaired, whatever the database itself is paired with (rolled back after the class).
        cls.params.search([('key', 'in', ('hadir_chat.pairing_id', 'hadir_chat.pairing_secret'))]).unlink()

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
        # Employees are not sent inside the pairing request: they follow from the heartbeat job.
        self.assertFalse([c for c in calls if c['path'].endswith('/hadir/odoo/members')])
        self.assertEqual(icp_get(self.params, 'hadir_chat.members_pending'), '1')
        with self.hadir_api() as later:
            self.env['hadir.pairing']._cron_heartbeat()
        members = [c for c in later if c['path'].endswith('/hadir/odoo/members')]
        self.assertTrue(members and members[0]['headers'].get('X-hadir-pairing') == 'pair-test-0001')
        self.assertFalse(icp_get(self.params, 'hadir_chat.members_pending'))

    def test_keys_are_committed_before_hadir_is_called(self):
        from ..models import hadir_pairing as module
        events = []
        Pairing = type(self.env['hadir.pairing'])

        def pair(base, payload, transport=None):
            events.append('call:pair')
            return dict(PAIR_ANSWER)

        with patch.object(Pairing, '_commit_for_hadir', lambda self_: events.append('commit')), \
                patch.object(module, 'pair', pair), self.hadir_api():
            self.admin_env['hadir.pairing']._action_pair('HOP-TEST-0001')
        self.assertEqual(events[:2], ['commit', 'call:pair'], 'users and keys committed before Hadir signs in with them')
        self.assertEqual(events[-1], 'commit', 'the pairing itself is committed before anything else is sent')

    def test_a_refused_pairing_leaves_no_key(self):
        def refuse(req, timeout=None):
            import urllib.error, io
            raise urllib.error.HTTPError(req.full_url, 404, 'Not Found', {}, io.BytesIO(b'{"error_code":"code_invalid"}'))
        before = self.env['res.users.apikeys'].sudo().search_count([('name', '=like', 'Hadir Chat (%')])
        with patch('urllib.request.urlopen', refuse), self.assertRaises(Exception):
            self.admin_env['hadir.pairing']._action_pair('HOP-TEST-0001')
        after = self.env['res.users.apikeys'].sudo().search_count([('name', '=like', 'Hadir Chat (%')])
        self.assertEqual(after, before, 'the keys made for a refused pairing are removed')
        self.assertFalse(icp_get(self.params, 'hadir_chat.pairing_id'))

    def test_unpairing_forgets_the_pairing_and_revokes_the_keys(self):
        self._pair()
        with self.hadir_api() as calls:
            self.admin_env['hadir.pairing']._action_unpair()
        self.assertTrue(any(c['method'] == 'DELETE' and c['path'].endswith('/hadir/odoo/pair') for c in calls))
        self.assertFalse(icp_get(self.params, 'hadir_chat.pairing_id'))
        apikey_ids = self.env['hadir.member.key'].sudo().search([]).mapped('apikey_id')
        self.assertFalse(self.env['res.users.apikeys'].sudo().browse(apikey_ids).exists())

        # The rights end with it too (owner, 2026-12-31: a new pairing never inherits them).
        self.assertFalse(self.env['hadir.pairing'].sudo()._param('rights'))

    def test_settings_are_saved_and_read_back(self):
        settings = self.admin_env['res.config.settings'].create({
            'hadir_api_key': 'test-key', 'hadir_signing_secret': 'test-secret',
            'hadir_default_inbox_id': '7', 'hadir_sync_contacts': True,
        })
        settings.execute()
        self.assertEqual(icp_get(self.params, 'hadir_chat.api_key'), 'test-key')
        self.assertEqual(int(icp_get(self.params, 'hadir_chat.inbox_id') or 0), 7)
        again = self.admin_env['res.config.settings'].create({})
        self.assertEqual(again.hadir_default_inbox_id, '7')
        self.assertFalse(again.hadir_sync_contacts, 'customers go to Hadir Chat only through a pairing')
        self._pair()
        self.assertTrue(self.admin_env['res.config.settings'].create({}).hadir_sync_contacts, 'on by default once connected')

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

    def test_pairing_and_heartbeat_name_the_database(self):
        _account, calls = self._pair()
        pair_body = next(c['body'] for c in calls if c['path'].endswith('hadir/odoo/pair'))
        self.assertEqual(pair_body['database'], self.env.cr.dbname)
        self.assertIn('database_uuid', pair_body)
        with self.hadir_api() as beats:
            self.env['hadir.pairing'].sudo()._cron_heartbeat()
        beat = next(c['body'] for c in beats if c['path'].endswith('hadir/odoo/heartbeat'))
        self.assertEqual(beat['database'], self.env.cr.dbname)
        self.assertEqual(beat['database_uuid'], icp_get(self.params, 'database.uuid') or None)

    def _heartbeat_answering(self, status, code):
        from urllib.error import HTTPError
        import io

        def refuse(req, timeout=None):
            raise HTTPError(req.full_url, status, 'Refused', {}, io.BytesIO(json.dumps({'error_code': code}).encode()))

        with patch('urllib.request.urlopen', refuse):
            self.env['hadir.pairing'].sudo()._cron_heartbeat()

    def test_a_heartbeat_hadir_no_longer_knows_forgets_the_pairing_and_says_so(self):
        # Session 2 (2026-12-30): a 404 unknown_pairing = re-paired to another database, or removed in Hadir.
        self._pair()
        self._heartbeat_answering(404, 'unknown_pairing')
        self.assertFalse(self.env['hadir.pairing'].sudo()._is_paired())
        settings = self.env['res.config.settings'].create({})
        self.assertFalse(settings.hadir_paired)
        # In the user's language: «اربط من جديد» on an Arabic database, 'connect again' in English.
        self.assertTrue(any(w in (settings.hadir_lost_note or '') for w in ('connect again', 'اربط من جديد')), settings.hadir_lost_note)
        # Connected again: the note goes.
        self._pair()
        self.assertFalse(self.env['res.config.settings'].create({}).hadir_lost_note)

    def test_any_other_heartbeat_404_keeps_the_pairing(self):
        self._pair()
        self._heartbeat_answering(404, 'not_found')
        self.assertTrue(self.env['hadir.pairing'].sudo()._is_paired())
        self.assertFalse(self.env['res.config.settings'].create({}).hadir_lost_note)

    def test_a_heartbeat_from_another_database_forgets_the_pairing(self):
        self._pair()
        from urllib.error import HTTPError
        import io

        def refuse(req, timeout=None):
            raise HTTPError(req.full_url, 409, 'Conflict', {}, io.BytesIO(json.dumps({'error_code': 'system_changed'}).encode()))

        with patch('urllib.request.urlopen', refuse):
            self.env['hadir.pairing'].sudo()._cron_heartbeat()
        self.assertFalse(icp_get(self.params, 'hadir_chat.pairing_id'))
        self.assertFalse(self.env['hadir.pairing'].sudo()._is_paired())


@tagged('post_install', '-at_install')
class TestCleanReinstall(TransactionCase):
    """Found on Odoo 20 (Session 4, a reinstall on camera): the settings page asked for the cached website config twice at
    once and the second insert aborted the request; after an uninstall the old pairing came back with a reinstall."""

    def test_a_cached_answer_stored_twice_never_fails(self):
        pairing = self.env['hadir.pairing'].sudo()
        pairing._set_cached('website_config:', '{"ttl": 300}')
        pairing._set_cached('website_config:', '{"ttl": 300}')
        self.assertEqual(pairing._param('website_config:'), '{"ttl": 300}')

    def test_uninstall_leaves_no_parameter_behind(self):
        from ..hooks import OWN_USERS, uninstall_hook
        params = self.env['ir.config_parameter'].sudo()
        icp_set(params, 'hadir_chat.pairing_id', 'p-test')
        uninstall_hook(self.env)
        # Only the ids of the module's own (now switched-off) users stay, so a reinstall takes them back.
        left = params.search([('key', '=like', 'hadir_chat.%')]).mapped('key')
        self.assertFalse(set(left) - set(OWN_USERS))
        self.assertFalse(icp_get(params, 'hadir_chat.pairing_id'))

    def test_a_reinstall_takes_back_its_own_users_and_pairs(self):
        # Session 4, 2026-12-31: install, uninstall, install, pair: «يوجد مستخدم في Odoo باسم الدخول hadir.ai لم تُنشئه
        # هذه الوحدة». The uninstall forgot which users were its own.
        from ..hooks import uninstall_hook
        pairing = self.env['hadir.pairing'].sudo()
        ai, bot = pairing._ai_user(), pairing._bot_user()
        uninstall_hook(self.env)
        self.assertFalse(ai.active or bot.active)
        again_ai, again_bot = pairing._ai_user(), pairing._bot_user()
        self.assertEqual((again_ai, again_bot), (ai, bot))
        self.assertTrue(again_ai.active and again_bot.active)
        # Someone else's user with the same login is still refused, never taken over.
        self.env['ir.config_parameter'].sudo().search([('key', '=', 'hadir_chat.ai_user_id')]).unlink()
        with self.assertRaises(UserError):
            pairing._ai_user()
