"""Мониторинг обходов.

Живое состояние текущего обхода хранится в памяти процесса (Monitor) и отдаётся через
GET /api/monitor — страница мониторинга опрашивает его каждые пару секунд.
По завершении обхода итоги сохраняются в таблицу crawl_runs: из неё строятся история и графики,
она же попадает в статическую версию сайта (GitHub Pages), где живого состояния нет.

Счётчики внешних сервисов (запросы, токены, отказы) ведут сами клиенты в своих `stats`
(collections.Counter). Монитор запоминает их значения на старте обхода и показывает разницу,
поэтому клиенты ничего не знают о мониторинге.
"""

from collections import Counter, deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Mapping
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import CrawlRun, Game, YouTubeUsage

STAGES = {
    "pick": "Выбор игр",
    "games": "Игры: Metacritic, резюме отзывов, похожие",
    "letsplays": "Летсплеи: YouTube и заключения",
}
MAX_EVENTS = 40
QUOTA_TZ = ZoneInfo("America/Los_Angeles")  # сутки квоты YouTube


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Stage:
    key: str
    label: str
    status: str = "pending"  # pending | running | done | skipped | error
    total: int = 0
    done: int = 0
    failed: int = 0
    current: str | None = None  # что обрабатывается сейчас
    detail: str | None = None  # шаг внутри текущего элемента


@dataclass
class Run:
    trigger: str
    started_at: datetime = field(default_factory=_now)
    finished_at: datetime | None = None
    status: str = "running"  # running | ok | partial | error
    error: str | None = None
    stages: dict[str, Stage] = field(default_factory=dict)
    counters: Counter = field(default_factory=Counter)  # результаты обработки (игры, резюме, летсплеи)
    failed_items: dict[str, str] = field(default_factory=dict)


class Monitor:
    def __init__(self, sources: Mapping[str, Counter] | None = None):
        # {"metacritic": mc.stats, "llm": llm.stats, "youtube": yt.stats}
        self.sources = dict(sources or {})
        self.run: Run | None = None
        self.events: deque[dict] = deque(maxlen=MAX_EVENTS)
        self._baseline: dict[str, Counter] = {}

    # -------------------------------------------------- жизненный цикл обхода

    @property
    def running(self) -> bool:
        return self.run is not None and self.run.finished_at is None

    def start(self, trigger: str) -> None:
        self.run = Run(trigger=trigger, stages={k: Stage(k, label) for k, label in STAGES.items()})
        self._baseline = {name: Counter(c) for name, c in self.sources.items()}
        self.event(f"Обход запущен ({_TRIGGERS.get(trigger, trigger)})")

    def stage_start(self, key: str, total: int = 0) -> None:
        st = self.run.stages[key]
        st.status, st.total = "running", total

    def stage_current(self, key: str, current: str | None, detail: str | None = None) -> None:
        st = self.run.stages[key]
        st.current, st.detail = current, detail

    def stage_detail(self, key: str, detail: str | None) -> None:
        self.run.stages[key].detail = detail

    def stage_advance(self, key: str, item: str, ok: bool = True, error: str | None = None) -> None:
        st = self.run.stages[key]
        st.done += 1
        if not ok:
            st.failed += 1
            # Наружу (страница мониторинга доступна всем, история попадает на GitHub Pages) отдаём
            # только короткое описание без тел ответов провайдеров; подробности — в логах.
            short = _short_error(error)
            self.run.failed_items[item] = short
            self.event(f"{item}: ошибка — {short}", "error")

    def stage_finish(self, key: str, status: str = "done") -> None:
        st = self.run.stages[key]
        if st.status in ("pending", "running"):
            st.status = status
        st.current = st.detail = None

    def count(self, name: str, n: int = 1) -> None:
        self.run.counters[name] += n

    def event(self, text: str, level: str = "info") -> None:
        self.events.appendleft({"at": _now(), "level": level, "text": text})

    def finish(self, error: str | None = None) -> dict:
        """Завершает обход и возвращает итоги для сохранения в crawl_runs."""
        run = self.run
        for key, st in run.stages.items():
            if st.status == "running":
                self.stage_finish(key, "error" if error else "done")
            elif st.status == "pending":
                st.status = "skipped"
        run.finished_at = _now()
        run.error = _short_error(error) if error else None
        failed = any(st.failed or st.status == "error" for st in run.stages.values())
        run.status = "error" if error else "partial" if failed else "ok"
        self.event(
            f"Обход завершён: {_STATUS_TEXT[run.status]}", "error" if run.status == "error" else "info"
        )
        return self.summary()

    # -------------------------------------------------- снимки

    def sources_delta(self) -> dict[str, dict[str, int]]:
        return {name: dict(c - self._baseline.get(name, Counter())) for name, c in self.sources.items()}

    def summary(self) -> dict:
        """Итоги обхода в том виде, в котором они хранятся в crawl_runs.stats."""
        run = self.run
        return {
            "stages": {k: {"total": s.total, "done": s.done, "failed": s.failed, "status": s.status}
                       for k, s in run.stages.items()},
            "counters": dict(run.counters),
            "sources": self.sources_delta(),
            "failed_items": run.failed_items,
        }

    def snapshot(self) -> dict:
        """Живое состояние для страницы мониторинга."""
        run = self.run
        return {
            "running": self.running,
            "run": None
            if run is None
            else {
                "trigger": run.trigger,
                "status": run.status,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "error": run.error,
                "stages": [asdict(s) for s in run.stages.values()],
                "counters": dict(run.counters),
                "sources": self.sources_delta(),
            },
            "events": list(self.events),
        }


