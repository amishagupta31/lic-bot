"""Understanding-layer tests. Run: python -m pytest test_nlu.py -q

Two halves:
  1. bot.nlu in isolation — what intent does a message map to?
  2. bot.admin end to end — and, more importantly, which backend calls fired.

The second half is the one that matters. The bug that prompted this work was
"V3 band kro" replying with V3's statistics: the reply looked plausible, and
only the call log showed get_ad_stats running where pause was meant. So every
handler test asserts the calls, not just the text.
"""

import pytest

import bot.admin as admin
import bot.nlu as nlu

ADMIN_1 = '919883728616'
AD_MAP = {'P1': 'id-p1', 'V2': 'id-v2', 'V3': 'id-v3'}


def ctx(pending=None, running='V3', ad_map=None):
    return {'pending': pending,
            'running_ad': running,
            'ad_map': AD_MAP if ad_map is None else ad_map}


def intent_of(text, **kw):
    return nlu.parse(text, ctx(**kw)).intent


# ── 1. Intent recognition (§1, §2) ───────────────────────────────────────────

@pytest.mark.parametrize('text', [
    'band karo', 'band kro', 'Band Karo', 'bnd kro', 'bandh karo',
    'pause karo', 'pause kro', 'isse rok do', 'isko band kar do',
    'rok do', 'stop karo', 'isse band kro', 'usse band kro',
    'pause kro usse', 'jo live hai usse band karo', 'current wala band karo',
    'abhi wala band kar do', 'chalu wala band karo', 'band kar dijiye',
    'बंद करो',
])
def test_pause_current_phrasings(text):
    """Every way of saying "stop the ad that is running" lands on one intent."""
    assert intent_of(text) == nlu.PAUSE_CURRENT


@pytest.mark.parametrize('text,code', [
    ('V3 band karo', 'V3'),
    ('V3 band kro', 'V3'),
    ('v3 off karo', 'V3'),
    ('V3 pause karo', 'V3'),
    ('video 3 band karo', 'V3'),
    ('V3 jo live hai usse band kro', 'V3'),
    ('poster 1 band karo', 'P1'),
    ('p1 rok do', 'P1'),
    ('V3 ko band kar do', 'V3'),
])
def test_pause_specific_phrasings(text, code):
    d = nlu.parse(text, ctx())
    assert d.intent == nlu.PAUSE_SPECIFIC
    assert d.entity == code


@pytest.mark.parametrize('text', [
    'sab band karo', 'sab band kro', 'saare band karo', 'sabhi band kar do',
    'all band karo', 'sb bnd kro',
])
def test_pause_all_phrasings(text):
    assert intent_of(text) == nlu.PAUSE_ALL


@pytest.mark.parametrize('text,code', [
    ('video 2 chalu karo', 'V2'),
    ('V2 chalu kro', 'V2'),
    ('v2 chalao', 'V2'),
    ('poster 1 chalu karo', 'P1'),
    ('p1 start karo', 'P1'),
    ('V2 shuru karo', 'V2'),
    ('v2 on karo', 'V2'),
    ('v2 live karo', 'V2'),
])
def test_activate_phrasings(text, code):
    d = nlu.parse(text, ctx())
    assert d.intent == nlu.ACTIVATE_SPECIFIC
    assert d.entity == code


@pytest.mark.parametrize('text,expected', [
    ('report', nlu.REPORT_ALL),
    ('repot', nlu.REPORT_ALL),
    ('reprt', nlu.REPORT_ALL),
    ('status', nlu.STATUS),
    ('help', nlu.HELP),
    ('hlp', nlu.HELP),
    ('madad', nlu.HELP),
    ('undo', nlu.UNDO),
    ('undu', nlu.UNDO),
    ('wapas karo', nlu.UNDO),
    ('budget 80', nlu.BUDGET_SET),
    ('budget ₹80', nlu.BUDGET_SET),
    ('hello', nlu.GREETING),
    ('namaste', nlu.GREETING),
])
def test_keyword_intents(text, expected):
    assert intent_of(text) == expected


@pytest.mark.parametrize('text,code', [
    ('video 2', 'V2'),
    ('V3', 'V3'),
    ('poster 1', 'P1'),
    ('V3 ka report do', 'V3'),
    ('v3 stats', 'V3'),
    ('V3 kaisa chal raha hai', 'V3'),
])
def test_stats_is_the_narrow_case_not_the_catch_all(text, code):
    """An ad code with no action verb. The old STATS_RE matched an ad code
    followed by anything at all, which is how "V3 band kro" became a stats
    request."""
    d = nlu.parse(text, ctx())
    assert d.intent == nlu.STATS_SPECIFIC
    assert d.entity == code


