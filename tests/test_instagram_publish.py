import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models import (
    InstagramAccount,
    InstagramMedia,
    Media,
    MediaType,
    Post,
    PostFormat,
    PostMedia,
    PostStatus,
    PublishError,
)
from app.services import instagram_client as ig
from app.services import instagram_publish as pub


class FakeDB:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    async def get(self, model, key):
        return None


class FakeMeta:
    """Simula a Graph API: containers, status e publicação."""

    def __init__(self):
        self.created = []
        self.status = {}
        self.published = []
        self.publish_error = None
        self.publish_result = {}
        self.usage = (0, 50)
        self.recent = []

    async def create_container(self, token, ig_user_id, params):
        container_id = f"c{len(self.created) + 1}"
        self.created.append(params)
        self.status.setdefault(container_id, "FINISHED")
        return container_id

    async def get_container_status(self, token, container_id):
        return self.status[container_id]

    async def publish_container(self, token, ig_user_id, container_id):
        if self.publish_error:
            raise self.publish_error
        self.published.append(container_id)
        self.status[container_id] = "PUBLISHED"
        return {"id": "m1", **self.publish_result}

    async def get_publishing_usage(self, token, ig_user_id):
        return self.usage

    async def get_media(self, token, media_id):
        return {"id": media_id, "permalink": f"https://instagram.com/p/{media_id}"}

    async def list_recent_media(self, token, limit=10):
        return self.recent


@pytest.fixture
def meta(monkeypatch):
    fake = FakeMeta()
    for name in (
        "create_container",
        "get_container_status",
        "publish_container",
        "get_publishing_usage",
        "get_media",
        "list_recent_media",
    ):
        monkeypatch.setattr(ig, name, getattr(fake, name))
    monkeypatch.setattr(pub, "signing_configured", lambda: True)
    monkeypatch.setattr(
        pub, "signed_media_url", lambda media_id: f"https://x/{media_id}"
    )
    monkeypatch.setattr(pub, "decrypt_secret", lambda value: value)

    async def no_prepare(media):
        return None

    monkeypatch.setattr(pub, "_prepare", no_prepare)
    return fake


def image(alias="Foto"):
    return Media(
        id=uuid.uuid4(),
        alias=alias,
        media_type=MediaType.image,
        size_bytes=1000,
        width=1080,
        height=1350,
    )


def video(alias="Clipe"):
    return Media(
        id=uuid.uuid4(),
        alias=alias,
        media_type=MediaType.video,
        size_bytes=1000,
        width=1080,
        height=1920,
        duration_ms=10_000,
        fps=30,
        video_codec="h264",
    )


def make_post(medias, post_format=PostFormat.feed, cover=None):
    post = Post(
        id=uuid.uuid4(),
        title="Lançamento",
        content="Legenda do post #gad",
        format=post_format,
        status=PostStatus.publishing,
        publish_attempts=0,
        publish_started_at=datetime.now(UTC),
    )
    post.medias = [PostMedia(position=i, media=m) for i, m in enumerate(medias)]
    post.cover_media = cover
    post.client = None
    post.writer = None
    return post


ACCOUNT = InstagramAccount(
    id=uuid.uuid4(), ig_user_id="1784", username="cliente", access_token_encrypted="tok"
)


async def advance(db, post):
    # Pula o intervalo de 1 min entre consultas de status
    post.publish_checked_at = None
    await pub._advance(db, post, ACCOUNT)


def published_media(db):
    return next(o for o in db.added if isinstance(o, InstagramMedia))


async def test_single_image_publishes_in_one_cycle(meta):
    db, post = FakeDB(), make_post([image()])
    await advance(db, post)
    assert meta.created == [
        {"image_url": f"https://x/{post.medias[0].media.id}", "caption": post.content}
    ]
    assert post.status == PostStatus.published
    assert post.published_at is not None
    record = published_media(db)
    assert record.ig_media_id == "m1"
    assert record.product_type == "FEED"
    assert record.permalink == "https://instagram.com/p/m1"


