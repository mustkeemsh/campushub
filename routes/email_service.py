import html
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from urllib.parse import quote
from config import Config


def _get_smtp_credentials():
    """Return normalized SMTP credentials from Config or live environment."""
    smtp_user = (Config.SMTP_USER or os.getenv('SMTP_USER', '')).strip()
    smtp_pass = (Config.SMTP_PASSWORD or os.getenv('SMTP_PASSWORD', '')).strip()
    smtp_server = (Config.SMTP_SERVER or os.getenv('SMTP_SERVER', 'smtp.gmail.com')).strip() or 'smtp.gmail.com'
    smtp_port = Config.SMTP_PORT or int(os.getenv('SMTP_PORT', '587') or '587')
    # Google App Passwords are displayed in 4-character groups separated by spaces
    if 'gmail' in smtp_server.lower() and smtp_pass:
        smtp_pass = smtp_pass.replace(' ', '')
    return smtp_user, smtp_pass, smtp_server, smtp_port


def is_smtp_configured():
    """Return True if SMTP sender credentials are configured."""
    smtp_user, smtp_pass, _, _ = _get_smtp_credentials()
    return bool(smtp_user and smtp_pass)


def send_email(to_email, subject, text_content, html_content=None):
    """
    Dispatch a transactional or notification email via configured SMTP server.
    Returns (sent: bool, status_message: str).
    """
    smtp_user, smtp_pass, smtp_server, smtp_port = _get_smtp_credentials()

    if not smtp_user or not smtp_pass:
        return False, "SMTP credentials (SMTP_USER/SMTP_PASSWORD) are not configured."

    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From'] = f"{Config.SMTP_FROM_NAME} <{smtp_user}>"
        msg['To'] = to_email

        msg.attach(MIMEText(text_content, 'plain', 'utf-8'))
        if html_content:
            msg.attach(MIMEText(html_content, 'html', 'utf-8'))

        if Config.SMTP_USE_SSL or smtp_port == 465:
            server = smtplib.SMTP_SSL(smtp_server, smtp_port, timeout=12)
        else:
            server = smtplib.SMTP(smtp_server, smtp_port, timeout=12)
            if Config.SMTP_USE_TLS:
                server.starttls()

        server.login(smtp_user, smtp_pass)
        server.send_message(msg)
        server.quit()
        print(f"[EMAIL SUCCESS] Sent '{subject}' to {to_email}")
        return True, "Email delivered via SMTP."
    except Exception as e:
        print(f"[EMAIL ERROR] Could not send '{subject}' to {to_email}: {e}")
        return False, str(e)


