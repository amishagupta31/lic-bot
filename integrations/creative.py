import os
from integrations.whatsapp import (send_message, get_media_url, get_media_info,
                                   download_media)
from integrations.drive import upload_image
from integrations.claude_client import review_caption
from integrations.meta_ads import create_ad, create_video_ad, set_ad_id
import time
from bot.ad_draft import start_draft
from utils.state import get_state, set_state, next_ad_code, pending_key

# WhatsApp caps its own uploads well below these; the checks catch a file that
# would only fail minutes later, after the admin has written the ad copy.
VIDEO_MIMES = ('video/mp4', 'video/quicktime', 'video/3gpp')
IMAGE_MIMES = ('image/jpeg', 'image/jpg', 'image/png')
MAX_VIDEO_BYTES = 100 * 1024 * 1024
MAX_IMAGE_BYTES = 30 * 1024 * 1024

DEFAULT_CAPTION = (
    "🌟 LIC Bima Sakhi Yojana — Karnal ki Mahilaon ke Liye\n\n"
    "✅ Ghar se kaam karo\n"
    "✅ Pehle saal ₹7,000/mahina stipend\n"
    "✅ Plus commission har policy par\n"
    "✅ IC-38 training free\n\n"
    "Registration fee sirf ₹860\n\n"
    "Interested hain? Abhi message karein!"
)


def _check_media(media_id, mime, allowed_mimes, max_bytes, label):
    """Returns an error message, or None when the file is usable."""
    if mime and not any(mime.startswith(m) for m in allowed_mimes):
        return (f"❌ Yeh file format ({mime}) support nahi hota.\n\n"
                f"{label} bhejein: {', '.join(m.split('/')[1].upper() for m in allowed_mimes)}.")

    # Size is not in the webhook payload, so it needs a lookup. A lookup
    # failure must not block the upload — the byte checks downstream still run.
    try:
        size = int(get_media_info(media_id).get('file_size') or 0)
    except Exception as e:
        print(f"[media_check] size lookup failed for {media_id}: {e}")
        return None

    if size > max_bytes:
        return (f"❌ File bahut badi hai ({size // (1024 * 1024)} MB).\n\n"
                f"Max {max_bytes // (1024 * 1024)} MB tak chalti hai.")
    return None


def handle_creative_launch(message, from_phone):
    """An uploaded file starts a draft; it does not create an ad.

    Previously a video became a live-ready ad in one step, with the headline and
    body filled in by the bot. Meta rejected one of those, and the admin had no
    chance to see the copy first. Now the file is only checked here — the ad
    copy is asked for by bot.ad_draft, and nothing is sent to Meta until the
    admin confirms the finished draft.
    """
    msg_type = message.get('type')

    if msg_type == 'video':
        video = message.get('video', {})
        media_id = video.get('id')
        if not media_id:
            send_message(from_phone, "❌ Video nahi mili. Dobara bhejein.")
            return
        error = _check_media(media_id, video.get('mime_type', ''),
                             VIDEO_MIMES, MAX_VIDEO_BYTES, 'Video')
        if error:
            send_message(from_phone, error)
            return
        # Any stale image draft from the older flow must not be picked up later.
        set_state('pendingCreative', None)
        start_draft(from_phone, 'video', media_id,
                    (video.get('caption') or '').strip())
        return

    if msg_type not in ('image', 'document'):
        return

    if msg_type == 'document':
        doc = message.get('document', {})
        mime = doc.get('mime_type', '')
        if not mime.startswith('image/'):
            send_message(from_phone, "❌ Sirf image files accept hoti hain (JPG/PNG).")
            return
        media_obj = doc
    else:
        media_obj = message.get('image', {})
        mime = media_obj.get('mime_type', '')

    media_id = media_obj.get('id')
    if not media_id:
        send_message(from_phone, "❌ Image nahi mili. Dobara bhejein.")
        return

    error = _check_media(media_id, mime, IMAGE_MIMES, MAX_IMAGE_BYTES, 'Poster')
    if error:
        send_message(from_phone, error)
        return

    set_state('pendingCreative', None)
    start_draft(from_phone, 'image', media_id,
                (media_obj.get('caption') or '').strip())


def launch_pending_creative(from_phone, text):
    pending = get_state('pendingCreative')
    if not pending:
        send_message(from_phone, "Koi pending image nahi hai. Pehle poster bhejo.")
        return

    caption = pending.get('caption', DEFAULT_CAPTION)
    media_id = pending['mediaId']
    set_state('pendingCreative', None)

    ad_type = 'P'
    ad_code = next_ad_code(ad_type)

    set_state(pending_key(from_phone), {
        'action': 'launch_creative',
        'adCode': ad_code,
        'mediaId': media_id,
        'caption': caption,
        'phone': from_phone,
        'createdAt': time.time(),
    })
    send_message(
        from_phone,
        f"Ad *{ad_code}* ke roop mein save hoga. Confirm karein? *HAAN* / *NAHI*"
    )


def launch_creative_after_confirm(from_phone, pending):
    """Publish the confirmed draft. Raises on failure so bot.admin reports it —
    a success message is only ever sent after Meta returns an ad ID."""
    media_type = pending.get('mediaType', 'image')
    media_id = pending['mediaId']
    caption = pending['caption']
    headline = pending.get('headline')
    description = pending.get('description') or None
    ad_code = pending['adCode']

    if media_type == 'video':
        send_message(from_phone, "⏳ Video Facebook pe upload ho rahi hai... 2-3 minute wait karo.")
        url = get_media_url(media_id)
        video_bytes, _mime = download_media(url)
        ad_id = create_video_ad(ad_code, video_bytes, caption,
                                headline=headline, description=description)
    else:
        send_message(from_phone, "⏳ Image upload ho rahi hai, ek minute...")
        try:
            url = get_media_url(media_id)
            img_bytes, mime = download_media(url)
            image_url = upload_image(img_bytes, f"bima_sakhi_{ad_code}.jpg", mime_type=mime)
        except Exception as e:
            raise Exception(f"Drive upload fail: {e}")
        ad_id = create_ad(ad_code, image_url, caption,
                          headline=headline, description=description)

    set_ad_id(ad_code, ad_id)

    send_message(
        from_phone,
        f"✅ *{ad_code} taiyaar!* (PAUSED)\n\n"
        f"Ad ID: {ad_id}\n\n"
        f"Chalu karne ke liye: *{ad_code.lower()} chalu karo*"
    )
