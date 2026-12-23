"""Validation layer tests. Run: python -m pytest test_validation.py -q"""

import pytest

import bot.lead as lead
from bot.scoring import score_session
from bot.validation import detect_command, is_greeting, validate_name


# ── Fakes ────────────────────────────────────────────────────────────────────

@pytest.fixture
def bot_env(monkeypatch):
    """Capture outgoing messages and keep sessions in a plain dict."""
    sent = []
    sessions = {}
    optouts = set()
    saved_leads = []
    alerts = []
    help_requests = []

    monkeypatch.setattr(lead, 'send_message', lambda to, text: sent.append(('text', text)))
    monkeypatch.setattr(lead, 'send_buttons', lambda to, text, btns: sent.append(('buttons', text)))
    monkeypatch.setattr(lead, 'get_session', lambda p: sessions.get(p))
    monkeypatch.setattr(lead, 'set_session', lambda p, s: sessions.__setitem__(p, s))
    monkeypatch.setattr(lead, 'delete_session', lambda p: sessions.pop(p, None))
    monkeypatch.setattr(lead, 'get_history', lambda p: None)
    monkeypatch.setattr(lead, 'save_history', lambda *a: None)
    monkeypatch.setattr(lead, 'delete_history', lambda p: None)
    monkeypatch.setattr(lead, 'is_opted_out', lambda p: p in optouts)
    monkeypatch.setattr(lead, 'set_opted_out', lambda p: optouts.add(p))
    monkeypatch.setattr(lead, 'clear_opted_out', lambda p: optouts.discard(p))
    monkeypatch.setattr(lead, 'save_lead', lambda *a: saved_leads.append(a))
    monkeypatch.setattr(lead, 'send_lead_alert', lambda *a, **k: alerts.append(a))
    monkeypatch.setattr(lead, 'send_help_request', lambda *a: help_requests.append(a))

    return {
        'sent': sent, 'sessions': sessions, 'optouts': optouts,
        'leads': saved_leads, 'alerts': alerts, 'help': help_requests,
    }


PHONE = '919999900000'


def text_msg(body):
    return {'type': 'text', 'text': {'body': body}}


def button_msg(button_id):
    return {'type': 'interactive', 'interactive': {'button_reply': {'id': button_id}}}


def start_at_name(env):
    """Run the intro so the session sits on the name question."""
    lead.handle_lead_message(text_msg('Hi P1'), PHONE)
    env['sent'].clear()
    return env['sessions'][PHONE]


# ── Name validation ──────────────────────────────────────────────────────────

@pytest.mark.parametrize('name', [
    'Sunita', 'Sunita Devi', 'Mohd. Arif', "D'Souza", 'सुनीता देवी', 'Ram Kumar Yadav',
    # names that brush against the sentence words, and must survive
    'Mahi', 'Hemant', 'Hansa Devi', 'Mohan Hasan', 'Yeshwant', 'Isha',
])
def test_real_names_accepted(name):
    ok, reason = validate_name(name)
    assert ok, f'{name!r} rejected as {reason}'


@pytest.mark.parametrize('sentence', [
    'Mai pagal hu', 'mai pgl hu', 'tum pgl ho', 'main thik hu',
    'aap kaun ho', 'mera naam hai', 'i am fine',
])
def test_sentences_are_not_names(sentence):
    ok, reason = validate_name(sentence)
    assert not ok, f'{sentence!r} wrongly accepted as a name'
    assert reason == 'sentence'


@pytest.mark.parametrize('bad,reason', [
    ('', 'empty'),
    ('12345', 'has_digits'),
    ('Sunita 123', 'has_digits'),
    ('a', 'too_short'),
    ('hi', 'not_a_name'),
    ('haan', 'not_a_name'),
    ('Mai pagal hu 😂', 'sentence'),
    ('@#$%^&', 'junk'),
    ('मैं पागल हूं 😂', 'junk'),
    ('mera naam sunita hai aur main karnal se hoon', 'sentence'),
    ('Sunita Devi Kumari Sharma Yadav Gupta', 'too_long'),
])
def test_bad_names_rejected(bad, reason):
    ok, got = validate_name(bad)
    assert not ok, f'{bad!r} wrongly accepted'
    assert got == reason


def test_invalid_name_is_not_saved(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('12345'), PHONE)
    assert 'name' not in bot_env['sessions'][PHONE]['answers']


def test_valid_name_saved_and_advances(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('  Sunita   Devi '), PHONE)
    session = bot_env['sessions'][PHONE]
    assert session['answers']['name'] == 'Sunita Devi'
    assert session['step'] == 2  # moved on to district


# ── Commands ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('text,expected', [
    ('help', 'help'), ('HELP', 'help'), ('madad', 'help'),
    ('stop', 'stop'), ('Stop.', 'stop'), ('band karo', 'stop'),
    ('human', 'human'), ('baat karni hai', 'human'),
    ('restart', 'restart'), ('dobara', 'restart'),
    ('Sunita', None), ('kitna paisa milega', None), ('', None),
])
def test_command_detection(text, expected):
    assert detect_command(text) == expected


def test_stop_opts_out_and_silences_bot(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('stop'), PHONE)
    assert PHONE in bot_env['optouts']
    assert PHONE not in bot_env['sessions']

    bot_env['sent'].clear()
    lead.handle_lead_message(text_msg('hello'), PHONE)
    assert bot_env['sent'] == []