def _wrap_branded_email(header_subtitle, title, body_html, recipient_email="", base_url=""):
    """Wrap email body in consistent CollegeHub HTML shell with unsubscribe link."""
    base = (base_url or "https://campushub-seven-rho.vercel.app").rstrip("/")
    unsub_link = f"{base}/api/notifications/unsubscribe?email={quote(recipient_email)}" if recipient_email else f"{base}/settings#notificationsAlerts"
    manage_link = f"{base}/settings#notificationsAlerts"

    return f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f1f5f9; margin: 0; padding: 24px; color: #0f172a; }}
    .container {{ max-width: 560px; margin: 0 auto; background: #ffffff; border-radius: 20px; overflow: hidden; border: 1px solid #e2e8f0; box-shadow: 0 10px 25px rgba(0,0,0,0.06); }}
    .header {{ background: linear-gradient(135deg, #004d4d 0%, #0f1e36 100%); padding: 26px 28px; text-align: center; color: #ffffff; }}
    .logo {{ font-size: 24px; font-weight: 800; letter-spacing: -0.5px; }}
    .logo span {{ color: #4fd1c5; }}
    .subtitle {{ font-size: 12px; opacity: 0.85; margin-top: 4px; }}
    .content {{ padding: 30px 28px; }}
    .title {{ font-size: 20px; font-weight: 700; color: #0f172a; margin: 0 0 14px; }}
    .text {{ font-size: 14px; color: #475569; line-height: 1.65; margin: 0 0 18px; }}
    .cta {{ display: inline-block; background: #0d9488; color: #ffffff !important; text-decoration: none; font-weight: 700; font-size: 13px; padding: 12px 22px; border-radius: 12px; }}
    .footer {{ border-top: 1px solid #f1f5f9; padding: 18px 28px; font-size: 11px; color: #64748b; text-align: center; line-height: 1.6; background: #f8fafc; }}
    .footer a {{ color: #0d9488; text-decoration: underline; }}
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div class="logo">College<span>Hub</span></div>
      <div class="subtitle">{html.escape(header_subtitle)}</div>
    </div>
    <div class="content">
      <h1 class="title">{html.escape(title)}</h1>
      {body_html}
    </div>
    <div class="footer">
      &copy; 2026 CollegeHub Academic Matrix. All rights reserved.<br>
      <a href="{manage_link}">Manage Notification Preferences</a> &bull;
      <a href="{unsub_link}">Unsubscribe from Emails</a>
    </div>
  </div>
</body>
</html>"""


def build_verification_code_email(code):
    """Build text and HTML payload for 6-digit password reset verification email."""
    safe_code = html.escape(str(code))
    subject = f"{code} is your CollegeHub verification code"
    text_content = f"""Hello,

Your 6-digit verification code for resetting your CollegeHub account password is:

    {code}

This code is valid for 10 minutes.
If you did not request this verification code, please ignore this email.

Best regards,
CollegeHub Academic Admissions Team
"""
    html_content = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f1f5f9; margin: 0; padding: 24px; color: #0f172a; }}
    .container {{ max-width: 500px; margin: 0 auto; background: #ffffff; border-radius: 20px; overflow: hidden; border: 1px solid #e2e8f0; box-shadow: 0 10px 25px rgba(0,0,0,0.06); }}
    .header {{ background: #004d4d; padding: 28px 24px; text-align: center; color: #ffffff; }}
    .logo {{ font-size: 24px; font-weight: 800; letter-spacing: -0.5px; }}
    .logo span {{ color: #4fd1c5; }}
    .content {{ padding: 32px 28px; }}
    .title {{ font-size: 20px; font-weight: 700; color: #0f172a; margin-bottom: 12px; }}
    .text {{ font-size: 14px; color: #475569; line-height: 1.6; margin-bottom: 24px; }}
    .otp-box {{ background: #f0fdfa; border: 2px dashed #0d9488; border-radius: 14px; padding: 20px; text-align: center; margin-bottom: 24px; }}
    .otp-label {{ font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 1px; color: #0d9488; margin-bottom: 6px; }}
    .otp-code {{ font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace; font-size: 36px; font-weight: 800; letter-spacing: 8px; color: #004d4d; }}
    .otp-expiry {{ font-size: 12px; color: #0f766e; margin-top: 8px; font-weight: 600; }}
    .security-note {{ font-size: 12px; color: #64748b; line-height: 1.5; background: #f8fafc; border-left: 3px solid #cbd5e1; padding: 12px 14px; border-radius: 0 8px 8px 0; margin-bottom: 24px; }}
    .footer {{ border-top: 1px solid #f1f5f9; padding: 20px 28px; font-size: 12px; color: #94a3b8; text-align: center; line-height: 1.5; }}
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div class="logo">College<span>Hub</span></div>
      <div style="font-size: 12px; opacity: 0.85; margin-top: 4px;">Academic Admissions &amp; Counseling Matrix</div>
    </div>
    <div class="content">
      <div class="title">Reset Account Password</div>
      <div class="text">
        We received a request to reset your password. Please use the following 6-digit verification code to complete the verification process:
      </div>
      <div class="otp-box">
        <div class="otp-label">Verification Code</div>
        <div class="otp-code">{safe_code}</div>
        <div class="otp-expiry">&#9201; Valid for 10 minutes</div>
      </div>
      <div class="security-note">
        <strong>Security Notice:</strong> Never share this code with anyone. CollegeHub counselors will never ask for your verification code. If you did not make this request, please disregard this email.
      </div>
    </div>
    <div class="footer">
      &copy; 2026 CollegeHub Academic Admissions. All rights reserved.<br>
      This is an automated security transmission. Replies to this email are not monitored.
    </div>
  </div>
</body>
</html>"""
    return subject, text_content, html_content


def build_update_notification_email(recipient_name, recipient_email, title, category, summary, action_url="/recommendations", base_url=""):
    """Build subject, text, and HTML email for Latest Admissions Updates."""
    name = (recipient_name or "Student").strip()
    cat_label = (category or "admissions").replace("_", " ").title()
    base = (base_url or "https://campushub-seven-rho.vercel.app").rstrip("/")
    full_action = action_url if action_url.startswith("http") else f"{base}{action_url if action_url.startswith('/') else '/' + action_url}"

    subject = f"[CollegeHub Update] {title}"
    text_content = f"""Hello {name},

Latest CollegeHub Admissions Update ({cat_label}):
{title}

{summary}

View details on CollegeHub: {full_action}

Manage your email preferences: {base}/settings#notificationsAlerts
"""
    body_html = f"""
      <div style="display:inline-block;padding:4px 10px;border-radius:999px;background:#ccfbf1;color:#0f766e;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.6px;margin-bottom:14px;">
        Latest Update &bull; {html.escape(cat_label)}
      </div>
      <p class="text">Hi <strong>{html.escape(name)}</strong>,</p>
      <p class="text">{html.escape(summary)}</p>
      <div style="margin-top:22px;margin-bottom:8px;">
        <a href="{html.escape(full_action)}" class="cta">Open CollegeHub Portal &rarr;</a>
      </div>
    """
    html_content = _wrap_branded_email(
        "Latest Admissions & Cutoff Updates",
        title,
        body_html,
        recipient_email=recipient_email,
        base_url=base,
    )
    return subject, text_content, html_content


def build_deadline_reminder_email(recipient_name, recipient_email, title, due_date, days_remaining, category, description, action_url="/profile", base_url=""):
    """Build subject, text, and HTML email for Important Date / Deadline Reminders."""
    name = (recipient_name or "Student").strip()
    cat_label = (category or "deadline").replace("_", " ").title()
    base = (base_url or "https://campushub-seven-rho.vercel.app").rstrip("/")
    full_action = action_url if action_url.startswith("http") else f"{base}{action_url if action_url.startswith('/') else '/' + action_url}"

    if days_remaining <= 0:
        urgency_label = "Due Today"
    elif days_remaining == 1:
        urgency_label = "Due Tomorrow (1 Day Left)"
    else:
        urgency_label = f"Due in {days_remaining} Days"

    subject = f"[Reminder: {urgency_label}] {title} ({due_date})"
    text_content = f"""Hello {name},

Important Admissions Date Reminder ({urgency_label}):
Event: {title}
Due Date: {due_date}
Category: {cat_label}

{description}

Take action on CollegeHub: {full_action}

Manage your email reminders: {base}/settings#notificationsAlerts
"""
    body_html = f"""
      <div style="display:inline-block;padding:4px 10px;border-radius:999px;background:#fef3c7;color:#b45309;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.6px;margin-bottom:14px;">
        &#9200; Important Date Reminder &bull; {html.escape(urgency_label)}
      </div>
      <p class="text">Hi <strong>{html.escape(name)}</strong>,</p>
      <div style="background:#f8fafc;border:1px solid #cbd5e1;border-left:4px solid #0d9488;border-radius:12px;padding:16px 18px;margin-bottom:18px;">
        <div style="font-size:12px;color:#0f766e;font-weight:700;text-transform:uppercase;margin-bottom:4px;">{html.escape(cat_label)}</div>
        <div style="font-size:16px;font-weight:800;color:#0f172a;margin-bottom:6px;">{html.escape(title)}</div>
        <div style="font-size:13px;font-weight:700;color:#b45309;">Due Date: {html.escape(due_date)} ({html.escape(urgency_label)})</div>
      </div>
      <p class="text">{html.escape(description)}</p>
      <div style="margin-top:22px;margin-bottom:8px;">
        <a href="{html.escape(full_action)}" class="cta">Review on Student Hub &rarr;</a>
      </div>
    """
    html_content = _wrap_branded_email(
        "Important Admission Dates & Deadline Reminder",
        f"Upcoming Deadline: {title}",
        body_html,
        recipient_email=recipient_email,
        base_url=base,
    )
    return subject, text_content, html_content


def build_test_notification_email(recipient_name, recipient_email, prefs, upcoming_dates, base_url=""):
    """Build a test / subscription confirmation email summarizing preferences and upcoming dates."""
    name = (recipient_name or "Student").strip()
    base = (base_url or "https://campushub-seven-rho.vercel.app").rstrip("/")

    dates_lines = []
    dates_html_items = []
    for d in (upcoming_dates or [])[:5]:
        dates_lines.append(f"  - {d.get('due_date')}: {d.get('title')}")
        dates_html_items.append(
            f"<li style='margin-bottom:8px;'><strong>{html.escape(str(d.get('due_date')))}</strong>: {html.escape(str(d.get('title')))}</li>"
        )
    if not dates_lines:
        dates_lines.append("  - No upcoming deadlines scheduled yet.")
        dates_html_items.append("<li>No upcoming deadlines scheduled yet.</li>")

    lead_days = prefs.get('reminder_days_before', 3)
    subject = "CollegeHub Email Notifications & Important Date Reminders Enabled"
    text_content = f"""Hello {name},

Your CollegeHub email alerts are active for {recipient_email}!

Active Preferences:
  - Latest Updates & Cutoffs: {'Enabled' if prefs.get('email_updates_enabled', True) else 'Disabled'}
  - Important Date Reminders: {'Enabled' if prefs.get('deadline_reminders_enabled', True) else 'Disabled'} ({lead_days} days before deadline)
  - Counselor & Verification Alerts: {'Enabled' if prefs.get('counselor_reminders_enabled', True) else 'Disabled'}
  - Weekly Admissions Digest: {'Enabled' if prefs.get('weekly_digest_enabled', False) else 'Disabled'}

Upcoming Important Dates:
{chr(10).join(dates_lines)}

Manage your preferences anytime: {base}/settings#notificationsAlerts
"""
    body_html = f"""
      <div style="display:inline-block;padding:4px 10px;border-radius:999px;background:#dcfce7;color:#15803d;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.6px;margin-bottom:14px;">
        &#10003; Email Notifications Active
      </div>
      <p class="text">Hi <strong>{html.escape(name)}</strong>,</p>
      <p class="text">Your email address (<strong>{html.escape(recipient_email)}</strong>) is subscribed to CollegeHub admissions updates and deadline reminders ({lead_days} day(s) notice).</p>
      <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;padding:16px 18px;margin-bottom:18px;">
        <div style="font-size:12px;font-weight:800;color:#0f172a;text-transform:uppercase;margin-bottom:8px;">Upcoming Important Dates</div>
        <ul style="margin:0;padding-left:18px;font-size:13px;color:#334155;">
          {''.join(dates_html_items)}
        </ul>
      </div>
      <div style="margin-top:20px;">
        <a href="{base}/profile" class="cta">Open Student Hub &rarr;</a>
      </div>
    """
    html_content = _wrap_branded_email(
        "Email Alert Preferences & Calendar Summary",
        "Your Email Notifications Are Ready",
        body_html,
        recipient_email=recipient_email,
        base_url=base,
    )
    return subject, text_content, html_content
