# -*- coding: utf-8 -*-
"""The data one website page needs to start Hadir Chat, made on the server (contract R9)."""
import json

from odoo import api, models
from odoo.http import request


class Website(models.Model):
    _inherit = 'website'

    @api.model
    def hadir_chat_page_json(self, main_object=None):
        """The page data as JSON, or '' when the chat is off, unpaired, not on the plan, or this page is left out."""
        if not request or not getattr(request, 'httprequest', None):
            return ''
        env = request.env
        user = env.user
        partner = user.partner_id if not user._is_public() else None
        product = main_object if getattr(main_object, '_name', '') == 'product.template' else None
        data = env['hadir.pairing'].sudo()._widget_page_data(request.httprequest.path, env.lang or 'en_US', user, partner, product)
        return json.dumps(data) if data else ''
