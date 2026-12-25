import re
from bot.flow import FLOW_STEPS, EXIT_MESSAGES, COMM_MAYBE_EXPLANATION
from bot.geo import classify_place, NEAR, FAR
from bot.scoring import score_session, GATE_FAILURES
from bot.sessions import (
    get_session, set_session, delete_session, new_session,
    save_history, get_history, delete_history,
    set_opted_out, is_opted_out, clear_opted_out,
)
from bot.notifications import send_lead_alert, send_help_request
from bot.validation import (
    MAX_RETRIES, BUTTON_NUDGES, NAME_NUDGES, OFFTOPIC_ACKS,
    CUSTOMER_HELP, STOP_MESSAGE, HUMAN_HELP_MESSAGE,
    detect_command, is_bare_greeting, is_greeting, normalize, pick, validate_name,
)
from integrations.whatsapp import send_message, send_buttons
from integrations.sheets import save_lead
from utils.state import ad_code_for_id

QUESTION_RE = re.compile(
    r'\b(kya|kitna|kitni|kitne|kaisa|kaise|kyun|kab|kahan|salary|paise|income|stipend|fees?|kamai)\b|\?',
    re.IGNORECASE,
)

AD_CODE_RE = re.compile(r'\bhi\s+([PV]\d+)\b', re.IGNORECASE)


def _referral_ad_code(message):
    """Attribute a lead from the click-to-WhatsApp referral WhatsApp attaches
    to the first message after an ad click.

    The text match below only works for image ads, whose wa.me link carries a
    prefilled "Hi P1"; video ads open an empty chat, so every video lead was
    logged as Unknown and dropped out of the per-ad reports. The referral names
    the ad by its Meta ID regardless of creative type, and does not depend on
    the person leaving the prefilled text alone.
    """
    referral = message.get('referral') or {}
    if not referral:
        return None

    # source_type is "ad" for a paid click and "post" for an organic one.
    source_type = (referral.get('source_type') or '').lower()
    if source_type and source_type != 'ad':
        return None

    source_id = referral.get('source_id')
    code = ad_code_for_id(source_id)
    if not code and source_id:
        # An ad built outside the bot has no code. Worth seeing in the logs:
        # it is the difference between an unmapped ad and no referral at all.
        print(f'[attribution] referral from unmapped ad id {source_id}')
    return code


def _is_question(text):
    return bool(QUESTION_RE.search(text))


# Topic keywords are nouns, never bare quantity words: 'kitna' used to sit in the
# earnings list, so "exam kitna mushkil hai" came back with the salary table.
APPROVED_ANSWERS = (
    (('fees', 'fee', '860', 'kharcha', 'kharch', 'charge'),
     "📋 *Fees:*\n\n"
     "Registration fee sirf *₹860* (ek baar).\n"
     "IC-38 training bilkul free hai."),

    (('stipend', 'salary', 'kamai', 'income', 'paisa', 'paise', 'commission',
      'tankhwah', 'kamayenge', 'earning'),
     "💰 *Kamai details:*\n\n"
     "• Year 1: ₹7,000/mahina stipend\n"
     "• Year 2: ₹6,000/mahina\n"
     "• Year 3: ₹5,000/mahina\n"
     "+ Har policy par alag commission\n\n"
     "Yeh fixed salary nahi hai — stipend + commission structure hai."),

    (('exam', 'ic-38', 'ic38', 'ic 38', 'training', 'padhai', 'test'),
     "📖 *Training aur exam:*\n\n"
     "IC-38 training bilkul *free* hai.\n"
     "Exam online hota hai.\n"
     "Training ke baad LIC appointment letter milta hai."),

    (('document', 'documents', 'certificate', 'kagaz', 'papers', 'marksheet'),
     "📄 *Documents:*\n\n"
     "10th pass ka certificate chahiye.\n"
     "Baaki details hamari team call par bata degi."),

    (('process', 'shuru', 'start', 'joining', 'join', 'steps', 'registration'),
     "📋 *Process:*\n\n"
     "1. Registration (₹860 ek baar)\n"
     "2. IC-38 training (free)\n"
     "3. Exam (online)\n"
     "4. LIC appointment letter"),

    (('ghar se', 'ghante', 'timing', 'flexible', 'part time', 'part-time'),
     "🏠 *Kaam ka tareeka:*\n\n"
     "Ghar se kaam kar sakti hain, timing flexible hai.\n"
     "Roz 1-2 ghante kaafi hain."),

    (('target', 'policy', 'policies'),
     "🎯 *Target:*\n\n"
     "Saal mein 24 policies ka target hota hai."),
)

UNKNOWN_QUESTION_REPLIES = (
    "Yeh hamari team aapko call par acche se samjha degi. 🙂",
    "Is baare mein team aapse baat karegi — wo behtar bata payenge. 😊",
)

