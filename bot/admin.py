import re
import difflib
from datetime import datetime, timezone, timedelta
from integrations.whatsapp import send_message
from integrations.meta_ads import pause_ad, resume_ad, update_budget, get_ad_stats
from integrations.sheets import log_admin_action
from bot.reports import generate_report
from bot import nlu
from bot.ad_draft import handle_draft_reply
from utils.state import get_state, set_state, pending_key

IST = timezone(timedelta(hours=5, minutes=30))

MAX_BUDGET = 90  # ₹ — hard cap
PENDING_TTL = 600  # seconds a confirmation stays valid

# ── Regex patterns ────────────────────────────────────────────────────────────
BUDGET_RE = re.compile(r'budget\s*[₹rRs\.]*\s*(\d+)', re.IGNORECASE)

# Kept as the vocabulary bot.nlu matches against; a yes/no only ever counts
# when a pending confirmation is actually waiting for it.
CONFIRM_YES = nlu.CONFIRM_YES_WORDS
CONFIRM_NO  = nlu.CONFIRM_NO_WORDS

# Answered without disturbing a confirmation that is still standing.
_READ_ONLY_INTENTS = frozenset({nlu.HELP, nlu.REPORT_ALL, nlu.STATS_SPECIFIC})

# Known command keywords for fuzzy matching
_KNOWN_COMMANDS = [
    'report', 'undo', 'help', 'band karo', 'sab band karo',
    'video chalu karo', 'poster chalu karo',
]

HELP_TEXT = (
    "📋 *Admin Commands:*\n\n"
    "🎬 *Ads:*\n"
    "• `video 2 chalu karo` — V2 chalu karo\n"
    "• `poster 1 chalu karo` — P1 chalu karo\n"
    "• `band karo` — current ad pause karo\n"
    "• `sab band karo` — saare ads band karo\n\n"
    "💰 *Budget:*\n"
    "• `budget ₹80` — daily budget set karo (max ₹90)\n\n"
    "📊 *Reports:*\n"
    "• `report` — aaj ki report\n"
    "• `video 2` — V2 ki stats\n"
    "• `poster 1` — P1 ki stats\n\n"
    "↩️ *Other:*\n"
    "• `undo` — last action undo karo\n"
    "• `help` — yeh list dekho"
)


def _get_pending(phone):
    return get_state(pending_key(phone))


def _clear_pending(phone):
    set_state(pending_key(phone), None)


def handle_admin_command(message, from_phone):
    msg_type = message.get('type', '')

    # ── Media upload ──────────────────────────────────────────────────────────
    if msg_type in ('image', 'video', 'document'):
        from integrations.creative import handle_creative_launch
        handle_creative_launch(message, from_phone)
        return

    if msg_type != 'text':
        return

    text = ((message.get('text') or {}).get('body') or '').strip()
    t = text.lower().strip()

    # ── Ad draft in progress ──────────────────────────────────────────────────
    # Ad copy can contain any word, so while a draft is open the message is an
    # answer rather than a command. `cancel` leaves; the draft also expires.
    if handle_draft_reply(from_phone, text):
        return

    pending = _get_pending(from_phone)

    # ── Expiry, before anything can act on a stale record ──────────────────────
    if pending and (datetime.now(IST).timestamp() - pending.get('createdAt', 0)) > PENDING_TTL:
        _clear_pending(from_phone)
        send_message(from_phone, "⏱️ Confirmation timeout ho gayi. Dobara command bhejein.")
        return

    decision = nlu.parse(text, {
        'pending': pending,
        'running_ad': get_state('runningAd'),
        'ad_map': get_state('adMap') or {},
    })

    # ── Pending confirmation ───────────────────────────────────────────────────
    if pending:
        if decision.intent == nlu.CONFIRM_YES:
            _clear_pending(from_phone)
            try:
                _execute(from_phone, pending)
            except Exception as e:
                print(f'Admin action error: {e}')
                send_message(from_phone, f"❌ Kaam nahi ho paya.\n\nReason: {e}")
            return

        if decision.intent in (nlu.CONFIRM_NO, nlu.NEGATED):
            _clear_pending(from_phone)
            send_message(from_phone, "Theek hai, koi action nahi liya. ✅")
            return

        if decision.intent in nlu.WRITE_INTENTS:
            # Subject changed. The old action is dropped, never executed, and
            # the new one asks for its own confirmation.
            _clear_pending(from_phone)
        elif decision.intent not in _READ_ONLY_INTENTS:
            action_desc = pending.get('action', 'action')
            send_message(
                from_phone,
                f"⚠️ Ek confirmation pending hai: *{action_desc}*\n\n"
                f"HAAN ya NAHI bhejein, ya 10 minute baad expire hogi."
            )
            return

    # ── Pending creative run ──────────────────────────────────────────────────
    if 'run' in t and get_state('pendingCreative'):
        from integrations.creative import launch_pending_creative
        launch_pending_creative(from_phone, t)
        return

    _dispatch(from_phone, text, t, decision)


