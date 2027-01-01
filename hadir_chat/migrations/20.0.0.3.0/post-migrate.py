# -*- coding: utf-8 -*-
"""0.3.0 (contract v4.1): no per-employee keys. Revoke every employee key the module minted; the «حاضر AI» and
automation keys stay. The old «Use Hadir Chat with my Odoo access» column is left by Odoo and no longer read."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['hadir.pairing']._revoke_employee_keys()
    cr.execute("UPDATE res_users SET hadir_link_state = NULL WHERE hadir_link_state NOT IN ('mapped', 'unmapped')")
