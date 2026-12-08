"""Чтение каталога для веб-интерфейса: список с фильтром/поиском/сортировкой, карточка, платформы."""

from dataclasses import dataclass
from enum import Enum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Game, GamePlatform


class SortBy(str, Enum):
    metascore = "metascore"
    userscore = "userscore"
    release_date = "release_date"
    title = "title"


@dataclass
class GamesPage:
    items: list[Game]
    total: int
    page: int
    per_page: int


async def list_games(
    session: AsyncSession,
    q: str | None = None,
    platform: str | None = None,
    sort: SortBy = SortBy.metascore,
    desc: bool = True,
    page: int = 1,
    per_page: int = 24,
) -> GamesPage:
    # Оценки по платформам: при фильтре — по выбранной платформе, иначе лучшая из всех.
    scores = select(
        GamePlatform.game_id,
        func.max(GamePlatform.metascore).label("metascore"),
        func.max(GamePlatform.userscore).label("userscore"),
    )
    if platform:
        scores = scores.where(GamePlatform.platform_slug == platform)
    scores = scores.group_by(GamePlatform.game_id).subquery()

    join_kind = {"isouter": not platform}  # с фильтром — только игры на этой платформе
    stmt = select(Game).join(scores, scores.c.game_id == Game.id, **join_kind)
    count_stmt = select(func.count()).select_from(Game).join(scores, scores.c.game_id == Game.id, **join_kind)

    if q:
        cond = Game.title.ilike(f"%{q.strip()}%")
        stmt, count_stmt = stmt.where(cond), count_stmt.where(cond)

    column = {
        SortBy.metascore: scores.c.metascore,
        SortBy.userscore: scores.c.userscore,
        SortBy.release_date: Game.release_date,
        SortBy.title: func.lower(Game.title),
    }[sort]
    order = column.desc().nulls_last() if desc else column.asc().nulls_last()
    stmt = stmt.order_by(order, Game.id).offset((page - 1) * per_page).limit(per_page)

    items = (await session.scalars(stmt)).all()
    total = await session.scalar(count_stmt) or 0
    return GamesPage(items=list(items), total=total, page=page, per_page=per_page)


async def get_game(session: AsyncSession, slug: str) -> tuple[Game | None, list[Game]]:
    """Игра + похожие игры (в порядке убывания похожести)."""
    game = await session.scalar(select(Game).where(Game.slug == slug))
    if game is None:
        return None, []
    ids = [x["id"] for x in game.similar or []]
    if not ids:
        return game, []
    by_id = {g.id: g for g in (await session.scalars(select(Game).where(Game.id.in_(ids)))).all()}
    return game, [by_id[i] for i in ids if i in by_id]


async def list_platforms(session: AsyncSession) -> list[dict]:
    rows = await session.execute(
        select(GamePlatform.platform_slug, GamePlatform.platform, func.count().label("games"))
        .group_by(GamePlatform.platform_slug, GamePlatform.platform)
        .order_by(func.count().desc())
    )
    return [{"slug": r.platform_slug, "name": r.platform, "games": r.games} for r in rows]