def _dispatch(from_phone, text, t, decision):
    """Route a recognised intent to the handler that already implements it.

    Every branch here existed before as a regex arm; only the matching changed.
    """
    intent = decision.intent

    if intent == nlu.HELP:
        send_message(from_phone, HELP_TEXT)
        return

    if intent == nlu.REPORT_ALL:
        rpt = generate_report('live')
        send_message(from_phone, rpt)
        _log(from_phone, text, 'report', result='ok')
        return

    if intent == nlu.UNDO:
        try:
            _handle_undo(from_phone)
        except Exception as e:
            send_message(from_phone, f"❌ Undo nahi ho paya.\n\nReason: {e}")
        return

    if intent == nlu.BUDGET_SET:
        bm = BUDGET_RE.search(t)
        if bm:
            _handle_budget_command(from_phone, text, bm)
        else:
            send_message(from_phone, "💰 Budget amount bhi likhein.\nExample: `budget ₹80` (max ₹90)")
        return

    if intent == nlu.ACTIVATE_SPECIFIC:
        _confirm_switch(from_phone, decision.entity, text)
        return

    if intent == nlu.PAUSE_SPECIFIC:
        _confirm_pause_specific(from_phone, decision.entity, text)
        return

    if intent == nlu.PAUSE_CURRENT:
        current = get_state('runningAd')
        if not current:
            send_message(from_phone, "Abhi koi ad chal nahi raha.")
            return
        _request_confirm(from_phone, {'action': 'pause', 'adCode': current},
                         f"Ad *{current}* band karna hai? HAAN / NAHI", text)
        return

    if intent == nlu.PAUSE_ALL:
        _request_confirm(from_phone, {'action': 'pause_all'},
                         "Saare ads band karne hain? HAAN / NAHI", text)
        return

    if intent == nlu.STATS_SPECIFIC:
        stats = get_ad_stats(decision.entity)
        send_message(from_phone, _format_stats(decision.entity, stats))
        return

    if intent == nlu.GREETING:
        send_message(from_phone, "Namaste! 🙏 Kya karna hai? `help` bhejein commands ke liye.")
        return

    if intent == nlu.NEGATED:
        send_message(from_phone, decision.clarify or "Theek hai, koi action nahi liya. ✅")
        return

    # AMBIGUOUS, or an UNKNOWN the parser could say something specific about.
    if decision.clarify:
        send_message(from_phone, decision.clarify)
        return

    _handle_unknown(from_phone, t)


# ── Budget handling ──────────────────────────────────────────────────────────

def _handle_budget_command(from_phone, original_text, match):
    amount = int(match.group(1))

    if amount <= 0:
        send_message(from_phone, "❌ Budget 0 ya negative nahi ho sakta.")
        return

    if amount > MAX_BUDGET:
        send_message(
            from_phone,
            f"❌ Budget ₹{amount} allowed nahi hai.\n\n"
            f"Maximum budget ₹{MAX_BUDGET} hai. Koi aur amount try karein."
        )
        return

    old_budget = get_state('dailyBudget') or 'N/A'
    _request_confirm(
        from_phone,
        {'action': 'budget', 'amount': amount, 'oldAmount': old_budget},
        f"Daily budget *₹{old_budget}* → *₹{amount}* karna hai? HAAN / NAHI",
        original_text,
    )


# ── Confirmation helpers ──────────────────────────────────────────────────────

def _request_confirm(from_phone, action_data, msg, request_text=''):
    now = datetime.now(IST).timestamp()
    action_data['phone'] = from_phone
    action_data['createdAt'] = now
    action_data['expiresAt'] = now + PENDING_TTL
    action_data['status'] = 'awaiting_confirmation'
    if request_text:
        action_data['originalRequest'] = request_text
    set_state(pending_key(from_phone), action_data)
    send_message(from_phone, msg)


