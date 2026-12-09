import logging
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI

from app.api import router as api_router
from app.config import get_settings
from app.core.llm import get_llm_client
from app.db import init_db, make_engine, make_session_factory
from app.integration.metacritic import MetacriticClient
from app.integration.youtube import YouTubeClient
from app.services.crawler import Crawler
from app.services.letsplays import LetsplayService
from app.services.summaries import Summarizer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    engine = make_engine(settings.database_url)
    await init_db(engine)
    session_factory = make_session_factory(engine)

    mc = MetacriticClient(
        settings.mc_base_url,
        settings.mc_user_agent,
        settings.mc_request_delay_sec,
        settings.mc_timeout_sec,
        settings.mc_max_retries,
    )
    llm = get_llm_client(settings)
    yt = YouTubeClient(settings.youtube_api_key, transcript_proxy=settings.youtube_transcript_proxy or None)
    letsplays = LetsplayService(session_factory, yt, llm, settings)
    crawler = Crawler(session_factory, mc, Summarizer(llm, settings.llm_max_review_chars), settings, letsplays)
    if not yt.enabled:
        log.warning("YOUTUBE_API_KEY не задан — летсплеи искаться не будут")

    app.state.session_factory = session_factory
    app.state.crawler = crawler
    app.state.background = set()

    scheduler = AsyncIOScheduler(timezone=settings.timezone)
    if settings.crawl_enabled:
        if not settings.llm_api_key:
            log.warning("LLM_API_KEY не задан — резюме отзывов генерироваться не будут")
        scheduler.add_job(
            crawler.run,
            "interval",
            minutes=settings.crawl_interval_minutes,
            next_run_time=datetime.now(ZoneInfo(settings.timezone)) if settings.crawl_on_startup else None,
            max_instances=1,
            coalesce=True,
            id="crawl",
        )
        scheduler.start()
        log.info("Планировщик запущен: обход каждые %d мин", settings.crawl_interval_minutes)

    yield

    if scheduler.running:
        scheduler.shutdown(wait=False)
    await mc.aclose()
    await yt.aclose()
    await llm.aclose()
    await engine.dispose()


app = FastAPI(title="SkyTech Games", lifespan=lifespan)
app.include_router(api_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
