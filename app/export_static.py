"""Выгрузка базы в JSON для статической версии сайта (GitHub Pages).

python -m app.export_static --out frontend/public/data

Создаёт:
  games.json         — краткая информация по всем играм (список, фильтр, поиск, сортировка в браузере)
  games/<slug>.json  — полная карточка игры (тот же формат, что GET /api/games/{slug})
  meta.json          — когда обновлено и сколько игр
  monitor.json       — история обходов и покрытие данных (живого состояния в статической версии нет)
"""

import argparse
import asyncio
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.api import GameShortOut, _short, build_game_out, monitor_data
from app.config import get_settings
from app.db import Game, init_db, make_engine, make_session_factory


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str), encoding="utf-8")


async def export(out: Path) -> int:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    await init_db(engine)
    async with make_session_factory(engine)() as session:
        games = (await session.scalars(select(Game).order_by(Game.id))).all()
        monitoring = await monitor_data(session)
    await engine.dispose()

    by_id = {g.id: g for g in games}
    if out.exists():
        shutil.rmtree(out)

    _write(out / "games.json", [GameShortOut(**_short(g)).model_dump(mode="json") for g in games])
    for g in games:
        similar = [by_id[x["id"]] for x in g.similar or [] if x["id"] in by_id]
        _write(out / "games" / f"{g.slug}.json", build_game_out(g, similar).model_dump(mode="json"))
    _write(out / "monitor.json", {"live": None, "schedule": None, **monitoring})
    _write(out / "meta.json", {"updated_at": datetime.now(timezone.utc).isoformat(), "total": len(games)})
    return len(games)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="frontend/public/data", type=Path)
    args = parser.parse_args()
    count = asyncio.run(export(args.out))
    print(f"Выгружено игр: {count} → {args.out}")


if __name__ == "__main__":
    main()