def _confirm_pause_specific(from_phone, ad_code, original_text=''):
    """Pause one named ad.

    A different intent from pausing whatever happens to be live: the old
    whole-string fuzzy match scored "V2 pause karo" against "pause karo" and
    paused the running ad instead of V2.
    """
    ad_map = get_state('adMap') or {}

    if ad_code not in ad_map:
        available = ', '.join(sorted(ad_map.keys())) or 'koi ad registered nahi'
        send_message(from_phone, f"❌ *{ad_code}* nahi mila.\nAvailable ads: {available}")
        return

    if get_state('runningAd') != ad_code:
        send_message(from_phone, f"ℹ️ *{ad_code}* already band hai.")
        return

    _request_confirm(from_phone, {'action': 'pause', 'adCode': ad_code},
                     f"Ad *{ad_code}* band karna hai? HAAN / NAHI", original_text)


def _confirm_switch(from_phone, new_code, original_text):
    ad_map = get_state('adMap') or {}

    if new_code not in ad_map:
        available = ', '.join(sorted(ad_map.keys())) or 'koi ad registered nahi'
        send_message(from_phone, f"❌ *{new_code}* nahi mila.\nAvailable ads: {available}")
        return

    current = get_state('runningAd')

    if current == new_code:
        send_message(from_phone, f"ℹ️ *{new_code}* already chal raha hai.")
        return

    warning = ''
    if current:
        start_date = get_state('adStartDate')
        if start_date:
            try:
                days = (datetime.now(IST) - datetime.fromisoformat(start_date)).days
                if days < 7:
                    warning = f"⚠️ *Warning:* {current} sirf {days} din se chal raha hai (min 7 din recommended).\n\n"
            except Exception:
                pass

    msg = (
        f"{warning}*{current}* band karke *{new_code}* chalu karna hai? HAAN / NAHI"
        if current else
        f"*{new_code}* chalu karna hai? HAAN / NAHI"
    )
    _request_confirm(from_phone, {'action': 'switch', 'from': current, 'to': new_code},
                     msg, original_text)


# ── Execute confirmed action ─────────────────────────────────────────────────

def _set_last_action(action):
    """Shared storage, not a global: gunicorn runs several workers and Render
    restarts them often, so a module-level variable loses undo almost always."""
    set_state('lastAction', action)


def _get_last_action():
    return get_state('lastAction')


def _execute(from_phone, pending):
    action = pending['action']

    if action == 'switch':
        new_code = pending['to']
        old_code = pending.get('from')

        resume_ad(new_code)
        _set_last_action({'type': 'switch', 'from': old_code, 'to': new_code})
        set_state('runningAd', new_code)
        set_state('adStartDate', datetime.now(IST).isoformat())

        if old_code and old_code != new_code:
            try:
                pause_ad(old_code)
            except Exception as e:
                raise Exception(
                    f"{new_code} live hai lekin {old_code} band nahi hua — dono par paisa kharch ho sakta hai! "
                    f"Ads Manager mein {old_code} band karein. ({e})"
                )

        msg = f"✅ *{new_code}* ab live hai!" + (f" {old_code} band ho gaya." if old_code else "")
        send_message(from_phone, msg)
        _log(from_phone, f'switch to {new_code}', 'switch', ad_code=new_code,
             old_state=old_code, new_state=new_code, result='ok')

    elif action == 'pause':
        ad_code = pending['adCode']
        pause_ad(ad_code)
        _set_last_action({'type': 'pause', 'adCode': ad_code})
        set_state('runningAd', None)
        send_message(from_phone, f"✅ *{ad_code}* band ho gaya. Undo ke liye `undo` bhejein.")
        _log(from_phone, f'pause {ad_code}', 'pause', ad_code=ad_code,
             old_state='ACTIVE', new_state='PAUSED', result='ok')

    elif action == 'pause_all':
        current = get_state('runningAd')
        if current:
            pause_ad(current)
        _set_last_action({'type': 'pause_all', 'adCode': current})
        set_state('runningAd', None)
        send_message(from_phone, "✅ Saare ads band ho gaye. Wapas laane ke liye `undo` bhejein.")
        _log(from_phone, 'sab band karo', 'pause_all', ad_code=current,
             old_state='ACTIVE', new_state='PAUSED', result='ok')

    elif action == 'budget':
        amount = pending['amount']
        update_budget(amount)
        old_amount = pending.get('oldAmount', 'N/A')
        _set_last_action({'type': 'budget', 'oldAmount': old_amount, 'newAmount': amount})
        set_state('dailyBudget', amount)
        send_message(from_phone, f"✅ Daily budget ₹{amount} ho gaya.")
        _log(from_phone, f'budget {amount}', 'budget',
             old_state=f'₹{old_amount}', new_state=f'₹{amount}', result='ok')

    elif action == 'launch_creative':
        from integrations.creative import launch_creative_after_confirm
        launch_creative_after_confirm(from_phone, pending)


