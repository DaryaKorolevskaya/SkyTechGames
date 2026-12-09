"""YouTube: поиск роликов (официальный YouTube Data API v3) и расшифровка (youtube-transcript-api).

Квота Data API — 10 000 единиц в сутки: search.list стоит 100 единиц, videos.list — 1.
Учёт расхода ведёт сервис летсплеев (services/letsplays.py).
"""

import asyncio
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

import httpx
from youtube_transcript_api import (
    AgeRestricted,
    CouldNotRetrieveTranscript,
    IpBlocked,
    NoTranscriptFound,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
    YouTubeTranscriptApi,
)
from youtube_transcript_api.proxies import GenericProxyConfig

log = logging.getLogger(__name__)

API_URL = "https://www.googleapis.com/youtube/v3"

# YouTube случайно отвечает на часть анонимных запросов проверкой «Sign in to confirm you're not a bot»
# (библиотека поднимает RequestBlocked / IpBlocked). Локально так отклоняется около трети запросов,
# повтор через несколько секунд обычно проходит. Если блок держится все попытки — значит, IP заблокирован.
TRANSCRIPT_ATTEMPTS = 5
TRANSCRIPT_RETRY_DELAY_SEC = 2.0  # 2, 4, 8, 16 с


class YouTubeError(Exception):
    pass


class YouTubeQuotaExceeded(YouTubeError):
    pass


@dataclass
class Video:
    id: str
    title: str
    channel_title: str
    published_at: str | None
    duration_sec: int
    views: int
    audio_language: str | None = None

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"

    @property
    def embed_url(self) -> str:
        return f"https://www.youtube-nocookie.com/embed/{self.id}"


@dataclass
class Transcript:
    status: str  # ok | missing | blocked | error
    language: str | None = None
    is_generated: bool | None = None
    segments: list[tuple[float, str]] = field(default_factory=list)  # (секунда начала, текст)
    error: str | None = None


_DURATION_RE = re.compile(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")


def parse_duration(value: str | None) -> int:
    """ISO 8601 (PT1H2M3S) → секунды."""
    m = _DURATION_RE.fullmatch(value or "")
    if not m:
        return 0
    d, h, mnt, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mnt * 60 + s


def parse_videos(payload: dict) -> list[Video]:
    videos = []
    for it in payload.get("items") or []:
        sn, st, cd = it.get("snippet") or {}, it.get("statistics") or {}, it.get("contentDetails") or {}
        videos.append(
            Video(
                id=it["id"],
                title=sn.get("title") or "",
                channel_title=sn.get("channelTitle") or "",
                published_at=sn.get("publishedAt"),
                duration_sec=parse_duration(cd.get("duration")),
                views=int(st.get("viewCount") or 0),
                audio_language=sn.get("defaultAudioLanguage") or sn.get("defaultLanguage"),
            )
        )
    return videos


def _lang_base(code: str | None) -> str:
    return (code or "").split("-")[0].lower()


class YouTubeClient:
    def __init__(self, api_key: str, timeout: float = 30, transcript_proxy: str | None = None):
        self.api_key = api_key
        self.timeout = timeout
        # для мониторинга: searches, api_errors, transcripts_ok | _missing | _blocked | _error,
        # transcript_retries (повторы после проверки «вы не бот»)
        self.stats: Counter = Counter()
        self._http = httpx.AsyncClient(base_url=API_URL, timeout=timeout)
        proxy = GenericProxyConfig(http_url=transcript_proxy, https_url=transcript_proxy) if transcript_proxy else None
        self._transcripts = YouTubeTranscriptApi(proxy_config=proxy)

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def _get(self, path: str, params: dict) -> dict:
        resp = await self._http.get(path, params={**params, "key": self.api_key})
        if resp.status_code == 403 and "quota" in resp.text.lower():
            raise YouTubeQuotaExceeded("Исчерпана суточная квота YouTube Data API")
        if resp.status_code >= 400:
            self.stats["api_errors"] += 1
            raise YouTubeError(f"YouTube API {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    async def search(self, query: str, published_after: date | None = None, max_results: int = 25) -> list[str]:
        """search.list (100 единиц квоты) → id роликов, сначала самые просматриваемые."""
        params = {
            "part": "id",
            "q": query,
            "type": "video",
            "order": "viewCount",
            "videoDuration": "long",  # длиннее 20 минут: отсекает трейлеры, обзоры и Shorts
            "maxResults": max_results,
        }
        if published_after:
            params["publishedAfter"] = f"{published_after.isoformat()}T00:00:00Z"
        self.stats["searches"] += 1
        payload = await self._get("/search", params)
        return [it["id"]["videoId"] for it in payload.get("items") or [] if it.get("id", {}).get("videoId")]

    async def videos(self, ids: list[str]) -> list[Video]:
        """videos.list (1 единица квоты на запрос до 50 id) → просмотры, длительность, язык."""
        if not ids:
            return []
        payload = await self._get("/videos", {"part": "snippet,statistics,contentDetails", "id": ",".join(ids[:50])})
        return parse_videos(payload)

    async def transcript(self, video_id: str, preferred_languages: list[str]) -> Transcript:
        """Расшифровка ролика. Предпочитаем язык озвучки, ручные субтитры важнее автоматических."""
        # Библиотека ходит в сеть через requests без таймаута — ограничиваем сами, иначе зависший
        # запрос держит блокировку обхода. Поток при таймауте дорабатывает в фоне.
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._transcript_sync, video_id, preferred_languages), self.timeout * 4
            )
        except TimeoutError:
            log.warning("Таймаут получения субтитров %s", video_id)
            self.stats["transcripts_error"] += 1
            return Transcript(status="error", error="timeout")

    def _transcript_sync(self, video_id: str, preferred: list[str]) -> Transcript:
        for attempt in range(1, TRANSCRIPT_ATTEMPTS + 1):
            result = self._transcript_attempt(video_id, preferred)
            if result.status != "blocked" or attempt == TRANSCRIPT_ATTEMPTS:
                break
            self.stats["transcript_retries"] += 1
            time.sleep(TRANSCRIPT_RETRY_DELAY_SEC * 2 ** (attempt - 1))
        self.stats[f"transcripts_{result.status}"] += 1
        if result.status == "blocked":
            log.warning("YouTube заблокировал получение субтитров для %s: %s", video_id, result.error)
        return result

    def _transcript_attempt(self, video_id: str, preferred: list[str]) -> Transcript:
        try:
            available = list(self._transcripts.list(video_id))
            if not available:
                return Transcript(status="missing")
            order = [_lang_base(x) for x in preferred if x]

            def rank(t) -> tuple[int, bool]:
                base = _lang_base(t.language_code)
                return (order.index(base) if base in order else len(order), t.is_generated)

            chosen = min(available, key=rank)
            fetched = chosen.fetch()
            return Transcript(
                status="ok",
                language=fetched.language_code,
                is_generated=fetched.is_generated,
                segments=[(s.start, s.text) for s in fetched.snippets],
            )
        except (IpBlocked, RequestBlocked) as e:
            return Transcript(status="blocked", error=type(e).__name__)
        except (TranscriptsDisabled, NoTranscriptFound, VideoUnavailable, AgeRestricted):
            return Transcript(status="missing")
        except CouldNotRetrieveTranscript as e:
            return Transcript(status="error", error=f"{type(e).__name__}: {str(e)[:200]}")

    async def aclose(self) -> None:
        await self._http.aclose()
