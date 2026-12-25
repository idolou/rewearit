"""Stateless HS256 JWT verification and edge route authorization rules."""
import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass

from app.core.config import settings


@dataclass(frozen=True)
class AuthenticatedUser:
    id: uuid.UUID
    email: str
    display_name: str


class JWTVerificationError(ValueError):
    """Raised when a Bearer JWT is missing, malformed, tampered, or expired."""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def decode_access_token(token: str, secret: str | None = None) -> AuthenticatedUser:
    """Verify HS256 JWT signature and expiration."""
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
        header = json.loads(_b64url_decode(header_b64))
        if header.get("alg") != "HS256":
            raise JWTVerificationError("Unsupported JWT algorithm")

        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        key = (secret or settings.JWT_SECRET).encode("utf-8")
        expected_sig = _b64url_encode(hmac.new(key, signing_input, hashlib.sha256).digest())
        if not hmac.compare_digest(sig_b64, expected_sig):
            raise JWTVerificationError("Invalid JWT signature")

        payload = json.loads(_b64url_decode(payload_b64))
        if int(payload.get("exp", 0)) <= int(time.time()):
            raise JWTVerificationError("JWT expired")

        return AuthenticatedUser(
            id=uuid.UUID(str(payload["sub"])),
            email=str(payload.get("email", "")),
            display_name=str(payload.get("name", "")),
        )
    except JWTVerificationError:
        raise
    except Exception as exc:
        raise JWTVerificationError("Invalid or malformed authentication token") from exc


def extract_bearer_token(authorization: str | None) -> str | None:
    """Extract raw token string from an Authorization Bearer header."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization.removeprefix("Bearer ").strip()
    return token or None


def requires_edge_auth(method: str, path: str) -> bool:
    """Determine whether an incoming route requires a verified JWT at the gateway."""
    normalized_method = method.upper()
    normalized_path = path.rstrip("/") or "/"

    # All order endpoints require authentication
    if normalized_path == "/api/v1/orders" or normalized_path.startswith("/api/v1/orders/"):
        return True

    # Profile inspection requires authentication
    if normalized_path == "/api/v1/auth/me":
        return True

    # Public visual search endpoints remain accessible to anonymous buyers
    if normalized_path.startswith("/api/v1/items/search/"):
        return False

    # Mutating item routes (create, classify, delete, update) require authentication
    if normalized_path == "/api/v1/items" or normalized_path.startswith("/api/v1/items/"):
        return normalized_method in {"POST", "PUT", "PATCH", "DELETE"}

    return False
