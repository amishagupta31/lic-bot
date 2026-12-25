"""Guided metadata capture before an uploaded creative becomes an ad.

Meta rejected an ad whose headline and body the bot had filled in itself —
headline "LIC Bima Sakhi V3", body the built-in default caption — and the admin
never saw either value before the ad existed. This module asks for them one
question at a time, and nothing reaches Meta until the admin has seen the whole
draft and confirmed it.

Only the three fields the Marketing API call can actually carry are asked for:
primary text, headline and description. Call-to-action is fixed to
WHATSAPP_MESSAGE by the ad set, the ad name comes from the ad code, and budget
and audience live on the ad set rather than the creative — so none of those are
invented here as questions.
"""

import time

from integrations.whatsapp import send_message
from integrations.claude_client import review_caption
from utils.state import get_state, set_state, next_ad_code, pending_key

DRAFT_TTL = 1800  # 30 minutes — long enough to compose ad copy on a phone

# Meta's own guidance. Longer text is accepted but truncated in most placements.
MAX_PRIMARY_TEXT = 1000
MAX_HEADLINE = 40
MAX_DESCRIPTION = 90

CANCEL_WORDS = {'cancel', 'cancel karo', 'cancel kro', 'abort', 'chhod do',
                'chod do', 'rehne do', 'rehne de', 'draft cancel'}
KEEP_WORDS = {'same', 'yahi', 'yehi', 'wahi', 'default', 'ok', 'okay',
              'theek hai', 'thik hai', 'haan', 'ji', 'yes'}
SKIP_WORDS = {'skip', 'nahi', 'nhi', 'no', 'na', 'khali', 'blank', 'chhodo',
              'chodo', 'kuch nahi', '-'}

_STEP_ORDER = ('primary_text', 'headline', 'description')


def draft_key(phone):
    return f'adDraft:{phone}'


def get_draft(phone):
    draft = get_state(draft_key(phone))
    if not draft:
        return None
    if time.time() > draft.get('expiresAt', 0):
        clear_draft(phone)
        return None
    return draft


def clear_draft(phone):
    set_state(draft_key(phone), None)


def _save(phone, draft):
    set_state(draft_key(phone), draft)


def has_draft(phone):
    return get_draft(phone) is not None


# ── Starting a draft ─────────────────────────────────────────────────────────

def start_draft(phone, media_type, media_id, caption_hint=''):
    """Called once the uploaded media has passed format checks."""
    now = time.time()
    _save(phone, {
        'mediaType': media_type,
        'mediaId': media_id,
        'step': 'primary_text',
        'primaryText': None,
        'headline': None,
        'description': None,
        'suggested': caption_hint or '',
        'phone': phone,
        'createdAt': now,
        'expiresAt': now + DRAFT_TTL,
    })

    kind = 'Video' if media_type == 'video' else 'Poster'
    msg = (
        f"📥 {kind} mil gaya.\n\n"
        f"Ad banane se pehle 3 details chahiye. Beech mein rokna ho toh "
        f"`cancel` bhejein.\n\n"
        f"*1/3 — Primary text*\nAd ka main message jo logon ko dikhega."
    )
    if caption_hint:
        msg += (f"\n\nAbhi yeh hai:\n_{caption_hint}_\n\n"
                f"Yahi rakhna hai toh `same` bhejein, warna naya text likhein.")
    send_message(phone, msg)


# ── Answering the questions ──────────────────────────────────────────────────

def handle_draft_reply(phone, text):
    """Returns True when the message was consumed as an answer to the draft.

    While a draft is open every text message is an answer, because ad copy can
    contain any word at all — intercepting commands here would make it
    impossible to write a caption containing "report" or "band karo". `cancel`
    is the way out, and the draft expires on its own after 30 minutes.
    """
    draft = get_draft(phone)
    if not draft:
        return False

    value = (text or '').strip()
    low = value.lower()

    if low in CANCEL_WORDS:
        clear_draft(phone)
        send_message(phone, "Draft cancel ho gaya — koi ad nahi bana. ✅")
        return True

    step = draft.get('step')

    if step == 'primary_text':
        _answer_primary_text(phone, draft, value, low)
    elif step == 'headline':
        _answer_headline(phone, draft, value)
    elif step == 'description':
        _answer_description(phone, draft, value, low)
    else:
        # Unknown step — a record from an older deploy. Drop it rather than
        # guessing what it meant.
        clear_draft(phone)
        send_message(phone, "Draft samajh nahi aaya, cancel kar diya. Media dobara bhejein.")
    return True


