"""Upload → metadata → confirm → publish. Run: python -m pytest test_ad_draft.py -q

The ad Meta rejected had a headline and body the bot wrote itself. These tests
pin down the replacement: an uploaded file creates nothing, the admin supplies
every piece of copy, and the Marketing API is called only after they confirm —
with exactly the values they typed.
"""

import pytest

import bot.admin as admin
import bot.ad_draft as draft
import integrations.creative as creative

ADMIN = '919883728616'
PENDING = f'pendingConfirm:{ADMIN}'
DRAFT = f'adDraft:{ADMIN}'


@pytest.fixture
def env(monkeypatch):
    shared = {'adMap': {'P1': 'id-p1', 'V1': 'id-v1'}, 'runningAd': 'P1'}
    sent = []
    calls = []
    codes = iter(['V2', 'V3', 'V4'])

    def state_get(key):
        return shared.get(key)

    def state_set(key, value):
        shared[key] = value

    for mod in (admin, draft, creative):
        monkeypatch.setattr(mod, 'get_state', state_get, raising=False)
        monkeypatch.setattr(mod, 'set_state', state_set, raising=False)
        monkeypatch.setattr(mod, 'send_message', lambda to, t: sent.append(t))

    monkeypatch.setattr(draft, 'next_ad_code', lambda c: next(codes))
    monkeypatch.setattr(draft, 'review_caption',
                        lambda cap: {'hasRiskyContent': False})
    monkeypatch.setattr(creative, 'next_ad_code', lambda c: next(codes))
    monkeypatch.setattr(creative, 'get_media_info',
                        lambda mid: {'file_size': 2 * 1024 * 1024, 'url': 'u'})
    monkeypatch.setattr(creative, 'get_media_url', lambda mid: 'https://cdn/x')
    monkeypatch.setattr(creative, 'download_media', lambda u: (b'x' * 5000, 'video/mp4'))
    monkeypatch.setattr(creative, 'upload_image', lambda b, n, mime_type=None: 'https://drive/x')
    monkeypatch.setattr(creative, 'set_ad_id', lambda c, i: calls.append(('set_ad_id', c, i)))

    def fake_video_ad(ad_code, video_bytes, caption, headline=None, description=None):
        calls.append(('create_video_ad', ad_code, caption, headline, description))
        return 'new-video-ad-id'

    def fake_image_ad(ad_code, image_url, caption, headline=None, description=None):
        calls.append(('create_ad', ad_code, caption, headline, description))
        return 'new-image-ad-id'

    monkeypatch.setattr(creative, 'create_video_ad', fake_video_ad)
    monkeypatch.setattr(creative, 'create_ad', fake_image_ad)
    monkeypatch.setattr(admin, '_log', lambda *a, **k: None)
    monkeypatch.setattr(admin, 'pause_ad', lambda c: None)
    monkeypatch.setattr(admin, 'resume_ad', lambda c: None)
    return {'shared': shared, 'sent': sent, 'calls': calls}


def send_video(caption='', mime='video/mp4'):
    return {'type': 'video', 'video': {'id': 'media-v', 'mime_type': mime,
                                       'caption': caption}}


def send_image(caption='', mime='image/jpeg'):
    return {'type': 'image', 'image': {'id': 'media-p', 'mime_type': mime,
                                       'caption': caption}}


def say(*texts):
    for text in texts:
        admin.handle_admin_command({'type': 'text', 'text': {'body': text}}, ADMIN)


def upload(env, message):
    admin.handle_admin_command(message, ADMIN)
    return env['sent']


def creation_calls(env):
    return [c for c in env['calls'] if c[0] in ('create_video_ad', 'create_ad')]


# ── An upload creates nothing on its own ─────────────────────────────────────

def test_video_upload_asks_instead_of_publishing(env):
    replies = upload(env, send_video())
    assert creation_calls(env) == [], 'the ad was created before anything was asked'
    assert env['shared'].get(PENDING) is None
    assert '1/3' in replies[-1] and 'Primary text' in replies[-1]


def test_poster_upload_asks_too(env):
    replies = upload(env, send_image())
    assert creation_calls(env) == []
    assert '1/3' in replies[-1]


