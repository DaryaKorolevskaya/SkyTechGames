"""Летсплеи: самый популярный летсплей игры на YouTube → расшифровка → заключение LLM.

Порядок для одной игры:
1. Поиск «<название> let's play» через YouTube Data API (100 единиц квоты) + статистика роликов.
2. Фильтр кандидатов (название игры в заголовке, признаки летсплея, без трейлеров/обзоров/
   роликов без комментариев) и сортировка по просмотрам.
3. Расшифровка самого просматриваемого ролика. Если у него нет субтитров, берём следующий.
4. Чистка текста (services/transcripts.py) и заключение LLM:
   - текст помещается в один запрос → заключение сразу;
   - не помещается → режем на куски, из каждого извлекаем заметки, по заметкам — заключение.
   Размер куска считается от лимитов модели (LLM_CONTEXT_WINDOW, LLM_MAX_REQUEST_TOKENS).
   Если провайдер всё же ответил «запрос слишком большой», кусок делится пополам.

За один обход обрабатывается LETSPLAY_GAMES_PER_RUN игр, за сутки — не больше
YOUTUBE_DAILY_SEARCH_LIMIT поисков (квота YouTube сбрасывается в полночь по тихоокеанскому времени).
"""

import logging
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import Settings
from app.core.llm import LLMClient, LLMError, LLMRequestTooLarge
from app.core.prompts import (
    LETSPLAY_NOTES_SYSTEM,
    LETSPLAY_SUMMARY_SYSTEM,
    letsplay_notes_user,
    letsplay_prompt_overhead_tokens,
    letsplay_summary_user,
)
from app.db import Game, YouTubeUsage
from app.integration.youtube import Video, YouTubeClient, YouTubeQuotaExceeded
from app.services.monitor import Monitor
from app.services.transcripts import clean_transcript, estimate_tokens, split_to_chunks

log = logging.getLogger(__name__)

_STATUS_TEXT = {
    "ok": "заключение готово",
    "not_found": "летсплей не найден",
    "no_transcript": "нет субтитров",
    "transcript_blocked": "YouTube заблокировал субтитры",
    "transcript_error": "ошибка получения субтитров",
    "llm_error": "ошибка LLM",
    "search_error": "ошибка поиска",
}

QUOTA_TZ = ZoneInfo("America/Los_Angeles")
RETRY_STATUSES = ("transcript_blocked", "transcript_error", "llm_error", "search_error")
MIN_DURATION_SEC = 15 * 60

_LETSPLAY_MARKERS = re.compile(
    r"let'?s ?play|playthrough|walkthrough|gameplay|part 1\b|episode 1\b|ep\.? ?1\b|first look|"
    r"full game|blind|прохождение|часть 1\b|летсплей|стрим|stream",
    re.IGNORECASE,
)
_EXCLUDE = re.compile(
    r"trailer|teaser|review|обзор|трейлер|no commentary|without commentary|без комментариев|"
    r"speedrun|спидран|\bmods?\b|soundtrack|\bost\b|cutscenes|all cutscenes|movie|фильм|reaction",
    re.IGNORECASE,
)
_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10"}
_STOPWORDS = {"the", "of", "a", "an", "and", "edition", "remastered", "remake", "definitive", "complete", "deluxe"}


# ---------------------------------------------------------------- выбор ролика


def _tokens(text: str) -> list[str]:
    text = text.lower().replace("’", "'")
    text = re.sub(r"(\d),(\d{3})", r"\1\2", text)  # 40,000 → 40000
    words = re.findall(r"[\w']+", text)
    return [_ROMAN.get(w, w) for w in words]


def title_matches(game_title: str, video_title: str) -> bool:
    """Название игры есть в заголовке ролика (с учётом регистра, пунктуации, римских цифр)."""
    video = set(_tokens(video_title))

    def significant(title: str) -> list[str]:
        return [t for t in _tokens(title) if t not in _STOPWORDS] or _tokens(title)

    def matches(title: str) -> bool:
        words = significant(title)
        hits = sum(1 for t in words if t in video)
        return bool(words) and (hits == len(words) if len(words) <= 2 else hits / len(words) >= 0.7)

    if matches(game_title):
        return True
    # Блогеры часто сокращают подзаголовок: «Dawn of War 4» вместо «Warhammer 40,000: Dawn of War IV».
    # Одного основного названия мало — так совпадёт любая игра серии («Warhammer 40,000: Space Marine 2»),
    # поэтому требуем ещё хотя бы одно значимое слово подзаголовка.
    parts = re.split(r"[:–—]| - ", game_title, maxsplit=1)
    if len(parts) < 2:
        return False
    main_title, subtitle = parts
    return matches(main_title) and any(t in video for t in significant(subtitle))


