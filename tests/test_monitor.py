from collections import Counter

from app.services.monitor import Monitor


def test_run_lifecycle_and_summary():
    llm = Counter(requests=5, tokens=1000)  # счётчики клиента до обхода
    mon = Monitor({"llm": llm})
    assert not mon.running and mon.snapshot()["run"] is None

    mon.start("manual")
    assert mon.running
    mon.stage_start("games", 3)
    mon.stage_current("games", "game-a", "LLM: резюме отзывов")
    llm["requests"] += 2
    llm["tokens"] += 300
    mon.stage_advance("games", "game-a")
    mon.count("summaries_updated")
    mon.stage_advance("games", "game-b", ok=False, error="HTTP 500")

    live = mon.snapshot()["run"]
    games = next(s for s in live["stages"] if s["key"] == "games")
    assert (games["done"], games["failed"], games["current"], games["status"]) == (2, 1, "game-a", "running")
    assert live["sources"]["llm"] == {"requests": 2, "tokens": 300}  # только расход текущего обхода

    summary = mon.finish()
    assert mon.run.status == "partial"  # были ошибки по играм
    assert summary["stages"]["games"]["status"] == "done"
    assert summary["stages"]["pick"]["status"] == "skipped"  # этап не запускался
    assert summary["counters"] == {"summaries_updated": 1}
    assert summary["failed_items"] == {"game-b": "HTTP 500"}
    assert not mon.running


def test_error_marks_running_stage():
    mon = Monitor()
    mon.start("schedule")
    mon.stage_start("pick")
    mon.finish("Metacritic недоступен")
    assert mon.run.status == "error"
    assert mon.run.stages["pick"].status == "error"
    assert mon.snapshot()["events"][0]["level"] == "error"


def test_events_are_bounded():
    mon = Monitor()
    for i in range(100):
        mon.event(str(i))
    events = mon.snapshot()["events"]
    assert len(events) == 40 and events[0]["text"] == "99"


def test_stage_error_makes_run_partial():
    mon = Monitor()
    mon.start("schedule")
    mon.stage_start("letsplays", 4)
    mon.stage_finish("letsplays", "error")  # этап упал целиком, без счётчика ошибок
    mon.finish()
    assert mon.run.status == "partial"


def test_error_details_are_shortened():
    mon = Monitor()
    mon.start("manual")
    mon.stage_start("games", 1)
    mon.stage_advance("games", "g", ok=False, error='HTTP 400: {"error": {"message": "org_secret details"}}')
    mon.finish('LLM недоступна: {"body": "x"}\nTraceback ...')
    assert mon.run.failed_items == {"g": "HTTP 400"}
    assert mon.run.error == "LLM недоступна"


def test_short_error_strips_html_body():
    from app.services.monitor import _short_error

    err = "LLM недоступна после 3 попыток: HTTP 503: <html><head><title>503</title></head>"
    assert _short_error(err) == "LLM недоступна после 3 попыток: HTTP 503"
