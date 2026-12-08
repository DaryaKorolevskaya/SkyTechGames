"""Промпты для LLM. Все тексты, которые уходят в модель, собраны здесь."""

from app.integration.metacritic import GameDetails, GameReviews, Review

SENTIMENT_RU = {"positive": "позитивный", "mixed": "смешанный", "negative": "негативный"}

REVIEW_SUMMARY_SYSTEM = """Ты аналитик игровых отзывов. Отвечай строго JSON-объектом без пояснений.

Формат:
{
  "critic": {"likes": [...], "dislikes": [...], "summary": "..."} | null,
  "user":   {"likes": [...], "dislikes": [...], "summary": "..."} | null,
  "tags": [...]
}

Правила:
- "critic" — только по отзывам критиков, "user" — только по отзывам игроков. Если отзывов нет — null.
- likes / dislikes: 2–5 коротких пунктов на русском, что хвалят и что ругают. Не выдумывай, опирайся на отзывы.
  Если ругать нечего — пустой список.
- summary: 1–2 предложения на русском — общее впечатление этой группы.
- tags: 5–10 тегов на английском, в нижнем регистре, 1–3 слова, описывают жанр, механики, сеттинг, режимы,
  вид камеры. Используй общепринятые термины, например: action, adventure, rpg, jrpg, action rpg, shooter,
  fps, platformer, metroidvania, roguelike, soulslike, puzzle, strategy, turn-based, real-time strategy,
  simulation, sports, racing, fighting, horror, survival, open world, sandbox, story rich, co-op,
  multiplayer, single-player, pvp, fantasy, sci-fi, post-apocalyptic, historical, anime, pixel art,
  first-person, third-person, top-down, 2d, 3d, stealth, crafting, building, card game, visual novel, indie."""


def format_reviews(reviews: list[Review], max_chars: int) -> str:
    if not reviews:
        return "(отзывов нет)"
    lines = []
    for r in reviews:
        text = r.text if len(r.text) <= max_chars else r.text[:max_chars] + "…"
        score = f"{r.score:g}" if isinstance(r.score, (int, float)) else "?"
        lines.append(f"- [{SENTIMENT_RU.get(r.sentiment, r.sentiment)}, оценка {score}] {text}")
    return "\n".join(lines)


def review_summary_user(game: GameDetails, reviews: GameReviews, max_chars: int) -> str:
    return (
        f"Игра: {game.title}\n"
        f"Жанры: {', '.join(game.genres) or '—'}\n"
        f"Описание: {(game.description or '—')[:1500]}\n\n"
        f"ОТЗЫВЫ КРИТИКОВ (оценка из 100):\n{format_reviews(reviews.critic, max_chars)}\n\n"
        f"ОТЗЫВЫ ИГРОКОВ (оценка из 10):\n{format_reviews(reviews.user, max_chars)}"
    )
