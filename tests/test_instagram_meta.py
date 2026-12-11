import base64
import hashlib
import hmac
import json

from app.services.instagram_meta import parse_signed_request


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _signed(payload: dict, secret: str = "app-secret") -> str:
    body = _b64(json.dumps(payload).encode())
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    return f"{_b64(sig)}.{body}"


PAYLOAD = {"algorithm": "HMAC-SHA256", "issued_at": 1765450000, "user_id": "1784"}


def test_valid_signed_request():
    assert parse_signed_request(_signed(PAYLOAD), "app-secret") == PAYLOAD


def test_wrong_secret():
    assert parse_signed_request(_signed(PAYLOAD, "outro"), "app-secret") is None


def test_tampered_payload():
    sig, _ = _signed(PAYLOAD).split(".")
    forged = _b64(json.dumps({**PAYLOAD, "user_id": "999"}).encode())
    assert parse_signed_request(f"{sig}.{forged}", "app-secret") is None


def test_other_algorithm():
    signed = _signed({**PAYLOAD, "algorithm": "none"})
    assert parse_signed_request(signed, "app-secret") is None


def test_malformed():
    for value in ("", "abc", "a.b", "!!!.@@@"):
        assert parse_signed_request(value, "app-secret") is None