# ── 2. Negation (§9) ─────────────────────────────────────────────────────────

@pytest.mark.parametrize('text', [
    'V3 band mat kro', 'V3 band mat karo', 'band mat karo', 'sab band mat karo',
    'V3 chalu mat karo', 'nahi band karo', 'band nahi karna',
    'dont pause V3', 'V3 rehne do',
])
def test_negation_never_executes(text):
    d = nlu.parse(text, ctx())
    assert d.intent == nlu.NEGATED
    assert d.action is None
    assert d.intent not in nlu.WRITE_INTENTS


def test_negation_is_not_confused_with_a_corrected_target():
    """"nahi" also corrects a target mid-sentence; that is ambiguity, not
    negation."""
    assert intent_of('V3 nahi V2 band kro') == nlu.AMBIGUOUS


# ── 2b. A statement is not an order ──────────────────────────────────────────

@pytest.mark.parametrize('text', [
    'mera number band hai', 'office band hai aaj', 'bank band hai',
    'net band tha isliye late', 'phone band ho gaya tha',
    'offer chalu hai kya', 'scheme chalu hai', 'market band rehta hai sunday ko',
])
def test_chatter_containing_a_verb_is_not_a_command(text):
    """An admin saying "net band tha" must not be asked to pause the live ad —
    one reflexive "haan" away from stopping it."""
    d = nlu.parse(text, ctx())
    assert d.intent not in nlu.WRITE_INTENTS
    assert d.action is None


@pytest.mark.parametrize('text,code', [
    ('V3 band hai kya', 'V3'),
    ('V2 chalu hai kya', 'V2'),
    ('P1 band hai', 'P1'),
])
def test_a_question_about_an_ad_is_a_stats_request(text, code):
    d = nlu.parse(text, ctx())
    assert d.intent == nlu.STATS_SPECIFIC
    assert d.entity == code


# ── 3. Confirmation only against a live pending (§5) ─────────────────────────

@pytest.mark.parametrize('text', [
    'haan', 'han', 'ha', 'haan ji', 'ji', 'yes', 'y', 'ok', 'okay',
    'haan kar do', 'kar do', 'kardo', 'bilkul', 'confirm', 'theek hai',
    'sahi hai', 'haan bilkul', '👍', 'हाँ',
])
def test_short_confirmations_accepted_when_pending(text):
    assert intent_of(text, pending={'action': 'pause'}) == nlu.CONFIRM_YES


@pytest.mark.parametrize('text', [
    'nahi', 'nhi', 'no', 'n', 'nope', 'cancel', 'rehne do', 'abhi nahi',
    'nahi karo', '👎', 'नहीं',
])
def test_short_rejections_accepted_when_pending(text):
    assert intent_of(text, pending={'action': 'pause'}) in (nlu.CONFIRM_NO, nlu.NEGATED)


@pytest.mark.parametrize('text', ['haan', 'ok', 'kar do', 'bilkul', '👍'])
def test_isolated_yes_is_never_a_confirmation(text):
    """"Do not execute actions based on an isolated Haan."""
    d = nlu.parse(text, ctx(pending=None))
    assert d.intent == nlu.UNKNOWN
    assert d.action is None
    assert 'pending nahi hai' in d.clarify


def test_a_real_command_while_pending_is_not_read_as_yes():
    d = nlu.parse('video 2 chalu karo', ctx(pending={'action': 'pause'}))
    assert d.intent == nlu.ACTIVATE_SPECIFIC


# ── 4. Ambiguity — ask, never guess (§4) ─────────────────────────────────────

def test_two_ad_codes_ask_which_one():
    d = nlu.parse('V3 nahi V2 band kro', ctx())
    assert d.intent == nlu.AMBIGUOUS
    assert 'V3' in d.clarify and 'V2' in d.clarify


def test_pause_with_no_running_ad_does_not_guess():
    d = nlu.parse('isse band kro', ctx(running=None))
    assert d.intent != nlu.PAUSE_SPECIFIC
    assert d.action is None


def test_activate_without_a_target_asks():
    d = nlu.parse('chalu karo', ctx())
    assert d.intent == nlu.AMBIGUOUS
    assert 'P1' in d.clarify and 'V2' in d.clarify


def test_both_verbs_in_one_message_is_ambiguous():
    assert intent_of('V2 chalu karo aur V3 band karo') == nlu.AMBIGUOUS


# ── 5. Scope is never widened (§7) ───────────────────────────────────────────

