# Part of Hadir Chat. See LICENSE file for full copyright and licensing details.
"""ir.config_parameter access that works on every supported Odoo.

Odoo 20 replaced get_param/set_param with typed getters and setters (get_str, set_str, ...).
get_str returns the stored text exactly as get_param did, and set_str(key, False) clears the
value as set_param(key, False) did, so the module keeps one behaviour on 16 to 20.
"""


import logging

import psycopg2

_logger = logging.getLogger(__name__)


def icp_get(params, key, default=''):
    """The parameter's stored text, or default. `params` is env['ir.config_parameter'] (sudo as needed)."""
    if hasattr(params, 'get_str'):
        return params.get_str(key, default)
    return params.get_param(key, default)


def icp_set(params, key, value):
    """Store value as text; a falsy value clears the parameter.

    Under a savepoint: two transactions that create the same new parameter at once (the heartbeat cron beside a
    request, two requests filling one cache) both insert it, and the second hit the unique key and aborted its whole
    transaction (found on Odoo 20, final round). The one that loses keeps the other's value this time, says so in the
    log, and writes again on its next run."""
    setter = params.set_str if hasattr(params, 'set_str') else params.set_param
    try:
        with params.env.cr.savepoint():
            return setter(key, value or False)
    except psycopg2.IntegrityError:
        _logger.info('Hadir Chat: %s was created by another transaction at the same moment; kept that value.', key)
        return False
