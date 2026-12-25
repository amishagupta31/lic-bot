"""Duplicate and out-of-order messages.

The reported symptom was one person sending two messages and getting two
replies. There are four separate causes behind that, and they fail in
different ways, so each gets its own test:

  1. Meta retries a webhook        -> message id already claimed
  2. Redis is down or unconfigured -> the claim must still hold, in-process
  3. Two webhooks land at once     -> two threads race on the same session
  4. The same button tapped twice  -> a valid new message for a stale question

Run: python -m pytest test_duplicates.py -q
"""

import threading

import pytest

import bot.lead as lead
import bot.router as router
import utils.state as state
from bot.flow import FLOW_STEPS

PHONE = '919000000077'


def step_key(session):
    index = session['step']
    return FLOW_STEPS[index]['key'] if index < len(FLOW_STEPS) else 'done'


@pytest.fixture(autouse=True)
def clean_dedupe():
    state._seen_ids.clear()
    state._user_locks.clear()
    yield
    state._seen_ids.clear()
    state._user_locks.clear()


@pytest.fixture
def bot_env(monkeypatch):
    sent, sessions, leads = [], {}, []
    lock = threading.Lock()

    def send(to, text):
        with lock:
            sent.append(text)

    def send_buttons(to, text, btns):
        with lock:
            sent.append(text)

    monkeypatch.setattr(lead, 'send_message', send)
    monkeypatch.setattr(lead, 'send_buttons', send_buttons)
    monkeypatch.setattr(lead, 'get_session', lambda p: sessions.get(p))
    monkeypatch.setattr(lead, 'set_session', lambda p, s: sessions.__setitem__(p, s))
    monkeypatch.setattr(lead, 'delete_session', lambda p: sessions.pop(p, None))
    monkeypatch.setattr(lead, 'get_history', lambda p: None)
    monkeypatch.setattr(lead, 'save_history', lambda *a: None)
    monkeypatch.setattr(lead, 'delete_history', lambda p: None)
    monkeypatch.setattr(lead, 'is_opted_out', lambda p: False)
    monkeypatch.setattr(lead, 'send_help_request', lambda *a: None)
    monkeypatch.setattr(lead, 'save_lead', lambda *a: leads.append(a))
    monkeypatch.setattr(lead, 'send_lead_alert', lambda *a, **k: None)
    monkeypatch.setattr(router, 'set_reply_number', lambda n: None)
    monkeypatch.setenv('CLIENT_PHONE', '919111111111')
    monkeypatch.delenv('CLIENT_PHONE_2', raising=False)
    return {'sent': sent, 'sessions': sessions, 'leads': leads}


def text_msg(body, msg_id='wamid.1'):
    return {'id': msg_id, 'from': PHONE, 'type': 'text', 'text': {'body': body}}


def button_msg(button_id, msg_id='wamid.1'):
    return {'id': msg_id, 'from': PHONE, 'type': 'interactive',
            'interactive': {'button_reply': {'id': button_id}}}


# ── 1 & 2. Message-id claim ──────────────────────────────────────────────────

def test_same_message_id_is_claimed_once():
    assert state.is_duplicate_message('wamid.AAA') is False
    assert state.is_duplicate_message('wamid.AAA') is True
    assert state.is_duplicate_message('wamid.AAA') is True


def test_claim_holds_without_redis(monkeypatch):
    """Redis unconfigured used to mean no deduplication at all, so every Meta
    retry was processed again."""
    monkeypatch.setattr(state, '_redis', lambda: False)
    assert state.is_duplicate_message('wamid.BBB') is False
    assert state.is_duplicate_message('wamid.BBB') is True


def test_claim_holds_when_redis_errors(monkeypatch):
    """The Redis claim fails open on a timeout. The in-process claim does not."""
    monkeypatch.setattr(state, '_redis', lambda: True)

    def boom(*a, **k):
        raise RuntimeError('upstash timeout')

    monkeypatch.setattr(state.requests, 'post', boom)
    assert state.is_duplicate_message('wamid.CCC') is False
    assert state.is_duplicate_message('wamid.CCC') is True