@pytest.mark.parametrize('text', [
    'isse band kro', 'isko band kar do', 'current wala band karo',
    'band karo', 'V3 band kro', 'pause kro usse',
])
def test_a_single_ad_request_never_becomes_pause_all(text):
    """The old fallback rated "isse band kro" closest to "sab band karo" and
    suggested stopping every ad in reply to a one-ad request."""
    d = nlu.parse(text, ctx())
    assert d.intent != nlu.PAUSE_ALL
    assert d.entity != nlu.ALL
    if d.clarify:
        assert 'sab band' not in d.clarify.lower()


def test_activate_all_is_not_invented():
    """One ad runs at a time; there is no activate-all operation to offer."""
    d = nlu.parse('sab chalu karo', ctx())
    assert d.intent == nlu.AMBIGUOUS
    assert d.action is None


# ── 6. The parser cannot invent an operation (§2) ────────────────────────────

@pytest.mark.parametrize('text', [
    'band karo', 'V3 band kro', 'sab band karo', 'video 2 chalu karo',
    'budget 80', 'report', 'video 2', 'undo', 'help', 'haan', 'nahi',
    'V3 band mat kro', 'qwerty zxcvb', '', 'delete all ads', 'naya ad banao',
    'V3 ka budget 500 karo', 'aaj mausam kaisa hai',
])
def test_only_known_intents_and_actions_come_back(text):
    d = nlu.parse(text, ctx())
    assert d.intent in nlu.INTENTS
    assert d.action in (None, 'pause', 'pause_all', 'switch', 'budget', 'undo')


def test_unsupported_requests_do_not_become_actions():
    for text in ('naya ad banao', 'ad delete karo', 'account band karo hamesha ke liye'):
        d = nlu.parse(text, ctx())
        assert d.intent not in (nlu.PAUSE_SPECIFIC, nlu.ACTIVATE_SPECIFIC, nlu.BUDGET_SET)


# ── 7. Through the real handler — what actually ran ──────────────────────────

@pytest.fixture
def env(monkeypatch):
    shared = {'adMap': dict(AD_MAP), 'runningAd': 'V3'}
    sent = []
    calls = []

    monkeypatch.setattr(admin, 'get_state', lambda k: shared.get(k))
    monkeypatch.setattr(admin, 'set_state', lambda k, v: shared.__setitem__(k, v))
    monkeypatch.setattr(admin, 'send_message', lambda to, text: sent.append((to, text)))
    monkeypatch.setattr(admin, 'pause_ad', lambda c: calls.append(('pause', c)))
    monkeypatch.setattr(admin, 'resume_ad', lambda c: calls.append(('resume', c)))
    monkeypatch.setattr(admin, 'update_budget', lambda a: calls.append(('budget', a)))
    monkeypatch.setattr(admin, 'get_ad_stats', lambda c: calls.append(('stats', c)) or {})

    def fake_statuses():
        """Meta's view, kept in step with the fixture's runningAd."""
        running = shared.get('runningAd')
        return {
            code: {'status': 'ACTIVE' if code == running else 'PAUSED',
                   'effective_status': 'ACTIVE' if code == running else 'PAUSED',
                   'name': code}
            for code in shared['adMap']
        }

    monkeypatch.setattr(admin, 'get_ad_statuses', fake_statuses)
    monkeypatch.setattr(admin, 'generate_report', lambda w: calls.append(('report', w)) or 'RPT')
    monkeypatch.setattr(admin, '_log', lambda *a, **k: None)
    return {'shared': shared, 'sent': sent, 'calls': calls}


def say(env, *texts, phone=ADMIN_1):
    for text in texts:
        admin.handle_admin_command({'type': 'text', 'text': {'body': text}}, phone)
    return [t for _, t in env['sent']]


def test_pause_a_named_ad_does_not_return_stats(env):
    """The original bug, at the handler level."""
    replies = say(env, 'V3 band kro')
    assert ('stats', 'V3') not in env['calls']
    assert 'band karna hai' in replies[-1]
    assert env['shared'][f'pendingConfirm:{ADMIN_1}']['adCode'] == 'V3'


def test_naming_an_ad_pauses_that_ad_not_whatever_is_live(env):
    """"V2 pause karo" scored 0.87 against "pause karo" in the old whole-string
    match, so it queued a pause of the running ad — V3 — instead of V2."""
    env['shared']['runningAd'] = 'V2'
    say(env, 'V3 band karo')
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None, 'queued a pause of the live ad'
    assert 'V3' in [t for _, t in env['sent']][-1]