OFFTOPIC_REPLIES = (
    "Us baare mein main madad nahi kar paunga 😊 Main sirf LIC Bima Sakhi ke baare mein bata sakta hun.",
    "Haha, woh mujhe nahi pata! 🙂 Chaliye hum apni baat poori kar lete hain.",
)

# Anything the scheme could plausibly be about. A question with none of these
# words is chit-chat, so it gets a light deflection instead of promising a
# call back and pulling the admin in.
_SCHEME_WORDS = (
    'lic', 'bima', 'sakhi', 'insurance', 'policy', 'policies', 'yojana',
    'job', 'naukri', 'kaam', 'work', 'agent', 'advisor', 'career',
    'apply', 'form', 'join', 'joining', 'interview', 'office', 'team',
    'exam', 'ic-38', 'ic38', 'training', 'padhai', 'certificate', 'document',
    'fees', 'fee', 'paisa', 'paise', 'salary', 'stipend', 'kamai', 'income',
    'commission', 'target', 'umar', 'age', 'district', 'karnal', '10th',
    'registration', 'stipend', 'ghante', 'timing', 'permanent', 'refund',
)


def _is_on_topic(text):
    t = text.lower()
    return any(w in t for w in _SCHEME_WORDS)


# "agar exam fail ho gaya to?" hits the exam keyword, but the exam blurb does not
# answer it. Worries like this belong with a person, whatever topic they mention.
_NEEDS_A_PERSON = ('fail', 'reject', 'problem', 'dikkat', 'nahi hua', 'nahi hui',
                   'na ho', 'chhod', 'wapas mil', 'refund')


def _get_approved_answer(text):
    """Returns (answer, matched). matched=False means nobody here knows."""
    t = text.lower()
    if any(w in t for w in _NEEDS_A_PERSON):
        return None, False
    for keywords, answer in APPROVED_ANSWERS:
        if any(w in t for w in keywords):
            return answer, True
    return None, False


def _send_step(to, step):
    if step['type'] == 'buttons':
        send_buttons(to, step['text'], step['buttons'])
    else:
        send_message(to, step['text'])


def _is_message_step(step):
    return step.get('type') == 'message'


PLACE_NUDGE = "Bas jagah ka naam likhein — jaise 'Panipat' ya 'Gharaunda'. 🙂"


def _should_ask(step, session):
    """Conditional steps. A step with no 'ask_if' is always asked."""
    cond = step.get('ask_if')
    if not cond:
        return True
    if cond == 'other_district':
        return session.get('answers', {}).get('district') == 'district_other'
    if cond == 'place_unclear':
        return bool(session.get('placeUnclear'))
    return True


def _skip_to_askable(session):
    """First step from here that this session should actually be asked.

    Runs on every message, not only on advance, so a session that was already
    in flight when the location steps were added lands on the right question
    instead of being handed one meant for someone else.
    """
    index = session['step']
    while index < len(FLOW_STEPS) and not _should_ask(FLOW_STEPS[index], session):
        index += 1
    return index


def _message_text(message):
    if message.get('type') != 'text':
        return ''
    return ((message.get('text') or {}).get('body') or '').strip()