def rank_candidates(videos: list[Video], game_title: str, developer: str | None) -> list[Video]:
    """Летсплеи по игре, самые просматриваемые первыми."""
    official = {_norm(d) for d in (developer or "").split(",") if d.strip()} | {_norm(game_title)}
    result = [
        v
        for v in videos
        if v.duration_sec >= MIN_DURATION_SEC
        and title_matches(game_title, v.title)
        and _LETSPLAY_MARKERS.search(v.title)
        and not _EXCLUDE.search(v.title)
        and _norm(v.channel_title) not in official  # каналы разработчика и самой игры
    ]
    return sorted(result, key=lambda v: v.views, reverse=True)


def _norm(value: str) -> str:
    return " ".join(_tokens(value))


# ---------------------------------------------------------------- схемы ответа LLM


class LetsplayNotes(BaseModel):
    notes: list[str] = Field(default_factory=list)


class LetsplaySummary(BaseModel):
    summary: str = ""
    likes: list[str] = Field(default_factory=list)
    dislikes: list[str] = Field(default_factory=list)
    verdict: str = "unclear"


# ---------------------------------------------------------------- сервис


class LetsplayService:
    def __init__(self, session_factory: async_sessionmaker, yt: YouTubeClient, llm: LLMClient, settings: Settings):
        self.session_factory = session_factory
        self.yt = yt
        self.llm = llm
        self.s = settings
        self._monitor: Monitor | None = None  # монитор текущего обхода (только на время run_batch)

    @property
    def enabled(self) -> bool:
        return self.yt.enabled

    # -------------------------------------------------- бюджет токенов

    @property
    def chunk_tokens(self) -> int:
        """Сколько токенов текста можно отправить в одном запросе.

        Запрос = системный промпт + текст + ответ. Ограничен и контекстным окном модели,
        и лимитом провайдера на один запрос (у бесплатного Groq — 8000 токенов в минуту).
        Оставляем 10% запаса на неточность оценки токенов.
        """
        limit = min(self.s.llm_context_window, self.s.llm_max_request_tokens)
        available = limit - self.s.llm_max_output_tokens - letsplay_prompt_overhead_tokens()
        if available <= 500:
            raise ValueError("LLM_MAX_REQUEST_TOKENS / LLM_CONTEXT_WINDOW слишком малы для расшифровок")
        return int(available * 0.9)

    # -------------------------------------------------- пакетная обработка

    async def run_batch(self, monitor: Monitor | None = None) -> dict:
        """Обрабатывает до LETSPLAY_GAMES_PER_RUN игр, которым нужен (новый) поиск летсплея."""
        stats = {"processed": 0, "found": 0, "summarized": 0, "skipped_quota": False}
        if not self.enabled:
            return stats
        self._monitor = monitor
        try:
            games = await self._games_to_check()
            if monitor:
                monitor.stage_start("letsplays", len(games))
            for game_id in games:
                if not await self._take_search_quota():
                    stats["skipped_quota"] = True
                    log.info("Летсплеи: суточный лимит поисков YouTube исчерпан")
                    self._event("Летсплеи: суточный лимит поисков YouTube исчерпан", "warning")
                    break
                try:
                    letsplay = await self.process_game(game_id)
                except YouTubeQuotaExceeded:
                    stats["skipped_quota"] = True
                    log.warning("Летсплеи: YouTube сообщил об исчерпании квоты")
                    self._event("Летсплеи: YouTube сообщил об исчерпании квоты", "warning")
                    break
                stats["processed"] += 1
                stats["found"] += letsplay.get("video") is not None
                stats["summarized"] += letsplay.get("status") == "ok"
                if monitor:
                    monitor.count(f"letsplay_{letsplay['status']}")
                    failed = letsplay["status"] in ("llm_error", "transcript_error", "search_error")
                    monitor.stage_advance(
                        "letsplays", monitor.run.stages["letsplays"].current or str(game_id), ok=not failed, error=letsplay["status"]
                    )
            if monitor:
                if stats["skipped_quota"]:  # квота кончилась — остальные игры перенесены, а не провалены
                    stage = monitor.run.stages["letsplays"]
                    stage.total = stage.done
                monitor.stage_finish("letsplays")
        finally:
            self._monitor = None
        log.info("Летсплеи: %s", stats)
        return stats

    def _step(self, detail: str | None, current: str | None = None) -> None:
        if self._monitor:
            if current is not None:
                self._monitor.stage_current("letsplays", current, detail)
            else:
                self._monitor.stage_detail("letsplays", detail)

    def _event(self, text: str, level: str = "info") -> None:
        if self._monitor:
            self._monitor.event(text, level)

    async def _games_to_check(self) -> list[int]:
        now = datetime.now(timezone.utc)
        stale = now - timedelta(days=self.s.letsplay_recheck_days)
        retry = now - timedelta(days=1)
        async with self.session_factory() as session:
            rows = await session.scalars(
                select(Game.id)
                .where(
                    or_(
                        Game.letsplay_checked_at.is_(None),
                        Game.letsplay_checked_at < stale,
                        and_(Game.letsplay_checked_at < retry, Game.letsplay["status"].astext.in_(RETRY_STATUSES)),
                    )
                )
                .order_by(
                    Game.letsplay_checked_at.asc().nulls_first(),
                    Game.max_metascore.desc().nulls_last(),
                    Game.release_date.desc().nulls_last(),
                )
                .limit(self.s.letsplay_games_per_run)
            )
            return list(rows)

    async def _take_search_quota(self) -> bool:
        """Учёт поисков за сутки по времени квоты YouTube. True — поиск можно делать."""
        day = datetime.now(QUOTA_TZ).date()
        async with self.session_factory() as session:
            usage = await session.get(YouTubeUsage, day) or YouTubeUsage(day=day, searches=0)
            if usage.searches >= self.s.youtube_daily_search_limit:
                return False
            usage.searches += 1
            session.add(usage)
            await session.commit()
            return True

    # -------------------------------------------------- одна игра

    async def process_game(self, game_id: int) -> dict:
        async with self.session_factory() as session:
            game = await session.get(Game, game_id)
            title, developer, release = game.title, game.developer, game.release_date
            previous = game.letsplay or {}

        self._step("поиск на YouTube", current=title)
        letsplay = await self._find_and_summarize(title, developer, release, previous)

        async with self.session_factory() as session:
            game = await session.get(Game, game_id)
            game.letsplay = letsplay
            game.letsplay_checked_at = datetime.now(timezone.utc)
            await session.commit()
        log.info("Летсплей %s: %s", title, letsplay["status"])
        self._event(f"Летсплей «{title}»: {_STATUS_TEXT.get(letsplay['status'], letsplay['status'])}",
                    "info" if letsplay["status"] in ("ok", "not_found") else "warning")
        return letsplay

    async def _find_and_summarize(self, title: str, developer: str | None, release, previous: dict) -> dict:
        published_after = release - timedelta(days=30) if release else None
        try:
            ids = await self.yt.search(f"{title} let's play", published_after)
            candidates = rank_candidates(await self.yt.videos(ids), title, developer)
        except YouTubeQuotaExceeded:
            raise
        except Exception as e:  # сеть, формат ответа и т.п.
            return {"status": "search_error", "video": None, "summary": None, "error": str(e)[:300]}

        if not candidates:
            return {"status": "not_found", "video": None, "summary": None}

        # Тот же ролик, что и в прошлый раз, и заключение уже есть — обновляем только статистику.
        prev_video = previous.get("video") or {}
        if previous.get("status") == "ok" and prev_video.get("id") == candidates[0].id:
            return {**previous, "video": _video_dict(candidates[0])}

        blocked = failed = False
        for video in candidates[: self.s.letsplay_candidates_for_transcript]:
            self._step(f"расшифровка: «{video.title[:60]}»")
            try:
                transcript = await self.yt.transcript(video.id, [video.audio_language or "", "en", "ru"])
            except Exception as e:  # библиотека неофициальная — страхуемся от любых сбоев
                log.warning("Ошибка получения субтитров %s: %s", video.id, e)
                failed = True
                continue
            if transcript.status == "blocked":
                blocked = True
                break  # блокировка по IP — другие ролики тоже не отдадут
            if transcript.status != "ok":
                failed |= transcript.status == "error"  # временный сбой — повторим завтра
                continue

            text = clean_transcript(transcript.segments, self.s.letsplay_transcript_max_minutes)
            info = {
                "language": transcript.language,
                "is_generated": transcript.is_generated,
                "minutes": round(min(transcript.segments[-1][0] / 60, self.s.letsplay_transcript_max_minutes))
                if transcript.segments
                else 0,
            }
            if estimate_tokens(text) < 50:
                continue  # почти пустая расшифровка (например, без речи)
            self._step("LLM: заключение")
            try:
                summary, chunks = await self.summarize(title, video, text)
            except LLMError as e:
                return {
                    "status": "llm_error",
                    "video": _video_dict(video),
                    "summary": None,
                    "transcript": info,
                    "error": str(e)[:300],
                }
            return {
                "status": "ok",
                "video": _video_dict(video),
                "summary": summary.model_dump(),
                "transcript": {**info, "chunks": chunks},
            }

        # Ни у одного из первых роликов нет расшифровки — показываем самый популярный без заключения.
        return {
            "status": "transcript_blocked" if blocked else "transcript_error" if failed else "no_transcript",
            "video": _video_dict(candidates[0]),
            "summary": None,
        }

    # -------------------------------------------------- заключение по расшифровке

    async def summarize(self, game_title: str, video: Video, text: str) -> tuple[LetsplaySummary, int]:
        """Заключение по расшифровке. Возвращает заключение и число частей, на которые резали текст."""
        budget = self.chunk_tokens
        if estimate_tokens(text) <= budget:
            try:
                return await self._final(game_title, video, text, from_notes=False), 1
            except LLMRequestTooLarge:
                log.info("Расшифровка не поместилась целиком, режем на части")
                budget //= 2

        chunks = _limit_chunks(split_to_chunks(text, budget), self.s.letsplay_max_chunks)
        notes: list[str] = []
        for i, chunk in enumerate(chunks, 1):
            self._step(f"LLM: заметки, часть {i} из {len(chunks)}")
            notes += await self._notes(game_title, video, chunk, i, len(chunks))
        if not notes:
            return LetsplaySummary(summary="Блогер почти не высказывает мнений об игре.", verdict="unclear"), len(chunks)
        self._step("LLM: итоговое заключение")
        return await self._final(game_title, video, _fit_notes(notes, budget), from_notes=True), len(chunks)

    async def _notes(self, game_title: str, video: Video, chunk: str, part: int, total: int, depth: int = 0) -> list[str]:
        user = letsplay_notes_user(game_title, video.title, video.channel_title, chunk, part, total)
        try:
            res = await self.llm.complete_json(
                LETSPLAY_NOTES_SYSTEM, user, LetsplayNotes, max_tokens=self.s.llm_max_output_tokens
            )
            return [n.strip() for n in res.notes if n.strip()]
        except LLMRequestTooLarge:
            if depth >= 3:
                raise
            halves = split_to_chunks(chunk, max(estimate_tokens(chunk) // 2, 200))
            notes: list[str] = []
            for half in halves:
                notes += await self._notes(game_title, video, half, part, total, depth + 1)
            return notes

    async def _final(self, game_title: str, video: Video, text: str, from_notes: bool) -> LetsplaySummary:
        user = letsplay_summary_user(game_title, video.title, video.channel_title, text, from_notes)
        res = await self.llm.complete_json(
            LETSPLAY_SUMMARY_SYSTEM, user, LetsplaySummary, max_tokens=self.s.llm_max_output_tokens
        )
        if res.verdict not in ("positive", "mixed", "negative", "unclear"):
            res.verdict = "unclear"
        return res


def _video_dict(v: Video) -> dict:
    return {
        "id": v.id,
        "url": v.url,
        "embed_url": v.embed_url,
        "title": v.title,
        "channel": v.channel_title,
        "views": v.views,
        "duration_sec": v.duration_sec,
        "published_at": v.published_at,
    }


def _limit_chunks(chunks: list[str], limit: int) -> list[str]:
    """Если частей слишком много — берём равномерно по всему ролику (начало и конец сохраняются)."""
    if len(chunks) <= limit:
        return chunks
    step = (len(chunks) - 1) / (limit - 1) if limit > 1 else 0
    return [chunks[round(i * step)] for i in range(limit)]


def _fit_notes(notes: list[str], budget_tokens: int) -> str:
    """Заметки для итогового запроса; если их слишком много — прореживаем равномерно."""
    lines = [f"- {n}" for n in notes]
    while len(lines) > 1 and estimate_tokens("\n".join(lines)) > budget_tokens:
        lines = lines[::2]
    return "\n".join(lines)
