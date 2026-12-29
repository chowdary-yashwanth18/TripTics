"""
SMS OTP Delivery Service for TripTics.
Supports live carrier SMS delivery via:
  1) Twilio REST API (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER)
  2) Fast2SMS India API (FAST2SMS_API_KEY)
When no SMS gateway keys are configured in .env/environment, returns an explicit
`demo_preview` status without claiming carrier SMS delivery.
"""

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request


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


def normalize_phone_e164(raw_phone, default_cc="+91"):
    """Normalizes phone numbers to clean E.164 format (e.g. +919876543210)."""
    s = re.sub(r"[\s\-().]", "", str(raw_phone or "").strip())
    if not s:
        return None
    if s.startswith("00"):
        s = "+" + s[2:]
    if s.startswith("+"):
        digits = re.sub(r"\D", "", s[1:])
        if 8 <= len(digits) <= 15:
            return "+" + digits
        return None
    digits = re.sub(r"\D", "", s)
    if len(digits) == 10:
        return f"{default_cc}{digits}"
    if 11 <= len(digits) <= 15:
        return "+" + digits
    return None


def get_sms_gateway_status():
    """Reports which live SMS gateway is configured (if any)."""
    if _read_env_var("TWILIO_ACCOUNT_SID") and _read_env_var("TWILIO_AUTH_TOKEN") and _read_env_var("TWILIO_FROM_NUMBER"):
        return {"configured": True, "provider": "Twilio SMS"}
    if _read_env_var("FAST2SMS_API_KEY"):
        return {"configured": True, "provider": "Fast2SMS"}
    return {"configured": False, "provider": "Local Sandbox Preview"}


def send_sms_otp(phone_e164, otp_code, ttl_minutes=5):
    """
    Dispatches an OTP SMS to `phone_e164`.
    Returns a dict:
      {
        "sent": bool,
        "delivered_via_carrier": bool,
        "provider": str,
        "demo_otp": str | None,
        "message": str,
      }
    """
    msg_body = f"Your TripTics verification code is {otp_code}. Valid for {ttl_minutes} minutes. Do not share this code."

    # 1) Twilio REST API
    tw_sid = _read_env_var("TWILIO_ACCOUNT_SID")
    tw_tok = _read_env_var("TWILIO_AUTH_TOKEN")
    tw_from = _read_env_var("TWILIO_FROM_NUMBER")
    if tw_sid and tw_tok and tw_from:
        try:
            url = f"https://api.twilio.com/2010-04-01/Accounts/{urllib.parse.quote(tw_sid)}/Messages.json"
            payload = urllib.parse.urlencode({
                "To": phone_e164,
                "From": tw_from,
                "Body": msg_body,
            }).encode("utf-8")
            auth_b64 = base64.b64encode(f"{tw_sid}:{tw_tok}".encode("utf-8")).decode("ascii")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Authorization": f"Basic {auth_b64}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                if 200 <= resp.status < 300:
                    return {
                        "sent": True,
                        "delivered_via_carrier": True,
                        "provider": "Twilio SMS",
                        "demo_otp": None,
                        "message": f"OTP sent via SMS to {phone_e164}. Check your mobile Messages.",
                    }
        except Exception as exc:
            return {
                "sent": False,
                "delivered_via_carrier": False,
                "provider": "Twilio SMS",
                "demo_otp": None,
                "message": f"Twilio SMS delivery failed: {exc}",
            }

    # 2) Fast2SMS India API
    f2s_key = _read_env_var("FAST2SMS_API_KEY")
    if f2s_key and phone_e164.startswith("+91") and len(phone_e164) == 13:
        local_10 = phone_e164[3:]
        try:
            req = urllib.request.Request(
                "https://www.fast2sms.com/dev/bulkV2",
                data=json.dumps({
                    "route": "otp",
                    "variables_values": str(otp_code),
                    "numbers": local_10,
                }).encode("utf-8"),
                headers={
                    "authorization": f2s_key,
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if body.get("return"):
                    return {
                        "sent": True,
                        "delivered_via_carrier": True,
                        "provider": "Fast2SMS",
                        "demo_otp": None,
                        "message": f"OTP sent via SMS to {phone_e164}. Check your mobile Messages.",
                    }
        except Exception as exc:
            return {
                "sent": False,
                "delivered_via_carrier": False,
                "provider": "Fast2SMS",
                "demo_otp": None,
                "message": f"Fast2SMS delivery failed: {exc}",
            }

    # 3) No live SMS gateway configured -> honest local preview (never pretend carrier SMS sent)
    return {
        "sent": True,
        "delivered_via_carrier": False,
        "provider": "Local Sandbox Preview",
        "demo_otp": str(otp_code),
        "message": (
            f"SMS gateway credentials (Twilio / Fast2SMS) are not configured in .env yet. "
            f"Use the test verification code below for {phone_e164}."
        ),
    }
