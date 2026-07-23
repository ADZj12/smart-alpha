"""
smart-alpha/core/security/auth.py
Full security module — JWT auth, rate limiting, input validation,
encryption, audit logging, and kill switch
"""

import os
import re
import time
import hmac
import hashlib
import base64
import logging
import threading
from datetime import datetime, timedelta
from collections import defaultdict
from pathlib import Path
from functools import wraps

import jwt
import bcrypt
from cryptography.fernet import Fernet

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from config.settings import (
    JWT_SECRET, JWT_EXPIRY_HOURS, DB_ENCRYPTION_KEY, LOGS_DIR
)

logger = logging.getLogger(__name__)
logging.basicConfig(
    filename=LOGS_DIR / "security.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# ── Kill Switch ─────────────────────────────────────────────
_KILL_SWITCH = threading.Event()

def activate_kill_switch(reason: str = "Manual activation"):
    """Emergency stop — halts all agent activity immediately."""
    _KILL_SWITCH.set()
    logger.critical(f"🚨 KILL SWITCH ACTIVATED: {reason}")
    print(f"\n🚨 KILL SWITCH ACTIVATED: {reason}\n")

def deactivate_kill_switch():
    """Re-enable agents after kill switch."""
    _KILL_SWITCH.clear()
    logger.info("✅ Kill switch deactivated. System resuming.")

def is_system_active() -> bool:
    """Returns True if system is running normally."""
    return not _KILL_SWITCH.is_set()

def require_active_system(func):
    """Decorator — blocks execution if kill switch is active."""
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not is_system_active():
            logger.warning(f"Blocked call to {func.__name__} — kill switch active.")
            return None
        return func(*args, **kwargs)
    return wrapper


# ── Password Hashing ────────────────────────────────────────
def hash_password(password: str) -> str:
    """Hash a password using bcrypt."""
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

def verify_password(password: str, hashed: str) -> bool:
    """Verify a password against its hash."""
    return bcrypt.checkpw(password.encode(), hashed.encode())


# ── JWT Tokens ──────────────────────────────────────────────
def generate_token(user_id: int, role: str = "user") -> str:
    """Generate a JWT token for a user."""
    payload = {
        "user_id": user_id,
        "role": role,
        "exp": datetime.utcnow() + timedelta(hours=JWT_EXPIRY_HOURS),
        "iat": datetime.utcnow()
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

def verify_token(token: str) -> dict | None:
    """Verify and decode a JWT token. Returns payload or None."""
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        logger.warning("Expired token presented.")
        return None
    except jwt.InvalidTokenError:
        logger.warning("Invalid token presented.")
        return None

def require_auth(func):
    """Decorator for Flask routes — requires valid JWT."""
    @wraps(func)
    def wrapper(*args, **kwargs):
        from flask import request, jsonify
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"error": "Unauthorized"}), 401
        token = auth_header.split(" ")[1]
        payload = verify_token(token)
        if not payload:
            return jsonify({"error": "Invalid or expired token"}), 401
        request.user = payload
        return func(*args, **kwargs)
    return wrapper

def require_admin(func):
    """Decorator — requires admin role."""
    @wraps(func)
    @require_auth
    def wrapper(*args, **kwargs):
        from flask import request, jsonify
        if request.user.get("role") != "admin":
            return jsonify({"error": "Admin access required"}), 403
        return func(*args, **kwargs)
    return wrapper


# ── Rate Limiting ───────────────────────────────────────────
_request_counts = defaultdict(list)
_rate_lock = threading.Lock()

def is_rate_limited(ip: str, limit: int = 100, window: int = 60) -> bool:
    """Returns True if IP has exceeded rate limit."""
    now = time.time()
    with _rate_lock:
        timestamps = [t for t in _request_counts[ip] if now - t < window]
        timestamps.append(now)
        _request_counts[ip] = timestamps
        if len(timestamps) > limit:
            logger.warning(f"Rate limit exceeded for IP: {ip}")
            return True
    return False

def rate_limit(limit: int = 100, window: int = 60):
    """Decorator — applies rate limiting to Flask routes."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            from flask import request, jsonify
            ip = request.remote_addr
            if is_rate_limited(ip, limit, window):
                return jsonify({"error": "Too many requests. Slow down."}), 429
            return func(*args, **kwargs)
        return wrapper
    return decorator


# ── Input Validation & Sanitization ────────────────────────
def sanitize_string(value: str, max_length: int = 500) -> str:
    """Strip dangerous characters from input strings."""
    if not isinstance(value, str):
        return ""
    value = value.strip()[:max_length]
    value = re.sub(r"[<>\"'%;()&+]", "", value)
    return value

def validate_wallet_address(address: str) -> bool:
    """Validate an Ethereum-style wallet address."""
    return bool(re.match(r"^0x[a-fA-F0-9]{40}$", address))

def validate_email(email: str) -> bool:
    """Basic email format validation."""
    return bool(re.match(r"^[\w.+-]+@[\w-]+\.[a-zA-Z]{2,}$", email))

def validate_positive_float(value, max_val: float = 1_000_000) -> float | None:
    """Validate a positive float value."""
    try:
        f = float(value)
        if 0 < f <= max_val:
            return f
    except (TypeError, ValueError):
        pass
    return None


# ── Encryption ──────────────────────────────────────────────
def _get_fernet() -> Fernet:
    """Get Fernet encryption instance from DB_ENCRYPTION_KEY."""
    key = DB_ENCRYPTION_KEY
    if not key:
        raise EnvironmentError("DB_ENCRYPTION_KEY not set.")
    padded = key.ljust(32)[:32].encode()
    b64_key = base64.urlsafe_b64encode(padded)
    return Fernet(b64_key)

def encrypt_value(plain_text: str) -> str:
    """Encrypt a string value for storage."""
    return _get_fernet().encrypt(plain_text.encode()).decode()

def decrypt_value(encrypted: str) -> str:
    """Decrypt a stored encrypted string."""
    return _get_fernet().decrypt(encrypted.encode()).decode()


# ── HMAC Signature Verification ────────────────────────────
def generate_signature(payload: str, secret: str) -> str:
    """Generate HMAC-SHA256 signature for a payload."""
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()

def verify_signature(payload: str, signature: str, secret: str) -> bool:
    """Verify HMAC signature — prevents tampering."""
    expected = generate_signature(payload, secret)
    return hmac.compare_digest(expected, signature)


if __name__ == "__main__":
    print("🔐 Security module loaded.")
    print(f"Kill switch active: {not is_system_active()}")
    pw = hash_password("testpassword123")
    print(f"Password hash: {pw[:30]}...")
    print(f"Password verify: {verify_password('testpassword123', pw)}")
    token = generate_token(1, "admin")
    print(f"Token: {token[:30]}...")
    payload = verify_token(token)
    print(f"Token payload: {payload}")
    encrypted = encrypt_value("sensitive_wallet_address")
    print(f"Encrypted: {encrypted[:30]}...")
    print(f"Decrypted: {decrypt_value(encrypted)}")
    print("✅ All security checks passed.")
