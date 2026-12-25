"""Regressions built from two real HOT LEAD alerts. Run: python -m pytest test_real_leads.py -q

Both alerts were headed "HOT LEAD — Unknown", so neither lead could be
attributed to an ad. These tests pin down the scoring that produced them, the
attribution that did not, and what happens if an admin forwards one back.
"""

import pytest

import bot.admin as admin
import bot.nlu as nlu
import bot.notifications as notifications
from bot.lead import AD_CODE_RE
from bot.scoring import score_session

ADMIN = '919883728616'

# The answers behind each alert, read back from its printed labels.
DEEPAK = {
    'name': 'Deepak Tiwari', 'district': 'district_karnal', 'age': 'age_yes',
    'education': 'edu_cert', 'motivation': 'mot_yes',
    'commission': 'comm_yes', 'daily_time': 'time_yes',
}
BHAV = {**DEEPAK, 'name': 'Bhav Chaturvedi', 'education': 'edu_no_cert'}

ALERT_DEEPAK = """🔥 HOT LEAD — Unknown

Naam: Deepak Tiwari
Number: +919454727758
Score: 100/100

District: Karnal ✅
Age: 18+ ✅
Education: Certificate hai ✅
Motivation: Motivated ✅
Commission: Tayyar hoon ✅
Daily_time: Time hai ✅"""

ALERT_BHAV = """🔥 HOT LEAD — Unknown

Naam: Bhav Chaturvedi
Number: +919238024126
Score: 85/100

District: Karnal ✅
Age: 18+ ✅
Education: No Certificate ⚠️
Motivation: Motivated ✅
Commission: Tayyar hoon ✅
Daily_time: Time hai ✅"""


# ── The scores those alerts reported ─────────────────────────────────────────

@pytest.mark.parametrize('answers,score,category', [
    (DEEPAK, 100, 'HOT'),
    (BHAV, 85, 'HOT'),
])
def test_real_alerts_reproduce_from_the_scoring_table(answers, score, category):
    assert score_session(answers, completed=True) == (score, category, [])


def test_a_lead_without_a_certificate_sits_exactly_on_the_hot_threshold():
    """85 is the cut-off, and this lead scores exactly 85. Any change to the
    no-certificate weight silently reclassifies this whole group as WARM, which
    stops the alert being sent as urgent."""
    score, category, _ = score_session(BHAV, completed=True)
    assert score == 85 and category == 'HOT'

    weaker = {**BHAV, 'motivation': 'mot_maybe'}  # 5 -> 2
    assert score_session(weaker, completed=True)[1] == 'WARM'


# ── Why both alerts said "Unknown" ───────────────────────────────────────────

def test_attribution_needs_the_prefilled_first_message():
    """create_ad builds wa.me/...?text=Hi%20P1, so an image-ad lead arrives
    already carrying its code."""
    m = AD_CODE_RE.search('Hi P1')
    assert m and m.group(1).upper() == 'P1'


@pytest.mark.parametrize('first_message', ['Hi', 'hello', 'namaste madam', ''])
def test_a_lead_with_no_prefill_cannot_be_attributed(first_message):
    """create_video_ad sends call_to_action WHATSAPP_MESSAGE with no prefilled
    text, so a video-ad lead arrives with nothing to match — which is what put
    "Unknown" in both real alerts."""
    assert AD_CODE_RE.search(first_message) is None


def test_an_unattributed_lead_is_labelled_unknown(monkeypatch):
    sent = []
    monkeypatch.setattr(notifications, 'send_message', lambda to, t: sent.append(t))
    monkeypatch.setattr(notifications, '_get_admin_phones', lambda: [ADMIN])

    notifications.send_lead_alert('919454727758', DEEPAK, 100, 'HOT', None)
    assert sent[0].startswith('🔥 *HOT LEAD — Unknown*')

    sent.clear()
    notifications.send_lead_alert('919454727758', DEEPAK, 100, 'HOT', 'P1')
    assert sent[0].startswith('🔥 *HOT LEAD — P1*')


def test_an_alert_carries_the_number_to_call_back(monkeypatch):
    sent = []
    monkeypatch.setattr(notifications, 'send_message', lambda to, t: sent.append(t))
    monkeypatch.setattr(notifications, '_get_admin_phones', lambda: [ADMIN])

    notifications.send_lead_alert('919238024126', BHAV, 85, 'HOT', None)
    assert 'Number: +919238024126' in sent[0]
    assert 'Naam: Bhav Chaturvedi' in sent[0]
    assert 'No Certificate' in sent[0]


