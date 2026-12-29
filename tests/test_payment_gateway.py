import hashlib
import hmac
import io
import json
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from utils import payment_gateway as pg


class _FakeHttpResp:
    def __init__(self, payload, status=200):
        self._bytes = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self):
        return self._bytes

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeRazorpaySDK:
    def __init__(self, secret="sec_test_abcdef", pay_status="authorized", amount_minor=75000):
        self.secret = secret
        self.pay_status = pay_status
        self.amount_minor = amount_minor
        self.captured_calls = []

        outer = self

        class _OrderApi:
            def create(self, data):
                return {"id": "order_RzpSdk01", "amount": data["amount"], "currency": data["currency"]}

        class _PayApi:
            def fetch(self, pid):
                return {"id": pid, "order_id": "order_RzpSdk01", "amount": outer.amount_minor, "currency": "INR", "status": outer.pay_status}

            def capture(self, pid, amount, payload=None):
                outer.captured_calls.append((pid, amount))
                return {"id": pid, "status": "captured", "amount": amount}

        class _UtilApi:
            def verify_payment_signature(self, params):
                msg = f"{params['razorpay_order_id']}|{params['razorpay_payment_id']}".encode("utf-8")
                exp = hmac.new(outer.secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
                if not hmac.compare_digest(exp, params["razorpay_signature"]):
                    raise ValueError("Razorpay Signature Verification Failed")

            def verify_webhook_signature(self, body_str, sig, wh_secret):
                exp = hmac.new(wh_secret.encode("utf-8"), body_str.encode("utf-8"), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(exp, sig):
                    raise ValueError("Webhook Signature Verification Failed")

        self.order = _OrderApi()
        self.payment = _PayApi()
        self.utility = _UtilApi()


class TestPaymentGatewayAndHonestLedger(unittest.TestCase):
    def test_unconfigured_gateways_never_fake_orders(self):
        with patch.dict(os.environ, {}, clear=False):
            for k in ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "STRIPE_SECRET_KEY"):
                os.environ.pop(k, None)
            with patch("utils.payment_gateway._read_env_var", return_value=""):
                status = pg.get_payment_gateway_status()
                self.assertFalse(status["razorpay"]["configured"])
                self.assertFalse(status["stripe"]["configured"])

                ok_r, msg_r, ord_r = pg.create_razorpay_order("trip-1", 500, "Hotel")
                self.assertFalse(ok_r)
                self.assertIsNone(ord_r)
                self.assertIn("not configured", msg_r.lower())

                ok_s, msg_s, ord_s = pg.create_stripe_checkout_session("trip-1", 25, currency="USD", title="Hotel")
                self.assertFalse(ok_s)
                self.assertIsNone(ord_s)
                self.assertIn("not configured", msg_s.lower())

    def test_razorpay_order_hmac_verification_tamper_and_webhook(self):
        env_vals = {
            "RAZORPAY_KEY_ID": "rzp_test_123456",
            "RAZORPAY_KEY_SECRET": "sec_test_abcdef",
            "RAZORPAY_WEBHOOK_SECRET": "whsec_rzp_999",
        }
        fake_sdk = _FakeRazorpaySDK(secret=env_vals["RAZORPAY_KEY_SECRET"], pay_status="authorized", amount_minor=75000)
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "pg_test.sqlite")
            with patch("utils.payment_gateway._read_env_var", side_effect=lambda k, d="": env_vals.get(k, d)):
                ok, _, ord_info = pg.create_razorpay_order(
                    "trip-goa",
                    750.0,
                    "Goa Cab Settlement",
                    category="transport",
                    db_path=db_path,
                    sdk_client=fake_sdk,
                )
                self.assertTrue(ok)
                self.assertEqual(ord_info["razorpay_order_id"], "order_RzpSdk01")
                self.assertEqual(ord_info["amount_minor"], 75000)
                self.assertEqual(ord_info["mode"], "test")

                # Tampered signature MUST fail
                bad_ok, bad_msg, bad_ord, _ = pg.verify_razorpay_checkout(
                    "order_RzpSdk01",
                    "pay_Rzp01",
                    "0" * 64,
                    db_path=db_path,
                    sdk_client=fake_sdk,
                )
                self.assertFalse(bad_ok)
                self.assertIsNone(bad_ord)
                self.assertIn("mismatch", bad_msg.lower())

                # Valid HMAC signature verifies + captures authorized payment via Razorpay SDK
                good_sig = hmac.new(
                    env_vals["RAZORPAY_KEY_SECRET"].encode("utf-8"),
                    b"order_RzpSdk01|pay_Rzp01",
                    hashlib.sha256,
                ).hexdigest()
                v_ok, _, v_ord, was_dup = pg.verify_razorpay_checkout(
                    "order_RzpSdk01",
                    "pay_Rzp01",
                    good_sig,
                    db_path=db_path,
                    sdk_client=fake_sdk,
                )
                self.assertTrue(v_ok)
                self.assertFalse(was_dup)
                self.assertEqual(v_ord["status"], "verified")
                self.assertEqual(v_ord["payment_id"], "pay_Rzp01")
                self.assertEqual(fake_sdk.captured_calls, [("pay_Rzp01", 75000)])

                # Replay returns already_verified=True (never duplicates)
                rep_ok, _, _, rep_dup = pg.verify_razorpay_checkout(
                    "order_RzpSdk01",
                    "pay_Rzp01",
                    good_sig,
                    db_path=db_path,
                    sdk_client=fake_sdk,
                )
                self.assertTrue(rep_ok)
                self.assertTrue(rep_dup)

                # Live mode keys MUST be blocked (Test Mode only)
                with patch("utils.payment_gateway._read_env_var", side_effect=lambda k, d="": "rzp_live_999" if k == "RAZORPAY_KEY_ID" else env_vals.get(k, d)):
                    live_ok, live_msg, _, = pg.create_razorpay_order("trip-goa", 500.0, "Live Block", db_path=db_path)
                    self.assertFalse(live_ok)
                    self.assertIn("test mode", live_msg.lower())

                # Webhook order creation + signed payment.captured check (including amount mismatch guard)
                ok2, _, _ = pg.create_razorpay_order(
                    "trip-goa",
                    1000.0,
                    "Villa Deposit",
                    db_path=db_path,
                    api_opener=lambda req, timeout=8: _FakeHttpResp({"id": "order_RzpTest02"}),
                )
                self.assertTrue(ok2)
                wh_payload = json.dumps({
                    "event": "payment.captured",
                    "payload": {
                        "payment": {
                            "entity": {
                                "id": "pay_Rzp02",
                                "order_id": "order_RzpTest02",
                                "amount": 50000,  # Short-paid tampering test!
                                "currency": "INR",
                            }
                        }
                    },
                }).encode("utf-8")
                wh_sig = hmac.new(env_vals["RAZORPAY_WEBHOOK_SECRET"].encode("utf-8"), wh_payload, hashlib.sha256).hexdigest()
                short_ok, short_msg, _, _ = pg.verify_razorpay_webhook(wh_payload, wh_sig, db_path=db_path, sdk_client=fake_sdk)
                self.assertFalse(short_ok)
                self.assertIn("mismatch", short_msg.lower())

    def test_automatic_expense_budget_balance_and_transaction_history(self):
        from utils import trip_tracker
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_data = trip_tracker.DATA_FILE
            orig_pg = pg.DEFAULT_PAYMENT_DB_PATH
            try:
                trip_tracker.DATA_FILE = os.path.join(tmpdir, "diary.json")
                pg.DEFAULT_PAYMENT_DB_PATH = os.path.join(tmpdir, "pg.sqlite")
                tid = trip_tracker.create_or_update_trip("Araku", "2026-12-30", "2027-01-01", travelers=2, budget=10000.0)
                det0 = trip_tracker.get_trip_details(tid)
                self.assertEqual(det0["budget"], 10000.0)
                self.assertEqual(det0["remaining_balance"], 10000.0)

                env_vals = {"RAZORPAY_KEY_ID": "rzp_test_999", "RAZORPAY_KEY_SECRET": "sec_test_999"}
                fake_sdk = _FakeRazorpaySDK(secret="sec_test_999", pay_status="captured", amount_minor=250000)
                client = app.test_client()
                with patch("utils.payment_gateway._read_env_var", side_effect=lambda k, d="": env_vals.get(k, d)):
                    with patch("utils.payment_gateway.razorpay.Client", return_value=fake_sdk):
                        r_ord = client.post("/api/payments/create-order", json={"gateway": "razorpay", "trip_id": tid, "amount": 2500, "title": "Araku Resort", "category": "stay_lounge"})
                        self.assertEqual(r_ord.status_code, 200)
                        oid = r_ord.get_json()["razorpay_order_id"]

                        sig = hmac.new(b"sec_test_999", f"{oid}|pay_Araku01".encode(), hashlib.sha256).hexdigest()
                        r_ver = client.post("/api/payments/razorpay/verify", json={"razorpay_order_id": oid, "razorpay_payment_id": "pay_Araku01", "razorpay_signature": sig})
                        self.assertEqual(r_ver.status_code, 200)
                        vd = r_ver.get_json()
                        self.assertEqual(vd["grand_total"], 2500.0)
                        self.assertEqual(vd["budget"], 10000.0)
                        self.assertEqual(vd["remaining_balance"], 7500.0)
                        self.assertEqual(len(vd["transactions"]), 1)
                        self.assertEqual(vd["transactions"][0]["status"], "verified")

                        # Duplicate replay must NOT double charge / double subtract budget!
                        r_dup = client.post("/api/payments/razorpay/verify", json={"razorpay_order_id": oid, "razorpay_payment_id": "pay_Araku01", "razorpay_signature": sig})
                        self.assertEqual(r_dup.status_code, 200)
                        self.assertTrue(r_dup.get_json()["already_verified"])
                        self.assertEqual(trip_tracker.get_trip_details(tid)["remaining_balance"], 7500.0)
            finally:
                trip_tracker.DATA_FILE = orig_data
                pg.DEFAULT_PAYMENT_DB_PATH = orig_pg

    def test_stripe_session_verification_and_webhook_signature(self):
        env_vals = {
            "STRIPE_SECRET_KEY": "sk_test_triptics_123",
            "STRIPE_WEBHOOK_SECRET": "whsec_stripe_456",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "st_test.sqlite")
            with patch("utils.payment_gateway._read_env_var", side_effect=lambda k, d="": env_vals.get(k, d)):
                ok, _, sess = pg.create_stripe_checkout_session(
                    "trip-paris",
                    20.0,
                    currency="USD",
                    title="Paris Louvre Tickets",
                    db_path=db_path,
                    api_opener=lambda req, timeout=8: _FakeHttpResp({
                        "id": "cs_test_001",
                        "url": "https://checkout.stripe.com/pay/cs_test_001",
                    }),
                )
                self.assertTrue(ok)
                self.assertEqual(sess["amount_minor"], 2000)

                # Unpaid session rejected
                u_ok, u_msg, _, _ = pg.verify_stripe_session(
                    "cs_test_001",
                    db_path=db_path,
                    api_opener=lambda req, timeout=8: _FakeHttpResp({
                        "id": "cs_test_001",
                        "payment_status": "unpaid",
                        "amount_total": 2000,
                        "currency": "usd",
                    }),
                )
                self.assertFalse(u_ok)
                self.assertIn("not paid", u_msg.lower())

                # Signed Stripe webhook verifies paid checkout.session.completed
                ts = int(time.time())
                ev_bytes = json.dumps({
                    "type": "checkout.session.completed",
                    "data": {
                        "object": {
                            "id": "cs_test_001",
                            "payment_intent": "pi_test_001",
                            "payment_status": "paid",
                            "amount_total": 2000,
                            "currency": "usd",
                        }
                    },
                }).encode("utf-8")
                v1 = hmac.new(
                    env_vals["STRIPE_WEBHOOK_SECRET"].encode("utf-8"),
                    f"{ts}.".encode("utf-8") + ev_bytes,
                    hashlib.sha256,
                ).hexdigest()
                wh_ok, _, wh_ord, _ = pg.verify_stripe_webhook(ev_bytes, f"t={ts},v1={v1}", db_path=db_path)
                self.assertTrue(wh_ok)
                self.assertEqual(wh_ord["status"], "verified")
                self.assertEqual(wh_ord["payment_id"], "pi_test_001")

    def test_trip_diary_template_no_hardcoded_vpa_and_honest_routes(self):
        tpl_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "templates",
            "trip_diary.html",
        )
        with open(tpl_path, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertNotIn("yashwanth@ybl", html)
        self.assertNotIn("upi.fake", html)
        self.assertNotIn("Verified & Settled", html)
        self.assertIn("Verified Gateway", html)
        self.assertIn("tab-gateway-checkout", html)
        self.assertIn("Payment Gateway Transaction History", html)
        self.assertIn("Remaining Balance", html)
        self.assertIn("payment.failed", html)
        self.assertIn("prefillObj", html)
        self.assertIn("ondismiss", html)

        client = app.test_client()
        cfg = client.get("/api/payments/config")
        self.assertEqual(cfg.status_code, 200)
        cfg_data = cfg.get_json()
        self.assertTrue(cfg_data["success"])
        self.assertIn("razorpay", cfg_data)
        self.assertIn("stripe", cfg_data)

        # Creating order without .env keys returns honest 503 instead of fake success
        with patch("utils.payment_gateway._read_env_var", return_value=""):
            res = client.post("/api/payments/create-order", json={"gateway": "razorpay", "amount": 500, "title": "Test"})
            self.assertEqual(res.status_code, 503)
            self.assertFalse(res.get_json()["success"])

        fail_res = client.post("/api/payments/razorpay/failed", json={"order_id": "order_missing", "reason": "declined"})
        self.assertEqual(fail_res.status_code, 200)
        self.assertTrue(fail_res.get_json()["success"])


if __name__ == "__main__":
    unittest.main()
