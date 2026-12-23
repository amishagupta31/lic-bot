"""Bulk session wipe tests. Run: python -m pytest test_bulk_clear.py -q"""

import json

import pytest

import bot.sessions as sessions


@pytest.fixture
def redis(monkeypatch):
    """Upstash stand-in with a real cursor, so the SCAN loop is exercised."""
    store = {}
    PAGE = 2  # tiny page size forces several cursor round trips

    def fake_post(url, headers=None, json=None, timeout=None):
        cmd = _json.loads(_json.dumps(json))[0]
        op = cmd[0]
        payload = [{'result': None}]

        if op == 'SET':
            store[cmd[1]] = cmd[2]
            payload = [{'result': 'OK'}]
        elif op == 'GET':
            payload = [{'result': store.get(cmd[1])}]
        elif op == 'DEL':
            store.pop(cmd[1], None)
            payload = [{'result': 1}]
        elif op == 'SCAN':
            cursor, pattern = int(cmd[1]), cmd[3]
            prefix = pattern.rstrip('*')
            keys = sorted(k for k in store if k.startswith(prefix))
            page = keys[cursor:cursor + PAGE]
            nxt = cursor + PAGE
            payload = [{'result': [str(nxt if nxt < len(keys) else 0), page]}]

        class R:
            ok = True

            def json(self):
                return payload

        return R()

    import json as _json
    monkeypatch.setattr(sessions, '_redis_url', 'https://fake')
    monkeypatch.setattr(sessions, '_redis_token', 'tok')
    monkeypatch.setattr(sessions.requests, 'post', fake_post)
    return store


def seed(store, n=5):
    for i in range(n):
        phone = f'9190000000{i:02d}'
        store[f'session:{phone}'] = json.dumps({'step': 2, 'answers': {}})
        store[f'history:{phone}'] = json.dumps({'category': 'HOT'})
    store['optout:919111111111'] = 'true'
    store['state:runningAd'] = '"P3"'
    store['state:adMap'] = '{"P3": "123"}'
    store['msgid:abc'] = '1'


def test_scan_walks_every_page(redis):
    seed(redis, n=5)
    found = sessions._rscan('session:*')
    assert len(found) == 5, f'cursor loop stopped early: {found}'


def test_clear_removes_sessions_and_history(redis):
    seed(redis, n=5)
    counts = sessions.clear_all_conversations()

    assert counts == {'session:*': 5, 'history:*': 5}
    assert not [k for k in redis if k.startswith('session:')]
    assert not [k for k in redis if k.startswith('history:')]


def test_clear_keeps_bot_state(redis):
    seed(redis, n=3)
    sessions.clear_all_conversations()

    assert redis['state:runningAd'] == '"P3"'
    assert redis['state:adMap'] == '{"P3": "123"}'


def test_clear_keeps_optouts_by_default(redis):
    seed(redis, n=3)
    sessions.clear_all_conversations()
    assert 'optout:919111111111' in redis, 'a STOP request was silently dropped'


def test_optouts_cleared_only_when_asked(redis):
    seed(redis, n=3)
    counts = sessions.clear_all_conversations(include_optouts=True)
    assert counts['optout:*'] == 1
    assert 'optout:919111111111' not in redis


def test_clear_on_empty_db_is_safe(redis):
    counts = sessions.clear_all_conversations()
    assert counts == {'session:*': 0, 'history:*': 0}


def test_user_starts_fresh_after_clear(redis):
    phone = '919000000001'
    sessions.set_session(phone, {'step': 4, 'answers': {'name': 'Sunita'}})
    assert sessions.get_session(phone)['step'] == 4

    sessions.clear_all_conversations()
    assert sessions.get_session(phone) is None
    assert sessions.get_history(phone) is None
