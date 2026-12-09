"""Ежечасный обход Metacritic: выбор 20 игр, сбор данных, резюме, похожие игры.

Правила выбора:
1. Каждый новый день (МСК) начинаем с раздела New Releases на /game/.
2. Когда New Releases исчерпан, идём по /browse/game/all/all/all-time/new/ страница за страницей.
3. Берём только игры, которые сегодня ещё не обрабатывали (games.last_crawled_at < начало дня).
Прогресс дня (этап, номер страницы) хранится в crawl_state, поэтому рестарт ничего не ломает.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.core.llm import LLMError
from app.db import CrawlState, Game, GamePlatform
from app.integration.metacritic import GameDetails, MetacriticClient
from app.services.letsplays import LetsplayService
from app.services.similarity import build_features, update_similar
from app.services.summaries import Summarizer, reviews_hash

log = logging.getLogger(__name__)

STAGE_NEW_RELEASES = "new_releases"
STAGE_BROWSE = "browse"


@dataclass
class CrawlResult:
    started_at: datetime
    finished_at: datetime | None = None
    picked: list[str] = field(default_factory=list)
    processed: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    letsplays: dict | None = None


class Crawler:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        mc: MetacriticClient,
        summarizer: Summarizer,
        settings: Settings,
        letsplays: LetsplayService | None = None,
    ):
        self.session_factory = session_factory
        self.mc = mc
        self.summarizer = summarizer
        self.settings = settings
        self.letsplays = letsplays
        self.tz = ZoneInfo(settings.timezone)
        self._lock = asyncio.Lock()  # один обход одновременно (планировщик + ручной запуск)
        self.last_result: CrawlResult | None = None

    @property
    def is_running(self) -> bool:
        return self._lock.locked()

    async def run(self) -> CrawlResult | None:
        if self._lock.locked():
            log.info("Обход уже идёт, пропускаем запуск")
            return None
        async with self._lock:
            result = CrawlResult(started_at=datetime.now(self.tz))
            self.last_result = result
            try:
                result.picked = await self._pick_slugs()
                log.info("Обход: выбрано %d игр", len(result.picked))
                for slug in result.picked:
                    try:
                        await self._process_game(slug)
                        result.processed.append(slug)
                    except Exception as e:  # одна игра не должна ронять весь обход
                        log.exception("Ошибка обработки %s", slug)
                        result.failed[slug] = str(e)[:500]
            except Exception as e:
                log.exception("Обход прерван")
                result.error = str(e)[:500]
            # Летсплеи — отдельным шагом: несколько игр за обход, в пределах квоты YouTube.
            if self.letsplays and self.letsplays.enabled:
                try:
                    result.letsplays = await self.letsplays.run_batch()
                except Exception:
                    log.exception("Ошибка обработки летсплеев")
            result.finished_at = datetime.now(self.tz)
            log.info("Обход завершён: ок %d, ошибок %d", len(result.processed), len(result.failed))
            return result

    # ------------------------------------------------------------ выбор игр

    def _day_start(self) -> datetime:
        return datetime.combine(datetime.now(self.tz).date(), time.min, tzinfo=self.tz)

    async def _pick_slugs(self) -> list[str]:
        batch = self.settings.crawl_batch_size
        day_start = self._day_start()

        async with self.session_factory() as session:
            state = await session.get(CrawlState, day_start.date())
            if state is None:
                state = CrawlState(day=day_start.date(), stage=STAGE_NEW_RELEASES, browse_page=1)
                session.add(state)

            done_today = set(
                (await session.scalars(select(Game.slug).where(Game.last_crawled_at >= day_start))).all()
            )
            picked: list[str] = []

            def take(slugs: list[str]) -> bool:
                """Добавляет новые слаги. True — если источник исчерпан (взяли всё, что осталось)."""
                fresh = [s for s in slugs if s not in done_today and s not in picked]
                need = batch - len(picked)
                picked.extend(fresh[:need])
                return len(fresh) <= need

            if state.stage == STAGE_NEW_RELEASES:
                if take(await self.mc.get_new_releases()):
                    state.stage = STAGE_BROWSE

            pages = 0
            while (
                state.stage == STAGE_BROWSE
                and len(picked) < batch
                and pages < self.settings.crawl_max_browse_pages_per_run
            ):
                slugs = await self.mc.get_browse_page(state.browse_page)
                pages += 1
                if not slugs:
                    break
                if take(slugs):
                    state.browse_page += 1  # страница разобрана полностью — в следующий раз берём следующую
                else:
                    break

            await session.commit()
            return picked

    # ------------------------------------------------------------ обработка игры

    async def _process_game(self, slug: str) -> None:
        details = await self.mc.get_game(slug)
        reviews = await self.mc.get_reviews(slug, self.settings.reviews_per_sentiment)
        new_hash = reviews_hash(reviews)

        async with self.session_factory() as session:
            game = await session.scalar(select(Game).where(Game.slug == details.slug))
            if game is None:
                game = Game(slug=details.slug, title=details.title, similar=[], tags=[])
                session.add(game)
            self._apply_details(game, details)

            needs_summary = game.reviews_hash != new_hash or game.summaries_updated_at is None
            if needs_summary:
                try:
                    analysis = await self.summarizer.analyze(details, reviews)
                    game.critic_summary = analysis.critic.model_dump() if analysis.critic else None
                    game.user_summary = analysis.user.model_dump() if analysis.user else None
                    game.tags = analysis.tags
                    game.reviews_hash = new_hash
                    game.summaries_updated_at = datetime.now(self.tz)
                except LLMError as e:
                    # данные игры сохраняем, резюме попробуем в следующий раз
                    log.warning("Не удалось получить резюме для %s: %s", slug, e)
                except Exception:
                    log.exception("Не удалось получить резюме для %s", slug)

            game.features = build_features(game.genres, game.tags or [])
            game.last_crawled_at = datetime.now(self.tz)
            await session.flush()

            await update_similar(session, game, self.settings.similar_games_limit)
            await session.commit()
        log.info("Обработана игра %s", slug)

    @staticmethod
    def _apply_details(game: Game, d: GameDetails) -> None:
        game.title = d.title
        game.description = d.description
        game.developer = d.developer
        game.release_date = d.release_date
        game.cover_url = d.cover_url
        game.video_url = d.video_url
        game.genres = d.genres

        existing = {p.platform_slug: p for p in game.platforms}
        game.platforms = [
            _upsert_platform(existing.get(p.slug), p.slug, p.name, p.metascore, p.userscore) for p in d.platforms
        ]
        scores = [p.metascore for p in d.platforms if p.metascore is not None]
        game.max_metascore = max(scores) if scores else None


def _upsert_platform(row: GamePlatform | None, slug: str, name: str, metascore, userscore) -> GamePlatform:
    row = row or GamePlatform(platform_slug=slug)
    row.platform = name
    row.metascore = metascore
    row.userscore = userscore
    return row