def handle_lead_message(message, from_phone):
    # Honour STOP until the person re-engages themselves
    if is_opted_out(from_phone):
        if detect_command(_message_text(message)) != 'restart':
            return
        clear_opted_out(from_phone)

    session = get_session(from_phone)

    # Discard corrupt sessions (from old Redis format bugs)
    if session and ('step' not in session or 'answers' not in session):
        delete_session(from_phone)
        session = None

    # Returning user — already completed the form before
    if not session:
        history = get_history(from_phone)
        if history:
            naam = history.get('answers', {}).get('name', 'Aap')
            cat  = history.get('category', '')
            if cat in ('HOT', 'WARM'):
                send_message(from_phone,
                    f"Namaste {naam} ji! 🙏 Aapki jaankari humare paas hai. "
                    f"Hamari team aapko call karegi jaldi. Koi aur sawaal ho toh poochh sakte hain.")
            else:
                send_message(from_phone,
                    f"Namaste {naam} ji! 🙏 Aapne pehle bhi humse baat ki thi. "
                    f"Abhi is yojana mein koi jagah nahi hai. "
                    f"Baad mein mauka mile toh zaroor batayenge.")
            delete_history(from_phone)
            return

    # New session — attribute it to the ad that sent this person here
    if not session:
        ad_code = _referral_ad_code(message)
        if not ad_code:
            body = _message_text(message)
            m = AD_CODE_RE.search(body)
            ad_code = m.group(1).upper() if m else None
        session = new_session(ad_code=ad_code)
        set_session(from_phone, session)

    elif not session.get('adCode'):
        # A referral arriving mid-flow fills a gap; it never overwrites an
        # attribution the session already has.
        late = _referral_ad_code(message)
        if late:
            session['adCode'] = late
            set_session(from_phone, session)

    step_index = _skip_to_askable(session)
    if step_index != session['step']:
        session['step'] = step_index
        set_session(from_phone, session)
    if step_index >= len(FLOW_STEPS):
        return

    current_step = FLOW_STEPS[step_index]

    # Auto-advance 'message' type steps (send and immediately move to next)
    if _is_message_step(current_step):
        send_message(from_phone, current_step['text'])
        _advance(from_phone, session)
        return

    msg_type = message.get('type')

    # ── Button reply ──────────────────────────────────────────────────────────
    if msg_type == 'interactive':
        button_id = (message.get('interactive') or {}).get('button_reply', {}).get('id', '')
        _handle_button(from_phone, session, button_id)
        return

    # ── Text message ──────────────────────────────────────────────────────────
    if msg_type == 'text':
        text = ((message.get('text') or {}).get('body') or '').strip()

        if _handle_command(from_phone, session, text, current_step):
            return

        # Approved answers to common questions, then back to the step
        if _is_question(text):
            _handle_question(from_phone, session, text, current_step)
            return

        # A message that is nothing but "Hi" is not an answer to anything.
        # The question it would be answering is already on the screen, so
        # saying it again is the repetition people notice most: two greetings
        # drew the name question twice, the second one scolded as a bad name,
        # and a third handed the conversation to an admin.
        if is_bare_greeting(text):
            print(f"[flow] bare greeting at step {current_step['key']!r} "
                  f"\u2014 question already sent, staying quiet")
            return

        if current_step['type'] == 'place_input':
            _handle_place(from_phone, session, text, current_step)
            return

        if current_step['type'] == 'text_input':
            _handle_name(from_phone, session, text, current_step)
            return

        prefix = ''
        if is_greeting(text):
            prefix = pick(OFFTOPIC_ACKS, session.get('retryCount', 0)) + ' '
        _nudge(from_phone, session, current_step,
               prefix + pick(BUTTON_NUDGES, session.get('retryCount', 0)))


def _handle_command(from_phone, session, text, current_step):
    """Returns True when the message was a standing command, not an answer."""
    cmd = detect_command(text)
    if not cmd:
        return False

    if cmd == 'stop':
        set_opted_out(from_phone)
        delete_session(from_phone)
        send_message(from_phone, STOP_MESSAGE)

    elif cmd == 'help':
        send_message(from_phone, CUSTOMER_HELP)
        _send_step(from_phone, current_step)

    elif cmd == 'human':
        _escalate(from_phone, session, current_step)

    elif cmd == 'restart':
        fresh = new_session(ad_code=session.get('adCode'))
        set_session(from_phone, fresh)
        send_message(from_phone, "Theek hai, shuru se karte hain. 🙂")
        send_message(from_phone, FLOW_STEPS[0]['text'])
        _advance(from_phone, fresh)

    return True


def _handle_question(from_phone, session, text, current_step):
    """Answer what the business rules cover; hand the rest to a person rather
    than looping on 'poochh sakte hain' for something we cannot answer."""
    answer, matched = _get_approved_answer(text)

    if matched:
        session['unknownQuestions'] = 0
        set_session(from_phone, session)
        send_message(from_phone, answer)
        _send_step(from_phone, current_step)
        return

    # Chit-chat gets redirected, not promised a call back
    if not _is_on_topic(text):
        chatter = session.get('offTopicCount', 0)
        session['offTopicCount'] = chatter + 1
        set_session(from_phone, session)
        send_message(from_phone, pick(OFFTOPIC_REPLIES, chatter))
        _send_step(from_phone, current_step)
        return

    unknown = session.get('unknownQuestions', 0) + 1
    session['unknownQuestions'] = unknown

    if unknown >= 2:
        _escalate(from_phone, session, current_step)
        return

    set_session(from_phone, session)
    send_message(from_phone, pick(UNKNOWN_QUESTION_REPLIES, unknown - 1))
    _send_step(from_phone, current_step)


def _handle_name(from_phone, session, text, current_step):
    ok, reason = validate_name(text)
    if not ok:
        _nudge(from_phone, session, current_step, NAME_NUDGES[reason])
        return

    session['answers'][current_step['key']] = normalize(text)
    session['retryCount'] = 0
    set_session(from_phone, session)
    _advance(from_phone, session)


