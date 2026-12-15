import os
from datetime import datetime
from flask import Blueprint, request, jsonify, session, render_template_string
from database import db
from routes.api_admin import admin_required
from routes.email_service import (
    _get_smtp_credentials,
    is_smtp_configured,
    send_email,
    build_update_notification_email,
    build_deadline_reminder_email,
    build_test_notification_email,
    build_reminder_portal_url,
)

notifications_bp = Blueprint('notifications_bp', __name__)


@notifications_bp.after_request
def _no_store_notification_responses(response):
    """Prevent shared/CDN caching of per-user notification preferences or unsubscribe pages."""
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    return response


def _json_dict():
    raw = request.get_json(silent=True)
    return raw if isinstance(raw, dict) else {}


def _clean_str(val, default=""):
    if val is None:
        return default
    return str(val).strip()


def _resolve_email(data=None):
    """Resolve target email from JSON payload, query params, or authenticated session."""
    data = data if isinstance(data, dict) else {}
    email = (
        data.get('email')
        or request.args.get('email')
        or session.get('user_email')
        or (session.get('user') or {}).get('email')
        or ''
    )
    return str(email).strip().lower()


def _resolve_base_url():
    """Return canonical HTTPS/HTTP origin for links inside outgoing emails."""
    return request.host_url.rstrip('/')


def _dispatch_email_and_log(recipient_email, subject, text_body, html_body, notification_type, reference_id=None):
    """Send email via SMTP if configured, log dispatch outcome, and return status tuple."""
    smtp_ready = is_smtp_configured()
    if smtp_ready:
        ok, detail = send_email(recipient_email, subject, text_body, html_body)
        status = 'sent' if ok else 'failed'
    else:
        ok = False
        status = 'queued_preview'
        detail = 'SMTP credentials (SMTP_USER/SMTP_PASSWORD) not configured; logged in preview mode.'
        print(f"[NOTIFICATION PREVIEW] To: {recipient_email} | Subject: {subject}")

    log_entry = db.log_email_dispatch(
        recipient_email=recipient_email,
        subject=subject,
        notification_type=notification_type,
        reference_id=reference_id,
        status=status,
        detail=detail,
    )
    return status, detail, log_entry


def dispatch_due_date_reminders(base_url="", force=False):
    """
    Evaluate all active important dates against subscribed users and send due-date
    reminders for milestones falling within each user's reminder_days_before window.
    """
    dates = db.list_important_dates(active_only=True)
    subscribers = db.list_notification_subscribers()
    sent_count = 0
    preview_count = 0
    skipped_count = 0
    failed_count = 0
    details = []

    for sub in subscribers:
        if not sub.get('deadline_reminders_enabled', True):
            continue
        email = (sub.get('email') or '').strip().lower()
        if not email or '@' not in email:
            continue

        try:
            lead_days = int(sub.get('reminder_days_before') or 3)
        except (TypeError, ValueError):
            lead_days = 3
        name = sub.get('full_name') or 'Student'

        for d in dates:
            days_left = d.get('days_remaining')
            if days_left is None:
                continue
            # Only remind for dates today or within lead_days ahead
            if days_left < 0 or days_left > lead_days:
                continue

            ref_id = f"{d.get('id')}::{d.get('due_date')}"
            if not force and db.has_dispatch_log(email, 'deadline_reminder', ref_id, require_sent=is_smtp_configured()):
                skipped_count += 1
                continue

            subject, text_body, html_body = build_deadline_reminder_email(
                recipient_name=name,
                recipient_email=email,
                title=d.get('title', 'Admission Milestone'),
                due_date=d.get('due_date', ''),
                days_remaining=days_left,
                category=d.get('category', 'cap_round'),
                description=d.get('description', ''),
                action_url=d.get('action_url', '/profile'),
                base_url=base_url,
            )
            status, detail, _ = _dispatch_email_and_log(
                recipient_email=email,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                notification_type='deadline_reminder',
                reference_id=ref_id,
            )
            if status == 'sent':
                sent_count += 1
            elif status == 'queued_preview':
                preview_count += 1
            else:
                failed_count += 1

            details.append({
                "email": email,
                "date_title": d.get('title'),
                "due_date": d.get('due_date'),
                "days_remaining": days_left,
                "status": status,
                "detail": detail,
            })

    return {
        "sent_count": sent_count,
        "preview_count": preview_count,
        "skipped_count": skipped_count,
        "failed_count": failed_count,
        "checked_dates": len(dates),
        "subscribers_checked": len(subscribers),
        "smtp_configured": is_smtp_configured(),
        "details": details,
    }


