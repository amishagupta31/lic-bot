"""The "Doosra district" branch.

Tapping another district used to end the conversation on the spot. It now asks
where, and only a place genuinely outside the ~50 km catchment is turned away.

Run: python -m pytest test_district.py -q
"""

import pytest

import bot.lead as lead
from bot.flow import FLOW_STEPS
from bot.geo import classify_place, NEAR, FAR, UNKNOWN
from bot.scoring import score_session

PHONE = '919000000001'


def step_key(session):
    index = session['step']
    return FLOW_STEPS[index]['key'] if index < len(FLOW_STEPS) else 'done'


@pytest.fixture
def bot_env(monkeypatch):
    sent, sessions, leads, alerts = [], {}, [], []
    monkeypatch.setattr(lead, 'send_message', lambda to, text: sent.append(('text', text)))
    monkeypatch.setattr(lead, 'send_buttons', lambda to, text, b: sent.append(('buttons', text)))
    monkeypatch.setattr(lead, 'get_session', lambda p: sessions.get(p))
    monkeypatch.setattr(lead, 'set_session', lambda p, s: sessions.__setitem__(p, s))
    monkeypatch.setattr(lead, 'delete_session', lambda p: sessions.pop(p, None))
    monkeypatch.setattr(lead, 'get_history', lambda p: None)
    monkeypatch.setattr(lead, 'save_history', lambda *a: None)
    monkeypatch.setattr(lead, 'delete_history', lambda p: None)
    monkeypatch.setattr(lead, 'is_opted_out', lambda p: False)
    monkeypatch.setattr(lead, 'set_opted_out', lambda p: None)
    monkeypatch.setattr(lead, 'clear_opted_out', lambda p: None)
    monkeypatch.setattr(lead, 'send_help_request', lambda *a: None)
    monkeypatch.setattr(
        lead, 'save_lead',
        lambda p, a, s, score, cat, fl: leads.append((p, dict(a), score, cat, fl)))
    monkeypatch.setattr(
        lead, 'send_lead_alert',
        lambda p, a, score, cat, ad, fl=None: alerts.append((p, score, cat)))
    return {'sent': sent, 'sessions': sessions, 'leads': leads, 'alerts': alerts}


def text_msg(body):
    return {'type': 'text', 'text': {'body': body}}


def button_msg(button_id):
    return {'type': 'interactive', 'interactive': {'button_reply': {'id': button_id}}}


def reach_district(bot_env, name='Sunita'):
    """Intro, name, and the district question on screen."""
    lead.handle_lead_message(text_msg('Hi'), PHONE)      # intro, auto-advance
    lead.handle_lead_message(text_msg(name), PHONE)      # name -> district
    assert step_key(bot_env['sessions'][PHONE]) == 'district'


# ── classify_place ───────────────────────────────────────────────────────────

@pytest.mark.parametrize('place', [
    'Karnal', 'Gharaunda', 'gharonda', 'Panipat', 'Nilokheri', 'Indri',
    'Taraori', 'taraudi', 'Assandh', 'Kurukshetra', 'kythal', 'Pundri',
    'Safidon', 'Samalkha', 'Israna', 'Ladwa', 'Radaur', 'करनाल', 'पानीपत',
    'Village Sambhli, Karnal', 'main Panipat se hun',
])
def test_places_inside_the_catchment(place):
    assert classify_place(place) == NEAR, place


@pytest.mark.parametrize('place', [
    'Jind', 'Sonipat', 'Rohtak', 'Hisar', 'Ambala', 'Yamunanagar',
    'yamuna nagar', 'Pehowa', 'Gurgaon', 'Delhi', 'Chandigarh', 'Meerut',
    'Saharanpur', 'Patna', 'Lucknow', 'दिल्ली', 'जींद',
    'Delhi se hun ji', 'ambala cantt',
])
def test_places_outside_the_catchment(place):
    assert classify_place(place) == FAR, place


@pytest.mark.parametrize('place', [
    '', '   ', 'mera gaon Bhainsi', 'pata nahi', 'xyz123', 'gaon',
    'Karnal ke paas lekin Jind side',   # both sides named
])
def test_unrecognised_places_are_not_guessed(place):
    assert classify_place(place) == UNKNOWN, place


def test_jaipur_is_not_mistaken_for_a_karnal_village():
    """'Jainpur' is a hamlet near Karnal and 'Jaipur' is 600 km away; a fuzzy
    match between them would send Rajasthan leads into the funnel."""
    assert classify_place('Jaipur') == FAR
    assert classify_place('Jaipur, Rajasthan') == FAR


# ── The branch itself ────────────────────────────────────────────────────────

def test_other_district_asks_where_instead_of_dropping(bot_env):
    reach_district(bot_env)
    lead.handle_lead_message(button_msg('district_other'), PHONE)

    assert PHONE in bot_env['sessions'], 'session was ended at the district question'
    assert not bot_env['leads'], 'lead was written off before being asked where'
    assert step_key(bot_env['sessions'][PHONE]) == 'district_name'
    assert 'jagah' in bot_env['sent'][-1][1]


def test_nearby_place_continues_to_the_next_question(bot_env):
    reach_district(bot_env)
    lead.handle_lead_message(button_msg('district_other'), PHONE)
    lead.handle_lead_message(text_msg('Gharaunda'), PHONE)

    session = bot_env['sessions'][PHONE]
    assert session['answers']['district_name'] == 'Gharaunda'
    assert session['answers']['district_distance'] == 'dist_near'
    assert step_key(session) == 'age', 'did not move on to the age question'
    assert not bot_env['leads']