def _short_error(error: str | None) -> str:
    """Первая строка ошибки без JSON-тела ответа: «HTTP 500», «Не удалось загрузить /game/x/» и т.п."""
    line = (error or "").strip().split("\n", 1)[0]
    # JSON-тело («{...}») и HTML-страницу ошибки («: <html>...») отрезаем
    return line.split("{")[0].split(": <")[0].strip(" :")[:120] or "ошибка"


_TRIGGERS = {"schedule": "по расписанию", "manual": "вручную", "startup": "при старте", "actions": "GitHub Actions"}
_STATUS_TEXT = {"ok": "без ошибок", "partial": "с ошибками", "error": "прерван"}


# ---------------------------------------------------------------- данные из БД


RUNS_RETENTION_DAYS = 90


async def save_run(session: AsyncSession, monitor: Monitor) -> None:
    """Сохраняет итоги обхода и удаляет записи старше RUNS_RETENTION_DAYS."""
    run = monitor.run
    await session.execute(
        delete(CrawlRun).where(CrawlRun.started_at < _now() - timedelta(days=RUNS_RETENTION_DAYS))
    )
    session.add(
        CrawlRun(
            started_at=run.started_at,
            finished_at=run.finished_at,
            trigger=run.trigger,
            status=run.status,
            error=run.error,
            stats=monitor.summary(),
        )
    )
    await session.commit()


async def history(session: AsyncSession, limit: int = 100) -> list[dict]:
    rows = (await session.scalars(select(CrawlRun).order_by(CrawlRun.started_at.desc()).limit(limit))).all()
    return [
        {
            "id": r.id,
            "started_at": r.started_at,
            "finished_at": r.finished_at,
            "duration_sec": round((r.finished_at - r.started_at).total_seconds()) if r.finished_at else None,
            "trigger": r.trigger,
            "status": r.status,
            "error": r.error,
            "stats": r.stats or {},
        }
        for r in rows
    ]


async def coverage(session: AsyncSession, day_start: datetime) -> dict:
    """Насколько полны данные в базе: сколько игр, у скольких есть резюме, похожие, летсплеи."""
    status = Game.letsplay["status"].astext
    row = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(Game.last_crawled_at >= day_start),
                func.count().filter(Game.critic_summary.is_not(None)),
                func.count().filter(Game.user_summary.is_not(None)),
                func.count().filter(func.jsonb_array_length(Game.similar) > 0),
                func.count().filter(Game.letsplay_checked_at.is_not(None)),
                func.count().filter(status == "ok"),
            )
        )
    ).one()
    by_status = dict(
        (await session.execute(select(status, func.count()).where(Game.letsplay.is_not(None)).group_by(status))).all()
    )
    return {
        "games": row[0],
        "crawled_today": row[1],
        "critic_summary": row[2],
        "user_summary": row[3],
        "similar": row[4],
        "letsplay_checked": row[5],
        "letsplay_summary": row[6],
        "letsplay_statuses": by_status,
    }


async def youtube_quota(session: AsyncSession, limit: int) -> dict:
    usage = await session.get(YouTubeUsage, datetime.now(QUOTA_TZ).date())
    return {"searches": usage.searches if usage else 0, "limit": limit}
