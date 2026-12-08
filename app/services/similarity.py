"""Похожие игры без эмбеддингов.

1. Жанры Metacritic и теги от LLM приводятся к единому виду: нижний регистр, без дефисов,
   синонимы сведены к одному термину (rts → real time strategy).
2. Похожесть по признакам — взвешенный Jaccard. Общие теги (action, single player, indie…)
   есть почти у всех игр, поэтому их вес снижен.
3. score = 0.8 · признаки + 0.2 · тот же разработчик (+ до 0.02 за общие платформы — только
   чтобы различать равных кандидатов).
4. Игра считается похожей, только если есть реальное совпадение признаков или общий разработчик.
   Одно совпадение платформ похожей игру не делает.

Связи обновляются в обе стороны: новая игра попадает и в списки похожих у старых игр.
Полный пересчёт по всей базе: python -m app.services.similarity
"""

import asyncio
import re

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Game

W_FEATURES, W_DEVELOPER, W_PLATFORMS = 0.8, 0.2, 0.02
MIN_FEATURE_SIMILARITY = 0.12
GENERIC_WEIGHT = 0.25

SYNONYMS = {
    "rts": "real time strategy",
    "fps": "first person shooter",
    "tps": "third person shooter",
    "shmup": "shoot em up",
    "shoot em up": "shoot em up",
    "co op": "coop",
    "cooperative": "coop",
    "local coop": "coop",
    "online coop": "coop",
    "rogue like": "roguelike",
    "roguelite": "roguelike",
    "rogue lite": "roguelike",
    "souls like": "soulslike",
    "metroidvania like": "metroidvania",
    "science fiction": "sci fi",
    "scifi": "sci fi",
    "story driven": "story rich",
    "narrative": "story rich",
    "open world action": "open world",
    "sandbox open world": "open world",
    "jrpg": "jrpg",
    "japanese rpg": "jrpg",
    "role playing": "rpg",
    "role playing game": "rpg",
    "turn based": "turn based",
    "turn based strategy": "turn based strategy",
    "platform": "platformer",
    "2d platformer": "platformer",
    "3d platformer": "platformer",
    "survival horror": "survival horror",
}

# Слишком общие признаки: есть у большинства игр и мало говорят о сходстве.
GENERIC = {
    "action", "adventure", "action adventure", "single player", "multiplayer", "indie",
    "2d", "3d", "third person", "first person", "story rich", "coop", "casual", "pvp",
    "online", "fantasy", "realistic", "colorful", "atmospheric", "exploration",
}


def normalize_term(value: str) -> str:
    t = value.strip().lower()
    t = re.sub(r"[-_/'’]", " ", t)
    t = re.sub(r"[^\w\s+&]", "", t)
    t = " ".join(t.split())
    return SYNONYMS.get(t, t)


def build_features(genres: list[str], tags: list[str]) -> list[str]:
    return sorted({n for n in (normalize_term(x) for x in genres + tags if x) if n})


def _weight(feature: str) -> float:
    return GENERIC_WEIGHT if feature in GENERIC else 1.0


def feature_similarity(a: set[str], b: set[str]) -> float:
    """Взвешенный Jaccard: общие теги весят меньше специфичных."""
    if not a or not b:
        return 0.0
    union = sum(_weight(f) for f in a | b)
    return sum(_weight(f) for f in a & b) / union


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _developers(value: str | None) -> set[str]:
    return {d.strip().lower() for d in (value or "").split(",") if d.strip()}


def similarity(a: Game, b: Game) -> float:
    """0, если игры не похожи; иначе score в диапазоне (0, 1.02]."""
    features = feature_similarity(set(a.features or []), set(b.features or []))
    same_dev = bool(_developers(a.developer) & _developers(b.developer))
    if features < MIN_FEATURE_SIMILARITY and not same_dev:
        return 0.0
    platforms = _jaccard({p.platform_slug for p in a.platforms}, {p.platform_slug for p in b.platforms})
    return round(W_FEATURES * features + W_DEVELOPER * same_dev + W_PLATFORMS * platforms, 4)


def _merge_top(current: list[dict], game_id: int, score: float, limit: int) -> list[dict]:
    items = [x for x in current or [] if x["id"] != game_id]
    items.append({"id": game_id, "score": score})
    items.sort(key=lambda x: x["score"], reverse=True)
    return items[:limit]


async def update_similar(session: AsyncSession, game: Game, limit: int) -> None:
    """Пересчитывает похожие для game и добавляет game в списки похожих у кандидатов."""
    conditions = []
    if game.features:
        conditions.append(Game.features.overlap(game.features))
    if game.developer:
        conditions.append(Game.developer == game.developer)
    if not conditions:
        game.similar = []
        return

    candidates = (await session.scalars(select(Game).where(Game.id != game.id, or_(*conditions)))).all()

    scored = []
    for other in candidates:
        score = similarity(game, other)
        if score <= 0:
            if any(x["id"] == game.id for x in other.similar or []):  # связь устарела
                other.similar = [x for x in other.similar if x["id"] != game.id]
            continue
        scored.append({"id": other.id, "score": score})
        other.similar = _merge_top(other.similar, game.id, score, limit)

    scored.sort(key=lambda x: x["score"], reverse=True)
    game.similar = scored[:limit]


async def recompute_all(session: AsyncSession, limit: int) -> int:
    """Пересчитывает признаки и похожие игры для всей базы (нужно после смены правил)."""
    games = (await session.scalars(select(Game))).all()
    for g in games:
        g.tags = list(dict.fromkeys(t for t in (normalize_term(x) for x in g.tags or []) if t))
        g.features = build_features(g.genres or [], g.tags)
    for g in games:
        scored = [{"id": o.id, "score": s} for o in games if o.id != g.id and (s := similarity(g, o)) > 0]
        scored.sort(key=lambda x: x["score"], reverse=True)
        g.similar = scored[:limit]
    await session.commit()
    return len(games)


async def _main() -> None:
    from app.config import get_settings
    from app.db import make_engine, make_session_factory

    settings = get_settings()
    engine = make_engine(settings.database_url)
    async with make_session_factory(engine)() as session:
        count = await recompute_all(session, settings.similar_games_limit)
    await engine.dispose()
    print(f"Похожие игры пересчитаны для {count} игр")


if __name__ == "__main__":
    asyncio.run(_main())