# ── Undo ─────────────────────────────────────────────────────────────────────

def _handle_undo(from_phone):
    last = _get_last_action()
    if not last:
        send_message(from_phone, "Koi recent action nahi hai jo undo ho sake.")
        return

    t = last['type']
    if t == 'switch':
        old = last.get('from')
        new = last['to']
        if old:
            resume_ad(old)
        pause_ad(new)
        set_state('runningAd', old)
        send_message(
            from_phone,
            (f"✅ Undo ho gaya. *{old}* wapas live, *{new}* band."
             if old else f"✅ Undo ho gaya. *{new}* band ho gaya."),
        )
        _log(from_phone, 'undo', 'undo', result='ok')

    elif t in ('pause', 'pause_all'):
        ad_code = last.get('adCode')
        if ad_code:
            resume_ad(ad_code)
            set_state('runningAd', ad_code)
            send_message(from_phone, f"✅ Undo ho gaya. *{ad_code}* wapas live.")
            _log(from_phone, 'undo', 'undo', result='ok')
        else:
            send_message(from_phone, "Undo karne ke liye koi ad nahi mila.")

    elif t == 'budget':
        old = last.get('oldAmount')
        if old and old != 'N/A':
            update_budget(int(old))
            set_state('dailyBudget', old)
            send_message(from_phone, f"✅ Undo ho gaya. Budget wapas ₹{old}.")
            _log(from_phone, 'undo', 'undo', result='ok')
        else:
            send_message(from_phone, "Purana budget nahi pata — undo nahi ho sakta.")

    _set_last_action(None)


# ── Unknown command with fuzzy suggestion ────────────────────────────────────

_UNKNOWN_REPLIES = (
    "Samajh nahi aaya. `help` bhejein commands dekhne ke liye.",
    "Yeh command nahi hai 🤔 `help` bhejein poori list ke liye.",
    "Hmm, pata nahi yeh kya hai. `help` se saare commands dikh jayenge.",
)


def _handle_unknown(from_phone, text):
    from bot.validation import is_greeting, pick

    # Before the fuzzy match: "hello" scores 0.67 against "help" and would
    # otherwise come back as a typo suggestion.
    if is_greeting(text):
        send_message(from_phone, "Namaste! 🙏 Kya karna hai? `help` bhejein commands ke liye.")
        return

    # Never offer a wider scope than the message asked for. Whole-string
    # matching rated "isse band kro" closest to "sab band karo", so a one-ad
    # request was answered with a suggestion to stop every ad.
    candidates = _KNOWN_COMMANDS
    if not nlu.has_scope_word(text):
        candidates = [c for c in _KNOWN_COMMANDS if 'sab ' not in c]

    close = difflib.get_close_matches(text, candidates, n=1, cutoff=0.6)
    if close:
        send_message(
            from_phone,
            f"🤔 Kya aapka matlab tha: *{close[0]}*?\n\n"
            f"Confirm karne ke liye exactly yeh likhein, ya `help` bhejein commands list ke liye."
        )
    else:
        # Rotate so a run of unknown messages does not get the same line each time
        count = (get_state('unknownCount') or 0) + 1
        set_state('unknownCount', count)
        send_message(from_phone, pick(_UNKNOWN_REPLIES, count - 1))


# ── Helpers ───────────────────────────────────────────────────────────────────

def _format_stats(ad_code, stats):
    if not stats:
        return f"{ad_code} ke liye koi data nahi mila."
    hot = stats.get('hotLeads', 0)
    cost = f"₹{stats.get('costPerHotLead')}" if stats.get('costPerHotLead') else "–"
    return (
        f"📊 *{ad_code} Stats*\n\n"
        f"Status: {stats.get('status', 'N/A')}\n"
        f"Spend: ₹{stats.get('spend', 0)}\n"
        f"Leads: {stats.get('leads', 0)}\n"
        f"Hot Leads: {hot} 🔥\n"
        f"Cost/Hot Lead: {cost}"
    )


def _log(phone, command, action, ad_code=None, old_state=None, new_state=None, result='ok', error=None):
    try:
        log_admin_action(
            phone=phone,
            command=command,
            action=action,
            ad_code=ad_code,
            old_state=old_state,
            new_state=new_state,
            result=result,
            error=error,
        )
    except Exception as e:
        print(f"Action log error: {e}")
