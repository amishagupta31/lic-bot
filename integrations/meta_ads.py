import os
import time
import requests
from utils.state import get_state, set_state, next_ad_code

GRAPH = "https://graph.facebook.com/v21.0"


def _token():
    t = os.getenv('META_ACCESS_TOKEN')
    if not t:
        raise Exception("META_ACCESS_TOKEN Render pe set nahi hai.")
    return t


def _meta_post(path, body):
    r = requests.post(
        f"{GRAPH}/{path}",
        params={'access_token': _token()},
        json=body,
        timeout=10,
    )
    if not r.ok:
        try:
            e = r.json().get('error', {})
            err = (
                f"{e.get('error_user_title') or e.get('message', r.text)}: "
                f"{e.get('error_user_msg', '')} "
                f"[code:{e.get('code')} subcode:{e.get('error_subcode')}]"
            )
        except Exception:
            err = r.text
        print(f"[_meta_post] FAIL {path} → {r.status_code} {r.text[:800]}")
        raise Exception(err)
    return r.json()


def _meta_get(path, params=None):
    p = dict(params or {})
    p['access_token'] = _token()
    r = requests.get(f"{GRAPH}/{path}", params=p, timeout=10)
    if not r.ok:
        err = r.json().get('error', {}).get('message', r.text)
        raise Exception(err)
    return r.json()


def _require_ad_id(ad_code):
    ad_map = get_state('adMap') or {}
    ad_id = ad_map.get(ad_code)
    if not ad_id:
        raise Exception(f"{ad_code} ka ad ID nahi mila. .env mein META_AD_ID_{ad_code} set karo.")
    return ad_id


def _require_ad_set_id():
    ad_set_id = os.getenv('META_AD_SET_ID')
    if not ad_set_id:
        raise Exception("META_AD_SET_ID .env mein set nahi hai.")
    return ad_set_id


def pause_ad(ad_code):
    ad_id = _require_ad_id(ad_code)
    _meta_post(f"{ad_id}", {"status": "PAUSED"})


def resume_ad(ad_code):
    ad_id = _require_ad_id(ad_code)
    # Activate campaign + ad set first, then the ad itself
    try:
        info = _meta_get(ad_id, params={"fields": "adset_id,campaign_id"})
        if info.get("campaign_id"):
            _meta_post(info["campaign_id"], {"status": "ACTIVE"})
        if info.get("adset_id"):
            _meta_post(info["adset_id"], {"status": "ACTIVE"})
    except Exception as e:
        print(f"resume_ad parent activation warning: {e}")
    _meta_post(f"{ad_id}", {"status": "ACTIVE"})


def update_budget(amount_rupees):
    ad_set_id = _require_ad_set_id()
    daily_budget_paise = amount_rupees * 100
    _meta_post(f"{ad_set_id}", {"daily_budget": daily_budget_paise})


def sync_running_ad():
    ad_map = get_state('adMap') or {}
    if not ad_map:
        return

    active = get_active_ad_codes()
    if active is None:
        print("ℹ️  Could not reach Meta to sync the running ad")
        return
    if active:
        set_state('runningAd', active[0])
        print(f"✅ Running ad synced: {', '.join(active)}")
    else:
        set_state('runningAd', None)
        print("ℹ️  No active ad found at startup")


# What Meta's effective_status values mean to an admin reading WhatsApp.
# `status` is only what we asked for; `effective_status` is what is really
# happening — an ad we set ACTIVE can sit here as DISAPPROVED and spend nothing.
STATUS_LABELS = {
    'ACTIVE':           'Live 🟢',
    'PAUSED':           'Band ⏸️',
    'DISAPPROVED':      'Meta ne reject kiya ❌',
    'PENDING_REVIEW':   'Meta review kar raha hai ⏳',
    'IN_PROCESS':       'Process ho raha hai ⏳',
    'PREAPPROVED':      'Approved, start hone wala ⏳',
    'WITH_ISSUES':      'Issue hai ⚠️',
    'PENDING_BILLING_INFO': 'Billing info chahiye ⚠️',
    'CAMPAIGN_PAUSED':  'Campaign band hai ⏸️',
    'ADSET_PAUSED':     'Ad set band hai ⏸️',
    'ARCHIVED':         'Archived',
    'DELETED':          'Deleted',
}


def status_label(effective_status):
    return STATUS_LABELS.get(effective_status, effective_status or 'Unknown')