@notifications_bp.route('/api/notifications/updates', methods=['GET'])
def public_updates_and_dates():
    """Return latest admissions updates and upcoming important dates."""
    updates = db.list_latest_updates(limit=15)
    dates = db.list_important_dates(active_only=True)
    return jsonify({
        "status": "success",
        "updates": updates,
        "important_dates": dates,
        "smtp_configured": is_smtp_configured(),
    }), 200


@notifications_bp.route('/api/notifications/preferences', methods=['GET'])
def get_preferences():
    """Fetch notification preferences and recent email logs for the current user."""
    email = _resolve_email()
    if not email or '@' not in email:
        return jsonify({
            "status": "success",
            "preferences": {
                "email": "",
                "full_name": (session.get('user') or {}).get('name', 'Student Applicant'),
                "email_updates_enabled": True,
                "deadline_reminders_enabled": True,
                "counselor_reminders_enabled": True,
                "weekly_digest_enabled": False,
                "reminder_days_before": 3,
            },
            "recent_logs": [],
            "smtp_configured": is_smtp_configured(),
        }), 200

    prefs = db.get_notification_preferences(email)
    is_owner = bool(session.get('admin_logged_in') or (session.get('user_logged_in') and (session.get('user_email') or '').lower() == email))
    recent_logs = db.list_email_dispatch_logs(recipient_email=email, limit=15) if is_owner else []
    return jsonify({
        "status": "success",
        "preferences": prefs,
        "recent_logs": recent_logs,
        "smtp_configured": is_smtp_configured(),
    }), 200


@notifications_bp.route('/api/notifications/preferences', methods=['POST'])
@notifications_bp.route('/api/notifications/subscribe', methods=['POST'])
def save_preferences():
    """Save email notification preferences and optionally send a confirmation email."""
    data = dict(_json_dict())
    email = _resolve_email(data)
    if not email or '@' not in email:
        return jsonify({
            "status": "error",
            "message": "Please provide a valid email address to enable email notifications."
        }), 400

    session_email = (session.get('user_email') or (session.get('user') or {}).get('email') or '').strip().lower()
    session_name = (session.get('user') or {}).get('name', '') if session_email == email else ''
    if session_name and not data.get('full_name'):
        data['full_name'] = session_name

    prefs = db.upsert_notification_preferences(email, data)
    response = {
        "status": "success",
        "message": f"Email notification preferences saved for {email}.",
        "preferences": prefs,
        "smtp_configured": is_smtp_configured(),
    }

    if data.get('send_welcome'):
        dates = db.list_important_dates(active_only=True)
        subject, text_body, html_body = build_test_notification_email(
            recipient_name=prefs.get('full_name'),
            recipient_email=email,
            prefs=prefs,
            upcoming_dates=dates,
            base_url=_resolve_base_url(),
        )
        mail_status, mail_detail, _ = _dispatch_email_and_log(
            recipient_email=email,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
            notification_type='test_alert',
            reference_id='welcome-subscribe',
        )
        response["email_status"] = mail_status
        response["email_detail"] = mail_detail

    return jsonify(response), 200