async def test_carousel_waits_items_then_publishes(meta):
    db, post = FakeDB(), make_post([image("A"), video("B")])
    meta.status["c2"] = "IN_PROGRESS"
    await advance(db, post)
    assert post.publish_step == pub.STEP_ITEMS
    assert post.ig_children_ids == ["c1", "c2"]
    assert meta.created[1]["media_type"] == "VIDEO"
    assert all(p["is_carousel_item"] == "true" for p in meta.created)

    meta.status["c2"] = "FINISHED"
    await advance(db, post)
    assert post.publish_step == pub.STEP_CONTAINER
    assert meta.created[2] == {
        "media_type": "CAROUSEL",
        "children": "c1,c2",
        "caption": post.content,
    }
    await advance(db, post)
    assert post.status == PostStatus.published
    assert meta.published == ["c3"]


async def test_reels_with_cover(meta):
    cover = image("Capa")
    db, post = FakeDB(), make_post([video()], PostFormat.reels, cover=cover)
    await advance(db, post)
    params = meta.created[0]
    assert params["media_type"] == "REELS"
    assert params["share_to_feed"] == "true"
    assert params["cover_url"] == f"https://x/{cover.id}"
    assert published_media(db).product_type == "REELS"


async def test_waits_while_container_processes(meta):
    db, post = FakeDB(), make_post([video()], PostFormat.reels)
    meta.status["c1"] = "IN_PROGRESS"
    await advance(db, post)
    assert post.status == PostStatus.publishing
    assert post.publish_step == pub.STEP_CONTAINER
    # Dentro do intervalo de 1 minuto, nem consulta a Meta
    meta.status["c1"] = "FINISHED"
    await pub._advance(db, post, ACCOUNT)
    assert meta.published == []
    await advance(db, post)
    assert meta.published == ["c1"]


async def test_container_error_is_media_failure(meta):
    db, post = FakeDB(), make_post([image()])
    meta.status["c1"] = "ERROR"
    with pytest.raises(pub.PublishFailure) as failure:
        await advance(db, post)
    assert failure.value.error == PublishError.media


async def test_quota_full_is_rate_limit(meta):
    meta.usage = (50, 50)
    with pytest.raises(pub.PublishFailure) as failure:
        await advance(FakeDB(), make_post([image()]))
    assert failure.value.error == PublishError.rate_limit
    assert meta.created == []


async def test_lost_publish_response_is_recovered_without_publishing_twice(meta):
    db, post = FakeDB(), make_post([image()])
    meta.publish_error = ig.InstagramApiError("timeout")  # rede: sem resposta
    await advance(db, post)
    assert post.publish_step == pub.STEP_VERIFY
    assert post.status == PostStatus.publishing

    # A Meta tinha publicado: o container diz PUBLISHED e a mídia está no perfil
    meta.publish_error = None
    meta.status["c1"] = "PUBLISHED"
    meta.recent = [
        {
            "id": "m9",
            "caption": post.content,
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S+0000"),
        }
    ]
    await advance(db, post)
    assert post.status == PostStatus.published
    assert meta.published == []
    assert published_media(db).ig_media_id == "m9"


async def test_verify_republishes_when_container_was_not_published(meta):
    db, post = FakeDB(), make_post([image()])
    meta.publish_error = ig.InstagramApiError("timeout")
    await advance(db, post)
    meta.publish_error = None
    await advance(db, post)  # status ainda FINISHED: não publicou, pode publicar
    assert meta.published == ["c1"]
    assert post.status == PostStatus.published


BLOCKED = ig.InstagramApiError(
    "Application request limit reached", code=4, status=403, subcode=2207051
)


async def test_publish_error_but_published_is_found_without_publishing_twice(meta):
    # Visto em produção: media_publish respondeu 4/2207051, mas o post saiu
    db, post = FakeDB(), make_post([image()])
    meta.publish_error = BLOCKED
    await advance(db, post)
    assert post.status == PostStatus.publishing
    assert post.publish_step == pub.STEP_VERIFY
    assert post.publish_error == PublishError.blocked

    # O container ainda diz FINISHED, mas a mídia já está no perfil
    meta.recent = [
        {
            "id": "m7",
            "caption": post.content,
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S+0000"),
        }
    ]
    await advance(db, post)
    assert post.status == PostStatus.published
    assert post.publish_error is None
    assert meta.published == []
    assert published_media(db).ig_media_id == "m7"


async def test_blocked_and_not_published_fails_after_attempts(meta):
    db, post = FakeDB(), make_post([image()])
    meta.publish_error = BLOCKED
    for _ in range(pub.INSTAGRAM_PUBLISH_MAX_ATTEMPTS):
        await advance(db, post)
        assert post.status == PostStatus.publishing
    with pytest.raises(pub.PublishFailure) as failure:
        await advance(db, post)
    assert failure.value.error == PublishError.blocked


