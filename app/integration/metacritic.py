"""Сбор данных с Metacritic.

Сайт отдаёт страницы на Nuxt. Все данные лежат в <script id="__NUXT_DATA__"> в формате
devalue (плоский массив со ссылками по индексам). Поэтому HTML мы не разбираем, а
декодируем этот payload и берём из него готовые структуры. Используются только публичные
страницы, которые загружает обычный браузер.
"""

from collections import Counter
import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date

import httpx

log = logging.getLogger(__name__)

SENTIMENT_FILTERS = {
    "positive": "Positive Reviews",
    "mixed": "Mixed Reviews",
    "negative": "Negative Reviews",
}

_NUXT_RE = re.compile(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S)
_WRAPPERS = {"Reactive", "ShallowReactive", "Ref", "ShallowRef", "EmptyRef", "EmptyShallowRef"}


class MetacriticError(Exception):
    pass


# ---------------------------------------------------------------- DTO


@dataclass
class PlatformScore:
    name: str  # "PlayStation 5"
    slug: str  # "playstation-5"
    metascore: int | None = None
    userscore: float | None = None


@dataclass
class GameDetails:
    slug: str
    title: str
    description: str | None
    developer: str | None
    release_date: date | None
    cover_url: str | None
    video_url: str | None
    genres: list[str]
    platforms: list[PlatformScore]
    lead_platform_slug: str | None


@dataclass
class Review:
    source: str  # critic | user
    sentiment: str  # positive | mixed | negative
    text: str
    score: float | None
    date: str | None
    author: str | None
    platform: str | None = None


@dataclass
class GameReviews:
    critic: list[Review] = field(default_factory=list)
    user: list[Review] = field(default_factory=list)


# ---------------------------------------------------------------- парсинг


def decode_nuxt(html: str) -> dict:
    """Декодирует __NUXT_DATA__ (формат devalue) в обычный dict."""
    m = _NUXT_RE.search(html)
    if not m:
        raise MetacriticError("На странице нет __NUXT_DATA__")
    raw = json.loads(m.group(1))
    cache: dict[int, object] = {}

    def resolve(i: int):
        if i in cache:
            return cache[i]
        v = raw[i]
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in _WRAPPERS:
                out = resolve(v[1]) if len(v) > 1 else None
            elif v and v[0] == "Set":
                out = [resolve(x) for x in v[1:]]
            elif v and v[0] == "Map":
                out = {str(resolve(v[k])): resolve(v[k + 1]) for k in range(1, len(v), 2)}
            else:
                out = []
                cache[i] = out  # для циклических ссылок
                out.extend(resolve(x) if isinstance(x, int) and not isinstance(x, bool) else x for x in v)
        elif isinstance(v, dict):
            out = {}
            cache[i] = out
            for k, x in v.items():
                out[k] = resolve(x) if isinstance(x, int) and not isinstance(x, bool) else x
        else:
            out = v
        cache[i] = out
        return out

    return resolve(0)


def _components(payload: dict) -> dict[str, dict]:
    """Все компоненты страницы: {componentName: data}."""
    result: dict[str, dict] = {}
    for value in (payload.get("data") or {}).values():
        if isinstance(value, dict) and isinstance(value.get("components"), list):
            for comp in value["components"]:
                name = (comp.get("meta") or {}).get("componentName")
                if name:
                    result[name] = comp.get("data") or {}
    return result


def _slugs(items: list[dict]) -> list[str]:
    seen, out = set(), []
    for it in items or []:
        slug = it.get("slug") if isinstance(it, dict) else None
        if slug and slug not in seen:
            seen.add(slug)
            out.append(slug)
    return out


def parse_new_releases(payload: dict) -> list[str]:
    comp = _components(payload).get("new-releases-carousel")
    if comp is None:
        raise MetacriticError("Не найден блок New Releases")
    return _slugs(comp.get("items"))


def parse_browse(payload: dict) -> list[str]:
    for key, value in (payload.get("data") or {}).items():
        if key.startswith("browse-game") and isinstance(value, dict):
            return _slugs(value.get("items"))
    raise MetacriticError("Не найден список игр на странице browse")


def _parse_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _score(summary: dict | None):
    """Оценка из ScoreSummary. Если отзывов мало, Metacritic показывает «tbd», а в данных
    отдаёт score=0 и sentiment=None. В этом случае возвращаем None."""
    summary = summary or {}
    if not summary.get("reviewCount") or not summary.get("sentiment"):
        return None
    return summary.get("score")


def _cover_url(images: list[dict], base_url: str) -> str | None:
    by_type = {im.get("typeName"): im for im in images or [] if isinstance(im, dict)}
    for kind in ("cardImage", "mainImage"):
        im = by_type.get(kind)
        if im and im.get("bucketPath"):
            return f"{base_url}/a/img/{im.get('bucketType') or 'catalog'}{im['bucketPath']}"
    return None