@notifications_bp.route('/api/notifications/test-email', methods=['POST'])
def send_test_notification():
    """Send an immediate test notification & upcoming deadlines summary email."""
    data = _json_dict()
    email = _resolve_email(data)
    if not email or '@' not in email:
        return jsonify({
            "status": "error",
            "message": "Please enter a valid email address before sending a test alert."
        }), 400

    session_email = (session.get('user_email') or (session.get('user') or {}).get('email') or '').strip().lower()
    session_name = (session.get('user') or {}).get('name', '') if session_email == email else ''
    prefs = db.upsert_notification_preferences(email, {
        **data,
        "full_name": data.get('full_name') or session_name or ''
    })
    dates = db.list_important_dates(active_only=True)
    subject, text_body, html_body = build_test_notification_email(
        recipient_name=prefs.get('full_name'),
        recipient_email=email,
        prefs=prefs,
        upcoming_dates=dates,
        base_url=_resolve_base_url(),
    )
    mail_status, detail, log_entry = _dispatch_email_and_log(
        recipient_email=email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        notification_type='test_alert',
        reference_id=f"test-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}",
    )

    if mail_status == 'sent':
        msg = f"Test notification & important dates reminder delivered to {email}!"
    elif mail_status == 'failed':
        msg = f"SMTP delivery failed for {email}: {detail}"
    else:
        msg = f"Email alert generated & logged for {email} (SMTP credentials not yet set in environment)."

    return jsonify({
        "status": "success" if mail_status != 'failed' else "error",
        "delivery_status": mail_status,
        "smtp_configured": is_smtp_configured(),
        "message": msg,
        "detail": detail,
        "log": log_entry,
        "preview": {
            "to": email,
            "subject": subject,
            "text": text_body,
        }
    }), 200 if mail_status != 'failed' else 502


@notifications_bp.route('/api/notifications/unsubscribe', methods=['GET'])
def unsubscribe_email():
    """One-click email unsubscribe handler."""
    email = request.args.get('email', '').strip().lower()
    if email and '@' in email:
        db.upsert_notification_preferences(email, {
            "email_updates_enabled": False,
            "deadline_reminders_enabled": False,
            "counselor_reminders_enabled": False,
            "weekly_digest_enabled": False,
        })
    manage_url = build_reminder_portal_url('', '/settings#notificationsAlerts', email)
    return render_template_string("""
        <!DOCTYPE html>
        <html lang="en">
        <head>
          <meta charset="utf-8">
          <meta name="viewport" content="width=device-width, initial-scale=1">
          <title>Unsubscribed - CollegeHub</title>
          <style>
            body { font-family: system-ui, sans-serif; background: #0b1320; color: #f1f5f9; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; padding: 16px; }
            .card { background: #111a2e; border: 1px solid #1e293b; border-radius: 20px; padding: 32px; max-width: 440px; text-align: center; }
            h1 { font-size: 20px; margin: 0 0 10px; color: #ffffff; }
            p { font-size: 14px; color: #94a3b8; line-height: 1.6; margin: 0 0 22px; }
            a { display: inline-block; background: #0d9488; color: #ffffff; text-decoration: none; padding: 10px 20px; border-radius: 12px; font-weight: 700; font-size: 13px; }
          </style>
        </head>
        <body>
          <div class="card">
            <h1>Email Notifications Paused</h1>
            <p>{{ email_text }} will no longer receive update broadcasts or deadline reminder emails from CollegeHub.</p>
            <a href="{{ manage_url }}">Manage Preferences</a>
          </div>
        </body>
        </html>
    """, email_text=email or "Your email", manage_url=manage_url)


@notifications_bp.route('/api/notifications/cron/send-reminders', methods=['GET', 'POST'])
def cron_send_reminders():
    """
    Trigger due-date reminder dispatch (for Vercel Cron or authorized Administrator).
    Validates either CRON_SECRET Bearer token or active admin session.
    """
    cron_secret = os.getenv('CRON_SECRET', '').strip()
    auth_header = request.headers.get('Authorization', '').strip()
    is_cron_auth = bool(cron_secret and auth_header == f"Bearer {cron_secret}")
    is_admin = bool(session.get('admin_logged_in'))

    if not is_admin and not is_cron_auth:
        return jsonify({
            "status": "error",
            "message": "Unauthorized. Admin login or valid CRON_SECRET required."
        }), 401

    data = _json_dict()
    force = bool(data.get('force', False)) or request.args.get('force', '').lower() in ('1', 'true', 'yes')
    summary = dispatch_due_date_reminders(base_url=_resolve_base_url(), force=force)
    return jsonify({
        "status": "success",
        **summary,
    }), 200


@notifications_bp.route('/api/admin/notifications/overview', methods=['GET'])
@admin_required
def admin_notifications_overview():
    """Return subscribers, important dates, latest updates, and email dispatch logs."""
    smtp_sender, _, _, _ = _get_smtp_credentials()
    return jsonify({
        "status": "success",
        "smtp_configured": is_smtp_configured(),
        "smtp_sender": smtp_sender or "",
        "subscribers": db.list_notification_subscribers(),
        "important_dates": db.list_important_dates(active_only=False),
        "latest_updates": db.list_latest_updates(limit=25),
        "dispatch_logs": db.list_email_dispatch_logs(limit=40),
    }), 200


