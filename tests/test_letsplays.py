import json

import pytest

from app.config import Settings
from app.core.llm import LLMRequestTooLarge
from app.integration.youtube import Video, parse_duration, parse_videos
from app.services.letsplays import (
    LetsplayService,
    _limit_chunks,
    rank_candidates,
    title_matches,
)
from app.services.transcripts import estimate_tokens


def video(id_, title, views, minutes=40, channel="Some Gamer"):
    return Video(id=id_, title=title, channel_title=channel, published_at=None, duration_sec=minutes * 60, views=views)


def test_parse_duration():
    assert parse_duration("PT1H2M3S") == 3723
    assert parse_duration("PT45M") == 2700
    assert parse_duration("P1DT1S") == 86401
    assert parse_duration(None) == 0


def test_parse_videos():
    payload = {
        "items": [
            {
                "id": "abc",
                "snippet": {"title": "T", "channelTitle": "C", "publishedAt": "2026-12-01T00:00:00Z", "defaultAudioLanguage": "en-US"},
                "statistics": {"viewCount": "12345"},
                "contentDetails": {"duration": "PT1H"},
            }
        ]
    }
    [v] = parse_videos(payload)
    assert (v.id, v.views, v.duration_sec, v.audio_language) == ("abc", 12345, 3600, "en-US")
    assert v.embed_url == "https://www.youtube-nocookie.com/embed/abc"


@pytest.mark.parametrize(
    "game, title, expected",
    [
        ("Warhammer 40,000: Dawn of War IV", "Dawn of War 4 - Let's Play Part 1 (Warhammer 40000)", True),
        ("Grand Theft Auto VI", "GRAND THEFT AUTO 6 Gameplay Walkthrough Part 1", True),
        ("Hela: of Mice & Magic", "HELA Mice and Magic Gameplay Walkthrough", True),
        ("Warhammer 40,000: Dawn of War IV", "Warhammer 40,000 Space Marine 2 Let's Play Part 1", False),
        ("Assassin's Creed: Shadows", "Assassin's Creed Valhalla Let's Play", False),
        ("Split Fiction", "It Takes Two Let's Play Part 1", False),
        ("Cronos: The New Dawn", "Cronos New Dawn Lets Play", True),
    ],
)
def test_title_matches(game, title, expected):
    assert title_matches(game, title) is expected


def test_rank_candidates_filters_and_sorts_by_views():
    videos = [
        video("trailer", "Split Fiction - Official Trailer Gameplay", 9_000_000),
        video("nocomm", "Split Fiction Full Game Walkthrough No Commentary", 5_000_000),
        video("short", "Split Fiction let's play", 4_000_000, minutes=5),
        video("official", "Split Fiction Gameplay Part 1", 3_000_000, channel="Hazelight"),
        video("other", "It Takes Two Let's Play", 2_500_000),
        video("lp2", "Split Fiction Let's Play Part 1", 900_000),
        video("lp1", "SPLIT FICTION Gameplay Walkthrough Part 1 - INTRO", 2_000_000),
    ]
    ranked = rank_candidates(videos, "Split Fiction", "Hazelight")
    assert [v.id for v in ranked] == ["lp1", "lp2"]


def test_limit_chunks_keeps_start_and_end():
    chunks = [str(i) for i in range(10)]
    assert _limit_chunks(chunks, 4) == ["0", "3", "6", "9"]
    assert _limit_chunks(chunks[:3], 4) == ["0", "1", "2"]


# ---------------------------------------------------------------- заключение по частям


class FakeLLM:
    """Отвечает как модель и проверяет, что каждый запрос укладывается в лимит."""

    def __init__(self, max_request_tokens: int, reject_above: int | None = None):
        self.max_request_tokens = max_request_tokens
        self.reject_above = reject_above  # имитация провайдера, считающего токены строже
        self.calls: list[str] = []

    async def complete_json(self, system, user, schema, max_tokens=None):
        tokens = estimate_tokens(system) + estimate_tokens(user) + (max_tokens or 0)
        assert tokens <= self.max_request_tokens, f"запрос {tokens} токенов > лимита {self.max_request_tokens}"
        if self.reject_above and estimate_tokens(user) > self.reject_above:
            raise LLMRequestTooLarge("413")
        self.calls.append("notes" if schema.__name__ == "LetsplayNotes" else "final")
        if schema.__name__ == "LetsplayNotes":
            return schema.model_validate_json(json.dumps({"notes": [f"заметка {len(self.calls)}"]}))
        return schema.model_validate_json(
            json.dumps({"summary": "Итог", "likes": ["бои"], "dislikes": ["камера"], "verdict": "positive"})
        )


def service(llm, **overrides) -> LetsplayService:
    settings = Settings(_env_file=None, llm_max_request_tokens=3000, llm_max_output_tokens=500, **overrides)
    return LetsplayService(session_factory=None, yt=None, llm=llm, settings=settings)


def long_text(paragraphs: int) -> str:
    return "\n\n".join(f"[{i:02d}:00] " + " ".join(f"слово{j}" for j in range(300)) for i in range(paragraphs))


@pytest.mark.asyncio
async def test_short_transcript_single_request():
    llm = FakeLLM(max_request_tokens=3000)
    summary, chunks = await service(llm).summarize("Game", video("v", "Game lets play", 1), "[00:00] коротко об игре")
    assert chunks == 1 and llm.calls == ["final"]
    assert summary.verdict == "positive"


@pytest.mark.asyncio
async def test_long_transcript_map_reduce_fits_budget():
    llm = FakeLLM(max_request_tokens=3000)
    svc = service(llm)
    text = long_text(12)
    assert estimate_tokens(text) > svc.chunk_tokens * 3  # заведомо не помещается в один запрос
    summary, chunks = await svc.summarize("Game", video("v", "Game lets play", 1), text)
    assert chunks == len([c for c in llm.calls if c == "notes"]) > 1
    assert llm.calls[-1] == "final"
    assert summary.likes == ["бои"]


@pytest.mark.asyncio
async def test_max_chunks_limits_llm_calls():
    llm = FakeLLM(max_request_tokens=3000)
    _, chunks = await service(llm, letsplay_max_chunks=3).summarize("G", video("v", "G lets play", 1), long_text(30))
    assert chunks == 3 and llm.calls.count("notes") == 3


@pytest.mark.asyncio
async def test_provider_rejects_large_request_chunk_is_split():
    # Провайдер считает токены строже нашей оценки и отклоняет куски больше 800 токенов.
    llm = FakeLLM(max_request_tokens=3000, reject_above=800)
    summary, _ = await service(llm).summarize("G", video("v", "G lets play", 1), long_text(6))
    assert llm.calls.count("notes") > 0 and llm.calls[-1] == "final"
    assert summary.summary == "Итог"