def test_every_field_is_asked_in_order(env):
    upload(env, send_video())
    say('Naya message yahan')
    assert '2/3' in env['sent'][-1] and 'Headline' in env['sent'][-1]
    say('Bima Sakhi Karnal')
    assert '3/3' in env['sent'][-1] and 'Description' in env['sent'][-1]


# ── The admin's copy is what reaches Meta ────────────────────────────────────

def test_admin_copy_is_sent_verbatim(env):
    upload(env, send_video())
    say('Mera apna primary text', 'Meri Headline', 'Meri Description', 'haan')

    assert ('create_video_ad', 'V2', 'Mera apna primary text',
            'Meri Headline', 'Meri Description') in env['calls']


def test_nothing_is_published_before_confirmation(env):
    upload(env, send_video())
    say('Text', 'Headline', 'Desc')
    assert creation_calls(env) == []
    assert env['shared'][PENDING]['action'] == 'launch_creative'
    assert 'HAAN' in env['sent'][-1]


def test_nahi_at_the_summary_creates_nothing(env):
    upload(env, send_video())
    say('Text', 'Headline', 'Desc', 'nahi')
    assert creation_calls(env) == []
    assert env['shared'].get(PENDING) is None


def test_summary_shows_every_value_before_confirming(env):
    upload(env, send_video())
    say('Primary copy here', 'Head line', 'Desc line')
    summary = env['sent'][-1]
    for value in ('Primary copy here', 'Head line', 'Desc line', 'V2', 'PAUSED'):
        assert value in summary


def test_poster_publishes_through_the_image_path(env):
    upload(env, send_image())
    say('Poster text', 'Poster head', 'skip', 'haan')
    assert ('create_ad', 'V2', 'Poster text', 'Poster head', None) in env['calls']


# ── Answer handling ──────────────────────────────────────────────────────────

def test_same_keeps_the_caption_sent_with_the_file(env):
    upload(env, send_video(caption='Caption jo video ke saath aayi'))
    say('same', 'Headline', 'skip', 'haan')
    call = creation_calls(env)[0]
    assert call[2] == 'Caption jo video ke saath aayi'


def test_skip_leaves_the_description_empty(env):
    upload(env, send_video())
    say('Text', 'Headline', 'skip', 'haan')
    assert creation_calls(env)[0][4] is None


def test_overlong_headline_is_refused_and_re_asked(env):
    upload(env, send_video())
    say('Text', 'x' * 60)
    assert 'max 40' in env['sent'][-1]
    assert env['shared'][DRAFT]['step'] == 'headline'

    say('Chhoti headline')
    assert '3/3' in env['sent'][-1]


def test_empty_headline_is_refused(env):
    upload(env, send_video())
    say('Text', '   ')
    assert env['shared'][DRAFT]['step'] == 'headline'


def test_cancel_abandons_the_draft(env):
    upload(env, send_video())
    say('Text', 'cancel')
    assert env['shared'].get(DRAFT) is None
    assert creation_calls(env) == []
    assert 'cancel' in env['sent'][-1].lower()


def test_a_command_word_typed_as_copy_is_kept_as_copy(env):
    """Ad copy can contain any word. Treating "report" as a command here would
    make that caption impossible to write."""
    upload(env, send_video())
    say('report')
    assert env['shared'][DRAFT]['primaryText'] == 'report'
    assert not any(c[0] == 'report' for c in env['calls'])


def test_an_expired_draft_does_not_capture_later_messages(env):
    upload(env, send_video())
    env['shared'][DRAFT]['expiresAt'] = 0
    env['sent'].clear()
    say('help')
    assert env['shared'].get(DRAFT) is None
    assert 'Admin Commands' in env['sent'][-1]


# ── Compliance ───────────────────────────────────────────────────────────────

