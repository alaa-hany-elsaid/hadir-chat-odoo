# -*- coding: utf-8 -*-
"""«أرسل رسالة» (0.4.0, contract v5): the words for why a channel can or cannot send, shared by the send dialog, the
conversation reply box and the payment link. Hadir sends each row's reason in Arabic and English; a reason that comes
back only as a key (an error) is worded here, in the same words."""

from odoo import _


def reasons():
    """The v5.1 reason keys (called at use time so each string is translated in the user's language)."""
    return {
        'open_window': _('The conversation is open: you can write a normal message'),
        'human_agent_window': _("Open for a staff reply up to 7 days after the customer's last message"),
        'email_ok': _('Goes by email'),
        'sms_ok': _('Goes by SMS (charged to your account)'),
        'whatsapp_window_closed': _("Over 24 hours since the customer's last message: choose an approved template"),
        'messenger_window_closed': _("Over 24 hours since the customer's last Messenger message: you can send once they write again"),
        'instagram_window_closed': _("Over 24 hours since the customer's last Instagram message: you can send once they write again"),
        'telegram_not_started': _('The customer has not started a Telegram chat with you'),
        'not_on_channel': _('The customer has never written to you on this channel'),
        'no_phone': _('The record has no valid mobile number for this customer'),
        'no_email': _('The record has no email address for this customer'),
        'opted_out': _('The customer asked to stop messages on this channel'),
        'blocked': _('The customer is blocked in Hadir'),
        'no_template': _('This number has no approved WhatsApp template'),
        'channel_disconnected': _('The channel is not connected: reconnect it in Hadir'),
        'sms_not_configured': _('SMS is not set up in Hadir'),
        'plan_locked': _('Not available on your current plan'),
        'no_open_conversation_many_numbers': _('The customer has no open conversation and the workspace has several WhatsApp numbers: open a conversation with the customer first'),
        'no_whatsapp_number': _('The workspace has no WhatsApp number connected'),
    }


def pick_text(env, given):
    """Hadir's own {ar, en} sentence in the user's language, else None."""
    if not isinstance(given, dict):
        return None
    lang = 'ar' if (env.user.lang or env.lang or '').startswith('ar') else 'en'
    return given.get(lang) or given.get('en') or given.get('ar')


def reason_text(env, key, given=None):
    """The sentence for a reason key: Hadir's own words when it sent them, else ours, else the key itself."""
    return pick_text(env, given) or reasons().get(key or '') or (key or '')
