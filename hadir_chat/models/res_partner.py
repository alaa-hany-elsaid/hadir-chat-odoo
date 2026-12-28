# -*- coding: utf-8 -*-
from odoo import api, models

from .res_config_settings import client_for
from ..params import icp_get


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _hadir_phone(self):
        self.ensure_one()
        return (getattr(self, 'mobile', False) or self.phone or '').replace(' ', '') or False

    def _hadir_push(self):
        """Queue the Hadir Chat contact for after the commit: saving never waits for Hadir."""
        if icp_get(self.env['ir.config_parameter'].sudo(), 'hadir_chat.sync_contacts') not in ('True', '1', True):
            return
        wanted = self.filtered(lambda p: (not p.is_company or p._hadir_phone()) and (p._hadir_phone() or p.email))
        self.env['hadir.pairing']._queue_contacts(wanted)

    def _hadir_push_now(self):
        """Create or update the Hadir Chat contact (matched there by phone, email or this partner's id).
        Raises HadirError; the caller keeps it for a retry."""
        self.ensure_one()
        client_for(self.env).upsert_contact(name=self.name, phone=self._hadir_phone(), email=self.email,
                                            identifier=f'odoo-partner-{self.id}')

    @api.model_create_multi
    def create(self, vals_list):
        partners = super().create(vals_list)
        partners._hadir_push()
        return partners

    def write(self, vals):
        result = super().write(vals)
        if {'name', 'phone', 'mobile', 'email'} & set(vals):
            self._hadir_push()
            self.env['hadir.pairing']._hint('res.partner', 'changed', self)
        return result

    def action_hadir_send(self):
        self.ensure_one()
        return self.env['hadir.send.message'].action_open(self, self)
