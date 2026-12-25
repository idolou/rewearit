"""Unit tests for gateway JWT verification and edge auth policy."""
import base64
import hashlib
import hmac
import json
import time
import uuid

import pytest

from app.core.auth import JWTVerificationError, decode_access_token, requires_edge_auth
from app.core.config import settings


def _make_jwt(sub: str, email: str = "buyer@example.com", name: str = "Buyer", exp_offset: int = 3600) -> str:
    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload = b64(
        json.dumps(
            {
                "sub": sub,
                "email": email,
                "name": name,
                "exp": int(time.time()) + exp_offset,
            }
        ).encode("utf-8")
    )
    sig = b64(hmac.new(settings.JWT_SECRET.encode("utf-8"), f"{header}.{payload}".encode("ascii"), hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def test_decode_valid_jwt() -> None:
    uid = str(uuid.uuid4())
    token = _make_jwt(uid, email="seller@rewearit.io", name="Ido")
    user = decode_access_token(token)
    assert str(user.id) == uid
    assert user.email == "seller@rewearit.io"
    assert user.display_name == "Ido"


def test_decode_expired_jwt_raises() -> None:
    token = _make_jwt(str(uuid.uuid4()), exp_offset=-10)
    with pytest.raises(JWTVerificationError, match="expired"):
        decode_access_token(token)


def test_decode_tampered_jwt_raises() -> None:
    token = _make_jwt(str(uuid.uuid4())) + "x"
    with pytest.raises(JWTVerificationError):
        decode_access_token(token)


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("GET", "/", False),
        ("GET", "/api/v1/items", False),
        ("GET", "/api/v1/items/11111111-1111-1111-1111-111111111111", False),
        ("POST", "/api/v1/items/search/visual-image", False),
        ("POST", "/api/v1/auth/login", False),
        ("POST", "/api/v1/auth/register", False),
        ("GET", "/api/v1/auth/me", True),
        ("POST", "/api/v1/items", True),
        ("POST", "/api/v1/items/classify", True),
        ("DELETE", "/api/v1/items/11111111-1111-1111-1111-111111111111", True),
        ("GET", "/api/v1/orders", True),
        ("POST", "/api/v1/orders", True),
        ("POST", "/api/v1/orders/abc/complete", True),
    ],
)
def test_requires_edge_auth_policy(method: str, path: str, expected: bool) -> None:
    assert requires_edge_auth(method, path) is expected
