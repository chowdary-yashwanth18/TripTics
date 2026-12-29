"""
Regulated Payment Gateway Engine for TripTics:
  1) Razorpay Checkout + HMAC-SHA256 Signature & Webhook Verification (India UPI / PhonePe / GPay / Cards)
  2) Stripe Checkout Session API + Stripe-Signature Webhook Verification (Global Cards & International Currencies)

Zero third-party SDK dependencies (uses Python stdlib urllib, hmac, hashlib, sqlite3).
Strictly refuses to simulate or fake gateway approvals when API keys are unconfigured.
"""

import base64
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import razorpay
except ImportError:
    razorpay = None

from utils.currency import CURRENCY_REGISTRY, convert_currency

DEFAULT_PAYMENT_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "users.sqlite",
)
_PG_LOCK = threading.Lock()
_ZERO_DECIMAL_CURRENCIES = {"JPY", "VND", "KRW"}


def _utc_now():
    return datetime.now(timezone.utc)


def _iso(dt=None):
    return (dt or _utc_now()).isoformat()


def _read_env_var(name, default=""):
    val = os.environ.get(name, "").strip()
    if val:
        return val
    app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parent_root = os.path.dirname(app_root)
    for base in (app_root, parent_root):
        env_path = os.path.join(base, ".env")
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


