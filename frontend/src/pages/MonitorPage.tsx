import { useCallback, useEffect, useState } from "react";
import {
  api,
  runCrawl,
  STATIC,
  type Counters,
  type CrawlRun,
  type LiveRun,
  type MonitorData,
  type MonitorEvent,
  type MonitorStage,
} from "../api";

const TZ = "Europe/Moscow";
const TOKEN_KEY = "skytech-admin-token";

const TRIGGER: Record<string, string> = {
  schedule: "по расписанию",
  manual: "вручную",
  startup: "при старте",
  actions: "GitHub Actions",
};

const RUN_STATUS: Record<string, { text: string; tone: string }> = {
  running: { text: "Идёт обход", tone: "run" },
  ok: { text: "Без ошибок", tone: "good" },
  partial: { text: "С ошибками", tone: "mid" },
  error: { text: "Прерван", tone: "bad" },
};

const LETSPLAY_STATUS: Record<string, string> = {
  ok: "заключение готово",
  not_found: "не найден",
  no_transcript: "нет субтитров",
  transcript_blocked: "субтитры заблокированы",
  transcript_error: "ошибка субтитров",
  llm_error: "ошибка LLM",
  search_error: "ошибка поиска",
};

// ------------------------------------------------------------------ форматирование

function fmtTime(iso: string | null | undefined, withDate = false): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("ru-RU", {
    timeZone: TZ,
    hour: "2-digit",
    minute: "2-digit",
    ...(withDate ? { day: "numeric", month: "short" } : { second: "2-digit" }),
  });
}

function fmtDuration(sec: number | null | undefined): string {
  if (sec === null || sec === undefined) return "—";
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s} с`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m} мин ${s % 60} с` : `${Math.floor(m / 60)} ч ${m % 60} мин`;
}

const fmtNum = (n: number | undefined) => (n ?? 0).toLocaleString("ru-RU");

/** Короткие подписи для осей графиков: «42 тыс.», «10 мин». */
const axisNum = (v: number) => v.toLocaleString("ru-RU", { notation: "compact", maximumFractionDigits: 1 });
const axisDuration = (v: number) => (v < 60 ? `${Math.round(v)} с` : `${Math.round(v / 60)} мин`);

function useNow(active: boolean): number {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [active]);
  return now;
}

// ------------------------------------------------------------------ мелкие компоненты

function Progress({ done, total, failed = 0, active = false }: { done: number; total: number; failed?: number; active?: boolean }) {
  const pct = (v: number) => (total > 0 ? Math.min(100, (v / total) * 100) : 0);
  return (
    <div className={`progress${active ? " progress--active" : ""}`} role="progressbar" aria-valuenow={done} aria-valuemax={total}>
      <div className="progress__ok" style={{ width: `${pct(done - failed)}%` }} />
      <div className="progress__fail" style={{ width: `${pct(failed)}%` }} />
    </div>
  );
}

function Tile({ label, value, hint, tone }: { label: string; value: string | number; hint?: string; tone?: string }) {
  return (
    <div className="tile">
      <div className={`tile__value${tone ? ` tone--${tone}` : ""}`}>{value}</div>
      <div className="tile__label">{label}</div>
      {hint && <div className="tile__hint">{hint}</div>}
    </div>
  );
}

function StatusPill({ status }: { status: string }) {
  const s = RUN_STATUS[status] ?? { text: status, tone: "none" };
  return <span className={`pill pill--${s.tone}`}>{s.text}</span>;
}

// ------------------------------------------------------------------ график

interface Bar {
  label: string;
  parts: { value: number; className: string; title: string }[];
}

