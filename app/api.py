"""JSON API для веб-интерфейса: каталог игр, ручной запуск обхода и мониторинг."""

import asyncio
import secrets
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import Game
from app.services import catalog, monitor
from app.services.catalog import SortBy

router = APIRouter(prefix="/api")


async def get_session(request: Request):
    async with request.app.state.session_factory() as session:
        yield session


# ---------------------------------------------------------------- схемы ответа


class PlatformOut(BaseModel):
    slug: str
    name: str
    metascore: int | None
    userscore: float | None


class GameShortOut(BaseModel):
    slug: str
    title: str
    cover_url: str | None
    developer: str | None
    release_date: date | None
    genres: list[str]
    platforms: list[PlatformOut]


class SimilarOut(BaseModel):
    slug: str
    title: str
    cover_url: str | None
    score: float


class GameOut(GameShortOut):
    description: str | None
    video_url: str | None
    tags: list[str]
    critic_summary: dict | None
    user_summary: dict | None
    summaries_updated_at: datetime | None
    last_crawled_at: datetime | None
    letsplay: dict | None = None
    letsplay_checked_at: datetime | None = None
    similar: list[SimilarOut]


class GamesPageOut(BaseModel):
    items: list[GameShortOut]
    total: int
    page: int
    per_page: int


def _short(g: Game) -> dict:
    return dict(
        slug=g.slug,
        title=g.title,
        cover_url=g.cover_url,
        developer=g.developer,
        release_date=g.release_date,
        genres=g.genres or [],
        platforms=[
            PlatformOut(slug=p.platform_slug, name=p.platform, metascore=p.metascore, userscore=p.userscore)
            for p in sorted(g.platforms, key=lambda p: p.platform)
        ],
    )


# ---------------------------------------------------------------- игры


@router.get("/games", response_model=GamesPageOut)
async def games(
    q: str | None = Query(None, description="Поиск по названию"),
    platform: str | None = Query(None, description="Слаг платформы, например playstation-5"),
    sort: SortBy = SortBy.metascore,
    order: str = Query("desc", pattern="^(asc|desc)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(24, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
):
    res = await catalog.list_games(session, q, platform, sort, order == "desc", page, per_page)
    return GamesPageOut(items=[GameShortOut(**_short(g)) for g in res.items], total=res.total, page=page, per_page=per_page)


def build_game_out(g: Game, similar: list[Game]) -> GameOut:
    """Полная карточка игры. Используется и API, и статическим экспортом."""
    scores = {x["id"]: x["score"] for x in g.similar or []}
    return GameOut(
        **_short(g),
        description=g.description,
        video_url=g.video_url,
        tags=g.tags or [],
        critic_summary=g.critic_summary,
        user_summary=g.user_summary,
        summaries_updated_at=g.summaries_updated_at,
        last_crawled_at=g.last_crawled_at,
        # внутренние подробности ошибок наружу не отдаём
        letsplay={k: v for k, v in g.letsplay.items() if k != "error"} if g.letsplay else None,
        letsplay_checked_at=g.letsplay_checked_at,
        similar=[SimilarOut(slug=s.slug, title=s.title, cover_url=s.cover_url, score=scores[s.id]) for s in similar],
    )


@router.get("/games/{slug}", response_model=GameOut)
async def game(slug: str, session: AsyncSession = Depends(get_session)):
    g, similar = await catalog.get_game(session, slug)
    if g is None:
        raise HTTPException(404, "Игра не найдена")
    return build_game_out(g, similar)


@router.get("/platforms")
async def platforms(session: AsyncSession = Depends(get_session)):
    return await catalog.list_platforms(session)


# ---------------------------------------------------------------- обход


@router.post("/crawl/run", status_code=202)
async def crawl_run(request: Request, x_admin_token: str | None = Header(None)):
    token = get_settings().admin_token
    if token and not secrets.compare_digest(x_admin_token or "", token):
        raise HTTPException(403, "Нужен заголовок X-Admin-Token")
    crawler = request.app.state.crawler
    if crawler.is_running:
        raise HTTPException(409, "Обход уже выполняется")
    request.app.state.background.add(task := asyncio.create_task(crawler.run("manual")))
    task.add_done_callback(request.app.state.background.discard)
    return {"status": "started"}


# ---------------------------------------------------------------- мониторинг


@router.get("/monitor")
async def monitor_state(request: Request, session: AsyncSession = Depends(get_session)):
    """Живое состояние обхода, расписание, лимиты и история запусков — для страницы мониторинга."""
    settings = get_settings()
    scheduler = getattr(request.app.state, "scheduler", None)
    job = scheduler.get_job("crawl") if scheduler and scheduler.running else None
    return {
        "live": request.app.state.monitor.snapshot(),
        "schedule": {
            "enabled": job is not None,
            "interval_minutes": settings.crawl_interval_minutes,
            "next_run_at": job.next_run_time if job else None,
        },
        **await monitor_data(session),
    }


async def monitor_data(session: AsyncSession) -> dict:
    """Данные мониторинга из БД. Общие для API и статической выгрузки (GitHub Pages)."""
    settings = get_settings()
    tz = ZoneInfo(settings.timezone)
    day_start = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz)
    return {
        "coverage": await monitor.coverage(session, day_start),
        "youtube_quota": await monitor.youtube_quota(session, settings.youtube_daily_search_limit),
        "runs": await monitor.history(session),
    }

