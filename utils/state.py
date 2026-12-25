import json
import os
import re
import threading
from collections import OrderedDict

import requests

_STATE_TTL = 7 * 86400  # 7 days

_redis_url = None
_redis_token = None

# In-memory cache (fast reads, falls back gracefully)
_state = {
    'runningAd': None,
    'adStartDate': None,
    'dailyBudget': None,
    'pendingConfirm': None,
    'pendingCreative': None,
    'adMap': {},
    'alertsSent': {},
}

_counters = {'P': 0, 'V': 0}


def _redis():
    global _redis_url, _redis_token
    if _redis_url is None:
        _redis_url = os.getenv('UPSTASH_REDIS_REST_URL', '')
        _redis_token = os.getenv('UPSTASH_REDIS_REST_TOKEN', '')
    return bool(_redis_url and _redis_token)


_MISSING = object()


def _rget(key):
    """Returns _MISSING when the key is absent or Redis is unreachable, so that a
    stored null (used to clear pending state) is not mistaken for 'no value'."""
    try:
        r = requests.post(
            f"{_redis_url}/pipeline",
            headers={"Authorization": f"Bearer {_redis_token}", "Content-Type": "application/json"},
            json=[["GET", key]],
            timeout=5,
        )
        if not r.ok:
            return _MISSING
        results = r.json()
        if not results:
            return _MISSING
        raw = results[0].get('result')
        if raw is None:
            return _MISSING
        return json.loads(raw)
    except Exception:
        return _MISSING


def _rset(key, value):
    try:
        requests.post(
            f"{_redis_url}/pipeline",
            headers={"Authorization": f"Bearer {_redis_token}", "Content-Type": "application/json"},
            json=[["SET", key, json.dumps(value), "EX", _STATE_TTL]],
            timeout=5,
        )
    except Exception:
        pass


def _rincr(key):
    """Atomic increment. Two callers never receive the same number back."""
    try:
        r = requests.post(
            f"{_redis_url}/pipeline",
            headers={"Authorization": f"Bearer {_redis_token}", "Content-Type": "application/json"},
            json=[["INCR", key]],
            timeout=5,
        )
        if not r.ok:
            return None
        results = r.json()
        if not results:
            return None
        value = results[0].get('result')
        return int(value) if value is not None else None
    except Exception:
        return None


def _load_ad_map_from_env():
    pattern = re.compile(r'^META_AD_ID_([PV]\d+)$')
    ad_map = {}
    for key, value in os.environ.items():
        m = pattern.match(key)
        if m and value:
            ad_map[m.group(1)] = value
    return ad_map


def _init():
    _state['adMap'] = _load_ad_map_from_env()


_init()


def get_state(key):
    if _redis():
        val = _rget(f"state:{key}")
        if val is not _MISSING:
            _state[key] = val  # sync cache
            return val
    return _state.get(key)


def set_state(key, value):
    _state[key] = value
    if _redis():
        _rset(f"state:{key}", value)


def pending_key(phone):
    """Confirmations are per admin. A single shared slot let one admin's
    pending action silence the other admin completely."""
    return f"pendingConfirm:{phone}"


def _ad_code_number(code, type_char):
    """The numeric part of "V12" for type "V"; 0 for anything else."""
    if not code or code[0].upper() != type_char:
        return 0
    try:
        return int(code[1:])
    except ValueError:
        return 0


def codes_in_use(type_char=None):
    """Every ad code that exists, from the environment and the stored map.

    The stored map is the only record of an ad created by an upload, so it has
    to be consulted — reading the environment alone is what made those ads
    invisible.
    """
    codes = set(_load_ad_map_from_env())
    codes.update(get_state('adMap') or {})
    if type_char:
        codes = {c for c in codes if c and c[0].upper() == type_char.upper()}
    return codes


def ad_code_for_id(ad_id):
    """The ad code registered against a Meta ad ID, or None.

    Click-to-WhatsApp referrals name the ad by its Meta ID, and the stored ad
    map is the only place that ID is tied back to a code the bot understands.
    """
    if not ad_id:
        return None
    wanted = str(ad_id).strip()
    for code, known_id in (get_state('adMap') or {}).items():
        if str(known_id).strip() == wanted:
            return code
    return None