/** Столбчатая диаграмма на SVG: без библиотек, цвета берутся из CSS-классов. */
function BarChart({
  title,
  bars,
  format = fmtNum,
  axis = axisNum,
}: {
  title: string;
  bars: Bar[];
  format?: (v: number) => string;
  axis?: (v: number) => string;
}) {
  const W = 600;
  const H = 160;
  const PAD = 52;
  const max = Math.max(1, ...bars.map((b) => b.parts.reduce((s, p) => s + p.value, 0)));
  const step = bars.length ? (W - PAD) / bars.length : 0;
  const bw = Math.max(2, Math.min(28, step * 0.7));
  return (
    <figure className="chart">
      <figcaption>
        {title}
        {bars.length > 0 && bars[0].parts.length > 1 && (
          <span className="chart__legend">
            {bars[0].parts.map((p) => (
              <span key={p.title}>
                <i className={`chart__swatch ${p.className}`} /> {p.title}
              </span>
            ))}
          </span>
        )}
      </figcaption>
      {bars.length === 0 ? (
        <p className="muted small">Пока нет завершённых обходов</p>
      ) : (
        <svg viewBox={`0 0 ${W} ${H + 18}`} role="img" aria-label={title}>
          {[0, 0.5, 1].map((f) => (
            <g key={f}>
              <line x1={PAD} x2={W} y1={H - f * (H - 10)} y2={H - f * (H - 10)} className="chart__grid" />
              <text x={PAD - 4} y={H - f * (H - 10) + 4} className="chart__axis" textAnchor="end">
                {axis(Math.round(max * f))}
              </text>
            </g>
          ))}
          {bars.map((b, i) => {
            let y = H;
            const x = PAD + i * step + (step - bw) / 2;
            return (
              <g key={i}>
                {b.parts.map((p, j) => {
                  const h = (p.value / max) * (H - 10);
                  y -= h;
                  return (
                    <rect key={j} x={x} y={y} width={bw} height={Math.max(0, h)} className={p.className} rx={2}>
                      <title>{`${b.label}: ${p.title} — ${format(p.value)}`}</title>
                    </rect>
                  );
                })}
                {(bars.length <= 12 || i % Math.ceil(bars.length / 12) === 0) && (
                  <text x={x + bw / 2} y={H + 14} className="chart__axis" textAnchor="middle">
                    {b.label}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      )}
    </figure>
  );
}

// ------------------------------------------------------------------ живой обход

function StageRow({ stage }: { stage: MonitorStage }) {
  const active = stage.status === "running";
  const statusText: Record<string, string> = {
    pending: "ожидает",
    running: "выполняется",
    done: "готово",
    skipped: "пропущен",
    error: "ошибка",
  };
  return (
    <div className={`stage stage--${stage.status}`}>
      <div className="stage__head">
        <strong>{stage.label}</strong>
        <span className="muted small">
          {stage.total > 0 ? `${stage.done} из ${stage.total}` : ""}
          {stage.failed > 0 && <span className="tone--bad"> · ошибок {stage.failed}</span>} · {statusText[stage.status]}
        </span>
      </div>
      <Progress done={stage.done} total={stage.total || (stage.status === "done" ? 1 : 0)} failed={stage.failed} active={active} />
      {active && stage.current && (
        <div className="small stage__current">
          Сейчас: <strong>{stage.current}</strong>
          {stage.detail && <span className="muted"> — {stage.detail}</span>}
        </div>
      )}
    </div>
  );
}

function SourceTiles({ sources, counters }: { sources: Record<string, Counters>; counters: Counters }) {
  const mc = sources.metacritic ?? {};
  const llm = sources.llm ?? {};
  const yt = sources.youtube ?? {};
  return (
    <div className="tiles">
      <Tile label="Резюме обновлено" value={fmtNum(counters.summaries_updated)} hint={`без изменений: ${fmtNum(counters.summaries_unchanged)}`} />
      <Tile label="Резюме с ошибкой" value={fmtNum(counters.summaries_failed)} tone={counters.summaries_failed ? "bad" : undefined} />
      <Tile label="Заключений по летсплеям" value={fmtNum(counters.letsplay_ok)} />
      <Tile label="Запросов к Metacritic" value={fmtNum(mc.requests)} hint={`ошибок: ${fmtNum(mc.errors)}`} />
      <Tile label="Запросов к LLM" value={fmtNum(llm.requests)} hint={`лимит 429: ${fmtNum(llm.rate_limited)} · ошибок: ${fmtNum(llm.errors)}`} />
      <Tile label="Токенов LLM" value={fmtNum(llm.tokens)} />
      <Tile label="Поисков YouTube" value={fmtNum(yt.searches)} />
      <Tile
        label="Расшифровок получено"
        value={fmtNum(yt.transcripts_ok)}
        hint={`заблокировано: ${fmtNum(yt.transcripts_blocked)} · повторов: ${fmtNum(yt.transcript_retries)}`}
      />
    </div>
  );
}

function Events({ events }: { events: MonitorEvent[] }) {
  if (!events.length) return <p className="muted small">Событий пока нет</p>;
  return (
    <ul className="events">
      {events.map((e, i) => (
        <li key={i} className={`events__item events__item--${e.level}`}>
          <span className="events__time">{fmtTime(e.at)}</span>
          <span>{e.text}</span>
        </li>
      ))}
    </ul>
  );
}

function LiveSection({
  live,
  schedule,
  onRun,
  starting,
  message,
}: {
  live: NonNullable<MonitorData["live"]>;
  schedule: MonitorData["schedule"];
  onRun: () => void;
  starting: boolean;
  message: string | null;
}) {
  const run: LiveRun | null = live.run;
  const now = useNow(live.running);
  const elapsed = run ? ((run.finished_at ? Date.parse(run.finished_at) : now) - Date.parse(run.started_at)) / 1000 : null;
  return (
    <section className="panel">
      <div className="monitor__head">
        <div>
          <h3>
            Текущий обход{" "}
            {live.running ? <StatusPill status="running" /> : <span className="pill pill--none">Простаивает</span>}
          </h3>
          <p className="muted small">
            {run ? (
              <>
                {live.running ? "Запущен" : "Последний обход"} {TRIGGER[run.trigger] ?? run.trigger} в {fmtTime(run.started_at)} ·
                длительность {fmtDuration(elapsed)}
                {!live.running && (
                  <>
                    {" "}
                    · <StatusPill status={run.status} />
                  </>
                )}
              </>
            ) : (
              "С момента запуска сервиса обходов ещё не было"
            )}
            {schedule?.enabled && schedule.next_run_at && !live.running && (
              <> · следующий по расписанию в {fmtTime(schedule.next_run_at, true)}</>
            )}
          </p>
          {run?.error && <p className="tone--bad small">Ошибка: {run.error}</p>}
        </div>
        <div className="monitor__actions">
          <button className="button" onClick={onRun} disabled={live.running || starting}>
            {live.running ? "Обход идёт…" : starting ? "Запускаем…" : "Запустить обработку"}
          </button>
          {message && <span className="small muted">{message}</span>}
        </div>
      </div>

      {run && (
        <>
          <div className="stages">
            {run.stages.map((s) => (
              <StageRow key={s.key} stage={s} />
            ))}
          </div>
          <h4>Счётчики обхода</h4>
          <SourceTiles sources={run.sources} counters={run.counters} />
        </>
      )}
      <h4>События</h4>
      <Events events={live.events} />
    </section>
  );
}

// ------------------------------------------------------------------ данные и история

function CoverageSection({ data }: { data: MonitorData }) {
  const c = data.coverage;
  const q = data.youtube_quota;
  const rows: [string, number, number][] = [
    ["Обработано сегодня", c.crawled_today, c.games],
    ["Резюме критиков", c.critic_summary, c.games],
    ["Резюме игроков", c.user_summary, c.games],
    ["Есть похожие игры", c.similar, c.games],
    ["Летсплей проверен", c.letsplay_checked, c.games],
    ["Заключение по летсплею", c.letsplay_summary, c.games],
  ];
  return (
    <section className="panel">
      <h3>Данные в базе · {fmtNum(c.games)} игр</h3>
      <div className="coverage">
        {rows.map(([label, value, total]) => (
          <div key={label} className="coverage__row">
            <span>{label}</span>
            <Progress done={value} total={total} />
            <span className="muted small coverage__num">
              {fmtNum(value)} / {fmtNum(total)}
            </span>
          </div>
        ))}
        <div className="coverage__row">
          <span>Квота поисков YouTube сегодня</span>
          <Progress done={q.searches} total={q.limit} />
          <span className="muted small coverage__num">
            {q.searches} / {q.limit}
          </span>
        </div>
      </div>
      {Object.keys(c.letsplay_statuses).length > 0 && (
        <p className="muted small">
          Летсплеи по статусам:{" "}
          {Object.entries(c.letsplay_statuses)
            .sort((a, b) => b[1] - a[1])
            .map(([k, v]) => `${LETSPLAY_STATUS[k] ?? k} — ${v}`)
            .join(" · ")}
        </p>
      )}
    </section>
  );
}

function HistorySection({ runs }: { runs: CrawlRun[] }) {
  const recent = runs.slice(0, 30).reverse(); // для графиков — по возрастанию времени
  const label = (r: CrawlRun) => fmtTime(r.started_at, true);
  const games = (r: CrawlRun) => r.stats.stages?.games ?? { done: 0, failed: 0, total: 0, status: "" };
  const lastDay = runs.filter((r) => Date.now() - Date.parse(r.started_at) < 86_400_000);
  const ok = runs.filter((r) => r.status === "ok").length;
  const durations = runs.map((r) => r.duration_sec).filter((d): d is number => d !== null);
  const avg = durations.length ? durations.reduce((a, b) => a + b, 0) / durations.length : null;

  return (
    <section className="panel">
      <h3>История обходов</h3>
      <div className="tiles">
        <Tile label="Обходов за сутки" value={lastDay.length} />
        <Tile label="Игр обработано за сутки" value={fmtNum(lastDay.reduce((s, r) => s + games(r).done - games(r).failed, 0))} />
        <Tile label="Без ошибок" value={runs.length ? `${Math.round((ok / runs.length) * 100)}%` : "—"} hint={`из ${runs.length} обходов`} />
        <Tile label="Средняя длительность" value={fmtDuration(avg)} />
      </div>

      <div className="charts">
        <BarChart
          title="Игры за обход"
          bars={recent.map((r) => ({
            label: label(r),
            parts: [
              { value: games(r).done - games(r).failed, className: "bar--ok", title: "обработано" },
              { value: games(r).failed, className: "bar--fail", title: "ошибок" },
            ],
          }))}
        />
        <BarChart
          title="Резюме отзывов и заключения по летсплеям"
          bars={recent.map((r) => ({
            label: label(r),
            parts: [
              { value: r.stats.counters?.summaries_updated ?? 0, className: "bar--accent", title: "резюме обновлено" },
              { value: r.stats.counters?.letsplay_ok ?? 0, className: "bar--alt", title: "заключений по летсплеям" },
            ],
          }))}
        />
        <BarChart
          title="Длительность обхода"
          format={(v) => fmtDuration(v)}
          axis={axisDuration}
          bars={recent.map((r) => ({
            label: label(r),
            parts: [{ value: r.duration_sec ?? 0, className: "bar--accent", title: "длительность" }],
          }))}
        />
        <BarChart
          title="Токены LLM за обход"
          bars={recent.map((r) => ({
            label: label(r),
            parts: [{ value: r.stats.sources?.llm?.tokens ?? 0, className: "bar--alt", title: "токенов" }],
          }))}
        />
      </div>

      <div className="table-wrap">
        <table className="runs">
          <thead>
            <tr>
              <th>Начало</th>
              <th>Запуск</th>
              <th>Статус</th>
              <th>Длительность</th>
              <th>Игры</th>
              <th>Резюме</th>
              <th>Летсплеи</th>
              <th>LLM</th>
            </tr>
          </thead>
          <tbody>
            {runs.slice(0, 20).map((r) => {
              const g = games(r);
              const lp = r.stats.stages?.letsplays;
              const failed = Object.entries(r.stats.failed_items ?? {});
              return (
                <tr key={r.id} title={[r.error, ...failed.map(([k, v]) => `${k}: ${v}`)].filter(Boolean).join("\n")}>
                  <td>{fmtTime(r.started_at, true)}</td>
                  <td>{TRIGGER[r.trigger] ?? r.trigger}</td>
                  <td>
                    <StatusPill status={r.status} />
                  </td>
                  <td>{fmtDuration(r.duration_sec)}</td>
                  <td>
                    {g.done - g.failed}
                    {g.failed > 0 && <span className="tone--bad"> / −{g.failed}</span>}
                  </td>
                  <td>{r.stats.counters?.summaries_updated ?? 0}</td>
                  <td>{lp ? `${r.stats.counters?.letsplay_ok ?? 0} из ${lp.done}` : "—"}</td>
                  <td>
                    {fmtNum(r.stats.sources?.llm?.requests)} запр. · {fmtNum(r.stats.sources?.llm?.tokens)} ток.
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {runs.length === 0 && <p className="muted small">Пока нет завершённых обходов</p>}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ страница

export function MonitorPage() {
  const [data, setData] = useState<MonitorData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .monitor()
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e) => setError(e.message));
  }, []);

  // Опрос: во время обхода — каждые 2 секунды, в простое — каждые 10. В статической версии — один раз.
  const running = data?.live?.running ?? false;
  useEffect(() => {
    load();
    if (STATIC) return;
    const id = setInterval(load, running ? 2000 : 10000);
    return () => clearInterval(id);
  }, [load, running]);

  const onRun = async () => {
    setStarting(true);
    setMessage(null);
    try {
      let result = await runCrawl(localStorage.getItem(TOKEN_KEY) ?? undefined);
      if (result === "forbidden") {
        const token = window.prompt("Введите ADMIN_TOKEN для запуска обработки");
        if (!token) {
          setMessage("Запуск отменён");
          return;
        }
        result = await runCrawl(token);
        if (result !== "forbidden") localStorage.setItem(TOKEN_KEY, token);
      }
      setMessage(
        result === "started" ? "Обход запущен" : result === "running" ? "Обход уже идёт" : "Неверный токен — запуск отклонён",
      );
      load();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setStarting(false);
    }
  };

  if (error && !data) return <p className="state state--error">Не удалось загрузить мониторинг: {error}</p>;
  if (!data) return <p className="state">Загрузка…</p>;

  return (
    <div className="monitor">
      <h1>Мониторинг</h1>
      {STATIC ? (
        <p className="notice">
          Это статическая версия сайта: здесь показана статистика завершённых обходов. Мониторинг обработки в реальном
          времени и запуск обработки доступны в версии, запущенной через Docker.
        </p>
      ) : (
        data.live && <LiveSection live={data.live} schedule={data.schedule} onRun={onRun} starting={starting} message={message} />
      )}
      <CoverageSection data={data} />
      <HistorySection runs={data.runs} />
    </div>
  );
}
