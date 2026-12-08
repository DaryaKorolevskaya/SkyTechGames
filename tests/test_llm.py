import json

import httpx
import pytest

from app.core.llm import LLMClient, LLMError
from app.services.summaries import GameAnalysis


def client_with(handler) -> LLMClient:
    c = LLMClient("https://llm.test/v1", "key", "model", max_retries=2)
    c._http = httpx.AsyncClient(base_url="https://llm.test/v1", transport=httpx.MockTransport(handler))
    return c


def reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


@pytest.mark.asyncio
async def test_complete_json_parses_schema():
    seen = {}

    def handler(request: httpx.Request):
        seen.update(json.loads(request.content))
        return reply(json.dumps({"critic": {"likes": ["сюжет"], "dislikes": [], "summary": "ок"}, "user": None, "tags": ["rpg"]}))

    res = await client_with(handler).complete_json("sys", "user", GameAnalysis)
    assert res.critic.likes == ["сюжет"] and res.user is None and res.tags == ["rpg"]
    assert seen["model"] == "model" and seen["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_invalid_json_is_retried():
    answers = iter(["not json", json.dumps({"tags": ["x"]})])
    res = await client_with(lambda r: reply(next(answers))).complete_json("s", "u", GameAnalysis)
    assert res.tags == ["x"]


@pytest.mark.asyncio
async def test_client_error_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(401, text="bad key")

    with pytest.raises(LLMError):
        await client_with(handler).chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 1