def test_restart_after_stop_re_engages(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('stop'), PHONE)
    bot_env['sent'].clear()

    lead.handle_lead_message(text_msg('restart'), PHONE)
    assert PHONE not in bot_env['optouts']
    assert bot_env['sent'], 'bot stayed silent after restart'


def test_help_keeps_the_question(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('help'), PHONE)
    assert bot_env['sessions'][PHONE]['step'] == 1  # still on name
    assert any('madad' in t for _, t in bot_env['sent'])


def test_human_escalates_and_alerts_admin(bot_env):
    session = start_at_name(bot_env)
    session['answers']['name'] = 'Sunita'
    lead.handle_lead_message(text_msg('human'), PHONE)
    assert bot_env['sessions'][PHONE]['needsHuman'] is True
    assert bot_env['help'], 'admin was not told'


# ── The gate leak: three bad replies must not skip a question ────────────────

def test_three_bad_replies_do_not_skip_the_question(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('Sunita'), PHONE)   # -> district (buttons)
    assert bot_env['sessions'][PHONE]['step'] == 2

    for junk in ('Mai pagal hu 😂', 'hello bro', 'xyz'):
        lead.handle_lead_message(text_msg(junk), PHONE)

    session = bot_env['sessions'][PHONE]
    assert session['step'] == 2, 'question was skipped'
    assert 'district' not in session['answers'], 'unanswered gate got a value'
    assert session['needsHuman'] is True
    assert bot_env['help'], 'no human handoff after repeated failures'


def test_valid_answer_after_failures_resets_and_continues(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('Sunita'), PHONE)
    lead.handle_lead_message(text_msg('junk'), PHONE)
    lead.handle_lead_message(button_msg('district_karnal'), PHONE)

    session = bot_env['sessions'][PHONE]
    assert session['answers']['district'] == 'district_karnal'
    assert session['retryCount'] == 0
    assert session['step'] == 3


def test_earlier_answers_survive_repeated_failures(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('Sunita'), PHONE)
    for _ in range(5):
        lead.handle_lead_message(text_msg('blah'), PHONE)
    assert bot_env['sessions'][PHONE]['answers']['name'] == 'Sunita'


# ── Scoring gate ─────────────────────────────────────────────────────────────

FULL = {
    'name': 'Sunita', 'district': 'district_karnal', 'age': 'age_yes',
    'education': 'edu_cert', 'motivation': 'mot_yes',
    'commission': 'comm_yes', 'daily_time': 'time_yes',
}


def test_complete_flow_still_scores_hot():
    score, category, flags = score_session(FULL, completed=True)
    assert (score, category, flags) == (100, 'HOT', [])


@pytest.mark.parametrize('missing', ['district', 'age', 'education'])
def test_missing_gate_cannot_qualify(missing):
    answers = {k: v for k, v in FULL.items() if k != missing}
    score, category, flags = score_session(answers, completed=True)
    assert category == 'NOT_QUALIFIED', f'{missing} missing still scored {category}'
    assert flags


def test_partial_answers_mid_flow_are_not_flagged_as_failures():
    """Early exit at district: age and education were never asked, not failed."""
    answers = {'name': 'Sunita', 'district': 'district_other'}
    _, _, flags = score_session(answers)
    assert flags == ['District']


@pytest.mark.parametrize('fail_id,key', [
    ('district_other', 'district'), ('age_no', 'age'), ('edu_fail', 'education'),
])
def test_explicit_gate_failures_unchanged(fail_id, key):
    score, category, flags = score_session({**FULL, key: fail_id}, completed=True)
    assert (score, category) == (0, 'NOT_QUALIFIED')
    assert flags


# ── Greeting / question handling ─────────────────────────────────────────────

@pytest.mark.parametrize('text', ['hello bro', 'Hi', 'namaste ji', 'kaise ho'])
def test_greetings_recognised(text):
    assert is_greeting(text)


def test_question_at_name_step_is_answered_not_stored(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('kitna paisa milega?'), PHONE)
    session = bot_env['sessions'][PHONE]
    assert 'name' not in session['answers']
    assert any('Kamai' in t or 'stipend' in t.lower() for _, t in bot_env['sent'])


def test_bot_does_not_repeat_the_same_nudge(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('Sunita'), PHONE)
    bot_env['sent'].clear()

    lead.handle_lead_message(text_msg('blah'), PHONE)
    first = [t for kind, t in bot_env['sent'] if kind == 'text']
    bot_env['sent'].clear()

    lead.handle_lead_message(text_msg('blah blah'), PHONE)
    second = [t for kind, t in bot_env['sent'] if kind == 'text']

    assert first and second and first != second


# ── Full happy path still works ──────────────────────────────────────────────

def test_hot_lead_end_to_end(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('Sunita Devi'), PHONE)
    for button in ('district_karnal', 'age_yes', 'edu_cert',
                   'mot_yes', 'comm_yes', 'time_yes'):
        lead.handle_lead_message(button_msg(button), PHONE)

    assert bot_env['leads'], 'lead was not saved'
    _, answers, _, score, category, _ = bot_env['leads'][0]
    assert category == 'HOT'
    assert score == 100
    assert bot_env['alerts'], 'HOT lead raised no alert'
    assert PHONE not in bot_env['sessions']


def test_gate_failure_end_to_end(bot_env):
    start_at_name(bot_env)
    lead.handle_lead_message(text_msg('Sunita'), PHONE)
    lead.handle_lead_message(button_msg('district_other'), PHONE)

    assert bot_env['leads']
    assert bot_env['leads'][0][4] == 'NOT_QUALIFIED'
    assert not bot_env['alerts']
