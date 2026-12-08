"""LLM-резюме отзывов (отдельно критики / игроки) и теги для поиска похожих игр.
Тексты промптов — в app/core/prompts.py."""

import hashlib
import json

from pydantic import BaseModel, Field

from app.core.llm import LLMClient
from app.core.prompts import REVIEW_SUMMARY_SYSTEM, review_summary_user
from app.integration.metacritic import GameDetails, GameReviews
from app.services.similarity import normalize_term


class ReviewSummary(BaseModel):
    likes: list[str] = Field(default_factory=list, description="что нравится")
    dislikes: list[str] = Field(default_factory=list, description="что не нравится")
    summary: str = ""


class GameAnalysis(BaseModel):
    critic: ReviewSummary | None = None
    user: ReviewSummary | None = None
    tags: list[str] = Field(default_factory=list)


def reviews_hash(reviews: GameReviews) -> str:
    """Отпечаток набора отзывов: если не изменился — LLM повторно не вызываем."""
    data = [(r.source, r.sentiment, r.date, r.author, r.text) for r in reviews.critic + reviews.user]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def normalize_tags(tags: list[str]) -> list[str]:
    seen, out = set(), []
    for t in tags:
        t = normalize_term(t)
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


class Summarizer:
    def __init__(self, llm: LLMClient, max_review_chars: int = 500):
        self.llm = llm
        self.max_review_chars = max_review_chars

    async def analyze(self, game: GameDetails, reviews: GameReviews) -> GameAnalysis:
        result = await self.llm.complete_json(
            REVIEW_SUMMARY_SYSTEM, review_summary_user(game, reviews, self.max_review_chars), GameAnalysis
        )
        if not reviews.critic:
            result.critic = None
        if not reviews.user:
            result.user = None
        result.tags = normalize_tags(result.tags)
        return result
