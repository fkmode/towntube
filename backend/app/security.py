"""Encryption helpers for OAuth tokens (Fernet) and signed admin sessions."""
import base64
import hashlib
import hmac
import secrets
import time

from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings

SESSION_COOKIE = "tt_session"


def auth_required() -> bool:
    return bool(get_settings().admin_password.strip())


def _session_key() -> bytes:
    s = get_settings()
    raw = (s.session_secret or s.token_encryption_key or "towntube-dev-session").encode()
    return hashlib.sha256(raw).digest()


def check_password(candidate: str) -> bool:
    expected = get_settings().admin_password
    if not expected:
        return True
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def create_session_token(now: float | None = None) -> str:
    s = get_settings()
    ts = int(now if now is not None else time.time())
    exp = ts + int(s.session_ttl_hours) * 3600
    nonce = secrets.token_urlsafe(12)
    payload = f"admin.{exp}.{nonce}".encode()
    sig = hmac.new(_session_key(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=") + "." + base64.urlsafe_b64encode(sig).decode().rstrip("=")


def verify_session_token(token: str | None, now: float | None = None) -> bool:
    if not token or "." not in token:
        return False
    try:
        payload_b64, sig_b64 = token.rsplit(".", 1)
        payload = base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4))
        sig = base64.urlsafe_b64decode(sig_b64 + "=" * (-len(sig_b64) % 4))
    except Exception:  # noqa: BLE001
        return False
    expected = hmac.new(_session_key(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        prefix, exp_raw, _nonce = payload.decode().split(".", 2)
        exp = int(exp_raw)
    except Exception:  # noqa: BLE001
        return False
    current = now if now is not None else time.time()
    return prefix == "admin" and exp > current


def encryption_configured() -> bool:
    return bool(get_settings().token_encryption_key.strip())


def _fernet() -> Fernet:
    key = get_settings().token_encryption_key.strip()
    if not key:
        raise RuntimeError(
            "TOKEN_ENCRYPTION_KEY manquant. Générez une clé avec: python -m app.cli keygen"
        )
    try:
        return Fernet(key.encode())
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("TOKEN_ENCRYPTION_KEY invalide (clé Fernet attendue)") from exc


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise RuntimeError("Impossible de déchiffrer le jeton (clé de chiffrement changée ?)") from exc


def generate_key() -> str:
    return Fernet.generate_key().decode()
