import os
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import app as triptics_app
from utils import auth_store, email_service


class TestAuthAndAdminPortal(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.test_db = os.path.join(self.tmpdir.name, "test_users.sqlite")
        self.orig_db = auth_store.DEFAULT_AUTH_DB_PATH
        auth_store.DEFAULT_AUTH_DB_PATH = self.test_db
        auth_store.init_auth_db(self.test_db)
        triptics_app.app.config["TESTING"] = True
        self.client = triptics_app.app.test_client()

    def tearDown(self):
        auth_store.DEFAULT_AUTH_DB_PATH = self.orig_db
        self.tmpdir.cleanup()

    def test_auth_pages_render_and_unauthenticated_redirects(self):
        for p in ("/login", "/login?tab=admin", "/register", "/forgot-password", "/reset-password"):
            r = self.client.get(p)
            self.assertEqual(r.status_code, 200, f"Failed {p}")

        r_acc = self.client.get("/account", follow_redirects=False)
        self.assertEqual(r_acc.status_code, 302)
        self.assertIn("/login", r_acc.headers.get("Location", ""))

        r_adm = self.client.get("/admin", follow_redirects=False)
        self.assertEqual(r_adm.status_code, 302)
        self.assertIn("tab=admin", r_adm.headers.get("Location", ""))

    def test_register_login_profile_and_password_reset_flow(self):
        # Register new traveler
        r_reg = self.client.post("/register", data={
            "name": "Priya Traveler",
            "email": "priya@triptics.test",
            "home_city": "Visakhapatnam",
            "password": "Password123",
            "confirm_password": "Password123",
        }, follow_redirects=True)
        self.assertEqual(r_reg.status_code, 200)
        self.assertIn("Priya Traveler", r_reg.get_data(as_text=True))

        # Non-admin traveler is blocked with 403 from /admin
        r_forb = self.client.get("/admin")
        self.assertEqual(r_forb.status_code, 403)
        self.assertIn("Admin Clearance Required", r_forb.get_data(as_text=True))

        # Sign out
        r_out = self.client.get("/logout", follow_redirects=True)
        self.assertEqual(r_out.status_code, 200)

        # Traveler cannot sign into Admin portal tab
        r_bad_adm = self.client.post("/login?tab=admin", data={
            "portal_tab": "admin",
            "email": "priya@triptics.test",
            "password": "Password123",
        })
        self.assertEqual(r_bad_adm.status_code, 200)
        self.assertIn("Admin privileges are required", r_bad_adm.get_data(as_text=True))

        # Forgot password -> OTP reset -> Login with new password
        ok, _, info = auth_store.create_password_reset("priya@triptics.test", db_path=self.test_db)
        self.assertTrue(ok)
        self.assertEqual(len(info["otp_code"]), 6)

        r_rst = self.client.post("/reset-password", data={
            "email": "priya@triptics.test",
            "otp_code": info["otp_code"],
            "new_password": "NewStrongPass99",
            "confirm_password": "NewStrongPass99",
        }, follow_redirects=True)
        self.assertEqual(r_rst.status_code, 200)
        self.assertIn("Password updated successfully", r_rst.get_data(as_text=True))

        # Old password rejected, new password succeeds
        ok_old, _, _ = auth_store.authenticate_user("priya@triptics.test", "Password123", db_path=self.test_db)
        self.assertFalse(ok_old)
        r_new_in = self.client.post("/login", data={
            "portal_tab": "login",
            "email": "priya@triptics.test",
            "password": "NewStrongPass99",
        }, follow_redirects=True)
        self.assertEqual(r_new_in.status_code, 200)
        self.assertIn("priya@triptics.test", r_new_in.get_data(as_text=True))

    def test_admin_portal_rbac_and_user_controls(self):
        # Sign in as seeded Admin
        r_adm_in = self.client.post("/login?tab=admin", data={
            "portal_tab": "admin",
            "email": "admin@triptics.ai",
            "password": "Admin@TripTics2026",
        }, follow_redirects=True)
        self.assertEqual(r_adm_in.status_code, 200)
        body = r_adm_in.get_data(as_text=True)
        self.assertIn("Root Command Center", body)
        self.assertIn("explorer@triptics.ai", body)

        # Toggle explorer status (suspend -> blocks login -> reactivate -> allows login)
        explorer = auth_store.get_user_by_email("explorer@triptics.ai", db_path=self.test_db)
        self.assertIsNotNone(explorer)
        r_tog = self.client.post(f"/admin/users/{explorer['id']}/status", follow_redirects=True)
        self.assertEqual(r_tog.status_code, 200)
        ok_susp, msg_susp, _ = auth_store.authenticate_user("explorer@triptics.ai", "Travel@2026", db_path=self.test_db)
        self.assertFalse(ok_susp)
        self.assertIn("suspended", msg_susp.lower())

        self.client.post(f"/admin/users/{explorer['id']}/status", follow_redirects=True)
        ok_act, _, _ = auth_store.authenticate_user("explorer@triptics.ai", "Travel@2026", db_path=self.test_db)
        self.assertTrue(ok_act)

    def test_phone_otp_send_cooldown_attempt_lock_and_verify(self):
        # 1. Send OTP to 10-digit Indian mobile number
        r_send = self.client.post("/api/auth/send-phone-otp", json={
            "phone": "9876543210",
            "country_code": "+91",
            "purpose": "login",
        })
        self.assertEqual(r_send.status_code, 200)
        d_send = r_send.get_json()
        self.assertTrue(d_send["success"])
        self.assertEqual(d_send["phone"], "+919876543210")
        otp = d_send.get("demo_otp")
        self.assertEqual(len(otp), 6)

        # 2. Immediate resend blocked by cooldown
        r_cd = self.client.post("/api/auth/send-phone-otp", json={"phone": "9876543210", "country_code": "+91"})
        self.assertEqual(r_cd.status_code, 400)
        self.assertIn("Wait", r_cd.get_json()["error"])

        # 3. Wrong OTP fails cleanly
        r_bad = self.client.post("/api/auth/verify-phone-otp", json={
            "phone": "9876543210",
            "country_code": "+91",
            "otp_code": "000000" if otp != "000000" else "111111",
        })
        self.assertEqual(r_bad.status_code, 400)
        self.assertIn("attempt", r_bad.get_json()["error"].lower())

        # 4. Valid OTP creates/logs in verified mobile traveler
        r_ok = self.client.post("/api/auth/verify-phone-otp", json={
            "phone": "9876543210",
            "country_code": "+91",
            "otp_code": otp,
            "name": "Kiran Mobile",
            "home_city": "Hyderabad",
        })
        self.assertEqual(r_ok.status_code, 200)
        d_ok = r_ok.get_json()
        self.assertTrue(d_ok["success"])
        self.assertTrue(d_ok["user"]["phone_verified"])
        self.assertEqual(d_ok["user"]["phone"], "+919876543210")
        self.assertEqual(d_ok["user"]["name"], "Kiran Mobile")

        # 5. Subsequent /account access works while authenticated via Phone OTP
        r_acc = self.client.get("/account")
        self.assertEqual(r_acc.status_code, 200)
        self.assertIn("SMS Verified", r_acc.get_data(as_text=True))

    def test_admin_email_otp_full_lifecycle_security_and_smtp(self):
        sent_messages = []

        class _FakeSMTP:
            def __init__(self, host, port, timeout=10, context=None):
                self.host = host
                self.port = port
                self.tls_started = False
                self.logged_in_user = None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def ehlo(self):
                pass

            def starttls(self, context=None):
                self.tls_started = True

            def login(self, user, password):
                self.logged_in_user = user

            def send_message(self, msg):
                sent_messages.append((self.host, self.port, self.tls_started, self.logged_in_user, msg))

        def _extract_otp(msg):
            plain = msg.get_body(preferencelist=("plain",)).get_content()
            m = re.search(r"\b(\d{6})\b", plain)
            self.assertIsNotNone(m)
            return m.group(1)

        # 1. Without Gmail SMTP credentials -> returns 503 and NEVER generates/leaks OTP
        with patch.dict(os.environ, {}, clear=False):
            with patch("utils.email_service._read_env_var", return_value=""):
                r_no_smtp = self.client.post("/api/auth/forgot-password/send-otp", json={"email": "admin@triptics.ai"})
                self.assertEqual(r_no_smtp.status_code, 503)
                body_no_smtp = r_no_smtp.get_json()
                self.assertFalse(body_no_smtp["success"])
                self.assertNotIn("otp_code", body_no_smtp)
                self.assertIsNone(re.search(r"\b\d{6}\b", str(body_no_smtp)))

        # 2. With Gmail SMTP configured -> dispatches branded HTML OTP email without exposing OTP in response/HTML
        smtp_env = {
            "GMAIL_SMTP_USER": "triptics.sender@gmail.com",
            "GMAIL_APP_PASSWORD": "abcd efgh ijkl mnop",
            "GMAIL_FROM_NAME": "TripTics Security",
        }
        with patch("utils.email_service._read_env_var", side_effect=lambda k, d="": smtp_env.get(k, d)):
            with patch("utils.email_service.smtplib.SMTP", _FakeSMTP):
                # Generic response for non-existent email (no email enumeration)
                r_unk = self.client.post("/api/auth/forgot-password/send-otp", json={"email": "nobody@unknown.test"})
                self.assertEqual(r_unk.status_code, 200)
                self.assertEqual(len(sent_messages), 0)

                # Admin requests OTP
                r_adm = self.client.post("/api/auth/forgot-password/send-otp", json={"email": "admin@triptics.ai"})
                self.assertEqual(r_adm.status_code, 200)
                adm_json = r_adm.get_json()
                self.assertTrue(adm_json["success"])
                self.assertEqual(adm_json["expires_seconds"], 300)
                self.assertEqual(len(sent_messages), 1)

                host, port, tls_ok, login_user, email_msg = sent_messages[-1]
                self.assertEqual(host, "smtp.gmail.com")
                self.assertEqual(port, 587)
                self.assertTrue(tls_ok)
                self.assertEqual(login_user, "triptics.sender@gmail.com")

                otp1 = _extract_otp(email_msg)
                html_part = email_msg.get_body(preferencelist=("html",)).get_content()
                self.assertIn("TRIP TICS SECURITY", html_part)
                self.assertIn(otp1, html_part)
                self.assertIn("5 minutes", html_part)
                self.assertIn("Security Warning", html_part)

                # Ensure OTP is NEVER in JSON response or audit logs or /forgot-password HTML
                self.assertNotIn(otp1, str(adm_json))
                logs = auth_store.list_recent_audit_logs(limit=20, db_path=self.test_db)
                self.assertNotIn(otp1, str(logs))
                r_page = self.client.get("/forgot-password")
                page_html = r_page.get_data(as_text=True)
                self.assertNotIn("Simulated Inbox Preview", page_html)
                self.assertNotIn(otp1, page_html)

                # Immediate resend blocked by 60s cooldown
                r_cd = self.client.post("/api/auth/forgot-password/send-otp", json={"email": "admin@triptics.ai"})
                self.assertEqual(r_cd.status_code, 429)

        # 3. Incorrect OTP increments attempts & rejects reset
        wrong_otp = "000000" if otp1 != "000000" else "999999"
        r_wrong = self.client.post("/api/auth/forgot-password/verify-otp", json={
            "email": "admin@triptics.ai",
            "otp_code": wrong_otp,
        })
        self.assertEqual(r_wrong.status_code, 400)
        self.assertIn("remaining", r_wrong.get_json()["error"].lower())

        # 4. Expired OTP (beyond 5 minutes) fails cleanly
        conn = sqlite3.connect(self.test_db)
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat()
        conn.execute("UPDATE password_resets SET expires_at = ?", (past_iso,))
        conn.commit()
        conn.close()

        r_exp = self.client.post("/api/auth/forgot-password/verify-otp", json={
            "email": "admin@triptics.ai",
            "otp_code": otp1,
        })
        self.assertEqual(r_exp.status_code, 400)
        self.assertIn("expired", r_exp.get_json()["error"].lower())

        # 5. Requesting a new OTP invalidates previous OTP & verifies new OTP cleanly
        # Simulate cooldown elapsed by backdating created_at of previous expired row
        conn = sqlite3.connect(self.test_db)
        old_created = (datetime.now(timezone.utc) - timedelta(seconds=70)).isoformat()
        conn.execute("UPDATE password_resets SET created_at = ?", (old_created,))
        conn.commit()
        conn.close()

        with patch("utils.email_service._read_env_var", side_effect=lambda k, d="": smtp_env.get(k, d)):
            with patch("utils.email_service.smtplib.SMTP", _FakeSMTP):
                r_adm2 = self.client.post("/api/auth/forgot-password/send-otp", json={"email": "admin@triptics.ai"})
                self.assertEqual(r_adm2.status_code, 200)
                otp2 = _extract_otp(sent_messages[-1][4])

        # Verify previous otp1 no longer works
        r_old_otp = self.client.post("/api/auth/forgot-password/verify-otp", json={
            "email": "admin@triptics.ai",
            "otp_code": otp1 if otp1 != otp2 else ("111111" if otp2 != "111111" else "222222"),
        })
        self.assertEqual(r_old_otp.status_code, 400)

        # Verify correct otp2
        r_v2 = self.client.post("/api/auth/forgot-password/verify-otp", json={
            "email": "admin@triptics.ai",
            "otp_code": otp2,
        })
        self.assertEqual(r_v2.status_code, 200)
        self.assertTrue(r_v2.get_json()["success"])

        # 6. Weak password rejected
        r_weak = self.client.post("/api/auth/forgot-password/reset", json={
            "new_password": "weak",
            "confirm_password": "weak",
        })
        self.assertEqual(r_weak.status_code, 400)

        # 7. Reset password with strong password -> old password fails -> new password logs in -> OTP invalidated
        r_rst = self.client.post("/api/auth/forgot-password/reset", json={
            "new_password": "NewAdmin@2026Strong",
            "confirm_password": "NewAdmin@2026Strong",
        })
        self.assertEqual(r_rst.status_code, 200)
        self.assertTrue(r_rst.get_json()["success"])

        # Reusing otp2 after reset must fail
        r_reuse = self.client.post("/api/auth/forgot-password/verify-otp", json={
            "email": "admin@triptics.ai",
            "otp_code": otp2,
        })
        self.assertEqual(r_reuse.status_code, 400)

        # Old password rejected, new password succeeds on Admin Terminal Login
        r_old_pw = self.client.post("/login?tab=admin", data={
            "portal_tab": "admin",
            "email": "admin@triptics.ai",
            "password": "Admin@TripTics2026",
        })
        self.assertIn("invalid email or password", r_old_pw.get_data(as_text=True).lower())

        r_new_pw = self.client.post("/login?tab=admin", data={
            "portal_tab": "admin",
            "email": "admin@triptics.ai",
            "password": "NewAdmin@2026Strong",
        }, follow_redirects=True)
        self.assertEqual(r_new_pw.status_code, 200)
        self.assertIn("Root Command Center", r_new_pw.get_data(as_text=True))

        # 8. Attempt lock check after 5 wrong tries
        conn = sqlite3.connect(self.test_db)
        conn.execute("DELETE FROM password_resets")
        conn.execute("DELETE FROM auth_audit_logs")
        conn.commit()
        conn.close()
        ok_req, _, req_info = auth_store.create_password_reset("admin@triptics.ai", db_path=self.test_db)
        self.assertTrue(ok_req)
        bad_code = "123456" if req_info["otp_code"] != "123456" else "654321"
        for i in range(5):
            v_ok, v_msg, _ = auth_store.verify_password_reset_otp("admin@triptics.ai", bad_code, db_path=self.test_db)
            self.assertFalse(v_ok)
        # Even the right OTP is now locked/invalidated after 5 bad attempts
        v_after, _, _ = auth_store.verify_password_reset_otp("admin@triptics.ai", req_info["otp_code"], db_path=self.test_db)
        self.assertFalse(v_after)


if __name__ == "__main__":
    unittest.main()