def _connect(db_path=None):
    path = db_path or DEFAULT_PAYMENT_DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_payment_db(db_path=None):
    """Creates the SQLite payment_orders table used for Razorpay & Stripe idempotency and verification."""
    with _PG_LOCK:
        conn = _connect(db_path)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS payment_orders (
                    order_id TEXT PRIMARY KEY,
                    gateway TEXT NOT NULL,
                    provider_order_id TEXT UNIQUE,
                    payment_id TEXT DEFAULT '',
                    trip_id TEXT NOT NULL,
                    user_id INTEGER,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'misc',
                    currency TEXT NOT NULL DEFAULT 'INR',
                    amount_minor INTEGER NOT NULL,
                    amount_display REAL NOT NULL,
                    amount_inr REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'created',
                    verified_via TEXT DEFAULT '',
                    expense_id TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    verified_at TEXT
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pg_provider_order ON payment_orders(provider_order_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pg_payment_id ON payment_orders(payment_id)")
            conn.commit()
        finally:
            conn.close()


def _to_minor_units(amount_value, currency):
    cur = str(currency or "INR").upper().strip()
    amt = float(amount_value)
    if cur in _ZERO_DECIMAL_CURRENCIES:
        return int(round(amt))
    return int(round(amt * 100.0))


def get_payment_gateway_status():
    """Returns non-secret gateway availability metadata for frontend UI & /api/payments/config."""
    rzp_id = _read_env_var("RAZORPAY_KEY_ID")
    rzp_sec = _read_env_var("RAZORPAY_KEY_SECRET")
    is_rzp_live = rzp_id.startswith("rzp_live_")
    is_rzp_test = rzp_id.startswith("rzp_test_")
    rzp_configured = bool(rzp_id and rzp_sec and not is_rzp_live)

    st_sec = _read_env_var("STRIPE_SECRET_KEY")
    st_pub = _read_env_var("STRIPE_PUBLISHABLE_KEY")
    st_configured = bool(st_sec)

    return {
        "razorpay": {
            "configured": rzp_configured,
            "sdk_installed": razorpay is not None,
            "test_mode_only": True,
            "mode": "live_blocked" if is_rzp_live else ("test" if is_rzp_test and rzp_configured else ("configured" if rzp_configured else "unconfigured")),
            "key_id": rzp_id if rzp_configured else "",
            "webhook_configured": bool(_read_env_var("RAZORPAY_WEBHOOK_SECRET")),
            "supports": ["UPI QR", "PhonePe", "GPay", "Paytm", "Indian Cards", "NetBanking"],
        },
        "stripe": {
            "configured": st_configured,
            "mode": "live" if st_sec.startswith("sk_live_") else ("test" if st_configured else "unconfigured"),
            "publishable_key": st_pub if st_configured else "",
            "webhook_configured": bool(_read_env_var("STRIPE_WEBHOOK_SECRET")),
            "supports": ["International Cards", "Apple Pay", "Google Pay", "Multi-Currency"],
            "currencies": [c for c in CURRENCY_REGISTRY.keys() if c != "INR"] + ["INR"],
        },
    }


def _save_pending_order(order_id, gateway, provider_order_id, trip_id, user_id, title, category, currency, amount_minor, amount_display, amount_inr, db_path=None):
    init_payment_db(db_path)
    with _PG_LOCK:
        conn = _connect(db_path)
        try:
            conn.execute(
                """
                INSERT INTO payment_orders
                    (order_id, gateway, provider_order_id, trip_id, user_id, title, category,
                     currency, amount_minor, amount_display, amount_inr, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'created', ?)
                """,
                (
                    order_id,
                    gateway,
                    provider_order_id,
                    str(trip_id),
                    user_id,
                    title.strip(),
                    category.strip() or "misc",
                    currency.upper().strip(),
                    int(amount_minor),
                    round(float(amount_display), 2),
                    round(float(amount_inr), 2),
                    _iso(),
                ),
            )
            conn.commit()
        finally:
            conn.close()


def _mark_order_verified(order_id, payment_id, verified_via, expense_id="", db_path=None):
    init_payment_db(db_path)
    with _PG_LOCK:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT * FROM payment_orders WHERE order_id = ?", (order_id,)).fetchone()
            if not row:
                return None, False
            if row["status"] == "verified":
                return dict(row), True
            if payment_id:
                dup = conn.execute(
                    "SELECT order_id FROM payment_orders WHERE payment_id = ? AND status = 'verified' AND order_id != ?",
                    (str(payment_id), order_id),
                ).fetchone()
                if dup:
                    return None, True
            now = _iso()
            conn.execute(
                """
                UPDATE payment_orders
                SET status = 'verified', payment_id = ?, verified_via = ?, expense_id = ?, verified_at = ?
                WHERE order_id = ?
                """,
                (str(payment_id or ""), str(verified_via), str(expense_id or ""), now, order_id),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM payment_orders WHERE order_id = ?", (order_id,)).fetchone()
            return dict(updated), False
        finally:
            conn.close()


def attach_expense_to_order(order_id, expense_id, db_path=None):
    init_payment_db(db_path)
    with _PG_LOCK:
        conn = _connect(db_path)
        try:
            conn.execute("UPDATE payment_orders SET expense_id = ? WHERE order_id = ?", (str(expense_id), str(order_id)))
            conn.commit()
        finally:
            conn.close()


def get_order_by_provider_ref(provider_order_id, db_path=None):
    init_payment_db(db_path)
    with _PG_LOCK:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT * FROM payment_orders WHERE provider_order_id = ?", (str(provider_order_id),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def list_trip_gateway_orders(trip_id, limit=15, db_path=None):
    init_payment_db(db_path)
    with _PG_LOCK:
        conn = _connect(db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM payment_orders WHERE trip_id = ? ORDER BY created_at DESC LIMIT ?",
                (str(trip_id), int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ── Razorpay Order, Signature & Webhook Verification ──────────────────────────

def _get_razorpay_client(sdk_client=None):
    """Returns an authenticated Razorpay Python SDK client locked strictly to Test Mode."""
    key_id = _read_env_var("RAZORPAY_KEY_ID")
    key_sec = _read_env_var("RAZORPAY_KEY_SECRET")
    if not key_id or not key_sec:
        return None, None, None, "Razorpay keys (RAZORPAY_KEY_ID & RAZORPAY_KEY_SECRET) are not configured in .env yet."
    if key_id.startswith("rzp_live_") or not key_id.startswith("rzp_test_"):
        return None, None, None, "Test Mode only: RAZORPAY_KEY_ID must be a Test Mode key starting with 'rzp_test_'."
    if sdk_client is not None:
        return sdk_client, key_id, key_sec, ""
    if razorpay is None:
        return None, key_id, key_sec, "Razorpay Python SDK package is not installed."
    return razorpay.Client(auth=(key_id, key_sec)), key_id, key_sec, ""


def create_razorpay_order(trip_id, amount_inr, title, category="misc", user_id=None, db_path=None, api_opener=None, sdk_client=None):
    """Creates a signed server-side Razorpay Test Mode order via the Razorpay Python SDK."""
    client, key_id, key_sec, err = _get_razorpay_client(sdk_client=sdk_client)
    if err and not (api_opener and key_id and key_sec):
        return False, err, None

    try:
        amt = round(float(amount_inr), 2)
    except (ValueError, TypeError):
        return False, "Invalid INR payment amount.", None
    if amt < 1.0:
        return False, "Razorpay payment amount must be at least ₹1.00.", None

    amount_paise = _to_minor_units(amt, "INR")
    local_order_id = f"tt_rzp_{secrets.token_hex(6)}"
    clean_title = (str(title or "TripTics Expense Settlement").strip())[:100]

    order_payload = {
        "amount": amount_paise,
        "currency": "INR",
        "receipt": local_order_id,
        "payment_capture": 1,
        "notes": {
            "trip_id": str(trip_id),
            "title": clean_title,
            "category": str(category or "misc"),
        },
    }

    try:
        if api_opener is not None:
            auth_b64 = base64.b64encode(f"{key_id}:{key_sec}".encode("utf-8")).decode("ascii")
            req = urllib.request.Request(
                "https://api.razorpay.com/v1/orders",
                data=json.dumps(order_payload).encode("utf-8"),
                headers={"Authorization": f"Basic {auth_b64}", "Content-Type": "application/json"},
                method="POST",
            )
            with api_opener(req, timeout=8) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        else:
            body = client.order.create(data=order_payload)

        rzp_order_id = body.get("id")
        if not rzp_order_id:
            return False, "Razorpay order creation returned no order id.", None
    except urllib.error.HTTPError as he:
        err_txt = he.read().decode("utf-8", errors="ignore")[:240]
        return False, f"Razorpay API rejected order ({he.code}): {err_txt}", None
    except Exception as exc:
        msg_exc = str(exc)
        if "authentication failed" in msg_exc.lower():
            return False, "Razorpay Authentication failed: check that RAZORPAY_KEY_ID and the full RAZORPAY_KEY_SECRET in .env match an active Test Mode key pair.", None
        return False, f"Razorpay SDK order creation failed: {msg_exc}", None

    _save_pending_order(
        order_id=local_order_id,
        gateway="razorpay",
        provider_order_id=rzp_order_id,
        trip_id=trip_id,
        user_id=user_id,
        title=clean_title,
        category=category,
        currency="INR",
        amount_minor=amount_paise,
        amount_display=amt,
        amount_inr=amt,
        db_path=db_path,
    )

    return True, "Razorpay Test Mode order created.", {
        "order_id": local_order_id,
        "gateway": "razorpay",
        "key_id": key_id,
        "razorpay_order_id": rzp_order_id,
        "amount_minor": amount_paise,
        "amount_inr": amt,
        "currency": "INR",
        "title": clean_title,
        "mode": "test",
    }


def verify_razorpay_checkout(razorpay_order_id, razorpay_payment_id, razorpay_signature, db_path=None, sdk_client=None, verify_capture=True):
    """
    Verifies Razorpay payment via the Razorpay Python SDK:
      1) Checks server order existence & duplicate payment prevention
      2) Verifies HMAC signature via client.utility.verify_payment_signature(...)
      3) Fetches & captures payment if needed via client.payment.fetch / capture to ensure status == 'captured'
    Returns (ok, message, order_dict, already_verified).
    """
    client, _, key_sec, err = _get_razorpay_client(sdk_client=sdk_client)
    if err:
        return False, err, None, False

    rzp_oid = str(razorpay_order_id or "").strip()
    rzp_pid = str(razorpay_payment_id or "").strip()
    rzp_sig = str(razorpay_signature or "").strip()
    if not rzp_oid or not rzp_pid or not rzp_sig:
        return False, "Missing Razorpay order_id, payment_id, or signature.", None, False

    existing = get_order_by_provider_ref(rzp_oid, db_path=db_path)
    if not existing:
        return False, "Unknown Razorpay order ID (order was not created by TripTics server).", None, False
    if existing["status"] == "verified":
        return True, "Payment already verified earlier.", existing, True

    # Prevent reuse of the same Razorpay payment_id across orders
    init_payment_db(db_path)
    with _PG_LOCK:
        conn = _connect(db_path)
        try:
            dup_pay = conn.execute(
                "SELECT order_id FROM payment_orders WHERE payment_id = ? AND status = 'verified'",
                (rzp_pid,),
            ).fetchone()
            if dup_pay:
                return False, "Duplicate Razorpay payment_id blocked.", None, True
        finally:
            conn.close()

    try:
        client.utility.verify_payment_signature({
            "razorpay_order_id": rzp_oid,
            "razorpay_payment_id": rzp_pid,
            "razorpay_signature": rzp_sig,
        })
    except Exception:
        record_gateway_failure(rzp_oid, reason="signature_mismatch", payment_id=rzp_pid, db_path=db_path)
        return False, "Cryptographic Razorpay signature mismatch — payment NOT credited.", None, False

    via_label = "razorpay_sdk_hmac"
    if verify_capture:
        try:
            pay_obj = client.payment.fetch(rzp_pid)
            p_status = str(pay_obj.get("status") or "").lower()
            p_amt = int(pay_obj.get("amount") or 0)
            p_cur = str(pay_obj.get("currency") or "INR").upper()
            p_oid = str(pay_obj.get("order_id") or rzp_oid)

            if p_oid != rzp_oid or p_amt != int(existing["amount_minor"]) or p_cur != existing["currency"]:
                record_gateway_failure(rzp_oid, reason="amount_or_order_mismatch", payment_id=rzp_pid, db_path=db_path)
                return False, "Razorpay payment amount/order mismatch — payment NOT credited.", None, False

            if p_status == "authorized":
                cap_obj = client.payment.capture(rzp_pid, int(existing["amount_minor"]), {"currency": existing["currency"]})
                p_status = str((cap_obj or {}).get("status") or "").lower()

            if p_status != "captured":
                record_gateway_failure(rzp_oid, reason=f"status_{p_status or 'not_captured'}", payment_id=rzp_pid, db_path=db_path)
                return False, f"Payment is not captured yet (status={p_status or 'unknown'}).", None, False
            via_label = "razorpay_sdk_captured"
        except Exception as exc:
            return False, f"Unable to verify Razorpay payment capture state: {exc}", None, False

    verified_order, was_dup = _mark_order_verified(existing["order_id"], rzp_pid, via_label, db_path=db_path)
    if not verified_order:
        return False, "Duplicate Razorpay payment_id blocked.", None, True
    return True, "Razorpay payment verified & captured.", verified_order, was_dup


def verify_razorpay_webhook(raw_body_bytes, signature_header, db_path=None, sdk_client=None):
    """Verifies signed Razorpay server webhooks via Razorpay SDK / HMAC-SHA256."""
    wh_sec = _read_env_var("RAZORPAY_WEBHOOK_SECRET")
    if not wh_sec:
        return False, "RAZORPAY_WEBHOOK_SECRET is not configured.", None, False

    sig = str(signature_header or "").strip()
    if not sig:
        return False, "Missing X-Razorpay-Signature header.", None, False

    raw_str = raw_body_bytes.decode("utf-8", errors="ignore")
    client = sdk_client
    if client is None and razorpay is not None:
        key_id = _read_env_var("RAZORPAY_KEY_ID")
        key_sec = _read_env_var("RAZORPAY_KEY_SECRET")
        if key_id and key_sec:
            client = razorpay.Client(auth=(key_id, key_sec))

    if client is not None and hasattr(client, "utility"):
        try:
            client.utility.verify_webhook_signature(raw_str, sig, wh_sec)
        except Exception:
            return False, "Invalid Razorpay webhook signature.", None, False
    else:
        expected = hmac.new(wh_sec.encode("utf-8"), raw_body_bytes, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            return False, "Invalid Razorpay webhook signature.", None, False

    try:
        event = json.loads(raw_str)
    except Exception:
        return False, "Malformed Razorpay webhook JSON.", None, False

    ev_type = event.get("event", "")
    if ev_type not in ("payment.captured", "order.paid"):
        return True, f"Ignored event {ev_type}.", None, False

    pay_entity = (((event.get("payload") or {}).get("payment") or {}).get("entity")) or {}
    rzp_oid = pay_entity.get("order_id") or (((event.get("payload") or {}).get("order") or {}).get("entity") or {}).get("id")
    rzp_pid = pay_entity.get("id", "")
    paid_amt = int(pay_entity.get("amount") or 0)
    paid_cur = str(pay_entity.get("currency") or "INR").upper()

    existing = get_order_by_provider_ref(rzp_oid, db_path=db_path) if rzp_oid else None
    if not existing:
        return False, "Webhook order_id not found in TripTics ledger.", None, False
    if paid_amt < int(existing["amount_minor"]) or paid_cur != existing["currency"]:
        return False, "Webhook amount or currency mismatch.", None, False

    verified_order, was_dup = _mark_order_verified(existing["order_id"], rzp_pid, "razorpay_webhook", db_path=db_path)
    if not verified_order:
        return False, "Duplicate webhook payment blocked.", None, True
    return True, "Razorpay webhook verified.", verified_order, was_dup


# ── Stripe Checkout Session & Webhook Verification ────────────────────────────

def create_stripe_checkout_session(
    trip_id,
    amount_value,
    currency="USD",
    title="TripTics Travel Settlement",
    category="misc",
    success_url="http://localhost:5000/trip-diary?stripe_session_id={CHECKOUT_SESSION_ID}",
    cancel_url="http://localhost:5000/trip-diary?stripe_cancelled=1",
    user_id=None,
    db_path=None,
    api_opener=None,
):
    """Creates a live/test Stripe Checkout Session via REST API v1."""
    st_sec = _read_env_var("STRIPE_SECRET_KEY")
    if not st_sec:
        return False, "Stripe API key (STRIPE_SECRET_KEY) is not configured in .env yet.", None

    cur = str(currency or "USD").upper().strip()
    if cur not in CURRENCY_REGISTRY:
        return False, f"Unsupported currency '{cur}'.", None

    try:
        amt = round(float(amount_value), 0 if cur in _ZERO_DECIMAL_CURRENCIES else 2)
    except (ValueError, TypeError):
        return False, "Invalid payment amount.", None
    if amt <= 0:
        return False, "Payment amount must be greater than zero.", None

    amount_minor = _to_minor_units(amt, cur)
    if amount_minor < 50 and cur not in _ZERO_DECIMAL_CURRENCIES:
        return False, f"Minimum Stripe Checkout charge is 0.50 {cur}.", None

    if cur == "INR":
        amt_inr = float(amt)
    else:
        conv = convert_currency(amt, from_currency=cur, to_currency="INR")
        amt_inr = float(conv.get("converted_amount") or 0.0)

    local_order_id = f"tt_stp_{secrets.token_hex(6)}"
    clean_title = (str(title or "TripTics Travel Settlement").strip())[:100]

    form_fields = {
        "mode": "payment",
        "success_url": success_url,
        "cancel_url": cancel_url,
        "client_reference_id": local_order_id,
        "payment_method_types[0]": "card",
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": cur.lower(),
        "line_items[0][price_data][unit_amount]": str(amount_minor),
        "line_items[0][price_data][product_data][name]": clean_title,
        "metadata[trip_id]": str(trip_id),
        "metadata[order_id]": local_order_id,
        "metadata[category]": str(category or "misc"),
    }

    req = urllib.request.Request(
        "https://api.stripe.com/v1/checkout/sessions",
        data=urllib.parse.urlencode(form_fields).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {st_sec}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )

    try:
        opener = api_opener or urllib.request.urlopen
        with opener(req, timeout=8) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        sess_id = body.get("id")
        checkout_url = body.get("url")
        if not sess_id or not checkout_url:
            return False, "Stripe returned an incomplete Checkout session.", None
    except urllib.error.HTTPError as he:
        err_txt = he.read().decode("utf-8", errors="ignore")[:240]
        return False, f"Stripe API rejected Checkout session ({he.code}): {err_txt}", None
    except Exception as exc:
        return False, f"Unable to reach Stripe API: {exc}", None

    _save_pending_order(
        order_id=local_order_id,
        gateway="stripe",
        provider_order_id=sess_id,
        trip_id=trip_id,
        user_id=user_id,
        title=clean_title,
        category=category,
        currency=cur,
        amount_minor=amount_minor,
        amount_display=amt,
        amount_inr=amt_inr,
        db_path=db_path,
    )

    return True, "Stripe Checkout session created.", {
        "order_id": local_order_id,
        "gateway": "stripe",
        "session_id": sess_id,
        "checkout_url": checkout_url,
        "currency": cur,
        "amount_minor": amount_minor,
        "amount_display": amt,
        "amount_inr": amt_inr,
        "mode": "live" if st_sec.startswith("sk_live_") else "test",
    }


def verify_stripe_session(session_id, db_path=None, api_opener=None):
    """Retrieves the Stripe Checkout session directly from Stripe API and confirms payment_status == 'paid'."""
    st_sec = _read_env_var("STRIPE_SECRET_KEY")
    if not st_sec:
        return False, "Stripe secret key is not configured.", None, False

    clean_sid = str(session_id or "").strip()
    if not clean_sid:
        return False, "Missing Stripe session_id.", None, False

    existing = get_order_by_provider_ref(clean_sid, db_path=db_path)
    if not existing:
        return False, "Unknown Stripe session ID (not initiated by TripTics).", None, False
    if existing["status"] == "verified":
        return True, "Stripe payment already verified.", existing, True

    req = urllib.request.Request(
        f"https://api.stripe.com/v1/checkout/sessions/{urllib.parse.quote(clean_sid)}",
        headers={"Authorization": f"Bearer {st_sec}"},
        method="GET",
    )
    try:
        opener = api_opener or urllib.request.urlopen
        with opener(req, timeout=8) as resp:
            sess = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        err_txt = he.read().decode("utf-8", errors="ignore")[:240]
        return False, f"Stripe verification failed ({he.code}): {err_txt}", None, False
    except Exception as exc:
        return False, f"Unable to verify with Stripe API: {exc}", None, False

    if sess.get("payment_status") != "paid":
        return False, f"Stripe session is not paid yet (status={sess.get('payment_status')}).", None, False
    if int(sess.get("amount_total") or 0) < int(existing["amount_minor"]) or str(sess.get("currency") or "").upper() != existing["currency"]:
        return False, "Stripe amount or currency mismatch — payment NOT credited.", None, False

    pay_ref = str(sess.get("payment_intent") or clean_sid)
    verified_order, was_dup = _mark_order_verified(existing["order_id"], pay_ref, "stripe_api", db_path=db_path)
    if not verified_order:
        return False, "Duplicate Stripe payment blocked.", None, True
    return True, "Stripe Checkout payment verified via Stripe API.", verified_order, was_dup


def verify_stripe_webhook(raw_body_bytes, sig_header, db_path=None, tolerance_sec=300):
    """Verifies Stripe-Signature (`t=...,v1=...`) HMAC-SHA256 webhook signature."""
    wh_sec = _read_env_var("STRIPE_WEBHOOK_SECRET")
    if not wh_sec:
        return False, "STRIPE_WEBHOOK_SECRET is not configured.", None, False

    parts = {}
    for item in str(sig_header or "").split(","):
        if "=" in item:
            k, v = item.strip().split("=", 1)
            parts.setdefault(k, []).append(v)

    ts_list = parts.get("t") or []
    v1_list = parts.get("v1") or []
    if not ts_list or not v1_list:
        return False, "Malformed Stripe-Signature header.", None, False

    try:
        ts_int = int(ts_list[0])
    except ValueError:
        return False, "Invalid Stripe-Signature timestamp.", None, False

    if abs(int(time.time()) - ts_int) > tolerance_sec:
        return False, "Expired Stripe webhook timestamp.", None, False

    signed_payload = f"{ts_int}.".encode("utf-8") + raw_body_bytes
    expected_v1 = hmac.new(wh_sec.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected_v1, candidate) for candidate in v1_list):
        return False, "Invalid Stripe webhook signature.", None, False

    try:
        event = json.loads(raw_body_bytes.decode("utf-8"))
    except Exception:
        return False, "Malformed Stripe webhook JSON.", None, False

    ev_type = event.get("type", "")
    if ev_type != "checkout.session.completed":
        return True, f"Ignored event {ev_type}.", None, False

    sess = ((event.get("data") or {}).get("object")) or {}
    sess_id = sess.get("id")
    existing = get_order_by_provider_ref(sess_id, db_path=db_path) if sess_id else None
    if not existing:
        return False, "Stripe webhook session not found.", None, False
    if sess.get("payment_status") != "paid":
        return False, "Stripe webhook session payment_status is not paid.", None, False
    if int(sess.get("amount_total") or 0) < int(existing["amount_minor"]) or str(sess.get("currency") or "").upper() != existing["currency"]:
        return False, "Stripe webhook amount or currency mismatch.", None, False

    pay_ref = str(sess.get("payment_intent") or sess_id)
    verified_order, was_dup = _mark_order_verified(existing["order_id"], pay_ref, "stripe_webhook", db_path=db_path)
    if not verified_order:
        return False, "Duplicate Stripe webhook payment blocked.", None, True
    return True, "Stripe webhook verified.", verified_order, was_dup


def record_gateway_failure(provider_order_id, reason="", payment_id="", db_path=None):
    """Marks an unverified order attempt as failed for audit visibility without crediting any expense."""
    init_payment_db(db_path)
    oid = str(provider_order_id or "").strip()
    if not oid:
        return False
    with _PG_LOCK:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT status FROM payment_orders WHERE provider_order_id = ?", (oid,)).fetchone()
            if not row or row["status"] == "verified":
                return False
            conn.execute(
                "UPDATE payment_orders SET status = 'failed', payment_id = ?, verified_via = ? WHERE provider_order_id = ?",
                (str(payment_id or ""), f"failed:{str(reason or 'declined')[:80]}", oid),
            )
            conn.commit()
            return True
        finally:
            conn.close()
