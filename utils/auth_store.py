"""
SQLite-backed Authentication, Role-Based Access Control (Traveler / Admin),
Password Reset (OTP + Token), and Security Audit Logging for TripTics.
Zero external packages required (uses stdlib sqlite3 + werkzeug.security).
"""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
from werkzeug.security import check_password_hash, generate_password_hash
from utils.sms_service import normalize_phone_e164, send_sms_otp


DEFAULT_AUTH_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "users.sqlite",
)
_DB_LOCK = threading.Lock()


def _utc_now():
    return datetime.now(timezone.utc)


def _iso(dt=None):
    return (dt or _utc_now()).isoformat()


def _sha256(value):
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def _connect(db_path=None):
    path = db_path or DEFAULT_AUTH_DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_auth_db(db_path=None):
    """Creates auth tables if missing and seeds default demo/admin accounts safely."""
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'traveler',
                    home_city TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    phone_verified INTEGER NOT NULL DEFAULT 0,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS phone_otps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone TEXT NOT NULL,
                    purpose TEXT NOT NULL DEFAULT 'login',
                    otp_hash TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    expires_at TEXT NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS password_resets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    token_hash TEXT NOT NULL,
                    otp_hash TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id)
                );

                CREATE TABLE IF NOT EXISTS auth_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL,
                    event TEXT NOT NULL,
                    detail TEXT DEFAULT '',
                    ip_address TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

            # Safe schema migration for existing users.sqlite databases
            existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "phone" not in existing_cols:
                conn.execute("ALTER TABLE users ADD COLUMN phone TEXT DEFAULT ''")
            if "phone_verified" not in existing_cols:
                conn.execute("ALTER TABLE users ADD COLUMN phone_verified INTEGER NOT NULL DEFAULT 0")

            pr_cols = {r[1] for r in conn.execute("PRAGMA table_info(password_resets)").fetchall()}
            if "attempts" not in pr_cols:
                conn.execute("ALTER TABLE password_resets ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
            if "verified_at" not in pr_cols:
                conn.execute("ALTER TABLE password_resets ADD COLUMN verified_at TEXT DEFAULT ''")
            if "reset_grant_hash" not in pr_cols:
                conn.execute("ALTER TABLE password_resets ADD COLUMN reset_grant_hash TEXT DEFAULT ''")

            admin_email = os.environ.get("TRIPTICS_ADMIN_EMAIL", "admin@triptics.ai").strip().lower()
            admin_pass = os.environ.get("TRIPTICS_ADMIN_PASSWORD", "Admin@TripTics2026")
            demo_email = os.environ.get("TRIPTICS_DEMO_EMAIL", "explorer@triptics.ai").strip().lower()
            demo_pass = os.environ.get("TRIPTICS_DEMO_PASSWORD", "Travel@2026")

            now = _iso()
            for name, email, raw_pw, role, city in (
                ("TripTics Root Admin", admin_email, admin_pass, "admin", "Hyderabad"),
                ("Aarav Explorer", demo_email, demo_pass, "traveler", "Bengaluru"),
            ):
                existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                if not existing:
                    conn.execute(
                        """
                        INSERT INTO users (name, email, password_hash, role, home_city, is_active, created_at)
                        VALUES (?, ?, ?, ?, ?, 1, ?)
                        """,
                        (name, email, generate_password_hash(raw_pw), role, city, now),
                    )
            conn.commit()
        finally:
            conn.close()


def log_auth_event(email, event, detail="", ip_address="", db_path=None):
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            conn.execute(
                "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                (str(email or "anonymous").strip().lower(), str(event), str(detail or ""), str(ip_address or ""), _iso()),
            )
            conn.commit()
        finally:
            conn.close()


def get_user_by_id(user_id, db_path=None):
    if not user_id:
        return None
    init_auth_db(db_path)
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT id, name, email, role, home_city, phone, phone_verified, is_active, created_at, last_login_at FROM users WHERE id = ?",
            (int(user_id),),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_user_by_email(email, db_path=None):
    clean = str(email or "").strip().lower()
    if not clean:
        return None
    init_auth_db(db_path)
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT id, name, email, role, home_city, phone, phone_verified, is_active, created_at, last_login_at FROM users WHERE email = ?",
            (clean,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def register_user(name, email, password, home_city="", role="traveler", ip_address="", db_path=None):
    init_auth_db(db_path)
    clean_name = " ".join(str(name or "").split()).strip()
    clean_email = str(email or "").strip().lower()
    clean_city = " ".join(str(home_city or "").split()).strip()

    if len(clean_name) < 2:
        return False, "Please enter your full name (at least 2 characters).", None
    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        return False, "Please enter a valid email address.", None
    if not password or len(password) < 6:
        return False, "Password must be at least 6 characters long.", None

    safe_role = "admin" if role == "admin" else "traveler"
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            existing = conn.execute("SELECT id FROM users WHERE email = ?", (clean_email,)).fetchone()
            if existing:
                return False, "An account with this email already exists. Please sign in.", None
            now = _iso()
            cur = conn.execute(
                """
                INSERT INTO users (name, email, password_hash, role, home_city, is_active, created_at, last_login_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (clean_name, clean_email, generate_password_hash(password), safe_role, clean_city, now, now),
            )
            uid = cur.lastrowid
            conn.execute(
                "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                (clean_email, "register", f"role={safe_role}", str(ip_address or ""), now),
            )
            conn.commit()
        finally:
            conn.close()
    return True, "Account created successfully.", get_user_by_id(uid, db_path=db_path)


def authenticate_user(email, password, required_role=None, ip_address="", db_path=None):
    init_auth_db(db_path)
    clean_email = str(email or "").strip().lower()
    if not clean_email or not password:
        return False, "Please enter both email and password.", None

    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
            if not row or not check_password_hash(row["password_hash"], password):
                conn.execute(
                    "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                    (clean_email, "login_failed", "Invalid credentials", str(ip_address or ""), _iso()),
                )
                conn.commit()
                return False, "Invalid email or password.", None
            if not int(row["is_active"]):
                conn.execute(
                    "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                    (clean_email, "login_blocked", "Suspended account", str(ip_address or ""), _iso()),
                )
                conn.commit()
                return False, "This account has been suspended by an administrator.", None
            if required_role and row["role"] != required_role:
                conn.execute(
                    "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                    (clean_email, "admin_denied", f"Attempted {required_role} portal with role={row['role']}", str(ip_address or ""), _iso()),
                )
                conn.commit()
                return False, "Admin privileges are required to access the Admin Console.", None

            now = _iso()
            conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["id"]))
            conn.execute(
                "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                (clean_email, "login_success", f"role={row['role']}", str(ip_address or ""), now),
            )
            conn.commit()
            user = {
                "id": row["id"],
                "name": row["name"],
                "email": row["email"],
                "role": row["role"],
                "home_city": row["home_city"],
                "is_active": row["is_active"],
                "created_at": row["created_at"],
                "last_login_at": now,
            }
            return True, "Signed in successfully.", user
        finally:
            conn.close()


def validate_password_strength(password):
    """Validates strong password policy (>= 8 chars, upper, lower, and digit)."""
    pw = str(password or "")
    if len(pw) < 8:
        return False, "New password must be at least 8 characters long."
    if not re.search(r"[A-Z]", pw) or not re.search(r"[a-z]", pw) or not re.search(r"\d", pw):
        return False, "Password must include at least one uppercase letter, one lowercase letter, and one number."
    return True, ""


def create_password_reset(email, ip_address="", ttl_minutes=5, cooldown_seconds=60, hourly_limit=8, db_path=None):
    """
    Generates a cryptographically random 5-minute 6-digit OTP for a registered account.
    Applies per-email cooldown & hourly rate-limiting, invalidates prior unused OTPs,
    and returns generic messaging (reset_info=None) when email is unknown to prevent enumeration.
    """
    init_auth_db(db_path)
    clean_email = str(email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        return False, "Please enter a valid email address.", None

    now_dt = _utc_now()
    hour_ago = _iso(now_dt - timedelta(hours=1))
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            # Hourly abuse limit across audit logs (email + IP)
            recent_count_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM auth_audit_logs
                WHERE (email = ? OR (? != '' AND ip_address = ?))
                  AND event IN ('password_reset_requested', 'reset_unknown_email')
                  AND created_at >= ?
                """,
                (clean_email, str(ip_address or ""), str(ip_address or ""), hour_ago),
            ).fetchone()
            if recent_count_row and int(recent_count_row["cnt"]) >= int(hourly_limit):
                return False, "Too many reset requests from this account or network. Please try again later.", None

            user = conn.execute("SELECT id, email, name, role, is_active FROM users WHERE email = ?", (clean_email,)).fetchone()
            if not user or not int(user["is_active"]):
                conn.execute(
                    "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                    (clean_email, "reset_unknown_email", "Reset requested for unknown/inactive email", str(ip_address or ""), _iso(now_dt)),
                )
                conn.commit()
                # Return ok=True with reset_info=None so callers send a generic response (no email enumeration)
                return True, "If that email is registered, a verification code has been sent.", None

            # Per-account cooldown between consecutive OTP dispatches
            last_row = conn.execute(
                "SELECT created_at FROM password_resets WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                (user["id"],),
            ).fetchone()
            if last_row:
                elapsed = (now_dt - datetime.fromisoformat(last_row["created_at"])).total_seconds()
                if elapsed < cooldown_seconds:
                    wait_s = max(1, int(cooldown_seconds - elapsed))
                    return False, f"Please wait {wait_s} seconds before requesting another OTP.", {"cooldown_seconds": wait_s}

            raw_token = secrets.token_urlsafe(32)
            otp_code = f"{secrets.randbelow(900000) + 100000:06d}"
            exp_dt = now_dt + timedelta(minutes=int(ttl_minutes))

            # Invalidate every previous unused OTP for this user before issuing the new one
            conn.execute("UPDATE password_resets SET used = 1 WHERE user_id = ? AND used = 0", (user["id"],))
            cur = conn.execute(
                """
                INSERT INTO password_resets (user_id, token_hash, otp_hash, attempts, expires_at, used, created_at)
                VALUES (?, ?, ?, 0, ?, 0, ?)
                """,
                (user["id"], _sha256(raw_token), _sha256(otp_code), _iso(exp_dt), _iso(now_dt)),
            )
            reset_id = cur.lastrowid
            conn.execute(
                "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                (clean_email, "password_reset_requested", f"Issued {ttl_minutes}m OTP (never logged)", str(ip_address or ""), _iso(now_dt)),
            )
            conn.commit()
            return True, "Verification code generated for email dispatch.", {
                "reset_id": reset_id,
                "email": user["email"],
                "name": user["name"],
                "role": user["role"],
                "token": raw_token,
                "otp_code": otp_code,
                "expires_minutes": int(ttl_minutes),
                "cooldown_seconds": int(cooldown_seconds),
            }
        finally:
            conn.close()


def revoke_password_reset(reset_id, db_path=None):
    """Marks a specific reset record unused=1 (e.g. if SMTP dispatch fails before reaching user)."""
    if not reset_id:
        return
    init_auth_db(db_path)
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            conn.execute("UPDATE password_resets SET used = 1 WHERE id = ?", (int(reset_id),))
            conn.commit()
        finally:
            conn.close()


def verify_password_reset_otp(email, otp_code, ip_address="", max_attempts=5, db_path=None):
    """
    Verifies a 6-digit email OTP on the backend (5-minute TTL, max 5 failed attempts).
    Issues a single-use server `reset_grant` token upon verification without revealing OTP details.
    """
    init_auth_db(db_path)
    clean_email = str(email or "").strip().lower()
    clean_otp = re.sub(r"\D", "", str(otp_code or "").strip())
    if not clean_email or "@" not in clean_email:
        return False, "Please enter a valid email address.", None
    if len(clean_otp) != 6:
        return False, "Please enter the full 6-digit verification code.", None

    now_dt = _utc_now()
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            row = conn.execute(
                """
                SELECT pr.*, u.email FROM password_resets pr
                JOIN users u ON u.id = pr.user_id
                WHERE u.email = ? AND pr.used = 0
                ORDER BY pr.id DESC LIMIT 1
                """,
                (clean_email,),
            ).fetchone()
            if not row:
                return False, "Invalid or expired verification code. Please request a new OTP.", None

            exp_dt = datetime.fromisoformat(row["expires_at"])
            if exp_dt < now_dt:
                conn.execute("UPDATE password_resets SET used = 1 WHERE id = ?", (row["id"],))
                conn.commit()
                return False, "This verification code has expired. Please request a new OTP.", None

            attempts = int(row["attempts"] or 0)
            if attempts >= max_attempts:
                conn.execute("UPDATE password_resets SET used = 1 WHERE id = ?", (row["id"],))
                conn.commit()
                return False, "Maximum OTP attempts exceeded. Please request a new OTP.", None

            if not hmac.compare_digest(row["otp_hash"], _sha256(clean_otp)):
                new_att = attempts + 1
                lock_now = 1 if new_att >= max_attempts else 0
                conn.execute(
                    "UPDATE password_resets SET attempts = ?, used = CASE WHEN ? = 1 THEN 1 ELSE used END WHERE id = ?",
                    (new_att, lock_now, row["id"]),
                )
                conn.execute(
                    "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                    (clean_email, "password_reset_otp_failed", f"Attempt {new_att}/{max_attempts}", str(ip_address or ""), _iso(now_dt)),
                )
                conn.commit()
                rem = max(0, max_attempts - new_att)
                if rem == 0:
                    return False, "Too many incorrect OTP attempts. This code has been invalidated; please request a new OTP.", None
                return False, f"Invalid OTP code. {rem} attempt(s) remaining.", None

            grant_token = secrets.token_urlsafe(32)
            conn.execute(
                "UPDATE password_resets SET verified_at = ?, reset_grant_hash = ? WHERE id = ?",
                (_iso(now_dt), _sha256(grant_token), row["id"]),
            )
            conn.execute(
                "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                (clean_email, "password_reset_otp_verified", "Email OTP verified", str(ip_address or ""), _iso(now_dt)),
            )
            conn.commit()
            return True, "Verification code confirmed. Enter your new password below.", {
                "email": clean_email,
                "reset_grant": grant_token,
                "expires_at": row["expires_at"],
            }
        finally:
            conn.close()


def complete_password_reset(new_password, token="", email="", otp_code="", reset_grant="", ip_address="", max_attempts=5, db_path=None):
    """Validates a verified reset grant, URL token, or (email + 6-digit OTP), checks password strength, updates hash & invalidates OTP."""
    init_auth_db(db_path)
    pw_ok, pw_msg = validate_password_strength(new_password)
    if not pw_ok:
        return False, pw_msg

    now_dt = _utc_now()
    clean_email = str(email or "").strip().lower()
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            reset_row = None
            if reset_grant and clean_email:
                reset_row = conn.execute(
                    """
                    SELECT pr.*, u.email FROM password_resets pr
                    JOIN users u ON u.id = pr.user_id
                    WHERE u.email = ? AND pr.reset_grant_hash = ? AND pr.used = 0
                    ORDER BY pr.id DESC LIMIT 1
                    """,
                    (clean_email, _sha256(reset_grant.strip())),
                ).fetchone()
            elif token:
                reset_row = conn.execute(
                    """
                    SELECT pr.*, u.email FROM password_resets pr
                    JOIN users u ON u.id = pr.user_id
                    WHERE pr.token_hash = ? AND pr.used = 0
                    ORDER BY pr.id DESC LIMIT 1
                    """,
                    (_sha256(token.strip()),),
                ).fetchone()
            elif clean_email and otp_code:
                clean_otp = re.sub(r"\D", "", str(otp_code or "").strip())
                latest_row = conn.execute(
                    """
                    SELECT pr.*, u.email FROM password_resets pr
                    JOIN users u ON u.id = pr.user_id
                    WHERE u.email = ? AND pr.used = 0
                    ORDER BY pr.id DESC LIMIT 1
                    """,
                    (clean_email,),
                ).fetchone()
                if latest_row:
                    if datetime.fromisoformat(latest_row["expires_at"]) < now_dt:
                        conn.execute("UPDATE password_resets SET used = 1 WHERE id = ?", (latest_row["id"],))
                        conn.commit()
                        return False, "This verification code has expired. Please request a new one."
                    att = int(latest_row["attempts"] or 0)
                    if att >= max_attempts:
                        conn.execute("UPDATE password_resets SET used = 1 WHERE id = ?", (latest_row["id"],))
                        conn.commit()
                        return False, "Too many incorrect OTP attempts. Please request a new one."
                    if not hmac.compare_digest(latest_row["otp_hash"], _sha256(clean_otp)):
                        new_att = att + 1
                        lock_now = 1 if new_att >= max_attempts else 0
                        conn.execute(
                            "UPDATE password_resets SET attempts = ?, used = CASE WHEN ? = 1 THEN 1 ELSE used END WHERE id = ?",
                            (new_att, lock_now, latest_row["id"]),
                        )
                        conn.commit()
                        return False, "Invalid or already used verification token/code."
                    reset_row = latest_row
            else:
                return False, "Provide a valid verified reset grant or 6-digit verification code."

            if not reset_row:
                return False, "Invalid, expired, or already used verification code."

            exp_dt = datetime.fromisoformat(reset_row["expires_at"])
            if exp_dt < now_dt:
                conn.execute("UPDATE password_resets SET used = 1 WHERE id = ?", (reset_row["id"],))
                conn.commit()
                return False, "This verification code has expired. Please request a new one."

            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (generate_password_hash(new_password), reset_row["user_id"]),
            )
            conn.execute("UPDATE password_resets SET used = 1 WHERE user_id = ?", (reset_row["user_id"],))
            conn.execute(
                "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                (reset_row["email"], "password_reset_completed", "Password updated via verified email OTP reset", str(ip_address or ""), _iso(now_dt)),
            )
            conn.commit()
            return True, "Password updated successfully! You can now sign in with your new credentials."
        finally:
            conn.close()


def update_user_profile_or_password(user_id, name=None, home_city=None, current_password="", new_password="", db_path=None):
    init_auth_db(db_path)
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
            if not row:
                return False, "User account not found."
            next_name = " ".join(str(name if name is not None else row["name"]).split()).strip()
            next_city = " ".join(str(home_city if home_city is not None else row["home_city"]).split()).strip()
            if len(next_name) < 2:
                return False, "Name must be at least 2 characters."

            if new_password:
                if not current_password or not check_password_hash(row["password_hash"], current_password):
                    return False, "Current password is incorrect."
                if len(new_password) < 6:
                    return False, "New password must be at least 6 characters."
                conn.execute(
                    "UPDATE users SET name = ?, home_city = ?, password_hash = ? WHERE id = ?",
                    (next_name, next_city, generate_password_hash(new_password), row["id"]),
                )
                conn.execute(
                    "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                    (row["email"], "password_changed", "Updated from Account Portal", "", _iso()),
                )
            else:
                conn.execute(
                    "UPDATE users SET name = ?, home_city = ? WHERE id = ?",
                    (next_name, next_city, row["id"]),
                )
            conn.commit()
            return True, "Profile & security settings updated."
        finally:
            conn.close()


def list_all_users(db_path=None):
    init_auth_db(db_path)
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT id, name, email, role, home_city, phone, phone_verified, is_active, created_at, last_login_at FROM users ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_recent_audit_logs(limit=25, db_path=None):
    init_auth_db(db_path)
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT id, email, event, detail, ip_address, created_at FROM auth_audit_logs ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def admin_set_user_role(target_user_id, new_role, actor_user_id, db_path=None):
    if new_role not in ("traveler", "admin"):
        return False, "Invalid role."
    if int(target_user_id) == int(actor_user_id) and new_role != "admin":
        return False, "You cannot remove your own admin privileges while logged in."
    init_auth_db(db_path)
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT email FROM users WHERE id = ?", (int(target_user_id),)).fetchone()
            if not row:
                return False, "User not found."
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, int(target_user_id)))
            conn.execute(
                "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                (row["email"], "role_updated", f"new_role={new_role}", "", _iso()),
            )
            conn.commit()
            return True, f"Updated role for {row['email']} to {new_role}."
        finally:
            conn.close()