def parse_game(payload: dict, base_url: str) -> GameDetails:
    comps = _components(payload)
    item = (comps.get("product") or {}).get("item")
    if not item:
        raise MetacriticError("Не найден блок product")

    companies = ((item.get("production") or {}).get("companies")) or []
    developers = [c["name"] for c in companies if c.get("typeName") == "Developer" and c.get("name")]

    platforms = [
        PlatformScore(
            name=p["name"],
            slug=p.get("slug") or p["name"].lower().replace(" ", "-"),
            metascore=_score(p.get("criticScoreSummary")),
        )
        for p in item.get("platforms") or []
        if p.get("name")
    ]
    lead = next((p for p in platforms if p.name == item.get("platform")), platforms[0] if platforms else None)
    if lead:
        # userscore ведущей платформы есть прямо на странице игры
        lead.userscore = _score((comps.get("user-score-summary") or {}).get("item"))

    video = item.get("video") or {}
    return GameDetails(
        slug=item["slug"],
        title=item["title"],
        description=item.get("description"),
        developer=", ".join(developers) or None,
        release_date=_parse_date(item.get("releaseDate")),
        cover_url=_cover_url(item.get("images"), base_url),
        video_url=video.get("embedUrl"),
        genres=[g["name"] for g in item.get("genres") or [] if g.get("name")],
        platforms=platforms,
        lead_platform_slug=lead.slug if lead else None,
    )


def parse_user_score(payload: dict) -> float | None:
    return _score((_components(payload).get("user-score-summary") or {}).get("item"))


def parse_reviews(payload: dict, source: str, sentiment: str) -> list[Review]:
    comp = _components(payload).get(f"{source}-reviews") or {}
    reviews = []
    for it in comp.get("items") or []:
        text = (it.get("quote") or "").strip()
        if not text:
            continue
        author = it.get("publicationName") if source == "critic" else it.get("author")
        reviews.append(
            Review(
                source=source,
                sentiment=sentiment,
                text=text,
                score=it.get("score"),
                date=it.get("date"),
                author=author or it.get("author"),
                platform=it.get("platform"),
            )
        )
    return reviews


# ---------------------------------------------------------------- HTTP-клиент


class MetacriticClient:
    def __init__(
        self,
        base_url: str,
        user_agent: str,
        request_delay: float = 1.5,
        timeout: float = 30,
        max_retries: int = 3,
    ):
        self.base_url = base_url.rstrip("/")
        self.request_delay = request_delay
        self.max_retries = max_retries
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            headers={"User-Agent": user_agent, "Accept-Language": "en-US,en;q=0.9"},
            timeout=timeout,
            follow_redirects=True,
        )
        self._lock = asyncio.Lock()
        self._last_request = 0.0
        self.stats: Counter = Counter()  # для мониторинга: requests, errors

    async def _get_payload(self, path: str, params: dict | None = None) -> dict:
        """GET страницы с паузой между запросами и ретраями, возвращает декодированный payload."""
        for attempt in range(1, self.max_retries + 1):
            async with self._lock:  # вежливый обход: строго по одному запросу с паузой
                wait = self.request_delay - (time.monotonic() - self._last_request)
                if wait > 0:
                    await asyncio.sleep(wait)
                self.stats["requests"] += 1
                try:
                    resp = await self._http.get(path, params=params)
                except httpx.TransportError as e:
                    resp, error = None, e
                finally:
                    self._last_request = time.monotonic()

            if resp is not None and resp.status_code == 200:
                return decode_nuxt(resp.text)
            if resp is not None and resp.status_code == 404:
                raise MetacriticError(f"404: {path}")
            error = error if resp is None else MetacriticError(f"HTTP {resp.status_code}: {path}")
            self.stats["errors"] += 1
            log.warning("Metacritic %s, попытка %d: %s", path, attempt, error)
            await asyncio.sleep(2**attempt)
        raise MetacriticError(f"Не удалось загрузить {path}: {error}")

    async def get_new_releases(self) -> list[str]:
        """Раздел New Releases на https://www.metacritic.com/game/ ."""
        return parse_new_releases(await self._get_payload("/game/"))

    async def get_browse_page(self, page: int) -> list[str]:
        """SEE ALL, сортировка «новые»: /browse/game/all/all/all-time/new/?page=N ."""
        params = {"page": page} if page > 1 else None
        return parse_browse(await self._get_payload("/browse/game/all/all/all-time/new/", params))

    async def get_game(self, slug: str) -> GameDetails:
        """Карточка игры + userscore по каждой платформе (отдельная страница на платформу)."""
        game = parse_game(await self._get_payload(f"/game/{slug}/"), self.base_url)
        for p in game.platforms:
            if p.slug == game.lead_platform_slug and p.userscore is not None:
                continue
            try:
                payload = await self._get_payload(f"/game/{slug}/user-reviews/", {"platform": p.slug})
                p.userscore = parse_user_score(payload)
            except MetacriticError as e:
                log.warning("Не удалось получить userscore %s/%s: %s", slug, p.slug, e)
        return game

    async def get_reviews(self, slug: str, per_sentiment: int) -> GameReviews:
        """Самые свежие отзывы: по N позитивных / смешанных / негативных у критиков и у игроков."""
        result = GameReviews()
        for source in ("critic", "user"):
            for sentiment, filter_name in SENTIMENT_FILTERS.items():
                payload = await self._get_payload(
                    f"/game/{slug}/{source}-reviews/",
                    {"filter": filter_name, "sort-by": "Recently Added"},
                )
                reviews = parse_reviews(payload, source, sentiment)
                reviews.sort(key=lambda r: r.date or "", reverse=True)
                getattr(result, source).extend(reviews[:per_sentiment])
        return result

    async def aclose(self) -> None:
        await self._http.aclose()
