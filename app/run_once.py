"""Один обход без веб-сервера: python -m app.run_once

Используется в GitHub Actions (публикация на GitHub Pages), где сервис не работает постоянно,
а запускается по расписанию. Логика та же, что у планировщика в app/main.py.
"""

import asyncio
import logging

from app.config import get_settings
from app.core.llm import get_llm_client
from app.db import init_db, make_engine, make_session_factory
from app.integration.metacritic import MetacriticClient
from app.integration.youtube import YouTubeClient
from app.services.crawler import Crawler
from app.services.letsplays import LetsplayService
from app.services.summaries import Summarizer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("run_once")


async def main() -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    await init_db(engine)

    mc = MetacriticClient(
        settings.mc_base_url,
        settings.mc_user_agent,
        settings.mc_request_delay_sec,
        settings.mc_timeout_sec,
        settings.mc_max_retries,
    )
    llm = get_llm_client(settings)
    session_factory = make_session_factory(engine)
    yt = YouTubeClient(settings.youtube_api_key, transcript_proxy=settings.youtube_transcript_proxy or None)
    letsplays = LetsplayService(session_factory, yt, llm, settings)
    crawler = Crawler(session_factory, mc, Summarizer(llm, settings.llm_max_review_chars), settings, letsplays)
    try:
        result = await crawler.run()
    finally:
        await mc.aclose()
        await yt.aclose()
        await llm.aclose()
        await engine.dispose()

    # Ошибка обхода не валит запуск: сайт всё равно пересоберётся из уже накопленных данных.
    if result:
        log.info(
            "Итог: выбрано %d, обработано %d, ошибок %d%s",
            len(result.picked),
            len(result.processed),
            len(result.failed),
            f", обход прерван: {result.error}" if result.error else "",
        )
        if result.letsplays:
            log.info("Летсплеи: %s", result.letsplays)


if __name__ == "__main__":
    asyncio.run(main())