# Both alerts copied out of WhatsApp in one go, export prefixes included —
# the form an admin actually pastes when sending them on.
EXPORTED_PASTE = (
    f"[10:17 am, 25/12/2026] +917206420223: {ALERT_DEEPAK}\n"
    f"[10:26 am, 25/12/2026] +917206420223: {ALERT_BHAV}"
)


# ── An admin forwarding an alert back to the bot ─────────────────────────────

@pytest.fixture
def env(monkeypatch):
    shared = {'adMap': {'P1': 'a', 'V1': 'b', 'V2': 'c'}, 'runningAd': 'V2'}
    sent, calls = [], []
    monkeypatch.setattr(admin, 'get_state', lambda k: shared.get(k))
    monkeypatch.setattr(admin, 'set_state', lambda k, v: shared.__setitem__(k, v))
    monkeypatch.setattr(admin, 'send_message', lambda to, t: sent.append(t))
    monkeypatch.setattr(admin, 'pause_ad', lambda c: calls.append(('pause', c)))
    monkeypatch.setattr(admin, 'resume_ad', lambda c: calls.append(('resume', c)))
    monkeypatch.setattr(admin, 'update_budget', lambda a: calls.append(('budget', a)))
    monkeypatch.setattr(admin, 'get_ad_stats', lambda c: calls.append(('stats', c)) or {})
    monkeypatch.setattr(admin, 'generate_report', lambda w: calls.append(('report', w)) or 'R')
    monkeypatch.setattr(admin, '_log', lambda *a, **k: None)
    return {'shared': shared, 'sent': sent, 'calls': calls}


@pytest.mark.parametrize('alert', [ALERT_DEEPAK, ALERT_BHAV])
def test_forwarding_an_alert_back_runs_nothing(env, alert):
    """A forwarded alert is long free text full of ticks and labels. It must not
    resolve to a command — "Certificate hai" and "Time hai" are statements."""
    decision = nlu.parse(alert, {'pending': None, 'running_ad': 'V2',
                                 'ad_map': env['shared']['adMap']})
    assert decision.intent == nlu.UNKNOWN
    assert decision.action is None

    admin.handle_admin_command({'type': 'text', 'text': {'body': alert}}, ADMIN)
    assert env['calls'] == []
    assert env['shared'].get(f'pendingConfirm:{ADMIN}') is None


def test_a_whatsapp_export_paste_runs_nothing(env):
    """Pasted straight out of WhatsApp, timestamps and sender numbers attached,
    with both alerts in a single message."""
    decision = nlu.parse(EXPORTED_PASTE, {'pending': None, 'running_ad': 'V2',
                                          'ad_map': env['shared']['adMap']})
    assert decision.intent == nlu.UNKNOWN
    assert nlu.ad_codes(nlu.normalize(EXPORTED_PASTE)) == [], \
        'a phone number or timestamp was read as an ad code'

    admin.handle_admin_command(
        {'type': 'text', 'text': {'body': EXPORTED_PASTE}}, ADMIN)
    assert env['calls'] == []
    assert env['shared'].get(f'pendingConfirm:{ADMIN}') is None


def test_an_export_paste_does_not_answer_an_open_confirmation(env):
    admin.handle_admin_command({'type': 'text', 'text': {'body': 'band karo'}}, ADMIN)
    env['calls'].clear()

    admin.handle_admin_command(
        {'type': 'text', 'text': {'body': EXPORTED_PASTE}}, ADMIN)
    assert env['calls'] == [], 'the pasted alerts were read as a confirmation'
    assert env['shared'][f'pendingConfirm:{ADMIN}']['action'] == 'pause'


def test_a_forwarded_alert_while_a_confirmation_is_open_does_not_confirm_it(env):
    admin.handle_admin_command({'type': 'text', 'text': {'body': 'band karo'}}, ADMIN)
    assert env['shared'][f'pendingConfirm:{ADMIN}']['action'] == 'pause'

    admin.handle_admin_command({'type': 'text', 'text': {'body': ALERT_DEEPAK}}, ADMIN)
    assert env['calls'] == [], 'the forwarded alert was read as a confirmation'
    assert env['shared'][f'pendingConfirm:{ADMIN}']['action'] == 'pause'