def test_pausing_an_already_paused_ad_touches_no_backend(env):
    replies = say(env, 'P1 band karo')
    assert env['calls'] == []
    # The reply now names the real reason Meta gives, rather than asserting
    # from stored state that the ad is off.
    assert 'live nahi hai' in replies[-1]
    assert 'P1' in replies[-1]


def test_unknown_ad_code_is_rejected_before_any_call(env):
    replies = say(env, 'V9 band karo')
    assert env['calls'] == []
    assert 'nahi mila' in replies[-1]


def test_full_confirmation_round_trip(env):
    replies = say(env, 'V3 band kro', 'haan kar do')
    assert ('pause', 'V3') in env['calls']
    assert 'band ho gaya' in replies[-1]


def test_negation_reaches_no_handler(env):
    replies = say(env, 'V3 band mat kro')
    assert env['calls'] == []
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None
    assert 'koi action nahi liya' in replies[-1]


def test_isolated_haan_executes_nothing(env):
    replies = say(env, 'haan')
    assert env['calls'] == []
    assert 'pending nahi hai' in replies[-1]


def test_changing_the_subject_drops_the_old_action(env):
    """§5: a superseded confirmation must never execute."""
    say(env, 'sab band karo')
    assert env['shared'][f'pendingConfirm:{ADMIN_1}']['action'] == 'pause_all'

    say(env, 'budget 80')
    assert env['shared'][f'pendingConfirm:{ADMIN_1}']['action'] == 'budget'

    say(env, 'haan')
    assert ('budget', 80) in env['calls']
    assert not any(c[0] == 'pause' for c in env['calls']), 'the dropped pause_all ran'


def test_a_read_only_request_leaves_the_confirmation_standing(env):
    say(env, 'band karo')
    say(env, 'report')
    assert env['shared'][f'pendingConfirm:{ADMIN_1}']['action'] == 'pause'
    assert ('report', 'live') in env['calls']


def test_expired_confirmation_never_executes(env):
    say(env, 'band karo')
    env['shared'][f'pendingConfirm:{ADMIN_1}']['createdAt'] = 0
    replies = say(env, 'haan')
    assert env['calls'] == []
    assert 'timeout' in replies[-1].lower()
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None


def test_pending_record_carries_the_original_request(env):
    say(env, 'jo live hai usse band karo')
    pending = env['shared'][f'pendingConfirm:{ADMIN_1}']
    assert pending['originalRequest'] == 'jo live hai usse band karo'
    assert pending['status'] == 'awaiting_confirmation'
    assert pending['expiresAt'] > pending['createdAt']
    assert pending['phone'] == ADMIN_1


def test_ambiguous_target_asks_one_question_and_does_nothing(env):
    replies = say(env, 'V3 nahi V2 band kro')
    assert env['calls'] == []
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None
    assert replies[-1].count('?') == 1


def test_unrelated_message_runs_nothing(env):
    say(env, 'aaj mausam kaisa hai')
    assert env['calls'] == []
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None


def test_fallback_never_suggests_stopping_every_ad(env):
    for text in ('isse band kro', 'isko band kar do', 'current wala band karo'):
        env['sent'].clear()
        say(env, text)
        assert 'sab band karo' not in [t for _, t in env['sent']][-1]


# ── 8. The protected commands, unchanged (§7) ────────────────────────────────

@pytest.mark.parametrize('text,expect_call', [
    ('video 2 chalu karo', None),      # confirmation first
    ('poster 1 chalu karo', None),
    ('band karo', None),
    ('sab band karo', None),
    ('budget ₹80', None),
    ('report', ('report', 'live')),
    ('video 2', ('stats', 'V2')),
    ('poster 1', ('stats', 'P1')),
])
def test_documented_commands_still_work(env, text, expect_call):
    replies = say(env, text)
    assert replies, f'{text!r} got no reply'
    if expect_call:
        assert expect_call in env['calls']
    else:
        assert env['calls'] == [], f'{text!r} hit the backend before confirmation'
        assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is not None


def test_help_lists_commands(env):
    assert 'Admin Commands' in say(env, 'help')[-1]


def test_budget_cap_still_enforced(env):
    replies = say(env, 'budget 500')
    assert 'Maximum budget' in replies[-1]
    assert env['calls'] == []
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None


def test_the_four_pause_intents_stay_distinct(env):
    """§7: pause current, pause one, pause all and activate are four different
    things and must not collapse into each other."""
    seen = {}
    for text in ('band karo', 'V3 band karo', 'sab band karo', 'V2 chalu karo'):
        d = nlu.parse(text, ctx())
        seen[text] = (d.intent, d.entity)
    assert len(set(seen.values())) == 4, seen
