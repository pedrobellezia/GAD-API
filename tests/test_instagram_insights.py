import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models import InstagramAccount, InstagramMedia
from app.services import instagram_client as ig
from app.services import instagram_insights as insights


def account(ig_user_id="111"):
    return InstagramAccount(
        id=uuid.uuid4(),
        ig_user_id=ig_user_id,
        username="conta",
        access_token_encrypted="tok",
    )


def media(ig_user_id="111", product_type="FEED"):
    return InstagramMedia(
        id=uuid.uuid4(),
        ig_user_id=ig_user_id,
        ig_media_id="m1",
        product_type=product_type,
    )


@pytest.fixture
def meta(monkeypatch):
    calls = []
    state = {"error": None, "values": {"reach": 10, "likes": 2}}

    async def get_media_insights(token, media_id, metrics):
        calls.append((token, media_id, metrics))
        if state["error"]:
            raise state["error"]
        return state["values"]

    monkeypatch.setattr(ig, "get_media_insights", get_media_insights)
    monkeypatch.setattr(insights, "decrypt_secret", lambda value: value)
    return calls, state


async def test_sync_media_saves_metrics(meta):
    calls, _ = meta
    m = media()
    await insights.sync_media(None, m, account())
    assert m.metrics == {"reach": 10, "likes": 2}
    assert m.metrics_synced_at is not None
    assert calls[0][2] == insights.FEED_METRICS


async def test_reels_asks_watch_time(meta):
    calls, _ = meta
    await insights.sync_media(None, media(product_type="REELS"), account())
    assert "ig_reels_avg_watch_time" in calls[0][2]


async def test_never_uses_token_of_another_account(meta):
    # O cliente trocou de Instagram: a conta atual não é a que publicou
    calls, _ = meta
    m = media(ig_user_id="111")
    await insights.sync_media(None, m, account(ig_user_id="222"))
    assert calls == []
    assert m.removed_at is None and m.metrics is None


async def test_not_found_with_same_account_marks_removed(meta):
    _, state = meta
    state["error"] = ig.InstagramApiError(
        "não existe", code=100, status=400, subcode=33
    )
    m = media()
    await insights.sync_media(None, m, account())
    assert m.removed_at is not None


async def test_rate_limit_pauses_the_account(meta):
    calls, state = meta
    state["error"] = ig.InstagramApiError("limite", code=4, status=403)
    acc, m = account(), media()
    await insights.sync_media(None, m, acc)
    assert acc.rate_limited_until > datetime.now(UTC)
    assert m.removed_at is None

    state["error"] = None
    await insights.sync_media(None, m, acc)  # pausada: não chama de novo
    assert len(calls) == 1


async def test_invalid_token_skips_next_time(meta):
    calls, state = meta
    state["error"] = ig.InstagramApiError("token", code=190, status=400)
    acc = account()
    await insights.sync_media(None, media(), acc)
    assert acc.token_invalid_at is not None
    await insights.sync_media(None, media(), acc)
    assert len(calls) == 1


def test_stale_after_ttl():
    m = media()
    assert insights._is_stale(m)
    m.metrics_synced_at = datetime.now(UTC)
    assert not insights._is_stale(m)
    m.metrics_synced_at = datetime.now(UTC) - timedelta(hours=1)
    assert insights._is_stale(m)


def test_removed_media_hides_permalink():
    m = media()
    m.permalink = "https://instagram.com/p/x"
    m.removed_at = datetime.now(UTC)
    read = insights.media_insights_read(m, account())
    assert read["permalink"] is None
    assert read["account_connected"] is True
    assert insights.media_insights_read(m, None)["account_connected"] is False


async def test_client_parses_media_and_account_insights(monkeypatch):
    responses = {
        "insights": {
            "data": [
                {"name": "reach", "period": "lifetime", "values": [{"value": 5}]},
                {"name": "views", "period": "lifetime", "values": []},
            ]
        },
        "me/insights": {
            "data": [
                {"name": "reach", "period": "day", "total_value": {"value": 30}},
                {"name": "likes", "period": "day", "total_value": {}},
            ]
        },
    }

    async def fake_request(method, url, **kwargs):
        return responses["me/insights" if "me/insights" in url else "insights"]

    monkeypatch.setattr(ig, "_request", fake_request)
    assert await ig.get_media_insights("t", "m1", ["reach", "views"]) == {"reach": 5}
    now = datetime.now(UTC)
    assert await ig.get_account_insights("t", ["reach"], now, now) == {"reach": 30}