_MAX_CODE_ATTEMPTS = 50


def next_ad_code(type_char):
    """Allocate an ad code that is not already in use.

    This used to be a module-level counter seeded from environment variables at
    import. An ad created by an upload lives in the stored ad map and nowhere
    else, so after a restart the counter could not see it and handed its code
    out again; set_ad_id then overwrote the mapping, leaving the older ad
    spending money with no ID the bot could use to pause it.

    The number now comes from a Redis counter floored at the highest code in
    use. INCR is atomic, which matters because a video upload reserves its code
    minutes before Meta returns the ad ID that registers it — long enough for a
    second admin to upload in the gap.
    """
    type_char = type_char.upper()
    taken = codes_in_use()
    highest = max((_ad_code_number(c, type_char) for c in taken), default=0)

    if _redis():
        key = f"adcode:{type_char}"
        stored = _rget(key)
        if stored is _MISSING or not isinstance(stored, int) or stored < highest:
            _rset(key, highest)
        for _ in range(_MAX_CODE_ATTEMPTS):
            number = _rincr(key)
            if number is None:
                break  # Redis unreachable — fall through to the local counter
            if f"{type_char}{number}" not in taken:
                _counters[type_char] = max(_counters.get(type_char, 0), number)
                return f"{type_char}{number}"

    number = max(_counters.get(type_char, 0), highest) + 1
    while f"{type_char}{number}" in taken:
        number += 1
    _counters[type_char] = number
    return f"{type_char}{number}"


# ── Webhook deduplication ────────────────────────────────────────────────────

# ── Idempotency and per-user serialisation ──────────────────────────────────

_SEEN_MAX = 4000
_seen_ids: "OrderedDict[str, bool]" = OrderedDict()
_seen_guard = threading.Lock()


def _claimed_locally(msg_id: str) -> bool:
    """True if this process has already taken this message id.

    The Redis claim below is the authority across restarts, but it fails open:
    a timeout, a 500 from Upstash, or Redis not being configured at all used to
    mean every webhook retry was processed again. This is the second line of
    defence, and unlike the network call it cannot fail.
    """
    with _seen_guard:
        if msg_id in _seen_ids:
            _seen_ids.move_to_end(msg_id)
            return True
        _seen_ids[msg_id] = True
        while len(_seen_ids) > _SEEN_MAX:
            _seen_ids.popitem(last=False)
        return False


def is_duplicate_message(msg_id: str) -> bool:
    """Returns True if this message was already processed (idempotency)."""
    if not msg_id:
        return False

    # Claim in-process first: atomic, instant, and survives Redis being down.
    if _claimed_locally(msg_id):
        return True

    if not _redis():
        return False

    key = f"msgid:{msg_id}"
    try:
        r = requests.post(
            f"{_redis_url}/pipeline",
            headers={"Authorization": f"Bearer {_redis_token}", "Content-Type": "application/json"},
            json=[["SET", key, "1", "EX", 86400, "NX"]],  # NX = set only if not exists
            timeout=5,
        )
        if not r.ok:
            return False
        result = r.json()
        # NX returns None if key already existed (duplicate)
        return result[0].get('result') is None
    except Exception:
        return False


_USER_LOCK_MAX = 2000
_user_locks: "OrderedDict[str, threading.Lock]" = OrderedDict()
_user_locks_guard = threading.Lock()


def user_lock(phone: str) -> threading.Lock:
    """One lock per person, so their messages are handled one at a time.

    Two messages sent a second apart arrive as two webhooks and used to be
    handled by two threads at once. Both read the same session step, both
    answered it, and both sent the next question — which is how one person
    tapping twice got two replies and, worse, had their second answer filed
    against the following question.
    """
    with _user_locks_guard:
        lock = _user_locks.get(phone)
        if lock is None:
            lock = threading.Lock()
            _user_locks[phone] = lock
            if len(_user_locks) > _USER_LOCK_MAX:
                for key in list(_user_locks):
                    if key != phone and not _user_locks[key].locked():
                        del _user_locks[key]
                    if len(_user_locks) <= _USER_LOCK_MAX // 2:
                        break
        else:
            _user_locks.move_to_end(phone)
        return lock
