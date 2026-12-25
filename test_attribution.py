"""Lead attribution. Run: python -m pytest test_attribution.py -q

Two real HOT LEAD alerts arrived headed "HOT LEAD — Unknown". The ad code came
only from a prefilled "Hi P1", which image ads put in their wa.me link and video
ads cannot — so every video lead was unattributed and dropped out of the per-ad
reports. These cover reading it from the click-to-WhatsApp referral instead.
"""

import pytest

import bot.lead as lead
import utils.state as state

PHONE = '919454727758'

AD_MAP = {
    'P1': '120221369455720457',   # image ad
    'V2': '120241490719720457',   # video ad
}


@pytest.fixture
def env(monkeypatch):
    sent = []
    sessions = {}
    alerts = []

    monkeypatch.setattr(lead, 'send_message', lambda to, text: sent.append(text))
    monkeypatch.setattr(lead, 'send_buttons', lambda to, text, b: sent.append(text))
    monkeypatch.setattr(lead, 'get_session', lambda p: sessions.get(p))
    monkeypatch.setattr(lead, 'set_session', lambda p, s: sessions.__setitem__(p, s))
    monkeypatch.setattr(lead, 'delete_session', lambda p: sessions.pop(p, None))
    monkeypatch.setattr(lead, 'get_history', lambda p: None)
    monkeypatch.setattr(lead, 'save_history', lambda *a: None)
    monkeypatch.setattr(lead, 'delete_history', lambda p: None)
    monkeypatch.setattr(lead, 'is_opted_out', lambda p: False)
    monkeypatch.setattr(lead, 'save_lead', lambda *a: None)
    monkeypatch.setattr(lead, 'send_lead_alert', lambda *a, **k: alerts.append(a))
    monkeypatch.setattr(lead, 'send_help_request', lambda *a: None)
    monkeypatch.setattr(state, 'get_state', lambda k: AD_MAP if k == 'adMap' else None)
    return {'sent': sent, 'sessions': sessions, 'alerts': alerts}


def referral_msg(body='', source_id=None, source_type='ad', **extra):
    """A first message carrying the referral WhatsApp attaches after an ad click."""
    msg = {'type': 'text', 'text': {'body': body}}
    if source_id is not None:
        msg['referral'] = {
            'source_id': source_id,
            'source_type': source_type,
            'source_url': 'https://fb.me/xyz',
            'headline': 'LIC Bima Sakhi',
            **extra,
        }
    return msg


def plain_msg(body):
    return {'type': 'text', 'text': {'body': body}}


def ad_code(env):
    return env['sessions'][PHONE]['adCode']


# ── The reverse lookup ───────────────────────────────────────────────────────

def test_a_meta_ad_id_resolves_to_its_code(env):
    assert state.ad_code_for_id('120241490719720457') == 'V2'
    assert state.ad_code_for_id('120221369455720457') == 'P1'


def test_an_unknown_or_missing_id_resolves_to_nothing(env):
    assert state.ad_code_for_id('999999999999') is None
    assert state.ad_code_for_id(None) is None
    assert state.ad_code_for_id('') is None


def test_the_lookup_survives_whitespace_and_numeric_ids(env):
    assert state.ad_code_for_id(' 120241490719720457 ') == 'V2'
    assert state.ad_code_for_id(120241490719720457) == 'V2'


# ── The case that was broken ─────────────────────────────────────────────────

@pytest.mark.parametrize('first_message', ['Hi', 'hello', 'namaste madam', ''])
def test_a_video_lead_is_attributed_whatever_they_type(env, first_message):
    """A video ad opens an empty chat, so the text carries no code. The referral
    does, and it does not depend on the person leaving a prefill alone."""
    lead.handle_lead_message(
        referral_msg(first_message, source_id='120241490719720457'), PHONE)
    assert ad_code(env) == 'V2'


def test_an_image_lead_is_still_attributed_without_a_referral(env):
    """The wa.me prefill keeps working for ads that have one."""
    lead.handle_lead_message(plain_msg('Hi P1'), PHONE)
    assert ad_code(env) == 'P1'


def test_the_referral_is_preferred_over_the_prefilled_text(env):
    """If someone forwards a wa.me link, the text can name a different ad from
    the one actually clicked. The referral is the one Meta vouches for."""
    lead.handle_lead_message(
        referral_msg('Hi P1', source_id='120241490719720457'), PHONE)
    assert ad_code(env) == 'V2'


def test_a_lead_with_neither_is_still_unattributed(env):
    lead.handle_lead_message(plain_msg('namaste'), PHONE)
    assert ad_code(env) is None


# ── Referrals that must not be trusted ───────────────────────────────────────

def test_an_organic_post_referral_is_not_read_as_an_ad(env):
    """source_type "post" is an organic click, not a paid one. Counting it as an
    ad lead would inflate that ad's cost-per-lead."""
    lead.handle_lead_message(
        referral_msg('hi', source_id='120241490719720457', source_type='post'), PHONE)
    assert ad_code(env) is None


def test_an_ad_built_outside_the_bot_falls_back_to_the_text(env):
    lead.handle_lead_message(
        referral_msg('Hi P1', source_id='999999999999'), PHONE)
    assert ad_code(env) == 'P1'


def test_an_unmapped_ad_with_no_prefill_stays_unattributed(env):
    lead.handle_lead_message(referral_msg('hi', source_id='999999999999'), PHONE)
    assert ad_code(env) is None


# ── Attribution is filled in, never rewritten ────────────────────────────────

def test_a_late_referral_fills_a_gap(env):
    lead.handle_lead_message(plain_msg('namaste'), PHONE)
    assert ad_code(env) is None

    lead.handle_lead_message(
        referral_msg('Sunita Devi', source_id='120241490719720457'), PHONE)
    assert ad_code(env) == 'V2'


def test_a_later_referral_never_overwrites_an_attribution(env):
    """Re-attributing a lead mid-flow would move it between ads and corrupt
    both ads' numbers."""
    lead.handle_lead_message(plain_msg('Hi P1'), PHONE)
    assert ad_code(env) == 'P1'

    lead.handle_lead_message(
        referral_msg('Sunita', source_id='120241490719720457'), PHONE)
    assert ad_code(env) == 'P1'


# ── End to end ───────────────────────────────────────────────────────────────

def test_a_video_lead_reaches_the_alert_with_its_code(env):
    """The header on the two real alerts read "HOT LEAD — Unknown"; the ad code
    is the fifth argument to send_lead_alert."""
    lead.handle_lead_message(referral_msg('Hi', source_id='120241490719720457'), PHONE)
    lead.handle_lead_message(plain_msg('Deepak Tiwari'), PHONE)
    for answer in ('district_karnal', 'age_yes', 'edu_cert',
                   'mot_yes', 'comm_yes', 'time_yes'):
        lead.handle_lead_message(
            {'type': 'interactive',
             'interactive': {'button_reply': {'id': answer}}}, PHONE)

    assert env['alerts'], 'no alert was raised for a qualifying lead'
    phone, answers, score, category, code = env['alerts'][-1][:5]
    assert category == 'HOT' and score == 100
    assert code == 'V2', f'video lead still unattributed: {code!r}'


def test_the_session_keeps_the_code_for_the_sheet_row(env):
    lead.handle_lead_message(referral_msg('', source_id='120241490719720457'), PHONE)
    assert env['sessions'][PHONE]['adCode'] == 'V2'
