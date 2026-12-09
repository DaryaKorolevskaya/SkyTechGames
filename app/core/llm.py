"""Единый LLM-клиент для любого OpenAI-совместимого провайдера.

Groq, OpenAI, OpenRouter, Together, DeepSeek, vLLM, Ollama и др. принимают один и тот же
формат POST {base_url}/chat/completions. Смена провайдера = LLM_BASE_URL + LLM_API_KEY + LLM_MODEL.
"""

import asyncio
import logging
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config import Settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_RETRYABLE_STATUSES = {408, 409, 429, 500, 502, 503, 504}


class LLMError(Exception):
    pass


class LLMRequestTooLarge(LLMError):
    """Запрос не помещается в контекст модели или в лимит токенов провайдера — его нужно уменьшить."""


_TOO_LARGE_MARKERS = ("context_length_exceeded", "maximum context length", "request too large", "too many tokens")


class LLMClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.2,
        timeout: float = 60,
        max_retries: int = 3,
    ):
        self.model = model
        self.temperature = temperature
        self.max_retries = max_retries
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            # без ключа — для локальных провайдеров (Ollama, vLLM)
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            timeout=timeout,
        )

    async def chat(self, messages: list[dict], *, json_mode: bool = False, max_tokens: int | None = None) -> str:
        """Отправляет сообщения и возвращает текст ответа. Ретраит 429/5xx и сетевые ошибки."""
        payload: dict = {"model": self.model, "messages": messages, "temperature": self.temperature}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if max_tokens:
            payload["max_tokens"] = max_tokens

        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = await self._http.post("/chat/completions", json=payload)
            except httpx.TransportError as e:
                last_error = e
                await asyncio.sleep(2**attempt)
                continue

            if resp.status_code in _RETRYABLE_STATUSES:
                last_error = LLMError(f"HTTP {resp.status_code}: {resp.text[:300]}")
                retry_after = resp.headers.get("retry-after")
                delay = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else 2**attempt
                log.warning("LLM %s, повтор через %.1fs (попытка %d)", resp.status_code, delay, attempt)
                await asyncio.sleep(min(delay, 60))
                continue
            if resp.status_code == 413 or (
                resp.status_code == 400 and any(m in resp.text.lower() for m in _TOO_LARGE_MARKERS)
            ):
                raise LLMRequestTooLarge(f"HTTP {resp.status_code}: {resp.text[:300]}")
            if resp.status_code >= 400:
                raise LLMError(f"HTTP {resp.status_code}: {resp.text[:500]}")

            try:
                content = resp.json()["choices"][0]["message"]["content"]
            except (KeyError, IndexError, ValueError) as e:
                raise LLMError(f"Неожиданный формат ответа: {resp.text[:500]}") from e
            return content or ""

        raise LLMError(f"LLM недоступна после {self.max_retries} попыток: {last_error}")

    async def complete_json(self, system: str, user: str, schema: type[T], max_tokens: int | None = None) -> T:
        """Запрашивает JSON и валидирует его схемой. При невалидном ответе просит модель исправиться."""
        base = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        messages = base
        for attempt in range(1, self.max_retries + 1):
            content = await self.chat(messages, json_mode=True, max_tokens=max_tokens)
            try:
                return schema.model_validate_json(content)
            except ValidationError as e:
                log.warning("LLM вернула невалидный JSON (попытка %d): %s", attempt, str(e)[:300])
                # Прошлый ответ не пересылаем: он может быть длинным (обрезанный JSON) и вывести
                # повторный запрос за лимит токенов. Достаточно короткого указания на ошибку.
                problem = "пустой ответ" if not content.strip() else str(e)[:300]
                messages = base + [
                    {"role": "user", "content": f"Предыдущий ответ не подошёл ({problem}). Верни только корректный JSON."}
                ]
        raise LLMError("LLM не вернула валидный JSON")

    async def aclose(self) -> None:
        await self._http.aclose()


def get_llm_client(settings: Settings) -> LLMClient:
    return LLMClient(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout_sec,
        max_retries=settings.llm_max_retries,
    )