def test_far_place_still_exits(bot_env):
    reach_district(bot_env)
    lead.handle_lead_message(button_msg('district_other'), PHONE)
    lead.handle_lead_message(text_msg('Sonipat'), PHONE)

    assert PHONE not in bot_env['sessions']
    assert bot_env['leads'], 'far lead was not saved'
    _, answers, score, category, flags = bot_env['leads'][0]
    assert category == 'NOT_QUALIFIED'
    assert score == 0
    assert answers['district_name'] == 'Sonipat'
    assert answers['district_distance'] == 'dist_far'
    assert not bot_env['alerts']


def test_unknown_place_asks_the_person_rather_than_dropping(bot_env):
    reach_district(bot_env)
    lead.handle_lead_message(button_msg('district_other'), PHONE)
    lead.handle_lead_message(text_msg('Bhainsi khurd'), PHONE)

    session = bot_env['sessions'][PHONE]
    assert step_key(session) == 'district_distance'
    assert '50 km' in bot_env['sent'][-1][1]
    assert not bot_env['leads']


def test_unknown_place_confirmed_near_continues(bot_env):
    reach_district(bot_env)
    lead.handle_lead_message(button_msg('district_other'), PHONE)
    lead.handle_lead_message(text_msg('Bhainsi khurd'), PHONE)
    lead.handle_lead_message(button_msg('dist_near'), PHONE)

    session = bot_env['sessions'][PHONE]
    assert session['answers']['district_distance'] == 'dist_near'
    assert step_key(session) == 'age'


def test_unknown_place_confirmed_far_exits(bot_env):
    reach_district(bot_env)
    lead.handle_lead_message(button_msg('district_other'), PHONE)
    lead.handle_lead_message(text_msg('Bhainsi khurd'), PHONE)
    lead.handle_lead_message(button_msg('dist_far'), PHONE)

    assert PHONE not in bot_env['sessions']
    assert bot_env['leads'][0][3] == 'NOT_QUALIFIED'
    assert not bot_env['alerts']


def test_karnal_skips_both_location_steps(bot_env):
    reach_district(bot_env)
    lead.handle_lead_message(button_msg('district_karnal'), PHONE)

    session = bot_env['sessions'][PHONE]
    assert step_key(session) == 'age'
    assert 'district_name' not in session['answers']
    assert 'district_distance' not in session['answers']


def test_empty_place_reply_re_asks(bot_env):
    reach_district(bot_env)
    lead.handle_lead_message(button_msg('district_other'), PHONE)
    lead.handle_lead_message(text_msg('.'), PHONE)

    session = bot_env['sessions'][PHONE]
    assert step_key(session) == 'district_name', 'moved on without a place'
    assert session['retryCount'] == 1


def test_nearby_lead_can_still_reach_hot(bot_env):
    """A Gharaunda lead with the same answers as a Karnal one scores the same."""
    reach_district(bot_env)
    lead.handle_lead_message(button_msg('district_other'), PHONE)
    lead.handle_lead_message(text_msg('Gharaunda'), PHONE)
    for button in ('age_yes', 'edu_cert', 'mot_yes', 'comm_yes', 'time_yes'):
        lead.handle_lead_message(button_msg(button), PHONE)

    assert bot_env['leads'], 'lead was not saved'
    _, _, score, category, _ = bot_env['leads'][0]
    assert (score, category) == (100, 'HOT')
    assert bot_env['alerts'], 'HOT lead from a nearby town raised no alert'


# ── Scoring ──────────────────────────────────────────────────────────────────

FULL = {
    'name': 'Sunita', 'age': 'age_yes', 'education': 'edu_cert',
    'motivation': 'mot_yes', 'commission': 'comm_yes', 'daily_time': 'time_yes',
}


def test_near_scores_the_same_as_karnal():
    karnal = score_session({**FULL, 'district': 'district_karnal'}, completed=True)
    nearby = score_session({**FULL, 'district': 'district_other',
                            'district_name': 'Panipat',
                            'district_distance': 'dist_near'}, completed=True)
    assert karnal[:2] == nearby[:2] == (100, 'HOT')


def test_other_district_without_a_resolved_place_cannot_qualify():
    """A half-finished location is an unanswered gate, never a pass."""
    score, category, flags = score_session(
        {**FULL, 'district': 'district_other'}, completed=True)
    assert (score, category) == (0, 'NOT_QUALIFIED')
    assert flags == ['District (unanswered)']


def test_far_fails_the_gate_whatever_else_is_answered():
    score, category, flags = score_session(
        {**FULL, 'district': 'district_other', 'district_name': 'Jind',
         'district_distance': 'dist_far'}, completed=True)
    assert (score, category) == (0, 'NOT_QUALIFIED')
    assert flags == ['District']


def test_free_text_place_name_adds_no_points():
    """district_name holds a typed place; it must not fall through the scorer."""
    score, _, _ = score_session({**FULL, 'district': 'district_other',
                                 'district_name': 'Comm_yes',
                                 'district_distance': 'dist_near'}, completed=True)
    assert score == 100


# ── Sessions already in flight when the steps were added ─────────────────────

def test_in_flight_karnal_session_is_not_handed_the_new_question(bot_env):
    """An old session parked on the age step by index 3 must still see age."""
    bot_env['sessions'][PHONE] = {
        'step': 3, 'retryCount': 0, 'adCode': 'P1',
        'answers': {'name': 'Sunita', 'district': 'district_karnal'},
    }
    lead.handle_lead_message(button_msg('age_yes'), PHONE)

    session = bot_env['sessions'][PHONE]
    assert session['answers']['age'] == 'age_yes'
    assert step_key(session) == 'education'
