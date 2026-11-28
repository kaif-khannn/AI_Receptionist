"""Password hashing (scrypt) and signed session tokens (JWT, HS256).

Passwords use scrypt from Python's standard library (OpenSSL), so there is no compiled
third-party extension for Windows Smart App Control to block. Parameters follow the
OWASP Password Storage Cheat Sheet (N=2^16, r=8, p=2: ~64 MiB per hash).
Format: ``$scrypt$ln=16,r=8,p=2$<salt b64>$<hash b64>``.
"""

import base64
import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import jwt
from fastapi.concurrency import run_in_threadpool

_LOG2_N = 16
_R = 8
_P = 2
_SALT_BYTES = 16
_KEY_BYTES = 32
_PARAMS = f"ln={_LOG2_N},r={_R},p={_P}"

ISSUER = "hvac-receptionist"
ALGORITHM = "HS256"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text + "=" * (-len(text) % 4))


def _derive(password: str, salt: bytes, log2_n: int, r: int, p: int) -> bytes:
    n = 1 << log2_n
    return hashlib.scrypt(
        password.encode(),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=2 * 128 * r * n,  # headroom over the 128*r*n bytes scrypt needs
        dklen=_KEY_BYTES,
    )


def _hash_sync(password: str) -> str:
    salt = secrets.token_bytes(_SALT_BYTES)
    key = _derive(password, salt, _LOG2_N, _R, _P)
    return f"$scrypt${_PARAMS}${_b64(salt)}${_b64(key)}"


def _parse(password_hash: str) -> tuple[int, int, int, bytes, bytes] | None:
    try:
        _, scheme, params, salt, key = password_hash.split("$")
        if scheme != "scrypt":
            return None
        values = dict(item.split("=") for item in params.split(","))
        log2_n, r, p = int(values["ln"]), int(values["r"]), int(values["p"])
        # Refuse absurd parameters from a tampered row instead of exhausting memory.
        if not (10 <= log2_n <= 20 and 1 <= r <= 32 and 1 <= p <= 16):
            return None
        return log2_n, r, p, _unb64(salt), _unb64(key)
    except ValueError, KeyError:
        return None


# Verified when an email doesn't exist, so response time doesn't reveal which emails exist.
_DUMMY = _parse(_hash_sync("timing-equaliser-not-a-real-password"))
if _DUMMY is None:  # pragma: no cover - our own constant
    raise RuntimeError("password hashing self-check failed")
_DUMMY_PARSED = _DUMMY


async def hash_password(password: str) -> str:
    return await run_in_threadpool(_hash_sync, password)


async def verify_password(password_hash: str | None, password: str) -> bool:
    """Constant-work check. Pass None for unknown users to keep timing uniform."""

    def _verify() -> bool:
        parsed = _parse(password_hash) if password_hash else None
        # Unknown user or unusable hash (e.g. an old Argon2 one): same work, then fail.
        log2_n, r, p, salt, expected = parsed or _DUMMY_PARSED
        actual = _derive(password, salt, log2_n, r, p)
        return hmac.compare_digest(actual, expected) and parsed is not None

    return await run_in_threadpool(_verify)


def needs_rehash(password_hash: str) -> bool:
    """True when the stored hash uses older parameters than today's."""
    parsed = _parse(password_hash)
    return parsed is None or parsed[:3] != (_LOG2_N, _R, _P)


class TokenType(StrEnum):
    ACCESS = "access"
    REFRESH = "refresh"


@dataclass(frozen=True, slots=True)
class TokenClaims:
    type: TokenType
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    session_id: uuid.UUID
    jti: uuid.UUID
    role: str


class InvalidTokenError(Exception):
    pass


def encode_token(claims: TokenClaims, *, secret: str, ttl: timedelta) -> str:
    now = datetime.now(UTC)
    payload = {
        "iss": ISSUER,
        "typ": claims.type.value,
        "sub": str(claims.user_id),
        "tid": str(claims.tenant_id),
        "sid": str(claims.session_id),
        "jti": str(claims.jti),
        "role": claims.role,
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def decode_token(token: str, *, secret: str, expected_type: TokenType) -> TokenClaims:
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            options={"require": ["exp", "iat", "iss", "sub", "tid", "sid", "jti", "typ"]},
        )
        if payload["typ"] != expected_type.value:
            raise InvalidTokenError("wrong token type")
        return TokenClaims(
            type=expected_type,
            user_id=uuid.UUID(payload["sub"]),
            tenant_id=uuid.UUID(payload["tid"]),
            session_id=uuid.UUID(payload["sid"]),
            jti=uuid.UUID(payload["jti"]),
            role=str(payload.get("role", "")),
        )
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise InvalidTokenError(str(exc)) from exc
