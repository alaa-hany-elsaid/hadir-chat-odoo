# Part of Hadir Chat. See LICENSE file for full copyright and licensing details.
"""«أرسل رسالة» (0.4.0, contract v5): the channel list from Hadir, «تلقائي» first, a template only when needed, the real
reason of a refusal. Hadir's API is a stand-in; made-up data only."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from ..models.hadir_client import HadirError

CHANNELS = {
    'partner': {'display_name': 'Test Customer', 'phone_masked': '+9665•••0001', 'email_masked': 't•••@example.com'},
    'recommended': {'inbox_id': 41, 'key': 'whatsapp', 'needs_template': True},
    'channels': [
        {'inbox_id': 41, 'key': 'whatsapp', 'name': 'WA Sales', 'state': 'needs_template', 'reason': 'whatsapp_window_closed',
         'reason_text': {'ar': 'اختر قالباً', 'en': 'Choose a template'}, 'needs_template': True},
        {'inbox_id': 42, 'key': 'email', 'name': 'Mail', 'state': 'ok', 'reason': 'email_ok',
         'reason_text': {'ar': 'بالبريد', 'en': 'Goes by email'}, 'needs_template': False},
        {'inbox_id': 43, 'key': 'messenger', 'name': 'FB', 'state': 'disabled', 'reason': 'messenger_window_closed',
         'reason_text': {'ar': 'ماسنجر مغلق', 'en': 'Messenger closed'}, 'needs_template': False},
        {'inbox_id': 44, 'key': 'sms', 'name': 'SMS', 'state': 'ok', 'reason': 'sms_ok', 'reason_text': None,
         'needs_template': False, 'costs_merchant': True},
    ],
}


class _Client:
    def __init__(self, refuse=None):
        self.calls, self.refuse = [], refuse

    def request(self, method, path, body=None, **_kw):
        self.calls.append((method, path, body))
        if '/channels?' in path:
            return CHANNELS
        if '/templates?' in path:
            return {'templates': [{'id': 9, 'name': 'order_ready', 'language': 'ar'}]}
        if path.endswith('/messages') and self.refuse:
            raise self.refuse
        return {'message_id': 1, 'conversation_id': 2, 'status': 'sent', 'channel': 'email', 'inbox_id': 42, 'used_template': False}


@tagged('post_install', '-at_install')
class TestSendMessage(TransactionCase):

    def setUp(self):
        super().setUp()
        self.partner = self.env['res.partner'].create({'name': 'Test Customer (made up)', 'phone': '+966500000001',
                                                       'email': 'test@example.com'})
        group = self.env.ref('hadir_chat.group_hadir_send')
        field = 'user_ids' if 'user_ids' in group._fields else 'users'
        group.write({field: [(4, self.env.user.id)]})
        Pairing = type(self.env['hadir.pairing'])
        # Paired for the dialog; the record hooks' hints to Hadir are not part of these tests.
        for name, value in (('_is_paired', lambda _self: True), ('_check_send', lambda _self, _record: {}),
                            ('_hint', lambda _self, *_a, **_k: None)):
            p = patch.object(Pairing, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _open(self, client):
        with patch.object(type(self.env['hadir.pairing']), '_client', lambda _self: client):
            action = self.env['hadir.send.message'].action_open(self.partner, self.partner)
        return self.env['hadir.send.message'].browse(action['res_id'])

    def _send(self, wizard, client):
        with patch.object(type(self.env['hadir.pairing']), '_client', lambda _self: client):
            return wizard.action_send()

    def test_the_list_starts_with_automatic_and_shows_why_a_channel_cannot_send(self):
        client = _Client()
        wizard = self._open(client)
        keys = wizard.channel_ids.sorted('sequence').mapped('key')
        self.assertEqual(keys, ['auto', 'whatsapp', 'email', 'messenger', 'sms'])
        self.assertEqual(wizard.channel_id.key, 'auto', '«تلقائي» is chosen')
        self.assertTrue(wizard.needs_template, 'the recommended WhatsApp needs a template')
        self.assertEqual(wizard.unavailable_ids.mapped('key'), ['messenger'])
        self.assertIn(wizard.unavailable_ids.reason_text, ('ماسنجر مغلق', 'Messenger closed'))
        sms = wizard.channel_ids.filtered(lambda l: l.key == 'sms')
        self.assertTrue(sms.costs_merchant)
        self.assertTrue(sms.reason_text, 'a reason without Hadir words is worded by the module')
        # Templates only for the number that needs one; read-only calls only.
        self.assertEqual(wizard.template_ids.mapped('inbox_id'), [41])
        self.assertTrue(all(m == 'GET' for m, _p, _b in client.calls))

    def test_automatic_sends_channel_auto_with_the_template(self):
        client = _Client()
        wizard = self._open(client)
        wizard.template_id = wizard.template_ids[:1]
        wizard.values_text = 'S00042'
        self._send(wizard, client)
        body = next(b for m, p, b in client.calls if m == 'POST')
        self.assertEqual(body['channel'], 'auto')
        self.assertNotIn('inbox_id', body)
        self.assertEqual(body['template_id'], '9')
        self.assertEqual(body['params'], ['S00042'])

    def test_a_chosen_email_channel_sends_its_inbox_and_subject_without_a_template(self):
        client = _Client()
        wizard = self._open(client)
        wizard.channel_id = wizard.channel_ids.filtered(lambda l: l.key == 'email')
        self.assertFalse(wizard.needs_template)
        self.assertTrue(wizard.is_email)
        wizard.write({'text': 'Your invoice', 'subject': 'Invoice INV/1'})
        self._send(wizard, client)
        body = next(b for m, p, b in client.calls if m == 'POST')
        self.assertEqual(body['inbox_id'], 42)
        self.assertNotIn('channel', body)
        self.assertNotIn('template_id', body)
        self.assertEqual(body['subject'], 'Invoice INV/1')
        self.assertEqual(body['content'], 'Your invoice')

    def test_a_refusal_shows_the_real_reason(self):
        wizard = self._open(_Client())
        wizard.channel_id = wizard.channel_ids.filtered(lambda l: l.key == 'email')
        wizard.text = 'Hello'
        refused = HadirError(409, 'channel_unavailable', 'x', body={'reason': 'no_email'})
        with self.assertRaises(UserError) as caught:
            self._send(wizard, _Client(refuse=refused))
        self.assertTrue(any(w in str(caught.exception) for w in ('email address', 'بريد إلكتروني')), str(caught.exception))
        none = HadirError(422, 'no_channel', 'x', body={'reasons': [{'inbox_id': 43, 'key': 'messenger',
                                                                     'reason': 'messenger_window_closed'}]})
        with self.assertRaises(UserError) as caught:
            self._send(wizard, _Client(refuse=none))
        self.assertTrue(any(w in str(caught.exception) for w in ('Messenger', 'ماسنجر')), str(caught.exception))
        given = HadirError(422, 'no_payment_route', 'x', body={'reason_text': {'ar': 'سبب عربي', 'en': 'English reason'}})
        with self.assertRaises(UserError) as caught:
            self._send(wizard, _Client(refuse=given))
        self.assertIn(str(caught.exception), ('سبب عربي', 'English reason'))

    def test_the_pdf_is_offered_only_for_the_documents_own_customer(self):
        other = self.env['res.partner'].create({'name': 'Someone else (made up)'})
        order = self.env['sale.order'].create({'partner_id': self.partner.id})
        wizard = self.env['hadir.send.message'].create({'partner_id': self.partner.id, 'res_model': 'sale.order', 'res_id': order.id})
        self.assertTrue(wizard.can_attach)
        wizard.partner_id = other
        self.assertFalse(wizard.can_attach)