def get_ad_statuses():
    """Live status of every registered ad, keyed by ad code.

    One batched Graph call rather than one per ad, and it asks for
    effective_status as well as status: an ad Meta has disapproved still
    reports status=ACTIVE, which is how a dead ad can look healthy.

    Returns None when the lookup fails, so callers can tell "nothing is
    running" apart from "we could not find out".
    """
    ad_map = get_state('adMap') or {}
    if not ad_map:
        return {}

    fields = 'status,effective_status,name'
    try:
        data = _meta_get('', params={'ids': ','.join(ad_map.values()), 'fields': fields})
    except Exception as e:
        print(f"getAdStatuses batch error: {e}")
        data = {}
        for code, ad_id in ad_map.items():
            try:
                data[ad_id] = _meta_get(ad_id, params={'fields': fields})
            except Exception as inner:
                print(f"getAdStatuses error for {code}: {inner}")
        if not data:
            return None

    out = {}
    for code, ad_id in ad_map.items():
        row = data.get(str(ad_id)) or {}
        if not row:
            continue
        out[code] = {
            'status': row.get('status', 'UNKNOWN'),
            'effective_status': row.get('effective_status', row.get('status', 'UNKNOWN')),
            'name': row.get('name', ''),
        }
    return out


def get_active_ad_codes():
    """Codes Meta reports as genuinely delivering, or None if we could not ask."""
    statuses = get_ad_statuses()
    if statuses is None:
        return None
    return sorted(c for c, s in statuses.items() if s['effective_status'] == 'ACTIVE')


def get_spend_since(days=1):
    account_id = os.getenv('META_AD_ACCOUNT_ID')
    if not account_id:
        return None
    try:
        data = _meta_get(
            f"act_{account_id}/insights",
            params={"fields": "spend", "date_preset": "today" if days <= 1 else "last_7d"},
        )
        rows = data.get('data', [])
        if rows:
            return float(rows[0].get('spend', 0))
        return 0.0
    except Exception as e:
        print(f"getSpendSince error: {e}")
        return None


def get_ad_stats(ad_code):
    from integrations.sheets import get_leads_stats
    try:
        ad_id = _require_ad_id(ad_code)
        data = _meta_get(ad_id, params={"fields": "status,effective_status,name"})
        status = data.get('effective_status') or data.get('status', 'UNKNOWN')

        spend_data = _meta_get(
            f"{ad_id}/insights",
            params={"fields": "spend,actions", "date_preset": "lifetime"},
        )
        rows = spend_data.get('data', [])
        spend = float(rows[0].get('spend', 0)) if rows else 0.0

        stats = get_leads_stats(days=90, ad_code=ad_code) or {}
        leads = stats.get('total', 0)
        hot_leads = stats.get('hot', 0)
        cost_per_hot = round(spend / hot_leads, 2) if hot_leads > 0 else None

        return {
            'status': status,
            'spend': round(spend, 2),
            'leads': leads,
            'hotLeads': hot_leads,
            'costPerHotLead': cost_per_hot,
        }
    except Exception as e:
        print(f"getAdStats error: {e}")
        return None


def get_all_ad_stats():
    ad_map = get_state('adMap') or {}
    results = {}
    for code in ad_map:
        results[code] = get_ad_stats(code)
    return results


def _creative_text(spec, message, headline, description):
    """Attach the admin-written copy to a creative spec.

    Meta names these differently per creative type: the headline is `title` in
    video_data and `name` in link_data. Empty fields are left out entirely
    rather than sent blank.
    """
    spec = dict(spec)
    spec['message'] = message
    if headline:
        spec['title' if 'video_id' in spec else 'name'] = headline
    if description:
        spec['link_description'] = description
    return spec


def set_ad_id(ad_code, ad_id):
    ad_map = get_state('adMap') or {}
    ad_map[ad_code] = ad_id
    set_state('adMap', ad_map)


def _wait_for_video(video_id, max_wait=240):
    """Meta processes uploaded video async. Poll till ready, return thumbnail URI."""
    deadline = time.time() + max_wait
    ready = False
    while time.time() < deadline:
        status = None
        try:
            info = _meta_get(video_id, params={"fields": "status"})
            status = (info.get("status") or {}).get("video_status")
            print(f"[video_status] {video_id} -> {status}")
        except Exception as e:
            print(f"[video_status] check error: {e}")

        if status == "ready":
            ready = True
            break
        if status == "error":
            raise Exception("Meta pe video processing fail ho gayi.")
        time.sleep(5)

    if not ready:
        raise Exception("Video abhi tak ready nahi hui (timeout). Chhoti video bhejo ya dobara try karo.")

    # Thumbnail 'ready' ke thodi der baad generate hota hai — retry
    for _ in range(6):
        try:
            thumbs = _meta_get(f"{video_id}/thumbnails").get("data", [])
            if thumbs:
                chosen = next((t for t in thumbs if t.get("is_preferred")), thumbs[0])
                uri = chosen.get("uri")
                print(f"[video_thumb] {uri}")
                return uri
        except Exception as e:
            print(f"[video_thumb] fetch error: {e}")
        time.sleep(5)
    return None


