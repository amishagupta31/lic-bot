"""Ad code allocation. Run: python -m pytest test_ad_code.py -q

The bug these cover: the allocator was a module-level counter seeded from
environment variables at import. An ad created by an upload exists in the
stored ad map and nowhere else, so after a restart the counter could not see it
and handed its code out again. set_ad_id then overwrote the mapping — the older
ad kept spending with no ID the bot could use to pause it.

The live deployment was already in this state: .env defines V1 and V2, and the
V3 ad Meta rejected exists only in Redis.
"""

import pytest

import utils.state as state


@pytest.fixture
def env(monkeypatch):
    """No Redis: the in-process fallback path."""
    monkeypatch.setattr(state, '_redis', lambda: False)
    monkeypatch.setattr(state, '_counters', {'P': 0, 'V': 0})
    stored = {}
    monkeypatch.setattr(state, 'get_state', lambda k: stored.get(k))
    return stored


@pytest.fixture
def redis_env(monkeypatch):
    """Redis present: the atomic counter path, backed by a dict."""
    monkeypatch.setattr(state, '_redis', lambda: True)
    monkeypatch.setattr(state, '_counters', {'P': 0, 'V': 0})
    stored = {}
    keys = {}

    monkeypatch.setattr(state, 'get_state', lambda k: stored.get(k))
    monkeypatch.setattr(state, '_rget',
                        lambda k: keys[k] if k in keys else state._MISSING)
    monkeypatch.setattr(state, '_rset', lambda k, v: keys.__setitem__(k, v))

    def incr(k):
        keys[k] = int(keys.get(k, 0)) + 1
        return keys[k]

    monkeypatch.setattr(state, '_rincr', incr)
    return {'state': stored, 'keys': keys}


def set_env_ads(monkeypatch, *codes):
    for code in codes:
        monkeypatch.setenv(f'META_AD_ID_{code}', f'id-{code}')


def clear_env_ads(monkeypatch):
    for key in list(__import__('os').environ):
        if key.startswith('META_AD_ID_'):
            monkeypatch.delenv(key, raising=False)


# ── The reported bug ─────────────────────────────────────────────────────────

def test_an_uploaded_ad_is_not_handed_its_code_again(env, monkeypatch):
    """The live scenario: V1 and V2 in .env, V3 created by an upload."""
    clear_env_ads(monkeypatch)
    set_env_ads(monkeypatch, 'V1', 'V2')
    env['adMap'] = {'V1': 'a', 'V2': 'b', 'V3': 'uploaded-earlier'}

    assert state.next_ad_code('V') == 'V4'


def test_a_restart_does_not_reset_the_sequence(env, monkeypatch):
    """A fresh process has an empty counter; the stored map is what counts."""
    clear_env_ads(monkeypatch)
    set_env_ads(monkeypatch, 'V1')
    env['adMap'] = {'V1': 'a', 'V2': 'b', 'V3': 'c'}

    monkeypatch.setattr(state, '_counters', {'P': 0, 'V': 0})  # restart
    assert state.next_ad_code('V') == 'V4'


def test_a_code_in_use_is_never_returned(env, monkeypatch):
    clear_env_ads(monkeypatch)
    set_env_ads(monkeypatch, 'P1', 'P2')
    env['adMap'] = {'P1': 'a', 'P2': 'b', 'P3': 'c', 'P4': 'd'}

    for _ in range(5):
        code = state.next_ad_code('P')
        assert code not in env['adMap']
        env['adMap'][code] = 'new'


# ── Ordinary allocation ──────────────────────────────────────────────────────

def test_videos_and_posters_are_counted_separately(env, monkeypatch):
    clear_env_ads(monkeypatch)
    set_env_ads(monkeypatch, 'V1', 'V2', 'P1')
    env['adMap'] = {'V1': 'a', 'V2': 'b', 'P1': 'c'}

    assert state.next_ad_code('V') == 'V3'
    assert state.next_ad_code('P') == 'P2'


def test_allocation_starts_at_one_when_nothing_exists(env, monkeypatch):
    clear_env_ads(monkeypatch)
    env['adMap'] = {}
    assert state.next_ad_code('V') == 'V1'


def test_a_gap_in_the_sequence_is_not_filled(env, monkeypatch):
    """V5 exists, so the next code must clear it rather than reuse V2."""
    clear_env_ads(monkeypatch)
    set_env_ads(monkeypatch, 'V1', 'V5')
    env['adMap'] = {'V1': 'a', 'V5': 'b'}
    assert state.next_ad_code('V') == 'V6'


def test_double_digit_codes_are_read_as_numbers(env, monkeypatch):
    clear_env_ads(monkeypatch)
    env['adMap'] = {'V9': 'a', 'V10': 'b'}
    assert state.next_ad_code('V') == 'V11'


def test_a_malformed_entry_does_not_break_allocation(env, monkeypatch):
    clear_env_ads(monkeypatch)
    env['adMap'] = {'V1': 'a', 'VX': 'junk', '': 'junk'}
    assert state.next_ad_code('V') == 'V2'


# ── Two uploads in flight ────────────────────────────────────────────────────

def test_consecutive_allocations_differ_before_either_is_registered(env, monkeypatch):
    """A video reserves its code minutes before Meta returns an ad ID, so the
    second admin must not be given the same one in that window."""
    clear_env_ads(monkeypatch)
    env['adMap'] = {'V1': 'a'}

    first = state.next_ad_code('V')
    second = state.next_ad_code('V')   # nothing registered in between
    assert first != second
    assert {first, second} == {'V2', 'V3'}


def test_redis_counter_is_atomic_across_callers(redis_env, monkeypatch):
    clear_env_ads(monkeypatch)
    redis_env['state']['adMap'] = {'V1': 'a', 'V2': 'b'}

    codes = [state.next_ad_code('V') for _ in range(4)]
    assert codes == ['V3', 'V4', 'V5', 'V6']
    assert len(set(codes)) == 4


def test_redis_counter_is_raised_to_meet_the_map(redis_env, monkeypatch):
    """A stale counter must not hand out a code the map already holds."""
    clear_env_ads(monkeypatch)
    redis_env['keys']['adcode:V'] = 1           # counter left behind
    redis_env['state']['adMap'] = {'V1': 'a', 'V2': 'b', 'V3': 'c'}

    assert state.next_ad_code('V') == 'V4'


def test_an_unreachable_redis_falls_back_without_reusing_a_code(redis_env, monkeypatch):
    clear_env_ads(monkeypatch)
    redis_env['state']['adMap'] = {'V1': 'a', 'V2': 'b'}
    monkeypatch.setattr(state, '_rincr', lambda k: None)   # Redis down

    assert state.next_ad_code('V') == 'V3'


# ── codes_in_use ─────────────────────────────────────────────────────────────

def test_codes_in_use_merges_environment_and_stored_map(env, monkeypatch):
    clear_env_ads(monkeypatch)
    set_env_ads(monkeypatch, 'V1', 'P1')
    env['adMap'] = {'V1': 'a', 'V3': 'c'}

    assert state.codes_in_use() == {'V1', 'P1', 'V3'}
    assert state.codes_in_use('V') == {'V1', 'V3'}
