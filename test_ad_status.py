"""Ad state read from Meta instead of from memory.

`runningAd` is only ever written by this bot's own commands, so it drifted:
an ad switched on in Ads Manager, or one Meta disapproved, left the bot
reporting and acting on something that had not been true for weeks. The
report said "Running Ad: V2" forever, `V3 band karo` answered "already band",
and `sab band karo` paused one ad while claiming it had paused them all.

Run: python -m pytest test_ad_status.py -q
"""

import pytest

import bot.admin as admin
import bot.reports as reports
from integrations.meta_ads import status_label

ADMIN = '919883728616'
AD_MAP = {'V2': 'id-v2', 'V3': 'id-v3', 'P1': 'id-p1'}


@pytest.fixture
def env(monkeypatch):
    shared = {'adMap': dict(AD_MAP), 'runningAd': 'V2'}
    sent, calls = [], []
    meta = {'V2': 'PAUSED', 'V3': 'ACTIVE', 'P1': 'PAUSED'}

    def statuses():
        if meta is None:
            return None
        return {c: {'status': s, 'effective_status': s, 'name': c}
                for c, s in meta.items()}

    monkeypatch.setattr(admin, 'get_state', lambda k: shared.get(k))
    monkeypatch.setattr(admin, 'set_state', lambda k, v: shared.__setitem__(k, v))
    monkeypatch.setattr(admin, 'send_message', lambda to, t: sent.append(t))
    monkeypatch.setattr(admin, 'pause_ad', lambda c: calls.append(('pause', c)))
    monkeypatch.setattr(admin, 'resume_ad', lambda c: calls.append(('resume', c)))
    monkeypatch.setattr(admin, 'update_budget', lambda a: calls.append(('budget', a)))
    monkeypatch.setattr(admin, 'get_ad_stats', lambda c: {})
    monkeypatch.setattr(admin, 'generate_report', lambda w: 'RPT')
    monkeypatch.setattr(admin, '_log', lambda *a, **k: None)
    monkeypatch.setattr(admin, 'get_ad_statuses', statuses)
    return {'shared': shared, 'sent': sent, 'calls': calls, 'meta': meta}


def say(env, *texts):
    for text in texts:
        admin.handle_admin_command({'type': 'text', 'text': {'body': text}}, ADMIN)
    return env['sent']


def unreachable(env, monkeypatch):
    monkeypatch.setattr(admin, 'get_ad_statuses', lambda: None)


# ── status ───────────────────────────────────────────────────────────────────

def test_status_lists_every_ad_with_what_meta_says(env):
    reply = say(env, 'status')[-1]
    for code in ('V2', 'V3', 'P1'):
        assert code in reply
    assert 'Live' in reply
    assert 'Abhi live: *V3*' in reply


def test_status_repairs_the_stale_running_ad(env):
    assert env['shared']['runningAd'] == 'V2'
    say(env, 'status')
    assert env['shared']['runningAd'] == 'V3', 'stale value survived a status check'


def test_status_names_a_rejected_ad_as_rejected(env):
    env['meta']['V2'] = 'DISAPPROVED'
    reply = say(env, 'status')[-1]
    assert status_label('DISAPPROVED') in reply
    assert 'Ads Manager' in reply


def test_status_says_so_when_meta_cannot_be_reached(env, monkeypatch):
    unreachable(env, monkeypatch)
    reply = say(env, 'status')[-1]
    assert 'nahi mil paya' in reply
    assert 'V2' in reply and 'V3' in reply


def test_status_with_no_ads_registered(env):
    env['shared']['adMap'] = {}
    reply = say(env, 'status')[-1]
    assert 'koi ad registered nahi hai' in reply


def test_status_touches_nothing(env):
    say(env, 'status')
    assert env['calls'] == []


# ── Pausing a named ad ───────────────────────────────────────────────────────

def test_pausing_the_genuinely_live_ad_is_offered(env):
    """Stored state says V2 is running. Meta says V3. V3 must be pausable."""
    reply = say(env, 'V3 band karo')[-1]
    assert 'band karna hai' in reply, reply


def test_pausing_a_paused_ad_is_refused_with_the_reason(env):
    reply = say(env, 'V2 band karo')[-1]
    assert 'live nahi hai' in reply
    assert env['calls'] == []


