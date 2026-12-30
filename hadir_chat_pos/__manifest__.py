# -*- coding: utf-8 -*-
{
    'name': 'WhatsApp Inbox Connector: Point of Sale',
    'summary': 'Installed by itself with Point of Sale: tells Hadir Chat about till sales, payments and refunds.',
    'version': '19.0.0.3.0',
    'category': 'Hidden',
    'author': 'Hadir Chat',
    'website': 'https://hadir.chat',
    'license': 'LGPL-3',
    'depends': ['hadir_chat', 'point_of_sale'],
    'data': ['security/ir.model.access.csv'],
    'auto_install': True,
    'installable': True,
    'application': False,
}