def _handle_place(from_phone, session, text, current_step):
    """The free-text place name behind "Doosra district"."""
    place = normalize(text)
    if len(place) < 2 or len(place) > 60:
        _nudge(from_phone, session, current_step, PLACE_NUDGE)
        return

    session['answers'][current_step['key']] = place
    session['retryCount'] = 0

    verdict = classify_place(text)
    if verdict == FAR:
        session['answers']['district_distance'] = 'dist_far'
        set_session(from_phone, session)
        _exit_not_qualified(from_phone, session, 'dist_far')
        return

    if verdict == NEAR:
        session['answers']['district_distance'] = 'dist_near'
        session['placeUnclear'] = False
    else:
        # Not on the list. Ask rather than guess: an unknown village is far
        # likelier to be a neighbouring hamlet than a reason to turn someone away.
        session['placeUnclear'] = True

    set_session(from_phone, session)
    _advance(from_phone, session)


def _exit_not_qualified(from_phone, session, exit_id):
    """Send the exit message, save the lead, end the session."""
    answers = session['answers']
    naam = answers.get('name', 'Aap')
    send_message(from_phone, EXIT_MESSAGES[exit_id].replace('{naam}', naam))

    score, category, flags = score_session(answers)
    save_lead(from_phone, answers, session, score, 'NOT_QUALIFIED', flags or [exit_id])
    delete_session(from_phone)


def _escalate(from_phone, session, current_step):
    """Hand off to a person without losing the session or skipping the question."""
    session['needsHuman'] = True
    session['retryCount'] = 0
    set_session(from_phone, session)
    send_message(from_phone, HUMAN_HELP_MESSAGE)
    try:
        send_help_request(from_phone, session['answers'].get('name', ''), current_step['key'])
    except Exception as e:
        print(f'Help request error: {e}')
    _send_step(from_phone, current_step)


def _nudge(from_phone, session, current_step, text):
    """Re-ask the current question. Never advances past an unanswered step."""
    retry = session.get('retryCount', 0) + 1
    session['retryCount'] = retry

    if retry >= MAX_RETRIES:
        _escalate(from_phone, session, current_step)
        return

    set_session(from_phone, session)
    send_message(from_phone, text)
    _send_step(from_phone, current_step)


def _button_belongs_here(step, button_id):
    """Is this button one of the ones the current question offered?"""
    return button_id in {b['id'] for b in step.get('buttons', [])}


def _handle_button(from_phone, session, button_id):
    step_index = session['step']
    current_step = FLOW_STEPS[step_index]
    answers = session['answers']

    # A tap on a question already answered — a double tap, or scrolling up and
    # pressing an older message. WhatsApp sends it as a fresh message with its
    # own id, so deduplication cannot catch it. Filing it would answer the
    # *next* question with the previous question's button: tapping "Karnal"
    # twice used to record age = district_karnal. Replying would also repeat
    # the prompt. So it is dropped in silence.
    if not _button_belongs_here(current_step, button_id):
        print(f"[flow] stale button {button_id!r} at step "
              f"{current_step['key']!r} — ignored")
        return

    # comm_maybe — show explanation, re-ask same step
    if button_id == 'comm_maybe':
        send_message(from_phone, COMM_MAYBE_EXPLANATION)
        _send_step(from_phone, current_step)
        return

    # Gate fail exit message
    if button_id in EXIT_MESSAGES:
        answers[current_step['key']] = button_id
        set_session(from_phone, session)
        _exit_not_qualified(from_phone, session, button_id)
        return

    answers[current_step['key']] = button_id
    session['retryCount'] = 0
    set_session(from_phone, session)
    _advance(from_phone, session)


def _advance(from_phone, session):
    next_index = session['step'] + 1
    while (next_index < len(FLOW_STEPS)
           and not _should_ask(FLOW_STEPS[next_index], session)):
        next_index += 1
    session['step'] = next_index
    set_session(from_phone, session)

    if next_index >= len(FLOW_STEPS):
        _complete_flow(from_phone, session)
        return

    next_step = FLOW_STEPS[next_index]
    if _is_message_step(next_step):
        send_message(from_phone, next_step['text'])
        _advance(from_phone, session)
        return

    _send_step(from_phone, next_step)


def _complete_flow(from_phone, session):
    answers = session['answers']
    score, category, flags = score_session(answers, completed=True)

    name = answers.get('name', 'Aap')

    if category in ('HOT', 'WARM'):
        msg = (
            f"Dhanyavaad {name} ji! Hamari team aapko jaldi call karegi. "
            f"Apna 10th certificate tayyar rakhein. 🙏"
        )
    else:
        msg = (
            f"Dhanyavaad {name} ji. Abhi yeh mauka sirf Karnal aur uske 50 km ke "
            f"aas-paas rehne wale 18+ aur 10th pass logon ke liye hai. "
            f"Aapke samay ke liye shukriya. 🙏"
        )

    send_message(from_phone, msg)
    save_lead(from_phone, answers, session, score, category, flags)
    save_history(from_phone, answers, category)

    if category in ('HOT', 'WARM'):
        send_lead_alert(from_phone, answers, score, category, session.get('adCode'), flags)

    delete_session(from_phone)
