from app.db import Game, GamePlatform
from app.services.similarity import (
    _merge_top,
    build_features,
    feature_similarity,
    normalize_term,
    similarity,
)
from app.services.summaries import normalize_tags


def make(id_, features, developer=None, platforms=()):
    g = Game(id=id_, slug=f"g{id_}", title=f"G{id_}", features=features, developer=developer)
    g.platforms = [GamePlatform(platform_slug=p, platform=p) for p in platforms]
    return g


def test_normalize_term_synonyms():
    assert normalize_term("Open-World") == "open world"
    assert normalize_term("RTS") == normalize_term("Real-Time Strategy") == "real time strategy"
    assert normalize_term("Roguelite") == "roguelike"
    assert normalize_term("Co-op") == "coop"


def test_build_features_normalizes():
    assert build_features(["Open-World Action"], ["open world", "Co-op", "RTS"]) == [
        "coop",
        "open world",
        "real time strategy",
    ]


def test_generic_tags_weigh_less():
    specific = feature_similarity({"horror", "survival"}, {"horror", "survival", "action"})
    generic = feature_similarity({"action", "single player", "horror"}, {"action", "single player", "crime"})
    assert specific > 0.8
    assert generic < 0.25


def test_platforms_alone_do_not_make_games_similar():
    gta = make(1, ["action", "crime", "open world", "single player"], "Rockstar", ["ps5", "xbox"])
    horror = make(2, ["action", "horror", "survival", "single player"], "Bloober", ["ps5", "xbox"])
    assert similarity(gta, horror) == 0.0


def test_similarity_scores():
    a = make(1, ["rpg", "open world"], "Studio", ["pc", "ps5"])
    same = make(2, ["rpg", "open world"], "Studio", ["pc", "ps5"])
    assert similarity(a, same) == 1.02
    same_dev_only = make(3, ["racing"], "Studio", ["switch"])
    assert similarity(a, same_dev_only) == 0.2
    half = make(4, ["rpg"], None, ["pc"])
    assert similarity(a, half) == round(0.8 * 0.5 + 0.02 * 0.5, 4)


def test_merge_top_replaces_and_limits():
    current = [{"id": 1, "score": 0.9}, {"id": 2, "score": 0.5}]
    assert _merge_top(current, 2, 0.95, 2) == [{"id": 2, "score": 0.95}, {"id": 1, "score": 0.9}]
    assert _merge_top(current, 3, 0.1, 2) == current


def test_normalize_tags():
    assert normalize_tags(["Open  World", "open-world", "Co_op", ""]) == ["open world", "coop"]
