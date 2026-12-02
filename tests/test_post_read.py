import uuid
from datetime import UTC, datetime

from app.models import Comment, Post, PostFormat, PostStatus, User, UserType
from app.schemas import PostRead


def test_post_comments_include_author_summary():
    now = datetime.now(UTC)
    author = User(
        id=uuid.uuid4(),
        name="Agência X",
        email="segredo@example.com",
        type=UserType.agency,
        avatar=None,
    )
    post = Post(
        id=uuid.uuid4(),
        title="Post",
        content="Texto",
        format=PostFormat.feed,
        status=PostStatus.review,
        version=1,
        publish_attempts=0,
        created_at=now,
        updated_at=now,
    )
    post.medias = []
    post.client = None
    post.writer = None
    post.cover_media = None
    comment = Comment(
        id=uuid.uuid4(), post_id=post.id, author_id=author.id, content="Ajustei a foto"
    )
    comment.author = author
    comment.created_at = now
    post.comments = [comment]

    read = PostRead.model_validate(post)
    assert read.comments[0].content == "Ajustei a foto"
    assert read.comments[0].author.name == "Agência X"
    # Resumo público: sem e-mail
    assert "email" not in read.comments[0].author.model_dump()
