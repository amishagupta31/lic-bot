import os
import sys
import threading
from functools import wraps
from hmac import compare_digest
from flask import Flask, request
from dotenv import load_dotenv

# Force UTF-8 output on Windows so emoji in print() don't crash
if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

load_dotenv()

REQUIRED_ENV = ['WHATSAPP_TOKEN', 'WHATSAPP_PHONE_NUMBER_ID', 'WHATSAPP_VERIFY_TOKEN', 'CLIENT_PHONE']
missing = [k for k in REQUIRED_ENV if not os.getenv(k)]
if missing:
    print(f"❌ Missing in .env: {', '.join(missing)}")
    exit(1)

from privacy import PRIVACY_HTML
from bot.router import handle_incoming_message
from jobs.cron import start_cron_jobs
from integrations.sheets import init_sheet
from integrations.meta_ads import sync_running_ad

app = Flask(__name__)


def debug_only(view):
    """Debug routes expose config and can mutate live data — gate them behind a key."""
    @wraps(view)
    def guard(*args, **kwargs):
        expected = os.getenv('DEBUG_KEY')
        if not expected:
            return {'error': 'Debug routes disabled — DEBUG_KEY not set.'}, 404
        if not compare_digest(request.args.get('key', ''), expected):
            return {'error': 'Not found'}, 404
        return view(*args, **kwargs)
    return guard


@app.route('/webhook', methods=['GET'])
def verify_webhook():
    mode      = request.args.get('hub.mode')
    token     = request.args.get('hub.verify_token')
    challenge = request.args.get('hub.challenge')
    if mode == 'subscribe' and token == os.getenv('WHATSAPP_VERIFY_TOKEN'):
        print('✅ Webhook verified')
        return challenge, 200
    return 'Forbidden', 403


@app.route('/webhook', methods=['POST'])
def webhook():
    body = request.get_json(silent=True) or {}
    if body.get('object') != 'whatsapp_business_account':
        return '', 404

    # Reply 200 immediately — Meta resends to slow webhooks
    def process():
        from utils.state import is_duplicate_message
        # A webhook can carry several entries, changes and messages at once:
        # two messages sent in quick succession are often batched into one
        # POST. Taking only the first silently dropped the rest.
        for entry in (body.get('entry') or []):
            for change in (entry.get('changes') or []):
                value = change.get('value') or {}
                contacts = value.get('contacts') or []
                metadata = value.get('metadata') or {}
                for msg in (value.get('messages') or []):
                    msg_id = msg.get('id', '')
                    if msg_id and is_duplicate_message(msg_id):
                        print(f'Duplicate webhook ignored: {msg_id}')
                        continue
                    try:
                        handle_incoming_message(
                            msg,
                            contacts[0] if contacts else None,
                            metadata,
                        )
                    except Exception as e:
                        # One bad message must not swallow the rest of the batch
                        print(f'Webhook processing error for {msg_id}: {e}')

    threading.Thread(target=process, daemon=True).start()
    return '', 200


@app.route('/')
def health():
    return 'LIC Bot is running ✅ v5'


@app.route('/privacy')
def privacy_policy():
    return PRIVACY_HTML, 200, {'Content-Type': 'text/html; charset=utf-8'}


@app.route('/debug/sheet')
@debug_only
def debug_sheet():
    from integrations.sheets import save_lead
    try:
        save_lead(
            phone='919999999999',
            answers={
                'name': 'Test User',
                'district': 'district_karnal',
                'age': 'age_yes',
                'education': 'edu_cert',
                'motivation': 'mot_yes',
                'commission': 'comm_yes',
                'daily_time': 'time_yes',
            },
            session={'adCode': 'P1'},
            score=85,
            category='HOT',
            flags=[],
        )
        return {'status': 'ok', 'message': 'Test lead saved — check your Google Sheet'}
    except Exception as e:
        return {'status': 'error', 'message': str(e)}, 500


@app.route('/debug/clear-history/<phone>')
@debug_only
def debug_clear_history(phone):
    from bot.sessions import delete_history, delete_session
    delete_history(phone)
    delete_session(phone)
    return {'status': 'ok', 'message': f'History + session cleared for {phone}'}


@app.route('/debug/clear-sessions')
@debug_only
def debug_clear_sessions():
    """Wipe every customer conversation. Pass &optouts=yes to drop STOP records
    too — only do that if you mean to message those people again."""
    from bot.sessions import clear_all_conversations
    include_optouts = request.args.get('optouts') == 'yes'
    try:
        counts = clear_all_conversations(include_optouts=include_optouts)
        return {'status': 'ok', 'deleted': counts, 'optouts_cleared': include_optouts}
    except Exception as e:
        return {'status': 'error', 'message': str(e)}, 500


@app.route('/debug/meta')
@debug_only
def debug_meta():
    from integrations.meta_ads import _token, _meta_get, _meta_post
    result = {'token_set': bool(os.getenv('META_ACCESS_TOKEN'))}
    try:
        tok = _token()
        result['token_prefix'] = tok[:25] + '...'
    except Exception as e:
        result['token_error'] = str(e)
        return result, 500

    p3_id = os.getenv('META_AD_ID_P3')
    if p3_id:
        try:
            result['p3'] = _meta_get(p3_id, params={"fields": "status,name,adset_id,campaign_id"})
        except Exception as e:
            result['p3_error'] = str(e)

    # Test if we can read the ad account
    acct = os.getenv('META_AD_ACCOUNT_ID')
    if acct:
        try:
            result['account'] = _meta_get(f"act_{acct}", params={"fields": "name,account_status"})
        except Exception as e:
            result['account_error'] = str(e)

    # Check video ad env vars
    result['env'] = {
        'META_PAGE_ID': os.getenv('META_PAGE_ID') or 'NOT SET',
        'META_AD_ACCOUNT_ID': os.getenv('META_AD_ACCOUNT_ID') or 'NOT SET',
        'META_AD_SET_ID': os.getenv('META_AD_SET_ID') or 'NOT SET',
        'WHATSAPP_DISPLAY_NUMBER': os.getenv('WHATSAPP_DISPLAY_NUMBER') or 'NOT SET',
    }

    # Verify page access
    page_id = os.getenv('META_PAGE_ID')
    if page_id:
        try:
            result['page'] = _meta_get(page_id, params={"fields": "id,name"})
        except Exception as e:
            result['page_error'] = str(e)

    return result


@app.route('/debug/redis')
@debug_only
def debug_redis():
    from bot.sessions import get_session, set_session, delete_session
    test_phone = 'debug:test:123'
    try:
        set_session(test_phone, {'step': 99, 'test': True, 'answers': {}})
        result = get_session(test_phone)
        delete_session(test_phone)
        ok = result and result.get('step') == 99
        return {
            'redis_url_set': bool(os.getenv('UPSTASH_REDIS_REST_URL')),
            'redis_token_set': bool(os.getenv('UPSTASH_REDIS_REST_TOKEN')),
            'client_phone': os.getenv('CLIENT_PHONE', 'NOT SET'),
            'phone_number_id': os.getenv('WHATSAPP_PHONE_NUMBER_ID', 'NOT SET'),
            'write_read_ok': ok,
            'returned_value': result,
        }
    except Exception as e:
        return {'error': str(e)}, 500


if __name__ == '__main__':
    start_cron_jobs()
    init_sheet()
    sync_running_ad()
    port = int(os.getenv('PORT', 3000))
    app.run(host='0.0.0.0', port=port)