def test_claim_is_atomic_under_threads():
    """Exactly one of fifty simultaneous callers may claim a message."""
    taken = []
    barrier = threading.Barrier(50)

    def claim():
        barrier.wait()
        if not state.is_duplicate_message('wamid.RACE'):
            taken.append(1)

    threads = [threading.Thread(target=claim) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(taken) == 1


def test_blank_message_id_is_never_claimed():
    assert state.is_duplicate_message('') is False
    assert state.is_duplicate_message(None) is False


# ── 3. Two webhooks at the same moment ───────────────────────────────────────

def test_two_simultaneous_first_messages_send_one_intro(bot_env):
    """The reported bug. Two threads both found no session, both created one,
    and both sent the greeting."""
    barrier = threading.Barrier(2)

    def deliver(msg_id):
        barrier.wait()
        router.handle_incoming_message(text_msg('Hi', msg_id), None, {})

    threads = [threading.Thread(target=deliver, args=(f'wamid.{i}',)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    intros = [m for m in bot_env['sent'] if 'Namaste!' in m]
    names = [m for m in bot_env['sent'] if 'naam kya hai' in m]
    assert len(intros) == 1, bot_env['sent']
    assert len(names) == 1, bot_env['sent']


def test_simultaneous_button_taps_advance_one_step(bot_env):
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    router.handle_incoming_message(text_msg('Sunita', 'wamid.b'), None, {})
    assert step_key(bot_env['sessions'][PHONE]) == 'district'
    bot_env['sent'].clear()

    barrier = threading.Barrier(2)

    def deliver(msg_id):
        barrier.wait()
        router.handle_incoming_message(button_msg('district_karnal', msg_id), None, {})

    threads = [threading.Thread(target=deliver, args=(f'wamid.{i}',)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    session = bot_env['sessions'][PHONE]
    assert step_key(session) == 'age', 'the flow jumped a question'
    assert session['answers']['district'] == 'district_karnal'
    assert 'age' not in session['answers'], 'second tap answered the next question'
    assert len(bot_env['sent']) == 1, bot_env['sent']


def test_the_lock_is_per_person_not_global(bot_env):
    """Serialising one person must not serialise everybody."""
    other = '919000000088'
    held = threading.Event()
    released = threading.Event()

    def hold():
        with state.user_lock(PHONE):
            held.set()
            released.wait(timeout=2)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(timeout=2)

    assert state.user_lock(other).acquire(timeout=1), 'another person was blocked'
    state.user_lock(other).release()
    released.set()
    t.join()


# ── 4. The same button tapped twice ──────────────────────────────────────────

def test_double_tap_does_not_answer_the_next_question(bot_env):
    """Two taps are two real messages with different ids, so deduplication
    cannot see them. The second must not be filed against the next step."""
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    router.handle_incoming_message(text_msg('Sunita', 'wamid.b'), None, {})
    router.handle_incoming_message(button_msg('district_karnal', 'wamid.c'), None, {})
    bot_env['sent'].clear()

    router.handle_incoming_message(button_msg('district_karnal', 'wamid.d'), None, {})

    session = bot_env['sessions'][PHONE]
    assert session['answers'].get('age') != 'district_karnal'
    assert 'age' not in session['answers']
    assert step_key(session) == 'age'
    assert bot_env['sent'] == [], 'the stale tap drew a reply'


def test_stale_exit_button_cannot_end_the_conversation(bot_env):
    """'age_no' tapped late, while the education question is up, used to file
    as education = age_no and close the lead as NOT_QUALIFIED."""
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    router.handle_incoming_message(text_msg('Sunita', 'wamid.b'), None, {})
    router.handle_incoming_message(button_msg('district_karnal', 'wamid.c'), None, {})
    router.handle_incoming_message(button_msg('age_yes', 'wamid.d'), None, {})
    assert step_key(bot_env['sessions'][PHONE]) == 'education'
    bot_env['sent'].clear()

    router.handle_incoming_message(button_msg('age_no', 'wamid.e'), None, {})

    assert PHONE in bot_env['sessions'], 'a stale tap ended the conversation'
    assert not bot_env['leads']
    assert bot_env['sent'] == []


def test_a_button_from_a_question_not_yet_reached_is_ignored(bot_env):
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    router.handle_incoming_message(text_msg('Sunita', 'wamid.b'), None, {})
    bot_env['sent'].clear()

    router.handle_incoming_message(button_msg('time_yes', 'wamid.c'), None, {})

    session = bot_env['sessions'][PHONE]
    assert step_key(session) == 'district'
    assert session['answers'] == {'name': 'Sunita'}
    assert bot_env['sent'] == []


def test_the_right_button_still_works_after_a_stale_one(bot_env):
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    router.handle_incoming_message(text_msg('Sunita', 'wamid.b'), None, {})
    router.handle_incoming_message(button_msg('time_yes', 'wamid.c'), None, {})
    router.handle_incoming_message(button_msg('district_karnal', 'wamid.d'), None, {})

    session = bot_env['sessions'][PHONE]
    assert session['answers']['district'] == 'district_karnal'
    assert step_key(session) == 'age'


def test_repeated_text_still_gets_a_reply(bot_env):
    """Deduplication is on the message id, never on the words. Someone typing
    the same thing twice is a real person asking twice."""
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    router.handle_incoming_message(text_msg('junk', 'wamid.b'), None, {})
    before = len(bot_env['sent'])
    router.handle_incoming_message(text_msg('junk', 'wamid.c'), None, {})
    assert len(bot_env['sent']) > before


# ── 5. A greeting repeated ───────────────────────────────────────────────────

def test_second_hi_is_not_treated_as_a_name(bot_env):
    """Two "Hi"s in a row. The second used to be scored as a failed name
    attempt: a scolding plus the question again, and a third would have
    handed the conversation to an admin."""
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    bot_env['sent'].clear()

    router.handle_incoming_message(text_msg('Hi', 'wamid.b'), None, {})

    session = bot_env['sessions'][PHONE]
    assert bot_env['sent'] == [], bot_env['sent']
    assert session.get('retryCount', 0) == 0
    assert step_key(session) == 'name'


def test_three_greetings_do_not_page_an_admin(bot_env):
    paged = []
    import bot.lead as lead_mod
    lead_mod.send_help_request = lambda *a: paged.append(a)

    for i, greeting in enumerate(['Hi', 'Hello', 'Namaste ji', 'hi 👋']):
        router.handle_incoming_message(text_msg(greeting, f'wamid.g{i}'), None, {})

    assert not paged, 'greetings escalated to a person'
    assert step_key(bot_env['sessions'][PHONE]) == 'name'


def test_a_greeting_with_a_real_question_is_still_answered(bot_env):
    """Only a bare greeting is ignored. "hi, salary kitni hai?" is a question."""
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    bot_env['sent'].clear()

    router.handle_incoming_message(
        text_msg('hello, salary kitni hai?', 'wamid.b'), None, {})

    assert any('Kamai details' in m for m in bot_env['sent']), bot_env['sent']


def test_a_name_that_starts_like_a_greeting_is_accepted(bot_env):
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    router.handle_incoming_message(text_msg('Himani', 'wamid.b'), None, {})

    session = bot_env['sessions'][PHONE]
    assert session['answers']['name'] == 'Himani'
    assert step_key(session) == 'district'


def test_a_greeting_at_a_button_step_does_not_repeat_the_question(bot_env):
    router.handle_incoming_message(text_msg('Hi', 'wamid.a'), None, {})
    router.handle_incoming_message(text_msg('Sunita', 'wamid.b'), None, {})
    bot_env['sent'].clear()

    router.handle_incoming_message(text_msg('Namaste', 'wamid.c'), None, {})

    assert bot_env['sent'] == [], bot_env['sent']
    assert step_key(bot_env['sessions'][PHONE]) == 'district'
