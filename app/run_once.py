"""Один обход без веб-сервера: python -m app.run_once

Используется в GitHub Actions (публикация на GitHub Pages), где сервис не работает постоянно,
а запускается по расписанию. Логика та же, что у планировщика в app/main.py.
"""

import asyncio
import logging
import os

from app.config import get_settings
from app.db import init_db, make_engine, make_session_factory
from app.services.crawler import build_crawler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def main() -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    await init_db(engine)
    crawler = build_crawler(settings, make_session_factory(engine))
    try:
        # Ошибка обхода не валит запуск: сайт всё равно пересоберётся из уже накопленных данных.
        await crawler.run("actions" if os.getenv("GITHUB_ACTIONS") else "manual")
    finally:
        await crawler.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
