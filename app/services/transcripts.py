"""Подготовка расшифровки летсплея к отправке в LLM: чистка и разбивка под контекстное окно.

Расшифровка часового летсплея — это 50–60 тысяч символов, во многом мусор: [Music], «эээ»,
повторы автосубтитров, просьбы подписаться. Сначала чистим текст, потом режем на куски,
каждый из которых гарантированно помещается в бюджет токенов одного запроса.
"""

import re

# Консервативная оценка без токенизатора: английский текст ≈ 4 символа на токен,
# русский ≈ 2.5–3. Берём 3, чтобы не переполнять контекст. Точный токенизатор зависит от
# провайдера, поэтому дополнительно сервис ловит ответ «запрос слишком большой» и делит кусок.
CHARS_PER_TOKEN = 3.0

PARAGRAPH_SECONDS = 300  # отметка времени и новый абзац каждые 5 минут

_TAG_RE = re.compile(r"\[[^\]]{0,40}\]|\([^)]{0,25}\)|♪+|>>+")
_FILLER_RE = re.compile(
    r"(?<!\w)(?:u+h+|u+m+|uhm|erm|hmm+|mm+|ah+|eh+|э+м*|ээ+|мм+|хм+|ммм+)(?!\w)[,.]?", re.IGNORECASE
)
# Призывы подписаться, спонсоры, донаты — к мнению об игре отношения не имеют.
_PROMO_RE = re.compile(
    r"subscrib|like button|leave a like|smash (?:that|the) like|hit the bell|notification bell|patreon|sponsor|"
    r"merch|discount code|promo code|подпис|лайк|колокольчик|донат|спонсор|промокод",
    re.IGNORECASE,
)
_REPEATED_WORDS_RE = re.compile(r"\b(\w+(?:\s+\w+){0,5})(?:\s+\1\b)+", re.IGNORECASE)
_SPACES_RE = re.compile(r"\s+")


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def _clean_segment(text: str) -> str:
    text = text.replace("\n", " ")
    text = _TAG_RE.sub(" ", text)
    text = _FILLER_RE.sub(" ", text)
    return _SPACES_RE.sub(" ", text).strip(" ,.-")


def _timestamp(seconds: float) -> str:
    s = int(seconds)
    return f"[{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}]" if s >= 3600 else f"[{s // 60:02d}:{s % 60:02d}]"


def clean_transcript(segments: list[tuple[float, str]], max_minutes: int | None = None) -> str:
    """Чистит расшифровку и собирает в абзацы по 5 минут с отметками времени.

    max_minutes — берём только начало ролика: летсплеи идут часами, а впечатления
    блогер обычно высказывает по ходу первых частей.
    """
    paragraphs: list[str] = []
    current: list[str] = []
    paragraph_start = 0.0
    previous = ""

    for start, raw in segments:
        if max_minutes is not None and start > max_minutes * 60:
            break
        text = _clean_segment(raw)
        if not text or text.lower() == previous.lower() or _PROMO_RE.search(text):
            continue
        previous = text
        if current and start - paragraph_start >= PARAGRAPH_SECONDS:
            paragraphs.append(_finish_paragraph(paragraph_start, current))
            current = []
        if not current:
            paragraph_start = start
        current.append(text)

    if current:
        paragraphs.append(_finish_paragraph(paragraph_start, current))
    return "\n\n".join(paragraphs)


def _finish_paragraph(start: float, parts: list[str]) -> str:
    text = " ".join(parts)
    # «the the the», «I think I think» — типичные повторы автосубтитров
    text = _REPEATED_WORDS_RE.sub(r"\1", text)
    return f"{_timestamp(start)} {_SPACES_RE.sub(' ', text).strip()}"


def split_to_chunks(text: str, max_tokens: int) -> list[str]:
    """Режет текст на куски не больше max_tokens: по абзацам, длинный абзац — по словам."""
    if max_tokens <= 0:
        raise ValueError("max_tokens должен быть > 0")
    max_chars = int(max_tokens * CHARS_PER_TOKEN)
    chunks: list[str] = []
    current = ""

    for paragraph in (p for p in text.split("\n\n") if p.strip()):
        pieces = [paragraph] if len(paragraph) <= max_chars else _split_long(paragraph, max_chars)
        for piece in pieces:
            candidate = f"{current}\n\n{piece}" if current else piece
            if len(candidate) <= max_chars:
                current = candidate
            else:
                chunks.append(current)
                current = piece
    if current:
        chunks.append(current)
    return chunks


def _split_long(paragraph: str, max_chars: int) -> list[str]:
    pieces, current = [], ""
    for word in paragraph.split(" "):
        if len(word) > max_chars:  # защита от «слова» длиннее куска
            word = word[:max_chars]
        candidate = f"{current} {word}" if current else word
        if len(candidate) <= max_chars:
            current = candidate
        else:
            pieces.append(current)
            current = word
    if current:
        pieces.append(current)
    return pieces
