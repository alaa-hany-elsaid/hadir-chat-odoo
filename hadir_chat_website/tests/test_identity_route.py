# -*- coding: utf-8 -*-
"""The identity route (contract v6): a visitor gets no one, and the answer is never cached."""
import json

from odoo.tests.common import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestIdentityRoute(HttpCase):

    def test_a_visitor_gets_no_identity_and_nothing_is_cached(self):
        response = self.url_open('/hadir_chat/identity', data={'ask': '1'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.text), {'user': None})
        self.assertIn('no-store', response.headers.get('Cache-Control', ''))

    def test_get_is_refused(self):
        self.assertNotEqual(self.url_open('/hadir_chat/identity').status_code, 200)
