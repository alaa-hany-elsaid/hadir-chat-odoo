# -*- coding: utf-8 -*-
"""CRM hints for Hadir Chat (contract §1: crm.lead created, stage changed). Sent after commit; the engine re-reads."""
from odoo import api, models


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    @api.model_create_multi
    def create(self, vals_list):
        leads = super().create(vals_list)
        self.env['hadir.pairing']._hint('crm.lead', 'created', leads)
        return leads

    def write(self, vals):
        result = super().write(vals)
        if 'stage_id' in vals:
            self.env['hadir.pairing']._hint('crm.lead', 'stage changed', self)
        return result
