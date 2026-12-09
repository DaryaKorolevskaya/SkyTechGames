"""Подключение к PostgreSQL и ORM-модели."""

from datetime import date, datetime

from sqlalchemy import (
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Game(Base):
    __tablename__ = "games"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(255), unique=True)
    title: Mapped[str] = mapped_column(String(500))
    cover_url: Mapped[str | None] = mapped_column(String(1000))
    description: Mapped[str | None] = mapped_column(Text)
    developer: Mapped[str | None] = mapped_column(String(500))
    release_date: Mapped[date | None] = mapped_column(Date)
    video_url: Mapped[str | None] = mapped_column(String(1000))  # embed-плеер (iframe)

    genres: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)  # от LLM
    # Нормализованные жанры + теги, по ним ищем похожие игры (GIN-индекс).
    features: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)

    # {"likes": [...], "dislikes": [...], "summary": "..."}
    critic_summary: Mapped[dict | None] = mapped_column(JSONB)
    user_summary: Mapped[dict | None] = mapped_column(JSONB)
    reviews_hash: Mapped[str | None] = mapped_column(String(64))
    summaries_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # [{"id": 12, "score": 0.73}, ...] — топ похожих игр, по убыванию score
    similar: Mapped[list[dict]] = mapped_column(JSONB, default=list)

    # Самый популярный летсплей на YouTube и заключение по нему:
    # {"status", "video": {...}, "summary": {"summary", "likes", "dislikes", "verdict"}, "transcript": {...}}
    letsplay: Mapped[dict | None] = mapped_column(JSONB)
    letsplay_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    max_metascore: Mapped[int | None] = mapped_column(Integer)  # для сортировки списка
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    platforms: Mapped[list["GamePlatform"]] = relationship(
        back_populates="game", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (
        Index("ix_games_title_trgm", "title", postgresql_using="gin", postgresql_ops={"title": "gin_trgm_ops"}),
        Index("ix_games_features", "features", postgresql_using="gin"),
        Index("ix_games_last_crawled_at", "last_crawled_at"),
    )


class GamePlatform(Base):
    __tablename__ = "game_platforms"

    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), primary_key=True)
    platform_slug: Mapped[str] = mapped_column(String(100), primary_key=True)  # "playstation-5"
    platform: Mapped[str] = mapped_column(String(100))  # "PlayStation 5"
    metascore: Mapped[int | None] = mapped_column(Integer)
    userscore: Mapped[float | None] = mapped_column(Float)

    game: Mapped[Game] = relationship(back_populates="platforms")


class CrawlState(Base):
    """Прогресс обхода за конкретный день (по МСК)."""

    __tablename__ = "crawl_state"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    stage: Mapped[str] = mapped_column(String(20))  # new_releases | browse
    browse_page: Mapped[int] = mapped_column(Integer, default=1)


class YouTubeUsage(Base):
    """Сколько поисков YouTube сделано за сутки (сутки квоты — по тихоокеанскому времени)."""

    __tablename__ = "youtube_usage"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    searches: Mapped[int] = mapped_column(Integer, default=0)


class CrawlRun(Base):
    """Итоги одного обхода — для истории и графиков на странице мониторинга."""

    __tablename__ = "crawl_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trigger: Mapped[str] = mapped_column(String(20))  # schedule | manual | startup | actions
    status: Mapped[str] = mapped_column(String(20))  # ok | partial | error
    error: Mapped[str | None] = mapped_column(Text)
    # {"stages": {...}, "counters": {...}, "sources": {"llm": {...}, ...}, "failed_items": {...}}
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)


# create_all не добавляет колонки в существующие таблицы. Пока нет Alembic,
# новые колонки добавляются здесь идемпотентно.
_ADD_COLUMNS = [
    "ALTER TABLE games ADD COLUMN IF NOT EXISTS letsplay JSONB",
    "ALTER TABLE games ADD COLUMN IF NOT EXISTS letsplay_checked_at TIMESTAMPTZ",
]


def make_engine(database_url: str) -> AsyncEngine:
    return create_async_engine(database_url, pool_pre_ping=True)


def make_session_factory(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)


async def init_db(engine: AsyncEngine) -> None:
    """Создаёт расширения и таблицы. Для прототипа без миграций (Alembic — позже)."""
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.create_all)
        for statement in _ADD_COLUMNS:
            await conn.execute(text(statement))