def admin_toggle_user_status(target_user_id, actor_user_id, db_path=None):
    if int(target_user_id) == int(actor_user_id):
        return False, "You cannot suspend your own active admin session."
    init_auth_db(db_path)
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT email, is_active FROM users WHERE id = ?", (int(target_user_id),)).fetchone()
            if not row:
                return False, "User not found."
            next_state = 0 if int(row["is_active"]) == 1 else 1
            conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (next_state, int(target_user_id)))
            conn.execute(
                "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                (row["email"], "status_toggled", f"is_active={next_state}", "", _iso()),
            )
            conn.commit()
            return True, f"{'Activated' if next_state else 'Suspended'} {row['email']}."
        finally:
            conn.close()


def create_phone_otp(raw_phone, purpose="login", default_cc="+91", ip_address="", ttl_minutes=5, cooldown_seconds=20, db_path=None):
    """Generates a 6-digit phone OTP, enforces short resend cooldown, and dispatches SMS."""
    init_auth_db(db_path)
    phone_e164 = normalize_phone_e164(raw_phone, default_cc=default_cc)
    if not phone_e164:
        return False, "Please enter a valid 10-digit mobile number (or full +country code).", None

    now_dt = _utc_now()
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            recent = conn.execute(
                "SELECT created_at FROM phone_otps WHERE phone = ? ORDER BY id DESC LIMIT 1",
                (phone_e164,),
            ).fetchone()
            if recent:
                last_dt = datetime.fromisoformat(recent["created_at"])
                elapsed = (now_dt - last_dt).total_seconds()
                if elapsed < cooldown_seconds:
                    wait_s = max(1, int(cooldown_seconds - elapsed))
                    return False, f"OTP already dispatched. Wait {wait_s}s before resending.", None

            otp_code = f"{secrets.randbelow(900000) + 100000}"
            exp_dt = now_dt + timedelta(minutes=ttl_minutes)
            conn.execute("UPDATE phone_otps SET used = 1 WHERE phone = ? AND used = 0", (phone_e164,))
            conn.execute(
                """
                INSERT INTO phone_otps (phone, purpose, otp_hash, attempts, expires_at, used, created_at)
                VALUES (?, ?, ?, 0, ?, 0, ?)
                """,
                (phone_e164, str(purpose or "login"), _sha256(otp_code), _iso(exp_dt), _iso(now_dt)),
            )
            conn.commit()
        finally:
            conn.close()

    sms_res = send_sms_otp(phone_e164, otp_code, ttl_minutes=ttl_minutes)
    log_auth_event(
        phone_e164,
        "phone_otp_sent" if sms_res.get("sent") else "phone_otp_failed",
        f"provider={sms_res.get('provider')}; carrier={sms_res.get('delivered_via_carrier')}",
        ip_address=ip_address,
        db_path=db_path,
    )
    if not sms_res.get("sent"):
        return False, sms_res.get("message", "Could not dispatch SMS OTP."), None

    return True, sms_res["message"], {
        "phone": phone_e164,
        "provider": sms_res["provider"],
        "delivered_via_carrier": bool(sms_res["delivered_via_carrier"]),
        "demo_otp": sms_res.get("demo_otp"),
        "expires_minutes": ttl_minutes,
        "cooldown_seconds": cooldown_seconds,
    }


