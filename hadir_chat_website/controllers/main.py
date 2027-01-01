# -*- coding: utf-8 -*-
"""Who the website visitor is, for Hadir Chat's chat window (contract v6): asked by the page after it loads, never
part of the page, so a cached page carries no one's identity. POST only and never cached."""
from odoo import http
from odoo.http import request

NO_STORE = [('Cache-Control', 'private, no-store, max-age=0'), ('Pragma', 'no-cache'), ('Vary', 'Cookie')]


class HadirChatIdentity(http.Controller):

    @http.route('/hadir_chat/identity', type='http', auth='public', methods=['POST'], csrf=False, sitemap=False)
    def identity(self, **_kw):
        user = request.env.user
        answer = request.env['hadir.pairing'].sudo()._widget_identity(user)
        return request.make_json_response({'user': answer}, headers=NO_STORE)
