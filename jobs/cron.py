import os
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

_scheduler = BackgroundScheduler(timezone='Asia/Kolkata')


def _admin_phones():
    phones = []
    for key in ('CLIENT_PHONE', 'CLIENT_PHONE_2'):
        p = os.getenv(key)
        if p:
            phones.append(p)
    return phones


def _send_daily_report():
    from bot.reports import generate_report
    from integrations.whatsapp import send_message

    report = generate_report('live')
    for phone in _admin_phones():
        try:
            send_message(phone, f"📅 *Good Morning! Daily Report*\n\n{report}")
        except Exception as e:
            print(f'Daily report error to {phone}: {e}')


def _send_weekly_report():
    from bot.reports import generate_report
    from integrations.whatsapp import send_message
    from integrations.sheets import get_leads_stats
    from integrations.meta_ads import get_spend_since

    stats = get_leads_stats(days=7) or {}
    spend = get_spend_since(days=7)
    total   = stats.get('total', 0)
    hot     = stats.get('hot', 0)
    warm    = stats.get('warm', 0)
    spend_s = f"₹{spend:.2f}" if spend is not None else "N/A"
    cost    = f"₹{spend/hot:.2f}" if (spend and hot) else "–"

    text = (
        f"📊 *Weekly Report (Last 7 Days)*\n\n"
        f"• Total Leads: *{total}*\n"
        f"• Hot Leads: *{hot}* 🔥\n"
        f"• Warm Leads: *{warm}* ⚡\n"
        f"• Total Spend: *{spend_s}*\n"
        f"• Cost/Hot Lead: *{cost}*"
    )
    for phone in _admin_phones():
        try:
            send_message(phone, text)
        except Exception as e:
            print(f'Weekly report error to {phone}: {e}')


def _check_spend_alerts():
    """Alert if cost per hot lead > ₹250 or ₹200 spend with zero hot leads."""
    from integrations.meta_ads import get_spend_since
    from integrations.sheets import get_leads_stats
    from integrations.whatsapp import send_message
    from utils.state import get_state, set_state

    spend = get_spend_since(days=1)
    if not spend:
        return

    stats = get_leads_stats(days=1) or {}
    hot   = stats.get('hot', 0)

    alerts_sent = get_state('alertsSent') or {}

    # Alert: ₹200+ spend with zero hot leads
    if spend >= 200 and hot == 0:
        key = f"zero_hot_{int(spend // 50) * 50}"  # dedup per ₹50 bracket
        if not alerts_sent.get(key):
            msg = (
                f"⚠️ *Spend Alert*\n\n"
                f"₹{spend:.0f} kharch ho gaya lekin koi Hot Lead nahi aaya.\n"
                f"Ad creative check karein."
            )
            for phone in _admin_phones():
                try:
                    send_message(phone, msg)
                except Exception:
                    pass
            alerts_sent[key] = True
            set_state('alertsSent', alerts_sent)

    # Alert: cost per hot lead > ₹250
    if hot > 0:
        cost = spend / hot
        if cost > 250:
            key = f"high_cpl_{int(cost // 50) * 50}"
            if not alerts_sent.get(key):
                msg = (
                    f"⚠️ *High Cost Alert*\n\n"
                    f"Cost per Hot Lead: ₹{cost:.0f}\n"
                    f"(Recommended: below ₹250)\n\n"
                    f"Ad performance check karein."
                )
                for phone in _admin_phones():
                    try:
                        send_message(phone, msg)
                    except Exception:
                        pass
                alerts_sent[key] = True
                set_state('alertsSent', alerts_sent)

    # Reset alert dedup daily at midnight
    # (handled by APScheduler — _reset_alerts runs at midnight)


def _reset_daily_alerts():
    from utils.state import set_state
    set_state('alertsSent', {})


def start_cron_jobs():
    # Daily report at 9 AM IST
    _scheduler.add_job(_send_daily_report, CronTrigger(hour=9, minute=0))
    # Weekly report every Monday at 9 AM IST
    _scheduler.add_job(_send_weekly_report, CronTrigger(day_of_week='mon', hour=9, minute=0))
    # Spend monitor every 2 hours
    _scheduler.add_job(_check_spend_alerts, CronTrigger(hour='*/2', minute=30))
    # Reset daily alert dedup at midnight
    _scheduler.add_job(_reset_daily_alerts, CronTrigger(hour=0, minute=1))

    _scheduler.start()
    print('⏰ Cron jobs started (daily 9AM, weekly Mon 9AM, spend check every 2h)')
