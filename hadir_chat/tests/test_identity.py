# Part of Hadir Chat. See LICENSE file for full copyright and licensing details.
"""Signed-in website customers (contract v6, owner 2027-01-02): «odoo:<partner id>» signed on the server, never in the
page itself (a cached page would carry it to the next visitor). Made-up data only."""
import hashlib
import hmac
from urllib.parse import quote
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from ..params import icp_set

SECRET = 'identity-secret-test'
CONFIG = {'base_url': 'https://app.hadir.chat', 'sdk_path': '/packs/js/sdk.js', 'plan': {'widget': True},
          'widget': {'website_token': 'web-token-test'}}


@tagged('post_install', '-at_install')
class TestHadirIdentity(TransactionCase):

    def setUp(self):
        super().setUp()
        self.pairing = self.env['hadir.pairing'].sudo()
        params = self.env['ir.config_parameter'].sudo()
        icp_set(params, 'hadir_chat.widget_enabled', 'True')
        icp_set(params, 'hadir_chat.widget_inbox_id', '7')
        self.pairing._set_cached('widget_identity_secret', SECRET)
        Pairing = type(self.pairing)
        # Paired for the chat; the record hooks' hints to Hadir are not part of these tests.
        for name, value in (('_is_paired', lambda _self: True), ('_website_config', lambda _self, inbox_id=None: CONFIG),
                            ('_hint', lambda _self, *_a, **_k: None)):
            p = patch.object(Pairing, name, value)
            p.start()
            self.addCleanup(p.stop)
        company = self.env['res.partner'].create({'name': 'Test Company (made up)', 'is_company': True})
        self.partner = self.env['res.partner'].create({'name': 'Test Buyer (made up)', 'email': 'buyer@example.com',
                                                       'parent_id': company.id})
        self.company = company
        self.portal = self.env['res.users'].create({'name': 'Test Buyer (made up)', 'login': 'buyer-hadir-test',
                                                    'partner_id': self.partner.id,
                                                    self._groups_field(): [(6, 0, [self.env.ref('base.group_portal').id])]})

    def _groups_field(self):
        return 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'

    def test_a_signed_in_customer_is_signed_with_the_commercial_partner(self):
        answer = self.pairing._widget_identity(self.portal)
        identifier = f'odoo:{quote(self.env.cr.dbname, safe="")}:{self.company.id}:{self.partner.id}'
        self.assertEqual(answer['identifier'], identifier)
        self.assertEqual(answer['identifier_hash'], hmac.new(SECRET.encode(), identifier.encode(), hashlib.sha256).hexdigest())
        self.assertNotIn('phone_number', answer)
        self.assertNotIn(SECRET, str(answer))

    def test_no_identity_for_a_visitor_without_a_secret_or_with_the_chat_off(self):
        public = self.env.ref('base.public_user')
        self.assertIsNone(self.pairing._widget_identity(public))
        self.pairing._set_cached('widget_identity_secret', '')
        self.assertIsNone(self.pairing._widget_identity(self.portal))
        self.pairing._set_cached('widget_identity_secret', SECRET)
        icp_set(self.env['ir.config_parameter'].sudo(), 'hadir_chat.widget_enabled', 'False')
        self.assertIsNone(self.pairing._widget_identity(self.portal))

    def test_the_page_itself_never_carries_the_identity(self):
        page = self.pairing._widget_page_data('/shop', 'en_US', self.portal, self.partner)
        self.assertNotIn('user', page)
        self.assertEqual(page['identityUrl'], '/hadir_chat/identity')
        self.assertNotIn('buyer@example.com', str(page))
        self.assertNotIn(SECRET, str(page))

    def test_two_people_of_one_company_are_two_customers(self):
        colleague = self.env['res.partner'].create({'name': 'Test Colleague (made up)', 'parent_id': self.company.id})
        other = self.env['res.users'].create({'name': 'Test Colleague (made up)', 'login': 'colleague-hadir-test',
                                              'partner_id': colleague.id,
                                              self._groups_field(): [(6, 0, [self.env.ref('base.group_portal').id])]})
        mine, theirs = self.pairing._widget_identity(self.portal), self.pairing._widget_identity(other)
        self.assertNotEqual(mine['identifier'], theirs['identifier'])
        self.assertEqual(mine['identifier'].split(':')[2], theirs['identifier'].split(':')[2], 'the same company part')
        self.assertNotEqual(mine['identifier_hash'], theirs['identifier_hash'])
