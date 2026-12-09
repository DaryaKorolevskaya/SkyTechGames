from app.services.transcripts import CHARS_PER_TOKEN, clean_transcript, estimate_tokens, split_to_chunks


def test_clean_removes_noise():
    segments = [
        (0.0, "[Music]"),
        (2.0, "hey guys welcome back"),
        (4.0, "hey guys welcome back"),  # дубль соседнего сегмента
        (6.0, "um so uh the combat feels the the really good"),
        (8.0, "don't forget to subscribe and hit the bell"),  # призыв подписаться
        (10.0, "эээ графика мм шикарная"),
        (12.0, "♪ ♪ >> (laughs)"),
    ]
    text = clean_transcript(segments)
    assert text.startswith("[00:02] ")  # первый сегмент с речью, [Music] выкинут
    assert "[Music]" not in text and "♪" not in text and ">>" not in text
    assert text.count("welcome back") == 1
    assert "subscribe" not in text
    assert " um " not in f" {text} " and " uh " not in f" {text} "
    assert "the the" not in text
    assert "графика шикарная" in text


def test_clean_paragraphs_and_max_minutes():
    segments = [(i * 60.0, f"minute {i}") for i in range(0, 20)]
    text = clean_transcript(segments, max_minutes=12)
    paragraphs = text.split("\n\n")
    assert [p.split(" ")[0] for p in paragraphs] == ["[00:00]", "[05:00]", "[10:00]"]
    assert "minute 12" in text and "minute 13" not in text


def test_split_respects_token_budget():
    paragraph = " ".join(f"word{i}" for i in range(400))  # ~3000 символов
    text = "\n\n".join([paragraph] * 5)
    budget = 400  # токенов ≈ 1200 символов
    chunks = split_to_chunks(text, budget)
    assert len(chunks) > 5
    assert all(estimate_tokens(c) <= budget + 1 for c in chunks)
    assert all(len(c) <= budget * CHARS_PER_TOKEN for c in chunks)
    # ничего не потерялось
    assert sum(len(c.split()) for c in chunks) == 2000


def test_split_small_text_is_single_chunk():
    assert split_to_chunks("[00:00] short\n\n[05:00] text", 1000) == ["[00:00] short\n\n[05:00] text"]
