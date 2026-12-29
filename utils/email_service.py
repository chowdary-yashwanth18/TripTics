"""
Transactional Email Delivery Service for TripTics (Gmail SMTP / Standard SMTP).
Uses Python stdlib smtplib + email.message with TLS/SSL encryption and HTML templates.
Never exposes OTP codes, credentials, or raw SMTP secrets in logs, console, or API responses.
"""

from email.message import EmailMessage
from html import escape
import os
import smtplib
import ssl


def _read_env_var(name, default=""):
    val = os.environ.get(name, "").strip()
    if val:
        return val
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if os.path.exists(env_path):
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip() == name:
                        return v.strip().strip('"').strip("'")
        except Exception:
            pass
    return default


def get_email_gateway_status():
    """Reports SMTP mail configuration status without revealing secrets."""
    gmail_user = _read_env_var("GMAIL_SMTP_USER")
    gmail_pass = _read_env_var("GMAIL_APP_PASSWORD").replace(" ", "")
    custom_host = _read_env_var("TRIPTICS_SMTP_HOST")
    custom_user = _read_env_var("TRIPTICS_SMTP_USER")
    custom_pass = _read_env_var("TRIPTICS_SMTP_PASS")

    if gmail_user and gmail_pass:
        return {
            "configured": True,
            "provider": "Gmail SMTP",
            "host": custom_host or "smtp.gmail.com",
            "port": int(_read_env_var("TRIPTICS_SMTP_PORT", "587") or 587),
            "user": gmail_user,
            "password": gmail_pass,
            "from_addr": _read_env_var("TRIPTICS_SMTP_FROM") or gmail_user,
            "from_name": _read_env_var("GMAIL_FROM_NAME", "TripTics Security"),
        }
    if custom_host and custom_user and custom_pass:
        return {
            "configured": True,
            "provider": "Custom SMTP",
            "host": custom_host,
            "port": int(_read_env_var("TRIPTICS_SMTP_PORT", "587") or 587),
            "user": custom_user,
            "password": custom_pass,
            "from_addr": _read_env_var("TRIPTICS_SMTP_FROM") or custom_user,
            "from_name": _read_env_var("GMAIL_FROM_NAME", "TripTics Security"),
        }
    return {
        "configured": False,
        "provider": "Unconfigured",
        "host": "",
        "port": 587,
        "user": "",
        "password": "",
        "from_addr": "",
        "from_name": "TripTics Security",
    }


def build_password_reset_otp_email(to_email, recipient_name, otp_code, ttl_minutes=5, from_addr="noreply@triptics.ai", from_name="TripTics Security"):
    """Constructs a branded plain-text + HTML EmailMessage for password reset OTP delivery."""
    safe_name = escape(str(recipient_name or "Admin").strip() or "Admin")
    safe_otp = escape(str(otp_code).strip())
    ttl = int(ttl_minutes or 5)

    msg = EmailMessage()
    msg["Subject"] = f"TripTics Password Reset Code (Expires in {ttl} Minutes)"
    msg["From"] = f"{from_name} <{from_addr}>" if from_name else from_addr
    msg["To"] = to_email

    msg.set_content(
        f"Hello {recipient_name or 'Admin'},\n\n"
        f"We received a request to reset the password for your TripTics account ({to_email}).\n\n"
        f"Your 6-digit verification code is: {otp_code}\n\n"
        f"This code expires in {ttl} minutes and can only be used once.\n\n"
        "Security Notice: If you did not request a password reset, please ignore this email and secure your account immediately. Do not share this code with anyone.\n\n"
        "- TripTics Security Team"
    )

    html_body = f"""\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>TripTics Password Reset OTP</title>
</head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:32px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:540px;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid #e2e8f0;box-shadow:0 12px 30px rgba(15,23,42,0.08);">
          <tr>
            <td style="background:linear-gradient(135deg,#0f172a 0%,#1e3a8a 100%);padding:26px 32px;text-align:left;">
              <div style="font-size:12px;letter-spacing:0.18em;text-transform:uppercase;color:#38bdf8;font-weight:700;">TRIP TICS SECURITY</div>
              <h1 style="margin:6px 0 0;font-size:21px;font-weight:700;color:#ffffff;">Admin &amp; Account Password Reset</h1>
            </td>
          </tr>
          <tr>
            <td style="padding:28px 32px;">
              <p style="margin:0 0 14px;font-size:15px;line-height:1.6;color:#334155;">
                Hello <strong>{safe_name}</strong>,
              </p>
              <p style="margin:0 0 20px;font-size:14px;line-height:1.6;color:#475569;">
                Use the single-use 6-digit verification code below to verify your identity and reset your TripTics password:
              </p>
              <div style="background:#f8fafc;border:2px dashed #3b82f6;border-radius:12px;padding:18px;text-align:center;margin:0 0 20px;">
                <div style="font-size:11px;letter-spacing:0.14em;text-transform:uppercase;color:#64748b;font-weight:700;margin-bottom:6px;">VERIFICATION CODE</div>
                <div style="font-size:32px;font-weight:800;letter-spacing:0.28em;color:#0f172a;font-family:'Courier New',monospace;">{safe_otp}</div>
                <div style="margin-top:8px;font-size:12px;color:#0284c7;font-weight:600;">Valid for {ttl} minutes only</div>
              </div>
              <div style="background:#fef2f2;border-left:4px solid #ef4444;border-radius:6px;padding:12px 14px;margin:0 0 18px;">
                <p style="margin:0;font-size:12.5px;line-height:1.5;color:#991b1b;">
                  <strong>Security Warning:</strong> If you did not request this password reset, ignore this email immediately and review recent logins in your TripTics Admin Console. Never share this OTP with anyone.
                </p>
              </div>
              <p style="margin:0;font-size:12px;color:#94a3b8;">
                This automated security email was sent to {escape(to_email)}.
              </p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""
    msg.add_alternative(html_body, subtype="html")
    return msg


def send_password_reset_otp_email(to_email, recipient_name, otp_code, ttl_minutes=5, smtp_factory=None):
    """
    Dispatches the HTML OTP email over Gmail SMTP (TLS/SSL).
    Returns (sent: bool, public_status_message: str).
    Never prints or returns the OTP code itself.
    """
    cfg = get_email_gateway_status()
    if not cfg["configured"]:
        return False, "Gmail SMTP credentials (GMAIL_SMTP_USER & GMAIL_APP_PASSWORD) are not configured in .env."

    msg = build_password_reset_otp_email(
        to_email=to_email,
        recipient_name=recipient_name,
        otp_code=otp_code,
        ttl_minutes=ttl_minutes,
        from_addr=cfg["from_addr"],
        from_name=cfg["from_name"],
    )

    host = cfg["host"]
    port = int(cfg["port"])
    try:
        ctx = ssl.create_default_context()
        if port == 465:
            cls = smtp_factory or smtplib.SMTP_SSL
            with cls(host, port, timeout=10, context=ctx) as server:
                server.ehlo()
                server.login(cfg["user"], cfg["password"])
                server.send_message(msg)
        else:
            cls = smtp_factory or smtplib.SMTP
            with cls(host, port, timeout=10) as server:
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
                server.login(cfg["user"], cfg["password"])
                server.send_message(msg)
        return True, "Verification email sent via SMTP."
    except smtplib.SMTPAuthenticationError:
        return False, "Gmail SMTP authentication failed. Verify GMAIL_SMTP_USER and your 16-character Gmail App Password."
    except Exception:
        return False, "Unable to deliver verification email right now. Verify SMTP network and credentials."