def _answer_primary_text(phone, draft, value, low):
    if low in KEEP_WORDS and draft.get('suggested'):
        value = draft['suggested']

    if not value:
        send_message(phone, "Primary text khaali nahi ho sakta. Ad ka message likhein.")
        return
    if len(value) > MAX_PRIMARY_TEXT:
        send_message(phone, f"Primary text {len(value)} characters ka hai — "
                            f"{MAX_PRIMARY_TEXT} se chhota rakhein.")
        return

    draft['primaryText'] = value
    draft['step'] = 'headline'
    _save(phone, draft)
    send_message(
        phone,
        f"✅ Primary text save hua.\n\n"
        f"*2/3 — Headline*\nEk chhoti line, max {MAX_HEADLINE} characters.\n"
        f"Jaise: _Bima Sakhi — Karnal_",
    )


def _answer_headline(phone, draft, value):
    if not value:
        send_message(phone, "Headline khaali nahi ho sakti. Ek chhoti line likhein.")
        return
    if len(value) > MAX_HEADLINE:
        send_message(phone, f"Headline {len(value)} characters ki hai — "
                            f"max {MAX_HEADLINE} chalti hai. Chhoti karke bhejein.")
        return

    draft['headline'] = value
    draft['step'] = 'description'
    _save(phone, draft)
    send_message(
        phone,
        f"✅ Headline save hui.\n\n"
        f"*3/3 — Description*\nHeadline ke neeche chhoti line, max "
        f"{MAX_DESCRIPTION} characters.\nNahi chahiye toh `skip` bhejein.",
    )


def _answer_description(phone, draft, value, low):
    if low in SKIP_WORDS:
        value = ''
    elif len(value) > MAX_DESCRIPTION:
        send_message(phone, f"Description {len(value)} characters ka hai — "
                            f"max {MAX_DESCRIPTION}. Chhota karke bhejein.")
        return

    draft['description'] = value
    _save(phone, draft)
    _review_and_confirm(phone, draft)


# ── Compliance review, then confirmation ─────────────────────────────────────

def _review_and_confirm(phone, draft):
    send_message(phone, "🔍 Caption check ho raha hai...")
    review = review_caption(draft['primaryText'])

    if review.get('reviewFailed'):
        clear_draft(phone)
        send_message(phone, "❌ Caption check nahi ho paya, isliye ad nahi banaya.\n\n"
                            "Thodi der baad media dobara bhejein.")
        return

    if review.get('hasRiskyContent'):
        # The copy is the problem, not the draft — keep the headline and
        # description and ask only for new text.
        draft['step'] = 'primary_text'
        draft['suggested'] = ''
        _save(phone, draft)
        msg = f"⚠️ Caption mein issue mila:\n\n{review.get('warning', 'Content issue')}"
        if review.get('suggestion'):
            msg += f"\n\n💡 Suggestion: {review['suggestion']}"
        msg += "\n\nNaya primary text bhejein, ya `cancel` karein."
        send_message(phone, msg)
        return

    _queue_confirmation(phone, draft)


def _queue_confirmation(phone, draft):
    ad_code = next_ad_code('V' if draft['mediaType'] == 'video' else 'P')
    now = time.time()

    set_state(pending_key(phone), {
        'action': 'launch_creative',
        'adCode': ad_code,
        'mediaType': draft['mediaType'],
        'mediaId': draft['mediaId'],
        'caption': draft['primaryText'],
        'headline': draft['headline'],
        'description': draft['description'] or '',
        'phone': phone,
        'createdAt': now,
        'expiresAt': now + 600,
        'status': 'awaiting_confirmation',
        'originalRequest': f"{draft['mediaType']} upload",
    })
    clear_draft(phone)

    send_message(phone, _summary(ad_code, draft))


def _summary(ad_code, draft):
    description = draft.get('description') or '—'
    return (
        f"📋 *Ad draft — {ad_code}*\n\n"
        f"*Primary text:*\n{draft['primaryText']}\n\n"
        f"*Headline:* {draft['headline']}\n"
        f"*Description:* {description}\n"
        f"*Button:* WhatsApp par message\n\n"
        f"Ad *PAUSED* banega — chalu aap baad mein karenge.\n\n"
        f"Bana dein? *HAAN* / *NAHI*"
    )
