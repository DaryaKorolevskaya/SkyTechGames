"""Ежечасный обход Metacritic: выбор 20 игр, сбор данных, резюме, похожие игры.

Правила выбора:
1. Каждый новый день (МСК) начинаем с раздела New Releases на /game/.
2. Когда New Releases исчерпан, идём по /browse/game/all/all/all-time/new/ страница за страницей.
3. Берём только игры, которые сегодня ещё не обрабатывали (games.last_crawled_at < начало дня).
Прогресс дня (этап, номер страницы) хранится в crawl_state, поэтому рестарт ничего не ломает.
"""

import asyncio
import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import Settings
from app.core.llm import LLMError, get_llm_client
from app.db import CrawlState, Game, GamePlatform
from app.integration.metacritic import GameDetails, MetacriticClient
from app.integration.youtube import YouTubeClient
from app.services.letsplays import LetsplayService
from app.services.monitor import Monitor, save_run
from app.services.similarity import build_features, update_similar
from app.services.summaries import Summarizer, reviews_hash

log = logging.getLogger(__name__)

STAGE_NEW_RELEASES = "new_releases"
STAGE_BROWSE = "browse"

_OUTCOME_TEXT = {
    "updated": "обработана, резюме отзывов обновлено",
    "unchanged": "обработана, новых отзывов нет",
    "failed": "обработана, но резюме получить не удалось",
}


class Crawler:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        mc: MetacriticClient,
        summarizer: Summarizer,
        settings: Settings,
        letsplays: LetsplayService | None = None,
        monitor: Monitor | None = None,
    ):
        self.session_factory = session_factory
        self.mc = mc
        self.summarizer = summarizer
        self.settings = settings
        self.letsplays = letsplays
        self.monitor = monitor or Monitor()
        self.tz = ZoneInfo(settings.timezone)
        self._lock = asyncio.Lock()  # один обход одновременно (планировщик + ручной запуск)

    @property
    def is_running(self) -> bool:
        return self._lock.locked()

    async def aclose(self) -> None:
        clients = [self.mc, self.summarizer.llm] + ([self.letsplays.yt] if self.letsplays else [])
        # закрываем все клиенты, даже если какой-то упал при закрытии
        for res in await asyncio.gather(*(c.aclose() for c in clients), return_exceptions=True):
            if isinstance(res, Exception):
                log.warning("Ошибка при закрытии клиента: %s", res)

    async def run(self, trigger: str = "schedule") -> dict | None:
        """Один обход. trigger — кто запустил (schedule | manual | startup | actions).
        Возвращает итоги (как в crawl_runs.stats) или None, если обход уже идёт."""
        if self._lock.locked():
            log.info("Обход уже идёт, пропускаем запуск")
            return None
        async with self._lock:
            mon = self.monitor
            mon.start(trigger)
            error = None
            try:
                mon.stage_start("pick", 1)
                picked = await self._pick_slugs()
                mon.stage_advance("pick", "выбор игр")
                mon.stage_finish("pick")
                mon.event(f"Выбрано игр: {len(picked)}")

                mon.stage_start("games", len(picked))
                for slug in picked:
                    mon.stage_current("games", slug, "Metacritic: карточка и отзывы")
                    try:
                        outcome = await self._process_game(slug)
                    except Exception as e:  # одна игра не должна ронять весь обход
                        log.exception("Ошибка обработки %s", slug)
                        mon.stage_advance("games", slug, ok=False, error=str(e))
                        continue
                    mon.count(f"summaries_{outcome}")
                    mon.stage_advance("games", slug)
                    mon.event(f"{slug}: {_OUTCOME_TEXT[outcome]}", "warning" if outcome == "failed" else "info")
                mon.stage_finish("games")
            except Exception as e:
                log.exception("Обход прерван")
                error = str(e)
                mon.event(f"Обход прерван: {type(e).__name__}", "error")
            # Летсплеи — отдельным шагом: несколько игр за обход, в пределах квоты YouTube.
            if self.letsplays and self.letsplays.enabled:
                try:
                    await self.letsplays.run_batch(mon)
                except Exception as e:
                    log.exception("Ошибка обработки летсплеев")
                    mon.stage_finish("letsplays", "error")
                    mon.event(f"Летсплеи: ошибка — {type(e).__name__}", "error")
            summary = mon.finish(error)
            try:
                async with self.session_factory() as session:
                    await save_run(session, mon)
            except Exception:
                log.exception("Не удалось сохранить итоги обхода")
            log.info("Обход завершён (%s): %s", mon.run.status, summary["stages"])
            return summary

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

    async def _process_game(self, slug: str) -> str:
        """Обрабатывает игру. Возвращает, что стало с резюме отзывов: updated | unchanged | failed."""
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
            outcome = "unchanged"
            if needs_summary:
                self.monitor.stage_detail("games", "LLM: резюме отзывов")
                outcome = "failed"
                try:
                    analysis = await self.summarizer.analyze(details, reviews)
                    game.critic_summary = analysis.critic.model_dump() if analysis.critic else None
                    game.user_summary = analysis.user.model_dump() if analysis.user else None
                    game.tags = analysis.tags
                    game.reviews_hash = new_hash
                    game.summaries_updated_at = datetime.now(self.tz)
                    outcome = "updated"
                except LLMError as e:
                    # данные игры сохраняем, резюме попробуем в следующий раз
                    log.warning("Не удалось получить резюме для %s: %s", slug, e)
                except Exception:
                    log.exception("Не удалось получить резюме для %s", slug)

            game.features = build_features(game.genres, game.tags or [])
            game.last_crawled_at = datetime.now(self.tz)
            await session.flush()

            self.monitor.stage_detail("games", "похожие игры")
            await update_similar(session, game, self.settings.similar_games_limit)
            await session.commit()
        log.info("Обработана игра %s", slug)
        return outcome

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


def build_crawler(settings: Settings, session_factory: async_sessionmaker) -> Crawler:
    """Собирает обход со всеми клиентами. Общая точка для веб-сервиса (main.py) и run_once.py."""
    mc = MetacriticClient(
        settings.mc_base_url,
        settings.mc_user_agent,
        settings.mc_request_delay_sec,
        settings.mc_timeout_sec,
        settings.mc_max_retries,
    )
    llm = get_llm_client(settings)
    yt = YouTubeClient(settings.youtube_api_key, transcript_proxy=settings.youtube_transcript_proxy or None)
    if not yt.enabled:
        log.warning("YOUTUBE_API_KEY не задан — летсплеи искаться не будут")
    if not settings.llm_api_key:
        log.warning("LLM_API_KEY не задан — резюме отзывов генерироваться не будут")
    return Crawler(
        session_factory,
        mc,
        Summarizer(llm, settings.llm_max_review_chars),
        settings,
        LetsplayService(session_factory, yt, llm, settings),
        Monitor({"metacritic": mc.stats, "llm": llm.stats, "youtube": yt.stats}),
    )

