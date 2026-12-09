import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI

from app.api import router as api_router
from app.config import get_settings
from app.db import init_db, make_engine, make_session_factory
from app.services.crawler import build_crawler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    engine = make_engine(settings.database_url)
    await init_db(engine)
    session_factory = make_session_factory(engine)

    crawler = build_crawler(settings, session_factory)

    app.state.session_factory = session_factory
    app.state.crawler = crawler
    app.state.monitor = crawler.monitor
    app.state.background = set()

    scheduler = AsyncIOScheduler(timezone=settings.timezone)
    app.state.scheduler = scheduler
    if settings.crawl_enabled:
        now = datetime.now(ZoneInfo(settings.timezone))
        scheduler.add_job(
            crawler.run,
            "interval",
            minutes=settings.crawl_interval_minutes,
            next_run_time=now + timedelta(minutes=settings.crawl_interval_minutes),
            max_instances=1,
            coalesce=True,
            id="crawl",
        )
        if settings.crawl_on_startup:
            scheduler.add_job(
                crawler.run,
                "date",
                run_date=now,
                kwargs={"trigger": "startup"},
                id="crawl-startup",
                misfire_grace_time=None,  # не терять обход при старте, даже если запуск планировщика задержался
            )
        scheduler.start()
        log.info("Планировщик запущен: обход каждые %d мин", settings.crawl_interval_minutes)

    yield

    if scheduler.running:
        scheduler.shutdown(wait=False)
    await crawler.aclose()
    await engine.dispose()


app = FastAPI(title="SkyTech Games", lifespan=lifespan)
app.include_router(api_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
