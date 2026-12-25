import os
import re
from integrations.whatsapp import set_reply_number
from bot.lead import handle_lead_message
from bot.admin import handle_admin_command
from utils.state import user_lock


def _normalize_phone(phone: str) -> str:
    """Normalize any Indian phone format to 91XXXXXXXXXX (12 digits)."""
    digits = re.sub(r'\D', '', phone)
    if len(digits) == 10:
        return '91' + digits
    if len(digits) == 11 and digits.startswith('0'):
        return '91' + digits[1:]
    if len(digits) == 12 and digits.startswith('91'):
        return digits
    if len(digits) == 13 and digits.startswith('091'):
        return digits[1:]
    return digits


def _get_admin_phones() -> list:
    phones = []
    for key in ('CLIENT_PHONE', 'CLIENT_PHONE_2'):
        raw = os.getenv(key, '')
        if raw:
            phones.append(_normalize_phone(raw))
    return phones


def handle_incoming_message(message, contact=None, metadata=None):
    from_phone = message.get('from', '')
    if not from_phone:
        return

    received_on = (metadata or {}).get('phone_number_id', '')
    set_reply_number(received_on)

    normalized = _normalize_phone(from_phone)
    admin_phones = _get_admin_phones()

    # One person's messages are handled one at a time. Everything downstream
    # is read-modify-write on a shared session or pending-confirmation record,
    # and two webhooks a second apart arrive on two threads.
    with user_lock(from_phone):
        if normalized in admin_phones:
            handle_admin_command(message, normalized)
        else:
            handle_lead_message(message, from_phone)
