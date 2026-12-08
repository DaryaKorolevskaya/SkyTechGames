from pathlib import Path

from app.integration.metacritic import (
    _score,
    decode_nuxt,
    parse_browse,
    parse_game,
    parse_new_releases,
    parse_reviews,
)

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://www.metacritic.com"


def load(name: str) -> dict:
    return decode_nuxt((FIXTURES / name).read_text(encoding="utf-8"))


def test_new_releases():
    slugs = parse_new_releases(load("games_hub.html"))
    assert len(slugs) == 20
    assert len(set(slugs)) == 20
    assert all(s and "/" not in s for s in slugs)


def test_browse_page():
    slugs = parse_browse(load("browse_page2.html"))
    assert len(slugs) == 50


def test_game():
    g = parse_game(load("game_split_fiction.html"), BASE)
    assert g.title == "Split Fiction"
    assert g.developer == "Hazelight"
    assert g.release_date.isoformat() == "2025-03-06"
    assert g.genres == ["Linear Action Adventure"]
    assert g.cover_url.startswith(BASE + "/a/img/catalog/")
    assert g.video_url.startswith("https://cdn.jwplayer.com/players/")
    assert g.description
    platforms = {p.slug: p for p in g.platforms}
    assert set(platforms) == {"pc", "playstation-5", "xbox-series-x", "nintendo-switch-2"}
    assert platforms["playstation-5"].metascore == 91
    assert g.lead_platform_slug == "playstation-5"
    assert platforms["playstation-5"].userscore == 8.6


def test_tbd_score_is_none():
    assert _score({"score": 0, "reviewCount": 3, "sentiment": None}) is None
    assert _score({"score": 0, "reviewCount": 0, "sentiment": None}) is None
    assert _score({"score": 8.6, "reviewCount": 2676, "sentiment": "Generally favorable"}) == 8.6


def test_reviews():
    user = parse_reviews(load("user_reviews_negative.html"), "user", "negative")
    assert user and all(r.text and r.sentiment == "negative" and r.score <= 4 for r in user)
    critic = parse_reviews(load("critic_reviews.html"), "critic", "positive")
    assert critic and all(r.author for r in critic)  # у критиков автор = издание
