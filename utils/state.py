import json
import os
import re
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


def _load_ad_map_from_env():
    pattern = re.compile(r'^META_AD_ID_([PV]\d+)$')
    ad_map = {}
    for key, value in os.environ.items():
        m = pattern.match(key)
        if m and value:
            ad_map[m.group(1)] = value
    return ad_map


def _init():
    ad_map = _load_ad_map_from_env()
    _state['adMap'] = ad_map
    for code in ad_map:
        t = code[0]
        n = int(code[1:])
        if n > _counters[t]:
            _counters[t] = n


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


def next_ad_code(type_char):
    _counters[type_char] += 1
    code = f"{type_char}{_counters[type_char]}"
    return code


# ── Webhook deduplication ────────────────────────────────────────────────────

def is_duplicate_message(msg_id: str) -> bool:
    """Returns True if this message was already processed (idempotency)."""
    if not msg_id or not _redis():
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
