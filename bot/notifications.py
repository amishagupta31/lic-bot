import os
from integrations.whatsapp import send_message

ANSWER_LABELS = {
    'district_karnal':  'Karnal ✅',
    'district_other':   'Doosra district',
    'dist_near':        '50km ke andar ✅',
    'dist_far':         '50km se door ❌',
    'age_yes':          '18+ ✅',
    'age_no':           'Under 18 ❌',
    'edu_cert':         'Certificate hai ✅',
    'edu_no_cert':      'No Certificate ⚠️',
    'edu_fail':         '10th fail ❌',
    'mot_yes':          'Motivated ✅',
    'mot_maybe':        'Maybe ⚠️',
    'comm_yes':         'Tayyar hoon ✅',
    'comm_maybe':       'Needs info ⚠️',
    'comm_no':          'Salary chahiye ❌',
    'time_yes':         'Time hai ✅',
    'time_maybe':       'Limited time ⚠️',
    'time_no':          'Time nahi ❌',
}

EMOJI = {'HOT': '🔥', 'WARM': '⚡', 'COLD': '❄️', 'NOT_QUALIFIED': '❌'}


def _get_admin_phones():
    phones = []
    primary = os.getenv('CLIENT_PHONE')
    if primary:
        phones.append(primary)
    secondary = os.getenv('CLIENT_PHONE_2')
    if secondary:
        phones.append(secondary)
    return phones


def _format_answers(answers):
    lines = []
    for key, val in answers.items():
        if key == 'name':
            lines.append(f"Naam: {val}")
        else:
            label = ANSWER_LABELS.get(val, val)
            lines.append(f"{key.capitalize()}: {label}")
    return '\n'.join(lines)


def send_help_request(phone, name, step_key):
    """Customer is stuck or asked for a person — tell the admins so the offer is real."""
    text = (
        "🙋 *HELP REQUEST*\n\n"
        f"Naam: {name or 'Abhi nahi bataya'}\n"
        f"Number: +{phone}\n"
        f"Atka hua sawaal: {step_key}\n\n"
        "Customer ko buttons samajh nahi aa rahe ya insaan se baat karni hai."
    )
    for admin in _get_admin_phones():
        try:
            send_message(admin, text)
        except Exception as e:
            print(f'Help request send error to {admin}: {e}')


def send_lead_alert(phone, answers, score, category, ad_code, flags=None):
    if category == 'COLD':
        return

    emoji = EMOJI.get(category, '📋')
    name = answers.get('name', 'Unknown')
    ad = ad_code or 'Unknown'

    lines = [f"{emoji} *{category} LEAD — {ad}*\n"]
    lines.append(f"Naam: {name}")
    lines.append(f"Number: +{phone}")
    lines.append(f"Score: {score}/100")
    if flags:
        lines.append(f"Flags: {', '.join(flags)}")
    lines.append("")
    lines.append(_format_answers({k: v for k, v in answers.items() if k != 'name'}))

    text = '\n'.join(lines)

    for admin in _get_admin_phones():
        try:
            send_message(admin, text)
        except Exception as e:
            print(f'Alert send error to {admin}: {e}')
