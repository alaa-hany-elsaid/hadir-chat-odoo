# -*- coding: utf-8 -*-
from odoo import _, models
from odoo.exceptions import AccessError
from .hadir_money import _can_read


def _hadir_share_token(records):
    """The portal share token of each record, made if it was never shared, for Hadir Chat's own users only.

    Hadir Chat's engine sends the customer the document's PDF through Odoo's portal link; its automation user
    may read accounting but not write it, and Odoo's own _portal_ensure_token() cannot be called over the API.
    The caller must be one of the module's technical users and must be able to read each record (multi-company
    and record rules apply as usual); only the token is written, by Odoo's own method."""
    pairing = records.env['hadir.pairing'].sudo()
    if records.env.uid not in pairing._technical_ids():
        raise AccessError(_('Only Hadir Chat may ask for this.'))
    _can_read(records)  # 16-17 have check_access_rights / check_access_rule only
    return {rec.id: rec._portal_ensure_token() for rec in records}


class AccountMove(models.Model):
    _inherit = 'account.move'

    def action_hadir_send(self):
        self.ensure_one()
        return self.env['hadir.send.message'].action_open(self.partner_id, self)

    def action_hadir_conversations(self):
        """The customer's Hadir Chat conversations, with a reply from here (owner item 6)."""
        self.ensure_one()
        return self.env['hadir.conversations'].action_open(self.partner_id)

    def action_hadir_payment_link(self):
        self.ensure_one()
        return self.env['hadir.pairing']._customer_link('pay', self)

    def hadir_share_token(self):
        """{id: token} for Hadir Chat's PDF link (contract R10); see _hadir_share_token."""
        return _hadir_share_token(self)
