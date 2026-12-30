# -*- coding: utf-8 -*-
from odoo import api, models

from .res_config_settings import client_for
from ..params import icp_get


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _hadir_phone(self):
        self.ensure_one()
        return (getattr(self, 'mobile', False) or self.phone or '').replace(' ', '') or False

    def _hadir_may_send(self):
        """Never send a private address (Odoo 16 `type = private`, an employee's home address), an
        archived partner, or the partner of an internal user."""
        self.ensure_one()
        if getattr(self, 'type', '') == 'private' or not self.active:
            return False
        return not self.sudo().with_context(active_test=False).user_ids.filtered(lambda u: not u.share)

    def _hadir_push(self):
        """Queue the Hadir Chat contact for after the commit: saving never waits for Hadir."""
        if not self.env['hadir.pairing'].sudo()._sync_contacts_on() and icp_get(
                self.env['ir.config_parameter'].sudo(), 'hadir_chat.sync_contacts') not in ('True', '1', True):
            return
        wanted = self.filtered(lambda p: p._hadir_may_send() and (not p.is_company or p._hadir_phone()) and (p._hadir_phone() or p.email))
        self.env['hadir.pairing']._queue_contacts(wanted)

    def _hadir_contact_row(self):
        """One customer for Hadir Chat (contract v3 §13): every phone and email and the useful fields."""
        self.ensure_one()
        phones = [p for p in dict.fromkeys([(getattr(self, 'mobile', False) or ''), self.phone or '']) if p]
        commercial = self.commercial_partner_id
        return {
            'external_id': self.id,
            'name': self.name,
            'phones': [p.replace(' ', '') for p in phones],
            'emails': [self.email] if self.email else [],
            'custom_attributes': {k: v for k, v in {
                'odoo_partner': self.id,
                'company': commercial.name if commercial and commercial != self else (self.name if self.is_company else None),
                'tags': ', '.join(self.category_id.mapped('name')) or None,
                'tax_id': self.vat or None,
                'city': self.city or None,
                'language': self.lang or None,
            }.items() if v},
        }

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
        # Contact fields, and (module freeze 2026-12-30, Session 4 H5) salesperson, credit limit, payment terms, tags,
        # company and archiving.
        if {'name', 'phone', 'mobile', 'email', 'user_id', 'credit_limit', 'property_payment_term_id', 'category_id',
                'parent_id', 'active'} & set(vals):
            self._hadir_push()
            self.env['hadir.pairing']._hint('res.partner', 'changed', self)
        return result

    def action_hadir_send(self):
        self.ensure_one()
        return self.env['hadir.send.message'].action_open(self, self)

    def action_hadir_conversations(self):
        """The customer's Hadir Chat conversations, with a reply from here (owner item 6)."""
        self.ensure_one()
        return self.env['hadir.conversations'].action_open(self)