def test_risky_copy_is_re_asked_and_keeps_the_other_answers(env, monkeypatch):
    monkeypatch.setattr(draft, 'review_caption', lambda cap: {
        'hasRiskyContent': True, 'warning': 'Job guarantee claim',
        'suggestion': 'Stipend ko guarantee mat likhein'})
    upload(env, send_video())
    say('Guaranteed job milegi', 'Headline', 'Desc')

    assert creation_calls(env) == []
    assert env['shared'][DRAFT]['step'] == 'primary_text'
    assert env['shared'][DRAFT]['headline'] == 'Headline'
    assert 'Job guarantee claim' in env['sent'][-1]


def test_video_copy_is_reviewed_like_poster_copy(env, monkeypatch):
    """Video captions used to skip the compliance review that images got."""
    seen = []
    monkeypatch.setattr(draft, 'review_caption',
                        lambda cap: seen.append(cap) or {'hasRiskyContent': False})
    upload(env, send_video())
    say('Video ka text', 'Headline', 'skip')
    assert seen == ['Video ka text']


def test_a_failed_review_publishes_nothing(env, monkeypatch):
    monkeypatch.setattr(draft, 'review_caption', lambda cap: {'reviewFailed': True})
    upload(env, send_video())
    say('Text', 'Headline', 'skip')
    assert creation_calls(env) == []
    assert env['shared'].get(PENDING) is None


# ── Media validation ─────────────────────────────────────────────────────────

def test_unsupported_video_format_is_refused_before_any_draft(env):
    replies = upload(env, send_video(mime='video/x-matroska'))
    assert env['shared'].get(DRAFT) is None
    assert 'support nahi' in replies[-1]


def test_unsupported_image_format_is_refused(env):
    replies = upload(env, send_image(mime='image/webp'))
    assert env['shared'].get(DRAFT) is None
    assert 'support nahi' in replies[-1]


def test_oversized_file_is_refused(env, monkeypatch):
    monkeypatch.setattr(creative, 'get_media_info',
                        lambda mid: {'file_size': 400 * 1024 * 1024})
    replies = upload(env, send_video())
    assert env['shared'].get(DRAFT) is None
    assert 'bahut badi' in replies[-1]


def test_a_size_lookup_failure_does_not_block_the_upload(env, monkeypatch):
    def boom(mid):
        raise Exception('graph timeout')
    monkeypatch.setattr(creative, 'get_media_info', boom)
    replies = upload(env, send_video())
    assert '1/3' in replies[-1]


# ── Failure is reported as failure ───────────────────────────────────────────

def test_a_meta_failure_never_reports_success(env, monkeypatch):
    def boom(ad_code, video_bytes, caption, headline=None, description=None):
        raise Exception('Meta rejected the upload')
    monkeypatch.setattr(creative, 'create_video_ad', boom)

    upload(env, send_video())
    say('Text', 'Headline', 'skip', 'haan')
    assert 'taiyaar' not in env['sent'][-1]
    assert 'nahi ho paya' in env['sent'][-1]
    assert not any(c[0] == 'set_ad_id' for c in env['calls'])


def test_the_new_ad_is_registered_only_after_meta_returns_an_id(env):
    upload(env, send_video())
    say('Text', 'Headline', 'skip', 'haan')
    assert ('set_ad_id', 'V2', 'new-video-ad-id') in env['calls']
    assert 'taiyaar' in env['sent'][-1]


def test_uploaded_ad_is_created_paused_not_live(env):
    upload(env, send_video())
    say('Text', 'Headline', 'skip', 'haan')
    assert 'PAUSED' in env['sent'][-1]
    assert env['shared'].get('runningAd') == 'P1', 'upload changed the live ad'


# ── The creative payload Meta receives ───────────────────────────────────────

def test_headline_and_description_land_in_the_right_meta_fields():
    """Meta names the headline `title` in video_data and `name` in link_data."""
    from integrations.meta_ads import _creative_text

    video = _creative_text({'video_id': 'v1'}, 'body', 'My Headline', 'My Desc')
    assert video['title'] == 'My Headline'
    assert video['link_description'] == 'My Desc'
    assert video['message'] == 'body'

    link = _creative_text({'image_url': 'u', 'link': 'l'}, 'body', 'My Headline', None)
    assert link['name'] == 'My Headline'
    assert 'link_description' not in link, 'empty description sent to Meta'
