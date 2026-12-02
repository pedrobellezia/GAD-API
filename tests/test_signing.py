from uuid import uuid4

from app.core import signing


def test_signed_url_roundtrip(monkeypatch):
    monkeypatch.setattr(signing, "MEDIA_SIGNING_KEY", "secret")
    monkeypatch.setattr(signing, "PUBLIC_API_URL", "https://api.example.com")
    media_id = uuid4()
    url = signing.signed_media_url(media_id, now=1000)
    assert url.isascii()
    assert url.startswith(f"https://api.example.com/media/{media_id}/public?exp=")
    exp = int(url.split("exp=")[1].split("&")[0])
    sig = url.split("sig=")[1]
    assert signing.verify_media_signature(media_id, exp, sig, now=1000)
    # Vencido
    assert not signing.verify_media_signature(media_id, exp, sig, now=exp + 1)
    # Adulterado: outra mídia ou outra validade
    assert not signing.verify_media_signature(uuid4(), exp, sig, now=1000)
    assert not signing.verify_media_signature(media_id, exp + 60, sig, now=1000)


def test_no_key_never_verifies(monkeypatch):
    monkeypatch.setattr(signing, "MEDIA_SIGNING_KEY", None)
    assert not signing.verify_media_signature(uuid4(), 10**12, "x", now=0)
