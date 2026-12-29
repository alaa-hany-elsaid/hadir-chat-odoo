# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import AccessError


class ResUsers(models.Model):
    """«Use Hadir Chat with my Odoo access»: the employee's own choice. Without it the
    module makes no key for them, administrators included; unticking it revokes the key."""

    _inherit = 'res.users'

    hadir_link_state = fields.Selection(
        [('linked', 'Linked'), ('pending_confirmation', 'Waiting for your confirmation in Hadir Chat'), ('unlinked', 'Not linked')],
        string='Hadir Chat link', readonly=True, copy=False,
        help='Hadir Chat links an employee by their Odoo login, and the employee confirms the link inside Hadir Chat.')
    hadir_key_opt_in = fields.Boolean(
        string='Use Hadir Chat with my Odoo access',
        help='Hadir Chat may act in Odoo as you (your own access rights) when you work from Hadir Chat. '
             'Only you can turn this on.',
        copy=False)

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ['hadir_key_opt_in', 'hadir_link_state']

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + ['hadir_key_opt_in']

    def write(self, vals):
        if vals.get('hadir_key_opt_in') and not self.env.su and (self - self.env.user):
            raise AccessError(_('Only the employee can turn on «Use Hadir Chat with my Odoo access» for themselves.'))
        result = super().write(vals)
        if 'hadir_key_opt_in' in vals and not vals['hadir_key_opt_in']:
            store = self.env['hadir.member.key'].sudo().search([('user_id', 'in', self.ids), ('role', '=', 'member')])
            for rec in store:
                self.env['hadir.pairing']._revoke(rec.apikey_id)
            store.unlink()
        return result
