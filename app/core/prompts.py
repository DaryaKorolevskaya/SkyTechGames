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


# ---------------------------------------------------------------- летсплеи
# Длинная расшифровка обрабатывается по частям: сначала из каждой части извлекаются заметки
# (LETSPLAY_NOTES), затем по заметкам пишется итоговое заключение (LETSPLAY_SUMMARY).
# Если расшифровка помещается в один запрос, заключение пишется сразу по ней.

LETSPLAY_NOTES_SYSTEM = """Ты анализируешь фрагмент расшифровки летсплея — видео, где блогер играет и комментирует игру.
Расшифровка автоматическая: возможны ошибки распознавания, нет пунктуации, есть отметки времени [мм:сс].
Отвечай строго JSON-объектом без пояснений:
{"notes": ["...", "..."]}

Правила для notes (3–10 пунктов, на русском, каждый — одно короткое предложение):
- только мнения и реакции блогера об игре: что хвалит, что ругает, что удивило, что раздражает,
  как оценивает графику, управление, сюжет, сложность, баги, производительность;
- можно добавить отметку времени, если момент важный: "[12:30] ругает управление камерой";
- не пересказывай сюжет и происходящее на экране, если блогер это не оценивает;
- игнорируй приветствия, рекламу, общение с чатом, разговоры не об игре;
- если во фрагменте нет мнений об игре — верни {"notes": []}."""

LETSPLAY_SUMMARY_SYSTEM = """Ты пишешь заключение о впечатлениях блогера от игры по его летсплею.
Отвечай строго JSON-объектом без пояснений:
{
  "summary": "...",
  "likes": ["...", "..."],
  "dislikes": ["...", "..."],
  "verdict": "positive" | "mixed" | "negative" | "unclear"
}

Правила:
- summary: 2–4 предложения на русском — общее впечатление блогера от игры;
- likes / dislikes: 2–5 коротких пунктов на русском; если претензий нет — пустой список;
- verdict: общий тон отношения блогера к игре; "unclear", если мнений почти нет;
- опирайся только на входные данные, не выдумывай; расшифровка автоматическая и может содержать ошибки."""


def _video_header(game_title: str, video_title: str, channel: str) -> str:
    return f"Игра: {game_title}\nРолик: «{video_title}», канал {channel}\n"


def letsplay_notes_user(game_title: str, video_title: str, channel: str, chunk: str, part: int, total: int) -> str:
    return f"{_video_header(game_title, video_title, channel)}Фрагмент {part} из {total}:\n\n{chunk}"


def letsplay_summary_user(game_title: str, video_title: str, channel: str, text: str, from_notes: bool) -> str:
    kind = "ЗАМЕТКИ О МНЕНИЯХ БЛОГЕРА (собраны по частям ролика)" if from_notes else "РАСШИФРОВКА ЛЕТСПЛЕЯ"
    return f"{_video_header(game_title, video_title, channel)}\n{kind}:\n\n{text}"


def letsplay_prompt_overhead_tokens() -> int:
    """Оценка токенов на системный промпт и обвязку запроса (без самого текста расшифровки)."""
    longest = max(LETSPLAY_NOTES_SYSTEM, LETSPLAY_SUMMARY_SYSTEM, key=len)
    return int((len(longest) + 400) / 3) + 1