def create_video_ad(ad_code, video_bytes, caption, headline=None, description=None):
    page_id = os.getenv('META_PAGE_ID')
    ad_account_id = os.getenv('META_AD_ACCOUNT_ID')

    if not all([page_id, ad_account_id]):
        raise Exception("META_PAGE_ID, META_AD_ACCOUNT_ID set nahi hain.")

    # Step 1: Upload video to Ad Account via Marketing API
    video_size = len(video_bytes) if video_bytes else 0
    print(f"[video_upload] size={video_size} account=act_{ad_account_id}")
    if not video_bytes or video_size < 100:
        raise Exception(f"Video bytes empty ya too small ({video_size} bytes). WhatsApp se download fail ho sakta hai.")

    upload_url = f"{GRAPH}/act_{ad_account_id}/advideos"
    print(f"[video_upload] POST {upload_url}")
    upload_r = requests.post(
        upload_url,
        params={'access_token': _token()},
        data={'title': f'LIC Bima Sakhi {ad_code}'},
        files={'source': ('video.mp4', video_bytes, 'video/mp4')},
        timeout=180,
    )
    print(f"[video_upload] status={upload_r.status_code} resp={upload_r.text[:300]}")
    if not upload_r.ok:
        err = upload_r.json().get('error', {}).get('message', upload_r.text)
        raise Exception(f"Video upload fail: {err}")
    video_id = upload_r.json()['id']

    # Step 2: Meta processes video async — wait + grab a thumbnail (required by video_data)
    thumb_url = _wait_for_video(video_id)
    if not thumb_url:
        raise Exception("Video ka thumbnail nahi mila. Thodi der baad dobara bhejo.")

    # Step 3: Create ad creative — CTA matches the Click-to-WhatsApp ad set
    print(f"[video_creative] video_id={video_id} page_id={page_id} account=act_{ad_account_id}")
    creative = _meta_post(
        f"act_{ad_account_id}/adcreatives",
        {
            "name": f"Bima Sakhi {ad_code}",
            "object_story_spec": {
                "page_id": page_id,
                "video_data": _creative_text({
                    "video_id": video_id,
                    "image_url": thumb_url,
                    "call_to_action": {
                        "type": "WHATSAPP_MESSAGE",
                        "value": {"app_destination": "WHATSAPP"},
                    },
                }, caption, headline or f"LIC Bima Sakhi {ad_code}", description),
            },
        },
    )
    creative_id = creative['id']
    print(f"[video_creative] creative_id={creative_id}")

    # Step 4: Create ad (PAUSED — bot se chalu karo)
    ad_set_id = _require_ad_set_id()
    print(f"[video_ad] adset_id={ad_set_id}")
    ad = _meta_post(
        f"act_{ad_account_id}/ads",
        {
            "name": f"Bima Sakhi {ad_code}",
            "adset_id": ad_set_id,
            "creative": {"creative_id": creative_id},
            "status": "PAUSED",
        },
    )
    print(f"[video_ad] ad_id={ad['id']}")
    return ad['id']


def create_ad(ad_code, image_url, caption, headline=None, description=None):
    page_id = os.getenv('META_PAGE_ID')
    ad_account_id = os.getenv('META_AD_ACCOUNT_ID')
    display_number = os.getenv('WHATSAPP_DISPLAY_NUMBER')

    if not all([page_id, ad_account_id, display_number]):
        raise Exception("META_PAGE_ID, META_AD_ACCOUNT_ID, WHATSAPP_DISPLAY_NUMBER .env mein set nahi hain.")

    wa_link = f"https://wa.me/{display_number}?text=Hi%20{ad_code}"

    creative = _meta_post(
        f"act_{ad_account_id}/adcreatives",
        {
            "name": f"Bima Sakhi {ad_code}",
            "object_story_spec": {
                "page_id": page_id,
                "link_data": _creative_text({
                    "image_url": image_url,
                    "link": wa_link,
                    "call_to_action": {
                        "type": "WHATSAPP_MESSAGE",
                        "value": {"app_destination": "WHATSAPP"},
                    },
                }, caption, headline, description),
            },
        },
    )
    creative_id = creative['id']

    ad_set_id = _require_ad_set_id()
    ad = _meta_post(
        f"act_{ad_account_id}/ads",
        {
            "name": f"Bima Sakhi {ad_code}",
            "adset_id": ad_set_id,
            "creative": {"creative_id": creative_id},
            "status": "PAUSED",
        },
    )
    return ad['id']
