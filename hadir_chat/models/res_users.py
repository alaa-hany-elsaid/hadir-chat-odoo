# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo import _, fields, models
from odoo.exceptions import AccessError


class ResUsers(models.Model):
    """«Use Hadir Chat with my Odoo access»: the employee's own choice. Without it the
    module makes no key for them, administrators included; unticking it revokes the key."""

    _inherit = 'res.users'

    hadir_link_state = fields.Selection(
        [('linked', 'Linked'), ('pending_confirmation', 'Waiting for your confirmation in Hadir Chat'), ('unlinked', 'Not linked'), ('no_match', 'No Hadir Chat member to link')],
        string='Hadir Chat link', readonly=True, copy=False,
        help='Hadir Chat links an employee by their Odoo login, and the employee confirms the link inside Hadir Chat.')
    hadir_link_code = fields.Char(
        string='Code from Hadir Chat', compute='_compute_hadir_link_code', inverse='_inverse_hadir_link_code',
        help='After you pressed «تأكيد» in Hadir Chat, it shows a 6-character code (10 minutes). Type it here and save.')

    def _compute_hadir_link_code(self):
        for user in self:
            user.hadir_link_code = False

    def _inverse_hadir_link_code(self):
        for user in self:
            if user.hadir_link_code:
                if user != self.env.user:
                    raise UserError(_('Only you can link your own account.'))
                self.env['hadir.pairing']._complete_my_link(user.hadir_link_code)

    hadir_key_opt_in = fields.Boolean(
        string='Use Hadir Chat with my Odoo access',
        help='Hadir Chat may act in Odoo as you (your own access rights) when you work from Hadir Chat. '
             'Only you can turn this on.',
        copy=False)

    def action_hadir_link_my_account(self):
        """The employee's own «Link my account to Hadir Chat» button (preferences)."""
        self.ensure_one()
        if self != self.env.user:
            raise UserError(_('Only you can link your own account.'))
        answer = self.env['hadir.pairing']._link_my_account()
        # Open the link; after «تأكيد» there, Hadir shows the code to type in «Code from Hadir Chat» here.
        return {'type': 'ir.actions.act_url', 'url': answer.get('url') or '', 'target': 'new'}

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ['hadir_key_opt_in', 'hadir_link_state', 'hadir_link_code']

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + ['hadir_key_opt_in', 'hadir_link_code']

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
