# -*- coding: utf-8 -*-
"""Uninstall: every key the module made is revoked and its users switched off."""
import logging
from .params import icp_get

_logger = logging.getLogger(__name__)
# The parameters that record the module's own users; kept on uninstall.
OWN_USERS = ['hadir_chat.ai_user_id', 'hadir_chat.bot_user_id']


def uninstall_hook(env_or_cr, registry=None):
    # Odoo 17+ passes env; Odoo 16 passes (cr, registry).
    if registry is not None:
        from odoo import SUPERUSER_ID, api
        env = api.Environment(env_or_cr, SUPERUSER_ID, {})
    else:
        env = env_or_cr
    keys = env['res.users.apikeys'].sudo().search([('name', '=like', 'Hadir Chat (%')])
    count = len(keys)
    keys._remove()
    params = env['ir.config_parameter'].sudo()
    ids = [int(icp_get(params, f'hadir_chat.{p}') or 0) for p in ('ai_user_id', 'bot_user_id')]
    env['res.users'].sudo().with_context(active_test=False).browse([i for i in ids if i]).exists().write({'active': False})
    # Every system parameter the module kept (pairing, secrets, rights, caches): a reinstall starts unpaired and clean,
    # never with the old pairing that Hadir no longer knows (found on Odoo 20: «No longer connected» after a reinstall).
    # Except the ids of its own two users, switched off above: a reinstall takes them back instead of refusing its own
    # logins as someone else's (Session 4 on Odoo 20, 2026-12-31: «يوجد مستخدم … لم تُنشئه هذه الوحدة» after a reinstall).
    params.search([('key', '=like', 'hadir_chat.%'), ('key', 'not in', OWN_USERS)]).unlink()
    _logger.info('Hadir Chat uninstalled: %s key(s) revoked', count)
