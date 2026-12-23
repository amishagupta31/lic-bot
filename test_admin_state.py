"""Admin-side state tests. Run: python -m pytest test_admin_state.py -q

These cover the three bugs that came from state living in the wrong place:
undo in a module global, and one shared confirmation slot for two admins.
"""

import importlib

import pytest

import bot.admin as admin

ADMIN_1 = '919883728616'
ADMIN_2 = '919053193223'


@pytest.fixture
def env(monkeypatch):
    """Redis stand-in shared by every worker, plus captured sends."""
    shared = {}
    sent = []

    def fake_get(key):
        return shared.get(key)

    def fake_set(key, value):
        shared[key] = value

    monkeypatch.setattr(admin, 'get_state', fake_get)
    monkeypatch.setattr(admin, 'set_state', fake_set)
    monkeypatch.setattr(admin, 'send_message', lambda to, text: sent.append((to, text)))
    monkeypatch.setattr(admin, 'pause_ad', lambda code: None)
    monkeypatch.setattr(admin, 'resume_ad', lambda code: None)
    monkeypatch.setattr(admin, 'update_budget', lambda amount: None)
    monkeypatch.setattr(admin, '_log', lambda *a, **k: None)

    shared['adMap'] = {'P3': '120221369455720457', 'V1': '120241490719720457'}
    shared['runningAd'] = 'P3'
    return {'shared': shared, 'sent': sent}


def msg(body):
    return {'type': 'text', 'text': {'body': body}}


def replies(env, phone=None):
    return [t for to, t in env['sent'] if phone is None or to == phone]


# ── Undo survives a worker swap ──────────────────────────────────────────────

def test_undo_state_is_shared_not_module_level(env):
    """A module global is lost on the other worker and on every Render restart."""
    admin.handle_admin_command(msg('band karo'), ADMIN_1)
    admin.handle_admin_command(msg('haan'), ADMIN_1)

    assert env['shared'].get('lastAction') == {'type': 'pause', 'adCode': 'P3'}

    env['sent'].clear()
    admin.handle_admin_command(msg('undo'), ADMIN_1)
    assert any('Undo ho gaya' in t for t in replies(env))


def test_undo_works_after_a_restart(env, monkeypatch):
    admin.handle_admin_command(msg('band karo'), ADMIN_1)
    admin.handle_admin_command(msg('haan'), ADMIN_1)

    # Reload the module the way a redeploy or a second gunicorn worker would
    importlib.reload(admin)
    monkeypatch.setattr(admin, 'get_state', lambda k: env['shared'].get(k))
    monkeypatch.setattr(admin, 'set_state', lambda k, v: env['shared'].__setitem__(k, v))
    monkeypatch.setattr(admin, 'send_message', lambda to, text: env['sent'].append((to, text)))
    monkeypatch.setattr(admin, 'resume_ad', lambda code: None)
    monkeypatch.setattr(admin, '_log', lambda *a, **k: None)

    env['sent'].clear()
    admin.handle_admin_command(msg('undo'), ADMIN_1)
    assert any('Undo ho gaya' in t for t in replies(env)), \
        'undo was lost across the restart'


def test_undo_clears_after_use(env):
    admin.handle_admin_command(msg('band karo'), ADMIN_1)
    admin.handle_admin_command(msg('haan'), ADMIN_1)
    admin.handle_admin_command(msg('undo'), ADMIN_1)

    env['sent'].clear()
    admin.handle_admin_command(msg('undo'), ADMIN_1)
    assert any('Koi recent action nahi' in t for t in replies(env))


# ── Two admins do not block each other ───────────────────────────────────────

def test_second_admin_is_not_silenced(env):
    admin.handle_admin_command(msg('band karo'), ADMIN_1)   # admin 1 now pending

    env['sent'].clear()
    admin.handle_admin_command(msg('help'), ADMIN_2)
    assert replies(env, ADMIN_2), 'admin 2 got no reply at all'
    assert any('Admin Commands' in t for t in replies(env, ADMIN_2))


def test_each_admin_keeps_their_own_confirmation(env):
    admin.handle_admin_command(msg('band karo'), ADMIN_1)
    admin.handle_admin_command(msg('budget 50'), ADMIN_2)

    p1 = env['shared'].get(f'pendingConfirm:{ADMIN_1}')
    p2 = env['shared'].get(f'pendingConfirm:{ADMIN_2}')
    assert p1['action'] == 'pause'
    assert p2['action'] == 'budget'

    # Admin 2 confirming must not run admin 1's action
    env['sent'].clear()
    admin.handle_admin_command(msg('haan'), ADMIN_2)
    assert any('budget' in t.lower() for t in replies(env, ADMIN_2))
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}')['action'] == 'pause'


def test_confirming_clears_only_that_admins_slot(env):
    admin.handle_admin_command(msg('band karo'), ADMIN_1)
    admin.handle_admin_command(msg('budget 50'), ADMIN_2)
    admin.handle_admin_command(msg('haan'), ADMIN_1)

    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None
    assert env['shared'].get(f'pendingConfirm:{ADMIN_2}') is not None


# ── Timeout ──────────────────────────────────────────────────────────────────

def test_stale_confirmation_times_out(env):
    admin.handle_admin_command(msg('band karo'), ADMIN_1)
    env['shared'][f'pendingConfirm:{ADMIN_1}']['createdAt'] = 0  # long ago

    env['sent'].clear()
    admin.handle_admin_command(msg('report'), ADMIN_1)
    assert any('timeout' in t.lower() for t in replies(env, ADMIN_1))
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None


def test_nahi_cancels_without_running_the_action(env):
    admin.handle_admin_command(msg('band karo'), ADMIN_1)
    env['sent'].clear()
    admin.handle_admin_command(msg('nahi'), ADMIN_1)

    assert any('koi action nahi liya' in t.lower() for t in replies(env))
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None
    assert env['shared'].get('lastAction') is None


# ── Existing guards still hold ───────────────────────────────────────────────

def test_budget_cap_unchanged(env):
    admin.handle_admin_command(msg('budget 500'), ADMIN_1)
    assert any('Maximum budget' in t for t in replies(env))
    assert env['shared'].get(f'pendingConfirm:{ADMIN_1}') is None


def test_unknown_ad_code_rejected(env):
    admin.handle_admin_command(msg('video 9 chalu karo'), ADMIN_1)
    assert any('nahi mila' in t for t in replies(env))


def test_close_typo_runs_the_command(env):
    admin.handle_admin_command(msg('repot'), ADMIN_1)
    assert any('Aaj ka Spend' in t for t in replies(env)), 'typo did not reach report'


def test_gibberish_gets_the_fallback(env):
    admin.handle_admin_command(msg('qwerty zxcvb'), ADMIN_1)
    assert any('help' in t for t in replies(env))


def test_repeated_gibberish_does_not_repeat_the_same_line(env):
    seen = []
    for junk in ('qwerty zxcvb', 'tum pgl ho', 'asdfgh jkl'):
        env['sent'].clear()
        admin.handle_admin_command(msg(junk), ADMIN_1)
        seen.append(replies(env)[-1])
    assert len(set(seen)) == 3, f'bot repeated itself: {seen}'


def test_greeting_gets_a_greeting(env):
    admin.handle_admin_command(msg('hello'), ADMIN_1)
    assert any('Namaste' in t for t in replies(env))
