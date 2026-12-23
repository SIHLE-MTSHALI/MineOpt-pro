"""Authentication cryptography helpers: bcrypt password hashing and HS256 JWTs."""

from collections import Counter
import logging
import math
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import bcrypt
import jwt

logger = logging.getLogger(__name__)

_INSECURE_SECRET_PLACEHOLDERS = {
    "",
    "secret",
    "your-super-secret-jwt-key-here-change-this",
    "your-super-secret-key-change-in-production",
    "dev-only-change-in-production",
    "mineopt_secret",
    "change-me",
    "changeme",
    "change-this",
}

_DEV_EPHEMERAL_SECRET: Optional[str] = None

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.environ.get("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.environ.get("REFRESH_TOKEN_EXPIRE_DAYS", "7"))


def _secret_shannon_entropy(secret: str) -> float:
    """Compute Shannon entropy (bits per character) for secret strength validation."""
    if not secret:
        return 0.0
    counts = Counter(secret)
    length = float(len(secret))
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def validate_secret_strength(secret: str) -> None:
    """Enforce length, character diversity, and entropy on production signing secrets."""
    if len(secret) < 32:
        raise RuntimeError(
            "SECRET_KEY must be at least 32 characters long in production."
        )
    if len(set(secret)) < 12 or _secret_shannon_entropy(secret) < 3.0:
        raise RuntimeError(
            "SECRET_KEY entropy is too low for production; generate one with "
            "`python -c \"import secrets; print(secrets.token_urlsafe(48))\"`."
        )


def get_jwt_secret_key() -> str:
    """Resolve JWT signing key from environment, refusing unsafe or low-entropy secrets in production."""
    global _DEV_EPHEMERAL_SECRET
    env = os.environ.get("ENVIRONMENT", "development").lower()
    secret = os.environ.get("SECRET_KEY", "").strip()

    if secret and secret.lower() not in _INSECURE_SECRET_PLACEHOLDERS:
        if env == "production":
            validate_secret_strength(secret)
        return secret

    if env == "production":
        raise RuntimeError(
            "SECRET_KEY environment variable must be set to a strong random secret in production."
        )

    if _DEV_EPHEMERAL_SECRET is None:
        _DEV_EPHEMERAL_SECRET = secrets.token_urlsafe(48)
        logger.warning(
            "SECRET_KEY not configured; using an ephemeral per-process development signing key. "
            "Set SECRET_KEY in .env for persistent or multi-worker sessions."
        )
    return _DEV_EPHEMERAL_SECRET


class AuthService:
    """Handles password hashing/verification and signed JWT lifecycle."""

    ALGORITHM = ALGORITHM

    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        """Constant-time bcrypt password verification."""
        if not plain_password or not hashed_password:
            return False
        try:
            return bcrypt.checkpw(
                plain_password.encode("utf-8"),
                hashed_password.encode("utf-8"),
            )
        except (ValueError, TypeError):
            return False

    @staticmethod
    def get_password_hash(password: str) -> str:
        """Hash password using bcrypt with a random salt."""
        if not password:
            raise ValueError("Password must not be empty")
        salt = bcrypt.gensalt(rounds=12)
        return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")

    @staticmethod
    def create_access_token(
        data: Dict[str, Any],
        expires_delta: Optional[timedelta] = None,
    ) -> str:
        """Create a signed HS256 access JWT with expiration and JTI."""
        now = datetime.now(timezone.utc)
        expire = now + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
        payload = {
            **data,
            "type": "access",
            "iat": int(now.timestamp()),
            "exp": int(expire.timestamp()),
            "jti": str(uuid.uuid4()),
        }
        return jwt.encode(payload, get_jwt_secret_key(), algorithm=ALGORITHM)

    @staticmethod
    def create_refresh_token(
        data: Dict[str, Any],
        expires_delta: Optional[timedelta] = None,
    ) -> tuple[str, str]:
        """Create a signed HS256 refresh JWT and return (token, jti)."""
        now = datetime.now(timezone.utc)
        expire = now + (expires_delta or timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS))
        jti = str(uuid.uuid4())
        payload = {
            **data,
            "type": "refresh",
            "iat": int(now.timestamp()),
            "exp": int(expire.timestamp()),
            "jti": jti,
        }
        token = jwt.encode(payload, get_jwt_secret_key(), algorithm=ALGORITHM)
        return token, jti

    @staticmethod
    def decode_token(
        token: str,
        expected_type: Optional[str] = "access",
    ) -> Optional[Dict[str, Any]]:
        """Decode and cryptographically verify a JWT."""
        if not token or token.startswith("mock-token."):
            return None
        try:
            payload = jwt.decode(
                token,
                get_jwt_secret_key(),
                algorithms=[ALGORITHM],
                options={"require": ["exp", "sub"]},
            )
            if expected_type and payload.get("type") != expected_type:
                return None
            return payload
        except jwt.PyJWTError:
            return None