def verify_phone_otp(raw_phone, otp_code, default_cc="+91", name="", home_city="", attach_user_id=None, ip_address="", db_path=None):
    """
    Verifies a 6-digit phone OTP (max 5 attempts, 5m expiry).
    - If `attach_user_id` is set: links & verifies the phone number on that account.
    - Otherwise: logs into the existing phone-linked account or creates a new verified Traveler account.
    """
    init_auth_db(db_path)
    phone_e164 = normalize_phone_e164(raw_phone, default_cc=default_cc)
    clean_otp = re.sub(r"\D", "", str(otp_code or "").strip())
    if not phone_e164:
        return False, "Invalid phone number.", None
    if len(clean_otp) != 6:
        return False, "Please enter the full 6-digit OTP code.", None

    now_dt = _utc_now()
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            otp_row = conn.execute(
                "SELECT * FROM phone_otps WHERE phone = ? AND used = 0 ORDER BY id DESC LIMIT 1",
                (phone_e164,),
            ).fetchone()
            if not otp_row:
                return False, "No active OTP found for this phone number. Please request a new code.", None

            exp_dt = datetime.fromisoformat(otp_row["expires_at"])
            if exp_dt < now_dt:
                conn.execute("UPDATE phone_otps SET used = 1 WHERE id = ?", (otp_row["id"],))
                conn.commit()
                return False, "This OTP has expired. Please tap Resend OTP.", None

            if int(otp_row["attempts"]) >= 5:
                conn.execute("UPDATE phone_otps SET used = 1 WHERE id = ?", (otp_row["id"],))
                conn.commit()
                return False, "Too many incorrect OTP attempts. Please request a new code.", None

            if otp_row["otp_hash"] != _sha256(clean_otp):
                new_att = int(otp_row["attempts"]) + 1
                conn.execute("UPDATE phone_otps SET attempts = ? WHERE id = ?", (new_att, otp_row["id"]))
                conn.execute(
                    "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                    (phone_e164, "phone_otp_wrong", f"attempt={new_att}/5", str(ip_address or ""), _iso(now_dt)),
                )
                conn.commit()
                rem = max(0, 5 - new_att)
                return False, f"Incorrect verification code. {rem} attempt(s) left.", None

            # OTP matched! Consume it immediately
            conn.execute("UPDATE phone_otps SET used = 1 WHERE phone = ? AND used = 0", (phone_e164,))

            if attach_user_id:
                other = conn.execute(
                    "SELECT id FROM users WHERE phone = ? AND id != ?",
                    (phone_e164, int(attach_user_id)),
                ).fetchone()
                if other:
                    conn.commit()
                    return False, "This mobile number is already verified on another account.", None
                conn.execute(
                    "UPDATE users SET phone = ?, phone_verified = 1 WHERE id = ?",
                    (phone_e164, int(attach_user_id)),
                )
                conn.execute(
                    "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                    (phone_e164, "phone_verified_profile", f"user_id={attach_user_id}", str(ip_address or ""), _iso(now_dt)),
                )
                conn.commit()
                uid = int(attach_user_id)
            else:
                existing = conn.execute("SELECT * FROM users WHERE phone = ?", (phone_e164,)).fetchone()
                now_iso = _iso(now_dt)
                if existing:
                    if not int(existing["is_active"]):
                        conn.commit()
                        return False, "This account has been suspended by an administrator.", None
                    conn.execute(
                        "UPDATE users SET phone_verified = 1, last_login_at = ? WHERE id = ?",
                        (now_iso, existing["id"]),
                    )
                    uid = existing["id"]
                    conn.execute(
                        "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                        (existing["email"], "phone_otp_login", f"phone={phone_e164}", str(ip_address or ""), now_iso),
                    )
                else:
                    digits = re.sub(r"\D", "", phone_e164)
                    clean_name = " ".join(str(name or "").split()).strip() or f"Traveler {digits[-4:]}"
                    clean_city = " ".join(str(home_city or "").split()).strip()
                    synthetic_email = f"mobile_{digits}@sms.triptics.local"
                    cur = conn.execute(
                        """
                        INSERT INTO users (name, email, password_hash, role, home_city, phone, phone_verified, is_active, created_at, last_login_at)
                        VALUES (?, ?, ?, 'traveler', ?, ?, 1, 1, ?, ?)
                        """,
                        (
                            clean_name,
                            synthetic_email,
                            generate_password_hash(secrets.token_urlsafe(24)),
                            clean_city,
                            phone_e164,
                            now_iso,
                            now_iso,
                        ),
                    )
                    uid = cur.lastrowid
                    conn.execute(
                        "INSERT INTO auth_audit_logs (email, event, detail, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
                        (phone_e164, "phone_otp_register", f"user_id={uid}", str(ip_address or ""), now_iso),
                    )
                conn.commit()
        finally:
            conn.close()

    return True, f"Mobile number {phone_e164} verified!", get_user_by_id(uid, db_path=db_path)
