"""YouTube иногда случайно отвечает проверкой «Sign in to confirm you're not a bot» (RequestBlocked).
Повторный запрос через пару секунд обычно проходит — клиент должен повторять, а не сдаваться."""

from types import SimpleNamespace

from youtube_transcript_api import RequestBlocked

from app.integration import youtube
from app.integration.youtube import YouTubeClient


class FlakyApi:
    def __init__(self, failures: int):
        self.failures = failures
        self.calls = 0

    def list(self, video_id):
        self.calls += 1
        if self.calls <= self.failures:
            raise RequestBlocked(video_id)
        fetched = SimpleNamespace(
            language_code="en", is_generated=True, snippets=[SimpleNamespace(start=0.0, text="hello")]
        )
        return [SimpleNamespace(language_code="en", is_generated=True, fetch=lambda: fetched)]


def client(api, monkeypatch) -> YouTubeClient:
    monkeypatch.setattr(youtube.systime, "sleep", lambda s: None)
    yt = YouTubeClient("key")
    yt._transcripts = api
    return yt


def test_random_bot_check_is_retried(monkeypatch):
    api = FlakyApi(failures=2)
    result = client(api, monkeypatch)._transcript_sync("vid", ["en"])
    assert result.status == "ok" and result.segments == [(0.0, "hello")]
    assert api.calls == 3


def test_persistent_block_gives_up(monkeypatch):
    api = FlakyApi(failures=100)
    result = client(api, monkeypatch)._transcript_sync("vid", ["en"])
    assert result.status == "blocked"
    assert api.calls == youtube.TRANSCRIPT_ATTEMPTS