def test_pause_is_still_offered_when_meta_is_unreachable(env, monkeypatch):
    """Refusing to pause a live ad costs money; confirming a pause on an
    already-paused one costs nothing. The unknown case leans towards acting."""
    unreachable(env, monkeypatch)
    reply = say(env, 'V3 band karo')[-1]
    assert 'band karna hai' in reply


# ── Switching ────────────────────────────────────────────────────────────────

def test_switch_to_a_rejected_ad_is_refused(env):
    """The reason an ad 'does not work' however often it is switched on."""
    env['meta']['V2'] = 'DISAPPROVED'
    reply = say(env, 'V2 chalu karo')[-1]
    assert status_label('DISAPPROVED') in reply
    assert 'Ads Manager' in reply
    assert env['calls'] == [], 'a rejected ad was sent to Meta anyway'


def test_switch_pauses_what_is_really_live_not_what_was_remembered(env):
    say(env, 'P1 chalu karo', 'haan')
    assert ('resume', 'P1') in env['calls']
    assert ('pause', 'V3') in env['calls'], 'the genuinely live ad kept running'
    assert ('pause', 'V2') not in env['calls'], 'paused an ad that was already off'


def test_switch_to_the_ad_meta_says_is_already_live(env):
    reply = say(env, 'V3 chalu karo')[-1]
    assert 'already chal raha hai' in reply
    assert env['calls'] == []


def test_switch_to_an_unregistered_ad(env):
    reply = say(env, 'V9 chalu karo')[-1]
    assert 'nahi mila' in reply
    assert env['calls'] == []


# ── sab band karo ────────────────────────────────────────────────────────────

def test_pause_all_pauses_every_live_ad(env):
    env['meta']['V2'] = 'ACTIVE'   # two live at once
    say(env, 'sab band karo', 'haan')
    paused = {c for kind, c in env['calls'] if kind == 'pause'}
    assert paused == {'V2', 'V3'}, paused
    assert env['shared']['runningAd'] is None


def test_pause_all_reply_names_what_it_paused(env):
    env['meta']['V2'] = 'ACTIVE'
    reply = say(env, 'sab band karo', 'haan')[-1]
    assert 'V2' in reply and 'V3' in reply


def test_pause_all_with_nothing_live_says_so(env):
    for code in env['meta']:
        env['meta'][code] = 'PAUSED'
    reply = say(env, 'sab band karo', 'haan')[-1]
    assert env['calls'] == []
    assert 'Koi ad live nahi tha' in reply


def test_undo_brings_back_every_ad_pause_all_stopped(env):
    env['meta']['V2'] = 'ACTIVE'
    say(env, 'sab band karo', 'haan')
    env['calls'].clear()
    say(env, 'undo')
    resumed = {c for kind, c in env['calls'] if kind == 'resume'}
    assert resumed == {'V2', 'V3'}, resumed


# ── report ───────────────────────────────────────────────────────────────────

@pytest.fixture
def report_env(monkeypatch):
    state = {'runningAd': 'V2'}
    meta = {'V2': 'PAUSED', 'V3': 'ACTIVE'}
    monkeypatch.setattr(reports, 'get_state', lambda k: state.get(k))
    monkeypatch.setattr(reports, 'get_leads_stats',
                        lambda days=1: {'total': 4, 'hot': 1, 'warm': 1, 'not_qualified': 2})
    monkeypatch.setattr(reports, 'get_spend_since', lambda days=1: 80.0)
    monkeypatch.setattr(
        reports, 'get_ad_statuses',
        lambda: {c: {'status': s, 'effective_status': s, 'name': c} for c, s in meta.items()})
    return meta


def test_report_shows_the_ad_meta_says_is_live(report_env):
    assert 'Running Ad: *V3*' in reports.generate_report()


def test_report_flags_a_rejected_ad(report_env):
    report_env['V2'] = 'DISAPPROVED'
    assert 'Rejected: *V2*' in reports.generate_report()


def test_report_admits_when_meta_is_unreachable(monkeypatch):
    monkeypatch.setattr(reports, 'get_state', lambda k: 'V2')
    monkeypatch.setattr(reports, 'get_leads_stats', lambda days=1: {})
    monkeypatch.setattr(reports, 'get_spend_since', lambda days=1: None)
    monkeypatch.setattr(reports, 'get_ad_statuses', lambda: None)
    out = reports.generate_report()
    assert 'confirm nahi hua' in out
