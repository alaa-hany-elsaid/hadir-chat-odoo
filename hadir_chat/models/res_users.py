# -*- coding: utf-8 -*-
from odoo import fields, models


class ResUsers(models.Model):
    """Who a reply sent from Odoo is attributed to in Hadir Chat (contract v4.1 §3). Mapped automatically when the
    Odoo login is the employee's Hadir Chat email, or by a Hadir Chat administrator. It grants nothing: what staff may
    see or do is decided by Hadir Chat's own permissions."""
    _inherit = 'res.users'

    hadir_link_state = fields.Selection(
        [('mapped', 'Mapped to a Hadir Chat member'), ('unmapped', 'Not mapped')],
        string='Hadir Chat', readonly=True, copy=False,
        help='Who a reply sent from Odoo is attributed to in Hadir Chat. Set in Hadir Chat; it grants nothing.')