@notifications_bp.route('/api/admin/notifications/dates', methods=['POST'])
@admin_required
def admin_create_important_date():
    """Create a new important date / admission deadline for reminder emails."""
    data = _json_dict()
    title = _clean_str(data.get('title'))
    due_date = _clean_str(data.get('due_date'))
    category = _clean_str(data.get('category'), 'cap_round').lower()
    description = _clean_str(data.get('description'))
    action_url = _clean_str(data.get('action_url'), '/profile')

    if not title:
        return jsonify({"status": "error", "message": "Event title is required."}), 400
    try:
        datetime.strptime(due_date[:10], "%Y-%m-%d")
    except ValueError:
        return jsonify({"status": "error", "message": "Due date must be in YYYY-MM-DD format."}), 400

    record = db.add_important_date(
        title=title,
        due_date=due_date[:10],
        category=category,
        description=description,
        action_url=action_url,
    )
    return jsonify({
        "status": "success",
        "message": "Important date added to calendar.",
        "data": record,
    }), 201


@notifications_bp.route('/api/admin/notifications/dates/<date_id>', methods=['DELETE'])
@admin_required
def admin_delete_important_date(date_id):
    """Remove an important date from the schedule."""
    if not db.delete_important_date(date_id):
        return jsonify({"status": "error", "message": "Important date not found."}), 404
    return jsonify({"status": "success", "message": "Important date removed."}), 200


@notifications_bp.route('/api/admin/notifications/updates', methods=['POST'])
@admin_required
def admin_publish_update():
    """Publish a latest admissions update and broadcast via email to subscribed users."""
    data = _json_dict()
    title = _clean_str(data.get('title'))
    category = _clean_str(data.get('category'), 'admissions').lower()
    summary = _clean_str(data.get('summary'))
    action_url = _clean_str(data.get('action_url'), '/recommendations')
    send_now = bool(data.get('send_email', True))

    if not title or not summary:
        return jsonify({"status": "error", "message": "Update title and summary are required."}), 400

    update_rec = db.add_latest_update(
        title=title,
        category=category,
        summary=summary,
        action_url=action_url,
    )

    sent_count = 0
    preview_count = 0
    failed_count = 0

    if send_now:
        subscribers = db.list_notification_subscribers()
        base_url = _resolve_base_url()
        for sub in subscribers:
            if not sub.get('email_updates_enabled', True):
                continue
            email = (sub.get('email') or '').strip().lower()
            if not email or '@' not in email:
                continue

            subject, text_body, html_body = build_update_notification_email(
                recipient_name=sub.get('full_name') or 'Student',
                recipient_email=email,
                title=title,
                category=category,
                summary=summary,
                action_url=action_url,
                base_url=base_url,
            )
            mail_status, _, _ = _dispatch_email_and_log(
                recipient_email=email,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                notification_type='latest_update',
                reference_id=update_rec.get('id'),
            )
            if mail_status == 'sent':
                sent_count += 1
            elif mail_status == 'queued_preview':
                preview_count += 1
            else:
                failed_count += 1

        total_dispatched = sent_count + preview_count
        if total_dispatched > 0:
            db.mark_update_emailed(update_rec.get('id'), total_dispatched)
            update_rec['recipients_count'] = total_dispatched

    return jsonify({
        "status": "success",
        "message": "Latest update published.",
        "data": update_rec,
        "sent_count": sent_count,
        "preview_count": preview_count,
        "failed_count": failed_count,
        "smtp_configured": is_smtp_configured(),
    }), 201


@notifications_bp.route('/api/admin/notifications/send-reminders', methods=['POST'])
@admin_required
def admin_send_reminders():
    """Manually trigger due-date reminder emails for upcoming important dates."""
    data = _json_dict()
    force = bool(data.get('force', False)) or request.args.get('force', '').lower() in ('1', 'true', 'yes')
    summary = dispatch_due_date_reminders(base_url=_resolve_base_url(), force=force)
    return jsonify({
        "status": "success",
        "message": f"Processed {summary['checked_dates']} active dates across {summary['subscribers_checked']} subscribers.",
        **summary,
    }), 200
