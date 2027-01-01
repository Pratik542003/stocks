import base64
import hashlib
import hmac
import secrets
from datetime import timedelta

import jwt

from app.core.config import Settings
from app.core.timeutils import utc_now

# scrypt (memory-hard, stdlib) avoids a native bcrypt/argon2 dependency.
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_SCRYPT_DKLEN
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest_b64)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Used to equalise timing when a login email does not exist.
DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(16))


def create_access_token(subject: str, settings: Settings) -> tuple[str, int]:
    """Return (token, expires_in_seconds)."""
    expires_delta = timedelta(minutes=settings.access_token_expire_minutes)
    now = utc_now()
    token = jwt.encode(
        {"sub": subject, "iat": now, "exp": now + expires_delta, "type": "access"},
        settings.secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return token, int(expires_delta.total_seconds())


def decode_access_token(token: str, settings: Settings) -> str | None:
    """Return the subject if the token is valid and unexpired, else None."""
    claims = access_token_claims(token, settings)
    return claims[0] if claims else None


def access_token_claims(token: str, settings: Settings) -> tuple[str, int] | None:
    """Validate once and expose the signed expiry to long-lived connections."""
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub"]},
        )
        expires_at = int(payload["exp"])
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError):
        return None
    if payload.get("type") != "access":
        return None
    return str(payload["sub"]), expires_at
