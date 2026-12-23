import json
import os
import requests

_SESSION_TTL  = 86400        # 24 hours  — active flow (mid-form)
_HISTORY_TTL  = 15 * 86400  # 15 days  — completed lead record
_OPTOUT_TTL   = 365 * 86400 # 1 year   — honoured STOP request

_redis_url   = None
_redis_token = None
_local: dict = {}   # fallback if Redis not configured


def _redis():
    global _redis_url, _redis_token
    if _redis_url is None:
        _redis_url   = os.getenv('UPSTASH_REDIS_REST_URL', '')
        _redis_token = os.getenv('UPSTASH_REDIS_REST_TOKEN', '')
    return bool(_redis_url and _redis_token)


def _rget(key):
    r = requests.post(
        f"{_redis_url}/pipeline",
        headers={"Authorization": f"Bearer {_redis_token}", "Content-Type": "application/json"},
        json=[["GET", key]],
        timeout=5,
    )
    if not r.ok:
        print(f"Redis GET error {r.status_code}: {r.text}")
        return None
    results = r.json()
    val = results[0].get('result') if results else None
    return json.loads(val) if val else None


def _rset(key, value, ttl=None):
    ttl = ttl or _SESSION_TTL
    r = requests.post(
        f"{_redis_url}/pipeline",
        headers={"Authorization": f"Bearer {_redis_token}", "Content-Type": "application/json"},
        json=[["SET", key, json.dumps(value), "EX", ttl]],
        timeout=5,
    )
    if not r.ok:
        print(f"Redis SET error {r.status_code}: {r.text}")


def _rdel(key):
    requests.post(
        f"{_redis_url}/pipeline",
        headers={"Authorization": f"Bearer {_redis_token}", "Content-Type": "application/json"},
        json=[["DEL", key]],
        timeout=5,
    )


def _rscan(pattern):
    """Every key matching pattern. SCAN is cursor-based, so loop till it returns 0."""
    keys, cursor = [], '0'
    while True:
        r = requests.post(
            f"{_redis_url}/pipeline",
            headers={"Authorization": f"Bearer {_redis_token}", "Content-Type": "application/json"},
            json=[["SCAN", cursor, "MATCH", pattern, "COUNT", 200]],
            timeout=10,
        )
        if not r.ok:
            print(f"Redis SCAN error {r.status_code}: {r.text}")
            break
        result = (r.json()[0] or {}).get('result')
        if not result:
            break
        cursor, batch = result[0], result[1]
        keys.extend(batch)
        if str(cursor) == '0':
            break
    return keys


def get_session(phone):
    if _redis():
        return _rget(f"session:{phone}")
    return _local.get(phone)


def set_session(phone, session):
    if _redis():
        _rset(f"session:{phone}", session)
    else:
        _local[phone] = session


def delete_session(phone):
    if _redis():
        _rdel(f"session:{phone}")
    else:
        _local.pop(phone, None)


def new_session(ad_code=None):
    return {
        'step': 0,
        'answers': {},
        'adCode': ad_code,
        'retryCount': 0,
    }


# ── Conversation history (returning users) ───────────────────────────────────

def save_history(phone, answers, category):
    """Store completed lead so bot recognises returning users."""
    record = {'answers': answers, 'category': category}
    if _redis():
        _rset(f"history:{phone}", record, ttl=_HISTORY_TTL)
    else:
        _local[f"history:{phone}"] = record


def get_history(phone):
    if _redis():
        return _rget(f"history:{phone}")
    return _local.get(f"history:{phone}")


def delete_history(phone):
    if _redis():
        _rdel(f"history:{phone}")
    else:
        _local.pop(f"history:{phone}", None)


# ── Opt-out (STOP) ───────────────────────────────────────────────────────────

def set_opted_out(phone):
    if _redis():
        _rset(f"optout:{phone}", True, ttl=_OPTOUT_TTL)
    else:
        _local[f"optout:{phone}"] = True


def is_opted_out(phone):
    if _redis():
        return bool(_rget(f"optout:{phone}"))
    return bool(_local.get(f"optout:{phone}"))


def clear_opted_out(phone):
    if _redis():
        _rdel(f"optout:{phone}")
    else:
        _local.pop(f"optout:{phone}", None)


# ── Bulk wipe ────────────────────────────────────────────────────────────────

def clear_all_conversations(include_optouts=False):
    """Wipe every customer conversation. Leaves state:* (ad config, running ad)
    alone, and keeps opt-outs unless asked, since people who sent STOP should
    stay opted out."""
    patterns = ['session:*', 'history:*']
    if include_optouts:
        patterns.append('optout:*')

    counts = {}
    if not _redis():
        for p in patterns:
            prefix = p[:-1]
            hits = [k for k in list(_local) if k.startswith(prefix)]
            # local sessions are keyed by bare phone, history/optout by prefix
            if prefix == 'session:':
                hits = [k for k in list(_local) if ':' not in k]
            for k in hits:
                _local.pop(k, None)
            counts[p] = len(hits)
        return counts

    for p in patterns:
        keys = _rscan(p)
        for k in keys:
            _rdel(k)
        counts[p] = len(keys)
    return counts