async def test_publish_error_with_container_error_but_published_is_found(meta):
    # Visto em produção: depois do 4/2207051, o container ficou ERROR com o post no ar
    db, post = FakeDB(), make_post([image()])
    meta.publish_error = BLOCKED
    await advance(db, post)
    meta.status["c1"] = "ERROR"
    meta.recent = [
        {
            "id": "m8",
            "caption": post.content,
            "media_type": "IMAGE",
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S+0000"),
        }
    ]
    await advance(db, post)
    assert post.status == PostStatus.published
    assert published_media(db).ig_media_id == "m8"


async def test_publish_error_with_container_error_not_published_keeps_reason(meta):
    db, post = FakeDB(), make_post([image()])
    meta.publish_error = BLOCKED
    await advance(db, post)
    meta.status["c1"] = "ERROR"
    with pytest.raises(pub.PublishFailure) as failure:
        await advance(db, post)
    assert failure.value.error == PublishError.blocked


async def test_profile_match_ignores_other_media_type(meta):
    db, post = FakeDB(), make_post([image()])
    meta.publish_error = BLOCKED
    await advance(db, post)
    meta.recent = [
        {
            "id": "m6",
            "caption": post.content,
            "media_type": "CAROUSEL_ALBUM",
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S+0000"),
        }
    ]
    meta.publish_error = None
    await advance(db, post)  # não é o mesmo post: publica de novo
    assert meta.published == ["c1"]


async def test_invalid_token_on_publish_fails_at_once(meta):
    db, post = FakeDB(), make_post([image()])
    meta.publish_error = ig.InstagramApiError("token", code=190)
    with pytest.raises(ig.InstagramApiError):
        await advance(db, post)


async def test_published_but_not_found_is_uncertain(meta):
    db, post = FakeDB(), make_post([image()])
    meta.publish_error = ig.InstagramApiError("timeout")
    await advance(db, post)
    meta.status["c1"] = "PUBLISHED"
    with pytest.raises(pub.PublishFailure) as failure:
        await advance(db, post)
    assert failure.value.error == PublishError.uncertain


async def test_caption_not_attached_is_a_warning(meta):
    meta.publish_result = {"config_issue": "CAPTION_NOT_ATTACHED"}
    db, post = FakeDB(), make_post([image()])
    await advance(db, post)
    assert post.status == PostStatus.published
    assert post.publish_warning == "caption_not_attached"


async def test_timeout(meta):
    post = make_post([video()], PostFormat.reels)
    meta.status["c1"] = "IN_PROGRESS"
    await advance(FakeDB(), post)
    post.publish_started_at = datetime.now(UTC) - timedelta(minutes=31)
    with pytest.raises(pub.PublishFailure) as failure:
        await advance(FakeDB(), post)
    assert failure.value.error == PublishError.unknown


async def test_fail_returns_to_approved(meta):
    post = make_post([image()])
    post.publish_step, post.ig_container_id = pub.STEP_CONTAINER, "c1"
    await pub._fail(FakeDB(), post, PublishError.token)
    assert post.status == PostStatus.approved
    assert post.publish_error == PublishError.token
    assert post.publish_step is None and post.ig_container_id is None


@pytest.mark.parametrize(
    ("err", "expected"),
    [
        (ig.InstagramApiError("x", code=190), PublishError.token),
        (ig.InstagramApiError("x", code=10), PublishError.token),
        (ig.InstagramApiError("x", code=4), PublishError.rate_limit),
        (ig.InstagramApiError("x", code=9, subcode=2207042), PublishError.rate_limit),
        (ig.InstagramApiError("x", code=4, subcode=2207051), PublishError.blocked),
        (ig.InstagramApiError("x", code=100, subcode=2207026), PublishError.media),
        (ig.InstagramApiError("x", code=1), PublishError.unknown),
    ],
)
def test_classify_error(err, expected):
    assert pub.classify_error(err) == expected


def test_caption_limits():
    assert pub.caption_issue("ok #a @b") is None
    assert pub.caption_issue("x" * 2201)
    assert pub.caption_issue(" ".join(f"#t{i}" for i in range(31)))
    assert pub.caption_issue(" ".join(f"@u{i}" for i in range(21)))
    # E-mail não conta como menção
    assert pub.caption_issue(" ".join(f"a{i}@b.com" for i in range(25))) is None
